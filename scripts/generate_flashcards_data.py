#!/usr/bin/env python3
"""Generate artifacts/flashcards-data.js for the flashcards practice page.

Reads the recorded study state and writes a static, self-contained data file the
page loads as a <script> (fetch() is unavailable under file://). Rerun after any
study event that changes flashcards or mastery:

    python3 scripts/generate_flashcards_data.py

The page never writes learning evidence back; scheduling thresholds are copied
from policy.json for display and grouping only.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SOURCES = {
    "flashcards": ROOT / "state" / "flashcards.json",
    "curriculum": ROOT / "curriculum.json",
    "policy": ROOT / "policy.json",
    "progress": ROOT / "state" / "progress.json",
}
OUTPUT = ROOT / "artifacts" / "flashcards-data.js"

CARD_FIELDS = ("id", "target", "front", "back", "due_at", "interval_days", "streak", "created_at")
POLICY_FIELDS = ("due_soon_days", "stale_assessment_days", "weak_level")
MASTERY_FIELDS = ("mastery", "confidence", "last_score", "last_assessed_at", "recall_streak", "lapses")


def load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"warning: missing {path.relative_to(ROOT)}; continuing without it", file=sys.stderr)
        return {}


def main() -> int:
    flashcards = load(SOURCES["flashcards"])
    curriculum = load(SOURCES["curriculum"])
    policy = load(SOURCES["policy"])
    progress = load(SOURCES["progress"])

    subjects = [
        {
            "id": subject["id"],
            "title": subject["title"],
            "order": subject.get("order", 0),
            "topics": [
                {
                    "id": topic["id"],
                    "title": topic["title"],
                    "order": topic.get("order", 0),
                    "subtopics": [
                        {"id": subtopic["id"], "title": subtopic["title"]}
                        for subtopic in topic.get("subtopics", [])
                    ],
                }
                for topic in subject.get("topics", [])
            ],
        }
        for subject in curriculum.get("subjects", [])
    ]

    cards = [
        {field: card.get(field) for field in CARD_FIELDS}
        for card in flashcards.get("cards", [])
        if card.get("id") and card.get("front") and card.get("back")
    ]

    subtopic_progress = progress.get("subtopics", {})
    mastery = {
        target: {field: entry.get(field) for field in MASTERY_FIELDS}
        for target, entry in subtopic_progress.items()
    }

    policy_out = {field: policy.get("review", {}).get(field) for field in POLICY_FIELDS}
    policy_out["weak_level"] = policy.get("mastery", {}).get("weak_level")

    payload = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "title": curriculum.get("title", "CS Core Curriculum"),
        "subjects": subjects,
        "cards": cards,
        "mastery": mastery,
        "policy": policy_out,
    }

    body = json.dumps(payload, ensure_ascii=False, indent=1)
    OUTPUT.write_text(f"window.FLASHCARDS_DATA = {body};\n", encoding="utf-8")
    print(f"wrote {OUTPUT.relative_to(ROOT)} ({len(cards)} cards, {len(mastery)} subtopics)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
