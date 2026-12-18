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
    add.add_argument("--backfill", action="store_true")
    add.add_argument("--session-id")
    add.add_argument("--timestamp")
    add.add_argument("--json", action="store_true")
    add.add_argument("--request-id", default=None)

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
    "use": _use,
    "render": _render,
}


def run_glossary(study, args) -> int:
    handler = GLOSSARY_HANDLERS.get(args.glossary_action)
    if handler is None:
        raise ValueError(f"unknown glossary action {args.glossary_action}")
    return handler(study, args)
