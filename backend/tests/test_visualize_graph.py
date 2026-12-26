"""End-to-end HTTP/SSE tests for the dedicated visualize LangGraph agent."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import closing
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.db import connect_db, utc_now_iso
from app.domain.knowledge_packs import commit_research_batch
from app.main import create_app
from spec5_support import (
    parse_sse as _parse_sse,
    seed_active_pack as _seed_active_pack,
    seed_provider as _seed_provider,
    seed_subject_curriculum as _seed_subject_curriculum,
)


class FakeArtifactModel(BaseChatModel):
    """Deterministic fake that runs scripted tools once, then summarizes the result."""

    scripted_tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    reply_text: str = "Created the visual artifact."
    recorded_messages: list[list[BaseMessage]] = Field(default_factory=list)
    bound_tools: list[Any] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "fake-artifact"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "FakeArtifactModel":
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
                content="",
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
        if msg.tool_calls:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": tc["name"],
                            "args": json.dumps(tc["args"]),
                            "id": tc["id"],
                            "index": idx,
                        }
                        for idx, tc in enumerate(msg.tool_calls)
                    ],
                )
            )
        else:
            yield ChatGenerationChunk(message=AIMessageChunk(content=msg.content))


def _verifier_model() -> FakeArtifactModel:
    return FakeArtifactModel(
        reply_text=json.dumps(
            {
                "status": "verified",
                "note": "Grounded in the current source material.",
                "claim_id": "c1",
                "source_ids": ["src-pg-docs"],
                "locator": None,
                "pointer": None,
            }
        )
    )


def _install_models(app, current: dict[str, FakeArtifactModel]) -> None:
    def factory(provider: Any, model_id: str, session_id: str | None = None) -> BaseChatModel:
        if session_id and session_id.endswith(":verification"):
            return _verifier_model()
        return current["model"]

    app.state.model_factory = factory


def _artifact_tool_args(**overrides: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "title": "MVCC Snapshot Visibility Walkthrough",
        "description": "Step through row versions visible to two concurrent transactions.",
        "html_content": (
            '<div id="stage"><button id="next">Next step</button>'
            '<p id="status">Snapshot sees xmin=10</p></div>'
        ),
        "css_content": "#stage { padding: 12px; } #status { font-weight: 700; }",
        "js_content": (
            "const status = document.getElementById('status');"
            "document.getElementById('next').addEventListener('click', () => {"
            "status.textContent = 'Committed version becomes visible'; });"
        ),
        "shared_css_tokens_enabled": True,
    }
    args.update(overrides)
    return args


def test_visualize_standalone_persists_artifact_and_emits_artifact_sse(temp_db_paths) -> None:
    app = create_app()
    fake = FakeArtifactModel(
        scripted_tool_calls=[
            {
                "id": "call-vis-1",
                "name": "generate_visual_artifact",
                "args": _artifact_tool_args(),
            }
        ],
        reply_text="Created the MVCC snapshot walkthrough.",
    )
    _install_models(app, {"model": fake})

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])

        s_resp = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "visualize",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert s_resp.status_code == 201, s_resp.text
        session_id = s_resp.json()["id"]

        res = client.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": "Visualize MVCC snapshot visibility as a step-through.",
            },
        )
        assert res.status_code == 200, res.text
        events = _parse_sse(res.text)
        names = [name for name, _ in events]
        assert "tool:start" in names
        assert "tool:end" in names
        assert "artifact" in names
        assert names.index("tool:end") < names.index("artifact") < names.index("final")

        tool_end = next(
            data
            for name, data in events
            if name == "tool:end" and data.get("name") == "generate_visual_artifact"
        )
        assert tool_end["status"] == "ok"
        tool_out = json.loads(tool_end["output"])
        assert tool_out["action"] == "created"
        assert tool_out["entity_type"] == "visual_artifact"

        artifact = next(data for name, data in events if name == "artifact")
        assert artifact["artifact_id"].startswith("art-")
        assert artifact["kind"] == "visual_artifact"
        assert artifact["title"] == "MVCC Snapshot Visibility Walkthrough"
        assert artifact["description"] == (
            "Step through row versions visible to two concurrent transactions."
        )
        assert artifact["html_content"] == _artifact_tool_args()["html_content"]
        assert artifact["css_content"] == _artifact_tool_args()["css_content"]
        assert artifact["js_content"] == _artifact_tool_args()["js_content"]
        assert artifact["shared_css_tokens_enabled"] is True
        assert artifact["subject_id"] == "db"
        assert artifact["subtopic_id"] == "db.mvcc"

        stored = client.get(f"/api/visual-artifacts/{artifact['artifact_id']}")
        assert stored.status_code == 200, stored.text
        assert stored.json()["description"] == artifact["description"]
        assert stored.json()["html_content"] == artifact["html_content"]

        listed = client.get("/api/subjects/db/visual-artifacts?subtopic_id=db.mvcc")
        assert listed.status_code == 200, listed.text
        assert [item["artifact_id"] for item in listed.json()] == [artifact["artifact_id"]]

        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assert len(turns) == 2
        assert "Created the MVCC snapshot walkthrough." in turns[1]["content"]
        persisted_artifacts = turns[1]["metadata"]["artifacts"]
        assert persisted_artifacts[0]["artifact_id"] == artifact["artifact_id"]
        assert persisted_artifacts[0]["kind"] == "visual_artifact"
        assert persisted_artifacts[0]["description"] == artifact["description"]
        assert persisted_artifacts[0]["html_content"] == artifact["html_content"]
        assert persisted_artifacts[0]["css_content"] == artifact["css_content"]
        assert persisted_artifacts[0]["js_content"] == artifact["js_content"]

        sys_prompt = str(fake.recorded_messages[0][0].content)
        assert "MVCC keeps row versions with transaction IDs" in sys_prompt
        assert "self-contained" in sys_prompt.lower()
        assert "no external" in sys_prompt.lower()
        assert "generate_visual_artifact" in sys_prompt


def test_visualize_update_existing_artifact_preserves_id_and_previous_state(
    temp_db_paths,
) -> None:
    app = create_app()
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])

        created = client.post(
            "/api/subjects/db/visual-artifacts",
            json={
                "title": "Old MVCC Visual",
                "description": "Initial static view.",
                "subtopic_id": "db.mvcc",
                "html_content": "<div>Old snapshot</div>",
                "css_content": "",
                "js_content": "",
                "shared_css_tokens_enabled": True,
            },
        )
        assert created.status_code == 201, created.text
        existing = created.json()
        existing_id = existing["artifact_id"]

        fake = FakeArtifactModel(
            scripted_tool_calls=[
                {
                    "id": "call-vis-update",
                    "name": "generate_visual_artifact",
                    "args": _artifact_tool_args(
                        artifact_id=existing_id,
                        title="Updated MVCC Visual",
                        description="Interactive snapshot update.",
                        html_content="<div id='updated'>Updated snapshot</div>",
                        shared_css_tokens_enabled=False,
                    ),
                }
            ],
            reply_text="Updated the existing MVCC visual.",
        )
        _install_models(app, {"model": fake})

        s_resp = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "visualize",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert s_resp.status_code == 201, s_resp.text
        session_id = s_resp.json()["id"]

        res = client.post(
            "/api/chat/stream",
            json={
                "session_id": session_id,
                "message": "Make the existing MVCC view interactive.",
                "artifact_id": existing_id,
            },
        )
        assert res.status_code == 200, res.text
        events = _parse_sse(res.text)
        artifact = next(data for name, data in events if name == "artifact")
        assert artifact["artifact_id"] == existing_id
        assert artifact["title"] == "Updated MVCC Visual"
        assert artifact["description"] == "Interactive snapshot update."
        assert artifact["html_content"] == "<div id='updated'>Updated snapshot</div>"
        assert artifact["shared_css_tokens_enabled"] is False

        tool_end = next(
            data
            for name, data in events
            if name == "tool:end" and data.get("name") == "generate_visual_artifact"
        )
        tool_out = json.loads(tool_end["output"])
        assert tool_out["action"] == "updated"
        assert tool_out["artifact_id"] == existing_id
        assert tool_out["html_content"] == "<div id='updated'>Updated snapshot</div>"
        assert "previous_state" not in tool_out
        assert "current_state" not in tool_out
        assert "content" not in tool_out

        listed = client.get("/api/subjects/db/visual-artifacts").json()
        assert len(listed) == 1
        updated = listed[0]
        assert updated["artifact_id"] == existing_id
        assert updated["title"] == "Updated MVCC Visual"
        assert updated["description"] == "Interactive snapshot update."
        assert updated["html_content"] == "<div id='updated'>Updated snapshot</div>"
        assert updated["shared_css_tokens_enabled"] is False
        assert updated["subject_id"] == "db"
        assert updated["subtopic_id"] == "db.mvcc"

        sys_prompt = str(fake.recorded_messages[0][0].content)
        assert existing_id in sys_prompt
        assert "Old MVCC Visual" in sys_prompt
        assert "get_visual_artifact" in sys_prompt
        assert "<div>Old snapshot</div>" not in sys_prompt


def test_learn_can_generate_and_reference_visual_artifacts_inline(temp_db_paths) -> None:
    app = create_app()
    inner_visual = FakeArtifactModel(
        scripted_tool_calls=[
            {
                "id": "call-learn-inner-vis",
                "name": "generate_visual_artifact",
                "args": _artifact_tool_args(
                    title="Learn MVCC Queue",
                    description="Inline visual generated during a learn turn.",
                ),
            }
        ],
        reply_text="Created the inline MVCC visual.",
    )
    current: dict[str, FakeArtifactModel] = {
        "model": FakeArtifactModel(
            scripted_tool_calls=[
                {
                    "id": "call-learn-vis",
                    "name": "visualize",
                    "args": {
                        "concept": "Create a step-through MVCC queue visual for the lesson.",
                        "subtopic_id": "db.mvcc",
                    },
                }
            ],
            reply_text="Added an inline MVCC visual.",
        )
    }

    def learn_model_factory(provider, model_id, *, session_id=None):
        if session_id and str(session_id).endswith(":verification"):
            return _verifier_model()
        if session_id and str(session_id).endswith(":visualize"):
            return inner_visual
        return current["model"]

    app.state.model_factory = learn_model_factory

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])

        s_resp = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert s_resp.status_code == 201, s_resp.text
        session_id = s_resp.json()["id"]

        res = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Teach MVCC with a visual"},
        )
        assert res.status_code == 200, res.text
        events = _parse_sse(res.text)
        tool_end = next(
            data
            for name, data in events
            if name == "tool:end" and data.get("name") == "visualize"
        )
        tool_out = json.loads(tool_end["output"])
        assert tool_out["action"] == "created"
        assert tool_out["artifact_id"].startswith("art-")
        artifact = next(data for name, data in events if name == "artifact")
        assert [name for name, _ in events].count("artifact") == 1
        assert artifact["artifact_id"] == tool_out["artifact_id"]
        assert artifact["kind"] == "visual_artifact"
        assert artifact["title"] == "Learn MVCC Queue"
        assert artifact["subtopic_id"] == "db.mvcc"

        stored = client.get(f"/api/visual-artifacts/{artifact['artifact_id']}").json()
        assert stored["description"] == "Inline visual generated during a learn turn."
        assert stored["subtopic_id"] == "db.mvcc"

        first_prompt = str(current["model"].recorded_messages[0][0].content)
        assert "`visualize`" in first_prompt
        assert "reference_visual_artifact" in first_prompt
        assert "generate_visual_artifact" not in first_prompt
        inner_prompt = str(inner_visual.recorded_messages[0][0].content)
        assert "You are the `visualize` agent" in inner_prompt
        assert "MVCC keeps row versions with transaction IDs" in inner_prompt

        # Next learn turn references the existing visual by ID instead of duplicating it.
        current["model"] = FakeArtifactModel(
            scripted_tool_calls=[
                {
                    "id": "call-learn-ref",
                    "name": "reference_visual_artifact",
                    "args": {"artifact_id": artifact["artifact_id"]},
                }
            ],
            reply_text="Here is that visual again.",
        )
        res2 = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Show that diagram again"},
        )
        assert res2.status_code == 200, res2.text
        events2 = _parse_sse(res2.text)
        artifact2 = next(data for name, data in events2 if name == "artifact")
        assert artifact2["artifact_id"] == artifact["artifact_id"]
        assert artifact2["html_content"] == artifact["html_content"]
        stored_list = client.get("/api/subjects/db/visual-artifacts").json()
        assert len(stored_list) == 1
        tool_end_ref = next(
            data
            for name, data in events2
            if name == "tool:end" and data.get("name") == "reference_visual_artifact"
        )
        tool_out_ref = json.loads(tool_end_ref["output"])
        assert tool_out_ref["action"] == "referenced"
        assert "content" not in tool_out_ref
        assert "current_state" not in tool_out_ref


def test_revise_can_generate_visual_artifact_inline(temp_db_paths) -> None:
    app = create_app()
    inner_visual = FakeArtifactModel(
        scripted_tool_calls=[
            {
                "id": "call-revise-inner-vis",
                "name": "generate_visual_artifact",
                "args": _artifact_tool_args(
                    title="Revision Snapshot Timeline",
                    description="Visual generated during a revise turn.",
                ),
            }
        ],
        reply_text="Created the revision timeline.",
    )
    fake = FakeArtifactModel(
        scripted_tool_calls=[
            {
                "id": "call-revise-vis",
                "name": "visualize",
                "args": {
                    "concept": "Revision snapshot timeline visual for MVCC.",
                    "subtopic_id": "db.mvcc",
                },
            }
        ],
        reply_text="Let's use a snapshot timeline visual to revise.",
    )

    def revise_model_factory(provider, model_id, *, session_id=None):
        if session_id and str(session_id).endswith(":verification"):
            return _verifier_model()
        if session_id and str(session_id).endswith(":visualize"):
            return inner_visual
        return fake

    app.state.model_factory = revise_model_factory

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])

        s_resp = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "revise",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert s_resp.status_code == 201, s_resp.text
        session_id = s_resp.json()["id"]

        res = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Revise MVCC with a timeline visual"},
        )
        assert res.status_code == 200, res.text
        events = _parse_sse(res.text)
        artifact = next(data for name, data in events if name == "artifact")
        assert artifact["kind"] == "visual_artifact"
        assert artifact["title"] == "Revision Snapshot Timeline"
        assert artifact["description"] == "Visual generated during a revise turn."
        stored = client.get(f"/api/visual-artifacts/{artifact['artifact_id']}")
        assert stored.status_code == 200
        assert stored.json()["subtopic_id"] == "db.mvcc"
        revise_prompt = str(fake.recorded_messages[0][0].content)
        assert "`visualize`" in revise_prompt
        assert "reference_visual_artifact" in revise_prompt
        assert "You are the `visualize` agent" in str(
            inner_visual.recorded_messages[0][0].content
        )


def test_visualize_multi_target_defaults_new_artifact_to_first_active_subtopic(
    temp_db_paths,
) -> None:
    app = create_app()
    fake = FakeArtifactModel(
        scripted_tool_calls=[
            {
                "id": "call-vis-multi",
                "name": "generate_visual_artifact",
                "args": _artifact_tool_args(
                    title="Multi-target visual",
                    description="Should attach to the first active target.",
                ),
            }
        ],
        reply_text="Created the multi-target visual.",
    )
    _install_models(app, {"model": fake})
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "visualize",
                "targets": ["db.mvcc", "db.other"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]
        res = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Show a multi-target visual"},
        )
        assert res.status_code == 200, res.text
        events = _parse_sse(res.text)
        artifact = next(data for name, data in events if name == "artifact")
        assert artifact["subtopic_id"] == "db.mvcc"
        stored = client.get(f"/api/visual-artifacts/{artifact['artifact_id']}").json()
        assert stored["subtopic_id"] == "db.mvcc"


def test_visualize_requires_subtopic_when_no_target_and_reports_error(
    temp_db_paths,
) -> None:
    app = create_app()
    fake = FakeArtifactModel(
        scripted_tool_calls=[
            {
                "id": "call-vis-none",
                "name": "generate_visual_artifact",
                "args": _artifact_tool_args(title="Unscoped visual"),
            }
        ],
        reply_text="Could not create an unscoped visual.",
    )
    _install_models(app, {"model": fake})
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "visualize",
                "targets": [],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]
        res = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Show a visual without targets"},
        )
        assert res.status_code == 200, res.text
        events = _parse_sse(res.text)
        assert not any(name == "artifact" for name, _ in events)
        tool_end = next(
            data
            for name, data in events
            if name == "tool:end" and data.get("name") == "generate_visual_artifact"
        )
        assert "subtopic_id is required" in json.loads(tool_end["output"])["error"]
        assert client.get("/api/subjects/db/visual-artifacts").json() == []


def test_two_visual_tool_calls_for_same_artifact_deduplicate_persisted_metadata(
    temp_db_paths,
) -> None:
    app = create_app()
    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        existing = client.post(
            "/api/subjects/db/visual-artifacts",
            json={
                "title": "Initial Trace",
                "description": "Initial.",
                "subtopic_id": "db.mvcc",
                "html_content": "<div>Initial</div>",
            },
        ).json()
        update_args = _artifact_tool_args(artifact_id=existing["artifact_id"])
        fake = FakeArtifactModel(
            scripted_tool_calls=[
                {
                    "id": "call-dup-1",
                    "name": "generate_visual_artifact",
                    "args": update_args,
                },
                {
                    "id": "call-dup-2",
                    "name": "generate_visual_artifact",
                    "args": update_args,
                },
            ],
            reply_text="Updated the trace twice.",
        )
        _install_models(app, {"model": fake})
        session_id = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "visualize",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()["id"]
        res = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Update the trace"},
        )
        assert res.status_code == 200, res.text
        turns = client.get(f"/api/sessions/{session_id}/turns").json()["turns"]
        assistant = turns[-1]
        persisted_ids = [
            item["artifact_id"] for item in assistant["metadata"]["artifacts"]
        ]
        assert persisted_ids == [existing["artifact_id"]]
