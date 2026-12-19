"""Structured mutation results, replay metadata, and commit postcondition checks.

Every mutating CLI command emits a consistent envelope (merged with the legacy
result fields for dictionary results) so agents can inspect the committed
transaction, event IDs, state version, replay status, and verified
postconditions instead of scraping free-form text.
"""

from __future__ import annotations

from pathlib import Path

MUTATION_RESULT_SCHEMA_VERSION = 1


def verify_commit_postconditions(study, commit: dict) -> dict:
    """Prove the committed transaction and every recorded event are present.

    Raises ``ValueError`` when a postcondition fails so the CLI exits nonzero
    and never reports success for an unverifiable commit.
    """

    transaction_id = commit.get("transaction_id")
    if not isinstance(transaction_id, str) or not transaction_id:
        raise ValueError("committed result is missing a transaction_id")
    stored = study.store.get_transaction(transaction_id)
    if stored is None:
        raise ValueError(f"postcondition failed: transaction {transaction_id} was not recorded")
    if stored.get("kind") != commit.get("kind"):
        raise ValueError(
            f"postcondition failed: transaction {transaction_id} kind is "
            f"{stored.get('kind')!r}, expected {commit.get('kind')!r}"
        )
    if stored.get("state_version") != commit.get("state_version"):
        raise ValueError(
            f"postcondition failed: transaction {transaction_id} state version is "
            f"{stored.get('state_version')!r}, expected {commit.get('state_version')!r}"
        )
    if stored.get("idempotency_key") != commit.get("idempotency_key"):
        raise ValueError(
            f"postcondition failed: transaction {transaction_id} idempotency key mismatch"
        )
    expected_events = list(commit.get("event_ids") or [])
    stored_events = list(stored.get("event_ids") or [])
    if sorted(expected_events) != sorted(stored_events):
        raise ValueError(
            f"postcondition failed: transaction {transaction_id} event IDs do not match "
            "the committed result"
        )
    missing = [event_id for event_id in expected_events if study.store.get_event(event_id) is None]
    if missing:
        raise ValueError(
            f"postcondition failed: event(s) {', '.join(missing)} missing after commit"
        )
    return {
        "transaction_recorded": True,
        "events_present": True,
        "event_count": len(expected_events),
        "state_version": commit.get("state_version"),
    }


def _require(condition, message: str) -> None:
    if not condition:
        raise ValueError(f"postcondition failed: {message}")


def _commit_event_types(study) -> list[str]:
    commit = study.last_commit
    if not commit:
        return []
    types = []
    for event_id in commit.get("event_ids") or []:
        event = study.store.get_event(event_id)
        if event is not None:
            types.append(event.get("type"))
    return types


def _file_postcondition(path: Path, label: str) -> None:
    _require(path.is_file() and path.stat().st_size > 0, f"{label} {path} is missing or empty")


def build_command_postconditions(study, command: str, args, result) -> dict:
    """Check command-specific postconditions and return a structured summary.

    Raises ``ValueError`` when a postcondition is violated. Generic transaction
    and event checks are performed by :func:`mutation_envelope`.
    """

    post: dict = {}

    if command in {"glossary render", "source render", "research render", "health render", "dashboard"}:
        paths = result.get("written") if isinstance(result, dict) else None
        if command == "dashboard" and isinstance(result, dict):
            paths = [result.get("path")]
        for relative in paths or []:
            _file_postcondition(study.root / relative, "rendered file")
        post["files_exist"] = True
        post["file_count"] = len(paths or [])
        return post

    if command == "start":
        if isinstance(result, dict) and result.get("reused"):
            session_id = result.get("id")
            pointer = study.store.get_current_session_pointer().get("active") or {}
            _require(pointer.get("id") == session_id, "reused session is not the current session")
            post["active_session_reused"] = True
            post["session_id"] = session_id
        else:
            session_id = result.get("id") if isinstance(result, dict) else None
            session = study.store.get_session(session_id) if session_id else None
            _require(session is not None, f"session {session_id!r} was not recorded")
            post["session_recorded"] = True
            post["session_status"] = session.get("status")
        return post

    if command in {"note", "artifact", "flashcard", "event", "health record"}:
        event_id = result.get("event_id") if isinstance(result, dict) else None
        if command == "flashcard" and isinstance(result, dict):
            card_id = result.get("id")
            card_item = study.store.get_content_item(f"card:{card_id}")
            _require(card_item is not None, f"flashcard content item for {card_id!r} missing")
            cards = study.store.get_cards().get("cards", [])
            _require(any(card.get("id") == card_id for card in cards), "flashcard missing")
            post.update({"card_exists": True, "content_item_exists": True})
            commit = study.last_commit or {}
            events = [
                study.store.get_event(item) for item in (commit.get("event_ids") or [])
            ]
            event_id = next(
                (item.get("event_id") for item in events if item and item.get("type") == "flashcard"),
                None,
            )
        if event_id:
            _require(study.store.get_event(event_id) is not None, "event missing")
            post["event_recorded"] = True
        if command == "note":
            content_id = result.get("content_id")
            item = study.store.get_content_item(content_id)
            _require(item is not None, f"content item {content_id!r} missing")
            _file_postcondition(study.root / result["note_path"], "note file")
            post.update({
                "content_item_exists": True,
                "content_status": item.get("status"),
                "note_file_exists": True,
            })
        elif command == "artifact":
            content_id = result.get("content_id")
            item = study.store.get_content_item(content_id)
            _require(item is not None, f"content item {content_id!r} missing")
            _file_postcondition(study.root / result["path"], "artifact file")
            post.update({
                "content_item_exists": True,
                "content_status": item.get("status"),
                "artifact_file_exists": True,
            })
        return post

    if command in {"pause", "resume", "finish", "external"}:
        session_id = result.get("id") if isinstance(result, dict) else None
        session = study.store.get_session(session_id) if session_id else None
        _require(session is not None, f"session {session_id!r} missing after commit")
        if command == "finish":
            _require(
                session.get("status") == result.get("status"),
                "finished session status does not match result",
            )
            pointer = study.store.get_current_session_pointer()
            _require(pointer.get("active") is None, "finished session still active")
            post["current_session_cleared"] = True
        else:
            _require(
                session.get("status") == result.get("status"),
                "session status does not match result",
            )
        post["session_recorded"] = True
        post["session_status"] = session.get("status")
        return post

    if command == "sync":
        progress = study.store.get_progress()
        missing = [node for node in study.index if node not in progress.get("subtopics", {})]
        _require(not missing, f"{len(missing)} curriculum node(s) missing from progress")
        post["curriculum_nodes_synced"] = len(study.index)
        post["added"] = result.get("added") if isinstance(result, dict) else None
        post["archived"] = result.get("archived") if isinstance(result, dict) else None
        return post

    if command == "assess":
        _require("assessment" in _commit_event_types(study), "assessment event missing")
        post["assessment_event_recorded"] = True
        if isinstance(result, dict) and result.get("history"):
            post["evidence_id"] = result["history"][-1].get("evidence_id")
        return post

    if command == "gate":
        _require("gate" in _commit_event_types(study), "gate event missing")
        post["gate_event_recorded"] = True
        post["milestone_passed"] = bool(result.get("milestone_passed")) if isinstance(result, dict) else None
        return post

    if command == "preflight":
        preflight_id = result.get("preflight_id") if isinstance(result, dict) else None
        stored = study.store.get_preflight(preflight_id) if preflight_id else None
        _require(stored is not None, f"preflight {preflight_id!r} missing")
        current = study.store.get_current_preflight(result.get("target"))
        _require(
            current is not None and current.get("preflight_id") == preflight_id,
            "preflight is not current",
        )
        post["preflight_recorded"] = True
        post["preflight_current"] = True
        post["version"] = result.get("version")
        return post

    if command == "retime":
        changed = [item for item in (result or []) if item.get("changed")]
        for item in changed:
            session = study.store.get_session(item["session_id"])
            _require(session is not None, f"session {item['session_id']} missing")
            _require(
                int(session.get("active_seconds") or 0) == int(item["new_seconds"]),
                f"session {item['session_id']} active seconds did not update",
            )
        post["changed_sessions"] = len(changed)
        post["unchanged_sessions"] = len(result or []) - len(changed)
        return post

    if command == "glossary add":
        subject = getattr(args, "subject", None)
        term = result.get("term") if isinstance(result, dict) else getattr(args, "term", None)
        _require(subject and term, "glossary subject/term missing")
        key = term.strip().casefold()
        content_id = f"glossary:{subject}:{key}"
        item = study.store.get_content_item(content_id)
        _require(item is not None, f"content item {content_id!r} missing")
        data = study.store.get_glossary(subject) or {}
        entry = next((
            entry for entry in data.get("terms") or []
            if isinstance(entry, dict) and entry.get("term") == term
        ), None)
        _require(entry is not None, f"glossary term {term!r} missing")
        _require("glossary_add" in _commit_event_types(study), "glossary_add event missing")
        post.update({
            "content_item_exists": True,
            "content_status": item.get("status"),
            "glossary_term_recorded": True,
        })
        card_id = entry.get("card_id")
        post["card_id"] = card_id
        post["terminology_card_exempt"] = entry.get("card_exempt") is True
        if entry.get("tier") == "recognise" and entry.get("card_exempt") is not True:
            _require(card_id, "recognise-tier glossary term is missing its generated terminology card")
            card = next((
                card for card in study.store.get_cards().get("cards", [])
                if isinstance(card, dict) and card.get("id") == card_id
            ), None)
            _require(card is not None, f"terminology card {card_id!r} missing")
            from .glossary import TERMINOLOGY_PREFIX, is_terminology_card
            _require(
                str(card.get("front") or "").startswith(TERMINOLOGY_PREFIX),
                "terminology card is missing the required prefix",
            )
            _require(is_terminology_card(card), "linked card is not a terminology card")
            card_item = study.store.get_content_item(f"card:{card_id}")
            _require(card_item is not None, f"card content item card:{card_id} missing")
            post["terminology_card_generated"] = True
            post["terminology_card_prefix"] = TERMINOLOGY_PREFIX
            post["card_content_item_exists"] = True
            post["card_content_status"] = card_item.get("status")
        return post

    if command == "glossary update":
        subject = getattr(args, "subject", None)
        term = result.get("term") if isinstance(result, dict) else getattr(args, "term", None)
        _require(subject and term, "glossary subject/term missing")
        key = term.strip().casefold()
        content_id = f"glossary:{subject}:{key}"
        item = study.store.get_content_item(content_id)
        _require(item is not None, f"content item {content_id!r} missing")
        data = study.store.get_glossary(subject) or {}
        entry = next((
            entry for entry in data.get("terms") or []
            if isinstance(entry, dict)
            and str(entry.get("term", "")).strip().casefold() == key
        ), None)
        _require(entry is not None, f"glossary term {term!r} missing")
        _require("glossary_update" in _commit_event_types(study), "glossary_update event missing")
        post.update({
            "content_item_exists": True,
            "content_status": item.get("status"),
            "glossary_term_updated": True,
            "card_id": entry.get("card_id"),
        })
        card_id = entry.get("card_id")
        if card_id:
            cards = study.store.get_cards().get("cards", [])
            card = next((c for c in cards if isinstance(c, dict) and c.get("id") == card_id), None)
            _require(card is not None, f"linked card {card_id!r} missing after update")
            card_item = study.store.get_content_item(f"card:{card_id}")
            _require(card_item is not None, f"card content item card:{card_id} missing")
            post["linked_card_exists"] = True
            post["linked_card_status"] = card_item.get("status")
        for archived in (result or {}).get("archived_card_ids") or []:
            card = next((c for c in study.store.get_cards().get("cards", [])
                         if isinstance(c, dict) and c.get("id") == archived), None)
            _require(card is not None and card.get("archived") is True,
                     f"archived card {archived!r} is not marked archived")
        return post

    if command in {"glossary archive", "glossary remove"}:
        subject = getattr(args, "subject", None)
        term = result.get("term") if isinstance(result, dict) else getattr(args, "term", None)
        _require(subject and term, "glossary subject/term missing")
        key = term.strip().casefold()
        content_id = f"glossary:{subject}:{key}"
        data = study.store.get_glossary(subject) or {}
        entry = next((
            entry for entry in data.get("terms") or []
            if isinstance(entry, dict)
            and str(entry.get("term", "")).strip().casefold() == key
        ), None)
        _require(entry is not None, f"glossary term {term!r} missing")
        _require(entry.get("archived") is True, "glossary term was not archived")
        item = study.store.get_content_item(content_id)
        _require(item is not None, f"content item {content_id!r} missing")
        _require((item.get("data") or {}).get("archived") is True,
                 "glossary term content item is not marked archived")
        event_types = _commit_event_types(study)
        _require("glossary_archive" in event_types, "glossary_archive event missing")
        for archived in (result or {}).get("archived_card_ids") or []:
            card = next((c for c in study.store.get_cards().get("cards", [])
                         if isinstance(c, dict) and c.get("id") == archived), None)
            _require(card is not None and card.get("archived") is True,
                     f"archived card {archived!r} is not marked archived")
            card_item = study.store.get_content_item(f"card:{archived}")
            if card_item is not None:
                _require((card_item.get("data") or {}).get("archived") is True,
                         f"archived card content item card:{archived} is not marked archived")
        post.update({
            "glossary_term_archived": True,
            "archived_card_ids": list((result or {}).get("archived_card_ids") or []),
            "content_item_exists": True,
            "content_status": item.get("status"),
        })
        return post

    if command == "glossary reconcile":
        _require(isinstance(result, dict), "glossary reconcile result missing")
        audit_id = result.get("reconciliation_id")
        _require(bool(audit_id), "glossary reconciliation id missing")
        if result.get("applied"):
            stored = study.store.get_glossary_reconciliation(audit_id)
            _require(stored is not None, f"glossary reconciliation {audit_id!r} missing")
            _require("glossary_reconcile" in _commit_event_types(study),
                     "glossary_reconcile event missing")
            post.update({
                "reconciliation_recorded": True,
                "reconciliation_id": audit_id,
                "archived_cards": int(result.get("archived_cards", 0)),
                "created_cards": int(result.get("created_cards", 0)),
                "updated_terms": int(result.get("updated_terms", 0)),
            })
        else:
            _require(
                "glossary_reconcile" not in _commit_event_types(study),
                "no-change reconciliation must not record an event",
            )
            post["reconciliation_recorded"] = False
            post["no_changes"] = True
        return post

    if command == "glossary use":
        subject = getattr(args, "subject", None)
        target = getattr(args, "target", None)
        data = study.store.get_glossary(subject) or {}
        terms_by_key = {
            entry.get("term", "").strip().casefold(): entry
            for entry in data.get("terms") or []
            if isinstance(entry, dict)
        }
        used = []
        for entry in result or []:
            term = entry.get("term") if isinstance(entry, dict) else str(entry)
            used.append(term)
            stored = terms_by_key.get(term.strip().casefold())
            _require(stored is not None, f"glossary term {term!r} missing")
            _require(target in (stored.get("used_in") or []), f"target {target!r} not recorded for {term!r}")
        _require("glossary_use" in _commit_event_types(study), "glossary_use event missing")
        post["terms_used"] = used
        post["target_recorded"] = True
        return post

    if command in {"source add", "source update", "source set-status"}:
        source_id = result.get("id") if isinstance(result, dict) else getattr(args, "id", None)
        stored = study.store.get_source(source_id) if source_id else None
        _require(stored is not None, f"source {source_id!r} missing")
        post["source_recorded"] = True
        post["source_status"] = stored.get("status")
        return post

    if command == "source import":
        stored = study.store.list_sources()
        expected_ids = {
            item.get("id") for item in (result or {}).get("sources", []) if isinstance(item, dict)
        }
        actual_ids = {item.get("id") for item in stored}
        _require(actual_ids == expected_ids, "imported source registry does not match result")
        post["source_count"] = len(stored)
        return post

    if command in {"research import", "research review", "research publish", "research quarantine"}:
        record = result.get("revision_record") if isinstance(result, dict) else None
        _require(isinstance(record, dict), "revision result missing")
        stored_revision = study.store.get_knowledge_pack_revision(record["pack_id"], int(record["revision"]))
        _require(stored_revision is not None, "knowledge pack revision missing")
        _require(stored_revision.get("status") == record.get("status"), "revision status mismatch")
        post["revision_recorded"] = True
        post["revision_status"] = stored_revision.get("status")
        return post

    if command == "research restore":
        packs = (result or {}).get("document", {}).get("packs", [])
        actual = {item["pack_id"] for item in study.store.list_knowledge_packs()}
        expected = {item.get("pack_id") for item in packs}
        _require(actual == expected, "restored knowledge packs do not match result")
        post["pack_count"] = len(actual)
        return post

    if command == "content set-status":
        content_id = result.get("content_id") if isinstance(result, dict) else getattr(args, "id", None)
        stored = study.store.get_content_item(content_id) if content_id else None
        _require(stored is not None, f"content item {content_id!r} missing")
        _require(stored.get("status") == result.get("status"), "content status mismatch")
        post["content_recorded"] = True
        post["content_status"] = stored.get("status")
        return post

    if command == "content migrate-legacy":
        post["migrated"] = (result or {}).get("migrated")
        post["status"] = (result or {}).get("status")
        if study.last_commit:
            post["content_items"] = len(study.store.list_content_items())
        return post

    if command == "misconception":
        misconception_id = result.get("misconception_id") if isinstance(result, dict) else None
        stored = study.store.get_misconception(misconception_id) if misconception_id else None
        _require(stored is not None, f"misconception {misconception_id!r} missing")
        _require(stored.get("status") == result.get("status"), "misconception status mismatch")
        post["misconception_recorded"] = True
        post["misconception_status"] = stored.get("status")
        return post

    if command == "correction":
        correction_id = result.get("correction_id") if isinstance(result, dict) else None
        stored = study.store.get_correction(correction_id) if correction_id else None
        _require(stored is not None, f"correction {correction_id!r} missing")
        post["correction_recorded"] = True
        post["affected_content"] = len(result.get("affected_content") or [])
        post["affected_assessments"] = len(result.get("affected_assessments") or [])
        return post

    if command in {"pace phase", "pace extend", "pace overload", "pace repair"}:
        session_id = result.get("session_id") if isinstance(result, dict) else None
        session = study.store.get_session(session_id) if session_id else None
        _require(session is not None, f"session {session_id!r} missing after pacing commit")
        pacing = session.get("pacing") or {}
        event_types = _commit_event_types(study)
        if command == "pace phase":
            _require(pacing.get("phase") == result.get("phase"), "session phase does not match result")
            _require("phase_transition" in event_types, "phase_transition event missing")
            post["phase_transition_recorded"] = True
            post["phase"] = pacing.get("phase")
            post["phase_history_length"] = len(pacing.get("phase_history") or [])
            post["event_recorded"] = True
        elif command == "pace extend":
            _require("pacing_extension" in event_types, "pacing_extension event missing")
            _require(
                int((pacing.get("budget") or {}).get("extensions_count", 0)) == int(result.get("extensions_count", -1)),
                "extension count does not match result",
            )
            post["pacing_extension_recorded"] = True
            post["extensions_count"] = result.get("extensions_count")
            post["event_recorded"] = True
        elif command == "pace overload":
            _require("learner_overload" in event_types, "learner_overload event missing")
            _require(bool((pacing.get("overload") or {}).get("active")), "overload is not active")
            _require(pacing.get("phase") == "consolidation", "overload did not move phase to consolidation")
            post["learner_overload_recorded"] = True
            post["overload_phase"] = pacing.get("phase")
            post["event_recorded"] = True
        elif command == "pace repair":
            _require("prerequisite_repair" in event_types, "prerequisite_repair event missing")
            if result.get("repair_type") == "overload":
                overload = pacing.get("overload") or {}
                _require(
                    int(overload.get("repair_cycles_used", 0)) == int(result.get("repair_cycles_used", -1)),
                    "overload repair cycles do not match result",
                )
                post["overload_repair_recorded"] = True
            else:
                repair = pacing.get("prerequisite_repair") or {}
                _require(
                    int(repair.get("cycles", 0)) == int(result.get("cycles", -1)),
                    "prerequisite repair cycles do not match result",
                )
                _require(
                    float(repair.get("used_seconds", 0) or 0) >= float(result.get("used_seconds", 0) or 0) - 1e-6,
                    "prerequisite repair used seconds do not match result",
                )
                post["prerequisite_repair_recorded"] = True
            post["event_recorded"] = True
        return post

    if command in {"verify-session", "verify_session"}:
        verification_id = result.get("verification_id") if isinstance(result, dict) else None
        stored = study.store.get_verification_run(verification_id) if verification_id else None
        _require(stored is not None, f"verification run {verification_id!r} missing")
        _require(stored.get("status") == result.get("status"), "verification status mismatch")
        post["verification_recorded"] = True
        post["verification_status"] = stored.get("status")
        return post

    if command == "recompute-evidence":
        if isinstance(result, dict) and result.get("applied") and result.get("run_id"):
            _require(
                study.store.get_assessment_recomputation(result["run_id"]) is not None,
                "recomputation audit row missing",
            )
            post["recomputation_recorded"] = True
            post["run_id"] = result["run_id"]
        else:
            post["applied"] = False
        return post

    if command == "health backfill":
        if isinstance(result, dict) and result.get("run_id"):
            _require(
                study.store.get_health_backfill(result["run_id"]) is not None,
                "health backfill audit row missing",
            )
            post["health_backfill_audit_recorded"] = True
            post["run_id"] = result["run_id"]
            post["events_created"] = result.get("events_created", 0)
        else:
            post["applied"] = False
        return post

    return post


def mutation_envelope(study, result, *, command: str, postconditions: dict | None = None,
                      outcome: str | None = None, verify: bool = True) -> dict:
    """Build the standard structured result for a mutation command."""

    commit = study.last_commit
    extra = dict(postconditions or {})
    if commit is not None:
        generic = verify_commit_postconditions(study, commit) if verify else {}
        replayed = bool(commit.get("replayed"))
        return {
            "schema_version": MUTATION_RESULT_SCHEMA_VERSION,
            "ok": True,
            "outcome": "replayed" if replayed else "committed",
            "command": command,
            "kind": commit.get("kind"),
            "transaction_id": commit.get("transaction_id"),
            "idempotency_key": commit.get("idempotency_key"),
            "replayed": replayed,
            "committed": not replayed,
            "event_ids": list(commit.get("event_ids") or []),
            "state_version": commit.get("state_version"),
            "committed_at": commit.get("committed_at"),
            "result": result,
            "postconditions": {**generic, **extra},
        }
    return {
        "schema_version": MUTATION_RESULT_SCHEMA_VERSION,
        "ok": True,
        "outcome": outcome or "no_change",
        "command": command,
        "kind": None,
        "transaction_id": None,
        "idempotency_key": None,
        "replayed": False,
        "committed": False,
        "event_ids": [],
        "state_version": study.store.state_version(),
        "committed_at": None,
        "result": result,
        "postconditions": extra,
    }


def cli_payload(result, envelope: dict) -> dict:
    """Keep legacy dictionary result fields at the top level alongside the envelope."""

    if isinstance(result, dict):
        return {**result, **envelope}
    return envelope


def failure_payload(error: Exception, *, command: str | None = None) -> dict:
    return {
        "schema_version": MUTATION_RESULT_SCHEMA_VERSION,
        "ok": False,
        "outcome": "error",
        "command": command,
        "kind": None,
        "transaction_id": None,
        "idempotency_key": None,
        "replayed": False,
        "committed": False,
        "event_ids": [],
        "state_version": None,
        "committed_at": None,
        "result": None,
        "postconditions": {},
        "error": str(error),
        "error_type": type(error).__name__,
    }
