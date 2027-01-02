"""Learn's checkpoint-owned questions, responses, and detour context."""

from collections.abc import Iterable
from contextlib import closing
import json
from pathlib import Path
import re
from typing import Annotated, Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from langgraph.types import interrupt
from pydantic import BaseModel, Field, ValidationError, model_validator

from app.db import connect_db
from app.domain.providers import get_provider_record, provider_secrets, redact_secrets
from app.errors import ApiProblem
from app.features.live_study.session_policy import load_session_data
from app.interactions import (
    AnswerKind,
    Interaction,
    InteractionAnswer,
    InteractionChoice,
    InteractionResolution,
    NonBlank,
    QuestionType,
)
from app.runtime.run_budget import get_active_run_budget


QUESTION_TOOL = "ask_study_question"
QUESTION_INTERRUPT = "study_question"
ASSESSMENT_CONTRACT_KEY = "assessment_contract"
AUTONOMOUS_ASSESSMENT_CONTRACT = 2


def uses_formal_assessments(db_path: Path, session_id: str) -> bool:
    return (load_session_data(db_path, session_id) or {}).get(
        ASSESSMENT_CONTRACT_KEY,
    ) == AUTONOMOUS_ASSESSMENT_CONTRACT


class StudyQuestionArgs(BaseModel):
    question_type: QuestionType
    prompt: NonBlank
    allowed_answers: list[AnswerKind] = Field(min_length=1, max_length=5)
    instructions: NonBlank | None = None
    choices: list[InteractionChoice] = Field(default_factory=list, max_length=20)
    hint: NonBlank | None = None
    subtopic_id: NonBlank | None = None
    state: Annotated[dict, InjectedState]

    @model_validator(mode="after")
    def validate_question(self) -> "StudyQuestionArgs":
        kinds = set(self.allowed_answers)
        if len(kinds) != len(self.allowed_answers) or kinds == {"hint"}:
            raise ValueError("Supply distinct answer kinds including a way to answer.")
        if ("choice" in kinds) != bool(self.choices) or len({c.id for c in self.choices}) != len(self.choices):
            raise ValueError("Choice answers require options with distinct IDs.")
        if ("hint" in kinds) != bool(self.hint):
            raise ValueError("Supply one learner-facing hint when allowing hint requests.")
        return self


def _safe_question_text(text: str, secrets: Iterable[str | None]) -> str:
    return redact_secrets(re.sub(r"<think>.*?(?:</think>|$)", "", text, flags=re.IGNORECASE | re.DOTALL), secrets)


def build_question_tool(db_path: Path):
    @tool(QUESTION_TOOL, args_schema=StudyQuestionArgs, response_format="content_and_artifact")
    def ask_study_question(
        question_type: QuestionType,
        prompt: str,
        allowed_answers: list[AnswerKind],
        state: Annotated[dict, InjectedState],
        instructions: str | None = None,
        choices: list[InteractionChoice] | None = None,
        hint: str | None = None,
        subtopic_id: str | None = None,
    ):
        """Ask one actual study question and wait for an explicit reply. Provide only learner-facing content.

        Use this for questions that require an answer, and keep rhetorical questions in ordinary prose.
        Use understanding_check for teaching, diagnostic_probe for non-scoring probes, and formal_assessment
        for formal questions. Choices need stable IDs. Offer hint and unknown only when appropriate.
        For a formal task supply its target subtopic_id (optional with exactly one target).
        """
        budget = get_active_run_budget()
        envelope = budget.envelope if budget else {}
        latest_ai = next(
            (message for message in reversed(state["messages"]) if isinstance(message, AIMessage)), None,
        )
        formal = question_type == "formal_assessment" and uses_formal_assessments(db_path, state["session_id"])
        if latest_ai is None or (
            (formal or budget is None) and state.get("tool_batch_size", len(latest_ai.tool_calls)) != 1
        ):
            return json.dumps({"status": "error", "error": {
                "code": "VALIDATION_ERROR", "message": "Ask one study question in a standalone tool call.",
                "field": "prompt", "side_effect": "none",
            }}), None
        targets = state.get("target_subtopic_ids") or []
        if formal:
            subtopic_id = subtopic_id or (targets[0] if len(targets) == 1 else None)
            if subtopic_id not in targets:
                return json.dumps({"status": "error", "error": {
                    "code": "OUT_OF_SCOPE", "message": "Choose an active assessment target.",
                    "field": "subtopic_id", "side_effect": "none",
                }}), None
        provider_ids = {state["provider_id"]}
        fallback = envelope.get("provider_fallback_used")
        if fallback:
            provider_ids.add(fallback["provider_id"])
        secrets = tuple(
            secret for provider_id in provider_ids
            for secret in provider_secrets(get_provider_record(db_path, provider_id))
        )
        public_prompt = _safe_question_text(prompt, secrets)
        public_hint = _safe_question_text(hint, secrets) if hint is not None else None
        public_choices = [
            {"id": _safe_question_text(choice.id, secrets), "label": _safe_question_text(choice.label, secrets)}
            for choice in choices or []
        ]
        if (
            not public_prompt.strip()
            or (public_hint is not None and not public_hint.strip())
            or any(public["id"] != original.id or not public["label"].strip()
                   for original, public in zip(choices or [], public_choices, strict=True))
        ):
            return json.dumps({"status": "error", "error": {
                "code": "VALIDATION_ERROR", "message": "Provide learner-facing question content and choice IDs.",
                "field": "prompt", "side_effect": "none",
            }}), None
        question_id = (
            f"{envelope['run_id']}:question:{state['tool_dispatch_slot']}"
            if budget else f"{state['session_id']}:question:{latest_ai.id}"
        )
        question = Interaction(
            version=1, id=question_id, revision=1,
            kind="question", session_id=state["session_id"], run_id=envelope.get("run_id") or state.get("interaction_run_id"),
            subject_id=state["subject_id"], objective=redact_secrets(envelope.get("objective", public_prompt), secrets),
            prompt=public_prompt, question_type=question_type,
            assessment_subtopic_id=subtopic_id if formal else None,
            instructions=_safe_question_text(instructions, secrets) if instructions else None,
            choices=public_choices,
            allowed_answers=allowed_answers,
        )
        def ask() -> InteractionAnswer:
            return interrupt(
                {"type": QUESTION_INTERRUPT, "interaction": question.model_dump(mode="json")},
                response_schema=InteractionAnswer,
            )

        answer = ask()
        if answer.kind == "hint":
            question.history.append(InteractionResolution(
                action="hint", revision=question.revision, answer=answer,
            ))
            question.feedback = public_hint
            question.revision += 1
            question.allowed_answers.remove("hint")
            answer = ask()
        resolution = InteractionResolution(
            action="answer", revision=question.revision, answer=answer,
        )
        question.status = "resolved"
        question.history.append(resolution)
        question.resolution = resolution
        result = {"status": "ok", "answer": answer.model_dump(mode="json"), "hints_used": len(question.history) - 1}
        return json.dumps(result), question.model_dump(mode="json")

    return ask_study_question


def pending_question(pending: dict | None) -> Interaction | None:
    payload = (pending or {}).get("payload")
    if isinstance(payload, dict) and payload.get("type") == QUESTION_INTERRUPT:
        return Interaction.model_validate(payload["interaction"])
    return None


def build_detour_context(db_path: Path, question: Interaction, *, frozen_prefix: str) -> list[BaseMessage]:
    with closing(connect_db(db_path)) as con:
        recent_turns = con.execute(
            """SELECT role, content FROM session_turns WHERE session_id = ?
               AND content <> '' ORDER BY position DESC LIMIT 12""",
            (question.session_id,),
        ).fetchall()
    instructions = (
        "Answer the learner's detour. Leave the pending study question open. "
        "Do not evaluate an answer, issue a new question, or claim to make any study changes."
    )
    return [
        SystemMessage(content=f"{frozen_prefix}\n\n{instructions}"),
        *[
            (HumanMessage if row["role"] == "user" else AIMessage)(content=row["content"][:2000])
            for row in reversed(recent_turns)
        ],
        AIMessage(content=f"The study question remains open: {question.prompt}"),
    ]


def resolved_questions(messages: Iterable[Any]) -> list[Interaction]:
    return [
        Interaction.model_validate(message.artifact)
        for message in messages
        if isinstance(message, ToolMessage) and message.name == QUESTION_TOOL and message.artifact
    ]


def validate_question_answer(question: Interaction, value: Any) -> InteractionAnswer:
    try:
        answer = InteractionAnswer.model_validate(value)
    except ValidationError:
        raise ApiProblem(422, "INVALID_INTERACTION_ANSWER", "Enter a valid answer.", field="value") from None
    if answer.kind not in question.allowed_answers:
        raise ApiProblem(422, "INVALID_INTERACTION_ANSWER", "Select an available response type.", field="value.kind")
    if answer.kind == "choice" and answer.value not in {choice.id for choice in question.choices}:
        raise ApiProblem(422, "INVALID_INTERACTION_ANSWER", "Select one of the offered choices.", field="value.value")
    if (answer.value is not None) != (answer.kind in {"text", "code", "choice"}):
        raise ApiProblem(422, "INVALID_INTERACTION_ANSWER", "Provide a value only for text, code, or a choice.", field="value.value")
    return answer
