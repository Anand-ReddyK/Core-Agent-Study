"""SQLite connection helpers and schema initialization."""

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any

from app.errors import ApiProblem
from app.run_attempt import AttemptStatus
from app.schema import (
    SCHEMA_V1_SQL,
    SCHEMA_V2_SQL,
    SCHEMA_V3_SQL,
    SCHEMA_V4_SQL,
    SCHEMA_V5_SQL,
    SCHEMA_V6_SQL,
    SCHEMA_V7_SQL,
    SCHEMA_V8_SQL,
    SCHEMA_V9_SQL,
    SCHEMA_V10_SQL,
    SCHEMA_V11_SQL,
    SCHEMA_V12_SQL,
    SCHEMA_V13_SQL,
    SCHEMA_V14_SQL,
    SCHEMA_V15_SQL,
    SCHEMA_V16_SQL,
    SCHEMA_V17_SQL,
    SCHEMA_V18_SQL,
    SCHEMA_V19_SQL,
    SCHEMA_VERSION,
)

MIGRATIONS: tuple[tuple[int, str, str], ...] = (
    (1, "initial_multi_subject_schema", SCHEMA_V1_SQL),
    (2, "multi_provider_and_search_settings", SCHEMA_V2_SQL),
    (3, "search_settings_fallback_enabled", SCHEMA_V3_SQL),
    (4, "model_usage_tracking", SCHEMA_V4_SQL),
    (5, "conversational_subject_drafts", SCHEMA_V5_SQL),
    (6, "session_study_events", SCHEMA_V6_SQL),
    (7, "subject_draft_reviewed_citations", SCHEMA_V7_SQL),
    (8, "builder_run_trace_and_usage_attribution", SCHEMA_V8_SQL),
    (9, "teach_aligned_workspace_model_foundation", SCHEMA_V9_SQL),
    (10, "learning_records", SCHEMA_V10_SQL),
    (11, "misconception_learning_record_link", SCHEMA_V11_SQL),
    (12, "study_runs_and_operation_receipts", SCHEMA_V12_SQL),
    (13, "durable_session_run_attempts", SCHEMA_V13_SQL),
    (14, "research_batch_progress", SCHEMA_V14_SQL),
    (15, "subject_draft_proposal_decision_revision", SCHEMA_V15_SQL),
    (16, "verified_research_revisions", SCHEMA_V16_SQL),
    (17, "legacy_pack_curriculum_baseline", SCHEMA_V17_SQL),
    (18, "subject_builder_continuations", SCHEMA_V18_SQL),
    (19, "coach_board_revision_and_receipts", SCHEMA_V19_SQL),
)

ACTIVE_SEGMENT_KEY = "active_segment_started_at"


def session_is_non_empty_sql(alias: str = "sessions") -> str:
    """SQL predicate matching sessions with chat turns, active time, or summary."""
    return (
        f"(EXISTS (SELECT 1 FROM session_turns st WHERE st.session_id = {alias}.id) "
        f"OR {alias}.active_seconds > 0 "
        f"OR COALESCE(TRIM({alias}.summary), '') <> '')"
    )

if MIGRATIONS[-1][0] != SCHEMA_VERSION:
    raise RuntimeError(
        f"MIGRATIONS latest version ({MIGRATIONS[-1][0]}) does not match SCHEMA_VERSION ({SCHEMA_VERSION})"
    )


_clock_override: Callable[[], str] | None = None


def set_utc_clock(clock: Callable[[], str] | None) -> None:
    """Override the UTC clock for controlled-clock tests."""
    global _clock_override
    _clock_override = clock


def utc_now_iso(*, precise: bool = False) -> str:
    if _clock_override is not None:
        return _clock_override()
    now = datetime.now(timezone.utc)
    return now.isoformat() if precise else now.isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_iso_utc(value: str | None) -> datetime | None:
    """Parse an ISO-8601 string into a UTC-aware datetime, or None if invalid."""
    if not value or not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def load_json(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


@dataclass(frozen=True)
class RunFence:
    db_path: Path
    attempt_id: str
    owner_id: str
    allow_stopped_turn: bool = False

    def check(self, con: sqlite3.Connection) -> None:
        row = con.execute(
            """SELECT a.status, s.status AS session_status
               FROM session_run_attempts a JOIN sessions s ON s.id = a.session_id
               WHERE a.id = ? AND a.owner_id = ?""",
            (self.attempt_id, self.owner_id),
        ).fetchone()
        if row is None or row["session_status"] == "closed":
            raise RunOwnershipLost()
        status = AttemptStatus(row["status"])
        if not (status is AttemptStatus.STOPPING if self.allow_stopped_turn else status.worker_owns):
            raise RunOwnershipLost()


class RunOwnershipLost(ApiProblem):
    def __init__(self) -> None:
        super().__init__(409, "RUN_OWNERSHIP_LOST", "This execution attempt no longer owns the session.")


active_run_fence: ContextVar[RunFence | None] = ContextVar("active_run_fence", default=None)


def check_run_ownership() -> None:
    fence = active_run_fence.get()
    if fence is not None:
        with closing(connect_db(fence.db_path)) as con:
            fence.check(con)


@contextmanager
def stream_ownership_check() -> Iterator[Callable[[], None]]:
    """Reuse one connection for fresh ownership reads on the streaming thread."""
    fence = active_run_fence.get()
    if fence is None:
        yield check_run_ownership
        return
    with closing(connect_db(fence.db_path)) as con:
        yield lambda: fence.check(con)


class _FencedConnection(sqlite3.Connection):
    """Check inside the writer transaction so Stop and a study write have one order."""

    fence: RunFence

    def commit(self) -> None:
        if self.in_transaction:
            try:
                self.fence.check(self)
            except RunOwnershipLost:
                self.rollback()
                raise
        super().commit()

    def __exit__(self, exc_type, exc, traceback) -> bool:
        if exc_type is not None:
            return super().__exit__(exc_type, exc, traceback)
        try:
            self.commit()
        except BaseException:
            self.rollback()
            raise
        return False


def connect_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    fence = active_run_fence.get()
    if fence is not None and db_path.resolve() == fence.db_path:
        con = sqlite3.connect(db_path, timeout=15.0, factory=_FencedConnection)
        con.fence = fence
    else:
        con = sqlite3.connect(db_path, timeout=15.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA synchronous = FULL")
    return con


def _backfill_pre_v17_pack_curriculum(con: sqlite3.Connection) -> None:
    from app.domain.knowledge_packs import curriculum_scope

    rows = con.execute(
        """SELECT DISTINCT r.pack_id, p.subject_id, r.subtopic_id
           FROM knowledge_pack_revisions r JOIN knowledge_packs p ON p.pack_id = r.pack_id
           WHERE r.curriculum_fingerprint IS NULL AND r.verification_json IS NULL"""
    ).fetchall()
    # v15 approvals and v16 manual/restored approvals lacked a publication-time scope.
    for row in rows:
        con.execute(
            """UPDATE knowledge_pack_revisions SET legacy_curriculum_baseline = ?
               WHERE pack_id = ? AND subtopic_id = ?
               AND curriculum_fingerprint IS NULL AND verification_json IS NULL""",
            (curriculum_scope(con, row["subject_id"], row["subtopic_id"]), row["pack_id"], row["subtopic_id"]),
        )


def init_db(db_path: Path) -> dict[str, object]:
    with closing(connect_db(db_path)) as con:
        has_migrations_table = (
            con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            is not None
        )
        applied: set[int] = set()
        if has_migrations_table:
            applied = {
                int(row[0])
                for row in con.execute("SELECT version FROM schema_migrations").fetchall()
            }

        for version, name, sql in MIGRATIONS:
            if version in applied:
                continue
            # executescript commits any prior transaction; begin inside the script
            # so an interrupted ALTER cannot outlive its migration marker.
            con.executescript("BEGIN IMMEDIATE;\n" + sql)
            if version == 17:
                _backfill_pre_v17_pack_curriculum(con)
            con.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (version, name, utc_now_iso()),
            )
            con.commit()
    return db_health(db_path)


def db_health(db_path: Path) -> dict[str, object]:
    with closing(connect_db(db_path)) as con:
        fk = bool(con.execute("PRAGMA foreign_keys").fetchone()[0])
        mode = str(con.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        row = con.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
        version = int(row[0]) if row and row[0] is not None else 0
    return {
        "ready": True,
        "foreign_keys": fk,
        "journal_mode": mode,
        "schema_version": version,
    }
