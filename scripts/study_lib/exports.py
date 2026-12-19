"""Reproducible JSON/JSONL exports derived from the authoritative SQLite store."""

from __future__ import annotations

import json
from pathlib import Path

from .common import atomic_text, write_json
from .store import StudyStore

ALL_SCOPES = (
    "progress",
    "cards",
    "activity",
    "current_session",
    "sessions",
    "glossaries",
    "curriculum",
    "policy",
    "sources",
    "knowledge_packs",
    "health",
)


def export_store(store: StudyStore, *, root: Path | None = None,
                 scopes: list[str] | tuple[str, ...] | set[str] | None = None) -> list[Path]:
    """Write reproducible legacy JSON/JSONL views from the database.

    Files are regenerated atomically and are not read as authoritative state.
    """

    root = Path(root) if root is not None else store.root
    selected = set(ALL_SCOPES if scopes is None else scopes)
    written: list[Path] = []
    state_dir = root / "state"
    state_dir.mkdir(parents=True, exist_ok=True)

    if "progress" in selected:
        path = root / "state/progress.json"
        write_json(path, store.get_progress())
        written.append(path)
    if "cards" in selected:
        path = root / "state/flashcards.json"
        write_json(path, store.get_cards())
        written.append(path)
    if "activity" in selected:
        path = root / "state/activity.jsonl"
        events = store.list_events()
        text = "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events)
        atomic_text(path, text)
        written.append(path)
    if "current_session" in selected:
        path = root / "state/current_session.json"
        write_json(path, store.get_current_session_pointer())
        written.append(path)
    if "sessions" in selected:
        for session in store.list_sessions():
            relative = session.get("path") or f"sessions/{session['id']}.json"
            path = root / relative
            write_json(path, session)
            written.append(path)
    if "glossaries" in selected:
        for subject_id in store.list_glossary_subjects():
            data = store.get_glossary(subject_id)
            if data is not None:
                path = root / "glossary" / f"{subject_id}.json"
                write_json(path, data)
                written.append(path)
    if "curriculum" in selected:
        document = store.get_document("curriculum")
        if document is not None:
            path = root / "curriculum.json"
            write_json(path, document)
            written.append(path)
    if "policy" in selected:
        document = store.get_document("policy")
        if document is not None:
            path = root / "policy.json"
            write_json(path, document)
            written.append(path)
    if "sources" in selected:
        from .sources import export_sources_document, render_resources_markdown
        records = store.list_sources()
        path = root / "resources.json"
        write_json(path, export_sources_document(records))
        written.append(path)
        md_path = root / "resources.md"
        atomic_text(md_path, render_resources_markdown(records))
        written.append(md_path)
    if "knowledge_packs" in selected:
        from .knowledge_packs import export_knowledge_packs_document, knowledge_pack_policy
        with store._read_connection() as repo:
            document = export_knowledge_packs_document(repo)
        relative = knowledge_pack_policy(store.get_document("policy"))["export_path"]
        path = root / relative
        write_json(path, document)
        written.append(path)
    if "health" in selected:
        from .health import generate_project_health_files
        with store._read_connection() as repo:
            written.extend(generate_project_health_files(
                root, repo, store.get_document("curriculum"), store.get_document("policy"),
            ))
    return written
