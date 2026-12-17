"""Command-line entry point for the study recorder."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .common import MODES, ROOT, iso, load_json, now_utc, write_json
from .core import Study
from .evidence import (
    EVIDENCE_CONTEXTS,
    FOLLOW_UP_STATES,
    INDEPENDENCE_LEVELS,
    KINDS,
    SCENARIO_STATUSES,
)
from .glossary_cli import print_json, register_glossary_parser, run_glossary
from .preflight import PREFLIGHT_DEPTHS
from .store import StoreError
from .verification import CONTENT_STATUSES, CONTENT_TYPES


def comma_targets(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def add_request_id(parser) -> None:
    parser.add_argument(
        "--request-id", default=None,
        help="optional idempotency key; retrying the same request returns the stored commit result",
    )


def flatten_values(values) -> list[str]:
    items = []
    for value in values or []:
        for part in str(value).split(","):
            part = part.strip()
            if part:
                items.append(part)
    return items


def coerce_sources(values) -> list[str] | None:
    items = flatten_values(values)
    return items if values else None


def build_test_evidence(root: Path, args) -> dict | None:
    base = None
    if args.test_evidence_file:
        path = Path(args.test_evidence_file)
        if not path.is_absolute():
            path = root / path
        if not path.is_file():
            raise ValueError(f"test evidence file does not exist: {args.test_evidence_file}")
        try:
            base = load_json(path)
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"invalid test evidence file {args.test_evidence_file}: {error}") from error
        if not isinstance(base, dict):
            raise ValueError("test evidence file must contain a JSON object")
    flag_used = any((
        args.test_status, args.test_command, args.test_exit_code is not None,
        args.test_summary is not None, args.tested_at, args.test_evidence_file,
    ))
    if not flag_used:
        return None
    evidence = dict(base or {})
    if args.test_status is not None:
        evidence["status"] = args.test_status
    evidence.setdefault("status", "not_run")
    if args.test_command is not None:
        evidence["command"] = args.test_command
    if args.test_exit_code is not None:
        evidence["exit_code"] = args.test_exit_code
    elif "exit_code" not in evidence and evidence.get("status") == "passed":
        evidence["exit_code"] = 0
    if args.test_summary is not None:
        evidence["summary"] = args.test_summary
    if args.tested_at is not None:
        evidence["tested_at"] = args.tested_at
    elif not evidence.get("tested_at") and evidence.get("status") in {"passed", "failed", "skipped"}:
        evidence["tested_at"] = iso(now_utc())
    if args.tester is not None:
        evidence["tester"] = args.tester
    elif not evidence.get("tester"):
        evidence["tester"] = "recording-agent"
    evidence.setdefault("schema_version", 1)
    return evidence


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("validate")
    add_request_id(sub.add_parser("sync"))
    sub.add_parser("status")
    sub.add_parser("current")
    suggest = sub.add_parser("suggest")
    suggest.add_argument("--available-minutes", type=int, default=30)
    suggest.add_argument("--json", action="store_true")
    add_request_id(suggest)
    start = sub.add_parser("start")
    start.add_argument("--mode", required=True, choices=sorted(MODES))
    start.add_argument("--targets", required=True, type=comma_targets)
    start.add_argument(
        "--depth", choices=list(PREFLIGHT_DEPTHS), default=None,
        help="optional learn-session depth; must match a current preflight for every learn target",
    )
    add_request_id(start)
    preflight = sub.add_parser("preflight", help="gather and record mandatory lesson preflight context")
    preflight.add_argument("--target", required=True)
    preflight.add_argument(
        "--depth", default="safe", choices=list(PREFLIGHT_DEPTHS),
        help="requested lesson depth (default: safe)",
    )
    preflight.add_argument("--json", action="store_true")
    add_request_id(preflight)
    add_request_id(sub.add_parser("pause"))
    add_request_id(sub.add_parser("resume"))
    note = sub.add_parser("note")
    note.add_argument("--target", required=True)
    note.add_argument("--text", required=True)
    note.add_argument("--source", action="append", default=[], help="approved source ID(s), repeatable or comma-separated")
    add_request_id(note)
    card = sub.add_parser("flashcard")
    card.add_argument("--target", required=True)
    card.add_argument("--front", required=True)
    card.add_argument("--back", required=True)
    card.add_argument("--source", action="append", default=[], help="approved source ID(s), repeatable or comma-separated")
    add_request_id(card)
    due = sub.add_parser("due-cards")
    due.add_argument("--all", action="store_true")
    assess = sub.add_parser(
        "assess", help="record a scored item with explicit evidence context and provenance"
    )
    assess.add_argument("--target", required=True)
    assess.add_argument("--score", required=True, type=float, help="0-4 rubric score")
    assess.add_argument("--question", required=True)
    assess.add_argument("--answer", default="", help="short answer summary / raw reference")
    assess.add_argument(
        "--kind", default="recall", choices=list(KINDS),
        help="compatibility item kind: recall, application, or retention (separate from context)",
    )
    assess.add_argument(
        "--context", default=None, choices=list(EVIDENCE_CONTEXTS),
        help=(
            "evidence context: diagnostic (no mastery/schedule), formative (limited mastery), "
            "immediate_correction (feedback check, no retention credit), interview (independent "
            "assessment), or retention (delayed retrieval eligible to extend streak/interval); "
            "defaults by session/kind and untaught material becomes diagnostic"
        ),
    )
    assess.add_argument("--hints", type=int, default=0, help="number of hints provided (must be 0 to be independent)")
    assess.add_argument("--card")
    assess.add_argument("--concept", default=None, help="preflight-approved or previously verified concept id")
    assess.add_argument(
        "--concepts", type=comma_targets, default=None,
        help="optional comma-separated target concept ids in addition to --concept",
    )
    assess.add_argument(
        "--independence", default=None, choices=list(INDEPENDENCE_LEVELS),
        help="independence: independent, hinted, or assisted (default hinted if hints > 0 else independent)",
    )
    assess.add_argument(
        "--scenario", default="unknown", choices=list(SCENARIO_STATUSES),
        help="unseen-scenario status: unseen, seen, or unknown (default unknown)",
    )
    assess.add_argument(
        "--follow-up", default="not_assessed", choices=list(FOLLOW_UP_STATES),
        help="follow-up handling: handled, partial, missed, or not_assessed (default not_assessed)",
    )
    assess.add_argument(
        "--teaching-session", default=None,
        help="source/teaching session id for provenance (default derived from prior session or current session)",
    )
    assess.add_argument(
        "--taught-at", default=None,
        help="explicit ISO-8601 teaching timestamp with timezone for delayed-retention calculation",
    )
    add_request_id(assess)
    recompute = sub.add_parser(
        "recompute-evidence", help="map legacy evidence and recalculate mastery/confidence/review metrics"
    )
    recompute.add_argument(
        "--force", action="store_true",
        help="record an audit row when mapping/policy/records inputs changed even if derived metrics are unchanged; already-current runs stay a no-op",
    )
    recompute.add_argument("--json", action="store_true")
    add_request_id(recompute)
    gate = sub.add_parser("gate")
    gate.add_argument("--subject", required=True)
    gate.add_argument("--milestone", required=True, choices=["interview-ready", "prepared"])
    gate.add_argument("--score", required=True, type=float)
    gate.add_argument("--notes", default="")
    add_request_id(gate)
    finish = sub.add_parser("finish")
    finish.add_argument("--summary", required=True)
    finish.add_argument("--interrupted", action="store_true")
    finish.add_argument(
        "--override", action="store_true",
        help="explicit maintainer override allowing finish with unresolved verification findings (never marks content verified)",
    )
    finish.add_argument("--override-reason", default=None, help="required reason for a maintainer override")
    finish.add_argument("--maintainer", default=None, help="required maintainer identity/audit marker for override")
    add_request_id(finish)
    verify = sub.add_parser(
        "verify-session", aliases=["verify_session"],
        help="run mandatory pre-finish verification checks and store independent reviewer findings",
    )
    verify.add_argument("--session", default=None, help="target session id (default current active/paused session)")
    verify.add_argument("--reviewer-file", default=None, help="host-independent JSON reviewer result file")
    verify.add_argument("--packet", default=None, help="optional path to write the reviewer packet JSON")
    verify.add_argument("--json", action="store_true")
    add_request_id(verify)
    content = sub.add_parser("content", help="inspect and review durable content status/quarantine")
    content_sub = content.add_subparsers(dest="content_action", required=True)
    content_list = content_sub.add_parser("list")
    content_list.add_argument("--type", default=None, choices=list(CONTENT_TYPES))
    content_list.add_argument("--status", default=None, choices=list(CONTENT_STATUSES))
    content_list.add_argument("--session", default=None)
    content_list.add_argument("--target", default=None)
    content_list.add_argument("--trusted", action="store_true")
    content_list.add_argument("--json", action="store_true")
    content_show = content_sub.add_parser("show")
    content_show.add_argument("--id", required=True)
    content_set = content_sub.add_parser("set-status", help="explicit review decision for one content item")
    content_set.add_argument("--id", required=True)
    content_set.add_argument("--status", required=True, choices=list(CONTENT_STATUSES))
    content_set.add_argument("--reviewer", required=True)
    content_set.add_argument("--reason", required=True)
    add_request_id(content_set)
    content_migrate = content_sub.add_parser("migrate-legacy", help="register unregistered legacy content as quarantined")
    content_migrate.add_argument("--json", action="store_true")
    add_request_id(content_migrate)
    notes = sub.add_parser("notes", help="read approved durable notes for a target")
    notes.add_argument("--target", required=True)
    notes.add_argument("--json", action="store_true")
    misconception = sub.add_parser("misconception", help="record, update, or resolve an open misconception plan")
    misconception.add_argument("--target", default=None)
    misconception.add_argument("--text", default=None)
    misconception.add_argument("--remediation", default=None)
    misconception.add_argument("--review-within-days", type=int, default=None)
    misconception.add_argument("--resolve", default=None, help="misconception id to resolve")
    misconception.add_argument("--resolution", default=None)
    misconception.add_argument("--json", action="store_true")
    add_request_id(misconception)
    correction = sub.add_parser(
        "correction", help="record a technical correction and propagate stale/quarantine to dependents",
    )
    correction.add_argument("--reason", required=True)
    correction.add_argument("--target", action="append", default=[])
    correction.add_argument("--content-id", action="append", default=[])
    correction.add_argument("--path", action="append", default=[])
    correction.add_argument("--term", action="append", default=[])
    correction.add_argument("--evidence-id", action="append", default=[])
    correction.add_argument("--actor", default="maintainer")
    correction.add_argument("--json", action="store_true")
    add_request_id(correction)
    external = sub.add_parser("external")
    external.add_argument("--targets", required=True, type=comma_targets)
    external.add_argument("--minutes", type=int, required=True)
    external.add_argument("--note", required=True)
    add_request_id(external)
    artifact = sub.add_parser("artifact")
    artifact.add_argument("--target", required=True)
    artifact.add_argument("--path", required=True)
    artifact.add_argument("--standalone", action="store_true")
    artifact.add_argument("--source", action="append", default=[], help="approved source ID(s), repeatable or comma-separated")
    artifact.add_argument("--test-status", default=None, choices=["passed", "failed", "skipped", "not_run"])
    artifact.add_argument("--test-command", default=None)
    artifact.add_argument("--test-exit-code", type=int, default=None)
    artifact.add_argument("--test-summary", default=None)
    artifact.add_argument("--tested-at", default=None)
    artifact.add_argument("--tester", default=None)
    artifact.add_argument("--test-evidence-file", default=None)
    add_request_id(artifact)
    event = sub.add_parser("event")
    event.add_argument("--type", required=True)
    event.add_argument("--message", required=True)
    event.add_argument("--targets", type=comma_targets, default=[])
    event.add_argument("--standalone", action="store_true")
    add_request_id(event)
    retime = sub.add_parser("retime")
    retime.add_argument("--session")
    retime.add_argument("--minutes", type=int)
    retime.add_argument("--reason", default="")
    retime.add_argument("--all", action="store_true")
    add_request_id(retime)
    sub.add_parser("dashboard")
    register_glossary_parser(sub)
    return parser


def main(argv=None, root: Path = ROOT) -> int:
    args = build_parser().parse_args(argv)
    study = Study(root)
    try:
        if args.command == "validate":
            errors = study.validate()
            if errors:
                raise ValueError("\n".join(errors))
            print(f"OK: {len(study.index)} subtopics, prerequisites, sources, and state validated")
        elif args.command == "sync":
            added, archived = study.sync(request_id=args.request_id)
            print(f"Synchronized: {added} added, {archived} archived")
        elif args.command == "status":
            print(study.status_text())
        elif args.command == "current":
            session = study.current_session()
            if not session:
                print("No active session")
            else:
                print_json({key: session[key] for key in ("id", "mode", "status", "targets", "started_at")} | {"last_event": session["events"][-1] if session["events"] else None})
        elif args.command == "suggest":
            suggestions = study.suggestions(args.available_minutes)
            logged_actions = [{"action": item["action"], "target": item["target"], "priority": item["priority"], "reason": item["reason"]} for item in suggestions]
            study.log_activity(None, "suggestion", f"{len(suggestions)} study action(s) suggested", suggestions[0]["targets"] if suggestions else [], {"available_minutes": args.available_minutes, "actions": logged_actions}, request_id=args.request_id)
            study.generate_dashboard()
            if args.json:
                print_json(suggestions)
            elif not suggestions:
                print("No eligible default actions. Review the curriculum or request Prepared/Expert work explicitly.")
            else:
                for index, item in enumerate(suggestions, 1):
                    print(f"{index}. {item['action']} [{item['skill']}] {item['title']} ({item['target']}) — {item['reason']} ~{item['estimated_minutes']}m")
        elif args.command == "preflight":
            record = study.preflight(args.target, args.depth, request_id=args.request_id)
            if args.json:
                print_json(record)
            else:
                print(study.preflight_summary(record))
        elif args.command == "start":
            print_json(study.start(args.mode, args.targets, request_id=args.request_id, depth=args.depth))
        elif args.command == "pause":
            print_json(study.pause(request_id=args.request_id))
        elif args.command == "resume":
            print_json(study.resume(request_id=args.request_id))
        elif args.command == "note":
            study.note(
                args.target, args.text, request_id=args.request_id,
                sources=coerce_sources(args.source),
            )
            print("Note recorded")
        elif args.command == "flashcard":
            print_json(study.flashcard(
                args.target, args.front, args.back, request_id=args.request_id,
                sources=coerce_sources(args.source),
            ))
        elif args.command == "due-cards":
            print_json(study.due_cards(args.all))
        elif args.command == "assess":
            unseen_scenario = {"unseen": True, "seen": False, "unknown": None}[args.scenario]
            print_json(study.assess(
                args.target, args.score, args.question, args.answer, args.kind, args.hints,
                args.card, request_id=args.request_id, concept=args.concept,
                context=args.context, concepts=args.concepts,
                independence=args.independence, unseen_scenario=unseen_scenario,
                follow_up=args.follow_up, teaching_session_id=args.teaching_session,
                teaching_timestamp=args.taught_at,
            ))
        elif args.command == "recompute-evidence":
            report = study.recompute_evidence(
                request_id=args.request_id, force=args.force, trigger="cli"
            )
            if args.json:
                print_json(report)
            elif report.get("applied"):
                print(
                    f"Evidence recomputed: {report['evidence_count']} record(s), "
                    f"{report['legacy_mapped_count']} legacy mapped, "
                    f"{report['changed_count']} subtopic metric change(s), run {report['run_id']}"
                )
            else:
                print(
                    f"No evidence recompute applied ({report.get('skipped_reason', 'already current')}): "
                    f"{report.get('evidence_count', 0)} record(s)"
                )
        elif args.command == "gate":
            print_json(study.gate(args.subject, args.milestone, args.score, args.notes, request_id=args.request_id))
        elif args.command == "finish":
            print_json(study.finish(
                args.summary, args.interrupted, request_id=args.request_id,
                override=args.override, override_reason=args.override_reason,
                maintainer=args.maintainer,
            ))
        elif args.command in {"verify-session", "verify_session"}:
            result = study.verify_session(
                reviewer_result=args.reviewer_file, session_id=args.session,
                request_id=args.request_id,
            )
            if args.packet:
                packet_path = Path(args.packet)
                if not packet_path.is_absolute():
                    packet_path = study.root / packet_path
                write_json(packet_path, study.build_review_packet(
                    result["session_id"], checks=result.get("automated_checks") or [],
                ))
            if args.json:
                print_json(result)
            else:
                print(study.verification_summary(result) if hasattr(study, "verification_summary") else
                      f"Verification {result['verification_id']}: {result['status']} (verified={result['verified']}, automated_passed={result['automated_passed']})")
        elif args.command == "content":
            if args.content_action == "list":
                items = study.content_list(
                    content_type=args.type, status=args.status,
                    session_id=args.session, target=args.target,
                    trusted_only=args.trusted,
                )
                if args.json:
                    print_json(items)
                else:
                    for item in items:
                        print(f"{item['content_id']}\t{item['content_type']}\t{item['status']}\t{item['target']}")
            elif args.content_action == "show":
                print_json(study.content_show(args.id))
            elif args.content_action == "set-status":
                print_json(study.content_set_status(
                    args.id, args.status, args.reviewer, args.reason,
                    request_id=args.request_id,
                ))
            elif args.content_action == "migrate-legacy":
                report = study.content_migrate_legacy(request_id=args.request_id)
                if args.json:
                    print_json(report)
                else:
                    print(
                        f"Legacy content migration: {report.get('migrated', 0)} item(s) registered as "
                        f"{report.get('status')}"
                    )
        elif args.command == "notes":
            notes = study.trusted_notes(args.target)
            if args.json:
                print_json(notes)
            elif not notes:
                print("No approved notes for this target.")
            else:
                for item in notes:
                    print(item["text"])
        elif args.command == "misconception":
            record = study.misconception(
                target=args.target, text=args.text, remediation=args.remediation,
                review_within_days=args.review_within_days, resolve=args.resolve,
                resolution=args.resolution, request_id=args.request_id,
            )
            print_json(record)
        elif args.command == "correction":
            record = study.correction(
                args.reason,
                content_ids=flatten_values(args.content_id),
                targets=flatten_values(args.target),
                paths=flatten_values(args.path),
                terms=flatten_values(args.term),
                evidence_ids=flatten_values(args.evidence_id),
                actor=args.actor,
                request_id=args.request_id,
            )
            if args.json:
                print_json(record)
            else:
                print(
                    f"Correction {record['correction_id']}: {len(record['affected_content'])} content item(s) stale, "
                    f"{len(record['affected_assessments'])} assessment(s) flagged for re-evaluation, "
                    f"{len(record['affected_sessions'])} session(s) linked"
                )
        elif args.command == "external":
            print_json(study.external(args.targets, args.minutes, args.note, request_id=args.request_id))
        elif args.command == "artifact":
            study.artifact(
                args.target, args.path, args.standalone, request_id=args.request_id,
                sources=coerce_sources(args.source),
                test_evidence=build_test_evidence(root, args),
            )
            print("Artifact recorded")
        elif args.command == "event":
            study.event(args.type, args.message, args.targets, args.standalone, request_id=args.request_id)
            print("Event recorded")
        elif args.command == "retime":
            print_json(study.retime(args.session, args.minutes, args.reason, args.all, request_id=args.request_id))
        elif args.command == "dashboard":
            print(study.generate_dashboard().relative_to(study.root))
        elif args.command == "glossary":
            run_glossary(study, args)
    except (ValueError, KeyError, StoreError, sqlite3.Error, json.JSONDecodeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
