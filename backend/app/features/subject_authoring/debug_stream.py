"""Isolated additive SSE debug-frame buffering for Builder turns (#67).

Issue #68 owns Learn-parity chat trace frames in the shared runtime; this
module only turns persisted/appended Builder run events into additive
``debug`` SSE frames while Debug Mode payload capture is active.
"""

from __future__ import annotations

from typing import Any

from app.runtime.streaming import format_sse


class BuilderDebugFrameBuffer:
    """Collect appended run events and drain them as additive ``debug`` frames."""

    def __init__(self, *, enabled: bool) -> None:
        self.enabled = bool(enabled)
        self._events: list[dict[str, Any]] = []

    async def on_event(self, event: dict[str, Any]) -> None:
        if self.enabled:
            self._events.append(dict(event))

    def drain(self) -> list[str]:
        queued, self._events = self._events, []
        return [format_sse("debug", event) for event in queued]
