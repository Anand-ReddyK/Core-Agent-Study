"""SQLite-backed state, session lookup, activity log, and exports."""

from __future__ import annotations

import re
import uuid
from contextlib import contextmanager
from pathlib import Path

from .common import iso, now_utc
from .exports import export_store


class StorageMixin:
    def _init_storage(self) -> None:
        from .store import StudyStore
        self.store = StudyStore(self.root)
        self._active_tx = None
        self._dirty_exports: set[str] = set()
        self.last_commit = None
        self._reload_snapshot()

    def _reload_snapshot(self) -> None:
        self.progress = self.store.get_progress()
        self.progress.setdefault("subtopics", {})
        self.progress.setdefault("milestones", {})
        self.cards = self.store.get_cards()
        self.cards.setdefault("cards", [])

    @property
    def activity_path(self) -> Path:
        return self.root / "state/activity.jsonl"

    @property
    def current_path(self) -> Path:
        return self.root / "state/current_session.json"

    def _mark_dirty(self, scope: str) -> None:
        if self._active_tx is not None:
            self._dirty_exports.add(scope)

    @contextmanager
    def _export_lock(self):
        depth = getattr(self, "_export_lock_depth", 0)
        if depth > 0:
            self._export_lock_depth = depth + 1
            try:
                yield
            finally:
                self._export_lock_depth -= 1
            return
        lock_path = self.root / "state/.study-export.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_path.open("a+", encoding="utf-8")
        locked = False
        try:
            try:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                locked = True
            except (ImportError, OSError):
                locked = False
            self._export_lock_depth = 1
            yield
        finally:
            self._export_lock_depth = 0
            if locked:
                try:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except (ImportError, OSError):
                    pass
            handle.close()

    def _export_views(self, scopes) -> list[Path]:
        selected = [scope for scope in scopes if scope]
        if not selected:
            return []
        with self._export_lock():
            return export_store(self.store, root=self.root, scopes=selected)

    def _refresh_state_from_store(self) -> None:
        """Refresh cached read state from one consistent database snapshot."""
        if self._active_tx is not None:
            return
        snapshot = self.store.get_state_snapshot()
        self.progress = snapshot["progress"]
        self.progress.setdefault("subtopics", {})
        self.progress.setdefault("milestones", {})
        self.cards = snapshot["cards"]
        self.cards.setdefault("cards", [])
        curriculum = snapshot["documents"].get("curriculum")
        policy = snapshot["documents"].get("policy")
        if curriculum is not None:
            self.curriculum = curriculum
            self.policy = policy or {}
            if hasattr(self, "_rebuild_index"):
                self._rebuild_index()
        elif hasattr(self, "_load_config"):
            self._load_config()

    def _refresh_derived(self) -> None:
        if self._active_tx is not None:
            return
        # Imported lazily to avoid module cycles during class assembly.
        with self._export_lock():
            self.generate_dashboard()
            self.generate_flashcards_data()

    def _mutate(self, kind: str, callback, *, request_id: str | None = None,
                reload: bool = True, refresh_derived: bool = True):
        """Run one logical mutation in a single immediate transaction."""

        if self._active_tx is not None:
            return callback()
        dirty: set[str] = set()
        self._dirty_exports = dirty

        def wrapped(tx):
            self._active_tx = tx
            try:
                if reload:
                    self.progress = tx.get_progress()
                    self.progress.setdefault("subtopics", {})
                    self.progress.setdefault("milestones", {})
                    self.cards = tx.get_cards()
                    self.cards.setdefault("cards", [])
                return callback()
            finally:
                self._active_tx = None

        try:
            commit = self.store.execute_transaction(kind, wrapped, idempotency_key=request_id)
        except Exception:
            self._active_tx = None
            if reload:
                self._reload_snapshot()
                if hasattr(self, "_load_config"):
                    self._load_config()
            raise
        self.last_commit = commit
        if reload:
            self._reload_snapshot()
        if commit.get("replayed"):
            self._export_views(("progress", "cards", "activity", "current_session", "sessions", "glossaries"))
        elif dirty:
            self._export_views(dirty)
        if refresh_derived:
            self._refresh_derived()
        return commit["result"]

    # -- compatibility single-record mutations -------------------------
    def save_progress(self) -> None:
        if self._active_tx is not None:
            self.progress["updated_at"] = iso(now_utc())
            self._active_tx.save_progress(self.progress)
            self._mark_dirty("progress")
            return

        def operation():
            self.progress["updated_at"] = iso(now_utc())
            self._active_tx.save_progress(self.progress)
            self._mark_dirty("progress")

        self._mutate("save_progress", operation, reload=False, refresh_derived=False)

    def save_cards(self) -> None:
        if self._active_tx is not None:
            self._active_tx.save_cards(self.cards)
            self._mark_dirty("cards")
            return

        def operation():
            self._active_tx.save_cards(self.cards)
            self._mark_dirty("cards")

        self._mutate("save_cards", operation, reload=False, refresh_derived=False)

    def source_ids(self) -> set[str]:
        path = self.root / "resources.md"
        if not path.exists():
            return set()
        return set(re.findall(r"^### \[([A-Z0-9-]+)\]", path.read_text(encoding="utf-8"), re.M))

    def source_links(self) -> dict[str, str]:
        path = self.root / "resources.md"
        if not path.exists():
            return {}
        text = path.read_text(encoding="utf-8")
        matches = re.findall(r"^### \[([A-Z0-9-]+)\]\n- \*\*URL:\*\* ([^\n]+)", text, re.M)
        return {source: urls.split(" and ")[0].strip() for source, urls in matches}

    def session_path(self, session: dict) -> Path:
        return self.root / session["path"]

    def idle_gap_seconds(self) -> float | None:
        minutes = self.policy.get("session", {}).get("idle_gap_minutes")
        return None if minutes is None else float(minutes) * 60

    def find_session(self, session_id: str) -> dict:
        if self._active_tx is not None:
            session = self._active_tx.get_session(session_id)
        else:
            session = self.store.get_session(session_id)
        if session is None:
            raise ValueError(f"unknown session {session_id}")
        return session

    def time_corrections(self) -> dict[str, int]:
        """Latest corrected active seconds per session id."""
        corrections: dict[str, int] = {}
        for event in self.activity():
            if event.get("type") != "time_correction":
                continue
            session_id = event.get("session_id")
            seconds = event.get("data", {}).get("new_seconds")
            if session_id and isinstance(seconds, (int, float)):
                corrections[session_id] = int(seconds)
        return corrections

    def current_session_pointer(self) -> dict:
        if self._active_tx is not None:
            return self._active_tx.get_current_session_pointer()
        return self.store.get_current_session_pointer()

    def current_session(self) -> dict | None:
        pointer = self.current_session_pointer()
        active = pointer.get("active")
        if not active:
            return None
        if self._active_tx is not None:
            session = self._active_tx.get_session(active["id"])
        else:
            session = self.store.get_session(active["id"])
        if session is None:
            raise ValueError(f"active session record {active['id']} is missing; repair state/study.db")
        return session

    def set_current_session(self, session: dict | None) -> None:
        if self._active_tx is not None:
            self._active_tx.set_current_session(session)
            self._mark_dirty("current_session")
            return

        def operation():
            self._active_tx.set_current_session(session)
            self._mark_dirty("current_session")

        self._mutate("set_current_session", operation, reload=False, refresh_derived=False)

    def write_session(self, session: dict) -> None:
        if self._active_tx is not None:
            self._active_tx.save_session(session)
            self._mark_dirty("sessions")
            self._mark_dirty("activity")
            return

        def operation():
            self._active_tx.save_session(session)
            self._mark_dirty("sessions")
            self._mark_dirty("activity")

        self._mutate("write_session", operation, reload=False, refresh_derived=False)

    def _log_activity_in_tx(self, event: dict, session: dict | None) -> dict:
        tx = self._active_tx
        stored = tx.append_event(event)
        if session is not None:
            session.setdefault("events", []).append(stored)
            tx.save_session(session)
            self._mark_dirty("sessions")
        self._mark_dirty("activity")
        return stored

    def log_activity(self, session: dict | None, event_type: str, message: str,
                     targets: list[str], data: dict | None = None,
                     timestamp: str | None = None, request_id: str | None = None,
                     event_id: str | None = None) -> dict:
        def build_event() -> dict:
            return {
                "event_id": event_id or uuid.uuid4().hex[:12],
                "timestamp": timestamp or iso(now_utc()),
                "type": event_type,
                "message": message,
                "session_id": session["id"] if session else None,
                "mode": session["mode"] if session else "standalone",
                "targets": targets,
                "subjects": sorted({self.index[target][0]["id"] for target in targets if target in self.index}),
                "data": data or {},
            }

        if self._active_tx is not None:
            return self._log_activity_in_tx(build_event(), session)

        def operation():
            return self._log_activity_in_tx(build_event(), session)

        return self._mutate(
            "activity", operation, request_id=request_id,
            reload=session is not None, refresh_derived=False,
        )

    def activity(self) -> list[dict]:
        if self._active_tx is not None:
            return self._active_tx.list_events()
        return self.store.list_events()
