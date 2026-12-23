"""Pre-finish verification, independent review findings, quarantine, and corrections."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections import Counter
from datetime import timedelta
from pathlib import Path

from .common import atomic_text, iso, load_json, now_utc, parse_aware_time, parse_time
from .evidence import (
    EVIDENCE_CONTEXTS,
    FOLLOW_UP_STATES,
    INDEPENDENCE_LEVELS,
    KINDS,
    SCENARIO_STATUSES,
    build_evidence_records,
    default_concept,
    evaluate_record_for_assess,
    evidence_policy,
    recompute_entry_metrics,
    validate_evidence_state,
    validate_record_fields,
)
from .health import HEALTH_EVENT_TYPES, health_data
from .pacing import evaluate_pacing_violations
from .store import StoreError, canonical_json, data_checksum

VERIFICATION_SCHEMA_VERSION = 1
REVIEW_RESULT_SCHEMA_VERSION = 1
ARTIFACT_EVIDENCE_SCHEMA_VERSION = 1
CONTENT_STATUSES = ("draft", "approved", "quarantined", "stale")
CONTENT_TYPES = ("note", "flashcard", "glossary_term", "artifact")
FINDING_SEVERITIES = ("high", "medium", "low", "info")
FINDING_STATUSES = ("open", "resolved")
REVIEW_DECISIONS = ("approve", "reject", "changes_requested")
CONTENT_ITEM_TYPES = CONTENT_TYPES

DEFAULT_VERIFICATION_POLICY = {
    "schema_version": 1,
    "require_independent_review": True,
    "blocking_severities": ["high"],
    "review_result_schema_version": REVIEW_RESULT_SCHEMA_VERSION,
    "artifact_evidence_schema_version": ARTIFACT_EVIDENCE_SCHEMA_VERSION,
    "legacy_content_default_status": "quarantined",
    "misconception_review_days": 14,
    "review_packet_schema_version": 1,
}

AUDIT_EVENT_TYPES = {"session_verification", "verification_override"} | set(HEALTH_EVENT_TYPES)


class _NoChange(Exception):
    def __init__(self, result: dict):
        super().__init__("no change")
        self.result = result


def verification_policy(policy: dict | None) -> dict:
    result = dict(DEFAULT_VERIFICATION_POLICY)
    overrides = (policy or {}).get("verification")
    if isinstance(overrides, dict):
        result.update(overrides)
    return result


def _clean_text(value, field: str, *, required: bool = True) -> str | None:
    if value is None:
        if required:
            raise ValueError(f"{field} is required")
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    cleaned = value.strip()
    if required and not cleaned:
        raise ValueError(f"{field} must be a non-empty string")
    return cleaned or None


def _parse_timestamp(value, field: str, *, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise ValueError(f"{field} is required")
        return None
    parsed = parse_aware_time(value)
    if parsed is None:
        raise ValueError(f"{field} must be an ISO-8601 timestamp with timezone")
    return iso(parsed)


def normalize_test_evidence(evidence, *, policy: dict | None = None) -> list[str]:
    """Return validation errors for an artifact test-evidence object."""
    errors: list[str] = []
    if evidence is None:
        return ["artifact test evidence is missing"]
    if not isinstance(evidence, dict):
        return ["artifact test evidence must be an object"]
    if evidence.get("schema_version") not in (None, ARTIFACT_EVIDENCE_SCHEMA_VERSION):
        errors.append(
            f"artifact test evidence schema_version must be {ARTIFACT_EVIDENCE_SCHEMA_VERSION}"
        )
    if evidence.get("status") != "passed":
        errors.append(
            f"artifact test evidence status is {evidence.get('status')!r}, not 'passed'"
        )
    command = evidence.get("command")
    if not isinstance(command, str) or not command.strip():
        errors.append("artifact test evidence requires a non-empty command")
    exit_code = evidence.get("exit_code")
    if not isinstance(exit_code, int) or isinstance(exit_code, bool):
        errors.append("artifact test evidence requires an integer exit_code")
    elif exit_code != 0:
        errors.append(f"artifact test evidence exit_code is {exit_code}, not 0")
    tester = evidence.get("tester")
    if not isinstance(tester, str) or not tester.strip():
        errors.append("artifact test evidence requires a non-empty tester identity")
    tested_at = evidence.get("tested_at")
    if parse_aware_time(tested_at) is None:
        errors.append("artifact test evidence tested_at must be an ISO-8601 timestamp with timezone")
    summary = evidence.get("summary")
    if summary is not None and not isinstance(summary, str):
        errors.append("artifact test evidence summary must be a string when provided")
    evidence_path = evidence.get("evidence_path")
    if evidence_path is not None and (
        not isinstance(evidence_path, str) or not evidence_path.strip()
    ):
        errors.append("artifact test evidence evidence_path must be a non-empty string when provided")
    return errors


def validate_review_result(result, session_id: str, policy: dict | None = None) -> dict:
    """Validate and normalize an independent reviewer result object."""

    cfg = verification_policy(policy)
    if not isinstance(result, dict):
        raise ValueError("reviewer result must be a JSON object")
    if result.get("schema_version") != cfg.get("review_result_schema_version", REVIEW_RESULT_SCHEMA_VERSION):
        raise ValueError(
            f"reviewer result schema_version must be {cfg.get('review_result_schema_version', REVIEW_RESULT_SCHEMA_VERSION)}"
        )
    if result.get("session_id") != session_id:
        raise ValueError(
            f"reviewer result session_id {result.get('session_id')!r} does not match session {session_id!r}"
        )
    reviewer = result.get("reviewer")
    if isinstance(reviewer, str):
        identity = reviewer.strip()
        if not identity:
            raise ValueError("reviewer identity must be non-empty")
        reviewer_meta = {
            "identity": identity,
            "kind": "fresh_read_only_agent",
            "fresh_context": True,
        }
    elif isinstance(reviewer, dict):
        identity = reviewer.get("identity")
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError("reviewer.identity must be a non-empty string")
        identity = identity.strip()
        fresh = reviewer.get("fresh_context", True)
        if fresh is not True:
            raise ValueError("independent reviewer must declare fresh_context: true")
        kind = reviewer.get("kind") or "fresh_read_only_agent"
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError("reviewer.kind must be a non-empty string when provided")
        reviewer_meta = dict(reviewer)
        reviewer_meta["identity"] = identity
        reviewer_meta["kind"] = kind.strip()
        reviewer_meta["fresh_context"] = True
    else:
        raise ValueError("reviewer identity is required (string or object with identity)")
    decision = result.get("decision")
    if decision not in REVIEW_DECISIONS:
        raise ValueError(f"reviewer decision must be one of {list(REVIEW_DECISIONS)}")
    started_at = _parse_timestamp(result.get("started_at"), "started_at", required=False)
    completed_at = _parse_timestamp(result.get("completed_at"), "completed_at", required=False)
    if started_at and completed_at and parse_time(completed_at) < parse_time(started_at):
        raise ValueError("completed_at cannot be before started_at")
    raw_findings = result.get("findings", [])
    if not isinstance(raw_findings, list):
        raise ValueError("findings must be a list")
    findings = []
    seen_finding_ids: set[str] = set()
    for index, raw in enumerate(raw_findings):
        label = f"findings[{index}]"
        if not isinstance(raw, dict):
            raise ValueError(f"{label} must be an object")
        finding_id = raw.get("finding_id")
        if finding_id is not None:
            if not isinstance(finding_id, str) or not finding_id.strip():
                raise ValueError(f"{label}.finding_id must be a non-empty string")
            finding_id = finding_id.strip()
            if finding_id in seen_finding_ids:
                raise ValueError(f"{label}.finding_id {finding_id!r} is duplicated in this result")
            seen_finding_ids.add(finding_id)
        severity = raw.get("severity")
        if severity not in FINDING_SEVERITIES:
            raise ValueError(f"{label}.severity must be one of {list(FINDING_SEVERITIES)}")
        summary = _clean_text(raw.get("summary"), f"{label}.summary")
        detail = raw.get("detail")
        if detail is not None and not isinstance(detail, str):
            raise ValueError(f"{label}.detail must be a string")
        affected = raw.get("affected_artifacts", [])
        if not isinstance(affected, list):
            raise ValueError(f"{label}.affected_artifacts must be a list")
        clean_affected = []
        for item in affected:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"{label}.affected_artifacts entries must be non-empty strings")
            clean_affected.append(item.strip())
        status = raw.get("status")
        if status not in FINDING_STATUSES:
            raise ValueError(f"{label}.status must be one of {list(FINDING_STATUSES)}")
        resolution = raw.get("resolution")
        if status == "resolved":
            resolution = _clean_text(resolution, f"{label}.resolution")
        else:
            resolution = None
        created_at = _parse_timestamp(raw.get("created_at"), f"{label}.created_at", required=False)
        resolved_at = _parse_timestamp(raw.get("resolved_at"), f"{label}.resolved_at", required=False)
        if status == "open" and resolved_at is not None:
            raise ValueError(f"{label}.resolved_at must be null for an open finding")
        finding_reviewer = raw.get("reviewer")
        if finding_reviewer is not None:
            finding_reviewer = _clean_text(finding_reviewer, f"{label}.reviewer")
        findings.append({
            "finding_id": finding_id,
            "severity": severity,
            "summary": summary,
            "detail": detail or "",
            "affected_artifacts": clean_affected,
            "status": status,
            "resolution": resolution,
            "created_at": created_at,
            "resolved_at": resolved_at,
            "reviewer": finding_reviewer or identity,
        })
    return {
        "schema_version": REVIEW_RESULT_SCHEMA_VERSION,
        "session_id": session_id,
        "reviewer_identity": identity,
        "reviewer_kind": reviewer_meta.get("kind"),
        "reviewer_meta": reviewer_meta,
        "decision": decision,
        "started_at": started_at,
        "completed_at": completed_at,
        "findings": findings,
    }


def _normalize_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    raise ValueError("expected a string or list of strings")


class VerificationMixin:
    # -- content registry and trusted views -----------------------------
    def _repo(self):
        return self._active_tx if self._active_tx is not None else self.store

    def content_list(self, *, content_type: str | None = None, status: str | None = None,
                     session_id: str | None = None, target: str | None = None,
                     trusted_only: bool = False, include_legacy: bool = True) -> list[dict]:
        if content_type is not None and content_type not in CONTENT_TYPES:
            raise ValueError(f"content type must be one of {list(CONTENT_TYPES)}")
        if status is not None and status not in CONTENT_STATUSES:
            raise ValueError(f"content status must be one of {list(CONTENT_STATUSES)}")
        if trusted_only and status is not None and status != "approved":
            return []
        items = self._repo().list_content_items(
            content_type=content_type, status="approved" if trusted_only else status,
            session_id=session_id, target=target,
        )
        if not include_legacy:
            items = [item for item in items if not item.get("legacy")]
        if trusted_only:
            items = [item for item in items if self.is_content_trusted(item)]
        from .readiness import content_teaching_metadata
        results = []
        for item in items:
            trusted = self.is_content_trusted(item)
            results.append({
                **item,
                **content_teaching_metadata(item, trusted),
            })
        return results

    def content_show(self, content_id: str) -> dict:
        item = self._repo().get_content_item(content_id)
        if item is None:
            raise ValueError(f"unknown content item {content_id!r}")
        from .readiness import content_teaching_metadata
        trusted = self.is_content_trusted(item)
        return {**item, **content_teaching_metadata(item, trusted)}

    def is_content_trusted(self, item: dict) -> bool:
        """Approved content is trusted only while its recorded pack binding is current."""

        if item.get("status") != "approved":
            return False
        data = item.get("data") or {}
        if data.get("archived") is True:
            return False
        item_type = item.get("content_type")
        repo = self._repo()
        content_id = str(item.get("content_id") or "")
        if item_type == "flashcard":
            card_id = data.get("card_id") or (
                content_id.split(":", 1)[1]
                if content_id.startswith("card:") else None
            )
            if isinstance(card_id, str) and card_id:
                cards_doc = repo.get_cards() if hasattr(repo, "get_cards") else {}
                for card in (cards_doc or {}).get("cards", []):
                    if isinstance(card, dict) and card.get("id") == card_id:
                        if card.get("archived") is True:
                            return False
                        break
        elif item_type == "glossary_term":
            subject = data.get("subject")
            term = data.get("term")
            if isinstance(subject, str) and isinstance(term, str):
                from .glossary import canonical_term
                glossary = (
                    repo.get_glossary(subject)
                    if hasattr(repo, "get_glossary") else None
                )
                for entry in (glossary or {}).get("terms", []) if isinstance(glossary, dict) else []:
                    if isinstance(entry, dict) and canonical_term(str(entry.get("term") or "")) == canonical_term(term):
                        if entry.get("archived") is True:
                            return False
                        break
        binding = data.get("knowledge_pack") if isinstance(data.get("knowledge_pack"), dict) else None
        if binding is None and item.get("pack_id"):
            binding = {
                "pack_id": item.get("pack_id"),
                "revision": item.get("pack_revision"),
                "digest": item.get("pack_digest"),
            }
        if binding is not None:
            ok, _reasons = self.active_pack_trusted_for(
                item.get("target") or "", binding,
            )
            return ok
        return True

    def _content_status_map(self) -> dict[str, str]:
        return {
            item["content_id"]: item["status"]
            for item in self._repo().list_content_items()
        }

    def _content_items_by_id(self) -> dict[str, dict]:
        return {
            item["content_id"]: item
            for item in self._repo().list_content_items()
        }

    def content_set_status(self, content_id: str, status: str, reviewer: str, reason: str,
                           request_id: str | None = None) -> dict:
        if status not in CONTENT_STATUSES:
            raise ValueError(f"content status must be one of {list(CONTENT_STATUSES)}")
        if status == "stale":
            raise ValueError(
                "content set-status cannot mark content stale; use the correction operation "
                "(correction --reason ... --target/--content-id/...) so stale records reference an audited correction"
            )
        reviewer_text = _clean_text(reviewer, "reviewer")
        reason_text = _clean_text(reason, "reason")

        def operation():
            tx = self._active_tx
            item = tx.get_content_item(content_id)
            if item is None:
                raise ValueError(f"unknown content item {content_id!r}")
            now_iso = iso(now_utc())
            old_status = item["status"]
            item["status"] = status
            item["review_identity"] = reviewer_text
            item["review_reason"] = reason_text
            item["reviewed_at"] = now_iso
            item["updated_at"] = now_iso
            if status == "approved":
                item["quarantined_reason"] = None
                item["stale_reason"] = None
                item["stale_at"] = None
                item["stale_by_correction"] = None
            elif status == "quarantined":
                item["quarantined_reason"] = reason_text
            elif status == "stale":
                item["stale_reason"] = reason_text
                item["stale_at"] = now_iso
            saved = tx.save_content_item(item)
            targets = [item["target"]] if item.get("target") in getattr(self, "index", {}) else []
            content_event_id = uuid.uuid4().hex[:12]
            tx.append_event({
                "event_id": content_event_id,
                "timestamp": now_iso,
                "type": "content_status",
                "message": f"Content {content_id}: {old_status} -> {status}",
                "session_id": None,
                "mode": "standalone",
                "targets": targets,
                "subjects": sorted({self.index[target][0]["id"] for target in targets}),
                "data": {
                    "content_id": content_id,
                    "old_status": old_status,
                    "new_status": status,
                    "reviewer": reviewer_text,
                    "reason": reason_text,
                    "content_type": item.get("content_type"),
                },
            })
            if status == "quarantined":
                session_id = item.get("session_id")
                self.log_health_event(
                    "claim_or_content_rejected",
                    f"Content rejected/quarantined: {content_id}",
                    targets,
                    health_data(
                        "claim_or_content_rejected",
                        severity="medium",
                        status="quarantined",
                        origin="content_set_status",
                        dedupe_key=f"claim_or_content_rejected:content_status:{content_event_id}",
                        links={
                            "sessions": [session_id] if session_id else [],
                            "targets": targets,
                            "content_ids": [content_id],
                            "event_ids": [content_event_id],
                        },
                        reason=reason_text,
                        content_id=content_id,
                        content_type=item.get("content_type"),
                        previous_status=old_status,
                    ),
                    timestamp=now_iso,
                )
            self._mark_dirty("activity")
            if item.get("content_type") in {"flashcard", "artifact"}:
                self._mark_dirty("cards")
            if item.get("content_type") == "glossary_term":
                self._mark_dirty("glossaries")
            return saved

        return self._mutate("content_set_status", operation, request_id=request_id)

    def content_migrate_legacy(self, request_id: str | None = None) -> dict:
        def operation():
            tx = self._active_tx
            migrated = tx.register_legacy_content()
            report = {
                "migrated": migrated,
                "status": verification_policy(self.policy).get(
                    "legacy_content_default_status", "quarantined"
                ),
                "legacy": True,
            }
            if migrated <= 0:
                raise _NoChange(report)
            tx.append_event({
                "event_id": uuid.uuid4().hex[:12],
                "timestamp": iso(now_utc()),
                "type": "content_legacy_migrated",
                "message": f"Registered {migrated} legacy content item(s) as quarantined",
                "session_id": None,
                "mode": "standalone",
                "targets": [],
                "subjects": [],
                "data": {"migrated": migrated, "status": report["status"]},
            })
            self._mark_dirty("activity")
            return report

        try:
            return self._mutate("content_migrate_legacy", operation, request_id=request_id)
        except _NoChange as noop:
            return noop.result

    def visible_glossary(self, subject_id: str) -> dict:
        data = self._read_glossary(subject_id)
        items = {
            item["content_id"]: item
            for item in self._repo().list_content_items(content_type="glossary_term")
        }
        terms = []
        for entry in data.get("terms") or []:
            if not isinstance(entry, dict) or not isinstance(entry.get("term"), str):
                continue
            if entry.get("archived") is True:
                continue
            key = entry["term"].strip().casefold()
            item = items.get(f"glossary:{subject_id}:{key}")
            if item is not None and self.is_content_trusted(item):
                terms.append(entry)
        return {
            "schema_version": data.get("schema_version", 1),
            "subject": subject_id,
            "terms": terms,
        }

    def trusted_notes(self, target: str) -> list[dict]:
        items = self._repo().list_content_items(content_type="note", target=target)
        results = []
        for item in items:
            if not self.is_content_trusted(item):
                continue
            data = item.get("data") or {}
            text = data.get("text")
            if not text:
                text = data.get("message")
            if data.get("file_level") and item.get("path"):
                path = self.root / item["path"]
                if path.is_file():
                    text = path.read_text(encoding="utf-8").strip()
            if not text:
                continue
            results.append({
                "content_id": item["content_id"],
                "target": item["target"],
                "session_id": item.get("session_id"),
                "path": item.get("path"),
                "sources": item.get("sources") or data.get("sources") or [],
                "text": text,
                "timestamp": data.get("timestamp") or item.get("created_at"),
                "event_id": data.get("event_id"),
                "file_level": bool(data.get("file_level")),
                "status": item.get("status"),
            })
        results.sort(key=lambda item: (str(item.get("timestamp") or ""), item["content_id"]))
        return results

    def trusted_artifacts(self, target: str | None = None) -> list[dict]:
        items = self._repo().list_content_items(content_type="artifact", target=target)
        results = []
        for item in items:
            if not self.is_content_trusted(item):
                continue
            path = item.get("path")
            if path and (self.root / path).is_file():
                results.append(item)
        return results

    def _trusted_card_ids(self) -> set[str]:
        cards_doc = self._repo().get_cards()
        archived_ids = {
            card.get("id") for card in (cards_doc.get("cards") or [])
            if isinstance(card, dict) and card.get("archived") is True
        }
        return {
            item["content_id"].split(":", 1)[1]
            for item in self._repo().list_content_items(content_type="flashcard")
            if item["content_id"].startswith("card:")
            and self.is_content_trusted(item)
            and item["content_id"].split(":", 1)[1] not in archived_ids
        }

    def _card_status(self, card_id: str) -> tuple[str | None, dict | None]:
        item = self._repo().get_content_item(f"card:{card_id}")
        if item is None:
            return None, None
        return item.get("status"), item

    # -- misconceptions ------------------------------------------------
    def misconception(self, target: str | None = None, text: str | None = None,
                      remediation: str | None = None, review_within_days: int | None = None,
                      resolve: str | None = None, resolution: str | None = None,
                      request_id: str | None = None) -> dict:
        if resolve and (target or text):
            raise ValueError("use either --resolve or a new/update misconception, not both")
        def operation():
            tx = self._active_tx
            now = now_utc()
            now_iso = iso(now)
            if resolve:
                resolution_text = _clean_text(resolution, "resolution")
                record = tx.get_misconception(resolve)
                if record is None:
                    raise ValueError(f"unknown misconception {resolve!r}")
                old_status = record.get("status")
                record["status"] = "resolved"
                record["resolution"] = resolution_text
                record["resolved_at"] = now_iso
                record["updated_at"] = now_iso
                saved = tx.save_misconception(record)
                targets = [record["target"]] if record.get("target") in self.index else []
                tx.append_event({
                    "event_id": uuid.uuid4().hex[:12],
                    "timestamp": now_iso,
                    "type": "misconception_resolved",
                    "message": f"Misconception resolved: {resolution_text}",
                    "session_id": None,
                    "mode": "standalone",
                    "targets": targets,
                    "subjects": sorted({self.index[item][0]["id"] for item in targets}),
                    "data": {
                        "misconception_id": resolve,
                        "old_status": old_status,
                        "new_status": "resolved",
                        "resolution": resolution_text,
                    },
                })
                self._mark_dirty("activity")
                return saved
            self.require_targets([target] if target else [])
            session = self.current_session()
            if not session or session.get("status") != "active":
                raise ValueError("misconceptions require an active session")
            if target not in session.get("targets", []):
                raise ValueError("misconception target is outside the active session scope")
            text_value = _clean_text(text, "text")
            remediation_value = _clean_text(remediation, "remediation", required=False)
            review_days = None
            if review_within_days is not None:
                if (
                    not isinstance(review_within_days, int)
                    or isinstance(review_within_days, bool)
                    or review_within_days <= 0
                ):
                    raise ValueError("review_within_days must be a positive integer")
                review_days = review_within_days
            review_due_at = (
                iso(now + timedelta(days=review_days)) if review_days is not None else None
            )
            existing = None
            for item in tx.list_misconceptions(status="open", session_id=session["id"], target=target):
                if item.get("text") == text_value:
                    existing = item
                    break
            if existing is None:
                record = {
                    "misconception_id": f"mis-{uuid.uuid4().hex[:10]}",
                    "target": target,
                    "session_id": session["id"],
                    "text": text_value,
                    "status": "open",
                    "remediation": remediation_value,
                    "review_within_days": review_days,
                    "review_due_at": review_due_at,
                    "resolved_at": None,
                    "resolution": None,
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }
                event_type = "misconception"
                message = f"Open misconception recorded: {text_value}"
            else:
                record = existing
                if remediation is not None:
                    record["remediation"] = remediation_value
                if review_within_days is not None:
                    record["review_within_days"] = review_days
                    record["review_due_at"] = review_due_at
                record["updated_at"] = now_iso
                event_type = "misconception_update"
                message = f"Misconception plan updated: {text_value}"
            saved = tx.save_misconception(record)
            self.log_activity(session, event_type, message, [target], {
                "misconception_id": saved["misconception_id"],
                "remediation": saved.get("remediation"),
                "review_within_days": saved.get("review_within_days"),
                "review_due_at": saved.get("review_due_at"),
            })
            self._mark_dirty("activity")
            self._mark_dirty("sessions")
            return saved

        return self._mutate("misconception", operation, request_id=request_id)

    def misconceptions(self, *, status: str | None = None, session_id: str | None = None,
                       target: str | None = None) -> list[dict]:
        return self._repo().list_misconceptions(
            status=status, session_id=session_id, target=target
        )

    # -- verification checks -------------------------------------------
    def _approved_source_ids_for_target(self, target: str) -> set[str]:
        # A registered source ID only proves a claim when its capabilities and
        # scope support that claim (see evaluate_claim_support). Knowledge-pack
        # source IDs are not auto-approved: they must exist in the SQLite source
        # registry and pass the same capability checks.
        return self.active_source_ids()

    def all_approved_source_ids(self) -> set[str]:
        return self.active_source_ids()

    def _validate_claim_metadata(self, claims, source_ids: list[str]) -> list[str]:
        from .sources import evaluate_claim_support
        errors: list[str] = []
        registry = self._source_map()
        if claims is None:
            return errors
        if isinstance(claims, dict):
            claims = [claims]
        if not isinstance(claims, list):
            return ["content claims metadata must be a list or object"]
        for index, claim in enumerate(claims):
            if not isinstance(claim, dict):
                errors.append(f"claim #{index + 1} must be an object")
                continue
            scope = claim.get("scope") if isinstance(claim.get("scope"), dict) else {}
            requirements = {"claim_type": claim.get("claim_type")}
            for key in ("subject", "topic", "api", "api_version", "implementation", "implementation_version"):
                if key in claim and claim.get(key) is not None:
                    requirements[key] = claim.get(key)
                elif key in scope and scope.get(key) is not None:
                    requirements[key] = scope.get(key)
            if isinstance(claim.get("requirements"), dict):
                requirements.update(claim["requirements"])
            cited = claim.get("source_ids") or claim.get("sources") or source_ids
            if isinstance(cited, str):
                cited = [cited]
            result = evaluate_claim_support(
                registry, requirements, list(cited or []), as_of=now_utc(), policy=self.policy,
            )
            for error in result["errors"]:
                prefix = claim.get("claim_id") or f"claim-{index + 1}"
                errors.append(f"claim {prefix}: {error}")
        return errors

    def _session_preflight_binding(self, session: dict, target: str) -> dict | None:
        for item in session.get("preflights") or []:
            if isinstance(item, dict) and item.get("target") == target:
                return item
        ids = session.get("preflight_ids")
        if isinstance(ids, dict) and target in ids:
            return {"target": target, "preflight_id": ids[target]}
        return None

    def _verified_concepts_for_verification(self, target: str, progress: dict, events: list[dict],
                                            exclude_session_id: str | None = None) -> set[str]:
        concepts: set[str] = set()
        had_legacy = False
        entry = (progress.get("subtopics") or {}).get(target) or {}
        for item in entry.get("history") or []:
            if not isinstance(item, dict) or item.get("stale"):
                continue
            if exclude_session_id and item.get("session_id") == exclude_session_id:
                continue
            score = item.get("score")
            if score is None or float(score) < 2:
                continue
            if item.get("concept"):
                concepts.add(str(item["concept"]))
            else:
                had_legacy = True
        for event in events:
            if event.get("type") != "assessment" or target not in event.get("targets", []):
                continue
            if exclude_session_id and event.get("session_id") == exclude_session_id:
                continue
            data = event.get("data") or {}
            score = data.get("score")
            if score is None or float(score) < 2:
                continue
            if data.get("concept"):
                concepts.add(str(data["concept"]))
            else:
                had_legacy = True
        if had_legacy:
            concepts.add(default_concept(target))
        return concepts

    def _compute_verification_checks(self, session: dict) -> list[dict]:
        tx = self._active_tx
        if tx is None:
            raise RuntimeError("verification checks require a transaction")
        session_id = session["id"]
        targets = list(session.get("targets") or [])
        events = tx.list_events()
        event_by_id = {event["event_id"]: event for event in events}
        progress = tx.get_progress()
        cards_doc = tx.get_cards()
        cards_by_id = {card.get("id"): card for card in cards_doc.get("cards", []) if isinstance(card, dict)}
        glossaries = {
            subject_id: tx.get_glossary(subject_id) or {}
            for subject_id in tx.list_glossary_subjects()
        }
        content_items = tx.list_content_items(session_id=session_id)
        findings = tx.list_findings(session_id=session_id)
        policy_cfg = verification_policy(self.policy)
        checks: list[dict] = []

        def add(check_id: str, title: str, details: list[str]):
            checks.append({
                "id": check_id,
                "title": title,
                "passed": not details,
                "details": details,
            })

        # 1. Provenance, source lifecycle/capability, and claim support.
        from .sources import source_freshness, evaluate_claim_support
        registry = self._source_map()
        details = []
        for item in content_items:
            sources = item.get("sources")
            if not isinstance(sources, list):
                sources = (item.get("data") or {}).get("sources")
            if not isinstance(sources, list):
                sources = (item.get("data") or {}).get("source_ids")
            if not isinstance(sources, list) or not sources:
                details.append(f"{item['content_id']}: missing approved source references")
                continue
            source_ids = [str(source) for source in sources if isinstance(source, str) and source.strip()]
            unknown = [source for source in source_ids if source not in registry]
            if unknown:
                details.append(
                    f"{item['content_id']}: unknown or unapproved source reference(s): {', '.join(unknown)}"
                )
            valid_sources = []
            for source_id in source_ids:
                source = registry.get(source_id)
                if source is None:
                    continue
                if source.get("status") != "active":
                    details.append(
                        f"{item['content_id']}: source {source_id} status is {source.get('status')!r}, not active"
                    )
                    continue
                freshness = source_freshness(source, policy=self.policy)
                if freshness["stale"]:
                    details.append(
                        f"{item['content_id']}: source {source_id} is stale "
                        f"({', '.join(freshness['reasons'])})"
                    )
                valid_sources.append(source)
            # Conflicting sources cannot jointly support content.
            source_set = {source.get("id") for source in valid_sources}
            for source in valid_sources:
                for conflict in source.get("conflicts") or []:
                    if not isinstance(conflict, dict):
                        continue
                    target_id = conflict.get("source_id")
                    if target_id in source_set and source.get("id") != target_id:
                        details.append(
                            f"{item['content_id']}: cites conflicting sources "
                            f"{source.get('id')} and {target_id} ({conflict.get('scope')})"
                        )
            data = item.get("data") or {}
            explicit_claims = data.get("claims")
            if explicit_claims is None and "claim_type" in data:
                claim = {
                    "claim_type": data.get("claim_type"),
                    **{
                        key: data[key]
                        for key in ("subject", "topic", "api", "api_version",
                                    "implementation", "implementation_version")
                        if key in data
                    },
                }
                if isinstance(data.get("claim_scope"), dict):
                    claim.update(data["claim_scope"])
                explicit_claims = [claim]
            if explicit_claims is not None:
                for error in self._validate_claim_metadata(explicit_claims, source_ids):
                    details.append(f"{item['content_id']}: {error}")
            else:
                target = item.get("target") or ""
                subject_id = None
                if target in getattr(self, "index", {}):
                    subject_id = self.index[target][0]["id"]
                technical_ok = False
                for source in valid_sources:
                    requirements = {"claim_type": "technical_semantics"}
                    if subject_id:
                        requirements["subject"] = subject_id
                    support = evaluate_claim_support(
                        registry, requirements, [source["id"]],
                        as_of=now_utc(), policy=self.policy,
                    )
                    if support["supported"]:
                        technical_ok = True
                        break
                if not technical_ok and item.get("content_type") == "artifact":
                    technical_ok = any(
                        set(source.get("capabilities") or [])
                        & {"tooling", "licence", "learning_science"}
                        for source in valid_sources
                    )
                if valid_sources and not technical_ok:
                    details.append(
                        f"{item['content_id']}: cited source(s) lack a scoped capability for the "
                        "target subject (e.g., an aggregator/coverage-only source cannot prove technical content)"
                    )
        add("provenance_sources", "Durable content has valid provenance and capability-scoped approved source references", details)

        # 2. Mutual consistency of durable content.
        details = []
        for item in content_items:
            item_id = item["content_id"]
            target = item.get("target")
            item_type = item.get("content_type")
            data = item.get("data") or {}
            if target not in self.index:
                details.append(f"{item_id}: unknown target {target!r}")
            elif target not in targets:
                details.append(f"{item_id}: target {target!r} is outside the session scope")
            event_id = data.get("event_id")
            if event_id:
                event = event_by_id.get(event_id)
                if event is None:
                    details.append(f"{item_id}: backing event {event_id} is missing")
                elif event.get("session_id") != session_id:
                    details.append(f"{item_id}: backing event {event_id} belongs to another session")
            elif not item.get("legacy"):
                details.append(f"{item_id}: missing backing event reference")
            if item_type == "note":
                path = item.get("path")
                if not path or not (self.root / path).is_file():
                    details.append(f"{item_id}: note file is missing")
                if not (data.get("text") or data.get("message") or data.get("file_level")):
                    details.append(f"{item_id}: note has no text")
            elif item_type == "flashcard":
                card_id = data.get("card_id") or (
                    item_id.split(":", 1)[1] if item_id.startswith("card:") else None
                )
                card = cards_by_id.get(card_id)
                if card is None:
                    details.append(f"{item_id}: flashcard {card_id!r} is missing")
                else:
                    if card.get("target") != target:
                        details.append(f"{item_id}: flashcard target disagrees with content item target")
                    if not str(card.get("front") or "").strip() or not str(card.get("back") or "").strip():
                        details.append(f"{item_id}: flashcard front/back must be non-empty")
            elif item_type == "glossary_term":
                subject = data.get("subject")
                term = data.get("term")
                terms = {
                    str(entry.get("term", "")).strip().casefold(): entry
                    for entry in (glossaries.get(subject) or {}).get("terms", [])
                    if isinstance(entry, dict)
                }
                entry = terms.get(str(term or "").strip().casefold())
                if entry is None:
                    details.append(f"{item_id}: glossary term is missing from subject {subject!r}")
                else:
                    introduced = entry.get("introduced_in") if isinstance(entry.get("introduced_in"), dict) else {}
                    if introduced.get("subtopic") != target:
                        details.append(f"{item_id}: glossary introduced subtopic disagrees with content target")
                    from .glossary import (
                        card_metadata_matches,
                        is_archived_card,
                        looks_like_terminology_card,
                        is_terminology_prefixed,
                        term_requires_terminology_card,
                    )
                    linked_id = entry.get("card_id")
                    if linked_id and linked_id not in cards_by_id:
                        details.append(f"{item_id}: linked flashcard {linked_id!r} is missing")
                    elif entry.get("archived") is not True and isinstance(linked_id, str):
                        linked_card = cards_by_id.get(linked_id)
                        if isinstance(linked_card, dict):
                            if is_archived_card(linked_card):
                                details.append(
                                    f"{item_id}: linked flashcard {linked_id!r} is archived"
                                )
                            elif term_requires_terminology_card(entry):
                                if not is_terminology_prefixed(linked_card):
                                    details.append(
                                        f"{item_id}: linked flashcard {linked_id!r} is wrongly prefixed "
                                        "or not a terminology card"
                                    )
                                elif not card_metadata_matches(
                                    linked_card, str(subject or ""), entry
                                ):
                                    details.append(
                                        f"{item_id}: linked flashcard {linked_id!r} metadata disagrees "
                                        "with glossary term"
                                    )
                            elif looks_like_terminology_card(linked_card) and (
                                entry.get("tier") != "recognise"
                                or entry.get("card_exempt") is True
                            ):
                                details.append(
                                    f"{item_id}: terminology-prefixed or wrongly prefixed card "
                                    f"{linked_id!r} belongs only to non-exempt recognise-tier terms"
                                )
                    elif entry.get("archived") is not True and term_requires_terminology_card(entry):
                        details.append(f"{item_id}: recognise-tier glossary term has no linked terminology card")
            elif item_type == "artifact":
                path = item.get("path")
                if not path or not (self.root / path).is_file():
                    details.append(f"{item_id}: artifact file is missing")
        for event in session.get("events") or []:
            content_id = (event.get("data") or {}).get("content_id")
            if content_id and not any(item["content_id"] == content_id for item in content_items):
                details.append(
                    f"event {event.get('event_id')}: content item {content_id} is missing"
                )
        add("content_consistency", "Durable notes, cards, glossary entries, and artifacts are mutually consistent", details)

        # 2b. Canonical glossary/terminology-card consistency.
        details = []
        from .glossary import validate_glossary_card_consistency
        details.extend(validate_glossary_card_consistency(glossaries, cards_doc))
        add(
            "terminology_cards",
            "Recognise-tier terminology cards are complete, unique, correctly prefixed, and reconciled",
            details,
        )

        # 3. Assessment scope and evidence context policy.
        details = []
        evidence_errors = validate_evidence_state(
            progress, tx.get_assessment_evidence(), events,
            tx.list_assessment_recomputations(), self.policy,
        )
        details.extend(evidence_errors)
        assessment_events = [
            event for event in (session.get("events") or [])
            if event.get("type") == "assessment"
        ]
        for event in assessment_events:
            data = event.get("data") or {}
            event_id = event.get("event_id")
            target = (event.get("targets") or [None])[0]
            if target not in self.index:
                details.append(f"assessment event {event_id}: unknown target {target!r}")
                continue
            if target not in targets:
                details.append(f"assessment event {event_id}: target {target!r} outside session scope")
            if data.get("context") is None:
                continue  # legacy assessment without explicit context
            record = dict(data)
            record.setdefault("timestamp", event.get("timestamp"))
            record.setdefault("session_id", event.get("session_id"))
            record.setdefault("kind", "recall")
            details.extend(
                validate_record_fields(
                    record, self.policy,
                    legacy_mapped=bool(data.get("legacy_mapped")),
                    label=f"assessment event {event_id}",
                )
            )
            evidence_id = data.get("evidence_id")
            if evidence_id:
                matched = any(
                    item.get("evidence_id") == evidence_id
                    for item in ((progress.get("subtopics") or {}).get(target) or {}).get("history", [])
                    if isinstance(item, dict)
                )
                if not matched:
                    details.append(
                        f"assessment event {event_id}: evidence {evidence_id} is missing from progress history"
                    )
        add("assessment_scope_evidence", "Assessments cover taught material with valid evidence context and score policy", details)

        # 4. Preview/cross-subject exclusions.
        details = []
        for event in assessment_events:
            data = event.get("data") or {}
            event_id = event.get("event_id")
            target = (event.get("targets") or [None])[0]
            if target not in self.index:
                continue
            if session.get("mode") == "learn":
                binding = self._session_preflight_binding(session, target)
                if not binding:
                    continue
                preflight_id = binding.get("preflight_id")
                record = tx.get_preflight(preflight_id) if preflight_id else None
                if record is None:
                    details.append(
                        f"learn session binding for {target} references missing preflight {preflight_id!r}"
                    )
                    continue
                scope = record.get("scope") or {}
                deferred = {
                    item.get("id") for item in scope.get("deferred", []) if isinstance(item, dict)
                }
                preview = {
                    item.get("id") for item in scope.get("preview_only", []) if isinstance(item, dict)
                }
                concepts = list(data.get("concepts") or [])
                concept = data.get("concept")
                if concept and concept not in concepts:
                    concepts.insert(0, concept)
                previously_verified = self._verified_concepts_for_verification(
                    target, progress, events, exclude_session_id=session["id"]
                )
                for value in concepts:
                    if value not in previously_verified and value in deferred:
                        details.append(
                            f"assessment event {event_id}: concept {value!r} is deferred in preflight {preflight_id} and was assessed"
                        )
                    elif value not in previously_verified and value in preview:
                        details.append(
                            f"assessment event {event_id}: concept {value!r} is preview-only in preflight {preflight_id} and was assessed"
                        )
        add("preview_exclusions", "Preview and deferred cross-subject material was not assessed", details)

        # 5. Explicit artifact test evidence.
        details = []
        for item in content_items:
            if item.get("content_type") != "artifact":
                continue
            evidence = (item.get("data") or {}).get("test_evidence")
            errors = normalize_test_evidence(evidence, policy=self.policy)
            for error in errors:
                details.append(f"{item['content_id']}: {error}")
            if isinstance(evidence, dict):
                evidence_path = evidence.get("evidence_path")
                if isinstance(evidence_path, str) and evidence_path.strip():
                    if not (self.root / evidence_path).is_file():
                        details.append(
                            f"{item['content_id']}: test evidence file {evidence_path!r} is missing"
                        )
        add("artifact_test_evidence", "Artifact records include explicit passing test results", details)

        # 6. Open misconception plans.
        details = []
        near_term = float(policy_cfg.get("misconception_review_days", 14))
        now = now_utc()
        open_misconceptions = tx.list_misconceptions(status="open")
        for item in open_misconceptions:
            if item.get("session_id") != session_id and item.get("target") not in targets:
                continue
            remediation = item.get("remediation")
            has_remediation = isinstance(remediation, str) and bool(remediation.strip())
            review_due = parse_time(item.get("review_due_at")) if item.get("review_due_at") else None
            has_review_plan = bool(item.get("review_due_at"))
            if has_review_plan and review_due is None:
                details.append(f"misconception {item['misconception_id']}: invalid review_due_at")
            elif (
                not has_remediation
                and has_review_plan
                and review_due > now + timedelta(days=near_term)
            ):
                details.append(
                    f"misconception {item['misconception_id']}: review plan is outside the near-term {int(near_term)} day window"
                )
            if not has_remediation and not has_review_plan:
                details.append(
                    f"misconception {item['misconception_id']}: open misconception lacks remediation or a near-term review plan"
                )
            elif not has_remediation and has_review_plan and review_due is not None and review_due <= now + timedelta(days=near_term):
                pass
            elif not has_remediation and has_review_plan and review_due is None:
                details.append(
                    f"misconception {item['misconception_id']}: open misconception lacks remediation or a valid near-term review plan"
                )
        add("misconception_remediation", "Open misconceptions have remediation or near-term review plans", details)

        # 7. Session/event/state reconciliation.
        details = []
        stored_session = tx.get_session(session_id)
        if stored_session is None:
            details.append("session record is missing from authoritative state")
        else:
            if session.get("status") in {"active", "paused"}:
                pointer = tx.get_current_session_pointer().get("active")
                if not pointer or pointer.get("id") != session_id:
                    details.append("current session pointer does not reference this session")
            tx_event_ids = [
                event["event_id"] for event in events if event.get("session_id") == session_id
            ]
            session_event_ids = [
                event.get("event_id") for event in (session.get("events") or [])
            ]
            if tx_event_ids != session_event_ids:
                details.append("session events do not reconcile with the events table")
            if len(session_event_ids) != len(set(session_event_ids)):
                details.append("session contains duplicate event IDs")
        for item in content_items:
            if item.get("session_id") not in (None, session_id):
                details.append(f"{item['content_id']}: content session does not reconcile")
        history_ids = set()
        for target in targets:
            entry = (progress.get("subtopics") or {}).get(target)
            if entry is None:
                details.append(f"progress record for target {target} is missing")
                continue
            for history_item in entry.get("history") or []:
                if not isinstance(history_item, dict):
                    continue
                if history_item.get("session_id") == session_id and history_item.get("evidence_id"):
                    history_ids.add(history_item["evidence_id"])
        event_evidence_ids = {
            (event.get("data") or {}).get("evidence_id")
            for event in assessment_events
            if (event.get("data") or {}).get("evidence_id")
        }
        missing_events = sorted(history_ids - event_evidence_ids)
        missing_history = sorted(event_evidence_ids - history_ids)
        for evidence_id in missing_events:
            details.append(f"history evidence {evidence_id} has no matching assessment event")
        for evidence_id in missing_history:
            details.append(f"assessment event evidence {evidence_id} has no matching history entry")
        add("session_event_state_reconciliation", "Session, event, progress, and content state reconcile", details)

        # 8. Reviewed knowledge-pack grounding for the target and all durable
        # downstream content/assessments. Provisional instruction is allowed,
        # but ungrounded durable work can never be verified through this path.
        details = []
        if True:
            for target in targets:
                if target not in self.index:
                    continue
                session_binding = None
                if isinstance(session.get("knowledge_packs"), dict):
                    session_binding = session["knowledge_packs"].get(target)
                current = self.current_pack_binding(target)
                if current is None:
                    details.append(
                        f"target {target} has no current trusted reviewed knowledge pack; "
                        "provisional instruction is ungrounded and durable work cannot be verified/approved"
                    )
                    continue
                if not isinstance(session_binding, dict):
                    details.append(
                        f"target {target} session has no trusted knowledge-pack binding "
                        f"(current pack {current.get('pack_id')} r{current.get('revision')} "
                        f"was not bound at session start); start a fresh session after publishing the pack"
                    )
                    continue
                if (
                    session_binding.get("pack_id") != current.get("pack_id")
                    or int(session_binding.get("revision")) != int(current.get("revision"))
                    or session_binding.get("digest") != current.get("digest")
                ):
                    details.append(
                        f"target {target} session knowledge-pack binding "
                        f"{session_binding.get('pack_id')} r{session_binding.get('revision')} does not match "
                        f"current trusted pack {current.get('pack_id')} r{current.get('revision')}"
                    )
            for item in content_items:
                target = item.get("target")
                expected = None
                if isinstance(session.get("knowledge_packs"), dict):
                    expected = session["knowledge_packs"].get(target)
                if expected is None:
                    details.append(
                        f"{item['content_id']}: durable content has no reviewed knowledge-pack grounding for {target}"
                    )
                    continue
                data = item.get("data") or {}
                binding = data.get("knowledge_pack") if isinstance(data.get("knowledge_pack"), dict) else None
                if binding is None and item.get("pack_id"):
                    binding = {
                        "pack_id": item.get("pack_id"),
                        "revision": item.get("pack_revision"),
                        "digest": item.get("pack_digest"),
                    }
                if not isinstance(binding, dict):
                    details.append(
                        f"{item['content_id']}: missing knowledge-pack provenance"
                    )
                    continue
                if (
                    binding.get("pack_id") != expected.get("pack_id")
                    or int(binding.get("revision") or 0) != int(expected.get("revision") or 0)
                    or binding.get("digest") != expected.get("digest")
                ):
                    details.append(
                        f"{item['content_id']}: knowledge-pack provenance does not match the "
                        "session's bound trusted pack"
                    )
                if item.get("pack_id") and (
                    item.get("pack_id") != binding.get("pack_id")
                    or int(item.get("pack_revision") or 0) != int(binding.get("revision") or 0)
                    or item.get("pack_digest") != binding.get("digest")
                ):
                    details.append(
                        f"{item['content_id']}: normalized pack provenance columns disagree with payload"
                    )
            for event in assessment_events:
                data = event.get("data") or {}
                target = (event.get("targets") or [None])[0]
                expected = None
                if isinstance(session.get("knowledge_packs"), dict):
                    expected = session["knowledge_packs"].get(target)
                if expected is None:
                    details.append(
                        f"assessment event {event.get('event_id')}: no reviewed knowledge-pack grounding for {target}"
                    )
                    continue
                binding = data.get("knowledge_pack")
                if not isinstance(binding, dict):
                    details.append(
                        f"assessment event {event.get('event_id')}: missing knowledge-pack provenance"
                    )
                    continue
                if (
                    binding.get("pack_id") != expected.get("pack_id")
                    or int(binding.get("revision") or 0) != int(expected.get("revision") or 0)
                    or binding.get("digest") != expected.get("digest")
                ):
                    details.append(
                        f"assessment event {event.get('event_id')}: knowledge-pack provenance does not "
                        "match the session's bound trusted pack"
                    )
        add(
            "knowledge_pack_grounding",
            "Targets and all durable content/assessments are grounded in a current independently reviewed pack",
            details,
        )

        # 9. Enforceable pacing state, checkpoint/hard-limit overruns, overload,
        # and prerequisite-repair budgets. Legacy/unphased sessions are grandfathered.
        details = []
        pacing_violations = evaluate_pacing_violations(self, session)
        for violation in pacing_violations:
            severity = violation.get("severity") or "high"
            details.append(f"[{severity}] {violation.get('detail')}")
        add(
            "pacing_state",
            "Learning-session phases, checkpoint/hard-limit budgets, overload/repair limits, "
            "and material-after-consolidation rules are respected (legacy/unphased grandfathered)",
            details,
        )
        if details:
            checks[-1]["severity"] = "high"
            checks[-1]["violations"] = pacing_violations

        return checks

    def _subject_fingerprint(self, session: dict) -> str:
        tx = self._active_tx
        relevant_events = []
        for event in session.get("events") or []:
            if event.get("type") in AUDIT_EVENT_TYPES:
                continue
            relevant_events.append({
                "event_id": event.get("event_id"),
                "timestamp": event.get("timestamp"),
                "type": event.get("type"),
                "message": event.get("message"),
                "targets": event.get("targets"),
                "data": event.get("data"),
            })
        content_items = []
        for item in tx.list_content_items(session_id=session["id"]):
            data = item.get("data") or {}
            status = item.get("status")
            status_class = status if status in {"quarantined", "stale"} else "ready"
            entry = {
                "content_id": item["content_id"],
                "content_type": item["content_type"],
                "target": item["target"],
                "path": item.get("path"),
                "sources": item.get("sources") or [],
                "pack_id": item.get("pack_id"),
                "pack_revision": item.get("pack_revision"),
                "pack_digest": item.get("pack_digest"),
                "status_class": status_class,
                "data_checksum": data_checksum(data),
            }
            path = item.get("path")
            if path and (self.root / path).is_file():
                entry["file_sha256"] = hashlib.sha256((self.root / path).read_bytes()).hexdigest()
            content_items.append(entry)
        content_items.sort(key=lambda item: item["content_id"])
        progress = tx.get_progress()
        histories = []
        for target in sorted(session.get("targets") or []):
            entry = (progress.get("subtopics") or {}).get(target) or {}
            for position, item in enumerate(entry.get("history") or []):
                if isinstance(item, dict) and item.get("session_id") == session["id"]:
                    histories.append({
                        "target": target,
                        "position": position,
                        "record": item,
                    })
        return data_checksum({
            "schema_version": VERIFICATION_SCHEMA_VERSION,
            "session_id": session["id"],
            "mode": session.get("mode"),
            "targets": sorted(session.get("targets") or []),
            "preflight_ids": session.get("preflight_ids") or {},
            "events": relevant_events,
            "content": content_items,
            "history": histories,
        })

    def build_review_packet(self, session_id: str | None = None, checks: list[dict] | None = None) -> dict:
        from .sources import source_freshness
        tx = self._active_tx
        if tx is not None:
            session = self.current_session() if session_id is None else tx.get_session(session_id)
        else:
            session = self.current_session() if session_id is None else self.store.get_session(session_id)
        if session is None:
            raise ValueError("no active session or matching session id for review packet")
        if checks is None:
            checks = []
        sources = {}
        for source_id in sorted(self.source_ids()):
            sources[source_id] = self.source_links().get(source_id)
        source_metadata = {
            record["id"]: {**record, "freshness": source_freshness(record, policy=self.policy)}
            for record in self._source_records()
            if isinstance(record, dict) and record.get("id")
        }
        packet = {
            "schema_version": verification_policy(self.policy).get("review_packet_schema_version", 1),
            "generated_at": iso(now_utc()),
            "session": {
                "id": session.get("id"),
                "mode": session.get("mode"),
                "status": session.get("status"),
                "targets": session.get("targets") or [],
                "preflight_ids": session.get("preflight_ids") or {},
                "started_at": session.get("started_at"),
                "summary": session.get("summary"),
            },
            "curriculum_outcomes": {
                target: {
                    "title": self.index[target][2].get("title"),
                    "tier": self.index[target][2].get("tier"),
                    "outcomes": self.index[target][2].get("outcomes"),
                    "source_ids": self.index[target][2].get("source_ids"),
                    "prerequisites": self.index[target][2].get("prerequisites", []),
                }
                for target in (session.get("targets") or []) if target in self.index
            },
            "sources": sources,
            "source_metadata": source_metadata,
            "knowledge_packs": {
                target: self._knowledge_pack_context(target)[0]
                for target in (session.get("targets") or []) if target in self.index
            },
            "content_items": self._repo().list_content_items(session_id=session["id"]),
            "assessments": [
                event for event in (session.get("events") or [])
                if event.get("type") == "assessment"
            ],
            "findings": self._repo().list_findings(session_id=session["id"]),
            "misconceptions": [
                item for item in self._repo().list_misconceptions()
                if item.get("session_id") == session["id"] or item.get("target") in (session.get("targets") or [])
            ],
            "automated_checks": checks or [],
            "reviewer_contract": {
                "schema_version": REVIEW_RESULT_SCHEMA_VERSION,
                "required_fields": [
                    "schema_version", "session_id", "reviewer", "decision", "findings",
                ],
                "reviewer": {"identity": "fresh-reviewer-id", "kind": "fresh_read_only_agent", "fresh_context": True},
                "decision": list(REVIEW_DECISIONS),
                "finding_fields": {
                    "severity": list(FINDING_SEVERITIES),
                    "status": list(FINDING_STATUSES),
                    "affected_artifacts": "list of content ids, paths, or artifact references",
                    "resolution": "required when status is resolved",
                },
                "read_only": True,
                "submission_command": "python3 scripts/study.py verify-session --reviewer-file <result.json>",
            },
        }
        return packet

    def verify_session(self, reviewer_result=None, session_id: str | None = None,
                       request_id: str | None = None) -> dict:
        if isinstance(reviewer_result, (str, Path)):
            path = Path(reviewer_result)
            if not path.is_absolute():
                path = self.root / path
            if not path.is_file():
                raise ValueError(f"reviewer result file does not exist: {path}")
            try:
                reviewer_result = load_json(path)
            except (json.JSONDecodeError, OSError) as error:
                raise ValueError(f"invalid reviewer result file {path}: {error}") from error

        def operation():
            tx = self._active_tx
            if session_id is None:
                session = self.current_session()
                if not session:
                    raise ValueError("no active or paused session to verify")
                if session.get("status") not in {"active", "paused"}:
                    raise ValueError("verify-session requires an active or paused session")
            else:
                session = tx.get_session(session_id)
                if session is None:
                    raise ValueError(f"unknown session {session_id!r}")
            sid = session["id"]
            now = now_utc()
            now_iso = iso(now)
            normalized_review = (
                validate_review_result(reviewer_result, sid, self.policy)
                if reviewer_result is not None else None
            )
            self._record_pacing_overrun_events(session)
            checks = self._compute_verification_checks(session)
            automated_passed = all(check["passed"] for check in checks)
            verification_id = f"ver-{uuid.uuid4().hex[:12]}"
            policy_cfg = verification_policy(self.policy)
            blocking = set(policy_cfg.get("blocking_severities") or ["high"])

            if normalized_review is not None:
                reviewer_identity = normalized_review["reviewer_identity"]
                for raw in normalized_review["findings"]:
                    finding_id = raw.get("finding_id") or f"fnd-{uuid.uuid4().hex[:10]}"
                    existing = tx.get_finding(finding_id)
                    if existing is not None and existing.get("session_id") != sid:
                        raise ValueError(
                            f"finding_id {finding_id!r} belongs to another session; choose a unique id"
                        )
                    created_at = (
                        existing["created_at"] if existing is not None
                        else (raw.get("created_at") or now_iso)
                    )
                    status = raw["status"]
                    resolved_at = None
                    resolved_by = None
                    resolution = None
                    if status == "resolved":
                        resolution = raw["resolution"]
                        resolved_at = raw.get("resolved_at") or now_iso
                        resolved_by = raw.get("reviewer") or reviewer_identity
                    finding_record = {
                        "finding_id": finding_id,
                        "session_id": sid,
                        "verification_id": verification_id,
                        "severity": raw["severity"],
                        "status": status,
                        "summary": raw["summary"],
                        "detail": raw.get("detail") or "",
                        "affected_artifacts": raw.get("affected_artifacts") or [],
                        "reviewer": existing["reviewer"] if existing is not None else raw["reviewer"],
                        "resolution": resolution,
                        "resolved_at": resolved_at,
                        "resolved_by": resolved_by,
                        "created_at": created_at,
                        "updated_at": now_iso,
                    }
                    tx.save_finding(finding_record)
                open_findings_rows = tx.list_findings(session_id=sid, status="open")
                decision = normalized_review["decision"]
                review_received_at = now_iso
            else:
                reviewer_identity = None
                decision = None
                review_received_at = None
                open_findings_rows = tx.list_findings(session_id=sid, status="open")

            all_findings = tx.list_findings(session_id=sid)
            open_counts = Counter(row["severity"] for row in open_findings_rows)
            open_summary = {
                severity: int(open_counts.get(severity, 0))
                for severity in FINDING_SEVERITIES
            }
            open_blocking = sum(
                open_summary.get(severity, 0) for severity in blocking
            )
            if normalized_review is None:
                status = "pending_review" if automated_passed else "automated_failed"
                verified = False
            elif decision == "approve" and automated_passed and open_blocking == 0:
                status = "verified"
                verified = True
            elif decision == "reject":
                status = "rejected"
                verified = False
            else:
                status = "failed"
                verified = False

            content_items = tx.list_content_items(session_id=sid)
            approved_ids: list[str] = []
            quarantined_ids: list[str] = []
            reviewer = reviewer_identity or "system:verification"
            if verified:
                for item in content_items:
                    if item.get("status") in {"draft", "quarantined"}:
                        item["status"] = "approved"
                        item["review_identity"] = reviewer
                        item["review_reason"] = f"approved by verification {verification_id}"
                        item["reviewed_at"] = now_iso
                        item["quarantined_reason"] = None
                        item["updated_at"] = now_iso
                        tx.save_content_item(item)
                        approved_ids.append(item["content_id"])
            elif normalized_review is not None and (decision == "reject" or open_blocking > 0):
                open_blocking_findings = [
                    row for row in open_findings_rows if row["severity"] in blocking
                ]
                quarantine_findings = (
                    open_findings_rows if decision == "reject" else open_blocking_findings
                )
                for item in tx.list_content_items():
                    matched = (
                        item.get("session_id") == sid
                        and item.get("status") in {"draft", "quarantined", "approved"}
                        and (decision == "reject" or open_blocking > 0)
                    )
                    if not matched:
                        references = {
                            item["content_id"],
                            item.get("path") or "",
                            str((item.get("data") or {}).get("card_id") or ""),
                            str((item.get("data") or {}).get("term") or ""),
                        }
                        for finding in quarantine_findings:
                            if any(ref and ref in finding.get("affected_artifacts", []) for ref in references):
                                matched = True
                                break
                    if matched and item.get("status") != "quarantined":
                        item["status"] = "quarantined"
                        item["quarantined_reason"] = (
                            f"quarantined by verification {verification_id}: "
                            + ("; ".join(f"{row['finding_id']} ({row['severity']}): {row['summary']}"
                                        for row in quarantine_findings[:3])
                               or "review decision was reject")
                        )
                        item["review_identity"] = reviewer
                        item["review_reason"] = item["quarantined_reason"]
                        item["reviewed_at"] = now_iso
                        item["updated_at"] = now_iso
                        tx.save_content_item(item)
                        quarantined_ids.append(item["content_id"])
                    elif matched:
                        quarantined_ids.append(item["content_id"])

            # Fingerprint the reviewed content after this run's own status transition.
            fingerprint = self._subject_fingerprint(session)
            record = {
                "schema_version": VERIFICATION_SCHEMA_VERSION,
                "verification_id": verification_id,
                "session_id": sid,
                "created_at": now_iso,
                "status": status,
                "verified": verified,
                "automated_passed": automated_passed,
                "automated_checks": checks,
                "reviewer_identity": reviewer_identity,
                "reviewer_kind": normalized_review["reviewer_kind"] if normalized_review else None,
                "reviewer_decision": decision,
                "reviewer_meta": normalized_review["reviewer_meta"] if normalized_review else None,
                "review_received_at": review_received_at,
                "review_started_at": normalized_review.get("started_at") if normalized_review else None,
                "review_completed_at": normalized_review.get("completed_at") if normalized_review else None,
                "open_findings": open_summary,
                "findings": all_findings,
                "subject_fingerprint": fingerprint,
                "content_approved": approved_ids,
                "content_quarantined": quarantined_ids,
                "override": False,
                "override_reason": None,
                "override_maintainer": None,
                "override_at": None,
            }
            tx.save_verification_run(record)
            message = (
                f"Session verification {status}"
                + (f" by {reviewer_identity}" if reviewer_identity else "")
                + f" ({verification_id})"
            )
            event_data = {
                "verification_id": verification_id,
                "session_id": sid,
                "status": status,
                "verified": verified,
                "automated_passed": automated_passed,
                "reviewer_identity": reviewer_identity,
                "reviewer_decision": decision,
                "open_findings": open_summary,
                "failed_checks": [check["id"] for check in checks if not check["passed"]],
                "content_approved": approved_ids,
                "content_quarantined": quarantined_ids,
                "subject_fingerprint": fingerprint,
            }
            if session.get("status") in {"active", "paused"}:
                session["verification"] = {
                    "verification_id": verification_id,
                    "status": status,
                    "verified": verified,
                    "automated_passed": automated_passed,
                    "reviewer_identity": reviewer_identity,
                    "reviewer_decision": decision,
                    "open_findings": open_summary,
                    "recorded_at": now_iso,
                }
                self.log_activity(session, "session_verification", message, session.get("targets") or [], event_data)
                self._mark_dirty("sessions")
            else:
                event_data["target_session_id"] = sid
                tx.append_event({
                    "event_id": uuid.uuid4().hex[:12],
                    "timestamp": now_iso,
                    "type": "session_verification",
                    "message": message,
                    "session_id": None,
                    "mode": "standalone",
                    "targets": session.get("targets") or [],
                    "subjects": sorted({
                        self.index[target][0]["id"]
                        for target in (session.get("targets") or []) if target in self.index
                    }),
                    "data": event_data,
                })
            verification_targets = list(session.get("targets") or [])
            finding_ids_for_run = [row.get("finding_id") for row in all_findings if row.get("finding_id")]
            if status in {"automated_failed", "failed", "rejected"}:
                health_status = "rejected" if status == "rejected" else "failed"
                severity = "high" if health_status == "rejected" or not automated_passed or open_blocking else "medium"
                self.log_health_event(
                    "verification_failure",
                    f"Verification failure ({status}): {verification_id}",
                    verification_targets,
                    health_data(
                        "verification_failure",
                        severity=severity,
                        status=health_status,
                        origin="verify_session",
                        dedupe_key=f"verification_failure:{verification_id}",
                        links={
                            "sessions": [sid],
                            "targets": verification_targets,
                            "verification_ids": [verification_id],
                            "finding_ids": finding_ids_for_run,
                            "content_ids": quarantined_ids,
                        },
                        verification_id=verification_id,
                        session_id=sid,
                        verification_status=status,
                        reviewer_decision=decision,
                        failed_checks=[check["id"] for check in checks if not check.get("passed")],
                        open_findings=open_summary,
                    ),
                    timestamp=now_iso,
                )
            if decision == "reject" or open_blocking > 0 or quarantined_ids:
                self.log_health_event(
                    "claim_or_content_rejected",
                    f"Claim/content rejected by verification {verification_id}",
                    verification_targets,
                    health_data(
                        "claim_or_content_rejected",
                        severity="high" if decision == "reject" or open_blocking > 0 else "medium",
                        status="quarantined" if quarantined_ids else "rejected",
                        origin="verify_session",
                        dedupe_key=f"claim_or_content_rejected:verification:{verification_id}",
                        links={
                            "sessions": [sid],
                            "targets": verification_targets,
                            "verification_ids": [verification_id],
                            "finding_ids": finding_ids_for_run,
                            "content_ids": quarantined_ids,
                        },
                        reason=(
                            f"verification decision {decision} with {open_blocking} open blocking finding(s)"
                            if decision else "quarantined by verification"
                        ),
                        verification_id=verification_id,
                        session_id=sid,
                        content_ids=quarantined_ids,
                    ),
                    timestamp=now_iso,
                )
            self._mark_dirty("activity")
            self._mark_dirty("cards")
            self._mark_dirty("glossaries")
            return record

        return self._mutate("verify_session", operation, request_id=request_id)

    def verification_history(self, session_id: str | None = None) -> list[dict]:
        return self._repo().list_verification_runs(session_id)

    def findings(self, *, session_id: str | None = None, status: str | None = None,
                 severity: str | None = None) -> list[dict]:
        return self._repo().list_findings(session_id=session_id, status=status, severity=severity)

    # -- finish gate ----------------------------------------------------
    def _finish_verification_state(self, session: dict, *, interrupted: bool,
                                   override: bool = False, override_reason: str | None = None,
                                   maintainer: str | None = None) -> dict:
        if interrupted:
            if override or override_reason or maintainer:
                raise ValueError("maintainer override is not used with interrupted finish")
            return {
                "status": "skipped_interrupted",
                "verified": False,
                "verification_id": None,
                "skipped": True,
            }
        override_requested = bool(override or override_reason or maintainer)
        if override_requested:
            if not override:
                raise ValueError("maintainer override requires explicit --override")
            reason = _clean_text(override_reason, "override_reason")
            identity = _clean_text(maintainer, "maintainer")
            tx = self._active_tx
            now = now_utc()
            now_iso = iso(now)
            checks = self._compute_verification_checks(session)
            automated_passed = all(check["passed"] for check in checks)
            open_rows = tx.list_findings(session_id=session["id"], status="open")
            open_counts = Counter(row["severity"] for row in open_rows)
            open_summary = {
                severity: int(open_counts.get(severity, 0)) for severity in FINDING_SEVERITIES
            }
            previous = tx.latest_verification_run(session["id"])
            verification_id = f"ver-{uuid.uuid4().hex[:12]}"
            record = {
                "schema_version": VERIFICATION_SCHEMA_VERSION,
                "verification_id": verification_id,
                "session_id": session["id"],
                "created_at": now_iso,
                "status": "overridden",
                "verified": False,
                "automated_passed": automated_passed,
                "automated_checks": checks,
                "reviewer_identity": identity,
                "reviewer_kind": "maintainer_override",
                "reviewer_decision": None,
                "reviewer_meta": {"maintainer": identity, "override_intent": "maintainer_override"},
                "review_received_at": None,
                "open_findings": open_summary,
                "findings": tx.list_findings(session_id=session["id"]),
                "subject_fingerprint": self._subject_fingerprint(session),
                "content_approved": [],
                "content_quarantined": [],
                "override": True,
                "override_reason": reason,
                "override_maintainer": identity,
                "override_at": now_iso,
                "previous_verification_id": previous.get("verification_id") if previous else None,
                "previous_status": previous.get("status") if previous else None,
            }
            tx.save_verification_run(record)
            self.log_activity(
                session, "verification_override",
                f"Maintainer override by {identity}: {reason}",
                session.get("targets") or [],
                {
                    "verification_id": verification_id,
                    "maintainer": identity,
                    "reason": reason,
                    "override_intent": "maintainer_override",
                    "previous_verification_id": record["previous_verification_id"],
                    "previous_status": record["previous_status"],
                    "open_findings": open_summary,
                    "verified": False,
                },
            )
            override_targets = list(session.get("targets") or [])
            self.log_health_event(
                "assessment_override",
                f"Maintainer override applied: {identity}",
                override_targets,
                health_data(
                    "assessment_override",
                    severity="high",
                    status="recorded",
                    origin="finish_override",
                    dedupe_key=f"assessment_override:{verification_id}",
                    links={
                        "sessions": [session["id"]],
                        "targets": override_targets,
                        "verification_ids": [verification_id],
                        "finding_ids": [row.get("finding_id") for row in open_rows if row.get("finding_id")],
                    },
                    maintainer=identity,
                    reason=reason,
                    override_intent="maintainer_override",
                    verification_id=verification_id,
                    session_id=session["id"],
                    previous_verification_id=record["previous_verification_id"],
                    open_findings=open_summary,
                ),
                timestamp=now_iso,
            )
            self._mark_dirty("activity")
            return {
                "status": "overridden",
                "verified": False,
                "verification_id": verification_id,
                "override": {
                    "maintainer": identity,
                    "reason": reason,
                    "at": now_iso,
                    "intent": "maintainer_override",
                },
                "open_findings": open_summary,
            }

        tx = self._active_tx
        latest = tx.latest_verification_run(session["id"])
        if latest is None:
            raise ValueError(
                "normal finish requires verification: run verify-session with an independent reviewer result first"
            )
        current_fingerprint = self._subject_fingerprint(session)
        if latest.get("subject_fingerprint") != current_fingerprint:
            raise ValueError(
                "session content changed after verification; re-run verify-session before normal finish"
            )
        blocking = set(verification_policy(self.policy).get("blocking_severities") or ["high"])
        open_rows = tx.list_findings(session_id=session["id"], status="open")
        blocking_rows = [row for row in open_rows if row.get("severity") in blocking]
        if blocking_rows:
            summary = "; ".join(
                f"{row['finding_id']} [{row['severity']}] {row['summary']}" for row in blocking_rows[:5]
            )
            raise ValueError(
                "cannot finish with unresolved high-severity verification finding(s): " + summary
            )
        if latest.get("status") != "verified" or not latest.get("verified"):
            failed = [
                check.get("id") for check in (latest.get("automated_checks") or [])
                if isinstance(check, dict) and not check.get("passed")
            ]
            suffix = f" (failed automated check(s): {', '.join(failed)})" if failed else ""
            raise ValueError(
                f"latest verification for this session is {latest.get('status')!r}, not verified{suffix}; "
                "resolve findings / pacing violations or submit an approving independent reviewer result "
                "(verify-session --reviewer-file) before normal finish"
            )
        pacing_violations = evaluate_pacing_violations(self, session)
        if pacing_violations:
            summary = "; ".join(
                violation.get("detail", "") for violation in pacing_violations[:5]
            )
            raise ValueError(
                "cannot finish with unresolved pacing violations (re-run verify-session after resolving): "
                + summary
            )
        return {
            "status": "verified",
            "verified": True,
            "verification_id": latest.get("verification_id"),
            "automated_passed": bool(latest.get("automated_passed")),
            "reviewer_identity": latest.get("reviewer_identity"),
            "reviewer_decision": latest.get("reviewer_decision"),
            "recorded_at": latest.get("review_received_at") or latest.get("created_at"),
            "open_findings": {
                severity: int((Counter(row["severity"] for row in open_rows)).get(severity, 0))
                for severity in FINDING_SEVERITIES
            },
        }

    # -- correction propagation -----------------------------------------
    def correction(self, reason: str, *, content_ids=None, targets=None, paths=None,
                   terms=None, evidence_ids=None, packs=None, actor: str = "maintainer",
                   request_id: str | None = None) -> dict:
        reason_text = _clean_text(reason, "reason")
        actor_text = _clean_text(actor, "actor") or "maintainer"
        content_ids = _normalize_list(content_ids)
        target_names = _normalize_list(targets)
        path_names = _normalize_list(paths)
        term_names = _normalize_list(terms)
        evidence_names = _normalize_list(evidence_ids)
        pack_names = _normalize_list(packs)
        if not any((content_ids, target_names, path_names, term_names, evidence_names, pack_names)):
            raise ValueError(
                "a correction requires at least one selector: --target, --content-id, --path, --term, --evidence-id, or --pack"
            )

        def operation():
            tx = self._active_tx
            now = now_utc()
            now_iso = iso(now)
            correction_id = f"cor-{uuid.uuid4().hex[:12]}"
            all_items = tx.list_content_items()
            items_by_id = {item["content_id"]: item for item in all_items}
            selected_ids: set[str] = set()
            explicit_targets: set[str] = set()
            resolved_pack_ids: list[str] = []
            selected_pack_ids: set[str] = set()
            for pack_name in pack_names:
                pack_id = self._pack_resolve_id(pack_name)
                if tx.get_knowledge_pack(pack_id) is None:
                    raise ValueError(f"unknown knowledge pack {pack_name!r}")
                if pack_id not in resolved_pack_ids:
                    resolved_pack_ids.append(pack_id)
                selected_pack_ids.add(pack_id)
            # Resolve reverse dependency closure among pack revisions so a pack
            # correction also identifies dependent packs/topics and their content.
            changed = True
            while changed:
                changed = False
                for revision in tx.list_knowledge_pack_revisions():
                    if revision.get("status") not in {"active", "reviewed"}:
                        continue
                    if revision["pack_id"] in selected_pack_ids:
                        continue
                    for dependency in revision.get("dependencies") or []:
                        if not isinstance(dependency, dict):
                            continue
                        dep_pack = dependency.get("pack_id") or dependency.get("target")
                        if dep_pack in selected_pack_ids:
                            selected_pack_ids.add(revision["pack_id"])
                            if revision["pack_id"] not in resolved_pack_ids:
                                resolved_pack_ids.append(revision["pack_id"])
                            changed = True
                            break
            for pack_id in sorted(selected_pack_ids):
                pack_record = self._pack_get_record(pack_id)
                pack_target = (pack_record or {}).get("target") or pack_id
                if pack_target in self.index:
                    explicit_targets.add(pack_target)
                # Correction invalidates active/reviewed pack revisions too
                # (automatic propagation may have already marked them stale).
                for candidate in tx.list_knowledge_pack_revisions(pack_id=pack_id):
                    if candidate.get("status") not in {"active", "reviewed"}:
                        continue
                    updated_pack_revision = dict(candidate)
                    updated_pack_revision["status"] = "stale"
                    updated_pack_revision["stale_at"] = now_iso
                    updated_pack_revision["stale_reason"] = reason_text
                    updated_pack_revision["status_reason"] = reason_text
                    tx.save_knowledge_pack_revision(updated_pack_revision)
                    pack_row = tx.get_knowledge_pack(pack_id)
                    if pack_row is not None:
                        pack_row = dict(pack_row)
                        if pack_row.get("active_revision") == candidate["revision"]:
                            pack_row["active_revision"] = None
                        pack_row["status"] = "stale"
                        pack_row["updated_at"] = now_iso
                        tx.save_knowledge_pack(pack_row)
                    tx.append_event({
                        "event_id": uuid.uuid4().hex[:12],
                        "timestamp": now_iso,
                        "type": "knowledge_pack_stale",
                        "message": (
                            f"Knowledge pack {pack_id} r{candidate['revision']} marked stale by correction: "
                            f"{reason_text}"
                        ),
                        "session_id": None,
                        "mode": "standalone",
                        "targets": [pack_target] if pack_target in self.index else [],
                        "subjects": [self.index[pack_target][0]["id"]] if pack_target in self.index else [],
                        "data": {
                            "pack_id": pack_id,
                            "target": pack_target,
                            "revision": candidate["revision"],
                            "reason": reason_text,
                            "correction_id": correction_id,
                            "stale_at": now_iso,
                        },
                    })
            for target in target_names:
                self.require_targets([target])
                explicit_targets.add(target)
            for content_id in content_ids:
                if content_id not in items_by_id:
                    raise ValueError(f"unknown content item {content_id!r}")
                selected_ids.add(content_id)
            for path in path_names:
                matches = [
                    item for item in all_items
                    if item.get("path") == path or item["content_id"] == f"artifact:{path}"
                ]
                if not matches:
                    raise ValueError(f"no content item matches path {path!r}")
                selected_ids.update(item["content_id"] for item in matches)
            for raw_term in term_names:
                if ":" in raw_term:
                    subject, term = raw_term.split(":", 1)
                    matches = [
                        item for item in all_items
                        if item.get("content_type") == "glossary_term"
                        and (item.get("data") or {}).get("subject") == subject.strip()
                        and str((item.get("data") or {}).get("term", "")).strip().casefold()
                        == term.strip().casefold()
                    ]
                else:
                    matches = [
                        item for item in all_items
                        if item.get("content_type") == "glossary_term"
                        and str((item.get("data") or {}).get("term", "")).strip().casefold()
                        == raw_term.strip().casefold()
                    ]
                if not matches:
                    raise ValueError(f"no glossary term matches {raw_term!r}")
                selected_ids.update(item["content_id"] for item in matches)
            selected_evidence = set(evidence_names)
            if selected_evidence:
                known_evidence = set()
                for target, entry in (self.progress.get("subtopics") or {}).items():
                    for position, item in enumerate(entry.get("history") or []):
                        if isinstance(item, dict):
                            if item.get("evidence_id"):
                                known_evidence.add(str(item["evidence_id"]))
                            known_evidence.add(f"legacy:{target}:{position}")
                unknown_evidence = sorted(selected_evidence - known_evidence)
                if unknown_evidence:
                    raise ValueError(
                        f"unknown evidence id(s): {', '.join(unknown_evidence)}"
                    )

            # Resolve dependency closure: explicit content, linked cards/terms,
            # and all durable content for selected targets.
            content_targets = set(explicit_targets)
            for content_id in selected_ids:
                item = items_by_id[content_id]
                target = item.get("target")
                if target in self.index:
                    content_targets.add(target)
                data = item.get("data") or {}
                if item.get("content_type") == "glossary_term":
                    for used in data.get("used_in") or []:
                        if used in self.index:
                            content_targets.add(used)

            expanded_ids: set[str] = set(selected_ids)
            changed = True
            while changed:
                changed = False
                for item in all_items:
                    if item["content_id"] in expanded_ids:
                        continue
                    include = item.get("target") in content_targets
                    if not include and item.get("content_type") == "glossary_term":
                        used_in = (item.get("data") or {}).get("used_in") or []
                        include = any(target in content_targets for target in used_in)
                    if include:
                        expanded_ids.add(item["content_id"])
                        changed = True
                # Linked card/glossary dependency edges.
                for content_id in list(expanded_ids):
                    item = items_by_id[content_id]
                    data = item.get("data") or {}
                    if item.get("content_type") == "glossary_term" and data.get("card_id"):
                        linked = f"card:{data['card_id']}"
                        if linked in items_by_id and linked not in expanded_ids:
                            expanded_ids.add(linked)
                            changed = True
                    if item.get("content_type") == "flashcard":
                        card_id = data.get("card_id") or (
                            content_id.split(":", 1)[1] if content_id.startswith("card:") else None
                        )
                        for other in all_items:
                            if other.get("content_type") != "glossary_term":
                                continue
                            if (other.get("data") or {}).get("card_id") == card_id and other["content_id"] not in expanded_ids:
                                expanded_ids.add(other["content_id"])
                                changed = True
                if content_targets:
                    for item in all_items:
                        if item.get("target") in content_targets and item["content_id"] not in expanded_ids:
                            expanded_ids.add(item["content_id"])
                            changed = True

            progress = self.progress
            events = tx.list_events()
            sessions = tx.list_sessions()
            session_modes = {
                item.get("id"): item.get("mode") or "learn"
                for item in sessions if item.get("id")
            }
            affected_assessments = []
            before_assessments = []
            stale_content_ids = sorted(expanded_ids)
            affected_targets_all = set(content_targets) | {
                items_by_id[item_id].get("target")
                for item_id in expanded_ids
                if items_by_id[item_id].get("target") in self.index
            }
            evidence_targets = set(content_targets)
            if selected_evidence and not evidence_targets:
                # Evidence-only corrections locate their subtopics directly.
                for target, entry in (progress.get("subtopics") or {}).items():
                    for position, item in enumerate(entry.get("history") or []):
                        if not isinstance(item, dict):
                            continue
                        identifier = str(item.get("evidence_id") or f"legacy:{target}:{position}")
                        if identifier in selected_evidence:
                            evidence_targets.add(target)
            affected_targets_all |= evidence_targets
            review_schedule = []
            before_review_schedule = {}
            before_content = []
            affected_sessions: set[str] = set()
            changed_subtopics: list[str] = []
            for target in sorted(affected_targets_all):
                entry = (progress.get("subtopics") or {}).get(target)
                if not isinstance(entry, dict):
                    continue
                before_metrics = {
                    "mastery": entry.get("mastery"),
                    "confidence": entry.get("confidence"),
                    "assessments": entry.get("assessments"),
                    "next_review_at": entry.get("next_review_at"),
                    "recall_streak": entry.get("recall_streak"),
                    "flagged_for_reevaluation": entry.get("flagged_for_reevaluation", False),
                    "stale_evidence_count": entry.get("stale_evidence_count", 0),
                }
                history = entry.get("history") or []
                changed = False
                new_history = []
                for position, item in enumerate(history):
                    if not isinstance(item, dict):
                        new_history.append(item)
                        continue
                    identifier = str(item.get("evidence_id") or f"legacy:{target}:{position}")
                    should_mark = (
                        target in content_targets
                        or identifier in selected_evidence
                        or str(item.get("raw_event_id") or "") in selected_evidence
                    )
                    if should_mark:
                        before_assessments.append({
                            "subtopic_id": target,
                            "position": position,
                            "record": json.loads(json.dumps(item)),
                        })
                        updated_item = dict(item)
                        updated_item["stale"] = True
                        updated_item["stale_by_correction"] = correction_id
                        updated_item["stale_reason"] = reason_text
                        updated_item["stale_at"] = now_iso
                        updated_item["needs_reevaluation"] = True
                        new_history.append(updated_item)
                        changed = True
                        affected_assessments.append({
                            "subtopic_id": target,
                            "position": position,
                            "evidence_id": item.get("evidence_id") or f"legacy:{target}:{position}",
                            "raw_event_id": item.get("raw_event_id"),
                            "session_id": item.get("session_id"),
                            "timestamp": item.get("timestamp"),
                            "score": item.get("score"),
                            "kind": item.get("kind"),
                            "context": item.get("context"),
                            "concept": item.get("concept"),
                            "stale": True,
                            "needs_reevaluation": True,
                            "stale_by_correction": correction_id,
                        })
                        if item.get("session_id"):
                            affected_sessions.add(item["session_id"])
                    else:
                        new_history.append(item)
                if not changed:
                    continue
                entry["history"] = new_history
                changed_subtopics.append(target)
                before_review_schedule[target] = before_metrics
                normalized_by_subtopic, _stats = build_evidence_records(
                    progress, events, sessions, self.policy
                )
                records = normalized_by_subtopic.get(target, [])
                computed = recompute_entry_metrics(entry, records, self.policy, session_modes)
                if computed is not None:
                    entry.update(computed)
                stale_count = int(entry.get("stale_evidence_count", 0) or 0)
                entry["flagged_for_reevaluation"] = stale_count > 0
                if stale_count > 0:
                    entry["last_correction_id"] = correction_id
                    entry["last_stale_at"] = now_iso
                    entry["next_review_at"] = now_iso
                    entry["recall_streak"] = 0
                for subtopic_id, target_records in normalized_by_subtopic.items():
                    if subtopic_id in changed_subtopics or subtopic_id == target:
                        tx.save_assessment_evidence(subtopic_id, target_records)
                review_schedule.append({
                    "subtopic_id": target,
                    "before": before_metrics,
                    "after": {
                        "mastery": entry.get("mastery"),
                        "confidence": entry.get("confidence"),
                        "assessments": entry.get("assessments"),
                        "next_review_at": entry.get("next_review_at"),
                        "recall_streak": entry.get("recall_streak"),
                        "flagged_for_reevaluation": entry.get("flagged_for_reevaluation", False),
                        "stale_evidence_count": entry.get("stale_evidence_count", 0),
                        "last_correction_id": entry.get("last_correction_id"),
                    },
                    "repair": "marked evidence stale, recomputed metrics, scheduled immediate re-evaluation",
                })
            if changed_subtopics:
                self.save_progress()

            affected_content = []
            for content_id in stale_content_ids:
                item = dict(items_by_id[content_id])
                before_content.append({
                    "content_id": content_id,
                    "previous_status": item.get("status"),
                    "quarantined_reason": item.get("quarantined_reason"),
                    "stale_reason": item.get("stale_reason"),
                })
                item["status"] = "stale"
                item["stale_reason"] = reason_text
                item["stale_at"] = now_iso
                item["stale_by_correction"] = correction_id
                item["updated_at"] = now_iso
                tx.save_content_item(item)
                if item.get("session_id"):
                    affected_sessions.add(item["session_id"])
                affected_content.append({
                    "content_id": content_id,
                    "content_type": item.get("content_type"),
                    "target": item.get("target"),
                    "path": item.get("path"),
                    "session_id": item.get("session_id"),
                    "previous_status": next(
                        (entry["previous_status"] for entry in before_content if entry["content_id"] == content_id),
                        None,
                    ),
                    "new_status": "stale",
                    "stale_reason": reason_text,
                })

            scope = {
                "content_ids": content_ids,
                "targets": sorted(explicit_targets),
                "paths": path_names,
                "terms": term_names,
                "evidence_ids": evidence_names,
                "pack_ids": resolved_pack_ids,
            }
            record = {
                "schema_version": 1,
                "correction_id": correction_id,
                "created_at": now_iso,
                "actor": actor_text,
                "reason": reason_text,
                "scope": scope,
                "pack_ids": resolved_pack_ids,
                "affected_targets": sorted(affected_targets_all),
                "affected_content": affected_content,
                "stale_content_ids": stale_content_ids,
                "affected_assessments": affected_assessments,
                "affected_evidence_ids": sorted({
                    item["evidence_id"] for item in affected_assessments
                } | selected_evidence),
                "affected_sessions": sorted(affected_sessions),
                "review_schedule": review_schedule,
                "before": {
                    "content": before_content,
                    "assessments": before_assessments,
                    "review_schedule": before_review_schedule,
                },
                "summary": {
                    "content_count": len(affected_content),
                    "assessment_count": len(affected_assessments),
                    "stale_content_count": len(stale_content_ids),
                    "stale_assessment_count": len(affected_assessments),
                    "target_count": len(affected_targets_all),
                    "session_count": len(affected_sessions),
                    "preserved_sessions": True,
                    "preserved_original_history": True,
                },
            }
            tx.save_correction(record)
            correction_event_id = uuid.uuid4().hex[:12]
            tx.append_event({
                "event_id": correction_event_id,
                "timestamp": now_iso,
                "type": "correction",
                "message": f"Correction recorded: {reason_text}",
                "session_id": None,
                "mode": "standalone",
                "targets": [target for target in record["affected_targets"] if target in self.index],
                "subjects": sorted({
                    self.index[target][0]["id"]
                    for target in record["affected_targets"] if target in self.index
                }),
                "data": {
                    "correction_id": correction_id,
                    "reason": reason_text,
                    "actor": actor_text,
                    "affected_targets": record["affected_targets"],
                    "stale_content_ids": stale_content_ids,
                    "stale_assessment_count": len(affected_assessments),
                    "affected_sessions": record["affected_sessions"],
                    "pack_ids": resolved_pack_ids,
                    "review_schedule": review_schedule,
                },
            })
            health_targets = [
                target for target in record["affected_targets"] if target in self.index
            ]
            health_sessions = [
                session_id for session_id in record["affected_sessions"]
                if tx.get_session(session_id) is not None
            ]
            health_sources = sorted({
                source_id
                for content_id in stale_content_ids
                for source_id in (items_by_id.get(content_id, {}).get("sources") or [])
                if tx.get_source(source_id) is not None
            })
            self.log_health_event(
                "technical_correction",
                f"Technical correction recorded: {reason_text[:200]}",
                health_targets,
                health_data(
                    "technical_correction",
                    severity="medium",
                    status="recorded",
                    origin="correction",
                    dedupe_key=f"technical_correction:{correction_id}",
                    links={
                        "sessions": health_sessions,
                        "targets": health_targets,
                        "content_ids": stale_content_ids,
                        "correction_ids": [correction_id],
                        "pack_ids": [pack_id for pack_id in resolved_pack_ids if tx.get_knowledge_pack(pack_id) is not None],
                        "source_ids": health_sources,
                        "event_ids": [correction_event_id],
                    },
                    correction_id=correction_id,
                    reason=reason_text[:500],
                    actor=actor_text,
                    stale_content_count=len(affected_content),
                    affected_assessment_count=len(affected_assessments),
                    affected_session_count=len(health_sessions),
                ),
                timestamp=now_iso,
            )
            self._mark_dirty("progress")
            self._mark_dirty("activity")
            self._mark_dirty("cards")
            self._mark_dirty("glossaries")
            self._mark_dirty("sessions")
            return record

        return self._mutate("correction", operation, request_id=request_id)

    def verification_summary(self, record: dict) -> str:
        lines = [
            f"Verification {record.get('verification_id')} for session {record.get('session_id')}: "
            f"{record.get('status')} (verified={bool(record.get('verified'))}, "
            f"automated_passed={bool(record.get('automated_passed'))})"
        ]
        reviewer = record.get("reviewer_identity")
        if reviewer:
            lines.append(
                f"Reviewer: {reviewer} ({record.get('reviewer_kind')}) | decision: "
                f"{record.get('reviewer_decision')}"
            )
        open_counts = record.get("open_findings") or {}
        if any(open_counts.values()):
            lines.append(
                "Open findings: " + ", ".join(
                    f"{severity} {count}" for severity, count in open_counts.items() if count
                )
            )
        for check in record.get("automated_checks") or []:
            status = "PASS" if check.get("passed") else "FAIL"
            lines.append(f"  [{status}] {check.get('id')}: {check.get('title')}")
            for detail in check.get("details") or []:
                lines.append(f"      - {detail}")
        for finding in record.get("findings") or []:
            lines.append(
                f"  Finding {finding.get('finding_id')} [{finding.get('severity')}/{finding.get('status')}] "
                f"by {finding.get('reviewer')}: {finding.get('summary')} "
                f"(affected: {', '.join(finding.get('affected_artifacts') or []) or 'none'})"
            )
        if record.get("override"):
            lines.append(
                f"Maintainer override by {record.get('override_maintainer')}: {record.get('override_reason')}"
            )
        return "\n".join(lines)

    # -- validation -----------------------------------------------------
    def validate_verification(self) -> list[str]:
        errors: list[str] = []
        raw_policy = (self.policy or {}).get("verification")
        if raw_policy is not None and not isinstance(raw_policy, dict):
            errors.append("policy.verification must be an object")
        cfg = verification_policy(self.policy)
        if not isinstance(cfg.get("require_independent_review"), bool):
            errors.append("policy.verification.require_independent_review must be a boolean")
        blocking = cfg.get("blocking_severities")
        if (
            not isinstance(blocking, list)
            or not blocking
            or any(item not in FINDING_SEVERITIES for item in blocking)
        ):
            errors.append(
                "policy.verification.blocking_severities must be a non-empty list of finding severities"
            )
        if cfg.get("legacy_content_default_status") not in {"draft", "quarantined"}:
            errors.append(
                "policy.verification.legacy_content_default_status must be draft or quarantined"
            )
        review_days = cfg.get("misconception_review_days")
        if (
            not isinstance(review_days, (int, float))
            or isinstance(review_days, bool)
            or review_days <= 0
        ):
            errors.append("policy.verification.misconception_review_days must be positive")
        for key, expected in (
            ("review_result_schema_version", REVIEW_RESULT_SCHEMA_VERSION),
            ("artifact_evidence_schema_version", ARTIFACT_EVIDENCE_SCHEMA_VERSION),
            ("review_packet_schema_version", 1),
        ):
            if cfg.get(key) != expected:
                errors.append(f"policy.verification.{key} must be {expected}")
        repo = self._repo()
        items = repo.list_content_items()
        item_ids = set()
        for item in items:
            content_id = item.get("content_id")
            if content_id in item_ids:
                errors.append(f"content item {content_id}: duplicate id")
            item_ids.add(content_id)
            if item.get("status") not in CONTENT_STATUSES:
                errors.append(f"content item {content_id}: invalid status {item.get('status')!r}")
            if item.get("content_type") not in CONTENT_TYPES:
                errors.append(f"content item {content_id}: invalid content_type {item.get('content_type')!r}")
            if item.get("target") not in getattr(self, "index", {}):
                errors.append(f"content item {content_id}: unknown target {item.get('target')!r}")
            if item.get("session_id"):
                known_sessions = {session["id"] for session in repo.list_sessions()}
                if item["session_id"] not in known_sessions:
                    errors.append(
                        f"content item {content_id}: unknown session_id {item['session_id']!r}"
                    )
            if item.get("status") == "stale" and not item.get("stale_by_correction"):
                errors.append(f"content item {content_id}: stale content requires stale_by_correction")
            if item.get("status") == "approved" and not item.get("review_identity"):
                errors.append(f"content item {content_id}: approved content requires review identity")
            data = item.get("data") or {}
            binding = data.get("knowledge_pack") if isinstance(data.get("knowledge_pack"), dict) else None
            expected_pack = (
                binding.get("pack_id") if binding else None,
                binding.get("revision") if binding else None,
                binding.get("digest") if binding else None,
            )
            actual_pack = (
                item.get("pack_id"),
                item.get("pack_revision"),
                item.get("pack_digest"),
            )
            if actual_pack != expected_pack:
                errors.append(
                    f"content item {content_id}: normalized knowledge-pack provenance disagrees with payload"
                )
        verification_ids = set()
        for run in repo.list_verification_runs():
            verification_id = run.get("verification_id")
            if not verification_id:
                errors.append("verification run missing verification_id")
            if verification_id in verification_ids:
                errors.append(f"verification run {verification_id}: duplicate id")
            verification_ids.add(verification_id)
            if run.get("status") not in {
                "verified", "pending_review", "automated_failed", "failed", "rejected", "overridden"
            }:
                errors.append(f"verification run {verification_id}: invalid status {run.get('status')!r}")
            if run.get("override") and not (
                run.get("override_reason") and run.get("override_maintainer") and run.get("override_at")
            ):
                errors.append(f"verification run {verification_id}: override missing audit fields")
            if run.get("override") and run.get("verified"):
                errors.append(f"verification run {verification_id}: override must not mark content verified")
        # Verify normalized verification rows agree with their JSON payloads.
        with self.store._read_connection() as raw:
            for row in raw.conn.execute("SELECT * FROM verification_runs ORDER BY rowid").fetchall():
                try:
                    payload = json.loads(row["data"])
                except (TypeError, json.JSONDecodeError):
                    payload = None
                if (
                    not isinstance(payload, dict)
                    or payload.get("verification_id") != row["verification_id"]
                    or payload.get("session_id") != row["session_id"]
                    or payload.get("status") != row["status"]
                    or bool(payload.get("verified")) != bool(row["verified"])
                    or bool(payload.get("override")) != bool(row["override"])
                    or payload.get("override_reason") != row["override_reason"]
                    or payload.get("override_maintainer") != row["override_maintainer"]
                    or payload.get("override_at") != row["override_at"]
                ):
                    errors.append(
                        f"verification run {row['verification_id']}: normalized row disagrees with payload"
                    )
                if row["override"]:
                    if not (
                        row["override_reason"]
                        and row["override_maintainer"]
                        and row["override_at"]
                    ):
                        errors.append(
                            f"verification run {row['verification_id']}: override missing audit fields"
                        )
                    if row["verified"]:
                        errors.append(
                            f"verification run {row['verification_id']}: override must not mark content verified"
                        )
            try:
                for row in raw.conn.execute("SELECT * FROM corrections ORDER BY rowid").fetchall():
                    try:
                        payload = json.loads(row["data"])
                    except (TypeError, json.JSONDecodeError):
                        payload = None
                    if (
                        not isinstance(payload, dict)
                        or payload.get("correction_id") != row["correction_id"]
                        or payload.get("created_at") != row["created_at"]
                        or payload.get("actor") != row["actor"]
                        or payload.get("reason") != row["reason"]
                        or json.loads(row["affected_targets_json"]) != payload.get("affected_targets")
                    ):
                        errors.append(
                            f"correction {row['correction_id']}: normalized row disagrees with payload"
                        )
                for row in raw.conn.execute("SELECT * FROM misconceptions ORDER BY misconception_id").fetchall():
                    try:
                        payload = json.loads(row["data"])
                    except (TypeError, json.JSONDecodeError):
                        payload = None
                    if (
                        not isinstance(payload, dict)
                        or payload.get("misconception_id") != row["misconception_id"]
                        or payload.get("target") != row["target"]
                        or payload.get("status") != row["status"]
                        or payload.get("text") != row["text"]
                    ):
                        errors.append(
                            f"misconception {row['misconception_id']}: normalized row disagrees with payload"
                        )
            except sqlite3.Error:
                errors.append("verification/correction/misconception tables are unavailable")
            for row in raw.conn.execute("SELECT * FROM verification_findings ORDER BY finding_id").fetchall():
                try:
                    payload = json.loads(row["data"])
                    affected = json.loads(row["affected_artifacts_json"])
                except (TypeError, json.JSONDecodeError):
                    payload = None
                    affected = None
                if (
                    not isinstance(payload, dict)
                    or not isinstance(affected, list)
                    or payload.get("finding_id") != row["finding_id"]
                    or payload.get("session_id") != row["session_id"]
                    or payload.get("severity") != row["severity"]
                    or payload.get("status") != row["status"]
                    or payload.get("reviewer") != row["reviewer_identity"]
                    or payload.get("resolution") != row["resolution"]
                    or payload.get("resolved_at") != row["resolved_at"]
                    or payload.get("affected_artifacts") != affected
                ):
                    errors.append(
                        f"verification finding {row['finding_id']}: normalized row disagrees with payload"
                    )
        finding_ids = set()
        for finding in repo.list_findings():
            finding_id = finding.get("finding_id")
            if not finding_id:
                errors.append("verification finding missing finding_id")
            if finding_id in finding_ids:
                errors.append(f"verification finding {finding_id}: duplicate id")
            finding_ids.add(finding_id)
            if finding.get("severity") not in FINDING_SEVERITIES:
                errors.append(f"verification finding {finding_id}: invalid severity")
            if finding.get("status") not in FINDING_STATUSES:
                errors.append(f"verification finding {finding_id}: invalid status")
            if not finding.get("reviewer"):
                errors.append(f"verification finding {finding_id}: missing reviewer identity")
            if not finding.get("created_at"):
                errors.append(f"verification finding {finding_id}: missing created_at")
            if finding.get("status") == "resolved":
                if not finding.get("resolved_at") or not finding.get("resolution"):
                    errors.append(
                        f"verification finding {finding_id}: resolved finding requires resolution and resolved_at"
                    )
            elif finding.get("resolved_at"):
                errors.append(f"verification finding {finding_id}: open finding cannot have resolved_at")
        for correction in repo.list_corrections():
            correction_id = correction.get("correction_id")
            if not correction_id:
                errors.append("correction missing correction_id")
            if not correction.get("reason"):
                errors.append(f"correction {correction_id}: missing reason")
            for content_id in correction.get("stale_content_ids") or []:
                if content_id not in item_ids:
                    errors.append(
                        f"correction {correction_id}: references missing content item {content_id}"
                    )
        for item in repo.list_misconceptions():
            if item.get("status") not in {"open", "resolved"}:
                errors.append(f"misconception {item.get('misconception_id')}: invalid status")
            if item.get("target") not in getattr(self, "index", {}):
                errors.append(
                    f"misconception {item.get('misconception_id')}: unknown target {item.get('target')!r}"
                )
        return errors
