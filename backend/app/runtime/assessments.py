"""Assessment prompt contracts and dispatch bound to a resolved Study Question."""

from pathlib import Path
from typing import Annotated, Any

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from pydantic import Field

from app.domain.providers import get_provider_record, provider_secrets, redact_secrets
from app.errors import ApiProblem
from app.features.study_history.timeline import save_formal_assessment
from app.interactions import Interaction, NonBlank
from app.runtime.run_budget import get_active_run_budget
from app.runtime.study_questions import resolved_questions, uses_formal_assessments

FORMAL_ASSESSMENT_TOOL = "record_formal_assessment"

FORMAL_ASSESSMENT_GUIDANCE = (
    "Understanding checks, diagnostic probes, synthesis, warm-ups and guided practice are non-scoring; give feedback only. "
    "For a distinct scored task, call `ask_study_question` once on its own with `formal_assessment` "
    "and the target subtopic. Use a fresh task, state what success looks like, and let the learner answer first. "
    "After its explicit answer, call `record_formal_assessment` once with evidence-based rationale and "
    "the appropriate context (`formative` in Learn, `retention` for delayed Revise, `interview` in Interview). "
    "Use the 0–4 rubric: 0 no demonstrated understanding; 1 fragments; 2 core idea with gaps; "
    "3 solid application; 4 clear reasoning with trade-offs. Assess only what the answer demonstrates; "
    "do not claim an unseen scenario or handled follow-up unless observed. Account for assistance. "
    "The score is saved immediately and may be challenged from its receipt."
)


def assessment_tools_for_session(tools: list, *, formal: bool) -> list:
    excluded = "record_assessment" if formal else FORMAL_ASSESSMENT_TOOL
    return [tool for tool in tools if tool.name != excluded]


def latest_formal_answer(state: dict[str, Any]) -> Interaction | None:
    messages = state.get("messages") or []
    grading_index = next((i for i in reversed(range(len(messages))) if isinstance(messages[i], AIMessage)), 0)
    learner_index = next(
        (i for i in reversed(range(grading_index)) if isinstance(messages[i], HumanMessage)), -1,
    )
    questions = resolved_questions(messages[learner_index + 1:grading_index])
    task = questions[-1] if questions else None
    if task and task.question_type == "formal_assessment" and task.resolution is not None:
        return task
    return None


def formal_assessment_tool_result(event: dict[str, Any]) -> dict[str, Any]:
    original = event["payload"].get("receipt", event)
    return {
        "status": "recorded", "assessment": original,
        "evidence_id": original["payload"]["recorded"]["evidence_id"],
    }


def build_formal_assessment_tool(db_path: Path):
    @tool(FORMAL_ASSESSMENT_TOOL)
    def record_formal_assessment(
        subtopic_id: str,
        score: Annotated[float, Field(ge=0, le=4, strict=True)],
        rationale: NonBlank,
        state: Annotated[dict[str, Any], InjectedState],
        context: str = "formative",
        kind: str = "application",
        independence: str = "independent",
        unseen_scenario: bool = False,
        follow_up: str = "not_assessed",
        concept: str = "",
    ) -> dict:
        """Record one answered formal Study Question. Never score checks, probes, synthesis, or guided practice."""
        def error(code: str, message: str, field: str) -> dict:
            return {"status": "error", "code": code, "message": message, "field": field, "side_effect": "none"}

        session_id = state["session_id"]
        if not uses_formal_assessments(db_path, session_id):
            return error("TOOL_NOT_ALLOWED", "This session uses the legacy assessment contract.", "tool")
        task = latest_formal_answer(state)
        if task is None or task.resolution is None:
            return error("FORMAL_ANSWER_REQUIRED", "Only the latest answered formal task can be scored.", "task")
        if (task.session_id, task.subject_id, task.assessment_subtopic_id) != (
            session_id, state["subject_id"], subtopic_id,
        ):
            return error("OUT_OF_SCOPE", "Use the target of the answered formal task.", "subtopic_id")
        budget = get_active_run_budget()
        if budget is None:
            grading_message = next(message for message in reversed(state["messages"]) if isinstance(message, AIMessage))
            if any(call["name"] != FORMAL_ASSESSMENT_TOOL for call in grading_message.tool_calls):
                return error("ASSESSMENT_INVALID", "Record the formal assessment separately from other tools.", "tool")
        if task.run_id != (budget.envelope["run_id"] if budget else state.get("interaction_run_id")):
            return error("FORMAL_ANSWER_REQUIRED", "This answer belongs to another Run.", "task")
        if context not in {"formative", "interview", "retention"}:
            return error("ASSESSMENT_INVALID", "Choose a formal assessment context.", "context")
        answer = task.resolution.answer
        if answer is None:
            return error("FORMAL_ANSWER_REQUIRED", "This task has no learner answer.", "task")
        hints = sum(item.action == "hint" for item in task.history)
        if hints and independence == "independent":
            independence = "hinted"
        secrets = provider_secrets(get_provider_record(db_path, state["provider_id"]))
        if budget and (fallback := budget.envelope.get("provider_fallback_used")):
            secrets = (*secrets, *provider_secrets(get_provider_record(db_path, fallback["provider_id"])))
        task_data = task.model_dump(mode="json")
        if answer.value is not None:
            safe_answer = redact_secrets(answer.value, secrets)
            task_data["resolution"]["answer"]["value"] = safe_answer
            task_data["history"][-1]["answer"]["value"] = safe_answer
        answer_text = (
            next(choice.label for choice in task.choices if choice.id == answer.value)
            if answer.kind == "choice" else redact_secrets(answer.value or "I don't know", secrets)
        )
        try:
            event = save_formal_assessment(
                db_path, session_id=session_id, subject_id=state["subject_id"], subtopic_id=subtopic_id,
                task=task_data, rationale=redact_secrets(rationale, secrets),
                evaluation={
                    "score": 0.0 if answer.kind == "unknown" else score, "context": context, "kind": kind,
                    "independence": independence, "unseen_scenario": unseen_scenario, "follow_up": follow_up,
                    "hints": hints, "concept": redact_secrets(concept, secrets), "answer_summary": answer_text,
                },
            )
        except ApiProblem as exc:
            return error(exc.code, exc.message, exc.field or "task")
        except ValueError as exc:
            return error("ASSESSMENT_INVALID", str(exc), "evaluation")
        return formal_assessment_tool_result(event)

    return record_formal_assessment
