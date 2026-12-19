#!/usr/bin/env python3
"""Generate artifacts/flashcards-data.js for the flashcards practice page.

Reads the authoritative SQLite store (``state/study.db``) and writes a static,
self-contained data file the page loads as a <script> (fetch() is unavailable
under file://). Rerun after any study event that changes flashcards or mastery:

    python3 scripts/generate_flashcards_data.py

The page never writes learning evidence back; scheduling thresholds are copied
from the policy document in SQLite for display and grouping only.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

OUTPUT = ROOT / "artifacts" / "flashcards-data.js"

CARD_FIELDS = ("id", "target", "front", "back", "due_at", "interval_days", "streak", "created_at")
POLICY_FIELDS = ("due_soon_days", "stale_assessment_days", "weak_level")
MASTERY_FIELDS = ("mastery", "confidence", "last_score", "last_assessed_at", "recall_streak", "lapses")


def generate(root: Path = ROOT) -> Path:
    """Build and write the data file from SQLite; returns the output path.

    Called by study.py after every state-changing command so the practice page
    never shows stale cards. Kept separate from main() so it can be imported;
    root is parameterised so tests can run against a temporary project.
    """
    from study_lib.core import Study

    study = Study(root)
    store = study.store
    flashcards = store.get_cards()
    curriculum = store.get_document("curriculum") or {}
    policy = store.get_document("policy") or {}
    progress = store.get_progress()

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

    trusted_card_ids = {
        item["content_id"].split(":", 1)[1]
        for item in store.list_content_items(content_type="flashcard", status="approved")
        if item.get("content_id", "").startswith("card:")
        and study.is_content_trusted(item)
    }
    cards = [
        {field: card.get(field) for field in CARD_FIELDS}
        for card in flashcards.get("cards", [])
        if card.get("id") and card.get("front") and card.get("back")
        and card.get("archived") is not True
        and card.get("id") in trusted_card_ids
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
    output = root / OUTPUT.relative_to(ROOT)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(f"window.FLASHCARDS_DATA = {body};\n", encoding="utf-8")
    return output


def main() -> int:
    output = generate()
    payload = json.loads(output.read_text(encoding="utf-8").split(" = ", 1)[1].rstrip(";\n"))
    print(f"wrote {output.relative_to(ROOT)} ({len(payload.get('cards', []))} cards, {len(payload.get('mastery', {}))} subtopics)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
