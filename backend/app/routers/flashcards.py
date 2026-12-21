"""REST endpoints for Flashcards and deterministic 0-4 SRS reviews."""

from contextlib import closing
from pathlib import Path
import sqlite3
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.db import connect_db, utc_now_iso
from app.domain.srs import DEFAULT_REVIEW_POLICY, apply_flashcard_review
from app.routers.common import (
    ensure_subject_exists,
    ensure_subtopic_in_subject,
    get_db_path,
    load_json,
)
from app.schemas import (
    FlashcardCreate,
    FlashcardResponse,
    FlashcardReviewRequest,
    FlashcardReviewResponse,
    FlashcardUpdate,
    SchedulingDelta,
)

router = APIRouter(prefix="/api/flashcards", tags=["flashcards"])


def _row_to_card(row: sqlite3.Row) -> FlashcardResponse:
    return FlashcardResponse(
        id=row["id"],
        subject_id=row["subject_id"],
        subtopic_id=row["subtopic_id"],
        front=row["front"],
        back=row["back"],
        interval_days=int(row["interval_days"]),
        streak=int(row["streak"]),
        due_at=row["due_at"],
        last_score=float(row["last_score"]) if row["last_score"] is not None else None,
        last_reviewed_at=row["last_reviewed_at"],
        archived=bool(row["archived"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _review_policy(con: sqlite3.Connection) -> dict[str, object]:
    row = con.execute("SELECT value_json FROM policy_config WHERE key = 'review'").fetchone()
    if row is None:
        return DEFAULT_REVIEW_POLICY
    parsed = load_json(row["value_json"], None)
    return parsed if isinstance(parsed, dict) else DEFAULT_REVIEW_POLICY


@router.get("", response_model=list[FlashcardResponse])
def list_flashcards(
    subject_id: str | None = Query(default=None),
    subtopic_id: str | None = Query(default=None),
    due_only: bool = Query(default=False),
    include_archived: bool = Query(default=False),
    db_path: Path = Depends(get_db_path),
) -> list[FlashcardResponse]:
    now_iso = utc_now_iso()
    clauses: list[str] = [] if include_archived else ["archived = 0"]
    params: list[object] = []
    if subject_id is not None:
        clauses.append("subject_id = ?")
        params.append(subject_id)
    if subtopic_id is not None:
        clauses.append("subtopic_id = ?")
        params.append(subtopic_id)
    if due_only:
        clauses.append("(due_at IS NULL OR due_at <= ?)")
        params.append(now_iso)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with closing(connect_db(db_path)) as con:
        rows = con.execute(
            f"""
            SELECT * FROM flashcards
            {where_sql}
            ORDER BY CASE WHEN due_at IS NULL THEN 0 ELSE 1 END, due_at ASC, created_at ASC, id ASC
            """,
            params,
        ).fetchall()
        return [_row_to_card(row) for row in rows]


@router.post("", response_model=FlashcardResponse, status_code=status.HTTP_201_CREATED)
def create_flashcard(
    payload: FlashcardCreate,
    db_path: Path = Depends(get_db_path),
) -> FlashcardResponse:
    now_iso = utc_now_iso()
    card_id = payload.id or f"card-{uuid.uuid4().hex[:12]}"
    try:
        with closing(connect_db(db_path)) as con:
            with con:
                ensure_subject_exists(con, payload.subject_id)
                if payload.subtopic_id is not None:
                    ensure_subtopic_in_subject(con, payload.subject_id, payload.subtopic_id)
                con.execute(
                    """
                    INSERT INTO flashcards (
                        id, subject_id, subtopic_id, front, back,
                        interval_days, streak, due_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 1, 0, ?, ?, ?)
                    """,
                    (
                        card_id,
                        payload.subject_id,
                        payload.subtopic_id,
                        payload.front,
                        payload.back,
                        payload.due_at,
                        now_iso,
                        now_iso,
                    ),
                )
                row = con.execute("SELECT * FROM flashcards WHERE id = ?", (card_id,)).fetchone()
                return _row_to_card(row)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Flashcard '{card_id}' already exists",
        ) from exc


@router.patch("/{card_id}", response_model=FlashcardResponse)
def update_flashcard(
    card_id: str,
    payload: FlashcardUpdate,
    db_path: Path = Depends(get_db_path),
) -> FlashcardResponse:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            row = con.execute("SELECT * FROM flashcards WHERE id = ?", (card_id,)).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"Flashcard '{card_id}' not found")
            updates = payload.model_dump(exclude_unset=True)
            subtopic_id = row["subtopic_id"]
            if "subtopic_id" in updates:
                subtopic_id = updates["subtopic_id"]
                if subtopic_id is not None:
                    ensure_subtopic_in_subject(con, row["subject_id"], subtopic_id)
            con.execute(
                """
                UPDATE flashcards
                SET subtopic_id = ?, front = ?, back = ?, archived = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    subtopic_id,
                    updates.get("front", row["front"]),
                    updates.get("back", row["back"]),
                    int(bool(updates["archived"])) if "archived" in updates and updates["archived"] is not None else row["archived"],
                    now_iso,
                    card_id,
                ),
            )
            updated = con.execute("SELECT * FROM flashcards WHERE id = ?", (card_id,)).fetchone()
            return _row_to_card(updated)


@router.delete("/{card_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_flashcard(card_id: str, db_path: Path = Depends(get_db_path)) -> Response:
    with closing(connect_db(db_path)) as con:
        with con:
            con.execute("UPDATE glossary_terms SET card_id = NULL WHERE card_id = ?", (card_id,))
            cur = con.execute("DELETE FROM flashcards WHERE id = ?", (card_id,))
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail=f"Flashcard '{card_id}' not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{card_id}/review", response_model=FlashcardReviewResponse)
def review_flashcard(
    card_id: str,
    payload: FlashcardReviewRequest,
    db_path: Path = Depends(get_db_path),
) -> FlashcardReviewResponse:
    with closing(connect_db(db_path)) as con:
        with con:
            row = con.execute("SELECT * FROM flashcards WHERE id = ?", (card_id,)).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"Flashcard '{card_id}' not found")
            if bool(row["archived"]):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Cannot review archived flashcard '{card_id}'",
                )
            prev_streak = int(row["streak"])
            prev_interval = int(row["interval_days"])
            prev_due = row["due_at"]
            schedule = apply_flashcard_review(
                streak=prev_streak,
                score=payload.score,
                policy=_review_policy(con),
            )
            con.execute(
                """
                UPDATE flashcards
                SET streak = ?, interval_days = ?, due_at = ?, last_score = ?,
                    last_reviewed_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    schedule.streak,
                    schedule.interval_days,
                    schedule.due_at,
                    float(payload.score),
                    schedule.last_reviewed_at,
                    schedule.last_reviewed_at,
                    card_id,
                ),
            )
            updated = con.execute("SELECT * FROM flashcards WHERE id = ?", (card_id,)).fetchone()
            return FlashcardReviewResponse(
                card=_row_to_card(updated),
                delta=SchedulingDelta(
                    score=payload.score,
                    previous_streak=prev_streak,
                    new_streak=schedule.streak,
                    previous_interval_days=prev_interval,
                    new_interval_days=schedule.interval_days,
                    previous_due_at=prev_due,
                    new_due_at=schedule.due_at,
                ),
            )
