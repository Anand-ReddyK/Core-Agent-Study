"""Knowledge-Pack-gated `learn` LangGraph agent with deterministic Topic Context."""

from __future__ import annotations

from contextlib import closing
import copy
from pathlib import Path
from typing import Annotated, Any, TypedDict
import asyncio
import uuid

from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import interrupt
from pydantic import ValidationError

from app.db import connect_db
from app.domain.providers import get_provider_record, provider_secrets
from app.features.live_study.diagnostics import (
    capture_opening_learn_prompt,
    serialize_prompt_messages,
    serialize_tool_schemas,
)
from app.runtime.anchor_operations import ANCHOR_TOOL, AnchorOperation, prepare_anchor_operations
from app.runtime.chat_graph import ModelResolver
from app.runtime.live_verification import (
    build_verification_tail_messages,
    consume_verification_pointers,
    format_verification_corrections,
    peek_verification_pointers,
)
from app.runtime.provider_fallback import FALLBACK_INTERRUPT, FallbackDenied
from app.runtime.provider_policy import invoke_provider_model
from app.runtime.readiness_gate import (
    PACK_GATE_LABEL,
    PACK_GATE_STAGE,
    claim_gate_success_emission,
    format_gate_blocked_message,
    load_or_evaluate_gate,
)
from app.runtime.run_budget import (
    RunBudgetExceeded,
    format_completion_feedback,
    get_active_run_budget,
)
from app.runtime.assessments import assessment_tools_for_session, build_formal_assessment_tool, uses_formal_assessments
from app.runtime.session_prefix import ensure_frozen_prefix, prefix_identity
from app.runtime.streaming import emit_stage, emit_tool_activity
from app.runtime.study_questions import build_question_tool
from app.runtime.study_tools import (
    build_study_tools,
    resolve_session_subject_and_targets,
)
from app.runtime.tool_outcomes import (
    ASSESSMENT_TOOL,
    RECOVERABLE_READ_TOOLS,
    authorize_tool_dispatch,
    build_learn_tool_wrapper,
    handle_tool_validation_error,
    read_only_recovery,
    reject_malformed_tool_batch,
)


class LearnState(TypedDict, total=False):
    """Checkpointed state for the `learn` interactive teaching graph."""

    messages: Annotated[list[BaseMessage], add_messages]
    provider_id: str
    model_id: str
    session_id: str
    subject_id: str
    target_subtopic_ids: list[str]
    pack_missing_readiness: dict[str, Any] | None
    verification_pointers: list[dict[str, Any]]
    frozen_prefix: str
    frozen_prefix_identity: str
    run_envelope: dict[str, Any]
    next_action: str
    completion_feedback: str | None
    anchor_operations: dict[str, AnchorOperation]
    anchor_edits_approved: bool
    tool_cursor: int
    assessment_approval: dict[str, Any] | None
    provider_fallback_pause: dict[str, Any]
    provider_fallback_resume_reason: str | None


def build_learn_graph(
    checkpointer: BaseCheckpointSaver | None,
    *,
    db_path: Path,
    model_resolver: ModelResolver | None = None,
    http_transport: Any | None = None,
    allowed_roots: Any | None = None,
) -> CompiledStateGraph:
    """Compile the Knowledge-Pack-gated `learn` LangGraph agent."""
    tools = build_study_tools(
        db_path,
        model_resolver=model_resolver,
        include_topic_context=False,
        include_resource_agent=True,
        include_artifact_read=True,
        http_transport=http_transport,
        allowed_roots=allowed_roots,
    )
    tools.extend([build_question_tool(db_path), build_formal_assessment_tool(db_path)])
    allowed_tool_names = frozenset(tool.name for tool in tools)
    learn_tool_wrapper = build_learn_tool_wrapper(
        db_path,
        allowed_tool_names=allowed_tool_names,
    )
    tool_node = ToolNode(
        tools,
        awrap_tool_call=learn_tool_wrapper,
        handle_tool_errors=handle_tool_validation_error,
    )

    async def check_readiness_node(state: LearnState) -> dict[str, Any]:
        session_id = str(state.get("session_id") or "")
        with closing(connect_db(db_path)) as con:
            subject_id, targets = resolve_session_subject_and_targets(
                con,
                str(state.get("subject_id") or ""),
                list(state.get("target_subtopic_ids") or []),
                session_id,
            )
        record = load_or_evaluate_gate(
            db_path,
            session_id,
            mode="learn",
            subject_id=subject_id,
            target_ids=targets,
        )
        readiness = record.get("readiness")
        if not isinstance(readiness, dict):
            readiness = {
                "ready": False,
                "code": "pack_missing",
                "subject_id": subject_id,
                "missing_subtopics": [],
                "sibling_unpacked": [],
            }

        if not record.get("ready"):
            call_id = f"gate-{uuid.uuid4().hex[:8]}"
            msg = format_gate_blocked_message(readiness)
            await emit_stage(
                PACK_GATE_STAGE,
                PACK_GATE_LABEL,
                "error",
                detail="pack_missing",
            )
            await emit_tool_activity(
                phase="end",
                call_id=call_id,
                name="check_learn_readiness",
                input_data={"subject_id": subject_id, "targets": targets},
                output_data=readiness,
                status="error",
            )
            budget = get_active_run_budget()
            if budget is not None:
                snapshot = budget.mark_terminal(status="blocked", detail="pack_missing")
                snapshot["remaining_requirements"] = [
                    {
                        "code": "PACK_MISSING",
                        "field": "pack_missing",
                        "message": "An active Knowledge Pack is required before Learn can run.",
                        "allowed_actions": ["research_pack"],
                    }
                ]
                budget.envelope = snapshot
            return {
                "subject_id": subject_id,
                "target_subtopic_ids": targets,
                "pack_missing_readiness": readiness,
                "messages": [AIMessage(content=msg)],
            }

        if claim_gate_success_emission(
            db_path,
            session_id,
            mode="learn",
            subject_id=subject_id,
            target_ids=targets,
        ):
            await emit_stage(PACK_GATE_STAGE, PACK_GATE_LABEL, "done")
        pointers = peek_verification_pointers(db_path, session_id)
        identity = prefix_identity("learn", subject_id, targets)
        frozen_prefix = state.get("frozen_prefix")
        if not frozen_prefix or state.get("frozen_prefix_identity") != identity:
            frozen_prefix = ensure_frozen_prefix(
                db_path,
                session_id,
                mode="learn",
                subject_id=subject_id,
                target_ids=targets,
            )
        return {
            "subject_id": subject_id,
            "target_subtopic_ids": targets,
            "pack_missing_readiness": None,
            "verification_pointers": pointers,
            "frozen_prefix": frozen_prefix,
            "frozen_prefix_identity": identity,
            "provider_fallback_resume_reason": None,
        }

    def route_after_gate(state: LearnState) -> str:
        if state.get("pack_missing_readiness"):
            return END
        return "model"

    async def call_model(state: LearnState) -> dict[str, Any]:
        if model_resolver is None:
            raise RuntimeError("Model resolver is required to execute learn graph.")
        budget = get_active_run_budget()
        if budget is not None and budget.check_model_dispatch() is not None:
            return {
                "next_action": "stop",
                "run_envelope": budget.snapshot(),
            }
        session_id = str(state.get("session_id") or "")
        frozen_prefix = state.get("frozen_prefix")
        identity = prefix_identity(
            "learn",
            str(state.get("subject_id") or ""),
            list(state.get("target_subtopic_ids") or []),
        )
        if not frozen_prefix or state.get("frozen_prefix_identity") != identity:
            with closing(connect_db(db_path)) as con:
                subject_id, targets = resolve_session_subject_and_targets(
                    con,
                    str(state.get("subject_id") or ""),
                    list(state.get("target_subtopic_ids") or []),
                    session_id,
                )
            identity = prefix_identity("learn", subject_id, targets)
            frozen_prefix = ensure_frozen_prefix(
                db_path,
                session_id,
                mode="learn",
                subject_id=subject_id,
                target_ids=targets,
            )
        pointers = list(state.get("verification_pointers") or [])
        correction_text = format_verification_corrections(pointers)
        sys_prompt = frozen_prefix
        transcript_messages = list(state.get("messages") or [])
        feedback = state.get("completion_feedback")
        messages = [
            SystemMessage(content=sys_prompt),
            *([SystemMessage(content=str(feedback))] if feedback else []),
            *transcript_messages,
            *build_verification_tail_messages(pointers),
        ]
        visible_tools = assessment_tools_for_session(tools, formal=uses_formal_assessments(db_path, session_id))
        if read_only_recovery.get():
            visible_tools = [tool for tool in tools if tool.name in RECOVERABLE_READ_TOOLS]
        prior_types = {
            str(getattr(message, "type", "") or getattr(message, "role", "")).lower()
            for message in transcript_messages
        }
        if session_id:
            provider = get_provider_record(db_path, str(state.get("provider_id") or ""))
            secret_values = provider_secrets(provider)
            await asyncio.to_thread(
                capture_opening_learn_prompt,
                db_path,
                session_id=session_id,
                messages=messages,
                provider_id=str(state.get("provider_id") or ""),
                model_id=str(state.get("model_id") or ""),
                secrets=secret_values,
                tool_schemas=serialize_tool_schemas(visible_tools),
                frozen_prefix=frozen_prefix,
                tail_corrections=correction_text,
                transcript=serialize_prompt_messages(
                    transcript_messages,
                    secrets=secret_values,
                ),
                capture_opening=not (prior_types & {"ai", "assistant", "tool"}),
            )
        try:
            response = await invoke_provider_model(
                lambda provider_id, model_id: model_resolver(provider_id, model_id, session_id),
                (str(state["provider_id"]), str(state["model_id"])),
                messages,
                tools=visible_tools,
                learn_fallback_subject=state.get("subject_id"),
                fallback_resume_reason=state.get("provider_fallback_resume_reason"),
            )
        except FallbackDenied as denied:
            return {
                "next_action": "wait_for_provider_fallback",
                "provider_fallback_pause": {
                    "type": FALLBACK_INTERRUPT,
                    "code": denied.code,
                    "message": denied.message,
                    "constraint": denied.constraint,
                    "primary_error_code": denied.primary_code,
                    "actions": ["authorize_provider_fallback", "retry_selected_model"],
                },
                "provider_fallback_resume_reason": None,
                "run_envelope": budget.snapshot() if budget is not None else {},
            }
        except RunBudgetExceeded:
            if budget is not None:
                return {
                    "next_action": "stop",
                    "run_envelope": budget.snapshot(),
                    "frozen_prefix": frozen_prefix,
                    "frozen_prefix_identity": identity,
                }
            raise
        pointer_ids = [
            str(pointer.get("id") or "")
            for pointer in list(state.get("verification_pointers") or [])
            if isinstance(pointer, dict) and str(pointer.get("id") or "").strip()
        ]
        if pointer_ids and session_id:
            await asyncio.to_thread(
                consume_verification_pointers,
                db_path,
                session_id,
                pointer_ids,
            )
        model_messages = (
            await reject_malformed_tool_batch(response, allowed_tool_names)
            if isinstance(response, AIMessage) and response.invalid_tool_calls
            else [response]
        )
        next_action = "stop" if (budget is not None and budget.stop_reason is not None) else ""
        return {
            "messages": model_messages,
            "frozen_prefix": frozen_prefix,
            "frozen_prefix_identity": identity,
            "completion_feedback": None,
            "next_action": next_action,
            "provider_fallback_resume_reason": None,
            "run_envelope": budget.snapshot() if budget is not None else {},
            "tool_cursor": 0,
            "anchor_operations": {},
            "anchor_edits_approved": False,
            "assessment_approval": None,
        }

    def route_after_model(state: LearnState) -> str:
        if state.get("next_action") == "wait_for_provider_fallback":
            return "wait_for_provider_fallback"
        budget = get_active_run_budget()
        if budget is not None:
            budget.sync_active_time()
            if budget.stop_reason is not None:
                return "stop"
        if state.get("next_action") == "stop":
            return "stop"
        messages = list(state.get("messages") or [])
        if not messages:
            return "check_completion"
        last = messages[-1]
        if isinstance(last, ToolMessage):
            return route_after_tools(state)
        calls = getattr(last, "tool_calls", None)
        if not calls:
            return "check_completion"
        if read_only_recovery.get() or all(call["name"] in RECOVERABLE_READ_TOOLS for call in calls):
            return "tools"
        if any(call["name"] == ANCHOR_TOOL for call in calls):
            return "prepare_anchors"
        return route_serial_tools(state)

    def wait_for_provider_fallback(state: LearnState) -> dict[str, Any]:
        # This node can replay at resume without repeating the failed model attempts.
        pause = state["provider_fallback_pause"]
        interrupt(pause)
        return {"provider_fallback_resume_reason": pause["primary_error_code"] or pause["code"]}

    async def prepare_anchors(state: LearnState) -> dict[str, Any]:
        budget = get_active_run_budget()
        operations = {}
        messages = state["messages"]
        if budget is not None and budget.check_active_dispatch() is None:
            operations = await asyncio.to_thread(
                prepare_anchor_operations,
                db_path,
                run_id=budget.envelope["run_id"],
                session_id=state["session_id"],
                subject_id=state["subject_id"],
                message_position=len(messages),
                calls=messages[-1].tool_calls,
            )
        return {
            "anchor_operations": operations,
            "tool_cursor": 0,
            "anchor_edits_approved": False,
            "assessment_approval": None,
        }

    def approve_anchor_edits(state: LearnState) -> dict[str, Any]:
        budget = get_active_run_budget()
        if budget is None or budget.check_active_dispatch() is not None:
            return {}
        calls = state["messages"][-1].tool_calls
        proposals = []
        schema = tool_node.tools_by_name[ANCHOR_TOOL].tool_call_schema
        for index, operation in state["anchor_operations"].items():
            if operation["action"] != "edit_anchor":
                continue
            args = calls[int(index)]["args"]
            try:
                proposal = schema.model_validate(args).model_dump(exclude_none=True)
            except ValidationError:
                continue
            if (
                not proposal.get("expected_revision")
                or not str(proposal.get("title", "")).strip()
                or authorize_tool_dispatch(
                    db_path, state, tool_name=ANCHOR_TOOL, tool_registered=True,
                    allowed_tool_names=allowed_tool_names, args=args,
                )
            ):
                continue
            proposals.append(proposal)
        if not proposals:
            return {}
        fields = "\n\n".join(
            "\n".join(f"{key.replace('_', ' ').capitalize()}: {value}" for key, value in proposal.items())
            for proposal in proposals
        )
        decision = interrupt(
            {
                "type": "teaching_anchor_confirmation",
                "question": (
                    "Review the proposed Teaching Anchor edits. Type approve to apply them "
                    f"or skip to keep the saved anchors.\n\n{fields}"
                ),
                "proposed": proposals,
            }
        )
        return {
            "anchor_edits_approved": isinstance(decision, str) and decision.strip().lower() == "approve",
        }

    async def dispatch_parallel_or_legacy_tools(state: LearnState, config: RunnableConfig) -> dict[str, Any]:
        messages = state["messages"]
        calls = messages[-1].tool_calls
        # Older checkpoints may enter this node directly with a mixed batch.
        singleton_compatibility = len(calls) == 1 and calls[0]["name"] in {ASSESSMENT_TOOL, ANCHOR_TOOL}
        unsafe_legacy_batch = not (
            read_only_recovery.get()
            or singleton_compatibility
            or all(call["name"] in RECOVERABLE_READ_TOOLS for call in calls)
        )
        return await tool_node.ainvoke({**state, "unsafe_legacy_tool_batch": unsafe_legacy_batch}, config)

    async def invoke_tool_group(
        state: LearnState, config: RunnableConfig, *, await_assessment_approval: bool = False,
    ) -> dict[str, Any]:
        # Only adjacent reads can share a checkpoint; writes and waits keep provider order.
        cursor = state["tool_cursor"]
        messages = state["messages"]
        model_index = next(
            i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], AIMessage)
        )
        model_message = messages[model_index]
        calls = model_message.tool_calls
        end = cursor + 1
        if calls[cursor]["name"] in RECOVERABLE_READ_TOOLS:
            while end < len(calls) and calls[end]["name"] in RECOVERABLE_READ_TOOLS:
                end += 1
        tool_input = {
            **state,
            "anchor_operation": state["anchor_operations"].get(str(cursor)),
            "tool_dispatch_slot": f"{model_index + 1}:{cursor}",
            "tool_batch_size": len(calls),
            "await_assessment_approval": await_assessment_approval,
            "messages": [
                *messages[:model_index],
                model_message.model_copy(update={"tool_calls": calls[cursor:end]}),
                *messages[model_index + 1:],
            ],
        }
        result = await tool_node.ainvoke(tool_input, config)
        if await_assessment_approval:
            approval = result["messages"][0].artifact
            if approval is not None:
                return {"assessment_approval": approval}
        return {**result, "tool_cursor": end}

    async def dispatch_tool_group(state: LearnState, config: RunnableConfig) -> dict[str, Any]:
        result = await invoke_tool_group(state, config)
        return {**result, "assessment_approval": None}

    async def wait_for_assessment(state: LearnState, config: RunnableConfig) -> dict[str, Any]:
        return await invoke_tool_group(state, config, await_assessment_approval=True)

    def route_serial_tools(state: LearnState) -> str:
        budget = get_active_run_budget()
        if budget is not None and budget.check_active_dispatch() is not None:
            return "stop"
        model_message = next(
            message for message in reversed(state["messages"]) if isinstance(message, AIMessage)
        )
        cursor = state["tool_cursor"]
        if cursor == len(model_message.tool_calls):
            return route_after_tools(state)
        name = model_message.tool_calls[cursor]["name"]
        if name in RECOVERABLE_READ_TOOLS:
            return "dispatch_parallel_reads"
        if name == ASSESSMENT_TOOL and state.get("assessment_approval") is None:
            return "wait_for_assessment"
        return "dispatch_serial_tool"

    def route_after_preparing_anchors(state: LearnState) -> str:
        if any(operation["action"] == "edit_anchor" for operation in state["anchor_operations"].values()):
            return "approve_anchor_edits"
        return route_serial_tools(state)

    async def check_completion_node(state: LearnState) -> dict[str, Any]:
        del state
        budget = get_active_run_budget()
        if budget is None:
            return {"next_action": "stop"}
        if not budget.register_step("check_completion"):
            return {"next_action": "stop", "run_envelope": budget.snapshot()}
        budget.sync_active_time()
        if budget.stop_reason is not None:
            return {"next_action": "stop", "run_envelope": budget.snapshot()}
        defects = budget.completion_blocking_defects()
        policy_defect = budget.policy_blocking_defect()
        if defects:
            if policy_defect is not None:
                code = str(policy_defect.get("code") or "BLOCKED")
                budget.blocked_code = code
                budget._set_stop("repairs", blocked_code=code)
                return {"next_action": "stop", "run_envelope": budget.snapshot()}
            budget.record_no_progress_response()
            if budget.stop_reason is not None:
                return {"next_action": "stop", "run_envelope": budget.snapshot()}
            if not budget.authorize_repair():
                return {"next_action": "stop", "run_envelope": budget.snapshot()}
            return {
                "next_action": "model",
                "completion_feedback": format_completion_feedback(defects),
                "run_envelope": budget.snapshot(),
            }
        budget.completion_passed = True
        return {
            "next_action": "stop",
            "completion_feedback": None,
            "run_envelope": budget.snapshot(),
        }

    def route_after_check_completion(state: LearnState) -> str:
        return "model" if state.get("next_action") == "model" else "stop"

    def route_after_tools(state: LearnState) -> str:
        del state
        budget = get_active_run_budget()
        if budget is None:
            return "model"
        budget.sync_active_time()
        if budget.stop_reason is not None:
            return "stop"
        if budget.progress.get("needs_repair"):
            if not budget.authorize_repair():
                return "stop"
        return "model"

    async def stop_node(state: LearnState) -> dict[str, Any]:
        budget = get_active_run_budget()
        if budget is None:
            envelope = copy.deepcopy(dict(state.get("run_envelope") or {}))
            if envelope.get("status") in (None, "running"):
                envelope["status"] = "completed"
            return {
                "next_action": "end",
                "completion_feedback": None,
                "run_envelope": envelope,
            }
        budget.sync_active_time()
        status, detail = budget.resolve_terminal_status()
        envelope = budget.mark_terminal(status=status, detail=detail)
        messages: list[Any] = []
        if status != "completed":
            messages.append(
                AIMessage(
                    content=budget.stop_notice(status=status, detail=detail),
                    name="learn_run_stop",
                )
            )
        return {
            "messages": messages,
            "next_action": "end",
            "completion_feedback": None,
            "run_envelope": envelope,
        }

    builder = StateGraph(LearnState)
    builder.add_node("check_readiness", check_readiness_node)
    builder.add_node("model", call_model)
    builder.add_node("tools", dispatch_parallel_or_legacy_tools)
    builder.add_node("prepare_anchors", prepare_anchors)
    builder.add_node("approve_anchor_edits", approve_anchor_edits)
    builder.add_node("dispatch_serial_tool", dispatch_tool_group)
    builder.add_node("dispatch_parallel_reads", dispatch_tool_group)
    builder.add_node("wait_for_assessment", wait_for_assessment)
    builder.add_node("wait_for_provider_fallback", wait_for_provider_fallback)
    builder.add_node("check_completion", check_completion_node)
    builder.add_node("stop", stop_node)
    builder.add_edge(START, "check_readiness")
    builder.add_conditional_edges(
        "check_readiness",
        route_after_gate,
        {"model": "model", END: END},
    )
    batch_routes = {
        "dispatch_serial_tool": "dispatch_serial_tool",
        "dispatch_parallel_reads": "dispatch_parallel_reads",
        "wait_for_assessment": "wait_for_assessment",
        "model": "model",
        "stop": "stop",
    }
    builder.add_conditional_edges(
        "model",
        route_after_model,
        {
            **batch_routes,
            "tools": "tools",
            "prepare_anchors": "prepare_anchors",
            "check_completion": "check_completion",
            "wait_for_provider_fallback": "wait_for_provider_fallback",
        },
    )
    builder.add_edge("wait_for_provider_fallback", "model")
    builder.add_conditional_edges(
        "tools",
        route_after_tools,
        {"model": "model", "stop": "stop"},
    )
    builder.add_conditional_edges(
        "prepare_anchors",
        route_after_preparing_anchors,
        {**batch_routes, "approve_anchor_edits": "approve_anchor_edits"},
    )
    for node in ("approve_anchor_edits", "dispatch_serial_tool", "dispatch_parallel_reads", "wait_for_assessment"):
        builder.add_conditional_edges(node, route_serial_tools, batch_routes)
    builder.add_conditional_edges(
        "check_completion",
        route_after_check_completion,
        {"model": "model", "stop": "stop"},
    )
    builder.add_edge("stop", END)
    return builder.compile(checkpointer=checkpointer)
