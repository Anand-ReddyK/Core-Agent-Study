"""Shared decision and progress metadata for persisted Builder proposals."""

from dataclasses import dataclass

from app.progress import ProgressStatus


@dataclass(frozen=True)
class ProposalStatus:
    decision: str | None = None
    proposal_task: ProgressStatus = "not_started"
    review_task: ProgressStatus = "not_started"
    review_reason: str | None = None
    revisitable: bool = False


PROPOSAL_STATUS = {
    "pending": ProposalStatus(
        proposal_task="completed", review_task="blocked", review_reason="Awaiting your decision.",
    ),
    "accepted": ProposalStatus(decision="accept", proposal_task="completed", review_task="completed"),
    "declined": ProposalStatus(
        decision="decline", review_task="blocked", review_reason="Recommendation declined.", revisitable=True,
    ),
    "changes_requested": ProposalStatus(
        decision="request_changes", review_task="blocked", review_reason="Revision requested.", revisitable=True,
    ),
    "stale": ProposalStatus(proposal_task="blocked", revisitable=True),
    "superseded": ProposalStatus(proposal_task="blocked"),
}
STATUS_BY_DECISION = {meta.decision: status for status, meta in PROPOSAL_STATUS.items() if meta.decision}
NO_PROPOSAL_STATUS = ProposalStatus()
