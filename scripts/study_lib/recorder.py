"""Session lifecycle recorder and non-assessment activity commands."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from pathlib import Path

from .common import MODES, active_seconds, atomic_text, blank_progress, iso, now_utc, parse_time
from .evidence import initial_review_interval
from .health import health_data
from .pacing import (
    build_session_pacing,
    check_instruction_guard,
    is_paced_session,
    pacing_guard_action,
    maybe_record_overrun,
    build_pacing_status,
)


class _ReuseExistingSession(Exception):
    def __init__(self, session: dict):
        super().__init__("reuse existing active session")
        self.session = session


class RecorderMixin:
    def start(self, mode: str, targets: list[str], request_id: str | None = None,
              depth: str | None = None) -> dict:
        def operation():
            if hasattr(self, "_sync_config_from_store"):
                self._sync_config_from_store()
            if mode not in MODES:
                raise ValueError(f"mode must be one of {sorted(MODES)}")
            if mode != "learn" and depth is not None:
                raise ValueError("depth is only valid for learn sessions")
            self.require_targets(targets)
            clean_targets = list(dict.fromkeys(targets))
            existing = self.current_session()
            if existing:
                if (
                    mode == "learn"
                    and existing.get("status") == "active"
                    and existing.get("mode") == "learn"
                    and set(clean_targets).issubset(set(existing.get("targets", [])))
                    and (
                        depth is None
                        or existing.get("depth") in {None, depth, "mixed"}
                    )
                ):
                    raise _ReuseExistingSession(existing)
                raise ValueError("a session is already active or paused; resume or finish it first")
            preflight_bindings = []
            preflight_records = {}
            knowledge_pack_bindings = {}
            if mode == "learn":
                for target in clean_targets:
                    record = self.validate_preflight_for_start(target, depth=depth)
                    preflight_records[target] = record
                    kp = record.get("knowledge_pack") or {}
                    if not kp.get("trusted") and not self.provisional_instruction_allowed():
                        readiness = self.readiness([target], mode="learn")
                        raise ValueError(self.readiness_block_message(readiness))
                    binding = None
                    if kp.get("trusted") and kp.get("pack_id") and kp.get("revision") is not None:
                        binding = {
                            "pack_id": kp.get("pack_id"),
                            "target": target,
                            "revision": int(kp["revision"]),
                            "digest": kp.get("digest"),
                            "content_digest": kp.get("content_digest"),
                        }
                    knowledge_pack_bindings[target] = binding
                    preflight_bindings.append({
                        "target": target,
                        "preflight_id": record["preflight_id"],
                        "version": record["version"],
                        "schema_version": record["schema_version"],
                        "depth": record["depth"],
                        "effective_depth": record["curriculum"]["depth"]["effective"],
                        "fingerprint": record["fingerprint"],
                        "decision": record["decision"],
                        "knowledge_pack": binding,
                    })
            else:
                if mode in {"revise", "interview"}:
                    readiness = self.readiness(clean_targets, mode=mode)
                    if not readiness["ready"]:
                        raise ValueError(self.readiness_block_message(readiness))
                for target in clean_targets:
                    knowledge_pack_bindings[target] = self.current_pack_binding(target)
            timestamp = iso(now_utc())
            session_id = f"{now_utc():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
            relative = Path("sessions") / f"{now_utc():%Y}" / f"{now_utc():%m}" / f"{session_id}.json"
            session = {
                "schema_version": 1,
                "id": session_id,
                "path": str(relative),
                "mode": mode,
                "owner": mode,
                "targets": clean_targets,
                "status": "active",
                "started_at": timestamp,
                "ended_at": None,
                "closed_at": None,
                "active_seconds": None,
                "segments": [{"started_at": timestamp, "ended_at": None}],
                "events": [],
                "summary": None,
            }
            session["knowledge_packs"] = knowledge_pack_bindings
            session["taught_ledger_scope"] = {
                target: self.taught_ledger(target)["allowed_concepts"]
                for target in clean_targets
            }
            if mode == "learn":
                depths = {item["depth"] for item in preflight_bindings}
                session["preflights"] = preflight_bindings
                session["preflight_ids"] = {
                    item["target"]: item["preflight_id"] for item in preflight_bindings
                }
                session["depth"] = depth if depth is not None else (
                    next(iter(depths)) if len(depths) == 1 else "mixed"
                )
                session["pacing"] = build_session_pacing(
                    self.policy, preflight_records, clean_targets, timestamp,
                )
            self.write_session(session)
            self.set_current_session(session)
            self.log_activity(
                session, "session_start", f"{mode} session started", clean_targets,
                {
                    "taught_ledger_scope": session["taught_ledger_scope"],
                    "knowledge_pack_bindings": knowledge_pack_bindings,
                    **({
                        "pacing": {
                            "paced": True,
                            "phase": session["pacing"]["phase"],
                            "phase_history": session["pacing"]["phase_history"],
                            "budget": session["pacing"]["budget"],
                            "limits": session["pacing"]["limits"],
                            "planned_teaching_cycles": session["pacing"]["planned_teaching_cycles"],
                        }
                    } if mode == "learn" else {}),
                },
            )
            return session

        try:
            return self._mutate("start", operation, request_id=request_id)
        except _ReuseExistingSession as reuse:
            return {**reuse.session, "reused": True}

    def pause(self, request_id: str | None = None) -> dict:
        def operation():
            session = self.current_session()
            if not session or session["status"] != "active":
                raise ValueError("no active session to pause")
            timestamp = iso(now_utc())
            session["segments"][-1]["ended_at"] = timestamp
            session["status"] = "paused"
            self.write_session(session)
            self.log_activity(session, "pause", "Session paused", session["targets"])
            return session

        return self._mutate("pause", operation, request_id=request_id)

    def resume(self, request_id: str | None = None) -> dict:
        def operation():
            session = self.current_session()
            if not session or session["status"] != "paused":
                raise ValueError("no paused session to resume")
            if is_paced_session(session) and session["pacing"].get("phase") == "instruction":
                now = now_utc()
                status = build_pacing_status(self, session, at=now)
                check_instruction_guard(status, "resume instruction")
            session["segments"].append({"started_at": iso(now_utc()), "ended_at": None})
            session["status"] = "active"
            self.write_session(session)
            self.log_activity(session, "resume", "Session resumed", session["targets"])
            return session

        return self._mutate("resume", operation, request_id=request_id)

    def note(self, target: str, text: str, request_id: str | None = None,
             sources: list[str] | None = None) -> dict:
        def operation():
            self.require_targets([target])
            session = self.current_session()
            if not session or session["status"] != "active":
                raise ValueError("notes require an active session")
            subject, topic, subtopic = self.index[target]
            source_list = self.resolve_content_sources(target, sources, session)
            pack_binding = self.content_pack_binding(target, session)
            pacing_meta = pacing_guard_action(self, session, "note", target=target)
            path = self.root / "notes" / subject["id"] / topic["id"] / f"{target}.md"
            if not path.exists():
                source_text = ", ".join(source_list)
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_text(path, f"# {subtopic['title']}\n\nSources: {source_text}\n")
            with path.open("a", encoding="utf-8") as handle:
                handle.write(f"\n## {iso(now_utc())}\n\n{text.strip()}\n\n_Session: {session['id']}_\n")
            event_id = uuid.uuid4().hex[:12]
            content_id = f"note:{event_id}"
            relative = str(path.relative_to(self.root))
            self.log_activity(
                session, "note", text.strip(), [target],
                {
                    "note_path": relative,
                    "content_id": content_id,
                    "sources": source_list,
                    "status": "draft",
                    **({"knowledge_pack": pack_binding} if pack_binding else {}),
                    **({"pacing": pacing_meta} if pacing_meta else {}),
                },
                event_id=event_id,
            )
            tx = self._active_tx
            tx.save_content_item({
                "content_id": content_id,
                "content_type": "note",
                "target": target,
                "session_id": session["id"],
                "path": relative,
                "status": "draft",
                "legacy": False,
                "sources": source_list,
                **({
                    "pack_id": pack_binding.get("pack_id"),
                    "pack_revision": pack_binding.get("revision"),
                    "pack_digest": pack_binding.get("digest"),
                } if pack_binding else {}),
                "data": {
                    "event_id": event_id,
                    "note_path": relative,
                    "text": text.strip(),
                    "sources": source_list,
                    "timestamp": iso(now_utc()),
                    "session_id": session["id"],
                    **({"knowledge_pack": pack_binding} if pack_binding else {}),
                },
                "created_at": iso(now_utc()),
                "updated_at": iso(now_utc()),
            })
            self._mark_dirty("activity")
            self._mark_dirty("sessions")
            return {
                "content_id": content_id,
                "event_id": event_id,
                "note_path": relative,
                "target": target,
                "session_id": session["id"],
                "status": "draft",
                "sources": source_list,
            }

        return self._mutate("note", operation, request_id=request_id)

    def flashcard(self, target: str, front: str, back: str, request_id: str | None = None,
                  sources: list[str] | None = None) -> dict:
        def operation():
            self.require_targets([target])
            session = self.current_session()
            if not session or session["status"] != "active":
                raise ValueError("flashcards require an active session")
            subject, topic, subtopic = self.index[target]
            source_list = self.resolve_content_sources(target, sources, session)
            pack_binding = self.content_pack_binding(target, session)
            pacing_meta = pacing_guard_action(self, session, "flashcard", target=target)
            card = {
                "id": f"card-{uuid.uuid4().hex[:10]}",
                "target": target,
                "front": front.strip(),
                "back": back.strip(),
                "source_ids": source_list,
                "created_at": iso(now_utc()),
                "due_at": iso(now_utc()),
                "interval_days": 0,
                "streak": 0,
            }
            self.cards["cards"].append(card)
            self.save_cards()
            event_id = uuid.uuid4().hex[:12]
            content_id = f"card:{card['id']}"
            self.log_activity(
                session, "flashcard", front.strip(), [target],
                {
                    "card_id": card["id"],
                    "content_id": content_id,
                    "sources": source_list,
                    "status": "draft",
                    **({"knowledge_pack": pack_binding} if pack_binding else {}),
                    **({"pacing": pacing_meta} if pacing_meta else {}),
                },
                event_id=event_id,
            )
            tx = self._active_tx
            tx.save_content_item({
                "content_id": content_id,
                "content_type": "flashcard",
                "target": target,
                "session_id": session["id"],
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
                    "card_id": card["id"],
                    "front": card["front"],
                    "back": card["back"],
                    "sources": source_list,
                    "event_id": event_id,
                    "session_id": session["id"],
                    "created_at": card["created_at"],
                    **({"knowledge_pack": pack_binding} if pack_binding else {}),
                },
                "created_at": iso(now_utc()),
                "updated_at": iso(now_utc()),
            })
            self._mark_dirty("cards")
            self._mark_dirty("activity")
            self._mark_dirty("sessions")
            return card

        return self._mutate("flashcard", operation, request_id=request_id)

    def finish(self, summary: str, interrupted: bool = False, request_id: str | None = None,
               *, override: bool = False, override_reason: str | None = None,
               maintainer: str | None = None) -> dict:
        def operation():
            session = self.current_session()
            if not session:
                raise ValueError("no active or paused session to finish")
            # The verification gate runs before any session/progress/event write.
            verification = self._finish_verification_state(
                session, interrupted=interrupted, override=override,
                override_reason=override_reason, maintainer=maintainer,
            )
            effective = now_utc()
            if interrupted and session.get("events"):
                effective = parse_time(session["events"][-1]["timestamp"])
            effective_iso = iso(effective)
            if session["segments"] and session["segments"][-1]["ended_at"] is None:
                session["segments"][-1]["ended_at"] = effective_iso
            session["wall_seconds"] = active_seconds(session["segments"])
            session["active_seconds"] = active_seconds(
                session["segments"], session.get("events", []), self.idle_gap_seconds()
            )
            session["ended_at"] = effective_iso
            session["closed_at"] = iso(now_utc())
            session["status"] = "interrupted" if interrupted else "finished"
            session["summary"] = summary.strip()
            session["verification"] = verification
            # Closing phase transitions are recorded after effective time is
            # computed (interrupted time ends at the last pre-close event) and
            # before the session_finish event so events stay in history order.
            if is_paced_session(session):
                pre_close_pacing = build_pacing_status(self, session)
                pre_budget = pre_close_pacing.get("budget") or {}
                if int(pre_budget.get("overrun_seconds", 0) or 0) > 0:
                    maybe_record_overrun(
                        self, session, pre_close_pacing, threshold="hard_limit",
                        source="finish", key="hard_limit:final",
                        extra={"finish_status": session["status"], "finish_interrupted": interrupted},
                    )
                elif (
                    session["pacing"].get("phase") == "instruction"
                    and int(pre_budget.get("engaged_seconds", 0) or 0)
                    >= int(pre_budget.get("effective_checkpoint_seconds", 0) or 0)
                ):
                    maybe_record_overrun(
                        self, session, pre_close_pacing, threshold="checkpoint",
                        source="finish", key="checkpoint:final",
                        extra={"finish_status": session["status"], "finish_interrupted": interrupted},
                    )
                self._finish_pacing_transitions(
                    session, interrupted=interrupted, effective=effective,
                )
                final_pacing = build_pacing_status(self, session)
                session["pacing"]["completed_at"] = effective_iso
                session["pacing"]["active_learning_seconds"] = final_pacing.get("active_learning_seconds")
                session["pacing"]["overrun_seconds"] = final_pacing.get("overrun_seconds")
                pacing_finish_data = {
                    "active_learning_seconds": final_pacing.get("active_learning_seconds"),
                    "overrun_seconds": final_pacing.get("overrun_seconds"),
                    "paused_seconds": final_pacing.get("paused_seconds"),
                    "idle_seconds": final_pacing.get("idle_seconds"),
                    "engaged_seconds": final_pacing.get("engaged_seconds"),
                    "effective_hard_limit_seconds": (final_pacing.get("budget") or {}).get(
                        "effective_hard_limit_seconds"
                    ),
                    "phase": final_pacing.get("phase"),
                    "phase_history": final_pacing.get("phase_history"),
                    "pacing_label": final_pacing.get("label"),
                    "time_breakdown": final_pacing.get("time_breakdown"),
                }
            else:
                final_pacing = build_pacing_status(self, session)
                pacing_finish_data = {
                    "active_learning_seconds": session["active_seconds"],
                    "overrun_seconds": 0,
                    "paused_seconds": final_pacing.get("paused_seconds", 0),
                    "idle_seconds": final_pacing.get("idle_seconds", 0),
                    "engaged_seconds": session["active_seconds"],
                    "phase": None,
                    "phase_history": [],
                    "pacing_label": "legacy/unphased",
                    "time_breakdown": final_pacing.get("time_breakdown"),
                }
            if session["mode"] in {"learn", "revise", "external"}:
                for target in session["targets"]:
                    entry = self.progress["subtopics"].setdefault(target, blank_progress())
                    entry["study_sessions"] = entry.get("study_sessions", 0) + 1
                    entry["last_studied_at"] = effective_iso
                    if not entry.get("next_review_at"):
                        entry["next_review_at"] = iso(
                            effective + timedelta(days=initial_review_interval(self.policy))
                        )
            self.save_progress()
            self.write_session(session)
            self.log_activity(session, "session_finish", summary.strip(), session["targets"], {
                "interrupted": interrupted, "active_seconds": session["active_seconds"],
                "wall_seconds": session["wall_seconds"],
                "verification": verification,
                "verification_override": bool(verification.get("status") == "overridden"),
                **pacing_finish_data,
            }, timestamp=iso(now_utc()))
            self.set_current_session(None)
            return session

        return self._mutate("finish", operation, request_id=request_id)

    def apply_time_correction(self, session: dict, new_seconds: int, reason: str, source: str) -> dict:
        """Append a time correction; the original value stays in the record."""
        old_seconds = int(session.get("active_seconds") or 0)
        if new_seconds == old_seconds:
            return {"session_id": session["id"], "old_seconds": old_seconds, "new_seconds": new_seconds, "changed": False}
        session.setdefault("time_corrections", []).append({
            "timestamp": iso(now_utc()), "old_seconds": old_seconds,
            "new_seconds": new_seconds, "reason": reason, "source": source,
        })
        session["active_seconds"] = new_seconds
        self.write_session(session)
        self.log_activity(
            session, "time_correction",
            f"Active time corrected {old_seconds}s -> {new_seconds}s ({reason})",
            session.get("targets", []),
            {"old_seconds": old_seconds, "new_seconds": new_seconds, "reason": reason, "source": source},
        )
        return {"session_id": session["id"], "old_seconds": old_seconds, "new_seconds": new_seconds, "changed": True}

    def retime(self, session_id: str | None, minutes: int | None, reason: str,
               apply_all: bool = False, request_id: str | None = None) -> list[dict]:
        """Correct recorded active time. Corrections are appended, never rewritten."""
        def operation():
            results = []
            if apply_all:
                cap = self.idle_gap_seconds()
                if cap is None:
                    raise ValueError("policy session.idle_gap_minutes is not set; there is nothing to recompute")
                for session in sorted(self._active_tx.list_sessions(), key=lambda item: item.get("path", "")):
                    if not session or session.get("status") not in {"finished", "interrupted"}:
                        continue
                    if session.get("mode") == "external":
                        continue  # declared minutes, not measured segments
                    new_seconds = active_seconds(session["segments"], session.get("events", []), cap)
                    results.append(self.apply_time_correction(
                        session, new_seconds, reason.strip() or "idle-gap cap applied", "backfill"
                    ))
            else:
                if not session_id:
                    raise ValueError("--session is required unless --all is used")
                if minutes is None or minutes <= 0:
                    raise ValueError("minutes must be a positive integer")
                if not reason.strip():
                    raise ValueError("a reason is required for a manual retime")
                session = self.find_session(session_id)
                if session.get("status") not in {"finished", "interrupted"}:
                    raise ValueError("only closed sessions can be retimed; finish the session first")
                results.append(self.apply_time_correction(session, minutes * 60, reason.strip(), "manual"))
            return results

        return self._mutate("retime", operation, request_id=request_id)

    def external(self, targets: list[str], minutes: int, text: str, request_id: str | None = None) -> dict:
        def operation():
            self.require_targets(targets)
            clean_targets = list(dict.fromkeys(targets))
            if minutes <= 0:
                raise ValueError("external minutes must be positive")
            if self.current_session():
                raise ValueError("finish the current session before recording external study")
            end = now_utc()
            start = end - timedelta(minutes=minutes)
            session_id = f"external-{end:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
            relative = Path("sessions") / f"{end:%Y}" / f"{end:%m}" / f"{session_id}.json"
            session = {
                "schema_version": 1, "id": session_id, "path": str(relative), "mode": "external",
                "owner": "external", "targets": clean_targets, "status": "finished",
                "started_at": iso(start), "ended_at": iso(end), "closed_at": iso(end),
                "active_seconds": minutes * 60,
                "segments": [{"started_at": iso(start), "ended_at": iso(end)}],
                "events": [], "summary": text.strip(), "verified": False,
            }
            for target in clean_targets:
                entry = self.progress["subtopics"].setdefault(target, blank_progress())
                entry["study_sessions"] = entry.get("study_sessions", 0) + 1
                entry["last_studied_at"] = iso(end)
                if not entry.get("next_review_at"):
                    entry["next_review_at"] = iso(
                        end + timedelta(days=initial_review_interval(self.policy))
                    )
            self.save_progress()
            self.write_session(session)
            self.log_activity(session, "external_study", text.strip(), clean_targets, {"minutes": minutes, "verified": False})
            return session

        return self._mutate("external", operation, request_id=request_id)

    def artifact(self, target: str, path: str, standalone: bool,
                 request_id: str | None = None, sources: list[str] | None = None,
                 test_evidence: dict | None = None) -> dict:
        if test_evidence is not None and not isinstance(test_evidence, dict):
            raise ValueError("test_evidence must be an object")
        def operation():
            self.require_targets([target])
            artifact_path = self.root / path
            if not artifact_path.exists():
                raise ValueError(f"artifact does not exist: {path}")
            session = self.current_session()
            if session and session["status"] != "active":
                raise ValueError("artifacts require an active session")
            if not session and not standalone:
                raise ValueError("no active session; use --standalone for artifact-only activity")
            subject, topic, subtopic = self.index[target]
            source_list = self.resolve_content_sources(target, sources, session)
            pack_binding = self.content_pack_binding(target, session)
            pacing_meta = pacing_guard_action(self, session, "artifact", target=target) if session else None
            evidence = json.loads(json.dumps(test_evidence)) if test_evidence is not None else None
            event_id = uuid.uuid4().hex[:12]
            content_id = f"artifact:{path}"
            self.log_activity(
                session, "artifact", f"Created {path}", [target],
                {
                    "path": path,
                    "evidence": False,
                    "content_id": content_id,
                    "sources": source_list,
                    "test_evidence": evidence,
                    "status": "draft",
                    **({"knowledge_pack": pack_binding} if pack_binding else {}),
                    **({"pacing": pacing_meta} if pacing_meta else {}),
                },
                event_id=event_id,
            )
            tx = self._active_tx
            tx.save_content_item({
                "content_id": content_id,
                "content_type": "artifact",
                "target": target,
                "session_id": session["id"] if session else None,
                "path": path,
                "status": "draft",
                "legacy": False,
                "sources": source_list,
                **({
                    "pack_id": pack_binding.get("pack_id"),
                    "pack_revision": pack_binding.get("revision"),
                    "pack_digest": pack_binding.get("digest"),
                } if pack_binding else {}),
                "data": {
                    "path": path,
                    "target": target,
                    "event_id": event_id,
                    "sources": source_list,
                    "test_evidence": evidence,
                    "session_id": session["id"] if session else None,
                    **({"knowledge_pack": pack_binding} if pack_binding else {}),
                },
                "created_at": iso(now_utc()),
                "updated_at": iso(now_utc()),
            })
            self._mark_dirty("activity")
            if session:
                self._mark_dirty("sessions")
            if isinstance(evidence, dict) and (
                evidence.get("status") == "failed"
                or (evidence.get("exit_code") not in (None, 0) and evidence.get("status") != "skipped")
            ):
                self.log_health_event(
                    "tool_failure",
                    f"Artifact test tool failure for {path}",
                    [target],
                    health_data(
                        "tool_failure",
                        severity="high",
                        status="failed",
                        origin="artifact_test_evidence",
                        dedupe_key=f"tool_failure:artifact_event:{event_id}",
                        links={
                            "sessions": [session["id"]] if session else [],
                            "targets": [target],
                            "content_ids": [content_id],
                            "artifacts": [path],
                            "event_ids": [event_id],
                        },
                        tool=(evidence.get("command") or "artifact_verifier"),
                        reason=(evidence.get("summary") or "artifact test evidence failed")[:500],
                        test_status=evidence.get("status"),
                        exit_code=evidence.get("exit_code"),
                        command=evidence.get("command"),
                        artifact_path=path,
                    ),
                    timestamp=iso(now_utc()),
                )
            return {
                "content_id": content_id,
                "event_id": event_id,
                "path": path,
                "target": target,
                "session_id": session["id"] if session else None,
                "status": "draft",
                "sources": source_list,
                "test_evidence": evidence,
            }

        return self._mutate("artifact", operation, request_id=request_id)

    def event(self, event_type: str, message: str, targets: list[str], standalone: bool,
              request_id: str | None = None, data: dict | None = None) -> dict:
        if data is not None and not isinstance(data, dict):
            raise ValueError("event data must be a JSON object")
        event_type = (event_type or "").strip()
        if not event_type:
            raise ValueError("event type must be non-empty")

        def operation():
            if targets:
                self.require_targets(targets)
            session = self.current_session()
            if session and session["status"] != "active":
                raise ValueError("events require an active session")
            if not session and not standalone:
                raise ValueError("no active session; use --standalone for activity-only events")
            stored = self.log_activity(session, event_type, message, targets, data)
            return {
                "event_id": stored["event_id"],
                "type": stored["type"],
                "message": stored["message"],
                "targets": stored["targets"],
                "session_id": stored.get("session_id"),
                "timestamp": stored["timestamp"],
            }

        return self._mutate("event", operation, request_id=request_id)
