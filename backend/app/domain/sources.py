"""Source domain helpers shared by Source and Resource routers.

Source references are tracked per Subject across Resources, Glossary source
links, curriculum Subtopics, and Knowledge Pack claims. Keeping this knowledge
in one place keeps unlink/orphan cleanup rules consistent.
"""

from __future__ import annotations

import sqlite3

from app.db import load_json


def cleanup_orphan_sources(con: sqlite3.Connection) -> None:
    """Delete Source rows no longer linked to any Subject."""
    con.execute(
        """
        DELETE FROM sources
        WHERE id NOT IN (SELECT DISTINCT source_id FROM source_subjects)
        """
    )


def subject_source_in_use(
    con: sqlite3.Connection,
    subject_id: str,
    source_id: str,
) -> bool:
    """Return True when subject_id still references source_id anywhere."""
    if con.execute(
        "SELECT 1 FROM resources WHERE subject_id = ? AND source_id = ? LIMIT 1",
        (subject_id, source_id),
    ).fetchone():
        return True
    if con.execute(
        """
        SELECT 1 FROM glossary_sources gs
        JOIN glossary_terms gt ON gt.id = gs.term_id
        WHERE gt.subject_id = ? AND gs.source_id = ?
        LIMIT 1
        """,
        (subject_id, source_id),
    ).fetchone():
        return True
    for row in con.execute(
        "SELECT source_ids_json FROM subtopics WHERE subject_id = ?",
        (subject_id,),
    ).fetchall():
        source_ids = load_json(row["source_ids_json"], [])
        if isinstance(source_ids, list) and source_id in source_ids:
            return True
    for row in con.execute(
        """
        SELECT kpc.source_ids_json FROM knowledge_pack_claims kpc
        JOIN knowledge_packs kp ON kp.pack_id = kpc.pack_id
        WHERE kp.subject_id = ?
        """,
        (subject_id,),
    ).fetchall():
        source_ids = load_json(row["source_ids_json"], [])
        if isinstance(source_ids, list) and source_id in source_ids:
            return True
    return False


def unlink_source_from_subject(
    con: sqlite3.Connection,
    subject_id: str,
    source_id: str,
) -> None:
    """Remove one Subject link for a Source and clean up orphaned Source rows."""
    con.execute(
        "DELETE FROM source_subjects WHERE subject_id = ? AND source_id = ?",
        (subject_id, source_id),
    )
    cleanup_orphan_sources(con)


def detach_source_if_unused(
    con: sqlite3.Connection,
    subject_id: str,
    source_id: str,
) -> bool:
    """Unlink source_id from subject_id only when no reference remains there."""
    if subject_source_in_use(con, subject_id, source_id):
        return False
    unlink_source_from_subject(con, subject_id, source_id)
    return True
