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


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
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


def _seed_provider(client: TestClient) -> None:
    if client.get("/api/providers/openai").status_code == 404:
        resp = client.post(
            "/api/providers",
            json={
                "id": "openai",
                "name": "OpenAI",
                "kind": "openai",
                "api_key": "sk-test-visualize",
                "default_model": "gpt-4o-mini",
                "is_enabled": True,
            },
        )
        assert resp.status_code == 201, resp.text


def _seed_subject_curriculum(client: TestClient) -> None:
    resp = client.post(
        "/api/subjects",
        json={
            "id": "db",
            "title": "Databases",
            "description": "Database internals study track",
            "goal": {
                "purpose": "Backend engineering interviews",
                "urgency": "high",
                "target_depth": "deep",
                "coaching_profile": "direct and rigorous",
            },
            "milestones": [
                {
                    "id": "interview-ready",
                    "label": "Interview Ready",
                    "description": "Explain anomalies and trade-offs independently",
                    "default_level": 3,
                }
            ],
        },
    )
    assert resp.status_code == 201, resp.text
    t_resp = client.post(
        "/api/curriculum/topics",
        json={"id": "db.tx", "subject_id": "db", "title": "Transactions"},
    )
    assert t_resp.status_code == 201, t_resp.text
    st_resp = client.post(
        "/api/curriculum/subtopics",
        json={
            "id": "db.mvcc",
            "subject_id": "db",
            "topic_id": "db.tx",
            "title": "MVCC Isolation",
            "description": "Multi-version concurrency control and snapshot isolation.",
            "outcomes": {"interview_ready": "Explain MVCC visibility rules and write skew."},
        },
    )
    assert st_resp.status_code == 201, st_resp.text


def _seed_active_pack(db_path: Path) -> None:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT OR IGNORE INTO sources (id, authority_type, evidence_quality, status, title, url, created_at, updated_at)
                VALUES ('src-pg-docs', 'primary_documentation', 'primary', 'active', 'PostgreSQL MVCC Docs', 'https://www.postgresql.org/docs/current/mvcc.html', ?, ?)
                """,
                (now_iso, now_iso),
            )
            con.execute(
                """
                INSERT OR IGNORE INTO source_subjects (source_id, subject_id, position)
                VALUES ('src-pg-docs', 'db', 0)
                """
            )
            draft = {
                "pack_id": "db.db.mvcc.pack",
                "subtopic_id": "db.mvcc",
                "title": "MVCC Isolation",
                "version_scope": "PostgreSQL 16",
                "outcomes": {"interview_ready": "Explain MVCC visibility rules and write skew."},
                "sources": ["src-pg-docs"],
                "claims": [
                    {
                        "claim_id": "c1",
                        "statement": "MVCC keeps row versions with transaction IDs so readers do not block writers.",
                        "claim_type": "mechanism",
                        "source_ids": ["src-pg-docs"],
                        "locators": [{"source_id": "src-pg-docs", "section": "13.1"}],
                    }
                ],
                "misconceptions": [
                    {
                        "misconception": "Snapshot isolation prevents all serializability anomalies.",
                        "correction": "Snapshot isolation still permits write skew.",
                        "source_ids": ["src-pg-docs"],
                    }
                ],
            }
            commit_research_batch(con, "db", packs=[draft], author="test")


def _verifier_model() -> FakeArtifactModel:
    return FakeArtifactModel(
        reply_text=json.dumps(
            {
                "status": "verified",
                "note": "Grounded in the active Knowledge Pack.",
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
        assert tool_out["previous_state"]["title"] == "Old MVCC Visual"
        assert tool_out["previous_state"]["html_content"] == "<div>Old snapshot</div>"
        assert tool_out["current_state"]["artifact_id"] == existing_id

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


def test_learn_can_generate_and_reference_visual_artifacts_inline(temp_db_paths) -> None:
    app = create_app()
    current: dict[str, FakeArtifactModel] = {
        "model": FakeArtifactModel(
            scripted_tool_calls=[
                {
                    "id": "call-learn-vis",
                    "name": "generate_visual_artifact",
                    "args": _artifact_tool_args(
                        title="Learn MVCC Queue",
                        description="Inline visual generated during a learn turn.",
                    ),
                }
            ],
            reply_text="Added an inline MVCC visual.",
        )
    }
    _install_models(app, current)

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
        artifact = next(data for name, data in events if name == "artifact")
        assert artifact["artifact_id"].startswith("art-")
        assert artifact["kind"] == "visual_artifact"
        assert artifact["title"] == "Learn MVCC Queue"
        assert artifact["subtopic_id"] == "db.mvcc"

        stored = client.get(f"/api/visual-artifacts/{artifact['artifact_id']}").json()
        assert stored["description"] == "Inline visual generated during a learn turn."
        assert stored["subtopic_id"] == "db.mvcc"

        first_prompt = str(current["model"].recorded_messages[0][0].content)
        assert "generate_visual_artifact" in first_prompt
        assert "reference_visual_artifact" in first_prompt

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
        assert json.loads(tool_end_ref["output"])["action"] == "referenced"


def test_revise_can_generate_visual_artifact_inline(temp_db_paths) -> None:
    app = create_app()
    fake = FakeArtifactModel(
        scripted_tool_calls=[
            {
                "id": "call-revise-vis",
                "name": "generate_visual_artifact",
                "args": _artifact_tool_args(
                    title="Revision Snapshot Timeline",
                    description="Visual generated during a revise turn.",
                ),
            }
        ],
        reply_text="Let's use a snapshot timeline visual to revise.",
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
        assert "generate_visual_artifact" in revise_prompt
        assert "reference_visual_artifact" in revise_prompt
