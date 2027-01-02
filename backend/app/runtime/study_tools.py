"""Shared direct-Python LangGraph study tools with structured undo/edit metadata."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from typing import Annotated, Any
import uuid

from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from langgraph.types import interrupt
from pydantic import Field

from app.db import connect_db, load_json, utc_now_iso
from app.domain.evidence import record_assessment_evidence
from app.runtime.assessments import uses_formal_assessments
from app.domain.learning_records import (
    LearningRecordError,
    create_learning_record,
    resolve_misconception,
)
from app.domain.teaching_anchors import edit_teaching_anchor
from app.domain.topic_context import load_topic_context
from app.domain.visual_artifacts import (
    create_visual_artifact,
    get_visual_artifact as fetch_visual_artifact,
    update_visual_artifact,
)
from app.errors import ApiProblem
from app.features.study_history.timeline import (
    propose_assessment_event,
    record_visual_artifact_event,
    resolve_assessment_event,
)
from app.routers.common import canonical_term_key, replace_list_rows
from app.runtime.anchor_operations import commit_anchor_operation

VISUALIZE_SESSION_SUFFIX = ":visualize"

LEARNING_RECORD_POLICY = (
    "- Use `record_learning_record` only at qualifying moments after evidence is observed: "
    "genuine non-trivial understanding, disclosed prior knowledge/depth, a corrected misconception, "
    "a confirmed Mission shift, or a meaningful synthesis that changes future teaching.\n"
    "- Never write a Learning Record for routine coverage, understood, or struggled lists, glossary "
    "entries, or automatic session close; session summaries and session close never auto-create records.\n"
    "- Keep each record concise: a short title (max 120 characters) plus 1-3 sentences for "
    "`what_learned` and `teaching_implication` (max 600 characters each); never paste transcript dumps.\n"
    "- Every study write requires validated supporting evidence_ids or session_ids from this Subject. "
    "For learner claims (`record_type='prior_knowledge'` or `source='learner_requested'`), the "
    "validated current session is permitted as support when no assessment evidence exists yet.\n"
    "- Supersede rather than delete: to correct an active record, call `record_learning_record` with "
    "`supersedes_id`; already-superseded records cannot be superseded again. Link supporting "
    "`evidence_ids`, `session_ids`, `subtopic_ids`, and `outcome_ids`.\n"
    "- When correcting a misconception, pass `record_type='misconception_correction'` with both "
    "`misconception_id` and `resolution`; missing either is rejected. The record and misconception "
    "resolution are saved atomically, and the record data extension exposes `misconception_id` and "
    "`resolution`; never resolve a misconception without a linked Learning Record.\n"
    "- Mission-change records are created only by the confirmed Subject Mission/edit flow; never pass "
    "`record_type='mission_change'` or `source='mission_change'` to `record_learning_record`."
)


def learning_record_policy_prompt() -> str:
    """Shared system-prompt fragment for learning-record policy across study graphs."""
    return f"## Learning Record Policy\n{LEARNING_RECORD_POLICY}\n\n"


def learning_record_tool_description() -> str:
    """Tool description mirrors the shared policy so prompt and tool cannot drift."""
    return (
        "Use `record_learning_record` to create or supersede a Subject Learning Record only at a "
        "qualifying moment after evidence is observed.\n\n"
        f"{LEARNING_RECORD_POLICY}"
    )


def _tool_error(code: str, message: str, field: str | None = None) -> str:
    """Serialize a structured study-tool validation error consistently."""
    return json.dumps(
        {"status": "error", "error": message, "code": code, "field": field},
        ensure_ascii=False,
    )


def format_milestone_lines(milestones: list[Any]) -> str:
    """Render Subject mastery milestone definitions as bullet lines for agent prompts."""
    lines = [
        f"- {m.get('label') or m.get('id')} (target level {m.get('default_level', 2)}/4)"
        + (f": {m['description']}" if m.get("description") else "")
        for m in milestones
        if isinstance(m, dict)
    ]
    return "\n".join(lines) if lines else "- No explicit milestones configured."


def resolve_session_subject_and_targets(
    con: sqlite3.Connection,
    subject_id: str,
    target_subtopic_ids: list[str] | None,
    session_id: str,
) -> tuple[str, list[str]]:
    """Resolve (subject_id, target_subtopic_ids) from state or the sessions row."""
    resolved_subject_id = (subject_id or "").strip()
    resolved_targets = [str(t).strip() for t in (target_subtopic_ids or []) if str(t).strip()]

    if session_id and (not resolved_subject_id or not resolved_targets):
        srow = con.execute(
            "SELECT subject_id, targets_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if srow is not None:
            if not resolved_subject_id:
                resolved_subject_id = str(srow["subject_id"])
            if not resolved_targets:
                raw_targets = load_json(srow["targets_json"], [])
                if isinstance(raw_targets, list):
                    resolved_targets = [str(t).strip() for t in raw_targets if str(t).strip()]

    return resolved_subject_id, resolved_targets


def propose_and_record_assessment(
    db_path: Path,
    *,
    subtopic_id: str,
    score: float,
    context: str = "interview",
    kind: str = "application",
    independence: str = "independent",
    unseen_scenario: bool = True,
    follow_up: str = "handled",
    hints: int = 0,
    concept: str = "",
    answer_summary: str = "",
    rationale: str = "",
    subject_id: str = "",
    session_id: str = "",
    state: dict[str, Any] | None = None,
) -> str | dict[str, Any]:
    """Shared interrupt-gated assessment evidence helper for learn, revise, and interview."""
    state_dict = state or {}
    active_session = str(state_dict.get("session_id") or "")
    active_subject = str(state_dict.get("subject_id") or "")
    if (
        (active_session and session_id.strip() and session_id.strip() != active_session)
        or (active_subject and subject_id.strip() and subject_id.strip() != active_subject)
    ):
        return _tool_error("OUT_OF_SCOPE", "Assessment must use the active session and Subject.", "session_id")
    if uses_formal_assessments(db_path, active_session):
        return _tool_error(
            "TOOL_NOT_ALLOWED", "Score an answered formal task using record_formal_assessment.", "tool",
        )
    with closing(connect_db(db_path)) as con:
        resolved_subject_id = subject_id.strip() or str(state_dict.get("subject_id") or "").strip()
        resolved_session_id = session_id.strip() or str(state_dict.get("session_id") or "").strip() or None
        if resolved_subject_id:
            sub_row = con.execute(
                "SELECT id, subject_id, title FROM subtopics WHERE id = ? AND subject_id = ?",
                (subtopic_id, resolved_subject_id),
            ).fetchone()
        else:
            sub_row = con.execute(
                "SELECT id, subject_id, title FROM subtopics WHERE id = ?",
                (subtopic_id,),
            ).fetchone()
        if sub_row is None:
            return _tool_error(
                "SUBTOPIC_NOT_FOUND",
                f"Subtopic '{subtopic_id}' not found.",
                "subtopic_id",
            )
        resolved_subject_id = str(sub_row["subject_id"])
        subtopic_title = str(sub_row["title"])

    proposed: dict[str, Any] = {
        "score": float(score),
        "context": context,
        "kind": kind,
        "independence": independence,
        "unseen_scenario": bool(unseen_scenario),
        "follow_up": follow_up,
        "hints": int(hints),
        "concept": concept.strip(),
        "answer_summary": answer_summary,
        "rationale": rationale,
    }

    approval = state_dict.get("assessment_approval")
    if approval is not None:
        event_id = approval["event_id"]
        decision = approval["decision"]
    else:
        event_id = propose_assessment_event(
            db_path,
            session_id=resolved_session_id,
            subject_id=resolved_subject_id,
            subtopic_id=subtopic_id,
            subtopic_title=subtopic_title,
            proposed=proposed,
        )

        decision = interrupt(
            {
                "type": "assessment_confirmation",
                "subject_id": resolved_subject_id,
                "subtopic_id": subtopic_id,
                "subtopic_title": subtopic_title,
                "session_id": resolved_session_id or "",
                "proposed": proposed,
            }
        )
        if state_dict.get("await_assessment_approval"):
            return {"event_id": event_id, "decision": decision}

    if isinstance(decision, dict):
        if decision.get("action") == "skip" or decision.get("approved") is False:
            resolve_assessment_event(
                db_path,
                event_id,
                decision=decision,
                recorded=None,
            )
            return json.dumps(
                {
                    "status": "skipped",
                    "subtopic_id": subtopic_id,
                    "message": "Assessment skipped by learner; nothing was recorded.",
                }
            )
        final_score = decision.get("score", proposed["score"])
        final_context = decision.get("context", proposed["context"])
        final_kind = decision.get("kind", proposed["kind"])
        final_independence = decision.get("independence", proposed["independence"])
        final_unseen = decision.get("unseen_scenario", proposed["unseen_scenario"])
        final_follow_up = decision.get("follow_up", proposed["follow_up"])
        final_hints = int(decision.get("hints", proposed["hints"]))
        final_concept = decision.get("concept", proposed["concept"])
        final_summary = decision.get("answer_summary", proposed["answer_summary"])
        final_session_id = decision.get("session_id") or resolved_session_id
    else:
        final_score = proposed["score"]
        final_context = proposed["context"]
        final_kind = proposed["kind"]
        final_independence = proposed["independence"]
        final_unseen = proposed["unseen_scenario"]
        final_follow_up = proposed["follow_up"]
        final_hints = proposed["hints"]
        final_concept = proposed["concept"]
        final_summary = proposed["answer_summary"]
        final_session_id = resolved_session_id

    if active_session and final_session_id != active_session:
        return _tool_error("OUT_OF_SCOPE", "Assessment must use the active session.", "session_id")
    with closing(connect_db(db_path)) as con:
        try:
            result = record_assessment_evidence(
                con,
                subject_id=resolved_subject_id,
                subtopic_id=subtopic_id,
                score=float(final_score),
                context=str(final_context),
                kind=str(final_kind),
                independence=str(final_independence),
                unseen_scenario=final_unseen,
                follow_up=str(final_follow_up),
                hints=final_hints,
                concept=str(final_concept) if final_concept else None,
                answer_summary=str(final_summary),
                session_id=final_session_id,
            )
        except ValueError as exc:
            return _tool_error("ASSESSMENT_INVALID", str(exc))

    recorded_fields = {
        "score": float(final_score),
        "context": str(final_context),
        "kind": str(final_kind),
        "independence": str(final_independence),
        "unseen_scenario": final_unseen,
        "follow_up": str(final_follow_up),
        "hints": int(final_hints),
        "concept": str(final_concept) if final_concept else "",
        "answer_summary": str(final_summary),
        "evidence_id": result.get("evidence", {}).get("evidence_id"),
    }
    progress = result.get("progress") if isinstance(result.get("progress"), dict) else {}
    mastery = progress.get("mastery")
    resolve_assessment_event(
        db_path,
        event_id,
        decision=decision if isinstance(decision, dict) else {"action": "confirm"},
        recorded=recorded_fields,
        mastery=float(mastery) if isinstance(mastery, (int, float)) else None,
        progress={
            key: progress.get(key)
            for key in (
                "mastery",
                "confidence",
                "assessments",
                "last_score",
                "next_review_at",
            )
            if key in progress
        },
    )

    return json.dumps({"status": "recorded", **result})


def _normalize_avoid_items(avoid: list[Any] | None) -> list[dict[str, str]]:
    if not avoid:
        return []
    normalized: list[dict[str, str]] = []
    for item in avoid:
        if isinstance(item, dict):
            term = str(item.get("term") or "").strip()
            if term:
                normalized.append({"term": term, "why": str(item.get("why") or "")})
        elif isinstance(item, str) and item.strip():
            normalized.append({"term": item.strip(), "why": ""})
    return normalized


def _clean_optional_glossary_text(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _resolve_subject_id(con: sqlite3.Connection, state: dict[str, Any]) -> str:
    subject_id = str(state.get("subject_id") or "").strip()
    if subject_id:
        return subject_id
    session_id = str(state.get("session_id") or "").strip()
    if session_id:
        row = con.execute("SELECT subject_id FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is not None:
            return str(row["subject_id"])
    return ""


def _resolve_optional_session_id(
    con: sqlite3.Connection,
    subject_id: str,
    state: dict[str, Any],
) -> str | None:
    session_id = str(state.get("session_id") or "").strip()
    if not session_id:
        return None
    row = con.execute(
        "SELECT id FROM sessions WHERE id = ? AND subject_id = ?",
        (session_id, subject_id),
    ).fetchone()
    return str(row["id"]) if row is not None else None


def _visual_artifact_payload(
    artifact: dict[str, Any],
    *,
    action: str,
) -> dict[str, Any]:
    """Build the canonical single-copy Visual Artifact tool/SSE payload."""
    return {
        "__artifact__": True,
        "artifact_id": artifact["artifact_id"],
        "title": artifact["title"],
        "kind": "visual_artifact",
        "description": artifact["description"],
        "html_content": artifact["html_content"],
        "css_content": artifact["css_content"],
        "js_content": artifact["js_content"],
        "shared_css_tokens_enabled": artifact["shared_css_tokens_enabled"],
        "subject_id": artifact["subject_id"],
        "subtopic_id": artifact["subtopic_id"],
        "entity_type": "visual_artifact",
        "action": action,
    }


def _default_visual_subtopic(state: dict[str, Any]) -> str | None:
    targets = state.get("target_subtopic_ids") or []
    if isinstance(targets, list):
        for target in targets:
            cleaned = str(target).strip()
            if cleaned:
                return cleaned
    return None


def build_visualize_tools(db_path: Path) -> list[Any]:
    """Create LangGraph tools that persist and embed self-contained Visual Artifacts."""

    @tool
    def generate_visual_artifact(
        title: str,
        description: str,
        html_content: str,
        css_content: str = "",
        js_content: str = "",
        shared_css_tokens_enabled: bool = True,
        subtopic_id: str | None = None,
        artifact_id: str | None = None,
        state: Annotated[dict[str, Any], InjectedState] = {},  # noqa: B006
    ) -> str:
        """Create or update a self-contained Visual Artifact (HTML/CSS/JS) for the active subject.

        Provide a concise title and description plus complete HTML, CSS, and JS content that
        runs offline inside a sandboxed iframe (no external scripts, stylesheets, fonts, or
        network calls). Pass an existing artifact_id to update that artifact in place. Pass
        subtopic_id explicitly when multiple target subtopics are active.
        """
        clean_artifact_id = (artifact_id or "").strip() or None
        requested_subtopic = (subtopic_id or "").strip() or None
        with closing(connect_db(db_path)) as con:
            subject_id = _resolve_subject_id(con, state)
            if not subject_id:
                return _tool_error(
                    "SUBJECT_NOT_FOUND",
                    "No active subject_id available.",
                    "subject_id",
                )
            try:
                if clean_artifact_id is not None:
                    existing = fetch_visual_artifact(
                        con, clean_artifact_id, subject_id=subject_id
                    )
                    if existing is None:
                        return _tool_error(
                            "ARTIFACT_NOT_FOUND",
                            f"Visual artifact '{clean_artifact_id}' not found "
                            f"in subject '{subject_id}'.",
                            "artifact_id",
                        )
                    updates: dict[str, Any] = {
                        "title": title,
                        "description": description,
                        "html_content": html_content,
                        "css_content": css_content,
                        "js_content": js_content,
                        "shared_css_tokens_enabled": shared_css_tokens_enabled,
                    }
                    if requested_subtopic is not None:
                        updates["subtopic_id"] = requested_subtopic
                    elif existing.get("subtopic_id") is None:
                        fallback_subtopic = _default_visual_subtopic(state)
                        if fallback_subtopic:
                            updates["subtopic_id"] = fallback_subtopic
                    artifact = update_visual_artifact(
                        con, clean_artifact_id, subject_id, updates
                    )
                    assert artifact is not None
                    action = "updated"
                else:
                    resolved_subtopic = requested_subtopic or _default_visual_subtopic(state)
                    if not resolved_subtopic:
                        return _tool_error(
                            "VALIDATION_ERROR",
                            "subtopic_id is required to create a Visual Artifact "
                            "when the session has no active target subtopic.",
                            "subtopic_id",
                        )
                    artifact = create_visual_artifact(
                        con,
                        subject_id,
                        title=title,
                        description=description,
                        subtopic_id=resolved_subtopic,
                        html_content=html_content,
                        css_content=css_content,
                        js_content=js_content,
                        shared_css_tokens_enabled=shared_css_tokens_enabled,
                    )
                    action = "created"
            except ValueError as exc:
                return _tool_error("ARTIFACT_INVALID", str(exc))
        record_visual_artifact_event(
            db_path,
            session_id=state.get("session_id"),
            subject_id=subject_id,
            artifact=artifact,
            action=action,
        )
        return json.dumps(
            _visual_artifact_payload(artifact, action=action),
            ensure_ascii=False,
        )

    @tool
    def reference_visual_artifact(
        artifact_id: str,
        state: Annotated[dict[str, Any], InjectedState] = {},  # noqa: B006
    ) -> str:
        """Embed an existing Visual Artifact by ID inline in the current session."""
        clean_id = (artifact_id or "").strip()
        if not clean_id:
            return _tool_error(
                "VALIDATION_ERROR", "artifact_id is required.", "artifact_id"
            )
        with closing(connect_db(db_path)) as con:
            subject_id = _resolve_subject_id(con, state)
            if not subject_id:
                return _tool_error(
                    "SUBJECT_NOT_FOUND",
                    "No active subject_id available.",
                    "subject_id",
                )
            existing = fetch_visual_artifact(con, clean_id, subject_id=subject_id)
            if existing is None:
                return _tool_error(
                    "ARTIFACT_NOT_FOUND",
                    f"Visual artifact '{clean_id}' not found in subject '{subject_id}'.",
                    "artifact_id",
                )
        record_visual_artifact_event(
            db_path,
            session_id=state.get("session_id"),
            subject_id=subject_id,
            artifact=existing,
            action="referenced",
        )
        return json.dumps(
            _visual_artifact_payload(existing, action="referenced"),
            ensure_ascii=False,
        )

    @tool
    def get_visual_artifact(
        artifact_id: str,
        state: Annotated[dict[str, Any], InjectedState] = {},  # noqa: B006
    ) -> str:
        """Read the current content of an existing Visual Artifact before updating it."""
        clean_id = (artifact_id or "").strip()
        if not clean_id:
            return _tool_error(
                "VALIDATION_ERROR", "artifact_id is required.", "artifact_id"
            )
        with closing(connect_db(db_path)) as con:
            subject_id = _resolve_subject_id(con, state)
            if not subject_id:
                return _tool_error(
                    "SUBJECT_NOT_FOUND",
                    "No active subject_id available.",
                    "subject_id",
                )
            existing = fetch_visual_artifact(con, clean_id, subject_id=subject_id)
            if existing is None:
                return _tool_error(
                    "ARTIFACT_NOT_FOUND",
                    f"Visual artifact '{clean_id}' not found in subject '{subject_id}'.",
                    "artifact_id",
                )
        return json.dumps(existing, ensure_ascii=False)

    return [generate_visual_artifact, reference_visual_artifact, get_visual_artifact]


def build_visualize_agent_tool(db_path: Path, model_resolver: Any) -> Any:
    """Create a tool that invokes the dedicated `visualize` LangGraph agent as a sub-agent."""

    @tool
    async def visualize(
        concept: str,
        artifact_id: str | None = None,
        subtopic_id: str | None = None,
        state: Annotated[dict[str, Any], InjectedState] = {},  # noqa: B006
    ) -> str:
        """Invoke the dedicated `visualize` agent to create or update a Visual Artifact.

        Provide a concise prompt describing the diagram, animation, or simulation to create
        or how to revise the existing artifact. Pass `artifact_id` to update an existing
        Visual Artifact in place, and `subtopic_id` when more than one target subtopic is active.
        """
        clean_concept = (concept or "").strip()
        if not clean_concept:
            return _tool_error("VALIDATION_ERROR", "concept is required.", "concept")
        provider_id = str(state.get("provider_id") or "").strip()
        model_id = str(state.get("model_id") or "").strip()
        if not provider_id or not model_id:
            return _tool_error(
                "VALIDATION_ERROR",
                "Provider and model are required to run visualize.",
                "provider_id",
            )
        session_id = str(state.get("session_id") or "").strip()
        subject_id = str(state.get("subject_id") or "").strip()
        targets = [
            str(item).strip()
            for item in (state.get("target_subtopic_ids") or [])
            if str(item).strip()
        ]
        requested_subtopic = (subtopic_id or "").strip()
        if requested_subtopic:
            targets = [requested_subtopic]
        requested_artifact_id = (artifact_id or "").strip() or None
        visual_session_id = (
            f"{session_id}{VISUALIZE_SESSION_SUFFIX}" if session_id else "visualize"
        )

        from app.runtime.visualize_graph import build_visualize_graph

        graph = build_visualize_graph(
            None,
            db_path=db_path,
            model_resolver=model_resolver,
        )
        visual_input: dict[str, Any] = {
            "messages": [HumanMessage(content=clean_concept)],
            "provider_id": provider_id,
            "model_id": model_id,
            "session_id": visual_session_id,
            "subject_id": subject_id,
            "target_subtopic_ids": targets,
            "artifact_id": requested_artifact_id,
        }
        result_state = await graph.ainvoke(visual_input)
        messages = list(result_state.get("messages") or [])
        for message in reversed(messages):
            if not isinstance(message, ToolMessage):
                continue
            content = message.content
            if not isinstance(content, str):
                continue
            try:
                payload = json.loads(content)
            except json.JSONDecodeError:
                continue
            if (
                isinstance(payload, dict)
                and payload.get("artifact_id")
                and payload.get("kind") == "visual_artifact"
                and "html_content" in payload
            ):
                return json.dumps(payload, ensure_ascii=False)
        reply = ""
        for message in reversed(messages):
            if getattr(message, "type", None) == "ai":
                reply = str(getattr(message, "content", "") or "").strip()
                if reply:
                    break
        return json.dumps(
            {
                "status": "error",
                "error": "The visualize agent did not produce a Visual Artifact.",
                "message": "The visualize agent did not produce a Visual Artifact.",
                "code": "VISUALIZE_FAILED",
                "field": None,
                "side_effect": "none",
                "allowed_actions": ["retry", "report_failure"],
                "reply": reply,
            },
            ensure_ascii=False,
        )

    return visualize


def build_resource_agent_tool(
    db_path: Path,
    model_resolver: Any | None,
    *,
    http_transport: Any | None = None,
    allowed_roots: Any | None = None,
) -> Any:
    """Create the stateless Resource Agent study tool bound to local subject material."""

    @tool
    async def consult_resource_agent(
        intent: str = "",
        question: str = "",
        teaching_context: str = "",
        material_types: list[str] | None = None,
        depth: str = "standard",
        response_budget: int | None = None,
        subject_id: str | None = None,
        target_subtopic_ids: list[str] | None = None,
        state: Annotated[dict[str, Any], InjectedState] = {},  # noqa: B006
    ) -> str:
        """Consult the stateless Resource Agent for local cited teaching material.

        Use this tool only for related learning needs within the active subtopic scope; never use
        it for unrelated material or to add off-topic material. Pass the teaching intent, the
        question or concept needed, the current teaching context, desired material types (claims,
        glossary, resource excerpt, lesson_page, notes, record, anchor, card, artifact reference),
        desired depth, and a response budget in characters. Never pass or expect session transcript
        content.
        """
        from app.runtime.resource_agent import (
            build_resource_web_researcher,
            execute_resource_agent,
        )

        raw_request: dict[str, Any] = {
            "intent": intent,
            "question": question,
            "teaching_context": teaching_context,
            "material_types": material_types,
            "depth": depth,
            "response_budget": response_budget,
            "subject_id": subject_id,
            "target_subtopic_ids": target_subtopic_ids,
        }
        payload = await execute_resource_agent(
            db_path,
            raw_request=raw_request,
            state=state,
            model_resolver=model_resolver,
            web_researcher=build_resource_web_researcher(
                db_path,
                model_resolver=model_resolver,
                http_transport=http_transport,
                allowed_roots=allowed_roots,
            ),
        )
        return json.dumps(payload, ensure_ascii=False)


    return consult_resource_agent


def build_study_tools(
    db_path: Path,
    *,
    model_resolver: Any | None = None,
    include_topic_context: bool = True,
    include_resource_agent: bool = False,
    include_artifact_read: bool = False,
    http_transport: Any | None = None,
    allowed_roots: Any | None = None,
) -> list[Any]:
    """Create direct-Python LangGraph study tools bound to db_path."""

    @tool
    def get_topic_context(
        subtopic_id: str,
        state: Annotated[dict[str, Any], InjectedState] = {},  # noqa: B006
    ) -> str:
        """Load the deterministic Topic Context for a subtopic in the active subject."""
        with closing(connect_db(db_path)) as con:
            subject_id = _resolve_subject_id(con, state)
            if not subject_id:
                return _tool_error(
                    "SUBJECT_NOT_FOUND",
                    "No active subject_id available.",
                    "subject_id",
                )
            try:
                ctx = load_topic_context(con, subject_id, subtopic_id)
            except ApiProblem as exc:
                return _tool_error(exc.code, exc.message, exc.field)
            return json.dumps(ctx.to_dict(), ensure_ascii=False)

    @tool
    def save_teaching_anchor(
        subtopic_id: str,
        title: str,
        scenario: str | None = None,
        explanation_hook: str | None = None,
        mental_model: str | None = None,
        anchor_id: str | None = None,
        expected_revision: Annotated[int | None, Field(ge=1)] = None,
        state: Annotated[dict[str, Any], InjectedState] = {},  # noqa: B006
    ) -> str:
        """Save a Teaching Anchor. In Learn, propose an edit by passing its ID and observed revision."""
        clean_title = (title or "").strip()
        if not clean_title:
            return _tool_error(
                "VALIDATION_ERROR",
                "Teaching anchor title is required.",
                "title",
            )
        now_iso = utc_now_iso()
        operation = state.get("anchor_operation")
        if anchor_id is not None and (operation is None or expected_revision is None):
            return _tool_error(
                "VALIDATION_ERROR", "Editing requires Learn approval and the observed revision.",
                "expected_revision",
            )
        if anchor_id is None and expected_revision is not None:
            return _tool_error("VALIDATION_ERROR", "Pass the ID of the anchor to edit.", "anchor_id")
        if anchor_id is not None and not state.get("anchor_edits_approved"):
            return json.dumps({"status": "skipped", "message": "Anchor edit was not approved."})
        with closing(connect_db(db_path)) as con:
            with con:
                subject_id = _resolve_subject_id(con, state)
                if not subject_id:
                    return _tool_error(
                        "SUBJECT_NOT_FOUND",
                        "No active subject_id available.",
                        "subject_id",
                    )
                def write_anchor() -> str:
                    fields = {
                        "title": clean_title, "scenario": scenario,
                        "explanation_hook": explanation_hook, "mental_model": mental_model,
                    }
                    previous = None
                    if anchor_id is not None:
                        previous, current = edit_teaching_anchor(
                            con, subject_id, anchor_id, fields,
                            expected_revision=expected_revision, subtopic_id=subtopic_id,
                        )
                    else:
                        sub_row = con.execute(
                            "SELECT id FROM subtopics WHERE id = ? AND subject_id = ?",
                            (subtopic_id, subject_id),
                        ).fetchone()
                        if sub_row is None:
                            raise ApiProblem(
                                404, "SUBTOPIC_NOT_FOUND",
                                f"Subtopic '{subtopic_id}' not found in subject '{subject_id}'.",
                                field="subtopic_id",
                            )
                        new_id = f"anc-{uuid.uuid4().hex[:12]}"
                        session_id = _resolve_optional_session_id(con, subject_id, state)
                        current = {
                            **{key: value or "" for key, value in fields.items()},
                            "id": new_id, "subtopic_id": subtopic_id, "session_id": session_id,
                            "revision": 1,
                        }
                        con.execute(
                            """
                            INSERT INTO teaching_anchors (
                                id, subject_id, subtopic_id, session_id,
                                title, scenario, explanation_hook, mental_model,
                                created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                new_id, subject_id, subtopic_id, session_id, clean_title,
                                current["scenario"], current["explanation_hook"], current["mental_model"],
                                now_iso, now_iso,
                            ),
                        )
                    return json.dumps(
                        {
                            "entity_type": "teaching_anchor",
                            "entity_id": current["id"],
                            "action": "created" if previous is None else "updated",
                            "subject_id": subject_id,
                            "subtopic_id": subtopic_id,
                            "previous_state": previous,
                            "current_state": current,
                        },
                        ensure_ascii=False,
                    )

                try:
                    if operation is not None:
                        return commit_anchor_operation(con, operation, write_anchor)
                    return write_anchor()
                except ApiProblem as exc:
                    con.rollback()
                    return _tool_error(exc.code, exc.message, exc.field)

    @tool
    def upsert_note(
        subtopic_id: str,
        title: str,
        content_markdown: str,
        state: Annotated[dict[str, Any], InjectedState] = {},  # noqa: B006
    ) -> str:
        """Create or update the concise markdown note for a subtopic, returning undo metadata."""
        now_iso = utc_now_iso()
        with closing(connect_db(db_path)) as con:
            with con:
                subject_id = _resolve_subject_id(con, state)
                if not subject_id:
                    return _tool_error(
                        "SUBJECT_NOT_FOUND",
                        "No active subject_id available.",
                        "subject_id",
                    )
                sub_row = con.execute(
                    "SELECT id FROM subtopics WHERE id = ? AND subject_id = ?",
                    (subtopic_id, subject_id),
                ).fetchone()
                if sub_row is None:
                    return _tool_error(
                        "SUBTOPIC_NOT_FOUND",
                        f"Subtopic '{subtopic_id}' not found in subject '{subject_id}'.",
                        "subtopic_id",
                    )
                existing = con.execute(
                    "SELECT id, title, content_markdown FROM notes WHERE subject_id = ? AND subtopic_id = ?",
                    (subject_id, subtopic_id),
                ).fetchone()
                previous_state: dict[str, Any] | None = None
                action = "created"
                note_id = f"note-{uuid.uuid4().hex[:12]}"
                if existing is not None:
                    action = "updated"
                    note_id = str(existing["id"])
                    previous_state = {
                        "title": str(existing["title"] or ""),
                        "content_markdown": str(existing["content_markdown"] or ""),
                    }
                    con.execute(
                        """
                        UPDATE notes
                        SET title = ?, content_markdown = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (title, content_markdown, now_iso, note_id),
                    )
                else:
                    con.execute(
                        """
                        INSERT INTO notes (
                            id, subject_id, subtopic_id, title, content_markdown, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (note_id, subject_id, subtopic_id, title, content_markdown, now_iso, now_iso),
                    )
        return json.dumps(
            {
                "entity_type": "note",
                "entity_id": note_id,
                "action": action,
                "subject_id": subject_id,
                "subtopic_id": subtopic_id,
                "previous_state": previous_state,
                "current_state": {
                    "id": note_id,
                    "title": title,
                    "content_markdown": content_markdown,
                    "subtopic_id": subtopic_id,
                },
            },
            ensure_ascii=False,
        )

    @tool
    def create_flashcard(
        front: str,
        back: str,
        subtopic_id: str | None = None,
        state: Annotated[dict[str, Any], InjectedState] = {},  # noqa: B006
    ) -> str:
        """Create a flashcard due immediately with default interval_days=1 and streak=0."""
        now_iso = utc_now_iso()
        card_id = f"card-{uuid.uuid4().hex[:12]}"
        clean_subtopic = (subtopic_id or "").strip() or None
        with closing(connect_db(db_path)) as con:
            with con:
                subject_id = _resolve_subject_id(con, state)
                if not subject_id:
                    return _tool_error(
                        "SUBJECT_NOT_FOUND",
                        "No active subject_id available.",
                        "subject_id",
                    )
                if clean_subtopic is not None:
                    sub_row = con.execute(
                        "SELECT id FROM subtopics WHERE id = ? AND subject_id = ?",
                        (clean_subtopic, subject_id),
                    ).fetchone()
                    if sub_row is None:
                        return _tool_error(
                            "SUBTOPIC_NOT_FOUND",
                            f"Subtopic '{clean_subtopic}' not found in subject '{subject_id}'.",
                            "subtopic_id",
                        )
                con.execute(
                    """
                    INSERT INTO flashcards (
                        id, subject_id, subtopic_id, front, back,
                        interval_days, streak, due_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 1, 0, ?, ?, ?)
                    """,
                    (card_id, subject_id, clean_subtopic, front, back, now_iso, now_iso, now_iso),
                )
        return json.dumps(
            {
                "entity_type": "flashcard",
                "entity_id": card_id,
                "action": "created",
                "subject_id": subject_id,
                "subtopic_id": clean_subtopic,
                "previous_state": None,
                "current_state": {
                    "id": card_id,
                    "front": front,
                    "back": back,
                    "subtopic_id": clean_subtopic,
                    "interval_days": 1,
                    "streak": 0,
                    "due_at": now_iso,
                },
            },
            ensure_ascii=False,
        )

    @tool
    def add_glossary_term(
        term: str,
        definition: str,
        tier: str = "must-know",
        cluster: str | None = None,
        ambiguity_note: str | None = None,
        aliases: list[str] | None = None,
        avoid: list[dict[str, str]] | list[str] | None = None,
        subtopic_id: str | None = None,
        state: Annotated[dict[str, Any], InjectedState] = {},  # noqa: B006
    ) -> str:
        """Create or update a subject-scoped glossary term after the learner demonstrates understanding, returning undo metadata.

        Explain with plain, consistent wording first. Only promote or update a term here after the learner demonstrates understanding (resolved check or synthesis or evidenced assessment); never promote a term on first mention. Records the active Session/subtopic introduction provenance on the term.
        """
        clean_term = (term or "").strip()
        if not clean_term:
            return _tool_error(
                "VALIDATION_ERROR", "Glossary term is required.", "term"
            )
        clean_tier = tier if tier in {"must-know", "recognise", "incidental"} else "must-know"
        clean_cluster = _clean_optional_glossary_text(cluster)
        clean_ambiguity = _clean_optional_glossary_text(ambiguity_note)
        term_key = canonical_term_key(clean_term)
        now_iso = utc_now_iso()
        clean_subtopic = (subtopic_id or "").strip() or None
        normalized_avoid = _normalize_avoid_items(avoid) if avoid is not None else None

        with closing(connect_db(db_path)) as con:
            subject_id = _resolve_subject_id(con, state)
            if not subject_id:
                return _tool_error(
                    "SUBJECT_NOT_FOUND",
                    "No active subject_id available.",
                    "subject_id",
                )
            try:
                con.execute("BEGIN IMMEDIATE")
                con.execute(
                    """
                    INSERT INTO glossaries (subject_id, schema_version, updated_at)
                    VALUES (?, 1, ?)
                    ON CONFLICT(subject_id) DO UPDATE SET updated_at = excluded.updated_at
                    """,
                    (subject_id, now_iso),
                )
                if clean_subtopic is None:
                    targets = state.get("target_subtopic_ids") or []
                    if isinstance(targets, list) and len(targets) == 1:
                        clean_subtopic = str(targets[0]).strip() or None
                if clean_subtopic is not None:
                    exists_sub = con.execute(
                        "SELECT id FROM subtopics WHERE id = ? AND subject_id = ?",
                        (clean_subtopic, subject_id),
                    ).fetchone()
                    if exists_sub is None:
                        clean_subtopic = None
                session_id = _resolve_optional_session_id(con, subject_id, state)
                existing = con.execute(
                    "SELECT * FROM glossary_terms WHERE subject_id = ? AND term_key = ?",
                    (subject_id, term_key),
                ).fetchone()

                if existing is not None:
                    term_id = int(existing["id"])
                    prev_aliases = [
                        str(r["alias"])
                        for r in con.execute(
                            "SELECT alias FROM glossary_aliases WHERE term_id = ? ORDER BY position ASC",
                            (term_id,),
                        ).fetchall()
                    ]
                    prev_avoid = [
                        {"term": str(r["term"]), "why": str(r["why"] or "")}
                        for r in con.execute(
                            "SELECT term, why FROM glossary_avoid WHERE term_id = ? ORDER BY position ASC",
                            (term_id,),
                        ).fetchall()
                    ]
                    prev_cluster = existing["cluster"]
                    prev_ambiguity = existing["ambiguity_note"]
                    prev_intro_subtopic = existing["introduced_subtopic_id"]
                    prev_intro_session = existing["introduced_session_id"]
                    prev_intro_timestamp = existing["introduced_timestamp"]
                    previous_state: dict[str, Any] | None = {
                        "term": str(existing["term"]),
                        "definition": str(existing["definition"]),
                        "tier": str(existing["tier"]),
                        "cluster": prev_cluster,
                        "ambiguity_note": prev_ambiguity,
                        "aliases": prev_aliases,
                        "avoid": prev_avoid,
                        "introduced_subtopic_id": prev_intro_subtopic,
                        "introduced_session_id": prev_intro_session,
                        "introduced_timestamp": prev_intro_timestamp,
                    }
                    action = "updated"
                    next_cluster = clean_cluster if cluster is not None else prev_cluster
                    next_ambiguity = clean_ambiguity if ambiguity_note is not None else prev_ambiguity
                    intro_sub = (
                        str(prev_intro_subtopic)
                        if prev_intro_subtopic is not None
                        else clean_subtopic
                    )
                    intro_session = (
                        str(prev_intro_session)
                        if prev_intro_session is not None
                        else session_id
                    )
                    intro_timestamp = (
                        str(prev_intro_timestamp)
                        if prev_intro_timestamp is not None
                        else (now_iso if intro_session else None)
                    )
                    con.execute(
                        """
                        UPDATE glossary_terms
                        SET term = ?, definition = ?, tier = ?,
                            cluster = ?, ambiguity_note = ?,
                            introduced_subtopic_id = ?, introduced_session_id = ?,
                            introduced_timestamp = ?, updated_at = ?
                        WHERE id = ? AND subject_id = ?
                        """,
                        (
                            clean_term,
                            definition,
                            clean_tier,
                            next_cluster,
                            next_ambiguity,
                            intro_sub,
                            intro_session,
                            intro_timestamp,
                            now_iso,
                            term_id,
                            subject_id,
                        ),
                    )
                    next_aliases = list(aliases) if aliases is not None else prev_aliases
                    next_avoid = normalized_avoid if normalized_avoid is not None else prev_avoid
                    if aliases is not None:
                        replace_list_rows(con, "glossary_aliases", "term_id", term_id, "alias", next_aliases)
                    if normalized_avoid is not None:
                        con.execute("DELETE FROM glossary_avoid WHERE term_id = ?", (term_id,))
                        con.executemany(
                            "INSERT INTO glossary_avoid (term_id, position, term, why) VALUES (?, ?, ?, ?)",
                            [(term_id, idx, a["term"], a["why"]) for idx, a in enumerate(next_avoid)],
                        )
                else:
                    previous_state = None
                    action = "created"
                    intro_sub = clean_subtopic
                    intro_session = session_id
                    intro_timestamp = now_iso if intro_session else None
                    next_cluster = clean_cluster
                    next_ambiguity = clean_ambiguity
                    next_pos = int(
                        con.execute(
                            "SELECT COALESCE(MAX(position), -1) + 1 FROM glossary_terms WHERE subject_id = ?",
                            (subject_id,),
                        ).fetchone()[0]
                    )
                    cur = con.execute(
                        """
                        INSERT INTO glossary_terms (
                            subject_id, position, term_key, term, definition, tier,
                            cluster, ambiguity_note,
                            introduced_subtopic_id, introduced_session_id, introduced_timestamp,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            subject_id,
                            next_pos,
                            term_key,
                            clean_term,
                            definition,
                            clean_tier,
                            next_cluster,
                            next_ambiguity,
                            intro_sub,
                            intro_session,
                            intro_timestamp,
                            now_iso,
                            now_iso,
                        ),
                    )
                    term_id = int(cur.lastrowid)
                    next_aliases = list(aliases) if aliases is not None else []
                    next_avoid = normalized_avoid if normalized_avoid is not None else []
                    if next_aliases:
                        replace_list_rows(con, "glossary_aliases", "term_id", term_id, "alias", next_aliases)
                    if next_avoid:
                        con.executemany(
                            "INSERT INTO glossary_avoid (term_id, position, term, why) VALUES (?, ?, ?, ?)",
                            [(term_id, idx, a["term"], a["why"]) for idx, a in enumerate(next_avoid)],
                        )
                clean_subtopic = intro_sub
                con.commit()
            except Exception:
                con.rollback()
                raise

        return json.dumps(
            {
                "entity_type": "glossary_term",
                "entity_id": term_id,
                "action": action,
                "subject_id": subject_id,
                "subtopic_id": clean_subtopic,
                "previous_state": previous_state,
                "current_state": {
                    "id": term_id,
                    "term": clean_term,
                    "definition": definition,
                    "tier": clean_tier,
                    "cluster": next_cluster,
                    "ambiguity_note": next_ambiguity,
                    "aliases": next_aliases,
                    "avoid": next_avoid,
                    "introduced_subtopic_id": intro_sub,
                    "introduced_session_id": intro_session,
                    "introduced_timestamp": intro_timestamp,
                },
            },
            ensure_ascii=False,
        )

    @tool
    def record_assessment(
        subtopic_id: str,
        score: float,
        context: str = "interview",
        kind: str = "application",
        independence: str = "independent",
        unseen_scenario: bool = True,
        follow_up: str = "handled",
        hints: int = 0,
        concept: str = "",
        answer_summary: str = "",
        rationale: str = "",
        subject_id: str = "",
        session_id: str = "",
        state: Annotated[dict[str, Any], InjectedState] = {},  # noqa: B006
    ) -> str | dict[str, Any]:
        """Propose an assessment evidence record; pauses via interrupt() for learner confirmation."""
        return propose_and_record_assessment(
            db_path,
            subtopic_id=subtopic_id,
            score=score,
            context=context,
            kind=kind,
            independence=independence,
            unseen_scenario=unseen_scenario,
            follow_up=follow_up,
            hints=hints,
            concept=concept,
            answer_summary=answer_summary,
            rationale=rationale,
            subject_id=subject_id,
            session_id=session_id,
            state=state,
        )

    @tool(description=learning_record_tool_description())
    def record_learning_record(
        title: str,
        what_learned: str,
        teaching_implication: str,
        record_type: str = "understanding",
        source: str = "agent",
        slug: str | None = None,
        evidence_ids: list[str] | None = None,
        session_ids: list[str] | None = None,
        subtopic_ids: list[str] | None = None,
        outcome_ids: list[str] | None = None,
        misconception_id: str | None = None,
        resolution: str | None = None,
        data: dict[str, Any] | None = None,
        supersedes_id: str | None = None,
        state: Annotated[dict[str, Any], InjectedState] = {},  # noqa: B006
    ) -> str:
        """Create or supersede a Subject Learning Record at a qualifying moment."""
        with closing(connect_db(db_path)) as con:
            subject_id = _resolve_subject_id(con, state)
            if not subject_id:
                return _tool_error(
                    "SUBJECT_NOT_FOUND", "No active subject_id available.", "subject_id"
                )
            session_id = str(state.get("session_id") or "").strip()
            provenance: dict[str, Any] = {}
            current_session_id: str | None = None
            if session_id:
                srow = con.execute(
                    "SELECT mode FROM sessions WHERE id = ? AND subject_id = ?",
                    (session_id, subject_id),
                ).fetchone()
                if srow is not None:
                    current_session_id = session_id
                    provenance = {
                        "mode": str(srow["mode"] or ""),
                        "session_id": session_id,
                    }
            clean_misconception = (misconception_id or "").strip() or None
            clean_resolution = (resolution or "").strip()
            effective_session_ids = session_ids
            no_evidence = evidence_ids is None or (
                isinstance(evidence_ids, list) and not evidence_ids
            )
            no_sessions = session_ids is None or (
                isinstance(session_ids, list) and not session_ids
            )
            if (
                (record_type == "prior_knowledge" or source == "learner_requested")
                and no_evidence
                and no_sessions
                and current_session_id is not None
            ):
                effective_session_ids = [current_session_id]
            resolved_misconception: dict[str, Any] | None = None
            write_field: str | None = None
            try:
                con.execute("BEGIN IMMEDIATE")
                record = create_learning_record(
                    con,
                    subject_id,
                    title=title,
                    what_learned=what_learned,
                    teaching_implication=teaching_implication,
                    slug=slug,
                    record_type=record_type,
                    source=source,
                    evidence_ids=evidence_ids,
                    session_ids=effective_session_ids,
                    subtopic_ids=subtopic_ids,
                    outcome_ids=outcome_ids,
                    author="agent",
                    provenance=provenance,
                    data=data,
                    supersedes_id=supersedes_id,
                    allow_mission_change=False,
                    require_support=True,
                    misconception_id=clean_misconception,
                    resolution=clean_resolution,
                )
                if clean_misconception is not None:
                    write_field = "misconception_id"
                    resolved_misconception = resolve_misconception(
                        con,
                        subject_id,
                        clean_misconception,
                        resolution=clean_resolution,
                        learning_record_id=record["id"],
                    )
                    write_field = None
                con.commit()
            except LearningRecordError as exc:
                if con.in_transaction:
                    con.rollback()
                return _tool_error(exc.code, exc.message, exc.field)
            except sqlite3.Error:
                if con.in_transaction:
                    con.rollback()
                return _tool_error(
                    "DATABASE_WRITE_FAILED",
                    "Could not save the Learning Record; nothing was changed.",
                    write_field,
                )
        acknowledgement: dict[str, Any] = {
            "status": "recorded",
            "action": "created" if record["supersedes_id"] is None else "superseded",
            "record_id": record["id"],
            "display_id": record["display_id"],
            "record_number": record["record_number"],
            "supersedes_id": record["supersedes_id"],
        }
        if resolved_misconception is not None:
            acknowledgement["misconception_id"] = resolved_misconception["id"]
            acknowledgement["misconception_status"] = resolved_misconception["status"]
        return json.dumps(acknowledgement, ensure_ascii=False)

    visualize_tools = {tool.name: tool for tool in build_visualize_tools(db_path)}
    if model_resolver is not None:
        visualization_tools = [
            visualize_tools["reference_visual_artifact"],
            build_visualize_agent_tool(db_path, model_resolver),
        ]
        if include_artifact_read:
            visualization_tools.append(visualize_tools["get_visual_artifact"])
    else:
        visualization_tools = list(visualize_tools.values())

    return [
        *([get_topic_context] if include_topic_context else []),
        *(
            [
                build_resource_agent_tool(
                    db_path,
                    model_resolver,
                    http_transport=http_transport,
                    allowed_roots=allowed_roots,
                )
            ]
            if include_resource_agent
            else []
        ),
        save_teaching_anchor,
        upsert_note,
        create_flashcard,
        add_glossary_term,
        record_assessment,
        record_learning_record,
        *visualization_tools,
    ]
