"""REST endpoints for Subject-scoped subtopic markdown notes."""

from contextlib import closing
from pathlib import Path
import sqlite3
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.db import connect_db, utc_now_iso
from app.routers.common import (
    ensure_subject_exists,
    ensure_subtopic_in_subject,
    get_db_path,
)
from app.schemas import NoteResponse, NoteUpsert

router = APIRouter(prefix="/api/subjects/{subject_id}/notes", tags=["notes"])


def _row_to_note(row: sqlite3.Row) -> NoteResponse:
    return NoteResponse(
        id=row["id"],
        subject_id=row["subject_id"],
        subtopic_id=row["subtopic_id"],
        title=row["title"],
        content_markdown=row["content_markdown"],
        source_path=row["source_path"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


@router.get("", response_model=list[NoteResponse])
def list_notes(subject_id: str, db_path: Path = Depends(get_db_path)) -> list[NoteResponse]:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        rows = con.execute(
            "SELECT * FROM notes WHERE subject_id = ? ORDER BY subtopic_id ASC",
            (subject_id,),
        ).fetchall()
        return [_row_to_note(row) for row in rows]


@router.get("/{subtopic_id}", response_model=NoteResponse)
def get_note(
    subject_id: str,
    subtopic_id: str,
    db_path: Path = Depends(get_db_path),
) -> NoteResponse:
    with closing(connect_db(db_path)) as con:
        ensure_subject_exists(con, subject_id)
        ensure_subtopic_in_subject(con, subject_id, subtopic_id, status_code=404)
        row = con.execute(
            "SELECT * FROM notes WHERE subject_id = ? AND subtopic_id = ?",
            (subject_id, subtopic_id),
        ).fetchone()
        if row is None:
            raise HTTPException(
                status_code=404,
                detail=f"Note for subtopic '{subtopic_id}' not found in subject '{subject_id}'",
            )
        return _row_to_note(row)


@router.put("/{subtopic_id}", response_model=NoteResponse)
def upsert_note(
    subject_id: str,
    subtopic_id: str,
    payload: NoteUpsert,
    db_path: Path = Depends(get_db_path),
) -> NoteResponse:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            ensure_subtopic_in_subject(con, subject_id, subtopic_id, status_code=404)
            note_id = f"note-{uuid.uuid4().hex[:12]}"
            con.execute(
                """
                INSERT INTO notes (
                    id, subject_id, subtopic_id, title, content_markdown, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(subject_id, subtopic_id) DO UPDATE SET
                    title = excluded.title,
                    content_markdown = excluded.content_markdown,
                    updated_at = excluded.updated_at
                """,
                (
                    note_id,
                    subject_id,
                    subtopic_id,
                    payload.title,
                    payload.content_markdown,
                    now_iso,
                    now_iso,
                ),
            )
            row = con.execute(
                "SELECT * FROM notes WHERE subject_id = ? AND subtopic_id = ?",
                (subject_id, subtopic_id),
            ).fetchone()
            return _row_to_note(row)


@router.delete("/{subtopic_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_note(
    subject_id: str,
    subtopic_id: str,
    db_path: Path = Depends(get_db_path),
) -> Response:
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            ensure_subtopic_in_subject(con, subject_id, subtopic_id, status_code=404)
            cur = con.execute(
                "DELETE FROM notes WHERE subject_id = ? AND subtopic_id = ?",
                (subject_id, subtopic_id),
            )
            if cur.rowcount == 0:
                raise HTTPException(
                    status_code=404,
                    detail=f"Note for subtopic '{subtopic_id}' not found in subject '{subject_id}'",
                )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
