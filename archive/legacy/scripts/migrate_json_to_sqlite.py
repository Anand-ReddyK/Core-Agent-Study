#!/usr/bin/env python3
"""Backfill or verify state/study.db from legacy JSON project records.

Usage:
    python3 scripts/migrate_json_to_sqlite.py [--root PATH] [--json]
    python3 scripts/migrate_json_to_sqlite.py --check
    python3 scripts/migrate_json_to_sqlite.py --recompute-evidence [--export-json]
    python3 scripts/migrate_json_to_sqlite.py --export-json
    python3 scripts/migrate_json_to_sqlite.py --inventory

Initial migration creates a temporary SQLite file and atomically moves it to
``state/study.db`` only after every source record imports and parity passes.
Re-running against an existing database imports only missing stable IDs and
reports any differences without duplicating or overwriting records. Original
JSON inputs are never modified by migration.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

from study_lib.migration import inventory_documents, migrate_root, verify_root  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT, help="project root containing state/ and sessions/")
    parser.add_argument("--json", action="store_true", help="print the structured migration report as JSON")
    parser.add_argument(
        "--check", action="store_true",
        help="exit non-zero when parity fails or source/database differences are reported",
    )
    parser.add_argument(
        "--export-json", action="store_true",
        help="after migration/verification, regenerate reproducible JSON compatibility files from SQLite",
    )
    parser.add_argument(
        "--export-output", type=Path, default=None,
        help="optional directory root for --export-json exports (defaults to --root)",
    )
    parser.add_argument(
        "--backup-dir", type=Path, default=None,
        help="copy legacy JSON inputs into this rollback directory before migrating",
    )
    parser.add_argument("--inventory", action="store_true", help="print the document classification inventory only")
    parser.add_argument(
        "--recompute-evidence", action="store_true",
        help="map legacy assessment evidence and recalculate derived mastery/confidence/review metrics",
    )
    parser.add_argument("--report", type=Path, default=None, help="also write the JSON report to this path")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    root = args.root.resolve()
    if args.inventory:
        print(json.dumps(inventory_documents(root), indent=2, ensure_ascii=False))
        return 0
    if args.check and (args.export_json or args.backup_dir or args.recompute_evidence):
        print(
            "Error: --check is read-only and cannot be combined with --export-json, --backup-dir, "
            "or --recompute-evidence",
            file=sys.stderr,
        )
        return 2
    try:
        if args.check:
            report = verify_root(root)
        else:
            report = migrate_root(
                root,
                export_json=args.export_json,
                backup_dir=args.backup_dir,
                export_output=args.export_output,
                recompute_evidence=args.recompute_evidence,
            )
    except Exception as error:  # noqa: BLE001 - CLI reports migration failures cleanly
        print(f"Migration failed: {error}", file=sys.stderr)
        return 2
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        parity = report["parity"]
        if report.get("mode") == "check":
            print(
                f"{'OK' if parity['ok'] and not report['difference_count'] else 'DIFFERENCES'}: "
                f"check {report['database']} (schema v{report['schema_version']}, "
                f"state v{report['state_version']}); differences {report['difference_count']}; "
                f"parity {'OK' if parity['ok'] else 'FAILED'} (read-only)"
            )
        else:
            mode = "initialized" if report.get("initialized") else "verified/updated"
            print(
                f"{'OK' if parity['ok'] and not report['difference_count'] else 'DIFFERENCES'}: "
                f"{mode} {report['database']} (schema v{report['schema_version']}, "
                f"state v{report['state_version']}); imported {report['inserted_total']} record(s), "
                f"skipped {report['skipped_total']}, differences {report['difference_count']}; "
                f"parity {'OK' if parity['ok'] else 'FAILED'}"
            )
        if report.get("exported_files"):
            print(f"Exported {len(report['exported_files'])} JSON compatibility file(s)")
        recompute = report.get("evidence_recompute")
        if recompute:
            if recompute.get("applied"):
                print(
                    f"Evidence recompute: {recompute.get('evidence_count', 0)} record(s), "
                    f"{recompute.get('legacy_mapped_count', 0)} legacy mapped, "
                    f"{recompute.get('changed_count', 0)} changed subtopic(s), "
                    f"run {recompute.get('run_id')}"
                )
            else:
                print(
                    f"Evidence recompute not applied: {recompute.get('skipped_reason', 'already current')}"
                )
    if args.check and (not report["parity"]["ok"] or report["difference_count"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
