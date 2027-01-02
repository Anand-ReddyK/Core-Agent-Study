"""Frozen Session Prefix storage and build helpers (#93).

A Learn or Revise session builds its leading system prompt once on open/resume,
stores it with session metadata, and reuses the exact bytes on every model call.
Dynamic corrections, tool calls, progress, and compacted summaries stay after it.
"""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
from typing import Any

from app.db import connect_db, utc_now_iso
from app.domain.core_context import CoreContextSlices, load_core_context_slices
from app.domain.mission import mission_is_defined, normalize_goal, render_mission_markdown
from app.errors import ApiProblem
from app.features.live_study.session_policy import (
    load_session_data,
    update_session_record,
)
from app.features.live_study.teaching_pacing import teaching_pacing_prompt
from app.runtime.assessments import FORMAL_ASSESSMENT_GUIDANCE
from app.runtime.study_questions import ASSESSMENT_CONTRACT_KEY, AUTONOMOUS_ASSESSMENT_CONTRACT, uses_formal_assessments
from app.runtime.study_tools import (
    format_milestone_lines,
    learning_record_policy_prompt,
)

FROZEN_PREFIX_KEY = "frozen_session_prefix"
FROZEN_PREFIX_VERSION = 1

_RESOURCE_AGENT_TOOL_RULE = (
    "- Use `consult_resource_agent` only for related learning needs within the active subtopic scope "
    "(for example resource details, glossary, Lesson Pages, Agent Notes, Learning Records, Teaching Anchors, "
    "due flashcards, Visual Artifact references, or prerequisite material). State what you are teaching, "
    "why you need the information, the concept/question/claim needed, material types, and desired depth. "
    "Never use it for unrelated material or off-topic requests; if a lookup cannot verify a related fact, "
    "state plainly that it could not be verified and do not guess.\n\n"
)


def _study_policy_suffix(db_path: Path | None) -> str:
    return f"{_RESOURCE_AGENT_TOOL_RULE}{learning_record_policy_prompt()}{teaching_pacing_prompt(db_path)}"


def _mission_preamble(subject: dict[str, Any], *, default_purpose: str) -> str:
    goal = subject.get("goal") if isinstance(subject.get("goal"), dict) else {}
    normalized_goal = normalize_goal(goal)
    purpose = str(normalized_goal.get("purpose") or default_purpose).strip()
    urgency = str(normalized_goal.get("urgency") or "medium").strip()
    target_depth = str(normalized_goal.get("target_depth") or "practical").strip()
    mission_block = render_mission_markdown(goal) if mission_is_defined(goal) else ""
    mission_section = f"{mission_block}\n\n" if mission_block else ""
    milestones_block = format_milestone_lines(
        subject.get("milestones") if isinstance(subject.get("milestones"), list) else []
    )
    return (
        f"Subject Goal: {purpose} (urgency={urgency}, target_depth={target_depth})\n"
        f"{mission_section}"
        "Mastery Milestones:\n"
        f"{milestones_block}\n\n"
    )


def _learn_mandate(subject: dict[str, Any], db_path: Path | None, assessment_rules: str) -> str:
    subject_title = str(subject.get("title") or subject.get("id") or "")
    return (
        f"You are the `learn` interactive teaching agent for the Subject **{subject_title}**.\n"
        f"{_mission_preamble(subject, default_purpose='Master the target subtopic')}"
        "## Teaching Rules\n"
        "- Ground every claim strictly in the active **Knowledge Pack** loaded below. Do not invent ungrounded facts; flag anything outside the pack scope.\n"
        "- Teach interactively one step at a time: connect to prerequisites, build the mechanism clearly, and check understanding.\n"
        "- Use `ask_study_question` for questions that require an explicit learner answer. Keep rhetorical questions and ordinary explanations in prose.\n"
        "- When you explain using a concrete example, scenario, or analogy, persist it with `save_teaching_anchor` so future `revise` sessions can reuse the exact mental model.\n"
        "- Use plain, consistent wording first. Only call `add_glossary_term` to add or update a glossary term after the learner demonstrates understanding via a resolved check or synthesis, or an evidenced assessment; never promote a term on first mention.\n"
        "- When a diagram, multi-state step-through animation, or interactive simulation would clarify the concept, call `visualize` with a concise concept prompt (and an existing `artifact_id` to iterate on it); it invokes the dedicated visualize agent and embeds the result inline. Pass `subtopic_id` explicitly when multiple targets are active. To re-show an existing Visual Artifact by ID, call `reference_visual_artifact`.\n"
        f"{assessment_rules}"
        f"{_study_policy_suffix(db_path)}"
    )


def _revise_mandate(
    subject: dict[str, Any],
    *,
    stale_pack_subtopics: list[str],
    db_path: Path | None,
    assessment_rules: str,
) -> str:
    subject_title = str(subject.get("title") or subject.get("id") or "")
    stale_note = ""
    if stale_pack_subtopics:
        stale_note = (
            "\n\n## Stale Knowledge Pack Status\n"
            "- The active Knowledge Pack is stale (expired) for: "
            f"{', '.join(stale_pack_subtopics)}.\n"
            "- Show this stale pack status explicitly to the learner and recommend Research to refresh it; "
            "do not present stale pack claims as current ground truth."
        )
    return (
        f"You are the `revise` spaced-retrieval agent for the Subject **{subject_title}**.\n"
        f"{_mission_preamble(subject, default_purpose='Retain and strengthen prior mastery')}"
        "## Revision Rules\n"
        "- **Reuse the exact stored Teaching Anchors and mental models by default.** Do not invent competing analogies unless the learner asks or a prior anchor breaks down.\n"
        "- Start by targeting struggles and weak areas surfaced in recent **Session Summaries** and open **Misconceptions**.\n"
        "- Use active recall first: weave in due flashcards and short retrieval prompts grounded in the loaded **Knowledge Pack** and notes.\n"
        "- Persist any refined analogies via `save_teaching_anchor`, concise note updates via `upsert_note`, and new cards via `create_flashcard`.\n"
        "- Use plain, consistent wording first. Only call `add_glossary_term` to add or update a glossary term after the learner demonstrates understanding via a resolved check or synthesis, or an evidenced assessment; never promote a term on first mention.\n"
        "- Reuse an existing Visual Artifact by ID with `reference_visual_artifact` whenever it refreshes a weak spot; when a new interactive diagram or simulation is needed, call `visualize` with a concise concept prompt so the dedicated visualize agent creates it and embeds it inline. Pass `artifact_id` to update an existing visual and `subtopic_id` when multiple targets are active.\n"
        f"{assessment_rules}"
        f"{_study_policy_suffix(db_path)}"
        f"{stale_note}"
    )


def _empty_subject(subject_id: str) -> dict[str, Any]:
    return {
        "id": subject_id,
        "title": subject_id,
        "description": "",
        "goal": {},
        "cadence": {},
        "milestones": [],
    }


def build_frozen_prefix_text(
    mode: str,
    db_path: Path,
    subject_id: str,
    target_ids: list[str],
    *,
    formal_assessments: bool = False,
) -> str:
    """Build the immutable leading system prompt for one Learn or Revise session."""
    with closing(connect_db(db_path)) as con:
        try:
            slices = load_core_context_slices(con, subject_id, target_ids)
        except ApiProblem as exc:
            if exc.code != "SUBJECT_NOT_FOUND":
                raise
            slices = CoreContextSlices(
                subject=_empty_subject(subject_id),
                targets=[],
                glossary_terms=[],
                resources=[],
                resource_gaps=[],
                learning_records=[],
            )
    if formal_assessments:
        assessment_rules = f"- {FORMAL_ASSESSMENT_GUIDANCE}\n"
    elif mode == "revise":
        assessment_rules = (
            "- Warm-up or diagnostic checks are **non-scoring** (`context=\"diagnostic\"`).\n"
            "- Route scored checks (including `retention` and `interview`) through `record_assessment`, which pauses via `interrupt()` for learner confirmation before committing.\n"
        )
    else:
        assessment_rules = (
            "- Diagnostic or preview checks are **non-scoring** (`context=\"diagnostic\"`).\n"
            "- Route any scored assessment check through `record_assessment`, which pauses via `interrupt()` for learner confirmation before committing.\n"
        )
    if mode == "revise":
        stale_subtopics = [
            str(target.subtopic["id"])
            for target in slices.targets
            if target.knowledge_pack is not None
            and str(target.knowledge_pack.get("status")) == "stale"
        ]
        mandate = _revise_mandate(
            slices.subject,
            stale_pack_subtopics=stale_subtopics,
            db_path=db_path,
            assessment_rules=assessment_rules,
        )
    else:
        mandate = _learn_mandate(slices.subject, db_path, assessment_rules)
    body = slices.to_prompt_text()
    return f"{mandate}\n## Frozen Session Context\n{body}"


def make_prefix_payload(
    *,
    text: str,
    mode: str,
    subject_id: str,
    target_ids: list[str],
    built_at: str | None = None,
) -> dict[str, Any]:
    return {
        "version": FROZEN_PREFIX_VERSION,
        "mode": mode,
        "subject_id": subject_id,
        "target_subtopic_ids": [str(item) for item in target_ids if str(item).strip()],
        "text": text,
        "built_at": built_at or utc_now_iso(),
    }


def _normalize_target_ids(target_ids: Any) -> list[str]:
    if not isinstance(target_ids, (list, tuple)):
        return []
    seen: set[str] = set()
    normalized: list[str] = []
    for item in target_ids:
        value = str(item).strip()
        if value and value not in seen:
            seen.add(value)
            normalized.append(value)
    return normalized


def prefix_identity(
    mode: str,
    subject_id: str,
    target_ids: Any,
) -> str:
    return json.dumps(
        {
            "mode": str(mode),
            "subject_id": str(subject_id),
            "target_subtopic_ids": _normalize_target_ids(target_ids),
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def prefix_payload_from_data(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    raw = data.get(FROZEN_PREFIX_KEY)
    if not isinstance(raw, dict):
        return None
    text = raw.get("text")
    if isinstance(text, str) and text.strip():
        return raw
    return None


def prefix_matches(
    payload: dict[str, Any] | None,
    *,
    mode: str,
    subject_id: str,
    target_ids: Any,
) -> bool:
    if not isinstance(payload, dict):
        return False
    raw_targets = payload.get("target_subtopic_ids")
    if not isinstance(raw_targets, (list, tuple)):
        return False
    return (
        str(payload.get("mode") or "") == str(mode)
        and str(payload.get("subject_id") or "") == str(subject_id)
        and _normalize_target_ids(raw_targets) == _normalize_target_ids(target_ids)
    )


def prefix_text_from_data(data: Any) -> str | None:
    payload = prefix_payload_from_data(data)
    if payload is None:
        return None
    return str(payload["text"])


def load_stored_prefix(db_path: Path, session_id: str) -> str | None:
    payload = load_stored_prefix_payload(db_path, session_id)
    if payload is None:
        return None
    return str(payload["text"])


def load_stored_prefix_payload(db_path: Path, session_id: str) -> dict[str, Any] | None:
    data = load_session_data(db_path, session_id)
    if data is None:
        return None
    return prefix_payload_from_data(data)


def persist_frozen_prefix(
    db_path: Path,
    session_id: str,
    *,
    mode: str,
    subject_id: str,
    target_ids: list[str],
    text: str,
    overwrite: bool = False,
) -> None:
    payload = make_prefix_payload(
        text=text,
        mode=mode,
        subject_id=subject_id,
        target_ids=target_ids,
    )
    normalized_targets = _normalize_target_ids(target_ids)

    def updater(existing: dict[str, Any] | None) -> dict[str, Any] | None:
        existing_payload = (
            prefix_payload_from_data({FROZEN_PREFIX_KEY: existing})
            if existing is not None
            else None
        )
        if existing_payload is not None and not overwrite:
            return None
        if (
            existing_payload is not None
            and overwrite
            and prefix_matches(
                existing_payload,
                mode=mode,
                subject_id=subject_id,
                target_ids=normalized_targets,
            )
        ):
            return None
        return payload

    update_session_record(db_path, session_id, FROZEN_PREFIX_KEY, updater)


def ensure_frozen_prefix(
    db_path: Path,
    session_id: str,
    *,
    mode: str,
    subject_id: str,
    target_ids: list[str],
) -> str:
    """Return the stored prefix for this identity, building/replacing it once if needed."""
    stored_payload = load_stored_prefix_payload(db_path, session_id) if session_id else None
    if stored_payload is not None and prefix_matches(
        stored_payload,
        mode=mode,
        subject_id=subject_id,
        target_ids=target_ids,
    ):
        return str(stored_payload["text"])
    text = build_frozen_prefix_text(
        mode, db_path, subject_id, target_ids, formal_assessments=uses_formal_assessments(db_path, session_id),
    )
    if session_id:
        persist_frozen_prefix(
            db_path,
            session_id,
            mode=mode,
            subject_id=subject_id,
            target_ids=target_ids,
            text=text,
            overwrite=stored_payload is not None,
        )
        # A concurrent open may have won the race; reuse its stored bytes.
        stored_after = load_stored_prefix_payload(db_path, session_id)
        if stored_after is not None and prefix_matches(
            stored_after,
            mode=mode,
            subject_id=subject_id,
            target_ids=target_ids,
        ):
            return str(stored_after["text"])
    return text


def build_prefix_data_for_new_session(
    db_path: Path,
    *,
    mode: str,
    subject_id: str,
    target_ids: list[str],
    formal_assessments: bool = True,
) -> dict[str, Any]:
    text = build_frozen_prefix_text(mode, db_path, subject_id, target_ids, formal_assessments=formal_assessments)
    return {
        **({ASSESSMENT_CONTRACT_KEY: AUTONOMOUS_ASSESSMENT_CONTRACT} if formal_assessments else {}),
        FROZEN_PREFIX_KEY: make_prefix_payload(
            text=text,
            mode=mode,
            subject_id=subject_id,
            target_ids=target_ids,
        )
    }
