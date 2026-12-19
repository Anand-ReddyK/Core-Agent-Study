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
from .health import HEALTH_EVENT_TYPE_ORDER
from .knowledge_packs import PACK_STATUSES
from .mutation import (
    build_command_postconditions,
    cli_payload,
    failure_payload,
    mutation_envelope,
)
from .preflight import PREFLIGHT_DEPTHS
from .sources import (
    AUTHORITY_TYPES,
    CLAIM_TYPES,
    SOURCE_STATUSES,
    build_source_record,
    export_sources_document,
)
from .store import StoreError
from .verification import CONTENT_STATUSES, CONTENT_TYPES


def comma_targets(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


JSON_DEFAULT_COMMANDS = {
    "start", "pause", "resume", "flashcard", "assess", "gate", "finish",
    "misconception", "external", "retime",
}
JSON_DEFAULT_SUBCOMMANDS = {
    ("source", "add"), ("source", "update"), ("source", "set-status"),
    ("source", "show"), ("research", "import"), ("research", "show"),
    ("research", "restore"), ("content", "set-status"), ("content", "show"),
    ("glossary", "show"), ("glossary", "search"),
    ("health", "backfill"), ("health", "record"),
}


def command_label(args) -> str:
    for attr in ("glossary_action", "source_action", "research_action", "content_action", "pace_action", "health_action"):
        action = getattr(args, attr, None)
        if action:
            return f"{args.command} {action}"
    return args.command


def wants_error_json(args) -> bool:
    if getattr(args, "json", False):
        return True
    if args.command in JSON_DEFAULT_COMMANDS:
        return True
    for attr in ("glossary_action", "source_action", "research_action", "content_action", "pace_action", "health_action"):
        action = getattr(args, attr, None)
        if action and (args.command, action) in JSON_DEFAULT_SUBCOMMANDS:
            return True
    return False


def emit_mutation(study, result, *, args, command: str | None = None,
                  outcome: str | None = None, text: str | None = None,
                  always_json: bool = False, display=None) -> dict:
    """Build/verify the structured mutation envelope and print the result.

    ``display`` optionally replaces the printed result while the full result is
    preserved in the envelope (used by commands with a compact human summary).
    """

    label = command or command_label(args)
    postconditions = build_command_postconditions(study, label, args, result)
    envelope = mutation_envelope(
        study, result, command=label, postconditions=postconditions, outcome=outcome,
    )
    payload = cli_payload(result if display is None else display, envelope)
    if display is not None:
        payload["result"] = result
    if always_json or getattr(args, "json", False):
        print_json(payload)
    elif text is not None:
        print(text)
    else:
        print_json(payload)
    return envelope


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


def parse_conflict_values(values) -> list[dict]:
    conflicts = []
    for raw in values or []:
        parts = [part.strip() for part in str(raw).split("|")]
        if len(parts) < 3 or not parts[0] or not parts[1] or not parts[2]:
            raise ValueError(
                f"invalid --conflict value {raw!r}; expected 'source_id|scope|resolution[|preferred]'"
            )
        item = {"source_id": parts[0], "scope": parts[1], "resolution": parts[2]}
        if len(parts) > 3 and parts[3]:
            item["preferred"] = parts[3]
        conflicts.append(item)
    return conflicts


def register_source_parser(sub) -> None:
    source = sub.add_parser("source", help="structured source registry commands")
    actions = source.add_subparsers(dest="source_action", required=True)

    listing = actions.add_parser("list", help="query registered sources by capability/scope")
    listing.add_argument("--subject")
    listing.add_argument("--topic")
    listing.add_argument("--api")
    listing.add_argument("--capability", choices=list(CLAIM_TYPES))
    listing.add_argument("--authority-type", choices=list(AUTHORITY_TYPES))
    listing.add_argument("--status", choices=list(SOURCE_STATUSES))
    listing.add_argument("--stale", action="store_true", help="only stale/inactive sources")
    listing.add_argument("--fresh", action="store_true", help="only fresh active sources")
    listing.add_argument("--json", action="store_true")

    show = actions.add_parser("show", help="show one source record as JSON")
    show.add_argument("--id", required=True)

    def add_common_source_flags(parser, *, defaults: bool):
        parser.add_argument("--authority-type", choices=list(AUTHORITY_TYPES), required=defaults)
        parser.add_argument("--authority-label")
        parser.add_argument("--url", "--urls", action="append", default=[] if defaults else None)
        parser.add_argument("--use", required=defaults)
        parser.add_argument("--caution", default="" if defaults else None)
        parser.add_argument("--section", default="Custom sources" if defaults else None)
        parser.add_argument("--subject", "--subjects", action="append", default=[] if defaults else None)
        parser.add_argument("--api", "--apis", action="append", default=[] if defaults else None)
        parser.add_argument("--topic", "--topics", action="append", default=[] if defaults else None)
        parser.add_argument("--implementation", default="general" if defaults else None)
        parser.add_argument("--implementation-scope", default=None)
        parser.add_argument("--version-scope", default="unspecified" if defaults else None)
        parser.add_argument("--version", "--versions", action="append", default=[] if defaults else None)
        parser.add_argument("--capability", "--capabilities", action="append", default=[] if defaults else None)
        parser.add_argument("--suitable-use", "--suitable-uses", action="append", default=[] if defaults else None)
        parser.add_argument("--unsuitable-use", "--unsuitable-uses", action="append", default=[] if defaults else None)
        parser.add_argument("--licence-name", default="unspecified" if defaults else None)
        parser.add_argument("--licence-url", default=None)
        parser.add_argument("--attribution-notes", default=None)
        parser.add_argument("--accessed-at", default=None)
        parser.add_argument("--reviewed-at", default=None)
        parser.add_argument("--review-by", default=None)
        parser.add_argument("--conflict", action="append", default=[] if defaults else None)
        parser.add_argument("--superseded-by", default=None)

    add = actions.add_parser("add", help="add a structured source (new entries default to draft)")
    add.add_argument("--id", required=True)
    add_common_source_flags(add, defaults=True)
    add.add_argument("--status", default="draft", choices=list(SOURCE_STATUSES))
    add.add_argument("--reviewer", default=None)
    add.add_argument("--reason", default=None)
    add.add_argument("--json", action="store_true")
    add_request_id(add)

    update = actions.add_parser("update", help="update metadata/lifecycle fields of a source")
    update.add_argument("--id", required=True)
    add_common_source_flags(update, defaults=False)
    update.add_argument("--status", default=None, choices=list(SOURCE_STATUSES))
    update.add_argument("--reviewer", default=None)
    update.add_argument("--reason", default=None)
    update.add_argument("--json", action="store_true")
    add_request_id(update)

    status = actions.add_parser("set-status", help="explicit source lifecycle/review decision")
    status.add_argument("--id", required=True)
    status.add_argument("--status", required=True, choices=list(SOURCE_STATUSES))
    status.add_argument("--reviewer", required=True)
    status.add_argument("--reason", required=True)
    status.add_argument("--superseded-by", default=None)
    status.add_argument("--json", action="store_true")
    add_request_id(status)

    check_claim = actions.add_parser("check-claim", help="validate scoped claim support against source capabilities")
    check_claim.add_argument("--source", action="append", required=True)
    check_claim.add_argument("--claim-type", required=True, choices=list(CLAIM_TYPES))
    check_claim.add_argument("--subject")
    check_claim.add_argument("--topic")
    check_claim.add_argument("--api")
    check_claim.add_argument("--api-version")
    check_claim.add_argument("--implementation")
    check_claim.add_argument("--implementation-version")
    check_claim.add_argument("--json", action="store_true")

    export = actions.add_parser("export", help="emit the reproducible resources.json document")
    export.add_argument("--output", default=None)

    render = actions.add_parser("render", help="generate resources.json and resources.md from SQLite")
    render.add_argument("--json", action="store_true")
    actions.add_parser("check", help="check registry validity and generated view freshness").add_argument("--json", action="store_true")

    imp = actions.add_parser("import", help="transactionally import a resources.json document")
    imp.add_argument("--file", required=True)
    imp.add_argument("--merge", action="store_true")
    imp.add_argument("--json", action="store_true")
    add_request_id(imp)


def _source_changes_from_args(args) -> dict:
    changes = {}
    mapping = {
        "authority_type": "authority_type",
        "authority_label": "authority_label",
        "use": "use",
        "caution": "caution",
        "section": "section",
        "implementation": "implementation",
        "implementation_scope": "implementation_scope",
        "version_scope": "version_scope",
        "accessed_at": "accessed_at",
        "reviewed_at": "reviewed_at",
        "review_by": "review_by",
        "status": "status",
        "superseded_by": "superseded_by",
    }
    for arg_name, field in mapping.items():
        value = getattr(args, arg_name, None)
        if value is not None:
            changes[field] = value
    list_mapping = {
        "url": "urls",
        "subject": "subjects",
        "api": "apis",
        "topic": "topics",
        "version": "versions",
        "capability": "capabilities",
        "suitable_use": "suitable_uses",
        "unsuitable_use": "unsuitable_uses",
    }
    for arg_name, field in list_mapping.items():
        values = getattr(args, arg_name, None)
        if values:
            changes[field] = flatten_values(values)
    conflicts = parse_conflict_values(getattr(args, "conflict", None))
    if conflicts:
        changes["conflicts"] = conflicts
    licence_fields = {}
    if getattr(args, "licence_name", None) is not None:
        licence_fields["name"] = args.licence_name
    if getattr(args, "licence_url", None) is not None:
        licence_fields["url"] = args.licence_url
    if getattr(args, "attribution_notes", None) is not None:
        licence_fields["attribution_notes"] = args.attribution_notes
    if licence_fields:
        changes["licence"] = licence_fields
    return changes


def run_source(study, args) -> int:
    action = args.source_action
    if action == "list":
        stale_filter = True if args.stale else (False if args.fresh else None)
        if args.stale and args.fresh:
            raise ValueError("--stale and --fresh cannot be combined")
        items = study.list_sources(
            subject=args.subject, topic=args.topic, api=args.api,
            capability=args.capability, authority_type=args.authority_type,
            status=args.status, stale=stale_filter,
        )
        if args.json:
            print_json(items)
        else:
            for item in items:
                flags = []
                if item.get("stale"):
                    flags.append("STALE")
                print(
                    f"{item['id']}\t{item.get('status')}\t{item.get('authority_type')}\t"
                    f"{item.get('evidence_quality')}\t{','.join(item.get('capabilities') or [])}"
                    + (f"\t{' '.join(flags)}" if flags else "")
                )
        return 0
    if action == "show":
        print_json(study.show_source(args.id))
        return 0
    if action == "add":
        conflicts = parse_conflict_values(args.conflict)
        change_args = dict(
            source_id=args.id,
            authority_type=args.authority_type,
            authority_label=args.authority_label,
            urls=flatten_values(args.url),
            use=args.use,
            caution=args.caution,
            section=args.section,
            subjects=flatten_values(args.subject),
            apis=flatten_values(args.api),
            topics=flatten_values(args.topic),
            implementation=args.implementation,
            implementation_scope=args.implementation_scope or "",
            version_scope=args.version_scope,
            versions=flatten_values(args.version),
            capabilities=flatten_values(args.capability),
            suitable_uses=flatten_values(args.suitable_use),
            unsuitable_uses=flatten_values(args.unsuitable_use),
            licence={
                "name": args.licence_name,
                "url": args.licence_url,
                "attribution_notes": args.attribution_notes or "Cite the source and author; do not copy large excerpts; consult the source's own terms before reuse.",
            },
            accessed_at=args.accessed_at,
            reviewed_at=args.reviewed_at,
            review_by=args.review_by,
            status=args.status,
            review_identity=args.reviewer,
            review_reason=args.reason,
            conflicts=conflicts,
            superseded_by=args.superseded_by,
            provenance_origin="source add",
        )
        if args.status != "draft":
            if not args.reviewer or not args.reason:
                raise ValueError(f"status {args.status!r} requires --reviewer and --reason")
            if change_args["reviewed_at"] is None:
                change_args["reviewed_at"] = iso(now_utc())[:10]
        record = build_source_record(**change_args)
        saved = study.add_source(record, request_id=args.request_id)
        emit_mutation(study, saved, args=args, command="source add", always_json=True)
        return 0
    if action == "update":
        changes = _source_changes_from_args(args)
        if args.status is not None and args.status != "draft":
            if not args.reviewer or not args.reason:
                raise ValueError(f"status {args.status!r} requires --reviewer and --reason")
            changes.setdefault("review_identity", args.reviewer)
            changes.setdefault("review_reason", args.reason)
            changes.setdefault("reviewed_at", iso(now_utc())[:10])
        elif args.reviewer is not None:
            changes["review_identity"] = args.reviewer
        if args.reason is not None:
            changes["review_reason"] = args.reason
        if "licence" in changes:
            existing = study.get_source(args.id)
            if existing is None:
                raise ValueError(f"unknown source {args.id}")
            changes["licence"] = {**(existing.get("licence") or {}), **changes["licence"]}
        saved = study.update_source(args.id, changes, request_id=args.request_id)
        emit_mutation(study, saved, args=args, command="source update", always_json=True)
        return 0
    if action == "set-status":
        saved = study.set_source_status(
            args.id, args.status, args.reviewer, args.reason,
            superseded_by=args.superseded_by, request_id=args.request_id,
        )
        emit_mutation(study, saved, args=args, command="source set-status", always_json=True)
        return 0
    if action == "check-claim":
        requirements = {"claim_type": args.claim_type}
        for field in ("subject", "topic", "api", "api_version", "implementation", "implementation_version"):
            value = getattr(args, field)
            if value is not None:
                requirements[field] = value
        result = study.check_claim(requirements, flatten_values(args.source))
        if args.json:
            print_json(result)
        elif result["supported"]:
            print("Claim supported: " + ", ".join(result["source_ids"]))
        else:
            raise ValueError("; ".join(result["errors"]))
        if not result["supported"]:
            raise ValueError("; ".join(result["errors"]))
        return 0
    if action == "export":
        document = export_sources_document(study._source_records())
        if args.output:
            output = Path(args.output)
            if not output.is_absolute():
                output = study.root / output
            write_json(output, document)
            print(output.relative_to(study.root) if output.is_relative_to(study.root) else output)
        else:
            print_json(document)
        return 0
    if action == "render":
        written = study.render_sources()
        relative = [str(path.relative_to(study.root)) for path in written]
        result = {"written": relative}
        postconditions = build_command_postconditions(study, "source render", args, result)
        envelope = mutation_envelope(
            study, result, command="source render", postconditions=postconditions,
            outcome="rendered",
        )
        if args.json:
            print_json(cli_payload(result, envelope))
        else:
            for item in relative:
                print(item)
        return 0
    if action == "check":
        result = study.check_source_views()
        if args.json:
            print_json(result)
        elif result["ok"]:
            print(f"OK: {result['count']} source record(s), generated views fresh")
        else:
            problems = []
            if not result["resources_json"]["fresh"]:
                problems.append("resources.json is stale/missing")
            if not result["resources_md"]["fresh"]:
                problems.append("resources.md is stale/missing")
            problems.extend(result["registry_errors"])
            raise ValueError("; ".join(problems[:20]))
        if not result["ok"]:
            problems = []
            if not result["resources_json"]["fresh"]:
                problems.append("resources.json is stale/missing")
            if not result["resources_md"]["fresh"]:
                problems.append("resources.md is stale/missing")
            problems.extend(result["registry_errors"])
            raise ValueError("; ".join(problems[:20]))
        return 0
    if action == "import":
        path = Path(args.file)
        if not path.is_absolute():
            path = study.root / path
        if not path.is_file():
            raise ValueError(f"source import file does not exist: {args.file}")
        try:
            document = load_json(path)
        except Exception as error:
            raise ValueError(f"invalid source import JSON: {error}") from error
        imported = study.import_sources(document, merge=args.merge, request_id=args.request_id)
        postconditions = build_command_postconditions(study, "source import", args, imported)
        envelope = mutation_envelope(
            study, imported, command="source import", postconditions=postconditions,
        )
        if args.json:
            print_json(cli_payload(imported, envelope))
        else:
            print(f"Imported {len(imported.get('sources', []))} source record(s)")
        return 0
    raise ValueError(f"unknown source action {action}")


def register_pace_parser(sub) -> None:
    pace = sub.add_parser(
        "pace", help="enforceable pacing state machine: phases, extensions, overload, prerequisite repair"
    )
    actions = pace.add_subparsers(dest="pace_action", required=True)

    status = actions.add_parser("status", help="show current session phase, budget, extensions, overload, and repair status")
    status.add_argument("--json", action="store_true")

    phase = actions.add_parser("phase", help="transition the active learn session to a legal phase")
    phase.add_argument(
        "--phase", required=True, choices=["orientation", "instruction", "consolidation", "assessment"],
        help="target phase; use finish to close the session",
    )
    phase.add_argument("--reason", default=None)
    phase.add_argument("--target", default=None)
    phase.add_argument("--json", action="store_true")
    add_request_id(phase)

    extend = actions.add_parser("extend", help="record an explicit learner-approved time/depth extension or override")
    extend.add_argument("--type", dest="override_type", default="time", choices=["time", "depth"])
    extend.add_argument("--reason", required=True)
    extend.add_argument(
        "--learner-approved", action="store_true",
        help="explicit learner approval (required); never inferred",
    )
    extend.add_argument("--approved-by", default="learner")
    extend.add_argument(
        "--minutes", type=float, default=None,
        help=f"time-extension increment in minutes (default/bound: policy pacing.extension_minutes)",
    )
    extend.add_argument("--json", action="store_true")
    add_request_id(extend)

    overload = actions.add_parser("overload", help="report learner overload; stops new material and moves to consolidation")
    overload.add_argument("--concept", required=True)
    overload.add_argument("--reason", required=True)
    overload.add_argument("--target", default=None)
    overload.add_argument("--json", action="store_true")
    add_request_id(overload)

    repair = actions.add_parser("repair", help="record a bounded prerequisite or one overload repair/consolidation cycle")
    repair.add_argument("--kind", default="prerequisite", choices=["prerequisite", "overload"])
    repair.add_argument("--prerequisite", default=None)
    repair.add_argument("--concept", default=None)
    repair.add_argument("--target", default=None)
    repair.add_argument("--minutes", type=float, default=None)
    repair.add_argument("--reason", default="")
    repair.add_argument("--json", action="store_true")
    add_request_id(repair)


def register_health_parser(sub) -> None:
    health = sub.add_parser(
        "health",
        help="maintainer-facing project-health summary/JSON, validated health event writer, backfill, and view render",
    )
    health.add_argument("--json", action="store_true")
    actions = health.add_subparsers(dest="health_action")
    status = actions.add_parser("status", help="read-only project-health summary/JSON")
    status.add_argument("--json", action="store_true")
    backfill = actions.add_parser(
        "backfill", help="idempotently backfill historical canonical project-health events with audit record",
    )
    backfill.add_argument("--reason", default="project-health event backfill")
    backfill.add_argument("--actor", default="maintainer")
    backfill.add_argument("--json", action="store_true")
    add_request_id(backfill)
    record = actions.add_parser(
        "record", help="record one strictly validated canonical project-health event",
    )
    record.add_argument("--type", required=True, choices=list(HEALTH_EVENT_TYPE_ORDER))
    record.add_argument("--message", required=True)
    record.add_argument("--targets", type=comma_targets, default=[])
    record.add_argument(
        "--data-json", required=True,
        help="JSON object satisfying the canonical health event schema for --type",
    )
    record.add_argument("--standalone", action="store_true")
    record.add_argument("--json", action="store_true")
    add_request_id(record)
    render = actions.add_parser("render", help="regenerate artifacts/project-health.html and data from SQLite")
    render.add_argument("--json", action="store_true")


def run_health(study, args) -> int:
    action = getattr(args, "health_action", None)
    if action in {None, "status"}:
        payload = study.health_payload()
        if getattr(args, "json", False):
            print_json(payload)
        else:
            print(study.health_summary_text(payload) if hasattr(study, "health_summary_text") else payload)
        return 0
    if action == "backfill":
        result = study.health_backfill(
            reason=args.reason, actor=args.actor, request_id=args.request_id,
        )
        emit_mutation(
            study, result, args=args, command="health backfill",
            text=(
                f"Project-health backfill: {result.get('events_created', 0)} event(s) created"
                + (f", audit run {result.get('run_id')}" if result.get("run_id") else
                   " (no changes; already reconciled)")
            ),
            outcome="no_change" if not result.get("applied") else None,
        )
        return 0
    if action == "record":
        try:
            data = json.loads(args.data_json)
        except json.JSONDecodeError as error:
            raise ValueError(f"invalid --data-json: {error}") from error
        if not isinstance(data, dict):
            raise ValueError("--data-json must be a JSON object")
        result = study.health_record(
            args.type, args.message, args.targets, data, args.standalone,
            request_id=args.request_id,
        )
        emit_mutation(
            study, result, args=args, command="health record", always_json=True,
        )
        return 0
    if action == "render":
        result = study.health_render()
        postconditions = build_command_postconditions(study, "health render", args, result)
        envelope = mutation_envelope(
            study, result, command="health render", postconditions=postconditions,
            outcome="rendered",
        )
        if getattr(args, "json", False):
            print_json(cli_payload(result, envelope))
        else:
            for item in result["written"]:
                print(item)
        return 0
    raise ValueError(f"unknown health action {action}")


def run_pace(study, args) -> int:
    action = args.pace_action
    if action == "status":
        result = study.pacing_status()
        if args.json:
            print_json(result)
            return 0
        if result.get("legacy"):
            print(f"Pacing: {result.get('label')} (phase state machine grandfathered)")
            return 0
        budget = result.get("budget") or {}
        overload = result.get("overload") or {}
        repair = result.get("prerequisite_repair") or {}
        print(
            f"Phase: {result.get('phase')} | active {budget.get('engaged_seconds', 0)}s "
            f"(checkpoint {budget.get('effective_checkpoint_seconds', 0)}s, "
            f"hard limit {budget.get('effective_hard_limit_seconds', 0)}s, "
            f"remaining {budget.get('remaining_seconds', 0)}s, overrun {budget.get('overrun_seconds', 0)}s) | "
            f"extensions {budget.get('extensions_count', 0)}/{budget.get('max_extensions', 0)} | "
            f"overload {'active' if overload.get('active') else 'none'} | "
            f"prerequisite repairs {repair.get('cycles', 0)}/{repair.get('effective_max_cycles', repair.get('max_cycles', 0))} "
            f"({repair.get('used_minutes', 0)}m/{repair.get('effective_budget_minutes', repair.get('budget_minutes', 0))}m)"
        )
        return 0
    if action == "phase":
        result = study.pace_phase(
            args.phase, reason=args.reason, target=args.target, request_id=args.request_id,
        )
        emit_mutation(
            study, result, args=args, command="pace phase",
            text=f"Phase {result['from_phase']} -> {result['to_phase']}: {result['reason']}",
        )
        return 0
    if action == "extend":
        result = study.pace_extend(
            override_type=args.override_type, reason=args.reason,
            learner_approved=bool(args.learner_approved), minutes=args.minutes,
            approved_by=args.approved_by, request_id=args.request_id,
        )
        text = (
            f"Learner-approved time extension +{result['minutes']:g}m "
            f"({result['extensions_count']}/{result['max_extensions']})"
            if result["override_type"] == "time" else
            f"Learner-approved depth override ({result['extensions_count']}/{result['max_extensions']})"
        )
        emit_mutation(study, result, args=args, command="pace extend", text=text)
        return 0
    if action == "overload":
        result = study.pace_overload(
            concept=args.concept, reason=args.reason, target=args.target,
            request_id=args.request_id,
        )
        emit_mutation(
            study, result, args=args, command="pace overload",
            text=(
                f"Learner overload recorded for {result['concept']}; phase {result['phase']}; "
                f"repair cycle {'available' if result.get('repair_cycle_available') else 'unavailable'}"
            ),
        )
        return 0
    if action == "repair":
        result = study.pace_repair(
            kind=args.kind, prerequisite=args.prerequisite, concept=args.concept,
            target=args.target, minutes=args.minutes, reason=args.reason,
            request_id=args.request_id,
        )
        if result.get("repair_type") == "overload":
            text = (
                f"Overload repair/consolidation cycle recorded for {result['concept']} "
                f"({result['repair_cycles_used']}/{result['repair_cycle_limit']})"
            )
        else:
            text = (
                f"Prerequisite repair {result['minutes']:g}m for {result['prerequisite']} recorded "
                f"({result['used_minutes']}m/{result['budget_minutes']}m, cycle {result['cycles']}/{result['max_cycles']})"
            )
        emit_mutation(study, result, args=args, command="pace repair", text=text)
        return 0
    raise ValueError(f"unknown pace action {action}")


def register_research_parser(sub) -> None:
    research = sub.add_parser(
        "research", help="research workflow: draft, validate, independently review, publish, and export knowledge packs"
    )
    actions = research.add_subparsers(dest="research_action", required=True)

    listing = actions.add_parser("list", help="list knowledge packs with effective trust/freshness status")
    listing.add_argument("--subject")
    listing.add_argument("--status", choices=list(PACK_STATUSES))
    listing.add_argument("--target")
    listing.add_argument("--json", action="store_true")

    show = actions.add_parser("show", help="show one knowledge pack with revisions, reviews, and trust state")
    show.add_argument("--target", required=True)
    show.add_argument("--revision", type=int, default=None)
    show.add_argument("--json", action="store_true")

    validate = actions.add_parser("validate", help="validate pack schema, claims, locators, licences, conflicts, and freshness")
    validate.add_argument("--target", default=None)
    validate.add_argument("--revision", type=int, default=None)
    validate.add_argument("--file", default=None, help="validate an authored pack JSON file before import")
    validate.add_argument("--json", action="store_true")

    imp = actions.add_parser("import", help="import an authored knowledge pack JSON file as a new draft revision")
    imp.add_argument("--file", required=True)
    imp.add_argument("--json", action="store_true")
    add_request_id(imp)

    review = actions.add_parser("review", help="submit a fresh independent technical review result for a draft revision")
    review.add_argument("--target", required=True)
    review.add_argument("--revision", type=int, required=True)
    review.add_argument("--reviewer-file", required=True)
    review.add_argument("--json", action="store_true")
    add_request_id(review)

    publish = actions.add_parser("publish", help="maintainer publishes an independently reviewed revision as active/trusted")
    publish.add_argument("--target", required=True)
    publish.add_argument("--revision", type=int, required=True)
    publish.add_argument("--maintainer", required=True)
    publish.add_argument("--reason", required=True)
    publish.add_argument("--json", action="store_true")
    add_request_id(publish)

    quarantine = actions.add_parser("quarantine", help="withdraw/quarantine a pack revision and invalidate dependents")
    quarantine.add_argument("--target", required=True)
    quarantine.add_argument("--revision", type=int, default=None)
    quarantine.add_argument("--reason", required=True)
    quarantine.add_argument("--actor", default="maintainer")
    quarantine.add_argument("--json", action="store_true")
    add_request_id(quarantine)

    check = actions.add_parser("check", help="check pack trust, freshness, validation, and export-view freshness")
    check.add_argument("--json", action="store_true")

    export = actions.add_parser("export", help="emit deterministic knowledge_packs/export.json document")
    export.add_argument("--output", default=None)

    render = actions.add_parser("render", help="regenerate knowledge_packs/export.json from SQLite")
    render.add_argument("--json", action="store_true")

    restore = actions.add_parser("restore", help="transactionally import a knowledge_packs/export.json rollback document")
    restore.add_argument("--file", required=True)
    restore.add_argument("--merge", action="store_true")
    restore.add_argument("--json", action="store_true")
    add_request_id(restore)


def run_research(study, args) -> int:
    action = args.research_action
    if action == "list":
        items = study.knowledge_pack_list(
            subject=args.subject, status=args.status, target=args.target,
        )
        if args.json:
            print_json(items)
        else:
            for item in items:
                print(
                    f"{item['pack_id']}\t{item.get('status')}\t{item.get('effective_status')}\t"
                    f"active={item.get('active_revision')}\tlatest={item.get('latest_revision')}"
                )
        return 0
    if action == "show":
        print_json(study.knowledge_pack_show(args.target, revision=args.revision))
        return 0
    if action == "validate":
        if args.file:
            if args.target or args.revision is not None:
                raise ValueError("use either --file or --target/--revision for research validate")
            path = Path(args.file)
            if not path.is_absolute():
                path = study.root / path
            if not path.is_file():
                raise ValueError(f"knowledge pack file does not exist: {args.file}")
            try:
                record = load_json(path)
            except Exception as error:
                raise ValueError(f"invalid knowledge pack JSON: {error}") from error
            errors = study._pack_validate(record, check_sources_fresh=True)
            result = {
                "ok": not errors,
                "file": args.file,
                "pack_id": record.get("pack_id") if isinstance(record, dict) else None,
                "target": record.get("target") if isinstance(record, dict) else None,
                "errors": errors,
            }
        else:
            if not args.target:
                raise ValueError("research validate requires --target or --file")
            result = study.knowledge_pack_validate(args.target, revision=args.revision)
        if args.json:
            print_json(result)
        elif result["ok"]:
            label = result.get("pack_id") or result.get("file")
            print(f"OK: {label} validated")
        if not result["ok"]:
            raise ValueError("; ".join(result["errors"][:20]))
        return 0
    if action == "import":
        path = Path(args.file)
        if not path.is_absolute():
            path = study.root / path
        if not path.is_file():
            raise ValueError(f"knowledge pack file does not exist: {args.file}")
        try:
            record = load_json(path)
        except Exception as error:
            raise ValueError(f"invalid knowledge pack JSON: {error}") from error
        result = study.import_knowledge_pack(record, request_id=args.request_id)
        emit_mutation(study, result, args=args, command="research import", always_json=True)
        return 0
    if action == "review":
        path = Path(args.reviewer_file)
        if not path.is_absolute():
            path = study.root / path
        if not path.is_file():
            raise ValueError(f"knowledge pack reviewer result file does not exist: {args.reviewer_file}")
        try:
            result = load_json(path)
        except Exception as error:
            raise ValueError(f"invalid knowledge pack reviewer JSON: {error}") from error
        outcome = study.review_knowledge_pack(
            args.target, args.revision, result, request_id=args.request_id,
        )
        revision = outcome["revision_record"]
        emit_mutation(
            study, outcome, args=args, command="research review",
            text=(
                f"Knowledge pack {revision['pack_id']} r{revision['revision']}: "
                f"review {outcome['review']['decision']} -> status {revision['status']}"
            ),
        )
        return 0
    if action == "publish":
        outcome = study.publish_knowledge_pack(
            args.target, args.revision, args.maintainer, args.reason,
            request_id=args.request_id,
        )
        revision = outcome["revision_record"]
        emit_mutation(
            study, outcome, args=args, command="research publish",
            text=f"Knowledge pack {revision['pack_id']} r{revision['revision']} published as active",
        )
        return 0
    if action == "quarantine":
        outcome = study.quarantine_knowledge_pack(
            args.target, args.reason, revision=args.revision, actor=args.actor,
            request_id=args.request_id,
        )
        revision = outcome["revision_record"]
        emit_mutation(
            study, outcome, args=args, command="research quarantine",
            text=f"Knowledge pack {revision['pack_id']} r{revision['revision']} quarantined",
        )
        return 0
    if action == "check":
        result = study.check_knowledge_packs()
        if args.json:
            print_json(result)
        elif result["ok"]:
            print(
                f"OK: {result['count']} knowledge pack(s), export view fresh, all active packs trusted"
            )
        if not result["ok"]:
            problems = list(result["errors"])
            for entry in result["stale_or_untrusted"]:
                if not entry.get("trusted"):
                    problems.append(
                        f"{entry['pack_id']}: "
                        + "; ".join(entry.get("reasons") or ["untrusted"])
                    )
            if not problems:
                problems.append("knowledge pack check failed (untrusted or stale pack)")
            raise ValueError("; ".join(problems[:20]))
        return 0
    if action == "render":
        written = study.render_knowledge_packs()
        relative = [str(path.relative_to(study.root)) for path in written]
        result = {"written": relative}
        postconditions = build_command_postconditions(study, "research render", args, result)
        envelope = mutation_envelope(
            study, result, command="research render", postconditions=postconditions,
            outcome="rendered",
        )
        if args.json:
            print_json(cli_payload(result, envelope))
        else:
            for item in relative:
                print(item)
        return 0
    if action == "export":
        document = study.export_knowledge_packs_document()
        if args.output:
            output = Path(args.output)
            if not output.is_absolute():
                output = study.root / output
            write_json(output, document)
            print(output.relative_to(study.root) if output.is_relative_to(study.root) else output)
        else:
            print_json(document)
        return 0
    if action == "restore":
        path = Path(args.file)
        if not path.is_absolute():
            path = study.root / path
        if not path.is_file():
            raise ValueError(f"knowledge pack export file does not exist: {args.file}")
        try:
            document = load_json(path)
        except Exception as error:
            raise ValueError(f"invalid knowledge pack export JSON: {error}") from error
        result = study.restore_knowledge_packs(
            document, merge=args.merge, request_id=args.request_id,
        )
        emit_mutation(
            study, result, args=args, command="research restore", always_json=True,
            display={
                "inserted": result["inserted"],
                "count": len(result["document"].get("packs", [])),
            },
        )
        return 0
    raise ValueError(f"unknown research action {action}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("validate")
    sync = sub.add_parser("sync")
    sync.add_argument("--json", action="store_true")
    add_request_id(sync)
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
    start.add_argument("--json", action="store_true")
    add_request_id(start)
    readiness = sub.add_parser(
        "readiness", help="read-only start-time readiness check for trusted knowledge and taught scope"
    )
    readiness.add_argument("--target", required=True, type=comma_targets, help="subtopic ID(s), comma-separated")
    readiness.add_argument(
        "--mode", default="revise", choices=["learn", "revise", "interview"],
        help="intended session mode (default: revise)",
    )
    readiness.add_argument("--json", action="store_true")
    preflight = sub.add_parser("preflight", help="gather and record mandatory lesson preflight context")
    preflight.add_argument("--target", required=True)
    preflight.add_argument(
        "--depth", default="safe", choices=list(PREFLIGHT_DEPTHS),
        help="requested lesson depth (default: safe)",
    )
    preflight.add_argument("--json", action="store_true")
    add_request_id(preflight)
    pause = sub.add_parser("pause")
    pause.add_argument("--json", action="store_true")
    add_request_id(pause)
    resume = sub.add_parser("resume")
    resume.add_argument("--json", action="store_true")
    add_request_id(resume)
    note = sub.add_parser("note")
    note.add_argument("--target", required=True)
    note.add_argument("--text", required=True)
    note.add_argument("--source", action="append", default=[], help="approved source ID(s), repeatable or comma-separated")
    note.add_argument("--json", action="store_true")
    add_request_id(note)
    card = sub.add_parser("flashcard")
    card.add_argument("--target", required=True)
    card.add_argument("--front", required=True)
    card.add_argument("--back", required=True)
    card.add_argument("--source", action="append", default=[], help="approved source ID(s), repeatable or comma-separated")
    card.add_argument("--json", action="store_true")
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
    assess.add_argument(
        "--preview", action="store_true",
        help="revise-only unscored preview: marks the assessment diagnostic, bypasses revise taught-ledger scope, and never affects mastery/confidence/scheduling",
    )
    assess.add_argument("--json", action="store_true")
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
    gate.add_argument("--json", action="store_true")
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
    finish.add_argument("--json", action="store_true")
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
    content_set.add_argument("--json", action="store_true")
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
    correction.add_argument("--pack", action="append", default=[], help="knowledge pack ID/target whose dependent content/evidence must be re-evaluated")
    correction.add_argument("--actor", default="maintainer")
    correction.add_argument("--json", action="store_true")
    add_request_id(correction)
    external = sub.add_parser("external")
    external.add_argument("--targets", required=True, type=comma_targets)
    external.add_argument("--minutes", type=int, required=True)
    external.add_argument("--note", required=True)
    external.add_argument("--json", action="store_true")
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
    artifact.add_argument("--json", action="store_true")
    add_request_id(artifact)
    event = sub.add_parser("event")
    event.add_argument("--type", required=True)
    event.add_argument("--message", required=True)
    event.add_argument("--targets", type=comma_targets, default=[])
    event.add_argument("--standalone", action="store_true")
    event.add_argument(
        "--data-json", default=None,
        help="optional JSON object payload (strictly validated for canonical project-health event types)",
    )
    event.add_argument("--json", action="store_true")
    add_request_id(event)
    retime = sub.add_parser("retime")
    retime.add_argument("--session")
    retime.add_argument("--minutes", type=int)
    retime.add_argument("--reason", default="")
    retime.add_argument("--all", action="store_true")
    retime.add_argument("--json", action="store_true")
    add_request_id(retime)
    dashboard = sub.add_parser("dashboard")
    dashboard.add_argument("--json", action="store_true")
    register_health_parser(sub)
    register_glossary_parser(sub)
    register_source_parser(sub)
    register_research_parser(sub)
    register_pace_parser(sub)
    return parser


def main(argv=None, root: Path = ROOT) -> int:
    args = build_parser().parse_args(argv)
    try:
        study = Study(root)
        if args.command == "validate":
            errors = study.validate()
            if errors:
                raise ValueError("\n".join(errors))
            print(f"OK: {len(study.index)} subtopics, prerequisites, sources, and state validated")
        elif args.command == "sync":
            added, archived = study.sync(request_id=args.request_id)
            result = {"added": added, "archived": archived}
            emit_mutation(
                study, result, args=args, command="sync",
                text=f"Synchronized: {added} added, {archived} archived",
            )
        elif args.command == "status":
            print(study.status_text())
        elif args.command == "current":
            session = study.current_session()
            if not session:
                print("No active session")
            else:
                payload = {
                    key: session[key] for key in ("id", "mode", "status", "targets", "started_at")
                }
                payload["last_event"] = session["events"][-1] if session["events"] else None
                payload.update(study.pacing_current_payload(session))
                print_json(payload)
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
        elif args.command == "readiness":
            result = study.readiness(args.target, mode=args.mode)
            if args.json:
                print_json(result)
            else:
                print(study.readiness_summary(result))
        elif args.command == "preflight":
            record = study.preflight(args.target, args.depth, request_id=args.request_id)
            emit_mutation(
                study, record, args=args, command="preflight",
                text=study.preflight_summary(record),
            )
        elif args.command == "start":
            session = study.start(args.mode, args.targets, request_id=args.request_id, depth=args.depth)
            emit_mutation(
                study, session, args=args, command="start", always_json=True,
                outcome="reused" if session.get("reused") else None,
            )
        elif args.command == "pause":
            emit_mutation(study, study.pause(request_id=args.request_id), args=args, command="pause", always_json=True)
        elif args.command == "resume":
            emit_mutation(study, study.resume(request_id=args.request_id), args=args, command="resume", always_json=True)
        elif args.command == "note":
            result = study.note(
                args.target, args.text, request_id=args.request_id,
                sources=coerce_sources(args.source),
            )
            emit_mutation(study, result, args=args, command="note", text="Note recorded")
        elif args.command == "flashcard":
            result = study.flashcard(
                args.target, args.front, args.back, request_id=args.request_id,
                sources=coerce_sources(args.source),
            )
            emit_mutation(study, result, args=args, command="flashcard", always_json=True)
        elif args.command == "due-cards":
            print_json(study.due_cards(args.all))
        elif args.command == "assess":
            unseen_scenario = {"unseen": True, "seen": False, "unknown": None}[args.scenario]
            result = study.assess(
                args.target, args.score, args.question, args.answer, args.kind, args.hints,
                args.card, request_id=args.request_id, concept=args.concept,
                context=args.context, concepts=args.concepts,
                independence=args.independence, unseen_scenario=unseen_scenario,
                follow_up=args.follow_up, teaching_session_id=args.teaching_session,
                teaching_timestamp=args.taught_at, preview=args.preview,
            )
            emit_mutation(study, result, args=args, command="assess", always_json=True)
        elif args.command == "recompute-evidence":
            report = study.recompute_evidence(
                request_id=args.request_id, force=args.force, trigger="cli"
            )
            if report.get("applied"):
                text = (
                    f"Evidence recomputed: {report['evidence_count']} record(s), "
                    f"{report['legacy_mapped_count']} legacy mapped, "
                    f"{report['changed_count']} subtopic metric change(s), run {report['run_id']}"
                )
            else:
                text = (
                    f"No evidence recompute applied ({report.get('skipped_reason', 'already current')}): "
                    f"{report.get('evidence_count', 0)} record(s)"
                )
            emit_mutation(study, report, args=args, command="recompute-evidence", text=text)
        elif args.command == "gate":
            result = study.gate(args.subject, args.milestone, args.score, args.notes, request_id=args.request_id)
            emit_mutation(study, result, args=args, command="gate", always_json=True)
        elif args.command == "finish":
            result = study.finish(
                args.summary, args.interrupted, request_id=args.request_id,
                override=args.override, override_reason=args.override_reason,
                maintainer=args.maintainer,
            )
            emit_mutation(study, result, args=args, command="finish", always_json=True)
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
            summary = study.verification_summary(result) if hasattr(study, "verification_summary") else (
                f"Verification {result['verification_id']}: {result['status']} "
                f"(verified={result['verified']}, automated_passed={result['automated_passed']})"
            )
            emit_mutation(study, result, args=args, command=args.command, text=summary)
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
                        marker = (
                            "TEACHING_ALLOWED"
                            if item.get("teaching_allowed")
                            else f"NON-TEACHING ({item.get('trust_label')}; NOT teaching material)"
                        )
                        print(
                            f"{item['content_id']}\t{item['content_type']}\t{item['status']}\t"
                            f"{item['target']}\t{marker}"
                        )
            elif args.content_action == "show":
                print_json(study.content_show(args.id))
            elif args.content_action == "set-status":
                result = study.content_set_status(
                    args.id, args.status, args.reviewer, args.reason,
                    request_id=args.request_id,
                )
                emit_mutation(
                    study, result, args=args, command="content set-status", always_json=True,
                )
            elif args.content_action == "migrate-legacy":
                report = study.content_migrate_legacy(request_id=args.request_id)
                emit_mutation(
                    study, report, args=args, command="content migrate-legacy",
                    text=(
                        f"Legacy content migration: {report.get('migrated', 0)} item(s) registered as "
                        f"{report.get('status')}"
                    ),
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
            emit_mutation(study, record, args=args, command="misconception", always_json=True)
        elif args.command == "correction":
            record = study.correction(
                args.reason,
                content_ids=flatten_values(args.content_id),
                targets=flatten_values(args.target),
                paths=flatten_values(args.path),
                terms=flatten_values(args.term),
                evidence_ids=flatten_values(args.evidence_id),
                packs=flatten_values(args.pack),
                actor=args.actor,
                request_id=args.request_id,
            )
            emit_mutation(
                study, record, args=args, command="correction",
                text=(
                    f"Correction {record['correction_id']}: {len(record['affected_content'])} content item(s) stale, "
                    f"{len(record['affected_assessments'])} assessment(s) flagged for re-evaluation, "
                    f"{len(record['affected_sessions'])} session(s) linked"
                ),
            )
        elif args.command == "external":
            result = study.external(args.targets, args.minutes, args.note, request_id=args.request_id)
            emit_mutation(study, result, args=args, command="external", always_json=True)
        elif args.command == "artifact":
            result = study.artifact(
                args.target, args.path, args.standalone, request_id=args.request_id,
                sources=coerce_sources(args.source),
                test_evidence=build_test_evidence(root, args),
            )
            emit_mutation(study, result, args=args, command="artifact", text="Artifact recorded")
        elif args.command == "event":
            event_data = None
            if args.data_json is not None:
                try:
                    event_data = json.loads(args.data_json)
                except json.JSONDecodeError as error:
                    raise ValueError(f"invalid --data-json: {error}") from error
                if not isinstance(event_data, dict):
                    raise ValueError("--data-json must be a JSON object")
            result = study.event(
                args.type, args.message, args.targets, args.standalone,
                request_id=args.request_id, data=event_data,
            )
            emit_mutation(study, result, args=args, command="event", text="Event recorded")
        elif args.command == "retime":
            results = study.retime(args.session, args.minutes, args.reason, args.all, request_id=args.request_id)
            postconditions = build_command_postconditions(study, "retime", args, results)
            envelope = mutation_envelope(
                study, results, command="retime", postconditions=postconditions,
            )
            if args.json:
                print_json(cli_payload(results, envelope))
            else:
                print_json(results)
        elif args.command == "health":
            run_health(study, args)
        elif args.command == "dashboard":
            path = study.generate_dashboard()
            relative = str(path.relative_to(study.root))
            result = {"path": relative}
            postconditions = build_command_postconditions(study, "dashboard", args, result)
            envelope = mutation_envelope(
                study, result, command="dashboard", postconditions=postconditions,
                outcome="rendered",
            )
            if args.json:
                print_json(cli_payload(result, envelope))
            else:
                print(relative)
        elif args.command == "pace":
            run_pace(study, args)
        elif args.command == "glossary":
            run_glossary(study, args)
        elif args.command == "source":
            run_source(study, args)
        elif args.command == "research":
            run_research(study, args)
    except Exception as error:
        if wants_error_json(args):
            print_json(failure_payload(error, command=command_label(args)))
        print(f"Error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
