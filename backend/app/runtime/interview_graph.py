"""Subject-adaptive `interview` LangGraph agent with interrupt-gated evidence recording."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langchain_core.messages import BaseMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import InjectedState, ToolNode, tools_condition

from app.db import connect_db, load_json
from app.domain.mission import mission_is_defined, normalize_goal, render_mission_markdown
from app.domain.topic_context import format_glossary_prompt_line
from app.domain.topic_context import TopicContext, load_topic_context
from app.errors import ApiProblem
from app.progress import ProgressOwner, two_step_progress
from app.runtime._llm_json import extract_json_payload, extract_text_content
from app.runtime.chat_graph import ModelResolver
from app.runtime.assessments import (
    FORMAL_ASSESSMENT_GUIDANCE, FORMAL_ASSESSMENT_TOOL,
    assessment_tools_for_session, build_formal_assessment_tool, uses_formal_assessments,
)
from app.runtime.streaming import emit_progress
from app.runtime.study_questions import QUESTION_TOOL, build_question_tool
from app.runtime.study_tools import (
    build_study_tools,
    format_milestone_lines,
    learning_record_policy_prompt,
    resolve_session_subject_and_targets,
)


class InterviewState(TypedDict, total=False):
    """Checkpointed state for the `interview` assessment graph."""

    messages: Annotated[list[BaseMessage], add_messages]
    provider_id: str
    model_id: str
    session_id: str
    subject_id: str
    target_subtopic_ids: list[str]
    interaction_run_id: str


def _load_interview_context(
    db_path: Path,
    subject_id: str,
    target_subtopic_ids: list[str],
    session_id: str,
) -> dict[str, Any]:
    """Load Subject metadata, deterministic TopicContext per target, and current progress."""
    with closing(connect_db(db_path)) as con:
        resolved_subject_id, resolved_targets = resolve_session_subject_and_targets(
            con,
            subject_id,
            target_subtopic_ids,
            session_id,
        )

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

        contexts: list[dict[str, Any]] = []
        for sid in resolved_targets:
            try:
                tc: TopicContext = load_topic_context(con, resolved_subject_id, sid)
            except ApiProblem:
                continue
            prog_row = con.execute(
                """
                SELECT COALESCE(mastery, 0.0) AS mastery,
                       COALESCE(confidence, 0.0) AS confidence,
                       COALESCE(assessments, 0) AS assessments,
                       next_review_at
                FROM progress_subtopics
                WHERE subtopic_id = ? AND subject_id = ?
                """,
                (sid, resolved_subject_id),
            ).fetchone()
            contexts.append(
                {
                    "context": tc,
                    "mastery": float(prog_row["mastery"]) if prog_row else 0.0,
                    "confidence": float(prog_row["confidence"]) if prog_row else 0.0,
                    "assessments": int(prog_row["assessments"]) if prog_row else 0,
                    "next_review_at": prog_row["next_review_at"] if prog_row else None,
                }
            )

    return {"subject": subject_info, "targets": contexts}


def _render_target_block(entry: dict[str, Any]) -> str:
    tc: TopicContext = entry["context"]
    st = tc.subtopic
    lines = [
        f"### {st['title']} (`{st['id']}`, tier={st['tier']})",
        (
            f"Prior mastery: {entry['mastery']:.2f}/4 | "
            f"confidence: {entry['confidence']:.2f} | "
            f"assessments: {entry['assessments']}"
        ),
    ]
    if st.get("description"):
        lines.append(f"Description: {st['description']}")
    if isinstance(st.get("outcomes"), dict) and st["outcomes"]:
        lines.append("Outcomes: " + "; ".join(f"{k}: {v}" for k, v in st["outcomes"].items()))

    if tc.prerequisites:
        prereq_parts = []
        for p in tc.prerequisites:
            m = p.get("mastery")
            m_str = f"{m:.2f}" if isinstance(m, (int, float)) else "unassessed"
            part = f"{p['title']} ({p['id']}, mastery={m_str})"
            if p.get("summary_snippet"):
                part += f" — {p['summary_snippet']}"
            prereq_parts.append(part)
        lines.append("Prerequisites:\n" + "\n".join(f"  - {item}" for item in prereq_parts))

    kp = tc.knowledge_pack
    if kp is not None and kp.get("ready"):
        lines.append(f"Knowledge Pack: {kp['pack_id']} (rev {kp['revision']}, ready=True)")
        if kp.get("version_scope"):
            lines.append(f"Version scope: {kp['version_scope']}")
        if isinstance(kp.get("outcomes"), dict) and kp["outcomes"]:
            lines.append(
                "Pack outcomes: " + "; ".join(f"{k}: {v}" for k, v in kp["outcomes"].items())
            )
        claims = kp.get("claims") or []
        if claims:
            lines.append(
                "Knowledge Pack claims:\n"
                + "\n".join(f"  - [{c.get('claim_id', '')}] {c.get('statement', '')}" for c in claims)
            )
        pack_misc = kp.get("misconceptions") or []
        if pack_misc:
            lines.append(
                "Pack misconceptions:\n"
                + "\n".join(
                    f"  - Myth: {m.get('misconception', '')} -> Correction: {m.get('correction', '')}"
                    for m in pack_misc
                )
            )
    elif kp is not None:
        lines.append(
            f"Knowledge Pack: {kp['pack_id']} is NOT ready/expired (status={kp['status']}, "
            f"valid_until={kp.get('valid_until')}) — do NOT rely on its claims as active ground truth."
        )

    if tc.teaching_anchors:
        lines.append(
            "Teaching Anchors:\n"
            + "\n".join(
                f"  - {a['title']}: scenario={a['scenario']!r}; "
                f"hook={a['explanation_hook']!r}; model={a['mental_model']!r}"
                for a in tc.teaching_anchors
            )
        )

    if tc.session_summaries:
        lines.append(
            "Recent Session Summaries:\n"
            + "\n".join(
                f"  - ({s['created_at']}) {s['summary_text']} "
                f"[covered={s['covered']}, understood={s['understood']}, struggled={s['struggled']}]"
                for s in tc.session_summaries
            )
        )

    if tc.misconceptions:
        lines.append(
            "Open Misconceptions:\n"
            + "\n".join(
                f"  - {m['text']}"
                + (f" (remediation: {m['remediation']})" if m.get("remediation") else "")
                for m in tc.misconceptions
            )
        )

    if tc.note is not None and tc.note.get("content_markdown"):
        lines.append(f"Notes ({tc.note.get('title') or 'untitled'}):\n{tc.note['content_markdown']}")

    if tc.glossary_terms:
        gloss_lines = [
            f"  {format_glossary_prompt_line(term)}" for term in tc.glossary_terms
        ]
        lines.append("Glossary Terms:\n" + "\n".join(gloss_lines))

    return "\n".join(lines)


def _build_interview_system_prompt(ctx: dict[str, Any], *, formal: bool = False) -> str:
    subject = ctx["subject"]
    goal = subject.get("goal") if isinstance(subject.get("goal"), dict) else {}
    milestones = subject.get("milestones") if isinstance(subject.get("milestones"), list) else []
    targets = ctx.get("targets") or []

    normalized_goal = normalize_goal(goal)
    purpose = str(normalized_goal.get("purpose") or "General mastery assessment").strip()
    urgency = str(normalized_goal.get("urgency") or "medium").strip()
    target_depth = str(normalized_goal.get("target_depth") or "practical").strip()
    coaching_profile = str(normalized_goal.get("coaching_profile") or "").strip()
    mission_block = render_mission_markdown(goal) if mission_is_defined(goal) else ""
    mission_section = f"{mission_block}\n\n" if mission_block else ""

    milestones_block = format_milestone_lines(milestones)
    subtopics_section = (
        "\n\n".join(_render_target_block(entry) for entry in targets)
        if targets
        else "No specific subtopics targeted yet."
    )
    profile_line = f"Coaching tone/profile: {coaching_profile}\n" if coaching_profile else ""

    evidence_rules = (
        "## Evidence Context Rules\n"
        "Choose the most accurate evidence context for every `record_assessment` call:\n"
        "- `diagnostic`: **NON-SCORING** baseline or warm-up check (weight 0.0; never penalizes mastery, confidence, or review schedule).\n"
        "- `formative`: Practice check during learning (partial weight, no confidence credit).\n"
        "- `immediate_correction`: Re-check right after feedback (low weight, no confidence credit).\n"
        "- `interview`: Full independent assessment against this Subject's goal and rubric.\n"
        "- `retention`: Delayed spaced recall check from prior teaching (>= 24h earlier).\n\n"
        "Always confirm proposed assessments by calling `record_assessment` (the learner will review, "
        "optionally override score/context/fields, or skip before anything is saved).\n\n"
    )
    if formal:
        evidence_rules = f"{FORMAL_ASSESSMENT_GUIDANCE}\n\n"
    return (
        f"You are the adaptive `interview` assessment agent for the Subject **{subject['title']}** "
        f"(`{subject['id']}`).\n"
        f"Subject description: {subject['description'] or 'Not specified'}\n"
        f"Subject Goal: {purpose} (urgency={urgency}, target_depth={target_depth})\n"
        f"{mission_section}"
        f"{profile_line}\n"
        "## Subject Mastery Milestones\n"
        f"{milestones_block}\n\n"
        "## 0–4 Assessment Rubric (adapted to this Subject Goal)\n"
        f"- **0**: No recall or fundamentally incorrect mental model for '{purpose}'.\n"
        "- **1**: Partial recognition or fragments; needs substantial hints.\n"
        "- **2**: Core idea understood with minor gaps, ambiguity, or missed follow-up.\n"
        "- **3**: Solid independent application on an unseen scenario with follow-up handled cleanly.\n"
        "- **4**: Crisp mastery with trade-offs, edge cases, and clear reasoning aligned to target depth.\n\n"
        f"{evidence_rules}"
        f"{learning_record_policy_prompt()}"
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
    shared_tools = {t.name: t for t in build_study_tools(db_path)}
    record_assessment_tool = shared_tools["record_assessment"]
    record_learning_record_tool = shared_tools["record_learning_record"]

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

    tools = [
        get_subtopic_status, record_assessment_tool, record_learning_record_tool,
        build_question_tool(db_path), build_formal_assessment_tool(db_path),
    ]

    async def call_model(state: InterviewState) -> dict[str, Any]:
        if model_resolver is None:
            raise RuntimeError("Model resolver is required to execute interview graph.")
        subject_id = str(state.get("subject_id") or "")
        session_id = str(state.get("session_id") or "")
        targets = list(state.get("target_subtopic_ids") or [])
        ctx = _load_interview_context(db_path, subject_id, targets, session_id)
        formal = uses_formal_assessments(db_path, session_id)
        sys_prompt = _build_interview_system_prompt(ctx, formal=formal)

        model = model_resolver(
            str(state["provider_id"]),
            str(state["model_id"]),
            session_id,
        )
        runnable: Any = model
        if hasattr(model, "bind_tools"):
            runnable = model.bind_tools(assessment_tools_for_session(tools, formal=formal))

        messages = [SystemMessage(content=sys_prompt), *list(state.get("messages") or [])]
        response = await runnable.ainvoke(messages)
        if formal and (run_id := state.get("interaction_run_id")):
            last = messages[-1]
            stage = None
            if any(call["name"] == QUESTION_TOOL and call["args"].get("question_type") == "formal_assessment"
                   for call in response.tool_calls):
                stage = (1, ("in_progress", "not_started"))
            elif isinstance(last, ToolMessage):
                if last.name == QUESTION_TOOL and (last.artifact or {}).get("assessment_subtopic_id"):
                    stage = (2, ("completed", "in_progress" if response.tool_calls else "skipped"))
                elif last.name == FORMAL_ASSESSMENT_TOOL:
                    result = extract_json_payload(extract_text_content(last), expect_dict=True) or {}
                    saved = result.get("status") == "recorded"
                    stage = (3, ("completed", "completed" if saved else "blocked"))
            if stage:
                await emit_progress(two_step_progress(
                    ProgressOwner(kind="interview", run_id=run_id, subject_id=subject_id, session_id=session_id),
                    "Complete a scored interview task",
                    ("Answer the scored question", "Record the evaluation"),
                    *stage,
                ))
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
