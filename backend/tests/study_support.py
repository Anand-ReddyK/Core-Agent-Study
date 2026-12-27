"""Shared deterministic chat models and SSE parsing for backend graph tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
import json
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field


def parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw.split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        if event_name and data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


class FakeStudyModel(BaseChatModel):
    """Deterministic fake chat model capturing messages and running scripted tool calls."""

    scripted_tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    reply_text: str = "Here is the explanation grounded in your Knowledge Pack."
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)
    bound_tools: list[Any] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-study"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "FakeStudyModel":
        self.bound_tools = list(tools)
        return self.model_copy(update={"bound_tools": list(tools)})

    def _build_reply(self, messages: list[BaseMessage]) -> AIMessage:
        self.recorded_messages.append(list(messages))
        last_human_idx = max(
            (i for i, m in enumerate(messages) if isinstance(m, HumanMessage)),
            default=-1,
        )
        since_human = messages[last_human_idx + 1 :]
        has_tool_result = any(isinstance(m, ToolMessage) for m in since_human)
        if self.scripted_tool_calls and not has_tool_result:
            return AIMessage(
                content="Saving study artifacts.",
                tool_calls=list(self.scripted_tool_calls),
            )
        if has_tool_result:
            tool_msgs = [m for m in since_human if isinstance(m, ToolMessage)]
            return AIMessage(content=f"{self.reply_text} (tools={len(tool_msgs)})")
        return AIMessage(content=self.reply_text)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        msg = self._build_reply(messages)
        return ChatResult(generations=[ChatGeneration(message=msg)])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        msg = self._build_reply(messages)
        usage_metadata = getattr(msg, "usage_metadata", None)
        response_metadata = getattr(msg, "response_metadata", None)
        if msg.tool_calls:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content=msg.content,
                    tool_call_chunks=[
                        {
                            "name": tc["name"],
                            "args": json.dumps(tc["args"]),
                            "id": tc["id"],
                            "index": idx,
                        }
                        for idx, tc in enumerate(msg.tool_calls)
                    ],
                    usage_metadata=usage_metadata,
                    response_metadata=response_metadata,
                )
            )
        else:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content=msg.content,
                    usage_metadata=usage_metadata,
                    response_metadata=response_metadata,
                )
            )


class FakeSummaryModel(BaseChatModel):
    """Deterministic summary model capturing prompts and returning scripted responses."""

    responses: list[str] = Field(default_factory=list)
    default_response: str = "{}"
    fail: bool = False
    call_count: int = 0
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-summary"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.call_count += 1
        self.recorded_messages.append(list(messages))
        if self.fail:
            raise RuntimeError("boom from fake provider")
        text = self.responses.pop(0) if self.responses else self.default_response
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        result = await self._agenerate(messages, stop=stop, **kwargs)
        msg = result.generations[0].message
        yield ChatGenerationChunk(message=AIMessageChunk(content=msg.content))
