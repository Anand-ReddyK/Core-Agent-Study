"""Statuses of a durable conversational Execution Attempt."""

from enum import StrEnum


class AttemptStatus(StrEnum):
    RESERVED = "reserved"
    ACTIVE = "active"
    STOPPING = "stopping"
    CANCELLED = "cancelled"
    WAITING = "waiting"
    PAUSED = "paused"
    FAILED = "failed"
    EXPIRED = "expired"
    COMPLETED = "completed"

    @property
    def worker_owns(self) -> bool:
        return self in (self.RESERVED, self.ACTIVE)

    @property
    def holds_claim(self) -> bool:
        return self.worker_owns or self is self.STOPPING

    @property
    def can_stop(self) -> bool:
        return self.holds_claim or self in (self.WAITING, self.PAUSED, self.FAILED)

    @property
    def stopped(self) -> bool:
        return self in (self.STOPPING, self.CANCELLED)

    @property
    def abandons_checkpoint(self) -> bool:
        return self in (self.CANCELLED, self.PAUSED, self.EXPIRED)
