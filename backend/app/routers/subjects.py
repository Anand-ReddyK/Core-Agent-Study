"""REST endpoints for Subjects and atomic JSON Subject import."""

from contextlib import closing
from pathlib import Path
import sqlite3
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.db import connect_db, utc_now_iso
from app.domain.dag import DagValidationError, validate_prerequisites_dag
from app.routers.common import (
    canonical_term_key,
    cleanup_orphan_sources,
    dedupe_preserve_order,
    dump_json,
    ensure_subject_exists,
    get_db_path,
    load_json,
    replace_list_rows,
)
from app.schemas import (
    MasteryMilestoneDef,
    StudyCadence,
    SubjectCreate,
    SubjectGoal,
    SubjectImportRequest,
    SubjectResponse,
    SubjectStats,
    SubjectUpdate,
)

router = APIRouter(prefix="/api/subjects", tags=["subjects"])


def _compute_stats(con: sqlite3.Connection, subject_id: str, now_iso: str) -> SubjectStats:
    topic_count = con.execute(
        "SELECT COUNT(*) FROM topics WHERE subject_id = ?", (subject_id,)
    ).fetchone()[0]
    subtopic_count = con.execute(
        "SELECT COUNT(*) FROM subtopics WHERE subject_id = ?", (subject_id,)
    ).fetchone()[0]
    notes_count = con.execute(
        "SELECT COUNT(*) FROM notes WHERE subject_id = ?", (subject_id,)
    ).fetchone()[0]
    due_flashcard_count = con.execute(
        """
        SELECT COUNT(*) FROM flashcards
        WHERE subject_id = ? AND archived = 0 AND (due_at IS NULL OR due_at <= ?)
        """,
        (subject_id, now_iso),
    ).fetchone()[0]
    avg_row = con.execute(
        """
        SELECT AVG(mastery) FROM progress_subtopics
        WHERE subject_id = ? AND archived = 0
        """,
        (subject_id,),
    ).fetchone()[0]
    active_session = con.execute(
        "SELECT 1 FROM sessions WHERE subject_id = ? AND status = 'active' LIMIT 1",
        (subject_id,),
    ).fetchone()
    latest_candidates = [
        con.execute(
            "SELECT MAX(updated_at) FROM sessions WHERE subject_id = ?", (subject_id,)
        ).fetchone()[0],
        con.execute(
            "SELECT MAX(updated_at) FROM notes WHERE subject_id = ?", (subject_id,)
        ).fetchone()[0],
        con.execute(
            "SELECT MAX(last_reviewed_at) FROM flashcards WHERE subject_id = ?", (subject_id,)
        ).fetchone()[0],
        con.execute(
            "SELECT MAX(timestamp) FROM assessment_evidence WHERE subject_id = ?", (subject_id,)
        ).fetchone()[0],
    ]
    non_null = [ts for ts in latest_candidates if ts]
    return SubjectStats(
        topic_count=int(topic_count),
        subtopic_count=int(subtopic_count),
        notes_count=int(notes_count),
        due_flashcard_count=int(due_flashcard_count),
        average_mastery=round(float(avg_row), 4) if avg_row is not None else 0.0,
        has_active_session=active_session is not None,
        latest_activity_at=max(non_null) if non_null else None,
    )


def _row_to_subject(con: sqlite3.Connection, row: sqlite3.Row, now_iso: str) -> SubjectResponse:
    raw_goal = load_json(row["goal_json"], {})
    raw_cadence = load_json(row["cadence_json"], {})
    raw_milestones = load_json(row["milestones_json"], [])
    return SubjectResponse(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        order_index=row["order_index"],
        goal=SubjectGoal.model_validate(raw_goal if isinstance(raw_goal, dict) else {}),
        cadence=StudyCadence.model_validate(raw_cadence if isinstance(raw_cadence, dict) else {}),
        milestones=[
            MasteryMilestoneDef.model_validate(item)
            for item in (raw_milestones if isinstance(raw_milestones, list) else [])
        ],
        stats=_compute_stats(con, row["id"], now_iso),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


@router.get("", response_model=list[SubjectResponse])
def list_subjects(db_path: Path = Depends(get_db_path)) -> list[SubjectResponse]:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        rows = con.execute(
            "SELECT * FROM subjects ORDER BY order_index ASC, title ASC, id ASC"
        ).fetchall()
        return [_row_to_subject(con, row, now_iso) for row in rows]


@router.post("", response_model=SubjectResponse, status_code=status.HTTP_201_CREATED)
def create_subject(
    payload: SubjectCreate,
    db_path: Path = Depends(get_db_path),
) -> SubjectResponse:
    now_iso = utc_now_iso()
    try:
        with closing(connect_db(db_path)) as con:
            with con:
                con.execute(
                    """
                    INSERT INTO subjects (
                        id, title, description, order_index,
                        goal_json, cadence_json, milestones_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        payload.id,
                        payload.title,
                        payload.description,
                        payload.order_index,
                        dump_json(payload.goal.model_dump()),
                        dump_json(payload.cadence.model_dump()),
                        dump_json([m.model_dump() for m in payload.milestones]),
                        now_iso,
                        now_iso,
                    ),
                )
                con.execute(
                    "INSERT INTO glossaries (subject_id, schema_version, updated_at) VALUES (?, 1, ?)",
                    (payload.id, now_iso),
                )
                row = ensure_subject_exists(con, payload.id)
                return _row_to_subject(con, row, now_iso)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Subject '{payload.id}' already exists",
        ) from exc


@router.post("/import", response_model=SubjectResponse, status_code=status.HTTP_201_CREATED)
def import_subject(
    payload: SubjectImportRequest,
    db_path: Path = Depends(get_db_path),
) -> SubjectResponse:
    now_iso = utc_now_iso()
    subject = payload.subject
    subject_id = subject.id

    with closing(connect_db(db_path)) as con:
        try:
            with con:
                if con.execute("SELECT 1 FROM subjects WHERE id = ?", (subject_id,)).fetchone():
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Subject '{subject_id}' already exists",
                    )

                con.execute(
                    """
                    INSERT INTO subjects (
                        id, title, description, order_index,
                        goal_json, cadence_json, milestones_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        subject_id,
                        subject.title,
                        subject.description,
                        subject.order_index,
                        dump_json(subject.goal.model_dump()),
                        dump_json(subject.cadence.model_dump()),
                        dump_json([m.model_dump() for m in subject.milestones]),
                        now_iso,
                        now_iso,
                    ),
                )
                con.execute(
                    "INSERT INTO glossaries (subject_id, schema_version, updated_at) VALUES (?, 1, ?)",
                    (subject_id, now_iso),
                )

                subject_source_ids: set[str] = set()
                for idx, src in enumerate(payload.sources):
                    existing_src = con.execute(
                        "SELECT id FROM sources WHERE id = ?", (src.id,)
                    ).fetchone()
                    if existing_src is None:
                        con.execute(
                            """
                            INSERT INTO sources (
                                id, authority_type, evidence_quality, status, title, url,
                                accessed_at, reviewed_at, review_by, implementation,
                                license_name, legacy, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                src.id,
                                src.authority_type,
                                src.evidence_quality,
                                src.status,
                                src.title,
                                src.url,
                                src.accessed_at,
                                src.reviewed_at,
                                src.review_by,
                                src.implementation,
                                src.license_name,
                                int(src.legacy),
                                now_iso,
                                now_iso,
                            ),
                        )
                        replace_list_rows(con, "source_apis", "source_id", src.id, "api", src.apis)
                        replace_list_rows(
                            con, "source_capabilities", "source_id", src.id, "capability", src.capabilities
                        )
                        replace_list_rows(con, "source_topics", "source_id", src.id, "topic", src.topics)
                    con.execute(
                        "INSERT OR IGNORE INTO source_subjects (source_id, subject_id, position) VALUES (?, ?, ?)",
                        (src.id, subject_id, idx),
                    )
                    subject_source_ids.add(src.id)

                subtopic_ids: set[str] = set()
                prereq_edges: dict[str, list[str]] = {}
                for t_idx, topic in enumerate(payload.topics):
                    con.execute(
                        """
                        INSERT INTO topics (id, subject_id, title, description, order_index, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            topic.id,
                            subject_id,
                            topic.title,
                            topic.description,
                            topic.order_index if topic.order_index else t_idx,
                            now_iso,
                            now_iso,
                        ),
                    )
                    for s_idx, subtopic in enumerate(topic.subtopics):
                        if subtopic.id in subtopic_ids:
                            raise HTTPException(
                                status_code=400, detail=f"Duplicate subtopic ID '{subtopic.id}'"
                            )
                        for src_id in subtopic.source_ids:
                            if src_id not in subject_source_ids:
                                raise HTTPException(
                                    status_code=400,
                                    detail=f"Source '{src_id}' referenced by '{subtopic.id}' is not linked to subject '{subject_id}'",
                                )
                        con.execute(
                            """
                            INSERT INTO subtopics (
                                id, subject_id, topic_id, title, description, order_index,
                                tier, safe_practical, outcomes_json, source_ids_json,
                                created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                subtopic.id,
                                subject_id,
                                topic.id,
                                subtopic.title,
                                subtopic.description,
                                subtopic.order_index if subtopic.order_index else s_idx,
                                subtopic.tier,
                                int(subtopic.safe_practical),
                                dump_json(subtopic.outcomes),
                                dump_json(subtopic.source_ids),
                                now_iso,
                                now_iso,
                            ),
                        )
                        con.execute(
                            """
                            INSERT INTO progress_subtopics (subtopic_id, subject_id, updated_at)
                            VALUES (?, ?, ?)
                            """,
                            (subtopic.id, subject_id, now_iso),
                        )
                        subtopic_ids.add(subtopic.id)
                        prereq_edges[subtopic.id] = dedupe_preserve_order(subtopic.prerequisites)

                try:
                    validate_prerequisites_dag(prereq_edges, subtopic_ids)
                except DagValidationError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc

                for subtopic_id, prereqs in prereq_edges.items():
                    con.executemany(
                        """
                        INSERT INTO subtopic_prerequisites (subtopic_id, prerequisite_id, position)
                        VALUES (?, ?, ?)
                        """,
                        [(subtopic_id, prereq, idx) for idx, prereq in enumerate(prereqs)],
                    )

                card_ids: set[str] = set()
                for card in payload.flashcards:
                    if card.subtopic_id is not None and card.subtopic_id not in subtopic_ids:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Flashcard references unknown subtopic '{card.subtopic_id}' in subject '{subject_id}'",
                        )
                    card_id = card.id or f"card-{uuid.uuid4().hex[:12]}"
                    con.execute(
                        """
                        INSERT INTO flashcards (
                            id, subject_id, subtopic_id, front, back,
                            interval_days, streak, due_at, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            card_id,
                            subject_id,
                            card.subtopic_id,
                            card.front,
                            card.back,
                            card.interval_days,
                            card.streak,
                            card.due_at,
                            now_iso,
                            now_iso,
                        ),
                    )
                    card_ids.add(card_id)

                for pos, term in enumerate(payload.glossary_terms):
                    if term.card_id is not None and term.card_id not in card_ids:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Glossary term '{term.term}' references unknown card '{term.card_id}' in subject '{subject_id}'",
                        )
                    if (
                        term.introduced_subtopic_id is not None
                        and term.introduced_subtopic_id not in subtopic_ids
                    ):
                        raise HTTPException(
                            status_code=400,
                            detail=f"Glossary term '{term.term}' references unknown subtopic '{term.introduced_subtopic_id}'",
                        )
                    for ref_sub in term.used_in:
                        if ref_sub not in subtopic_ids:
                            raise HTTPException(
                                status_code=400,
                                detail=f"Glossary term '{term.term}' used_in references unknown subtopic '{ref_sub}'",
                            )
                    for src_id in term.source_ids:
                        if src_id not in subject_source_ids:
                            raise HTTPException(
                                status_code=400,
                                detail=f"Glossary term '{term.term}' references unlinked source '{src_id}'",
                            )
                    term_key = term.term_key or canonical_term_key(term.term)
                    cur = con.execute(
                        """
                        INSERT INTO glossary_terms (
                            subject_id, position, term_key, term, definition, tier,
                            card_id, introduced_subtopic_id, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            subject_id,
                            pos,
                            term_key,
                            term.term,
                            term.definition,
                            term.tier,
                            term.card_id,
                            term.introduced_subtopic_id,
                            now_iso,
                            now_iso,
                        ),
                    )
                    term_id = int(cur.lastrowid)
                    replace_list_rows(con, "glossary_aliases", "term_id", term_id, "alias", term.aliases)
                    con.executemany(
                        "INSERT INTO glossary_avoid (term_id, position, term, why) VALUES (?, ?, ?, ?)",
                        [(term_id, idx, a.term, a.why) for idx, a in enumerate(term.avoid)],
                    )
                    replace_list_rows(con, "glossary_sources", "term_id", term_id, "source_id", term.source_ids)
                    replace_list_rows(con, "glossary_used_in", "term_id", term_id, "subtopic_id", term.used_in)

                for note in payload.notes:
                    if note.subtopic_id not in subtopic_ids:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Note references unknown subtopic '{note.subtopic_id}' in subject '{subject_id}'",
                        )
                    con.execute(
                        """
                        INSERT INTO notes (id, subject_id, subtopic_id, title, content_markdown, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            f"note-{uuid.uuid4().hex[:12]}",
                            subject_id,
                            note.subtopic_id,
                            note.title,
                            note.content_markdown,
                            now_iso,
                            now_iso,
                        ),
                    )

                row = ensure_subject_exists(con, subject_id)
                return _row_to_subject(con, row, now_iso)
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Import failed integrity check: {exc}",
            ) from exc


@router.get("/{subject_id}", response_model=SubjectResponse)
def get_subject(subject_id: str, db_path: Path = Depends(get_db_path)) -> SubjectResponse:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        row = ensure_subject_exists(con, subject_id)
        return _row_to_subject(con, row, now_iso)


@router.patch("/{subject_id}", response_model=SubjectResponse)
def update_subject(
    subject_id: str,
    payload: SubjectUpdate,
    db_path: Path = Depends(get_db_path),
) -> SubjectResponse:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            row = ensure_subject_exists(con, subject_id)
            updates = payload.model_dump(exclude_unset=True)
            title = updates.get("title", row["title"])
            description = updates.get("description", row["description"])
            order_index = updates.get("order_index", row["order_index"])
            goal_json = (
                dump_json(payload.goal.model_dump())
                if payload.goal is not None
                else row["goal_json"]
            )
            cadence_json = (
                dump_json(payload.cadence.model_dump())
                if payload.cadence is not None
                else row["cadence_json"]
            )
            milestones_json = (
                dump_json([m.model_dump() for m in payload.milestones])
                if payload.milestones is not None
                else row["milestones_json"]
            )
            con.execute(
                """
                UPDATE subjects
                SET title = ?, description = ?, order_index = ?,
                    goal_json = ?, cadence_json = ?, milestones_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    title,
                    description,
                    order_index,
                    goal_json,
                    cadence_json,
                    milestones_json,
                    now_iso,
                    subject_id,
                ),
            )
            updated = ensure_subject_exists(con, subject_id)
            return _row_to_subject(con, updated, now_iso)


@router.delete("/{subject_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_subject(subject_id: str, db_path: Path = Depends(get_db_path)) -> Response:
    with closing(connect_db(db_path)) as con:
        with con:
            ensure_subject_exists(con, subject_id)
            con.execute("DELETE FROM subjects WHERE id = ?", (subject_id,))
            cleanup_orphan_sources(con)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
