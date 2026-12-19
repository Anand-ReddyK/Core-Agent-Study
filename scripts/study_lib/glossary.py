"""Per-subject glossary backend, validation, and mutations."""

from __future__ import annotations

from pathlib import Path
import uuid

from .common import iso, now_utc, parse_aware_time, parse_utc_timestamp
from .pacing import pacing_guard_action

GLOSSARY_TIERS = ("must-know", "recognise", "incidental")


def canonical_term(value: str) -> str:
    return value.strip().casefold()


def empty_glossary(subject_id: str) -> dict:
    return {"schema_version": 1, "subject": subject_id, "terms": []}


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

        card_id = entry.get("card_id")
        if card_id is not None:
            if not isinstance(card_id, str) or not card_id.strip():
                fail(f"{loc}: card_id must be a non-empty string or null")
            elif card_id not in card_ids:
                fail(f"{loc}: unknown card_id {card_id}")

    return errors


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

    def validate_glossaries(self) -> list[str]:
        subject_ids = self.subject_ids()
        subtopic_ids = set(self.index)
        subtopic_subjects = self.subtopic_subjects()
        sources = self.all_approved_source_ids() if hasattr(self, "all_approved_source_ids") else self.source_ids()
        cards = self.store.get_cards().get("cards", [])
        card_ids = {card.get("id") for card in cards if isinstance(card, dict)}
        errors: list[str] = []
        for subject_id in self.store.list_glossary_subjects():
            label = f"glossary/{subject_id}.json"
            data = self.store.get_glossary(subject_id)
            errors.extend(validate_glossary_document(
                data,
                label=label,
                expected_subject=subject_id,
                subject_ids=subject_ids,
                subtopic_ids=subtopic_ids,
                sources=sources,
                card_ids=card_ids,
                subtopic_subjects=subtopic_subjects,
            ))
        return errors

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

    def _validate_candidate(self, subject_id: str, data: dict) -> None:
        cards = (
            self._active_tx.get_cards().get("cards", [])
            if self._active_tx is not None
            else self.cards.get("cards", [])
        )
        errors = validate_glossary_document(
            data,
            label=f"glossary/{subject_id}.json",
            expected_subject=subject_id,
            subject_ids=self.subject_ids(),
            subtopic_ids=set(self.index),
            sources=self.all_approved_source_ids() if hasattr(self, "all_approved_source_ids") else self.source_ids(),
            card_ids={card.get("id") for card in cards if isinstance(card, dict)},
            subtopic_subjects=self.subtopic_subjects(),
        )
        if errors:
            raise ValueError("\n".join(errors))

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
                active = self.current_session()
                if not active or active.get("status") != "active":
                    raise ValueError("glossary additions require an active learn or revise session")
                if active.get("mode") not in {"learn", "revise"}:
                    raise ValueError("glossary additions require a learn or revise session")
                if target not in active.get("targets", []):
                    raise ValueError("glossary target is outside the active session scope")
                timestamp_iso = iso(now_utc())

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
            existing = self._read_glossary(subject_id)
            candidate = {
                "schema_version": 1,
                "subject": subject_id,
                "terms": [*existing.get("terms", []), entry],
            }
            self._validate_candidate(subject_id, candidate)
            pacing_meta = None
            if not backfill:
                pacing_meta = pacing_guard_action(
                    self, active, "glossary_add", target=target, term=entry["term"],
                )
            self._write_glossary(subject_id, candidate)

            event_id = uuid.uuid4().hex[:12]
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
                    "card_id": card_id,
                    "source_ids": source_list,
                    "used_in": list(entry.get("used_in") or [target]),
                    "introduced_in": entry.get("introduced_in"),
                    "event_id": event_id,
                    "session_id": active["id"] if not backfill else None,
                    **({"knowledge_pack": pack_binding} if pack_binding else {}),
                },
                "created_at": timestamp_iso,
                "updated_at": timestamp_iso,
            })
            self._mark_dirty("glossaries")
            return entry

        return self._mutate("glossary_add", operation, request_id=request_id)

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
