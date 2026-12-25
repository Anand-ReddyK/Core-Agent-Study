"""REST endpoints for Subject-scoped glossaries and terminology entries."""

from contextlib import closing
from pathlib import Path
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.db import connect_db, utc_now_iso
from app.routers.common import (
    canonical_term_key,
    ensure_subject_exists,
    ensure_subtopic_in_subject,
    get_db_path,
    replace_list_rows,
    validate_subject_sources,
)
from app.schemas import (
    AvoidTerm,
    GlossaryResponse,
    GlossaryTermCreate,
    GlossaryTermResponse,
    GlossaryTermUpdate,
)

router = APIRouter(prefix="/api/subjects/{subject_id}/glossary", tags=["glossaries"])


def _validate_term_refs(
    con: sqlite3.Connection,
    subject_id: str,
    *,
    card_id: str | None,
    introduced_subtopic_id: str | None,
    used_in: list[str] | None,
    source_ids: list[str] | None,
) -> None:
    if card_id is not None:
        card = con.execute(
            "SELECT id FROM flashcards WHERE id = ? AND subject_id = ?",
            (card_id, subject_id),
        ).fetchone()
        if card is None:
            raise HTTPException(
                status_code=400,
                detail=f"Flashcard '{card_id}' not found in subject '{subject_id}'",
            )
    if introduced_subtopic_id is not None:
        ensure_subtopic_in_subject(con, subject_id, introduced_subtopic_id)
    for sub_id in used_in or ():
        ensure_subtopic_in_subject(con, subject_id, sub_id)
    validate_subject_sources(con, subject_id, source_ids)


def _fetch_term_children(
    con: sqlite3.Connection,
    term_ids: list[int],
) -> tuple[
    dict[int, list[str]],
    dict[int, list[AvoidTerm]],
    dict[int, list[str]],
    dict[int, list[str]],
]:
    aliases: dict[int, list[str]] = {}
    avoid: dict[int, list[AvoidTerm]] = {}
    source_ids: dict[int, list[str]] = {}
    used_in: dict[int, list[str]] = {}
    if not term_ids:
        return aliases, avoid, source_ids, used_in

    placeholders = ",".join("?" for _ in term_ids)
    for r in con.execute(
        f"SELECT term_id, alias FROM glossary_aliases WHERE term_id IN ({placeholders}) ORDER BY term_id ASC, position ASC",
        term_ids,
    ).fetchall():
        aliases.setdefault(int(r["term_id"]), []).append(r["alias"])
    for r in con.execute(
        f"SELECT term_id, term, why FROM glossary_avoid WHERE term_id IN ({placeholders}) ORDER BY term_id ASC, position ASC",
        term_ids,
    ).fetchall():
        avoid.setdefault(int(r["term_id"]), []).append(AvoidTerm(term=r["term"], why=r["why"]))
    for r in con.execute(
        f"SELECT term_id, source_id FROM glossary_sources WHERE term_id IN ({placeholders}) ORDER BY term_id ASC, position ASC",
        term_ids,
    ).fetchall():
        source_ids.setdefault(int(r["term_id"]), []).append(r["source_id"])
    for r in con.execute(
        f"SELECT term_id, subtopic_id FROM glossary_used_in WHERE term_id IN ({placeholders}) ORDER BY term_id ASC, position ASC",
        term_ids,
    ).fetchall():
        used_in.setdefault(int(r["term_id"]), []).append(r["subtopic_id"])
    return aliases, avoid, source_ids, used_in


def _build_term_response(
    row: sqlite3.Row,
    aliases: dict[int, list[str]],
    avoid: dict[int, list[AvoidTerm]],
    source_ids: dict[int, list[str]],
    used_in: dict[int, list[str]],
) -> GlossaryTermResponse:
    tid = int(row["id"])
    return GlossaryTermResponse(
        id=tid,
        subject_id=row["subject_id"],
        term_key=row["term_key"],
        term=row["term"],
        definition=row["definition"],
        tier=row["tier"],
        cluster=row["cluster"],
        ambiguity_note=row["ambiguity_note"],
        card_id=row["card_id"],
        introduced_subtopic_id=row["introduced_subtopic_id"],
        introduced_session_id=row["introduced_session_id"],
        introduced_timestamp=row["introduced_timestamp"],
        archived=bool(row["archived"]),
        aliases=aliases.get(tid, []),
        avoid=avoid.get(tid, []),
        source_ids=source_ids.get(tid, []),
        used_in=used_in.get(tid, []),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_term(con: sqlite3.Connection, row: sqlite3.Row) -> GlossaryTermResponse:
    aliases, avoid, source_ids, used_in = _fetch_term_children(con, [int(row["id"])])
    return _build_term_response(row, aliases, avoid, source_ids, used_in)


@router.get("", response_model=GlossaryResponse)
def get_glossary(subject_id: str, db_path: Path = Depends(get_db_path)) -> GlossaryResponse:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        meta = con.execute(
            "SELECT schema_version, updated_at FROM glossaries WHERE subject_id = ?",
            (subject_id,),
        ).fetchone()
        rows = con.execute(
            "SELECT * FROM glossary_terms WHERE subject_id = ? ORDER BY position ASC, id ASC",
            (subject_id,),
        ).fetchall()
        aliases, avoid, source_ids, used_in = _fetch_term_children(
            con, [int(r["id"]) for r in rows]
        )
        return GlossaryResponse(
            subject_id=subject_id,
            schema_version=int(meta["schema_version"]) if meta else 1,
            updated_at=meta["updated_at"] if meta else None,
            terms=[_build_term_response(row, aliases, avoid, source_ids, used_in) for row in rows],
        )


@router.post("/terms", response_model=GlossaryTermResponse, status_code=status.HTTP_201_CREATED)
def create_term(
    subject_id: str,
    payload: GlossaryTermCreate,
    db_path: Path = Depends(get_db_path),
) -> GlossaryTermResponse:
    now_iso = utc_now_iso()
    term_key = payload.term_key or canonical_term_key(payload.term)
    try:
        with closing(connect_db(db_path)) as con:
            with con:
                ensure_subject_exists(con, subject_id)
                con.execute(
                    """
                    INSERT INTO glossaries (subject_id, schema_version, updated_at)
                    VALUES (?, 1, ?)
                    ON CONFLICT(subject_id) DO UPDATE SET updated_at = excluded.updated_at
                    """,
                    (subject_id, now_iso),
                )
                _validate_term_refs(
                    con,
                    subject_id,
                    card_id=payload.card_id,
                    introduced_subtopic_id=payload.introduced_subtopic_id,
                    used_in=payload.used_in,
                    source_ids=payload.source_ids,
                )
                next_pos = int(
                    con.execute(
                        "SELECT COALESCE(MAX(position), -1) + 1 FROM glossary_terms WHERE subject_id = ?",
                        (subject_id,),
                    ).fetchone()[0]
                )
                cur = con.execute(
                    """
                    INSERT INTO glossary_terms (
                        subject_id, position, term_key, term, definition, tier,
                        cluster, ambiguity_note,
                        card_id, introduced_subtopic_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        subject_id,
                        next_pos,
                        term_key,
                        payload.term,
                        payload.definition,
                        payload.tier,
                        payload.cluster,
                        payload.ambiguity_note,
                        payload.card_id,
                        payload.introduced_subtopic_id,
                        now_iso,
                        now_iso,
                    ),
                )
                term_id = int(cur.lastrowid)
                replace_list_rows(con, "glossary_aliases", "term_id", term_id, "alias", payload.aliases)
                con.executemany(
                    "INSERT INTO glossary_avoid (term_id, position, term, why) VALUES (?, ?, ?, ?)",
                    [(term_id, idx, a.term, a.why) for idx, a in enumerate(payload.avoid)],
                )
                replace_list_rows(con, "glossary_sources", "term_id", term_id, "source_id", payload.source_ids)
                replace_list_rows(con, "glossary_used_in", "term_id", term_id, "subtopic_id", payload.used_in)
                row = con.execute("SELECT * FROM glossary_terms WHERE id = ?", (term_id,)).fetchone()
                return _row_to_term(con, row)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Glossary term key '{term_key}' already exists in subject '{subject_id}'",
        ) from exc


@router.patch("/terms/{term_id}", response_model=GlossaryTermResponse)
def update_term(
    subject_id: str,
    term_id: int,
    payload: GlossaryTermUpdate,
    db_path: Path = Depends(get_db_path),
) -> GlossaryTermResponse:
    now_iso = utc_now_iso()
    try:
        with closing(connect_db(db_path)) as con:
            with con:
                ensure_subject_exists(con, subject_id)
                row = con.execute(
                    "SELECT * FROM glossary_terms WHERE id = ? AND subject_id = ?",
                    (term_id, subject_id),
                ).fetchone()
                if row is None:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Glossary term {term_id} not found in subject '{subject_id}'",
                    )
                updates = payload.model_dump(exclude_unset=True)
                card_id = updates["card_id"] if "card_id" in updates else row["card_id"]
                intro_id = (
                    updates["introduced_subtopic_id"]
                    if "introduced_subtopic_id" in updates
                    else row["introduced_subtopic_id"]
                )
                _validate_term_refs(
                    con,
                    subject_id,
                    card_id=card_id if "card_id" in updates else None,
                    introduced_subtopic_id=intro_id if "introduced_subtopic_id" in updates else None,
                    used_in=updates.get("used_in"),
                    source_ids=updates.get("source_ids"),
                )
                term_key = updates.get("term_key", row["term_key"])
                con.execute(
                    """
                    UPDATE glossary_terms
                    SET term_key = ?, term = ?, definition = ?, tier = ?,
                        cluster = ?, ambiguity_note = ?,
                        card_id = ?, introduced_subtopic_id = ?, archived = ?, updated_at = ?
                    WHERE id = ? AND subject_id = ?
                    """,
                    (
                        term_key,
                        updates.get("term", row["term"]),
                        updates.get("definition", row["definition"]),
                        updates.get("tier", row["tier"]),
                        updates.get("cluster", row["cluster"]),
                        updates.get("ambiguity_note", row["ambiguity_note"]),
                        card_id,
                        intro_id,
                        int(bool(updates["archived"])) if "archived" in updates else row["archived"],
                        now_iso,
                        term_id,
                        subject_id,
                    ),
                )
                if "aliases" in updates and payload.aliases is not None:
                    replace_list_rows(con, "glossary_aliases", "term_id", term_id, "alias", payload.aliases)
                if "avoid" in updates and payload.avoid is not None:
                    con.execute("DELETE FROM glossary_avoid WHERE term_id = ?", (term_id,))
                    con.executemany(
                        "INSERT INTO glossary_avoid (term_id, position, term, why) VALUES (?, ?, ?, ?)",
                        [(term_id, idx, a.term, a.why) for idx, a in enumerate(payload.avoid)],
                    )
                if "source_ids" in updates and payload.source_ids is not None:
                    replace_list_rows(con, "glossary_sources", "term_id", term_id, "source_id", payload.source_ids)
                if "used_in" in updates and payload.used_in is not None:
                    replace_list_rows(con, "glossary_used_in", "term_id", term_id, "subtopic_id", payload.used_in)
                con.execute(
                    "UPDATE glossaries SET updated_at = ? WHERE subject_id = ?",
                    (now_iso, subject_id),
                )
                updated = con.execute("SELECT * FROM glossary_terms WHERE id = ?", (term_id,)).fetchone()
                return _row_to_term(con, updated)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Glossary term update conflicts with existing key in subject '{subject_id}'",
        ) from exc


@router.delete("/terms/{term_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_term(
    subject_id: str,
    term_id: int,
    db_path: Path = Depends(get_db_path),
) -> Response:
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            cur = con.execute(
                "DELETE FROM glossary_terms WHERE id = ? AND subject_id = ?",
                (term_id, subject_id),
            )
            if cur.rowcount == 0:
                raise HTTPException(
                    status_code=404,
                    detail=f"Glossary term {term_id} not found in subject '{subject_id}'",
                )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
