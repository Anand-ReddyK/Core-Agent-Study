"""Prompt rendering regression tests for Mission and glossary blocks."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.main import create_app
from spec5_support import (
    seed_active_pack,
    seed_provider,
    seed_subject_curriculum,
)

MODES = ("learn", "revise", "visualize")

GLOSSARY_PROMPT_LINE = (
    "- Write Skew [cluster: Isolation levels] [aliases: disjoint write anomaly] "
    "[avoid: dirty write (Dirty write overwrites uncommitted changes)] "
    "[sources: src-pg-docs] [used in: db.mvcc] "
    "[ambiguity: Not the same as lost update.]: "
    "Two transactions read a snapshot and write disjoint rows."
)

DEFINED_MISSION = {
    "why": "Design reliable transactional storage",
    "success_looks_like": ["Explain MVCC isolation and write skew"],
    "constraints": ["Study 30 minutes on weekdays"],
    "out_of_scope": ["Distributed consensus internals"],
}


class PromptCapturingModel(BaseChatModel):
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "prompt-capturing"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "PromptCapturingModel":
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.recorded_messages.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="Acknowledged."))])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        self.recorded_messages.append(list(messages))
        yield ChatGenerationChunk(message=AIMessageChunk(content="Acknowledged."))


def _apply_mission(client: TestClient, mission: dict[str, Any] | None) -> None:
    if mission is not None:
        resp = client.patch(
            "/api/subjects/db/mission",
            json={"mission": mission, "confirm": True},
        )
    else:
        resp = client.patch(
            "/api/subjects/db",
            json={
                "goal": {
                    "why": "",
                    "purpose": "",
                    "success_looks_like": [],
                    "constraints": [],
                    "out_of_scope": [],
                    "urgency": "high",
                    "target_depth": "deep",
                },
                "confirm_mission_change": True,
            },
        )
    assert resp.status_code == 200, resp.text


def _seed_glossary(client: TestClient) -> None:
    resp = client.post(
        "/api/subjects/db/glossary/terms",
        json={
            "term": "Write Skew",
            "definition": "Two transactions read a snapshot and write disjoint rows.",
            "tier": "must-know",
            "cluster": "Isolation levels",
            "ambiguity_note": "Not the same as lost update.",
            "aliases": ["disjoint write anomaly"],
            "avoid": [
                {
                    "term": "dirty write",
                    "why": "Dirty write overwrites uncommitted changes",
                }
            ],
            "source_ids": ["src-pg-docs"],
            "used_in": ["db.mvcc"],
        },
    )
    assert resp.status_code == 201, resp.text


def _capture_prompt(
    temp_db_paths: dict[str, Path],
    mode: str,
    *,
    mission: dict[str, Any] | None,
) -> str:
    app = create_app()
    model = PromptCapturingModel()
    app.state.model_factory = lambda provider, model_id, session_id=None: model

    with TestClient(app) as client:
        seed_provider(client)
        seed_subject_curriculum(client)
        # The pack fingerprints the subject curriculum, so record Mission first.
        _apply_mission(client, mission)
        seed_active_pack(temp_db_paths["workbench_db"])
        _seed_glossary(client)

        session_resp = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": mode,
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert session_resp.status_code == 201, session_resp.text
        session_id = session_resp.json()["id"]

        resp = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Explain snapshot isolation."},
        )
        assert resp.status_code == 200, resp.text

    for messages in model.recorded_messages:
        if messages and isinstance(messages[0], SystemMessage):
            return str(messages[0].content)
    raise AssertionError("No captured system prompt found")


@pytest.mark.parametrize("mode", MODES)
def test_captured_agent_prompt_renders_defined_mission_once_and_preserves_glossary(
    temp_db_paths: dict[str, Path],
    mode: str,
) -> None:
    prompt = _capture_prompt(temp_db_paths, mode, mission=DEFINED_MISSION)

    assert prompt.count("# Mission") == 1
    assert prompt.count("## Why") == 1
    assert prompt.count("## Success looks like") == 1
    assert prompt.count("## Constraints") == 1
    assert prompt.count("## Out of scope") == 1
    assert prompt.count("- Explain MVCC isolation and write skew") == 1
    assert GLOSSARY_PROMPT_LINE in prompt


@pytest.mark.parametrize("mode", MODES)
def test_captured_agent_prompt_omits_empty_mission_and_preserves_glossary(
    temp_db_paths: dict[str, Path],
    mode: str,
) -> None:
    prompt = _capture_prompt(temp_db_paths, mode, mission=None)

    assert "# Mission" not in prompt
    assert "Not yet recorded" not in prompt
    assert "None recorded" not in prompt
    assert "Goal: {" not in prompt
    assert GLOSSARY_PROMPT_LINE in prompt
