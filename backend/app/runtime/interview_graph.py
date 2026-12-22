"""Subject-adaptive `interview` LangGraph agent with interrupt-gated evidence recording."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langchain_core.messages import BaseMessage, SystemMessage
from langchain_core.tools import tool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import InjectedState, ToolNode, tools_condition
from langgraph.types import interrupt

from app.db import connect_db, load_json
from app.domain.evidence import record_assessment_evidence
from app.runtime.chat_graph import ModelResolver


class InterviewState(TypedDict, total=False):
    """Checkpointed state for the `interview` assessment graph."""

    messages: Annotated[list[BaseMessage], add_messages]
    provider_id: str
    model_id: str
    session_id: str
    subject_id: str
    target_subtopic_ids: list[str]


def _load_interview_context(
    db_path: Path,
    subject_id: str,
    target_subtopic_ids: list[str],
    session_id: str,
) -> dict[str, Any]:
    """Read Subject goal, milestones, and target subtopic context directly from SQLite."""
    with closing(connect_db(db_path)) as con:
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

        subj_row = con.execute(
            "SELECT id, title, description, goal_json, milestones_json FROM subjects WHERE id = ?",
            (resolved_subject_id,),
        ).fetchone()
        subject_info: dict[str, Any] = {
            "id": resolved_subject_id,
            "title": str(subj_row["title"]) if subj_row else resolved_subject_id,
            "description": str(subj_row["description"] or "") if subj_row else "",
            "goal": load_json(subj_row["goal_json"], {}) if subj_row else {},
            "milestones": load_json(subj_row["milestones_json"], []) if subj_row else [],
        }

        subtopics_info: list[dict[str, Any]] = []
        for sid in resolved_targets:
            row = con.execute(
                """
                SELECT s.id, s.title, s.description, s.tier, s.outcomes_json,
                       COALESCE(p.mastery, 0.0) AS mastery,
                       COALESCE(p.confidence, 0.0) AS confidence,
                       COALESCE(p.assessments, 0) AS assessments,
                       p.next_review_at
                FROM subtopics s
                LEFT JOIN progress_subtopics p ON p.subtopic_id = s.id
                WHERE s.id = ? AND s.subject_id = ?
                """,
                (sid, resolved_subject_id),
            ).fetchone()
            if row is None:
                continue

            kp_claims: list[str] = []
            kp_row = con.execute(
                """
                SELECT pack_id, active_revision FROM knowledge_packs
                WHERE subject_id = ? AND subtopic_id = ? AND status = 'active'
                """,
                (resolved_subject_id, sid),
            ).fetchone()
            if kp_row is not None and kp_row["active_revision"] is not None:
                claims = con.execute(
                    """
                    SELECT statement FROM knowledge_pack_claims
                    WHERE pack_id = ? AND revision = ?
                    ORDER BY position ASC
                    LIMIT 6
                    """,
                    (kp_row["pack_id"], int(kp_row["active_revision"])),
                ).fetchall()
                kp_claims = [str(c["statement"]) for c in claims]

            note_row = con.execute(
                "SELECT title, content_markdown FROM notes WHERE subject_id = ? AND subtopic_id = ?",
                (resolved_subject_id, sid),
            ).fetchone()
            note_excerpt = ""
            if note_row is not None:
                body = str(note_row["content_markdown"] or "").strip()
                note_excerpt = body[:600]

            anchor_rows = con.execute(
                """
                SELECT title, explanation_hook, scenario FROM teaching_anchors
                WHERE subject_id = ? AND subtopic_id = ?
                ORDER BY updated_at DESC
                LIMIT 3
                """,
                (resolved_subject_id, sid),
            ).fetchall()
            anchors = [
                {
                    "title": str(a["title"]),
                    "hook": str(a["explanation_hook"] or a["scenario"] or ""),
                }
                for a in anchor_rows
            ]

            subtopics_info.append(
                {
                    "id": str(row["id"]),
                    "title": str(row["title"]),
                    "description": str(row["description"] or ""),
                    "tier": str(row["tier"] or "core"),
                    "outcomes": load_json(row["outcomes_json"], {}),
                    "mastery": float(row["mastery"]),
                    "confidence": float(row["confidence"]),
                    "assessments": int(row["assessments"]),
                    "next_review_at": row["next_review_at"],
                    "knowledge_pack_claims": kp_claims,
                    "note_excerpt": note_excerpt,
                    "teaching_anchors": anchors,
                }
            )

    return {"subject": subject_info, "subtopics": subtopics_info}


def _build_interview_system_prompt(ctx: dict[str, Any]) -> str:
    subject = ctx["subject"]
    goal = subject.get("goal") if isinstance(subject.get("goal"), dict) else {}
    milestones = subject.get("milestones") if isinstance(subject.get("milestones"), list) else []
    subtopics = ctx.get("subtopics") or []

    purpose = str(goal.get("purpose") or "General mastery assessment").strip()
    urgency = str(goal.get("urgency") or "medium").strip()
    target_depth = str(goal.get("target_depth") or "practical").strip()
    coaching_profile = str(goal.get("coaching_profile") or "").strip()

    milestone_lines = []
    for m in milestones:
        if not isinstance(m, dict):
            continue
        label = str(m.get("label") or m.get("id") or "")
        level = m.get("default_level", 2)
        desc = str(m.get("description") or "").strip()
        suffix = f" — {desc}" if desc else ""
        milestone_lines.append(f"- {label} (target level {level}/4){suffix}")
    milestones_block = "\n".join(milestone_lines) if milestone_lines else "- No explicit milestones configured."

    subtopic_blocks = []
    for st in subtopics:
        lines = [
            f"### {st['title']} (`{st['id']}`, tier={st['tier']})",
            f"Prior mastery: {st['mastery']:.2f}/4 | confidence: {st['confidence']:.2f} | assessments: {st['assessments']}",
        ]
        if st["description"]:
            lines.append(f"Description: {st['description']}")
        if isinstance(st["outcomes"], dict) and st["outcomes"]:
            lines.append("Outcomes: " + "; ".join(f"{k}: {v}" for k, v in st["outcomes"].items()))
        if st["knowledge_pack_claims"]:
            lines.append("Knowledge Pack key claims:\n" + "\n".join(f"  - {c}" for c in st["knowledge_pack_claims"]))
        if st["teaching_anchors"]:
            lines.append(
                "Teaching Anchors:\n"
                + "\n".join(f"  - {a['title']}: {a['hook']}" for a in st["teaching_anchors"])
            )
        if st["note_excerpt"]:
            lines.append(f"Notes excerpt: {st['note_excerpt']}")
        subtopic_blocks.append("\n".join(lines))
    subtopics_section = "\n\n".join(subtopic_blocks) if subtopic_blocks else "No specific subtopics targeted yet."

    profile_line = f"Coaching tone/profile: {coaching_profile}\n" if coaching_profile else ""

    return (
        f"You are the adaptive `interview` assessment agent for the Subject **{subject['title']}** "
        f"(`{subject['id']}`).\n"
        f"Subject description: {subject['description'] or 'Not specified'}\n"
        f"Subject Goal: {purpose} (urgency={urgency}, target_depth={target_depth})\n"
        f"{profile_line}\n"
        "## Subject Mastery Milestones\n"
        f"{milestones_block}\n\n"
        "## 0–4 Assessment Rubric (adapted to this Subject Goal)\n"
        f"- **0**: No recall or fundamentally incorrect mental model for '{purpose}'.\n"
        "- **1**: Partial recognition or fragments; needs substantial hints.\n"
        "- **2**: Core idea understood with minor gaps, ambiguity, or missed follow-up.\n"
        "- **3**: Solid independent application on an unseen scenario with follow-up handled cleanly.\n"
        "- **4**: Crisp mastery with trade-offs, edge cases, and clear reasoning aligned to target depth.\n\n"
        "## Evidence Context Rules\n"
        "Choose the most accurate evidence context for every `record_assessment` call:\n"
        "- `diagnostic`: **NON-SCORING** baseline or warm-up check (weight 0.0; never penalizes mastery, confidence, or review schedule).\n"
        "- `formative`: Practice check during learning (partial weight, no confidence credit).\n"
        "- `immediate_correction`: Re-check right after feedback (low weight, no confidence credit).\n"
        "- `interview`: Full independent assessment against this Subject's goal and rubric.\n"
        "- `retention`: Delayed spaced recall check from prior teaching (>= 24h earlier).\n\n"
        "Always confirm proposed assessments by calling `record_assessment` (the learner will review, "
        "optionally override score/context/fields, or skip before anything is saved).\n\n"
        "## Target Subtopics & Context\n"
        f"{subtopics_section}"
    )


def build_interview_graph(
    checkpointer: BaseCheckpointSaver | None,
    *,
    db_path: Path,
    model_resolver: ModelResolver | None = None,
) -> CompiledStateGraph:
    """Compile the Subject-adaptive `interview` LangGraph agent."""

    @tool
    def get_subtopic_status(
        subtopic_id: str,
        subject_id: str = "",
        state: Annotated[dict[str, Any], InjectedState] = {},  # noqa: B006
    ) -> str:
        """Read current mastery, confidence, assessment count, schedule, and open misconceptions."""
        with closing(connect_db(db_path)) as con:
            sid = subject_id.strip() or str(state.get("subject_id") or "").strip()
            if sid:
                row = con.execute(
                    """
                    SELECT s.id, s.subject_id, s.title,
                           COALESCE(p.mastery, 0.0) AS mastery,
                           COALESCE(p.confidence, 0.0) AS confidence,
                           COALESCE(p.assessments, 0) AS assessments,
                           p.next_review_at
                    FROM subtopics s
                    LEFT JOIN progress_subtopics p ON p.subtopic_id = s.id
                    WHERE s.id = ? AND s.subject_id = ?
                    """,
                    (subtopic_id, sid),
                ).fetchone()
            else:
                row = con.execute(
                    """
                    SELECT s.id, s.subject_id, s.title,
                           COALESCE(p.mastery, 0.0) AS mastery,
                           COALESCE(p.confidence, 0.0) AS confidence,
                           COALESCE(p.assessments, 0) AS assessments,
                           p.next_review_at
                    FROM subtopics s
                    LEFT JOIN progress_subtopics p ON p.subtopic_id = s.id
                    WHERE s.id = ?
                    """,
                    (subtopic_id,),
                ).fetchone()
            if row is None:
                return json.dumps({"error": f"Subtopic '{subtopic_id}' not found."})
            misc_rows = con.execute(
                """
                SELECT id, text, status FROM misconceptions
                WHERE subject_id = ? AND subtopic_id = ? AND status = 'open'
                """,
                (str(row["subject_id"]), subtopic_id),
            ).fetchall()
        return json.dumps(
            {
                "subtopic_id": str(row["id"]),
                "subject_id": str(row["subject_id"]),
                "title": str(row["title"]),
                "mastery": float(row["mastery"]),
                "confidence": float(row["confidence"]),
                "assessments": int(row["assessments"]),
                "next_review_at": row["next_review_at"],
                "open_misconceptions": [
                    {"id": str(m["id"]), "text": str(m["text"])} for m in misc_rows
                ],
            }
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
    ) -> str:
        """Propose an assessment evidence record; pauses via interrupt() for learner confirmation."""
        with closing(connect_db(db_path)) as con:
            resolved_subject_id = subject_id.strip() or str(state.get("subject_id") or "").strip()
            resolved_session_id = session_id.strip() or str(state.get("session_id") or "").strip() or None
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
                return json.dumps({"error": f"Subtopic '{subtopic_id}' not found."})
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
            "concept": concept.strip() or f"outcome:{subtopic_id}:interview_ready",
            "answer_summary": answer_summary,
            "rationale": rationale,
        }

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

        if isinstance(decision, dict):
            if decision.get("action") == "skip" or decision.get("approved") is False:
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
                return json.dumps({"status": "error", "error": str(exc)})

        return json.dumps({"status": "recorded", **result})

    tools = [get_subtopic_status, record_assessment]

    async def call_model(state: InterviewState) -> dict[str, Any]:
        if model_resolver is None:
            raise RuntimeError("Model resolver is required to execute interview graph.")
        subject_id = str(state.get("subject_id") or "")
        session_id = str(state.get("session_id") or "")
        targets = list(state.get("target_subtopic_ids") or [])
        ctx = _load_interview_context(db_path, subject_id, targets, session_id)
        sys_prompt = _build_interview_system_prompt(ctx)

        model = model_resolver(
            str(state["provider_id"]),
            str(state["model_id"]),
            session_id,
        )
        runnable: Any = model
        if hasattr(model, "bind_tools"):
            runnable = model.bind_tools(tools)

        messages = [SystemMessage(content=sys_prompt), *list(state.get("messages") or [])]
        response = await runnable.ainvoke(messages)
        return {"messages": [response]}

    builder = StateGraph(InterviewState)
    builder.add_node("model", call_model)
    builder.add_node("tools", ToolNode(tools))
    builder.add_edge(START, "model")
    builder.add_conditional_edges(
        "model",
        tools_condition,
        {"tools": "tools", END: END},
    )
    builder.add_edge("tools", "model")
    return builder.compile(checkpointer=checkpointer)
