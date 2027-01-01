"""Project Builder milestones from the persisted draft, research and decisions."""

from collections.abc import Mapping
from typing import Any

from app.progress import BuilderProgressOwner, BuilderProgressSnapshot, OrderedProgressTask


def builder_progress(
    state: Mapping[str, Any], *, research_current: bool, citations_current: bool,
) -> BuilderProgressSnapshot | None:
    messages = state["messages"]
    objective_turn = next(
        (item for item in reversed(messages)
         if item["role"] == "user" and not item["metadata"].get("builder_discussion")),
        None,
    )
    if objective_turn is None:
        return None
    proposals = state["proposals"]
    replies = [item for item in messages if item["role"] == "assistant"
               and item["position"] > objective_turn["position"]]
    proposal_ids = {reply["metadata"].get("proposal_id") for reply in replies}
    proposal = state["latest_proposal"] or next(
        (item for item in reversed(proposals) if item["id"] in proposal_ids), None,
    )
    proposal_status = proposal["status"] if proposal else None
    repair = replies[-1]["metadata"].get("builder_evidence_error") if replies else None
    research = state["research"]
    is_edit = state["mode"] == "edit"
    research_required = not is_edit or bool(objective_turn["metadata"].get("builder_research")) or bool(repair)
    grounded = research_current and citations_current
    tasks = [
        OrderedProgressTask(
            id="objective", label="Set the draft objective", order=0, required=True,
            status="completed",
        ),
        OrderedProgressTask(
            id="research", label="Ground recommendations", order=1,
            required=research_required, depends_on=["objective"],
            status="completed" if grounded else "blocked" if research_required else "skipped",
            reason=repair or (
                "Current, successfully read evidence is needed." if research_required and not grounded else None
            ),
        ),
        OrderedProgressTask(
            id="proposal", label="Prepare a draft recommendation", order=2, required=True,
            depends_on=["objective"],
            status=(
                "completed" if proposal_status in {"pending", "accepted"} else
                "blocked" if repair or proposal_status in {"stale", "superseded"} else "not_started"
            ),
            reason=proposal.get("stale_reason") if proposal else repair,
        ),
        OrderedProgressTask(
            id="review", label="Review the draft recommendation", order=3, required=True,
            depends_on=["proposal"],
            status=(
                "blocked" if proposal_status in {"pending", "declined", "changes_requested"} or (proposal and proposal.get("needs_review")) else
                "completed" if proposal_status == "accepted" else "not_started"
            ),
            reason=(
                "Awaiting your decision." if proposal_status == "pending" else
                "Recommendation declined." if proposal_status == "declined" else
                "Revision requested." if proposal_status == "changes_requested" else
                proposal.get("review_reason") if proposal else None
            ),
        ),
    ]
    return BuilderProgressSnapshot(
        owner=BuilderProgressOwner(
            draft_id=state["draft_id"],
            run_id=objective_turn["metadata"].get("builder_run_id") or state["thread_id"],
            turn_id=objective_turn["id"],
            subject_id=state.get("subject_id"),
        ),
        objective=objective_turn["content"],
        # These persisted counters advance on content, conversation, research or decision changes.
        revision=(
            state["revision"] + len(messages) + sum(bool(item["resolved_at"]) for item in proposals)
            + research.get("progress_refreshes", 0)
        ),
        tasks=tasks,
    )
