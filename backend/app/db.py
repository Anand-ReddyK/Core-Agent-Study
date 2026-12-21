"""SQLite connection helpers and schema initialization."""

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from app.schema import SCHEMA_V1_SQL, SCHEMA_VERSION


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def connect_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path, timeout=15.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    return con


def init_db(db_path: Path) -> dict[str, object]:
    with closing(connect_db(db_path)) as con:
        con.executescript(SCHEMA_V1_SQL)
        # executescript commits implicitly; re-verify foreign_keys stays enabled for writes.
        con.execute("PRAGMA foreign_keys = ON")
        existing = con.execute(
            "SELECT version FROM schema_migrations WHERE version = ?",
            (SCHEMA_VERSION,),
        ).fetchone()
        if existing is None:
            con.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (SCHEMA_VERSION, "initial_multi_subject_schema", utc_now_iso()),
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
