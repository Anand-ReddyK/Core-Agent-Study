"""End-to-end HTTP SSE + Resume tests for the learn and revise LangGraph agents."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import closing
import json
from pathlib import Path
from typing import Any

import httpx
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
                "api_key": "sk-test-study",
                "default_model": "gpt-4o-mini",
                "is_enabled": True,
            },
        )
        assert resp.status_code == 201, resp.text


def _seed_subject_curriculum(
    client: TestClient,
    *,
    subject_id: str = "db",
    topic_id: str = "db.tx",
    subtopic_id: str = "db.mvcc",
    title: str = "Databases",
    topic_title: str = "Transactions",
    subtopic_title: str = "MVCC Isolation",
) -> None:
    resp = client.post(
        "/api/subjects",
        json={
            "id": subject_id,
            "title": title,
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
        json={"id": topic_id, "subject_id": subject_id, "title": topic_title},
    )
    assert t_resp.status_code == 201, t_resp.text
    st_resp = client.post(
        "/api/curriculum/subtopics",
        json={
            "id": subtopic_id,
            "subject_id": subject_id,
            "topic_id": topic_id,
            "title": subtopic_title,
            "description": "Multi-version concurrency control and snapshot isolation.",
            "outcomes": {"interview_ready": "Explain MVCC visibility rules and write skew."},
        },
    )
    assert st_resp.status_code == 201, st_resp.text


def _seed_active_pack(
    db_path: Path,
    *,
    subject_id: str = "db",
    topic_id: str = "db.tx",
    subtopic_id: str = "db.mvcc",
    claim_text: str = "MVCC keeps row versions with transaction IDs so readers do not block writers.",
    valid_until: str | None = None,
) -> None:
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
                VALUES ('src-pg-docs', ?, 0)
                """,
                (subject_id,),
            )
            draft = {
                "pack_id": f"{subject_id}.{subtopic_id}.pack",
                "subtopic_id": subtopic_id,
                "title": "MVCC Isolation",
                "version_scope": "PostgreSQL 16",
                "valid_until": valid_until,
                "outcomes": {"interview_ready": "Explain MVCC visibility rules and write skew."},
                "sources": ["src-pg-docs"],
                "claims": [
                    {
                        "claim_id": "c1",
                        "statement": claim_text,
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
            commit_research_batch(
                con,
                subject_id,
                packs=[draft],
                author="test",
            )


def test_learn_gates_missing_target_and_missing_pack_without_calling_llm(temp_db_paths) -> None:
    app = create_app()
    fake = FakeStudyModel()
    app.state.model_factory = lambda provider, model_id, session_id=None: fake

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)

        # Case 1: Session created with empty targets=[]
        s_empty = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": [],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert s_empty.status_code == 201, s_empty.text
        empty_id = s_empty.json()["id"]

        res_empty = client.post(
            "/api/chat/stream",
            json={"session_id": empty_id, "message": "Teach me something"},
        )
        assert res_empty.status_code == 200
        events_empty = _parse_sse(res_empty.text)
        tool_ends_empty = [d for ev, d in events_empty if ev == "tool:end"]
        assert any(
            isinstance(d.get("output"), dict) and d["output"].get("code") == "pack_missing"
            for d in tool_ends_empty
        )
        assert fake.recorded_messages == []
        tokens_empty = "".join(d.get("text", "") for ev, d in events_empty if ev == "token")
        assert "research" in tokens_empty.lower()

        # Case 2: Session targeting a subtopic whose Knowledge Pack is missing (created via non-learn, then switched?
        # No, create as research then DB-update or test with expired pack created before expiration).
        s_exp = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "research",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert s_exp.status_code == 201, s_exp.text
        exp_id = s_exp.json()["id"]
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute("UPDATE sessions SET mode = 'learn' WHERE id = ?", (exp_id,))

        res_missing = client.post(
            "/api/chat/stream",
            json={"session_id": exp_id, "message": "Teach me MVCC"},
        )
        assert res_missing.status_code == 200
        events_missing = _parse_sse(res_missing.text)
        tool_ends_missing = [d for ev, d in events_missing if ev == "tool:end"]
        assert any(
            isinstance(d.get("output"), dict) and d["output"].get("code") == "pack_missing"
            for d in tool_ends_missing
        )
        assert fake.recorded_messages == []
        tokens_missing = "".join(d.get("text", "") for ev, d in events_missing if ev == "token")
        assert "Transactions" in tokens_missing
        assert "research" in tokens_missing.lower()

        # Case 3: Expired active Knowledge Pack
        _seed_active_pack(temp_db_paths["workbench_db"], valid_until="2020-01-01T00:00:00+00:00")
        res_expired = client.post(
            "/api/chat/stream",
            json={"session_id": exp_id, "message": "Teach me MVCC again"},
        )
        assert res_expired.status_code == 200
        events_expired = _parse_sse(res_expired.text)
        tool_ends_expired = [d for ev, d in events_expired if ev == "tool:end"]
        assert any(
            isinstance(d.get("output"), dict) and d["output"].get("code") == "pack_missing"
            for d in tool_ends_expired
        )
        assert fake.recorded_messages == []


def test_learn_loads_topic_context_and_persists_study_tools_with_undo_metadata(temp_db_paths) -> None:
    app = create_app()
    fake = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-anchor-1",
                "name": "save_teaching_anchor",
                "args": {
                    "subtopic_id": "db.mvcc",
                    "title": "Library Checkout Ledger",
                    "scenario": "Two readers inspect last night's snapshot while an editor appends a new row.",
                    "explanation_hook": "Each reader sees the ledger edition stamped at their arrival time.",
                    "mental_model": "Immutable version chain filtered by transaction visibility window.",
                },
            },
            {
                "id": "call-note-1",
                "name": "upsert_note",
                "args": {
                    "subtopic_id": "db.mvcc",
                    "title": "MVCC Revised Note",
                    "content_markdown": "## Snapshot Rules\nUse xmin/xmax bounds.",
                },
            },
            {
                "id": "call-card-1",
                "name": "create_flashcard",
                "args": {
                    "subtopic_id": "db.mvcc",
                    "front": "Why does snapshot isolation allow write skew?",
                    "back": "Two transactions read overlapping snapshots and update disjoint rows.",
                },
            },
            {
                "id": "call-gloss-1",
                "name": "add_glossary_term",
                "args": {
                    "term": "Write Skew",
                    "definition": "Anomaly where two concurrent transactions read the same snapshot and violate a multi-row invariant by writing disjoint rows.",
                    "tier": "must-know",
                    "aliases": ["disjoint write anomaly"],
                    "avoid": [{"term": "dirty write", "why": "Dirty write overwrites uncommitted changes"}],
                    "subtopic_id": "db.mvcc",
                },
            },
        ]
    )
    app.state.model_factory = lambda provider, model_id, session_id=None: fake

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])

        # Seed existing note, anchor, summary, and glossary term so we verify TopicContext + update undo metadata
        client.put(
            "/api/subjects/db/notes/db.mvcc",
            json={"title": "Original MVCC Note", "content_markdown": "Initial draft."},
        )
        client.post(
            "/api/subjects/db/glossary/terms",
            json={
                "term": "Write Skew",
                "definition": "Old brief definition.",
                "tier": "recognise",
                "cluster": "Concurrency control",
                "ambiguity_note": "Not the same as lost update.",
                "aliases": ["old alias"],
                "avoid": [{"term": "dirty write", "why": "Dirty write overwrites uncommitted changes"}],
                "source_ids": ["src-pg-docs"],
                "used_in": ["db.mvcc"],
            },
        )
        client.post(
            "/api/subjects/db/teaching-anchors",
            json={
                "subtopic_id": "db.mvcc",
                "title": "Prior Time-Travel Photo",
                "scenario": "Taking a photo of the table at BEGIN.",
                "explanation_hook": "Reads inspect your photo.",
                "mental_model": "Frozen snapshot per transaction.",
            },
        )
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    INSERT INTO sessions (id, subject_id, mode, targets_json, status, started_at, created_at, updated_at)
                    VALUES ('sess-prev', 'db', 'learn', '["db.mvcc"]', 'closed', '2026-04-01T00:00:00Z', '2026-04-01T00:00:00Z', '2026-04-01T00:00:00Z')
                    """
                )
                con.execute(
                    """
                    INSERT INTO session_summaries (id, session_id, subject_id, subtopic_id, covered_json, understood_json, struggled_json, summary_text, created_at)
                    VALUES ('sum-prev', 'sess-prev', 'db', 'db.mvcc', '["snapshot reads"]', '["readers never block writers"]', '["write skew invariant"]', 'Struggled to distinguish write skew from lost update.', '2026-04-01T01:00:00Z')
                    """
                )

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
            json={"session_id": session_id, "message": "Teach me MVCC isolation"},
        )
        assert res.status_code == 200
        events = _parse_sse(res.text)

        # Prompt must contain deterministic Topic Context (pack, anchor, summary, note, glossary)
        assert fake.recorded_messages
        sys_prompt = str(fake.recorded_messages[0][0].content)
        assert "Backend engineering interviews" in sys_prompt
        assert "Interview Ready" in sys_prompt
        assert "MVCC keeps row versions with transaction IDs" in sys_prompt
        assert "Prior Time-Travel Photo" in sys_prompt
        assert "Struggled to distinguish write skew from lost update." in sys_prompt
        assert "Original MVCC Note" in sys_prompt
        assert "Old brief definition." in sys_prompt
        glossary_prompt = sys_prompt.split("### Subject Glossary", 1)[1]
        assert "[cluster: Concurrency control]" in glossary_prompt
        assert "[avoid: dirty write (Dirty write overwrites uncommitted changes)]" in glossary_prompt
        assert "[sources: src-pg-docs]" in glossary_prompt
        assert "[used in: db.mvcc]" in glossary_prompt
        assert "[ambiguity: Not the same as lost update.]" in glossary_prompt

        tool_ends = {d["name"]: json.loads(d["output"]) for ev, d in events if ev == "tool:end"}
        assert set(tool_ends) >= {
            "save_teaching_anchor",
            "upsert_note",
            "create_flashcard",
            "add_glossary_term",
        }

        # Teaching anchor created metadata + DB persistence
        anchor_out = tool_ends["save_teaching_anchor"]
        assert anchor_out["entity_type"] == "teaching_anchor"
        assert anchor_out["action"] == "created"
        assert anchor_out["previous_state"] is None
        assert anchor_out["subject_id"] == "db"
        assert anchor_out["subtopic_id"] == "db.mvcc"
        anchors = client.get("/api/subjects/db/teaching-anchors?subtopic_id=db.mvcc").json()
        assert any(a["id"] == anchor_out["entity_id"] and a["title"] == "Library Checkout Ledger" for a in anchors)

        # Note updated metadata captures previous_state
        note_out = tool_ends["upsert_note"]
        assert note_out["entity_type"] == "note"
        assert note_out["action"] == "updated"
        assert note_out["previous_state"] == {
            "title": "Original MVCC Note",
            "content_markdown": "Initial draft.",
        }
        assert note_out["current_state"]["title"] == "MVCC Revised Note"
        note_db = client.get("/api/subjects/db/notes/db.mvcc").json()
        assert note_db["title"] == "MVCC Revised Note"

        # Flashcard created metadata + DB persistence
        card_out = tool_ends["create_flashcard"]
        assert card_out["entity_type"] == "flashcard"
        assert card_out["action"] == "created"
        assert card_out["previous_state"] is None
        cards = client.get("/api/flashcards?subject_id=db&subtopic_id=db.mvcc").json()
        assert any(c["id"] == card_out["entity_id"] and c["interval_days"] == 1 and c["streak"] == 0 for c in cards)

        # Glossary term updated metadata captures previous_state including aliases
        gloss_out = tool_ends["add_glossary_term"]
        assert gloss_out["entity_type"] == "glossary_term"
        assert gloss_out["action"] == "updated"
        assert gloss_out["previous_state"]["definition"] == "Old brief definition."
        assert gloss_out["previous_state"]["tier"] == "recognise"
        assert gloss_out["previous_state"]["aliases"] == ["old alias"]
        gloss_db = client.get("/api/subjects/db/glossary").json()["terms"]
        ws = next(t for t in gloss_db if t["id"] == gloss_out["entity_id"])
        assert ws["tier"] == "must-know"
        assert ws["aliases"] == ["disjoint write anomaly"]
        assert ws["avoid"] == [{"term": "dirty write", "why": "Dirty write overwrites uncommitted changes"}]
        assert ws["cluster"] == "Concurrency control"
        assert ws["ambiguity_note"] == "Not the same as lost update."
        assert ws["introduced_subtopic_id"] == "db.mvcc"
        assert ws["introduced_session_id"] == session_id
        assert ws["introduced_timestamp"] is not None


def test_learn_record_assessment_pauses_via_interrupt_and_commits_on_resume(temp_db_paths) -> None:
    app = create_app()
    fake = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-assess-learn",
                "name": "record_assessment",
                "args": {
                    "subtopic_id": "db.mvcc",
                    "score": 2,
                    "context": "formative",
                    "kind": "application",
                    "independence": "independent",
                    "unseen_scenario": True,
                    "follow_up": "handled",
                    "hints": 0,
                    "answer_summary": "Explained row version chain correctly",
                    "rationale": "Proposed formative check during learn session",
                },
            }
        ]
    )
    app.state.model_factory = lambda provider, model_id, session_id=None: fake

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
        session_id = s_resp.json()["id"]

        res = client.post(
            "/api/chat/stream",
            json={"session_id": session_id, "message": "Check my understanding"},
        )
        assert res.status_code == 200
        events = _parse_sse(res.text)
        interrupts = [d for ev, d in events if ev == "interrupt"]
        assert len(interrupts) == 1
        payload = interrupts[0]["payload"]
        assert payload["type"] == "assessment_confirmation"
        assert payload["subtopic_id"] == "db.mvcc"
        assert payload["proposed"]["score"] == 2

        # Nothing committed before resume
        assert client.get("/api/subjects/db/evidence?subtopic_id=db.mvcc").json() == []

        # Resume with learner override score=3
        res2 = client.post(
            "/api/chat/resume",
            json={
                "session_id": session_id,
                "value": {"action": "confirm", "score": 3, "context": "interview"},
            },
        )
        assert res2.status_code == 200
        events2 = _parse_sse(res2.text)
        assert any(ev == "done" and d.get("interrupted") is False for ev, d in events2)

        evidence = client.get("/api/subjects/db/evidence?subtopic_id=db.mvcc").json()
        assert len(evidence) == 1
        assert evidence[0]["score"] == 3
        assert evidence[0]["context"] == "interview"


def test_learn_to_close_to_revise_preserves_anchor_and_summary_continuity(temp_db_paths) -> None:
    app = create_app()
    learn_model = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-anchor-cont",
                "name": "save_teaching_anchor",
                "args": {
                    "subtopic_id": "db.mvcc",
                    "title": "Museum Catalog Editions",
                    "scenario": "Curators append a new edition of the catalog without erasing older copies.",
                    "explanation_hook": "Every visitor carries the edition number issued at the ticket desk.",
                    "mental_model": "Append-only version list tagged with transaction snapshot IDs.",
                },
            }
        ],
        reply_text="We used the Museum Catalog Editions analogy for MVCC.",
    )
    revise_model = FakeStudyModel(
        reply_text="Let's revisit the Museum Catalog Editions analogy to sharpen write skew.",
    )
    current: dict[str, FakeStudyModel] = {"model": learn_model}
    app.state.model_factory = lambda provider, model_id, session_id=None: current["model"]

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])

        # Seed a due flashcard and open misconception to verify revise loads them
        client.post(
            "/api/flashcards",
            json={
                "subject_id": "db",
                "subtopic_id": "db.mvcc",
                "front": "What prevents write skew in Postgres?",
                "back": "SERIALIZABLE (SSI) or explicit SELECT ... FOR UPDATE / constraints.",
                "due_at": "2020-01-01T00:00:00Z",
            },
        )
        with closing(connect_db(temp_db_paths["workbench_db"])) as con:
            with con:
                con.execute(
                    """
                    INSERT INTO misconceptions (id, subject_id, subtopic_id, text, status, remediation, created_at, updated_at)
                    VALUES ('misc-1', 'db', 'db.mvcc', 'Assumed REPEATABLE READ eliminates write skew.', 'open', 'Compare SI vs SSI predicate locks.', '2026-04-01T00:00:00Z', '2026-04-01T00:00:00Z')
                    """
                )

        # 1. Learn session saves Teaching Anchor
        learn_sess = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()
        learn_res = client.post(
            "/api/chat/stream",
            json={"session_id": learn_sess["id"], "message": "Teach me MVCC with an analogy"},
        )
        assert learn_res.status_code == 200

        # 2. Close learn session -> persists Session Summary via #29 hook
        close_resp = client.post(f"/api/sessions/{learn_sess['id']}/close")
        assert close_resp.status_code == 200, close_resp.text
        summary_resp = client.get(f"/api/sessions/{learn_sess['id']}/summary")
        assert summary_resp.status_code == 200, summary_resp.text
        summary_text = summary_resp.json()["summary_text"]
        assert summary_text

        # 3. Subsequent revise session loads exact Teaching Anchor, Session Summary, due flashcard, and misconception
        current["model"] = revise_model
        revise_sess = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "revise",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()
        revise_res = client.post(
            "/api/chat/stream",
            json={"session_id": revise_sess["id"], "message": "Quick refresher on MVCC"},
        )
        assert revise_res.status_code == 200
        assert revise_model.recorded_messages
        revise_prompt = str(revise_model.recorded_messages[0][0].content)
        assert "reuse" in revise_prompt.lower()
        assert "Museum Catalog Editions" in revise_prompt
        assert "Every visitor carries the edition number issued at the ticket desk." in revise_prompt
        assert summary_text in revise_prompt
        assert "What prevents write skew in Postgres?" in revise_prompt
        assert "Assumed REPEATABLE READ eliminates write skew." in revise_prompt



def test_learn_and_revise_glossary_promotion_policy_and_session_provenance(
    temp_db_paths,
) -> None:
    app = create_app()
    learn_model = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-gloss-learn",
                "name": "add_glossary_term",
                "args": {
                    "term": "Snapshot Isolation",
                    "definition": "Transactions read from a consistent snapshot of committed data.",
                    "tier": "must-know",
                    "cluster": "Isolation levels",
                    "ambiguity_note": "Distinct from serializable isolation.",
                    "aliases": ["SI"],
                    "avoid": [
                        {
                            "term": "snapshot lock",
                            "why": "Snapshot isolation reads versions rather than taking locks.",
                        }
                    ],
                    "subtopic_id": "db.mvcc",
                },
            }
        ],
        reply_text="Nice—you demonstrated understanding, so I promoted Snapshot Isolation.",
    )
    revise_model = FakeStudyModel(
        scripted_tool_calls=[
            {
                "id": "call-gloss-revise",
                "name": "add_glossary_term",
                "args": {
                    "term": "Snapshot Isolation",
                    "definition": "Transactions read a consistent snapshot; first committer wins on write conflicts.",
                    "tier": "must-know",
                    "cluster": "Isolation levels",
                    "ambiguity_note": "Distinct from serializable isolation and from read committed.",
                    "subtopic_id": "db.mvcc",
                },
            }
        ],
        reply_text="You recalled it accurately, so I refined the existing term.",
    )
    current: dict[str, FakeStudyModel] = {"model": learn_model}
    app.state.model_factory = lambda provider, model_id, session_id=None: current["model"]

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])

        def assert_promotion_policy(model: FakeStudyModel, prompt: str) -> None:
            assert "plain, consistent wording first" in prompt
            assert "after the learner demonstrates understanding" in prompt
            assert "resolved check or synthesis" in prompt
            assert "evidenced assessment" in prompt
            assert "never promote a term on first mention" in prompt
            glossary_tool = next(t for t in model.bound_tools if t.name == "add_glossary_term")
            description = str(glossary_tool.description)
            assert "plain, consistent wording first" in description
            assert "after the learner demonstrates understanding" in description
            assert "resolved check or synthesis" in description
            assert "evidenced assessment" in description
            assert "never promote a term on first mention" in description

        learn_sess = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()
        learn_res = client.post(
            "/api/chat/stream",
            json={
                "session_id": learn_sess["id"],
                "message": "Because SI reads a snapshot, I can explain why write skew still happens.",
            },
        )
        assert learn_res.status_code == 200, learn_res.text
        learn_prompt = _tutor_prompt(learn_model, "learn")
        assert_promotion_policy(learn_model, learn_prompt)

        learn_events = _parse_sse(learn_res.text)
        learn_gloss = json.loads(
            next(d["output"] for ev, d in learn_events if ev == "tool:end" and d["name"] == "add_glossary_term")
        )
        assert learn_gloss["entity_type"] == "glossary_term"
        assert learn_gloss["action"] == "created"
        assert learn_gloss["subtopic_id"] == "db.mvcc"
        learn_state = learn_gloss["current_state"]
        assert learn_state["cluster"] == "Isolation levels"
        assert learn_state["ambiguity_note"] == "Distinct from serializable isolation."
        assert learn_state["introduced_subtopic_id"] == "db.mvcc"
        assert learn_state["introduced_session_id"] == learn_sess["id"]
        assert learn_state["introduced_timestamp"]
        introduced_timestamp = learn_state["introduced_timestamp"]

        terms = client.get("/api/subjects/db/glossary").json()["terms"]
        term = next(t for t in terms if t["id"] == learn_gloss["entity_id"])
        assert term["cluster"] == "Isolation levels"
        assert term["ambiguity_note"] == "Distinct from serializable isolation."
        assert term["introduced_subtopic_id"] == "db.mvcc"
        assert term["introduced_session_id"] == learn_sess["id"]
        assert term["introduced_timestamp"] == introduced_timestamp

        current["model"] = revise_model
        revise_sess = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "revise",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        ).json()
        revise_res = client.post(
            "/api/chat/stream",
            json={"session_id": revise_sess["id"], "message": "I can explain SI's first-committer-wins rule."},
        )
        assert revise_res.status_code == 200, revise_res.text
        revise_prompt = _tutor_prompt(revise_model, "revise")
        assert_promotion_policy(revise_model, revise_prompt)

        revise_events = _parse_sse(revise_res.text)
        revise_gloss = json.loads(
            next(d["output"] for ev, d in revise_events if ev == "tool:end" and d["name"] == "add_glossary_term")
        )
        assert revise_gloss["action"] == "updated"
        revise_state = revise_gloss["current_state"]
        assert revise_gloss["previous_state"]["cluster"] == "Isolation levels"
        assert revise_gloss["previous_state"]["introduced_session_id"] == learn_sess["id"]
        assert revise_state["definition"].startswith("Transactions read a consistent snapshot")
        assert revise_state["ambiguity_note"] == "Distinct from serializable isolation and from read committed."
        # Introduction provenance stays with the Session that first promoted the term.
        assert revise_state["introduced_subtopic_id"] == "db.mvcc"
        assert revise_state["introduced_session_id"] == learn_sess["id"]
        assert revise_state["introduced_timestamp"] == introduced_timestamp

        terms_after = client.get("/api/subjects/db/glossary").json()["terms"]
        term_after = next(t for t in terms_after if t["id"] == learn_gloss["entity_id"])
        assert term_after["definition"].startswith("Transactions read a consistent snapshot")
        assert term_after["introduced_subtopic_id"] == "db.mvcc"
        assert term_after["introduced_session_id"] == learn_sess["id"]
        assert term_after["introduced_timestamp"] == introduced_timestamp


def test_revise_surfaces_stale_pack_status_and_learn_stays_blocked(temp_db_paths) -> None:
    app = create_app()
    fake = FakeStudyModel(reply_text="Revision on stale material.")
    app.state.model_factory = lambda provider, model_id, session_id=None: fake

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"], valid_until="2020-01-01T00:00:00+00:00")

        readiness = client.get(
            "/api/subjects/db/readiness",
            params=[("mode", "learn"), ("target", "db.mvcc")],
        ).json()
        assert readiness["ready"] is False
        assert readiness["code"] == "pack_missing"

        detail = client.get("/api/subjects/db/knowledge-packs/db.mvcc")
        assert detail.status_code == 200
        assert detail.json()["status"] == "stale"
        assert detail.json()["stale"] is True

        revise_sess = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "revise",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert revise_sess.status_code == 201, revise_sess.text
        stream = client.post(
            "/api/chat/stream",
            json={"session_id": revise_sess.json()["id"], "message": "Quick refresher on MVCC"},
        )
        assert stream.status_code == 200, stream.text
        assert fake.recorded_messages
        revise_prompt = str(fake.recorded_messages[0][0].content)
        assert "knowledg" in revise_prompt.lower()
        assert "stale" in revise_prompt.lower()
        assert "expired" in revise_prompt.lower()
        assert "db.mvcc" in revise_prompt


def test_approved_pack_learn_readiness_and_stream_work_offline_without_network(temp_db_paths) -> None:
    calls: list[str] = []

    def fail_network(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        raise AssertionError(f"Unexpected network request: {request.url}")

    app = create_app()
    fake = FakeStudyModel(reply_text="Grounded online-free lesson.")
    app.state.model_factory = lambda provider, model_id, session_id=None: fake
    app.state.http_transport = httpx.MockTransport(fail_network)

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        # No search credentials configured; approved pack must remain sufficient offline.
        assert client.delete("/api/settings/search").status_code == 200

        readiness = client.get(
            "/api/subjects/db/readiness",
            params=[("mode", "learn"), ("target", "db.mvcc")],
        )
        assert readiness.status_code == 200
        assert readiness.json()["ready"] is True

        sess = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert sess.status_code == 201, sess.text
        stream = client.post(
            "/api/chat/stream",
            json={"session_id": sess.json()["id"], "message": "Teach me MVCC"},
        )
        assert stream.status_code == 200, stream.text
        assert fake.recorded_messages
        assert "MVCC keeps row versions" in str(fake.recorded_messages[0][0].content)
        assert calls == []


def _tutor_prompt(fake: FakeStudyModel, role: str) -> str:
    for messages in fake.recorded_messages:
        first = str(messages[0].content) if messages else ""
        if f"You are the `{role}`" in first:
            return first
    raise AssertionError(f"No recorded {role} prompt found")


def test_learn_and_revise_share_teaching_plan_budget_continuation_and_heading_policy(
    temp_db_paths,
) -> None:
    app = create_app()
    fake = FakeStudyModel(reply_text="Chunk one.\n[[continue]]")
    app.state.model_factory = lambda provider, model_id, session_id=None: fake

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])

        learn_sess = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert learn_sess.status_code == 201, learn_sess.text
        learn_stream = client.post(
            "/api/chat/stream",
            json={"session_id": learn_sess.json()["id"], "message": "Teach me MVCC"},
        )
        assert learn_stream.status_code == 200, learn_stream.text
        learn_prompt = _tutor_prompt(fake, "learn")

        revise_sess = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "revise",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert revise_sess.status_code == 201, revise_sess.text
        revise_stream = client.post(
            "/api/chat/stream",
            json={"session_id": revise_sess.json()["id"], "message": "Refresher on MVCC"},
        )
        assert revise_stream.status_code == 200, revise_stream.text
        revise_prompt = _tutor_prompt(fake, "revise")

        for prompt in (learn_prompt, revise_prompt):
            assert "Compact Teaching Plan" in prompt
            assert "150–250 words" in prompt
            assert "up to 350 words" in prompt
            assert "meaningful breakpoint" in prompt.lower()
            assert "mid-sentence" in prompt.lower()
            assert "[[continue]]" in prompt
            assert "**Continue**" in prompt
            assert "own line" in prompt.lower()


def test_teaching_pacing_prompt_reads_shared_response_policy_overrides(
    temp_db_paths, monkeypatch
) -> None:
    from app.policy import DEFAULT_RESPONSE_POLICY

    monkeypatch.setitem(DEFAULT_RESPONSE_POLICY["ordinary_answer"], "min_words", 120)
    monkeypatch.setitem(DEFAULT_RESPONSE_POLICY["ordinary_answer"], "max_words", 210)
    monkeypatch.setitem(DEFAULT_RESPONSE_POLICY["worked_example"], "max_words", 420)

    app = create_app()
    fake = FakeStudyModel(reply_text="Chunk one.")
    app.state.model_factory = lambda provider, model_id, session_id=None: fake

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        sess = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert sess.status_code == 201, sess.text
        stream = client.post(
            "/api/chat/stream",
            json={"session_id": sess.json()["id"], "message": "Teach me MVCC"},
        )
        assert stream.status_code == 200, stream.text
        prompt = _tutor_prompt(fake, "learn")
        assert "120–210 words" in prompt
        assert "up to 420 words" in prompt


def test_continue_advances_through_normal_turn_path_without_clipping_streamed_reply(
    temp_db_paths,
) -> None:
    long_reply = (
        " ".join(f"word{i}" for i in range(420))
        + " This is the complete final sentence at a meaningful breakpoint.\n[[continue]]"
    )
    second_reply = "Second chunk continues from the breakpoint without repeating chunk one."
    app = create_app()
    fake = FakeStudyModel(reply_text=long_reply)
    app.state.model_factory = lambda provider, model_id, session_id=None: fake

    with TestClient(app) as client:
        _seed_provider(client)
        _seed_subject_curriculum(client)
        _seed_active_pack(temp_db_paths["workbench_db"])
        sess = client.post(
            "/api/sessions",
            json={
                "subject_id": "db",
                "mode": "learn",
                "targets": ["db.mvcc"],
                "provider_id": "openai",
                "model_id": "gpt-4o-mini",
            },
        )
        assert sess.status_code == 201, sess.text
        sid = sess.json()["id"]

        opener = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "opener": True},
        )
        assert opener.status_code == 200, opener.text
        opener_events = _parse_sse(opener.text)
        streamed = "".join(
            d.get("text", "") for name, d in opener_events if name == "token"
        )
        assert streamed == long_reply
        final_turn = next(d for name, d in opener_events if name == "final")["turn"]
        assert final_turn["content"] == long_reply

        stored = client.get(f"/api/sessions/{sid}/turns").json()["turns"]
        assert len(stored) == 1
        assert stored[0]["content"] == long_reply
        assert len(long_reply.split()) > 350

        fake.reply_text = second_reply
        follow_up = client.post(
            "/api/chat/stream",
            json={"session_id": sid, "message": "Continue"},
        )
        assert follow_up.status_code == 200, follow_up.text
        follow_events = _parse_sse(follow_up.text)
        follow_final = next(d for name, d in follow_events if name == "final")["turn"]
        assert follow_final["content"] == second_reply

        turns_after = client.get(f"/api/sessions/{sid}/turns").json()["turns"]
        assert [turn["role"] for turn in turns_after] == [
            "assistant",
            "user",
            "assistant",
        ]
        assert turns_after[0]["content"] == long_reply
        assert turns_after[1]["content"] == "Continue"
        assert turns_after[2]["content"] == second_reply

        # The normal turn path carries the prior assistant chunk and the Continue message.
        continue_calls = [
            messages
            for messages in fake.recorded_messages
            if messages and "You are the `learn`" in str(messages[0].content)
            and any(isinstance(m, HumanMessage) and m.content == "Continue" for m in messages)
        ]
        assert continue_calls, "Continue should invoke the normal learn turn path"
        prior_assistant = [
            m for m in continue_calls[-1] if isinstance(m, AIMessage)
        ]
        assert prior_assistant
        assert prior_assistant[0].content == long_reply
