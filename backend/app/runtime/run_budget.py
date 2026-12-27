"""Central Learn run budget, nested reservation and progress policy (#120).

LangGraph remains the only scheduler. Every model/tool invocation reserves from
the same persisted run envelope; progress compares tool arguments and verified
results, and completion is accepted only after the workflow checker passes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextvars import ContextVar
import copy
import hashlib
import json
from typing import Any

from app.db import check_run_ownership, stream_ownership_check
from app.runtime.model_usage import NormalizedUsage, extract_usage_from_message
from app.runtime.provider_fallback import FallbackChoice
from app.runtime.run_envelope import (
    WAITING_STATUS,
    ensure_envelope_fields,
    mark_run_envelope_status,
    now_iso,
    pause_envelope_active_time,
    sync_envelope_active_time,
)


# Explicit backstop in addition to the LangGraph recursion_limit configuration.
LEARN_GRAPH_RECURSION_LIMIT = 48
LEARN_GRAPH_STEP_CEILING = 24
# Conservative fallback when a provider does not report cost under a spending cap.
DEFAULT_ESTIMATED_COST_PER_TOKEN_USD = 0.00002

POLICY_BLOCKING_CODES = frozenset(
    {
        "TOOL_NOT_ALLOWED", "OUT_OF_SCOPE", "SESSION_CLOSED", "SUBJECT_NOT_FOUND",
        "OPERATION_UNAVAILABLE", "OPERATION_CONFLICT", "MUTATION_COMMIT_UNKNOWN",
    }
)
# Optional cross-reference errors do not mean the learner-facing answer failed.
NON_COMPLETION_BLOCKING_CODES = frozenset({"ARTIFACT_NOT_FOUND"})
BUDGET_FIELDS = (
    "model_calls",
    "tool_calls",
    "tokens",
    "estimated_cost_usd",
    "deadline_seconds",
    "repairs",
    "repeated_failures",
)

_ALLOWED_BUDGET_ACTIONS = ["report_partial", "resume_with_new_budget"]


def format_completion_feedback(defects: Sequence[Mapping[str, Any]]) -> str:
    lines = [
        "Workflow check rejected completion. Correct these specific defects or state the blocker:"
    ]
    for defect in defects:
        lines.append(
            "- "
            f"{defect.get('tool') or 'tool'} [{defect.get('code') or 'DEFECT'}] "
            f"field={defect.get('field')}: {defect.get('message') or ''} "
            f"(allowed: {', '.join(defect.get('allowed_actions') or []) or 'fix_and_retry'})"
        )
    lines.append("Do not claim completion until every defect is resolved.")
    return "\n".join(lines)


class RunBudgetExceeded(RuntimeError):
    """Raised before dispatch when an allowance no longer permits the call."""

    def __init__(self, field: str, envelope: Mapping[str, Any]) -> None:
        self.field = field
        self.envelope = copy.deepcopy(dict(envelope))
        super().__init__(f"Learn run budget exhausted: {field}")


_ACTIVE_RUN_BUDGET: ContextVar["RunBudget | None"] = ContextVar(
    "workbench_active_learn_run_budget",
    default=None,
)


def get_active_run_budget() -> "RunBudget | None":
    return _ACTIVE_RUN_BUDGET.get()


def set_active_run_budget(budget: "RunBudget | None"):
    return _ACTIVE_RUN_BUDGET.set(budget)


def reset_active_run_budget(token: Any) -> None:
    _ACTIVE_RUN_BUDGET.reset(token)


def canonical_json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return repr(value)


def digest_value(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _numeric(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return default


def _text_from_message(message: Any) -> str:
    content = getattr(message, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, Mapping) and isinstance(item.get("text"), str):
                parts.append(str(item["text"]))
        return "".join(parts)
    return str(content or "")


def estimate_tokens(input_payload: Any, response: Any) -> int:
    chars = len(canonical_json(input_payload)) + len(_text_from_message(response))
    tool_arguments = getattr(response, "tool_call_chunks", None) or getattr(response, "tool_calls", None)
    if tool_arguments:
        chars += len(canonical_json(tool_arguments))
    return max(1, (chars + 3) // 4)


def _extract_reported_cost(response: Any) -> float | None:
    """Find an explicit provider-reported cost when available."""
    containers: list[Any] = []
    for name in ("response_metadata", "additional_kwargs", "usage_metadata"):
        value = getattr(response, name, None)
        if isinstance(value, Mapping):
            containers.append(value)
    if isinstance(response, Mapping):
        containers.append(response)
    for container in containers:
        for key in (
            "estimated_cost_usd",
            "cost_usd",
            "total_cost",
            "cost",
            "total_cost_usd",
        ):
            if key in container and container[key] is not None:
                value = _numeric(container[key], default=-1.0)
                if value >= 0:
                    return value
        for nested_name in ("usage", "token_usage"):
            nested = container.get(nested_name)
            if isinstance(nested, Mapping):
                for key in (
                    "estimated_cost_usd",
                    "cost_usd",
                    "total_cost",
                    "cost",
                    "total_cost_usd",
                ):
                    if key in nested and nested[key] is not None:
                        value = _numeric(nested[key], default=-1.0)
                        if value >= 0:
                            return value
    return None


def _usage_tokens(usage: NormalizedUsage) -> int | None:
    if usage.total_tokens is not None and usage.total_tokens >= 0:
        return int(usage.total_tokens)
    if usage.input_tokens is not None or usage.output_tokens is not None:
        return int(usage.input_tokens or 0) + int(usage.output_tokens or 0)
    return None


def extract_verified_milestone(tool_name: str, payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """Identify a confirmed study milestone from a successful tool result."""
    if payload.get("status") == "skipped":
        return None
    entity_type = payload.get("entity_type")
    if isinstance(entity_type, str) and entity_type.strip():
        identifier = (
            payload.get("entity_id")
            or payload.get("artifact_id")
            or payload.get("record_id")
        )
        if identifier is not None:
            milestone: dict[str, Any] = {
                "tool": tool_name,
                "entity_type": entity_type.strip(),
                "entity_id": str(identifier),
                "action": str(payload.get("action") or "changed"),
            }
            for key in ("subject_id", "subtopic_id"):
                if payload.get(key) is not None:
                    milestone[key] = str(payload[key])
            return milestone
    if payload.get("status") == "recorded":
        record_id = payload.get("record_id")
        recorded = payload.get("recorded") if isinstance(payload.get("recorded"), Mapping) else {}
        evidence_id = payload.get("evidence_id") or recorded.get("evidence_id")
        if evidence_id is None and isinstance(payload.get("evidence"), Mapping):
            evidence_id = payload["evidence"].get("evidence_id")
        if record_id is not None:
            return {
                "tool": tool_name,
                "entity_type": "learning_record",
                "entity_id": str(record_id),
                "action": str(payload.get("action") or "recorded"),
            }
        if evidence_id is not None:
            return {
                "tool": tool_name,
                "entity_type": "assessment_evidence",
                "entity_id": str(evidence_id),
                "action": "recorded",
            }
        if isinstance(payload.get("recorded"), Mapping):
            return {
                "tool": tool_name,
                "entity_type": "record",
                "entity_id": digest_value(payload)[:12],
                "action": "recorded",
            }
    if tool_name == "consult_resource_agent" and (
        payload.get("changed") or payload.get("added_or_changed")
    ):
        ids = (
            payload.get("added_resource_ids")
            or payload.get("new_resource_ids")
            or []
        )
        identifier = str(ids[0]) if isinstance(ids, list) and ids else digest_value(payload)[:12]
        return {
            "tool": tool_name,
            "entity_type": "resource_material",
            "entity_id": identifier,
            "action": "changed",
        }
    return None


class RunBudget:
    """Mutable live budget scope for one Learn run execution/resume."""

    def __init__(
        self,
        envelope: Mapping[str, Any],
        *,
        now_fn=now_iso,
        on_change: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._now_fn = now_fn
        self._on_change = on_change
        self.envelope = ensure_envelope_fields(envelope)
        if self.envelope.get("status") == "running" and not self.envelope.get("active_since"):
            self.envelope["active_since"] = self.now()
        self.stop_reason: str | None = None
        self.completion_passed = False
        self.blocked_code: str | None = None

    def _notify_changed(self) -> None:
        if self._on_change is not None:
            self._on_change(self.snapshot())

    def now(self) -> str:
        return str(self._now_fn())

    @property
    def allowances(self) -> dict[str, Any]:
        return self.envelope["remaining_allowances"]

    @property
    def limits(self) -> dict[str, Any]:
        return self.envelope["allowance_limits"]

    @property
    def progress(self) -> dict[str, Any]:
        return self.envelope["progress"]

    @property
    def accounting(self) -> dict[str, Any]:
        return self.envelope["usage_accounting"]

    def snapshot(self) -> dict[str, Any]:
        return copy.deepcopy(self.envelope)

    def sync_active_time(self) -> None:
        self.envelope = sync_envelope_active_time(self.envelope, now=self.now())
        self._notify_changed()

    def pause_active_time(self) -> None:
        self.envelope = pause_envelope_active_time(self.envelope, now=self.now())
        self._notify_changed()

    def _set_stop(self, field: str, *, blocked_code: str | None = None) -> None:
        if blocked_code is not None and self.blocked_code is None:
            self.blocked_code = blocked_code
        if self.stop_reason is None:
            self.stop_reason = field
        if field in self.allowances:
            value = _numeric(self.allowances.get(field), default=0.0)
            if field == "deadline_seconds":
                self.allowances[field] = round(max(0.0, value), 6)
            else:
                self.allowances[field] = max(0, int(value)) if float(value).is_integer() else max(0.0, value)
        self._notify_changed()

    def register_step(self, node: str) -> bool:
        """Count a graph node step against the explicit backstop ceiling."""
        del node
        self.progress["graph_steps"] = int(self.progress.get("graph_steps") or 0) + 1
        if int(self.progress["graph_steps"]) >= LEARN_GRAPH_STEP_CEILING:
            self._set_stop("recursion_limit")
            return False
        self._notify_changed()
        return True

    def check_active_dispatch(self) -> str | None:
        """Sync active time and return the blocking stop field before dispatch."""
        self.sync_active_time()
        if self.stop_reason is not None:
            return self.stop_reason
        if _numeric(self.allowances.get("deadline_seconds"), default=0.0) <= 0:
            self._set_stop("deadline_seconds")
            return "deadline_seconds"
        return None

    def check_model_dispatch(self) -> str | None:
        """Return any pre-model stop/deadline/zero token/cost cap blocker."""
        blocked = self.check_active_dispatch()
        if blocked is not None:
            return blocked
        for field in ("tokens", "estimated_cost_usd"):
            if _numeric(self.allowances.get(field), default=0.0) <= 0:
                self._set_stop(field)
                return field
        return None

    def require_model_call_available(self) -> None:
        blocked = self.check_model_dispatch()
        if blocked is not None:
            raise RunBudgetExceeded(blocked, self.envelope)
        if _numeric(self.allowances.get("model_calls"), default=0.0) <= 0:
            self._set_stop("model_calls")
            raise RunBudgetExceeded("model_calls", self.envelope)

    def record_provider_fallback(
        self, choice: FallbackChoice, status: str, **details: str,
    ) -> None:
        self.envelope.setdefault("provider_fallback_outcomes", []).append({**choice, "status": status, **details})
        if status == "succeeded":
            self.envelope["provider_fallback_used"] = dict(choice)
        self._notify_changed()

    def reserve_model_call(self, *, fallback_choice: FallbackChoice | None = None) -> None:
        self.require_model_call_available()
        if not self.register_step("model"):
            raise RunBudgetExceeded(self.stop_reason or "recursion_limit", self.envelope)
        remaining = _numeric(self.allowances.get("model_calls"), default=0.0)
        self.allowances["model_calls"] = int(remaining - 1)
        self.accounting["model_calls_started"] = (
            int(self.accounting.get("model_calls_started") or 0) + 1
        )
        if fallback_choice is not None:
            self.record_provider_fallback(fallback_choice, "attempted")
        else:
            self._notify_changed()

    def consume_model_response(self, response: Any, input_payload: Any = None) -> dict[str, Any]:
        """Account provider or conservative estimated token/cost usage after a response."""
        self.sync_active_time()
        usage = extract_usage_from_message(response)
        reported_tokens = _usage_tokens(usage)
        if reported_tokens is not None:
            tokens = reported_tokens
            self.accounting["reported_token_calls"] = (
                int(self.accounting.get("reported_token_calls") or 0) + 1
            )
        else:
            tokens = estimate_tokens(input_payload, response)
            self.accounting["estimated_token_calls"] = (
                int(self.accounting.get("estimated_token_calls") or 0) + 1
            )
        self.accounting["unknown_cost_calls"] = int(self.accounting.get("unknown_cost_calls") or 0)
        reported_cost = _extract_reported_cost(response)
        if reported_cost is not None:
            cost = reported_cost
            self.accounting["reported_cost_calls"] = (
                int(self.accounting.get("reported_cost_calls") or 0) + 1
            )
        else:
            # Never silently treat an unreported cost as zero under a spending cap.
            cost = tokens * DEFAULT_ESTIMATED_COST_PER_TOKEN_USD
            self.accounting["estimated_cost_calls"] = (
                int(self.accounting.get("estimated_cost_calls") or 0) + 1
            )
            self.accounting["unknown_cost_calls"] = (
                int(self.accounting.get("unknown_cost_calls") or 0) + 1
            )

        tokens_remaining = _numeric(self.allowances.get("tokens"), default=0.0) - tokens
        self.allowances["tokens"] = max(0, int(tokens_remaining))
        if tokens_remaining <= 0:
            self._set_stop("tokens")
        cost_remaining = (
            _numeric(self.allowances.get("estimated_cost_usd"), default=0.0) - cost
        )
        self.allowances["estimated_cost_usd"] = round(max(0.0, cost_remaining), 8)
        if cost_remaining <= 0:
            self._set_stop("estimated_cost_usd")
        if _numeric(self.allowances.get("deadline_seconds"), default=0.0) <= 0:
            self._set_stop("deadline_seconds")
        usage_info = {
            "tokens": tokens,
            "cost_usd": cost,
            "reported_tokens": reported_tokens is not None,
            "reported_cost": reported_cost is not None,
        }
        self.envelope["updated_at"] = self.now()
        self._notify_changed()
        return usage_info

    def reserve_tool_call(
        self, *, call_id: str, name: str, args: Mapping[str, Any], retry: bool = False,
    ) -> bool:
        """Reserve one tool call, replaying a pending interrupted call for free."""
        blocked = self.check_active_dispatch()
        if blocked is not None:
            raise RunBudgetExceeded(blocked, self.envelope)
        args_digest = digest_value(dict(args))
        pending = self.progress.setdefault("pending_tool_calls", {})
        if not isinstance(pending, dict):
            pending = {}
            self.progress["pending_tool_calls"] = pending
        existing = pending.get(call_id)
        if (
            not retry
            and isinstance(existing, Mapping)
            and existing.get("name") == name
            and existing.get("args_digest") == args_digest
        ):
            return True
        if not self.register_step("tool"):
            raise RunBudgetExceeded(self.stop_reason or "recursion_limit", self.envelope)
        remaining = _numeric(self.allowances.get("tool_calls"), default=0.0)
        if remaining <= 0:
            self._set_stop("tool_calls")
            raise RunBudgetExceeded("tool_calls", self.envelope)
        self.allowances["tool_calls"] = int(remaining - 1)
        pending[call_id] = {"name": name, "args_digest": args_digest}
        self._notify_changed()
        return False

    def clear_pending_tool_call(self, call_id: str) -> None:
        pending = self.progress.get("pending_tool_calls")
        if isinstance(pending, dict) and call_id in pending:
            pending.pop(call_id, None)
            self._notify_changed()

    def _limit_for(self, field: str) -> float:
        limit = _numeric(self.limits.get(field), default=_numeric(self.allowances.get(field), 0.0))
        return limit

    def _record_no_progress(self, *, progress: bool, reason: str) -> None:
        del reason
        if progress:
            self.progress["no_progress_streak"] = 0
            self.allowances["repeated_failures"] = int(
                max(1, self._limit_for("repeated_failures"))
            )
            return
        self.progress["no_progress_streak"] = int(
            self.progress.get("no_progress_streak") or 0
        ) + 1
        remaining = _numeric(self.allowances.get("repeated_failures"), default=0.0) - 1
        self.allowances["repeated_failures"] = max(0, int(remaining))
        if remaining <= 0:
            self._set_stop("repeated_failures")

    def record_no_progress_response(self) -> None:
        """A new model response alone is not progress."""
        self._record_no_progress(progress=False, reason="model_response")
        self._notify_changed()

    def authorize_repair(self) -> bool:
        """Allow one bounded correction attempt; return False when called out."""
        self.sync_active_time()
        if self.stop_reason is not None:
            return False
        remaining = _numeric(self.allowances.get("repairs"), default=0.0)
        if remaining <= 0:
            self._set_stop("repairs")
            return False
        self.allowances["repairs"] = int(remaining - 1)
        self.progress["repairs_used"] = int(self.progress.get("repairs_used") or 0) + 1
        self.progress["needs_repair"] = False
        self._notify_changed()
        return True

    def unresolved_defects(self) -> list[dict[str, Any]]:
        defects = self.progress.get("unresolved_defects")
        return [dict(item) for item in defects if isinstance(item, Mapping)] if isinstance(defects, list) else []

    def completion_blocking_defects(self) -> list[dict[str, Any]]:
        return [
            defect
            for defect in self.unresolved_defects()
            if str(defect.get("code") or "") not in NON_COMPLETION_BLOCKING_CODES
        ]

    def policy_blocking_defect(self) -> dict[str, Any] | None:
        for defect in reversed(self.unresolved_defects()):
            if str(defect.get("code") or "") in POLICY_BLOCKING_CODES:
                return defect
        return None

    def _record_defect(self, defect: dict[str, Any]) -> None:
        defects = self.progress.get("unresolved_defects")
        if not isinstance(defects, list):
            defects = []
            self.progress["unresolved_defects"] = defects
        key = (
            str(defect.get("tool") or ""),
            str(defect.get("code") or ""),
            str(defect.get("field") or ""),
        )
        defects[:] = [
            item
            for item in defects
            if isinstance(item, Mapping)
            and (
                str(item.get("tool") or ""),
                str(item.get("code") or ""),
                str(item.get("field") or ""),
            )
            != key
        ]
        defects.append(defect)
        self.progress["unresolved_defects"] = defects[-5:]
        self.progress["needs_repair"] = True

    def _clear_defects_for_tool(self, tool_name: str) -> None:
        defects = self.progress.get("unresolved_defects")
        if isinstance(defects, list):
            self.progress["unresolved_defects"] = [
                item
                for item in defects
                if isinstance(item, Mapping)
                and str(item.get("tool") or "") != tool_name
            ]
        if not self.unresolved_defects():
            self.progress["needs_repair"] = False

    def record_tool_outcome(
        self,
        *,
        call_id: str,
        name: str,
        args: Mapping[str, Any],
        payload: Mapping[str, Any],
        is_error: bool,
    ) -> None:
        """Compare tool arguments plus verified results and update progress."""
        self.sync_active_time()
        pending = self.progress.get("pending_tool_calls")
        cleared_pending = isinstance(pending, dict) and pending.pop(call_id, None) is not None
        args_digest = digest_value(dict(args))
        result_digest = digest_value(dict(payload))
        last_tool = self.progress.get("last_tool")
        last = dict(last_tool) if isinstance(last_tool, Mapping) else None

        if _numeric(self.allowances.get("deadline_seconds"), default=0.0) <= 0:
            self._set_stop("deadline_seconds")

        if is_error:
            # A rejected or failed call after the run has stopped must not add
            # defects or drive further repair work.
            if self.stop_reason is not None:
                if cleared_pending:
                    self._notify_changed()
                return
            code = str(payload.get("code") or "TOOL_ERROR")
            field = payload.get("field")
            message = str(payload.get("message") or payload.get("error") or "Tool call failed.")
            actions = payload.get("allowed_actions")
            self.progress["failed_tool_calls"] = int(
                self.progress.get("failed_tool_calls") or 0
            ) + 1
            defect_key = f"{name}:{code}:{field}"
            self._record_defect(
                {
                    "tool": name,
                    "code": code,
                    "field": str(field) if field is not None else None,
                    "message": message,
                    "allowed_actions": list(actions) if isinstance(actions, list) else [],
                }
            )
            self.progress["last_tool"] = {
                "name": name,
                "args_digest": args_digest,
                "result_digest": result_digest,
                "error": True,
                "defect_key": defect_key,
            }
            self._record_no_progress(progress=False, reason="tool_error")
            self._notify_changed()
            return

        # A committed successful result and milestone survive a concurrent
        # sibling stop or deadline expiry during execution.
        args_repeated = bool(
            last
            and not last.get("error")
            and last.get("name") == name
            and last.get("args_digest") == args_digest
        )
        result_repeated = bool(
            last
            and not last.get("error")
            and last.get("result_digest") == result_digest
            and last.get("name") == name
        )
        progress = not (args_repeated and result_repeated)
        self.progress["completed_tool_calls"] = int(
            self.progress.get("completed_tool_calls") or 0
        ) + 1
        if progress:
            self._clear_defects_for_tool(name)
            milestone = extract_verified_milestone(name, payload)
            if milestone is not None:
                milestone_changed = milestone != self.envelope.get("last_verified_milestone")
                self.envelope["last_verified_milestone"] = copy.deepcopy(milestone)
                if milestone_changed:
                    verified_actions = self.progress.get("verified_actions")
                    if not isinstance(verified_actions, list):
                        verified_actions = []
                    verified_actions.append(copy.deepcopy(milestone))
                    self.progress["verified_actions"] = verified_actions[-20:]
        self.progress["last_tool"] = {
            "name": name,
            "args_digest": args_digest,
            "result_digest": result_digest,
            "error": False,
            "defect_key": None,
        }
        if self.stop_reason is None:
            self._record_no_progress(progress=progress, reason="tool_success")
        self.envelope["updated_at"] = self.now()
        self._notify_changed()

    def budget_error_payload(
        self,
        field: str | None = None,
        *,
        side_effect: str = "none",
    ) -> dict[str, Any]:
        resolved_field = str(field or self.stop_reason or "model_calls")
        message = self._stop_message(resolved_field)
        return {
            "status": "error",
            "error": message,
            "message": message,
            "code": "BUDGET_EXHAUSTED",
            "field": resolved_field,
            "budget": resolved_field,
            "side_effect": side_effect,
            "allowed_actions": list(_ALLOWED_BUDGET_ACTIONS),
            "remaining_allowances": copy.deepcopy(self.allowances),
        }

    def _stop_message(self, field: str) -> str:
        labels = {
            "model_calls": "model call allowance exhausted",
            "tool_calls": "tool call allowance exhausted",
            "tokens": "token allowance exhausted",
            "estimated_cost_usd": "estimated cost allowance exhausted",
            "deadline_seconds": "active time deadline exhausted",
            "repairs": "repair allowance exhausted",
            "repeated_failures": "repeated calls without progress",
            "recursion_limit": "graph step ceiling reached",
        }
        return labels.get(field, f"run allowance exhausted ({field})")

    def remaining_requirements(self) -> list[dict[str, Any]]:
        defects = self.unresolved_defects()
        if defects:
            return defects
        if self.stop_reason is not None and self.stop_reason not in self.allowances:
            return [
                {
                    "code": "RUN_STOPPED",
                    "field": None,
                    "message": str(self.stop_reason),
                    "allowed_actions": ["report_partial"],
                }
            ]
        if self.stop_reason is not None:
            return [
                {
                    "code": "BUDGET_EXHAUSTED",
                    "field": self.stop_reason,
                    "message": self._stop_message(self.stop_reason),
                    "allowed_actions": list(_ALLOWED_BUDGET_ACTIONS),
                }
            ]
        return []

    def resolve_terminal_status(self) -> tuple[str, str | None]:
        if self.completion_passed and self.stop_reason is None:
            return "completed", None
        existing_status = str(self.envelope.get("status") or "")
        if existing_status in {"failed", "cancelled"} and self.stop_reason is None:
            return existing_status, self.envelope.get("status_detail") or existing_status
        if (
            existing_status == "blocked"
            and self.stop_reason is None
            and self.policy_blocking_defect() is None
        ):
            return "blocked", self.envelope.get("status_detail") or "blocked"
        policy_defect = self.policy_blocking_defect()
        if policy_defect is not None and self.stop_reason in {None, "repairs"}:
            code = str(policy_defect.get("code") or "BLOCKED")
            return "blocked", code
        if self.stop_reason == "recursion_limit":
            return "exhausted", "recursion_limit"
        if self.stop_reason == "repairs":
            if self.envelope.get("last_verified_milestone") is not None:
                return "partial", "repairs"
            return "exhausted", "repairs"
        if self.stop_reason is None:
            return "exhausted", "completion_check"
        return "exhausted", self.stop_reason

    def mark_terminal(self, *, status: str | None = None, detail: str | None = None) -> dict[str, Any]:
        resolved_status, resolved_detail = (
            (status, detail) if status is not None else self.resolve_terminal_status()
        )
        self.sync_active_time()
        computed = self.remaining_requirements()
        existing = self.envelope.get("remaining_requirements")
        if computed:
            self.envelope["remaining_requirements"] = computed
        elif resolved_status == "completed" or not (
            isinstance(existing, list) and existing
        ):
            self.envelope["remaining_requirements"] = computed
        self.envelope = mark_run_envelope_status(
            self.envelope,
            resolved_status,
            detail=resolved_detail,
            now=self.now(),
        )
        self.envelope["active_since"] = None
        self._notify_changed()
        return self.snapshot()

    def mark_waiting(self, detail: str | None = None) -> dict[str, Any]:
        self.sync_active_time()
        self.pause_active_time()
        self.envelope = mark_run_envelope_status(
            self.envelope,
            WAITING_STATUS,
            detail=detail,
            now=self.now(),
        )
        self._notify_changed()
        return self.snapshot()

    def mark_existing_status(self, status: str, detail: str | None = None) -> dict[str, Any]:
        """Lifecycle transitions driven by streaming error/cancel paths."""
        self.sync_active_time()
        self.pause_active_time()
        self.envelope = mark_run_envelope_status(
            self.envelope,
            status,
            detail=detail,
            now=self.now(),
        )
        self._notify_changed()
        return self.snapshot()

    def stop_notice(self, *, status: str, detail: str | None) -> str:
        lines = [f"Stopped this Learn run ({status}): {detail or 'run could not complete'}."]
        if detail in self.allowances or detail in {
            "model_calls",
            "tool_calls",
            "tokens",
            "estimated_cost_usd",
            "deadline_seconds",
            "repairs",
            "repeated_failures",
            "recursion_limit",
        }:
            lines[0] = (
                f"Stopped this Learn run ({status}): "
                f"{self._stop_message(str(detail))}."
            )
        elif detail:
            lines[0] = f"Stopped this Learn run ({status}): {detail}."
        milestone = self.envelope.get("last_verified_milestone")
        if isinstance(milestone, Mapping) and milestone:
            lines.append(
                "Saved: "
                f"{milestone.get('entity_type') or 'milestone'} "
                f"{milestone.get('entity_id') or ''} "
                f"({milestone.get('action') or 'verified'})."
            )
        else:
            lines.append("No verified study changes were saved.")
        remaining = self.remaining_requirements()
        if remaining:
            summary = "; ".join(
                f"{item.get('code') or 'DEFECT'}"
                + (f" ({item.get('field')})" if item.get("field") else "")
                + f": {item.get('message') or ''}"
                for item in remaining
                if isinstance(item, Mapping)
            )
            lines.append(f"Remaining work: {summary}")
        return "\n".join(lines)


class BudgetedModelProxy:
    """Count every Learn model call, including nested Resource Agent calls."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        bind = getattr(self._inner, "bind_tools", None)
        if not callable(bind):
            return self
        bound = bind(tools, **kwargs)
        if bound is self._inner:
            return self
        return BudgetedModelProxy(bound)

    async def ainvoke(
        self, input: Any, config: Any = None, *, fallback_choice: FallbackChoice | None = None, **kwargs: Any,
    ) -> Any:
        check_run_ownership()
        budget = get_active_run_budget()
        if budget is not None:
            budget.reserve_model_call(fallback_choice=fallback_choice)
        if config is not None:
            response = await self._inner.ainvoke(input, config=config, **kwargs)
        else:
            response = await self._inner.ainvoke(input, **kwargs)
        check_run_ownership()
        if budget is not None:
            budget.consume_model_response(response, input)
        return response

    async def astream(self, input: Any, config: Any = None, **kwargs: Any):
        check_run_ownership()
        budget = get_active_run_budget()
        if budget is not None:
            budget.reserve_model_call()
        accumulated: Any = None
        inner_stream = getattr(self._inner, "astream", None)
        if inner_stream is None:
            response = await self.ainvoke(input, config=config, **kwargs)
            if budget is None:
                yield response
            return
        stream = (
            inner_stream(input, config=config, **kwargs)
            if config is not None
            else inner_stream(input, **kwargs)
        )
        with stream_ownership_check() as check_ownership:
            async for chunk in stream:
                check_ownership()
                accumulated = chunk if accumulated is None else accumulated + chunk
                yield chunk
        if budget is not None:
            budget.consume_model_response(accumulated, input)


def wrap_model_with_run_budget(model: Any) -> Any:
    """Wrap a resolved model so it reserves the active Learn run budget if any."""
    if model is None:
        return model
    if not callable(getattr(model, "ainvoke", None)):
        return model
    return BudgetedModelProxy(model)
