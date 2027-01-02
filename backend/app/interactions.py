"""Public V1 contract for learner-facing questions and decisions."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


NonBlank = Annotated[str, StringConstraints(pattern=r"\S", max_length=20_000)]
QuestionType = Literal["understanding_check", "diagnostic_probe", "formal_assessment"]
AnswerKind = Literal["text", "choice", "code", "hint", "unknown"]
InteractionKind = Literal["clarification", "question", "proposal", "confirmation", "review", "escalation"]


class InteractionRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    id: str = Field(min_length=1)
    revision: int = Field(ge=1, strict=True)


class InteractionChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: NonBlank
    label: NonBlank


class InteractionAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: AnswerKind
    value: NonBlank | None = None


class InteractionResolution(BaseModel):
    action: str = Field(min_length=1)
    revision: int = Field(ge=1, strict=True)
    answer: InteractionAnswer | None = None


class Interaction(InteractionRef):
    kind: InteractionKind
    subject_id: str | None
    objective: str
    prompt: str
    status: Literal["pending", "resolved", "cancelled"] = "pending"
    session_id: str | None = None
    run_id: str | None = None
    blocking: bool = True
    question_type: QuestionType | None = None
    assessment_subtopic_id: str | None = None
    instructions: str | None = None
    allowed_answers: list[str] = Field(default_factory=list)
    choices: list[InteractionChoice] = Field(default_factory=list)
    feedback: str | None = None
    history: list[InteractionResolution] = Field(default_factory=list)
    resolution: InteractionResolution | None = None


def verification_review(
    turn_id: str, session_id: str, envelope: dict[str, Any], verification: dict[str, Any],
) -> Interaction | None:
    """Project a source-material finding from the completed assistant turn."""
    if verification["status"] not in {"caution", "correction_needed"}:
        return None
    return Interaction(
        version=1, id=f"{turn_id}:source-review", revision=1,
        kind="review", status="resolved", blocking=False,
        session_id=session_id, subject_id=envelope["subject_id"], run_id=envelope["run_id"],
        objective=envelope["objective"], prompt=verification["note"],
        resolution=InteractionResolution(action=verification["status"], revision=1),
    )


_GRAPH_DECISIONS: dict[str, tuple[InteractionKind, str, tuple[str, ...]]] = {
    "assessment_confirmation": ("confirmation", "Review the proposed assessment.", ("approve", "adjust", "skip")),
    "teaching_anchor_confirmation": ("confirmation", "Apply the proposed Teaching Anchor edits?", ("approve", "skip")),
    "research_pack_review": ("proposal", "Review the proposed Knowledge Packs.", ("approve", "reject")),
    "research_activation_conflict": (
        "confirmation", "Choose what to do with the verified Research batch.", ("replace", "keep"),
    ),
    "curriculum_onboarding_questions": ("clarification", "Complete the Subject Brief.", ("submit", "reject")),
    "curriculum_onboarding_review": ("proposal", "Review the proposed curriculum.", ("approve", "reject", "retry_research")),
    "recommendation_board_update": ("proposal", "Review the proposed Recommendation Board.", ("approve", "edit", "reject")),
    "provider_fallback": (
        "escalation", "Choose how to continue the paused Learn Run.",
        ("authorize_provider_fallback", "retry_selected_model"),
    ),
}


def graph_decision_interaction(interrupt_id: str | None, payload: Any, state: dict[str, Any]) -> Interaction | None:
    """Project known graph decisions; their original payloads still drive their owners."""
    if not interrupt_id or not isinstance(payload, dict):
        return None
    decision = payload.get("type") or payload.get("kind")
    spec = _GRAPH_DECISIONS.get(decision) if isinstance(decision, str) else None
    if spec is None:
        return None
    kind, prompt, answers = spec
    if decision == "research_activation_conflict" and payload.get("scope_changed"):
        answers = ("keep",)
    envelope = state.get("run_envelope") or {}
    progress = payload.get("expected_progress") or {}
    subject = payload.get("subject") if decision == "curriculum_onboarding_review" else None
    if decision == "provider_fallback" and isinstance(payload.get("actions"), list):
        answers = tuple(answer for answer in answers if answer in payload["actions"])
    return Interaction(
        version=1, id=interrupt_id, revision=progress.get("revision", 1), kind=kind,
        subject_id=payload.get("subject_id") or state.get("subject_id") or (
            subject.get("id") if isinstance(subject, dict) else None
        ),
        session_id=payload.get("session_id") or state.get("session_id"),
        run_id=progress.get("run_id") or envelope.get("run_id"),
        objective=envelope.get("objective") or state.get("progress_objective") or state.get("prompt") or prompt,
        prompt=prompt, allowed_answers=list(answers),
    )


def matches_interaction(ref: InteractionRef, pending: dict[str, Any] | None) -> bool:
    projection = (pending or {}).get("interaction") or {}
    return (projection.get("version"), projection.get("id"), projection.get("revision")) == (
        ref.version, ref.id, ref.revision,
    )
