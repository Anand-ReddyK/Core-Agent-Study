"""CLI registration and handlers for ``study.py glossary`` actions."""

from __future__ import annotations

import json

from .mutation import (
    build_command_postconditions,
    cli_payload,
    mutation_envelope,
)


def flatten_comma(values: list[str] | None) -> list[str]:
    items = []
    for value in values or []:
        for part in str(value).split(","):
            part = part.strip()
            if part:
                items.append(part)
    return items


def parse_avoid(values: list[str] | None) -> list[dict]:
    parsed = []
    for raw in values or []:
        if "|" not in raw:
            raise ValueError(f"invalid --avoid value {raw!r}; expected 'term|why'")
        term, why = raw.split("|", 1)
        parsed.append({"term": term.strip(), "why": why.strip()})
    return parsed


def print_json(data) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def register_glossary_parser(sub) -> None:
    glossary = sub.add_parser("glossary", help="per-subject glossary commands")
    actions = glossary.add_subparsers(dest="glossary_action", required=True)

    listing = actions.add_parser("list", help="list canonical terms compactly")
    listing.add_argument("--subject", required=True)
    listing.add_argument("--tier")
    listing.add_argument("--target")

    show = actions.add_parser("show", help="show full glossary entries as JSON")
    show.add_argument("--subject", required=True)
    show.add_argument("--terms", action="append", default=[])
    show.add_argument("--term", action="append", default=[])

    search = actions.add_parser("search", help="search glossary entries as JSON")
    search.add_argument("--subject", required=True)
    search.add_argument("--query", action="append", default=[])

    add = actions.add_parser("add", help="add a glossary term")
    add.add_argument("--subject", required=True)
    add.add_argument("--term", required=True)
    add.add_argument("--definition", required=True)
    add.add_argument("--tier", required=True)
    add.add_argument("--target", required=True)
    add.add_argument("--source", action="append", required=True)
    add.add_argument("--alias", action="append", default=[])
    add.add_argument("--avoid", action="append", default=[])
    add.add_argument("--card-id")
    add.add_argument("--card-exempt", action="store_true",
                     help="exempt a recognise-tier term from automatic terminology-card generation")
    add.add_argument("--card-exempt-reason")
    add.add_argument("--backfill", action="store_true")
    add.add_argument("--session-id")
    add.add_argument("--timestamp")
    add.add_argument("--json", action="store_true")
    add.add_argument("--request-id", default=None)

    update = actions.add_parser("update", help="update a glossary term lifecycle in place")
    update.add_argument("--subject", required=True)
    update.add_argument("--term", required=True)
    update.add_argument("--target")
    update.add_argument("--definition")
    update.add_argument("--tier")
    update.add_argument("--alias", action="append", default=None)
    update.add_argument("--clear-aliases", action="store_true")
    update.add_argument("--avoid", action="append", default=None)
    update.add_argument("--clear-avoid", action="store_true")
    update.add_argument("--source", action="append", default=None)
    update.add_argument("--card-exempt", dest="card_exempt", action="store_true", default=None)
    update.add_argument("--no-card-exempt", dest="card_exempt", action="store_false")
    update.add_argument("--card-exempt-reason")
    update.add_argument("--json", action="store_true")
    update.add_argument("--request-id", default=None)

    for archive_action, help_text in (
        ("archive", "archive a glossary term and retire its generated terminology card"),
        ("remove", "safe archive/removal alias for glossary archive"),
    ):
        archive = actions.add_parser(archive_action, help=help_text)
        archive.add_argument("--subject", required=True)
        archive.add_argument("--term", required=True)
        archive.add_argument("--target")
        archive.add_argument("--reason", required=True)
        archive.add_argument("--json", action="store_true")
        archive.add_argument("--request-id", default=None)

    reconcile = actions.add_parser(
        "reconcile", help="audit/reconcile legacy glossary terminology cards and links"
    )
    reconcile.add_argument("--reason", default="glossary terminology reconciliation")
    reconcile.add_argument("--actor", default="maintainer")
    reconcile.add_argument("--dry-run", action="store_true")
    reconcile.add_argument("--json", action="store_true")
    reconcile.add_argument("--request-id", default=None)

    use = actions.add_parser("use", help="mark glossary terms as used in a subtopic")
    use.add_argument("--subject", required=True)
    use.add_argument("--terms", action="append", default=[])
    use.add_argument("--term", action="append", default=[])
    use.add_argument("--target", required=True)
    use.add_argument("--json", action="store_true")
    use.add_argument("--request-id", default=None)

    render = actions.add_parser("render", help="generate per-subject glossary HTML pages")
    render.add_argument("--subject")
    render.add_argument("--json", action="store_true")


def _list(study, args) -> int:
    for term in study.glossary_list(args.subject, args.tier, args.target):
        print(term)
    return 0


def _show(study, args) -> int:
    requested = flatten_comma(args.terms) + flatten_comma(args.term)
    print_json(study.glossary_show(args.subject, requested))
    return 0


def _search(study, args) -> int:
    queries = flatten_comma(args.query)
    print_json(study.glossary_search(args.subject, queries))
    return 0


def _add(study, args) -> int:
    entry = study.glossary_add(
        subject_id=args.subject,
        term=args.term,
        definition=args.definition,
        tier=args.tier,
        target=args.target,
        sources=flatten_comma(args.source),
        aliases=flatten_comma(args.alias),
        avoid=parse_avoid(args.avoid),
        card_id=args.card_id,
        backfill=args.backfill,
        session_id=args.session_id,
        timestamp=args.timestamp,
        card_exempt=args.card_exempt,
        card_exempt_reason=args.card_exempt_reason,
        request_id=args.request_id,
    )
    postconditions = build_command_postconditions(study, "glossary add", args, entry)
    envelope = mutation_envelope(
        study, entry, command="glossary add", postconditions=postconditions,
    )
    if args.json:
        print_json(cli_payload(entry, envelope))
    else:
        print(f"Glossary term added: {entry['term']}")
    return 0


def _update(study, args) -> int:
    entry = study.glossary_update(
        args.subject,
        args.term,
        target=args.target,
        definition=args.definition,
        tier=args.tier,
        aliases=flatten_comma(args.alias) if args.alias is not None else None,
        clear_aliases=args.clear_aliases,
        avoid=parse_avoid(args.avoid) if args.avoid is not None else None,
        clear_avoid=args.clear_avoid,
        sources=flatten_comma(args.source) if args.source is not None else None,
        card_exempt=args.card_exempt,
        card_exempt_reason=args.card_exempt_reason,
        request_id=args.request_id,
    )
    postconditions = build_command_postconditions(study, "glossary update", args, entry)
    envelope = mutation_envelope(
        study, entry, command="glossary update", postconditions=postconditions,
    )
    if args.json:
        print_json(cli_payload(entry, envelope))
    else:
        print(f"Glossary term updated: {entry['term']}")
    return 0


def _archive(study, args) -> int:
    command = f"glossary {args.glossary_action}"
    if args.glossary_action == "remove":
        entry = study.glossary_remove(
            args.subject, args.term, args.reason, target=args.target,
            request_id=args.request_id,
        )
    else:
        entry = study.glossary_archive(
            args.subject, args.term, args.reason, target=args.target,
            request_id=args.request_id,
        )
    postconditions = build_command_postconditions(study, command, args, entry)
    envelope = mutation_envelope(
        study, entry, command=command, postconditions=postconditions,
    )
    if args.json:
        print_json(cli_payload(entry, envelope))
    else:
        print(f"Glossary term archived: {entry['term']}")
    return 0


def _reconcile(study, args) -> int:
    if args.dry_run:
        report = study.glossary_reconcile(
            reason=args.reason, actor=args.actor, trigger="dry_run", dry_run=True,
        )
        if args.json:
            print_json(report)
        else:
            print(
                f"Glossary reconciliation dry-run: {report['changes_count']} action(s), "
                f"{report['archived_cards']} archive(s), {report['created_cards']} create(s)"
            )
        return 0
    report = study.glossary_reconcile(
        reason=args.reason, actor=args.actor, trigger="cli",
        request_id=args.request_id,
    )
    outcome = "committed" if report.get("applied") else "no_change"
    postconditions = build_command_postconditions(
        study, "glossary reconcile", args, report,
    )
    envelope = mutation_envelope(
        study, report, command="glossary reconcile",
        postconditions=postconditions, outcome=outcome,
    )
    if args.json:
        print_json(cli_payload(report, envelope))
    else:
        print(
            f"Glossary reconciliation {report['reconciliation_id']}: "
            f"applied={report.get('applied')} archived={report.get('archived_cards', 0)} "
            f"created={report.get('created_cards', 0)} updated_terms={report.get('updated_terms', 0)}"
        )
    return 0


def _use(study, args) -> int:
    requested = flatten_comma(args.terms) + flatten_comma(args.term)
    entries = study.glossary_use(args.subject, requested, args.target, request_id=args.request_id)
    postconditions = build_command_postconditions(study, "glossary use", args, entries)
    envelope = mutation_envelope(
        study, entries, command="glossary use", postconditions=postconditions,
    )
    if args.json:
        print_json(cli_payload(entries, envelope))
    else:
        print("Glossary terms used: " + ", ".join(entry["term"] for entry in entries))
    return 0


def _render(study, args) -> int:
    paths = study.generate_glossary_pages(args.subject)
    relative = [str(path.relative_to(study.root)) for path in paths]
    result = {"subject": args.subject, "written": relative}
    postconditions = build_command_postconditions(study, "glossary render", args, result)
    envelope = mutation_envelope(
        study, result, command="glossary render", postconditions=postconditions,
        outcome="rendered",
    )
    if args.json:
        print_json(cli_payload(result, envelope))
    else:
        for item in relative:
            print(item)
    return 0


GLOSSARY_HANDLERS = {
    "list": _list,
    "show": _show,
    "search": _search,
    "add": _add,
    "update": _update,
    "archive": _archive,
    "remove": _archive,
    "reconcile": _reconcile,
    "use": _use,
    "render": _render,
}


def run_glossary(study, args) -> int:
    handler = GLOSSARY_HANDLERS.get(args.glossary_action)
    if handler is None:
        raise ValueError(f"unknown glossary action {args.glossary_action}")
    return handler(study, args)
