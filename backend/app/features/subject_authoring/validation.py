"""Scoped, structured validation for Subject Draft proposals and edits.

The Builder and edit workflow validate only the portion of the single
``{subject, topics, sources}`` JSON graph that a proposal or manual edit touches.
That keeps legacy drafts usable when unrelated fields are incomplete while still
blocking malformed proposals (for example a Topic proposal whose ``subtopics``
array contains ID strings) before they can mutate the draft or become pending.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
import json
import sqlite3
from typing import Any

from pydantic import ValidationError

from app.domain.dag import DagValidationError, validate_prerequisites_dag
from app.errors import ApiProblem
from app.schemas import (
    ImportSourceItem,
    MasteryMilestoneDef,
    StudyCadence,
    SubjectGoal,
)

VALID_PROPOSAL_SECTIONS = {
    "goal",
    "milestones",
    "cadence",
    "subject",
    "sources",
    "topic",
    "subtopic",
}
_VALID_TIERS = {"core", "prepared", "expert"}


def field_error(code: str, field: str, message: str) -> dict[str, str]:
    """Return one actionable structured field error."""
    return {"code": code, "field": field, "message": message}


class ValidationFailure(Exception):
    """Structured validation failure mapped to an actionable HTTP response."""

    def __init__(
        self,
        code: str,
        message: str,
        errors: list[dict[str, str]],
        *,
        status_code: int = 400,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.errors = errors

    @property
    def field(self) -> str | None:
        return str(self.errors[0].get("field")) if self.errors else None


def validation_error_payload(failure: ValidationFailure) -> dict[str, Any]:
    """Build the public error body for a structured validation failure."""
    error: dict[str, Any] = {
        "code": failure.code,
        "message": failure.message,
    }
    if failure.field:
        error["field"] = failure.field
    return {
        "detail": failure.message,
        "error": error,
        "validation_errors": failure.errors,
    }


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, Mapping):
        return "object"
    return type(value).__name__


def _preview(value: Any, limit: int = 80) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = text.replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _dedupe_errors(errors: list[dict[str, str]]) -> list[dict[str, str]]:
    seen: set[tuple[str, str, str]] = set()
    result: list[dict[str, str]] = []
    for error in errors:
        key = (
            str(error.get("code") or ""),
            str(error.get("field") or ""),
            str(error.get("message") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(error)
    return result


def _validate_outcomes_shape(raw: Any, field: str, errors: list[dict[str, str]]) -> None:
    if raw is None:
        return
    if isinstance(raw, Mapping):
        for key, value in raw.items():
            if not isinstance(key, str) or not key.strip():
                errors.append(
                    field_error(
                        "INVALID_OUTCOMES",
                        field,
                        "Outcome keys must be nonempty strings.",
                    )
                )
                break
            if value is not None and not isinstance(value, str):
                errors.append(
                    field_error(
                        "INVALID_OUTCOMES",
                        field,
                        f"Outcome '{key}' must be a descriptive string; received {_type_name(value)}.",
                    )
                )
                break
        return
    if isinstance(raw, list):
        for index, value in enumerate(raw):
            if not isinstance(value, str):
                errors.append(
                    field_error(
                        "INVALID_OUTCOMES",
                        f"{field}[{index}]",
                        f"Outcome entries must be descriptive strings; received {_type_name(value)}.",
                    )
                )
                break
        return
    errors.append(
        field_error(
            "INVALID_OUTCOMES",
            field,
            "Intended Outcomes (`outcomes`) must be an object mapping ids to strings or an array of strings.",
        )
    )


def _validate_string_list_shape(
    raw: Any,
    field: str,
    label: str,
    errors: list[dict[str, str]],
) -> None:
    if raw is None:
        return
    if not isinstance(raw, list):
        errors.append(
            field_error(
                "INVALID_TYPE",
                field,
                f"`{label}` must be a JSON array of strings; received {_type_name(raw)}.",
            )
        )
        return
    for index, item in enumerate(raw):
        if not isinstance(item, str):
            errors.append(
                field_error(
                    "INVALID_TYPE",
                    f"{field}[{index}]",
                    f"`{label}` entries must be strings; received {_type_name(item)}.",
                )
            )
            break


def _validate_subtopic_shape(
    raw: Mapping[str, Any],
    field: str,
    errors: list[dict[str, str]],
) -> None:
    for key in ("id", "title", "description", "tier"):
        if key in raw and raw[key] is not None and not isinstance(raw[key], str):
            errors.append(
                field_error(
                    "INVALID_TYPE",
                    f"{field}.{key}",
                    f"`{key}` must be a string; received {_type_name(raw[key])}.",
                )
            )
    if "outcomes" in raw:
        _validate_outcomes_shape(raw.get("outcomes"), f"{field}.outcomes", errors)
    if "source_ids" in raw:
        _validate_string_list_shape(
            raw.get("source_ids"), f"{field}.source_ids", "source_ids", errors
        )
    if "prerequisites" in raw:
        _validate_string_list_shape(
            raw.get("prerequisites"), f"{field}.prerequisites", "prerequisites", errors
        )


def _topic_items_from_value(
    value: Any,
    errors: list[dict[str, str]],
) -> list[Any]:
    if isinstance(value, Mapping):
        if "topics" in value:
            topics = value.get("topics")
            if not isinstance(topics, list):
                errors.append(
                    field_error(
                        "INVALID_TYPE",
                        "proposal.value.topics",
                        "`topics` must be an array of Topic objects.",
                    )
                )
                return []
            return topics
        return [value]
    if isinstance(value, list):
        return value
    errors.append(
        field_error(
            "INVALID_TYPE",
            "proposal.value",
            f"A Topic proposal value must be a JSON object or array; received {_type_name(value)}.",
        )
    )
    return []


def validate_proposal_shape(
    proposal: Mapping[str, Any],
    *,
    lock_subject_id: str | None = None,
) -> list[dict[str, str]]:
    """Validate the raw proposal payload shape without touching the draft."""
    errors: list[dict[str, str]] = []
    section = str(proposal.get("section") or "").strip().lower()
    if section not in VALID_PROPOSAL_SECTIONS:
        errors.append(
            field_error(
                "INVALID_PROPOSAL_SECTION",
                "proposal.section",
                "Proposal `section` must be one of: goal, milestones, cadence, subject, sources, topic, subtopic.",
            )
        )
        return errors
    value = proposal.get("value")
    if value is None:
        errors.append(
            field_error(
                "INVALID_PROPOSAL_VALUE",
                "proposal.value",
                f"A {section} proposal must include a non-null `value`.",
            )
        )
        return errors

    if section == "subject":
        if not isinstance(value, (Mapping, str)):
            errors.append(
                field_error(
                    "INVALID_TYPE",
                    "proposal.value",
                    f"Subject metadata must be a JSON object or string; received {_type_name(value)}.",
                )
            )
        elif isinstance(value, Mapping):
            for key in ("id", "title", "description"):
                if (
                    key in value
                    and value.get(key) is not None
                    and not isinstance(value.get(key), str)
                ):
                    errors.append(
                        field_error(
                            "INVALID_TYPE",
                            f"proposal.value.{key}",
                            f"Subject `{key}` must be a string; received {_type_name(value.get(key))}.",
                        )
                    )
            if (
                "order_index" in value
                and value.get("order_index") is not None
                and (
                    not isinstance(value.get("order_index"), int)
                    or isinstance(value.get("order_index"), bool)
                )
            ):
                errors.append(
                    field_error(
                        "INVALID_TYPE",
                        "proposal.value.order_index",
                        "Subject `order_index` must be an integer.",
                    )
                )
            if lock_subject_id is not None and "id" in value:
                if str(value.get("id") or "").strip() != lock_subject_id:
                    errors.append(
                        field_error(
                            "SUBJECT_ID_LOCKED",
                            "proposal.value.id",
                            f"Subject ID must remain '{lock_subject_id}' while editing an existing Subject.",
                        )
                    )
            if "goal" in value and not isinstance(value.get("goal"), (Mapping, str)):
                errors.append(
                    field_error(
                        "INVALID_TYPE",
                        "proposal.value.goal",
                        "`goal` must be an object or string.",
                    )
                )
            if "cadence" in value and not isinstance(value.get("cadence"), (Mapping, str)):
                errors.append(
                    field_error(
                        "INVALID_TYPE",
                        "proposal.value.cadence",
                        "`cadence` must be an object or string.",
                    )
                )
            if "milestones" in value and not isinstance(
                value.get("milestones"), (list, str, Mapping)
            ):
                errors.append(
                    field_error(
                        "INVALID_TYPE",
                        "proposal.value.milestones",
                        "`milestones` must be an array of milestone objects.",
                    )
                )
    elif section == "goal":
        if not isinstance(value, (Mapping, str)):
            errors.append(
                field_error(
                    "INVALID_TYPE",
                    "proposal.value",
                    f"Goal value must be a JSON object or string; received {_type_name(value)}.",
                )
            )
    elif section == "cadence":
        if not isinstance(value, (Mapping, str)):
            errors.append(
                field_error(
                    "INVALID_TYPE",
                    "proposal.value",
                    f"Cadence value must be a JSON object or string; received {_type_name(value)}.",
                )
            )
    elif section == "milestones":
        if isinstance(value, Mapping):
            if "milestones" in value:
                if not isinstance(value.get("milestones"), (list, str)):
                    errors.append(
                        field_error(
                            "INVALID_TYPE",
                            "proposal.value.milestones",
                            "`milestones` must be an array of milestone objects.",
                        )
                    )
            else:
                errors.append(
                    field_error(
                        "INVALID_TYPE",
                        "proposal.value",
                        "A milestones proposal object must contain a `milestones` array.",
                    )
                )
        elif not isinstance(value, (list, str)):
            errors.append(
                field_error(
                    "INVALID_TYPE",
                    "proposal.value",
                    f"Milestones value must be an array of milestone objects; received {_type_name(value)}.",
                )
            )
    elif section == "sources":
        items = value if isinstance(value, list) else [value]
        for index, item in enumerate(items):
            field = "proposal.value" if not isinstance(value, list) else f"proposal.value[{index}]"
            if not isinstance(item, Mapping):
                errors.append(
                    field_error(
                        "INVALID_TYPE",
                        field,
                        f"Source entries must be JSON objects; received {_type_name(item)}.",
                    )
                )
    elif section == "topic":
        items = _topic_items_from_value(value, errors)
        if len(items) > 1:
            errors.append(
                field_error(
                    "CURRICULUM_PROPOSAL_TOO_LARGE",
                    "proposal.value",
                    "Curriculum proposals must add or update one Topic at a time.",
                )
            )
        nested_topics = isinstance(value, Mapping) and isinstance(
            value.get("topics"), list
        )
        for index, item in enumerate(items):
            if nested_topics:
                base_field = f"proposal.value.topics[{index}]"
            elif len(items) == 1 and not isinstance(value, list):
                base_field = "proposal.value"
            else:
                base_field = f"proposal.value[{index}]"
            if not isinstance(item, Mapping):
                errors.append(
                    field_error(
                        "INVALID_TYPE",
                        base_field,
                        f"Topic proposals must be JSON objects; received {_type_name(item)}.",
                    )
                )
                continue
            if "subtopics" in item and item.get("subtopics") is not None:
                subtopics = item.get("subtopics")
                if not isinstance(subtopics, list):
                    errors.append(
                        field_error(
                            "INVALID_TOPIC_SUBTOPICS",
                            f"{base_field}.subtopics",
                            "Topic `subtopics` must be an array of Subtopic objects. "
                            "Omit `subtopics` (or set it to null) for a metadata-only Topic edit so existing children are preserved.",
                        )
                    )
                else:
                    for sub_index, sub in enumerate(subtopics):
                        sub_field = f"{base_field}.subtopics[{sub_index}]"
                        if not isinstance(sub, Mapping):
                            errors.append(
                                field_error(
                                    "INVALID_TOPIC_SUBTOPICS",
                                    sub_field,
                                    f"Subtopic entries must be JSON objects, not {_type_name(sub)} "
                                    f"({_preview(sub)!r}). Omit `subtopics` for a metadata-only Topic edit "
                                    "or send complete Subtopic objects; never send Subtopic ID strings.",
                                )
                            )
                            continue
                        _validate_subtopic_shape(sub, sub_field, errors)
            if "id" in item and item.get("id") is not None and not isinstance(item.get("id"), str):
                errors.append(
                    field_error(
                        "INVALID_TYPE",
                        f"{base_field}.id",
                        "Topic `id` must be a string.",
                    )
                )
            if "title" in item and item.get("title") is not None and not isinstance(item.get("title"), str):
                errors.append(
                    field_error(
                        "INVALID_TYPE",
                        f"{base_field}.title",
                        "Topic `title` must be a string.",
                    )
                )
            if "description" in item and item.get("description") is not None and not isinstance(
                item.get("description"), str
            ):
                errors.append(
                    field_error(
                        "INVALID_TYPE",
                        f"{base_field}.description",
                        "Topic `description` must be a string.",
                    )
                )
            if (
                "order_index" in item
                and item.get("order_index") is not None
                and (
                    not isinstance(item.get("order_index"), int)
                    or isinstance(item.get("order_index"), bool)
                )
            ):
                errors.append(
                    field_error(
                        "INVALID_TYPE",
                        f"{base_field}.order_index",
                        "Topic `order_index` must be an integer.",
                    )
                )
    elif section == "subtopic":
        items = value if isinstance(value, list) else [value]
        if len(items) > 1:
            errors.append(
                field_error(
                    "CURRICULUM_PROPOSAL_TOO_LARGE",
                    "proposal.value",
                    "Curriculum proposals must add or update one Subtopic at a time.",
                )
            )
        for index, item in enumerate(items):
            base_field = "proposal.value" if len(items) == 1 and not isinstance(value, list) else f"proposal.value[{index}]"
            if not isinstance(item, Mapping):
                errors.append(
                    field_error(
                        "INVALID_TYPE",
                        base_field,
                        f"Subtopic proposals must be JSON objects; received {_type_name(item)}.",
                    )
                )
                continue
            _validate_subtopic_shape(item, base_field, errors)
    return _dedupe_errors(errors)


def _has_nonempty_outcomes(raw: Any) -> bool:
    if isinstance(raw, Mapping):
        return any(
            isinstance(key, str)
            and key.strip()
            and isinstance(value, str)
            and bool(value.strip())
            for key, value in raw.items()
        )
    if isinstance(raw, list):
        return any(isinstance(value, str) and bool(value.strip()) for value in raw)
    return False


def _outcomes_empty(raw: Any) -> bool:
    if raw is None:
        return True
    if isinstance(raw, Mapping):
        return not any(
            isinstance(key, str) and key.strip() and str(value or "").strip()
            for key, value in raw.items()
        )
    if isinstance(raw, list):
        return not any(str(value or "").strip() for value in raw)
    return False


def _topic_map(doc: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    for topic in doc.get("topics") or []:
        if isinstance(topic, Mapping):
            tid = str(topic.get("id") or "").strip()
            if tid and tid not in result:
                result[tid] = topic
    return result


def _subtopic_entries(doc: Mapping[str, Any]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    topics = doc.get("topics")
    if not isinstance(topics, list):
        return entries
    for t_idx, topic in enumerate(topics):
        if not isinstance(topic, Mapping):
            continue
        tid = str(topic.get("id") or "").strip()
        subs = topic.get("subtopics")
        if not isinstance(subs, list):
            continue
        for s_idx, sub in enumerate(subs):
            if not isinstance(sub, Mapping):
                continue
            sid = str(sub.get("id") or "").strip()
            entries.append(
                {
                    "id": sid,
                    "topic_id": tid,
                    "topic_index": t_idx,
                    "subtopic_index": s_idx,
                    "sub": sub,
                    "path": f"draft.topics[{t_idx}].subtopics[{s_idx}]",
                }
            )
    return entries


def _source_map(doc: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    sources = doc.get("sources")
    if not isinstance(sources, list):
        return result
    for src in sources:
        if isinstance(src, Mapping):
            sid = str(src.get("id") or "").strip()
            if sid and sid not in result:
                result[sid] = src
    return result


def _required_outcomes_error(path: str, subtopic_label: str) -> dict[str, str]:
    return field_error(
        "OUTCOMES_REQUIRED",
        f"{path}.outcomes",
        f"New subtopic '{subtopic_label}' requires at least one nonempty descriptive, "
        "verifiable Intended Outcome in `outcomes` (for example "
        '{"o1": "Explain how BFS traverses a graph level by level."}). '
        "Use the existing Intended Outcomes field; do not add a separate completion-criteria field.",
    )


def _validate_goal_model(raw: Any, errors: list[dict[str, str]]) -> None:
    try:
        SubjectGoal.model_validate(raw if isinstance(raw, Mapping) else {"purpose": raw})
    except ValidationError as exc:
        for err in exc.errors():
            loc = ".".join(str(part) for part in err.get("loc", ()))
            errors.append(
                field_error(
                    "INVALID_GOAL",
                    f"draft.subject.goal.{loc}" if loc else "draft.subject.goal",
                    str(err.get("msg") or "Invalid Subject Goal value."),
                )
            )


def _validate_cadence_model(raw: Any, errors: list[dict[str, str]]) -> None:
    try:
        StudyCadence.model_validate(raw if isinstance(raw, Mapping) else {"frequency": raw})
    except ValidationError as exc:
        for err in exc.errors():
            loc = ".".join(str(part) for part in err.get("loc", ()))
            errors.append(
                field_error(
                    "INVALID_CADENCE",
                    f"draft.subject.cadence.{loc}" if loc else "draft.subject.cadence",
                    str(err.get("msg") or "Invalid Study Cadence value."),
                )
            )


def _validate_milestones_model(raw: Any, errors: list[dict[str, str]]) -> list[str]:
    ids: list[str] = []
    if isinstance(raw, str):
        return ids
    if not isinstance(raw, list):
        errors.append(
            field_error(
                "INVALID_MILESTONES",
                "draft.subject.milestones",
                "Mastery Milestones must be an array of milestone objects.",
            )
        )
        return ids
    for index, item in enumerate(raw):
        if isinstance(item, str):
            if item.strip():
                ids.append(item.strip().lower())
            continue
        if not isinstance(item, Mapping):
            errors.append(
                field_error(
                    "INVALID_MILESTONES",
                    f"draft.subject.milestones[{index}]",
                    f"Milestone entries must be objects; received {_type_name(item)}.",
                )
            )
            continue
        try:
            milestone = MasteryMilestoneDef.model_validate(dict(item))
            ids.append(milestone.id)
        except ValidationError as exc:
            for err in exc.errors():
                loc = ".".join(str(part) for part in err.get("loc", ()))
                errors.append(
                    field_error(
                        "INVALID_MILESTONES",
                        f"draft.subject.milestones[{index}].{loc}" if loc else f"draft.subject.milestones[{index}]",
                        str(err.get("msg") or "Invalid Mastery Milestone value."),
                    )
                )
    return ids


def _validate_source_schema(
    raw: Mapping[str, Any],
    index: int,
    errors: list[dict[str, str]],
) -> None:
    try:
        ImportSourceItem.model_validate(dict(raw))
    except ValidationError as exc:
        for err in exc.errors():
            loc = ".".join(str(part) for part in err.get("loc", ()))
            field = f"draft.sources[{index}].{loc}" if loc else f"draft.sources[{index}]"
            errors.append(
                field_error(
                    "INVALID_SOURCE",
                    field,
                    str(err.get("msg") or "Invalid source value."),
                )
            )


def _validate_topic_title(raw: Any, field: str, label: str, errors: list[dict[str, str]]) -> None:
    if not isinstance(raw, str) or not raw.strip():
        errors.append(
            field_error(
                "TOPIC_TITLE_REQUIRED",
                field,
                f"{label} needs a nonempty title.",
            )
        )


def validate_draft_transition(
    current_doc: Mapping[str, Any],
    candidate_doc: Mapping[str, Any],
    *,
    subject_id: str | None = None,
    lock_subject_id: str | None = None,
    con: sqlite3.Connection | None = None,
    extra_allowed_source_ids: set[str] | None = None,
) -> list[dict[str, str]]:
    """Validate the touched portions of a draft transition.

    Pre-existing legacy gaps that are unchanged between ``current_doc`` and
    ``candidate_doc`` are intentionally ignored so unrelated missing fields do
    not reject a valid proposal. New/changed entities are checked for structure,
    references, source links, prerequisite integrity, and new-subtopic outcomes.
    """
    errors: list[dict[str, str]] = []

    # Basic structural validation of the candidate graph (reject malformed
    # arrays/objects rather than silently dropping children during normalize).
    candidate_topics = candidate_doc.get("topics")
    if candidate_topics is not None and not isinstance(candidate_topics, list):
        errors.append(
            field_error(
                "INVALID_DRAFT",
                "draft.topics",
                "`topics` must be an array of Topic objects.",
            )
        )
        return errors
    for t_idx, topic in enumerate(candidate_topics or []):
        if not isinstance(topic, Mapping):
            errors.append(
                field_error(
                    "INVALID_TOPIC",
                    f"draft.topics[{t_idx}]",
                    f"Topic entries must be JSON objects; received {_type_name(topic)}.",
                )
            )
            continue
        subs = topic.get("subtopics")
        if subs is not None and not isinstance(subs, list):
            errors.append(
                field_error(
                    "INVALID_TOPIC_SUBTOPICS",
                    f"draft.topics[{t_idx}].subtopics",
                    "Topic `subtopics` must be an array of Subtopic objects.",
                )
            )
        elif isinstance(subs, list):
            for s_idx, sub in enumerate(subs):
                if not isinstance(sub, Mapping):
                    errors.append(
                        field_error(
                            "INVALID_TOPIC_SUBTOPICS",
                            f"draft.topics[{t_idx}].subtopics[{s_idx}]",
                            f"Subtopic entries must be JSON objects; received {_type_name(sub)}.",
                        )
                    )
    candidate_sources = candidate_doc.get("sources")
    if candidate_sources is not None and not isinstance(candidate_sources, list):
        errors.append(
            field_error(
                "INVALID_DRAFT",
                "draft.sources",
                "`sources` must be an array of source objects.",
            )
        )
    for s_idx, src in enumerate(candidate_sources if isinstance(candidate_sources, list) else []):
        if not isinstance(src, Mapping):
            errors.append(
                field_error(
                    "INVALID_SOURCE",
                    f"draft.sources[{s_idx}]",
                    f"Source entries must be JSON objects; received {_type_name(src)}.",
                )
            )
    if errors:
        return _dedupe_errors(errors)

    current_subject = current_doc.get("subject") if isinstance(current_doc.get("subject"), Mapping) else {}
    candidate_subject = candidate_doc.get("subject") if isinstance(candidate_doc.get("subject"), Mapping) else {}

    if lock_subject_id is not None:
        candidate_subject_id = str(candidate_subject.get("id") or "").strip()
        if candidate_subject_id != lock_subject_id:
            errors.append(
                field_error(
                    "SUBJECT_ID_LOCKED",
                    "draft.subject.id",
                    f"Subject ID must remain '{lock_subject_id}' while editing an existing Subject.",
                )
            )

    # Subject fields: validate only fields that actually changed.
    if _canonical(current_subject.get("title")) != _canonical(candidate_subject.get("title")):
        title = candidate_subject.get("title")
        if not isinstance(title, str) or not title.strip():
            errors.append(
                field_error(
                    "SUBJECT_TITLE_REQUIRED",
                    "draft.subject.title",
                    "Subject title must be a nonempty string.",
                )
            )
        elif len(title) > 160:
            errors.append(
                field_error(
                    "SUBJECT_TITLE_TOO_LONG",
                    "draft.subject.title",
                    "Subject title must be at most 160 characters.",
                )
            )
    if _canonical(current_subject.get("description")) != _canonical(candidate_subject.get("description")):
        if not isinstance(candidate_subject.get("description"), str):
            errors.append(
                field_error(
                    "INVALID_SUBJECT_DESCRIPTION",
                    "draft.subject.description",
                    "Subject description must be a string.",
                )
            )
    if _canonical(current_subject.get("order_index")) != _canonical(candidate_subject.get("order_index")):
        if not isinstance(candidate_subject.get("order_index"), int):
            errors.append(
                field_error(
                    "INVALID_SUBJECT_ORDER",
                    "draft.subject.order_index",
                    "Subject order_index must be an integer.",
                )
            )
    if _canonical(current_subject.get("goal")) != _canonical(candidate_subject.get("goal")):
        _validate_goal_model(candidate_subject.get("goal"), errors)
    if _canonical(current_subject.get("cadence")) != _canonical(candidate_subject.get("cadence")):
        _validate_cadence_model(candidate_subject.get("cadence"), errors)
    if _canonical(current_subject.get("milestones")) != _canonical(candidate_subject.get("milestones")):
        milestone_errors: list[dict[str, str]] = []
        milestone_ids = _validate_milestones_model(candidate_subject.get("milestones"), milestone_errors)
        errors.extend(milestone_errors)
        if milestone_ids:
            candidate_counts = Counter(milestone_ids)
            current_ids = _validate_milestones_model(
                current_subject.get("milestones"), []
            )
            current_counts = Counter(current_ids)
            for milestone_id, count in candidate_counts.items():
                if count > max(current_counts.get(milestone_id, 0), 1):
                    errors.append(
                        field_error(
                            "DUPLICATE_MILESTONE_ID",
                            "draft.subject.milestones",
                            f"Milestone id '{milestone_id}' is duplicated; Mastery Milestone IDs must be unique.",
                        )
                    )

    current_topics = _topic_map(current_doc)
    candidate_topics_list = [t for t in candidate_doc.get("topics") or [] if isinstance(t, Mapping)]
    candidate_topics = _topic_map(candidate_doc)
    current_topic_counts = Counter(
        str(t.get("id") or "").strip()
        for t in current_doc.get("topics") or []
        if isinstance(t, Mapping)
    )
    candidate_topic_counts = Counter(
        str(t.get("id") or "").strip()
        for t in candidate_topics_list
    )
    for tid, count in candidate_topic_counts.items():
        if tid and count > max(current_topic_counts.get(tid, 0), 1):
            errors.append(
                field_error(
                    "DUPLICATE_TOPIC_ID",
                    "draft.topics",
                    f"Duplicate topic ID '{tid}'.",
                )
            )
        if not tid:
            errors.append(
                field_error(
                    "TOPIC_ID_REQUIRED",
                    "draft.topics",
                    "Every Topic needs a nonempty id.",
                )
            )

    for index, topic in enumerate(candidate_topics_list):
        tid = str(topic.get("id") or "").strip()
        before = current_topics.get(tid)
        before_meta = {k: v for k, v in before.items() if k != "subtopics"} if before else None
        after_meta = {k: v for k, v in topic.items() if k != "subtopics"}
        meta_changed = _canonical(before_meta) != _canonical(after_meta)
        if before is None or meta_changed:
            _validate_topic_title(
                topic.get("title"),
                f"draft.topics[{index}].title",
                "New Topic" if before is None else f"Topic '{tid}'",
                errors,
            )
            if before is None and not tid:
                errors.append(
                    field_error(
                        "TOPIC_ID_REQUIRED",
                        f"draft.topics[{index}].id",
                        "New Topics must include a nonempty id.",
                    )
                )
            if "order_index" in topic and not isinstance(topic.get("order_index"), int):
                errors.append(
                    field_error(
                        "INVALID_ORDER_INDEX",
                        f"draft.topics[{index}].order_index",
                        "Topic order_index must be an integer.",
                    )
                )
            if con is not None and tid:
                row = con.execute("SELECT subject_id FROM topics WHERE id = ?", (tid,)).fetchone()
                if row is not None and (
                    subject_id is None or str(row["subject_id"]) != subject_id
                ):
                    errors.append(
                        field_error(
                            "TOPIC_ID_CONFLICT",
                            f"draft.topics[{index}].id",
                            f"Topic ID '{tid}' already belongs to another subject.",
                        )
                    )

    current_subs_entries = _subtopic_entries(current_doc)
    candidate_subs_entries = _subtopic_entries(candidate_doc)
    current_subs_by_id: dict[str, dict[str, Any]] = {}
    for entry in current_subs_entries:
        if entry["id"] and entry["id"] not in current_subs_by_id:
            current_subs_by_id[entry["id"]] = entry
    current_sub_counts = Counter(entry["id"] for entry in current_subs_entries)
    candidate_sub_counts = Counter(entry["id"] for entry in candidate_subs_entries)
    for sid, count in candidate_sub_counts.items():
        if not sid:
            errors.append(
                field_error(
                    "SUBTOPIC_ID_REQUIRED",
                    "draft.topics",
                    "Every Subtopic needs a nonempty id.",
                )
            )
            continue
        if count > max(current_sub_counts.get(sid, 0), 1):
            errors.append(
                field_error(
                    "DUPLICATE_SUBTOPIC_ID",
                    "draft.topics",
                    f"Duplicate subtopic ID '{sid}'.",
                )
            )

    topic_ids_in_candidate = {
        str(t.get("id") or "").strip()
        for t in candidate_topics_list
        if str(t.get("id") or "").strip()
    }
    candidate_source_map = _source_map(candidate_doc)
    allowed_sources = set(candidate_source_map)
    if extra_allowed_source_ids:
        allowed_sources |= set(extra_allowed_source_ids)
    if con is not None and subject_id is not None:
        for row in con.execute(
            "SELECT source_id FROM source_subjects WHERE subject_id = ?", (subject_id,)
        ).fetchall():
            allowed_sources.add(str(row["source_id"]))

    for entry in candidate_subs_entries:
        sid = entry["id"]
        sub = entry["sub"]
        path = entry["path"]
        before_entry = current_subs_by_id.get(sid)
        before_sub = before_entry["sub"] if before_entry else None
        is_new = before_entry is None
        moved = bool(before_entry and before_entry["topic_id"] != entry["topic_id"])
        changed = is_new or moved or _canonical(before_sub) != _canonical(sub)
        if not changed:
            continue

        if is_new:
            if not sid:
                errors.append(
                    field_error(
                        "SUBTOPIC_ID_REQUIRED",
                        f"{path}.id",
                        "New Subtopics need a nonempty id.",
                    )
                )
            if not isinstance(sub.get("title"), str) or not str(sub.get("title") or "").strip():
                errors.append(
                    field_error(
                        "SUBTOPIC_TITLE_REQUIRED",
                        f"{path}.title",
                        "New Subtopics need a nonempty title.",
                    )
                )
        elif _canonical(before_sub.get("title")) != _canonical(sub.get("title")):
            if not isinstance(sub.get("title"), str) or not str(sub.get("title") or "").strip():
                errors.append(
                    field_error(
                        "SUBTOPIC_TITLE_REQUIRED",
                        f"{path}.title",
                        f"Subtopic '{sid}' title must be nonempty.",
                    )
                )

        tier = sub.get("tier", "core")
        if (is_new or _canonical((before_sub or {}).get("tier")) != _canonical(tier)):
            if str(tier) not in _VALID_TIERS:
                errors.append(
                    field_error(
                        "INVALID_SUBTOPIC_TIER",
                        f"{path}.tier",
                        f"Subtopic tier must be one of {sorted(_VALID_TIERS)}; received {tier!r}.",
                    )
                )

        outcomes = sub.get("outcomes")
        if isinstance(outcomes, Mapping) or isinstance(outcomes, list) or outcomes is None:
            outcomes_ok = _has_nonempty_outcomes(outcomes)
        else:
            outcomes_ok = False
            errors.append(
                field_error(
                    "INVALID_OUTCOMES",
                    f"{path}.outcomes",
                    "Intended Outcomes (`outcomes`) must be an object mapping ids to strings or an array of strings.",
                )
            )
        if is_new:
            if not outcomes_ok:
                label = str(sub.get("title") or sid or "new subtopic")
                errors.append(_required_outcomes_error(path, label))
        else:
            before_outcomes = (before_sub or {}).get("outcomes")
            if _has_nonempty_outcomes(before_outcomes) and _outcomes_empty(outcomes):
                errors.append(
                    field_error(
                        "OUTCOMES_REQUIRED",
                        f"{path}.outcomes",
                        f"Subtopic '{sid}' has existing Intended Outcomes; keep or update them "
                        "with at least one nonempty descriptive outcome rather than clearing them.",
                    )
                )

        raw_source_ids = sub.get("source_ids", [])
        if not isinstance(raw_source_ids, list):
            errors.append(
                field_error(
                    "INVALID_TYPE",
                    f"{path}.source_ids",
                    "`source_ids` must be an array of source IDs.",
                )
            )
        else:
            before_source_ids = (
                list((before_sub or {}).get("source_ids") or [])
                if before_sub and isinstance((before_sub or {}).get("source_ids"), list)
                else []
            )
            for source_id in raw_source_ids:
                source_key = str(source_id).strip()
                if not source_key or source_key in allowed_sources:
                    continue
                if source_key in before_source_ids:
                    # Pre-existing legacy reference on an existing subtopic is not
                    # treated as a new error; do not force unrelated backfill.
                    continue
                errors.append(
                    field_error(
                        "UNKNOWN_SOURCE",
                        f"{path}.source_ids",
                        f"Source '{source_key}' referenced by '{sid}' is not linked to subject "
                        f"'{subject_id}'." if subject_id else
                        f"Source '{source_key}' referenced by '{sid}' is not in draft sources.",
                    )
                )

        raw_prereqs = sub.get("prerequisites", [])
        if not isinstance(raw_prereqs, list) or any(not isinstance(p, str) for p in raw_prereqs):
            errors.append(
                field_error(
                    "INVALID_TYPE",
                    f"{path}.prerequisites",
                    "`prerequisites` must be an array of Subtopic IDs (strings).",
                )
            )

        if con is not None and sid:
            row = con.execute(
                "SELECT subject_id FROM subtopics WHERE id = ?", (sid,)
            ).fetchone()
            if row is not None and (
                subject_id is None or str(row["subject_id"]) != subject_id
            ):
                errors.append(
                    field_error(
                        "SUBTOPIC_ID_CONFLICT",
                        f"{path}.id",
                        f"Subtopic ID '{sid}' already belongs to another subject.",
                    )
                )

    # Source schema/uniqueness validation for changed/new sources only.
    current_sources = _source_map(current_doc)
    source_list = candidate_sources if isinstance(candidate_sources, list) else []
    current_source_counts = Counter(
        str(s.get("id") or "").strip()
        for s in current_doc.get("sources") or []
        if isinstance(s, Mapping)
    )
    candidate_source_counts = Counter(str(s.get("id") or "").strip() for s in source_list)
    for sid, count in candidate_source_counts.items():
        if not sid:
            errors.append(
                field_error(
                    "SOURCE_ID_REQUIRED",
                    "draft.sources",
                    "Every source needs a nonempty id.",
                )
            )
        elif count > max(current_source_counts.get(sid, 0), 1):
            errors.append(
                field_error(
                    "DUPLICATE_SOURCE_ID",
                    "draft.sources",
                    f"Duplicate source ID '{sid}'.",
                )
            )
    for index, src in enumerate(source_list):
        sid = str(src.get("id") or "").strip()
        before = current_sources.get(sid)
        if before is not None and _canonical(before) == _canonical(src):
            continue
        _validate_source_schema(src, index, errors)
        if con is not None and sid:
            row = con.execute(
                """
                SELECT ss.subject_id
                FROM sources s
                LEFT JOIN source_subjects ss ON ss.source_id = s.id
                WHERE s.id = ?
                """,
                (sid,),
            ).fetchall()
            links = {str(r["subject_id"]) for r in row if r["subject_id"] is not None}
            if links and (subject_id is None or any(link != subject_id for link in links)):
                errors.append(
                    field_error(
                        "SOURCE_ID_CONFLICT",
                        f"draft.sources[{index}].id",
                        f"Source ID '{sid}' already belongs to another subject.",
                    )
                )

    # Prerequisite graph validation: ignore errors already present in current
    # doc, report newly introduced missing/self/cycle errors.
    def graph_error(doc: Mapping[str, Any]) -> str | None:
        entries = _subtopic_entries(doc)
        nodes = {entry["id"] for entry in entries if entry["id"]}
        edges: dict[str, list[str]] = {}
        for entry in entries:
            sid = entry["id"]
            if not sid:
                continue
            prereqs = entry["sub"].get("prerequisites")
            if not isinstance(prereqs, list):
                continue
            edges[sid] = [str(p) for p in prereqs if isinstance(p, str)]
        try:
            validate_prerequisites_dag(edges, nodes)
        except DagValidationError as exc:
            return str(exc)
        return None

    current_graph_error = graph_error(current_doc)
    candidate_graph_error = graph_error(candidate_doc)
    if candidate_graph_error and candidate_graph_error != current_graph_error:
        field = "draft.prerequisites"
        message = candidate_graph_error
        import re as _re

        match = _re.search(r"Subtopic '([^']+)'", message)
        if match:
            field = f"draft.subtopics.{match.group(1)}.prerequisites"
        else:
            match = _re.search(r"for '([^']+)'", message)
            if match:
                field = f"draft.subtopics.{match.group(1)}.prerequisites"
        errors.append(
            field_error(
                "INVALID_PREREQUISITE_DAG",
                field,
                message,
            )
        )

    return _dedupe_errors(errors)


def validate_proposal_against_draft(
    proposal: Mapping[str, Any],
    current_doc: Mapping[str, Any],
    *,
    subject_id: str | None = None,
    lock_subject_id: str | None = None,
    con: sqlite3.Connection | None = None,
) -> list[dict[str, str]]:
    """Validate one normalized proposal against the current draft without mutating it."""
    shape_errors = validate_proposal_shape(proposal, lock_subject_id=lock_subject_id)
    if shape_errors:
        return shape_errors
    from app.features.subject_authoring.drafts import apply_section_value

    section = str(proposal.get("section") or "").strip().lower()
    value = proposal.get("value")
    topic_id = proposal.get("topic_id")
    target_id = proposal.get("target_id")
    try:
        candidate, _changed_keys = apply_section_value(
            json.loads(json.dumps(current_doc)),
            section,
            value,
            topic_id=str(topic_id) if topic_id else None,
            target_id=str(target_id) if target_id else None,
        )
    except ApiProblem as exc:
        return [field_error("INVALID_PROPOSAL", "proposal.value", exc.message)]
    except Exception as exc:  # defensive: malformed values should be repairable, never 500
        return [
            field_error(
                "INVALID_PROPOSAL",
                "proposal.value",
                f"Proposal value could not be applied: {exc}",
            )
        ]
    return validate_draft_transition(
        current_doc,
        candidate,
        subject_id=subject_id,
        lock_subject_id=lock_subject_id,
        con=con,
    )
