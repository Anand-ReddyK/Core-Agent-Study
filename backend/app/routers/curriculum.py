"""REST endpoints for Curriculum trees, Topics, Subtopics, and prerequisite DAGs."""

from contextlib import closing
from pathlib import Path
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.db import connect_db, utc_now_iso
from app.domain.dag import DagValidationError, validate_prerequisites_dag
from app.errors import ApiProblem
from app.routers.common import (
    dedupe_preserve_order,
    dump_json,
    ensure_subject_exists,
    get_db_path,
    load_json,
    validate_subject_sources,
)
from app.schemas import (
    CurriculumTreeResponse,
    PrerequisitesUpdate,
    SubtopicCreate,
    SubtopicNode,
    SubtopicUpdate,
    TopicCreate,
    TopicNode,
    TopicUpdate,
)

router = APIRouter(tags=["curriculum"])


class ManualSubtopicCreate(SubtopicCreate):
    """Subtopic creation payload for manually authored Curriculum entries.

    The generic POST endpoint stays permissive for low-level legacy, recovery,
    and test-fixture callers that create records without outcomes. The manual
    Curriculum UI opts into the Intended Outcome requirement with this flag.
    """

    require_intended_outcomes: bool = False


def _has_descriptive_outcome(outcomes: dict[str, str]) -> bool:
    return any(
        isinstance(key, str) and key.strip() and isinstance(value, str) and value.strip()
        for key, value in outcomes.items()
    )


def _milestone_thresholds_for_subtopic(
    milestones: list[dict],
    subtopic_id: str,
    tier: str,
) -> dict[str, float]:
    thresholds: dict[str, float] = {}
    for milestone in milestones:
        if not isinstance(milestone, dict) or not milestone.get("id"):
            continue
        mid = str(milestone["id"])
        sub_map = milestone.get("subtopic_thresholds") or {}
        tier_map = milestone.get("tier_thresholds") or {}
        if subtopic_id in sub_map:
            thresholds[mid] = float(sub_map[subtopic_id])
        elif tier in tier_map:
            thresholds[mid] = float(tier_map[tier])
        elif milestone.get("default_level") is not None:
            thresholds[mid] = float(milestone["default_level"])
    return thresholds


def _build_subtopic_node(
    row: sqlite3.Row,
    prog: sqlite3.Row | None,
    milestones: list[dict],
    prereqs: list[str],
    has_note: bool,
    flashcard_count: int,
) -> SubtopicNode:
    return SubtopicNode(
        id=row["id"],
        subject_id=row["subject_id"],
        topic_id=row["topic_id"],
        title=row["title"],
        description=row["description"],
        order_index=row["order_index"],
        tier=row["tier"],
        outcomes=load_json(row["outcomes_json"], {}),
        source_ids=load_json(row["source_ids_json"], []),
        prerequisites=prereqs,
        mastery=float(prog["mastery"]) if prog else 0.0,
        confidence=float(prog["confidence"]) if prog else 0.0,
        assessments=int(prog["assessments"]) if prog else 0,
        last_assessed_at=prog["last_assessed_at"] if prog else None,
        next_review_at=prog["next_review_at"] if prog else None,
        archived=bool(prog["archived"]) if prog else False,
        milestone_thresholds=_milestone_thresholds_for_subtopic(
            milestones, row["id"], row["tier"]
        ),
        has_note=has_note,
        flashcard_count=flashcard_count,
    )


def _load_subtopic_nodes_for_subject(
    con: sqlite3.Connection,
    subject_id: str,
    milestones: list[dict],
    *,
    topic_id: str | None = None,
) -> list[SubtopicNode]:
    if topic_id is not None:
        subtopic_rows = con.execute(
            "SELECT * FROM subtopics WHERE subject_id = ? AND topic_id = ? ORDER BY order_index ASC, title ASC, id ASC",
            (subject_id, topic_id),
        ).fetchall()
    else:
        subtopic_rows = con.execute(
            "SELECT * FROM subtopics WHERE subject_id = ? ORDER BY order_index ASC, title ASC, id ASC",
            (subject_id,),
        ).fetchall()

    if not subtopic_rows:
        return []

    prog_map = {
        r["subtopic_id"]: r
        for r in con.execute(
            "SELECT * FROM progress_subtopics WHERE subject_id = ?", (subject_id,)
        ).fetchall()
    }
    prereq_map: dict[str, list[str]] = {}
    for pr in con.execute(
        """
        SELECT p.subtopic_id, p.prerequisite_id
        FROM subtopic_prerequisites p
        JOIN subtopics s ON s.id = p.subtopic_id
        WHERE s.subject_id = ?
        ORDER BY p.subtopic_id ASC, p.position ASC, p.prerequisite_id ASC
        """,
        (subject_id,),
    ).fetchall():
        prereq_map.setdefault(pr["subtopic_id"], []).append(pr["prerequisite_id"])

    note_subtopics = {
        r["subtopic_id"]
        for r in con.execute(
            "SELECT subtopic_id FROM notes WHERE subject_id = ?", (subject_id,)
        ).fetchall()
    }
    fc_counts = {
        r["subtopic_id"]: int(r["cnt"])
        for r in con.execute(
            """
            SELECT subtopic_id, COUNT(*) AS cnt
            FROM flashcards
            WHERE subject_id = ? AND subtopic_id IS NOT NULL AND archived = 0
            GROUP BY subtopic_id
            """,
            (subject_id,),
        ).fetchall()
    }

    return [
        _build_subtopic_node(
            row,
            prog_map.get(row["id"]),
            milestones,
            prereq_map.get(row["id"], []),
            row["id"] in note_subtopics,
            fc_counts.get(row["id"], 0),
        )
        for row in subtopic_rows
    ]


def _fetch_subtopic_node(con: sqlite3.Connection, subtopic_id: str) -> SubtopicNode:
    row = con.execute("SELECT * FROM subtopics WHERE id = ?", (subtopic_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Subtopic '{subtopic_id}' not found")
    subject_row = ensure_subject_exists(con, row["subject_id"])
    milestones = load_json(subject_row["milestones_json"], [])
    prog = con.execute(
        "SELECT * FROM progress_subtopics WHERE subtopic_id = ?", (subtopic_id,)
    ).fetchone()
    prereqs = [
        r["prerequisite_id"]
        for r in con.execute(
            """
            SELECT prerequisite_id FROM subtopic_prerequisites
            WHERE subtopic_id = ? ORDER BY position ASC, prerequisite_id ASC
            """,
            (subtopic_id,),
        ).fetchall()
    ]
    has_note = (
        con.execute(
            "SELECT 1 FROM notes WHERE subject_id = ? AND subtopic_id = ?",
            (row["subject_id"], subtopic_id),
        ).fetchone()
        is not None
    )
    fc_count = int(
        con.execute(
            "SELECT COUNT(*) FROM flashcards WHERE subject_id = ? AND subtopic_id = ? AND archived = 0",
            (row["subject_id"], subtopic_id),
        ).fetchone()[0]
    )
    return _build_subtopic_node(row, prog, milestones, prereqs, has_note, fc_count)


@router.get("/api/subjects/{subject_id}/curriculum", response_model=CurriculumTreeResponse)
def get_curriculum_tree(
    subject_id: str,
    db_path: Path = Depends(get_db_path),
) -> CurriculumTreeResponse:
    with closing(connect_db(db_path)) as con:
        subject_row = ensure_subject_exists(con, subject_id)
        milestones = load_json(subject_row["milestones_json"], [])

        topic_rows = con.execute(
            "SELECT * FROM topics WHERE subject_id = ? ORDER BY order_index ASC, title ASC, id ASC",
            (subject_id,),
        ).fetchall()
        subs_by_topic: dict[str, list[SubtopicNode]] = {}
        for node in _load_subtopic_nodes_for_subject(con, subject_id, milestones):
            subs_by_topic.setdefault(node.topic_id, []).append(node)

        topics = [
            TopicNode(
                id=tr["id"],
                subject_id=tr["subject_id"],
                title=tr["title"],
                description=tr["description"],
                order_index=tr["order_index"],
                subtopics=subs_by_topic.get(tr["id"], []),
            )
            for tr in topic_rows
        ]
        return CurriculumTreeResponse(subject_id=subject_id, topics=topics)


@router.post("/api/curriculum/topics", response_model=TopicNode, status_code=status.HTTP_201_CREATED)
def create_topic(payload: TopicCreate, db_path: Path = Depends(get_db_path)) -> TopicNode:
    now_iso = utc_now_iso()
    try:
        with closing(connect_db(db_path)) as con:
            with con:
                ensure_subject_exists(con, payload.subject_id)
                con.execute(
                    """
                    INSERT INTO topics (id, subject_id, title, description, order_index, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        payload.id,
                        payload.subject_id,
                        payload.title,
                        payload.description,
                        payload.order_index,
                        now_iso,
                        now_iso,
                    ),
                )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Topic '{payload.id}' already exists",
        ) from exc

    return TopicNode(
        id=payload.id,
        subject_id=payload.subject_id,
        title=payload.title,
        description=payload.description,
        order_index=payload.order_index,
        subtopics=[],
    )


@router.patch("/api/curriculum/topics/{topic_id}", response_model=TopicNode)
def update_topic(
    topic_id: str,
    payload: TopicUpdate,
    db_path: Path = Depends(get_db_path),
) -> TopicNode:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            row = con.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"Topic '{topic_id}' not found")
            updates = payload.model_dump(exclude_unset=True)
            title = updates.get("title", row["title"])
            description = updates.get("description", row["description"])
            order_index = updates.get("order_index", row["order_index"])
            con.execute(
                """
                UPDATE topics SET title = ?, description = ?, order_index = ?, updated_at = ?
                WHERE id = ?
                """,
                (title, description, order_index, now_iso, topic_id),
            )
            subject_row = ensure_subject_exists(con, row["subject_id"])
            milestones = load_json(subject_row["milestones_json"], [])
            sub_nodes = _load_subtopic_nodes_for_subject(
                con, row["subject_id"], milestones, topic_id=topic_id
            )
            return TopicNode(
                id=topic_id,
                subject_id=row["subject_id"],
                title=title,
                description=description,
                order_index=order_index,
                subtopics=sub_nodes,
            )


@router.delete("/api/curriculum/topics/{topic_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_topic(topic_id: str, db_path: Path = Depends(get_db_path)) -> Response:
    with closing(connect_db(db_path)) as con:
        with con:
            cur = con.execute("DELETE FROM topics WHERE id = ?", (topic_id,))
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail=f"Topic '{topic_id}' not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/api/curriculum/subtopics", response_model=SubtopicNode, status_code=status.HTTP_201_CREATED)
def create_subtopic(
    payload: ManualSubtopicCreate,
    db_path: Path = Depends(get_db_path),
) -> SubtopicNode:
    if payload.require_intended_outcomes and not _has_descriptive_outcome(payload.outcomes):
        raise ApiProblem(
            422,
            "OUTCOMES_REQUIRED",
            (
                f"New subtopic '{payload.title}' requires at least one descriptive Intended "
                "Outcome describing what the learner should be able to do or understand. "
                'Add a nonempty statement in `outcomes` (for example '
                '{"o1": "Explain how depth-first search explores a branch before backtracking."}) '
                "before saving. Mastery Milestones remain separate measurable thresholds."
            ),
            field="outcomes",
        )
    now_iso = utc_now_iso()
    try:
        with closing(connect_db(db_path)) as con:
            with con:
                ensure_subject_exists(con, payload.subject_id)
                topic = con.execute(
                    "SELECT id, subject_id FROM topics WHERE id = ?", (payload.topic_id,)
                ).fetchone()
                if topic is None or topic["subject_id"] != payload.subject_id:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Topic '{payload.topic_id}' does not belong to subject '{payload.subject_id}'",
                    )
                validate_subject_sources(con, payload.subject_id, payload.source_ids)
                con.execute(
                    """
                    INSERT INTO subtopics (
                        id, subject_id, topic_id, title, description, order_index,
                        tier, outcomes_json, source_ids_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        payload.id,
                        payload.subject_id,
                        payload.topic_id,
                        payload.title,
                        payload.description,
                        payload.order_index,
                        payload.tier,
                        dump_json(payload.outcomes),
                        dump_json(payload.source_ids),
                        now_iso,
                        now_iso,
                    ),
                )
                con.execute(
                    """
                    INSERT INTO progress_subtopics (subtopic_id, subject_id, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    (payload.id, payload.subject_id, now_iso),
                )
                return _fetch_subtopic_node(con, payload.id)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Subtopic '{payload.id}' already exists",
        ) from exc


@router.patch("/api/curriculum/subtopics/{subtopic_id}", response_model=SubtopicNode)
def update_subtopic(
    subtopic_id: str,
    payload: SubtopicUpdate,
    db_path: Path = Depends(get_db_path),
) -> SubtopicNode:
    now_iso = utc_now_iso()
    with closing(connect_db(db_path)) as con:
        with con:
            row = con.execute("SELECT * FROM subtopics WHERE id = ?", (subtopic_id,)).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"Subtopic '{subtopic_id}' not found")
            updates = payload.model_dump(exclude_unset=True)
            topic_id = updates.get("topic_id", row["topic_id"])
            if topic_id != row["topic_id"]:
                topic = con.execute(
                    "SELECT id, subject_id FROM topics WHERE id = ?", (topic_id,)
                ).fetchone()
                if topic is None or topic["subject_id"] != row["subject_id"]:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Topic '{topic_id}' does not belong to subject '{row['subject_id']}'",
                    )
            if "source_ids" in updates:
                validate_subject_sources(con, row["subject_id"], updates["source_ids"])

            con.execute(
                """
                UPDATE subtopics
                SET topic_id = ?, title = ?, description = ?, order_index = ?,
                    tier = ?, outcomes_json = ?, source_ids_json = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    topic_id,
                    updates.get("title", row["title"]),
                    updates.get("description", row["description"]),
                    updates.get("order_index", row["order_index"]),
                    updates.get("tier", row["tier"]),
                    dump_json(updates["outcomes"]) if "outcomes" in updates else row["outcomes_json"],
                    dump_json(updates["source_ids"]) if "source_ids" in updates else row["source_ids_json"],
                    now_iso,
                    subtopic_id,
                ),
            )
            if "archived" in updates:
                con.execute(
                    """
                    INSERT INTO progress_subtopics (subtopic_id, subject_id, archived, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(subtopic_id) DO UPDATE SET archived = excluded.archived, updated_at = excluded.updated_at
                    """,
                    (subtopic_id, row["subject_id"], int(bool(updates["archived"])), now_iso),
                )
            return _fetch_subtopic_node(con, subtopic_id)


@router.delete("/api/curriculum/subtopics/{subtopic_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_subtopic(subtopic_id: str, db_path: Path = Depends(get_db_path)) -> Response:
    with closing(connect_db(db_path)) as con:
        with con:
            cur = con.execute("DELETE FROM subtopics WHERE id = ?", (subtopic_id,))
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail=f"Subtopic '{subtopic_id}' not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/api/curriculum/subtopics/{subtopic_id}/prerequisites", response_model=SubtopicNode)
def update_prerequisites(
    subtopic_id: str,
    payload: PrerequisitesUpdate,
    db_path: Path = Depends(get_db_path),
) -> SubtopicNode:
    with closing(connect_db(db_path)) as con:
        with con:
            row = con.execute("SELECT * FROM subtopics WHERE id = ?", (subtopic_id,)).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"Subtopic '{subtopic_id}' not found")
            subject_id = row["subject_id"]
            subject_nodes = {
                r["id"]
                for r in con.execute(
                    "SELECT id FROM subtopics WHERE subject_id = ?", (subject_id,)
                ).fetchall()
            }
            edges: dict[str, list[str]] = {nid: [] for nid in subject_nodes}
            for pr in con.execute(
                """
                SELECT p.subtopic_id, p.prerequisite_id
                FROM subtopic_prerequisites p
                JOIN subtopics s ON s.id = p.subtopic_id
                WHERE s.subject_id = ?
                ORDER BY p.position ASC, p.prerequisite_id ASC
                """,
                (subject_id,),
            ).fetchall():
                edges.setdefault(pr["subtopic_id"], []).append(pr["prerequisite_id"])

            new_prereqs = dedupe_preserve_order(payload.prerequisite_ids)
            edges[subtopic_id] = new_prereqs
            try:
                validate_prerequisites_dag(edges, subject_nodes)
            except DagValidationError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            con.execute(
                "DELETE FROM subtopic_prerequisites WHERE subtopic_id = ?", (subtopic_id,)
            )
            con.executemany(
                """
                INSERT INTO subtopic_prerequisites (subtopic_id, prerequisite_id, position)
                VALUES (?, ?, ?)
                """,
                [(subtopic_id, prereq, idx) for idx, prereq in enumerate(new_prereqs)],
            )
            return _fetch_subtopic_node(con, subtopic_id)
