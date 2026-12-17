"""Command-line entry point for the study recorder."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .common import MODES, ROOT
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


def comma_targets(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def add_request_id(parser) -> None:
    parser.add_argument(
        "--request-id", default=None,
        help="optional idempotency key; retrying the same request returns the stored commit result",
    )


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
    add_request_id(note)
    card = sub.add_parser("flashcard")
    card.add_argument("--target", required=True)
    card.add_argument("--front", required=True)
    card.add_argument("--back", required=True)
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
    add_request_id(finish)
    external = sub.add_parser("external")
    external.add_argument("--targets", required=True, type=comma_targets)
    external.add_argument("--minutes", type=int, required=True)
    external.add_argument("--note", required=True)
    add_request_id(external)
    artifact = sub.add_parser("artifact")
    artifact.add_argument("--target", required=True)
    artifact.add_argument("--path", required=True)
    artifact.add_argument("--standalone", action="store_true")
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
            study.note(args.target, args.text, request_id=args.request_id)
            print("Note recorded")
        elif args.command == "flashcard":
            print_json(study.flashcard(args.target, args.front, args.back, request_id=args.request_id))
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
            print_json(study.finish(args.summary, args.interrupted, request_id=args.request_id))
        elif args.command == "external":
            print_json(study.external(args.targets, args.minutes, args.note, request_id=args.request_id))
        elif args.command == "artifact":
            study.artifact(args.target, args.path, args.standalone, request_id=args.request_id)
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
