"""Dynamic multi-provider LangGraph chat runtime."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Annotated, Any, TypedDict

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode, tools_condition


class AgentState(TypedDict):
    """Shared checkpointed state for the workbench chat graph."""

    messages: Annotated[list[BaseMessage], add_messages]
    provider_id: str
    model_id: str
    session_id: str


ModelResolver = Callable[[str, str, str], BaseChatModel]


def build_chat_graph(
    checkpointer: BaseCheckpointSaver | None,
    *,
    model_resolver: ModelResolver | None = None,
    tools: Sequence[BaseTool] | None = None,
) -> CompiledStateGraph:
    """Build a compiled chat graph that resolves the LLM dynamically per node call."""
    tool_list = list(tools) if tools else []

    async def call_model(state: AgentState) -> dict[str, Any]:
        if model_resolver is None:
            raise RuntimeError("Model resolver is required to execute chat graph.")
        model = model_resolver(
            state["provider_id"],
            state["model_id"],
            state["session_id"],
        )
        runnable: Any = model
        if tool_list and hasattr(model, "bind_tools"):
            runnable = model.bind_tools(tool_list)
        response = await runnable.ainvoke(state["messages"])
        return {"messages": [response]}

    builder = StateGraph(AgentState)
    builder.add_node("model", call_model)
    builder.add_edge(START, "model")
    if tool_list:
        builder.add_node("tools", ToolNode(tool_list))
        builder.add_conditional_edges(
            "model",
            tools_condition,
            {"tools": "tools", END: END},
        )
        builder.add_edge("tools", "model")
    else:
        builder.add_edge("model", END)

    return builder.compile(checkpointer=checkpointer)
