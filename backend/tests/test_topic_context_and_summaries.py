"""Tests for deterministic Topic Context loading, Teaching Anchors/Summaries API, and post-session summary generation."""

from __future__ import annotations

import ast
from collections.abc import AsyncIterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import Field

from app.db import connect_db, dump_json, init_db
from app.domain.knowledge_packs import commit_research_batch
from app.main import create_app


def _seed_subject_curriculum(
    db_path: Path,
    *,
    subject_id: str = "cn",
    topic_id: str = "cn.transport",
    subtopic_id: str = "cn.transport.tcp",
    prereq_id: str = "cn.foundations.layers",
) -> None:
    now = "2026-12-20T10:00:00Z"
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO subjects (id, title, description, order_index, goal_json, cadence_json, milestones_json, created_at, updated_at)
                VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?)
                """,
                (
                    subject_id,
                    "Computer Networks",
                    "Core networking",
                    dump_json({"why": "Backend interviews", "urgency": "high", "target_depth": "interview_ready"}),
                    dump_json({"sessions_per_week": 4, "minutes_per_session": 45}),
                    dump_json([{"name": "core_ready", "target_mastery": 3.0}]),
                    now,
                    now,
                ),
            )
            con.execute(
                "INSERT INTO topics (id, subject_id, title, description, order_index, created_at, updated_at) VALUES (?, ?, ?, ?, 0, ?, ?)",
                ("cn.foundations", subject_id, "Foundations", "Layering basics", now, now),
            )
            con.execute(
                "INSERT INTO topics (id, subject_id, title, description, order_index, created_at, updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)",
                (topic_id, subject_id, "Transport", "Reliable delivery", now, now),
            )
            con.execute(
                """
                INSERT INTO subtopics (id, subject_id, topic_id, title, description, order_index, tier, safe_practical, outcomes_json, source_ids_json, data_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, 'core', 1, ?, ?, ?, ?, ?)
                """,
                (
                    prereq_id,
                    subject_id,
                    "cn.foundations",
                    "Reference Models",
                    "OSI and TCP/IP layers",
                    dump_json({"core": "Explain encapsulation"}),
                    dump_json(["RFC9293"]),
                    dump_json({}),
                    now,
                    now,
                ),
            )
            con.execute(
                """
                INSERT INTO subtopics (id, subject_id, topic_id, title, description, order_index, tier, safe_practical, outcomes_json, source_ids_json, data_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, 'core', 1, ?, ?, ?, ?, ?)
                """,
                (
                    subtopic_id,
                    subject_id,
                    topic_id,
                    "TCP Reliability",
                    "ACKs, retransmissions, and flow control",
                    dump_json({"interview_ready": "Trace handshake and loss recovery"}),
                    dump_json(["RFC9293"]),
                    dump_json({"exam_focus": True}),
                    now,
                    now,
                ),
            )
            con.execute(
                "INSERT INTO subtopic_prerequisites (subtopic_id, prerequisite_id, position) VALUES (?, ?, 0)",
                (subtopic_id, prereq_id),
            )
            con.execute(
                """
                INSERT INTO progress_subtopics (subtopic_id, subject_id, mastery, confidence, last_assessed_at, updated_at)
                VALUES (?, ?, 3.2, 0.85, ?, ?)
                """,
                (prereq_id, subject_id, "2026-12-19T09:00:00Z", now),
            )
            commit_research_batch(
                con,
                subject_id,
                sources=[
                    {
                        "id": "RFC9293",
                        "title": "TCP Specification",
                        "url": "https://www.rfc-editor.org/rfc/rfc9293",
                        "authority_type": "standard",
                        "evidence_quality": "primary",
                    }
                ],
                packs=[
                    {
                        "subtopic_id": subtopic_id,
                        "title": "TCP Reliability Pack",
                        "version_scope": "RFC 9293 baseline",
                        "valid_until": "2027-12-31",
                        "outcomes": {"interview_ready": "Explain cumulative ACKs"},
                        "sources": ["RFC9293"],
                        "claims": [
                            {
                                "claim_id": "C-ACK",
                                "claim_type": "technical_semantics",
                                "statement": "TCP uses cumulative acknowledgments.",
                                "source_ids": ["RFC9293"],
                                "locators": [{"source_id": "RFC9293", "section": "3.3"}],
                            }
                        ],
                        "misconceptions": [
                            {
                                "misconception": "Each segment needs its own ACK immediately.",
                                "correction": "Receivers may delay ACKs and acknowledge cumulatively.",
                            }
                        ],
                    }
                ],
            )
            # Prior session + prerequisite summary + target summaries
            con.execute(
                """
                INSERT INTO sessions (id, subject_id, mode, targets_json, status, started_at, created_at, updated_at)
                VALUES ('sess-1', ?, 'learn', ?, 'closed', ?, ?, ?)
                """,
                (subject_id, dump_json([subtopic_id]), now, now, now),
            )
            con.execute(
                """
                INSERT INTO session_summaries (id, session_id, subject_id, subtopic_id, covered_json, understood_json, struggled_json, summary_text, created_at)
                VALUES ('sum-prereq', 'sess-1', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    subject_id,
                    prereq_id,
                    dump_json(["encapsulation"]),
                    dump_json(["layer boundaries"]),
                    dump_json([]),
                    "Solid recall of encapsulation across layers.",
                    "2026-12-18T12:00:00Z",
                ),
            )
            for idx, ts in enumerate(
                ("2026-12-19T10:00:00Z", "2026-12-20T10:00:00Z", "2026-12-21T10:00:00Z"),
                start=1,
            ):
                con.execute(
                    """
                    INSERT INTO session_summaries (id, session_id, subject_id, subtopic_id, covered_json, understood_json, struggled_json, summary_text, created_at)
                    VALUES (?, 'sess-1', ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"sum-{idx}",
                        subject_id,
                        subtopic_id,
                        dump_json([f"topic-{idx}"]),
                        dump_json([f"clicked-{idx}"]),
                        dump_json([f"hard-{idx}"]),
                        f"Summary {idx}",
                        ts,
                    ),
                )
            # Teaching anchors
            con.execute(
                """
                INSERT INTO teaching_anchors (id, subject_id, subtopic_id, session_id, title, scenario, explanation_hook, mental_model, created_at, updated_at)
                VALUES ('anc-1', ?, ?, 'sess-1', 'Receipt Tape Analogy', 'Shipping warehouse', 'Numbered boxes + highest contiguous receipt', 'Cumulative ACK watermark', '2026-12-19T11:00:00Z', '2026-12-19T11:00:00Z')
                """,
                (subject_id, subtopic_id),
            )
            # Note
            con.execute(
                """
                INSERT INTO notes (id, subject_id, subtopic_id, title, content_markdown, created_at, updated_at)
                VALUES ('note-1', ?, ?, 'TCP Notes', 'ACK means next expected byte.', ?, ?)
                """,
                (subject_id, subtopic_id, now, now),
            )
            # Glossary (one active, one archived)
            con.execute(
                "INSERT INTO glossaries (subject_id, schema_version, data_json, updated_at) VALUES (?, 1, '{}', ?)",
                (subject_id, now),
            )
            con.execute(
                """
                INSERT INTO glossary_terms (
                    subject_id, position, term_key, term, definition, tier,
                    cluster, ambiguity_note, introduced_subtopic_id, introduced_session_id,
                    introduced_timestamp, archived, created_at, updated_at
                )
                VALUES (?, 0, 'cumulative ack', 'Cumulative ACK', 'Acknowledges all bytes up to N-1.', 'must-know',
                        'TCP reliability', 'Use cumulative ACK for byte offsets, not packet counts.',
                        ?, 'sess-1', '2026-12-19T11:00:00Z', 0, ?, ?)
                """,
                (subject_id, subtopic_id, now, now),
            )
            term_id = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
            con.execute(
                "INSERT INTO glossary_aliases (term_id, position, alias) VALUES (?, 0, 'cACK')",
                (term_id,),
            )
            con.execute(
                "INSERT INTO glossary_avoid (term_id, position, term, why) VALUES (?, 0, 'packet receipt', 'TCP ACKs byte offsets, not packets')",
                (term_id,),
            )
            con.execute(
                "INSERT INTO glossary_sources (term_id, position, source_id) VALUES (?, 0, 'RFC9293')",
                (term_id,),
            )
            con.execute(
                "INSERT INTO glossary_used_in (term_id, position, subtopic_id) VALUES (?, 0, ?)",
                (term_id, subtopic_id),
            )
            con.execute(
                """
                INSERT INTO glossary_terms (subject_id, position, term_key, term, definition, tier, archived, created_at, updated_at)
                VALUES (?, 1, 'old term', 'Old Term', 'Should be excluded.', 'nice-to-know', 1, ?, ?)
                """,
                (subject_id, now, now),
            )
            # Open + resolved misconceptions
            con.execute(
                """
                INSERT INTO misconceptions (id, subject_id, subtopic_id, session_id, text, status, remediation, created_at, updated_at)
                VALUES ('misc-open', ?, ?, 'sess-1', 'ACK number is last received byte', 'open', 'Use next-expected-byte rule', ?, ?)
                """,
                (subject_id, subtopic_id, now, now),
            )
            con.execute(
                """
                INSERT INTO misconceptions (id, subject_id, subtopic_id, session_id, text, status, created_at, updated_at)
                VALUES ('misc-closed', ?, ?, 'sess-1', 'Already resolved', 'resolved', ?, ?)
                """,
                (subject_id, subtopic_id, now, now),
            )
            # Flashcards (one active, one archived)
            con.execute(
                """
                INSERT INTO flashcards (id, subject_id, subtopic_id, front, back, interval_days, streak, due_at, archived, created_at, updated_at)
                VALUES ('fc-1', ?, ?, 'What does ACK=500 mean?', 'Expecting byte 500 next.', 2, 1, '2026-12-20T00:00:00Z', 0, ?, ?)
                """,
                (subject_id, subtopic_id, now, now),
            )
            con.execute(
                """
                INSERT INTO flashcards (id, subject_id, subtopic_id, front, back, archived, created_at, updated_at)
                VALUES ('fc-arch', ?, ?, 'Archived', 'Hidden', 1, ?, ?)
                """,
                (subject_id, subtopic_id, now, now),
            )
            # Isolated second subject with data that must NEVER leak
            con.execute(
                "INSERT INTO subjects (id, title, description, order_index, created_at, updated_at) VALUES ('music', 'Music', 'Hobby', 1, ?, ?)",
                (now, now),
            )
            con.execute(
                "INSERT INTO glossaries (subject_id, schema_version, data_json, updated_at) VALUES ('music', 1, '{}', ?)",
                (now,),
            )
            con.execute(
                """
                INSERT INTO glossary_terms (subject_id, position, term_key, term, definition, tier, archived, created_at, updated_at)
                VALUES ('music', 0, 'cadence', 'Cadence', 'Harmonic resolution.', 'must-know', 0, ?, ?)
                """,
                (now, now),
            )


def test_load_topic_context_is_deterministic_isolated_and_vector_free(
    temp_db_paths: dict[str, Path],
) -> None:
    from app.domain import topic_context as tc_mod
    from app.domain.topic_context import load_topic_context
    from app.errors import ApiProblem

    db_path = temp_db_paths["workbench_db"]
    init_db(db_path)
    _seed_subject_curriculum(db_path)

    # Guard against vector DB / embedding dependencies in topic_context.py
    source_tree = ast.parse(Path(tc_mod.__file__).read_text(encoding="utf-8"))
    imported_modules = {
        (alias.name if isinstance(node, ast.Import) else (node.module or ""))
        for node in ast.walk(source_tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in (node.names if isinstance(node, ast.Import) else [ast.alias(name=node.module or "")])
    }
    forbidden = ("qdrant", "chroma", "faiss", "pinecone", "weaviate", "sentence_transformers", "openai", "tiktoken")
    for mod in imported_modules:
        assert not any(bad in mod.lower() for bad in forbidden), f"Forbidden import: {mod}"

    with closing(connect_db(db_path)) as con:
        ctx = load_topic_context(con, "cn", "cn.transport.tcp", summary_limit=2)
        ctx_again = load_topic_context(con, "cn", "cn.transport.tcp", summary_limit=2)
        assert ctx.to_dict() == ctx_again.to_dict()

        assert ctx.subject["id"] == "cn"
        assert ctx.subject["goal"]["urgency"] == "high"
        assert "mission_markdown" not in ctx.subject
        assert "mission_markdown" not in ctx.to_dict()["subject"]
        assert ctx.subject["milestones"] == [{"name": "core_ready", "target_mastery": 3.0}]

        assert ctx.subtopic["id"] == "cn.transport.tcp"
        assert ctx.subtopic["topic_id"] == "cn.transport"
        assert ctx.subtopic["outcomes"] == {"interview_ready": "Trace handshake and loss recovery"}

        assert len(ctx.prerequisites) == 1
        assert ctx.prerequisites[0]["id"] == "cn.foundations.layers"
        assert ctx.prerequisites[0]["mastery"] == 3.2
        assert ctx.prerequisites[0]["summary_snippet"] == "Solid recall of encapsulation across layers."

        assert ctx.knowledge_pack is not None
        assert ctx.knowledge_pack["pack_id"] == "cn.transport.tcp"
        assert ctx.knowledge_pack["ready"] is True
        assert ctx.knowledge_pack["version_scope"] == "RFC 9293 baseline"
        assert [c["claim_id"] for c in ctx.knowledge_pack["claims"]] == ["C-ACK"]
        assert len(ctx.knowledge_pack["misconceptions"]) == 1

        assert [a["id"] for a in ctx.teaching_anchors] == ["anc-1"]
        assert ctx.teaching_anchors[0]["mental_model"] == "Cumulative ACK watermark"

        # Newest first, capped at summary_limit=2
        assert [s["id"] for s in ctx.session_summaries] == ["sum-3", "sum-2"]

        assert ctx.note is not None
        assert ctx.note["content_markdown"] == "ACK means next expected byte."

        # Subject-isolated and excludes archived terms
        assert [t["term"] for t in ctx.glossary_terms] == ["Cumulative ACK"]
        assert ctx.glossary_terms[0]["aliases"] == ["cACK"]
        assert ctx.glossary_terms[0]["cluster"] == "TCP reliability"
        assert ctx.glossary_terms[0]["ambiguity_note"] == "Use cumulative ACK for byte offsets, not packet counts."
        assert ctx.glossary_terms[0]["avoid"][0]["term"] == "packet receipt"
        assert ctx.glossary_terms[0]["avoid"][0]["why"] == "TCP ACKs byte offsets, not packets"
        assert ctx.glossary_terms[0]["source_ids"] == ["RFC9293"]
        assert ctx.glossary_terms[0]["used_in"] == ["cn.transport.tcp"]
        assert ctx.glossary_terms[0]["introduced_session_id"] == "sess-1"
        assert ctx.glossary_terms[0]["introduced_timestamp"] == "2026-12-19T11:00:00Z"

        # Only open misconceptions
        assert [m["id"] for m in ctx.misconceptions] == ["misc-open"]

        # Only non-archived flashcards
        assert [c["id"] for c in ctx.due_flashcards] == ["fc-1"]

        prompt_text = ctx.to_prompt_text()
        assert "# Mission" not in prompt_text
        assert "Backend interviews" not in prompt_text
        assert "### Intended Outcomes" in prompt_text
        assert "- interview_ready: Trace handshake and loss recovery" in prompt_text
        assert "Pack outcomes:\n- interview_ready: Explain cumulative ACKs" in prompt_text
        assert "{'interview_ready'" not in prompt_text
        assert "Receipt Tape Analogy" in prompt_text
        assert "Cumulative ACK watermark" in prompt_text
        assert "TCP uses cumulative acknowledgments." in prompt_text
        assert "Summary 3" in prompt_text
        assert "Harmonic resolution." not in prompt_text
        glossary_slice = prompt_text.split("### Subject Glossary", 1)[1]
        assert "[cluster: TCP reliability]" in glossary_slice
        assert "[aliases: cACK]" in glossary_slice
        assert "packet receipt (TCP ACKs byte offsets, not packets)" in glossary_slice
        assert "[sources: RFC9293]" in glossary_slice
        assert "[used in: cn.transport.tcp]" in glossary_slice
        assert "[ambiguity: Use cumulative ACK for byte offsets, not packet counts.]" in glossary_slice

        # include_prerequisites=False omits prerequisites
        ctx_no_prereq = load_topic_context(con, "cn", "cn.transport.tcp", include_prerequisites=False)
        assert ctx_no_prereq.prerequisites == []

        # Wrong subject raises 404
        with pytest.raises(ApiProblem) as exc_info:
            load_topic_context(con, "music", "cn.transport.tcp")
        assert exc_info.value.status_code == 404


class FakeSummaryModel(BaseChatModel):
    responses: list[str] = Field(default_factory=list)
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
        text = self.responses.pop(0) if self.responses else "{}"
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


def _insert_session_with_turns(
    db_path: Path,
    *,
    session_id: str,
    subject_id: str = "cn",
    mode: str = "learn",
    targets: list[str] | None = None,
    provider_id: str | None = "openai",
    model_id: str | None = "gpt-4o-mini",
    turns: list[tuple[str, str]] | None = None,
) -> None:
    now = "2026-12-22T12:00:00Z"
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO sessions (id, subject_id, mode, targets_json, status, provider_id, model_id, thread_id, started_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    subject_id,
                    mode,
                    dump_json(targets if targets is not None else ["cn.transport.tcp"]),
                    provider_id,
                    model_id,
                    session_id,
                    now,
                    now,
                    now,
                ),
            )
            for idx, (role, content) in enumerate(turns or []):
                con.execute(
                    """
                    INSERT INTO session_turns (id, session_id, role, content, position, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (f"{session_id}-t{idx}", session_id, role, content, idx, now),
                )


@pytest.mark.asyncio
async def test_session_summary_generation_idempotency_force_and_fallback(
    temp_db_paths: dict[str, Path],
) -> None:
    from app.runtime.session_summary import generate_and_save_session_summary

    db_path = temp_db_paths["workbench_db"]
    init_db(db_path)
    _seed_subject_curriculum(db_path)

    # Non-summarizable mode returns None
    _insert_session_with_turns(
        db_path,
        session_id="sess-research",
        mode="research",
        turns=[("user", "Research TCP"), ("assistant", "Found sources")],
    )
    assert await generate_and_save_session_summary(db_path, "sess-research") is None

    # No turns returns None
    _insert_session_with_turns(db_path, session_id="sess-empty", mode="learn", turns=[])
    assert await generate_and_save_session_summary(db_path, "sess-empty") is None

    # LLM summary + idempotency + force regeneration
    _insert_session_with_turns(
        db_path,
        session_id="sess-llm",
        mode="revise",
        targets=["cn.transport.tcp", "cn.foundations.layers"],
        turns=[
            ("user", "Let's revise TCP cumulative ACKs."),
            ("assistant", "Remember the receipt tape analogy? ACK=500 means byte 500 is expected next."),
            ("user", "Got it, but I still mix up dup ACKs and timeouts."),
        ],
    )
    fake = FakeSummaryModel(
        responses=[
            '```json\n{"covered": ["cumulative ACKs", "fast retransmit"], "understood": ["receipt tape model"], "struggled": ["dup ACKs vs timeouts"], "summary_text": "Reviewed cumulative ACKs; still confusing dup ACKs and timeouts."}\n```',
            '{"covered": ["regenerated"], "understood": ["ACK=next byte"], "struggled": [], "summary_text": "Regenerated concise summary."}',
        ]
    )

    first = await generate_and_save_session_summary(
        db_path,
        "sess-llm",
        model_resolver=lambda _p, _m, _s: fake,
    )
    assert first is not None
    assert first["subtopic_id"] == "cn.transport.tcp"
    assert first["covered"] == ["cumulative ACKs", "fast retransmit"]
    assert first["understood"] == ["receipt tape model"]
    assert first["struggled"] == ["dup ACKs vs timeouts"]
    assert first["summary_text"] == "Reviewed cumulative ACKs; still confusing dup ACKs and timeouts."
    assert fake.call_count == 1

    # Calling again without force returns existing row and does not re-invoke LLM
    second = await generate_and_save_session_summary(
        db_path,
        "sess-llm",
        model_resolver=lambda _p, _m, _s: fake,
    )
    assert second == first
    assert fake.call_count == 1

    # force=True regenerates and keeps exactly one row per valid target subtopic
    regen = await generate_and_save_session_summary(
        db_path,
        "sess-llm",
        model_resolver=lambda _p, _m, _s: fake,
        force=True,
    )
    assert regen is not None
    assert regen["summary_text"] == "Regenerated concise summary."
    assert fake.call_count == 2

    with closing(connect_db(db_path)) as con:
        sub_ids = [
            r[0]
            for r in con.execute(
                "SELECT subtopic_id FROM session_summaries WHERE session_id = 'sess-llm' ORDER BY subtopic_id ASC"
            ).fetchall()
        ]
        sess_summary = con.execute(
            "SELECT summary FROM sessions WHERE id = 'sess-llm'"
        ).fetchone()[0]
    assert sub_ids == ["cn.foundations.layers", "cn.transport.tcp"]
    assert sess_summary == "Regenerated concise summary."

    # Invalid target falls back to NULL subtopic_id, and LLM error falls back deterministically
    _insert_session_with_turns(
        db_path,
        session_id="sess-fallback",
        mode="study",
        targets=["nonexistent.subtopic"],
        provider_id=None,
        model_id=None,
        turns=[
            ("user", "Quick review of congestion window"),
            ("assistant", "AIMD halves cwnd on loss."),
        ],
    )
    fallback = await generate_and_save_session_summary(db_path, "sess-fallback")
    assert fallback is not None
    assert fallback["subtopic_id"] is None
    assert "study" in fallback["summary_text"].lower()
    assert fallback["summary_text"].strip() != ""

    failing = FakeSummaryModel(fail=True)
    _insert_session_with_turns(
        db_path,
        session_id="sess-err",
        mode="learn",
        targets=["cn.transport.tcp"],
        turns=[("user", "Explain SYN"), ("assistant", "SYN starts the 3-way handshake.")],
    )
    err_fb = await generate_and_save_session_summary(
        db_path,
        "sess-err",
        model_resolver=lambda _p, _m, _s: failing,
    )
    assert err_fb is not None
    assert err_fb["subtopic_id"] == "cn.transport.tcp"
    assert "cn.transport.tcp" in err_fb["covered"]
    assert err_fb["summary_text"].strip() != ""

    # Unparseable JSON from LLM also falls back cleanly
    bad_json = FakeSummaryModel(responses=["not valid json at all"])
    _insert_session_with_turns(
        db_path,
        session_id="sess-bad-json",
        mode="interview",
        targets=["cn.transport.tcp"],
        turns=[("user", "Ready"), ("assistant", "Walk me through TIME_WAIT.")],
    )
    bad_fb = await generate_and_save_session_summary(
        db_path,
        "sess-bad-json",
        model_resolver=lambda _p, _m, _s: bad_json,
    )
    assert bad_fb is not None
    assert bad_fb["summary_text"].strip() != ""


def test_continuity_context_anchors_and_summaries_http_api(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    app = create_app()
    with TestClient(app) as client:
        _seed_subject_curriculum(db_path)

        # GET Topic Context
        resp = client.get("/api/subjects/cn/subtopics/cn.transport.tcp/context?summary_limit=2")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert "mission_markdown" not in body["subject"]
        assert body["subtopic"]["id"] == "cn.transport.tcp"
        assert body["knowledge_pack"]["pack_id"] == "cn.transport.tcp"
        assert [a["id"] for a in body["teaching_anchors"]] == ["anc-1"]
        assert [s["id"] for s in body["session_summaries"]] == ["sum-3", "sum-2"]
        assert [t["term"] for t in body["glossary_terms"]] == ["Cumulative ACK"]

        # 404 on unknown subject or cross-subject subtopic
        assert client.get("/api/subjects/missing/subtopics/cn.transport.tcp/context").status_code == 404
        assert client.get("/api/subjects/music/subtopics/cn.transport.tcp/context").status_code == 404

        # Teaching Anchors CRUD
        listed = client.get("/api/subjects/cn/teaching-anchors?subtopic_id=cn.transport.tcp")
        assert listed.status_code == 200
        assert [a["id"] for a in listed.json()] == ["anc-1"]

        created = client.post(
            "/api/subjects/cn/teaching-anchors",
            json={
                "subtopic_id": "cn.transport.tcp",
                "session_id": "sess-1",
                "title": "Highway Toll Booth",
                "scenario": "Traffic merging into lanes",
                "explanation_hook": "AIMD ramps up then halves on jam",
                "mental_model": "Sawtooth congestion window",
            },
        )
        assert created.status_code == 201, created.text
        anchor_id = created.json()["id"]
        assert created.json()["title"] == "Highway Toll Booth"

        # Cross-subject session_id rejected
        bad_anchor = client.post(
            "/api/subjects/cn/teaching-anchors",
            json={"subtopic_id": "cn.transport.tcp", "session_id": "missing-sess", "title": "Bad"},
        )
        assert bad_anchor.status_code == 400

        patched = client.patch(
            f"/api/subjects/cn/teaching-anchors/{anchor_id}",
            json={"mental_model": "Updated sawtooth cwnd"},
        )
        assert patched.status_code == 200
        assert patched.json()["mental_model"] == "Updated sawtooth cwnd"
        assert patched.json()["title"] == "Highway Toll Booth"

        # Wrong subject cannot modify or delete
        assert (
            client.patch(
                f"/api/subjects/music/teaching-anchors/{anchor_id}",
                json={"title": "Leak"},
            ).status_code
            == 404
        )
        assert client.delete(f"/api/subjects/music/teaching-anchors/{anchor_id}").status_code == 404

        deleted = client.delete(f"/api/subjects/cn/teaching-anchors/{anchor_id}")
        assert deleted.status_code == 204
        assert client.delete(f"/api/subjects/cn/teaching-anchors/{anchor_id}").status_code == 404

        # Session summaries list
        sums = client.get("/api/subjects/cn/session-summaries?subtopic_id=cn.transport.tcp&limit=2")
        assert sums.status_code == 200
        assert [s["id"] for s in sums.json()] == ["sum-3", "sum-2"]

        # GET /api/sessions/{id}/summary (404 when none)
        _insert_session_with_turns(
            db_path,
            session_id="sess-api-sum",
            mode="learn",
            targets=["cn.transport.tcp"],
            provider_id=None,
            model_id=None,
            turns=[
                ("user", "Walk me through slow start."),
                ("assistant", "cwnd doubles every RTT until ssthresh."),
            ],
        )
        assert client.get("/api/sessions/sess-api-sum/summary").status_code == 404

        # POST /api/sessions/{id}/summary generates deterministically without provider
        gen = client.post("/api/sessions/sess-api-sum/summary")
        assert gen.status_code == 200, gen.text
        first_sum_id = gen.json()["id"]
        assert gen.json()["subtopic_id"] == "cn.transport.tcp"

        fetched = client.get("/api/sessions/sess-api-sum/summary")
        assert fetched.status_code == 200
        assert fetched.json()["id"] == first_sum_id

        # force=false returns existing summary
        no_regen = client.post("/api/sessions/sess-api-sum/summary?force=false")
        assert no_regen.status_code == 200
        assert no_regen.json()["id"] == first_sum_id

        # force=true via JSON body regenerates
        regen = client.post("/api/sessions/sess-api-sum/summary", json={"force": True})
        assert regen.status_code == 200
        assert regen.json()["id"] != first_sum_id

        # Filter subject summaries by session_id
        by_sess = client.get("/api/subjects/cn/session-summaries?session_id=sess-api-sum")
        assert by_sess.status_code == 200
        assert len(by_sess.json()) == 1
        assert by_sess.json()[0]["id"] == regen.json()["id"]


def test_close_session_generates_summary_with_llm_and_fallback(
    temp_db_paths: dict[str, Path],
) -> None:
    db_path = temp_db_paths["workbench_db"]
    app = create_app()
    fake_model = FakeSummaryModel(
        responses=[
            '{"covered": ["3-way handshake"], "understood": ["SYN/ACK sequence"], "struggled": ["simultaneous open"], "summary_text": "Closed handshake lesson cleanly; revisit simultaneous open."}'
        ]
    )
    with TestClient(app) as client:
        _seed_subject_curriculum(db_path)
        prov_resp = client.post(
            "/api/providers",
            json={
                "id": "openai",
                "name": "OpenAI",
                "kind": "openai",
                "api_key": "sk-test-close-123",
                "default_model": "gpt-4o-mini",
                "is_enabled": True,
            },
        )
        assert prov_resp.status_code == 201, prov_resp.text
        app.state.model_factory = lambda _provider, _model_id, session_id=None: fake_model

        # 1. Close session with configured provider + turns -> LLM summary persisted
        _insert_session_with_turns(
            db_path,
            session_id="sess-close-llm",
            mode="learn",
            targets=["cn.transport.tcp"],
            provider_id="openai",
            model_id="gpt-4o-mini",
            turns=[
                ("user", "Teach me the TCP handshake"),
                ("assistant", "SYN, SYN-ACK, ACK establish sequence numbers."),
            ],
        )
        closed = client.post("/api/sessions/sess-close-llm/close")
        assert closed.status_code == 200, closed.text
        data = closed.json()
        assert data["status"] == "closed"
        assert data["closed_at"] is not None
        assert data["ended_at"] is not None
        assert data["summary"] == "Closed handshake lesson cleanly; revisit simultaneous open."
        assert data["session_summary"] is not None
        assert data["session_summary"]["subtopic_id"] == "cn.transport.tcp"
        assert data["session_summary"]["struggled"] == ["simultaneous open"]
        assert fake_model.call_count == 1

        # Existing contract: closing an already-closed session returns 409
        assert client.post("/api/sessions/sess-close-llm/close").status_code == 409

        # Summary persisted and retrievable without duplication
        assert (
            client.get("/api/sessions/sess-close-llm/summary").json()["id"]
            == data["session_summary"]["id"]
        )
        same = client.post("/api/sessions/sess-close-llm/summary?force=false")
        assert same.status_code == 200
        assert same.json()["id"] == data["session_summary"]["id"]
        assert fake_model.call_count == 1

        # 2. Close session with NO provider -> deterministic fallback, still 200
        _insert_session_with_turns(
            db_path,
            session_id="sess-close-fb",
            mode="revise",
            targets=["cn.transport.tcp"],
            provider_id=None,
            model_id=None,
            turns=[
                ("user", "Review TIME_WAIT"),
                ("assistant", "2*MSL protects against delayed duplicate segments."),
            ],
        )
        closed_fb = client.post("/api/sessions/sess-close-fb/close")
        assert closed_fb.status_code == 200, closed_fb.text
        fb_data = closed_fb.json()
        assert fb_data["status"] == "closed"
        assert fb_data["session_summary"] is not None
        assert "revise" in fb_data["session_summary"]["summary_text"].lower()
        assert fb_data["summary"] == fb_data["session_summary"]["summary_text"]

        # 3. Close session with NO turns -> session_summary is None
        _insert_session_with_turns(
            db_path,
            session_id="sess-close-empty",
            mode="learn",
            targets=["cn.transport.tcp"],
            turns=[],
        )
        closed_empty = client.post("/api/sessions/sess-close-empty/close")
        assert closed_empty.status_code == 200, closed_empty.text
        assert closed_empty.json()["status"] == "closed"
        assert closed_empty.json()["session_summary"] is None


def test_topic_context_excludes_future_flashcards_and_multi_target_summary(
    temp_db_paths: dict[str, Path],
) -> None:
    from app.db import utc_now_iso
    from app.domain.topic_context import load_topic_context

    db_path = temp_db_paths["workbench_db"]
    init_db(db_path)
    _seed_subject_curriculum(db_path)
    now = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute(
                """
                INSERT INTO subtopics (id, subject_id, topic_id, title, description, order_index, tier, outcomes_json, source_ids_json, data_json, created_at, updated_at)
                VALUES ('cn.transport.udp', 'cn', 'cn.transport', 'UDP', 'Datagrams', 1, 'core', '{}', '[]', '{}', ?, ?)
                """,
                (now, now),
            )
            con.execute(
                """
                INSERT INTO flashcards (id, subject_id, subtopic_id, front, back, interval_days, streak, due_at, archived, created_at, updated_at)
                VALUES ('fc-future', 'cn', 'cn.transport.tcp', 'Future card?', 'Later.', 10, 3, '2099-01-01T00:00:00Z', 0, ?, ?)
                """,
                (now, now),
            )
        ctx = load_topic_context(con, "cn", "cn.transport.tcp")
        card_ids = [c["id"] for c in ctx.due_flashcards]
        assert "fc-future" not in card_ids

    _insert_session_with_turns(
        db_path,
        session_id="sess-multi-target",
        mode="learn",
        targets=["cn.transport.tcp", "cn.transport.udp"],
        provider_id=None,
        model_id=None,
        turns=[
            ("user", "Compare TCP and UDP."),
            ("assistant", "TCP is reliable stream; UDP is unreliable datagrams."),
        ],
    )
    app = create_app()
    with TestClient(app) as client:
        closed = client.post("/api/sessions/sess-multi-target/close")
        assert closed.status_code == 200
        tcp_sums = client.get("/api/subjects/cn/session-summaries?subtopic_id=cn.transport.tcp&session_id=sess-multi-target").json()
        udp_sums = client.get("/api/subjects/cn/session-summaries?subtopic_id=cn.transport.udp&session_id=sess-multi-target").json()
        assert len(tcp_sums) == 1
        assert len(udp_sums) == 1


def test_patch_turn_tool_call_persists_undone_flag(
    temp_db_paths: dict[str, Path],
) -> None:
    from app.runtime.streaming import append_session_turn

    db_path = temp_db_paths["workbench_db"]
    init_db(db_path)
    _seed_subject_curriculum(db_path)
    _insert_session_with_turns(
        db_path,
        session_id="sess-undo-flag",
        mode="learn",
        targets=["cn.transport.tcp"],
        turns=[],
    )
    turn = append_session_turn(
        db_path,
        session_id="sess-undo-flag",
        role="assistant",
        content="Saved an anchor and flashcard.",
        tool_calls=[
            {
                "call_id": "call-anc",
                "name": "save_teaching_anchor",
                "status": "ok",
                "output": {"entity_type": "teaching_anchor", "entity_id": "anc-1"},
            },
            {
                "call_id": "call-fc",
                "name": "create_flashcard",
                "status": "ok",
                "output": {"entity_type": "flashcard", "entity_id": "fc-1"},
            },
        ],
    )
    turn_id = turn["id"]

    app = create_app()
    with TestClient(app) as client:
        # 404 cases
        assert (
            client.patch(
                f"/api/sessions/sess-undo-flag/turns/missing/tool-calls/call-anc",
                json={"undone": True},
            ).status_code
            == 404
        )
        assert (
            client.patch(
                f"/api/sessions/sess-undo-flag/turns/{turn_id}/tool-calls/missing",
                json={"undone": True},
            ).status_code
            == 404
        )

        # Persist undone flag on one tool call without clobbering sibling
        res = client.patch(
            f"/api/sessions/sess-undo-flag/turns/{turn_id}/tool-calls/call-anc",
            json={"undone": True, "undone_message": "Removed teaching anchor."},
        )
        assert res.status_code == 200, res.text
        assert res.json()["undone"] is True
        assert res.json()["undone_message"] == "Removed teaching anchor."

        turns = client.get("/api/sessions/sess-undo-flag/turns").json()["turns"]
        tools = {t["call_id"]: t for t in turns[0]["tool_calls"]}
        assert tools["call-anc"]["undone"] is True
        assert tools["call-anc"]["undone_message"] == "Removed teaching anchor."
        assert "undone" not in tools["call-fc"]


