"""Typed tool outcomes and pre-dispatch authorization for Learn runs (#119).

Tool authorization resolves the trusted Subject/session before dispatch so a
denied or cross-Subject tool call never executes. Tool failures are normalized
into stable, model-visible outcomes carrying a code, field, side-effect
certainty and allowed next actions. Later budget enforcement (#120) extends
``authorize_tool_dispatch`` at the same invocation boundary.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from contextlib import closing
from contextvars import ContextVar
import json
import logging
from pathlib import Path
import random
import sqlite3
from typing import Any
import uuid

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.errors import GraphBubbleUp
from langgraph.prebuilt.tool_node import (
    ToolCallRequest,
    ToolInvocationError,
    is_invalid_resume,
)
from pydantic import ValidationError

from app.db import RunOwnershipLost, check_run_ownership, connect_db, load_json
from app.domain.providers import get_provider_record, provider_secrets, redact_secrets
from app.errors import ApiProblem
from app.features.study_history.timeline import get_formal_assessment
from app.runtime.anchor_operations import (
    ANCHOR_TOOL,
    anchor_budget_key,
    check_anchor_payload,
    load_anchor_operation,
)
from app.runtime.run_budget import (
    RunBudgetExceeded,
    digest_value,
    extract_verified_milestone,
    get_active_run_budget,
)
from app.runtime.assessments import FORMAL_ASSESSMENT_TOOL, formal_assessment_tool_result
from app.runtime.streaming import emit_tool_activity
from app.runtime.study_questions import QUESTION_TOOL


logger = logging.getLogger(__name__)

RECOVERABLE_READ_TOOLS = frozenset({"get_visual_artifact"})
ASSESSMENT_TOOL = "record_assessment"
UNKNOWN_COMMIT_CODE = "MUTATION_COMMIT_UNKNOWN"
read_only_recovery = ContextVar("read_only_recovery", default=False)


_ALLOWED_ACTIONS: dict[str, list[str]] = {
    "VALIDATION_ERROR": ["fix_arguments", "retry"],
    "TOOL_NOT_ALLOWED": ["use_allowed_tool"],
    "OUT_OF_SCOPE": ["use_active_scope"],
    "SUBTOPIC_NOT_FOUND": ["verify_subtopic_id", "retry"],
    "SUBJECT_NOT_FOUND": ["select_active_subject", "retry"],
    "ARTIFACT_NOT_FOUND": ["verify_artifact_id", "retry"],
    "SESSION_CLOSED": ["open_active_session"],
    "TOOL_EXECUTION_FAILED": ["retry", "report_failure"],
    "BUDGET_EXHAUSTED": ["report_partial", "resume_with_new_budget"],
    "OPERATION_CONFLICT": ["review_saved_anchor"],
    "OPERATION_UNAVAILABLE": ["review_saved_anchor"],
}


def allowed_actions_for_code(code: str) -> list[str]:
    """Return stable allowed-next-action hints for a tool error code."""
    return list(_ALLOWED_ACTIONS.get(code, ["fix_and_retry"]))


def tool_error_payload(
    code: str,
    message: str,
    *,
    field: str | None = None,
    side_effect: str = "none",
    allowed_actions: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Build one typed, JSON-safe tool error outcome."""
    actions = list(allowed_actions) if allowed_actions is not None else allowed_actions_for_code(code)
    return {
        "status": "error",
        "error": message,
        "message": message,
        "code": code,
        "field": field,
        "side_effect": side_effect,
        "allowed_actions": actions,
    }


def normalize_error_payload(
    payload: Mapping[str, Any],
    *,
    fallback_code: str = "TOOL_ERROR",
    fallback_side_effect: str = "none",
) -> dict[str, Any]:
    """Add typed fields to an existing tool error payload without dropping data."""
    original = dict(payload)
    code = str(original.get("code") or fallback_code)
    message = str(
        original.get("message")
        or original.get("error")
        or "The tool call failed."
    )
    field_value = original.get("field")
    field = str(field_value) if field_value is not None else None
    side_effect = str(original.get("side_effect") or fallback_side_effect)
    actions = original.get("allowed_actions")
    if not (
        isinstance(actions, list)
        and actions
        and all(isinstance(action, str) for action in actions)
    ):
        actions = allowed_actions_for_code(code)
    normalized = {
        **original,
        "status": "error",
        "error": message,
        "message": message,
        "code": code,
        "field": field,
        "side_effect": side_effect,
        "allowed_actions": list(actions),
    }
    return normalized


def _redact_payload(value: Any, secrets: Iterable[str] = ()) -> Any:
    if isinstance(value, str):
        return redact_secrets(value, secrets)
    if isinstance(value, Mapping):
        return {str(key): _redact_payload(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_payload(item, secrets) for item in value]
    return value


def _parse_json_object(content: Any) -> dict[str, Any] | None:
    if isinstance(content, dict):
        return content
    if not isinstance(content, str):
        return None
    stripped = content.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return None
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _is_error_payload(payload: Mapping[str, Any]) -> bool:
    return payload.get("status") == "error" or bool(payload.get("error"))


def _provider_secrets_for_state(db_path: Path, state: Mapping[str, Any]) -> tuple[str, ...]:
    provider_id = str(state.get("provider_id") or "").strip()
    if not provider_id:
        return ()
    try:
        return provider_secrets(get_provider_record(db_path, provider_id))
    except Exception:
        return ()


def _validation_payload(tool_name: str, errors: list[Mapping[str, Any]]) -> dict[str, Any]:
    first = errors[0] if errors else {}
    loc = first.get("loc") or ()
    field = str(loc[0]) if isinstance(loc, (list, tuple)) and loc else None
    error_type = str(first.get("type") or "")
    detail = str(first.get("msg") or "Invalid value.")
    if error_type == "missing":
        message = (
            f"Missing required field '{field}' for tool '{tool_name}'."
            if field
            else f"Missing a required field for tool '{tool_name}'."
        )
    else:
        message = (
            f"Invalid value for field '{field}' on tool '{tool_name}': {detail}"
            if field
            else f"Invalid arguments for tool '{tool_name}': {detail}"
        )
    return tool_error_payload("VALIDATION_ERROR", message, field=field, side_effect="none")


def handle_tool_validation_error(exc: ToolInvocationError) -> str:
    """Safe ToolNode fallback for pydantic argument validation failures."""
    filtered = [
        dict(error)
        for error in (getattr(exc, "filtered_errors", None) or [])
        if isinstance(error, Mapping)
    ]
    if filtered:
        payload = _validation_payload(str(exc.tool_name or "tool"), filtered)
    else:
        payload = tool_error_payload(
            "VALIDATION_ERROR",
            f"Invalid arguments for tool '{exc.tool_name or 'tool'}'.",
            side_effect="none",
        )
    return json.dumps(payload, ensure_ascii=False)


def _validate_tool_arguments(tool: Any, tool_name: str, args: Mapping[str, Any]) -> dict[str, Any] | None:
    schema = getattr(tool, "tool_call_schema", None) or getattr(tool, "args_schema", None)
    validator = getattr(schema, "model_validate", None)
    if not callable(validator):
        return None
    try:
        validator(dict(args))
    except ValidationError as exc:
        return _validation_payload(tool_name, exc.errors())
    return None


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _cross_subject_reference(
    con: Any,
    subject_id: str,
    args: Mapping[str, Any],
) -> tuple[str, str] | None:
    """Return the first plural reference owned by another Subject."""
    for field in ("subtopic_ids", "target_subtopic_ids"):
        for item_id in _string_list(args.get(field)):
            row = con.execute(
                "SELECT subject_id FROM subtopics WHERE id = ?",
                (item_id,),
            ).fetchone()
            if row is not None and str(row["subject_id"] or "").strip() != subject_id:
                return field, item_id
    for item_id in _string_list(args.get("session_ids")):
        row = con.execute(
            "SELECT subject_id FROM sessions WHERE id = ?",
            (item_id,),
        ).fetchone()
        if row is not None and str(row["subject_id"] or "").strip() != subject_id:
            return "session_ids", item_id
    for item_id in _string_list(args.get("evidence_ids")):
        row = con.execute(
            "SELECT subject_id FROM assessment_evidence WHERE evidence_id = ?",
            (item_id,),
        ).fetchone()
        if row is not None and str(row["subject_id"] or "").strip() != subject_id:
            return "evidence_ids", item_id
    outcome_ids = set(_string_list(args.get("outcome_ids")))
    if outcome_ids:
        active_owned: set[str] = set()
        other_owned: set[str] = set()
        for row in con.execute(
            "SELECT subject_id, outcomes_json FROM subtopics"
        ).fetchall():
            outcomes = load_json(row["outcomes_json"], {})
            if not isinstance(outcomes, dict):
                continue
            owner = str(row["subject_id"] or "").strip()
            for key in outcomes:
                if key not in outcome_ids:
                    continue
                if owner == subject_id:
                    active_owned.add(str(key))
                else:
                    other_owned.add(str(key))
        for item_id in _string_list(args.get("outcome_ids")):
            if item_id not in active_owned and item_id in other_owned:
                return "outcome_ids", item_id
    return None


def authorize_tool_dispatch(
    db_path: Path,
    state: Mapping[str, Any],
    *,
    tool_name: str,
    tool_registered: bool,
    allowed_tool_names: frozenset[str],
    args: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Resolve permissions and trusted Subject/session before tool dispatch.

    Returns None when the call may execute, or a typed error outcome when it
    must be rejected without running the tool. Budget/deadline checks and
    nested-call reservations (#120) belong here before dispatch.
    """
    if not tool_registered or tool_name not in allowed_tool_names:
        return tool_error_payload(
            "TOOL_NOT_ALLOWED",
            f"Tool '{tool_name}' is not permitted in the learn workflow.",
            field="tool",
        )

    session_id = str(state.get("session_id") or "").strip()
    state_subject = str(state.get("subject_id") or "").strip()
    resolved_subject = state_subject
    with closing(connect_db(db_path)) as con:
        if session_id:
            session_row = con.execute(
                "SELECT subject_id, status FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if session_row is not None:
                if str(session_row["status"] or "") == "closed":
                    return tool_error_payload(
                        "SESSION_CLOSED",
                        f"Session '{session_id}' is closed and cannot dispatch tools.",
                        field="session_id",
                    )
                session_subject = str(session_row["subject_id"] or "").strip()
                if state_subject and session_subject and state_subject != session_subject:
                    return tool_error_payload(
                        "OUT_OF_SCOPE",
                        "The run subject does not match the active session subject.",
                        field="subject_id",
                    )
                resolved_subject = session_subject or state_subject
        if not resolved_subject:
            return tool_error_payload(
                "SUBJECT_NOT_FOUND",
                "No active Subject is available for this tool call.",
                field="subject_id",
            )

        requested_subject = args.get("subject_id")
        if isinstance(requested_subject, str) and requested_subject.strip():
            if requested_subject.strip() != resolved_subject:
                return tool_error_payload(
                    "OUT_OF_SCOPE",
                    f"Subject '{requested_subject.strip()}' is outside the active Subject "
                    f"'{resolved_subject}'.",
                    field="subject_id",
                )

        requested_session = args.get("session_id")
        if (
            isinstance(requested_session, str)
            and requested_session.strip()
            and session_id
            and requested_session.strip() != session_id
        ):
            return tool_error_payload(
                "OUT_OF_SCOPE",
                f"Session '{requested_session.strip()}' is outside the active session.",
                field="session_id",
            )

        single_subtopic = args.get("subtopic_id")
        if isinstance(single_subtopic, str) and single_subtopic.strip():
            subtopic_id = single_subtopic.strip()
            subtopic_row = con.execute(
                "SELECT subject_id FROM subtopics WHERE id = ?",
                (subtopic_id,),
            ).fetchone()
            if subtopic_row is not None:
                owner = str(subtopic_row["subject_id"] or "").strip()
                if owner and owner != resolved_subject:
                    return tool_error_payload(
                        "OUT_OF_SCOPE",
                        f"Subtopic '{subtopic_id}' belongs to another Subject.",
                        field="subtopic_id",
                    )
        conflict = _cross_subject_reference(con, resolved_subject, args)
        if conflict is not None:
            field_name, item_id = conflict
            return tool_error_payload(
                "OUT_OF_SCOPE",
                f"Reference '{item_id}' in '{field_name}' belongs to another Subject.",
                field=field_name,
            )
    return None


async def _emit_wrapper_tool_activity(
    *,
    name: str,
    call_id: str,
    input_data: Any,
    payload: dict[str, Any],
) -> None:
    await emit_tool_activity(
        phase="start",
        call_id=call_id,
        name=name,
        input_data=input_data,
    )
    await emit_tool_activity(
        phase="end",
        call_id=call_id,
        name=name,
        output_data=json.dumps(payload, ensure_ascii=False),
        status="error",
    )


def _resource_agent_denial(payload: dict[str, Any]) -> dict[str, Any]:
    """Preserve the Resource Agent error contract for pre-dispatch denials."""
    return {
        **payload,
        "match_type": "none",
        "answer": "",
        "excerpts": [],
        "citations": [],
        "changed": False,
        "added_or_changed": False,
        "added_resource_ids": [],
        "new_resource_ids": [],
        "new_active_revision": None,
        "suggested_next_step": "",
    }


def _error_message(name: str, call_id: str, payload: dict[str, Any]) -> ToolMessage:
    return ToolMessage(
        content=json.dumps(payload, ensure_ascii=False),
        name=name,
        tool_call_id=call_id,
        status="error",
    )


async def reject_malformed_tool_batch(response: AIMessage, allowed: frozenset[str]) -> list[AIMessage | ToolMessage]:
    """Return paired, safe tool errors without dispatching any part of a malformed proposal."""
    budget = get_active_run_budget()
    calls = []
    errors = []
    entries = [(call, True) for call in response.invalid_tool_calls]
    entries.extend((call, False) for call in response.tool_calls)
    for call, malformed in entries:
        if budget is not None and budget.check_active_dispatch() is not None:
            break
        name = call["name"] if call["name"] in allowed else "invalid_tool"
        call_id = call["id"] or f"call-{uuid.uuid4().hex[:10]}"
        payload = (
            tool_error_payload(
                "VALIDATION_ERROR", f"Send a complete JSON object for '{name}' arguments.",
                field="arguments",
            )
            if malformed else tool_error_payload(
                "TOOL_BATCH_NOT_DISPATCHED", "Nothing in this batch ran. Resend this call after fixing the malformed arguments.",
                allowed_actions=["retry"],
            )
        )
        if malformed and budget is not None:
            budget.record_tool_outcome(call_id=call_id, name=name, args={}, payload=payload, is_error=True)
        await _emit_wrapper_tool_activity(name=name, call_id=call_id, input_data={}, payload=payload)
        calls.append({"name": name, "id": call_id, "args": {}, "type": "tool_call"})
        errors.append(_error_message(name, call_id, payload))
    # Retain the tool-call IDs for the provider protocol, never the malformed wire payload.
    return [AIMessage(content="", tool_calls=calls), *errors]


def _normalize_result(
    result: Any,
    *,
    name: str,
    call_id: str,
    secrets: tuple[str, ...],
) -> Any:
    if not isinstance(result, ToolMessage):
        return result
    parsed = _parse_json_object(result.content)
    is_error = getattr(result, "status", None) == "error" or (
        parsed is not None and _is_error_payload(parsed)
    )
    if not is_error:
        return result
    if parsed is not None:
        payload = normalize_error_payload(
            parsed,
            fallback_code="TOOL_ERROR",
            fallback_side_effect="none",
        )
    else:
        payload = tool_error_payload(
            "TOOL_EXECUTION_FAILED",
            redact_secrets(str(result.content or "The tool call failed."), secrets),
            side_effect="unknown",
        )
    payload = _redact_payload(payload, secrets)
    return result.model_copy(
        update={
            "content": json.dumps(payload, ensure_ascii=False),
            "status": "error",
        }
    )


def _result_is_error(result: Any) -> bool:
    if not isinstance(result, ToolMessage):
        return False
    parsed = _parse_json_object(getattr(result, "content", None))
    return getattr(result, "status", None) == "error" or (
        parsed is not None and _is_error_payload(parsed)
    )


def _result_is_committed_success(name: str, result: Any) -> bool:
    if not isinstance(result, ToolMessage) or _result_is_error(result):
        return False
    parsed = _parse_json_object(getattr(result, "content", None))
    if parsed is None:
        return True
    if extract_verified_milestone(name, parsed) is not None:
        return True
    # The Resource Agent can swallow a nested budget failure into an
    # unavailable answer, which must still surface as a budget stop.
    return name != "consult_resource_agent"


def read_failure_payload(name: str) -> dict[str, Any]:
    return tool_error_payload("TOOL_EXECUTION_FAILED", f"Could not read with '{name}'.")


def _is_transient_read_error(exc: sqlite3.OperationalError) -> bool:
    primary_code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
    return primary_code in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}


def build_learn_tool_wrapper(
    db_path: Path,
    *,
    allowed_tool_names: Iterable[str],
):
    """Create the Learn ToolNode interceptor for scope and typed outcomes."""
    allowed = frozenset(str(name) for name in allowed_tool_names)

    async def wrap_tool_call(
        request: ToolCallRequest,
        execute: Any,
    ) -> ToolMessage:
        check_run_ownership()
        call = request.tool_call if isinstance(request.tool_call, Mapping) else {}
        name = str(call.get("name") or "tool")
        call_id = str(call.get("id") or "").strip() or f"call-{uuid.uuid4().hex[:10]}"
        raw_args = call.get("args") if isinstance(call.get("args"), Mapping) else {}
        state = request.state if isinstance(request.state, Mapping) else {}
        budget = get_active_run_budget()
        blocked = budget.check_active_dispatch() if budget is not None else None
        if budget is not None and blocked is not None:
            budget.clear_pending_tool_call(call_id)
            payload = budget.budget_error_payload(blocked)
            if name == "consult_resource_agent":
                payload = _resource_agent_denial(payload)
            return _error_message(name, call_id, payload)
        secrets = _provider_secrets_for_state(db_path, state)
        denial = authorize_tool_dispatch(
            db_path,
            state,
            tool_name=name,
            tool_registered=request.tool is not None,
            allowed_tool_names=allowed & RECOVERABLE_READ_TOOLS if read_only_recovery.get() else allowed,
            args=raw_args,
        )
        if denial is not None:
            if name == "consult_resource_agent":
                # Keep the Resource Agent contract fields on pre-dispatch denials.
                denial = _resource_agent_denial(denial)
            denial = _redact_payload(denial, secrets)
            if budget is not None:
                budget.record_tool_outcome(
                    call_id=call_id,
                    name=name,
                    args=raw_args,
                    payload=denial,
                    is_error=True,
                )
            await _emit_wrapper_tool_activity(
                name=name,
                call_id=call_id,
                input_data=raw_args,
                payload=denial,
            )
            return _error_message(name, call_id, denial)

        async def stop_uncertain_write() -> ToolMessage:
            payload = tool_error_payload(
                UNKNOWN_COMMIT_CODE,
                "This operation may have changed saved work. Review saved work before starting a new turn.",
                side_effect="unknown",
                allowed_actions=["review_saved_work"],
            )
            if budget is not None:
                budget.record_tool_outcome(
                    call_id=call_id, name=name, args=raw_args, payload=payload, is_error=True,
                )
                budget._set_stop("repairs", blocked_code=UNKNOWN_COMMIT_CODE)
            await _emit_wrapper_tool_activity(
                name=name, call_id=call_id, input_data=raw_args, payload=payload,
            )
            return _error_message(name, call_id, payload)

        if state.get("unsafe_legacy_tool_batch"):
            return await stop_uncertain_write()

        tool = request.tool
        validation_error = _validate_tool_arguments(tool, name, raw_args)
        if validation_error is not None:
            validation_error = _redact_payload(validation_error, secrets)
            if budget is not None:
                budget.record_tool_outcome(
                    call_id=call_id,
                    name=name,
                    args=raw_args,
                    payload=validation_error,
                    is_error=True,
                )
            await _emit_wrapper_tool_activity(
                name=name,
                call_id=call_id,
                input_data=raw_args,
                payload=validation_error,
            )
            return _error_message(name, call_id, validation_error)

        safe_read = name in RECOVERABLE_READ_TOOLS
        # Resource Agent lookup and artifact references may persist workbench changes.
        unreceipted_write = not safe_read and name not in {ANCHOR_TOOL, QUESTION_TOOL, FORMAL_ASSESSMENT_TOOL}
        dispatch_slot = state.get("tool_dispatch_slot")
        waiting_for_assessment = name == ASSESSMENT_TOOL and state.get("await_assessment_approval")
        if (
            unreceipted_write
            and budget is not None
            and dispatch_slot in budget.progress.get("unreceipted_dispatches", {})
        ):
            return await stop_uncertain_write()

        budget_call_id = call_id
        formal_dispatch = None
        if name == FORMAL_ASSESSMENT_TOOL and budget is not None and dispatch_slot is not None:
            formal_dispatch = {"slot": dispatch_slot, "args_digest": digest_value(dict(raw_args))}
            completed = budget.progress.get("assessment_dispatch_receipt", {})
            if all(completed.get(key) == value for key, value in formal_dispatch.items()):
                with closing(connect_db(db_path)) as con:
                    event = get_formal_assessment(con, state["session_id"], completed["event_id"])
                payload = formal_assessment_tool_result(event)
                if call_id in budget.progress["pending_tool_calls"]:
                    budget.record_tool_outcome(call_id=call_id, name=name, args=raw_args, payload=payload, is_error=False)
                receipt = json.dumps(payload)
                await emit_tool_activity(phase="start", call_id=call_id, name=name, input_data=raw_args)
                await emit_tool_activity(phase="end", call_id=call_id, name=name, output_data=receipt, status="ok")
                return ToolMessage(content=receipt, name=name, tool_call_id=call_id)
        if name == ANCHOR_TOOL:
            operation = state.get("anchor_operation")
            try:
                if operation is None or budget is None or operation["run_id"] != budget.envelope["run_id"]:
                    raise ApiProblem(
                        409, "OPERATION_UNAVAILABLE",
                        "This checkpoint has no matching anchor operation. Check saved anchors before retrying.",
                        field="operation",
                    )
                check_anchor_payload(operation, raw_args)
                slot, receipt = load_anchor_operation(db_path, operation)
                budget_call_id = anchor_budget_key(slot)
            except ApiProblem as exc:
                payload = tool_error_payload(exc.code, exc.message, field=exc.field)
                if budget is not None:
                    budget.record_tool_outcome(
                        call_id=call_id, name=name, args=raw_args, payload=payload, is_error=True,
                    )
                    # A fresh tool call cannot resolve an ambiguous legacy operation.
                    budget._set_stop("repairs", blocked_code=exc.code)
                await _emit_wrapper_tool_activity(
                    name=name, call_id=call_id, input_data=raw_args, payload=payload,
                )
                return _error_message(name, call_id, payload)
            if receipt is not None:
                if budget_call_id in budget.progress["pending_tool_calls"]:
                    payload = json.loads(receipt)
                    budget.record_tool_outcome(
                        call_id=budget_call_id, name=name, args=raw_args, payload=payload, is_error=False,
                    )
                await emit_tool_activity(phase="start", call_id=call_id, name=name, input_data=raw_args)
                await emit_tool_activity(phase="end", call_id=call_id, name=name, output_data=receipt, status="ok")
                return ToolMessage(content=receipt, name=name, tool_call_id=call_id)

        if budget is not None:
            try:
                budget.reserve_tool_call(call_id=budget_call_id, name=name, args=raw_args)
            except RunBudgetExceeded as exc:
                payload = budget.budget_error_payload(exc.field)
                if name == "consult_resource_agent":
                    payload = _resource_agent_denial(payload)
                payload = _redact_payload(payload, secrets)
                await _emit_wrapper_tool_activity(
                    name=name,
                    call_id=call_id,
                    input_data=raw_args,
                    payload=payload,
                )
                return _error_message(name, call_id, payload)

        assessment_approval = state.get("assessment_approval")
        assessment_can_wait = name == ASSESSMENT_TOOL and assessment_approval is None
        if unreceipted_write and not assessment_can_wait and budget is not None and dispatch_slot is not None:
            # This orders durable intent before the write; it is not proof of commit.
            budget.progress.setdefault("unreceipted_dispatches", {})[dispatch_slot] = {
                "name": name,
                "args_digest": digest_value({"args": dict(raw_args), "assessment_approval": assessment_approval}),
            }
            budget.sync_active_time()

        stop_before_execute = budget.stop_reason if budget is not None else None
        try:
            check_run_ownership()
            if waiting_for_assessment:
                # Approval is graph state, not a completed or model-visible tool result.
                args = tool.tool_call_schema.model_validate(raw_args).model_dump()
                approval = await asyncio.to_thread(tool.func, **args, state=state)
                check_run_ownership()
                if isinstance(approval, dict):
                    return ToolMessage(content="", artifact=approval, name=name, tool_call_id=call_id)
                result = ToolMessage(content=approval, name=name, tool_call_id=call_id)
                await _emit_wrapper_tool_activity(
                    name=name, call_id=call_id, input_data=raw_args,
                    payload=_parse_json_object(approval) or {},
                )
            else:
                try:
                    result = await execute(request)
                except sqlite3.OperationalError as exc:
                    if not safe_read or not _is_transient_read_error(exc):
                        raise
                    delay = random.uniform(0, 0.05)
                    if budget is not None:
                        if budget.check_active_dispatch() is not None or delay >= budget.allowances["deadline_seconds"]:
                            raise
                    await asyncio.sleep(delay)
                    check_run_ownership()
                    if budget is not None:
                        budget.reserve_tool_call(call_id=budget_call_id, name=name, args=raw_args, retry=True)
                    result = await execute(request)
            check_run_ownership()
        except (GraphBubbleUp, RunOwnershipLost):
            raise
        except RunBudgetExceeded as exc:
            if budget is None:
                failure = tool_error_payload(
                    "BUDGET_EXHAUSTED",
                    f"Learn run budget exhausted before '{name}' completed.",
                    side_effect="none" if safe_read else "unknown",
                )
            else:
                failure = budget.budget_error_payload(exc.field, side_effect="none" if safe_read else "unknown")
            if budget is not None:
                budget.record_tool_outcome(
                    call_id=budget_call_id,
                    name=name,
                    args=raw_args,
                    payload=failure,
                    is_error=True,
                )
            if name == "consult_resource_agent":
                failure = _resource_agent_denial(failure)
            failure = _redact_payload(failure, secrets)
            await _emit_wrapper_tool_activity(
                name=name,
                call_id=call_id,
                input_data=raw_args,
                payload=failure,
            )
            return _error_message(name, call_id, failure)
        except Exception as exc:
            if name == ANCHOR_TOOL or is_invalid_resume(exc):
                raise
            detail = redact_secrets(str(exc) or exc.__class__.__name__, secrets)
            logger.error(
                "Unexpected infrastructure failure in tool '%s': %s",
                name,
                detail,
            )
            if unreceipted_write:
                return await stop_uncertain_write()
            failure = read_failure_payload(name)
            if budget is not None:
                budget.record_tool_outcome(
                    call_id=budget_call_id,
                    name=name,
                    args=raw_args,
                    payload=failure,
                    is_error=True,
                )
            return _error_message(name, call_id, failure)

        if (
            budget is not None
            and budget.stop_reason is not None
            and budget.stop_reason != stop_before_execute
            and not _result_is_error(result)
            and not _result_is_committed_success(name, result)
        ):
            payload = budget.budget_error_payload(
                budget.stop_reason,
                side_effect="unknown",
            )
            if name == "consult_resource_agent":
                payload = _resource_agent_denial(payload)
            payload = _redact_payload(payload, secrets)
            budget.record_tool_outcome(
                call_id=budget_call_id,
                name=name,
                args=raw_args,
                payload=payload,
                is_error=True,
            )
            await emit_tool_activity(
                phase="end",
                call_id=call_id,
                name=name,
                output_data=json.dumps(payload, ensure_ascii=False),
                status="error",
            )
            return _error_message(name, call_id, payload)

        normalized = _normalize_result(result, name=name, call_id=call_id, secrets=secrets)
        parsed = _parse_json_object(getattr(normalized, "content", None))
        if unreceipted_write and parsed is not None and parsed.get("side_effect") == "unknown":
            return await stop_uncertain_write()
        if budget is not None:
            outcome_payload: Mapping[str, Any]
            if parsed is not None:
                outcome_payload = parsed
            else:
                outcome_payload = {
                    "message": str(getattr(normalized, "content", "") or ""),
                }
            is_error = getattr(normalized, "status", None) == "error" or (
                parsed is not None and _is_error_payload(parsed)
            )
            if formal_dispatch is not None and not is_error and parsed and parsed.get("assessment"):
                budget.progress["assessment_dispatch_receipt"] = {
                    **formal_dispatch, "event_id": parsed["assessment"]["id"],
                }
            budget.record_tool_outcome(
                call_id=budget_call_id,
                name=name,
                args=raw_args,
                payload=outcome_payload,
                is_error=is_error,
            )
        return normalized

    return wrap_tool_call
