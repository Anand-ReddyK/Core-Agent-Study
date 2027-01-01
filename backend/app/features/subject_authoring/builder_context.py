"""Model-facing projections of a Builder's current Subject Draft."""

from collections.abc import Mapping
import re
from typing import Any

from app.features.subject_authoring.drafts import active_citation_source_ids, scope_signature
from app.features.subject_authoring.grounding import usable_read_for_source


def _fields(item: Mapping[str, Any], *keys: str) -> dict[str, Any]:
    return {key: item[key] for key in keys if key in item}


def _preview(item: dict[str, Any], key: str, limit: int) -> None:
    text = item.get(key)
    if isinstance(text, str) and len(text) > limit:
        item[key] = text[:limit] + "…"


def _mentioned(item: Mapping[str, Any], message: str) -> bool:
    return any(
        re.search(rf"(?<![\w.-]){re.escape(name.casefold())}(?![\w-])", message)
        for name in (item.get("id"), item.get("title"))
        if isinstance(name, str) and name
    )


def _subject_summary(doc: Mapping[str, Any]) -> dict[str, Any]:
    subject = doc.get("subject") or {}
    summary = _fields(subject, "id", "title", "description", "goal", "cadence")
    _preview(summary, "description", 400)
    summary["milestones"] = [
        _fields(item, "id", "label", "default_level")
        for item in subject.get("milestones") or []
    ]
    return summary


def _proposal_summary(proposal: Mapping[str, Any]) -> dict[str, Any]:
    summary = _fields(
        proposal, "id", "section", "field_key", "topic_id", "base_revision", "status",
        "summary", "rationale", "effective_source_ids", "stale_reason", "needs_review",
        "review_reason",
    )
    value = proposal.get("value")
    if isinstance(value, Mapping) and value.get("id"):
        summary["target_id"] = value["id"]
    if proposal.get("status") == "pending" and proposal.get("user_value") is not None:
        summary["has_user_value"] = True
    return summary


def build_builder_model_payload(
    state: Mapping[str, Any],
    *,
    mode: str,
    existing_subject: Mapping[str, Any] | None = None,
    handoff: Mapping[str, Any] | None = None,
    user_message: str | None = None,
) -> dict[str, Any]:
    """Default to current values, a curriculum index and targeted review feedback."""
    draft = state.get("draft") or {}
    research = state.get("research") or {}
    history = state.get("proposals") or []
    pending = state.get("pending_proposals") or []
    message = (user_message or "").casefold()
    reviewed = [
        p for p in reversed(history)
        if p["status"] != "pending"
        and (p.get("needs_review") or p["status"] in {"stale", "declined", "changes_requested"})
    ]
    # Keep unresolved reviews and the latest decision that explains what failed.
    decisions = [
        *pending,
        *(p for i, p in enumerate(reviewed)
          if i == 0 or p["status"] == "accepted" or _mentioned(p, message)),
    ]
    targets = {p.get("topic_id") for p in pending}
    targets.update(
        p["value"].get("id") for p in pending if isinstance(p.get("value"), Mapping)
    )
    relevant_sources = {
        source_id for p in pending for source_id in p.get("effective_source_ids") or []
    }
    topics = []
    for topic in draft.get("topics") or []:
        entry = _fields(topic, "id", "title")
        targeted = topic["id"] in targets or _mentioned(topic, message)
        if targeted:
            entry.update(_fields(topic, "description", "order_index"))
            _preview(entry, "description", 240)
        subtopics = []
        for sub in topic.get("subtopics") or []:
            if sub.get("archived"):
                continue
            item = _fields(sub, "id", "title", "source_ids")
            if sub["id"] in targets or _mentioned(sub, message):
                item.update(_fields(sub, "description", "tier", "prerequisites"))
                _preview(item, "description", 240)
            if targeted or "description" in item:
                relevant_sources.update(item.get("source_ids") or [])
            subtopics.append(item)
        entry["subtopics"] = subtopics
        topics.append(entry)

    active_ids = active_citation_source_ids(draft, history)
    research_current = bool(state.get("grounding_ready")) and research.get("scope_signature") == scope_signature(draft)
    read_records = state.get("read_sources") or []
    reads = [
        record for source in draft.get("sources") or []
        if research_current and (record := usable_read_for_source(source, read_records, draft)) is not None
    ]
    # Keep every Read Source identity. Only the most relevant reads get excerpts.
    excerpt_indices = set(sorted(
        range(len(reads)),
        key=lambda i: (
            reads[i].get("source_id") in relevant_sources or _mentioned(reads[i], message),
            reads[i].get("source_id") in active_ids,
            i,
        ),
        reverse=True,
    )[:3])
    read_summaries = []
    for i, read in enumerate(reads):
        item = _fields(read, "source_id", "id", "title", "url", "kind")
        if i in excerpt_indices:
            item.update(_fields(read, "excerpt"))
            _preview(item, "excerpt", 600)
        read_summaries.append(item)

    messages = state.get("messages") or []
    if messages and messages[-1]["role"] == "user" and messages[-1]["content"] == user_message:
        messages = messages[:-1]
    conversation = [_fields(m, "role", "content") for m in messages[-8:]]
    for turn in conversation:
        _preview(turn, "content", 1000)
    payload: dict[str, Any] = {
        "mode": mode,
        "draft_id": state.get("draft_id") or state.get("id"),
        "revision": state.get("revision"),
        **_fields(state, "active_evidence", "unresolved_decision"),
        "draft": {
            "subject": _subject_summary(draft),
            "topics": topics,
            "sources": [
                _fields(src, "id", "title", "url", "read")
                for src in draft.get("sources") or []
            ],
        },
        "proposals": [_proposal_summary(p) for p in decisions],
        "grounding": {
            "ready": bool(reads),
            "keyed_search_ok": research.get("scope_signature") == scope_signature(draft) and bool(state.get("search_primary_ok")),
            "query": research.get("query"),
            "active_citation_ids": active_ids,
            "read_sources": read_summaries,
            "search_errors": (state.get("search_errors") or [])[-3:],
        },
        "conversation": conversation,
        "learner_message": user_message,
    }
    if progress := state.get("progress"):
        payload["objective"] = str(progress["objective"])[:1000]
        payload["remaining_tasks"] = [
            _fields(task, "id", "status", "reason") for task in progress["tasks"]
            if task["required"] and task["status"] != "completed"
        ]
    if state.get("validation_errors"):
        payload["recent_repair_errors"] = state["validation_errors"]
    if existing_subject is not None:
        payload["existing_subject"] = {
            "subject": _fields(existing_subject.get("subject") or {}, "id", "title"),
        }
    if handoff is not None:
        payload["handoff"] = {
            **_fields(handoff, "subject_id", "goal", "durable_decisions"),
            "accepted_recommendations": [
                _fields(p, "section", "field_key", "summary", "rationale", "source_ids")
                for p in (handoff.get("accepted_recommendations") or [])[-3:]
                if isinstance(p, Mapping)
            ],
            "applied_edits": [
                _fields(edit, "date", "summary", "learner_specifications")
                for edit in (handoff.get("applied_edits") or [])[-3:]
                if isinstance(edit, Mapping)
            ],
        }
    return payload


def _active_topic(topic: Mapping[str, Any]) -> dict[str, Any]:
    return {
        **topic,
        "subtopics": [sub for sub in topic.get("subtopics") or [] if not sub.get("archived")],
    }


def _active_document(doc: Mapping[str, Any]) -> dict[str, Any]:
    return {**doc, "topics": [_active_topic(topic) for topic in doc.get("topics") or []]}


def read_builder_context(
    state: Mapping[str, Any],
    request: Any,
    *,
    existing_subject: Mapping[str, Any] | None,
    handoff: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Resolve only named sections and IDs in the turn's current draft snapshot."""
    if not isinstance(request, Mapping) or request.keys() - {"section", "id"}:
        return {"error": "Use read_context with section and, for a record, its exact id."}
    section = request.get("section")
    record_id = request.get("id")
    draft = state["draft"]
    value = None
    if record_id is None:
        if section == "draft":
            value = _active_document(draft)
        elif section == "existing_subject" and existing_subject is not None:
            value = _active_document(existing_subject)
        elif section == "research":
            # Edit orchestration and debug history are not research evidence.
            value = {k: v for k, v in (state.get("research") or {}).items() if k != "edit"}
        elif section == "handoff":
            value = handoff
    elif isinstance(record_id, str) and record_id:
        if section == "proposal":
            value = next((p for p in state["proposals"] if p["id"] == record_id), None)
        elif section == "source":
            source = next((s for s in draft["sources"] if s["id"] == record_id), None)
            read = next((s for s in state["read_sources"]
                         if (s.get("source_id") or s.get("id")) == record_id), None)
            if source is not None or read is not None:
                value = {"source": source, "read_source": read}
        elif section == "topic":
            value = next((_active_topic(t) for t in draft["topics"] if t["id"] == record_id), None)
        elif section == "subtopic":
            value = next((
                s for t in draft["topics"] for s in t.get("subtopics") or []
                if s["id"] == record_id and not s.get("archived")
            ), None)
    if value is None:
        return {"error": "That section or record is unavailable for this draft."}
    return {"section": section, "id": record_id, "revision": state["revision"], "value": value}
