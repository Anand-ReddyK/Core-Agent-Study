"""Per-subject glossary backend, validation, and mutations."""

from __future__ import annotations

import copy
import uuid
from pathlib import Path

from .common import iso, now_utc, parse_aware_time, parse_utc_timestamp
from .pacing import pacing_guard_action

GLOSSARY_TIERS = ("must-know", "recognise", "incidental")
TERMINOLOGY_PREFIX = "Terminology (good to know):"
GLOSSARY_RECONCILIATION_SCHEMA_VERSION = 1


def canonical_term(value: str) -> str:
    return value.strip().casefold()


def empty_glossary(subject_id: str) -> dict:
    return {"schema_version": 1, "subject": subject_id, "terms": []}


def is_archived_term(entry: dict | None) -> bool:
    return isinstance(entry, dict) and entry.get("archived") is True


def is_archived_card(card: dict | None) -> bool:
    return isinstance(card, dict) and card.get("archived") is True


def is_terminology_prefixed(value) -> bool:
    front = value.get("front") if isinstance(value, dict) else value
    return isinstance(front, str) and front.startswith(TERMINOLOGY_PREFIX)


def looks_like_terminology_card(card: dict | None) -> bool:
    if not isinstance(card, dict):
        return False
    front = str(card.get("front") or "").strip().casefold()
    return (
        is_terminology_card(card)
        or front.startswith("terminology")
        or front.startswith("good to know")
    )


def is_terminology_card(card: dict | None) -> bool:
    if not isinstance(card, dict):
        return False
    return bool(card.get("terminology")) or is_terminology_prefixed(card)


def terminology_front(term: str) -> str:
    return f"{TERMINOLOGY_PREFIX} {str(term).strip()}"


def terminology_back(entry: dict) -> str:
    return str(entry.get("definition") or "").strip()


def terminology_metadata(subject_id: str, entry: dict) -> dict:
    term = str(entry.get("term") or "").strip()
    return {
        "subject": subject_id,
        "term": term,
        "term_key": canonical_term(term),
    }


def term_requires_terminology_card(entry: dict) -> bool:
    return (
        not is_archived_term(entry)
        and entry.get("tier") == "recognise"
        and entry.get("card_exempt") is not True
    )


def card_metadata_matches(card: dict, subject_id: str, entry: dict) -> bool:
    meta = card.get("glossary_term")
    if meta is None:
        return True
    if not isinstance(meta, dict):
        return False
    term = str(entry.get("term") or "").strip()
    return (
        meta.get("subject") == subject_id
        and canonical_term(str(meta.get("term") or meta.get("term_key") or "")) == canonical_term(term)
    )


def validate_glossary_document(
    data,
    *,
    label: str,
    expected_subject: str | None,
    subject_ids: set[str],
    subtopic_ids: set[str],
    sources: set[str],
    card_ids: set[str],
    subtopic_subjects: dict[str, str] | None = None,
    cards_by_id: dict[str, dict] | None = None,
) -> list[str]:
    """Validate one glossary document and return human-readable errors."""
    errors: list[str] = []

    def fail(message: str) -> None:
        errors.append(f"{label}: {message}")

    if not isinstance(data, dict):
        return [f"{label}: glossary must be a JSON object"]
    if data.get("schema_version") != 1:
        fail("schema_version must be 1")
    subject = data.get("subject")
    if not isinstance(subject, str) or not subject.strip():
        fail("subject must be a non-empty string")
    else:
        if subject not in subject_ids:
            fail(f"unknown subject {subject}")
        if expected_subject is not None and subject != expected_subject:
            fail(f"subject {subject!r} does not match filename subject {expected_subject!r}")
    terms = data.get("terms")
    if not isinstance(terms, list):
        fail("terms must be a list")
        return errors

    canonical_terms: dict[str, int] = {}
    for position, entry in enumerate(terms):
        if not isinstance(entry, dict):
            continue
        term = entry.get("term")
        if not isinstance(term, str) or not term.strip():
            continue
        canonical = canonical_term(term)
        if canonical in canonical_terms:
            other = terms[canonical_terms[canonical]].get("term")
            fail(f"terms[{position}]: duplicate canonical term {term!r} (already {other!r})")
        else:
            canonical_terms[canonical] = position

    for position, entry in enumerate(terms):
        loc = f"terms[{position}]"
        if not isinstance(entry, dict):
            fail(f"{loc}: entry must be an object")
            continue
        term = entry.get("term")
        if not isinstance(term, str) or not term.strip():
            fail(f"{loc}: missing or empty term")
            own_canonical = None
        else:
            loc = f"{loc} ({term})"
            own_canonical = canonical_term(term)

        definition = entry.get("definition")
        if not isinstance(definition, str) or not definition.strip():
            fail(f"{loc}: missing or empty definition")

        tier = entry.get("tier")
        if not isinstance(tier, str) or not tier.strip():
            fail(f"{loc}: missing or empty tier")
        elif tier not in GLOSSARY_TIERS:
            fail(f"{loc}: unknown tier {tier}")

        aliases = entry.get("aliases", [])
        if not isinstance(aliases, list):
            fail(f"{loc}: aliases must be a list")
        else:
            seen_aliases: set[str] = set()
            for alias in aliases:
                if not isinstance(alias, str) or not alias.strip():
                    fail(f"{loc}: empty alias")
                    continue
                canonical = canonical_term(alias)
                if own_canonical is not None and canonical == own_canonical:
                    fail(f"{loc}: term appears in its own aliases: {alias!r}")
                elif canonical in seen_aliases:
                    fail(f"{loc}: duplicate alias {alias!r}")
                elif canonical in canonical_terms:
                    other = terms[canonical_terms[canonical]].get("term")
                    fail(f"{loc}: alias {alias!r} collides with canonical term {other!r}")
                seen_aliases.add(canonical)

        avoid = entry.get("avoid", [])
        if not isinstance(avoid, list):
            fail(f"{loc}: avoid must be a list")
        else:
            seen_avoid: set[str] = set()
            for item in avoid:
                if not isinstance(item, dict):
                    fail(f"{loc}: avoid entries must be objects with term and why")
                    continue
                avoid_term = item.get("term")
                avoid_why = item.get("why")
                if not isinstance(avoid_term, str) or not avoid_term.strip():
                    fail(f"{loc}: missing or empty avoid term")
                else:
                    canonical = canonical_term(avoid_term)
                    if own_canonical is not None and canonical == own_canonical:
                        fail(f"{loc}: term appears in its own avoid list: {avoid_term!r}")
                    elif canonical in seen_avoid:
                        fail(f"{loc}: duplicate avoid term {avoid_term!r}")
                    seen_avoid.add(canonical)
                if not isinstance(avoid_why, str) or not avoid_why.strip():
                    fail(f"{loc}: missing or empty avoid why")

        source_ids = entry.get("source_ids")
        if not isinstance(source_ids, list) or not source_ids:
            fail(f"{loc}: source_ids must be a non-empty list")
        else:
            for source in source_ids:
                if not isinstance(source, str) or not source.strip():
                    fail(f"{loc}: empty source id")
                elif source not in sources:
                    fail(f"{loc}: unknown source {source}")

        introduced = entry.get("introduced_in")
        if not isinstance(introduced, dict):
            fail(f"{loc}: introduced_in must be an object")
        else:
            subtopic = introduced.get("subtopic")
            if not isinstance(subtopic, str) or not subtopic.strip():
                fail(f"{loc}: missing or empty introduced_in.subtopic")
            elif subtopic not in subtopic_ids:
                fail(f"{loc}: unknown introduced_in subtopic {subtopic}")
            elif (
                subtopic_subjects is not None
                and isinstance(subject, str)
                and subtopic in subtopic_subjects
                and subtopic_subjects[subtopic] != subject
            ):
                fail(
                    f"{loc}: cross-subject introduced_in subtopic {subtopic!r} "
                    f"belongs to subject {subtopic_subjects[subtopic]!r}, not {subject!r}"
                )
            session_id = introduced.get("session_id")
            if not isinstance(session_id, str) or not session_id.strip():
                fail(f"{loc}: missing or empty introduced_in.session_id")
            timestamp = introduced.get("timestamp")
            if not isinstance(timestamp, str) or not timestamp.strip():
                fail(f"{loc}: missing or empty introduced_in.timestamp")
            elif parse_utc_timestamp(timestamp) is None:
                fail(f"{loc}: invalid UTC ISO timestamp {timestamp!r}")

        used_in = entry.get("used_in", [])
        if not isinstance(used_in, list):
            fail(f"{loc}: used_in must be a list")
        else:
            seen_used_in: set[str] = set()
            for used in used_in:
                if not isinstance(used, str) or not used.strip():
                    fail(f"{loc}: empty used_in subtopic")
                    continue
                if used in seen_used_in:
                    fail(f"{loc}: duplicate used_in subtopic {used!r}")
                else:
                    seen_used_in.add(used)
                if used not in subtopic_ids:
                    fail(f"{loc}: unknown used_in subtopic {used}")
                elif (
                    subtopic_subjects is not None
                    and isinstance(subject, str)
                    and used in subtopic_subjects
                    and subtopic_subjects[used] != subject
                ):
                    fail(
                        f"{loc}: cross-subject used_in subtopic {used!r} "
                        f"belongs to subject {subtopic_subjects[used]!r}, not {subject!r}"
                    )
            if isinstance(introduced, dict):
                defined_subtopic = introduced.get("subtopic")
                if (
                    isinstance(defined_subtopic, str)
                    and defined_subtopic.strip()
                    and defined_subtopic not in used_in
                ):
                    fail(
                        f"{loc}: introduced_in.subtopic {defined_subtopic!r} "
                        "must be present in used_in"
                    )

        # Term lifecycle metadata (archive/exemption) and card lifecycle.
        archived = entry.get("archived")
        if archived is not None and not isinstance(archived, bool):
            fail(f"{loc}: archived must be a boolean")
        if archived is True:
            if not isinstance(entry.get("archived_reason"), str) or not entry.get("archived_reason").strip():
                fail(f"{loc}: archived terms require a non-empty archived_reason")
            if parse_utc_timestamp(entry.get("archived_at")) is None:
                fail(f"{loc}: archived terms require an ISO UTC archived_at timestamp")

        card_exempt = entry.get("card_exempt")
        card_exempt_reason = entry.get("card_exempt_reason")
        if card_exempt is not None and not isinstance(card_exempt, bool):
            fail(f"{loc}: card_exempt must be a boolean")
        elif card_exempt is True:
            if not isinstance(card_exempt_reason, str) or not card_exempt_reason.strip():
                fail(f"{loc}: card_exempt requires a non-empty card_exempt_reason")
            if tier != "recognise":
                fail(f"{loc}: card_exempt is only allowed for recognise-tier terms")
        elif card_exempt_reason is not None:
            fail(f"{loc}: card_exempt_reason requires card_exempt true")

        card_id = entry.get("card_id")
        if card_id is not None:
            if not isinstance(card_id, str) or not card_id.strip():
                fail(f"{loc}: card_id must be a non-empty string or null")
            elif card_id not in card_ids:
                fail(f"{loc}: unknown card_id {card_id}")
            elif cards_by_id is not None and isinstance(cards_by_id.get(card_id), dict):
                card = cards_by_id[card_id]
                if archived is not True and isinstance(term, str) and term.strip():
                    if is_archived_card(card):
                        fail(f"{loc}: stale card link: linked card {card_id!r} is archived")
                    elif tier == "recognise":
                        if card_exempt is True:
                            if looks_like_terminology_card(card):
                                fail(
                                    f"{loc}: exempt recognise term must not link a terminology-prefixed or "
                                    f"wrongly prefixed card {card_id!r}"
                                )
                        elif looks_like_terminology_card(card) and not is_terminology_prefixed(card):
                            fail(
                                f"{loc}: wrongly prefixed terminology card {card_id!r}; "
                                f"front must start with {TERMINOLOGY_PREFIX!r}"
                            )
                        elif not is_terminology_prefixed(card):
                            fail(
                                f"{loc}: missing correctly prefixed terminology card {card_id!r}; "
                                f"front must start with {TERMINOLOGY_PREFIX!r}"
                            )
                        elif isinstance(meta := card.get("glossary_term"), dict) and (
                            meta.get("subject") != subject
                            or canonical_term(str(meta.get("term") or meta.get("term_key") or ""))
                            != (own_canonical or "")
                        ):
                            fail(
                                f"{loc}: linked terminology card {card_id!r} metadata does not match this term"
                            )
                    else:  # must-know / incidental
                        if looks_like_terminology_card(card):
                            fail(
                                f"{loc}: terminology-prefixed or wrongly prefixed card {card_id!r} "
                                "belongs only to non-exempt recognise-tier terms"
                            )
        elif (
            cards_by_id is not None
            and archived is not True
            and tier == "recognise"
            and card_exempt is not True
        ):
            fail(f"{loc}: missing linked terminology card for recognise-tier term")

    return errors


def validate_glossary_card_consistency(glossaries: dict[str, dict],
                                       cards_doc: dict | None) -> list[str]:
    """Detect missing, duplicate, orphan, combined, wrong-prefix, stale links."""

    errors: list[str] = []
    cards = cards_doc.get("cards", []) if isinstance(cards_doc, dict) else []
    cards_by_id = {
        card.get("id"): card for card in cards
        if isinstance(card, dict) and isinstance(card.get("id"), str) and card.get("id")
    }
    active_terms: list[dict] = []
    for subject_id, data in sorted(glossaries.items()):
        if not isinstance(data, dict):
            continue
        for position, entry in enumerate(data.get("terms") or []):
            if not isinstance(entry, dict) or not isinstance(entry.get("term"), str):
                continue
            if not entry["term"].strip() or is_archived_term(entry):
                continue
            active_terms.append({
                "subject": subject_id,
                "position": position,
                "entry": entry,
                "key": canonical_term(entry["term"]),
                "term": entry["term"].strip(),
            })

    link_map: dict[str, list[dict]] = {}
    for term in active_terms:
        card_id = term["entry"].get("card_id")
        if isinstance(card_id, str) and card_id:
            link_map.setdefault(card_id, []).append(term)

    metadata_claims: dict[tuple[str, str], list[str]] = {}
    front_claims: dict[str, list[str]] = {}
    for card_id, card in sorted(cards_by_id.items()):
        if is_archived_card(card):
            continue
        meta = card.get("glossary_term")
        if isinstance(meta, dict) and isinstance(meta.get("subject"), str) and (
            isinstance(meta.get("term_key"), str) or isinstance(meta.get("term"), str)
        ):
            key = canonical_term(str(meta.get("term_key") or meta.get("term") or ""))
            if key:
                metadata_claims.setdefault((meta["subject"], key), []).append(card_id)
        if is_terminology_card(card):
            front = str(card.get("front") or "").strip()
            if front:
                front_claims.setdefault(front, []).append(card_id)

    for (subject_id, key), card_ids in sorted(metadata_claims.items()):
        if len(card_ids) > 1:
            errors.append(
                f"glossary/{subject_id}.json ({key}): duplicate terminology cards {', '.join(card_ids)}"
            )
    for front, card_ids in sorted(front_claims.items()):
        if len(card_ids) > 1:
            errors.append(
                f"duplicate terminology cards share front {front!r}: {', '.join(card_ids)}"
            )

    considered: set[str] = {
        card_id for card_id, card in cards_by_id.items()
        if not is_archived_card(card) and looks_like_terminology_card(card)
    }
    considered.update(card_id for card_id in metadata_claims_present(cards_by_id, metadata_claims))
    for card_id, linked in link_map.items():
        for term in linked:
            entry = term["entry"]
            if (
                term_requires_terminology_card(entry)
                and card_id in cards_by_id
                and not is_archived_card(cards_by_id.get(card_id))
            ):
                considered.add(card_id)

    for card_id in sorted(considered):
        card = cards_by_id.get(card_id)
        if card is None or is_archived_card(card):
            continue
        linked = link_map.get(card_id, [])
        if len(linked) > 1 and (
            looks_like_terminology_card(card)
            or any(term_requires_terminology_card(term["entry"]) for term in linked)
        ):
            names = ", ".join(
                f"{term['subject']}:{term['term']}" for term in sorted(
                    linked, key=lambda item: (item["subject"], item["key"])
                )
            )
            errors.append(
                f"combined/shared terminology card {card_id}: linked by multiple terms ({names})"
            )
            continue
        if not linked:
            if is_terminology_card(card):
                errors.append(f"orphan terminology card {card_id}: not linked to any canonical term")
            elif looks_like_terminology_card(card):
                errors.append(
                    f"orphan terminology card {card_id}: wrongly prefixed or not linked to any canonical term"
                )
            continue
        term = linked[0]
        entry = term["entry"]
        subject_id = term["subject"]
        label = f"glossary/{subject_id}.json ({term['term']})"
        if not is_terminology_card(card):
            if term_requires_terminology_card(entry):
                errors.append(
                    f"{label}: wrongly prefixed or missing terminology card {card_id!r} "
                    f"(front must start with {TERMINOLOGY_PREFIX!r})"
                )
            elif looks_like_terminology_card(card):
                errors.append(
                    f"{label}: terminology-prefixed or wrongly prefixed card {card_id!r} "
                    "belongs only to non-exempt recognise-tier terms"
                )
            continue
        if not is_terminology_prefixed(card):
            errors.append(
                f"{label}: wrongly prefixed terminology card {card_id!r}; "
                f"front must start with {TERMINOLOGY_PREFIX!r}"
            )
        if entry.get("tier") != "recognise" or entry.get("card_exempt") is True:
            errors.append(
                f"{label}: terminology-prefixed card {card_id!r} belongs only to "
                "non-exempt recognise-tier terms"
            )
        if not card_metadata_matches(card, subject_id, entry):
            errors.append(
                f"{label}: stale/mismatched terminology card metadata on {card_id!r}"
            )

    for term in active_terms:
        entry = term["entry"]
        subject_id = term["subject"]
        label = f"glossary/{subject_id}.json ({term['term']})"
        card_id = entry.get("card_id")
        if isinstance(card_id, str) and card_id and card_id not in cards_by_id:
            errors.append(
                f"{label}: stale link to missing card {card_id!r}"
            )
            card_id = None
        if card_id and card_id in cards_by_id and is_archived_card(cards_by_id[card_id]):
            errors.append(
                f"{label}: stale link to archived card {card_id!r}"
            )
        if term_requires_terminology_card(entry):
            if not card_id:
                errors.append(f"{label}: missing linked terminology card")
            else:
                card = cards_by_id[card_id]
                if not is_terminology_prefixed(card):
                    errors.append(
                        f"{label}: wrongly prefixed or missing terminology card {card_id!r}; "
                        f"front must start with {TERMINOLOGY_PREFIX!r}"
                    )
    return errors


def metadata_claims_present(cards_by_id: dict[str, dict],
                            metadata_claims: dict[tuple[str, str], list[str]]) -> set[str]:
    present: set[str] = set()
    for card_ids in metadata_claims.values():
        for card_id in card_ids:
            card = cards_by_id.get(card_id)
            if isinstance(card, dict) and not is_archived_card(card):
                present.add(card_id)
    return present


def _content_status_for_new_card(term_item: dict | None) -> tuple[str, dict]:
    """Return conservative non-teaching status and copied audit fields for a new card."""

    if not isinstance(term_item, dict):
        return "draft", {}
    status = str(term_item.get("status") or "draft")
    if status == "approved":
        return "draft", {}
    if status == "quarantined":
        extras = {}
        if term_item.get("quarantined_reason"):
            extras["quarantined_reason"] = term_item.get("quarantined_reason")
        return "quarantined", extras
    if status == "stale":
        extras = {}
        for key in ("stale_reason", "stale_at", "stale_by_correction"):
            if term_item.get(key) is not None:
                extras[key] = term_item.get(key)
        return "stale", extras
    return "draft", {}


def _build_generated_card(subject_id: str, entry: dict, *, target: str, timestamp: str,
                          origin: str, reconciliation_id: str | None = None) -> dict:
    card = {
        "id": f"card-{uuid.uuid4().hex[:10]}",
        "target": target,
        "front": terminology_front(entry["term"]),
        "back": terminology_back(entry),
        "source_ids": [source for source in (entry.get("source_ids") or []) if isinstance(source, str)],
        "created_at": timestamp,
        "due_at": timestamp,
        "interval_days": 0,
        "streak": 0,
        "terminology": True,
        "glossary_term": terminology_metadata(subject_id, entry),
        "origin": origin,
    }
    if reconciliation_id:
        card["reconciliation_id"] = reconciliation_id
    return card


def _build_card_content_item(card: dict, *, term_item: dict | None, event_id: str | None,
                             session_id: str | None, status: str, timestamp: str,
                             audit_extras: dict | None = None,
                             reconciliation_id: str | None = None) -> dict:
    data = {
        "card_id": card["id"],
        "front": card["front"],
        "back": card["back"],
        "sources": list(card.get("source_ids") or []),
        "event_id": event_id,
        "session_id": session_id,
        "created_at": card.get("created_at") or timestamp,
        "terminology": True,
        "glossary_term": copy.deepcopy(card.get("glossary_term") or {}),
    }
    if reconciliation_id:
        data["reconciliation_id"] = reconciliation_id
    pack_binding = None
    if isinstance(term_item, dict):
        term_data = term_item.get("data") if isinstance(term_item.get("data"), dict) else {}
        if isinstance(term_data.get("knowledge_pack"), dict):
            pack_binding = copy.deepcopy(term_data["knowledge_pack"])
            data["knowledge_pack"] = pack_binding
    if audit_extras:
        data.update(copy.deepcopy(audit_extras))
    item = {
        "content_id": f"card:{card['id']}",
        "content_type": "flashcard",
        "target": card.get("target") or "",
        "session_id": session_id,
        "path": None,
        "status": status,
        "legacy": bool(term_item.get("legacy")) if isinstance(term_item, dict) else False,
        "sources": list(card.get("source_ids") or []),
        "data": data,
        "created_at": timestamp,
        "updated_at": timestamp,
    }
    if isinstance(term_item, dict):
        for key in ("pack_id", "pack_revision", "pack_digest"):
            if term_item.get(key) is not None:
                item[key] = term_item.get(key)
    # Normalized verification/parity columns require status-specific audit
    # fields on the top-level content item row as well as inside ``data``.
    if status == "quarantined":
        item["quarantined_reason"] = (
            item["data"].get("quarantined_reason")
            or "inherited from quarantined or legacy glossary term"
        )
    elif status == "stale":
        item["stale_reason"] = item["data"].get("stale_reason") or "inherited stale glossary term"
        item["stale_at"] = item["data"].get("stale_at") or timestamp
        item["stale_by_correction"] = (
            item["data"].get("stale_by_correction") or "correction:inherited-stale-glossary-term"
        )
    return item


def _review_downgrade_item(item: dict, timestamp: str, reason: str) -> str:
    """Downgrade approved->draft; quarantine/stale/draft stay conservative."""

    old_status = item.get("status")
    new_status = "draft" if old_status == "approved" else (old_status or "draft")
    if new_status != old_status:
        data = dict(item.get("data") or {})
        history = data.get("review_history")
        if not isinstance(history, list):
            history = []
        history.append({
            "from_status": old_status,
            "to_status": new_status,
            "at": timestamp,
            "reason": reason,
        })
        data["review_history"] = history
        item["data"] = data
        item["status"] = new_status
        item["updated_at"] = timestamp
    return old_status or ""


def _mark_content_archived(item: dict, *, timestamp: str, reason: str, actor: str,
                           replaced_by: list[str] | None = None,
                           reconciliation_id: str | None = None) -> None:
    data = dict(item.get("data") or {})
    data["archived"] = True
    data["archived_at"] = timestamp
    data["archived_reason"] = reason
    data["archived_by"] = actor
    if replaced_by:
        data["replaced_by"] = list(replaced_by)
    if reconciliation_id:
        data["reconciliation_id"] = reconciliation_id
    item["data"] = data
    item["updated_at"] = timestamp


def _mark_card_archived(card: dict, *, timestamp: str, reason: str, actor: str,
                        replaced_by: list[str] | None = None,
                        reconciliation_id: str | None = None) -> None:
    card["archived"] = True
    card["archived_at"] = timestamp
    card["archived_reason"] = reason
    card["archived_by"] = actor
    if replaced_by is not None:
        card["replaced_by"] = list(replaced_by)
    if reconciliation_id:
        card["reconciliation_id"] = reconciliation_id


def _append_card_history(entry: dict, record: dict) -> None:
    history = entry.get("card_history")
    if not isinstance(history, list):
        history = []
    history.append(record)
    entry["card_history"] = history


def _copy_term_card_fields(item: dict, entry: dict) -> None:
    data = dict(item.get("data") or {})
    data.update({
        "card_id": entry.get("card_id"),
        "tier": entry.get("tier"),
        "definition": entry.get("definition"),
        "aliases": list(entry.get("aliases") or []),
        "avoid": copy.deepcopy(entry.get("avoid") or []),
        "source_ids": list(entry.get("source_ids") or []),
        "card_exempt": bool(entry.get("card_exempt") is True),
        "card_exempt_reason": entry.get("card_exempt_reason") if entry.get("card_exempt") is True else None,
    })
    if entry.get("archived") is True:
        data["archived"] = True
        data["archived_at"] = entry.get("archived_at")
        data["archived_reason"] = entry.get("archived_reason")
    item["data"] = data
    item["sources"] = list(entry.get("source_ids") or [])


def _update_existing_card_text(card: dict, entry: dict, subject_id: str) -> None:
    card["front"] = terminology_front(entry["term"])
    card["back"] = terminology_back(entry)
    card["source_ids"] = [
        source for source in (entry.get("source_ids") or []) if isinstance(source, str)
    ]
    card["terminology"] = True
    card["glossary_term"] = terminology_metadata(subject_id, entry)


def _update_card_content_item(item: dict, card: dict, *, timestamp: str,
                              reason: str) -> str:
    old_status = _review_downgrade_item(item, timestamp, reason)
    data = dict(item.get("data") or {})
    data.update({
        "card_id": card["id"],
        "front": card["front"],
        "back": card["back"],
        "sources": list(card.get("source_ids") or []),
        "terminology": True,
        "glossary_term": copy.deepcopy(card.get("glossary_term") or {}),
    })
    item["data"] = data
    item["sources"] = list(card.get("source_ids") or [])
    item["updated_at"] = timestamp
    return old_status


def reconcile_glossary_repository(repo, *, actor: str = "maintainer",
                                  reason: str = "glossary terminology reconciliation",
                                  trigger: str = "cli",
                                  timestamp: str | None = None,
                                  persist: bool = True) -> dict:
    """Auditable, idempotent terminology-card reconciliation on repository/conn.

    ``repo`` is a StudyStore Repository/Transaction with glossary, cards,
    content-item, and event methods. Missing recognise cards are created with
    stable card IDs; combined/orphan/wrongly-prefixed/wrong-tier cards are
    archived with audit metadata and replacements; existing correct cards keep
    their IDs, scheduling fields, and review histories. Never upgrades trust
    and never writes progress/mastery/session evidence.
    """

    ts = timestamp or iso(now_utc())
    reconciliation_id = f"grec-{uuid.uuid4().hex[:12]}"
    event_id = uuid.uuid4().hex[:12]
    subjects = repo.list_glossary_subjects()
    glossaries = {
        subject_id: copy.deepcopy(repo.get_glossary(subject_id) or empty_glossary(subject_id))
        for subject_id in subjects
    }
    cards_doc = copy.deepcopy(repo.get_cards())
    cards = cards_doc.setdefault("cards", [])
    cards_by_id = {
        card["id"]: card for card in cards
        if isinstance(card, dict) and isinstance(card.get("id"), str) and card.get("id")
    }
    items = {
        item["content_id"]: copy.deepcopy(item)
        for item in repo.list_content_items()
    }

    active_terms: list[dict] = []
    for subject_id, data in sorted(glossaries.items()):
        for position, entry in enumerate(data.get("terms") or []):
            if not isinstance(entry, dict) or not isinstance(entry.get("term"), str):
                continue
            if not entry["term"].strip() or is_archived_term(entry):
                continue
            active_terms.append({
                "subject": subject_id,
                "position": position,
                "entry": entry,
                "key": canonical_term(entry["term"]),
                "term": entry["term"].strip(),
            })

    link_map: dict[str, list[dict]] = {}
    for term in active_terms:
        card_id = term["entry"].get("card_id")
        if isinstance(card_id, str) and card_id:
            link_map.setdefault(card_id, []).append(term)

    pre_archive: dict[str, dict] = {}
    for card in cards:
        if not isinstance(card, dict):
            continue
        card_id = card.get("id")
        if not isinstance(card_id, str) or not card_id or is_archived_card(card):
            continue
        linked = link_map.get(card_id, [])
        terminology_like = (
            is_terminology_card(card)
            or looks_like_terminology_card(card)
            or any(
                term["entry"].get("tier") == "recognise"
                and term["entry"].get("card_exempt") is not True
                for term in linked
            )
        )
        if not terminology_like:
            continue
        if is_terminology_prefixed(card) and len(linked) == 1:
            term = linked[0]
            entry = term["entry"]
            if (
                entry.get("tier") == "recognise"
                and entry.get("card_exempt") is not True
                and card_metadata_matches(card, term["subject"], entry)
            ):
                continue
        if len(linked) > 1:
            code = "combined"
            detail = (
                "combined/shared terminology card linked to multiple terms; archived and "
                "replaced by one terminology card per term"
            )
        elif not linked:
            meta = card.get("glossary_term")
            duplicate = False
            if isinstance(meta, dict) and isinstance(meta.get("subject"), str):
                meta_key = canonical_term(str(meta.get("term_key") or meta.get("term") or ""))
                for term in active_terms:
                    if term["subject"] == meta.get("subject") and term["key"] == meta_key:
                        if term["entry"].get("card_id") != card_id:
                            duplicate = True
                        break
            if duplicate:
                code = "duplicate"
                detail = "duplicate terminology card with no active link; archived"
            elif looks_like_terminology_card(card) and not is_terminology_prefixed(card):
                code = "wrong_prefix"
                detail = (
                    "wrongly prefixed/orphan terminology card; front does not start with "
                    f"{TERMINOLOGY_PREFIX!r}; archived"
                )
            else:
                code = "orphan"
                detail = "orphan terminology card with no canonical term link; archived"
        elif not is_terminology_prefixed(card):
            code = "wrong_prefix"
            detail = (
                "wrongly prefixed terminology card; front does not start with "
                f"{TERMINOLOGY_PREFIX!r}; archived and replaced"
            )
        else:
            term = linked[0]
            entry = term["entry"]
            if entry.get("tier") != "recognise" or entry.get("card_exempt") is True:
                code = "wrong_tier"
                detail = "terminology-prefixed card linked to non-recognise or exempt term; archived"
            elif not card_metadata_matches(card, term["subject"], entry):
                code = "metadata_mismatch"
                detail = "terminology card metadata does not match linked canonical term; archived"
            else:
                code = "invalid"
                detail = "invalid terminology card lifecycle; archived"
        pre_archive[card_id] = {
            "card_id": card_id,
            "reason_code": code,
            "reason": detail,
            "target": card.get("target") if isinstance(card.get("target"), str) else "",
            "linked_terms": [
                {"subject": term["subject"], "term": term["term"], "term_key": term["key"]}
                for term in linked
            ],
            "replacement_card_ids": [],
        }

    actions: list[dict] = []
    card_replacements: dict[str, dict] = {}
    new_cards_by_term: dict[tuple[str, str], str] = {}
    old_to_new: dict[str, list[str]] = {}
    cleared_links = 0
    updated_terms = 0

    # First compute term/card changes, then apply card archive metadata with
    # complete replacement mappings.
    changed_glossaries: set[str] = set()
    changed_items: set[str] = set()

    def make_card_for_term(term: dict, previous_card_id: str | None, reason_code: str,
                           reason_text: str) -> str:
        nonlocal updated_terms
        subject_id = term["subject"]
        entry = term["entry"]
        term_item_id = f"glossary:{subject_id}:{term['key']}"
        term_item = items.get(term_item_id)
        status, audit_extras = _content_status_for_new_card(term_item)
        introduced = entry.get("introduced_in") if isinstance(entry.get("introduced_in"), dict) else {}
        target = str(introduced.get("subtopic") or "")
        if not target and isinstance(entry.get("used_in"), list) and entry["used_in"]:
            target = str(entry["used_in"][0])
        card = _build_generated_card(
            subject_id, entry, target=target, timestamp=ts,
            origin=f"reconcile:{trigger}",
            reconciliation_id=reconciliation_id if persist else None,
        )
        cards.append(card)
        cards_by_id[card["id"]] = card
        new_item = _build_card_content_item(
            card, term_item=term_item, event_id=event_id if persist else None,
            session_id=None, status=status, timestamp=ts,
            audit_extras=audit_extras,
            reconciliation_id=reconciliation_id if persist else None,
        )
        items[new_item["content_id"]] = new_item
        changed_items.add(new_item["content_id"])
        entry["card_id"] = card["id"]
        _append_card_history(entry, {
            "action": "terminology_card_created",
            "card_id": card["id"],
            "previous_card_id": previous_card_id,
            "reason_code": reason_code,
            "reason": reason_text,
            "at": ts,
            "trigger": trigger,
            "reconciliation_id": reconciliation_id if persist else None,
        })
        changed_glossaries.add(subject_id)
        updated_terms += 1
        if term_item is not None:
            _copy_term_card_fields(term_item, entry)
            term_item["updated_at"] = ts
            changed_items.add(term_item_id)
        actions.append({
            "action": "create_card",
            "card_id": card["id"],
            "subject": subject_id,
            "term": entry["term"],
            "term_key": term["key"],
            "target": target,
            "status": status,
            "replaces_card_id": previous_card_id,
            "reason_code": reason_code,
        })
        new_cards_by_term[(subject_id, term["key"])] = card["id"]
        if previous_card_id:
            old_to_new.setdefault(previous_card_id, []).append(card["id"])
        return card["id"]

    for term in active_terms:
        entry = term["entry"]
        old_card_id = entry.get("card_id") if isinstance(entry.get("card_id"), str) else None
        old_card = cards_by_id.get(old_card_id) if old_card_id else None
        archive_planned = bool(old_card_id and old_card_id in pre_archive)
        stale_link = bool(
            old_card_id
            and (
                old_card is None
                or is_archived_card(old_card)
                or archive_planned
            )
        )
        if term_requires_terminology_card(entry):
            valid_kept = bool(
                old_card_id
                and old_card is not None
                and not is_archived_card(old_card)
                and not archive_planned
                and is_terminology_prefixed(old_card)
                and card_metadata_matches(old_card, term["subject"], entry)
            )
            if valid_kept:
                continue
            reason_code = "missing"
            reason_text = "recognise-tier term was missing a linked terminology card"
            if archive_planned:
                reason_code = pre_archive[old_card_id]["reason_code"]
                reason_text = pre_archive[old_card_id]["reason"]
            elif old_card_id and old_card is None:
                reason_code = "stale_link"
                reason_text = "stale link to missing terminology card was cleared"
            elif old_card_id and old_card is not None and is_archived_card(old_card):
                reason_code = "stale_archived_link"
                reason_text = "stale link to archived terminology card was cleared"
            make_card_for_term(term, old_card_id, reason_code, reason_text)
        else:
            # Must-know/incidental/exempt terms need no terminology card. Only
            # clear links to archived/planned-archive/missing cards; optional
            # ordinary manual links stay intact.
            if old_card_id and (
                archive_planned
                or old_card is None
                or is_archived_card(old_card)
            ):
                reason_code = "stale_link"
                reason_text = "link to archived or missing card cleared"
                if archive_planned:
                    reason_code = pre_archive[old_card_id]["reason_code"]
                    reason_text = pre_archive[old_card_id]["reason"]
                entry["card_id"] = None
                _append_card_history(entry, {
                    "action": "card_link_cleared",
                    "previous_card_id": old_card_id,
                    "reason_code": reason_code,
                    "reason": reason_text,
                    "at": ts,
                    "trigger": trigger,
                    "reconciliation_id": reconciliation_id if persist else None,
                })
                changed_glossaries.add(term["subject"])
                updated_terms += 1
                cleared_links += 1
                term_item = items.get(f"glossary:{term['subject']}:{term['key']}")
                if term_item is not None:
                    _copy_term_card_fields(term_item, entry)
                    term_item["updated_at"] = ts
                    changed_items.add(term_item["content_id"])
                actions.append({
                    "action": "clear_card_link",
                    "subject": term["subject"],
                    "term": entry["term"],
                    "term_key": term["key"],
                    "card_id": old_card_id,
                    "reason_code": reason_code,
                })

    for card_id, info in sorted(pre_archive.items()):
        card = cards_by_id.get(card_id)
        if card is None or is_archived_card(card):
            continue
        replacement_ids = list(dict.fromkeys(old_to_new.get(card_id, [])))
        info["replacement_card_ids"] = replacement_ids
        archive_reason = f"glossary reconciliation: {info['reason']}"
        if reason.strip():
            archive_reason = f"{archive_reason} ({reason.strip()})"
        _mark_card_archived(
            card, timestamp=ts, reason=archive_reason, actor=actor,
            replaced_by=replacement_ids,
            reconciliation_id=reconciliation_id if persist else None,
        )
        archive_action = {
            "action": "archive_card",
            "card_id": card_id,
            "reason_code": info["reason_code"],
            "reason": info["reason"],
            "linked_terms": info["linked_terms"],
            "replaced_by": replacement_ids,
        }
        if info.get("target"):
            archive_action["target"] = info["target"]
        if info.get("linked_terms"):
            linked_subjects = sorted({
                str(item.get("subject")) for item in info["linked_terms"] if item.get("subject")
            })
            if linked_subjects:
                archive_action["subjects"] = linked_subjects
        actions.append(archive_action)
        card_replacements[card_id] = {
            "archived": True,
            "reason_code": info["reason_code"],
            "replaced_by": replacement_ids,
            "linked_terms": info["linked_terms"],
        }
        item_id = f"card:{card_id}"
        card_item = items.get(item_id)
        if card_item is not None:
            _mark_content_archived(
                card_item, timestamp=ts, reason=archive_reason, actor=actor,
                replaced_by=replacement_ids,
                reconciliation_id=reconciliation_id if persist else None,
            )
            card_item["data"] = {
                **dict(card_item.get("data") or {}),
                "terminology": True,
                "glossary_term": copy.deepcopy(card.get("glossary_term") or {}),
            }
            changed_items.add(item_id)

    applied = bool(actions)
    validation_errors = validate_glossary_card_consistency(glossaries, cards_doc)
    report = {
        "schema_version": GLOSSARY_RECONCILIATION_SCHEMA_VERSION,
        "reconciliation_id": reconciliation_id,
        "created_at": ts,
        "trigger": trigger,
        "actor": actor,
        "reason": reason,
        "applied": applied,
        "changes_count": len(actions),
        "archived_cards": len([a for a in actions if a["action"] == "archive_card"]),
        "created_cards": len([a for a in actions if a["action"] == "create_card"]),
        "cleared_links": cleared_links,
        "updated_terms": updated_terms,
        "actions": actions,
        "card_replacements": card_replacements,
        "validation_errors": validation_errors,
        "changed_scopes": {
            "glossaries": bool(changed_glossaries),
            "cards": bool(actions),
            "content_items": bool(changed_items),
            "activity": bool(actions),
        },
        "persisted": bool(persist and applied),
    }
    if not persist or not applied:
        return report

    # Persist audit record/event and modified records in the same transaction.
    audit_record = {key: value for key, value in report.items() if key != "changed_scopes"}
    audit_record["event_id"] = event_id
    # Derive involved subjects from actions/links.
    involved_subjects: set[str] = set()
    targets_involved: set[str] = set()
    for action in actions:
        if action.get("subject"):
            involved_subjects.add(str(action["subject"]))
        for linked in action.get("linked_terms") or []:
            if linked.get("subject"):
                involved_subjects.add(str(linked["subject"]))
        for subject in action.get("subjects") or []:
            involved_subjects.add(str(subject))
        if action.get("target"):
            targets_involved.add(str(action["target"]))
    for card_id in pre_archive:
        card = cards_by_id.get(card_id)
        if isinstance(card, dict) and isinstance(card.get("target"), str) and card["target"]:
            targets_involved.add(card["target"])
    repo.save_glossary_reconciliation(audit_record)
    event_record = {
        "event_id": event_id,
        "timestamp": ts,
        "type": "glossary_reconcile",
        "message": (
            f"Glossary reconciliation: archived {report['archived_cards']} card(s), "
            f"created {report['created_cards']} card(s), updated {report['updated_terms']} term(s)"
        ),
        "session_id": None,
        "mode": "standalone",
        "targets": sorted(targets_involved),
        "subjects": sorted(involved_subjects),
        "data": {
            "schema_version": GLOSSARY_RECONCILIATION_SCHEMA_VERSION,
            "reconciliation_id": reconciliation_id,
            "trigger": trigger,
            "actor": actor,
            "reason": reason,
            "applied": True,
            "changes_count": report["changes_count"],
            "archived_cards": report["archived_cards"],
            "created_cards": report["created_cards"],
            "cleared_links": report["cleared_links"],
            "updated_terms": report["updated_terms"],
            "actions": actions,
            "card_replacements": card_replacements,
        },
    }
    if hasattr(repo, "append_event"):
        repo.append_event(event_record)
    else:
        repo.insert_event(event_record)
    for subject_id in changed_glossaries:
        repo.save_glossary(subject_id, glossaries[subject_id])
    if actions:
        repo.save_cards(cards_doc)
    for content_id in changed_items:
        if content_id in items:
            repo.save_content_item(items[content_id])
    report["event_id"] = event_id
    return report


class GlossaryMixin:
    @property
    def glossary_dir(self) -> Path:
        return self.root / "glossary"

    def subject_ids(self) -> set[str]:
        return {subject["id"] for subject in self.curriculum.get("subjects", [])}

    def subtopic_subjects(self) -> dict[str, str]:
        return {
            subtopic_id: subject["id"]
            for subtopic_id, (subject, _, _) in self.index.items()
        }

    def require_glossary_subject(self, subject_id: str) -> None:
        if not isinstance(subject_id, str) or subject_id not in self.subject_ids():
            raise ValueError(f"unknown subject {subject_id}")

    def require_subject_target(self, subject_id: str, target: str) -> None:
        self.require_glossary_subject(subject_id)
        self.require_targets([target])
        owner = self.index[target][0]["id"]
        if owner != subject_id:
            raise ValueError(
                f"target subtopic {target} belongs to subject {owner!r}, not {subject_id!r}"
            )

    def _glossary_repo(self):
        return self._active_tx if self._active_tx is not None else self.store

    def validate_glossaries(self) -> list[str]:
        subject_ids = self.subject_ids()
        subtopic_ids = set(self.index)
        subtopic_subjects = self.subtopic_subjects()
        repo = self._glossary_repo()
        sources = (
            self.all_approved_source_ids()
            if hasattr(self, "all_approved_source_ids") else self.source_ids()
        )
        cards_doc = repo.get_cards() if hasattr(repo, "get_cards") else self.cards
        cards = cards_doc.get("cards", []) if isinstance(cards_doc, dict) else []
        cards_by_id = {
            card.get("id"): card for card in cards
            if isinstance(card, dict) and isinstance(card.get("id"), str) and card.get("id")
        }
        card_ids = set(cards_by_id)
        glossaries: dict[str, dict] = {}
        errors: list[str] = []
        for subject_id in repo.list_glossary_subjects():
            label = f"glossary/{subject_id}.json"
            data = repo.get_glossary(subject_id)
            if not isinstance(data, dict):
                data = empty_glossary(subject_id)
            glossaries[subject_id] = data
            errors.extend(validate_glossary_document(
                data,
                label=label,
                expected_subject=subject_id,
                subject_ids=subject_ids,
                subtopic_ids=subtopic_ids,
                sources=sources,
                card_ids=card_ids,
                subtopic_subjects=subtopic_subjects,
                cards_by_id=cards_by_id,
            ))
        errors.extend(validate_glossary_card_consistency(glossaries, cards_doc))
        return list(dict.fromkeys(errors))

    def glossary_path(self, subject_id: str) -> Path:
        return self.glossary_dir / f"{subject_id}.json"

    def _read_glossary(self, subject_id: str) -> dict:
        self.require_glossary_subject(subject_id)
        if self._active_tx is not None:
            data = self._active_tx.get_glossary(subject_id)
        else:
            data = self.store.get_glossary(subject_id)
        if data is None:
            return empty_glossary(subject_id)
        if not isinstance(data, dict) or not isinstance(data.get("terms"), list):
            raise ValueError(f"invalid glossary record glossary/{subject_id}.json")
        return data

    def _write_glossary(self, subject_id: str, data: dict) -> None:
        if self._active_tx is not None:
            self._active_tx.save_glossary(subject_id, data)
            self._mark_dirty("glossaries")
            return
        self.store.save_glossary(subject_id, data)

    def _validate_candidate(self, subject_id: str, data: dict, cards_doc: dict | None = None) -> None:
        repo = self._glossary_repo()
        if cards_doc is None:
            cards_doc = (
                self._active_tx.get_cards()
                if self._active_tx is not None
                else (self.cards if hasattr(self, "cards") else self.store.get_cards())
            )
        cards = cards_doc.get("cards", []) if isinstance(cards_doc, dict) else []
        cards_by_id = {
            card.get("id"): card for card in cards
            if isinstance(card, dict) and isinstance(card.get("id"), str) and card.get("id")
        }
        glossaries = {
            sid: (repo.get_glossary(sid) or empty_glossary(sid))
            for sid in repo.list_glossary_subjects()
        }
        glossaries[subject_id] = data
        errors = validate_glossary_document(
            data,
            label=f"glossary/{subject_id}.json",
            expected_subject=subject_id,
            subject_ids=self.subject_ids(),
            subtopic_ids=set(self.index),
            sources=(
                self.all_approved_source_ids()
                if hasattr(self, "all_approved_source_ids") else self.source_ids()
            ),
            card_ids=set(cards_by_id),
            subtopic_subjects=self.subtopic_subjects(),
            cards_by_id=cards_by_id,
        )
        errors.extend(validate_glossary_card_consistency(glossaries, cards_doc))
        if errors:
            raise ValueError("\n".join(dict.fromkeys(errors)))

    def glossary_list(self, subject_id: str, tier: str | None = None,
                      target: str | None = None) -> list[str]:
        self.require_glossary_subject(subject_id)
        if tier is not None and tier not in GLOSSARY_TIERS:
            raise ValueError(f"unknown glossary tier {tier}")
        if target is not None:
            self.require_subject_target(subject_id, target)
        data = self.visible_glossary(subject_id)
        entries = []
        for entry in data["terms"]:
            if not isinstance(entry, dict):
                continue
            if tier is not None and entry.get("tier") != tier:
                continue
            if target is not None:
                introduced = entry.get("introduced_in")
                introduced_target = introduced.get("subtopic") if isinstance(introduced, dict) else None
                used_in = entry.get("used_in") if isinstance(entry.get("used_in"), list) else []
                if introduced_target != target and target not in used_in:
                    continue
            term = entry.get("term")
            if isinstance(term, str):
                entries.append(term)
        return sorted(entries, key=lambda item: (item.casefold(), item))

    def glossary_show(self, subject_id: str, requested_terms: list[str]) -> dict:
        self.require_glossary_subject(subject_id)
        if not requested_terms:
            raise ValueError("at least one glossary term is required")
        data = self.visible_glossary(subject_id)
        by_term = {}
        for entry in data["terms"]:
            if isinstance(entry, dict) and isinstance(entry.get("term"), str):
                by_term.setdefault(canonical_term(entry["term"]), entry)
        entries = []
        missing = []
        seen = set()
        for raw in requested_terms:
            if not isinstance(raw, str) or not raw.strip():
                raise ValueError("glossary term cannot be empty")
            canonical = canonical_term(raw)
            if canonical in seen:
                continue
            seen.add(canonical)
            if canonical in by_term:
                entries.append(by_term[canonical])
            else:
                missing.append(raw.strip())
        return {"subject": subject_id, "entries": entries, "missing": missing}

    def glossary_search(self, subject_id: str, queries: list[str]) -> dict:
        self.require_glossary_subject(subject_id)
        normalized = []
        for query in queries:
            if not isinstance(query, str) or not query.strip():
                raise ValueError("glossary search query cannot be empty")
            normalized.append(query.strip().casefold())
        if not normalized:
            raise ValueError("at least one search query is required")
        data = self.visible_glossary(subject_id)
        matches = []
        for entry in data["terms"]:
            if not isinstance(entry, dict):
                continue
            pieces = [entry.get("term", ""), entry.get("definition", ""), entry.get("tier", "")]
            aliases = entry.get("aliases", [])
            if isinstance(aliases, list):
                pieces.extend(aliases)
            avoid = entry.get("avoid", [])
            if isinstance(avoid, list):
                for item in avoid:
                    if isinstance(item, dict):
                        pieces.extend([item.get("term", ""), item.get("why", "")])
            introduced = entry.get("introduced_in")
            if isinstance(introduced, dict):
                pieces.append(introduced.get("subtopic", ""))
            used_in = entry.get("used_in", [])
            if isinstance(used_in, list):
                pieces.extend(used_in)
            haystack = "\n".join(str(piece) for piece in pieces if isinstance(piece, str)).casefold()
            if any(query in haystack for query in normalized):
                matches.append(entry)
        matches.sort(key=lambda entry: (
            str(entry.get("term", "")).casefold(), str(entry.get("term", ""))
        ))
        return {"subject": subject_id, "entries": matches}

    def _find_glossary_entry(self, data: dict, term: str) -> tuple[int, dict]:
        canonical = canonical_term(term)
        for position, entry in enumerate(data.get("terms") or []):
            if isinstance(entry, dict) and isinstance(entry.get("term"), str) and (
                canonical_term(entry["term"]) == canonical
            ):
                return position, entry
        raise ValueError(f"unknown glossary term {term!r}")

    def _require_glossary_mutation_session(self, target: str) -> dict:
        active = self.current_session()
        if not active or active.get("status") != "active":
            raise ValueError("glossary changes require an active learn or revise session")
        if active.get("mode") not in {"learn", "revise"}:
            raise ValueError("glossary changes require a learn or revise session")
        if target not in active.get("targets", []):
            raise ValueError("glossary target is outside the active session scope")
        return active

    def glossary_add(
        self,
        subject_id: str,
        term: str,
        definition: str,
        tier: str,
        target: str,
        sources: list[str],
        aliases: list[str] | None = None,
        avoid: list[dict] | None = None,
        card_id: str | None = None,
        backfill: bool = False,
        session_id: str | None = None,
        timestamp: str | None = None,
        card_exempt: bool = False,
        card_exempt_reason: str | None = None,
        request_id: str | None = None,
    ) -> dict:
        def operation():
            self.require_subject_target(subject_id, target)
            active = None
            historical_session_id = None
            if backfill:
                if not isinstance(session_id, str) or not session_id.strip():
                    raise ValueError("--session-id is required for glossary backfill")
                if timestamp is None or not str(timestamp).strip():
                    raise ValueError("--timestamp is required for glossary backfill")
                parsed = parse_aware_time(timestamp)
                if parsed is None:
                    raise ValueError(f"invalid ISO timestamp {timestamp!r}")
                timestamp_iso = iso(parsed)
                historical_session_id = session_id.strip()
                current = self.current_session()
                if current and current.get("status") in {"active", "paused"}:
                    raise ValueError(
                        "glossary --backfill cannot introduce material while a session is active or paused; "
                        "use normal 'glossary add' under the active session's pacing guards, or finish the "
                        "session before historical backfill"
                    )
                known_session = (
                    self._active_tx.get_session(historical_session_id)
                    if self._active_tx is not None else self.store.get_session(historical_session_id)
                )
                if known_session is not None and known_session.get("status") in {"active", "paused"}:
                    raise ValueError(
                        "glossary --backfill cannot target an active or paused session; close it before "
                        "historical backfill or record the term through the active session's pacing guards"
                    )
            else:
                if session_id is not None or timestamp is not None:
                    raise ValueError("--session-id and --timestamp are only valid with --backfill")
                active = self._require_glossary_mutation_session(target)
                timestamp_iso = iso(now_utc())

            if not isinstance(tier, str) or tier not in GLOSSARY_TIERS:
                raise ValueError(f"unknown glossary tier {tier}")
            if card_exempt and tier != "recognise":
                raise ValueError("card_exempt is only allowed for recognise-tier terms")
            if card_exempt and (not isinstance(card_exempt_reason, str) or not card_exempt_reason.strip()):
                raise ValueError("card_exempt requires a non-empty card_exempt_reason")
            if card_exempt_reason is not None and not card_exempt:
                raise ValueError("card_exempt_reason requires card_exempt true")

            clean_aliases = [
                item.strip() if isinstance(item, str) else item
                for item in (aliases or [])
            ]
            clean_avoid = []
            for item in avoid or []:
                if isinstance(item, dict):
                    clean_avoid.append({
                        "term": item.get("term").strip() if isinstance(item.get("term"), str) else item.get("term"),
                        "why": item.get("why").strip() if isinstance(item.get("why"), str) else item.get("why"),
                    })
                else:
                    clean_avoid.append(item)
            source_list = list(dict.fromkeys(sources or []))
            pack_binding = None if backfill else self.content_pack_binding(target, active)
            cards_doc = copy.deepcopy(
                self._active_tx.get_cards()
                if self._active_tx is not None else self.cards
            )
            cards = cards_doc.setdefault("cards", [])
            cards_by_id = {
                card.get("id"): card for card in cards
                if isinstance(card, dict) and isinstance(card.get("id"), str) and card.get("id")
            }
            explicit_card = cards_by_id.get(card_id) if card_id else None
            if card_id:
                if explicit_card is None:
                    raise ValueError(f"unknown card_id {card_id!r}")
                if is_archived_card(explicit_card):
                    raise ValueError(f"card_id {card_id!r} is archived and cannot be linked")
            event_id = uuid.uuid4().hex[:12]
            entry = {
                "term": term.strip() if isinstance(term, str) else term,
                "aliases": clean_aliases,
                "definition": definition.strip() if isinstance(definition, str) else definition,
                "tier": tier,
                "avoid": clean_avoid,
                "source_ids": source_list,
                "introduced_in": {
                    "subtopic": target,
                    "session_id": historical_session_id if backfill else active["id"],
                    "timestamp": timestamp_iso,
                },
                "used_in": [target],
                "card_id": card_id,
            }
            if card_exempt:
                entry["card_exempt"] = True
                entry["card_exempt_reason"] = card_exempt_reason.strip()

            new_card = None
            new_card_item = None
            if tier == "recognise" and not card_exempt:
                if card_id:
                    raise ValueError(
                        "recognise-tier terminology cards are generated automatically; omit --card-id "
                        "or set explicit --card-exempt with --card-exempt-reason"
                    )
                new_card = _build_generated_card(
                    subject_id, entry, target=target, timestamp=timestamp_iso, origin="glossary_add",
                )
                entry["card_id"] = new_card["id"]
                cards.append(new_card)
                cards_by_id[new_card["id"]] = new_card
                new_card_item = _build_card_content_item(
                    new_card, term_item={
                        "status": "draft",
                        "legacy": False,
                        "data": ({"knowledge_pack": pack_binding} if pack_binding else {}),
                        **({
                            "pack_id": pack_binding.get("pack_id"),
                            "pack_revision": pack_binding.get("revision"),
                            "pack_digest": pack_binding.get("digest"),
                        } if pack_binding else {}),
                    },
                    event_id=event_id,
                    session_id=None if backfill else active["id"],
                    status="draft",
                    timestamp=timestamp_iso,
                )
                # Attach the knowledge-pack binding explicitly to the generated card item.
                if pack_binding:
                    new_card_item["data"]["knowledge_pack"] = pack_binding
                    new_card_item["pack_id"] = pack_binding.get("pack_id")
                    new_card_item["pack_revision"] = pack_binding.get("revision")
                    new_card_item["pack_digest"] = pack_binding.get("digest")
            elif card_id and explicit_card is not None and looks_like_terminology_card(explicit_card):
                raise ValueError(
                    "terminology-prefixed or wrongly prefixed cards belong only to non-exempt "
                    f"recognise-tier terms; cannot link {card_id!r} to tier {tier!r}"
                )

            existing = self._read_glossary(subject_id)
            candidate = {
                "schema_version": 1,
                "subject": subject_id,
                "terms": [*existing.get("terms", []), entry],
            }
            self._validate_candidate(subject_id, candidate, cards_doc=cards_doc)
            pacing_meta = None
            if not backfill:
                pacing_meta = pacing_guard_action(
                    self, active, "glossary_add", target=target, term=entry["term"],
                )
            self._write_glossary(subject_id, candidate)
            if new_card is not None:
                self.cards = cards_doc
                self.save_cards()

            content_id = f"glossary:{subject_id}:{canonical_term(entry['term'])}"
            term_id = f"term:{subject_id.strip().casefold()}:{canonical_term(entry['term'])}"
            data = {
                "subject": subject_id,
                "term": entry["term"],
                "term_id": term_id,
                "tier": tier,
                "target": target,
                "content_id": content_id,
                "status": "draft",
                "card_id": entry.get("card_id"),
                "card_content_id": f"card:{entry['card_id']}" if entry.get("card_id") else None,
                "terminology_card": bool(new_card is not None),
                "card_exempt": bool(card_exempt),
                **({"card_exempt_reason": entry.get("card_exempt_reason")} if card_exempt else {}),
                **({"knowledge_pack": pack_binding} if pack_binding else {}),
                **({"pacing": pacing_meta} if pacing_meta else {}),
            }
            if backfill:
                data["backfill"] = True
                data["historical_session_id"] = historical_session_id
                self.log_activity(
                    None, "glossary_add", f"Glossary term added: {entry['term']}",
                    [target], data, timestamp=timestamp_iso, event_id=event_id,
                )
            else:
                self.log_activity(
                    active, "glossary_add", f"Glossary term added: {entry['term']}",
                    [target], data, timestamp=timestamp_iso, event_id=event_id,
                )
            tx = self._active_tx
            tx.save_content_item({
                "content_id": content_id,
                "content_type": "glossary_term",
                "target": target,
                "session_id": active["id"] if not backfill else None,
                "path": None,
                "status": "draft",
                "legacy": False,
                "sources": source_list,
                **({
                    "pack_id": pack_binding.get("pack_id"),
                    "pack_revision": pack_binding.get("revision"),
                    "pack_digest": pack_binding.get("digest"),
                } if pack_binding else {}),
                "data": {
                    "subject": subject_id,
                    "term": entry["term"],
                    "term_id": term_id,
                    "term_key": canonical_term(entry["term"]),
                    "tier": tier,
                    "definition": entry["definition"],
                    "aliases": list(entry.get("aliases") or []),
                    "avoid": copy.deepcopy(entry.get("avoid") or []),
                    "source_ids": source_list,
                    "card_id": entry.get("card_id"),
                    "card_exempt": bool(card_exempt),
                    "card_exempt_reason": entry.get("card_exempt_reason"),
                    "used_in": list(entry.get("used_in") or [target]),
                    "introduced_in": entry.get("introduced_in"),
                    "event_id": event_id,
                    "session_id": active["id"] if not backfill else None,
                    **({"knowledge_pack": pack_binding} if pack_binding else {}),
                },
                "created_at": timestamp_iso,
                "updated_at": timestamp_iso,
            })
            if new_card_item is not None:
                tx.save_content_item(new_card_item)
            self._mark_dirty("glossaries")
            if new_card is not None:
                self._mark_dirty("cards")
            return entry

        return self._mutate("glossary_add", operation, request_id=request_id)

    def glossary_update(
        self,
        subject_id: str,
        term: str,
        *,
        target: str | None = None,
        definition: str | None = None,
        tier: str | None = None,
        aliases: list[str] | None = None,
        clear_aliases: bool = False,
        avoid: list[dict] | None = None,
        clear_avoid: bool = False,
        sources: list[str] | None = None,
        card_exempt: bool | None = None,
        card_exempt_reason: str | None = None,
        request_id: str | None = None,
    ) -> dict:
        def operation():
            self.require_glossary_subject(subject_id)
            data = copy.deepcopy(self._read_glossary(subject_id))
            position, original = self._find_glossary_entry(data, term)
            if is_archived_term(original):
                raise ValueError(f"glossary term {original.get('term')!r} is archived and cannot be updated")
            introduced = original.get("introduced_in") if isinstance(original.get("introduced_in"), dict) else {}
            used_in = [item for item in (original.get("used_in") or []) if isinstance(item, str)]
            effective_target = target or introduced.get("subtopic")
            if not isinstance(effective_target, str) or not effective_target.strip():
                raise ValueError("glossary term has no target subtopic for session validation")
            self.require_subject_target(subject_id, effective_target)
            if target is not None and effective_target not in used_in:
                raise ValueError(
                    f"target {effective_target!r} is not recorded in used_in for term {original['term']!r}"
                )
            active = self._require_glossary_mutation_session(effective_target)

            requested_fields = {
                "definition": definition is not None,
                "tier": tier is not None,
                "aliases": aliases is not None or clear_aliases,
                "avoid": avoid is not None or clear_avoid,
                "sources": sources is not None,
                "card_exempt": card_exempt is not None or card_exempt_reason is not None,
            }
            if not any(requested_fields.values()):
                raise ValueError(
                    "glossary update requires at least one change: --definition, --tier, --alias/--clear-aliases, "
                    "--avoid/--clear-avoid, --source, or --card-exempt/--no-card-exempt"
                )
            if aliases is not None and clear_aliases:
                raise ValueError("use either --alias or --clear-aliases, not both")
            if avoid is not None and clear_avoid:
                raise ValueError("use either --avoid or --clear-avoid, not both")
            if tier is not None and tier not in GLOSSARY_TIERS:
                raise ValueError(f"unknown glossary tier {tier}")
            if definition is not None and (not isinstance(definition, str) or not definition.strip()):
                raise ValueError("definition must be a non-empty string")
            if sources is not None and not list(dict.fromkeys(sources)):
                raise ValueError("source_ids must not be empty")

            timestamp_iso = iso(now_utc())
            event_id = uuid.uuid4().hex[:12]
            old_entry = copy.deepcopy(original)
            new_entry = copy.deepcopy(original)
            changes: dict[str, dict] = {}

            def record(field: str, before, after) -> None:
                if before != after:
                    changes[field] = {"before": before, "after": after}

            if definition is not None:
                cleaned = definition.strip()
                record("definition", old_entry.get("definition"), cleaned)
                new_entry["definition"] = cleaned
            if tier is not None:
                record("tier", old_entry.get("tier"), tier)
                new_entry["tier"] = tier
            if aliases is not None:
                cleaned = [item.strip() if isinstance(item, str) else item for item in aliases]
                record("aliases", list(old_entry.get("aliases") or []), cleaned)
                new_entry["aliases"] = cleaned
            elif clear_aliases:
                record("aliases", list(old_entry.get("aliases") or []), [])
                new_entry["aliases"] = []
            if avoid is not None:
                cleaned_avoid = []
                for item in avoid:
                    if isinstance(item, dict):
                        cleaned_avoid.append({
                            "term": item.get("term").strip() if isinstance(item.get("term"), str) else item.get("term"),
                            "why": item.get("why").strip() if isinstance(item.get("why"), str) else item.get("why"),
                        })
                    else:
                        cleaned_avoid.append(item)
                record("avoid", copy.deepcopy(old_entry.get("avoid") or []), cleaned_avoid)
                new_entry["avoid"] = cleaned_avoid
            elif clear_avoid:
                record("avoid", copy.deepcopy(old_entry.get("avoid") or []), [])
                new_entry["avoid"] = []
            if sources is not None:
                cleaned_sources = list(dict.fromkeys(sources))
                record("source_ids", list(old_entry.get("source_ids") or []), cleaned_sources)
                new_entry["source_ids"] = cleaned_sources

            final_tier = new_entry.get("tier")
            old_tier = old_entry.get("tier")
            old_exempt = old_entry.get("card_exempt") is True
            if card_exempt is True:
                if final_tier != "recognise":
                    raise ValueError("card_exempt is only allowed for recognise-tier terms")
                reason_text = card_exempt_reason if card_exempt_reason is not None else old_entry.get("card_exempt_reason")
                if not isinstance(reason_text, str) or not reason_text.strip():
                    raise ValueError("card_exempt requires a non-empty --card-exempt-reason")
                new_entry["card_exempt"] = True
                new_entry["card_exempt_reason"] = reason_text.strip()
                record("card_exempt", {"card_exempt": old_exempt, "card_exempt_reason": old_entry.get("card_exempt_reason")},
                       {"card_exempt": True, "card_exempt_reason": new_entry["card_exempt_reason"]})
            elif card_exempt is False:
                new_entry.pop("card_exempt", None)
                new_entry.pop("card_exempt_reason", None)
                record("card_exempt", {"card_exempt": old_exempt, "card_exempt_reason": old_entry.get("card_exempt_reason")},
                       {"card_exempt": False, "card_exempt_reason": None})
            elif card_exempt_reason is not None:
                if not old_exempt:
                    raise ValueError("--card-exempt-reason requires --card-exempt for a non-exempt term")
                if not isinstance(card_exempt_reason, str) or not card_exempt_reason.strip():
                    raise ValueError("--card-exempt-reason must be a non-empty string")
                new_entry["card_exempt"] = True
                new_entry["card_exempt_reason"] = card_exempt_reason.strip()
                record("card_exempt", {"card_exempt": old_exempt, "card_exempt_reason": old_entry.get("card_exempt_reason")},
                       {"card_exempt": True, "card_exempt_reason": new_entry["card_exempt_reason"]})
            if final_tier != "recognise":
                if new_entry.pop("card_exempt", None) is not None or new_entry.pop("card_exempt_reason", None) is not None:
                    record("card_exempt", {"card_exempt": old_exempt, "card_exempt_reason": old_entry.get("card_exempt_reason")},
                           {"card_exempt": False, "card_exempt_reason": None})

            if not changes:
                raise ValueError("glossary update did not change any term fields")

            cards_doc = copy.deepcopy(
                self._active_tx.get_cards()
                if self._active_tx is not None else self.cards
            )
            cards = cards_doc.setdefault("cards", [])
            cards_by_id = {
                card.get("id"): card for card in cards
                if isinstance(card, dict) and isinstance(card.get("id"), str) and card.get("id")
            }
            term_item_id = f"glossary:{subject_id}:{canonical_term(new_entry['term'])}"
            term_item = self._active_tx.get_content_item(term_item_id)
            old_card_id = old_entry.get("card_id") if isinstance(old_entry.get("card_id"), str) else None
            old_card = cards_by_id.get(old_card_id) if old_card_id else None
            new_card_id = old_card_id
            archived_card_ids: list[str] = []
            created_card_id: str | None = None
            linked_card_updated = False
            card_archived_reason = None

            def archive_linked_card(card: dict, card_reason: str) -> None:
                nonlocal archived_card_ids, new_card_id
                if is_archived_card(card):
                    return
                _mark_card_archived(
                    card, timestamp=timestamp_iso, reason=card_reason,
                    actor="glossary_update", replaced_by=[],
                )
                archived_card_ids.append(card["id"])
                item = self._active_tx.get_content_item(f"card:{card['id']}")
                if item is not None:
                    _mark_content_archived(
                        item, timestamp=timestamp_iso, reason=card_reason,
                        actor="glossary_update", replaced_by=[],
                    )
                    self._active_tx.save_content_item(item)
                _append_card_history(new_entry, {
                    "action": "terminology_card_archived",
                    "card_id": card["id"],
                    "reason": card_reason,
                    "at": timestamp_iso,
                    "trigger": "glossary_update",
                })
                new_card_id = None
                new_entry["card_id"] = None

            needs_terminology = (
                final_tier == "recognise" and new_entry.get("card_exempt") is not True
            )
            if needs_terminology:
                valid_existing = bool(
                    old_tier == "recognise"
                    and old_card is not None
                    and not is_archived_card(old_card)
                    and is_terminology_prefixed(old_card)
                    and card_metadata_matches(old_card, subject_id, old_entry)
                )
                if valid_existing:
                    # Ordinary definition/alias/source/tier update keeps the
                    # same stable card_id and review schedule; only text and
                    # provenance change in place.
                    _update_existing_card_text(old_card, new_entry, subject_id)
                    item = self._active_tx.get_content_item(f"card:{old_card['id']}")
                    if item is None:
                        status, audit_extras = _content_status_for_new_card(term_item)
                        item = _build_card_content_item(
                            old_card, term_item=term_item, event_id=event_id,
                            session_id=active["id"], status=status, timestamp=timestamp_iso,
                            audit_extras=audit_extras,
                        )
                        self._active_tx.save_content_item(item)
                    else:
                        _update_card_content_item(item, old_card, timestamp=timestamp_iso,
                                                  reason="glossary term updated")
                        self._active_tx.save_content_item(item)
                    linked_card_updated = True
                else:
                    # Tier changed from non-recognise (or old card was archived/
                    # wrong-prefix/missing): detach/archive old terminology card if
                    # needed, then create a replacement terminology card.
                    if old_card is not None and not is_archived_card(old_card):
                        if old_tier == "recognise" or is_terminology_card(old_card):
                            archive_linked_card(
                                old_card,
                                f"glossary term tier changed to {final_tier}",
                            )
                        else:
                            # Ordinary manual concept card stays intact; unlink it.
                            _append_card_history(new_entry, {
                                "action": "card_link_replaced",
                                "previous_card_id": old_card_id,
                                "reason": "recognise-tier term requires a generated terminology card",
                                "at": timestamp_iso,
                                "trigger": "glossary_update",
                            })
                            new_entry["card_id"] = None
                            new_card_id = None
                    status, audit_extras = _content_status_for_new_card(term_item)
                    generated = _build_generated_card(
                        subject_id, new_entry, target=introduced.get("subtopic") or effective_target,
                        timestamp=timestamp_iso, origin="glossary_update",
                    )
                    cards.append(generated)
                    cards_by_id[generated["id"]] = generated
                    new_entry["card_id"] = generated["id"]
                    new_card_id = generated["id"]
                    created_card_id = generated["id"]
                    new_item = _build_card_content_item(
                        generated, term_item=term_item, event_id=event_id,
                        session_id=active["id"], status=status, timestamp=timestamp_iso,
                        audit_extras=audit_extras,
                    )
                    self._active_tx.save_content_item(new_item)
                    _append_card_history(new_entry, {
                        "action": "terminology_card_created",
                        "card_id": generated["id"],
                        "previous_card_id": old_card_id,
                        "reason": "recognise-tier term requires a generated terminology card",
                        "at": timestamp_iso,
                        "trigger": "glossary_update",
                    })
                    linked_card_updated = True
            else:
                # Recognise -> non-recognise or explicit exemption/no card required.
                if old_card is not None and not is_archived_card(old_card):
                    if old_tier == "recognise" or is_terminology_card(old_card):
                        archive_linked_card(
                            old_card,
                            (
                                f"glossary term became exempt from terminology cards"
                                if final_tier == "recognise"
                                else f"glossary term tier changed from recognise to {final_tier}"
                            ),
                        )
                    elif old_tier == "recognise":
                        new_entry["card_id"] = None
                        new_card_id = None
                elif old_card_id:
                    new_entry["card_id"] = None
                    new_card_id = None
                    _append_card_history(new_entry, {
                        "action": "stale_card_link_cleared",
                        "previous_card_id": old_card_id,
                        "reason": (
                            "linked card was missing"
                            if old_card is None else "linked card was already archived"
                        ),
                        "at": timestamp_iso,
                        "trigger": "glossary_update",
                    })

            data["terms"][position] = new_entry
            self._validate_candidate(subject_id, data, cards_doc=cards_doc)
            pacing_meta = pacing_guard_action(
                self, active, "glossary_update", target=effective_target, term=new_entry["term"],
            )

            self._write_glossary(subject_id, data)
            self.cards = cards_doc
            if linked_card_updated or archived_card_ids or created_card_id or old_card is not None:
                self.save_cards()
            if term_item is not None:
                old_status = _review_downgrade_item(term_item, timestamp_iso, "glossary term updated")
                _copy_term_card_fields(term_item, new_entry)
                term_item["data"] = {
                    **dict(term_item.get("data") or {}),
                    "term": new_entry["term"],
                    "term_key": canonical_term(new_entry["term"]),
                    "introduced_in": new_entry.get("introduced_in"),
                }
                term_item["updated_at"] = timestamp_iso
                self._active_tx.save_content_item(term_item)
            else:
                old_status = None

            event_data = {
                "subject": subject_id,
                "term": new_entry["term"],
                "term_id": f"term:{subject_id.strip().casefold()}:{canonical_term(new_entry['term'])}",
                "target": effective_target,
                "glossary_content_id": term_item_id,
                "changes": changes,
                "changed_fields": sorted(changes.keys()),
                "card_id": new_entry.get("card_id"),
                "card_content_id": f"card:{new_entry['card_id']}" if new_entry.get("card_id") else None,
                "archived_card_ids": archived_card_ids,
                "created_card_id": created_card_id,
                "previous_card_id": old_card_id,
                "linked_card_updated": linked_card_updated,
                "term_status_before": old_status,
                "term_status_after": term_item.get("status") if term_item is not None else None,
                **({"card_exempt": True, "card_exempt_reason": new_entry.get("card_exempt_reason")}
                   if new_entry.get("card_exempt") is True else {}),
                **({"pacing": pacing_meta} if pacing_meta else {}),
            }
            self.log_activity(
                active, "glossary_update",
                f"Glossary term updated: {new_entry['term']}",
                [effective_target], event_data, timestamp=timestamp_iso, event_id=event_id,
            )
            self._mark_dirty("glossaries")
            self._mark_dirty("cards")
            result = copy.deepcopy(new_entry)
            result.update({
                "changed_fields": sorted(changes.keys()),
                "archived_card_ids": list(archived_card_ids),
                "created_card_id": created_card_id,
                "previous_card_id": old_card_id,
            })
            return result

        return self._mutate("glossary_update", operation, request_id=request_id)

    def glossary_archive(
        self,
        subject_id: str,
        term: str,
        reason: str,
        *,
        target: str | None = None,
        request_id: str | None = None,
        action_name: str = "archive",
    ) -> dict:
        def operation():
            self.require_glossary_subject(subject_id)
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError("glossary archive requires a non-empty --reason")
            data = copy.deepcopy(self._read_glossary(subject_id))
            position, original = self._find_glossary_entry(data, term)
            if is_archived_term(original):
                raise ValueError(f"glossary term {original.get('term')!r} is already archived")
            introduced = original.get("introduced_in") if isinstance(original.get("introduced_in"), dict) else {}
            used_in = [item for item in (original.get("used_in") or []) if isinstance(item, str)]
            effective_target = target or introduced.get("subtopic")
            if not isinstance(effective_target, str) or not effective_target.strip():
                raise ValueError("glossary term has no target subtopic for session validation")
            self.require_subject_target(subject_id, effective_target)
            if target is not None and effective_target not in used_in:
                raise ValueError(
                    f"target {effective_target!r} is not recorded in used_in for term {original['term']!r}"
                )
            active = self._require_glossary_mutation_session(effective_target)
            pacing_meta = pacing_guard_action(
                self, active, "glossary_archive", target=effective_target, term=original["term"],
            )
            timestamp_iso = iso(now_utc())
            event_id = uuid.uuid4().hex[:12]
            entry = copy.deepcopy(original)
            reason_text = reason.strip()
            entry["archived"] = True
            entry["archived_at"] = timestamp_iso
            entry["archived_reason"] = reason_text
            cards_doc = copy.deepcopy(
                self._active_tx.get_cards()
                if self._active_tx is not None else self.cards
            )
            cards = cards_doc.setdefault("cards", [])
            cards_by_id = {
                card.get("id"): card for card in cards
                if isinstance(card, dict) and isinstance(card.get("id"), str) and card.get("id")
            }
            old_card_id = entry.get("card_id")
            archived_card_ids: list[str] = []
            card = cards_by_id.get(old_card_id) if isinstance(old_card_id, str) else None
            if card is not None and not is_archived_card(card):
                if is_terminology_card(card) or old_tier_is_recognise(original):
                    _mark_card_archived(
                        card, timestamp=timestamp_iso, reason=reason_text,
                        actor="glossary_archive", replaced_by=[],
                    )
                    archived_card_ids.append(card["id"])
                    card_item = self._active_tx.get_content_item(f"card:{card['id']}")
                    if card_item is not None:
                        _mark_content_archived(
                            card_item, timestamp=timestamp_iso, reason=reason_text,
                            actor="glossary_archive", replaced_by=[],
                        )
                        self._active_tx.save_content_item(card_item)
                _append_card_history(entry, {
                    "action": "card_link_cleared_on_archive",
                    "previous_card_id": old_card_id,
                    "archived_card": old_card_id in archived_card_ids,
                    "reason": reason_text,
                    "at": timestamp_iso,
                    "trigger": "glossary_archive",
                })
                entry["card_id"] = None
            elif old_card_id:
                entry["card_id"] = None
            if old_card_id:
                entry.setdefault("card_history", [])

            data["terms"][position] = entry
            self._validate_candidate(subject_id, data, cards_doc=cards_doc)
            self._write_glossary(subject_id, data)
            self.cards = cards_doc
            if archived_card_ids:
                self.save_cards()
            term_item_id = f"glossary:{subject_id}:{canonical_term(entry['term'])}"
            term_item = self._active_tx.get_content_item(term_item_id)
            if term_item is not None:
                _mark_content_archived(
                    term_item, timestamp=timestamp_iso, reason=reason_text,
                    actor="glossary_archive",
                )
                _copy_term_card_fields(term_item, entry)
                term_item["updated_at"] = timestamp_iso
                self._active_tx.save_content_item(term_item)
            self.log_activity(
                active, "glossary_archive",
                f"Glossary term archived: {entry['term']}",
                [effective_target],
                {
                    "subject": subject_id,
                    "term": entry["term"],
                    "term_id": f"term:{subject_id.strip().casefold()}:{canonical_term(entry['term'])}",
                    "target": effective_target,
                    "glossary_content_id": term_item_id,
                    "reason": reason_text,
                    "archived_at": timestamp_iso,
                    "previous_card_id": old_card_id,
                    "archived_card_ids": archived_card_ids,
                    "card_id": entry.get("card_id"),
                    "action": action_name,
                    **({"pacing": pacing_meta} if pacing_meta else {}),
                },
                timestamp=timestamp_iso, event_id=event_id,
            )
            self._mark_dirty("glossaries")
            self._mark_dirty("cards")
            result = copy.deepcopy(entry)
            result["archived_card_ids"] = list(archived_card_ids)
            result["changes"] = {
                "archived": {"before": False, "after": True},
                "card_id": {"before": old_card_id, "after": entry.get("card_id")},
            }
            return result

        return self._mutate("glossary_archive", operation, request_id=request_id)

    def glossary_remove(self, subject_id: str, term: str, reason: str, *,
                        target: str | None = None, request_id: str | None = None) -> dict:
        return self.glossary_archive(
            subject_id, term, reason, target=target, request_id=request_id,
            action_name="remove",
        )

    def glossary_reconcile(self, *, reason: str = "glossary terminology reconciliation",
                           actor: str = "maintainer", trigger: str = "cli",
                           dry_run: bool = False,
                           request_id: str | None = None) -> dict:
        class _NoGlossaryChanges(Exception):
            def __init__(self, result: dict):
                super().__init__("no glossary changes")
                self.result = result

        if dry_run:
            report = reconcile_glossary_repository(
                self._glossary_repo(), actor=actor,
                reason=reason, trigger=trigger if trigger != "cli" else "dry_run",
                persist=False,
            )
            report["dry_run"] = True
            return report

        def operation():
            report = reconcile_glossary_repository(
                self._active_tx, actor=actor, reason=reason, trigger=trigger, persist=True,
            )
            if not report.get("applied"):
                raise _NoGlossaryChanges(report)
            scopes = report.get("changed_scopes") or {}
            if scopes.get("glossaries"):
                self._mark_dirty("glossaries")
            if scopes.get("cards") or scopes.get("content_items"):
                self._mark_dirty("cards")
            self._mark_dirty("activity")
            return report

        try:
            return self._mutate("glossary_reconcile", operation, request_id=request_id)
        except _NoGlossaryChanges as noop:
            noop.result["applied"] = False
            noop.result["persisted"] = False
            noop.result["dry_run"] = False
            self.last_commit = None
            return noop.result

    def glossary_use(self, subject_id: str, requested_terms: list[str], target: str,
                     request_id: str | None = None) -> list[dict]:
        def operation():
            self.require_subject_target(subject_id, target)
            active = self.current_session()
            if not active or active.get("status") != "active":
                raise ValueError("glossary use requires an active learn or revise session")
            if active.get("mode") not in {"learn", "revise"}:
                raise ValueError("glossary use requires a learn or revise session")
            if target not in active.get("targets", []):
                raise ValueError("glossary target is outside the active session scope")
            cleaned = []
            for raw in requested_terms or []:
                if not isinstance(raw, str) or not raw.strip():
                    raise ValueError("glossary term cannot be empty")
                cleaned.append(raw.strip())
            if not cleaned:
                raise ValueError("at least one glossary term is required")
            pacing_meta = pacing_guard_action(self, active, "glossary_use", target=target)

            data = self._read_glossary(subject_id)
            statuses = {
                item["content_id"]: item["status"]
                for item in self._active_tx.list_content_items(content_type="glossary_term")
            }
            by_term = {}
            for entry in data["terms"]:
                if isinstance(entry, dict) and isinstance(entry.get("term"), str):
                    if is_archived_term(entry):
                        continue
                    key = canonical_term(entry["term"])
                    if statuses.get(f"glossary:{subject_id}:{key}") == "approved":
                        by_term.setdefault(key, entry)
            matched = []
            missing = []
            seen = set()
            for raw in cleaned:
                canonical = canonical_term(raw)
                if canonical in seen:
                    continue
                seen.add(canonical)
                if canonical in by_term:
                    matched.append(by_term[canonical])
                else:
                    missing.append(raw)
            if missing:
                raise ValueError(f"unknown glossary term(s): {', '.join(missing)}")
            for entry in matched:
                used_in = entry.setdefault("used_in", [])
                if not isinstance(used_in, list):
                    raise ValueError(f"invalid used_in for term {entry.get('term')!r}")
                if target not in used_in:
                    used_in.append(target)
            self._validate_candidate(subject_id, data)
            self._write_glossary(subject_id, data)
            for entry in matched:
                content_id = f"glossary:{subject_id}:{canonical_term(entry['term'])}"
                item = self._active_tx.get_content_item(content_id)
                if item is not None:
                    item_data = item.get("data") or {}
                    item_data["used_in"] = list(entry.get("used_in") or [])
                    item["data"] = item_data
                    self._active_tx.save_content_item(item)

            displays = [entry["term"] for entry in matched]
            self.log_activity(
                active, "glossary_use",
                f"Glossary term(s) used: {', '.join(displays)}",
                [target], {
                    "subject": subject_id, "terms": displays, "target": target,
                    **({"pacing": pacing_meta} if pacing_meta else {}),
                },
            )
            return matched

        return self._mutate("glossary_use", operation, request_id=request_id)


def old_tier_is_recognise(entry: dict) -> bool:
    return isinstance(entry, dict) and entry.get("tier") == "recognise"
