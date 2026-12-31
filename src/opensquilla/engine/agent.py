"""Agent core — explicit state machine + tool loop.

Core loop is under 500 lines. No recursive calls.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import copy
import functools
import hashlib
import inspect
import json
import math
import os
import re
import stat
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from itertools import chain
from pathlib import Path
from typing import Any, Literal, Protocol, cast

import structlog
from pydantic import PrivateAttr

from opensquilla.artifacts import artifact_payload
from opensquilla.attachment_workspace import (
    AttachmentWorkspaceMaterializer,
    workspace_attachment_budget_from_config,
)
from opensquilla.compaction_status import (
    UNPRODUCTIVE_COMPACTION_REASONS,
    compaction_failure_status,
)
from opensquilla.context_budget import ContextBudgetClass, ContextBudgetGovernor
from opensquilla.contracts.attachments import IMAGE_ATTACHMENT_MIMES, normalize_attachment_mime
from opensquilla.contracts.image_validation import validate_image_bytes
from opensquilla.contracts.turn_execution import TurnExecutionContext
from opensquilla.engine.agent_injection import PendingInputProvider
from opensquilla.engine.cache_break_monitor import (
    check_response_for_cache_break,
    notify_compaction,
    record_prompt_state,
)
from opensquilla.engine.cancellation import (
    STOP_CANCEL_GRACE_SECONDS,
    TIMEOUT_CANCEL_GRACE_SECONDS,
    CancellationPolicy,
    cancel_task,
    cancel_tasks,
    defer_async_cleanup,
)
from opensquilla.engine.elevation_triage import RuleAssessment, local_elevation_assessment
from opensquilla.engine.fallback import FallbackPolicy, backoff_sleep, sleep_before_retry
from opensquilla.engine.history import (
    limit_turns,
    project_incomplete_tool_history,
    reconstruct_messages_from_entry,
    repair_tool_pairing,
)
from opensquilla.engine.prompt_cache_keepalive import PromptCacheKeepaliveCandidate
from opensquilla.engine.provider_usage_delta import ProviderUsageDelta
from opensquilla.engine.repetition_guard import (
    MODEL_REPETITION_LOOP_CODE,
    MODEL_REPETITION_LOOP_MESSAGE,
    ModelRepetitionLoopError,
    close_async_iterator_bounded,
    guard_provider_text_stream,
)
from opensquilla.engine.replay_compat import rebase_incomplete_reasoning_history
from opensquilla.engine.request_window import (
    RequestWindowCandidate,
    compact_request_window_tools,
    iter_request_window_candidates,
)
from opensquilla.engine.runtime_diagnostics import RuntimeDiagnosticsObserver
from opensquilla.engine.runtime_events import append_runtime_event
from opensquilla.engine.runtime_recovery import (
    RuntimeRecoveryMode,
    post_tool_empty_decision,
    reasoning_continuation_decision,
    reasoning_prefill_decision,
    supports_reasoning_prefill_replay,
)
from opensquilla.engine.session_sanitize import (
    SessionSanitizeResult,
    project_historical_tool_payloads,
    recoverable_tool_result_reference,
    sanitize_session_messages,
    session_payload_chars,
)
from opensquilla.engine.stream_close import StreamCloseEvidence, stream_close_evidence
from opensquilla.engine.stream_recovery import StreamRecoveryRequest
from opensquilla.engine.thinking import drop_reasoning
from opensquilla.engine.tokenjuice_adapter import reduce_tool_result_with_tokenjuice
from opensquilla.engine.tool_argument_recovery import (
    MAX_TOOL_ARGUMENT_CORRECTIONS,
    append_tool_argument_feedback,
    valid_tool_argument_rejection,
)
from opensquilla.engine.tool_failure_recovery import (
    FAILURE_RECOVERY_CODE,
    ToolFailureRecovery,
)
from opensquilla.engine.tool_result_store import (
    TOOL_RESULT_META_NAME,
    ToolResultRecord,
    ToolResultStore,
    ToolResultStoreBudgetError,
)
from opensquilla.engine.tool_token_estimate import estimate_tokens as get_approx_tokens
from opensquilla.engine.usage import model_usage_cost_fields
from opensquilla.engine.usage_accounting import (
    UsageAccountingScope,
    UsageAccountingUnavailableError,
    UsageCallResult,
    UsageCallStart,
    UsageEventSink,
    UsageExecutionContext,
    bind_usage_accounting_scope,
    current_usage_accounting_scope,
    has_known_provider_usage_receipt,
    normalize_provider_usage,
    provider_accounts_physical_usage,
    start_usage_call,
)
from opensquilla.engine.web_search_projection import (
    SEARCH_PREVIEW_REDUCER,
    reduce_canonical_search,
)
from opensquilla.execution_status import (
    mark_execution_status_truncated,
    normalize_legacy_execution_status,
    runtime_execution_status,
)
from opensquilla.git_runtime import GitRunState, run_git
from opensquilla.observability.turn_call_log import TurnCallLogger
from opensquilla.provider import (
    ChatConfig,
    ContentBlockText,
    ContentBlockThinking,
    ContentBlockToolResult,
    ContentBlockToolUse,
    LLMProvider,
    Message,
    ProviderGenerationResetEvent,
    ProviderHeartbeatEvent,
    ToolDefinition,
    ToolUseEndEvent,
)
from opensquilla.provider import (
    DoneEvent as ProviderDoneEvent,
)
from opensquilla.provider import (
    ErrorEvent as ProviderErrorEvent,
)
from opensquilla.provider import (
    ProviderActivityEvent as ProviderDomainActivityEvent,
)
from opensquilla.provider import (
    ReasoningDeltaEvent as ProviderReasoningDelta,
)
from opensquilla.provider import (
    TextDeltaEvent as ProviderTextDelta,
)
from opensquilla.provider import (
    ToolUseDeltaEvent as ProviderToolUseDelta,
)
from opensquilla.provider import (
    ToolUseStartEvent as ProviderToolUseStart,
)
from opensquilla.provider.correlation_context import bind_provider_request_correlation
from opensquilla.provider.execution_identity import (
    execution_from_evidence,
    project_execution_identity,
    with_execution_identity,
    with_execution_span,
)
from opensquilla.provider.failures import (
    CONNECTION_FAILED_CODE,
    ProviderFailureKind,
    classify_provider_error,
    is_connection_failure,
)
from opensquilla.provider.image_projection import (
    ImageMarkerState,
    ImageProjectionMode,
    assert_text_only_messages,
    classify_image_failure,
    project_messages,
)
from opensquilla.provider.image_projection import (
    count_image_blocks as count_projected_image_blocks,
)
from opensquilla.provider.protocol import (
    count_provider_image_blocks,
    project_provider_final_request,
    project_provider_message_count,
    provider_connection_config,
    provider_metadata,
    validate_provider_chat_admission,
)
from opensquilla.provider.recovery import recovery_delay_seconds
from opensquilla.provider.recovery_origin import RecoveryOrigin, transport_recovery_origin
from opensquilla.provider.request_proof import (
    ProviderRequestBudgetExceededError,
    effective_proof_token_budget,
    project_provider_payload,
    projected_generation_budget,
    prove_provider_payload,
    provider_request_character_budget,
    provider_request_token_budget,
)
from opensquilla.provider.retry_after import (
    RetryAfterDeferredError,
    RetryAfterDispatchEvidence,
    RetryAfterWaitTimeoutError,
    observe_retry_after_dispatch,
    provider_retry_after_cooldowns,
    provider_retry_after_scope,
    record_provider_retry_after,
    resolve_retry_delay_seconds,
)
from opensquilla.provider.tool_input_preview import (
    PREVIEW_CONTENT_LIMIT,
    PREVIEW_PATH_LIMIT,
    preview_file_inputs,
)
from opensquilla.provider.types import (
    ContentBlockImage,
    ExecutionIdentity,
    FailureInjector,
    ModelCapabilities,
    ProviderCompatibilityRecovery,
    ProviderFinalRequestProjection,
    ProviderMessageCountProjection,
    ProviderMessageLimitProof,
    ProviderReplayState,
    ProviderRequestCorrelation,
    ToolInputPreviewEvent,
    derive_provider_request_correlation,
)
from opensquilla.provider.types import (
    EnsembleProgressEvent as ProviderEnsembleProgressEvent,
)
from opensquilla.result_budget import (
    ToolResultBudgetClass,
    ToolResultBudgetPolicy,
    compact_tool_result_content,
    exec_command_invokes_git_diff,
    exec_command_invokes_source_context_read,
    resolve_budget_class,
)
from opensquilla.router_control import router_control_replay_event_from_payload
from opensquilla.safety.secret_redaction import redact_secret_value
from opensquilla.sandbox.approval_runtime import ApprovalAction, SuspendedToolRequest
from opensquilla.sandbox.elevation import (
    ElevationAction,
    effective_approval_reviewer,
)
from opensquilla.session.compaction import (
    CompactionConfig,
    CompactionRequest,
    CompactionRequestContext,
    CompactionResult,
    arm_compaction_deadline,
    build_compaction_config_from_provider,
    compact_context,
    compaction_replay_summary,
    effective_protected_recent_messages,
    project_entry_content_for_provider,
)
from opensquilla.session.compaction_budget import (
    CompactionBudget,
    history_capacity_from_proof,
    resolve_compaction_budget,
)
from opensquilla.session.compaction_lifecycle import (
    COMPACTION_CHUNK_SUMMARIZED_EVENT,
    COMPACTION_SUMMARY_VERIFIED_EVENT,
    COMPACTION_TRIGGERED_EVENT,
    CompactionTimeoutError,
    compaction_effect_payload,
    compaction_lifecycle_payload,
    compaction_result_payload,
    new_compaction_id,
)
from opensquilla.session.context_view import format_compaction_summary_context
from opensquilla.session.terminal_reply import (
    CONTEXT_PAYLOAD_TOO_LARGE_MESSAGES,
    build_terminal_reply,
    safe_provider_failure_code,
)
from opensquilla.telemetry.contracts.reliability import (
    ToolCategory,
    ToolErrorCode,
    ToolOutcome,
)
from opensquilla.telemetry.runtime_facts import (
    ToolCallReliabilityFacts,
    ToolReliabilitySink,
    classify_tool_result,
    tool_category_for_name,
)
from opensquilla.tool_boundary import AgentToolHandler as ToolHandler
from opensquilla.tools.projected_arguments import find_projected_tool_argument
from opensquilla.tools.registry import ToolRegistry
from opensquilla.tools.types import (
    ToolContext,
    ToolResultSnapshotReference,
    ToolResultSnapshotWriter,
    current_tool_context,
)
from opensquilla.usage_reasons import (
    normalize_usage_unknown_reason,
    provider_error_usage_reason,
)

from .context import ContextAssembly
from .subagent import (
    MAX_REFERENCED_SUBAGENT_TASK_BYTES,
    SubagentManager,
    SubagentSpec,
    SubagentUsage,
    render_subagent_task_reference,
    resolve_subagent_execution_target,
    subagent_task_inline_limit_bytes,
    subagent_task_reference_slice_limit_chars,
)
from .types import (
    _THINKING_BUDGET_DEFAULT,
    AgentConfig,
    AgentEvent,
    AgentState,
    AnswerGenerationResetEvent,
    ArtifactEvent,
    CompactionEvent,
    CompactionOutcome,
    DoneEvent,
    EnsembleProgressEvent,
    ErrorEvent,
    ProviderActivityEvent,
    ProviderAttemptCommittedEvent,
    ProviderAttemptStartEvent,
    RunHeartbeatEvent,
    StateChangeEvent,
    TextDeltaEvent,
    ThinkingEndEvent,
    ThinkingEvent,
    ThinkingLevel,
    ThinkingStartEvent,
    ToolCall,
    ToolResult,
    ToolResultEvent,
    ToolUseDeltaEvent,
    ToolUseStartEvent,
    WarningEvent,
)
from .types import (
    ToolUseEndEvent as EngineToolUseEndEvent,
)

logger = structlog.get_logger("opensquilla.engine.agent")


class _ClassifiedCompactionOutcomeReporter(Protocol):
    def __call__(self, success: bool, *, failure_kind: str) -> None: ...


class _CompactionParentDeadlineError(TimeoutError):
    """The owning turn expired; auxiliary fallback must not extend its lifetime."""


_PROVIDER_OUTPUT_TRUNCATED_REPLY = build_terminal_reply(
    {
        "status": "failed",
        "terminal_reason": "output_truncated",
        "error_class": "provider_output_truncated",
        "error_message": "Provider output limit reached before completion",
    }
)
_PROVIDER_OUTPUT_CONTINUE_PROMPT = (
    "The previous provider response reached its output limit before the task finished. "
    "Continue from the exact point where it stopped. Do not repeat text that has already "
    "been written. If a tool call was interrupted or incomplete, regenerate a complete "
    "tool call from scratch."
)
_CLEAN_TEST_SUMMARY_RE = re.compile(
    r"\btests run:\s*\d+,\s*failures:\s*0,\s*errors:\s*0"
    r"(?:,\s*skipped:\s*\d+)?\b",
    re.IGNORECASE,
)
_CLEAN_PASSED_FAILED_SUMMARY_RE = re.compile(
    r"\b\d+\s+passed\b[^\n\r;]*(?:;|,)?[^\n\r]*\b0\s+failed\b",
    re.IGNORECASE,
)
_CLEAN_ERROR_COUNT_RE = re.compile(r"\b0\s+error\(s\)(?:\W|$)", re.IGNORECASE)


_ROOT_SCRATCH_ARTIFACT_NAMES: frozenset[str] = frozenset(
    {
        "actual.json",
        "bug.py",
        "bug_test.py",
        "check.py",
        "data.json",
        "debug.py",
        "expected.json",
        "input.json",
        "fix.patch",
        "minimal.py",
        "minimal_bug.py",
        "output.json",
        "repro.json",
        "repro.py",
        "reproduction.py",
        "sample.json",
        "sample2.json",
        "scratch.py",
        "test_case.py",
        "test_issue.py",
        "tmp.py",
        "verify.py",
        "works.py",
    }
)
_ROOT_SCRATCH_ARTIFACT_PREFIXES: tuple[str, ...] = (
    "actual_",
    "data_",
    "debug_",
    "expected_",
    "input_",
    "minimal_",
    "output_",
    "repro_",
    "sample_",
    "scratch_",
    "test_",
    "tmp_",
    "verify_",
)
_ROOT_SCRATCH_ARTIFACT_SUFFIXES: frozenset[str] = frozenset(
    {".json", ".js", ".log", ".out", ".py", ".sh", ".ts", ".txt"}
)

def _normalize_workspace_relative_path(path: str) -> str:
    normalized = str(path or "").replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.lstrip("/")


def _cost_source_for_usage(
    cost_usd: float,
    billed_cost: float,
    explicit_source: str | None = None,
) -> str:
    source = str(explicit_source or "").strip().lower()
    if source in {"provider_billed", "mixed", "opensquilla_estimate", "unavailable"}:
        return source
    if billed_cost > 0.0 and abs(cost_usd - billed_cost) <= 1e-9:
        return "provider_billed"
    if billed_cost > 0.0:
        return "mixed"
    if cost_usd > 0.0:
        return "opensquilla_estimate"
    return "unavailable"


_ESTIMATE_COST_SOURCES = frozenset({"opensquilla_estimate", "opensquilla_static_estimate"})


def _cost_component_flags(
    *,
    cost_source: str,
    cost_usd: float,
    billed_cost: float,
    missing_cost_entries: int = 0,
    estimate_basis: str | None = None,
    infer_missing: bool = True,
) -> tuple[bool, bool, int]:
    """Return billed, estimated, and missing components for one usage report."""
    source = str(cost_source or "").strip().lower()
    if source == "openrouter_usage":
        source = "provider_billed"
    billed = (
        source == "provider_billed"
        or billed_cost > 0.0
        or (source == "mixed" and missing_cost_entries <= 0)
    )
    estimated = source in _ESTIMATE_COST_SOURCES or cost_usd > billed_cost + 1e-12
    missing = max(0, int(missing_cost_entries or 0))
    if infer_missing and source == "unavailable" and estimate_basis != "free" and missing == 0:
        missing = 1
    return billed, estimated, missing


def _classify_cost_components(
    *,
    has_billed: bool,
    has_estimate: bool,
    missing_cost_entries: int,
    estimate_source: str = "opensquilla_estimate",
) -> str:
    """Classify billed, estimated, and missing cost components."""
    category_count = sum(
        (
            bool(has_billed),
            bool(has_estimate),
            missing_cost_entries > 0,
        )
    )
    if category_count > 1:
        return "mixed"
    if has_billed:
        return "provider_billed"
    if has_estimate:
        return (
            estimate_source if estimate_source in _ESTIMATE_COST_SOURCES else "opensquilla_estimate"
        )
    return "unavailable"


def _usage_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _usage_float(value: Any) -> float:
    try:
        return max(0.0, float(value or 0.0))
    except (TypeError, ValueError):
        return 0.0


def _normalized_usage_breakdown_rows(
    event: object,
    usage: UsageCallResult,
) -> list[dict[str, Any]]:
    """Preserve provider metadata while replacing additive usage with canonical values."""

    raw_breakdown = getattr(event, "model_usage_breakdown", None)
    raw_rows = raw_breakdown if isinstance(raw_breakdown, list) else []
    rows: list[dict[str, Any]] = []
    for item in usage.items:
        row = (
            dict(raw_rows[item.ordinal])
            if item.ordinal < len(raw_rows) and isinstance(raw_rows[item.ordinal], dict)
            else {}
        )
        billed_cost = item.billed_cost_nanos / 1_000_000_000
        model = item.model or "unknown"
        row.update(
            {
                "provider": item.provider,
                "model": model,
                "input_tokens": item.input_tokens,
                "inputTokens": item.input_tokens,
                "output_tokens": item.output_tokens,
                "outputTokens": item.output_tokens,
                "reasoning_tokens": item.reasoning_tokens,
                "reasoningTokens": item.reasoning_tokens,
                "cache_read_tokens": item.cache_read_tokens,
                "cacheReadTokens": item.cache_read_tokens,
                "cached_tokens": item.cache_read_tokens,
                "cachedTokens": item.cache_read_tokens,
                "cache_write_tokens": item.cache_write_tokens,
                "cacheWriteTokens": item.cache_write_tokens,
                "billed_cost": billed_cost,
                "billedCost": billed_cost,
                "billed_cost_usd": billed_cost,
                "billedCostUsd": billed_cost,
                "cost_source": item.cost_source,
                "costSource": item.cost_source,
                "token_usage_known": item.token_usage_known,
            }
        )
        rows.append(row)
    return rows


def _subagent_usage_breakdown_rows(usage: SubagentUsage) -> list[dict[str, Any]]:
    """Return copied child rows, or one synthetic row for a legacy child."""
    if usage.model_usage_breakdown:
        rows = [dict(row) for row in usage.model_usage_breakdown]
    elif usage.model:
        estimated_cost = max(0.0, usage.cost_usd - usage.billed_cost)
        rows = [
            {
                "role": "subagent",
                "label": "subagent",
                "provider": usage.provider,
                "model": usage.model,
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "reasoning_tokens": usage.reasoning_tokens,
                "cached_tokens": usage.cached_tokens,
                "cache_write_tokens": usage.cache_write_tokens,
                "cost_usd": usage.cost_usd,
                "billed_cost": usage.billed_cost,
                "billed_cost_usd": usage.billed_cost,
                "estimated_cost_usd": estimated_cost,
                "cost_source": usage.cost_source,
                "estimate_basis": usage.estimate_basis,
                "missing_cost_entries": usage.missing_cost_entries,
                "request_count": 1,
            }
        ]
    else:
        return []
    for row in rows:
        # A child Agent already finalized the cost fields in these rows. The
        # parent must aggregate that report, not re-price it with its own
        # provider/model defaults.
        row["_opensquilla_reported_cost"] = True
    return rows


def _add_subagent_usage_to_tracker(
    tracker: Any,
    session_key: str,
    usage: SubagentUsage,
    rows: list[dict[str, Any]],
) -> None:
    """Add a completed child's physical model rows to the parent session tracker."""
    session_usage = tracker.get(session_key)
    session_model = getattr(session_usage, "model_id", "") if session_usage else ""
    session_provider = getattr(session_usage, "provider", "") if session_usage else ""
    if not rows:
        tracker.add(
            session_key,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            model_id=usage.model,
            cache_read_tokens=usage.cached_tokens,
            cache_write_tokens=usage.cache_write_tokens,
            billed_cost=usage.billed_cost,
            provider=usage.provider,
            cost_source=usage.cost_source,
        )
    else:
        for row in rows:
            cache_read = (
                row.get("cache_read_tokens")
                if "cache_read_tokens" in row
                else row.get("cached_tokens", row.get("cacheReadTokens"))
            )
            tracker.add(
                session_key,
                input_tokens=_usage_int(row.get("input_tokens", row.get("inputTokens", 0))),
                output_tokens=_usage_int(row.get("output_tokens", row.get("outputTokens", 0))),
                model_id=str(row.get("model") or usage.model or ""),
                cache_read_tokens=_usage_int(cache_read or 0),
                cache_write_tokens=_usage_int(
                    row.get("cache_write_tokens", row.get("cacheWriteTokens", 0))
                ),
                billed_cost=_usage_float(
                    row.get(
                        "billed_cost",
                        row.get(
                            "billedCost",
                            row.get("billed_cost_usd", row.get("billedCostUsd", 0.0)),
                        ),
                    ),
                ),
                provider=str(row.get("provider") or usage.provider or ""),
                cost_source=str(
                    row.get("cost_source") or row.get("costSource") or usage.cost_source
                ),
            )
    current_session_usage = tracker.get(session_key)
    if current_session_usage is not None:
        # The child rows belong in the model breakdown, but the session's
        # terminal identity remains the parent model/provider.
        current_session_usage.model_id = session_model
        current_session_usage.provider = session_provider


def _model_usage_row_cost_source(
    components: list[tuple[bool, bool, int]],
) -> str:
    return _classify_cost_components(
        has_billed=any(component[0] for component in components),
        has_estimate=any(component[1] for component in components),
        missing_cost_entries=sum(component[2] for component in components),
    )


def _with_model_usage_cost_fields(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    enriched: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        reported_cost = bool(item.pop("_opensquilla_reported_cost", False))
        model_id = str(item.get("model") or "")
        if model_id and not reported_cost:
            cache_read = (
                item.get("cache_read_tokens")
                if "cache_read_tokens" in item
                else item.get("cached_tokens")
            )
            item.update(
                model_usage_cost_fields(
                    model_id=model_id,
                    provider=str(item.get("provider") or ""),
                    input_tokens=_usage_int(item.get("input_tokens") or item.get("inputTokens")),
                    output_tokens=_usage_int(item.get("output_tokens") or item.get("outputTokens")),
                    billed_cost=_usage_float(
                        item.get("billed_cost")
                        or item.get("billedCost")
                        or item.get("billed_cost_usd")
                        or item.get("billedCostUsd")
                    ),
                    # Unbilled rows must be priced with their own cache counts,
                    # not cache-blind — otherwise the legacy-inference path in
                    # model_usage_cost_fields treats every cache token as fresh
                    # input while still labeling the estimate "cache_aware".
                    cache_read_tokens=_usage_int(cache_read or 0),
                    cache_write_tokens=_usage_int(item.get("cache_write_tokens") or 0),
                    unbilled_input_tokens=(0 if item.get("token_usage_known") is False else None),
                    unbilled_output_tokens=0,
                    unbilled_cache_read_tokens=0,
                    unbilled_cache_write_tokens=0,
                    has_billed_receipt=(
                        True
                        if str(item.get("cost_source") or item.get("costSource") or "")
                        .strip()
                        .lower()
                        in {"provider_billed", "openrouter_usage"}
                        else None
                    ),
                )
            )
        if (
            (item.get("cost_source") or item.get("costSource")) == "unavailable"
            and (item.get("estimate_basis") or item.get("estimateBasis")) != "free"
        ):
            item["missing_cost_entries"] = max(1, _usage_int(item.get("missing_cost_entries")))
        enriched.append(item)
    return enriched


def _summarize_model_usage_breakdown(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    aggregated: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    components_by_key: dict[
        tuple[str, str, str, str],
        list[tuple[bool, bool, int]],
    ] = {}
    for row in _with_model_usage_cost_fields(rows):
        model_id = str(row.get("model") or "").strip()
        if not model_id:
            continue
        role = str(row.get("role") or "").strip() or "member"
        label = str(row.get("label") or role).strip() or role
        provider = str(row.get("provider") or "").strip()
        key = (role, label, provider, model_id)
        if key not in aggregated:
            aggregated[key] = {
                "role": role,
                "profile": row.get("profile"),
                "label": label,
                "provider": provider,
                "model": model_id,
                "sample_index": row.get("sample_index", 0),
                "input_tokens": 0,
                "output_tokens": 0,
                "reasoning_tokens": 0,
                "cached_tokens": 0,
                "cache_write_tokens": 0,
                "billed_cost": 0.0,
                "cost_usd": 0.0,
                "billed_cost_usd": 0.0,
                "estimated_cost_usd": 0.0,
                "missing_cost_entries": 0,
                "request_count": 0,
            }
            components_by_key[key] = []
        target = aggregated[key]
        for usage_field in (
            "input_tokens",
            "output_tokens",
            "reasoning_tokens",
            "cached_tokens",
            "cache_write_tokens",
        ):
            target[usage_field] += _usage_int(
                row.get(usage_field) or row.get(_camel_usage_key(usage_field))
            )
        target["billed_cost"] += _usage_float(row.get("billed_cost") or row.get("billedCost"))
        target["cost_usd"] += _usage_float(row.get("cost_usd") or row.get("costUsd"))
        target["billed_cost_usd"] += _usage_float(
            row.get("billed_cost_usd") or row.get("billedCostUsd")
        )
        target["estimated_cost_usd"] += _usage_float(
            row.get("estimated_cost_usd") or row.get("estimatedCostUsd")
        )
        row_missing_cost_entries = _usage_int(row.get("missing_cost_entries") or 0)
        target["missing_cost_entries"] += row_missing_cost_entries
        target["request_count"] += max(1, _usage_int(row.get("request_count") or 1))
        components = _cost_component_flags(
            cost_source=str(row.get("cost_source") or row.get("costSource") or "none"),
            cost_usd=_usage_float(row.get("cost_usd") or row.get("costUsd")),
            billed_cost=_usage_float(
                row.get("billed_cost")
                or row.get("billedCost")
                or row.get("billed_cost_usd")
                or row.get("billedCostUsd")
            ),
            missing_cost_entries=row_missing_cost_entries,
            estimate_basis=(
                str(row.get("estimate_basis") or row.get("estimateBasis") or "") or None
            ),
        )
        components_by_key[key].append((
            components[0] or row.get("has_billed_component") is True,
            components[1] or row.get("has_estimated_component") is True,
            components[2],
        ))

    summarized: list[dict[str, Any]] = []
    for key, row in aggregated.items():
        row["cost_usd"] = round(float(row["cost_usd"] or 0.0), 6)
        row["billed_cost"] = round(float(row["billed_cost"] or 0.0), 6)
        row["billed_cost_usd"] = round(float(row["billed_cost_usd"] or 0.0), 6)
        row["estimated_cost_usd"] = round(float(row["estimated_cost_usd"] or 0.0), 6)
        row["cost_source"] = _model_usage_row_cost_source(
            components_by_key.get(key, []),
        )
        row["costUsd"] = row["cost_usd"]
        row["billedCostUsd"] = row["billed_cost_usd"]
        row["estimatedCostUsd"] = row["estimated_cost_usd"]
        row["costSource"] = row["cost_source"]
        row["has_billed_component"] = any(part[0] for part in components_by_key[key])
        row["has_estimated_component"] = any(part[1] for part in components_by_key[key])
        summarized.append(row)
    return summarized


class _ToolArgumentProgress:
    """Throttle progress from validated deltas without publishing tool payloads."""

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self._characters: dict[str, int] = {}
        self._last_character_pulse: dict[str, int] = {}
        self._last_pulse_at: float | None = None
        self._clock = clock or time.monotonic

    def clear(self) -> None:
        self._characters.clear()
        self._last_character_pulse.clear()
        self._last_pulse_at = None

    def finish(self, tool_use_id: str) -> None:
        self._characters.pop(tool_use_id, None)
        self._last_character_pulse.pop(tool_use_id, None)

    def record(self, tool_use_id: str, fragment: str) -> bool:
        if not fragment:
            return False
        characters = self._characters.get(tool_use_id, 0) + len(fragment)
        self._characters[tool_use_id] = characters
        character_pulse = (
            characters - self._last_character_pulse.get(tool_use_id, 0)
            >= _TOOL_ARGUMENT_HEARTBEAT_CHARS
        )
        now = self._clock()
        if (
            self._last_pulse_at is not None
            and not character_pulse
            and now - self._last_pulse_at < _TOOL_ARGUMENT_HEARTBEAT_SECONDS
        ):
            return False
        if character_pulse:
            self._last_character_pulse[tool_use_id] = characters
        self._last_pulse_at = now
        return True


def _camel_usage_key(field: str) -> str:
    parts = field.split("_")
    return parts[0] + "".join(part.capitalize() for part in parts[1:])


def _is_deepseek_model_id(model_id: str | None) -> bool:
    normalized = (model_id or "").strip().lower()
    return normalized.startswith("deepseek") or "/deepseek" in normalized


_LARGE_JSON_TOOL_FIELD_KEYS: frozenset[str] = frozenset({"body", "body_base64"})
_LARGE_JSON_TOOL_FIELD_CHARS = 20_000
_TOOL_ARGUMENT_PROJECTION_PREFIX = "[tool_use_argument_projection]\n"
_HISTORICAL_TOOL_ARGUMENT_PROJECTION_PREFIX = "[historical_tool_argument_omitted]\n"
_INVALID_PROVIDER_CONTEXT_PROJECTION_PREFIX = "[invalid_provider_context_projection:"
_INVALID_PROVIDER_CONTEXT_ARGUMENTS_KEY = "_invalid_provider_context_arguments"
_AGGREGATE_TOOL_RESULT_MAX_SHARE = 0.25
_TOOL_ARGUMENT_HEARTBEAT_CHARS = 4096
_TOOL_ARGUMENT_HEARTBEAT_SECONDS = 2.0
_PROVIDER_CONTEXT_PROJECTION_REUSED_REASON = "provider_context_projection_reused"
_SEMANTIC_TOOL_RESULT_PROJECTION_SKIP_TOOLS = frozenset({"read_file", "git_diff"})
_TOOL_RESULT_RETRIEVE_HINT = (
    "retrieve_hint: this result is incomplete. If the next diagnosis, patch, "
    "or validation step depends on omitted details, first call "
    "retrieve_tool_result with this tool_result_handle. Prefer mode=query with "
    "an L<num> from search_hints, a failing test name, file path, or error "
    "phrase; use mode=head_tail for orientation, and mode=raw_slice with "
    "offset/limit only when focused query retrieval is insufficient. If "
    "retrieve_tool_result returns continuation.next_call, prefer that exact "
    "follow-up. Do not infer omitted diagnostics from this projection.\n"
)
_TOOL_RESULT_HINT_LINE_MAX_CHARS = 180
_TOOL_RESULT_HINT_MAX_LINES = 8
_TOOL_RESULT_HINT_MAX_CHARS = 900
_TOOL_RESULT_HINT_SCAN_MAX_CHARS = 2048
# Historical verification reads and hashes raw Store payloads so that a lossy
# projection is only compacted when recovery is genuinely available. Bound the
# number of unique handles per turn; references beyond this limit stay visible
# in their original envelope (fail open) instead of causing unbounded Store I/O.
_MAX_HISTORICAL_TOOL_RESULT_REFERENCE_PROBES = 256
_TOOL_PROJECTION_EVENT_ARGUMENT_KEYS = frozenset(
    {"command", "cmd", "workdir", "cwd", "path", "paths"}
)
_TOOL_PROJECTION_EVENT_ARGUMENT_MAX_CHARS = 4096
_TOOL_RESULT_HINT_PATTERN = re.compile(
    r"\b("
    r"assert(?:ion)?s?|"
    r"error|errors|exception|fatal|"
    r"fail(?:ed|ing|ure|ures|s)?|"
    r"mismatch|panic(?:ked|king|s)?|"
    r"traceback|expected|actual"
    r")\b",
    re.IGNORECASE,
)
_TOOL_RESULT_HINT_PATH_PATTERN = re.compile(
    r"(?:[A-Za-z]:)?[./\\]?[A-Za-z0-9_.-]+(?:[/\\][A-Za-z0-9_.-]+)+(?::\d+)?"
)


# Read-only recognition of complete retired directives in existing histories.
# Prefixes alone can also occur in real user messages and must not hide them.
_RETIRED_RUNTIME_NUDGE_PATTERNS = (
    re.compile(
        r"Progress check: about [0-9]+% of the wall-clock budget for this task "
        r"is spent and the workspace has no source change yet\. If you already "
        r"know the fix, start implementing it now and verify it against the "
        r"existing tests\. If you are still investigating, pick the most likely "
        r"file and make the smallest reasonable edit now, then refine it with the "
        r"remaining time instead of leaving the whole budget to analysis\."
    ),
    re.compile(
        r"Time check: about [0-9]+ minute\(s\) remain and the workspace contains "
        r"no source fix yet beyond diagnostic instrumentation\. Stop investigating "
        r"now\. Decide on the most likely root cause from the evidence you already "
        r"have, remove leftover debug output, apply your best-supported fix to "
        r"the source code, and verify it directly\. An imperfect fix you can "
        r"defend beats no fix\."
    ),
)
_REASONING_ONLY_ACT_NOW_DIRECTIVE = (
    "Your previous response was internal reasoning only, so nothing was "
    "delivered or executed. Act now: issue the tool call that carries out "
    "your current best next step, or state your final answer directly. "
    "Decide with the analysis you already have instead of reasoning further."
)
_LARGE_CONTEXT_INVALID_RESPONSE_INPUT_TOKENS = 30_000
_COMPACTED_TOOL_ARGUMENT_MARKERS = frozenset(
    {
        "_opensquilla_compacted_tool_arguments",
        "_opensquilla_compacted_tool_input",
    }
)


def _tool_result_search_hints(
    content: str, *, checkpoint: Callable[[], None] | None = None,
) -> str:
    lines: list[str] = []
    candidates: list[tuple[int, int, str]] = []
    used_chars = 0
    seen: set[str] = set()
    for line_number, line in enumerate(content.splitlines(), start=1):
        # A single retained log may take longer to render than a snapshot batch.
        if checkpoint is not None:
            checkpoint()
        stripped = line.strip()
        if not stripped:
            continue
        scan_line = line[:_TOOL_RESULT_HINT_SCAN_MAX_CHARS]
        has_diagnostic = bool(_TOOL_RESULT_HINT_PATTERN.search(scan_line))
        has_path = bool(_TOOL_RESULT_HINT_PATH_PATTERN.search(scan_line))
        if not has_diagnostic and not has_path:
            continue
        snippet = scan_line[:_TOOL_RESULT_HINT_LINE_MAX_CHARS]
        normalized = snippet.casefold()
        if normalized in seen:
            continue
        rendered = f"- L{line_number}: {snippet}"
        score = (10 if has_diagnostic else 0) + (1 if has_path else 0)
        if used_chars + len(rendered) > _TOOL_RESULT_HINT_MAX_CHARS:
            continue
        seen.add(normalized)
        candidates.append((-score, line_number, rendered))
    if checkpoint is not None:
        checkpoint()
    for _score, _line_number, rendered in sorted(candidates):
        if used_chars + len(rendered) > _TOOL_RESULT_HINT_MAX_CHARS:
            continue
        lines.append(rendered)
        used_chars += len(rendered)
        if len(lines) >= _TOOL_RESULT_HINT_MAX_LINES:
            break
    if not lines:
        return ""
    return "search_hints:\n" + "\n".join(lines) + "\n"


def _projection_event_argument_value(value: Any, *, key: str) -> Any:
    redacted = redact_secret_value(value, key=key)
    if isinstance(redacted, str) and len(redacted) > _TOOL_PROJECTION_EVENT_ARGUMENT_MAX_CHARS:
        omitted = len(redacted) - _TOOL_PROJECTION_EVENT_ARGUMENT_MAX_CHARS
        prefix = redacted[:_TOOL_PROJECTION_EVENT_ARGUMENT_MAX_CHARS]
        return f"{prefix}...[truncated {omitted} chars]"
    return redacted


def _projection_event_arguments(arguments: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(arguments, dict):
        return None
    selected: dict[str, Any] = {}
    for key in sorted(_TOOL_PROJECTION_EVENT_ARGUMENT_KEYS):
        if key in arguments:
            selected[key] = _projection_event_argument_value(arguments[key], key=key)
    return selected or None


def _large_json_field_replacement(value: str) -> dict[str, object]:
    return {
        "omitted": True,
        "omitted_chars": len(value),
        "sha256": hashlib.sha256(value.encode("utf-8")).hexdigest(),
        "reason": "large_tool_result_field",
    }


def _omit_large_json_value(value: Any) -> tuple[Any, bool]:
    if isinstance(value, dict):
        changed = False
        sanitized_dict: dict[str, Any] = {}
        for key, item in value.items():
            if (
                key in _LARGE_JSON_TOOL_FIELD_KEYS
                and isinstance(item, str)
                and len(item) > _LARGE_JSON_TOOL_FIELD_CHARS
            ):
                sanitized_dict[key] = _large_json_field_replacement(item)
                changed = True
                continue
            sanitized, child_changed = _omit_large_json_value(item)
            sanitized_dict[key] = sanitized
            changed = changed or child_changed
        return sanitized_dict, changed
    if isinstance(value, list):
        changed = False
        sanitized_list: list[Any] = []
        for item in value:
            sanitized, child_changed = _omit_large_json_value(item)
            sanitized_list.append(sanitized)
            changed = changed or child_changed
        return sanitized_list, changed
    return value, False


def _omit_large_json_tool_fields(content: str) -> tuple[str, bool]:
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        return content, False
    sanitized, changed = _omit_large_json_value(parsed)
    if not changed:
        return content, False
    return json.dumps(sanitized, ensure_ascii=False, indent=2), True


def _is_threshold_denial(result: ToolResult) -> bool:
    try:
        payload = json.loads(result.content)
    except Exception:
        return False
    return (
        isinstance(payload, dict)
        and payload.get("status") == "denied"
        and payload.get("reason") == "threshold_exceeded"
    )


_PENDING_APPROVAL_STATUSES: frozenset[str] = frozenset({"approval_required", "approval_pending"})


def _pending_user_input_payload(content: str) -> dict[str, Any] | None:
    """Return the canonical deferred-input envelope, if present."""

    try:
        payload = json.loads(content)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if (
        payload.get("status") != "input_required"
        or payload.get("kind") != "user_input"
        or payload.get("paused") is not True
    ):
        return None
    schema = payload.get("clarify_schema")
    if not isinstance(schema, dict) or not isinstance(schema.get("fields"), list):
        return None
    return payload


def _pending_approval_payload(content: str) -> dict[str, Any] | None:
    try:
        payload = json.loads(content)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("status") not in _PENDING_APPROVAL_STATUSES:
        return None
    approval_id = payload.get("approval_id")
    if not isinstance(approval_id, str) or not approval_id:
        return None
    return payload


async def _suspend_tool_request(
    tool_call: ToolCall,
    payload: dict[str, Any],
) -> SuspendedToolRequest:
    """Capture the original provider request plus its full model arguments."""

    from opensquilla.gateway.approval_queue import get_approval_queue

    raw_action: dict[str, Any] = {}
    retry_context: dict[str, Any] = {}
    approval_session_key = ""
    try:
        entry = await get_approval_queue().get_async(str(payload["approval_id"]))
        if isinstance(entry.params.get("action"), dict):
            raw_action = dict(entry.params["action"])
        for key in (
            "backendRetry",
            "sandboxOriginalOutput",
            "sandboxBackend",
            "sandboxBackendNotes",
            "retryReason",
        ):
            if key in entry.params:
                retry_context[key] = entry.params[key]
        approval_session_key = str(entry.params.get("sessionKey") or "")
    except (KeyError, TypeError):
        pass
    if tool_call.tool_name == "apply_patch":
        kind = "apply_patch"
    elif tool_call.tool_name == "execute_code":
        kind = "code"
    elif payload.get("approvalKind") == "sandbox_network":
        kind = "network"
    elif tool_call.tool_name in {"write_file", "edit_file", "delete_file"}:
        kind = "filesystem"
    elif tool_call.tool_name in {"image", "pdf", "audio"}:
        kind = "media"
    else:
        kind = "exec_command"
    action = ApprovalAction(
        kind=kind,  # type: ignore[arg-type]
        call_id=tool_call.tool_use_id,
        tool_name=tool_call.tool_name,
        cwd=Path(str(raw_action.get("cwd") or ".")).expanduser().resolve(strict=False),
        payload={
            "arguments": dict(tool_call.arguments),
            "elevation": raw_action,
            "retry_context": retry_context,
        },
        justification=str(raw_action.get("justification") or ""),
    )
    return SuspendedToolRequest(
        tool_call=tool_call,
        action=action,
        metadata={"session_key": approval_session_key},
    )


async def _wait_for_pending_approval_resolution(
    payload: dict[str, Any],
    *,
    timeout: float | None = None,
) -> None:
    approval_id = payload.get("approval_id")
    if not isinstance(approval_id, str) or not approval_id:
        return
    try:
        from opensquilla.gateway.approval_queue import get_approval_queue

        queue = get_approval_queue()
        await queue.wait_async(
            approval_id,
            timeout=max(0.0, timeout) if timeout is not None else None,
        )
    except KeyError:
        return


async def _review_pending_elevation_if_configured(
    payload: dict[str, Any],
    *,
    transcript: list[Message],
    runtime_events_path: str | None,
    suspended_action: ApprovalAction | None = None,
) -> RuleAssessment | None:
    """Resolve one internal elevation record through deterministic local rules."""

    approval_id = payload.get("approval_id")
    if not isinstance(approval_id, str) or not approval_id:
        return None

    from opensquilla.gateway.approval_queue import get_approval_queue

    queue = get_approval_queue()
    try:
        entry = await queue.get_async(approval_id)
    except KeyError:
        return None
    params = entry.params
    approval_kind = str(params.get("approvalKind") or "")
    if (
        entry.namespace != "exec"
        or approval_kind not in {"sandbox_elevation", "sandbox_network"}
        or params.get("reviewer") != "auto_review"
        or params.get("humanActionable") is not False
    ):
        return None
    if entry.resolved:
        return None

    from opensquilla.tools.run_mode import current_run_mode

    if effective_approval_reviewer("auto_review", current_run_mode()) == "user":
        updated_params = dict(params)
        updated_params.update(
            {
                "reviewer": "user",
                "humanActionable": True,
                "reviewStatus": "human_confirmation_required",
                "reviewSource": "standard_mode_policy",
                "reviewRationale": ("Standard mode requires explicit user approval for elevation."),
            }
        )
        try:
            await queue.update_params_async(approval_id, updated_params)
        except ValueError:
            return None
        return None

    fingerprint = str(
        (
            params.get("reviewFingerprint")
            if approval_kind == "sandbox_network"
            else params.get("fingerprint")
        )
        or ""
    )
    append_runtime_event(
        runtime_events_path,
        {
            "event_type": "sandbox_elevation_review",
            "phase": "started",
            "review_id": approval_id,
            "approval_id": approval_id,
            "fingerprint": fingerprint,
            "humanActionable": False,
            "reviewer": "deterministic_rules",
            "action": (suspended_action.audit_payload() if suspended_action is not None else None),
        },
    )

    review_source = "rules"
    try:
        raw_action = params.get("action")
        if not isinstance(raw_action, dict):
            raise ValueError("missing_canonical_elevation_action")
        action = ElevationAction.from_canonical_payload(raw_action)
        if action.fingerprint() != fingerprint:
            raise ValueError("elevation_action_fingerprint_mismatch")
        assessment = local_elevation_assessment(action, transcript)
    except Exception as exc:
        review_source = "rules_integrity_failure"
        assessment = RuleAssessment(
            risk_level="critical",
            user_authorization="unknown",
            outcome="deny",
            rationale=(
                "The exact approval action failed canonical integrity validation: "
                f"{str(exc) or type(exc).__name__}"
            ),
            human_confirmation_allowed=False,
        )

    requires_human_confirmation = (
        assessment.risk_level == "critical" and assessment.human_confirmation_allowed
    )

    def _review_params(
        current_assessment: RuleAssessment,
        *,
        source: str,
        human_confirmation: bool,
    ) -> dict[str, Any]:
        reviewed = dict(params)
        reviewed.update(
            {
                "reviewRiskLevel": current_assessment.risk_level,
                "reviewAuthorization": current_assessment.user_authorization,
                "reviewOutcome": current_assessment.outcome,
                "reviewStatus": current_assessment.status,
                "reviewRationale": current_assessment.rationale,
                "reviewSource": source,
            }
        )
        if human_confirmation:
            reviewed.update(
                {
                    "reviewer": "user",
                    "humanActionable": True,
                    "ruleReviewOutcome": current_assessment.outcome,
                    "reviewStatus": "human_confirmation_required",
                }
            )
        return reviewed

    updated_params = _review_params(
        assessment,
        source=review_source,
        human_confirmation=requires_human_confirmation,
    )
    if (
        not requires_human_confirmation
        and assessment.outcome == "allow"
        and approval_kind == "sandbox_network"
    ):
        from opensquilla.sandbox.escalation import (
            discard_approval_run_context_authority,
            grant_auto_review_network_once,
        )

        try:
            await queue.update_params_async(approval_id, updated_params)
            claim_token = await queue.claim_resolution_async(approval_id)
        except (KeyError, ValueError):
            # Another resolver won the race. Never override its decision.
            return None
        try:
            await queue.finalize_claimed_resolution_async(
                approval_id,
                claim_token,
                True,
            )
        except (KeyError, ValueError):
            await queue.release_resolution_claim_async(approval_id, claim_token)
            return None

        tool_context = current_tool_context.get()
        try:
            published = await grant_auto_review_network_once(
                updated_params,
                approval_id=approval_id,
                session_manager=getattr(
                    tool_context,
                    "sandbox_session_manager",
                    None,
                ),
                config=getattr(
                    tool_context,
                    "sandbox_gateway_config",
                    None,
                ),
            )
        except BaseException:
            discard_approval_run_context_authority(approval_id)
            try:
                await queue.reopen_resolved_approval_async(
                    approval_id,
                    expected_approved=True,
                )
            except (KeyError, ValueError):
                pass
            raise
        if published:
            try:
                await queue.complete_claimed_resolution_async(
                    approval_id,
                    claim_token,
                )
            except (KeyError, ValueError):
                discard_approval_run_context_authority(approval_id)
                published = False
        if not published:
            discard_approval_run_context_authority(approval_id)
            try:
                await queue.reopen_resolved_approval_async(
                    approval_id,
                    expected_approved=True,
                )
            except (KeyError, ValueError):
                return None
            review_source = "authority_validation_failure"
            assessment = replace(
                assessment,
                risk_level="high",
                outcome="deny",
                rationale=(
                    "The exact approval authority changed before the automatic "
                    "network grant could be published."
                ),
                human_confirmation_allowed=False,
            )
            updated_params = _review_params(
                assessment,
                source=review_source,
                human_confirmation=False,
            )
            try:
                await queue.update_params_async(approval_id, updated_params)
                await queue.resolve_async(approval_id, False)
            except (KeyError, ValueError):
                return None
    else:
        try:
            await queue.update_params_async(approval_id, updated_params)
            if not requires_human_confirmation:
                await queue.resolve_async(approval_id, assessment.outcome == "allow")
        except (KeyError, ValueError):
            # Another resolver won the race. Never override its decision.
            return None

    append_runtime_event(
        runtime_events_path,
        {
            "event_type": "sandbox_elevation_review",
            "phase": "completed",
            "review_id": approval_id,
            "approval_id": approval_id,
            "fingerprint": fingerprint,
            "humanActionable": False,
            "risk_level": assessment.risk_level,
            "authorization": assessment.user_authorization,
            "outcome": assessment.outcome,
            "status": assessment.status,
            "rationale": assessment.rationale,
            "attempt": assessment.attempt_count,
            "latency_ms": assessment.latency_ms,
            "human_confirmation_required": requires_human_confirmation,
            "review_source": review_source,
        },
    )
    logger.info(
        "sandbox_elevation.review_completed",
        approval_id=approval_id,
        fingerprint=fingerprint,
        risk_level=assessment.risk_level,
        authorization=assessment.user_authorization,
        outcome=assessment.outcome,
        source=review_source,
        status=(
            "human_confirmation_required" if requires_human_confirmation else assessment.status
        ),
    )
    return None if requires_human_confirmation else assessment


@functools.lru_cache(maxsize=4096)
def _tool_result_content_has_artifact(content: str) -> bool:
    try:
        payload = json.loads(content)
    except Exception:
        return False
    if not isinstance(payload, dict):
        return False
    if isinstance(payload.get("artifact"), dict) or isinstance(payload.get("artifacts"), list):
        return True
    return payload.get("status") in {"published", "already_published"}


def _tool_result_content_is_provider_projection(content: str) -> bool:
    return content.startswith(
        (
            "[tool_result_projection]\n",
            "[aggregate_tool_result_compacted]\n",
            "[duplicate_tool_result_elided]\n",
        )
    )


def _tool_result_budget_tokens(content: str) -> int:
    return max(get_approx_tokens(content), len(content) // 4)


def _artifact_event_kwargs(payload: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "kind",
        "id",
        "sha256",
        "name",
        "mime",
        "size",
        "session_id",
        "session_key",
        "source",
        "created_at",
        "download_url",
        "store",
        "has_thumbnail",
    }
    normalized = artifact_payload(payload)
    kwargs = {key: value for key, value in normalized.items() if key in allowed}
    # artifact_payload exposes the public thumbnail_url; carry the boolean signal onto
    # the event dataclass so downstream serializers can rebuild the variant URL.
    kwargs["has_thumbnail"] = bool(
        payload.get("has_thumbnail") or normalized.get("thumbnail_url")
    )
    if isinstance(payload.get("publication_id"), str):
        kwargs["publication_id"] = payload["publication_id"]
    return kwargs


def _flatten_content_blocks(blocks: list[Any]) -> str:
    """Convert a list of content-block Pydantic models to a plain string for compaction.

    Extracts text from ContentBlockText, summarises tool_use/tool_result blocks,
    and drops thinking/image blocks to avoid leaking Python repr strings.
    """
    parts: list[str] = []
    for b in blocks:
        if isinstance(b, ContentBlockText):
            parts.append(b.text)
        elif isinstance(b, ContentBlockToolUse):
            parts.append(f"[Used tool: {b.name}]")
        elif isinstance(b, ContentBlockToolResult):
            snippet = b.content if isinstance(b.content, str) else str(b.content)
            if len(snippet) > 200:
                snippet = snippet[:200] + "…"
            parts.append(f"[Tool result ({b.tool_use_id}): {snippet}]")
        # Skip thinking / image blocks — not useful for compaction
    return "\n".join(parts)


def _message_has_tool_result(message: Message | None) -> bool:
    if message is None or not isinstance(message.content, list):
        return False
    return any(getattr(block, "type", None) == "tool_result" for block in message.content)


def _tail_has_tool_result(messages: list[Message], *, lookback: int = 2) -> bool:
    if not messages:
        return False
    return any(_message_has_tool_result(message) for message in messages[-lookback:])


_SYNTHETIC_USER_CONTEXT_PREFIXES = (
    "[Available skills for this turn]",
    "[Context summary]",
    "[Request context for this turn]",
    "[Runtime context for this turn]",
    "[Current user request reminder]",
    "[Current Goal objective reminder]",
    "Runtime state capsule:",
)


def _active_user_message_index_for_request(
    messages: list[Message],
    *,
    current_user_text: str = "",
) -> int | None:
    """Locate the real user request before provider wrappers add synthetic users."""

    normalized_current = current_user_text.strip()
    if normalized_current:
        for index in range(len(messages) - 1, -1, -1):
            message = messages[index]
            if (message.role != "user" or _message_has_tool_result(message)
                    or isinstance(message, _LiveTurnContinuationMessage)):
                continue
            content = (
                message.content
                if isinstance(message.content, str)
                else _flatten_content_blocks(message.content)
            )
            if content.strip() == normalized_current:
                return index

    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if (message.role != "user" or _message_has_tool_result(message)
                or isinstance(message, _LiveTurnContinuationMessage)):
            continue
        content = (
            message.content
            if isinstance(message.content, str)
            else _flatten_content_blocks(message.content)
        )
        if not content.lstrip().startswith(_SYNTHETIC_USER_CONTEXT_PREFIXES):
            return index
    return None


def _is_runtime_nudge_message(message: Message) -> bool:
    """Recognize complete historical nudges without hiding same-prefix user text."""

    if message.role != "user" or not isinstance(message.content, str):
        return False
    return any(pattern.fullmatch(message.content) for pattern in _RETIRED_RUNTIME_NUDGE_PATTERNS)


def _tail_has_tool_result_ignoring_nudges(messages: list[Message]) -> bool:
    """Post-tool shape of the turn with runtime-injected nudges removed.

    A nudge stacked after watchdog or pending-input messages pushes the tool
    results out of the plain lookback window; the nudge is not conversation
    history, so the shape is judged as if it were absent.
    """

    return _tail_has_tool_result(
        [message for message in messages[-4:] if not _is_runtime_nudge_message(message)]
    )


def _message_has_visible_text(message: Message) -> bool:
    if isinstance(message.content, str):
        return bool(message.content.strip())
    if not isinstance(message.content, list):
        return False
    return any(
        isinstance(block, ContentBlockText) and bool(block.text.strip())
        for block in message.content
    )


def _message_has_tool_use(message: Message) -> bool:
    if not isinstance(message.content, list):
        return False
    return any(isinstance(block, ContentBlockToolUse) for block in message.content)


def _assistant_replay_tail(messages: list[Message], start: int) -> list[Message]:
    """Return accepted assistant messages and their subsequent current-turn results."""
    tail = messages[start:]
    first = next((i for i, item in enumerate(tail) if item.role == "assistant"), len(tail))
    return tail[first:]


def _serialize_assistant_replay(messages: list[Message]) -> dict[str, Any]:
    """Persist image provenance without adding it to provider wire messages."""
    serialized = []
    for message in messages:
        payload = message.model_dump(mode="json")
        if isinstance(message.content, list):
            for block, stored in zip(message.content, payload["content"], strict=True):
                if isinstance(block, ContentBlockImage):
                    for key in ("name", "local_path", "source_url", "durable_retained"):
                        value = getattr(block, key)
                        if value is not None:
                            stored[key] = value
        serialized.append(payload)
    return {"version": 1, "messages": serialized}


def _native_assistant_content(
    provider_replay: ProviderReplayState | None,
    *,
    response_text: str,
    tool_calls: list[ToolCall],
) -> list[Any] | None:
    """Retain captured block order only for the response the engine accepted."""
    if (
        provider_replay is None
        or provider_replay.protocol != "anthropic_messages"
        or provider_replay.native_content is None
    ):
        return None
    try:
        content = Message.model_validate(
            {"role": "assistant", "content": provider_replay.native_content},
        ).content
    except (TypeError, ValueError):
        return None
    if not isinstance(content, list):
        return None
    # Recovery can replace visible text or remove unexecuted tools. Raw state
    # must not restore either; the adapter also checks the eventual request view.
    if "".join(block.text for block in content if isinstance(block, ContentBlockText)) != (
        response_text
    ):
        return None
    captured_tools = [block for block in content if isinstance(block, ContentBlockToolUse)]
    accepted_tools = [
        ContentBlockToolUse(id=tc.tool_use_id, name=tc.tool_name, input=tc.arguments)
        for tc in tool_calls
    ]
    captured_json = json.dumps(
        [block.model_dump(mode="json") for block in captured_tools], sort_keys=True,
    )
    accepted_json = json.dumps(
        [block.model_dump(mode="json") for block in accepted_tools], sort_keys=True,
    )
    return content if captured_json == accepted_json else None


def _build_reasoning_prefill_message(
    *,
    reasoning_content: str,
    thinking_signature: str | None,
    provider_replay: ProviderReplayState | None = None,
) -> Message:
    native_content = _native_assistant_content(
        provider_replay, response_text="", tool_calls=[],
    )
    content: list[Any] = []
    if native_content is not None:
        content = native_content
    elif thinking_signature:
        content.append(
            ContentBlockThinking(
                thinking=reasoning_content,
                signature=thinking_signature,
            )
        )
    else:
        content.append(ContentBlockText(text=""))
    return Message(
        role="assistant",
        content=content,
        reasoning_content=reasoning_content,
        provider_replay=provider_replay,
    )


def _drop_runtime_recovery_scaffolding(messages: list[Message]) -> list[Message]:
    cleaned = list(messages)
    while cleaned:
        last = cleaned[-1]
        if (
            last.role == "user"
            and isinstance(last.content, str)
            and last.content.startswith("[Runtime recovery]")
        ):
            cleaned.pop()
            if cleaned:
                previous = cleaned[-1]
                if (
                    previous.role == "assistant"
                    and not _message_has_visible_text(previous)
                    and not _message_has_tool_use(previous)
                ):
                    cleaned.pop()
            continue
        if (
            last.role == "assistant"
            and last.reasoning_content
            and not _message_has_visible_text(last)
            and not _message_has_tool_use(last)
        ):
            cleaned.pop()
            continue
        break
    return cleaned


def _append_length_capped_continuation(
    turn_messages: list[Message],
    *,
    response_text: str,
    tool_calls: list[ToolCall],
    reasoning_content: str | None = None,
    provider_replay: ProviderReplayState | None = None,
) -> str:
    visible_text = response_text
    if visible_text:
        native_content = _native_assistant_content(
            provider_replay, response_text=visible_text, tool_calls=[],
        )
        turn_messages.append(
            Message(
                role="assistant",
                content=(
                    native_content if native_content is not None
                    else [ContentBlockText(text=visible_text)]
                ),
                reasoning_content=reasoning_content, provider_replay=provider_replay,
            )
        )
    turn_messages.append(Message(role="user", content=_PROVIDER_OUTPUT_CONTINUE_PROMPT))
    return visible_text


class _ProviderAttemptKind(StrEnum):
    OK = "ok"
    REASONING_ONLY = "reasoning_only"
    MALFORMED_EMPTY = "malformed_empty"
    INCOMPLETE_TOOLS = "incomplete_tools"
    STREAM_INCOMPLETE = "stream_incomplete"
    LENGTH_CAPPED = "length_capped"


_PROVIDER_REASONING_PULSE_INTERVAL_SECONDS = 5.0
_MAX_PROVIDER_RETRY_WAIT_SECONDS = 900.0

_ProviderActivityPhase = Literal[
    "requesting",
    "reasoning",
    "retry_wait",
    "retrying",
    "fallback",
]
_ProviderActivityReason = Literal[
    "initial",
    "rate_limited",
    "provider_overloaded",
    "transport_transient",
    "reasoning_only",
    "empty_response",
    "stream_incomplete",
    "invalid_response",
    "context_overflow",
    "unknown",
]

_PROVIDER_ACTIVITY_PHASES: dict[str, _ProviderActivityPhase] = {
    "requesting": "requesting",
    "reasoning": "reasoning",
    "retry_wait": "retry_wait",
    "retrying": "retrying",
    "fallback": "fallback",
}
_PROVIDER_ACTIVITY_REASONS: dict[str, _ProviderActivityReason] = {
    "initial": "initial",
    "rate_limited": "rate_limited",
    "provider_overloaded": "provider_overloaded",
    "transport_transient": "transport_transient",
    "reasoning_only": "reasoning_only",
    "empty_response": "empty_response",
    "stream_incomplete": "stream_incomplete",
    "invalid_response": "invalid_response",
    "context_overflow": "context_overflow",
    "unknown": "unknown",
}


def _normalize_provider_activity_phase(value: object) -> _ProviderActivityPhase:
    if not isinstance(value, str):
        return "requesting"
    return _PROVIDER_ACTIVITY_PHASES.get(value, "requesting")


def _normalize_provider_activity_reason(value: object) -> _ProviderActivityReason:
    if not isinstance(value, str):
        return "unknown"
    return _PROVIDER_ACTIVITY_REASONS.get(value, "unknown")


def _provider_activity_reason_for_failure(
    kind: ProviderFailureKind,
) -> _ProviderActivityReason:
    if kind is ProviderFailureKind.RATE_LIMITED:
        return "rate_limited"
    if kind is ProviderFailureKind.PROVIDER_OVERLOADED:
        return "provider_overloaded"
    if kind is ProviderFailureKind.TRANSPORT_TRANSIENT:
        return "transport_transient"
    if kind is ProviderFailureKind.EMPTY_RESPONSE:
        return "empty_response"
    if kind is ProviderFailureKind.CONTEXT_OVERFLOW:
        return "context_overflow"
    if kind is ProviderFailureKind.MALFORMED_RESPONSE:
        return "invalid_response"
    return "unknown"


def _safe_provider_terminal_message(
    kind: ProviderFailureKind,
    raw_code: str | None = None,
) -> str:
    """Return an actionable terminal message without upstream error prose."""

    stable_code = safe_provider_failure_code(raw_code, kind.value)
    if stable_code == "incomplete_tool_stream":
        return "Provider stream ended with an incomplete tool call"
    if stable_code == "provider_protocol_error":
        return "The model provider returned an invalid tool stream."

    messages = {
        ProviderFailureKind.RATE_LIMITED: (
            "The model provider is rate-limiting requests. Try again later."
        ),
        ProviderFailureKind.PROVIDER_OVERLOADED: (
            "The model provider is temporarily overloaded. Try again later."
        ),
        ProviderFailureKind.AUTH_INVALID: (
            "The model provider rejected the configured credentials."
        ),
        ProviderFailureKind.CONTEXT_OVERFLOW: (
            "The request exceeds the model provider's context window."
        ),
        ProviderFailureKind.UNSUPPORTED_FEATURE: (
            "The model provider does not support this request."
        ),
        ProviderFailureKind.USAGE_LIMIT: (
            "The model provider account has reached its usage limit."
        ),
        ProviderFailureKind.INSUFFICIENT_CREDITS: (
            "The model provider account has insufficient credits."
        ),
        ProviderFailureKind.MODEL_NOT_FOUND: (
            "The configured model is unavailable from the provider."
        ),
        ProviderFailureKind.TRANSPORT_TRANSIENT: (
            "The connection to the model provider was interrupted. Try again."
        ),
        ProviderFailureKind.POLICY_REFUSAL: (
            "The model provider refused this request under its policy."
        ),
        ProviderFailureKind.EMPTY_RESPONSE: ("The model provider returned an empty response."),
        ProviderFailureKind.MALFORMED_RESPONSE: (
            "The model provider returned an invalid response."
        ),
        ProviderFailureKind.BAD_REQUEST: "The model provider rejected the request.",
    }
    return messages.get(kind, "The model provider request failed.")


def _provider_activity_reason_for_attempt(
    kind: _ProviderAttemptKind,
) -> _ProviderActivityReason:
    if kind is _ProviderAttemptKind.REASONING_ONLY:
        return "reasoning_only"
    if kind is _ProviderAttemptKind.STREAM_INCOMPLETE:
        return "stream_incomplete"
    if kind is _ProviderAttemptKind.MALFORMED_EMPTY:
        return "invalid_response"
    return "unknown"


def _provider_retry_delay_seconds(
    *,
    local_delay_s: float,
    provider_retry_after_s: float | None,
) -> float | None:
    """Resolve a policy-safe wait, or ``None`` when the hint is too long.

    A provider hint over the 15-minute automatic wait ceiling must not be
    clamped and retried early.  The caller may select a fallback; otherwise it
    surfaces a retryable terminal outcome.
    """

    return resolve_retry_delay_seconds(
        local_delay_s=local_delay_s,
        provider_retry_after_s=provider_retry_after_s,
        maximum_wait_seconds=_MAX_PROVIDER_RETRY_WAIT_SECONDS,
    )


class _RaisedProviderBoundaryError(RuntimeError):
    """Content-free marker for an exception raised by provider call/iteration."""

    def __init__(
        self, *, timeout: bool, connection_failed: bool = False,
        recovery_origin: RecoveryOrigin = "unknown",
    ) -> None:
        super().__init__("provider boundary failed")
        self.timeout = timeout
        self.connection_failed = connection_failed
        self.recovery_origin = recovery_origin


_STREAM_DEADLINE_ATTRIBUTE = "_opensquilla_stream_deadline_at_monotonic"


def _provider_stream_deadline_timeout(
    *,
    timeout_seconds: float,
    deadline_at_monotonic: float,
) -> TimeoutError:
    """Tag a plain TimeoutError with the deadline enforced by the stream wrapper."""

    error = TimeoutError(f"Agent total timeout after {timeout_seconds}s")
    setattr(error, _STREAM_DEADLINE_ATTRIBUTE, deadline_at_monotonic)
    return error


def _terminal_physical_input_tokens(
    provider_done: ProviderDoneEvent | None,
    *,
    fallback_input_tokens: int,
) -> int:
    """Keep terminal request size separate from composite billing totals."""

    value = getattr(provider_done, "terminal_request_input_tokens", None)
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return fallback_input_tokens


def _is_large_context_invalid_response(
    kind: _ProviderAttemptKind,
    *,
    input_tokens: int,
) -> bool:
    return (
        kind
        in {
            _ProviderAttemptKind.REASONING_ONLY,
            _ProviderAttemptKind.MALFORMED_EMPTY,
        }
        and input_tokens >= _LARGE_CONTEXT_INVALID_RESPONSE_INPUT_TOKENS
    )


@dataclass(frozen=True)
class _ProviderAttemptClassification:
    kind: _ProviderAttemptKind
    stop_reason: str | None = None
    user_visible_emitted: bool = False


@dataclass(frozen=True)
class _ProviderRetryPolicy:
    max_provider_retries: int
    attempt_budgets: dict[_ProviderAttemptKind, int]
    provider_failure_budgets: dict[ProviderFailureKind, int]

    @classmethod
    def from_provider_budget(
        cls,
        max_provider_retries: int,
        *,
        length_capped_continuations: int = 3,
        reasoning_only_retries: int = 1,
    ) -> _ProviderRetryPolicy:
        length_capped_continuations = max(1, length_capped_continuations)
        return cls(
            max_provider_retries=max_provider_retries,
            attempt_budgets={
                _ProviderAttemptKind.REASONING_ONLY: max(1, reasoning_only_retries),
                _ProviderAttemptKind.MALFORMED_EMPTY: 1,
                _ProviderAttemptKind.STREAM_INCOMPLETE: 1,
                _ProviderAttemptKind.LENGTH_CAPPED: length_capped_continuations,
            },
            provider_failure_budgets={ProviderFailureKind.EMPTY_RESPONSE: 1},
        )

    def used_attempts(self) -> dict[_ProviderAttemptKind, int]:
        return {kind: 0 for kind in self.attempt_budgets}

    def can_retry_attempt(
        self,
        kind: _ProviderAttemptKind,
        used: dict[_ProviderAttemptKind, int],
    ) -> bool:
        return self.max_provider_retries > 0 and used.get(kind, 0) < self.attempt_budgets.get(
            kind, 0
        )

    def can_retry_provider_failure(
        self,
        failure_kind: ProviderFailureKind,
        *,
        post_tool_turn: bool,
        provider_retry_attempt: int,
    ) -> bool:
        if failure_kind is ProviderFailureKind.EMPTY_RESPONSE:
            return (
                post_tool_turn
                and self.max_provider_retries > 0
                and provider_retry_attempt
                < self.provider_failure_budgets.get(failure_kind, self.max_provider_retries)
            )
        return provider_retry_attempt < self.max_provider_retries


class _CompactionSummaryMessage(Message):
    """Runtime-generated summary or acknowledgement; never inferred from user text."""

    _replaces_checkpoint: bool = PrivateAttr(default=False)

    @classmethod
    def from_summary(cls, text: str, *, replaces_checkpoint: bool = False) -> Message:
        message = cls(role="user", content=f"[Context summary]\n{text}")
        message._replaces_checkpoint = replaces_checkpoint
        return message


class _CompactionRequestContextMessage(Message):
    """Frozen request context whose old checkpoint can be replaced independently."""

    _dynamic_context: str | None = PrivateAttr(default=None)


class _LiveTurnCheckpointMessage(Message):
    """Request-local checkpoint with non-wire execution provenance.

    Later count recovery may summarize this view again. Retain tool receipts
    independently of model prose without accepting user-authored receipt text.
    """

    _compaction_tool_receipts: tuple[dict[str, Any], ...] = PrivateAttr(default=())
    _compaction_has_summary: bool = PrivateAttr(default=False)
    _compaction_receipt_prefix: str = PrivateAttr(default="")
    _compaction_receipt_text: str = PrivateAttr(default="")


class _LiveTurnContinuationMessage(Message):
    """Internal continuation, not another user instruction awaiting its own answer."""


@dataclass(frozen=True)
class _MessageCountRecoveryOutcome:
    """Ephemeral provider-view rewrite produced by count-aware compaction."""

    messages: list[Message]
    request_context_insert_index: int
    runtime_context_insert_index: int
    protected_turn_start_index: int
    projected_wire_messages: int
    removed_count: int


@dataclass(frozen=True, repr=False)
class _PendingCompactionSource:
    compaction_id: str | None
    messages: list[Message]
    rejected_messages: list[Message]
    request_context_insert_index: int
    runtime_context_insert_index: int
    protected_turn_start_index: int
    config: CompactionConfig | None


@dataclass(frozen=True)
class _MessageCountRequestView:
    """Compacted request-only prefix plus later canonical messages.

    Count recovery must not rewrite ``turn_messages`` because that list becomes
    the transcript at turn completion.  This view records the canonical length
    it covered so later assistant/tool messages can be spliced into requests.
    """

    messages: list[Message]
    canonical_tail_start: int
    request_context_insert_index: int
    runtime_context_insert_index: int
    protected_turn_start_index: int

    def materialize(self, canonical_messages: list[Message]) -> list[Message]:
        tail_start = max(0, min(self.canonical_tail_start, len(canonical_messages)))
        return [*self.messages, *canonical_messages[tail_start:]]

    def rebase_after_canonical_suffix_cleanup(
        self,
        canonical_before: list[Message],
        canonical_after: list[Message],
    ) -> _MessageCountRequestView:
        """Keep an ephemeral request view aligned after a canonical suffix drop.

        Runtime-recovery scaffolding is removed from the canonical transcript
        before the next tool exchange.  Count recovery may already have
        snapshotted that suffix, so advance the append boundary and apply the
        same cleanup to the request-only view instead of letting it skip the
        next canonical message.
        """

        if canonical_after != canonical_before[: len(canonical_after)]:
            raise ValueError("canonical cleanup must remove a suffix")
        removed_count = len(canonical_before) - len(canonical_after)
        materialized = self.materialize(canonical_before)
        if removed_count > len(materialized):
            raise ValueError("canonical cleanup exceeds the request view")
        rebased_messages = materialized[:-removed_count] if removed_count else materialized
        return _MessageCountRequestView(
            messages=rebased_messages,
            canonical_tail_start=len(canonical_after),
            request_context_insert_index=self.request_context_insert_index,
            runtime_context_insert_index=self.runtime_context_insert_index,
            protected_turn_start_index=self.protected_turn_start_index,
        )


def _classify_provider_attempt(
    *,
    text: str,
    tool_calls: list[ToolCall],
    pending_tools: dict[str, _StreamAccumulator],
    got_done_event: bool,
    stop_reason: str | None,
    reasoning_content: str | None,
    reasoning_tokens: int,
    user_visible_emitted: bool,
) -> _ProviderAttemptClassification:
    visible_text = bool(text.strip())
    if pending_tools:
        return _ProviderAttemptClassification(
            _ProviderAttemptKind.INCOMPLETE_TOOLS,
            stop_reason=stop_reason,
            user_visible_emitted=user_visible_emitted,
        )
    if not got_done_event:
        return _ProviderAttemptClassification(
            _ProviderAttemptKind.STREAM_INCOMPLETE,
            stop_reason=stop_reason,
            user_visible_emitted=user_visible_emitted,
        )
    if (stop_reason or "").lower() == "length" and not visible_text and not tool_calls:
        if (reasoning_content and reasoning_content.strip()) or reasoning_tokens > 0:
            return _ProviderAttemptClassification(
                _ProviderAttemptKind.REASONING_ONLY,
                stop_reason=stop_reason,
                user_visible_emitted=user_visible_emitted,
            )
        return _ProviderAttemptClassification(
            _ProviderAttemptKind.MALFORMED_EMPTY,
            stop_reason=stop_reason,
            user_visible_emitted=user_visible_emitted,
        )
    if (stop_reason or "").lower() == "length":
        return _ProviderAttemptClassification(
            _ProviderAttemptKind.LENGTH_CAPPED,
            stop_reason=stop_reason,
            user_visible_emitted=user_visible_emitted,
        )
    if visible_text or tool_calls:
        return _ProviderAttemptClassification(
            _ProviderAttemptKind.OK,
            stop_reason=stop_reason,
            user_visible_emitted=user_visible_emitted,
        )
    if (reasoning_content and reasoning_content.strip()) or reasoning_tokens > 0:
        return _ProviderAttemptClassification(
            _ProviderAttemptKind.REASONING_ONLY,
            stop_reason=stop_reason,
            user_visible_emitted=user_visible_emitted,
        )
    return _ProviderAttemptClassification(
        _ProviderAttemptKind.MALFORMED_EMPTY,
        stop_reason=stop_reason,
        user_visible_emitted=user_visible_emitted,
    )


def _strip_historical_image_blocks(
    messages: list[Message],
    *,
    preserve_images: bool = False,
) -> list[Message]:
    """Project history according to the configured image retention policy.

    Current-turn uploads arrive through ``extra_messages``. Model capability
    is checked separately on each physical request, including tool-loaded images.
    """
    if preserve_images:
        # Keep the historical object graph intact for a vision-capable route.
        # The outbound projection below still deep-copies it before a physical
        # provider call, so callers cannot mutate the canonical transcript.
        return messages

    # Historical images are not silently deleted.  Project them into a
    # truthful marker, recursively (including images nested in tool results),
    # while keeping the original transcript available for a later vision turn.
    return project_messages(
        messages,
        mode=ImageProjectionMode.MARKER,
        marker_state=ImageMarkerState.NOT_REREAD,
    ).messages




@dataclass
class _StreamAccumulator:
    """Tracks streamed tool-argument progress until the provider closes it.

    Argument semantics belong to the provider adapter.  The accumulated raw
    fragments are useful for progress heartbeats and diagnostics, but must not
    override the canonical object carried by ``ToolUseEndEvent``: adapters may
    repair provider-specific wire formats or replace provisional deltas with an
    authoritative terminal payload.
    """

    tool_use_id: str
    tool_name: str
    synthetic_from_text: bool = False
    json_buf: list[str] = field(default_factory=list)
    json_chars: int = 0


@dataclass(slots=True)
class _ToolReliabilityState:
    """Ephemeral correlation state; only its closed facts leave the Agent."""

    category: ToolCategory
    attempt_count: int = 0
    active_duration_ms: int = 0
    active_started_at: float | None = None
    terminal: tuple[ToolOutcome, ToolErrorCode | None] | None = None
    emitted: bool = False


class Agent:
    """Explicit state-machine agent.

    Lifecycle per turn:
      IDLE -> THINKING -> STREAMING -> [TOOL_CALLING -> THINKING -> ...] -> DONE
      Any step can transition to ERROR.
    """

    def __init__(
        self,
        provider: LLMProvider,
        config: AgentConfig | None = None,
        tool_definitions: list[ToolDefinition] | None = None,
        tool_handler: ToolHandler | None = None,
        subagent_manager: SubagentManager | None = None,
        usage_tracker: Any | None = None,
        session_key: str | None = None,
        turn_call_logger: TurnCallLogger | None = None,
        memory_sync_manager: Any | None = None,
        tool_registry: ToolRegistry | None = None,
        tool_context: ToolContext | None = None,
        failure_injector: FailureInjector | None = None,
        usage_event_sink: UsageEventSink | None = None,
        usage_execution_context: UsageExecutionContext | None = None,
        provider_request_correlation: ProviderRequestCorrelation | None = None,
        execution_context: TurnExecutionContext | None = None,
    ) -> None:
        self.provider = provider
        self.config = config or AgentConfig()
        configure_retry_policy = getattr(provider, "configure_retry_policy", None)
        if callable(configure_retry_policy):
            configure_retry_policy(FallbackPolicy(
                max_retries=self.config.max_provider_retries,
                base_backoff_ms=self.config.retry_base_backoff_ms,
                max_backoff_ms=self.config.retry_max_backoff_ms,
            ))
        self.tool_definitions = tool_definitions or []
        self._tool_definition_by_name = {tool.name: tool for tool in self.tool_definitions}
        self._raw_tool_handler = tool_handler
        self._provider_call_tool_result_retrieval_available: bool | None = None
        self.tool_handler = tool_handler
        self.subagent_manager = subagent_manager or SubagentManager()
        self._usage_tracker = usage_tracker
        self._session_key = session_key
        self._turn_call_logger = turn_call_logger
        self._tool_registry: ToolRegistry | None = tool_registry
        # Some handlers retain the ingress context even when budget setup
        # replaces our copy. Bind turn-local image authority on both objects.
        self._ingress_tool_context = tool_context
        self._image_analysis_provider_wrapper: Callable[[Any], Any] | None = None
        if (
            tool_context is not None
            and self.config.runtime_events_path
            and tool_context.on_runtime_event is None
        ):
            # The tool handler may already have closed over this ToolContext
            # before Agent construction. Preserve object identity so tool
            # internals that read current_tool_context can emit events.
            tool_context.on_runtime_event = self._record_tool_context_runtime_event
        if tool_context is not None:
            # Dispatch handlers can retain the ingress object. Share output
            # storage limits before any later request-local context copies.
            tool_context.tool_result_store_max_bytes = self.config.tool_result_store_max_bytes
            tool_context.tool_result_store_disk_budget_bytes = (
                self.config.tool_result_store_disk_budget_bytes
            )
            tool_context.tool_result_store_retention_seconds = (
                self.config.tool_result_store_retention_seconds
            )
            if self.config.tool_result_store_dir:
                tool_context.tool_result_store_dir = self.config.tool_result_store_dir
                tool_context.tool_result_store_session_id = (
                    self.config.tool_result_store_session_id
                    or tool_context.tool_result_store_session_id
                    or tool_context.artifact_session_id
                    or self._session_key
                )
        if tool_context is not None:
            tool_context = self._apply_configured_tool_result_budget(tool_context)
            tool_context.tool_result_retrieval_available = bool(
                tool_context.tool_result_store_dir and self._tool_result_recovery_available()
            )
            tool_context.validate_path_roots()
        self._tool_context: ToolContext | None = tool_context
        # Idle manual compaction has no ToolContext authority, but may still
        # prove retained media from this session's read-only material store.
        self._compaction_media_root: Path | None = None
        self._compaction_session_id = ""
        self._current_request_execution: dict[str, str] = {}
        for context in (self._ingress_tool_context, self._tool_context):
            if context is not None:
                context.execution_status_snapshot = self._execution_status_snapshot
        # Test-only offline failure seam. ``None`` on every production path,
        # so the provider chat call below stays byte-identical to before when
        # it is unset; a test passes an explicit FailureInjector to script the
        # retry/rotate/fallback chain without a network or a real provider.
        self._failure_injector: FailureInjector | None = failure_injector
        # Optional provider-call ledger boundary.  Keeping both values out of
        # AgentConfig prevents persistence concerns from leaking into provider
        # request configuration.  With no sink, every accounting branch below
        # is skipped and the historical runtime path is unchanged.
        self._usage_event_sink = usage_event_sink
        self._usage_execution_context = usage_execution_context
        self._provider_request_correlation = provider_request_correlation
        self._execution_context = execution_context
        self._tool_reliability_sink: ToolReliabilitySink | None = None
        self._tool_reliability_states: dict[str, _ToolReliabilityState] = {}
        # Populated only by a successful real provider stream.  TurnRunner
        # publishes it after durable finalization, so failed/cancelled turns
        # can never arm a gateway keepalive probe.
        self._prompt_cache_keepalive_candidate: PromptCacheKeepaliveCandidate | None = None
        self._prompt_cache_keepalive_capture_enabled = False
        if self.tool_handler is not None and self._tool_context is not None:
            self.tool_handler = self._bind_tool_handler_context(
                self.tool_handler,
                self._tool_context,
            )
        self._pending_warnings: list[WarningEvent] = []

        self._state: AgentState = AgentState.IDLE
        self._history: list[Message] = []
        self._active_replay_view: Callable[[], tuple[list[Message], int]] | None = None
        self._request_image_context: list[Message] = []
        self._context: ContextAssembly | None = None
        # Typed dependency surface. Either constructor injection or legacy
        # attribute assignment from the runtime is accepted; both reach the same
        # internal slot.
        self._memory_sync_manager: Any | None = memory_sync_manager

        self._last_compaction_refusal_reason: str | None = None
        self._compaction_failed_this_turn = False
        self._pending_durable_compaction_event: CompactionEvent | None = None
        self._pending_durable_compaction_source: _PendingCompactionSource | None = None
        self._durable_compaction_source: Any | None = None
        self._durable_compaction_source_bound = False
        self._compaction_request_context: CompactionRequestContext | None = None
        # Stable session/base consumer identity. Turn routing and ensemble
        # wrapping may replace ``self.provider`` with a narrower physical leg,
        # but that one-call choice must never redefine the window that owns
        # durable history.
        self._durable_consumer_provider: Any = self.provider
        self._durable_consumer_model_id = self.config.model_id
        self._durable_consumer_window_tokens = self.config.context_window_tokens
        self._durable_consumer_window_known = self.config.context_window_known
        self._durable_consumer_max_output_tokens = self.config.max_tokens
        self._durable_consumer_model_capabilities = self.config.model_capabilities
        self._durable_consumer_provider_request_max_chars = (
            self.config.provider_request_proof_max_chars
        )
        # Frozen before durable admission and consumed by the ensuing turn.
        # Compaction can take long enough to cross a minute boundary; reusing
        # the same runtime message keeps the admitted and sent envelopes equal.
        self._preflight_runtime_context_message: Message | None = None
        self._provider_tool_result_overrides: dict[str, ContentBlockToolResult] = {}
        self._provider_tool_result_frozen_overrides: dict[str, ContentBlockToolResult] = {}
        self._provider_tool_result_frozen_full_ids: set[str] = set()
        self._snapshot_store: ToolResultStore | None = None
        self._snapshot_store_lock = threading.Lock()
        self._tool_result_snapshot_cache: dict[
            tuple[Path, str, str, str, str, str, str], ToolResultRecord
        ] = {}
        self._runtime_git_state = GitRunState.OK
        self._runtime_git_skip_states_recorded: set[GitRunState] = set()

    def tool_presentation_payload(self, tool_name: str) -> dict[str, Any]:
        """Resolve public display metadata from the active tool surface."""

        from opensquilla.tools.presentation import resolve_tool_presentation
        from opensquilla.tools.types import ToolSpec

        registered = self._tool_registry.get(tool_name) if self._tool_registry else None
        if registered is not None:
            spec = registered.spec
        else:
            definition = self._tool_definition_by_name.get(tool_name)
            spec = ToolSpec(
                name=tool_name,
                description=(definition.description if definition else ""),
                parameters=(
                    dict(definition.input_schema.properties)
                    if definition is not None
                    else {}
                ),
            )
        return resolve_tool_presentation(spec).to_payload()

    def set_tool_reliability_sink(self, sink: ToolReliabilitySink | None) -> None:
        """Install the optional synchronous, content-free result observer."""

        self._tool_reliability_sink = sink

    def settle_pending_tool_reliability_on_stream_close(self) -> None:
        """Cancel admitted calls when an owning public stream closes early."""

        self._flush_pending_tool_reliability(
            terminal=(ToolOutcome.CANCEL, ToolErrorCode.CANCELLED),
        )

    def _begin_tool_reliability_attempt(
        self,
        *,
        tool_use_id: str,
        tool_name: str,
    ) -> float | None:
        if self._tool_reliability_sink is None:
            return None
        state = self._tool_reliability_states.get(tool_use_id)
        if state is None:
            state = _ToolReliabilityState(category=tool_category_for_name(tool_name))
            self._tool_reliability_states[tool_use_id] = state
        if state.emitted or state.active_started_at is not None:
            return None
        state.attempt_count += 1
        state.active_started_at = time.monotonic()
        return state.active_started_at

    def _admit_tool_reliability_call(
        self,
        *,
        tool_use_id: str,
        tool_name: str,
    ) -> None:
        """Register a logical call once it enters the dispatch scheduler."""

        if self._tool_reliability_sink is None:
            return
        self._tool_reliability_states.setdefault(
            tool_use_id,
            _ToolReliabilityState(category=tool_category_for_name(tool_name)),
        )

    def _end_tool_reliability_attempt(
        self,
        *,
        tool_use_id: str,
        started_at: float | None,
    ) -> None:
        if started_at is None:
            return
        state = self._tool_reliability_states.get(tool_use_id)
        if state is None or state.emitted:
            return
        if state.active_started_at is not None:
            state.active_duration_ms += max(
                0,
                int((time.monotonic() - state.active_started_at) * 1000),
            )
            state.active_started_at = None

    def _set_tool_reliability_terminal(
        self,
        *,
        tool_use_id: str,
        outcome: ToolOutcome,
        error_code: ToolErrorCode,
    ) -> None:
        state = self._tool_reliability_states.get(tool_use_id)
        if state is not None and not state.emitted:
            state.attempt_count = max(1, state.attempt_count)
            state.terminal = (outcome, error_code)

    def _settle_tool_reliability(
        self,
        *,
        tool_use_id: str,
        result: ToolResult,
    ) -> None:
        state = self._tool_reliability_states.get(tool_use_id)
        if state is None or state.emitted:
            return
        state.attempt_count = max(1, state.attempt_count)
        self._end_tool_reliability_attempt(
            tool_use_id=tool_use_id,
            started_at=state.active_started_at,
        )
        terminal = state.terminal
        if terminal is None:
            terminal = classify_tool_result(
                status=(
                    result.execution_status.get("status")
                    if result.execution_status is not None
                    else None
                ),
                reason=(
                    result.execution_status.get("reason")
                    if result.execution_status is not None
                    else None
                ),
                is_error=result.is_error,
            )
        self._publish_tool_reliability(state, terminal=terminal)

    def _flush_pending_tool_reliability(
        self,
        *,
        terminal: tuple[ToolOutcome, ToolErrorCode],
    ) -> None:
        for state in tuple(self._tool_reliability_states.values()):
            if state.emitted:
                continue
            state.attempt_count = max(1, state.attempt_count)
            if state.active_started_at is not None:
                state.active_duration_ms += max(
                    0,
                    int((time.monotonic() - state.active_started_at) * 1000),
                )
                state.active_started_at = None
            self._publish_tool_reliability(
                state,
                terminal=state.terminal or terminal,
            )
        self._tool_reliability_states.clear()

    def _publish_tool_reliability(
        self,
        state: _ToolReliabilityState,
        *,
        terminal: tuple[ToolOutcome, ToolErrorCode | None],
    ) -> None:
        if state.emitted:
            return
        state.emitted = True
        facts = ToolCallReliabilityFacts(
            tool_category=state.category,
            outcome=terminal[0],
            error_code=terminal[1],
            duration_ms=state.active_duration_ms,
            retry_count=max(0, state.attempt_count - 1),
        )
        sink = self._tool_reliability_sink
        if sink is None:
            return
        try:
            sink_result = sink(facts)
            if inspect.isawaitable(sink_result):
                close = getattr(sink_result, "close", None)
                if callable(close):
                    close()
                logger.warning("agent.tool_reliability_sink_must_be_synchronous")
        except BaseException as exc:  # observer must never change tool behavior
            logger.warning(
                "agent.tool_reliability_sink_failed",
                error_type=type(exc).__name__,
            )

    def _context_capacity_details(self) -> dict[str, Any] | None:
        from opensquilla.provider.model_catalog import (
            resolve_effective_context_window,
            shared_catalog,
        )

        provider = str(self.config.provider_id or "").strip()
        model = str(self.config.model_id or "").strip()
        if not provider or not model:
            return None
        window, source = resolve_effective_context_window(
            shared_catalog(), model, provider,
            self.config.context_window_tokens_global_override,
        )
        # Only attach a model setting when its resolved window is the actual
        # window that rejected this request. A wrapper's different physical
        # member must not be misidentified as the outer model.
        if window != self.config.context_window_tokens:
            return None
        return {"provider": provider, "model": model, "contextWindow": window, "source": source}

    def _context_overflow_error(self) -> ErrorEvent:
        reason = self._last_compaction_refusal_reason
        if reason == "empty_summary_rejected":
            return ErrorEvent(
                message="Context compaction produced no replacement summary.",
                code="compaction_refused_empty_summary",
            )
        if reason == "compaction_failed":
            return ErrorEvent(
                message="Context compaction failed before the provider request could be retried.",
                code="compaction_failed",
            )
        if reason == "compaction_not_smaller":
            return ErrorEvent(
                message="Context compaction did not reduce the provider request.",
                code="compaction_not_smaller",
            )
        if reason in CONTEXT_PAYLOAD_TOO_LARGE_MESSAGES:
            return ErrorEvent(
                message=CONTEXT_PAYLOAD_TOO_LARGE_MESSAGES[reason],
                code="provider_request_too_large",
                model_capacity=self._context_capacity_details(),
            )
        if reason in {
            "provider_native_overflow_after_admission",
            "provider_recent_tail_too_large",
        }:
            return ErrorEvent(
                message=(
                    "The final provider request is too large after safe request-only "
                    "reduction. Durable session history was not changed; retry with "
                    "a narrower current request or a larger-context model."
                ),
                code="provider_request_too_large",
                model_capacity=self._context_capacity_details(),
            )
        if reason == "provider_request_budget_exhausted":
            return ErrorEvent(
                message=(
                    "The final provider request exceeds its request budget. Durable "
                    "session history was not changed; narrow the current input or "
                    "tools, or choose a larger-context model."
                ),
                code="provider_request_too_large",
                model_capacity=self._context_capacity_details(),
            )
        return ErrorEvent(
            message="Context overflow persists after compaction",
            code="compaction_exhausted",
        )

    def _terminalize_pending_durable_compaction(
        self,
        *,
        status: Literal["cancelled", "failed", "stale", "timed_out"],
        reason: str,
    ) -> None:
        """Close a generated-but-uninstalled inline compaction candidate."""

        event = self._pending_durable_compaction_event
        if event is None:
            return
        self._pending_durable_compaction_event = None
        self._pending_durable_compaction_source = None
        if not self._session_key:
            return
        compaction_id = event.compaction_id or new_compaction_id()
        notify_compaction(
            self._session_key,
            source="automatic",
            phase="agent_inline_overflow",
            status=status,
            reason=reason,
            removed_count=event.removed_count,
            kept_count=event.kept_count,
            **compaction_effect_payload(status=status, reason=reason),
            **compaction_lifecycle_payload(
                compaction_id,
                COMPACTION_TRIGGERED_EVENT,
            ),
        )

    def _stage_pending_durable_compaction(
        self,
        outcome: CompactionOutcome,
        *,
        source: _PendingCompactionSource | None = None,
    ) -> None:
        """Track a durable candidate before any fallible request rebuilding.

        Inline compaction emits ``started`` while producing the candidate.
        Registering it immediately after generation ensures every later exit
        path can emit a terminal event with the same operation id.
        """

        self._pending_durable_compaction_source = source
        if outcome.ephemeral_only:
            self._pending_durable_compaction_source = None
            return
        self._pending_durable_compaction_event = CompactionEvent(
            compaction_id=outcome.compaction_id,
            compaction_deadline_at_monotonic=(outcome.compaction_deadline_at_monotonic),
            compaction_timeout_seconds=outcome.compaction_timeout_seconds,
            summary=outcome.summary,
            summary_payload=outcome.summary_payload,
            summary_format=outcome.summary_format,
            coverage_status=outcome.coverage_status,
            missing_obligations=outcome.missing_obligations,
            critical_carry_forward=outcome.critical_carry_forward,
            kept_entries=outcome.kept_entries,
            kept_count=len(outcome.messages),
            removed_count=outcome.removed_count,
            source_snapshot=outcome.source_snapshot,
        )

    def bind_compaction_source(self, snapshot: Any | None) -> None:
        """Install a host-verified source for future candidates, never pending ones."""
        self._durable_compaction_source_bound = True
        self._durable_compaction_source = snapshot
        # The request may already contain an admitted, request-only projection
        # of this checkpoint. Source identity must not restore omitted content.
        # A successful writer refreshes the visible checkpoint separately.

    def _current_request_context_message(self) -> Message | None:
        dynamic = self.config.request_context_prompt
        summary = self.config.compaction_summary_context
        if not summary:
            return self._request_context_message(dynamic)
        combined = "\n\n".join(part.strip() for part in (summary, dynamic) if part and part.strip())
        message = self._request_context_message(combined)
        assert message is not None
        result = _CompactionRequestContextMessage(role=message.role, content=message.content)
        result._dynamic_context = dynamic
        return result

    def _record_provider_context_overflow_reason(
        self,
        provider_error: ProviderErrorEvent,
    ) -> None:
        if provider_error.code != "provider_request_budget_exhausted":
            return
        proof = self._provider_request_budget_proof(provider_error)
        if proof is None:
            self._last_compaction_refusal_reason = "provider_request_budget_exhausted"
            return
        component_reason = self._request_budget_component_refusal(proof)
        if component_reason is not None:
            self._last_compaction_refusal_reason = component_reason
            return
        if proof.get("recent_tail_too_large") is True:
            self._last_compaction_refusal_reason = "provider_recent_tail_too_large"
            return
        if proof.get("compaction_not_smaller") is True:
            self._last_compaction_refusal_reason = "compaction_not_smaller"
            return
        fallback_reason = proof.get("fallback_reason")
        if fallback_reason == "provider_request_budget_exhausted":
            self._last_compaction_refusal_reason = "provider_request_budget_exhausted"

    @classmethod
    def _request_budget_component_refusal(
        cls, proof: dict[str, Any], *, input_budget_chars: int | None = None,
    ) -> str | None:
        char_budgets = [
            value for value in (
                cls._positive_int(proof.get("effective_proof_budget")), input_budget_chars,
            ) if value is not None and value > 0
        ]
        if not char_budgets:
            return None
        for component, refusal in (
            ("system_chars", "provider_system_prompt_too_large"),
            ("tools_chars", "provider_tool_schema_too_large"),
        ):
            if (cls._positive_int(proof.get(component)) or 0) > min(char_budgets):
                return refusal
        return None

    @staticmethod
    def _provider_request_budget_proof(
        provider_error: ProviderErrorEvent,
    ) -> dict[str, Any] | None:
        if provider_error.code != "provider_request_budget_exhausted":
            return None
        try:
            proof = json.loads(provider_error.message)
        except (TypeError, ValueError):
            return None
        return proof if isinstance(proof, dict) else None

    @staticmethod
    def _positive_int(value: Any) -> int | None:
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            return None
        return parsed if parsed > 0 else None

    def _configured_tool_result_budget_policy(self) -> ToolResultBudgetPolicy | None:
        single_limit = self._positive_int(getattr(self.config, "tool_result_dispatch_max_chars", 0))
        turn_limit = self._positive_int(
            getattr(self.config, "tool_result_dispatch_turn_max_chars", 0)
        )
        if single_limit is None and turn_limit is None:
            return None
        return ToolResultBudgetPolicy(
            max_single_execution_result_chars=single_limit,
            max_execution_tool_result_chars_per_turn=turn_limit,
        )

    def _apply_configured_tool_result_budget(
        self,
        tool_context: ToolContext,
    ) -> ToolContext:
        policy = self._configured_tool_result_budget_policy()
        if policy is None:
            return tool_context
        return replace(
            tool_context,
            tool_result_budget_policy=policy,
        )

    def _bind_tool_handler_context(
        self,
        tool_handler: ToolHandler,
        tool_context: ToolContext,
    ) -> ToolHandler:
        async def _handler(tc: ToolCall) -> ToolResult:
            with bind_provider_request_correlation(
                self._provider_request_correlation,
            ):
                active = current_tool_context.get()
                if active is not None and getattr(active, "on_runtime_event", None) is not None:
                    return await tool_handler(tc)
                token = current_tool_context.set(tool_context)
                try:
                    return await tool_handler(tc)
                finally:
                    current_tool_context.reset(token)

        setattr(
            _handler,
            "_opensquilla_available_tools",
            getattr(tool_handler, "_opensquilla_available_tools", frozenset()),
        )
        return _handler

    def _provider_request_proof_max_chars(self) -> int:
        return self._context_budget_governor().snapshot().provider_request_max_chars

    def bind_durable_consumer(
        self,
        *,
        provider: Any,
        model_id: str | None,
        context_window_tokens: int,
        max_output_tokens: int,
        context_window_known: bool = True,
        model_capabilities: ModelCapabilities | None = None,
        provider_request_proof_max_chars: int = 0,
    ) -> None:
        """Freeze the deployment that owns durable session-history pressure."""

        self._durable_consumer_provider = provider
        self._durable_consumer_model_id = model_id
        self._durable_consumer_window_known = context_window_known
        self._durable_consumer_window_tokens = max(
            1,
            int(context_window_tokens or 0),
        )
        self._durable_consumer_max_output_tokens = max(
            1,
            int(max_output_tokens or 0),
        )
        self._durable_consumer_model_capabilities = model_capabilities
        self._durable_consumer_provider_request_max_chars = max(
            0,
            int(provider_request_proof_max_chars or 0),
        )

    def _freeze_preflight_runtime_context_message(self) -> Message:
        message = self._preflight_runtime_context_message
        if message is None:
            message = self._runtime_context_message(self._runtime_context_block())
            self._preflight_runtime_context_message = message
        return message

    def _provider_admission_chat_config(
        self,
        active_user_message: str,
        *,
        context_window_tokens: int,
        context_window_known: bool | None = None,
        max_output_tokens: int | None = None,
        model_capabilities: ModelCapabilities | None = None,
        provider_request_proof_max_chars: int | None = None,
    ) -> ChatConfig:
        """Build the same baseline request config used by the physical turn."""

        resolved_capabilities = (
            model_capabilities if model_capabilities is not None else self.config.model_capabilities
        )
        if resolved_capabilities is not None and not isinstance(
            resolved_capabilities, ModelCapabilities
        ):
            # Catalog extensions and older test doubles may expose a
            # capability-shaped object rather than the concrete dataclass.
            # Exact admission must remain compatible without passing an
            # unvalidated object through the ChatConfig protocol boundary.
            try:
                resolved_capabilities = ModelCapabilities(
                    supports_reasoning=bool(
                        getattr(resolved_capabilities, "supports_reasoning", False)
                    ),
                    # Capability metadata is advisory.  Unknown/unverified
                    # values must keep the authorized tool surface; only an
                    # explicit false is a denial.
                    supports_tools=(
                        getattr(resolved_capabilities, "supports_tools", None) is not False
                    ),
                    supports_streaming=bool(
                        getattr(resolved_capabilities, "supports_streaming", True)
                    ),
                    supports_vision=bool(getattr(resolved_capabilities, "supports_vision", False)),
                    reasoning_format=str(
                        getattr(resolved_capabilities, "reasoning_format", "none") or "none"
                    ),
                )
            except Exception:  # noqa: BLE001 - admission can omit unknown hints
                resolved_capabilities = None
        thinking_enabled, thinking_budget = self.config.resolve_thinking(active_user_message)
        output_tokens = max(
            1,
            int(max_output_tokens or self.config.max_tokens or 1),
        )
        explicit_proof_budget = max(
            0,
            int(provider_request_proof_max_chars or 0),
        )
        if (
            int(context_window_tokens) == int(self.config.context_window_tokens)
            and output_tokens == int(self.config.max_tokens)
            and model_capabilities is None
            and provider_request_proof_max_chars is None
        ):
            proof_budget = self._provider_request_proof_max_chars()
        else:
            proof_budget = (
                ContextBudgetGovernor.from_values(
                    context_window_tokens=max(1, int(context_window_tokens)),
                    max_output_tokens=output_tokens,
                    thinking_budget_tokens=(thinking_budget if thinking_enabled else 0),
                    context_overflow_threshold=(self.config.context_overflow_threshold),
                    provider_request_proof_max_chars=explicit_proof_budget,
                )
                .snapshot()
                .provider_request_max_chars
            )
        return ChatConfig(
            execution_identity=self._active_execution_identity(),
            max_tokens=output_tokens,
            temperature=self.config.temperature,
            top_p=self.config.top_p,
            system=self.config.system_prompt or "",
            thinking=thinking_enabled,
            thinking_budget_tokens=thinking_budget,
            thinking_budget_explicit=(
                self.config.thinking_budget_tokens != _THINKING_BUDGET_DEFAULT
            ),
            timeout=self.config.request_timeout,
            stop_sequences=self.config.stop_sequences,
            cache_breakpoints=self._cache_breakpoints_without_runtime_context(
                self.config.cache_breakpoints
            ),
            cache_mode=self.config.cache_mode,
            output_json_schema=self.config.output_json_schema,
            output_json_schema_strict=self.config.output_json_schema_strict,
            model_capabilities=(resolved_capabilities),
            model_vision_support=self.config.model_vision_support,
            thinking_level=(
                self.config.thinking if isinstance(self.config.thinking, ThinkingLevel) else None
            ),
            provider_request_max_chars=proof_budget,
            provider_context_window_tokens=(
                max(0, int(context_window_tokens))
                if (self.config.context_window_known
                    if context_window_known is None else context_window_known)
                else 0
            ),
            context_window_tokens_global_override=(
                self.config.context_window_tokens_global_override
            ),
            provider_request_max_chars_explicit_cap=(
                max(0, int(provider_request_proof_max_chars or 0))
                if provider_request_proof_max_chars is not None
                else (
                    max(0, int(self.config.provider_request_proof_max_chars or 0))
                    if self.config.provider_request_proof_max_chars_explicit
                    else 0
                )
            ),
            tool_choice=None,
            provider_request_correlation=self._provider_request_correlation,
        )

    def build_compaction_request_context(
        self, active_user_message: str = ""
    ) -> CompactionRequestContext:
        """Freeze current request settings for one compaction operation."""
        current = self._compaction_request_context
        if current is not None:
            chat_config = current.chat_config
            tools = current.tools
        else:
            chat_config = self._provider_admission_chat_config(
                active_user_message,
                context_window_tokens=self.config.context_window_tokens,
                max_output_tokens=self.config.max_tokens,
            )
            tools = tuple(self.tool_definitions) or None
            if getattr(self.config.model_capabilities, "supports_tools", None) is False:
                tools = None
        resolve_config = getattr(self.provider, "compaction_chat_config", None)
        if callable(resolve_config):
            chat_config = resolve_config(chat_config)
        parent_deadline = getattr(self._execution_context, "deadline", None)
        if parent_deadline is not None:
            existing = chat_config.turn_deadline_at_monotonic
            chat_config = chat_config.model_copy(update={
                "turn_deadline_at_monotonic": min(
                    parent_deadline, existing if existing is not None else parent_deadline,
                ),
            })
        if getattr(chat_config.model_capabilities, "supports_tools", None) is False:
            tools = None
        return CompactionRequestContext(
            chat_config=chat_config.model_copy(deep=True),
            tools=tuple(tool.model_copy(deep=True) for tool in tools) if tools else None,
            recoverable_reference_resolver=self._verified_tool_result_references,
        )

    def _project_durable_consumer_final_request(
        self,
        messages: list[Message],
        *,
        tools: list[ToolDefinition] | None,
        active_config: ChatConfig,
    ) -> ProviderFinalRequestProjection | None:
        """Re-prove one live logical request against the stable session consumer."""

        provider = self._durable_consumer_provider
        if provider is None:
            return None
        max_output_tokens = max(
            1,
            int(self._durable_consumer_max_output_tokens or 0),
        )
        proof_budget = max(
            0,
            int(self._durable_consumer_provider_request_max_chars or 0),
        )
        if proof_budget <= 0:
            proof_budget = (
                ContextBudgetGovernor.from_values(
                    context_window_tokens=max(
                        1,
                        int(self._durable_consumer_window_tokens or 0),
                    ),
                    max_output_tokens=max_output_tokens,
                    thinking_budget_tokens=(
                        max(
                            0,
                            int(active_config.thinking_budget_tokens or 0),
                        )
                        if active_config.thinking
                        else 0
                    ),
                    context_overflow_threshold=self.config.context_overflow_threshold,
                )
                .snapshot()
                .provider_request_max_chars
            )
        stable_config = active_config.model_copy(
            update={
                "max_tokens": max_output_tokens,
                "model_capabilities": self._durable_consumer_model_capabilities,
                "provider_request_max_chars": proof_budget,
                "provider_request_max_chars_explicit_cap": (
                    self._durable_consumer_provider_request_max_chars
                ),
                "provider_context_window_tokens": (
                    self._durable_consumer_window_tokens
                    if self._durable_consumer_window_known else 0
                ),
            }
        )
        return project_provider_final_request(
            provider,
            messages,
            tools,
            stable_config,
        )

    def _history_messages_for_compaction_admission(
        self,
        entries: list[dict[str, Any]],
        *,
        active_user_in_history: bool,
        bound_user_message_id: str | None,
        active_user_message: str,
    ) -> list[Message] | None:
        """Rebuild the candidate's provider-visible durable history."""

        skip_indexes: set[int] = set()
        if active_user_in_history and entries:
            if bound_user_message_id:
                bound_index = next(
                    (
                        index
                        for index, entry in enumerate(entries)
                        if str(entry.get("message_id") or "") == bound_user_message_id
                    ),
                    None,
                )
                if bound_index is None:
                    # A bound active prompt must never be guessed from position.
                    return None
                skip_indexes = {
                    index
                    for index, entry in enumerate(entries)
                    if index >= bound_index and str(entry.get("role") or "") == "user"
                }
            else:
                for index in range(len(entries) - 1, -1, -1):
                    if str(entries[index].get("role") or "") == "user":
                        skip_indexes.add(index)
                        break

        history: list[Message] = []
        # A projection-only manual Agent carries an explicit read-only scope.
        # Ambient tool authority may belong to a different active session.
        tool_context = (
            None if self._compaction_media_root is not None
            else self._tool_context or current_tool_context.get()
        )
        material_root = self._compaction_media_root or getattr(
            tool_context, "artifact_media_root", None
        )
        media_root = Path(material_root) if material_root else None
        retained_session_id = str(
            self._compaction_session_id
            or getattr(tool_context, "artifact_session_id", "")
        )
        for index, entry in enumerate(entries):
            if index in skip_indexes:
                continue
            role = str(entry.get("role") or "")
            content = entry.get("content") or ""
            if role == "user":
                content, _projection_complete = project_entry_content_for_provider(
                    content,
                    preserve_images=self.config.preserve_historical_images,
                    session_id=retained_session_id or str(entry.get("session_id") or ""),
                    message_id=str(entry.get("message_id") or ""),
                    media_root=media_root,
                    require_media_proof=True,
                )
                if not _projection_complete:
                    return None
            history.extend(
                reconstruct_messages_from_entry(
                    role,
                    content,
                    entry.get("tool_calls"),
                    entry.get("reasoning_content"),
                    assistant_replay=entry.get("assistant_replay"),
                    turn_context=(
                        entry.get("turn_context")
                        if isinstance(entry.get("turn_context"), dict)
                        else None
                    ),
                )
            )

        thinking_enabled, _thinking_budget = self.config.resolve_thinking(active_user_message)
        preserve_reasoning_content = True
        history, _sanitize_result = sanitize_session_messages(history)
        references = self._verified_tool_result_references(
            limit_turns(history, self.config.max_history_turns),
        )
        history, _projection_result = project_historical_tool_payloads(
            history,
            preserve_reasoning_content=preserve_reasoning_content,
            recoverable_references=references,
        )
        history = repair_tool_pairing(history)
        history = drop_reasoning(
            history,
            preserve_tool_call_reasoning=thinking_enabled,
            preserve_reasoning_content=preserve_reasoning_content,
        )
        history = _strip_historical_image_blocks(
            history,
            preserve_images=self.config.preserve_historical_images,
        )
        return repair_tool_pairing(limit_turns(history, self.config.max_history_turns))

    def _assemble_compaction_consumer_request(
        self,
        *,
        replay_summary: str,
        kept_entries: list[dict[str, Any]],
        active_user_message: str,
        active_user_in_history: bool,
        bound_user_message_id: str | None,
        attachment_messages: list[Message] | None,
        runtime_context_message: Message,
        include_active_user: bool = True,
    ) -> list[Message] | None:
        history = self._history_messages_for_compaction_admission(
            kept_entries,
            active_user_in_history=active_user_in_history,
            bound_user_message_id=bound_user_message_id,
            active_user_message=active_user_message,
        )
        if history is None:
            return None

        turn_messages = list(history)
        skills_message = self._skills_context_message()
        if skills_message is not None:
            turn_messages.append(skills_message)
        request_context_insert_index = len(turn_messages)
        runtime_context_insert_index = len(turn_messages)
        turn_messages.extend(self._request_image_context)
        if include_active_user and attachment_messages:
            turn_messages.extend(attachment_messages)
        elif include_active_user and active_user_message:
            turn_messages.append(Message(role="user", content=active_user_message))

        summary_context = (
            format_compaction_summary_context([replay_summary]) if replay_summary.strip() else None
        )
        existing_context: str | None = self.config.request_context_prompt
        request_context: str | None
        if summary_context and existing_context and existing_context.strip():
            request_context = f"{summary_context.strip()}\n\n{existing_context.strip()}"
        elif summary_context:
            request_context = summary_context.strip()
        else:
            request_context = existing_context
        request_context_message = self._request_context_message(request_context)
        return self._provider_request_messages_for_count_projection(
            turn_messages,
            request_context_message=request_context_message,
            request_context_insert_index=request_context_insert_index,
            runtime_context_message=runtime_context_message,
            runtime_context_insert_index=runtime_context_insert_index,
        )

    def _project_compaction_consumer_request(
        self,
        *,
        consumer_provider: Any,
        replay_summary: str,
        kept_entries: list[dict[str, Any]],
        active_user_message: str,
        active_user_in_history: bool,
        bound_user_message_id: str | None,
        attachment_messages: list[Message] | None,
        runtime_context_message: Message,
        context_window_tokens: int,
        max_output_tokens: int | None,
        consumer_model_id: str | None = None,
        consumer_model_capabilities: ModelCapabilities | None = None,
        consumer_provider_request_max_chars: int | None = None,
        include_active_user: bool = True,
    ) -> Any | None:
        request_messages = self._assemble_compaction_consumer_request(
            replay_summary=replay_summary,
            kept_entries=kept_entries,
            active_user_message=active_user_message,
            active_user_in_history=active_user_in_history,
            bound_user_message_id=bound_user_message_id,
            attachment_messages=attachment_messages,
            runtime_context_message=runtime_context_message,
            include_active_user=include_active_user,
        )
        if request_messages is None:
            return None
        chat_config = self._provider_admission_chat_config(
            active_user_message,
            context_window_tokens=context_window_tokens,
            context_window_known=(
                self._durable_consumer_window_known
                if consumer_provider is self._durable_consumer_provider
                else self.config.context_window_known
            ),
            max_output_tokens=max_output_tokens,
            model_capabilities=consumer_model_capabilities,
            provider_request_proof_max_chars=(consumer_provider_request_max_chars),
        )
        support = "unknown"
        try:
            identity = provider_metadata(consumer_provider)
            consumer_model = consumer_model_id or identity.model
            if not identity.model or identity.model == consumer_model:
                if consumer_provider is self.provider and consumer_model == self.config.model_id:
                    support = self._active_model_vision_support_for_call(chat_config)
                elif consumer_model:
                    from opensquilla.provider.model_catalog import shared_catalog

                    connection = provider_connection_config(consumer_provider)
                    support = shared_catalog().resolve_deployment_vision_support(
                        consumer_model,
                        provider=identity.provider_id or identity.provider_name,
                        api_key=connection.api_key,
                        base_url=connection.base_url or identity.base_url,
                    )
        except Exception:  # noqa: BLE001 - unproven capability retains native pressure
            pass
        if support == "unsupported":
            request_messages = project_messages(
                request_messages, mode=ImageProjectionMode.MARKER,
            ).messages
        active_user_index = _active_user_message_index_for_request(
            request_messages,
            current_user_text=active_user_message,
        )
        if include_active_user and active_user_message and active_user_index is None:
            return None
        if active_user_index is not None:
            chat_config = chat_config.model_copy(
                update={"active_user_message_index": active_user_index}
            )
        return project_provider_final_request(
            consumer_provider,
            request_messages,
            self.tool_definitions,
            chat_config,
        )

    def build_compaction_consumer_admission(
        self,
        *,
        consumer_provider: Any,
        active_user_message: str,
        active_user_in_history: bool,
        bound_user_message_id: str | None,
        attachment_messages: list[Message] | None,
        context_window_tokens: int,
        max_output_tokens: int | None = None,
        consumer_model_id: str | None = None,
        consumer_model_capabilities: ModelCapabilities | None = None,
        consumer_provider_request_max_chars: int | None = None,
    ) -> tuple[
        Callable[[str, list[dict[str, Any]]], bool],
        str,
    ]:
        """Compatibility projection of the common compaction consumer budget."""
        budget = self.resolve_compaction_budget(
            consumer_provider=consumer_provider,
            active_user_message=active_user_message,
            active_user_in_history=active_user_in_history,
            bound_user_message_id=bound_user_message_id,
            attachment_messages=attachment_messages,
            context_window_tokens=context_window_tokens,
            max_output_tokens=max_output_tokens,
            consumer_model_id=consumer_model_id,
            consumer_model_capabilities=consumer_model_capabilities,
            consumer_provider_request_max_chars=consumer_provider_request_max_chars,
        )
        return budget.consumer_admission, budget.consumer_admission_fingerprint

    def resolve_compaction_budget(
        self,
        *,
        consumer_provider: Any,
        active_user_message: str,
        active_user_in_history: bool,
        bound_user_message_id: str | None,
        attachment_messages: list[Message] | None,
        context_window_tokens: int,
        max_output_tokens: int | None = None,
        consumer_model_id: str | None = None,
        consumer_model_capabilities: ModelCapabilities | None = None,
        consumer_provider_request_max_chars: int | None = None,
        trigger_ratio: float = 0.85,
        retained_tail_messages: int = 0,
        summary_output_tokens: int = 0,
        history_limit_tokens: int | None = None,
        envelope_reserve_tokens: int = 0,
        envelope_reserve_chars: int = 0,
        consumer_deployment_fingerprint: str = "",
    ) -> CompactionBudget:
        """Freeze the live prompt, tools and media against the shared resolver."""
        runtime_context_message = self._freeze_preflight_runtime_context_message()

        def project(
            summary: str, kept: list[dict[str, Any]], *, include_active_user: bool = True,
        ) -> Any:
            return self._project_compaction_consumer_request(
                consumer_provider=consumer_provider,
                replay_summary=summary, kept_entries=kept,
                active_user_message=active_user_message,
                active_user_in_history=active_user_in_history if kept else False,
                bound_user_message_id=bound_user_message_id if kept else None,
                attachment_messages=attachment_messages,
                runtime_context_message=runtime_context_message,
                context_window_tokens=context_window_tokens,
                max_output_tokens=max_output_tokens,
                consumer_model_id=consumer_model_id,
                consumer_model_capabilities=consumer_model_capabilities,
                consumer_provider_request_max_chars=consumer_provider_request_max_chars,
                include_active_user=include_active_user,
            )

        def capacity_project(summary: str, kept: list[dict[str, Any]]) -> Any:
            return project(summary, kept, include_active_user=False)

        metadata = provider_metadata(consumer_provider)
        return resolve_compaction_budget(
            project=project,
            capacity_project=capacity_project if active_user_in_history else None,
            physical_context_window_tokens=context_window_tokens,
            generation_reserve_tokens=int(max_output_tokens or self.config.max_tokens or 0),
            request_character_limit=(
                max(0, int(consumer_provider_request_max_chars))
                if consumer_provider_request_max_chars is not None
                else (
                    max(0, int(self.config.provider_request_proof_max_chars or 0))
                    if self.config.provider_request_proof_max_chars_explicit else 0
                )
            ),
            provider_identity=(
                f"{metadata.provider_id or metadata.provider_kind}/"
                f"{consumer_model_id or metadata.model}:{consumer_deployment_fingerprint}"
            ),
            history_limit_tokens=history_limit_tokens,
            envelope_reserve_tokens=envelope_reserve_tokens,
            envelope_reserve_chars=envelope_reserve_chars,
            trigger_ratio=trigger_ratio,
            retained_tail_messages=retained_tail_messages,
            summary_output_tokens=summary_output_tokens,
        )

    def preflight_history_capacity(
        self,
        *,
        active_user_message: str,
        active_user_in_history: bool,
        attachments: list[dict[str, Any]] | None = None,
        attachment_messages: list[Message] | None = None,
        context_window_tokens: int | None = None,
        consumer_provider: Any | None = None,
        consumer_max_output_tokens: int | None = None,
        consumer_model_id: str | None = None,
        consumer_model_capabilities: ModelCapabilities | None = None,
        consumer_provider_request_max_chars: int | None = None,
    ) -> tuple[int, int]:
        """Return token/character budgets left for checkpoint + raw history.

        This is deliberately conservative. It uses the same proof budget and
        media-aware serializer as provider adapters, but includes only the
        fixed/current-turn components that preflight compaction cannot remove.
        The protected persisted user prompt remains part of the durable
        candidate and is therefore not double-counted here.
        """

        effective_window = int(context_window_tokens or self.config.context_window_tokens)
        exact_provider = consumer_provider if consumer_provider is not None else self.provider
        if exact_provider is not None and (attachment_messages or not attachments):
            projection = self._project_compaction_consumer_request(
                consumer_provider=exact_provider,
                replay_summary="[candidate checkpoint]",
                kept_entries=[],
                active_user_message=active_user_message,
                active_user_in_history=False,
                bound_user_message_id=None,
                attachment_messages=attachment_messages,
                runtime_context_message=(self._freeze_preflight_runtime_context_message()),
                context_window_tokens=effective_window,
                max_output_tokens=consumer_max_output_tokens,
                consumer_model_id=consumer_model_id,
                consumer_model_capabilities=consumer_model_capabilities,
                consumer_provider_request_max_chars=(consumer_provider_request_max_chars),
                include_active_user=not active_user_in_history,
            )
            if projection is not None:
                proof = projection.proof
                required_budget_fields = {
                    "effective_proof_token_budget",
                    "estimated_tokens",
                    "effective_proof_budget",
                    "estimated_chars",
                }
                if required_budget_fields.issubset(proof):
                    return history_capacity_from_proof(proof)

        fixed_messages: list[Message] = []
        skills_message = self._skills_context_message()
        if skills_message is not None:
            fixed_messages.append(skills_message)
        request_context_message = self._current_request_context_message()
        if request_context_message is None:
            # Durable compaction creates this request-scoped wrapper even when
            # the turn had no pre-existing request context. Reserve the
            # message/framing now; the candidate gate counts its summary text.
            request_context_message = self._request_context_message(
                "[Compaction summary candidate]"
            )
        if request_context_message is not None:
            fixed_messages.append(request_context_message)
        fixed_messages.append(self._runtime_context_message(self._runtime_context_block()))
        if attachment_messages:
            # AttachmentStage has already produced the exact typed message
            # that the provider call will consume. It also carries the active
            # user text, so the plain user message must not be counted again.
            fixed_messages.extend(attachment_messages)
        elif active_user_message and not active_user_in_history:
            fixed_messages.append(Message(role="user", content=active_user_message))
        fixed_message_payload = self._live_request_jsonable(fixed_messages)
        if attachments and not attachment_messages:
            # These are ingress records before AttachmentStage has converted
            # them to typed provider content blocks. Keep them JSON-shaped so
            # the proof can conservatively count bytes/media without asking
            # Message validation to accept a not-yet-canonical protocol.
            fixed_message_payload.append(
                {
                    "role": "user",
                    "content": self._live_request_jsonable(attachments),
                }
            )

        payload: dict[str, Any] = {
            "model": self.config.model_id or "",
            "system": self.config.system_prompt or "",
            "messages": fixed_message_payload,
            "tools": self._live_request_jsonable(self.tool_definitions),
            "max_tokens": self.config.max_tokens,
        }
        if self.config.output_json_schema is not None:
            payload["response_format"] = self._live_request_jsonable(self.config.output_json_schema)
        fallback_config = self._provider_admission_chat_config(
            active_user_message,
            context_window_tokens=effective_window,
            context_window_known=(
                self._durable_consumer_window_known
                if exact_provider is self._durable_consumer_provider
                else self.config.context_window_known
            ),
            max_output_tokens=consumer_max_output_tokens,
            model_capabilities=consumer_model_capabilities,
            provider_request_proof_max_chars=consumer_provider_request_max_chars,
        )
        # Raw ingress attachments cannot enter an exact wire projection yet.
        # The typed envelope can still reveal the adapter's actual generation
        # cap, including provider-specific reasoning reserves, without I/O.
        generation_projection = project_provider_final_request(
            exact_provider, fixed_messages, self.tool_definitions, fallback_config
        )
        payload["max_tokens"] = (
            projected_generation_budget(generation_projection.payload, fallback_config.max_tokens)
            if generation_projection is not None
            else fallback_config.max_tokens + (
                fallback_config.thinking_budget_tokens if fallback_config.thinking else 0
            )
        )
        try:
            proof = prove_provider_payload(
                payload,
                projection_adapter="preflight_history_capacity",
                proof_budget=provider_request_character_budget(payload, fallback_config),
                token_budget=provider_request_token_budget(payload, fallback_config),
            )
        except ProviderRequestBudgetExceededError as exc:
            proof = exc.proof
        return history_capacity_from_proof(proof)

    def preflight_history_capacity_tokens(
        self,
        *,
        active_user_message: str,
        active_user_in_history: bool,
        attachments: list[dict[str, Any]] | None = None,
        context_window_tokens: int | None = None,
    ) -> int:
        """Compatibility projection of the token side of preflight capacity."""

        tokens, _chars = self.preflight_history_capacity(
            active_user_message=active_user_message,
            active_user_in_history=active_user_in_history,
            attachments=attachments,
            context_window_tokens=context_window_tokens,
        )
        return tokens

    def _context_budget_governor(self) -> ContextBudgetGovernor:
        return ContextBudgetGovernor.from_config(self.config)

    @staticmethod
    def _context_budget_class(
        budget_class: ToolResultBudgetClass | None,
    ) -> ContextBudgetClass:
        if budget_class is ToolResultBudgetClass.EXTERNAL:
            return ContextBudgetClass.EXTERNAL
        if budget_class is ToolResultBudgetClass.ARTIFACT:
            return ContextBudgetClass.ARTIFACT
        if budget_class is ToolResultBudgetClass.ERROR:
            return ContextBudgetClass.ERROR
        if budget_class is ToolResultBudgetClass.CONTROL:
            return ContextBudgetClass.CONTROL
        return ContextBudgetClass.LOCAL

    def _tool_use_argument_provider_request_max_chars(self, tool_name: str) -> int:
        budget_class = self._context_budget_class(resolve_budget_class(tool_name))
        return self._context_budget_governor().tool_argument_chars_for(budget_class)

    def _tool_result_provider_request_max_chars(
        self,
        budget_class: ToolResultBudgetClass | None = None,
    ) -> int:
        return self._context_budget_governor().tool_result_provider_chars_for(
            self._context_budget_class(budget_class)
        )

    def _tool_execution_timeout(self, tool_call: ToolCall) -> float | None:
        """Resolve the tool's declared execution budget, if any."""
        budgets: list[float] = []

        def add_budget(value: Any) -> None:
            try:
                seconds = float(value)
            except (TypeError, ValueError):
                return
            if math.isfinite(seconds) and seconds > 0:
                budgets.append(seconds)

        tool_def = self._tool_definition_by_name.get(tool_call.tool_name)
        if tool_def is not None:
            add_budget(tool_def.execution_timeout_seconds)
            argument_name = tool_def.execution_timeout_argument
            if argument_name:
                raw = tool_call.arguments.get(argument_name)
                try:
                    seconds = float(raw) if raw is not None else -1.0
                    padding = float(tool_def.execution_timeout_padding or 0)
                except (TypeError, ValueError):
                    pass
                else:
                    if math.isfinite(seconds) and seconds >= 0:
                        add_budget(seconds + max(0.0, padding))
        return max(budgets) if budgets else None

    def _tool_cancellation_policy(self, tool_call: ToolCall) -> CancellationPolicy:
        tool_def = self._tool_definition_by_name.get(tool_call.tool_name)
        policy = getattr(tool_def, "cancellation_policy", "bounded")
        return "must_settle" if policy == "must_settle" else "bounded"

    def _workspace_mutation_receipts(self) -> list[dict[str, Any]]:
        ctx = self._tool_context or current_tool_context.get()
        if ctx is None:
            return []
        records = getattr(ctx, "workspace_mutation_receipts", []) or []
        return [record for record in records if isinstance(record, dict)]

    def _tool_effect_observation(self) -> tuple[int, int, int]:
        return (
            len(self._workspace_mutation_receipts()),
            len(self._workspace_write_records()),
            len(self._scratch_write_records()),
        )

    def _tool_activity_heartbeat_interval(self) -> float:
        raw_interval = self.config.metadata.get("tool_activity_heartbeat_interval", 15.0)
        try:
            return float(raw_interval)
        except (TypeError, ValueError):
            return 15.0

    def _max_safe_tool_concurrency(self) -> int:
        try:
            value = int(self.config.max_safe_tool_concurrency)
        except (TypeError, ValueError):
            return 6
        return max(1, value)

    def _write_turn_call_log(self, kind: str, **payload: Any) -> None:
        if self._turn_call_logger is not None:
            self._turn_call_logger.write(kind, payload)

    def _notify_provider_call_observer(
        self,
        *,
        ttft_ms: int | None,
        duration_ms: int,
        ok: bool,
        failure_kind: str = "",
    ) -> None:
        """Report one finished provider call to the optional observer.

        The observer is gateway-injected diagnostics plumbing; its failures
        are logged at debug level and must never affect the turn.
        """
        observer = getattr(self.config, "provider_call_observer", None)
        if observer is None:
            return
        provider_id = self.config.provider_id or str(
            getattr(self.provider, "provider_name", "") or ""
        )
        try:
            observer(
                provider_id=provider_id,
                model=self.config.model_id or "",
                ttft_ms=ttft_ms,
                duration_ms=duration_ms,
                ok=ok,
                failure_kind=failure_kind,
            )
        except Exception as exc:  # noqa: BLE001 - observer must never affect the turn
            logger.debug("provider_call_observer_failed", error=str(exc))

    def _write_context_stage(
        self,
        stage: str,
        messages: list[Message],
        **payload: Any,
    ) -> None:
        if self._turn_call_logger is None:
            return
        self._write_turn_call_log(
            "context_stage",
            stage=stage,
            message_count=len(messages),
            payload_chars=session_payload_chars(messages),
            messages=messages,
            **payload,
        )

    @staticmethod
    def _image_attachment_ids_from_metadata(metadata: Mapping[str, Any]) -> tuple[str, ...]:
        """Read optional attachment IDs without making them part of ChatConfig.

        Attachment IDs are session/runtime metadata, not provider wire data. A
        few callers already use slightly different spellings, so accept the
        known aliases while keeping the value bounded and deterministic.
        """

        values: list[str] = []
        seen: set[str] = set()
        for key in (
            "image_attachment_ids",
            "image_intent_attachment_ids",
            "attachment_ids",
        ):
            raw = metadata.get(key)
            if isinstance(raw, str):
                raw_values: Sequence[Any] = (raw,)
            elif isinstance(raw, Sequence) and not isinstance(raw, (bytes, bytearray)):
                raw_values = raw
            else:
                continue
            for value in raw_values:
                if not isinstance(value, str) or not value.strip():
                    continue
                normalized = value.strip()[:164]
                if normalized in seen:
                    continue
                seen.add(normalized)
                values.append(normalized)
        return tuple(values)

    def _image_analysis_target(self) -> tuple[Any, ChatConfig] | None:
        """Resolve one tool request without granting any new routing authority."""

        config = ChatConfig(
            max_tokens=min(self.config.max_tokens, 4096),
            timeout=self.config.request_timeout,
            model_capabilities=self.config.model_capabilities,
            model_vision_support=self.config.model_vision_support,
            physical_attempt_limit=1,
            provider_request_max_chars=self._provider_request_proof_max_chars(),
            provider_context_window_tokens=(
                self.config.context_window_tokens if self.config.context_window_known else 0
            ),
            context_window_tokens_global_override=(
                self.config.context_window_tokens_global_override
            ),
            provider_request_max_chars_explicit_cap=(
                max(0, int(self.config.provider_request_proof_max_chars or 0))
                if self.config.provider_request_proof_max_chars_explicit else 0
            ),
        )
        support: Any = config.model_vision_support
        resolver = getattr(self.provider, "active_model_vision_support", None)
        if callable(resolver):
            try:
                support = resolver(config)
            except Exception:  # noqa: BLE001 - strict tool authority gate
                return None
        if str(support or "unknown").strip().lower() != "supported":
            return None
        identity = provider_metadata(self.provider)
        if "ensemble" in {identity.provider_kind, identity.provider_name}:
            return None
        resolve_target = getattr(self.provider, "image_analysis_target", None)
        if callable(resolve_target):
            target: tuple[Any, ChatConfig] | None = resolve_target(config)
            if target is None:
                return None
            provider, config = target
        else:
            provider = self.provider
        if self._image_analysis_provider_wrapper is not None:
            provider = self._image_analysis_provider_wrapper(provider)
        return provider, config

    def _active_model_vision_support_for_call(self, config: Any) -> str:
        """Resolve tri-state evidence for the exact physical selector leg."""

        support: Any = getattr(config, "model_vision_support", "unknown")
        resolver = getattr(self.provider, "active_model_vision_support", None)
        if callable(resolver):
            try:
                support = resolver(config)
            except Exception:  # noqa: BLE001 - optional selector refinement
                support = getattr(config, "model_vision_support", "unknown")
        normalized = str(support or "unknown").strip().lower()
        return (
            normalized
            if normalized in {"supported", "unsupported", "unknown"}
            else "unknown"
        )

    def _project_image_input_for_provider(
        self,
        messages: list[Message],
        *,
        chat_config: ChatConfig | None = None,
        force_marker: bool = False,
        marker_state: ImageMarkerState | str = ImageMarkerState.NOT_ANALYZED,
        stage: str = "primary",
        reason_override: str | None = None,
    ) -> tuple[list[Message], Any]:
        """Build one physical request view without mutating canonical messages.

        ``Agent`` owns the logical transcript while providers consume a
        request-local view.  Explicitly unsupported deployments and the
        Ensemble contract receive markers; unknown deployments remain native so
        the exact configured provider gets one capability probe.  A subsequent
        precise image rejection can call this helper again with ``force_marker``
        to retry the same configured model.
        """

        config = chat_config or self.config
        support = self._active_model_vision_support_for_call(config)
        try:
            identity = provider_metadata(self.provider)
        except Exception:  # noqa: BLE001 - metadata is advisory at this boundary
            identity = None
        provider_name = str(
            getattr(identity, "provider_name", "")
            or getattr(self.provider, "provider_name", "")
            or ""
        ).strip().casefold()
        provider_kind = str(
            getattr(identity, "provider_kind", "")
            or getattr(self.provider, "provider_kind", "")
            or ""
        ).strip().casefold()
        is_ensemble = provider_name == "ensemble" or provider_kind == "ensemble"
        mode = (
            ImageProjectionMode.MARKER
            if force_marker or is_ensemble or support == "unsupported"
            else ImageProjectionMode.NATIVE
        )
        result = project_messages(
            messages,
            mode=mode,
            marker_state=marker_state,
            attachment_ids=self._image_attachment_ids_from_metadata(
                self.config.metadata
            ),
        )
        if result.input_image_count or force_marker or is_ensemble:
            reason = (
                "ensemble_text_only"
                if is_ensemble
                else reason_override
                or str(
                    self.config.metadata.get("image_input_forced_rejection_reason")
                    or (
                        "model_vision_unsupported"
                        if support == "unsupported"
                        else "image_capability_probe_failed"
                    )
                )
            )
            self.config.metadata["image_input_mode"] = mode.value
            self.config.metadata["image_input_reason"] = reason
            self.config.metadata["image_input_count"] = result.input_image_count
            self.config.metadata["image_input_output_count"] = result.output_image_count
            self.config.metadata["image_input_marker_count"] = result.marker_count
            self.config.metadata["image_input_stage"] = stage
            self._write_turn_call_log(
                "image_input_projection",
                action=("project" if result.marker_count else "preserve"),
                mode=mode.value,
                reason=reason,
                stage=stage,
                image_count=result.input_image_count,
                marker_count=result.marker_count,
            )
        if mode is ImageProjectionMode.MARKER:
            # Keep this assertion close to the physical boundary. It catches a
            # future nested content shape that the pure projector forgot while
            # guaranteeing text-only providers never receive an image block.
            assert_text_only_messages(result.messages)
        return result.messages, result

    def _switch_to_invalid_response_fallback(
        self,
        reason: str,
        *,
        requires_vision: bool = False,
        requires_tools: bool = False,
        exclude_current_authority: bool = False,
    ) -> bool:
        if requires_vision or requires_tools or exclude_current_authority:
            constrained_fallback = getattr(
                self.provider,
                "fallback_after_invalid_response_with_capabilities",
                None,
            )
            if not callable(constrained_fallback):
                return False
            try:
                return bool(
                    constrained_fallback(
                        reason,
                        requires_vision=requires_vision,
                        requires_tools=requires_tools,
                        **(
                            {"exclude_current_authority": True}
                            if exclude_current_authority else {}
                        ),
                    )
                )
            except Exception as exc:  # noqa: BLE001 - fallback support is optional
                logger.warning(
                    "provider.invalid_response_fallback_failed",
                    session_key=self._session_key,
                    reason=reason,
                    requires_vision=requires_vision,
                    requires_tools=requires_tools,
                    error=str(exc),
                )
                return False
        fallback = getattr(self.provider, "fallback_after_invalid_response", None)
        if not callable(fallback):
            return False
        try:
            return bool(fallback(reason))
        except Exception as exc:  # noqa: BLE001 - fallback support is optional
            logger.warning(
                "provider.invalid_response_fallback_failed",
                session_key=self._session_key,
                reason=reason,
                error=str(exc),
            )
            return False

    def _new_reasoning_only_act_now_message(
        self,
        *,
        iteration: int,
        attempt: int,
        reasoning_content: str | None,
        provider_default_reasoning: bool,
    ) -> Message:
        message = Message(
            role="user",
            content=_REASONING_ONLY_ACT_NOW_DIRECTIVE,
        )
        append_runtime_event(
            self.config.runtime_events_path,
            {
                "feature": "reasoning_only_act_now",
                "name": "reasoning_only_act_now.injected",
                "action": "retry_with_act_now_directive",
                "reason": "provider_reasoning_only",
                "provider_default_reasoning": provider_default_reasoning,
                "iteration": iteration,
                "attempt": attempt,
                "reasoning_chars": len(reasoning_content or ""),
                "session_key": self._session_key,
                "agent_id": (
                    self.config.tool_result_store_agent_id or self.config.metadata.get("agent_id")
                ),
            },
        )
        return message

    def _provider_log_identity(self, observed_provider: str = "") -> str:
        return (
            str(getattr(self.provider, "active_provider_id", "") or "").strip()
            or str(observed_provider or "").strip()
            or str(self.config.provider_id or "").strip()
            or str(getattr(self.provider, "provider_name", "") or "").strip()
            or type(self.provider).__name__
        )

    def _provider_activity_model(self, observed_model: str = "") -> str:
        """Resolve the current physical model without mutating the route plan."""

        if str(observed_model or "").strip():
            return str(observed_model).strip()
        active_model = getattr(self.provider, "active_model_id", None)
        if active_model is not None:
            # A composite can explicitly have no single physical model while
            # its members run. Its configured fallback is not an observation.
            return str(active_model or "").strip()
        return str(self.config.model_id or "").strip()

    def _log_reasoning_output_budget_exhausted(
        self,
        *,
        model: str,
        observed_provider: str,
        configured_max_tokens: int,
        output_tokens: int,
        reasoning_tokens: int,
        reasoning_content: str | None,
    ) -> None:
        logger.warning(
            "provider.reasoning_output_budget_exhausted",
            session_key=self._session_key,
            model=model,
            provider=self._provider_log_identity(observed_provider),
            configured_max_tokens=configured_max_tokens,
            iter_output_tokens=output_tokens,
            iter_reasoning_tokens=reasoning_tokens,
            reasoning_chars=len(reasoning_content or ""),
        )

    @staticmethod
    def _tool_call_string_arg(
        tool_call: ToolCall | None,
        *names: str,
    ) -> str | None:
        if tool_call is None:
            return None
        for name in names:
            value = tool_call.arguments.get(name)
            if isinstance(value, str) and value.strip():
                return value
        return None

    def _tokenjuice_max_inline_chars(self, fallback: int | None = None) -> int:
        if fallback is not None and fallback > 0:
            return max(1, int(fallback))
        return max(1, int(self.config.tool_result_projection_max_inline_chars))

    def _tool_result_recovery_available(self) -> bool:
        """Return whether a lossy projection can be recovered by this model."""

        if self._provider_call_tool_result_retrieval_available is False:
            return False
        capabilities = self.config.model_capabilities
        supports_tools = (
            getattr(capabilities, "supports_tools", None) if capabilities is not None else None
        )
        handler_tools: frozenset[str] = getattr(
            self._raw_tool_handler,
            "_opensquilla_available_tools",
            frozenset(),
        )
        return bool(
            self.config.tool_result_store_dir
            and "retrieve_tool_result" in self._tool_definition_by_name
            and "retrieve_tool_result" in handler_tools
            and supports_tools is not False
        )

    def _tool_result_store_session_id(self) -> str | None:
        """Resolve the session bucket used by Store reads and retrieval."""

        ctx = getattr(self, "_tool_context", None)
        session_id = (
            self.config.tool_result_store_session_id
            or getattr(ctx, "tool_result_store_session_id", None)
            or getattr(ctx, "artifact_session_id", None)
            or self._session_key
        )
        return str(session_id) if session_id else None

    def _tool_result_store_scope(self) -> tuple[str, str, str] | None:
        """Resolve the Store session bucket and write provenance."""

        ctx = getattr(self, "_tool_context", None)
        session_id = self._tool_result_store_session_id()
        session_key = (
            self.config.tool_result_store_session_key
            or getattr(ctx, "session_key", None)
            or self._session_key
        )
        agent_id = (
            self.config.tool_result_store_agent_id
            or getattr(ctx, "agent_id", None)
            or self.config.metadata.get("agent_id")
        )
        if not agent_id and session_key:
            from opensquilla.session.keys import parse_agent_id

            agent_id = parse_agent_id(session_key)
        if not session_id or not session_key or not agent_id:
            return None
        return str(session_id), str(session_key), str(agent_id)

    @staticmethod
    def _tool_result_record_matches_reference(
        record: ToolResultRecord,
        *,
        session_id: str,
        sha256: str,
    ) -> bool:
        """Verify a projection reference inside the active session bucket.

        ``session_key`` and ``agent_id`` on a Store record describe the writer;
        they are not a second authorization boundary. Direct children share the
        parent's session bucket intentionally while using a distinct session key,
        and ``retrieve_tool_result`` addresses the same bucket by ``session_id``.
        """

        return bool(record.session_id == session_id and record.sha256 == sha256)

    @staticmethod
    def _provider_schema_has_tool_result_retrieval(
        tools: list[ToolDefinition] | None,
    ) -> bool:
        return bool(tools and any(tool.name == "retrieve_tool_result" for tool in tools))

    def _verified_tool_result_references(
        self,
        messages: list[Message],
    ) -> frozenset[tuple[str, str]]:
        """Return references readable in this Agent's session with the claimed SHA."""

        session_id = self._tool_result_store_session_id()
        if not self._tool_result_recovery_available() or session_id is None:
            return frozenset()
        store_dir = self.config.tool_result_store_dir
        if not store_dir:
            return frozenset()
        store = ToolResultStore(store_dir)
        verified: set[tuple[str, str]] = set()
        records_by_handle: dict[str, ToolResultRecord | None] = {}
        for message in reversed(messages):
            if not isinstance(message.content, list):
                continue
            for block in reversed(message.content):
                if not isinstance(block, ContentBlockToolResult):
                    continue
                if not isinstance(block.content, str):
                    continue
                reference = recoverable_tool_result_reference(block.content)
                if reference is None or reference in verified:
                    continue
                handle, sha256 = reference
                if handle in records_by_handle:
                    record = records_by_handle[handle]
                else:
                    if len(records_by_handle) >= _MAX_HISTORICAL_TOOL_RESULT_REFERENCE_PROBES:
                        return frozenset(verified)
                    try:
                        record = store.read(handle, session_id=session_id)
                    except Exception:  # noqa: BLE001 - stale references remain visible
                        record = None
                    records_by_handle[handle] = record
                if record is None:
                    continue
                if self._tool_result_record_matches_reference(
                    record,
                    session_id=session_id,
                    sha256=sha256,
                ):
                    verified.add(reference)
        return frozenset(verified)

    def _restore_tool_results_without_retrieval_schema(
        self,
        messages: list[Message],
    ) -> list[Message]:
        """Restore session-scoped raw content when this call hides retrieval."""

        store_dir = self.config.tool_result_store_dir
        session_id = self._tool_result_store_session_id()
        if not store_dir or session_id is None:
            return messages
        store = ToolResultStore(store_dir)
        restored: list[Message] = []
        changed = False
        for message in messages:
            if not isinstance(message.content, list):
                restored.append(message)
                continue
            next_content: list[Any] = []
            message_changed = False
            for block in message.content:
                if not isinstance(block, ContentBlockToolResult):
                    next_content.append(block)
                    continue
                content = block.content if isinstance(block.content, str) else str(block.content)
                reference = recoverable_tool_result_reference(content)
                if reference is None:
                    next_content.append(block)
                    continue
                handle, sha256 = reference
                try:
                    record = store.read(handle, session_id=session_id)
                except Exception as exc:  # noqa: BLE001 - stale handles fail open
                    logger.warning(
                        "tool_result_projection.restore_failed",
                        tool_use_id=block.tool_use_id,
                        handle=handle,
                        error_type=type(exc).__name__,
                    )
                    next_content.append(block)
                    continue
                if not self._tool_result_record_matches_reference(
                    record,
                    session_id=session_id,
                    sha256=sha256,
                ):
                    logger.warning(
                        "tool_result_projection.restore_reference_mismatch",
                        tool_use_id=block.tool_use_id,
                        handle=handle,
                    )
                    next_content.append(block)
                    continue
                next_content.append(
                    ContentBlockToolResult(
                        tool_use_id=block.tool_use_id,
                        content=record.content,
                        is_error=block.is_error,
                        execution_status=block.execution_status,
                    )
                )
                message_changed = True
                changed = True
            restored.append(
                message.model_copy(update={"content": next_content})
                if message_changed
                else message
            )
        return restored if changed else messages

    def _semantic_tool_result_projection_skip_reason(
        self,
        result: ToolResult,
        *,
        tool_call: ToolCall | None = None,
    ) -> str | None:
        if result.is_error:
            return None
        if result.tool_name in _SEMANTIC_TOOL_RESULT_PROJECTION_SKIP_TOOLS:
            return f"semantic_{result.tool_name}_preserved"
        if result.tool_name == "exec_command" and exec_command_invokes_git_diff(
            self._tool_call_string_arg(tool_call, "command")
        ):
            return "semantic_git_diff_preserved"
        if result.tool_name == "exec_command" and exec_command_invokes_source_context_read(
            self._tool_call_string_arg(tool_call, "command"),
            content=result.content,
        ):
            return "semantic_source_context_preserved"
        return None

    @staticmethod
    def _tool_definition_schema_payload(tool: ToolDefinition) -> dict[str, Any]:
        try:
            return tool.model_dump(mode="json", exclude_none=True)
        except Exception:
            return {
                "name": getattr(tool, "name", ""),
                "description": getattr(tool, "description", ""),
                "input_schema": getattr(tool, "input_schema", None),
            }

    @staticmethod
    def _sha256_short(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]

    def _record_provider_tool_schema_event(
        self,
        *,
        tools: list[ToolDefinition] | None,
        iteration: int,
        attempt: int,
        call_id: str,
        tools_supported: bool,
    ) -> None:
        if not self.config.runtime_events_path:
            return
        tool_names = [tool.name for tool in tools or []]
        target_names = ["retrieve_tool_result"]
        target_schemas: dict[str, dict[str, Any]] = {}
        schema_hashes: dict[str, str] = {}
        for tool in tools or []:
            payload = self._tool_definition_schema_payload(tool)
            payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
            schema_hashes[tool.name] = self._sha256_short(payload_json)
            if tool.name in target_names:
                input_schema = payload.get("input_schema") or {}
                properties = (
                    input_schema.get("properties") if isinstance(input_schema, dict) else {}
                )
                target_schemas[tool.name] = {
                    "schema_hash": schema_hashes[tool.name],
                    "description_sha256": self._sha256_short(str(payload.get("description") or "")),
                    "description_chars": len(str(payload.get("description") or "")),
                    "parameter_names": sorted((properties or {}).keys()),
                    "required": list(input_schema.get("required") or [])
                    if isinstance(input_schema, dict)
                    else [],
                }
        append_runtime_event(
            self.config.runtime_events_path,
            {
                "feature": "provider_tool_schema",
                "mechanism": "tool_visibility_observer",
                "mode": "log",
                "reason": "provider_request_tools",
                "session_key": self._session_key,
                "agent_id": self.config.tool_result_store_agent_id
                or self.config.metadata.get("agent_id"),
                "iteration": iteration,
                "attempt": attempt,
                "call_id": call_id,
                "tools_supported": tools_supported,
                "sent_to_provider": bool(tools),
                "tool_count": len(tool_names),
                "tool_names": tool_names,
                "target_tool_visible": {name: name in set(tool_names) for name in target_names},
                "target_schemas": target_schemas,
                "schema_hashes": schema_hashes,
            },
        )

    def _record_tool_projection_runtime_event(
        self,
        *,
        outcome: str,
        tool_name: str,
        tool_use_id: str,
        original_chars: int,
        projected_chars: int | None = None,
        reducer: str | None = None,
        tool_result_handle: str | None = None,
        arguments: dict[str, Any] | None = None,
        is_error: bool = False,
        json_guard_applied: bool = False,
        reason: str | None = None,
    ) -> None:
        if not self.config.runtime_events_path:
            return
        event: dict[str, Any] = {
            "feature": "tool_result_projection",
            "mechanism": (
                SEARCH_PREVIEW_REDUCER if reducer == SEARCH_PREVIEW_REDUCER else "tokenjuice"
            ),
            "mode": "log",
            "reason": reason or outcome,
            "session_key": self._session_key,
            "agent_id": self.config.tool_result_store_agent_id
            or self.config.metadata.get("agent_id"),
            "tool_name": tool_name,
            "tool_use_id": tool_use_id,
            "outcome": outcome,
            "is_error": is_error,
            "original_chars": original_chars,
            "projected_chars": projected_chars,
            "reducer": reducer,
            "tool_result_handle": tool_result_handle,
            "tool_result_handle_present": bool(tool_result_handle),
            "json_guard_applied": json_guard_applied,
        }
        event_arguments = _projection_event_arguments(arguments)
        if event_arguments is not None:
            event["tool_arguments"] = event_arguments
            command = event_arguments.get("command") or event_arguments.get("cmd")
            if isinstance(command, str):
                event["command"] = command
        if projected_chars is not None:
            event["saved_chars"] = max(0, original_chars - projected_chars)
        append_runtime_event(self.config.runtime_events_path, event)

    @staticmethod
    def _count_image_blocks(messages: list[Message]) -> int:
        # Use the same recursive accounting as request projection so images
        # nested in tool-result content cannot bypass a text-only boundary.
        return count_projected_image_blocks(messages)

    def _compact_aggregate_tool_results_for_provider(
        self,
        messages: list[Message],
        *,
        store: ToolResultStore | None = None,
    ) -> list[Message]:
        """Compact old bulky tool results in the provider request view only.

        This pass handles both single oversized tool results and the aggregate
        case where many under-threshold results accumulate across iterations.
        It never mutates persisted history and it preserves recent, error, and
        artifact-producing results unless a successful single result alone
        exceeds the provider request cap.
        """

        if not self._tool_result_recovery_available():
            return messages

        tool_name_by_use_id: dict[str, str] = {}
        tool_input_by_use_id: dict[str, dict[str, Any]] = {}
        tool_result_refs: list[tuple[int, int, ContentBlockToolResult]] = []
        for message_index, message in enumerate(messages):
            if not isinstance(message.content, list):
                continue
            for block_index, block in enumerate(message.content):
                if isinstance(block, ContentBlockToolUse):
                    tool_name_by_use_id[block.id] = block.name
                    if isinstance(block.input, dict):
                        tool_input_by_use_id[block.id] = dict(block.input)
                elif isinstance(block, ContentBlockToolResult):
                    tool_result_refs.append((message_index, block_index, block))

        messages = self._compact_absolute_tool_results_for_provider(
            messages,
            tool_result_refs,
            tool_name_by_use_id,
            tool_input_by_use_id,
            store=store,
        )
        tool_result_refs = []
        for message_index, message in enumerate(messages):
            if not isinstance(message.content, list):
                continue
            for block_index, block in enumerate(message.content):
                if isinstance(block, ContentBlockToolResult):
                    tool_result_refs.append((message_index, block_index, block))

        if len(tool_result_refs) <= 2:
            return messages

        recent_ids = {id(block) for _message_index, _block_index, block in tool_result_refs[-2:]}
        budget_tokens = int(self.config.context_window_tokens * _AGGREGATE_TOOL_RESULT_MAX_SHARE)
        eligible_refs: list[tuple[int, int, ContentBlockToolResult, str, int]] = []
        semantic_preserve_refs: list[tuple[str, str, int, str]] = []
        total_tool_result_tokens = 0
        for message_index, block_index, block in tool_result_refs:
            content = block.content if isinstance(block.content, str) else str(block.content)
            tokens = _tool_result_budget_tokens(content)
            total_tool_result_tokens += tokens
            tool_name = tool_name_by_use_id.get(block.tool_use_id, "tool")
            semantic_skip_reason = self._semantic_provider_tool_result_projection_skip_reason(
                tool_use_id=block.tool_use_id,
                tool_name=tool_name,
                content=content,
                is_error=block.is_error,
                arguments=tool_input_by_use_id.get(block.tool_use_id),
            )
            if (
                id(block) in recent_ids
                or block.is_error
                or _tool_result_content_has_artifact(content)
                or _tool_result_content_is_provider_projection(content)
                or semantic_skip_reason is not None
                or block.tool_use_id in self._provider_tool_result_frozen_full_ids
            ):
                if semantic_skip_reason is not None:
                    semantic_preserve_refs.append(
                        (block.tool_use_id, tool_name, len(content), semantic_skip_reason)
                    )
                continue
            eligible_refs.append((message_index, block_index, block, content, tokens))

        if total_tool_result_tokens <= budget_tokens:
            return messages
        for tool_use_id, tool_name, original_chars, reason in semantic_preserve_refs:
            self._record_provider_tool_result_semantic_preserve(
                tool_use_id=tool_use_id,
                tool_name=tool_name,
                original_chars=original_chars,
                reason=reason,
                mechanism="aggregate",
            )
        if not eligible_refs:
            return messages

        replacements: dict[tuple[int, int], ContentBlockToolResult] = {}
        stored_handles: list[str] = []

        hint_checkpoint = store.yield_projection_lock_if_due if store is not None else None
        batch = (
            store.projection_items(eligible_refs)
            if store is not None else contextlib.nullcontext(iter(eligible_refs))
        )
        with batch as items:
            for message_index, block_index, block, content, original_tokens in items:
                if total_tool_result_tokens <= budget_tokens:
                    break
                digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
                stored = self._store_tool_result_snapshot(
                    content,
                    tool_use_id=block.tool_use_id,
                    tool_name=tool_name_by_use_id.get(block.tool_use_id, "tool"),
                )
                if stored is None and self.config.tool_result_store_dir:
                    continue
                if stored is not None:
                    stored_handles.append(stored.handle)
                head = content[:240]
                tail = content[-240:] if len(content) > 240 else ""
                omitted = max(0, len(content) - len(head) - len(tail))
                handle_line = f"tool_result_handle: {stored.handle}\n" if stored is not None else ""
                retrieve_hint = _TOOL_RESULT_RETRIEVE_HINT if stored is not None else ""
                search_hints = (
                    _tool_result_search_hints(content, checkpoint=hint_checkpoint)
                    if stored is not None else ""
                )
                compacted = (
                    "[aggregate_tool_result_compacted]\n"
                    f"tool_use_id: {block.tool_use_id}\n"
                    f"original_chars: {len(content)}\n"
                    f"original_tokens_estimate: {original_tokens}\n"
                    f"sha256: {digest}\n"
                    f"{handle_line}"
                    f"{retrieve_hint}"
                    f"{search_hints}"
                    f"omitted_chars: {omitted}\n"
                    f"preview_complete: {str(omitted == 0).lower()}\n"
                    "reason: older non-error tool result compacted for provider context budget.\n"
                    f"head:\n{head}"
                )
                if tail and tail != head:
                    compacted += f"\n...\ntail:\n{tail}"
                replacement: ContentBlockToolResult | None
                replacement = ContentBlockToolResult(
                    tool_use_id=block.tool_use_id,
                    content=compacted,
                    is_error=block.is_error,
                )
                replacements[(message_index, block_index)] = replacement
                self._freeze_provider_tool_result_projection(replacement)
                replacement_tokens = _tool_result_budget_tokens(compacted)
                total_tool_result_tokens -= max(0, original_tokens - replacement_tokens)

        if not replacements:
            return messages

        compacted_messages: list[Message] = []
        for message_index, message in enumerate(messages):
            if not isinstance(message.content, list):
                compacted_messages.append(message)
                continue
            next_content: list[Any] = []
            message_changed = False
            for block_index, block in enumerate(message.content):
                replacement = replacements.get((message_index, block_index))
                if replacement is None:
                    next_content.append(block)
                    continue
                next_content.append(replacement)
                message_changed = True
            if not message_changed:
                compacted_messages.append(message)
                continue
            compacted_messages.append(
                message.model_copy(update={"content": next_content})
            )

        before_tokens = sum(
            _tool_result_budget_tokens(
                block.content if isinstance(block.content, str) else str(block.content)
            )
            for _message_index, _block_index, block in tool_result_refs
        )
        after_tokens = 0
        for message in compacted_messages:
            if not isinstance(message.content, list):
                continue
            for block in message.content:
                if isinstance(block, ContentBlockToolResult):
                    content = (
                        block.content if isinstance(block.content, str) else str(block.content)
                    )
                    after_tokens += _tool_result_budget_tokens(content)
        saved_tokens = max(0, before_tokens - after_tokens)
        if saved_tokens == 0 and replacements:
            saved_tokens = 1

        self.config.metadata["tool_aggregate_projection_applied"] = True
        self.config.metadata["tool_aggregate_projection_calls"] = (
            self.config.metadata.get("tool_aggregate_projection_calls", 0) + 1
        )
        self.config.metadata["tool_aggregate_projection_tokens_before"] = before_tokens
        self.config.metadata["tool_aggregate_projection_tokens_after"] = after_tokens
        self.config.metadata["tool_aggregate_projection_tokens_saved"] = saved_tokens
        self.config.metadata["tool_projection_applied"] = True
        self.config.metadata["tool_projection_calls"] = self.config.metadata.get(
            "tool_projection_calls", 0
        ) + len(replacements)
        self.config.metadata["tool_projection_tokens_before"] = (
            self.config.metadata.get("tool_projection_tokens_before", 0) + before_tokens
        )
        self.config.metadata["tool_projection_tokens_after"] = (
            self.config.metadata.get("tool_projection_tokens_after", 0) + after_tokens
        )
        self.config.metadata["tool_projection_tokens_saved"] = (
            self.config.metadata.get("tool_projection_tokens_saved", 0) + saved_tokens
        )
        self._write_turn_call_log(
            "tool_aggregate_projection",
            original_tool_results=len(tool_result_refs),
            compacted_tool_results=len(replacements),
            tool_result_handles=stored_handles,
            tokens_before=before_tokens,
            tokens_after=after_tokens,
        )
        return compacted_messages

    def _compact_absolute_tool_results_for_provider(
        self,
        messages: list[Message],
        tool_result_refs: list[tuple[int, int, ContentBlockToolResult]],
        tool_name_by_use_id: dict[str, str],
        tool_input_by_use_id: dict[str, dict[str, Any]],
        *,
        store: ToolResultStore | None = None,
    ) -> list[Message]:
        cap = self._tool_result_provider_request_max_chars(ToolResultBudgetClass.LOCAL)
        if cap <= 0 or not tool_result_refs:
            return messages

        def _content(block: ContentBlockToolResult) -> str:
            return block.content if isinstance(block.content, str) else str(block.content)

        total_chars = sum(len(_content(block)) for _m, _b, block in tool_result_refs)
        external_cap = self._tool_result_provider_request_max_chars(ToolResultBudgetClass.EXTERNAL)
        external_chars = sum(
            len(_content(block))
            for _m, _b, block in tool_result_refs
            if resolve_budget_class(tool_name_by_use_id.get(block.tool_use_id, ""))
            is ToolResultBudgetClass.EXTERNAL
        )
        if total_chars <= cap and external_chars <= external_cap:
            return messages

        def _over_budget() -> bool:
            return total_chars > cap or external_chars > external_cap

        keep_recent = max(0, int(getattr(self.config, "tool_result_external_keep_recent", 2)))
        recent_refs = tool_result_refs[-keep_recent:] if keep_recent else []
        recent_ids = {id(block) for _m, _b, block in recent_refs}
        external_refs = [
            (message_index, block_index, block)
            for message_index, block_index, block in tool_result_refs
            if resolve_budget_class(tool_name_by_use_id.get(block.tool_use_id, ""))
            is ToolResultBudgetClass.EXTERNAL
        ]
        recent_external_refs = external_refs[-keep_recent:] if keep_recent else []
        recent_external_ids = {id(block) for _m, _b, block in recent_external_refs}
        replacements: dict[tuple[int, int], ContentBlockToolResult] = {}

        hint_checkpoint = store.yield_projection_lock_if_due if store is not None else None
        batch = (
            store.projection_items(tool_result_refs)
            if store is not None else contextlib.nullcontext(iter(tool_result_refs))
        )
        with batch as items:
            for message_index, block_index, block in items:
                if not _over_budget():
                    break
                content = _content(block)
                tool_name = tool_name_by_use_id.get(block.tool_use_id, "")
                budget_class = resolve_budget_class(tool_name)
                if _tool_result_content_is_provider_projection(content):
                    continue
                if block.tool_use_id in self._provider_tool_result_frozen_full_ids:
                    continue
                semantic_skip_reason = self._semantic_provider_tool_result_projection_skip_reason(
                    tool_use_id=block.tool_use_id,
                    tool_name=tool_name or "tool",
                    content=content,
                    is_error=block.is_error,
                    arguments=tool_input_by_use_id.get(block.tool_use_id),
                )
                if semantic_skip_reason is not None:
                    self._record_provider_tool_result_semantic_preserve(
                        tool_use_id=block.tool_use_id,
                        tool_name=tool_name or "tool",
                        original_chars=len(content),
                        reason=semantic_skip_reason,
                        mechanism="absolute",
                    )
                    continue
                result_cap = self._tool_result_provider_request_max_chars(budget_class)
                single_over_budget = result_cap > 0 and len(content) > result_cap
                replacement_content: str | None = None
                if budget_class is ToolResultBudgetClass.CONTROL:
                    replacement_content = self._tool_result_projection_for_provider(
                        content,
                        tool_use_id=block.tool_use_id,
                        tool_name=tool_name or "tool",
                        reason="control tool result compacted for provider request context",
                        max_preview_chars=160,
                        hint_checkpoint=hint_checkpoint,
                    )
                elif (
                    budget_class is ToolResultBudgetClass.EXTERNAL
                    and not block.is_error
                    and not _tool_result_content_has_artifact(content)
                    and (single_over_budget or id(block) not in recent_external_ids)
                ):
                    replacement_content = self._tool_result_projection_for_provider(
                        content,
                        tool_use_id=block.tool_use_id,
                        tool_name=tool_name or "tool",
                        reason="external tool result compacted for provider request context",
                        max_preview_chars=min(result_cap, 4_000),
                        hint_checkpoint=hint_checkpoint,
                    )
                elif (
                    not block.is_error
                    and not _tool_result_content_has_artifact(content)
                    and (
                        single_over_budget
                        or (
                            self.config.context_window_tokens >= 64_000
                            and id(block) not in recent_ids
                        )
                    )
                ):
                    replacement_content = self._tool_result_projection_for_provider(
                        content=content,
                        tool_use_id=block.tool_use_id,
                        tool_name=tool_name or "tool",
                        reason="tool result compacted for provider request context",
                        max_preview_chars=min(result_cap, 4_000),
                        hint_checkpoint=hint_checkpoint,
                    )

                if replacement_content is None or len(replacement_content) >= len(content):
                    continue
                replacement: ContentBlockToolResult | None
                replacement = ContentBlockToolResult(
                    tool_use_id=block.tool_use_id,
                    content=replacement_content,
                    is_error=block.is_error,
                )
                replacements[(message_index, block_index)] = replacement
                self._freeze_provider_tool_result_projection(replacement)
                saved_chars = len(content) - len(replacement_content)
                total_chars -= saved_chars
                if budget_class is ToolResultBudgetClass.EXTERNAL:
                    external_chars -= saved_chars

        if not replacements:
            return messages

        compacted_messages: list[Message] = []
        for message_index, message in enumerate(messages):
            if not isinstance(message.content, list):
                compacted_messages.append(message)
                continue
            next_content: list[Any] = []
            message_changed = False
            for block_index, content_block in enumerate(message.content):
                replacement = replacements.get((message_index, block_index))
                if replacement is None:
                    next_content.append(content_block)
                    continue
                next_content.append(replacement)
                message_changed = True
            if not message_changed:
                compacted_messages.append(message)
                continue
            compacted_messages.append(
                message.model_copy(update={"content": next_content})
            )

        self.config.metadata["tool_provider_guard_projection_applied"] = True
        self.config.metadata["tool_provider_guard_projection_calls"] = (
            self.config.metadata.get("tool_provider_guard_projection_calls", 0) + 1
        )
        self.config.metadata["tool_projection_applied"] = True
        self.config.metadata["tool_projection_calls"] = self.config.metadata.get(
            "tool_projection_calls", 0
        ) + len(replacements)
        return compacted_messages

    def _semantic_provider_tool_result_projection_skip_reason(
        self,
        *,
        tool_use_id: str,
        tool_name: str,
        content: str,
        is_error: bool,
        arguments: dict[str, Any] | None,
    ) -> str | None:
        tool_call = (
            ToolCall(
                tool_use_id=tool_use_id,
                tool_name=tool_name,
                arguments=arguments,
            )
            if arguments is not None
            else None
        )
        return self._semantic_tool_result_projection_skip_reason(
            ToolResult(
                tool_use_id=tool_use_id,
                tool_name=tool_name,
                content=content,
                is_error=is_error,
            ),
            tool_call=tool_call,
        )

    def _record_provider_tool_result_semantic_preserve(
        self,
        *,
        tool_use_id: str,
        tool_name: str,
        original_chars: int,
        reason: str,
        mechanism: str,
    ) -> None:
        self.config.metadata["tool_provider_projection_semantic_preserves"] = (
            self.config.metadata.get("tool_provider_projection_semantic_preserves", 0) + 1
        )
        self._write_turn_call_log(
            "tool_provider_projection_noop",
            tool_use_id=tool_use_id,
            name=tool_name,
            original_chars=original_chars,
            reason=reason,
            mechanism=mechanism,
        )

    def _tool_result_projection_for_provider(
        self,
        content: str,
        *,
        tool_use_id: str,
        tool_name: str,
        reason: str,
        max_preview_chars: int,
        hint_checkpoint: Callable[[], None] | None = None,
    ) -> str | None:
        if not self._tool_result_recovery_available():
            return None
        max_preview_chars = max(0, int(max_preview_chars))
        if max_preview_chars > 0:
            max_preview_chars = max(1, min(max_preview_chars, 4_000))
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        stored = self._store_tool_result_snapshot(
            content,
            tool_use_id=tool_use_id,
            tool_name=tool_name,
        )
        if stored is None:
            return None
        handle_line = f"tool_result_handle: {stored.handle}\n"
        retrieve_hint = _TOOL_RESULT_RETRIEVE_HINT
        search_hints = _tool_result_search_hints(content, checkpoint=hint_checkpoint)
        if max_preview_chars <= 0:
            head = ""
            tail = ""
        elif len(content) <= max_preview_chars:
            head = content
            tail = ""
        else:
            head_chars = max(1, int(max_preview_chars * 0.65))
            tail_chars = max(0, max_preview_chars - head_chars)
            head = content[:head_chars]
            tail = content[-tail_chars:] if tail_chars else ""
        omitted = max(0, len(content) - len(head) - len(tail))
        projection = (
            "[tool_result_projection]\n"
            f"tool: {tool_name}\n"
            f"tool_use_id: {tool_use_id}\n"
            f"original_chars: {len(content)}\n"
            f"sha256: {digest}\n"
            f"{handle_line}"
            f"{retrieve_hint}"
            f"{search_hints}"
            f"omitted_chars: {omitted}\n"
            f"preview_complete: {str(omitted == 0).lower()}\n"
            f"reason: {reason}.\n"
            f"head:\n{head}"
        )
        if tail:
            projection += f"\n...\ntail:\n{tail}"
        return projection

    def _sanitize_projected_tool_use_arguments_for_provider(
        self,
        messages: list[Message],
        *,
        record: bool = True,
    ) -> list[Message]:
        cap = self._tool_use_argument_provider_request_max_chars("")
        replacements: dict[tuple[int, int], ContentBlockToolUse] = {}

        for message_index, message in enumerate(messages):
            if not isinstance(message.content, list):
                continue
            for block_index, block in enumerate(message.content):
                if not isinstance(block, ContentBlockToolUse):
                    continue
                if self._has_provider_context_argument_marker(block.input):
                    replacements[(message_index, block_index)] = ContentBlockToolUse(
                        id=block.id,
                        name=block.name,
                        input=self._provider_compacted_arguments_placeholder(
                            block.name,
                            block.input,
                        ),
                    )
                    continue

                legacy_projected_input = dict(block.input)
                legacy_projection_scrubbed = False
                for key, value in block.input.items():
                    if not isinstance(value, str) or not value.startswith(
                        (
                            _TOOL_ARGUMENT_PROJECTION_PREFIX,
                            _HISTORICAL_TOOL_ARGUMENT_PROJECTION_PREFIX,
                            _INVALID_PROVIDER_CONTEXT_PROJECTION_PREFIX,
                        )
                    ):
                        continue
                    legacy_projected_input[key] = self._provider_projection_placeholder(
                        block.name,
                        key,
                    )
                    legacy_projection_scrubbed = True
                if legacy_projection_scrubbed:
                    replacements[(message_index, block_index)] = ContentBlockToolUse(
                        id=block.id,
                        name=block.name,
                        input=legacy_projected_input,
                    )

        if not replacements:
            return messages

        sanitized_messages: list[Message] = []
        for message_index, message in enumerate(messages):
            if not isinstance(message.content, list):
                sanitized_messages.append(message)
                continue
            next_content: list[Any] = []
            changed = False
            for block_index, block in enumerate(message.content):
                replacement = replacements.get((message_index, block_index))
                if replacement is None:
                    next_content.append(block)
                    continue
                next_content.append(replacement)
                changed = True
            if not changed:
                sanitized_messages.append(message)
                continue
            if not next_content:
                continue
            sanitized_messages.append(
                message.model_copy(update={"content": next_content})
            )

        if record:
            self.config.metadata["tool_argument_provider_view_summaries_applied"] = True
            metadata_key = "tool_argument_provider_view_summaries"
            self.config.metadata[metadata_key] = self.config.metadata.get(metadata_key, 0) + len(
                replacements
            )
            self._write_turn_call_log(
                "tool_argument_provider_view_summary",
                sanitized_tool_uses=len(replacements),
                max_chars=cap,
            )
        return sanitized_messages

    async def _write_tool_body_snapshot(
        self, content: str, tool_name: str, tool_use_id: str
    ) -> ToolResultSnapshotReference | None:
        context = current_tool_context.get()
        if (
            not tool_use_id.strip()
            or context is None
            or not context.tool_result_retrieval_available
            or not self._tool_result_recovery_available()
            or self._tool_result_store_scope() is None
            or (context is not self._tool_context and context is not self._ingress_tool_context)
        ):
            return None
        record = await asyncio.to_thread(
            self._store_tool_result_snapshot,
            content,
            tool_name=tool_name,
            tool_use_id=tool_use_id,
        )
        if record is None:
            return None
        return {"handle": record.handle, "sha256": record.sha256}

    def _snapshot_store_for_config(self) -> ToolResultStore | None:
        store_dir = self.config.tool_result_store_dir
        if not store_dir:
            return None
        root = Path(store_dir)
        # All workers using this root share the store. Each worker's projection
        # batch is thread-local, so other workers and the gateway stay independent.
        with self._snapshot_store_lock:
            if self._snapshot_store is None or self._snapshot_store.root != root:
                self._snapshot_store = ToolResultStore(root)
            return self._snapshot_store

    def _store_tool_result_snapshot(
        self,
        content: str,
        *,
        tool_use_id: str,
        tool_name: str,
    ) -> ToolResultRecord | None:
        store = self._snapshot_store_for_config()
        if store is None:
            return None
        scope = self._tool_result_store_scope()
        if scope is None:
            self.config.metadata["tool_result_store_skips"] = (
                self.config.metadata.get("tool_result_store_skips", 0) + 1
            )
            return None
        session_id, session_key, agent_id = scope
        sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
        cache_key = (store.root, session_id, session_key, agent_id, tool_use_id, tool_name, sha)
        cached = self._tool_result_snapshot_cache.get(cache_key)
        if cached is not None:
            try:
                meta_path = (
                    store._record_dir(cached.handle, session_id=session_id) / TOOL_RESULT_META_NAME
                )
            except ValueError:
                meta_path = None
            if meta_path is not None and meta_path.exists():
                self.config.metadata["tool_result_store_cache_hits"] = (
                    self.config.metadata.get("tool_result_store_cache_hits", 0) + 1
                )
                return cached
            self._tool_result_snapshot_cache.pop(cache_key, None)
        # Synchronous projection and child-handoff callers may run on the
        # gateway loop. They must not wait for a concurrent output-spool writer;
        # a busy store keeps the original content through the existing no-op.
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            lock_timeout_seconds = 5.0
        else:
            lock_timeout_seconds = 0.0
        try:
            record = store.write(
                content,
                tool_use_id=tool_use_id,
                tool_name=tool_name,
                session_id=session_id,
                session_key=session_key,
                agent_id=agent_id,
                max_bytes=self.config.tool_result_store_max_bytes,
                disk_budget_bytes=self.config.tool_result_store_disk_budget_bytes,
                retention_seconds=self.config.tool_result_store_retention_seconds,
                lock_timeout_seconds=lock_timeout_seconds,
            )
        except ToolResultStoreBudgetError as exc:
            self.config.metadata["tool_result_store_skips"] = (
                self.config.metadata.get("tool_result_store_skips", 0) + 1
            )
            logger.info(
                "tool_result_store.skipped",
                tool_use_id=tool_use_id,
                tool_name=tool_name,
                reason=str(exc),
            )
            return None
        except Exception as exc:  # pragma: no cover - storage must not break turns
            logger.warning(
                "tool_result_store.write_failed",
                tool_use_id=tool_use_id,
                tool_name=tool_name,
                error=str(exc),
            )
            return None
        self.config.metadata["tool_result_store_writes"] = (
            self.config.metadata.get("tool_result_store_writes", 0) + 1
        )
        self._tool_result_snapshot_cache[cache_key] = record
        return record

    def _tool_result_projection_payload(
        self,
        stored: ToolResultRecord,
        *,
        raw_content: str,
        projected_content: str,
    ) -> str:
        return (
            "[tool_result_projection]\n"
            f"tool_result_handle: {stored.handle}\n"
            f"sha256: {stored.sha256}\n"
            f"original_chars: {stored.chars}\n"
            "preview_complete: false\n"
            f"{_TOOL_RESULT_RETRIEVE_HINT}"
            f"{_tool_result_search_hints(raw_content)}"
            f"{projected_content}"
        )

    def _tool_result_projection_store_unavailable_noop(
        self,
        result: ToolResult,
        *,
        reason: str,
        arguments: dict[str, Any] | None = None,
        projected_chars: int | None = None,
        reducer: str | None = None,
        json_guard_applied: bool = False,
    ) -> ToolResult:
        self.config.metadata["tool_projection_noops"] = (
            self.config.metadata.get("tool_projection_noops", 0) + 1
        )
        self._write_turn_call_log(
            "tool_projection_noop",
            tool_use_id=result.tool_use_id,
            name=result.tool_name,
            original_chars=len(result.content),
            projected_chars=projected_chars,
            reason=reason,
        )
        self._record_tool_projection_runtime_event(
            outcome="noop",
            reason=reason,
            tool_name=result.tool_name,
            tool_use_id=result.tool_use_id,
            original_chars=len(result.content),
            projected_chars=projected_chars,
            reducer=reducer,
            tool_result_handle=None,
            arguments=arguments,
            is_error=result.is_error,
            json_guard_applied=json_guard_applied,
        )
        return result

    def _json_guard_projection_result(
        self,
        *,
        original_result: ToolResult,
        guarded_result: ToolResult,
        stored: ToolResultRecord,
        raw_content: str,
        arguments: dict[str, Any] | None = None,
    ) -> ToolResult:
        projected_content = self._tool_result_projection_payload(
            stored,
            raw_content=raw_content,
            projected_content=guarded_result.content,
        )
        if len(projected_content) >= len(raw_content):
            return self._tool_result_projection_store_unavailable_noop(
                original_result,
                reason="json_guard_non_shrinking_after_envelope",
                arguments=arguments,
                projected_chars=len(projected_content),
                json_guard_applied=True,
            )

        tokens_before = get_approx_tokens(raw_content)
        tokens_after = get_approx_tokens(projected_content)
        self.config.metadata["tool_projection_applied"] = True
        self.config.metadata["tool_projection_calls"] = (
            self.config.metadata.get("tool_projection_calls", 0) + 1
        )
        self.config.metadata["tool_projection_tokens_before"] = (
            self.config.metadata.get("tool_projection_tokens_before", 0) + tokens_before
        )
        self.config.metadata["tool_projection_tokens_after"] = (
            self.config.metadata.get("tool_projection_tokens_after", 0) + tokens_after
        )
        self.config.metadata["tool_projection_tokens_saved"] = self.config.metadata.get(
            "tool_projection_tokens_saved", 0
        ) + max(0, tokens_before - tokens_after)
        self._write_turn_call_log(
            "tool_projection_applied",
            tool_use_id=guarded_result.tool_use_id,
            name=guarded_result.tool_name,
            tool_result_handle=stored.handle,
            original_chars=len(raw_content),
            projected_chars=len(projected_content),
            reason="json_guard",
        )
        self._record_tool_projection_runtime_event(
            outcome="applied",
            reason="json_guard",
            tool_name=guarded_result.tool_name,
            tool_use_id=guarded_result.tool_use_id,
            original_chars=len(raw_content),
            projected_chars=len(projected_content),
            reducer="json_guard",
            tool_result_handle=stored.handle,
            arguments=arguments,
            is_error=guarded_result.is_error,
            json_guard_applied=True,
        )
        return ToolResult(
            tool_use_id=guarded_result.tool_use_id,
            tool_name=guarded_result.tool_name,
            content=projected_content,
            is_error=guarded_result.is_error,
            artifacts=list(guarded_result.artifacts),
            execution_status=guarded_result.execution_status,
            terminates_turn=guarded_result.terminates_turn,
            effect_outcome=guarded_result.effect_outcome,
            terminal_response_text=guarded_result.terminal_response_text,
        )

    async def _project_tool_result_for_llm(
        self,
        result: ToolResult,
        *,
        tool_call: ToolCall | None = None,
    ) -> ToolResult:
        search_reduction = None
        if result.tool_name == "web_search" and not result.is_error:
            search_reduction = reduce_canonical_search(result.content)
        original_result = result
        projection_arguments = (
            dict(tool_call.arguments)
            if tool_call is not None and isinstance(tool_call.arguments, dict)
            else None
        )
        raw_snapshot_content = result.content
        raw_snapshot_record: ToolResultRecord | None = None
        raw_snapshot_store_attempted = False
        if self.config.tool_result_store_full_trace and self.config.tool_result_store_dir:
            raw_snapshot_store_attempted = True
            # The snapshot write does blocking filesystem work — including a store-wide
            # cleanup scan — so run it in a worker thread to keep the gateway event loop
            # responsive while the store grows (issue #305).
            raw_snapshot_record = await asyncio.to_thread(
                self._store_tool_result_snapshot,
                raw_snapshot_content,
                tool_use_id=result.tool_use_id,
                tool_name=result.tool_name,
            )
        if result.tool_name == "web_search" and search_reduction is None:
            return result
        self.config.metadata["tool_projection_attempts"] = (
            self.config.metadata.get("tool_projection_attempts", 0) + 1
        )
        recovery_available = self._tool_result_recovery_available()
        json_guard_record: ToolResultRecord | None = None
        guarded_content, guarded = (
            (result.content, False)
            if search_reduction is not None
            else _omit_large_json_tool_fields(result.content)
        )
        if guarded:
            if not recovery_available:
                return self._tool_result_projection_store_unavailable_noop(
                    original_result,
                    reason="tool_result_retrieval_unavailable",
                    arguments=projection_arguments,
                    projected_chars=len(guarded_content),
                    json_guard_applied=True,
                )
            if self.config.tool_result_store_dir:
                json_guard_record = raw_snapshot_record
                if json_guard_record is None and not raw_snapshot_store_attempted:
                    json_guard_record = await asyncio.to_thread(
                        self._store_tool_result_snapshot,
                        result.content,
                        tool_use_id=result.tool_use_id,
                        tool_name=result.tool_name,
                    )
                if json_guard_record is None:
                    return self._tool_result_projection_store_unavailable_noop(
                        original_result,
                        reason="json_guard_store_unavailable",
                        arguments=projection_arguments,
                        projected_chars=len(guarded_content),
                        json_guard_applied=True,
                    )
            result = ToolResult(
                tool_use_id=result.tool_use_id,
                tool_name=result.tool_name,
                content=guarded_content,
                is_error=result.is_error,
                artifacts=list(result.artifacts),
                execution_status=(
                    mark_execution_status_truncated(result.execution_status)
                    if result.execution_status is not None
                    else None
                ),
                terminates_turn=result.terminates_turn,
                effect_outcome=result.effect_outcome,
                terminal_response_text=result.terminal_response_text,
            )
            self.config.metadata["tool_json_guard_applied"] = True
            self.config.metadata["tool_json_guard_calls"] = (
                self.config.metadata.get("tool_json_guard_calls", 0) + 1
            )
        json_guard_applied = guarded

        semantic_skip_reason = self._semantic_tool_result_projection_skip_reason(
            result,
            tool_call=tool_call,
        )
        if semantic_skip_reason is not None:
            if json_guard_record is not None:
                return self._json_guard_projection_result(
                    original_result=original_result,
                    guarded_result=result,
                    stored=json_guard_record,
                    raw_content=raw_snapshot_content,
                    arguments=projection_arguments,
                )
            self.config.metadata["tool_projection_noops"] = (
                self.config.metadata.get("tool_projection_noops", 0) + 1
            )
            self.config.metadata["tool_projection_semantic_preserves"] = (
                self.config.metadata.get("tool_projection_semantic_preserves", 0) + 1
            )
            self._write_turn_call_log(
                "tool_projection_noop",
                tool_use_id=result.tool_use_id,
                name=result.tool_name,
                original_chars=len(result.content),
                reason=semantic_skip_reason,
            )
            self._record_tool_projection_runtime_event(
                outcome="noop",
                reason=semantic_skip_reason,
                tool_name=result.tool_name,
                tool_use_id=result.tool_use_id,
                original_chars=len(result.content),
                arguments=projection_arguments,
                is_error=result.is_error,
                json_guard_applied=json_guard_applied,
            )
            return result
        reduction = search_reduction or reduce_tool_result_with_tokenjuice(
            tool_name=result.tool_name,
            content=result.content,
            is_error=result.is_error,
            tool_use_id=result.tool_use_id,
            arguments=tool_call.arguments if tool_call is not None else None,
            command=self._tool_call_string_arg(tool_call, "command"),
            cwd=self._tool_call_string_arg(tool_call, "workdir", "cwd"),
            max_inline_chars=self._tokenjuice_max_inline_chars(),
        )
        if reduction is None:
            if json_guard_record is not None:
                return self._json_guard_projection_result(
                    original_result=original_result,
                    guarded_result=result,
                    stored=json_guard_record,
                    raw_content=raw_snapshot_content,
                    arguments=projection_arguments,
                )
            self.config.metadata["tool_projection_noops"] = (
                self.config.metadata.get("tool_projection_noops", 0) + 1
            )
            self._write_turn_call_log(
                "tool_projection_noop",
                tool_use_id=result.tool_use_id,
                name=result.tool_name,
                original_chars=len(result.content),
            )
            self._record_tool_projection_runtime_event(
                outcome="noop",
                reason="no_reduction",
                tool_name=result.tool_name,
                tool_use_id=result.tool_use_id,
                original_chars=len(result.content),
                arguments=projection_arguments,
                is_error=result.is_error,
                json_guard_applied=json_guard_applied,
            )
            return result
        if not recovery_available:
            return self._tool_result_projection_store_unavailable_noop(
                original_result,
                reason="tool_result_retrieval_unavailable",
                arguments=projection_arguments,
                projected_chars=len(reduction.inline_text),
                reducer=reduction.reducer,
                json_guard_applied=json_guard_applied,
            )
        self.config.metadata["tool_projection_backend"] = (
            SEARCH_PREVIEW_REDUCER if search_reduction is not None else "tokenjuice"
        )
        if reduction.reducer:
            self.config.metadata["tool_projection_reducer"] = reduction.reducer
            if search_reduction is None:
                self.config.metadata["tool_projection_tokenjuice_reducer"] = reduction.reducer
            else:
                self.config.metadata.pop("tool_projection_tokenjuice_reducer", None)
        projected_content = reduction.inline_text

        stored: ToolResultRecord | None = None
        stored_handle: str | None = None
        if self.config.tool_result_store_dir:
            placeholder_handle = "tr-" + ("0" * 32)
            # Placeholder and stored handles have identical length, so this
            # probe measures the envelope before committing a Store write.
            candidate_with_envelope = (
                "[tool_result_projection]\n"
                f"tool_result_handle: {placeholder_handle}\n"
                f"sha256: {hashlib.sha256(raw_snapshot_content.encode('utf-8')).hexdigest()}\n"
                f"original_chars: {len(raw_snapshot_content)}\n"
                f"{_TOOL_RESULT_RETRIEVE_HINT}"
                f"{_tool_result_search_hints(raw_snapshot_content)}"
                f"{projected_content}"
            )
            if len(candidate_with_envelope) >= len(raw_snapshot_content):
                self.config.metadata["tool_projection_noops"] = (
                    self.config.metadata.get("tool_projection_noops", 0) + 1
                )
                self._write_turn_call_log(
                    "tool_projection_noop",
                    tool_use_id=result.tool_use_id,
                    name=result.tool_name,
                    original_chars=len(raw_snapshot_content),
                    projected_chars=len(candidate_with_envelope),
                    reason="non_shrinking_after_envelope",
                )
                self._record_tool_projection_runtime_event(
                    outcome="noop",
                    reason="non_shrinking_after_envelope",
                    tool_name=result.tool_name,
                    tool_use_id=result.tool_use_id,
                    original_chars=len(raw_snapshot_content),
                    projected_chars=len(candidate_with_envelope),
                    reducer=reduction.reducer,
                    tool_result_handle=None,
                    arguments=projection_arguments,
                    is_error=result.is_error,
                    json_guard_applied=json_guard_applied,
                )
                return original_result
            stored = json_guard_record
            if stored is None:
                stored = raw_snapshot_record
            if stored is None and not raw_snapshot_store_attempted:
                stored = await asyncio.to_thread(
                    self._store_tool_result_snapshot,
                    raw_snapshot_content,
                    tool_use_id=result.tool_use_id,
                    tool_name=result.tool_name,
                )
            stored_handle = stored.handle if stored is not None else None
            if stored is None:
                return self._tool_result_projection_store_unavailable_noop(
                    original_result,
                    reason="tool_result_store_unavailable",
                    arguments=projection_arguments,
                    projected_chars=len(projected_content),
                    reducer=reduction.reducer,
                    json_guard_applied=json_guard_applied,
                )
        if stored is not None:
            projected_content = self._tool_result_projection_payload(
                stored,
                raw_content=raw_snapshot_content,
                projected_content=projected_content,
            )

        if len(projected_content) >= len(raw_snapshot_content):
            self.config.metadata["tool_projection_noops"] = (
                self.config.metadata.get("tool_projection_noops", 0) + 1
            )
            self._write_turn_call_log(
                "tool_projection_noop",
                tool_use_id=result.tool_use_id,
                name=result.tool_name,
                original_chars=len(raw_snapshot_content),
                projected_chars=len(projected_content),
                reason="non_shrinking_after_envelope",
            )
            self._record_tool_projection_runtime_event(
                outcome="noop",
                reason="non_shrinking_after_envelope",
                tool_name=result.tool_name,
                tool_use_id=result.tool_use_id,
                original_chars=len(raw_snapshot_content),
                projected_chars=len(projected_content),
                reducer=reduction.reducer,
                tool_result_handle=stored_handle,
                arguments=projection_arguments,
                is_error=result.is_error,
                json_guard_applied=json_guard_applied,
            )
            return original_result

        tokens_before = get_approx_tokens(raw_snapshot_content)
        tokens_after = get_approx_tokens(projected_content)
        self.config.metadata["tool_projection_applied"] = True
        self.config.metadata["tool_projection_calls"] = (
            self.config.metadata.get("tool_projection_calls", 0) + 1
        )
        self.config.metadata["tool_projection_tokens_before"] = (
            self.config.metadata.get("tool_projection_tokens_before", 0) + tokens_before
        )
        self.config.metadata["tool_projection_tokens_after"] = (
            self.config.metadata.get("tool_projection_tokens_after", 0) + tokens_after
        )
        self.config.metadata["tool_projection_tokens_saved"] = self.config.metadata.get(
            "tool_projection_tokens_saved", 0
        ) + max(0, tokens_before - tokens_after)

        self._write_turn_call_log(
            "tool_projection_applied",
            tool_use_id=result.tool_use_id,
            name=result.tool_name,
            tool_result_handle=stored_handle,
            original_chars=len(raw_snapshot_content),
            projected_chars=len(projected_content),
        )
        self._record_tool_projection_runtime_event(
            outcome="applied",
            tool_name=result.tool_name,
            tool_use_id=result.tool_use_id,
            original_chars=len(raw_snapshot_content),
            projected_chars=len(projected_content),
            reducer=reduction.reducer,
            tool_result_handle=stored_handle,
            arguments=projection_arguments,
            is_error=result.is_error,
            json_guard_applied=json_guard_applied,
        )
        return ToolResult(
            tool_use_id=result.tool_use_id,
            tool_name=result.tool_name,
            content=projected_content,
            is_error=result.is_error,
            artifacts=list(result.artifacts),
            execution_status=result.execution_status,
            terminates_turn=result.terminates_turn,
            effect_outcome=result.effect_outcome,
            terminal_response_text=result.terminal_response_text,
        )

    def _record_provider_tool_result_projection(
        self,
        result: ToolResult,
        projected_result: ToolResult,
    ) -> None:
        if projected_result.content != result.content:
            self._freeze_provider_tool_result_projection(
                ContentBlockToolResult(
                    tool_use_id=projected_result.tool_use_id,
                    content=projected_result.content,
                    is_error=projected_result.is_error,
                    execution_status=projected_result.execution_status,
                )
            )
            return
        self._provider_tool_result_overrides.pop(result.tool_use_id, None)
        if not _tool_result_content_is_provider_projection(result.content):
            self._provider_tool_result_frozen_full_ids.add(result.tool_use_id)

    def _freeze_provider_tool_result_projection(self, replacement: ContentBlockToolResult) -> None:
        self._provider_tool_result_frozen_full_ids.discard(replacement.tool_use_id)
        self._provider_tool_result_overrides[replacement.tool_use_id] = replacement
        self._provider_tool_result_frozen_overrides.setdefault(
            replacement.tool_use_id,
            ContentBlockToolResult(
                tool_use_id=replacement.tool_use_id,
                content=replacement.content,
                is_error=replacement.is_error,
                execution_status=replacement.execution_status,
            ),
        )

    def _remember_provider_visible_tool_results(self, messages: list[Message]) -> None:
        for message in messages:
            if not isinstance(message.content, list):
                continue
            for block in message.content:
                if not isinstance(block, ContentBlockToolResult):
                    continue
                if block.tool_use_id in self._provider_tool_result_frozen_overrides:
                    continue
                content = block.content if isinstance(block.content, str) else str(block.content)
                if content.startswith("[duplicate_tool_result_elided]\n"):
                    # Historical dedup markers refer to another result; do not
                    # freeze them as self-contained projection evidence.
                    continue
                if _tool_result_content_is_provider_projection(content):
                    self._freeze_provider_tool_result_projection(
                        ContentBlockToolResult(
                            tool_use_id=block.tool_use_id,
                            content=content,
                            is_error=block.is_error,
                            execution_status=block.execution_status,
                        )
                    )
                    continue
                self._provider_tool_result_frozen_full_ids.add(block.tool_use_id)

    async def _project_tool_result_for_delivery(
        self,
        result: ToolResult,
        *,
        tool_call: ToolCall | None = None,
    ) -> ToolResult:
        if _pending_approval_payload(result.content) is not None:
            self._provider_tool_result_overrides.pop(result.tool_use_id, None)
            return result
        projected_result = await self._project_tool_result_for_llm(
            result,
            tool_call=tool_call,
        )
        projected_result.execution_log_handle = result.execution_log_handle
        projected_result.file_snapshot = (
            dict(result.file_snapshot) if result.file_snapshot is not None else None
        )
        if (
            result.execution_log_handle
            and projected_result.content != result.content
            and result.execution_log_handle not in projected_result.content
        ):
            # The projection snapshot contains the tool preview, not the full
            # execution output. Keep the original log address available too.
            projected_result.content += (
                f"\nexecution_log_handle: {result.execution_log_handle}"
            )
        self._record_provider_tool_result_projection(result, projected_result)
        if result.tool_name == "web_search":
            return result
        return projected_result

    def _tool_result_compression_mode(self) -> str:
        mode = self.config.tool_result_compression_mode
        if mode in {"off", "truncate", "summarize"}:
            return mode
        return "truncate" if self.config.tool_result_compression_enabled else "off"

    def _tool_result_over_budget(self, text: str) -> bool:
        budget_tokens = int(
            self.config.context_window_tokens * self.config.tool_result_compression_max_share
        )
        return get_approx_tokens(text) > budget_tokens

    async def _compress_tool_result(self, result: ToolResult) -> ToolResult:
        """Compatibility wrapper for legacy compression callers.

        The current runtime projects tool results with Tokenjuice. This helper
        remains for embedded tests and callers that exercise the older
        compression API directly.
        """
        guarded_content, guarded = _omit_large_json_tool_fields(result.content)
        if guarded:
            result = ToolResult(
                tool_use_id=result.tool_use_id,
                tool_name=result.tool_name,
                content=guarded_content,
                is_error=result.is_error,
                artifacts=list(result.artifacts),
                execution_status=(
                    mark_execution_status_truncated(result.execution_status)
                    if result.execution_status is not None
                    else None
                ),
                terminates_turn=result.terminates_turn,
                effect_outcome=result.effect_outcome,
                terminal_response_text=result.terminal_response_text,
            )
        mode = self._tool_result_compression_mode()
        if mode == "off" or not self._tool_result_over_budget(result.content):
            return result

        budget_tokens = int(
            self.config.context_window_tokens * self.config.tool_result_compression_max_share
        )
        max_preview_chars = max(0, budget_tokens * 4)
        compressed_content = compact_tool_result_content(
            tool_name=result.tool_name,
            content=result.content,
            max_preview_chars=max_preview_chars,
            budget_class=resolve_budget_class(result.tool_name),
            is_error=result.is_error,
        )
        return ToolResult(
            tool_use_id=result.tool_use_id,
            tool_name=result.tool_name,
            content=compressed_content,
            is_error=result.is_error,
            artifacts=list(result.artifacts),
            execution_status=(
                mark_execution_status_truncated(result.execution_status)
                if result.execution_status is not None
                else None
            ),
            terminates_turn=result.terminates_turn,
            effect_outcome=result.effect_outcome,
            terminal_response_text=result.terminal_response_text,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def state(self) -> AgentState:
        return self._state

    def refresh_system_prompt(self, new_prompt: str) -> None:
        """Update system prompt mid-turn (called after compaction to reflect fresh memory)."""
        # Invariant: this mutates `_context.system_prompt`, but
        # `chat_cfg.system` passed to the provider is snapshotted at
        # turn-start (see run_turn below). Refreshes therefore only take
        # effect on subsequent turns — never mid-turn — so memory_save
        # cannot swap the system prompt under an in-flight provider call.
        if self.config.system_prompt is not None:
            self.config.system_prompt = new_prompt
            if self._context is not None:
                self._context.system_prompt = new_prompt
            # cache_breakpoints carry the previous base's
            # text and would mismatch the refreshed prompt on the next
            # provider call (chat_cfg.system would be new_prompt while
            # chat_cfg.cache_breakpoints[0]['text'] still pointed at the
            # pre-compaction base). Re-anchor breakpoints on the new prompt.
            # Callers (TurnRunner compaction-refresh) MUST pass only the
            # cacheable base here — if ``_assemble_prompt`` returns a
            # tuple, the dynamic suffix is dropped before this call so
            # ``new_prompt`` is byte-identical to the next turn's base.
            if self.config.cache_breakpoints:
                self.config.cache_breakpoints = [{"text": new_prompt, "cache": "true"}]

    def clear_history(self) -> None:
        self._history = []
        self._request_image_context = []

    def set_history(self, messages: list[Message]) -> None:
        self._history = list(messages)

    def set_request_image_context(self, messages: list[Message]) -> None:
        """Bind recovered attachments to the next request's protected input.

        These messages are selected from the canonical transcript by the
        runner. They share current-upload budgeting and projection, rather
        than competing with ordinary history for the recent-turn window.
        """

        self._request_image_context = [message.model_copy(deep=True) for message in messages]

    def history_snapshot(self) -> list[Message]:
        """Return a detached history list for read-only session forks."""

        return list(self._history)

    def current_assistant_replay(self) -> dict[str, Any] | None:
        """Snapshot accepted current-turn messages for cancellation persistence."""
        view: Callable[[], tuple[list[Message], int]] | None = getattr(
            self, "_active_replay_view", None
        )
        if view is None:
            return None
        messages, start = view()
        tail = _assistant_replay_tail(messages, start)
        if not tail:
            return None
        return _serialize_assistant_replay(tail)

    def _freeze_current_replay_view(self) -> None:
        """Release the live turn's history cells while keeping its accepted tail."""
        view: Callable[[], tuple[list[Message], int]] | None = getattr(
            self, "_active_replay_view", None
        )
        if view is None:
            return
        messages, start = view()
        tail = _assistant_replay_tail(messages, start)
        self._active_replay_view = (lambda: (tail, 0)) if tail else None

    def prompt_cache_keepalive_candidate(self) -> PromptCacheKeepaliveCandidate | None:
        """Return the last successful call's stable-prefix candidate, if any."""

        return self._prompt_cache_keepalive_candidate

    def set_prompt_cache_keepalive_capture_enabled(self, enabled: bool) -> None:
        """Arm stable-prefix copying for an explicitly enabled session only."""

        self._prompt_cache_keepalive_capture_enabled = bool(enabled)

    def _usage_context_for_turn(self) -> UsageExecutionContext:
        """Return the injected execution identity or a safe direct-Agent fallback."""

        if self._usage_execution_context is not None:
            return self._usage_execution_context
        execution_id = uuid.uuid4().hex
        return UsageExecutionContext(
            execution_id=execution_id,
            agent_run_id=execution_id,
            agent_id=str(
                self.config.tool_result_store_agent_id
                or (self.config.metadata or {}).get("agent_id")
                or ""
            ),
            run_kind="agent",
        )

    async def _usage_call_start(
        self,
        scope: UsageAccountingScope,
    ) -> UsageCallStart | None:
        return await start_usage_call(
            scope,
            provider=str(
                self.config.provider_id or getattr(self.provider, "provider_name", "") or ""
            ),
            model=str(self.config.model_id or ""),
        )

    async def _usage_call_finalize(
        self,
        call: UsageCallStart,
        provider_done: object,
        *,
        normalized_result: UsageCallResult | None = None,
    ) -> None:
        scope = current_usage_accounting_scope()
        sink = scope.sink if scope is not None else self._usage_event_sink
        if sink is None:
            return
        result = normalized_result
        if result is None:
            result = normalize_provider_usage(
                provider_done,
                default_provider=call.provider,
                default_model=call.model,
                completed_at_ms=time.time_ns() // 1_000_000,
            )
        finalize_task = asyncio.create_task(sink.finalize(call, result))
        try:
            await asyncio.shield(finalize_task)
        except asyncio.CancelledError:
            # A provider usage receipt already exists.  Finish its durable
            # write before allowing turn cancellation to unwind.
            with contextlib.suppress(Exception):
                await finalize_task
            raise
        except Exception as exc:  # noqa: BLE001 - sink owns persistence/retry policy
            # The durable started row remains available to gateway recovery.
            # Never discard an already-generated provider response because a
            # terminal ledger update is temporarily unavailable.
            logger.warning(
                "usage_accounting.finalize_failed",
                event_id=call.event_id,
                error=str(exc),
            )

    async def _usage_call_unknown(self, call: UsageCallStart, reason: str) -> None:
        scope = current_usage_accounting_scope()
        sink = scope.sink if scope is not None else self._usage_event_sink
        if sink is None:
            return
        stable_reason = normalize_usage_unknown_reason(reason)
        unknown_task = asyncio.create_task(sink.mark_unknown(call, stable_reason))
        try:
            await asyncio.shield(unknown_task)
        except asyncio.CancelledError:
            with contextlib.suppress(Exception):
                await unknown_task
            raise
        except Exception as exc:  # noqa: BLE001 - preserve the original turn outcome
            logger.warning(
                "usage_accounting.mark_unknown_failed",
                event_id=call.event_id,
                reason=stable_reason,
                error=str(exc),
            )

    async def run_turn(
        self,
        message: str,
        extra_messages: list[Message] | None = None,
        semantic_message: str | None = None,
        *,
        pending_input_provider: PendingInputProvider | None = None,
    ) -> AsyncIterator[AgentEvent]:
        """Run one agent turn, yielding AgentEvents.

        Explicit state machine — no recursion. Tool loop iterates until
        the model finishes, unless config.max_iterations is a positive cap.
        """
        from opensquilla.sandbox.escalation import (
            clear_approval_run_context_deltas_for_tool_context,
            clear_sandbox_approval_denials,
            prune_once_mount_grants,
        )
        self._tool_reliability_states.clear()
        self._compaction_request_context = None
        pending_tool_terminal = (ToolOutcome.FAIL, ToolErrorCode.INTERNAL_ERROR)

        self._prompt_cache_keepalive_candidate = None

        snapshot_context_bindings: list[
            tuple[ToolContext, ToolResultSnapshotWriter | None]
        ] = []
        for snapshot_context in (self._ingress_tool_context, self._tool_context):
            if snapshot_context is not None and not any(
                snapshot_context is bound for bound, _previous in snapshot_context_bindings
            ):
                snapshot_context_bindings.append(
                    (snapshot_context, snapshot_context.tool_result_snapshot_writer)
                )
                snapshot_context.tool_result_snapshot_writer = self._write_tool_body_snapshot
        image_context_bindings: list[
            tuple[ToolContext, Callable[[], tuple[Any, Any] | None] | None]
        ] = []
        for image_context in (self._ingress_tool_context, self._tool_context):
            if image_context is not None and not any(
                image_context is bound for bound, _previous in image_context_bindings
            ):
                image_context_bindings.append((image_context, image_context.image_analysis_target))
                image_context.image_analysis_target = self._image_analysis_target
        try:
            if self._session_key:
                clear_sandbox_approval_denials(self._session_key)
                # Legacy once overlays still expire defensively at the next turn
                # boundary. Generation-bound deltas are revoked for their exact
                # execution in this method's finally block.
                prune_once_mount_grants(self._session_key)
            scope = current_usage_accounting_scope()
            if self._usage_event_sink is not None:
                context = self._usage_context_for_turn()
                if not (
                    scope is not None
                    and scope.sink is self._usage_event_sink
                    and scope.context.execution_id == context.execution_id
                ):
                    scope = UsageAccountingScope(
                        sink=self._usage_event_sink,
                        context=context,
                    )
            with bind_usage_accounting_scope(scope):
                async for event in self._turn_generator(
                    message,
                    [*self._request_image_context, *(extra_messages or [])] or None,
                    semantic_message,
                    pending_input_provider=pending_input_provider,
                ):
                    yield event
        except asyncio.CancelledError:
            pending_tool_terminal = (ToolOutcome.CANCEL, ToolErrorCode.CANCELLED)
            raise
        except GeneratorExit:
            pending_tool_terminal = (ToolOutcome.CANCEL, ToolErrorCode.CANCELLED)
            raise
        except BaseException:
            pending_tool_terminal = (ToolOutcome.FAIL, ToolErrorCode.INTERNAL_ERROR)
            raise
        finally:
            self._flush_pending_tool_reliability(terminal=pending_tool_terminal)
            self._freeze_current_replay_view()
            self._compaction_request_context = None
            self._compaction_failed_this_turn = False
            self._image_analysis_provider_wrapper = None
            for snapshot_context, previous_writer in snapshot_context_bindings:
                snapshot_context.tool_result_snapshot_writer = previous_writer
            for image_context, previous in image_context_bindings:
                image_context.image_analysis_target = previous
            self._request_image_context = []
            self._terminalize_pending_durable_compaction(
                status="cancelled",
                reason="turn_closed_before_compaction_install",
            )
            # Process-local resources are cleared only after the turn
            # generator has persisted/streamed its final tool result, but on
            # every terminal path (including cancellation and provider abort)
            # before this ToolContext can be reused or discarded.
            if self._tool_context is not None:
                # Screenshot bytes are request-scoped evidence.  Drop any
                # attachment left behind by a cancelled/failed dispatch so a
                # reused context cannot retain binary data across turns.
                self._tool_context.tool_result_media.clear()
                callbacks = tuple(self._tool_context.turn_cleanup_callbacks)
                self._tool_context.turn_cleanup_callbacks.clear()
                for callback in callbacks:
                    try:
                        result = callback()
                        if inspect.isawaitable(result):
                            cleanup_task = asyncio.ensure_future(result)
                            cleanup_cancelled = False
                            while not cleanup_task.done():
                                try:
                                    await asyncio.shield(cleanup_task)
                                except asyncio.CancelledError:
                                    cleanup_cancelled = True
                            cleanup_task.result()
                            if cleanup_cancelled:
                                logger.debug("agent.turn_cleanup_completed_after_cancel")
                    except Exception:  # noqa: BLE001 - cleanup must not mask turn outcome
                        logger.warning(
                            "agent.turn_cleanup_failed",
                            exc_info=True,
                        )
            approval_cleanup = asyncio.create_task(
                clear_approval_run_context_deltas_for_tool_context(
                    self._tool_context,
                )
            )
            cleanup_wait_cancelled = False
            while not approval_cleanup.done():
                try:
                    await asyncio.shield(approval_cleanup)
                except asyncio.CancelledError:
                    cleanup_wait_cancelled = True
            approval_cleanup.result()
            if cleanup_wait_cancelled:
                raise asyncio.CancelledError

    async def _turn_generator(
        self,
        message: str,
        extra_messages: list[Message] | None = None,
        semantic_message: str | None = None,
        *,
        pending_input_provider: PendingInputProvider | None = None,
    ) -> AsyncIterator[AgentEvent]:
        """Async generator that drives the state machine."""
        self._active_replay_view = None
        self.config.metadata.pop("reasoning_replay_context_rebuilt", None)
        self._provider_tool_result_overrides = {}
        self._current_turn_message = message
        from opensquilla.skills.install_turn import SkillInstallTurn

        install_turn = SkillInstallTurn(semantic_message or message)
        if self._tool_context is not None:
            self._tool_context.skill_install_turn = install_turn
            install_turn.finalization_allowed = not self._tool_context.goal_context
        usage_scope = current_usage_accounting_scope()
        reasoning_block_index = 0
        reasoning_started_at_ms = 0
        generation_epoch = (
            self._execution_context.generation_epoch if self._execution_context is not None else 0
        )
        last_provider_sequence = -1

        # ------ IDLE → THINKING ------
        yield self._transition(AgentState.THINKING)

        current_turn_image_count = count_projected_image_blocks(extra_messages or [])
        forced_image_rejection = str(
            self.config.metadata.get("image_input_forced_rejection_reason") or ""
        ).strip()
        # Unsupported capability is a request-shaping decision, not a terminal
        # turn error. Keep the image in the canonical turn and project a
        # marker into the physical request below. Unknown deployments remain
        # native so the configured provider can be probed once.
        try:
            provider_identity = provider_metadata(self.provider)
        except Exception:  # noqa: BLE001 - provider identity is advisory here
            provider_identity = None
        provider_is_ensemble = (
            str(getattr(provider_identity, "provider_name", "") or "")
            .strip()
            .casefold()
            == "ensemble"
            or str(getattr(provider_identity, "provider_kind", "") or "")
            .strip()
            .casefold()
            == "ensemble"
        )
        selector_projects_images = (
            getattr(self.provider, "projects_image_input_per_leg", False) is True
        )
        selector_image_provider: Any = self.provider if selector_projects_images else None
        image_projection_forced = bool(
            forced_image_rejection
            or self.config.metadata.get("image_input_projection_required") is True
        )
        image_projection_forced_deployment = (
            selector_image_provider.active_deployment_config()
            if selector_projects_images
            else None
        )
        image_projection_marker_state: ImageMarkerState = ImageMarkerState.NOT_ANALYZED
        if (
            image_projection_forced
            or self.config.model_vision_support == "unsupported"
            or provider_is_ensemble
        ):
            image_input_reason = (
                "ensemble_text_only"
                if provider_is_ensemble and not forced_image_rejection
                else forced_image_rejection or "model_vision_unsupported"
            )
            self.config.metadata["image_input_mode"] = ImageProjectionMode.MARKER.value
            self.config.metadata["image_input_reason"] = image_input_reason
            self.config.metadata["image_input_count"] = current_turn_image_count
            self.config.metadata["image_input_stage"] = "primary"
            self._write_turn_call_log(
                "image_input_preflight",
                action="project",
                reason=image_input_reason,
                model=self.config.model_id or "",
                image_count=current_turn_image_count,
            )

        # Use the system prompt from config (wired by gateway via identity.prompt)
        if self._context is None:
            self._context = ContextAssembly(
                system_prompt=self.config.system_prompt or "",
                workspace_dir=self.config.workspace_dir,
            )

        thinking_prompt = semantic_message if semantic_message is not None else message
        thinking_enabled, thinking_budget = self.config.resolve_thinking(prompt=thinking_prompt)

        # Preprocess history for the provider request view. This does not
        # mutate persisted transcript rows or tool result content.
        # Preserve source reasoning and opaque continuation state in canonical
        # history. The target provider owns request-specific replay projection.
        preserve_reasoning_content = True
        loaded_history = list(self._history)
        self._write_context_stage("session:loaded", loaded_history)
        sanitized_history, sanitize_result = sanitize_session_messages(loaded_history)
        verification_history = limit_turns(
            sanitized_history,
            self.config.max_history_turns,
        )
        recoverable_references = await asyncio.to_thread(
            self._verified_tool_result_references,
            verification_history,
        )
        sanitized_history, historical_projection_result = project_historical_tool_payloads(
            sanitized_history,
            preserve_reasoning_content=preserve_reasoning_content,
            recoverable_references=recoverable_references,
        )
        sanitized_history = repair_tool_pairing(sanitized_history)
        sanitized_history = drop_reasoning(
            sanitized_history,
            preserve_tool_call_reasoning=thinking_enabled,
            preserve_reasoning_content=preserve_reasoning_content,
        )
        # Preserve the sanitized-but-still-image-bearing history separately
        # from the physical text-model view.  The marker projection below is
        # request-local; it must not become the Agent's canonical in-memory
        # history and make a later vision-capable turn unable to recover the
        # original attachment.
        canonical_sanitized_history = list(sanitized_history)
        sanitized_history = _strip_historical_image_blocks(
            sanitized_history,
            preserve_images=self.config.preserve_historical_images,
        )
        self._write_context_stage(
            "session:sanitized",
            sanitized_history,
            sanitize=sanitize_result,
            historical_projection=historical_projection_result.__dict__,
        )
        history = limit_turns(sanitized_history, self.config.max_history_turns)
        history = repair_tool_pairing(history)
        initial_provider_history = tuple(history)
        canonical_history = repair_tool_pairing(
            limit_turns(
                canonical_sanitized_history,
                self.config.max_history_turns,
            )
        )
        self._write_context_stage(
            "session:limited",
            history,
            removed_messages=max(len(sanitized_history) - len(history), 0),
        )

        self._current_request_execution = {}
        # Build initial message list
        turn_messages: list[Message] = list(history)
        # Count-aware recovery may summarize only content before this boundary.
        # Skills context, multimodal inputs, and the active user request all
        # belong to the protected current turn.
        current_turn_start_index = len(turn_messages)
        # Capture the cells, not a particular list: compaction can replace the
        # canonical list and its protected boundary inside a provider retry.
        self._active_replay_view = lambda: (turn_messages, current_turn_start_index)
        # A one-turn-lag prefix is intentional: every message in this slice was
        # already provider input before this turn.  The newly generated
        # assistant response was not, so including it would claim a cache
        # identity the provider has never seen.
        keepalive_stable_history = (
            tuple(
                message.model_copy(deep=True)
                for message in turn_messages[:current_turn_start_index]
            )
            if self._prompt_cache_keepalive_capture_enabled
            else ()
        )
        message_count_request_view: _MessageCountRequestView | None = None
        # Insert this turn's skills context BEFORE the user content so it
        # joins turn_messages permanently (persists into self._history at
        # turn end). Re-inserting a fresh skills_ctx into request_messages
        # every turn — the previous design — broke the KV-cache prefix:
        # past skills_ctx vanished while a new one slid in at a moving
        # position, so providers couldn't cache the conversation prefix.
        # Now each turn's skills list lands in history once and stays there;
        # only the runtime context (timestamp) remains transient.
        skills_context_message = self._skills_context_message()
        if skills_context_message is not None:
            turn_messages.append(skills_context_message)
        # Keep persisted history and persisted skills as the provider-visible
        # prefix. Request-scoped context can change every turn, so keep it near
        # the current turn instead of letting it invalidate implicit prefix
        # caches from messages[0].
        request_context_insert_index = len(turn_messages)
        runtime_context_insert_index = len(turn_messages)
        if extra_messages:
            turn_messages.extend(extra_messages)
        # Only append text message if non-empty (multimodal may use extra_messages instead)
        if message:
            if not extra_messages:
                runtime_context_insert_index = len(turn_messages)
            turn_messages.append(Message(role="user", content=message))
        self._write_context_stage("prompt:before", turn_messages)
        self._write_context_stage(
            "prompt:images",
            turn_messages,
            image_blocks=self._count_image_blocks(turn_messages),
        )
        runtime_context_message = (
            self._preflight_runtime_context_message
            or self._runtime_context_message(self._runtime_context_block())
        )
        self._preflight_runtime_context_message = None
        runtime_context = (
            runtime_context_message.content
            if isinstance(runtime_context_message.content, str)
            else self._runtime_context_block()
        )
        request_context_message = self._current_request_context_message()
        runtime_context_hash = hashlib.sha256(runtime_context.encode("utf-8")).hexdigest()[:16]

        chat_cfg = self._provider_admission_chat_config(
            thinking_prompt,
            context_window_tokens=self.config.context_window_tokens,
            max_output_tokens=self.config.max_tokens,
        )
        self._compaction_request_context = self.build_compaction_request_context(
            thinking_prompt
        )
        from opensquilla.engine.model_policy_recovery import (
            ModelPolicyRecovery,
            effective_write_count,
            validation_failure,
        )

        model_policy_recovery = ModelPolicyRecovery(
            self.config,
            coordinate_retries=(
                getattr(self.provider, "coordinates_physical_retries", False) is True
            ),
        )
        pending_model_quality_retry: str | None = None

        async def _try_model_quality_retry(
            reason: str, messages: list[Message], tools: list[ToolDefinition] | None,
        ) -> bool:
            nonlocal chat_cfg, thinking_enabled, thinking_budget
            updates = await model_policy_recovery.prepare(
                self.provider, reason, messages, chat_config=chat_cfg, tools=tools,
            )
            if updates is None:
                return False
            # Callback has preflighted and durably committed the effective tier.
            # Keep this turn's messages and provider wrapper across the handoff.
            for name, value in updates.items():
                setattr(self.config, name, value)
            thinking_enabled, thinking_budget = self.config.resolve_thinking(prompt=thinking_prompt)
            chat_cfg = self._provider_admission_chat_config(
                thinking_prompt,
                context_window_tokens=self.config.context_window_tokens,
                max_output_tokens=self.config.max_tokens,
            )
            self._compaction_request_context = self.build_compaction_request_context(
                thinking_prompt
            )
            self._write_turn_call_log(
                "model_policy_quality_retry", action="apply", reason=reason,
                model=self.config.model_id, provider=self.config.provider_id,
                budget=model_policy_recovery.budget, used=model_policy_recovery.used,
            )
            return True

        _log = structlog.get_logger("opensquilla.engine.agent")

        def _positive_float(value: Any) -> float | None:
            try:
                parsed = float(value)
            except (TypeError, ValueError):
                return None
            return parsed if parsed > 0 else None

        iterations = 0
        tool_images_pending_admission = False
        overflow_retries = 0
        completed_tool_progress: set[str] = set()
        last_overflow_recovery_progress: frozenset[str] | None = None
        overflow_recovery_views: set[bytes] = set()
        # Keep lifetime usage separate from the live context-window gauge.
        # Compaction shrinks what the model sees next; it must not erase the
        # turn's already-spent provider tokens from the final DoneEvent.
        total_input_tokens = 0
        total_output_tokens = 0
        total_reasoning_tokens = 0
        total_cached_tokens = 0
        total_cache_write_tokens = 0
        total_billed_cost = 0.0
        total_provider_billed_entries = 0
        total_unbilled_entries = 0
        total_missing_cost_entries = 0
        turn_has_error_usage_receipt = False
        # Estimate-backed accumulator for max_turn_cost_usd: billed cost when a
        # call reported one, otherwise the layered-resolver estimate — unlike
        # total_billed_cost, this never sits at 0.0 for a cost-blind provider.
        # Computed once so the (potentially network-blocking) price resolver is
        # only ever touched when the gate is actually enabled.
        turn_cost_budget_enabled = (
            _positive_float(getattr(self.config, "max_turn_cost_usd", 0.0)) is not None
        )
        total_cost_usd_accum = 0.0
        total_cost_usd_accum_has_billed = False
        # Tracks whether any component of total_cost_usd_accum came from the
        # estimator (as opposed to a provider-reported billed cost), so the
        # gate's error message can report "billed" / "estimated" / "mixed".
        total_cost_usd_accum_has_estimate = False

        def _accumulate_turn_cost(
            event: object,
            *,
            default_provider: str,
            default_model: str,
        ) -> None:
            nonlocal total_cost_usd_accum
            nonlocal total_cost_usd_accum_has_billed
            nonlocal total_cost_usd_accum_has_estimate

            if not turn_cost_budget_enabled:
                return
            budget_usage = normalize_provider_usage(
                event,
                default_provider=default_provider,
                default_model=default_model,
                completed_at_ms=0,
                allow_heuristic_estimates=True,
            )
            total_cost_usd_accum += (
                budget_usage.billed_cost_nanos + budget_usage.estimated_cost_nanos
            ) / 1_000_000_000
            total_cost_usd_accum_has_billed |= budget_usage.cost_source in {
                "provider_billed",
                "mixed",
            }
            total_cost_usd_accum_has_estimate |= budget_usage.cost_source in {
                "opensquilla_estimate",
                "mixed",
            }

        usage_turn_baseline = (
            self._usage_tracker.session_checkpoint(self._session_key)
            if self._usage_tracker and self._session_key
            else None
        )
        turn_llm_calls = 0
        turn_tool_errors = 0
        tool_argument_corrections = 0
        provider_usage_delta = ProviderUsageDelta()
        tool_failure_recovery = ToolFailureRecovery()
        tool_failure_finalization_pending = False
        # Whole-turn replay is safe only while no provider admission has
        # completed and no tool execution has crossed an external-effect
        # boundary. The usage call index supplies the durable half of this
        # proof; this flag supplies the live turn half.
        turn_irreversible_effect_started = False
        # Image capability recovery has a stricter whole-turn boundary than
        # ordinary provider retry accounting: once any model output becomes
        # visible or any tool starts executing, replaying the image request
        # (or replacing it with a marker request) could duplicate observable
        # work.  Keep this latch across provider iterations and attempts.
        turn_image_retry_barrier_crossed = False
        # A durable inline candidate is installed only after the rebuilt
        # request crosses the provider adapter's final admission boundary.
        self._pending_durable_compaction_event = None
        self._pending_durable_compaction_source = None

        async def _review_inflight_sandbox_request(
            payload: dict[str, object],
        ) -> RuleAssessment | None:
            return await _review_pending_elevation_if_configured(
                dict(payload),
                transcript=turn_messages,
                runtime_events_path=self.config.runtime_events_path,
            )

        if self._tool_context is not None:
            self._tool_context.on_sandbox_auto_review = _review_inflight_sandbox_request
        last_actual_model = ""
        last_actual_provider = ""
        turn_model_usage_breakdown: list[dict[str, Any]] = []
        last_ensemble_trace: dict[str, Any] | None = None
        turn_ensemble_request_count = 0
        ensemble_continuation_request_count: int | None = None
        ensemble_continuation_provider: object | None = None

        def _merge_ensemble_request_count(
            trace: dict[str, Any],
            continuation_baseline: int | None,
        ) -> int:
            nonlocal last_ensemble_trace, turn_ensemble_request_count

            last_ensemble_trace = dict(trace)
            reported_count = _usage_int(trace.get("llm_request_count") or 0)
            if continuation_baseline is None:
                turn_ensemble_request_count += reported_count
            else:
                turn_ensemble_request_count += max(
                    0,
                    reported_count - continuation_baseline,
                )
            return reported_count

        terminal_error: ErrorEvent | None = None
        active_tool_previews: dict[str, ToolInputPreviewEvent] = {}

        def discard_tool_previews() -> list[ToolInputPreviewEvent]:
            previews = [
                replace(event, state="discarded", revision=event.revision + 1, content="")
                for event in active_tool_previews.values()
            ]
            active_tool_previews.clear()
            return previews

        terminal_generation_reset_event: AnswerGenerationResetEvent | None = None
        final_text_parts: list[str] = []
        applied_model_call_boundaries: list[dict[str, Any]] = []
        router_model_call_id = ""
        router_iteration = 0
        final_reasoning_parts: list[str] = []
        replay_boundary_notified = False
        max_iterations_finalization_attempted = False
        max_iterations_finalization_pending = False
        max_iterations_finalization_message: Message | None = None
        reasoning_only_act_now_message: Message | None = None
        post_tool_empty_recovery_attempted = False
        reasoning_prefill_recovery_attempted = False
        runtime_recovery_scaffolding_pending = False
        # Bound protocol recovery across the logical turn, not just one
        # provider iteration.  A successful tool round must not reset this
        # guard and turn a repeated malformed stream into an unbounded loop.
        protocol_recovery_used = False
        runtime_recovery_mode: RuntimeRecoveryMode = getattr(
            self.config, "runtime_recovery_mode", "log"
        )
        runtime_diagnostics = (
            RuntimeDiagnosticsObserver(
                session_key=self._session_key,
                agent_id=(
                    self.config.tool_result_store_agent_id or self.config.metadata.get("agent_id")
                ),
            )
            if self.config.runtime_events_path or runtime_recovery_mode == "warn_model"
            else None
        )
        _fallback = FallbackPolicy(
            max_retries=self.config.max_provider_retries,
            base_backoff_ms=self.config.retry_base_backoff_ms,
            max_backoff_ms=self.config.retry_max_backoff_ms,
        )

        # The loop owns the total task deadline and per-tool deadlines.
        # Provider adapters own transport inactivity limits.
        _loop = asyncio.get_running_loop()
        _total_deadline = _loop.time() + self.config.timeout if self.config.timeout > 0 else None
        _parent_deadline = getattr(self._execution_context, "deadline", None)
        if _parent_deadline is not None:
            _total_deadline = min(
                _total_deadline if _total_deadline is not None else _parent_deadline,
                _parent_deadline,
            )
        configured_capabilities = self.config.model_capabilities
        tools_supported = bool(
            configured_capabilities is None
            or getattr(configured_capabilities, "supports_tools", None) is not False
        )
        provider_tool_definitions = self.tool_definitions or None
        if not tools_supported:
            provider_tool_definitions = None

        def _turn_budget_error() -> ErrorEvent | None:
            max_llm_calls = self._positive_int(getattr(self.config, "max_turn_llm_calls", 0))
            if max_llm_calls is not None and turn_llm_calls > max_llm_calls:
                return ErrorEvent(
                    message=(
                        f"Turn stopped after {turn_llm_calls} LLM calls "
                        f"(max_turn_llm_calls={max_llm_calls})."
                    ),
                    code="turn_llm_call_budget_exceeded",
                )
            max_input = self._positive_int(getattr(self.config, "max_turn_input_tokens", 0))
            if max_input is not None and total_input_tokens > max_input:
                return ErrorEvent(
                    message=(
                        f"Turn stopped after {total_input_tokens} input tokens "
                        f"(max_turn_input_tokens={max_input})."
                    ),
                    code="turn_input_token_budget_exceeded",
                )
            max_output = self._positive_int(getattr(self.config, "max_turn_output_tokens", 0))
            if max_output is not None and total_output_tokens > max_output:
                return ErrorEvent(
                    message=(
                        f"Turn stopped after {total_output_tokens} output tokens "
                        f"(max_turn_output_tokens={max_output})."
                    ),
                    code="turn_output_token_budget_exceeded",
                )
            max_cost = _positive_float(getattr(self.config, "max_turn_billed_cost_usd", 0.0))
            max_total = _positive_float(getattr(self.config, "max_turn_cost_usd", 0.0))
            billed = total_billed_cost
            spent = total_cost_usd_accum
            has_billed = total_cost_usd_accum_has_billed
            has_estimate = total_cost_usd_accum_has_estimate
            if max_cost is not None or max_total is not None:
                for child in self.subagent_manager.peek_completed_usage():
                    billed += child.billed_cost
                    spent += child.cost_usd
                    child_billed, child_estimated, _ = _cost_component_flags(
                        cost_source=child.cost_source,
                        cost_usd=child.cost_usd,
                        billed_cost=child.billed_cost,
                        missing_cost_entries=child.missing_cost_entries,
                    )
                    has_billed |= child_billed
                    has_estimate |= child_estimated
            # Match the ledger's nanodollar precision. Adding child costs in
            # floats can otherwise make an exact cap look exceeded.
            if max_cost is not None and round(billed, 9) > max_cost:
                return ErrorEvent(
                    message=(
                        f"Turn stopped after ${billed:.6f} billed cost "
                        f"(max_turn_billed_cost_usd=${max_cost:.6f})."
                    ),
                    code="turn_billed_cost_budget_exceeded",
                )
            if max_total is not None and round(spent, 9) > max_total:
                if has_billed and has_estimate:
                    cost_basis = "mixed"
                elif has_estimate:
                    cost_basis = "estimated"
                else:
                    cost_basis = "billed"
                return ErrorEvent(
                    message=(
                        f"Turn stopped after ${spent:.6f} "
                        f"({cost_basis} cost basis; "
                        f"max_turn_cost_usd=${max_total:.6f})."
                    ),
                    code="turn_cost_budget_exceeded",
                )
            max_tool_errors = self._positive_int(getattr(self.config, "max_turn_tool_errors", 0))
            if max_tool_errors is not None and turn_tool_errors >= max_tool_errors:
                return ErrorEvent(
                    message=(
                        f"Turn stopped after {turn_tool_errors} tool errors "
                        f"(max_turn_tool_errors={max_tool_errors})."
                    ),
                    code="turn_tool_error_budget_exceeded",
                )
            return None

        def _turn_llm_call_budget_error(next_call_number: int) -> ErrorEvent | None:
            max_llm_calls = self._positive_int(getattr(self.config, "max_turn_llm_calls", 0))
            if max_llm_calls is None or next_call_number <= max_llm_calls:
                return None
            return ErrorEvent(
                message=(
                    f"Turn stopped before LLM call {next_call_number} "
                    f"(max_turn_llm_calls={max_llm_calls})."
                ),
                code="turn_llm_call_budget_exceeded",
            )

        agent = self

        class _ImageAnalysisProvider:
            """Charge one auxiliary request to this turn's existing budget."""

            def __init__(self, physical_provider: Any) -> None:
                self.physical_provider = physical_provider
                self.admitted = False

            def __getattr__(self, name: str) -> Any:
                return getattr(self.physical_provider, name)

            def _admit_auxiliary_request(self) -> None:
                nonlocal turn_llm_calls
                if image_projection_forced and (
                    not selector_projects_images
                    or selector_image_provider.active_deployment_config()
                    == image_projection_forced_deployment
                ):
                    raise RuntimeError("image_capability_rejected")
                error = _turn_budget_error() or _turn_llm_call_budget_error(turn_llm_calls + 1)
                if error is not None:
                    raise RuntimeError(error.code)
                # No await between checking and reserving: parallel tools
                # share the same call counter, just like primary requests.
                turn_llm_calls += 1
                self.admitted = True

            async def chat(self, messages: Any, config: Any) -> AsyncIterator[Any]:
                nonlocal total_input_tokens, total_output_tokens, total_reasoning_tokens
                nonlocal total_cached_tokens, total_cache_write_tokens, total_billed_cost
                nonlocal total_provider_billed_entries, total_unbilled_entries
                nonlocal total_missing_cost_entries, turn_has_error_usage_receipt
                nonlocal image_projection_forced, image_projection_forced_deployment
                nonlocal image_projection_marker_state
                if not self.admitted:
                    self._admit_auxiliary_request()
                metadata = provider_metadata(self.physical_provider)
                provider_id = metadata.provider_id or metadata.provider_name
                receipt_seen = False
                stream = self.physical_provider.chat(messages=messages, config=config)
                try:
                    async for event in stream:
                        if isinstance(event, ProviderErrorEvent) and classify_image_failure(
                            event, provider_name=metadata.provider_name,
                        ).is_unsupported:
                            image_projection_forced = True
                            image_projection_marker_state = ImageMarkerState.ANALYSIS_FAILED
                            image_projection_forced_deployment = (
                                selector_image_provider.active_deployment_config()
                                if selector_projects_images else None
                            )
                        if not receipt_seen and (
                            isinstance(event, ProviderDoneEvent)
                            or isinstance(event, ProviderErrorEvent)
                            and has_known_provider_usage_receipt(event)
                        ):
                            receipt_seen = True
                            usage = normalize_provider_usage(
                                event, default_provider=provider_id, default_model=metadata.model,
                                completed_at_ms=0, resolve_estimates=False,
                            )
                            total_input_tokens += usage.input_tokens
                            total_output_tokens += usage.output_tokens
                            total_reasoning_tokens += usage.reasoning_tokens
                            total_cached_tokens += usage.cache_read_tokens
                            total_cache_write_tokens += usage.cache_write_tokens
                            total_billed_cost += usage.billed_cost_nanos / 1_000_000_000
                            total_missing_cost_entries += usage.missing_usage_entries
                            turn_has_error_usage_receipt |= isinstance(event, ProviderErrorEvent)
                            turn_model_usage_breakdown.extend(
                                _normalized_usage_breakdown_rows(event, usage)
                            )
                            for item in usage.items:
                                total_provider_billed_entries += int(
                                    item.cost_source in {"provider_billed", "mixed"}
                                )
                                total_unbilled_entries += int(item.cost_source != "provider_billed")
                                if agent._usage_tracker and agent._session_key:
                                    agent._usage_tracker.add(
                                        agent._session_key, input_tokens=item.input_tokens,
                                        output_tokens=item.output_tokens, model_id=item.model,
                                        cache_read_tokens=item.cache_read_tokens,
                                        cache_write_tokens=item.cache_write_tokens,
                                        billed_cost=item.billed_cost_nanos / 1_000_000_000,
                                        provider=item.provider, cost_source=item.cost_source,
                                    )
                            _accumulate_turn_cost(
                                event, default_provider=provider_id, default_model=metadata.model,
                            )
                        yield event
                finally:
                    close = getattr(stream, "aclose", None)
                    if callable(close):
                        await close()

        self._image_analysis_provider_wrapper = _ImageAnalysisProvider

        pending_input_batch_staged = False
        staged_pending_input_message: Message | None = None
        staged_claimed_goal_context: dict[str, Any] | None = None

        def _continuation_capabilities() -> tuple[int, bool, bool, str] | None:
            """Resolve capabilities for the physical leg that just completed."""

            route_plan = self.config.metadata.get("route_plan")
            if not isinstance(route_plan, Mapping):
                capabilities = self.config.model_capabilities
                return (
                    max(0, int(self.config.context_window_tokens or 0)),
                    (
                        getattr(capabilities, "supports_tools", None) is not False
                        if capabilities is not None
                        else True
                    ),
                    bool(
                        getattr(capabilities, "supports_vision", False)
                        if capabilities is not None
                        else False
                    ),
                    "configured_model",
                )

            actual_provider = str(last_actual_provider or "").strip()
            actual_model = str(last_actual_model or "").strip()

            def _matches_leg(candidate: Mapping[str, Any]) -> bool:
                return (
                    bool(actual_provider)
                    and bool(actual_model)
                    and str(candidate.get("provider") or "").strip() == actual_provider
                    and str(candidate.get("model") or "").strip() == actual_model
                )

            selected_leg: Mapping[str, Any] | None = None
            leg_kind = ""
            if _matches_leg(route_plan):
                selected_leg = route_plan
                leg_kind = "primary"
            else:
                fallback_chain = route_plan.get("fallback_chain")
                if isinstance(fallback_chain, list):
                    selected_leg = next(
                        (
                            candidate
                            for candidate in fallback_chain
                            if isinstance(candidate, Mapping) and _matches_leg(candidate)
                        ),
                        None,
                    )
                if selected_leg is not None:
                    leg_kind = "fallback"
            if selected_leg is None:
                return None

            capabilities = selected_leg.get("capabilities")
            if not isinstance(capabilities, Mapping):
                return None
            try:
                context_window = max(0, int(capabilities.get("context_window") or 0))
            except (TypeError, ValueError):
                context_window = 0
            return (
                context_window,
                # Capability discovery is advisory.  Unknown/unverified
                # candidates must retain the tool surface; only an explicit
                # ``False`` is a safe reason to steer a continuation away
                # from tools.
                capabilities.get("supports_tools") is not False,
                capabilities.get("supports_vision") is True,
                leg_kind,
            )

        def _continuation_request_fits(
            pending_message: Message,
        ) -> bool:
            capability_snapshot = _continuation_capabilities()
            if capability_snapshot is None:
                self._write_turn_call_log(
                    "same_turn_steer_admission",
                    action="defer_to_follow_up",
                    reason="unknown_execution_leg",
                    provider=last_actual_provider,
                    model=last_actual_model,
                )
                return False
            context_window, supports_tools, supports_vision, leg_kind = capability_snapshot
            if context_window <= 0:
                self._write_turn_call_log(
                    "same_turn_steer_admission",
                    action="defer_to_follow_up",
                    reason="unknown_context_window",
                    execution_leg=leg_kind,
                )
                return False
            if provider_tool_definitions and not supports_tools:
                self._write_turn_call_log(
                    "same_turn_steer_admission",
                    action="defer_to_follow_up",
                    reason="tools_unsupported",
                    execution_leg=leg_kind,
                )
                return False
            # Image capability never blocks a same-turn continuation.  The
            # next physical request is independently projected: supported
            # deployments receive the canonical image, unknown deployments
            # receive one probe, and text-only deployments receive a marker.
            del supports_vision

            if message_count_request_view is not None:
                base_messages = message_count_request_view.materialize(turn_messages)
                request_context_index = message_count_request_view.request_context_insert_index
                runtime_context_index = message_count_request_view.runtime_context_insert_index
            else:
                base_messages = turn_messages
                request_context_index = request_context_insert_index
                runtime_context_index = runtime_context_insert_index
            prospective_request = self._provider_request_messages_for_count_projection(
                [*base_messages, pending_message],
                request_context_message=request_context_message,
                request_context_insert_index=request_context_index,
                runtime_context_message=runtime_context_message,
                runtime_context_insert_index=runtime_context_index,
            )
            estimated_tokens = self._estimate_live_request_tokens(
                prospective_request,
                tools=provider_tool_definitions,
                config=chat_cfg,
            )
            threshold = max(
                1,
                int(context_window * self.config.context_overflow_threshold),
            )
            if estimated_tokens > threshold:
                self._write_turn_call_log(
                    "same_turn_steer_admission",
                    action="defer_to_follow_up",
                    reason="context_window_threshold",
                    execution_leg=leg_kind,
                    estimated_tokens=estimated_tokens,
                    threshold_tokens=threshold,
                    context_window_tokens=context_window,
                )
                return False
            return True

        async def _claim_pending_inputs_for_next_call() -> bool:
            """Claim one FIFO steer batch when another model call has headroom."""

            nonlocal pending_input_batch_staged
            nonlocal staged_pending_input_message
            nonlocal staged_claimed_goal_context
            if pending_input_provider is None or pending_input_batch_staged:
                return False
            if _turn_budget_error() is not None:
                return False
            if _turn_llm_call_budget_error(turn_llm_calls + 1) is not None:
                return False
            if _total_deadline is not None and _loop.time() >= _total_deadline:
                return False
            if self.config.max_iterations > 0 and iterations >= self.config.max_iterations:
                return False
            peek_pending = getattr(pending_input_provider, "peek_pending", None)
            if not callable(peek_pending):
                return False
            pending_preview = peek_pending()
            if not pending_preview:
                return False
            pending_message = Message(
                role="user",
                content=[ContentBlockText(text=pending_input) for pending_input in pending_preview],
            )
            if not _continuation_request_fits(pending_message):
                return False
            claim_pending = getattr(pending_input_provider, "claim_pending", None)
            if callable(claim_pending):
                prepared_claim = claim_pending()
                if inspect.isawaitable(prepared_claim):
                    prepared_claim = await prepared_claim
                pending_inputs = list(getattr(prepared_claim, "texts", ()) or ())
                claimed_goal_context = getattr(prepared_claim, "goal_context", None)
            else:
                pending_inputs = pending_input_provider.drain_pending()
                claimed_goal_context = None
            goal_context_accepted = claimed_goal_context is None
            if isinstance(claimed_goal_context, Mapping):
                from opensquilla.session.goals import GoalTurnContext

                current_goal_context = GoalTurnContext.from_task_detail(
                    getattr(self._tool_context, "goal_context", None)
                )
                next_goal_context = GoalTurnContext.from_task_detail(claimed_goal_context)
                if (
                    self._tool_context is not None
                    and current_goal_context is not None
                    and next_goal_context is not None
                    and next_goal_context.session_id == current_goal_context.session_id
                    and next_goal_context.epoch == current_goal_context.epoch
                    and next_goal_context.goal_id == current_goal_context.goal_id
                    and next_goal_context.task_id == current_goal_context.task_id
                    and next_goal_context.objective_revision
                    >= current_goal_context.objective_revision
                ):
                    staged_claimed_goal_context = dict(claimed_goal_context)
                    goal_context_accepted = True
            if claimed_goal_context is not None and not goal_context_accepted:
                # The internal Goal control is always the first claimed text.
                # Drop it fail-closed if the Agent's own immutable task
                # identity cannot adopt the validated durable context.
                pending_inputs = pending_inputs[1:]
                reject_goal_context = getattr(
                    pending_input_provider,
                    "reject_claimed_goal_context",
                    None,
                )
                if callable(reject_goal_context):
                    rejected = reject_goal_context()
                    if inspect.isawaitable(rejected):
                        _ = await rejected
            if not pending_inputs:
                return False
            staged_pending_input_message = Message(
                role="user",
                content=[ContentBlockText(text=pending_input) for pending_input in pending_inputs],
            )
            turn_messages.append(staged_pending_input_message)
            pending_input_batch_staged = True
            install_turn.accept_user_input()
            return True

        async def _mark_staged_pending_inputs_applied(
            *,
            iteration: int,
            model_call_id: str,
        ) -> None:
            """Acknowledge a claimed batch only after its provider call starts."""

            nonlocal pending_input_batch_staged
            nonlocal staged_pending_input_message
            nonlocal staged_claimed_goal_context
            if not pending_input_batch_staged or pending_input_provider is None:
                return
            mark_applied = getattr(pending_input_provider, "mark_applied", None)
            if callable(mark_applied):
                result = mark_applied(
                    iteration=iteration,
                    model_call_id=model_call_id,
                )
                if inspect.isawaitable(result):
                    await result
            take_applied_goal_context = getattr(
                pending_input_provider,
                "take_applied_goal_context",
                None,
            )
            applied_goal_context = (
                take_applied_goal_context() if callable(take_applied_goal_context) else None
            )
            if staged_claimed_goal_context is not None and isinstance(
                applied_goal_context, Mapping
            ):
                from opensquilla.session.goals import GoalTurnContext

                staged_context = GoalTurnContext.from_task_detail(staged_claimed_goal_context)
                applied_context = GoalTurnContext.from_task_detail(applied_goal_context)
                current_context = GoalTurnContext.from_task_detail(
                    getattr(self._tool_context, "goal_context", None)
                )
                if (
                    self._tool_context is not None
                    and staged_context is not None
                    and applied_context == staged_context
                    and current_context is not None
                    and applied_context.session_id == current_context.session_id
                    and applied_context.epoch == current_context.epoch
                    and applied_context.goal_id == current_context.goal_id
                    and applied_context.task_id == current_context.task_id
                    and applied_context.objective_revision >= current_context.objective_revision
                ):
                    self._tool_context.goal_context = dict(applied_goal_context)
            applied_model_call_boundaries.append(
                {
                    "model_call_id": model_call_id,
                    "iteration": iteration,
                    # Python string length is a Unicode-codepoint count. The
                    # WebUI mirrors it with Array.from(text), avoiding UTF-16
                    # offsets that would split astral characters.
                    "start_codepoint": len("".join(final_text_parts)),
                }
            )
            pending_input_batch_staged = False
            staged_pending_input_message = None
            staged_claimed_goal_context = None

        try:
            while True:
                if (
                    self.config.max_iterations > 0
                    and iterations >= self.config.max_iterations
                    and not tool_failure_finalization_pending
                ):
                    max_iterations_source = str(
                        self.config.metadata.get("agent_max_iterations_source", "agent_config")
                    )
                    if max_iterations_source == "session config":
                        max_iterations_guidance = (
                            "Set session agent_max_iterations=0 for unlimited tasks."
                        )
                    elif max_iterations_source == "gateway config":
                        max_iterations_guidance = (
                            "Set gateway agent_max_iterations=0 for unlimited tasks."
                        )
                    elif max_iterations_source.startswith("env "):
                        max_iterations_guidance = (
                            "Set OPENSQUILLA_AGENT_MAX_ITERATIONS=0 for unlimited tasks."
                        )
                    elif max_iterations_source == "explicit argument":
                        max_iterations_guidance = (
                            "Pass --max-iterations 0 or max_iterations=0 for unlimited tasks."
                        )
                    else:
                        max_iterations_guidance = (
                            "Set AgentConfig.max_iterations=0 for unlimited tasks."
                        )
                    if not max_iterations_finalization_attempted:
                        max_iterations_finalization_attempted = True
                        max_iterations_finalization_pending = True
                        max_iterations_finalization_message = Message(
                            role="user",
                            content=(
                                "The configured iteration limit has been reached. "
                                "Do not call tools. Provide the best concise final "
                                "answer from the work completed so far."
                            ),
                        )
                        self._write_turn_call_log(
                            "turn_policy_decision",
                            action="finalize_partial",
                            reason="max_iterations",
                            code="max_iterations",
                            iteration=iterations,
                            max_iterations=self.config.max_iterations,
                            max_iterations_source=max_iterations_source,
                        )
                    else:
                        self._write_turn_call_log(
                            "turn_policy_decision",
                            action="partial",
                            reason="max_iterations",
                            code="max_iterations",
                            iteration=iterations,
                            max_iterations=self.config.max_iterations,
                            max_iterations_source=max_iterations_source,
                        )
                        terminal_error = ErrorEvent(
                            message=(
                                f"Reached max_iterations={self.config.max_iterations} "
                                f"from {max_iterations_source} after a finalization attempt. "
                                f"{max_iterations_guidance}"
                            ),
                            code="max_iterations",
                        )
                        yield terminal_error
                        break

                # Check total turn deadline (if configured)
                if _total_deadline is not None and _loop.time() > _total_deadline:
                    raise TimeoutError(f"Agent total timeout after {self.config.timeout}s")

                iterations += 1
                # The act-now message answers one reasoning-only failure; a
                # fresh iteration starts from a clean request.
                reasoning_only_act_now_message = None

                # ------ THINKING → STREAMING ------
                yield self._transition(AgentState.STREAMING)

                # Collect this LLM response
                assistant_text_parts: list[str] = []
                tool_calls: list[ToolCall] = []
                pending_tools: dict[str, _StreamAccumulator] = {}
                pending_tool_events: list[
                    ToolUseStartEvent | ToolUseDeltaEvent | EngineToolUseEndEvent
                ] = []
                tool_argument_progress = _ToolArgumentProgress()
                iter_input_tokens = 0
                iter_output_tokens = 0
                iter_reasoning_tokens = 0
                iter_reasoning_content: str | None = None
                iter_thinking_signature: str | None = None
                iter_provider_replay = None
                provider_error: ProviderErrorEvent | None = None

                _retry_attempt = 0
                stream_replay_request: StreamRecoveryRequest | None = None
                compatibility_recovery: ProviderCompatibilityRecovery | None = None
                compatibility_recoveries: set[ProviderCompatibilityRecovery] = set()
                stream_recovery_used = False
                _connection_wait_attempt = 0
                _call_attempt = 0
                dispatch_evidence: RetryAfterDispatchEvidence | None = None
                _retry_policy = _ProviderRetryPolicy.from_provider_budget(
                    _fallback.max_retries,
                    length_capped_continuations=self.config.length_capped_continuations,
                    # The act-now lever injects a directive on the first
                    # reasoning-only retry; the second budgeted retry gives the
                    # directive one delivery attempt of its own.
                    reasoning_only_retries=(
                        2 if bool(getattr(self.config, "reasoning_only_act_now", False)) else 1
                    ),
                )
                _attempt_retries_used = _retry_policy.used_attempts()
                _invalid_response_fallback_done = False
                _message_limit_recovery_done = False
                # A precise provider image-capability rejection gets one
                # request-local marker retry on the same configured model. It
                # must not consume the generic retry budget or select an
                # unconfigured model.
                _image_marker_retry_done = False
                image_marker_retry_deployments: list[Any] = []
                provider_activity_id = uuid.uuid4().hex
                next_provider_activity_reason: _ProviderActivityReason = "initial"
                while _retry_attempt <= _fallback.max_retries:
                    for preview in discard_tool_previews():
                        yield preview
                    provider_error = None
                    assistant_text_parts = []
                    attempt_reasoning_parts: list[str] = []
                    tool_calls = []
                    pending_tools = {}
                    pending_tool_events = []
                    if self._execution_context is not None:
                        self._execution_context.drop_pending_tool_buffers("provider_retry")
                    seen_tool_use_ids: set[str] = set()
                    # Plain assistant text streams live as the answer the moment it
                    # arrives. text_presentation_decided flips to True once a tool
                    # appears this call, after which later text is tagged as
                    # intermediate narration between tools rather than the answer.
                    text_presentation_decided = False
                    tool_argument_progress.clear()
                    iter_input_tokens = 0
                    iter_output_tokens = 0
                    iter_reasoning_tokens = 0
                    iter_reasoning_content = None
                    iter_thinking_signature = None
                    iter_provider_replay = None
                    _got_error = False
                    provider_done_for_log: ProviderDoneEvent | None = None
                    provider_error_for_log: ProviderErrorEvent | None = None
                    cost_receipt_counted = False
                    call_id = f"{iterations}.{_call_attempt}"
                    reasoning_block_id = ""
                    reasoning_started_at_ms = 0
                    active_reasoning_block_index = -1

                    def _finish_reasoning_block(
                        status: Literal["completed", "interrupted", "error"],
                    ) -> ThinkingEndEvent | None:
                        nonlocal reasoning_block_id
                        if not reasoning_block_id:
                            return None
                        event = ThinkingEndEvent(
                            block_id=reasoning_block_id,
                            block_index=active_reasoning_block_index,
                            status=status,
                            ended_at=time.time_ns() // 1_000_000,
                            generation_epoch=generation_epoch,
                            model_call_id=call_id,
                            iteration=iterations,
                        )
                        reasoning_block_id = ""
                        return event

                    call_started_at = time.monotonic()
                    ignored_post_delivery_tool_use = False
                    if stream_replay_request is None:
                        if message_count_request_view is not None:
                            base_request_turn_messages = message_count_request_view.materialize(
                                turn_messages
                            )
                            active_request_context_insert_index = (
                                message_count_request_view.request_context_insert_index
                            )
                            active_runtime_context_insert_index = (
                                message_count_request_view.runtime_context_insert_index
                            )
                            active_protected_turn_start_index = (
                                message_count_request_view.protected_turn_start_index
                            )
                        else:
                            base_request_turn_messages = turn_messages
                            active_request_context_insert_index = request_context_insert_index
                            active_runtime_context_insert_index = runtime_context_insert_index
                            active_protected_turn_start_index = current_turn_start_index

                        request_suffix_messages: list[Message] = []
                        reasoning_only_act_now_for_call: Message | None = None
                        if tool_failure_finalization_pending:
                            request_suffix_messages = [
                                Message(
                                    role="user", content=tool_failure_recovery.final_instruction,
                                )
                            ]
                        elif (
                            max_iterations_finalization_pending
                            and max_iterations_finalization_message is not None
                        ):
                            request_suffix_messages = [max_iterations_finalization_message]
                        elif reasoning_only_act_now_message is not None and (
                            not turn_messages or turn_messages[-1].role != "assistant"
                        ):
                            # Answer the preceding reasoning-only failure. Preserve
                            # an assistant tail when it carries a reasoning prefill.
                            request_suffix_messages = [reasoning_only_act_now_message]
                            reasoning_only_act_now_for_call = reasoning_only_act_now_message
                        elif tool_failure_recovery.read_hint:
                            request_suffix_messages = [Message(
                                role="user",
                                content=(
                                    "These reads returned unchanged results. Try a different "
                                    "approach, use an appropriate wait tool, or answer now."
                                ),
                            )]
                        request_turn_messages = [
                            *base_request_turn_messages,
                            *request_suffix_messages,
                        ]
                        if tool_images_pending_admission:
                            tool_images_pending_admission = False
                            if (
                                count_provider_image_blocks(request_turn_messages) > 0
                                and self._active_model_vision_support_for_call(
                                    chat_cfg,
                                ) != "supported"
                            ):
                                prepare_continuation = getattr(
                                    self.provider, "prepare_image_continuation", None
                                )
                                rebound_config = None
                                if callable(prepare_continuation):
                                    rebound_config = prepare_continuation(
                                        request_turn_messages, chat_cfg
                                    )
                                    if inspect.isawaitable(rebound_config):
                                        rebound_config = await rebound_config
                                if isinstance(rebound_config, ChatConfig):
                                    chat_cfg = rebound_config
                                    identity = provider_metadata(self.provider)
                                    self.config.model_id = identity.model or self.config.model_id
                                    self.config.provider_id = (
                                        identity.provider_id or identity.provider_name
                                    )
                                    self.config.model_capabilities = chat_cfg.model_capabilities
                                    tools_supported = (
                                        getattr(chat_cfg.model_capabilities, "supports_tools", None)
                                        is not False
                                    )
                                    provider_tool_definitions = (
                                        (self.tool_definitions or None) if tools_supported else None
                                    )
                                    self.config.model_vision_support = chat_cfg.model_vision_support
                                    self.config.context_window_known = (
                                        chat_cfg.provider_context_window_tokens > 0
                                    )
                                    self.config.max_tokens = chat_cfg.max_tokens
                                    self.config.provider_request_proof_max_chars = (
                                        chat_cfg.provider_request_max_chars
                                    )
                                    active_window = getattr(
                                        self.provider, "active_context_window_tokens", None
                                    )
                                    if callable(active_window):
                                        context_window = active_window()
                                        if isinstance(context_window, int) and context_window > 0:
                                            self.config.context_window_tokens = context_window
                                    image_projection_forced = False
                                    image_projection_forced_deployment = None
                                    image_projection_marker_state = ImageMarkerState.NOT_ANALYZED
                                    for key in (
                                        "image_input_forced_rejection_reason",
                                        "image_input_rejection_reason",
                                        "image_input_projection_required",
                                        "image_input_reason",
                                    ):
                                        self.config.metadata.pop(key, None)
                                    self._write_turn_call_log(
                                        "image_continuation_route",
                                        action="rebind",
                                        model=self.config.model_id,
                                        provider=self.config.provider_id,
                                        image_count=count_provider_image_blocks(request_turn_messages),
                                        iteration=iterations,
                                    )
                        provider_tools_for_call = (
                            None
                            if max_iterations_finalization_pending
                            or tool_failure_finalization_pending
                            else provider_tool_definitions
                        )
                        tools_supported_for_call = (
                            tools_supported
                            and not max_iterations_finalization_pending
                            and not tool_failure_finalization_pending
                        )
                        base_recovery_available = self._tool_result_recovery_available()
                        call_retrieval_available = bool(
                            self._provider_schema_has_tool_result_retrieval(provider_tools_for_call)
                            and base_recovery_available
                        )
                        call_recovery_downgraded = False
                        if not call_retrieval_available:
                            # Restore before provider-view assembly.  The physical
                            # call's admission/sanitization must see the true byte
                            # pressure; restoring after those passes can turn an
                            # admitted bounded request into an unbounded one.
                            restored_request_turn_messages = (
                                self._restore_tool_results_without_retrieval_schema(
                                    request_turn_messages
                                )
                            )
                            # A tool-less/finalization call may hide retrieval even
                            # when history contains no projected Store references.
                            # Only the actual raw restoration expands the request and
                            # therefore needs the custom-provider admission gate.
                            call_recovery_downgraded = (
                                restored_request_turn_messages is not request_turn_messages
                            )
                            request_turn_messages = restored_request_turn_messages
                        previous_call_retrieval = (
                            self._provider_call_tool_result_retrieval_available
                        )
                        self._provider_call_tool_result_retrieval_available = (
                            call_retrieval_available
                        )
                        try:
                            (
                                request_messages,
                                request_sanitize_result,
                            ) = await self._provider_request_messages_with_sanitize_async(
                                request_turn_messages,
                                request_context_message=request_context_message,
                                request_context_insert_index=active_request_context_insert_index,
                                runtime_context_message=runtime_context_message,
                                runtime_context_insert_index=active_runtime_context_insert_index,
                            )
                        finally:
                            self._provider_call_tool_result_retrieval_available = (
                                previous_call_retrieval
                            )
                        # A quality upgrade must not commit when this call is
                        # already forbidden by the turn's execution budget.
                        terminal_error = (
                            _turn_llm_call_budget_error(turn_llm_calls + 1) or _turn_budget_error()
                        )
                        if terminal_error is not None:
                            self._write_turn_call_log(
                                "turn_policy_decision",
                                action=("stop"),
                                reason=terminal_error.message,
                                code=terminal_error.code,
                                sent_llm_calls=turn_llm_calls,
                                attempted_llm_call=turn_llm_calls + 1,
                                iteration=iterations,
                                attempt=_call_attempt,
                            )
                            yield self._transition(AgentState.ERROR)
                            yield terminal_error
                            break

                        if pending_model_quality_retry is not None:
                            if selector_projects_images:
                                # Bind this iteration's barrier before candidate
                                # preview; marker forcing remains deployment-bound.
                                selector_image_provider.configure_image_request_projection(
                                    force_marker=(
                                        image_projection_forced
                                        and selector_image_provider.active_deployment_config()
                                        == image_projection_forced_deployment
                                    ),
                                    marker_state=image_projection_marker_state,
                                    forbid_unknown_probe=turn_image_retry_barrier_crossed,
                                    reason=(
                                        str(self.config.metadata.get("image_input_reason") or "")
                                        or None
                                    ),
                                )
                            reason = pending_model_quality_retry
                            pending_model_quality_retry = None
                            # Admit the fully assembled next request, including
                            # transient context and provider-view transformations,
                            # before committing or activating the higher tier.
                            await _try_model_quality_retry(
                                reason, request_messages, provider_tools_for_call,
                            )
                        # Project only this physical request. ``turn_messages`` and
                        # ``request_turn_messages`` remain image-bearing canonical
                        # views so a later vision-capable turn can recover the
                        # original attachment. The projection runs after all
                        # provider-view sanitizers because tool-result adapters may
                        # introduce nested image blocks of their own.
                        active_vision_support = (
                            self._active_model_vision_support_for_call(chat_cfg)
                        )
                        barrier_requires_image_marker = bool(
                            turn_image_retry_barrier_crossed
                            and active_vision_support == "unknown"
                            and count_projected_image_blocks(request_messages) > 0
                        )
                        if barrier_requires_image_marker:
                            # Once a tool has executed (or output has escaped), an
                            # unknown-capability native probe cannot be retried
                            # safely. Shape this request as text up front so the
                            # same configured model can still finish the turn.
                            self.config.metadata["image_input_mode"] = (
                                ImageProjectionMode.MARKER.value
                            )
                            self.config.metadata["image_input_reason"] = (
                                "image_probe_unsafe_after_irreversible_effect"
                            )
                            self.config.metadata["image_input_stage"] = "primary"
                        # Selector fallback must retain the image-bearing input;
                        # this projected view is only for the active leg's local
                        # admission, loop detection, and diagnostics.
                        canonical_request_messages = request_messages
                        force_current_image_marker = image_projection_forced and (
                            not selector_projects_images
                            or selector_image_provider.active_deployment_config()
                            == image_projection_forced_deployment
                        )
                        if selector_projects_images:
                            selector_image_provider.configure_image_request_projection(
                                force_marker=force_current_image_marker,
                                marker_state=image_projection_marker_state,
                                forbid_unknown_probe=turn_image_retry_barrier_crossed,
                                reason=(
                                    str(self.config.metadata.get("image_input_reason") or "")
                                    or None
                                ),
                            )
                        request_messages, image_projection_result = (
                            self._project_image_input_for_provider(
                                request_messages,
                                chat_config=chat_cfg,
                                force_marker=(
                                    force_current_image_marker
                                    or barrier_requires_image_marker
                                ),
                                marker_state=image_projection_marker_state,
                                stage="primary",
                                reason_override=(
                                    "image_probe_unsafe_after_irreversible_effect"
                                    if barrier_requires_image_marker
                                    else None
                                ),
                            )
                        )
                        validation_error = validate_provider_chat_admission(
                            self.provider,
                            request_messages,
                            chat_cfg,
                        )
                        if validation_error is not None:
                            validation_image_failure = classify_image_failure(
                                validation_error,
                                provider_name=getattr(
                                    self.provider,
                                    "provider_name",
                                    "",
                                ),
                            )
                            if (
                                validation_image_failure.is_unsupported
                                and (
                                    not _image_marker_retry_done
                                    or selector_projects_images
                                    and selector_image_provider.active_deployment_config()
                                    not in image_marker_retry_deployments
                                )
                                and not turn_image_retry_barrier_crossed
                            ):
                                image_fallback = getattr(
                                    self.provider,
                                    "fallback_after_image_rejection",
                                    None,
                                )
                                if callable(image_fallback) and image_fallback(
                                    "provider preflight rejected image input"
                                ):
                                    # Router owns an explicit c0-c3 probe chain.
                                    # Keep the canonical request image-bearing for
                                    # the next configured leg; the wrapper rebinds
                                    # capability and request budgets per call.
                                    image_projection_forced = False
                                    image_projection_marker_state = (
                                        ImageMarkerState.NOT_ANALYZED
                                    )
                                    _call_attempt += 1
                                    continue
                                # A provider-side preflight can know more than the
                                # catalog (for example an unlisted deployment).
                                # Retry once with a truthful marker before any
                                # visible output or side effect is emitted.
                                _image_marker_retry_done = True
                                image_projection_forced = True
                                if selector_projects_images:
                                    image_projection_forced_deployment = (
                                        selector_image_provider.active_deployment_config()
                                    )
                                    image_marker_retry_deployments.append(
                                        image_projection_forced_deployment
                                    )
                                self.config.metadata["image_input_mode"] = (
                                    ImageProjectionMode.MARKER.value
                                )
                                self.config.metadata["image_input_reason"] = (
                                    "image_capability_probe_failed"
                                )
                                self.config.metadata["image_input_stage"] = "preflight"
                                self._write_turn_call_log(
                                    "image_input_projection",
                                    action="retry_marker",
                                    reason="provider_preflight_rejected_image",
                                    stage="preflight",
                                    image_count=count_projected_image_blocks(
                                        request_messages
                                    ),
                                )
                                _call_attempt += 1
                                continue
                            terminal_error = ErrorEvent(
                                message=validation_error.message,
                                code=validation_error.code,
                            )
                            if validation_image_failure.is_unsupported:
                                exact_image_count = count_provider_image_blocks(
                                    request_messages
                                )
                                self.config.metadata["image_input_mode"] = "rejected"
                                self.config.metadata.setdefault(
                                    "image_input_reason",
                                    "model_vision_unsupported",
                                )
                                self.config.metadata["image_input_count"] = exact_image_count
                                self.config.metadata.setdefault(
                                    "image_input_stage",
                                    "primary",
                                )
                                self._write_turn_call_log(
                                    "image_input_preflight",
                                    action="reject",
                                    reason=str(
                                        self.config.metadata.get("image_input_reason")
                                        or "model_vision_unsupported"
                                    ),
                                    stage=str(
                                        self.config.metadata.get("image_input_stage") or "primary"
                                    ),
                                    image_count=int(
                                        self.config.metadata.get("image_input_count") or 0
                                    ),
                                    iteration=iterations,
                                    attempt=_call_attempt,
                                )
                            self._write_turn_call_log(
                                "turn_policy_decision",
                                action="stop",
                                reason=terminal_error.message,
                                code=terminal_error.code,
                                iteration=iterations,
                                attempt=_call_attempt,
                            )
                            yield self._transition(AgentState.ERROR)
                            yield terminal_error
                            break
                        self._write_context_stage(
                            "stream:context",
                            request_messages,
                            call_id=call_id,
                            iteration=iterations,
                            attempt=_call_attempt,
                            sanitize=request_sanitize_result,
                        )

                        call_chat_cfg = chat_cfg
                        if tool_failure_finalization_pending:
                            call_chat_cfg = call_chat_cfg.model_copy(
                                update={"tool_choice": None, "physical_attempt_limit": 1}
                            )
                        if _total_deadline is not None:
                            call_chat_cfg = call_chat_cfg.model_copy(
                                update={
                                    "turn_deadline_at_monotonic": _total_deadline,
                                }
                            )
                        if self._provider_request_correlation is not None:
                            call_chat_cfg = call_chat_cfg.model_copy(
                                update={
                                    "provider_request_correlation": (
                                        self._provider_request_correlation
                                    )
                                }
                            )
                        requires_replay = getattr(
                            self.provider, "requires_complete_reasoning_history", None
                        )
                        replay_compatible = getattr(self.provider, "can_replay_reasoning", None)
                        if (
                            callable(requires_replay)
                            and callable(replay_compatible)
                            and requires_replay(
                                tools=provider_tools_for_call, thinking=call_chat_cfg.thinking
                            ) is True
                        ):
                            request_messages, replay_rebased = rebase_incomplete_reasoning_history(
                                request_messages, compatible=replay_compatible
                            )
                            # Preserve canonical replay for selector fallbacks: each physical
                            # provider leg projects its own compatible request view.
                            if replay_rebased and not replay_boundary_notified:
                                replay_boundary_notified = True
                                yield WarningEvent(
                                    code="reasoning_replay_context_rebuilt",
                                    message=(
                                        "Historical reasoning is unavailable for this interface. "
                                        "Continuing with recorded conversation and tool results "
                                        "in a new model context."
                                    ),
                                )
                        active_user_message_index = _active_user_message_index_for_request(
                            request_messages,
                            current_user_text=self._current_turn_message or "",
                        )
                        if active_user_message_index is not None:
                            call_chat_cfg = call_chat_cfg.model_copy(
                                update={"active_user_message_index": (active_user_message_index)}
                            )

                        active_identity = self._active_execution_identity()
                        if active_identity is not None:
                            call_chat_cfg = call_chat_cfg.model_copy(
                                update={"execution_identity": active_identity}
                            )
                            request_messages = project_execution_identity(
                                request_messages, call_chat_cfg,
                            )

                        if call_recovery_downgraded and not bool(
                            getattr(
                                self.provider,
                                "final_request_admission_guaranteed",
                                False,
                            )
                        ):
                            # Built-in adapters perform exact admission before
                            # network I/O. A custom/plugin provider may not. When
                            # this physical call hid retrieval and therefore
                            # restored raw tool results, require either its exact
                            # projector or conservative local token+character
                            # bounds before handing it the expanded envelope.
                            exact_projection = project_provider_final_request(
                                self.provider,
                                request_messages,
                                provider_tools_for_call,
                                call_chat_cfg,
                            )
                            if exact_projection is not None:
                                restored_request_fits = exact_projection.fits
                                admission_source = "provider_exact_projection"
                            else:
                                estimated_tokens = self._estimate_live_request_tokens(
                                    request_messages,
                                    tools=provider_tools_for_call,
                                    config=call_chat_cfg,
                                )
                                estimated_chars = self._estimate_live_request_chars(
                                    request_messages,
                                    tools=provider_tools_for_call,
                                    config=call_chat_cfg,
                                )
                                budget = self._context_budget_governor().snapshot()
                                token_limit, _ = effective_proof_token_budget(
                                    budget.usable_tokens,
                                )
                                char_limit = budget.provider_request_max_chars
                                restored_request_fits = bool(
                                    estimated_tokens <= token_limit
                                    and estimated_chars <= char_limit
                                )
                                admission_source = "conservative_local_projection"
                            if not restored_request_fits:
                                terminal_error = ErrorEvent(
                                    message=(
                                        "The provider request cannot safely include raw "
                                        "tool results while retrieval is unavailable."
                                    ),
                                    code="provider_request_budget_exhausted",
                                )
                                self._write_turn_call_log(
                                    "turn_policy_decision",
                                    action="stop",
                                    reason=terminal_error.message,
                                    code=terminal_error.code,
                                    admission_source=admission_source,
                                    iteration=iterations,
                                    attempt=_call_attempt,
                                )
                                yield self._transition(AgentState.ERROR)
                                yield terminal_error
                                break

                        self._compaction_request_context = CompactionRequestContext(
                            chat_config=call_chat_cfg.model_copy(deep=True),
                            recoverable_reference_resolver=self._verified_tool_result_references,
                            tools=(
                                tuple(
                                    tool.model_copy(deep=True) for tool in provider_tools_for_call
                                )
                                if provider_tools_for_call else None
                            ),
                        )
                        self._write_turn_call_log(
                            "llm_request",
                            call_id=call_id,
                            iteration=iterations,
                            attempt=_call_attempt,
                            messages=request_messages,
                            tools=provider_tools_for_call,
                            config=call_chat_cfg,
                        )
                        self._record_provider_tool_schema_event(
                            tools=provider_tools_for_call,
                            iteration=iterations,
                            attempt=_call_attempt,
                            call_id=call_id,
                            tools_supported=tools_supported_for_call,
                        )
                        ensemble_request_count_baseline: int | None = None
                        if ensemble_continuation_provider is self.provider:
                            ensemble_request_count_baseline = ensemble_continuation_request_count
                        ensemble_continuation_request_count = None
                        ensemble_continuation_provider = None
                        if (
                            ensemble_request_count_baseline is None
                            and self._execution_context is not None
                            and getattr(self.provider, "execution_context_aware", False)
                        ):
                            continuation_snapshot = (
                                self._execution_context.ensemble_continuation_snapshot
                            )
                            if (
                                continuation_snapshot is not None
                                and continuation_snapshot.request_started
                            ):
                                ensemble_request_count_baseline = (
                                    continuation_snapshot.physical_request_count
                                )
                        async def _recover_capacity_limited_output_window(
                            *, reason: str = "reasoning_output_budget_exhausted",
                        ) -> bool:
                            """Use the existing retry slot to recover capacity-limited output."""
                            nonlocal message_count_request_view
                            before = project_provider_final_request(
                                self.provider, request_messages,
                                provider_tools_for_call, call_chat_cfg,
                            )
                            if before is None or not before.fits:
                                return False
                            desired = max(0, int(call_chat_cfg.max_tokens or 0))
                            actual = projected_generation_budget(before.payload, desired)
                            if desired <= 0 or actual >= desired:
                                return False
                            window = await self._recover_progressed_request_window(
                                base_request_turn_messages,
                                rejected_messages=request_messages,
                                protected_turn_start_index=active_protected_turn_start_index,
                                request_context_insert_index=active_request_context_insert_index,
                                runtime_context_insert_index=active_runtime_context_insert_index,
                                chat_config=call_chat_cfg, tools=provider_tools_for_call,
                                request_context_message=request_context_message,
                                runtime_context_message=runtime_context_message,
                                request_suffix_messages=request_suffix_messages,
                                reason=reason,
                                force_shrink=True, increase_generation_budget=True,
                            )
                            if window is None:
                                return False
                            message_count_request_view = _MessageCountRequestView(
                                messages=window.messages, canonical_tail_start=len(turn_messages),
                                request_context_insert_index=(
                                    window.request_context_insert_index
                                    if window.request_context_insert_index is not None
                                    else active_request_context_insert_index
                                ),
                                runtime_context_insert_index=(
                                    window.runtime_context_insert_index
                                    if window.runtime_context_insert_index is not None
                                    else active_runtime_context_insert_index
                                ),
                                protected_turn_start_index=(
                                    window.protected_turn_start_index
                                    if window.protected_turn_start_index is not None
                                    else active_protected_turn_start_index
                                ),
                            )
                            self._notify_admitted_request_window(
                                window, source_count=len(base_request_turn_messages),
                                reason=reason,
                            )
                            return True

                        async def _recover_pending_cooling_window(reason: str) -> bool:
                            nonlocal turn_messages, request_context_insert_index
                            nonlocal runtime_context_insert_index, current_turn_start_index
                            nonlocal message_count_request_view
                            pending = self._pending_durable_compaction_event
                            source = self._pending_durable_compaction_source
                            if (pending is None or source is None or not source.compaction_id
                                    or source.compaction_id != pending.compaction_id):
                                return False
                            window = await self._recover_progressed_request_window(
                                source.messages, rejected_messages=source.rejected_messages,
                                protected_turn_start_index=source.protected_turn_start_index,
                                request_context_insert_index=source.request_context_insert_index,
                                runtime_context_insert_index=source.runtime_context_insert_index,
                                chat_config=call_chat_cfg, tools=provider_tools_for_call,
                                request_context_message=request_context_message,
                                runtime_context_message=runtime_context_message,
                                request_suffix_messages=request_suffix_messages,
                                compaction_config=source.config,
                                reason=reason,
                            )
                            if window is None:
                                return False
                            # Admission awaited local work. Recheck the operation owner
                            # before replacing any view or emitting its sole terminal.
                            if self._pending_durable_compaction_event is not pending:
                                return False
                            turn_messages = list(source.messages)
                            request_context_insert_index = source.request_context_insert_index
                            runtime_context_insert_index = source.runtime_context_insert_index
                            current_turn_start_index = source.protected_turn_start_index
                            message_count_request_view = _MessageCountRequestView(
                                messages=window.messages, canonical_tail_start=len(turn_messages),
                                request_context_insert_index=(
                                    window.request_context_insert_index
                                    if window.request_context_insert_index is not None
                                    else request_context_insert_index
                                ),
                                runtime_context_insert_index=(
                                    window.runtime_context_insert_index
                                    if window.runtime_context_insert_index is not None
                                    else runtime_context_insert_index
                                ),
                                protected_turn_start_index=(
                                    window.protected_turn_start_index
                                    if window.protected_turn_start_index is not None
                                    else current_turn_start_index
                                ),
                            )
                            self._pending_durable_compaction_event = None
                            self._pending_durable_compaction_source = None
                            self._compaction_failed_this_turn = True
                            self._last_compaction_refusal_reason = None
                            self._notify_admitted_request_window(
                                window, source_count=len(source.messages),
                                reason=reason,
                            )
                            return True

                        if not getattr(self.provider, "owns_retry_after_admission", False):
                            cooling_deadline = _total_deadline
                            pending_compaction = self._pending_durable_compaction_event
                            if pending_compaction is not None:
                                install_deadline = (
                                    pending_compaction.compaction_deadline_at_monotonic
                                )
                                if install_deadline is not None:
                                    cooling_deadline = (
                                        min(cooling_deadline, install_deadline)
                                        if cooling_deadline is not None
                                        else install_deadline
                                    )
                            try:
                                async for retry_delay in provider_retry_after_cooldowns().wait(
                                    self.provider,
                                    scope=provider_retry_after_scope(self.provider),
                                    deadline_at_monotonic=cooling_deadline,
                                    sleep=sleep_before_retry,
                                ):
                                    yield ProviderActivityEvent(
                                        activity_id=provider_activity_id,
                                        model=self._provider_activity_model(),
                                        phase="retry_wait",
                                        reason=_normalize_provider_activity_reason(
                                            provider_retry_after_cooldowns().reason(
                                                self.provider,
                                                scope=provider_retry_after_scope(self.provider),
                                            )
                                        ),
                                        retry_attempt=_retry_attempt,
                                        retry_limit=_fallback.max_retries,
                                        retry_after_ms=math.ceil(retry_delay * 1000),
                                        started_at=time.time_ns() // 1_000_000,
                                    )
                            except RetryAfterDeferredError as exc:
                                if (
                                    pending_compaction is not None
                                    and cooling_deadline != _total_deadline
                                    and (_total_deadline is None or _loop.time() < _total_deadline)
                                    and await _recover_pending_cooling_window(exc.code)
                                ):
                                    _call_attempt += 1
                                    continue
                                if self._switch_to_invalid_response_fallback(
                                    exc.code,
                                    requires_tools=bool(provider_tools_for_call),
                                    exclude_current_authority=True,
                                ):
                                    continue
                                self._terminalize_pending_durable_compaction(
                                    status="failed", reason=exc.code,
                                )
                                yield self._transition(AgentState.ERROR)
                                terminal_error = ErrorEvent(
                                    message=exc.message, code=exc.code,
                                    failure_kind=exc.failure_reason,
                                )
                                yield terminal_error
                                break
                            except RetryAfterWaitTimeoutError as exc:
                                if (
                                    pending_compaction is not None
                                    and exc.deadline_at_monotonic
                                    == pending_compaction.compaction_deadline_at_monotonic
                                    and (_total_deadline is None or _loop.time() < _total_deadline)
                                ):
                                    if await _recover_pending_cooling_window(
                                        "compaction_deadline_exceeded",
                                    ):
                                        _call_attempt += 1
                                        continue
                                    self._terminalize_pending_durable_compaction(
                                        status="timed_out", reason="compaction_deadline_exceeded",
                                    )
                                    yield self._transition(AgentState.ERROR)
                                    terminal_error = ErrorEvent(
                                        message=("Context compaction could not be installed "
                                                 "before its deadline."),
                                        code="compaction_deadline_exceeded",
                                    )
                                    yield terminal_error
                                    break
                                raise
                    else:
                        # A replay uses the admitted input, not another routing,
                        # compaction, steering or request-preparation pass.
                        request_messages = stream_replay_request.messages
                        canonical_request_messages = request_messages
                        provider_tools_for_call = stream_replay_request.tools
                        call_chat_cfg = stream_replay_request.config.model_copy(deep=True)
                        terminal_error = (
                            _turn_llm_call_budget_error(turn_llm_calls + 1) or _turn_budget_error()
                        )
                        if terminal_error is not None:
                            yield self._transition(AgentState.ERROR)
                            yield terminal_error
                            break
                        self._write_turn_call_log(
                            "llm_request", call_id=call_id, iteration=iterations,
                            attempt=_call_attempt, messages=request_messages,
                            tools=provider_tools_for_call, config=call_chat_cfg,
                        )
                    # Preparation can loop before any provider stream is opened.
                    # Only a prior dispatch consumes an additional-call allowance;
                    # explicit local cooling is likewise not a physical attempt.
                    retry_dispatch = dispatch_evidence is not None and (
                        dispatch_evidence.physical_started or not dispatch_evidence.cooling_observed
                    )
                    if retry_dispatch and not model_policy_recovery.reserve_transport_retry():
                        terminal_error = ErrorEvent(
                            message="Provider retry exhausted the shared additional-call budget.",
                            code="provider_retry_budget_exhausted",
                            no_prior_provider_dispatch=False,
                            replay_safe=False,
                        )
                        yield self._transition(AgentState.ERROR)
                        yield terminal_error
                        break
                    if compatibility_recovery is not None:
                        call_chat_cfg = call_chat_cfg.model_copy(update={
                            "compatibility_recovery": compatibility_recovery,
                        })
                        if compatibility_recovery == "refresh_credentials":
                            # Refresh at most once; subsequent transport retries use
                            # the already persisted credential, never another refresh.
                            compatibility_recovery = None
                    turn_llm_calls += 1
                    cache_prompt_snapshot = None
                    if self._session_key:
                        cache_prompt_snapshot = record_prompt_state(
                            messages=request_messages,
                            tools=provider_tools_for_call,
                            config=call_chat_cfg,
                            model=self.config.model_id or "",
                        )

                    _got_done_event = False
                    attempt_user_visible_emitted = False
                    attempt_irreversible_output_emitted = False
                    reasoning_activity_started_at_ms = 0
                    last_reasoning_activity_pulse_at = 0.0
                    # Time-to-first-event for this provider call, stamped once
                    # at the first streamed event (diagnostics only).
                    first_event_at: float | None = None
                    call_outcome_notified = False

                    def _notify_call_outcome(*, ok: bool, failure_kind: str = "") -> None:
                        nonlocal call_outcome_notified
                        if call_outcome_notified:
                            return
                        call_outcome_notified = True
                        self._notify_provider_call_observer(
                            ttft_ms=(
                                int((first_event_at - call_started_at) * 1000)
                                if first_event_at is not None
                                else None
                            ),
                            duration_ms=int((time.monotonic() - call_started_at) * 1000),
                            ok=ok,
                            failure_kind=failure_kind,
                        )

                    usage_call: UsageCallStart | None = None
                    usage_call_terminal = False
                    usage_unknown_reason = "provider_stream_ended_without_usage"
                    if usage_scope is not None and not provider_accounts_physical_usage(
                        self.provider
                    ):
                        try:
                            usage_call = await self._usage_call_start(usage_scope)
                        except UsageAccountingUnavailableError as exc:
                            exc.bind_replay_safety(
                                no_prior_irreversible_effect=(
                                    turn_llm_calls == 1 and not turn_irreversible_effect_started
                                )
                            )
                            raise
                        turn_irreversible_effect_started = True

                    if self._execution_context is not None:
                        self._execution_context.begin_provider_attempt(
                            call_id, text_snapshot="".join(final_text_parts),
                            reasoning_snapshot="".join(final_reasoning_parts),
                        )
                    yield ProviderAttemptStartEvent(
                        model_call_id=call_id, iteration=iterations,
                        generation_epoch=generation_epoch,
                    )
                    yield ProviderActivityEvent(
                        activity_id=provider_activity_id,
                        model=self._provider_activity_model(),
                        phase="requesting",
                        reason=next_provider_activity_reason,
                        retry_attempt=_connection_wait_attempt or _retry_attempt,
                        retry_limit=0 if _connection_wait_attempt else _fallback.max_retries,
                        started_at=time.time_ns() // 1_000_000,
                    )

                    dispatch_evidence = RetryAfterDispatchEvidence()
                    attempt_request_snapshot: StreamRecoveryRequest | None = None
                    provider_events_stream: AsyncIterator[Any] | None = None
                    close_evidence = StreamCloseEvidence()
                    close_token = stream_close_evidence.set(close_evidence)
                    provider_stream_closed = False
                    try:
                        try:
                            if stream_replay_request is not None:
                                raw_stream = stream_replay_request.open(self._execution_context)
                            elif self._failure_injector is None:
                                if not callable(
                                    getattr(self.provider, "stream_recovery_request", None),
                                ):
                                    attempt_request_snapshot = StreamRecoveryRequest.capture(
                                        self.provider,
                                        canonical_request_messages
                                        if selector_projects_images else request_messages,
                                        provider_tools_for_call, call_chat_cfg,
                                    )
                                provider_chat: Any = getattr(self.provider, "chat")
                                provider_chat_kwargs: dict[str, Any] = {
                                    "tools": provider_tools_for_call,
                                    "config": call_chat_cfg,
                                }
                                if getattr(
                                    self.provider,
                                    "execution_context_aware",
                                    False,
                                ):
                                    provider_chat_kwargs["execution_context"] = (
                                        self._execution_context
                                    )
                                raw_stream = provider_chat(
                                    canonical_request_messages
                                    if selector_projects_images
                                    else request_messages,
                                    **provider_chat_kwargs,
                                )
                            else:
                                # Test-only seam: the injector either delegates this
                                # exact call to self.provider or replaces it with one
                                # scripted synthetic failure (see provider/types.py).
                                raw_stream = self._failure_injector.chat(
                                    self.provider,
                                    canonical_request_messages
                                    if selector_projects_images
                                    else request_messages,
                                    tools=provider_tools_for_call,
                                    config=call_chat_cfg,
                                    execution_context=self._execution_context,
                                )
                        except (asyncio.CancelledError, UsageAccountingUnavailableError):
                            raise
                        except Exception as exc:  # noqa: BLE001 - provider boundary
                            # Never retain upstream prose on the exception that
                            # crosses into the agent loop.  The original
                            # exception is deliberately not chained because SDK
                            # messages may contain response bodies or secrets.
                            raise _RaisedProviderBoundaryError(
                                timeout=isinstance(exc, TimeoutError),
                                connection_failed=is_connection_failure(exc),
                                recovery_origin=transport_recovery_origin(exc),
                            ) from None
                        raw_stream = observe_retry_after_dispatch(
                            guard_provider_text_stream(raw_stream), dispatch_evidence,
                        )
                        raw_stream = preview_file_inputs(raw_stream)
                        pending_install_deadline: float | None = (
                            self._pending_durable_compaction_event.compaction_deadline_at_monotonic
                            if self._pending_durable_compaction_event is not None
                            else None
                        )

                        def _active_stream_deadline() -> float | None:
                            pending_event = self._pending_durable_compaction_event
                            pending_deadline = (
                                pending_event.compaction_deadline_at_monotonic
                                if pending_event is not None
                                else None
                            )
                            return pending_deadline

                        provider_stream_deadline = _total_deadline
                        provider_events_stream = self._stream_provider_events_with_deadline(
                            raw_stream,
                            loop=_loop,
                            total_deadline=provider_stream_deadline,
                            deadline_provider=_active_stream_deadline,
                        )
                        async for raw_ev in provider_events_stream:
                            if isinstance(raw_ev, ToolInputPreviewEvent):
                                # Display drafts cannot enter content-commit,
                                # tool execution, retry-safety or history paths.
                                if self._execution_context is not None and (
                                    self._execution_context.closed
                                    or self._execution_context.terminal
                                    or self._execution_context.generation_epoch != generation_epoch
                                ):
                                    continue
                                if (
                                    not tools_supported_for_call
                                    or raw_ev.tool_name not in ("write_file", "execute_code")
                                    or not isinstance(raw_ev.state, str)
                                    or raw_ev.state not in {"generating", "discarded"}
                                    or not isinstance(raw_ev.path, str)
                                    or not isinstance(raw_ev.content, str)
                                    or not isinstance(raw_ev.revision, int)
                                    or isinstance(raw_ev.revision, bool)
                                    or raw_ev.revision <= 0
                                    or len(raw_ev.path) > PREVIEW_PATH_LIMIT
                                    or not all(
                                        isinstance(value, str) and 0 < len(value) <= 256
                                        for value in (
                                            raw_ev.preview_id, raw_ev.attempt_id,
                                            raw_ev.tool_use_id,
                                        )
                                    )
                                    or (
                                        raw_ev.generation_epoch is not None
                                        and (
                                            not isinstance(raw_ev.generation_epoch, int)
                                            or isinstance(raw_ev.generation_epoch, bool)
                                            or raw_ev.generation_epoch != generation_epoch
                                        )
                                    )
                                ):
                                    continue
                                previous_preview = active_tool_previews.get(raw_ev.preview_id)
                                if (
                                    previous_preview is not None
                                    and raw_ev.revision <= previous_preview.revision
                                ):
                                    continue
                                if (
                                    raw_ev.state == "generating"
                                    and raw_ev.preview_id not in active_tool_previews
                                    and len(active_tool_previews) >= 8
                                ):
                                    continue
                                preview = replace(
                                    raw_ev,
                                    generation_epoch=generation_epoch,
                                    path=raw_ev.path[:PREVIEW_PATH_LIMIT],
                                    content=raw_ev.content[-PREVIEW_CONTENT_LIMIT:],
                                    truncated=bool(raw_ev.truncated)
                                    or len(raw_ev.content) > PREVIEW_CONTENT_LIMIT,
                                )
                                try:
                                    preview.path.encode("utf-8")
                                    preview.content.encode("utf-8")
                                except UnicodeEncodeError:
                                    continue
                                if preview.state == "discarded":
                                    active_tool_previews.pop(preview.preview_id, None)
                                else:
                                    active_tool_previews[preview.preview_id] = preview
                                yield preview
                                continue
                            if not getattr(self.provider, "owns_retry_after_admission", False):
                                record_provider_retry_after(self.provider, raw_ev)
                            if isinstance(raw_ev, ProviderGenerationResetEvent):
                                for preview in discard_tool_previews():
                                    yield preview
                                if (
                                    self._execution_context is not None
                                    and self._execution_context.terminal
                                ):
                                    # A terminal reset closes the generation
                                    # authority.  A provider that emits a late
                                    # reset cannot create a second terminal.
                                    continue
                                terminal_error_message = ""
                                terminal_error_code = ""
                                terminal_failure_kind = ""
                                if raw_ev.terminal:
                                    terminal_provider = str(
                                        self.config.provider_id
                                        or getattr(self.provider, "provider_id", "")
                                        or getattr(self.provider, "provider_name", "")
                                        or ""
                                    )
                                    raw_terminal_code = str(
                                        raw_ev.terminal_error_code or "ensemble_fixed_error"
                                    )
                                    terminal_status_code = (
                                        int(raw_terminal_code)
                                        if raw_terminal_code.isdigit()
                                        else None
                                    )
                                    classified_terminal_failure = classify_provider_error(
                                        provider_name=terminal_provider,
                                        status_code=terminal_status_code,
                                        raw_code=raw_terminal_code,
                                        message=raw_ev.terminal_error_message,
                                    )
                                    terminal_failure_kind = classified_terminal_failure.value
                                    terminal_error_code = safe_provider_failure_code(
                                        raw_terminal_code,
                                        terminal_failure_kind,
                                    )
                                    terminal_error_message = _safe_provider_terminal_message(
                                        classified_terminal_failure,
                                        raw_terminal_code,
                                    )
                                if self._execution_context is not None:
                                    reset_event = self._execution_context.begin_generation_reset(
                                        raw_ev.from_role,
                                        raw_ev.to_role,
                                        raw_ev.safe_reason,
                                        terminal=raw_ev.terminal,
                                        terminal_text_snapshot=(raw_ev.terminal_text_snapshot),
                                        terminal_error_message=terminal_error_message,
                                        terminal_http_status=raw_ev.terminal_http_status,
                                        terminal_error_code=terminal_error_code,
                                        terminal_failure_kind=terminal_failure_kind,
                                    )
                                else:
                                    reset_event = AnswerGenerationResetEvent(
                                        old_generation_epoch=generation_epoch,
                                        new_generation_epoch=generation_epoch + 1,
                                        from_role=raw_ev.from_role,
                                        to_role=raw_ev.to_role,
                                        safe_reason=raw_ev.safe_reason,
                                        sequence=last_provider_sequence + 1,
                                        terminal=raw_ev.terminal,
                                        terminal_text_snapshot=(raw_ev.terminal_text_snapshot),
                                        terminal_error_message=terminal_error_message,
                                        terminal_error_code=terminal_error_code,
                                        terminal_failure_kind=terminal_failure_kind,
                                        terminal_http_status=raw_ev.terminal_http_status,
                                    )
                                generation_epoch = reset_event.new_generation_epoch
                                last_provider_sequence = reset_event.sequence
                                assistant_text_parts.clear()
                                attempt_reasoning_parts.clear()
                                final_text_parts.clear()
                                tool_calls.clear()
                                pending_tools.clear()
                                pending_tool_events.clear()
                                seen_tool_use_ids.clear()
                                tool_argument_progress.clear()
                                final_reasoning_parts.clear()
                                iter_reasoning_content = None
                                iter_reasoning_tokens = 0
                                iter_thinking_signature = None
                                iter_provider_replay = None
                                reasoning_started_at_ms = 0
                                attempt_user_visible_emitted = False
                                text_presentation_decided = False
                                _got_done_event = False
                                provider_done_for_log = None
                                provider_error = None
                                provider_error_for_log = None
                                yield reset_event
                                if raw_ev.terminal:
                                    raw_ev = provider_usage_delta.consume(raw_ev)
                                    terminal_generation_reset_event = reset_event
                                    terminal_model = str(self.config.model_id or "")
                                    terminal_usage = normalize_provider_usage(
                                        raw_ev,
                                        default_provider=terminal_provider,
                                        default_model=terminal_model,
                                        completed_at_ms=0,
                                    )
                                    total_input_tokens += terminal_usage.input_tokens
                                    total_output_tokens += terminal_usage.output_tokens
                                    total_reasoning_tokens += terminal_usage.reasoning_tokens
                                    total_cached_tokens += terminal_usage.cache_read_tokens
                                    total_cache_write_tokens += terminal_usage.cache_write_tokens
                                    total_billed_cost += (
                                        terminal_usage.billed_cost_nanos / 1_000_000_000
                                    )
                                    total_missing_cost_entries += (
                                        terminal_usage.missing_usage_entries
                                    )
                                    terminal_rows = [
                                        dict(row)
                                        for row in raw_ev.model_usage_breakdown
                                        if isinstance(row, dict)
                                    ]
                                    turn_model_usage_breakdown.extend(terminal_rows)
                                    for item in terminal_usage.items:
                                        if (
                                            item.cost_source == "provider_billed"
                                            or item.billed_cost_nanos > 0
                                        ):
                                            total_provider_billed_entries += 1
                                        else:
                                            total_unbilled_entries += 1
                                        if self._usage_tracker and self._session_key:
                                            self._usage_tracker.add(
                                                self._session_key,
                                                input_tokens=item.input_tokens,
                                                output_tokens=item.output_tokens,
                                                model_id=item.model,
                                                cache_read_tokens=item.cache_read_tokens,
                                                cache_write_tokens=item.cache_write_tokens,
                                                billed_cost=(
                                                    item.billed_cost_nanos / 1_000_000_000
                                                ),
                                                provider=item.provider,
                                                cost_source=item.cost_source,
                                            )
                                    _accumulate_turn_cost(
                                        raw_ev,
                                        default_provider=terminal_provider,
                                        default_model=terminal_model,
                                    )
                                    cost_receipt_counted = True
                                    if terminal_usage.items:
                                        last_item = terminal_usage.items[-1]
                                        last_actual_provider = last_item.provider
                                        last_actual_model = last_item.model
                                    if isinstance(raw_ev.ensemble_trace, dict):
                                        ensemble_request_count_baseline = (
                                            _merge_ensemble_request_count(
                                                raw_ev.ensemble_trace,
                                                ensemble_request_count_baseline,
                                            )
                                        )
                                    provider_error_for_log = ProviderErrorEvent(
                                        message=(
                                            raw_ev.terminal_error_message
                                            or "fixed provider final failure"
                                        ),
                                        code=(raw_ev.terminal_error_code or "ensemble_fixed_error"),
                                        http_status=raw_ev.terminal_http_status,
                                        model_usage_breakdown=terminal_rows,
                                        usage_missing_count=(raw_ev.usage_missing_count),
                                    )
                                    usage_unknown_reason = provider_error_usage_reason(
                                        provider_error_for_log.code
                                    )
                                    if usage_call is not None and not usage_call_terminal:
                                        usage_call_terminal = True
                                        await self._usage_call_finalize(
                                            usage_call,
                                            raw_ev,
                                        )
                                continue

                            raw_generation_epoch = getattr(raw_ev, "generation_epoch", None)
                            if raw_generation_epoch is not None:
                                try:
                                    raw_generation_epoch = int(raw_generation_epoch)
                                except (TypeError, ValueError):
                                    continue
                                if raw_generation_epoch != generation_epoch:
                                    # A late event from a replaced provider
                                    # generation must never repopulate the
                                    # current answer or tool transaction.
                                    continue

                            raw_sequence = getattr(
                                raw_ev,
                                "_turn_execution_sequence",
                                getattr(raw_ev, "sequence", None),
                            )
                            if raw_sequence is None:
                                if self._execution_context is not None:
                                    event_sequence = self._execution_context.next_sequence()
                                else:
                                    last_provider_sequence += 1
                                    event_sequence = last_provider_sequence
                            else:
                                try:
                                    event_sequence = int(raw_sequence)
                                except (TypeError, ValueError):
                                    continue
                                if event_sequence <= last_provider_sequence:
                                    continue
                                last_provider_sequence = event_sequence
                            if self._execution_context is not None and not bool(
                                getattr(
                                    raw_ev,
                                    "_turn_execution_accepted",
                                    False,
                                )
                            ):
                                if isinstance(raw_ev, ProviderHeartbeatEvent):
                                    meaningful = bool(raw_ev.upstream_activity)
                                    provenance: Any = {
                                        "upstream_activity": meaningful,
                                        "synthetic": not meaningful,
                                    }
                                elif isinstance(raw_ev, ProviderEnsembleProgressEvent):
                                    meaningful = False
                                    provenance = {"synthetic": True}
                                else:
                                    meaningful = True
                                    provenance = "upstream"
                                if not self._execution_context.accept_event(
                                    generation_epoch,
                                    event_sequence,
                                    meaningful,
                                    provenance,
                                ):
                                    continue

                            if (
                                (
                                    not isinstance(
                                        raw_ev, (ProviderErrorEvent, ProviderDomainActivityEvent),
                                    )
                                    or isinstance(raw_ev, ProviderErrorEvent)
                                    and raw_ev.tool_argument_rejection is not None
                                )
                                and (
                                    not getattr(self.provider, "owns_retry_after_admission", False)
                                    or dispatch_evidence.physical_started
                                )
                            ):
                                # Provider.chat commonly returns an async
                                # generator before it performs network I/O.
                                # Confirm application only once the request
                                # produces a real event; a first-pull failure
                                # leaves the claimed steer promotable.
                                await _mark_staged_pending_inputs_applied(
                                    iteration=iterations,
                                    model_call_id=call_id,
                                )
                                if self._pending_durable_compaction_event is not None:
                                    pending_event = self._pending_durable_compaction_event
                                    # Clear before yielding: if the consumer closes
                                    # immediately after persisting this event, the
                                    # wrapper must not emit a second terminal state.
                                    self._pending_durable_compaction_event = None
                                    self._pending_durable_compaction_source = None
                                    yield pending_event
                            if first_event_at is None:
                                first_event_at = time.monotonic()
                            if isinstance(raw_ev, ProviderDomainActivityEvent):
                                activity_phase = _normalize_provider_activity_phase(raw_ev.phase)
                                if activity_phase in {"fallback", "retry_wait", "retrying"}:
                                    # Selector may reject a provisional stream
                                    # locally, outside the physical observer.
                                    # Revoke its draft before showing recovery.
                                    for preview in discard_tool_previews():
                                        yield preview
                                if activity_phase == "reasoning":
                                    if reasoning_activity_started_at_ms == 0:
                                        reasoning_activity_started_at_ms = (
                                            max(0, raw_ev.started_at) or time.time_ns() // 1_000_000
                                        )
                                    last_reasoning_activity_pulse_at = time.monotonic()
                                yield ProviderActivityEvent(
                                    schema_version=1,
                                    activity_id=provider_activity_id,
                                    model=self._provider_activity_model(
                                        getattr(raw_ev, "model", "")
                                    ),
                                    phase=activity_phase,
                                    from_model=getattr(raw_ev, "from_model", ""),
                                    reason=_normalize_provider_activity_reason(raw_ev.reason),
                                    http_status=raw_ev.http_status,
                                    retry_attempt=max(0, raw_ev.retry_attempt),
                                    retry_limit=max(0, raw_ev.retry_limit),
                                    retry_after_ms=max(0, raw_ev.retry_after_ms),
                                    started_at=max(0, raw_ev.started_at),
                                    heartbeat=bool(raw_ev.heartbeat),
                                )

                            elif isinstance(raw_ev, ProviderTextDelta):
                                if raw_ev.text and not router_model_call_id:
                                    router_model_call_id = call_id
                                    router_iteration = iterations
                                if raw_ev.text:
                                    reasoning_end = _finish_reasoning_block("completed")
                                    if reasoning_end is not None:
                                        yield reasoning_end
                                assistant_text_parts.append(raw_ev.text)
                                if raw_ev.text:
                                    attempt_user_visible_emitted = True
                                    attempt_irreversible_output_emitted = True
                                    turn_image_retry_barrier_crossed = True
                                if text_presentation_decided:
                                    # A tool already appeared this call, so all
                                    # text here is intermediate narration.
                                    yield TextDeltaEvent(
                                        text=raw_ev.text,
                                        presentation="intermediate",
                                        generation_epoch=generation_epoch,
                                        model_call_id=call_id,
                                        iteration=iterations,
                                    )
                                else:
                                    # No tool has appeared yet. Stream the text live,
                                    # token by token, as the answer rather than
                                    # holding it until the call ends: buffering froze
                                    # the Web UI for the whole generation on plain
                                    # (no-tool) Q&A, which is the common case on any
                                    # tools-capable model (issue #358). If a tool
                                    # later appears this call, subsequent text flips
                                    # to "intermediate" above; the few pre-tool tokens
                                    # already shown as answer are a deliberate,
                                    # harmless trade for live output.
                                    yield TextDeltaEvent(
                                        text=raw_ev.text,
                                        presentation="answer",
                                        generation_epoch=generation_epoch,
                                        model_call_id=call_id,
                                        iteration=iterations,
                                    )

                            elif isinstance(raw_ev, ProviderReasoningDelta):
                                # Reasoning is the model's thinking, not the
                                # answer: re-emit as ThinkingEvent and keep it
                                # out of assistant_text_parts. The joined text
                                # still arrives via DoneEvent.reasoning_content.
                                if not raw_ev.text:
                                    continue
                                attempt_reasoning_parts.append(raw_ev.text)
                                if not router_model_call_id:
                                    router_model_call_id = call_id
                                    router_iteration = iterations
                                if not reasoning_block_id:
                                    reasoning_started_at_ms = time.time_ns() // 1_000_000
                                    active_reasoning_block_index = reasoning_block_index
                                    reasoning_block_index += 1
                                    reasoning_block_id = (
                                        f"reasoning-{iterations}-{_call_attempt}-"
                                        f"{active_reasoning_block_index}"
                                    )
                                    yield ThinkingStartEvent(
                                        block_id=reasoning_block_id,
                                        block_index=active_reasoning_block_index,
                                        started_at=reasoning_started_at_ms,
                                        generation_epoch=generation_epoch,
                                        model_call_id=call_id,
                                        iteration=iterations,
                                    )
                                # Bare providers reach Agent without the
                                # selector's pre-text buffer. This thinking
                                # delta therefore crosses the live-client
                                # boundary immediately and cannot later be
                                # discarded in favour of another attempt.
                                attempt_irreversible_output_emitted = True
                                turn_image_retry_barrier_crossed = True
                                now_monotonic = time.monotonic()
                                first_reasoning_activity = reasoning_activity_started_at_ms == 0
                                if first_reasoning_activity:
                                    reasoning_activity_started_at_ms = time.time_ns() // 1_000_000
                                if (
                                    first_reasoning_activity
                                    or now_monotonic - last_reasoning_activity_pulse_at
                                    >= _PROVIDER_REASONING_PULSE_INTERVAL_SECONDS
                                ):
                                    yield ProviderActivityEvent(
                                        activity_id=provider_activity_id,
                                        model=self._provider_activity_model(),
                                        phase="reasoning",
                                        reason="initial",
                                        retry_attempt=_retry_attempt,
                                        retry_limit=_fallback.max_retries,
                                        started_at=reasoning_activity_started_at_ms,
                                        heartbeat=not first_reasoning_activity,
                                    )
                                    last_reasoning_activity_pulse_at = now_monotonic
                                yield ThinkingEvent(
                                    text=raw_ev.text,
                                    started_at=reasoning_started_at_ms,
                                    block_id=reasoning_block_id,
                                    block_index=active_reasoning_block_index,
                                    generation_epoch=generation_epoch,
                                    model_call_id=call_id,
                                    iteration=iterations,
                                )

                            elif isinstance(raw_ev, ProviderToolUseStart):
                                reasoning_end = _finish_reasoning_block("completed")
                                if reasoning_end is not None:
                                    yield reasoning_end
                                if not tools_supported_for_call:
                                    if (
                                        max_iterations_finalization_pending
                                        or tool_failure_finalization_pending
                                    ):
                                        ignored_post_delivery_tool_use = True
                                    continue
                                if (
                                    not isinstance(raw_ev.tool_use_id, str)
                                    or not raw_ev.tool_use_id.strip()
                                    or not isinstance(raw_ev.tool_name, str)
                                    or not raw_ev.tool_name.strip()
                                    or raw_ev.tool_use_id in seen_tool_use_ids
                                ):
                                    provider_error = ProviderErrorEvent(
                                        message=(
                                            "Provider emitted a duplicate or invalid "
                                            "tool identity in one response"
                                        ),
                                        code="provider_protocol_error",
                                    )
                                    provider_error_for_log = provider_error
                                    _got_error = True
                                    pending_tools.clear()
                                    tool_calls.clear()
                                    pending_tool_events.clear()
                                    tool_argument_progress.clear()
                                    break
                                seen_tool_use_ids.add(raw_ev.tool_use_id)
                                # A tool follows, so any further text this call is
                                # intermediate narration between tools, not the answer.
                                text_presentation_decided = True
                                pending_tools[raw_ev.tool_use_id] = _StreamAccumulator(
                                    tool_use_id=raw_ev.tool_use_id,
                                    tool_name=raw_ev.tool_name,
                                    synthetic_from_text=raw_ev.synthetic_from_text,
                                )
                                pending_tool_events.append(
                                    ToolUseStartEvent(
                                        tool_use_id=raw_ev.tool_use_id,
                                        tool_name=raw_ev.tool_name,
                                        synthetic_from_text=raw_ev.synthetic_from_text,
                                        started_at=int(time.time() * 1000),
                                        generation_epoch=generation_epoch,
                                    )
                                )
                                if self._execution_context is not None:
                                    self._execution_context.open_tool_buffer(
                                        raw_ev.tool_use_id
                                    ).append(pending_tool_events[-1])

                            elif isinstance(raw_ev, ProviderToolUseDelta):
                                reasoning_end = _finish_reasoning_block("completed")
                                if reasoning_end is not None:
                                    yield reasoning_end
                                if not tools_supported_for_call:
                                    continue
                                delta_tool_use_id = raw_ev.tool_use_id
                                acc = (
                                    pending_tools.get(delta_tool_use_id)
                                    if isinstance(delta_tool_use_id, str)
                                    and delta_tool_use_id.strip()
                                    else None
                                )
                                if acc is None or not isinstance(raw_ev.json_fragment, str):
                                    provider_error = ProviderErrorEvent(
                                        message=(
                                            "Provider emitted a tool argument delta without "
                                            "a matching active tool call"
                                        ),
                                        code="provider_protocol_error",
                                    )
                                    provider_error_for_log = provider_error
                                    _got_error = True
                                    pending_tools.clear()
                                    tool_calls.clear()
                                    pending_tool_events.clear()
                                    tool_argument_progress.clear()
                                    break
                                json_fragment = raw_ev.json_fragment
                                acc.json_buf.append(json_fragment)
                                acc.json_chars += len(json_fragment)
                                if json_fragment:
                                    pending_tool_events.append(
                                        ToolUseDeltaEvent(
                                            tool_use_id=raw_ev.tool_use_id,
                                            json_fragment=json_fragment,
                                            generation_epoch=generation_epoch,
                                        )
                                    )
                                    if self._execution_context is not None:
                                        self._execution_context.open_tool_buffer(
                                            raw_ev.tool_use_id
                                        ).append(pending_tool_events[-1])
                                if tool_argument_progress.record(
                                    raw_ev.tool_use_id, json_fragment,
                                ):
                                    yield RunHeartbeatEvent(
                                        phase="llm_tool_arguments",
                                        elapsed_ms=int((time.monotonic() - call_started_at) * 1000),
                                        idle_ms=0,
                                        # Keep the pending tool identity private
                                        # until a legal DoneEvent commits the
                                        # generation. This remains a transport
                                        # liveness signal only.
                                        message="Receiving tool arguments",
                                        generation_epoch=generation_epoch,
                                    )

                            elif isinstance(raw_ev, ToolUseEndEvent):
                                reasoning_end = _finish_reasoning_block("completed")
                                if reasoning_end is not None:
                                    yield reasoning_end
                                if not tools_supported_for_call:
                                    if (
                                        max_iterations_finalization_pending
                                        or tool_failure_finalization_pending
                                    ):
                                        ignored_post_delivery_tool_use = True
                                    continue
                                end_tool_use_id = raw_ev.tool_use_id
                                if isinstance(end_tool_use_id, str) and end_tool_use_id.strip():
                                    acc = pending_tools.pop(end_tool_use_id, None)
                                    tool_argument_progress.finish(end_tool_use_id)
                                else:
                                    acc = None
                                if acc is None:
                                    provider_error = ProviderErrorEvent(
                                        message=(
                                            "Provider ended a tool call without one "
                                            "matching start event"
                                        ),
                                        code="provider_protocol_error",
                                    )
                                    provider_error_for_log = provider_error
                                    _got_error = True
                                    pending_tools.clear()
                                    tool_calls.clear()
                                    pending_tool_events.clear()
                                    tool_argument_progress.clear()
                                    break
                                invalid_arguments = not isinstance(raw_ev.arguments, dict)
                                if not invalid_arguments:
                                    try:
                                        json.dumps(raw_ev.arguments, allow_nan=False)
                                    except (OverflowError, RecursionError, TypeError, ValueError):
                                        invalid_arguments = True
                                if (
                                    not isinstance(raw_ev.tool_name, str)
                                    or not raw_ev.tool_name.strip()
                                    or raw_ev.tool_name != acc.tool_name
                                    or invalid_arguments
                                ):
                                    provider_error = ProviderErrorEvent(
                                        message=(
                                            "Provider ended a tool call with inconsistent "
                                            "identity or invalid arguments"
                                        ),
                                        code="provider_protocol_error",
                                    )
                                    provider_error_for_log = provider_error
                                    _got_error = True
                                    pending_tools.clear()
                                    tool_calls.clear()
                                    pending_tool_events.clear()
                                    tool_argument_progress.clear()
                                    break
                                # ToolUseEndEvent is the provider boundary's
                                # canonical, validated argument object.  Do not
                                # reparse provisional deltas here: that would
                                # undo provider-specific repair and can replace
                                # authoritative terminal arguments with a
                                # malformed ``_raw`` fallback.
                                arguments = raw_ev.arguments
                                synthetic_from_text = (
                                    acc.synthetic_from_text
                                    if acc is not None
                                    else raw_ev.synthetic_from_text
                                )
                                tool_calls.append(
                                    ToolCall(
                                        tool_use_id=raw_ev.tool_use_id,
                                        tool_name=raw_ev.tool_name,
                                        arguments=arguments,
                                        synthetic_from_text=synthetic_from_text,
                                    )
                                )
                                pending_tool_events.append(
                                    EngineToolUseEndEvent(
                                        tool_use_id=raw_ev.tool_use_id,
                                        tool_name=raw_ev.tool_name,
                                        arguments=dict(arguments),
                                        synthetic_from_text=synthetic_from_text,
                                        generation_epoch=generation_epoch,
                                    )
                                )
                                if self._execution_context is not None:
                                    self._execution_context.open_tool_buffer(
                                        raw_ev.tool_use_id
                                    ).append(pending_tool_events[-1])

                            elif isinstance(raw_ev, ProviderDoneEvent):
                                # Call ended. All text was already streamed live as
                                # it arrived, so there is nothing held to flush here.
                                if _got_done_event:
                                    # One physical stream owns one receipt. A
                                    # malformed adapter repeating Done must not
                                    # duplicate either legacy or ledger totals.
                                    continue
                                provider_done_for_log = raw_ev
                                raw_ev = provider_usage_delta.consume(raw_ev)
                                self._current_request_execution = execution_from_evidence(
                                    {
                                        "model": raw_ev.model,
                                        "provider": raw_ev.provider,
                                        "ensemble_trace": raw_ev.ensemble_trace,
                                        "execution_legs": self.config.metadata.get(
                                            "execution_legs"
                                        ),
                                    },
                                    request_identity=self._active_execution_identity(),
                                )
                                _got_done_event = True
                                if keepalive_stable_history and self._session_key:
                                    try:
                                        self._prompt_cache_keepalive_candidate = (
                                            PromptCacheKeepaliveCandidate(
                                                session_key=self._session_key,
                                                provider=self.provider,
                                                provider_id=str(
                                                    getattr(
                                                        self.provider,
                                                        "active_provider_id",
                                                        "",
                                                    )
                                                    or self.config.provider_id
                                                    or getattr(
                                                        self.provider,
                                                        "provider_id",
                                                        "",
                                                    )
                                                    or getattr(
                                                        self.provider,
                                                        "provider_name",
                                                        "",
                                                    )
                                                    or ""
                                                ),
                                                model=str(
                                                    raw_ev.model or self.config.model_id or ""
                                                ),
                                                messages=keepalive_stable_history,
                                                tools=tuple(
                                                    copy.deepcopy(provider_tools_for_call or [])
                                                ),
                                                config=call_chat_cfg.model_copy(deep=True),
                                            )
                                        )
                                    except Exception:
                                        # Snapshotting is strictly optional and
                                        # must never change a real user turn.
                                        self._prompt_cache_keepalive_candidate = None
                                physical_usage_provider = str(
                                    getattr(
                                        raw_ev,
                                        "_opensquilla_usage_provider",
                                        "",
                                    )
                                    or ""
                                )
                                physical_usage_model = str(
                                    getattr(raw_ev, "_opensquilla_usage_model", "")
                                    or raw_ev.model
                                    or self.config.model_id
                                    or ""
                                )
                                executed_provider_id = str(
                                    physical_usage_provider
                                    or getattr(raw_ev, "provider", "")
                                    or getattr(self.provider, "active_provider_id", "")
                                    or self.config.provider_id
                                    or getattr(self.provider, "provider_id", "")
                                    or getattr(self.provider, "provider_name", "")
                                    or ""
                                )
                                if usage_call is not None and not usage_call_terminal:
                                    # A malformed provider that emits duplicate Done
                                    # events still finalizes this call envelope once.
                                    usage_call_terminal = True
                                    await self._usage_call_finalize(usage_call, raw_ev)
                                iter_input_tokens = raw_ev.input_tokens
                                iter_output_tokens = raw_ev.output_tokens
                                iter_reasoning_tokens = raw_ev.reasoning_tokens
                                iter_reasoning_content = raw_ev.reasoning_content
                                iter_thinking_signature = raw_ev.thinking_signature
                                iter_provider_replay = raw_ev.provider_replay
                                if (
                                    self.config.metadata.get("reasoning_replay_context_rebuilt")
                                    and not replay_boundary_notified
                                ):
                                    replay_boundary_notified = True
                                    yield WarningEvent(
                                        code="reasoning_replay_context_rebuilt",
                                        message=(
                                            "Historical reasoning is unavailable for this "
                                            "interface. Continuing with recorded conversation "
                                            "and tool results "
                                            "in a new model context."
                                        ),
                                    )
                                total_billed_cost += raw_ev.billed_cost
                                total_input_tokens += raw_ev.input_tokens
                                total_output_tokens += raw_ev.output_tokens
                                total_reasoning_tokens += raw_ev.reasoning_tokens
                                total_cached_tokens += raw_ev.cached_tokens
                                total_cache_write_tokens += raw_ev.cache_write_tokens
                                total_missing_cost_entries += _usage_int(
                                    getattr(raw_ev, "usage_missing_count", 0)
                                )
                                usage_breakdown = getattr(
                                    raw_ev,
                                    "model_usage_breakdown",
                                    None,
                                )
                                valid_usage_breakdown = (
                                    [
                                        dict(usage_row)
                                        for usage_row in usage_breakdown
                                        if isinstance(usage_row, dict)
                                    ]
                                    if isinstance(usage_breakdown, list)
                                    else []
                                )
                                usage_source_rows = (
                                    valid_usage_breakdown
                                    if valid_usage_breakdown
                                    else [
                                        {
                                            "cost_source": getattr(
                                                raw_ev,
                                                "cost_source",
                                                "none",
                                            ),
                                            "billed_cost": raw_ev.billed_cost,
                                            "billing_receipt": getattr(
                                                raw_ev,
                                                "billing_receipt",
                                                None,
                                            ),
                                        }
                                    ]
                                )
                                for usage_source_row in usage_source_rows:
                                    usage_source = (
                                        str(
                                            usage_source_row.get("cost_source")
                                            or usage_source_row.get("costSource")
                                            or "none"
                                        )
                                        .strip()
                                        .lower()
                                    )
                                    usage_receipt = usage_source_row.get(
                                        "billing_receipt",
                                        usage_source_row.get("billingReceipt"),
                                    )
                                    if isinstance(usage_receipt, dict):
                                        receipt_status = (
                                            str(usage_receipt.get("status") or "").strip().lower()
                                        )
                                    else:
                                        receipt_status = (
                                            str(getattr(usage_receipt, "status", "") or "")
                                            .strip()
                                            .lower()
                                        )
                                    legacy_billed_cost = _usage_float(
                                        usage_source_row.get(
                                            "billed_cost",
                                            usage_source_row.get("billedCost", 0.0),
                                        )
                                    )
                                    if usage_source == "mixed":
                                        total_provider_billed_entries += 1
                                        total_unbilled_entries += 1
                                    elif (
                                        usage_source
                                        in {
                                            "provider_billed",
                                            "openrouter_usage",
                                        }
                                        or receipt_status == "confirmed"
                                        # Compatibility bridge for adapters and
                                        # test doubles predating native receipts.
                                        # Zero remains ambiguous and therefore
                                        # requires an explicit source/receipt.
                                        or legacy_billed_cost > 0.0
                                    ):
                                        total_provider_billed_entries += 1
                                    else:
                                        total_unbilled_entries += 1
                                _accumulate_turn_cost(
                                    raw_ev,
                                    default_provider=executed_provider_id,
                                    default_model=physical_usage_model,
                                )
                                cost_receipt_counted = True
                                if physical_usage_model:
                                    last_actual_model = physical_usage_model
                                last_actual_provider = executed_provider_id
                                # Usage/cost accounting is billed-attempt based: discarded
                                # invalid responses still consumed provider tokens, but
                                # they must not be appended to conversation history or the
                                # live context-window gauge below.
                                if valid_usage_breakdown:
                                    turn_model_usage_breakdown.extend(valid_usage_breakdown)
                                else:
                                    # Auxiliary image receipts can share this
                                    # turn. Retain the primary contribution too,
                                    # instead of reporting only auxiliary rows.
                                    turn_model_usage_breakdown.extend(
                                        _normalized_usage_breakdown_rows(
                                            raw_ev,
                                            normalize_provider_usage(
                                                raw_ev,
                                                default_provider=executed_provider_id,
                                                default_model=physical_usage_model,
                                                completed_at_ms=0,
                                                resolve_estimates=False,
                                            ),
                                        )
                                    )
                                if self._usage_tracker and self._session_key:
                                    # Forward the provider's real per-call billed_cost so
                                    # the per-model breakdown can show actual numbers
                                    # instead of the cache-blind pricing-table estimate.
                                    # See engine/usage.py:ModelUsage.billed_cost and
                                    # gateway/rpc_usage.py:_reconcile_breakdown_to_row
                                    # (the pro-rate fallback now skips when items
                                    # already carry real billed totals).
                                    if valid_usage_breakdown:
                                        for usage_row in valid_usage_breakdown:
                                            cache_read = (
                                                usage_row.get("cache_read_tokens")
                                                if "cache_read_tokens" in usage_row
                                                else usage_row.get("cached_tokens")
                                            )
                                            self._usage_tracker.add(
                                                self._session_key,
                                                input_tokens=_usage_int(
                                                    usage_row.get("input_tokens") or 0
                                                ),
                                                output_tokens=_usage_int(
                                                    usage_row.get("output_tokens") or 0
                                                ),
                                                model_id=str(
                                                    usage_row.get("model")
                                                    or physical_usage_model
                                                    or ""
                                                ),
                                                cache_read_tokens=_usage_int(cache_read or 0),
                                                cache_write_tokens=_usage_int(
                                                    usage_row.get("cache_write_tokens") or 0
                                                ),
                                                billed_cost=_usage_float(
                                                    usage_row.get("billed_cost") or 0.0
                                                ),
                                                provider=str(
                                                    usage_row.get("provider")
                                                    or physical_usage_provider
                                                    or executed_provider_id
                                                ),
                                                cost_source=str(
                                                    usage_row.get("cost_source")
                                                    or usage_row.get("costSource")
                                                    or "none"
                                                ),
                                            )
                                    else:
                                        self._usage_tracker.add(
                                            self._session_key,
                                            input_tokens=raw_ev.input_tokens,
                                            output_tokens=raw_ev.output_tokens,
                                            model_id=physical_usage_model,
                                            cache_read_tokens=raw_ev.cached_tokens,
                                            cache_write_tokens=raw_ev.cache_write_tokens,
                                            billed_cost=raw_ev.billed_cost,
                                            provider=executed_provider_id,
                                            cost_source=getattr(raw_ev, "cost_source", "none"),
                                        )
                                ensemble_trace = getattr(raw_ev, "ensemble_trace", None)
                                if isinstance(ensemble_trace, dict):
                                    ensemble_request_count_baseline = _merge_ensemble_request_count(
                                        ensemble_trace,
                                        ensemble_request_count_baseline,
                                    )
                                    if tool_calls:
                                        ensemble_continuation_request_count = (
                                            ensemble_request_count_baseline
                                        )
                                        ensemble_continuation_provider = self.provider

                            elif isinstance(raw_ev, ProviderErrorEvent):
                                raw_ev = provider_usage_delta.consume(raw_ev)
                                provider_error_for_log = raw_ev
                                ensemble_trace = getattr(raw_ev, "ensemble_trace", None)
                                if isinstance(ensemble_trace, dict):
                                    ensemble_request_count_baseline = _merge_ensemble_request_count(
                                        ensemble_trace,
                                        ensemble_request_count_baseline,
                                    )
                                pending_tool_events.clear()
                                usage_unknown_reason = provider_error_usage_reason(raw_ev.code)
                                known_usage_receipt = has_known_provider_usage_receipt(raw_ev)
                                error_usage: UsageCallResult | None = None
                                if known_usage_receipt and not cost_receipt_counted:
                                    usage_default_provider = (
                                        usage_call.provider
                                        if usage_call is not None
                                        else str(
                                            self.config.provider_id
                                            or getattr(
                                                self.provider,
                                                "provider_name",
                                                "",
                                            )
                                            or ""
                                        )
                                    )
                                    usage_default_model = (
                                        usage_call.model
                                        if usage_call is not None
                                        else str(self.config.model_id or "")
                                    )
                                    # Price discovery may perform synchronous network I/O.
                                    # Preserve the canonical estimate without blocking turns.
                                    try:
                                        error_usage = await asyncio.to_thread(
                                            normalize_provider_usage,
                                            raw_ev,
                                            default_provider=usage_default_provider,
                                            default_model=usage_default_model,
                                            completed_at_ms=time.time_ns() // 1_000_000,
                                        )
                                    except asyncio.CancelledError:
                                        if usage_call is not None and not usage_call_terminal:
                                            # Cancellation must retain received receipts without
                                            # waiting for optional network price discovery.
                                            cancelled_usage = normalize_provider_usage(
                                                raw_ev,
                                                default_provider=usage_default_provider,
                                                default_model=usage_default_model,
                                                completed_at_ms=time.time_ns() // 1_000_000,
                                                resolve_estimates=False,
                                            )
                                            usage_call_terminal = True
                                            await self._usage_call_finalize(
                                                usage_call, raw_ev,
                                                normalized_result=cancelled_usage,
                                            )
                                        raise
                                if (
                                    usage_call is not None
                                    and not usage_call_terminal
                                    and known_usage_receipt
                                ):
                                    usage_call_terminal = True
                                    await self._usage_call_finalize(
                                        usage_call,
                                        raw_ev,
                                        normalized_result=error_usage,
                                    )
                                if error_usage is not None:
                                    total_billed_cost += (
                                        error_usage.billed_cost_nanos / 1_000_000_000
                                    )
                                    total_input_tokens += error_usage.input_tokens
                                    total_output_tokens += error_usage.output_tokens
                                    total_reasoning_tokens += error_usage.reasoning_tokens
                                    total_cached_tokens += error_usage.cache_read_tokens
                                    total_cache_write_tokens += error_usage.cache_write_tokens
                                    total_missing_cost_entries += error_usage.missing_usage_entries
                                    canonical_error_rows = _normalized_usage_breakdown_rows(
                                        raw_ev,
                                        error_usage,
                                    )
                                    turn_model_usage_breakdown.extend(canonical_error_rows)
                                    for usage_item in error_usage.items:
                                        usage_model = usage_item.model or "unknown"
                                        if usage_item.cost_source == "mixed":
                                            total_provider_billed_entries += 1
                                            total_unbilled_entries += 1
                                        elif usage_item.cost_source == "provider_billed":
                                            total_provider_billed_entries += 1
                                        else:
                                            total_unbilled_entries += 1
                                        if self._usage_tracker and self._session_key:
                                            self._usage_tracker.add(
                                                self._session_key,
                                                input_tokens=usage_item.input_tokens,
                                                output_tokens=usage_item.output_tokens,
                                                model_id=usage_model,
                                                cache_read_tokens=(usage_item.cache_read_tokens),
                                                cache_write_tokens=(usage_item.cache_write_tokens),
                                                billed_cost=(
                                                    usage_item.billed_cost_nanos / 1_000_000_000
                                                ),
                                                provider=usage_item.provider,
                                                cost_source=usage_item.cost_source,
                                                token_usage_known=usage_item.token_usage_known,
                                            )
                                    _accumulate_turn_cost(
                                        raw_ev,
                                        default_provider=usage_default_provider,
                                        default_model=usage_default_model,
                                    )
                                    if usage_default_model:
                                        last_actual_model = usage_default_model
                                    if usage_default_provider:
                                        last_actual_provider = usage_default_provider
                                    cost_receipt_counted = True
                                    turn_has_error_usage_receipt = True
                                elif (
                                    raw_ev.tool_argument_rejection is not None
                                    and not known_usage_receipt
                                ):
                                    # This completed, rejected generation is still
                                    # a physical request with unknown cost. Keep
                                    # that gap after a later correction succeeds.
                                    total_missing_cost_entries += max(
                                        1, raw_ev.usage_missing_count,
                                    )
                                provider_error = raw_ev
                                _got_error = True
                                break  # break stream loop

                            elif isinstance(raw_ev, ProviderHeartbeatEvent):
                                yield RunHeartbeatEvent(
                                    phase=raw_ev.phase,
                                    message=raw_ev.message,
                                    generation_epoch=generation_epoch,
                                )
                            elif isinstance(raw_ev, ProviderEnsembleProgressEvent):
                                yield EnsembleProgressEvent(
                                    event_type=raw_ev.event_type,
                                    proposer_index=raw_ev.proposer_index,
                                    proposer_label=raw_ev.proposer_label,
                                    proposer_model=raw_ev.proposer_model,
                                    proposer_provider=raw_ev.proposer_provider,
                                    sample_index=raw_ev.sample_index,
                                    elapsed_ms=raw_ev.elapsed_ms,
                                    input_tokens=raw_ev.input_tokens,
                                    output_tokens=raw_ev.output_tokens,
                                    cost_usd=raw_ev.cost_usd,
                                    error=raw_ev.error,
                                    generation_epoch=generation_epoch,
                                )
                        reasoning_end = _finish_reasoning_block(
                            "completed"
                            if _got_done_event or (
                                provider_error is not None
                                and provider_error.tool_argument_rejection is not None
                            )
                            else "error"
                            if provider_error is not None
                            else "interrupted"
                        )
                        if reasoning_end is not None:
                            yield reasoning_end
                    except asyncio.CancelledError:
                        usage_unknown_reason = "cancelled"
                        raise
                    except TimeoutError as exc:
                        reasoning_end = _finish_reasoning_block("error")
                        if reasoning_end is not None:
                            yield reasoning_end
                        enforced_stream_deadline = getattr(
                            exc,
                            _STREAM_DEADLINE_ATTRIBUTE,
                            None,
                        )
                        pending_install_timeout = (
                            enforced_stream_deadline == pending_install_deadline
                            if enforced_stream_deadline is not None
                            else (
                                pending_install_deadline is not None
                                and _loop.time() >= pending_install_deadline
                            )
                        )
                        if (
                            pending_install_deadline is not None
                            and self._pending_durable_compaction_event is not None
                            and pending_install_timeout
                        ):
                            if (
                                enforced_stream_deadline == pending_install_deadline
                                and enforced_stream_deadline is not None
                                and getattr(self.provider, "owns_retry_after_admission", False)
                                and dispatch_evidence.cooling_observed
                                and not dispatch_evidence.physical_started
                                and usage_call is None
                                and (_total_deadline is None or _loop.time() < _total_deadline)
                                and await _recover_pending_cooling_window(
                                    "compaction_deadline_exceeded",
                                )
                            ):
                                _call_attempt += 1
                                continue
                            usage_unknown_reason = "compaction_install_timeout"
                            _notify_call_outcome(
                                ok=False,
                                failure_kind="compaction_install_timeout",
                            )
                            self._terminalize_pending_durable_compaction(
                                status="timed_out",
                                reason="compaction_deadline_exceeded",
                            )
                            yield self._transition(AgentState.ERROR)
                            terminal_error = ErrorEvent(
                                message=(
                                    "Context compaction could not be installed "
                                    "before its absolute deadline."
                                ),
                                code="compaction_deadline_exceeded",
                            )
                            yield terminal_error
                            break
                        # Total-deadline timeout raised by the stream wrapper:
                        # record the failed call, then propagate unchanged.
                        usage_unknown_reason = "total_timeout"
                        _notify_call_outcome(ok=False, failure_kind="total_timeout")
                        raise
                    except ModelRepetitionLoopError as exc:
                        usage_unknown_reason = MODEL_REPETITION_LOOP_CODE
                        _notify_call_outcome(
                            ok=False,
                            failure_kind=MODEL_REPETITION_LOOP_CODE,
                        )
                        self._write_turn_call_log(
                            "turn_policy_decision",
                            action="stop",
                            reason=MODEL_REPETITION_LOOP_CODE,
                            code=MODEL_REPETITION_LOOP_CODE,
                            **exc.detection.log_fields(),
                        )
                        yield self._transition(AgentState.ERROR)
                        terminal_error = ErrorEvent(
                            message=MODEL_REPETITION_LOOP_MESSAGE,
                            code=MODEL_REPETITION_LOOP_CODE,
                        )
                        yield terminal_error
                        break
                    except UsageAccountingUnavailableError as exc:
                        # Usage-ledger admission is an engine control-plane
                        # failure, not an upstream provider exception. Preserve
                        # its stable retryable code for TurnRunner/Gateway.
                        usage_unknown_reason = str(
                            getattr(exc, "code", "usage_accounting_unavailable")
                        )
                        _notify_call_outcome(
                            ok=False,
                            failure_kind=usage_unknown_reason,
                        )
                        reasoning_end = _finish_reasoning_block("error")
                        if reasoning_end is not None:
                            yield reasoning_end
                        exc.bind_replay_safety(
                            no_prior_irreversible_effect=(
                                turn_llm_calls == 1 and not turn_irreversible_effect_started
                            )
                        )
                        raise
                    except _RaisedProviderBoundaryError as exc:
                        # Some SDKs raise from call creation or async iteration
                        # instead of yielding a ProviderErrorEvent.  Only those
                        # two provider-boundary operations are wrapped in this
                        # content-free marker.  Exceptions raised while the
                        # engine applies pending input or processes events stay
                        # internal and propagate unchanged.
                        reasoning_end = _finish_reasoning_block("error")
                        if reasoning_end is not None:
                            yield reasoning_end
                        usage_unknown_reason = "provider_exception"
                        _notify_call_outcome(
                            ok=False,
                            failure_kind=ProviderFailureKind.TRANSPORT_TRANSIENT.value,
                        )
                        provider_error = ProviderErrorEvent(
                            message=(
                                "The connection to the model provider ended before "
                                "the response completed."
                                if attempt_irreversible_output_emitted
                                else ("The connection to the model provider was interrupted.")
                            ),
                            code=(
                                "response_incomplete"
                                if attempt_irreversible_output_emitted
                                else CONNECTION_FAILED_CODE
                                if exc.connection_failed
                                else "request_error"
                            ),
                            recovery_origin=exc.recovery_origin,
                        )
                        provider_error_for_log = provider_error
                        _got_error = True
                    finally:
                        try:
                            if provider_events_stream is not None:
                                provider_stream_closed = await self._close_provider_stream(
                                    provider_events_stream,
                                )
                        finally:
                            stream_close_evidence.reset(close_token)
                        if usage_call is not None and not usage_call_terminal:
                            await self._usage_call_unknown(
                                usage_call,
                                usage_unknown_reason,
                            )
                        if reasoning_only_act_now_for_call is not None and not bool(
                            getattr(
                                self.config,
                                "reasoning_only_act_now",
                                False,
                            )
                        ):
                            reasoning_only_act_now_message = None

                    if _got_error:
                        if not cost_receipt_counted and (
                            provider_error is None
                            or provider_error.tool_argument_rejection is None
                        ):
                            total_missing_cost_entries += max(
                                1, getattr(provider_error, "usage_missing_count", 0),
                            )
                        for preview in discard_tool_previews():
                            yield preview
                    call_duration_ms = int((time.monotonic() - call_started_at) * 1000)
                    _notify_call_outcome(
                        ok=provider_error_for_log is None,
                        failure_kind=(
                            str(provider_error_for_log.code or "provider_error")
                            if provider_error_for_log is not None
                            else ""
                        ),
                    )
                    response_payload = {
                        "call_id": call_id,
                        "iteration": iterations,
                        "attempt": _call_attempt,
                        "duration_ms": call_duration_ms,
                        "text": "".join(assistant_text_parts),
                        "tool_calls": [
                            {
                                "tool_use_id": tc.tool_use_id,
                                "name": tc.tool_name,
                                "arguments": tc.arguments,
                            }
                            for tc in tool_calls
                        ],
                        "got_done_event": _got_done_event,
                    }
                    if provider_done_for_log is not None:
                        usage_payload: dict[str, Any] = {
                            "stop_reason": provider_done_for_log.stop_reason,
                            "input_tokens": provider_done_for_log.input_tokens,
                            "output_tokens": provider_done_for_log.output_tokens,
                            "reasoning_tokens": provider_done_for_log.reasoning_tokens,
                            "cached_tokens": provider_done_for_log.cached_tokens,
                            "cache_write_tokens": provider_done_for_log.cache_write_tokens,
                            "billed_cost": provider_done_for_log.billed_cost,
                            "cost_source": getattr(provider_done_for_log, "cost_source", "none"),
                            "model": provider_done_for_log.model,
                            "provider": str(
                                getattr(provider_done_for_log, "provider", "")
                                or getattr(self.provider, "active_provider_id", "")
                                or self.config.provider_id
                                or getattr(self.provider, "provider_id", "")
                                or getattr(self.provider, "provider_name", "")
                                or ""
                            ),
                        }
                        response_payload["usage"] = usage_payload
                        model_usage_breakdown = getattr(
                            provider_done_for_log,
                            "model_usage_breakdown",
                            None,
                        )
                        if model_usage_breakdown:
                            usage_payload["model_usage_breakdown"] = model_usage_breakdown
                        ensemble_trace = getattr(provider_done_for_log, "ensemble_trace", None)
                        if ensemble_trace:
                            response_payload["ensemble_trace"] = ensemble_trace
                    if provider_error_for_log is not None:
                        response_payload["error"] = {
                            "code": safe_provider_failure_code(
                                provider_error_for_log.code,
                                None,
                            ),
                            "code_chars": len(provider_error_for_log.code),
                            "message_chars": len(provider_error_for_log.message),
                        }
                        self._write_turn_call_log("llm_error", **response_payload)
                    else:
                        self._write_turn_call_log("llm_response", **response_payload)

                    # -- after async for (retry loop level) --
                    if provider_error_for_log is not None and self._execution_context is not None:
                        # A provider/protocol failure invalidates every tool
                        # fragment from this attempt, including the terminal
                        # attempt where no retry will run.
                        self._execution_context.drop_pending_tool_buffers("provider_error")
                    elif not _got_done_event and self._execution_context is not None:
                        self._execution_context.drop_pending_tool_buffers("stream_without_done")
                    if terminal_generation_reset_event is not None:
                        terminal_error = ErrorEvent(
                            message=(
                                terminal_generation_reset_event.terminal_error_message
                                or "The model provider request failed."
                            ),
                            code=(
                                terminal_generation_reset_event.terminal_error_code
                                or "ensemble_fixed_error"
                            ),
                            failure_kind=(
                                terminal_generation_reset_event.terminal_failure_kind
                                or ProviderFailureKind.UNKNOWN.value
                            ),
                            generation_epoch=(terminal_generation_reset_event.new_generation_epoch),
                        )
                        break
                    response_text = "".join(assistant_text_parts)
                    rejection = (
                        provider_error.tool_argument_rejection
                        if provider_error is not None else None
                    )
                    if rejection is not None and not valid_tool_argument_rejection(
                        rejection,
                        tool_names={tool.name for tool in provider_tools_for_call or []},
                    ):
                        rejection = None
                    if rejection is not None:
                        iter_reasoning_content = (
                            iter_reasoning_content or "".join(attempt_reasoning_parts) or None
                        )
                        # Preserve the completed response before budget checks:
                        # accounting may stop continuation, but must not erase it.
                        append_tool_argument_feedback(
                            turn_messages, rejection, visible_text=response_text,
                            reasoning_content=iter_reasoning_content,
                        )
                        if response_text:
                            final_text_parts.append(response_text)
                        if iter_reasoning_content:
                            final_reasoning_parts.append(iter_reasoning_content)
                    terminal_error = _turn_budget_error()
                    if terminal_error is not None:
                        yield self._transition(AgentState.ERROR)
                        yield terminal_error
                        break
                    if tool_failure_finalization_pending and (
                        _got_error or not _got_done_event or not response_text.strip()
                    ):
                        terminal_error = ErrorEvent(
                            message=tool_failure_recovery.terminal_message,
                            code=tool_failure_recovery.terminal_code,
                        )
                        yield self._transition(AgentState.ERROR)
                        yield terminal_error
                        break
                    if (
                        ignored_post_delivery_tool_use
                        and not response_text.strip()
                        # A policy preempt retries this call; emitting the
                        # canned finalization text first would surface it
                        # before the retried attempt's real answer.
                    ):
                        if max_iterations_finalization_pending:
                            response_text = (
                                "I reached the configured iteration limit after completing "
                                "the available tool step. Here is the best partial result so far."
                            )
                        if response_text:
                            assistant_text_parts.append(response_text)
                            attempt_user_visible_emitted = True
                            attempt_irreversible_output_emitted = True
                            turn_image_retry_barrier_crossed = True
                            yield TextDeltaEvent(
                                text=response_text,
                                generation_epoch=generation_epoch,
                            )
                    post_tool_turn = _tail_has_tool_result(request_messages)
                    if (
                        not post_tool_turn
                        and request_turn_messages
                        and reasoning_only_act_now_for_call is not None
                        and request_turn_messages[-1] is reasoning_only_act_now_for_call
                    ):
                        # The reasoning-recovery directive is not
                        # conversation history; empty-response recovery must
                        # still see the post-tool shape of the underlying
                        # turn. A nudge stacked after the tool results is
                        # likewise runtime-injected and must not hide that
                        # shape.
                        tail_index = len(turn_messages) - 1
                        while tail_index >= 0 and _is_runtime_nudge_message(
                            turn_messages[tail_index]
                        ):
                            tail_index -= 1
                        post_tool_turn = tail_index >= 0 and _message_has_tool_result(
                            turn_messages[tail_index]
                        )
                    if not post_tool_turn and any(
                        _is_runtime_nudge_message(item) for item in turn_messages[-4:]
                    ):
                        # Retired directives can remain in existing histories.
                        # They must not hide the post-tool shape from recovery.
                        post_tool_turn = _tail_has_tool_result_ignoring_nudges(turn_messages)
                    stop_reason = (
                        getattr(provider_done_for_log, "stop_reason", None)
                        if provider_done_for_log is not None
                        else None
                    )
                    attempt_classification = _classify_provider_attempt(
                        text=response_text,
                        tool_calls=tool_calls,
                        pending_tools=pending_tools,
                        got_done_event=_got_done_event,
                        stop_reason=stop_reason,
                        reasoning_content=iter_reasoning_content,
                        reasoning_tokens=iter_reasoning_tokens,
                        user_visible_emitted=attempt_user_visible_emitted,
                    )
                    if (
                        stream_replay_request is not None
                        and provider_error is None
                        and attempt_classification.kind == _ProviderAttemptKind.LENGTH_CAPPED
                    ):
                        # A valid capped response follows the existing continuation budget.
                        # Its next request must include the accepted partial and continuation,
                        # rather than replaying the frozen input. Keep the one-recovery limit.
                        stream_replay_request = None
                    if stream_replay_request is not None and (
                        provider_error is not None
                        or attempt_classification.kind != _ProviderAttemptKind.OK
                    ):
                        recovery_error_code = (
                            provider_error.code if provider_error else "incomplete_stream"
                        )
                        recovery_failure_kind = (
                            classify_provider_error(
                                provider_name=getattr(self.provider, "provider_name", ""),
                                status_code=provider_error.http_status or (
                                    int(provider_error.code)
                                    if provider_error.code.isdigit() else None
                                ),
                                raw_code=provider_error.provider_code or provider_error.code,
                                message=provider_error.message,
                            ) if provider_error is not None
                            else ProviderFailureKind.MALFORMED_RESPONSE
                        )
                        if (
                            provider_error is not None
                            and provider_error.recovery_origin == "unknown"
                            and provider_error.code in {"response_incomplete", "request_error"}
                        ):
                            recovery_failure_kind = ProviderFailureKind.UNKNOWN
                        terminal_error = ErrorEvent(
                            message=_safe_provider_terminal_message(
                                recovery_failure_kind, recovery_error_code,
                            ),
                            code=safe_provider_failure_code(
                                recovery_error_code, recovery_failure_kind.value,
                            ),
                            failure_kind=recovery_failure_kind.value,
                            http_status=provider_error.http_status if provider_error else None,
                            generation_epoch=generation_epoch,
                        )
                        yield self._transition(AgentState.ERROR)
                        yield terminal_error
                        break
                    if (
                        tool_failure_finalization_pending
                        and attempt_classification.kind != _ProviderAttemptKind.OK
                    ):
                        terminal_error = ErrorEvent(
                            message=tool_failure_recovery.terminal_message,
                            code=tool_failure_recovery.terminal_code,
                        )
                        yield self._transition(AgentState.ERROR)
                        yield terminal_error
                        break
                    if not _got_error and attempt_classification.kind != _ProviderAttemptKind.OK:
                        terminal_request_input_tokens = _terminal_physical_input_tokens(
                            provider_done_for_log,
                            fallback_input_tokens=iter_input_tokens,
                        )
                        logger.warning(
                            "provider.invalid_response",
                            session_key=self._session_key,
                            model=last_actual_model or self.config.model_id or "",
                            provider=self._provider_log_identity(last_actual_provider),
                            classification=attempt_classification.kind.value,
                            iteration=iterations,
                            call_attempt=_call_attempt,
                            provider_retry_attempt=_retry_attempt,
                            post_tool_turn=post_tool_turn,
                            got_done_event=_got_done_event,
                            stop_reason=stop_reason,
                            iter_input_tokens=iter_input_tokens,
                            terminal_request_input_tokens=terminal_request_input_tokens,
                            iter_output_tokens=iter_output_tokens,
                            iter_reasoning_tokens=iter_reasoning_tokens,
                            reasoning_chars=len(iter_reasoning_content or ""),
                        )
                        large_context_invalid = _is_large_context_invalid_response(
                            attempt_classification.kind,
                            input_tokens=terminal_request_input_tokens,
                        )
                        supports_reasoning_replay = supports_reasoning_prefill_replay(
                            model_capabilities=self.config.model_capabilities,
                            reasoning_content=iter_reasoning_content,
                            thinking_signature=iter_thinking_signature,
                        )
                        reasoning_prefill = reasoning_prefill_decision(
                            global_mode=getattr(
                                self.config,
                                "runtime_recovery_mode",
                                "log",
                            ),
                            mode=getattr(
                                self.config,
                                "reasoning_prefill_recovery_mode",
                                "log",
                            ),
                            attempt_kind=attempt_classification.kind.value,
                            attempted=reasoning_prefill_recovery_attempted,
                            supports_replay=supports_reasoning_replay,
                            reasoning_chars=len(iter_reasoning_content or ""),
                            reasoning_tokens=iter_reasoning_tokens,
                        )
                        if (
                            reasoning_prefill is not None
                            and reasoning_prefill.action == "prefill"
                            and iter_reasoning_content
                        ):
                            turn_messages.append(
                                _build_reasoning_prefill_message(
                                    reasoning_content=iter_reasoning_content,
                                    thinking_signature=iter_thinking_signature,
                                    provider_replay=iter_provider_replay,
                                )
                            )
                            runtime_recovery_scaffolding_pending = True
                            reasoning_prefill_recovery_attempted = True
                            self.config.metadata["reasoning_prefill_recoveries"] = (
                                self.config.metadata.get(
                                    "reasoning_prefill_recoveries",
                                    0,
                                )
                                + 1
                            )
                            self._write_turn_call_log(
                                "runtime_recovery",
                                action="prefill",
                                mode=reasoning_prefill.mode,
                                reason=reasoning_prefill.reason,
                                details=reasoning_prefill.details,
                            )
                            yield WarningEvent(
                                code="provider_reasoning_prefill_continue",
                                message=(
                                    "The provider returned reasoning without visible "
                                    "content; continuing once with the reasoning "
                                    "prefilled."
                                ),
                            )
                            _call_attempt += 1
                            continue

                        reasoning_continuation = reasoning_continuation_decision(
                            global_mode=getattr(
                                self.config,
                                "runtime_recovery_mode",
                                "log",
                            ),
                            mode=getattr(
                                self.config,
                                "reasoning_prefill_recovery_mode",
                                "log",
                            ),
                            attempt_kind=attempt_classification.kind.value,
                            attempted=reasoning_prefill_recovery_attempted,
                            supports_replay=supports_reasoning_replay,
                            provider_reasoning_format=(
                                self.config.model_capabilities.reasoning_format
                                if self.config.model_capabilities
                                else None
                            ),
                            reasoning_chars=len(iter_reasoning_content or ""),
                            reasoning_tokens=iter_reasoning_tokens,
                        )
                        if (
                            reasoning_continuation is not None
                            and reasoning_continuation.action == "nudge"
                            and reasoning_continuation.message
                        ):
                            turn_messages.append(
                                Message(
                                    role="assistant",
                                    content=[ContentBlockText(text="")],
                                )
                            )
                            turn_messages.append(
                                Message(
                                    role="user",
                                    content=reasoning_continuation.message,
                                )
                            )
                            runtime_recovery_scaffolding_pending = True
                            reasoning_prefill_recovery_attempted = True
                            self.config.metadata["reasoning_continuation_recoveries"] = (
                                self.config.metadata.get(
                                    "reasoning_continuation_recoveries",
                                    0,
                                )
                                + 1
                            )
                            self._write_turn_call_log(
                                "runtime_recovery",
                                action="nudge",
                                mode=reasoning_continuation.mode,
                                reason=reasoning_continuation.reason,
                                details=reasoning_continuation.details,
                            )
                            yield WarningEvent(
                                code="provider_reasoning_continuation",
                                message=(
                                    "The provider returned reasoning without visible "
                                    "content; asking it to continue once without "
                                    "replaying hidden reasoning."
                                ),
                            )
                            _call_attempt += 1
                            continue

                        post_tool_empty = post_tool_empty_decision(
                            global_mode=getattr(
                                self.config,
                                "runtime_recovery_mode",
                                "log",
                            ),
                            mode=getattr(
                                self.config,
                                "post_tool_empty_recovery_mode",
                                "log",
                            ),
                            attempt_kind=attempt_classification.kind.value,
                            post_tool_turn=post_tool_turn,
                            attempted=post_tool_empty_recovery_attempted,
                            reasoning_present=bool(
                                (iter_reasoning_content and iter_reasoning_content.strip())
                                or iter_reasoning_tokens > 0
                            ),
                        )
                        if (
                            post_tool_empty is not None
                            and post_tool_empty.action == "nudge"
                            and post_tool_empty.message
                        ):
                            turn_messages.append(
                                Message(
                                    role="assistant",
                                    content=[ContentBlockText(text="")],
                                )
                            )
                            turn_messages.append(
                                Message(role="user", content=post_tool_empty.message)
                            )
                            runtime_recovery_scaffolding_pending = True
                            post_tool_empty_recovery_attempted = True
                            self.config.metadata["post_tool_empty_recoveries"] = (
                                self.config.metadata.get("post_tool_empty_recoveries", 0) + 1
                            )
                            self._write_turn_call_log(
                                "runtime_recovery",
                                action="nudge",
                                mode=post_tool_empty.mode,
                                reason=post_tool_empty.reason,
                                details=post_tool_empty.details,
                            )
                            yield WarningEvent(
                                code="post_tool_empty_recovery",
                                message=(
                                    "The provider returned an empty response after "
                                    "tool results; asking it to continue once."
                                ),
                            )
                            _call_attempt += 1
                            continue

                        if large_context_invalid:
                            fallback_from_model = self._provider_activity_model()
                            if (
                                not _invalid_response_fallback_done
                                and self._switch_to_invalid_response_fallback(
                                    attempt_classification.kind.value,
                                    requires_vision=(
                                        self._count_image_blocks(request_messages) > 0
                                    ),
                                    requires_tools=bool(provider_tools_for_call),
                                )
                            ):
                                _invalid_response_fallback_done = True
                                reasoning_only_act_now_message = None
                                fallback_reason = _provider_activity_reason_for_attempt(
                                    attempt_classification.kind
                                )
                                next_provider_activity_reason = fallback_reason
                                yield ProviderActivityEvent(
                                    activity_id=provider_activity_id,
                                    model=self._provider_activity_model(),
                                    phase="fallback",
                                    from_model=fallback_from_model,
                                    reason=fallback_reason,
                                    retry_attempt=_call_attempt + 1,
                                    retry_limit=_fallback.max_retries,
                                    started_at=time.time_ns() // 1_000_000,
                                )
                                yield WarningEvent(
                                    code="provider_large_context_fallback",
                                    message=(
                                        "The provider returned no visible response for a "
                                        "large input; trying a fallback provider once."
                                    ),
                                )
                                _call_attempt += 1
                                continue

                            if (
                                attempt_classification.kind == _ProviderAttemptKind.REASONING_ONLY
                                and _retry_policy.can_retry_attempt(
                                    _ProviderAttemptKind.REASONING_ONLY,
                                    _attempt_retries_used,
                                )
                            ):
                                _attempt_retries_used[_ProviderAttemptKind.REASONING_ONLY] += 1
                                if (
                                    not thinking_enabled
                                    or bool(
                                        getattr(
                                            self.config,
                                            "reasoning_only_act_now",
                                            False,
                                        )
                                    )
                                ) and reasoning_only_act_now_message is None:
                                    reasoning_only_act_now_message = (
                                        self._new_reasoning_only_act_now_message(
                                            iteration=iterations,
                                            attempt=_call_attempt,
                                            reasoning_content=iter_reasoning_content,
                                            provider_default_reasoning=not thinking_enabled,
                                        )
                                    )
                                logger.warning(
                                    "provider.large_context_visible_retry",
                                    session_key=self._session_key,
                                    model=last_actual_model or self.config.model_id or "",
                                    provider=self._provider_log_identity(last_actual_provider),
                                    classification=attempt_classification.kind.value,
                                    iteration=iterations,
                                    call_attempt=_call_attempt,
                                    attempt=_attempt_retries_used.get(
                                        _ProviderAttemptKind.REASONING_ONLY, 0
                                    ),
                                    budget=_retry_policy.attempt_budgets.get(
                                        _ProviderAttemptKind.REASONING_ONLY, 0
                                    ),
                                    iter_input_tokens=iter_input_tokens,
                                    iter_output_tokens=iter_output_tokens,
                                    iter_reasoning_tokens=iter_reasoning_tokens,
                                    reasoning_chars=len(iter_reasoning_content or ""),
                                    configured_max_tokens=max(
                                        0,
                                        int(getattr(call_chat_cfg, "max_tokens", 0) or 0),
                                    ),
                                )
                                reasoning_output_budget_exhausted = (
                                    attempt_classification.stop_reason or ""
                                ).lower() == "length"
                                if reasoning_output_budget_exhausted:
                                    output_window_recovered = (
                                        await _recover_capacity_limited_output_window()
                                    )
                                    self._log_reasoning_output_budget_exhausted(
                                        model=(last_actual_model or self.config.model_id or ""),
                                        observed_provider=last_actual_provider,
                                        configured_max_tokens=max(
                                            0,
                                            int(
                                                getattr(
                                                    call_chat_cfg,
                                                    "max_tokens",
                                                    0,
                                                )
                                                or 0
                                            ),
                                        ),
                                        output_tokens=iter_output_tokens,
                                        reasoning_tokens=iter_reasoning_tokens,
                                        reasoning_content=iter_reasoning_content,
                                    )
                                    yield WarningEvent(
                                        code="provider_reasoning_only_retry",
                                        message=(
                                            "The provider used the available output budget "
                                            "for reasoning without returning visible content; "
                                            + ("retrying once after freeing context for output."
                                               if output_window_recovered else
                                               "retrying once without changing max_tokens.")
                                        ),
                                    )
                                else:
                                    yield WarningEvent(
                                        code="provider_large_context_visible_retry",
                                        message=(
                                            "The provider returned reasoning without visible "
                                            "content for a large input; retrying once to "
                                            "request visible content."
                                        ),
                                    )
                                next_provider_activity_reason = "reasoning_only"
                                yield ProviderActivityEvent(
                                    activity_id=provider_activity_id,
                                    model=self._provider_activity_model(),
                                    phase="retrying",
                                    reason="reasoning_only",
                                    retry_attempt=_attempt_retries_used[
                                        _ProviderAttemptKind.REASONING_ONLY
                                    ],
                                    retry_limit=_retry_policy.attempt_budgets[
                                        _ProviderAttemptKind.REASONING_ONLY
                                    ],
                                    started_at=time.time_ns() // 1_000_000,
                                )
                                _call_attempt += 1
                                continue

                            yield self._transition(AgentState.ERROR)
                            if attempt_classification.kind == _ProviderAttemptKind.REASONING_ONLY:
                                if (attempt_classification.stop_reason or "").lower() == "length":
                                    large_context_message = (
                                        "The provider used the available output budget for "
                                        "reasoning without returning a visible answer. Increase "
                                        "llm.max_tokens or choose another model or provider."
                                    )
                                else:
                                    large_context_message = (
                                        "The provider returned reasoning without a visible "
                                        "answer. Try again or choose another model or provider."
                                    )
                            elif self.config.metadata.get("had_attachments"):
                                recovery_guidance = (
                                    "Split, summarize, or shorten the attached material, "
                                    "or use a stronger model."
                                )
                                large_context_message = (
                                    "Provider returned no visible response for a large input. "
                                    + recovery_guidance
                                )
                            else:
                                recovery_guidance = (
                                    "Send the material as an attachment, summarize or "
                                    "shorten the prompt, or use a stronger model."
                                )
                                large_context_message = (
                                    "Provider returned no visible response for a large input. "
                                    + recovery_guidance
                                )
                            terminal_error = ErrorEvent(
                                message=large_context_message,
                                code="empty_response",
                            )
                            yield terminal_error
                            break

                        if (
                            attempt_classification.kind == _ProviderAttemptKind.REASONING_ONLY
                            and _retry_policy.can_retry_attempt(
                                _ProviderAttemptKind.REASONING_ONLY,
                                _attempt_retries_used,
                            )
                        ):
                            _attempt_retries_used[_ProviderAttemptKind.REASONING_ONLY] += 1
                            if (
                                not thinking_enabled
                                or bool(
                                    getattr(
                                        self.config,
                                        "reasoning_only_act_now",
                                        False,
                                    )
                                )
                            ) and reasoning_only_act_now_message is None:
                                reasoning_only_act_now_message = (
                                    self._new_reasoning_only_act_now_message(
                                        iteration=iterations,
                                        attempt=_call_attempt,
                                        reasoning_content=iter_reasoning_content,
                                        provider_default_reasoning=not thinking_enabled,
                                    )
                                )
                            reasoning_output_budget_exhausted = (
                                attempt_classification.stop_reason or ""
                            ).lower() == "length"
                            if reasoning_output_budget_exhausted:
                                output_window_recovered = (
                                    await _recover_capacity_limited_output_window()
                                )
                                configured_max_tokens = max(
                                    0,
                                    int(getattr(call_chat_cfg, "max_tokens", 0) or 0),
                                )
                                self._log_reasoning_output_budget_exhausted(
                                    model=last_actual_model or self.config.model_id or "",
                                    observed_provider=last_actual_provider,
                                    configured_max_tokens=configured_max_tokens,
                                    output_tokens=iter_output_tokens,
                                    reasoning_tokens=iter_reasoning_tokens,
                                    reasoning_content=iter_reasoning_content,
                                )
                            if reasoning_output_budget_exhausted:
                                yield WarningEvent(
                                    code="provider_reasoning_only_retry",
                                    message=(
                                        "The provider used the available output budget for "
                                        "reasoning without returning visible content; retrying "
                                        + ("once after freeing context for output."
                                           if output_window_recovered else
                                           "once without changing max_tokens.")
                                    ),
                                )
                            else:
                                yield WarningEvent(
                                    code="provider_reasoning_only_retry",
                                    message=(
                                        "The provider returned reasoning without visible content; "
                                        "retrying once to request visible content."
                                    ),
                                )
                            next_provider_activity_reason = "reasoning_only"
                            yield ProviderActivityEvent(
                                activity_id=provider_activity_id,
                                model=self._provider_activity_model(),
                                phase="retrying",
                                reason="reasoning_only",
                                retry_attempt=_attempt_retries_used[
                                    _ProviderAttemptKind.REASONING_ONLY
                                ],
                                retry_limit=_retry_policy.attempt_budgets[
                                    _ProviderAttemptKind.REASONING_ONLY
                                ],
                                started_at=time.time_ns() // 1_000_000,
                            )
                            _call_attempt += 1
                            continue

                        if (
                            attempt_classification.kind == _ProviderAttemptKind.MALFORMED_EMPTY
                            and _retry_policy.can_retry_attempt(
                                _ProviderAttemptKind.MALFORMED_EMPTY,
                                _attempt_retries_used,
                            )
                        ):
                            _attempt_retries_used[_ProviderAttemptKind.MALFORMED_EMPTY] += 1
                            delay = backoff_sleep(
                                0,
                                _fallback.base_backoff_ms,
                                _fallback.max_backoff_ms,
                                _fake=True,
                            )
                            yield WarningEvent(
                                code="provider_empty_retry",
                                message="The provider returned an empty response; retrying once.",
                            )
                            yield ProviderActivityEvent(
                                activity_id=provider_activity_id,
                                model=self._provider_activity_model(),
                                phase="retry_wait",
                                reason="invalid_response",
                                retry_attempt=_attempt_retries_used[
                                    _ProviderAttemptKind.MALFORMED_EMPTY
                                ],
                                retry_limit=_retry_policy.attempt_budgets[
                                    _ProviderAttemptKind.MALFORMED_EMPTY
                                ],
                                retry_after_ms=math.ceil(delay * 1000),
                                started_at=time.time_ns() // 1_000_000,
                            )
                            await asyncio.sleep(delay)
                            next_provider_activity_reason = "invalid_response"
                            yield ProviderActivityEvent(
                                activity_id=provider_activity_id,
                                model=self._provider_activity_model(),
                                phase="retrying",
                                reason="invalid_response",
                                retry_attempt=_attempt_retries_used[
                                    _ProviderAttemptKind.MALFORMED_EMPTY
                                ],
                                retry_limit=_retry_policy.attempt_budgets[
                                    _ProviderAttemptKind.MALFORMED_EMPTY
                                ],
                                started_at=time.time_ns() // 1_000_000,
                            )
                            _call_attempt += 1
                            continue

                        if (
                            attempt_classification.kind == _ProviderAttemptKind.STREAM_INCOMPLETE
                            and not attempt_classification.user_visible_emitted
                            and _retry_policy.can_retry_attempt(
                                _ProviderAttemptKind.STREAM_INCOMPLETE,
                                _attempt_retries_used,
                            )
                        ):
                            _attempt_retries_used[_ProviderAttemptKind.STREAM_INCOMPLETE] += 1
                            delay = backoff_sleep(
                                0,
                                _fallback.base_backoff_ms,
                                _fallback.max_backoff_ms,
                                _fake=True,
                            )
                            yield WarningEvent(
                                code="provider_empty_retry",
                                message=(
                                    "The provider stream ended before completion; retrying once."
                                ),
                            )
                            yield ProviderActivityEvent(
                                activity_id=provider_activity_id,
                                model=self._provider_activity_model(),
                                phase="retry_wait",
                                reason="stream_incomplete",
                                retry_attempt=_attempt_retries_used[
                                    _ProviderAttemptKind.STREAM_INCOMPLETE
                                ],
                                retry_limit=_retry_policy.attempt_budgets[
                                    _ProviderAttemptKind.STREAM_INCOMPLETE
                                ],
                                retry_after_ms=math.ceil(delay * 1000),
                                started_at=time.time_ns() // 1_000_000,
                            )
                            await asyncio.sleep(delay)
                            next_provider_activity_reason = "stream_incomplete"
                            yield ProviderActivityEvent(
                                activity_id=provider_activity_id,
                                model=self._provider_activity_model(),
                                phase="retrying",
                                reason="stream_incomplete",
                                retry_attempt=_attempt_retries_used[
                                    _ProviderAttemptKind.STREAM_INCOMPLETE
                                ],
                                retry_limit=_retry_policy.attempt_budgets[
                                    _ProviderAttemptKind.STREAM_INCOMPLETE
                                ],
                                started_at=time.time_ns() // 1_000_000,
                            )
                            _call_attempt += 1
                            continue

                        if (
                            attempt_classification.kind == _ProviderAttemptKind.LENGTH_CAPPED
                            and _retry_policy.can_retry_attempt(
                                _ProviderAttemptKind.LENGTH_CAPPED,
                                _attempt_retries_used,
                            )
                        ):
                            _attempt_retries_used[_ProviderAttemptKind.LENGTH_CAPPED] += 1
                            # Install the recovered view before appending the visible
                            # partial and continuation. Its canonical tail boundary
                            # must include those new messages on the next attempt.
                            # A full output cap or no improving safe window leaves
                            # the existing bounded continuation unchanged.
                            await _recover_capacity_limited_output_window(
                                reason="visible_output_budget_exhausted",
                            )
                            visible_text = _append_length_capped_continuation(
                                turn_messages,
                                response_text=response_text,
                                tool_calls=tool_calls,
                                reasoning_content=iter_reasoning_content,
                                provider_replay=iter_provider_replay,
                            )
                            if visible_text:
                                final_text_parts.append(visible_text)
                            logger.warning(
                                "provider.output_truncated_continue",
                                session_key=self._session_key,
                                model=last_actual_model or self.config.model_id or "",
                                provider=type(self.provider).__name__,
                                iteration=iterations,
                                call_attempt=_call_attempt,
                                attempt=_attempt_retries_used.get(
                                    _ProviderAttemptKind.LENGTH_CAPPED, 0
                                ),
                                budget=_retry_policy.attempt_budgets.get(
                                    _ProviderAttemptKind.LENGTH_CAPPED, 0
                                ),
                                tool_calls=len(tool_calls),
                                visible_chars=len(visible_text),
                                iter_input_tokens=iter_input_tokens,
                                iter_output_tokens=iter_output_tokens,
                                iter_reasoning_tokens=iter_reasoning_tokens,
                            )
                            yield WarningEvent(
                                code="provider_output_continue",
                                message=(
                                    "The provider reached its output limit; continuing "
                                    "the response automatically."
                                ),
                            )
                            _call_attempt += 1
                            continue

                        fallback_from_model = self._provider_activity_model()
                        if (
                            attempt_classification.kind
                            in {
                                _ProviderAttemptKind.REASONING_ONLY,
                                _ProviderAttemptKind.MALFORMED_EMPTY,
                            }
                            and not _invalid_response_fallback_done
                            and self._switch_to_invalid_response_fallback(
                                attempt_classification.kind.value,
                                requires_vision=(self._count_image_blocks(request_messages) > 0),
                                requires_tools=bool(provider_tools_for_call),
                            )
                        ):
                            _invalid_response_fallback_done = True
                            reasoning_only_act_now_message = None
                            fallback_reason = _provider_activity_reason_for_attempt(
                                attempt_classification.kind
                            )
                            next_provider_activity_reason = fallback_reason
                            yield ProviderActivityEvent(
                                activity_id=provider_activity_id,
                                model=self._provider_activity_model(),
                                phase="fallback",
                                from_model=fallback_from_model,
                                reason=fallback_reason,
                                retry_attempt=_call_attempt + 1,
                                retry_limit=_fallback.max_retries,
                                started_at=time.time_ns() // 1_000_000,
                            )
                            yield WarningEvent(
                                code="provider_empty_retry",
                                message=(
                                    "The provider returned no visible response; "
                                    "retrying on a fallback provider."
                                ),
                            )
                            _call_attempt += 1
                            continue

                        yield self._transition(AgentState.ERROR)
                        if attempt_classification.kind == _ProviderAttemptKind.INCOMPLETE_TOOLS:
                            terminal_error = ErrorEvent(
                                message="Provider stream ended with an incomplete tool call",
                                code="incomplete_tool_stream",
                            )
                            yield terminal_error
                            break
                        if attempt_classification.kind == _ProviderAttemptKind.STREAM_INCOMPLETE:
                            terminal_error = ErrorEvent(
                                message="Provider stream ended before a done event",
                                code="provider_stream_incomplete",
                            )
                            yield terminal_error
                            break
                        if attempt_classification.kind == _ProviderAttemptKind.LENGTH_CAPPED:
                            visible_text = response_text
                            logger.warning(
                                "provider.output_truncated_exhausted",
                                session_key=self._session_key,
                                model=last_actual_model or self.config.model_id or "",
                                provider=type(self.provider).__name__,
                                iteration=iterations,
                                call_attempt=_call_attempt,
                                attempt=_attempt_retries_used.get(
                                    _ProviderAttemptKind.LENGTH_CAPPED, 0
                                ),
                                budget=_retry_policy.attempt_budgets.get(
                                    _ProviderAttemptKind.LENGTH_CAPPED, 0
                                ),
                                tool_calls=len(tool_calls),
                                visible_chars=len(visible_text),
                                partial_preserved=bool(visible_text or final_text_parts),
                            )
                            yield WarningEvent(
                                code="provider_output_truncated",
                                message=(
                                    "The provider stopped because the output limit was reached."
                                ),
                            )
                            terminal_error = ErrorEvent(
                                message=_PROVIDER_OUTPUT_TRUNCATED_REPLY,
                                code="provider_output_truncated",
                            )
                            yield terminal_error
                            break
                        logger.warning(
                            "provider.empty_response",
                            session_key=self._session_key,
                            model=last_actual_model or self.config.model_id or "",
                            provider=self._provider_log_identity(last_actual_provider),
                            iteration=iterations,
                            retry_attempt=_call_attempt,
                            post_tool_turn=post_tool_turn,
                            got_done_event=_got_done_event,
                            stop_reason=stop_reason,
                            iter_input_tokens=iter_input_tokens,
                            iter_output_tokens=iter_output_tokens,
                            iter_reasoning_tokens=iter_reasoning_tokens,
                            reasoning_chars=len(iter_reasoning_content or ""),
                            configured_max_tokens=max(
                                0,
                                int(getattr(call_chat_cfg, "max_tokens", 0) or 0),
                            ),
                        )
                        if attempt_classification.kind == _ProviderAttemptKind.REASONING_ONLY:
                            if (attempt_classification.stop_reason or "").lower() == "length":
                                terminal_message = (
                                    "The provider used the available output budget for "
                                    "reasoning without returning a visible answer. Increase "
                                    "llm.max_tokens or choose another model or provider."
                                )
                            else:
                                terminal_message = (
                                    "The provider returned reasoning without a visible answer. "
                                    "Try again or choose another model or provider."
                                )
                        else:
                            terminal_message = "Provider returned an empty response"
                        terminal_error = ErrorEvent(
                            message=terminal_message,
                            code="empty_response",
                            failure_kind=ProviderFailureKind.EMPTY_RESPONSE.value,
                        )
                        yield terminal_error
                        break

                    if (
                        not _got_error
                        and attempt_classification.kind == _ProviderAttemptKind.OK
                        and (stop_reason or "").lower() == "length"
                    ):
                        yield WarningEvent(
                            code="provider_output_truncated",
                            message="The provider stopped because the output limit was reached.",
                        )

                    if (
                        not _got_error
                        and self._session_key
                        and cache_prompt_snapshot is not None
                        and provider_done_for_log is not None
                    ):
                        cache_report = check_response_for_cache_break(
                            self._session_key,
                            cache_prompt_snapshot,
                            provider_done_for_log.cached_tokens,
                        )
                        if cache_report.break_detected:
                            logger.warning(
                                "prompt_cache.break_detected",
                                session_key=self._session_key,
                                **cache_report.to_log_dict(),
                            )

                    if not _got_error:
                        if (
                            _got_done_event
                            and (
                                selector_image_provider.last_image_request_had_native_images
                                if selector_projects_images
                                else image_projection_result.output_image_count > 0
                            )
                        ):
                            # A completed native image request is exact runtime
                            # evidence for this deployment. Preserve it across
                            # later tool iterations so the no-retry barrier
                            # does not unnecessarily downgrade a proven leg.
                            self.config.model_vision_support = "supported"
                            chat_cfg = chat_cfg.model_copy(
                                update={"model_vision_support": "supported"}
                            )
                            mark_vision_supported = getattr(
                                self.provider,
                                "mark_active_model_vision_supported",
                                None,
                            )
                            if callable(mark_vision_supported):
                                mark_vision_supported()
                        break  # stream OK, exit retry loop

                    if provider_error is None:
                        _call_attempt += 1
                        continue

                    if provider_error is not None:
                        if rejection is not None:
                            # This is a new model correction with explicit evidence,
                            # not transport replay. The batch never crossed the
                            # transactional tool-publication boundary. Keep prior
                            # visible text and results rather than replacing them.
                            if tool_argument_corrections >= MAX_TOOL_ARGUMENT_CORRECTIONS:
                                yield self._transition(AgentState.ERROR)
                                terminal_error = ErrorEvent(
                                    code=FAILURE_RECOVERY_CODE,
                                    message=(
                                        "Tool arguments remained invalid after two correction "
                                        "attempts. The rejected batches were not executed."
                                    ),
                                )
                                yield terminal_error
                                break
                            tool_argument_corrections += 1
                            self._write_turn_call_log(
                                "tool_argument_correction",
                                attempt=tool_argument_corrections,
                                limit=MAX_TOOL_ARGUMENT_CORRECTIONS,
                                calls=len(rejection.calls),
                                terminal_reason=rejection.terminal_reason,
                                execution_started=False,
                            )
                            next_provider_activity_reason = "invalid_response"
                            yield ProviderActivityEvent(
                                activity_id=provider_activity_id,
                                model=self._provider_activity_model(),
                                phase="retrying",
                                reason="invalid_response",
                                retry_attempt=tool_argument_corrections,
                                retry_limit=MAX_TOOL_ARGUMENT_CORRECTIONS,
                                started_at=time.time_ns() // 1_000_000,
                            )
                            _call_attempt += 1
                            continue
                        provider_error_status_code = (
                            provider_error.http_status or (
                                int(provider_error.code)
                                if str(provider_error.code).isdigit() else None
                            )
                        )
                        failure_kind = classify_provider_error(
                            provider_name=getattr(self.provider, "provider_name", ""),
                            status_code=provider_error_status_code,
                            raw_code=provider_error.provider_code or provider_error.code,
                            message=provider_error.message,
                        )
                        image_failure = classify_image_failure(
                            provider_error,
                            provider_name=getattr(self.provider, "provider_name", ""),
                        )
                        safe_provider_error_code = safe_provider_failure_code(
                            provider_error.code,
                            failure_kind.value,
                        )
                        kind = failure_kind
                        recovery_action = provider_error.compatibility_recovery
                        if (
                            model_policy_recovery.owns_retry_budget
                            and recovery_action is not None
                            and recovery_action in {"non_stream", "refresh_credentials"}
                            and recovery_action not in compatibility_recoveries
                            and _retry_attempt < _fallback.max_retries
                            and not provider_error.recovery_exhausted
                            and not attempt_irreversible_output_emitted
                            and not attempt_user_visible_emitted
                            and not _got_done_event
                            and provider_stream_closed and not close_evidence.failed
                            and getattr(self.provider, "retry_failed_call_safe", True) is not False
                        ):
                            compatibility_recovery = recovery_action
                            compatibility_recoveries.add(recovery_action)
                            _retry_attempt += 1
                            self._write_turn_call_log(
                                "provider_compatibility_recovery", action=recovery_action,
                                attempt=_retry_attempt, model=self._provider_activity_model(),
                            )
                            # The next dispatch reserves the shared budget before
                            # either refreshing credentials or issuing a model call.
                            _call_attempt += 1
                            continue
                        if (
                            provider_error.code == "provider_protocol_error"
                            and not protocol_recovery_used
                            and not attempt_irreversible_output_emitted
                            and _retry_attempt < _fallback.max_retries
                            and getattr(self.provider, "retry_failed_call_safe", True)
                            is not False
                        ):
                            protocol_recovery_used = True
                            recovery_attempt = _retry_attempt + 1
                            self._write_turn_call_log(
                                "turn_policy_decision",
                                action="provider_protocol_recovery",
                                reason="precommit_protocol_error",
                                iteration=iterations,
                                old_attempt=_call_attempt,
                                new_attempt=_call_attempt + 1,
                                recovery_attempt=recovery_attempt,
                                dropped_pending_tool_buffers=True,
                                visible_output_committed=False,
                                provider=getattr(self.provider, "provider_name", ""),
                                model=self.config.model_id or "",
                            )
                            delay = backoff_sleep(
                                _retry_attempt,
                                _fallback.base_backoff_ms,
                                _fallback.max_backoff_ms,
                                _fake=True,
                            )
                            yield ProviderActivityEvent(
                                activity_id=provider_activity_id,
                                model=self._provider_activity_model(),
                                phase="retry_wait",
                                reason="invalid_response",
                                retry_attempt=recovery_attempt,
                                retry_limit=_fallback.max_retries,
                                retry_after_ms=math.ceil(delay * 1000),
                                started_at=time.time_ns() // 1_000_000,
                            )
                            async with asyncio.timeout_at(_total_deadline):
                                await sleep_before_retry(delay)
                            _retry_attempt += 1
                            next_provider_activity_reason = "invalid_response"
                            yield ProviderActivityEvent(
                                activity_id=provider_activity_id,
                                model=self._provider_activity_model(),
                                phase="retrying",
                                reason="invalid_response",
                                retry_attempt=recovery_attempt,
                                retry_limit=_fallback.max_retries,
                                started_at=time.time_ns() // 1_000_000,
                            )
                            _call_attempt += 1
                            continue
                        if (
                            image_failure.is_unsupported
                            and (
                                not _image_marker_retry_done
                                or selector_projects_images
                                and selector_image_provider.active_deployment_config()
                                not in image_marker_retry_deployments
                            )
                            and not attempt_irreversible_output_emitted
                            and not turn_image_retry_barrier_crossed
                        ):
                            image_fallback = getattr(
                                self.provider,
                                "fallback_after_image_rejection",
                                None,
                            )
                            if callable(image_fallback) and image_fallback(
                                "provider rejected image input"
                            ):
                                image_projection_forced = False
                                image_projection_marker_state = (
                                    ImageMarkerState.NOT_ANALYZED
                                )
                                self.config.metadata["image_input_mode"] = (
                                    ImageProjectionMode.NATIVE.value
                                )
                                self.config.metadata["image_input_reason"] = (
                                    "router_next_configured_image_probe"
                                )
                                self.config.metadata["image_input_stage"] = "fallback"
                                _got_error = False
                                provider_error = None
                                _call_attempt += 1
                                continue
                            # The model was not known to be text-only until the
                            # physical request proved it. Keep the configured
                            # deployment, preserve the canonical image, and
                            # retry once with an analysis-failed marker. This
                            # branch intentionally precedes generic fallback so
                            # no unconfigured model is introduced.
                            _image_marker_retry_done = True
                            image_projection_forced = True
                            if selector_projects_images:
                                image_projection_forced_deployment = (
                                    selector_image_provider.active_deployment_config()
                                )
                                image_marker_retry_deployments.append(
                                    image_projection_forced_deployment
                                )
                            image_projection_marker_state = (
                                ImageMarkerState.ANALYSIS_FAILED
                            )
                            self.config.metadata["image_input_mode"] = (
                                ImageProjectionMode.MARKER.value
                            )
                            self.config.metadata["image_input_reason"] = (
                                "provider_image_capability_rejection"
                            )
                            self.config.metadata["image_input_stage"] = "provider"
                            self.config.metadata["image_input_failure_code"] = str(
                                provider_error.code or ""
                            )[:128]
                            self._write_turn_call_log(
                                "image_input_projection",
                                action="retry_marker",
                                reason="provider_image_capability_rejection",
                                stage="provider",
                                image_count=count_projected_image_blocks(
                                    request_messages
                                ),
                                provider_error_code=safe_provider_error_code,
                            )
                            _got_error = False
                            provider_error = None
                            _call_attempt += 1
                            continue
                        if image_failure.is_unsupported:
                            # A precise image rejection is owned exclusively
                            # by the image policy. Once its safe same-turn
                            # recovery is unavailable, never let a coincident
                            # generic classification (for example
                            # ``empty_response``) replay the request after a
                            # visible output or tool side effect.
                            _log.warning(
                                "provider.image_retry_suppressed",
                                reason=(
                                    "image_retry_barrier_crossed"
                                    if turn_image_retry_barrier_crossed
                                    or attempt_irreversible_output_emitted
                                    else "image_marker_retry_exhausted"
                                ),
                                provider=getattr(
                                    self.provider,
                                    "provider_name",
                                    "",
                                ),
                            )
                            yield self._transition(AgentState.ERROR)
                            terminal_error = ErrorEvent(
                                message=_safe_provider_terminal_message(
                                    failure_kind,
                                    provider_error.code,
                                ),
                                code=safe_provider_error_code,
                                failure_kind=failure_kind.value,
                                http_status=provider_error.http_status,
                            )
                            yield terminal_error
                            break
                        if (
                            attempt_irreversible_output_emitted
                            and not stream_recovery_used
                            and not _got_done_event
                            and not provider_error.recovery_exhausted
                            and provider_error.tool_argument_rejection is None
                            and provider_error.recovery_origin in {
                                "read_timeout", "transport_disconnect",
                            }
                            and provider_stream_closed and not close_evidence.failed
                            and self._execution_context is not None
                            and not self._execution_context.terminal
                            and not self._execution_context.closed
                            and (
                                (
                                    self._execution_context.surface.supports_generation_reset
                                    and self._execution_context.surface.supports_provider_call_reset
                                )
                                or not self._execution_context.surface.supports_streaming
                            )
                            and getattr(self.provider, "retry_failed_call_safe", True) is not False
                            and _retry_attempt < _fallback.max_retries
                            and _turn_llm_call_budget_error(turn_llm_calls + 1) is None
                            and self._execution_context.generation_epoch == generation_epoch
                            and self._failure_injector is None
                        ):
                            capture = getattr(self.provider, "stream_recovery_request", None)
                            recovered_request = (
                                capture() if callable(capture) else attempt_request_snapshot
                            )
                            stream_retry_delay = recovery_delay_seconds(
                                kind=failure_kind, attempt=_retry_attempt,
                                provider_retry_after_s=provider_error.retry_after_s,
                                base_ms=_fallback.base_backoff_ms,
                                max_ms=_fallback.max_backoff_ms,
                                deadline_at_monotonic=_total_deadline,
                            )
                            if (
                                recovered_request is not None and stream_retry_delay is not None
                                and (
                                    _total_deadline is None
                                    or _loop.time() + stream_retry_delay < _total_deadline
                                )
                            ):
                                await asyncio.sleep(0)
                                if (
                                    self._execution_context.closed
                                    or self._execution_context.terminal
                                    or (_total_deadline is not None
                                        and _loop.time() >= _total_deadline)
                                ):
                                    break
                                reset_event = self._execution_context.begin_generation_reset(
                                    self._execution_context.generation.owner,
                                    self._execution_context.generation.owner,
                                    "transport_transient",
                                    reset_scope="provider_call",
                                    rollback_model_call_id=call_id,
                                )
                                stream_recovery_used = True
                                stream_replay_request = recovered_request
                                _retry_attempt += 1
                                self._write_turn_call_log(
                                    "turn_policy_decision", action="stream_recovery",
                                    reason_code=provider_error.recovery_origin,
                                    iteration=iterations, old_attempt=_call_attempt,
                                    new_attempt=_call_attempt + 1,
                                )
                                generation_epoch = reset_event.new_generation_epoch
                                last_provider_sequence = reset_event.sequence
                                if router_model_call_id == call_id:
                                    router_model_call_id = ""
                                    router_iteration = 0
                                yield reset_event
                                yield ProviderActivityEvent(
                                    activity_id=provider_activity_id,
                                    model=self._provider_activity_model(), phase="retry_wait",
                                    reason="transport_transient", retry_attempt=_retry_attempt,
                                    retry_limit=_fallback.max_retries,
                                    retry_after_ms=math.ceil(stream_retry_delay * 1000),
                                    started_at=time.time_ns() // 1_000_000,
                                )
                                async with asyncio.timeout_at(_total_deadline):
                                    await sleep_before_retry(stream_retry_delay)
                                if (
                                    self._execution_context.closed
                                    or self._execution_context.terminal
                                ):
                                    break
                                if _total_deadline is not None and _loop.time() >= _total_deadline:
                                    raise TimeoutError("Agent total timeout during stream recovery")
                                for boundary in applied_model_call_boundaries:
                                    if boundary["model_call_id"] == call_id:
                                        boundary["model_call_id"] = (
                                            f"{iterations}.{_call_attempt + 1}"
                                        )
                                _call_attempt += 1
                                next_provider_activity_reason = "transport_transient"
                                continue
                        if attempt_irreversible_output_emitted:
                            # Without admitted call recovery, visible frames
                            # remain committed. Ordinary retry or fallback
                            # would mix attempts in the client's transcript.
                            _log.warning(
                                "provider.retry_suppressed",
                                reason_code="user_visible_output_committed",
                                kind=kind.value,
                                provider=getattr(self.provider, "provider_name", ""),
                            )
                            yield self._transition(AgentState.ERROR)
                            terminal_error = ErrorEvent(
                                message=_safe_provider_terminal_message(
                                    failure_kind,
                                    provider_error.code,
                                ),
                                code=safe_provider_error_code,
                                failure_kind=failure_kind.value,
                                http_status=provider_error.http_status,
                            )
                            yield terminal_error
                            break
                        message_limit_proof = provider_error.message_limit_proof
                        if message_limit_proof is not None:
                            proof_log = {
                                "actual_wire_messages": (message_limit_proof.actual_wire_messages),
                                "limit": message_limit_proof.limit,
                                "logical_messages": message_limit_proof.logical_messages,
                                "system_messages": message_limit_proof.system_messages,
                                "tool_result_messages": (message_limit_proof.tool_result_messages),
                                "provider_kind": message_limit_proof.provider_kind,
                                "model": message_limit_proof.model,
                                "base_host": message_limit_proof.base_host,
                                "iteration": iterations,
                                "attempt": _call_attempt,
                            }
                            _log.warning(
                                "provider_request_message_limit_detected",
                                **proof_log,
                            )
                            self._write_turn_call_log(
                                "provider_request_message_limit_detected",
                                **proof_log,
                            )
                            if _message_limit_recovery_done:
                                _log.warning(
                                    "provider_request_message_limit_recovery_repeated",
                                    **proof_log,
                                )
                                self._write_turn_call_log(
                                    "provider_request_message_limit_recovery_repeated",
                                    **proof_log,
                                )
                                yield self._transition(AgentState.ERROR)
                                terminal_error = ErrorEvent(
                                    message=(
                                        "The provider rejected the request message count "
                                        "again after one safe recovery attempt."
                                    ),
                                    code="provider_request_message_limit_exhausted",
                                    http_status=provider_error.http_status,
                                )
                                yield terminal_error
                                break

                            _message_limit_recovery_done = True
                            (
                                recovery_outcome,
                                recovery_reason,
                            ) = await self._recover_provider_message_count_limit(
                                base_request_turn_messages,
                                request_suffix_messages=request_suffix_messages,
                                proof=message_limit_proof,
                                config=call_chat_cfg,
                                request_context_message=request_context_message,
                                request_context_insert_index=(active_request_context_insert_index),
                                runtime_context_message=runtime_context_message,
                                runtime_context_insert_index=(active_runtime_context_insert_index),
                                protected_turn_start_index=(active_protected_turn_start_index),
                            )
                            if recovery_outcome is None:
                                _log.warning(
                                    "provider_request_message_limit_recovery_refused",
                                    reason=recovery_reason,
                                    **proof_log,
                                )
                                self._write_turn_call_log(
                                    "provider_request_message_limit_recovery_refused",
                                    reason=recovery_reason,
                                    **proof_log,
                                )
                                yield self._transition(AgentState.ERROR)
                                terminal_error = ErrorEvent(
                                    message=(
                                        "The provider request exceeds its message-count "
                                        "limit, and older history could not be summarized "
                                        "without changing protected turn or tool state."
                                    ),
                                    code="provider_request_message_limit_exhausted",
                                    http_status=provider_error.http_status,
                                )
                                yield terminal_error
                                break

                            message_count_request_view = _MessageCountRequestView(
                                messages=recovery_outcome.messages,
                                canonical_tail_start=len(turn_messages),
                                request_context_insert_index=(
                                    recovery_outcome.request_context_insert_index
                                ),
                                runtime_context_insert_index=(
                                    recovery_outcome.runtime_context_insert_index
                                ),
                                protected_turn_start_index=(
                                    recovery_outcome.protected_turn_start_index
                                ),
                            )
                            recovery_log = {
                                **proof_log,
                                "target_wire_messages": (
                                    message_limit_proof.limit
                                    - self._message_count_headroom(message_limit_proof.limit)
                                ),
                                "projected_wire_messages": (
                                    recovery_outcome.projected_wire_messages
                                ),
                                "removed_logical_messages": (recovery_outcome.removed_count),
                            }
                            _log.info(
                                "provider_request_message_limit_recovery_success",
                                **recovery_log,
                            )
                            self._write_turn_call_log(
                                "provider_request_message_limit_recovery_success",
                                **recovery_log,
                            )
                            yield WarningEvent(
                                code="provider_request_message_limit_recovery_success",
                                message=(
                                    "Older history was summarized for this provider "
                                    "request; retrying once."
                                ),
                            )
                            _call_attempt += 1
                            continue
                        if max_iterations_finalization_pending:
                            response_text = (
                                "I reached the configured iteration limit, and the "
                                "provider could not generate an additional wrap-up. "
                                "Returning the best partial result from completed work."
                            )
                            assistant_text_parts.append(response_text)
                            provider_done_for_log = ProviderDoneEvent(stop_reason="stop")
                            _got_done_event = True
                            _got_error = False
                            max_iterations_finalization_pending = False
                            self._write_turn_call_log(
                                "turn_policy_decision",
                                action="partial_after_finalization_provider_error",
                                reason="max_iterations",
                                code="max_iterations",
                                provider_error_code=safe_provider_error_code,
                            )
                            yield TextDeltaEvent(
                                text=response_text,
                                generation_epoch=generation_epoch,
                            )
                            break
                        if (
                            failure_kind == ProviderFailureKind.EMPTY_RESPONSE
                            and _retry_policy.can_retry_provider_failure(
                                failure_kind,
                                post_tool_turn=post_tool_turn,
                                provider_retry_attempt=_retry_attempt,
                            )
                        ):
                            delay = backoff_sleep(
                                _retry_attempt,
                                _fallback.base_backoff_ms,
                                _fallback.max_backoff_ms,
                                _fake=True,
                            )
                            _log.warning(
                                "provider.empty_response_retry",
                                attempt=_retry_attempt + 1,
                                delay_s=round(delay, 2),
                                post_tool_turn=True,
                            )
                            yield WarningEvent(
                                code="provider_empty_retry",
                                message=(
                                    "The provider returned an empty response after tool "
                                    "execution; retrying once."
                                ),
                            )
                            yield ProviderActivityEvent(
                                activity_id=provider_activity_id,
                                model=self._provider_activity_model(),
                                phase="retry_wait",
                                reason="empty_response",
                                retry_attempt=_retry_attempt + 1,
                                retry_limit=_fallback.max_retries,
                                retry_after_ms=math.ceil(delay * 1000),
                                started_at=time.time_ns() // 1_000_000,
                            )
                            await asyncio.sleep(delay)
                            _retry_attempt += 1
                            next_provider_activity_reason = "empty_response"
                            yield ProviderActivityEvent(
                                activity_id=provider_activity_id,
                                model=self._provider_activity_model(),
                                phase="retrying",
                                reason="empty_response",
                                retry_attempt=_retry_attempt,
                                retry_limit=_fallback.max_retries,
                                started_at=time.time_ns() // 1_000_000,
                            )
                            _call_attempt += 1
                            continue
                        if failure_kind == ProviderFailureKind.CONTEXT_OVERFLOW:
                            self._record_provider_context_overflow_reason(provider_error)
                            native_overflow_after_admission = False

                            def capacity_fallback_event() -> ProviderActivityEvent | None:
                                self._require_compaction_parent_time(call_chat_cfg)
                                fallback = getattr(
                                    self.provider, "fallback_after_context_overflow", None,
                                )
                                if not callable(fallback) or not fallback(
                                    call_chat_cfg, requires_tools=bool(provider_tools_for_call),
                                    requires_vision=self._count_image_blocks(request_messages) > 0,
                                ):
                                    return None
                                return ProviderActivityEvent(
                                    activity_id=provider_activity_id,
                                    model=self._provider_activity_model(), phase="fallback",
                                    reason="context_overflow", retry_attempt=_call_attempt + 1,
                                    started_at=time.time_ns() // 1_000_000,
                                )

                            provider_budget_proof = self._provider_request_budget_proof(
                                provider_error
                            )
                            durable_projection = None
                            durable_consumer_overflow_proven: bool | None = None
                            if provider_error.code == "provider_request_budget_exhausted":
                                durable_projection = self._project_durable_consumer_final_request(
                                    request_messages,
                                    tools=provider_tools_for_call,
                                    active_config=call_chat_cfg,
                                )
                                durable_consumer_overflow_proven = bool(
                                    durable_projection is not None and not durable_projection.fits
                                )
                                live_turn_recovery_possible = (
                                    self._live_turn_compaction_boundary(
                                        turn_messages,
                                        protected_turn_start_index=(current_turn_start_index),
                                    )
                                    is not None
                                )
                                if durable_consumer_overflow_proven:
                                    self._write_turn_call_log(
                                        "provider_request_budget_durable_pressure_proven",
                                        durable_consumer_fits=False,
                                        iteration=iterations,
                                        attempt=_call_attempt,
                                    )
                                elif live_turn_recovery_possible:
                                    self._write_turn_call_log(
                                        "provider_request_budget_live_turn_recovery",
                                        durable_consumer_fits=(
                                            durable_projection.fits
                                            if durable_projection is not None
                                            else None
                                        ),
                                        iteration=iterations,
                                        attempt=_call_attempt,
                                    )
                                else:
                                    self._write_turn_call_log(
                                        "provider_request_budget_recovery_refused",
                                        reason="request_envelope_source_ambiguous",
                                        durable_consumer_fits=(
                                            durable_projection.fits
                                            if durable_projection is not None
                                            else None
                                        ),
                                        iteration=iterations,
                                        attempt=_call_attempt,
                                    )
                                    yield self._transition(AgentState.ERROR)
                                    terminal_error = self._context_overflow_error()
                                    yield terminal_error
                                    break
                            elif bool(
                                getattr(
                                    self.provider,
                                    "final_request_admission_guaranteed",
                                    False,
                                )
                            ):
                                self._last_compaction_refusal_reason = (
                                    "provider_native_overflow_after_admission"
                                )
                                native_overflow_after_admission = True
                                self._write_turn_call_log(
                                    "provider_request_window_recovery",
                                    reason=("provider_native_overflow_after_final_admission"),
                                    iteration=iterations,
                                    attempt=_call_attempt,
                                )
                            compaction_budget_proof = provider_budget_proof
                            if (
                                durable_consumer_overflow_proven is True
                                and durable_projection is not None
                            ):
                                # Durable pressure must be recovered against the
                                # stable consumer's exact final-envelope budget,
                                # including output/thinking reserve.  Using the
                                # model's total context window here can make a
                                # request that already exceeded the provider's
                                # admissible input look "within budget" and turn
                                # automatic compaction into a no-op.
                                compaction_budget_proof = durable_projection.proof
                            provider_request_window_tokens = self._positive_int(
                                (compaction_budget_proof or {}).get("effective_proof_token_budget")
                            )
                            provider_compaction_window_tokens = (
                                max(
                                    1,
                                    int(self._durable_consumer_window_tokens or 0),
                                )
                                if durable_consumer_overflow_proven is True
                                else None
                            )
                            provider_request_window_chars = self._positive_int(
                                (compaction_budget_proof or {}).get("effective_proof_budget")
                            )
                            provider_estimated_tokens = self._positive_int(
                                (compaction_budget_proof or {}).get("estimated_tokens")
                            )
                            provider_estimated_chars = self._positive_int(
                                (compaction_budget_proof or {}).get("estimated_chars")
                            )
                            provider_compaction_refusal_reason = (
                                self._last_compaction_refusal_reason
                            )
                            overflow_total_tokens = provider_estimated_tokens
                            if overflow_total_tokens is None:
                                overflow_total_tokens = (
                                    provider_compaction_window_tokens
                                    or self.config.context_window_tokens
                                ) + 1
                            effective_overflow_retries = max(
                                0, int(self.config.max_overflow_retries or 0),
                            )
                            recovery_progress = frozenset(completed_tool_progress)
                            recovery_view = hashlib.sha256(json.dumps(
                                self._live_request_jsonable(request_messages),
                                ensure_ascii=False, sort_keys=True,
                            ).encode()).digest()
                            if overflow_retries >= effective_overflow_retries:
                                # Paid recovery is exhausted. A later completed
                                # tool round can still admit a smaller local view;
                                # the same retry/view must never reopen this path.
                                if (
                                    effective_overflow_retries > 0
                                    and provider_error.code == "provider_request_budget_exhausted"
                                    and last_overflow_recovery_progress is not None
                                    and bool(recovery_progress - last_overflow_recovery_progress)
                                    and recovery_view not in overflow_recovery_views
                                ):
                                    last_overflow_recovery_progress = recovery_progress
                                    overflow_recovery_views.add(recovery_view)
                                    window = await self._recover_progressed_request_window(
                                        base_request_turn_messages,
                                        rejected_messages=request_messages,
                                        protected_turn_start_index=active_protected_turn_start_index,
                                        request_context_insert_index=active_request_context_insert_index,
                                        runtime_context_insert_index=active_runtime_context_insert_index,
                                        chat_config=call_chat_cfg,
                                        tools=provider_tools_for_call,
                                        request_context_message=request_context_message,
                                        runtime_context_message=runtime_context_message,
                                        request_suffix_messages=request_suffix_messages,
                                    )
                                    if window is not None:
                                        message_count_request_view = _MessageCountRequestView(
                                            messages=window.messages,
                                            canonical_tail_start=len(turn_messages),
                                            request_context_insert_index=(
                                                window.request_context_insert_index
                                                if (
                                                    window.request_context_insert_index is not None
                                                )
                                                else active_request_context_insert_index
                                            ),
                                            runtime_context_insert_index=(
                                                window.runtime_context_insert_index
                                                if (
                                                    window.runtime_context_insert_index is not None
                                                )
                                                else active_runtime_context_insert_index
                                            ),
                                            protected_turn_start_index=(
                                                window.protected_turn_start_index
                                                if (
                                                    window.protected_turn_start_index is not None
                                                )
                                                else active_protected_turn_start_index
                                            ),
                                        )
                                        self._last_compaction_refusal_reason = None
                                        self._notify_admitted_request_window(
                                            window,
                                            source_count=len(base_request_turn_messages),
                                            reason="later_tool_progress",
                                        )
                                        _call_attempt += 1
                                        continue
                                if native_overflow_after_admission:
                                    capacity_event = capacity_fallback_event()
                                    if capacity_event is not None:
                                        yield capacity_event
                                        _call_attempt += 1
                                        continue
                                yield self._transition(AgentState.ERROR)
                                terminal_error = self._context_overflow_error()
                                yield terminal_error
                                break
                            overflow_retries += 1
                            last_overflow_recovery_progress = recovery_progress
                            overflow_recovery_views.add(recovery_view)
                            if native_overflow_after_admission:
                                # Local admission cannot disprove a physical
                                # rejection. Retry only a strictly smaller local
                                # view, without turning estimator drift into a
                                # durable history rewrite or another summary.
                                window = await self._recover_progressed_request_window(
                                    base_request_turn_messages,
                                    rejected_messages=request_messages,
                                    protected_turn_start_index=active_protected_turn_start_index,
                                    request_context_insert_index=active_request_context_insert_index,
                                    runtime_context_insert_index=active_runtime_context_insert_index,
                                    chat_config=call_chat_cfg,
                                    tools=provider_tools_for_call,
                                    request_context_message=request_context_message,
                                    runtime_context_message=runtime_context_message,
                                    request_suffix_messages=request_suffix_messages,
                                    reason="provider_native_overflow_after_admission",
                                    force_shrink=True,
                                )
                                if window is None:
                                    capacity_event = capacity_fallback_event()
                                    if capacity_event is not None:
                                        yield capacity_event
                                        _call_attempt += 1
                                        continue
                                    yield self._transition(AgentState.ERROR)
                                    terminal_error = self._context_overflow_error()
                                    yield terminal_error
                                    break
                                message_count_request_view = _MessageCountRequestView(
                                    messages=window.messages,
                                    canonical_tail_start=len(turn_messages),
                                    request_context_insert_index=(
                                        window.request_context_insert_index
                                        if window.request_context_insert_index is not None
                                        else active_request_context_insert_index
                                    ),
                                    runtime_context_insert_index=(
                                        window.runtime_context_insert_index
                                        if window.runtime_context_insert_index is not None
                                        else active_runtime_context_insert_index
                                    ),
                                    protected_turn_start_index=(
                                        window.protected_turn_start_index
                                        if window.protected_turn_start_index is not None
                                        else active_protected_turn_start_index
                                    ),
                                )
                                self._last_compaction_refusal_reason = None
                                self._notify_admitted_request_window(
                                    window, source_count=len(base_request_turn_messages),
                                    reason="provider_native_overflow_after_admission",
                                )
                                _call_attempt += 1
                                continue
                            yield WarningEvent(
                                code="context_auto_compaction_start",
                                message=(
                                    "Provider context limit reached; compacting older "
                                    "context before retrying."
                                ),
                            )
                            overflow_outcome = await self._check_context_overflow(
                                turn_messages,
                                overflow_total_tokens,
                                request_context_insert_index=request_context_insert_index,
                                runtime_context_insert_index=runtime_context_insert_index,
                                protected_turn_start_index=current_turn_start_index,
                                compaction_window_tokens=provider_compaction_window_tokens,
                                request_window_tokens=provider_request_window_tokens,
                                request_window_chars=provider_request_window_chars,
                                estimated_context_chars=provider_estimated_chars,
                                durable_consumer_overflow_proven=(durable_consumer_overflow_proven),
                                provider_overflow=True,
                                consumer_chat_config=call_chat_cfg,
                                request_suffix_messages=request_suffix_messages,
                                request_context_message=request_context_message,
                                runtime_context_message=runtime_context_message,
                            )
                            if overflow_outcome is None:
                                yield self._transition(AgentState.ERROR)
                                terminal_error = self._context_overflow_error()
                                yield terminal_error
                                break
                            if (
                                provider_compaction_refusal_reason
                                and self._last_compaction_refusal_reason is None
                            ):
                                self._last_compaction_refusal_reason = (
                                    provider_compaction_refusal_reason
                                )
                            self._stage_pending_durable_compaction(
                                overflow_outcome,
                                source=_PendingCompactionSource(
                                    compaction_id=overflow_outcome.compaction_id,
                                    messages=list(turn_messages),
                                    rejected_messages=list(request_messages),
                                    request_context_insert_index=request_context_insert_index,
                                    runtime_context_insert_index=runtime_context_insert_index,
                                    protected_turn_start_index=current_turn_start_index,
                                    config=overflow_outcome.runtime_compaction_config,
                                ),
                            )
                            next_request_context_insert_index = (
                                overflow_outcome.request_context_insert_index
                                if overflow_outcome.request_context_insert_index is not None
                                else request_context_insert_index
                            )
                            next_runtime_context_insert_index = (
                                overflow_outcome.runtime_context_insert_index
                                if overflow_outcome.runtime_context_insert_index is not None
                                else runtime_context_insert_index
                            )
                            rebuild_timeout_scope: asyncio.Timeout | None = None
                            try:
                                rebuild_deadline = (
                                    overflow_outcome.compaction_deadline_at_monotonic
                                    if not overflow_outcome.ephemeral_only
                                    else None
                                )
                                if rebuild_deadline is None:
                                    next_request_messages = (
                                        await self._provider_request_messages_async(
                                            [*overflow_outcome.messages, *request_suffix_messages],
                                            request_context_message=(request_context_message),
                                            request_context_insert_index=(
                                                next_request_context_insert_index
                                            ),
                                            runtime_context_message=(runtime_context_message),
                                            runtime_context_insert_index=(
                                                next_runtime_context_insert_index
                                            ),
                                        )
                                    )
                                else:
                                    rebuild_timeout_scope = asyncio.timeout_at(rebuild_deadline)
                                    async with rebuild_timeout_scope:
                                        next_request_messages = (
                                            await self._provider_request_messages_async(
                                                [
                                                    *overflow_outcome.messages,
                                                    *request_suffix_messages,
                                                ],
                                                request_context_message=(request_context_message),
                                                request_context_insert_index=(
                                                    next_request_context_insert_index
                                                ),
                                                runtime_context_message=(runtime_context_message),
                                                runtime_context_insert_index=(
                                                    next_runtime_context_insert_index
                                                ),
                                            )
                                        )
                            except asyncio.CancelledError:
                                self._terminalize_pending_durable_compaction(
                                    status="cancelled",
                                    reason="request_rebuild_cancelled",
                                )
                                raise
                            except TimeoutError:
                                if (
                                    rebuild_timeout_scope is None
                                    or not rebuild_timeout_scope.expired()
                                ):
                                    # A timeout raised by the rebuild body belongs
                                    # to that operation, not the summary deadline.
                                    self._terminalize_pending_durable_compaction(
                                        status="failed", reason="request_rebuild_failed",
                                    )
                                    raise
                                try:
                                    # The generated checkpoint is still uninstalled.
                                    # Recover only from canonical history/current
                                    # work and retain the original parent's deadline.
                                    window = await self._recover_progressed_request_window(
                                        turn_messages,
                                        rejected_messages=request_messages,
                                        protected_turn_start_index=current_turn_start_index,
                                        request_context_insert_index=request_context_insert_index,
                                        runtime_context_insert_index=runtime_context_insert_index,
                                        chat_config=call_chat_cfg,
                                        tools=provider_tools_for_call,
                                        request_context_message=request_context_message,
                                        runtime_context_message=runtime_context_message,
                                        request_suffix_messages=request_suffix_messages,
                                        compaction_config=overflow_outcome.runtime_compaction_config,
                                        reason="compaction_deadline_exceeded",
                                    )
                                except asyncio.CancelledError:
                                    self._terminalize_pending_durable_compaction(
                                        status="cancelled", reason="request_window_cancelled",
                                    )
                                    raise
                                except _CompactionParentDeadlineError:
                                    self._terminalize_pending_durable_compaction(
                                        status="cancelled", reason="parent_deadline_exceeded",
                                    )
                                    raise
                                except Exception:
                                    self._terminalize_pending_durable_compaction(
                                        status="failed", reason="request_rebuild_failed",
                                    )
                                    raise
                                if window is not None:
                                    message_count_request_view = _MessageCountRequestView(
                                        messages=window.messages,
                                        canonical_tail_start=len(turn_messages),
                                        request_context_insert_index=(
                                            window.request_context_insert_index
                                            if window.request_context_insert_index is not None
                                            else request_context_insert_index
                                        ),
                                        runtime_context_insert_index=(
                                            window.runtime_context_insert_index
                                            if window.runtime_context_insert_index is not None
                                            else runtime_context_insert_index
                                        ),
                                        protected_turn_start_index=(
                                            window.protected_turn_start_index
                                            if window.protected_turn_start_index is not None
                                            else current_turn_start_index
                                        ),
                                    )
                                    # This request-scoped recovery owns the one
                                    # terminal for the expired operation. Never
                                    # persist the abandoned checkpoint candidate.
                                    self._pending_durable_compaction_event = None
                                    self._pending_durable_compaction_source = None
                                    self._compaction_failed_this_turn = True
                                    self._last_compaction_refusal_reason = None
                                    self._notify_admitted_request_window(
                                        window, source_count=len(turn_messages),
                                        reason="compaction_deadline_exceeded",
                                    )
                                    _call_attempt += 1
                                    continue
                                self._terminalize_pending_durable_compaction(
                                    status="timed_out",
                                    reason="compaction_deadline_exceeded",
                                )
                                yield self._transition(AgentState.ERROR)
                                terminal_error = ErrorEvent(
                                    message=(
                                        "Context compaction could not rebuild the "
                                        "provider request before its absolute deadline."
                                    ),
                                    code="compaction_deadline_exceeded",
                                )
                                yield terminal_error
                                break
                            except Exception:
                                self._terminalize_pending_durable_compaction(
                                    status="failed",
                                    reason="request_rebuild_failed",
                                )
                                raise
                            if not self._provider_request_is_smaller(
                                request_messages,
                                next_request_messages,
                            ):
                                yield self._transition(AgentState.ERROR)
                                if (
                                    self._last_compaction_refusal_reason
                                    != "provider_recent_tail_too_large"
                                ):
                                    self._last_compaction_refusal_reason = "compaction_not_smaller"
                                self._terminalize_pending_durable_compaction(
                                    status="failed",
                                    reason="compaction_not_smaller",
                                )
                                terminal_error = self._context_overflow_error()
                                yield terminal_error
                                break
                            next_active_user_index = _active_user_message_index_for_request(
                                next_request_messages,
                                current_user_text=(self._current_turn_message or ""),
                            )
                            next_chat_cfg = call_chat_cfg.model_copy(
                                update={"active_user_message_index": (next_active_user_index)}
                            )
                            stable_live_recovery: CompactionOutcome | None = None
                            if durable_consumer_overflow_proven is True:
                                durable_next_projection = (
                                    self._project_durable_consumer_final_request(
                                        next_request_messages,
                                        tools=provider_tools_for_call,
                                        active_config=next_chat_cfg,
                                    )
                                )
                                admission_proof = (
                                    durable_next_projection.proof
                                    if durable_next_projection is not None
                                    else {}
                                )
                                logger.debug(
                                    "compaction.consumer_admission_projection",
                                    consumer="durable",
                                    ephemeral_only=overflow_outcome.ephemeral_only,
                                    active_user_found=next_active_user_index is not None,
                                    fits=(
                                        durable_next_projection.fits
                                        if durable_next_projection is not None
                                        else None
                                    ),
                                    estimated_tokens=admission_proof.get("estimated_tokens"),
                                    effective_token_budget=admission_proof.get(
                                        "effective_proof_token_budget"
                                    ),
                                    estimated_chars=admission_proof.get("estimated_chars"),
                                    effective_char_budget=admission_proof.get(
                                        "effective_proof_budget"
                                    ),
                                )
                                if (
                                    next_active_user_index is None
                                    or durable_next_projection is None
                                    or not durable_next_projection.fits
                                ):
                                    stable_protected_start = (
                                        overflow_outcome.protected_turn_start_index
                                        if (overflow_outcome.protected_turn_start_index is not None)
                                        else current_turn_start_index
                                    )
                                    stable_source_messages = overflow_outcome.messages
                                    stable_source_request_index = next_request_context_insert_index
                                    stable_source_runtime_index = next_runtime_context_insert_index
                                    if overflow_outcome.ephemeral_only:
                                        # Rebuild from authoritative input, never
                                        # promote an omitted window to coverage.
                                        stable_source_messages = turn_messages
                                        stable_protected_start = current_turn_start_index
                                        stable_source_request_index = request_context_insert_index
                                        stable_source_runtime_index = runtime_context_insert_index
                                    if (
                                        next_active_user_index is not None
                                        and durable_next_projection is not None
                                        and self._live_turn_compaction_boundary(
                                            stable_source_messages,
                                            protected_turn_start_index=(stable_protected_start),
                                        )
                                        is not None
                                    ):
                                        try:
                                            stable_live_recovery = (
                                                await self._recover_live_turn_request_overflow(
                                                    stable_source_messages,
                                                    protected_turn_start_index=(
                                                        stable_protected_start
                                                    ),
                                                    context_window_tokens=(
                                                        provider_request_window_tokens
                                                        or max(
                                                            1,
                                                            int(
                                                                self._durable_consumer_window_tokens
                                                                or self.config.context_window_tokens
                                                            ),
                                                        )
                                                    ),
                                                    context_window_chars=(
                                                        provider_request_window_chars
                                                    ),
                                                    request_context_insert_index=(
                                                        stable_source_request_index
                                                    ),
                                                    runtime_context_insert_index=(
                                                        stable_source_runtime_index
                                                    ),
                                                    consumer_chat_config=next_chat_cfg,
                                                    request_suffix_messages=request_suffix_messages,
                                                    request_context_message=request_context_message,
                                                    runtime_context_message=runtime_context_message,
                                                    shared_compaction_config=(
                                                        overflow_outcome.runtime_compaction_config
                                                    ),
                                                )
                                            )
                                        except asyncio.CancelledError:
                                            raise
                                        except (
                                            _CompactionParentDeadlineError,
                                            UsageAccountingUnavailableError,
                                        ):
                                            raise
                                        except Exception as exc:  # noqa: BLE001
                                            logger.warning(
                                                "compaction.stable_live_turn_projection_failed",
                                                error_type=type(exc).__name__,
                                                error=str(exc),
                                            )
                                    if stable_live_recovery is not None:
                                        stable_live_request_index = (
                                            stable_live_recovery.request_context_insert_index
                                            if (
                                                stable_live_recovery.request_context_insert_index
                                                is not None
                                            )
                                            else next_request_context_insert_index
                                        )
                                        stable_live_runtime_index = (
                                            stable_live_recovery.runtime_context_insert_index
                                            if (
                                                stable_live_recovery.runtime_context_insert_index
                                                is not None
                                            )
                                            else next_runtime_context_insert_index
                                        )
                                        stable_live_request_messages = (
                                            await self._provider_request_messages_async(
                                                [
                                                    *stable_live_recovery.messages,
                                                    *request_suffix_messages,
                                                ],
                                                request_context_message=(request_context_message),
                                                request_context_insert_index=(
                                                    stable_live_request_index
                                                ),
                                                runtime_context_message=(runtime_context_message),
                                                runtime_context_insert_index=(
                                                    stable_live_runtime_index
                                                ),
                                            )
                                        )
                                        stable_live_active_user_index = (
                                            _active_user_message_index_for_request(
                                                stable_live_request_messages,
                                                current_user_text=(
                                                    self._current_turn_message or ""
                                                ),
                                            )
                                        )
                                        stable_live_chat_cfg = call_chat_cfg.model_copy(
                                            update={
                                                "active_user_message_index": (
                                                    stable_live_active_user_index
                                                )
                                            }
                                        )
                                        stable_live_projection = (
                                            self._project_durable_consumer_final_request(
                                                stable_live_request_messages,
                                                tools=provider_tools_for_call,
                                                active_config=(stable_live_chat_cfg),
                                            )
                                        )
                                        if (
                                            stable_live_active_user_index is not None
                                            and stable_live_projection is not None
                                            and stable_live_projection.fits
                                        ):
                                            next_request_messages = stable_live_request_messages
                                            next_active_user_index = stable_live_active_user_index
                                            next_chat_cfg = stable_live_chat_cfg
                                            durable_next_projection = stable_live_projection
                                        else:
                                            stable_live_recovery = None
                                    if (
                                        next_active_user_index is None
                                        or durable_next_projection is None
                                        or not durable_next_projection.fits
                                    ):
                                        self._last_compaction_refusal_reason = (
                                            "compaction_consumer_admission_failed"
                                        )
                                        self._terminalize_pending_durable_compaction(
                                            status="failed",
                                            reason=("compaction_consumer_admission_failed"),
                                        )
                                        yield self._transition(AgentState.ERROR)
                                        terminal_error = self._context_overflow_error()
                                        yield terminal_error
                                        break
                                if not overflow_outcome.ephemeral_only:
                                    pending_event = self._pending_durable_compaction_event
                                    if pending_event is None:
                                        self._last_compaction_refusal_reason = (
                                            "compaction_consumer_admission_failed"
                                        )
                                        yield self._transition(AgentState.ERROR)
                                        terminal_error = self._context_overflow_error()
                                        yield terminal_error
                                        break
                                    # Stable consumer admission, rather than the
                                    # temporary routed leg, owns installation.
                                    # Clear before yielding so cancellation after
                                    # persistence cannot produce a second
                                    # terminal lifecycle event.
                                    self._pending_durable_compaction_event = None
                                    self._pending_durable_compaction_source = None
                                    yield pending_event
                                    turn_messages = overflow_outcome.messages
                                    request_context_insert_index = next_request_context_insert_index
                                    runtime_context_insert_index = next_runtime_context_insert_index
                                    if overflow_outcome.protected_turn_start_index is not None:
                                        current_turn_start_index = (
                                            overflow_outcome.protected_turn_start_index
                                        )
                                    message_count_request_view = None
                            next_projection = project_provider_final_request(
                                self.provider,
                                next_request_messages,
                                provider_tools_for_call,
                                next_chat_cfg,
                            )
                            if (
                                stable_live_recovery is not None
                                and next_active_user_index is not None
                                and next_projection is not None
                                and next_projection.fits
                            ):
                                message_count_request_view = _MessageCountRequestView(
                                    messages=stable_live_recovery.messages,
                                    canonical_tail_start=len(turn_messages),
                                    request_context_insert_index=(
                                        stable_live_recovery.request_context_insert_index
                                        if (
                                            stable_live_recovery.request_context_insert_index
                                            is not None
                                        )
                                        else next_request_context_insert_index
                                    ),
                                    runtime_context_insert_index=(
                                        stable_live_recovery.runtime_context_insert_index
                                        if (
                                            stable_live_recovery.runtime_context_insert_index
                                            is not None
                                        )
                                        else next_runtime_context_insert_index
                                    ),
                                    protected_turn_start_index=(
                                        stable_live_recovery.protected_turn_start_index
                                        if (
                                            stable_live_recovery.protected_turn_start_index
                                            is not None
                                        )
                                        else current_turn_start_index
                                    ),
                                )
                                self._last_compaction_refusal_reason = None
                                _call_attempt += 1
                                continue
                            if (
                                next_active_user_index is None
                                or next_projection is None
                                or not next_projection.fits
                            ):
                                routed_recovery = stable_live_recovery
                                routed_protected_start = (
                                    overflow_outcome.protected_turn_start_index
                                    if overflow_outcome.protected_turn_start_index is not None
                                    else current_turn_start_index
                                )
                                routed_source_messages = overflow_outcome.messages
                                routed_source_request_index = next_request_context_insert_index
                                routed_source_runtime_index = next_runtime_context_insert_index
                                if overflow_outcome.ephemeral_only:
                                    routed_source_messages = turn_messages
                                    routed_protected_start = current_turn_start_index
                                    routed_source_request_index = request_context_insert_index
                                    routed_source_runtime_index = runtime_context_insert_index
                                if (
                                    routed_recovery is None
                                    and next_active_user_index is not None
                                    and next_projection is not None
                                    and (
                                        overflow_outcome.ephemeral_only
                                        or durable_consumer_overflow_proven is True
                                    )
                                    and self._live_turn_compaction_boundary(
                                        routed_source_messages,
                                        protected_turn_start_index=(routed_protected_start),
                                    )
                                    is not None
                                ):
                                    try:
                                        routed_recovery = (
                                            await self._recover_live_turn_request_overflow(
                                                routed_source_messages,
                                                protected_turn_start_index=(routed_protected_start),
                                                context_window_tokens=(
                                                    provider_request_window_tokens
                                                    or self.config.context_window_tokens
                                                ),
                                                context_window_chars=(
                                                    provider_request_window_chars
                                                ),
                                                request_context_insert_index=(
                                                    routed_source_request_index
                                                ),
                                                runtime_context_insert_index=(
                                                    routed_source_runtime_index
                                                ),
                                                shared_compaction_config=(
                                                    overflow_outcome.runtime_compaction_config
                                                ),
                                            )
                                        )
                                    except asyncio.CancelledError:
                                        raise
                                    except (
                                        _CompactionParentDeadlineError,
                                        UsageAccountingUnavailableError,
                                    ):
                                        raise
                                    except Exception as exc:  # noqa: BLE001
                                        logger.warning(
                                            "compaction.routed_live_turn_projection_failed",
                                            error_type=type(exc).__name__,
                                            error=str(exc),
                                        )
                                if routed_recovery is not None:
                                    routed_request_index = (
                                        routed_recovery.request_context_insert_index
                                        if (
                                            routed_recovery.request_context_insert_index is not None
                                        )
                                        else next_request_context_insert_index
                                    )
                                    routed_runtime_index = (
                                        routed_recovery.runtime_context_insert_index
                                        if (
                                            routed_recovery.runtime_context_insert_index is not None
                                        )
                                        else next_runtime_context_insert_index
                                    )
                                    routed_request_messages = (
                                        await self._provider_request_messages_async(
                                            routed_recovery.messages,
                                            request_context_message=(request_context_message),
                                            request_context_insert_index=(routed_request_index),
                                            runtime_context_message=(runtime_context_message),
                                            runtime_context_insert_index=(routed_runtime_index),
                                        )
                                    )
                                    routed_active_user_index = (
                                        _active_user_message_index_for_request(
                                            routed_request_messages,
                                            current_user_text=(self._current_turn_message or ""),
                                        )
                                    )
                                    routed_chat_cfg = call_chat_cfg.model_copy(
                                        update={
                                            "active_user_message_index": (routed_active_user_index)
                                        }
                                    )
                                    routed_projection = project_provider_final_request(
                                        self.provider,
                                        routed_request_messages,
                                        provider_tools_for_call,
                                        routed_chat_cfg,
                                    )
                                    if (
                                        routed_active_user_index is not None
                                        and routed_projection is not None
                                        and routed_projection.fits
                                    ):
                                        message_count_request_view = _MessageCountRequestView(
                                            messages=(routed_recovery.messages),
                                            canonical_tail_start=len(turn_messages),
                                            request_context_insert_index=(routed_request_index),
                                            runtime_context_insert_index=(routed_runtime_index),
                                            protected_turn_start_index=(
                                                routed_recovery.protected_turn_start_index
                                                if (
                                                    routed_recovery.protected_turn_start_index
                                                    is not None
                                                )
                                                else current_turn_start_index
                                            ),
                                        )
                                        self._last_compaction_refusal_reason = None
                                        _call_attempt += 1
                                        continue
                                self._last_compaction_refusal_reason = (
                                    "provider_request_budget_exhausted"
                                    if durable_consumer_overflow_proven is True
                                    else "compaction_final_admission_failed"
                                )
                                self._terminalize_pending_durable_compaction(
                                    status="failed",
                                    reason=self._last_compaction_refusal_reason,
                                )
                                yield self._transition(AgentState.ERROR)
                                terminal_error = self._context_overflow_error()
                                yield terminal_error
                                break
                            if overflow_outcome.ephemeral_only:
                                message_count_request_view = _MessageCountRequestView(
                                    messages=overflow_outcome.messages,
                                    canonical_tail_start=len(turn_messages),
                                    request_context_insert_index=(
                                        next_request_context_insert_index
                                    ),
                                    runtime_context_insert_index=(
                                        next_runtime_context_insert_index
                                    ),
                                    protected_turn_start_index=(
                                        overflow_outcome.protected_turn_start_index
                                        if overflow_outcome.protected_turn_start_index is not None
                                        else current_turn_start_index
                                    ),
                                )
                            else:
                                turn_messages = overflow_outcome.messages
                                request_context_insert_index = next_request_context_insert_index
                                runtime_context_insert_index = next_runtime_context_insert_index
                                if overflow_outcome.protected_turn_start_index is not None:
                                    current_turn_start_index = (
                                        overflow_outcome.protected_turn_start_index
                                    )
                                message_count_request_view = None
                            _call_attempt += 1
                            continue
                        retry_failed_call_safe = (
                            getattr(self.provider, "retry_failed_call_safe", True) is not False
                        )
                        connection_failed = provider_error.code == CONNECTION_FAILED_CODE
                        if (
                            connection_failed and retry_failed_call_safe
                            and not getattr(provider_error, "recovery_exhausted", False)
                        ):
                            connection_retry_delay = recovery_delay_seconds(
                                kind=ProviderFailureKind.TRANSPORT_TRANSIENT,
                                attempt=_connection_wait_attempt,
                                provider_retry_after_s=provider_error.retry_after_s,
                                connection_failed=True, deadline_at_monotonic=_total_deadline,
                            )
                            if connection_retry_delay is None:
                                yield self._transition(AgentState.ERROR)
                                terminal_error = ErrorEvent(
                                    message=_safe_provider_terminal_message(
                                        failure_kind, provider_error.code,
                                    ), code=provider_error.code,
                                    failure_kind=failure_kind.value,
                                    http_status=provider_error.http_status,
                                )
                                yield terminal_error
                                break
                            _connection_wait_attempt += 1
                            yield ProviderActivityEvent(
                                activity_id=provider_activity_id,
                                model=self._provider_activity_model(),
                                phase="retry_wait",
                                reason="transport_transient",
                                retry_attempt=_connection_wait_attempt,
                                retry_limit=0,
                                retry_after_ms=math.ceil(connection_retry_delay * 1000),
                                started_at=time.time_ns() // 1_000_000,
                            )
                            async with asyncio.timeout_at(_total_deadline):
                                await sleep_before_retry(connection_retry_delay)
                            next_provider_activity_reason = "transport_transient"
                            yield ProviderActivityEvent(
                                activity_id=provider_activity_id,
                                model=self._provider_activity_model(),
                                phase="retrying",
                                reason="transport_transient",
                                retry_attempt=_connection_wait_attempt,
                                retry_limit=0,
                                started_at=time.time_ns() // 1_000_000,
                            )
                            _call_attempt += 1
                            continue
                        _connection_wait_attempt = 0

                        fallback_from_model = self._provider_activity_model()
                        if (
                            provider_error.code == "provider_retry_after_deadline"
                            and retry_failed_call_safe
                            and self._switch_to_invalid_response_fallback(
                                provider_error.code,
                                requires_tools=bool(provider_tools_for_call),
                                exclude_current_authority=True,
                            )
                        ):
                            next_provider_activity_reason = "rate_limited"
                            yield ProviderActivityEvent(
                                activity_id=provider_activity_id,
                                model=self._provider_activity_model(),
                                phase="fallback",
                                from_model=fallback_from_model,
                                reason="rate_limited",
                                retry_attempt=_call_attempt + 1,
                                retry_limit=_fallback.max_retries,
                                started_at=time.time_ns() // 1_000_000,
                            )
                            _call_attempt += 1
                            continue

                        # A wait that cannot fit may only move to a different
                        # authority above. Never replay the rate-limited leg.
                        should_retry = (
                            not getattr(provider_error, "recovery_exhausted", False)
                            and provider_error.code not in {
                                "provider_retry_after_deadline", "rate_limit_retry_exhausted",
                                "provider_overload_retry_after_deadline",
                                "provider_overload_retry_wait_exhausted"
                            }
                            and (
                                _fallback.should_retry(kind, _retry_attempt)
                                or failure_kind is ProviderFailureKind.RATE_LIMITED
                                and _retry_attempt < _fallback.max_retries
                            )
                        )
                        if should_retry and not retry_failed_call_safe:
                            _log.warning(
                                "provider.retry_suppressed",
                                reason_code="composite_provider",
                                kind=kind.value,
                                provider=getattr(self.provider, "provider_name", ""),
                            )
                            should_retry = False
                        if not should_retry:
                            yield self._transition(AgentState.ERROR)
                            terminal_error = ErrorEvent(
                                message=_safe_provider_terminal_message(
                                    failure_kind,
                                    provider_error.code,
                                ),
                                code=safe_provider_failure_code(
                                    provider_error.code,
                                    failure_kind.value,
                                ),
                                failure_kind=failure_kind.value,
                                http_status=provider_error.http_status,
                            )
                            yield terminal_error
                            break
                        resolved_retry_delay = recovery_delay_seconds(
                            kind=failure_kind, attempt=_retry_attempt,
                            provider_retry_after_s=provider_error.retry_after_s,
                            base_ms=_fallback.base_backoff_ms,
                            max_ms=_fallback.max_backoff_ms,
                            deadline_at_monotonic=_total_deadline,
                        )
                        reason = _provider_activity_reason_for_failure(failure_kind)
                        retry_exceeds_deadline = bool(
                            resolved_retry_delay is not None
                            and _total_deadline is not None
                            and _loop.time() + resolved_retry_delay >= _total_deadline
                        )
                        if resolved_retry_delay is None or retry_exceeds_deadline:
                            fallback_from_model = self._provider_activity_model()
                            fallback_selected = self._switch_to_invalid_response_fallback(
                                failure_kind.value,
                                requires_tools=bool(provider_tools_for_call),
                            )
                            if fallback_selected:
                                next_provider_activity_reason = reason
                                yield ProviderActivityEvent(
                                    activity_id=provider_activity_id,
                                    model=self._provider_activity_model(),
                                    phase="fallback",
                                    from_model=fallback_from_model,
                                    reason=reason,
                                    retry_attempt=_retry_attempt + 1,
                                    retry_limit=_fallback.max_retries,
                                    retry_after_ms=0,
                                    started_at=time.time_ns() // 1_000_000,
                                )
                                _call_attempt += 1
                                continue
                            yield self._transition(AgentState.ERROR)
                            terminal_error = ErrorEvent(
                                message=_safe_provider_terminal_message(
                                    failure_kind,
                                    provider_error.code,
                                ),
                                code=safe_provider_failure_code(
                                    provider_error.code,
                                    failure_kind.value,
                                ),
                                failure_kind=failure_kind.value,
                                http_status=provider_error.http_status,
                            )
                            yield terminal_error
                            break
                        _log.warning(
                            "provider.retry",
                            attempt=_retry_attempt + 1,
                            kind=kind.value,
                            delay_s=round(resolved_retry_delay, 2),
                        )
                        yield ProviderActivityEvent(
                            activity_id=provider_activity_id,
                            model=self._provider_activity_model(),
                            phase="retry_wait",
                            reason=reason,
                            retry_attempt=_retry_attempt + 1,
                            retry_limit=_fallback.max_retries,
                            retry_after_ms=math.ceil(resolved_retry_delay * 1000),
                            http_status=provider_error.http_status,
                            started_at=time.time_ns() // 1_000_000,
                        )
                        async with asyncio.timeout_at(_total_deadline):
                            await sleep_before_retry(resolved_retry_delay)
                        _retry_attempt += 1
                        next_provider_activity_reason = reason
                        yield ProviderActivityEvent(
                            activity_id=provider_activity_id,
                            model=self._provider_activity_model(),
                            phase="retrying",
                            reason=reason,
                            retry_attempt=_retry_attempt,
                            retry_limit=_fallback.max_retries,
                            started_at=time.time_ns() // 1_000_000,
                        )
                        _call_attempt += 1

                if terminal_error is not None:
                    break

                response_text = "".join(assistant_text_parts)
                final_stop_reason = (
                    getattr(provider_done_for_log, "stop_reason", None)
                    if provider_done_for_log is not None
                    else None
                )
                final_classification = _classify_provider_attempt(
                    text=response_text,
                    tool_calls=tool_calls,
                    pending_tools=pending_tools,
                    got_done_event=_got_done_event,
                    stop_reason=final_stop_reason,
                    reasoning_content=iter_reasoning_content,
                    reasoning_tokens=iter_reasoning_tokens,
                    user_visible_emitted=attempt_user_visible_emitted,
                )
                if final_classification.kind != _ProviderAttemptKind.OK:
                    if self._execution_context is not None:
                        self._execution_context.drop_pending_tool_buffers(
                            "invalid_provider_attempt"
                        )
                    logger.warning(
                        "provider.invalid_response_unhandled",
                        session_key=self._session_key,
                        model=last_actual_model or self.config.model_id or "",
                        provider=type(self.provider).__name__,
                        classification=final_classification.kind.value,
                        iteration=iterations,
                        call_attempt=_call_attempt,
                        got_done_event=_got_done_event,
                        stop_reason=final_stop_reason,
                        iter_input_tokens=iter_input_tokens,
                        iter_output_tokens=iter_output_tokens,
                        iter_reasoning_tokens=iter_reasoning_tokens,
                        reasoning_chars=len(iter_reasoning_content or ""),
                    )
                    yield self._transition(AgentState.ERROR)
                    if final_classification.kind == _ProviderAttemptKind.INCOMPLETE_TOOLS:
                        terminal_error = ErrorEvent(
                            message="Provider stream ended with an incomplete tool call",
                            code="incomplete_tool_stream",
                        )
                        yield terminal_error
                        break
                    if final_classification.kind == _ProviderAttemptKind.STREAM_INCOMPLETE:
                        terminal_error = ErrorEvent(
                            message="Provider stream ended before a done event",
                            code="provider_stream_incomplete",
                        )
                        yield terminal_error
                        break
                    if final_classification.kind == _ProviderAttemptKind.LENGTH_CAPPED:
                        terminal_error = ErrorEvent(
                            message=_PROVIDER_OUTPUT_TRUNCATED_REPLY,
                            code="provider_output_truncated",
                        )
                        yield terminal_error
                        break
                    terminal_error = ErrorEvent(
                        message="Provider returned an empty response",
                        code="empty_response",
                    )
                    yield terminal_error
                    break

                repeat_message = model_policy_recovery.repeated_call_message(
                    tool_calls, effective_write_count(self._workspace_write_records())
                )
                if repeat_message is not None:
                    # The duplicate was fully received but is never dispatched;
                    # discard its buffered tool UI events and avoid an orphaned
                    # assistant tool-use row in the canonical transcript.
                    if self._execution_context is not None:
                        self._execution_context.drop_pending_tool_buffers("model_policy_no_progress")
                    for preview in discard_tool_previews():
                        yield preview
                    if response_text:
                        turn_messages.append(Message(
                            role="assistant", content=response_text,
                            reasoning_content=iter_reasoning_content,
                        ))
                    turn_messages.append(Message(role="user", content=repeat_message))
                    runtime_recovery_scaffolding_pending = True
                    self.config.metadata["repeated_tool_call_recoveries"] = (
                        self.config.metadata.get("repeated_tool_call_recoveries", 0) + 1
                    )
                    pending_model_quality_retry = "no_progress"
                    yield WarningEvent(
                        code="repeated_tool_call_recovery",
                        message=(
                            "Runtime skipped a repeated identical tool call and "
                            "asked for a different approach."
                        ),
                    )
                    continue

                # Tool events are transactional with the provider attempt. The
                # final classification has already established that a DoneEvent
                # was received and that every tool sequence was closed and
                # validated. Only now can the buffered public events be
                # committed; any retry/error path above discards them.
                if self._execution_context is not None:
                    self._execution_context.commit_provider_attempt(call_id)
                yield ProviderAttemptCommittedEvent(
                    model_call_id=call_id, iteration=iterations,
                    generation_epoch=generation_epoch,
                )
                if self._execution_context is not None and provider_done_for_log is not None:
                    for tool_call in tool_calls:
                        await self._execution_context.commit_tool_round(
                            tool_call.tool_use_id,
                            provider_done_for_log,
                        )
                for pending_tool_event in pending_tool_events:
                    if isinstance(pending_tool_event, ToolUseStartEvent):
                        for preview_id, preview in list(active_tool_previews.items()):
                            if preview.tool_use_id == pending_tool_event.tool_use_id:
                                yield replace(
                                    preview, state="committed", revision=preview.revision + 1,
                                )
                                del active_tool_previews[preview_id]
                    turn_image_retry_barrier_crossed = True
                    yield pending_tool_event
                pending_tool_events.clear()

                if iter_reasoning_content:
                    final_reasoning_parts.append(iter_reasoning_content)

                assembled_text = "".join(assistant_text_parts)
                visible_text = assembled_text
                if visible_text:
                    final_text_parts.append(visible_text)

                preflight_tool_results: dict[str, ToolResult] = {}
                terminal_projection_preflight_error = False
                resolved_tool_calls: list[ToolCall] = []
                for tc in tool_calls:
                    if tc.tool_use_id in preflight_tool_results:
                        resolved_tool_calls.append(tc)
                        continue
                    resolved = self._rehydrate_projected_tool_arguments(tc)
                    if isinstance(resolved, ToolResult):
                        preflight_tool_results[tc.tool_use_id] = resolved
                        if self._is_provider_context_projection_reuse_result(resolved):
                            terminal_projection_preflight_error = True
                        resolved_tool_calls.append(self._sanitize_projected_tool_call_arguments(tc))
                        continue
                    resolved_tool_calls.append(resolved)
                tool_calls = resolved_tool_calls

                if runtime_recovery_scaffolding_pending:
                    cleaned_turn_messages = _drop_runtime_recovery_scaffolding(turn_messages)
                    if message_count_request_view is not None:
                        message_count_request_view = (
                            message_count_request_view.rebase_after_canonical_suffix_cleanup(
                                turn_messages,
                                cleaned_turn_messages,
                            )
                        )
                    turn_messages = cleaned_turn_messages
                    runtime_recovery_scaffolding_pending = False


                # Build assistant message for history
                assistant_content: list[Any] = []
                if iter_thinking_signature:
                    assistant_content.append(
                        ContentBlockThinking(
                            thinking=iter_reasoning_content or "",
                            signature=iter_thinking_signature,
                        )
                    )
                if visible_text:
                    assistant_content.append(ContentBlockText(text=visible_text))
                for tc in tool_calls:
                    assistant_content.append(
                        ContentBlockToolUse(
                            id=tc.tool_use_id,
                            name=tc.tool_name,
                            input=tc.arguments,
                        )
                    )
                native_content = _native_assistant_content(
                    iter_provider_replay, response_text=visible_text, tool_calls=tool_calls,
                )
                if native_content is not None:
                    assistant_content = native_content
                if assistant_content:
                    turn_messages.append(
                        Message(
                            role="assistant",
                            content=assistant_content,
                            reasoning_content=iter_reasoning_content,
                            provider_replay=iter_provider_replay,
                        )
                    )

                # Detect incomplete tool calls (stream interrupted mid-generation)
                if pending_tools and not tool_calls:
                    _log.warning(
                        "agent.stream_interrupted",
                        session_key=self._session_key,
                        pending_tool_ids=list(pending_tools.keys()),
                        pending_tool_names=[acc.tool_name for acc in pending_tools.values()],
                        got_done_event=_got_done_event,
                        text_len=len(assembled_text),
                        iteration=iterations,
                    )
                if not _got_done_event and (assembled_text or pending_tools):
                    _log.warning(
                        "agent.provider_stream_incomplete",
                        session_key=self._session_key,
                        got_text=bool(assembled_text),
                        pending_tools=len(pending_tools),
                        tool_calls=len(tool_calls),
                    )

                # No tool calls → we're done
                if not tool_calls:
                    if tool_failure_finalization_pending:
                        break
                    if await _claim_pending_inputs_for_next_call():
                        # A plain response is also a safe same-turn boundary.
                        # Keep the assistant output already emitted above, then
                        # continue with the claimed steer in this turn.
                        yield self._transition(AgentState.THINKING)
                        continue
                    max_iterations_finalization_pending = False
                    break


                # ------ STREAMING → TOOL_CALLING ------
                yield self._transition(AgentState.TOOL_CALLING)

                # Execute tools and collect results. Concurrent/keyed tools run
                # in bounded batches; mutex tools run serially. Results are
                # emitted in the original tool_calls arrival order regardless
                # of completion order.
                from opensquilla.engine.runtime import (  # noqa: PLC0415
                    _get_tool_concurrency_policy,
                )

                # Attach a live result container before dispatch. A completed
                # tool must survive cancellation or a budget exit before the
                # whole batch reaches its public delivery loop.
                replay_result_message = Message(role="user", content=[])
                turn_messages.append(replay_result_message)
                recorded_result_blocks: dict[str, list[Any]] = {}
                executed_results: list[ToolResult] = []
                turn_yielded = False

                # Map tool_use_id -> ToolResult built up below.
                results_by_id: dict[str, ToolResult] = {}
                executed_tool_calls_by_id: dict[str, ToolCall] = {}
                path_patch_snapshots_by_id: dict[str, ToolCall] = {}
                tool_effect_observations_by_id: dict[str, tuple[int, int, int]] = {}
                tool_cancellation_grace_by_id: dict[str, float] = {}

                def _tool_result_images(
                    tool_use_id: str, *, consume: bool = False
                ) -> list[ContentBlockImage | ContentBlockText]:
                    media_context = self._tool_context or current_tool_context.get()
                    media_by_call = getattr(media_context, "tool_result_media", None)
                    if not isinstance(media_by_call, dict):
                        return []
                    raw_media = (
                        media_by_call.pop(tool_use_id, []) if consume
                        else media_by_call.get(tool_use_id, [])
                    )
                    images: list[ContentBlockImage | ContentBlockText] = []
                    if isinstance(raw_media, list):
                        for image_index, item in enumerate(raw_media, start=1):
                            try:
                                if not isinstance(item, dict):
                                    raise ValueError("invalid image entry")
                                data = item.get("data")
                                mime = normalize_attachment_mime(item.get("mime"))
                                if mime is None or mime not in IMAGE_ATTACHMENT_MIMES:
                                    raise ValueError("unsupported image media type")
                                if not isinstance(data, str) or not (
                                    1 <= len(data) <= 16 * 1024 * 1024
                                ):
                                    raise ValueError("image is empty or exceeds the size limit")
                                validate_image_bytes(base64.b64decode(data, validate=True), mime)
                                attachment_id = item.get("attachment_id")
                                retained_metadata = {
                                    key: value for key in ("name", "local_path", "source_url")
                                    if isinstance(value := item.get(key), str) and value
                                }
                                images.append(
                                    ContentBlockImage(
                                        media_type=mime,
                                        data=data,
                                        attachment_id=(
                                            attachment_id
                                            if isinstance(attachment_id, str) and attachment_id
                                            else None
                                        ),
                                        durable_retained=(
                                            True
                                            if retained_metadata.get("local_path")
                                            or isinstance(attachment_id, str) and attachment_id
                                            else None
                                        ),
                                        name=retained_metadata.get("name"),
                                        local_path=retained_metadata.get("local_path"),
                                        source_url=retained_metadata.get("source_url"),
                                    )
                                )
                            except ValueError:
                                images.append(
                                    ContentBlockText(
                                        text=(
                                            f"[Tool image {image_index} could not be loaded: "
                                            "invalid, unsupported, or oversized image data. "
                                            "This image was not analyzed.]"
                                        )
                                    )
                                )
                    return images

                def _record_completed_tool_result(
                    result: ToolResult,
                    *,
                    images: list[ContentBlockImage | ContentBlockText] | None = None,
                ) -> None:
                    nonlocal tool_images_pending_admission
                    completed_tool_progress.add(result.tool_use_id)
                    image_blocks = (
                        _tool_result_images(result.tool_use_id) if images is None else images
                    )
                    if any(isinstance(block, ContentBlockImage) for block in image_blocks):
                        tool_images_pending_admission = True
                    recorded_result_blocks[result.tool_use_id] = [
                        ContentBlockToolResult(
                            tool_use_id=result.tool_use_id, content=result.content,
                            is_error=result.is_error, execution_status=result.execution_status,
                        ),
                        *image_blocks,
                    ]
                    # Completion order may differ from provider call order.
                    # Only recorded results appear; missing outcomes stay absent.
                    replay_result_message.content = [
                        block for call in tool_calls
                        for block in recorded_result_blocks.get(call.tool_use_id, ())
                    ]

                def _cap_timeout_by_deadlines(timeout: float | None) -> float | None:
                    if _total_deadline is None:
                        return timeout
                    remaining = max(0.0, _total_deadline - _loop.time())
                    return min(timeout, remaining) if timeout is not None else remaining

                async def _run_one(tc: ToolCall) -> ToolResult:
                    nonlocal turn_irreversible_effect_started
                    nonlocal turn_image_retry_barrier_crossed
                    started = time.monotonic()
                    reliability_started = self._begin_tool_reliability_attempt(
                        tool_use_id=tc.tool_use_id,
                        tool_name=tc.tool_name,
                    )
                    self._write_turn_call_log(
                        "tool_request",
                        iteration=iterations,
                        tool_use_id=tc.tool_use_id,
                        name=tc.tool_name,
                        arguments=tc.arguments,
                    )
                    execution_tc = path_patch_snapshots_by_id.get(tc.tool_use_id)
                    if execution_tc is None:
                        execution_tc = self._snapshot_apply_patch_path_call(tc)
                        if execution_tc is not tc:
                            path_patch_snapshots_by_id[tc.tool_use_id] = execution_tc
                    approval_id = self._tool_call_string_arg(tc, "approval_id")
                    if approval_id is not None and execution_tc is not tc:
                        execution_arguments = dict(execution_tc.arguments)
                        execution_arguments["approval_id"] = approval_id
                        execution_tc = replace(
                            execution_tc,
                            arguments=execution_arguments,
                        )
                    executed_tool_calls_by_id[tc.tool_use_id] = execution_tc
                    cancellation_policy = self._tool_cancellation_policy(execution_tc)
                    tool_cancellation_grace_by_id.setdefault(
                        tc.tool_use_id,
                        STOP_CANCEL_GRACE_SECONDS,
                    )
                    tool_effect_observations_by_id[tc.tool_use_id] = self._tool_effect_observation()
                    tool_timeout = _cap_timeout_by_deadlines(
                        self._tool_execution_timeout(execution_tc)
                    )
                    snapshot_failure: ToolResult | None = None
                    if (
                        tc.tool_name == "apply_patch"
                        and self._tool_call_string_arg(tc, "path") is not None
                        and not (self._tool_call_string_arg(tc, "patch") or "").strip()
                        and execution_tc is tc
                    ):
                        snapshot_failure = ToolResult(
                            tool_use_id=tc.tool_use_id,
                            tool_name=tc.tool_name,
                            content=(
                                "apply_patch could not securely snapshot the patch file "
                                "before execution. Retry with inline patch text or a "
                                "readable UTF-8 patch file under the workspace or "
                                "configured scratch directory."
                            ),
                            is_error=True,
                            execution_status=runtime_execution_status(
                                "error",
                                reason="patch_snapshot_failed",
                            ),
                        )
                    preflight_result = (
                        preflight_tool_results.get(tc.tool_use_id) or snapshot_failure
                    )
                    if preflight_result is None:
                        preflight_result = tool_failure_recovery.before_call(execution_tc)
                    if tool_timeout is not None and tool_timeout <= 0:
                        preflight_result = ToolResult(
                            tool_use_id=tc.tool_use_id,
                            tool_name=tc.tool_name,
                            content="The task deadline expired before this tool could start.",
                            is_error=True,
                            execution_status=runtime_execution_status(
                                "timeout", reason="runtime_timeout", timed_out=True,
                            ),
                        )
                    if preflight_result is not None:
                        res = preflight_result
                    else:
                        execution_task: asyncio.Task[ToolResult] | None = None
                        cancellation_started = False
                        try:
                            turn_irreversible_effect_started = True
                            turn_image_retry_barrier_crossed = True
                            execution_task = asyncio.create_task(
                                self._execute_tool(execution_tc)
                            )
                            done, _pending = await asyncio.wait(
                                {execution_task},
                                timeout=tool_timeout,
                            )
                            if done:
                                res = execution_task.result()
                            else:
                                cancellation_started = True
                                settled = await cancel_task(
                                    execution_task,
                                    policy=cancellation_policy,
                                    operation=f"tool:{tc.tool_name}",
                                    grace_seconds=TIMEOUT_CANCEL_GRACE_SECONDS,
                                )
                                settlement_note = (
                                    " Cancellation has not finished; execution effects are unknown."
                                    if not settled else
                                    " The local call ended; this does not confirm remote effects."
                                )
                                if tc.tool_name == "video_generate":
                                    settlement_note += (
                                        " The video submission may have been accepted. "
                                        "Do not submit the same generation again automatically."
                                    )
                                if (
                                    cancellation_policy == "must_settle"
                                    and self._tool_effect_observation()
                                    != tool_effect_observations_by_id[tc.tool_use_id]
                                ):
                                    settlement_note = (
                                        " The filesystem operation exceeded its deadline, "
                                        "but its effects settled and were recorded before "
                                        "the turn ended."
                                    )
                                res = ToolResult(
                                    tool_use_id=tc.tool_use_id,
                                    tool_name=tc.tool_name,
                                    content=(
                                        f"Tool '{tc.tool_name}' timed out after "
                                        f"{tool_timeout}s.{settlement_note}"
                                    ),
                                    is_error=True,
                                    execution_status=runtime_execution_status(
                                        "timeout",
                                        reason="runtime_timeout",
                                        timed_out=True,
                                    ),
                                )
                                if (
                                    tc.tool_name == "skill_install_community"
                                    and cancellation_policy == "must_settle"
                                    and execution_task.done()
                                    and not execution_task.cancelled()
                                    and execution_task.exception() is None
                                ):
                                    # The installer settles cancellation against its durable
                                    # commit receipt before returning. Preserve that result.
                                    res = execution_task.result()
                        except asyncio.CancelledError:
                            if (
                                execution_task is not None
                                and not execution_task.done()
                                and not cancellation_started
                            ):
                                await cancel_task(
                                    execution_task,
                                    policy=cancellation_policy,
                                    operation=f"tool:{tc.tool_name}",
                                    grace_seconds=tool_cancellation_grace_by_id.get(
                                        tc.tool_use_id,
                                        STOP_CANCEL_GRACE_SECONDS,
                                    ),
                                )
                            self._end_tool_reliability_attempt(
                                tool_use_id=tc.tool_use_id,
                                started_at=reliability_started,
                            )
                            if execution_task is not None and execution_task.done():
                                try:
                                    settled_result = execution_task.result()
                                except (asyncio.CancelledError, Exception):
                                    pass
                                else:
                                    _record_completed_tool_result(settled_result)
                            raise
                        except TimeoutError:
                            # A TimeoutError raised by the tool itself remains a
                            # runtime timeout, matching the historical boundary.
                            res = ToolResult(
                                tool_use_id=tc.tool_use_id,
                                tool_name=tc.tool_name,
                                content=(
                                    f"Tool '{tc.tool_name}' timed out after {tool_timeout}s"
                                    + (
                                        ". The video submission may have been accepted. "
                                        "Do not submit the same generation again automatically."
                                        if tc.tool_name == "video_generate"
                                        else ""
                                    )
                                ),
                                is_error=True,
                                execution_status=runtime_execution_status(
                                    "timeout",
                                    reason="runtime_timeout",
                                    timed_out=True,
                                ),
                            )
                    tool_failure_recovery.observe(
                        execution_tc, res,
                        repair_observed=(
                            self._tool_effect_observation()
                            != tool_effect_observations_by_id[tc.tool_use_id]
                        ),
                    )
                    duration_ms = int((time.monotonic() - started) * 1000)
                    self._end_tool_reliability_attempt(
                        tool_use_id=tc.tool_use_id,
                        started_at=reliability_started,
                    )
                    self._write_turn_call_log(
                        "tool_response",
                        iteration=iterations,
                        tool_use_id=res.tool_use_id,
                        name=res.tool_name,
                        result=res.content,
                        result_chars=len(res.content),
                        is_error=res.is_error,
                        duration_ms=duration_ms,
                    )
                    _record_completed_tool_result(res)
                    return res

                async def _collect_tool_tasks(
                    task_to_tool_call: dict[asyncio.Task[ToolResult], ToolCall],
                ) -> AsyncIterator[RunHeartbeatEvent]:
                    pending = set(task_to_tool_call)
                    if not pending:
                        return

                    interval = self._tool_activity_heartbeat_interval()
                    started = time.monotonic()
                    last_event_at = started
                    cleanup_grace_seconds = TIMEOUT_CANCEL_GRACE_SECONDS
                    try:
                        while pending:
                            wait_timeout = interval if interval > 0 else None
                            done, pending = await asyncio.wait(
                                pending,
                                timeout=wait_timeout,
                                return_when=asyncio.FIRST_COMPLETED,
                            )
                            if not done:
                                now = time.monotonic()
                                yield RunHeartbeatEvent(
                                    phase="tool",
                                    elapsed_ms=int((now - started) * 1000),
                                    idle_ms=int((now - last_event_at) * 1000),
                                    message="Tool still running",
                                    generation_epoch=generation_epoch,
                                )
                                continue

                            last_event_at = time.monotonic()
                            for task in done:
                                tc = task_to_tool_call[task]
                                try:
                                    outcome = task.result()
                                except asyncio.CancelledError:
                                    outcome = ToolResult(
                                        tool_use_id=tc.tool_use_id,
                                        tool_name=tc.tool_name,
                                        content=f"Tool '{tc.tool_name}' was cancelled",
                                        is_error=True,
                                        execution_status=runtime_execution_status(
                                            "cancelled",
                                            reason="cancelled",
                                        ),
                                    )
                                except Exception as exc:  # noqa: BLE001
                                    outcome = ToolResult(
                                        tool_use_id=tc.tool_use_id,
                                        tool_name=tc.tool_name,
                                        content=f"Tool '{tc.tool_name}' raised: {exc}",
                                        is_error=True,
                                        execution_status=runtime_execution_status(
                                            "error",
                                            reason="runtime_error",
                                        ),
                                    )
                                results_by_id[tc.tool_use_id] = outcome
                                _record_completed_tool_result(outcome)
                    except (asyncio.CancelledError, GeneratorExit):
                        cleanup_grace_seconds = STOP_CANCEL_GRACE_SECONDS
                        raise
                    finally:
                        cleanup_tasks = {
                            task: self._tool_cancellation_policy(task_to_tool_call[task])
                            for task in pending
                        }
                        try:
                            await cancel_tasks(
                                cleanup_tasks,
                                operation="agent_tool_batch",
                                grace_seconds=cleanup_grace_seconds,
                            )
                        finally:
                            for task in pending:
                                tc = task_to_tool_call[task]
                                if tc.tool_name == "skill_install_community":
                                    from opensquilla.skills.install_source import (
                                        resolve_install_source,
                                    )

                                    identifier = str(tc.arguments.get("identifier", ""))
                                    source = resolve_install_source(
                                        identifier, tc.arguments.get("source"),
                                    )
                                    receipt = install_turn.previous(identifier, source)
                                    if receipt is not None:
                                        results_by_id[tc.tool_use_id] = ToolResult(
                                            tool_use_id=tc.tool_use_id,
                                            tool_name=tc.tool_name,
                                            content=json.dumps(receipt),
                                        )
                                result = results_by_id.get(tc.tool_use_id)
                                if (
                                    result is None
                                    or self._tool_cancellation_policy(tc) != "must_settle"
                                    or result.execution_status is None
                                    or result.execution_status.get("status") != "timeout"
                                ):
                                    continue
                                before = tool_effect_observations_by_id.get(tc.tool_use_id)
                                if (
                                    before is not None
                                    and self._tool_effect_observation() != before
                                    and "effects settled" not in result.content
                                ):
                                    results_by_id[tc.tool_use_id] = replace(
                                        result,
                                        content=(
                                            f"{result.content}. The filesystem operation "
                                            "exceeded its deadline, but its effects "
                                            "settled and were recorded before the turn "
                                            "ended."
                                        ),
                                    )
                            for result in results_by_id.values():
                                _record_completed_tool_result(result)

                # Dispatch preserving original order: accumulate consecutive
                # concurrent/keyed tools into a batch and flush before each
                # mutex tool, then run the mutex tool serially. This ensures
                # that a parallel tool appearing after a mutex tool cannot start
                # until that mutex tool has completed.
                parallel_batch: list[ToolCall] = []
                dispatch_boundary: ToolResult | None = None

                def _not_executed_after_dispatch_boundary(
                    tc: ToolCall,
                    boundary: ToolResult,
                ) -> ToolResult:
                    """Pair an undispatched tail call after a hard tool boundary.

                    Providers may emit more than one tool call in a response. Once
                    a serial control tool ends the turn (for example submit_plan),
                    later calls must still receive matching
                    tool-result blocks for transcript validity, but they must not
                    reach dispatch.
                    """

                    return ToolResult(
                        tool_use_id=tc.tool_use_id,
                        tool_name=tc.tool_name,
                        content=json.dumps(
                            {
                                "status": "not_executed",
                                "reason": "prior_tool_dispatch_boundary",
                                "boundary_tool": boundary.tool_name,
                                "boundary_tool_use_id": boundary.tool_use_id,
                            },
                            ensure_ascii=False,
                        ),
                        is_error=True,
                        execution_status=runtime_execution_status(
                            "cancelled",
                            reason="turn_terminated",
                        ),
                    )

                async def _flush_parallel_batch(
                    batch: list[ToolCall],
                ) -> AsyncIterator[RunHeartbeatEvent]:
                    if not batch:
                        return
                    for admitted_call in batch:
                        self._admit_tool_reliability_call(
                            tool_use_id=admitted_call.tool_use_id,
                            tool_name=admitted_call.tool_name,
                        )
                    semaphore = asyncio.Semaphore(self._max_safe_tool_concurrency())
                    keyed_locks: dict[Any, asyncio.Lock] = {}
                    limiters: dict[Any, asyncio.Semaphore] = {}

                    async def _run_limited(tc: ToolCall) -> ToolResult:
                        policy = _get_tool_concurrency_policy(
                            tc.tool_name,
                            tc.arguments,
                            parent_session_key=self._session_key,
                        )
                        key_lock = (
                            keyed_locks.setdefault(policy.key, asyncio.Lock())
                            if policy.key is not None
                            else None
                        )
                        limiter = None
                        if policy.max_inflight is not None:
                            limit_key = policy.limit_key or tc.tool_name
                            limiter = limiters.setdefault(
                                limit_key,
                                asyncio.Semaphore(max(1, int(policy.max_inflight))),
                            )

                        async def _run_after_policy_locks() -> ToolResult:
                            async with tool_failure_recovery.dispatch_slot(tc), semaphore:
                                return await _run_one(tc)

                        async def _run_after_key_lock() -> ToolResult:
                            if limiter is None:
                                return await _run_after_policy_locks()
                            async with limiter:
                                return await _run_after_policy_locks()

                        if key_lock is None:
                            return await _run_after_key_lock()
                        async with key_lock:
                            return await _run_after_key_lock()

                    task_to_tool_call = {asyncio.create_task(_run_limited(tc)): tc for tc in batch}
                    async for event in _collect_tool_tasks(task_to_tool_call):
                        yield event

                for tc in tool_calls:
                    peek_installs = getattr(pending_input_provider, "peek_pending", None)
                    if callable(peek_installs) and peek_installs():
                        install_turn.finalization_allowed = False
                    if dispatch_boundary is not None:
                        results_by_id[tc.tool_use_id] = _not_executed_after_dispatch_boundary(
                            tc,
                            dispatch_boundary,
                        )
                        _record_completed_tool_result(results_by_id[tc.tool_use_id])
                        continue
                    policy = _get_tool_concurrency_policy(
                        tc.tool_name,
                        tc.arguments,
                        parent_session_key=self._session_key,
                    )
                    if policy.mode != "mutex":
                        parallel_batch.append(tc)
                    else:
                        async for event in _flush_parallel_batch(parallel_batch):
                            yield event
                        parallel_batch = []
                        self._admit_tool_reliability_call(
                            tool_use_id=tc.tool_use_id,
                            tool_name=tc.tool_name,
                        )
                        async for event in _collect_tool_tasks(
                            {asyncio.create_task(_run_one(tc)): tc}
                        ):
                            yield event
                        mutex_result = results_by_id.get(tc.tool_use_id)
                        # A structured-input attempt owns the remainder of the
                        # provider response even when its arguments are invalid.
                        # Keep the error non-terminal so the next provider
                        # iteration can correct it, but never let a tail call in
                        # the same response (notably submit_plan) race past it.
                        if mutex_result is not None and (
                            mutex_result.terminates_turn
                            or self._is_turn_yield_result(mutex_result)
                            or tc.tool_name == "request_user_input"
                            or _pending_approval_payload(mutex_result.content) is not None
                        ):
                            dispatch_boundary = mutex_result
                        if mutex_result is not None and install_turn.complete:
                            dispatch_boundary = mutex_result

                async for event in _flush_parallel_batch(parallel_batch):
                    yield event

                # Emit results in original tool_calls order.
                for tc in tool_calls:
                    result = results_by_id[tc.tool_use_id]
                    _record_completed_tool_result(result)
                    result_tool_call = tc
                    for artifact in result.artifacts:
                        yield ArtifactEvent(**_artifact_event_kwargs(artifact))
                    projected_result = await self._project_tool_result_for_delivery(
                        result,
                        tool_call=result_tool_call,
                    )
                    _record_completed_tool_result(projected_result)
                    deferred_user_input_handled = False
                    pending_user_input = (
                        _pending_user_input_payload(result.content)
                        if tc.tool_name == "request_user_input"
                        else None
                    )
                    user_input_provider = getattr(
                        self._tool_context,
                        "user_input_provider",
                        None,
                    )
                    task_id = str(getattr(self._tool_context, "task_id", "") or "").strip()
                    if (
                        pending_user_input is not None
                        and user_input_provider is not None
                        and self._session_key
                        and task_id
                    ):
                        suspend = getattr(self._tool_context, "suspend_compute_slot", None)
                        user_input_wait_started = _loop.time()
                        try:
                            async with suspend() if callable(suspend) else contextlib.nullcontext():
                                public_request = user_input_provider.open_request(
                                    session_key=self._session_key,
                                    task_id=task_id,
                                    tool_use_id=tc.tool_use_id,
                                    payload=pending_user_input,
                                )
                                request_id = str(public_request["request_id"])
                                try:
                                    pending_result = ToolResult(
                                        tool_use_id=tc.tool_use_id,
                                        tool_name=tc.tool_name,
                                        content=json.dumps(public_request, ensure_ascii=False),
                                        is_error=False,
                                    )
                                    projected_pending = (
                                        await self._project_tool_result_for_delivery(
                                            pending_result, tool_call=tc,
                                        )
                                    )
                                    yield ToolResultEvent(
                                        tool_use_id=projected_pending.tool_use_id,
                                        tool_name=projected_pending.tool_name,
                                        result=projected_pending.content,
                                        execution_log_handle=projected_pending.execution_log_handle,
                                        file_snapshot=projected_pending.file_snapshot,
                                        is_error=projected_pending.is_error,
                                        arguments=tc.arguments,
                                        execution_status=projected_pending.execution_status,
                                        effect_outcome=projected_pending.effect_outcome,
                                        generation_epoch=generation_epoch,
                                    )
                                    answers = await user_input_provider.wait_for_response(
                                        request_id,
                                    )
                                finally:
                                    # Also close requests when projection, waiting, or
                                    # the event consumer fails or cancels the turn.
                                    user_input_provider.cancel_request(request_id)
                        finally:
                            # Both human input and fair capacity reacquisition suspend
                            # the active-turn deadline, while retaining this task.
                            if _total_deadline is not None:
                                _total_deadline += max(
                                    0.0, _loop.time() - user_input_wait_started,
                                )
                                if _parent_deadline is not None:
                                    _total_deadline = min(_total_deadline, _parent_deadline)
                        result = ToolResult(
                            tool_use_id=tc.tool_use_id,
                            tool_name=tc.tool_name,
                            content=json.dumps(
                                {
                                    "status": "answered",
                                    "kind": "user_input",
                                    "paused": False,
                                    "request_id": request_id,
                                    "answers": answers,
                                },
                                ensure_ascii=False,
                            ),
                            is_error=False,
                        )
                        _record_completed_tool_result(result)
                        projected_result = await self._project_tool_result_for_delivery(
                            result,
                            tool_call=tc,
                        )
                        self._settle_tool_reliability(
                            tool_use_id=tc.tool_use_id,
                            result=result,
                        )
                        _record_completed_tool_result(projected_result)
                        yield ToolResultEvent(
                            tool_use_id=projected_result.tool_use_id,
                            tool_name=projected_result.tool_name,
                            result=projected_result.content,
                            execution_log_handle=projected_result.execution_log_handle,
                            file_snapshot=projected_result.file_snapshot,
                            is_error=projected_result.is_error,
                            arguments=tc.arguments,
                            execution_status=projected_result.execution_status,
                            effect_outcome=projected_result.effect_outcome,
                            generation_epoch=generation_epoch,
                        )
                        deferred_user_input_handled = True
                    pending_approval = (
                        None
                        if deferred_user_input_handled
                        else _pending_approval_payload(result.content)
                    )
                    if pending_approval is not None:
                        # One logical tool execution may intentionally have more
                        # than one approval boundary (for example, a second
                        # explicit confirmation after backup becomes unavailable).
                        # Keep waiting and resuming the original tool call until it
                        # completes, or until the user denies any step.
                        while pending_approval is not None:
                            suspended = await _suspend_tool_request(tc, pending_approval)
                            assessment = await _review_pending_elevation_if_configured(
                                pending_approval,
                                transcript=turn_messages,
                                runtime_events_path=self.config.runtime_events_path,
                                suspended_action=suspended.action,
                            )
                            # Human-owned approvals need a lifecycle event so the UI
                            # can render its card. Automatic reviews remain internal.
                            if assessment is None:
                                yield ToolResultEvent(
                                    tool_use_id=projected_result.tool_use_id,
                                    tool_name=projected_result.tool_name,
                                    result=projected_result.content,
                                    execution_log_handle=projected_result.execution_log_handle,
                                    file_snapshot=projected_result.file_snapshot,
                                    is_error=projected_result.is_error,
                                    arguments=tc.arguments,
                                    execution_status=projected_result.execution_status,
                                    effect_outcome=projected_result.effect_outcome,
                                    generation_epoch=generation_epoch,
                                )
                            approval_wait_started = _loop.time()
                            suspend = getattr(self._tool_context, "suspend_compute_slot", None)
                            approval_entry = None
                            explicit_human_denial = False
                            try:
                                async with (
                                    suspend() if callable(suspend) else contextlib.nullcontext()
                                ) as finish_without_compute:
                                    await _wait_for_pending_approval_resolution(pending_approval)
                                    from opensquilla.gateway.approval_queue import (
                                        get_approval_queue,
                                    )

                                    try:
                                        approval_entry = await get_approval_queue().get_async(
                                            str(pending_approval["approval_id"])
                                        )
                                    except KeyError:
                                        pass
                                    if approval_entry is not None:
                                        explicit_human_denial = (
                                            approval_entry.resolved
                                            and not approval_entry.approved
                                            and approval_entry.resolution == "denied"
                                            and str(approval_entry.params.get("reviewer") or "user")
                                            == "user"
                                            and str(
                                                approval_entry.params.get("resolutionSource") or ""
                                            ) in {"", "user", "user_web", "user_channel"}
                                            and approval_entry.params.get("humanActionable")
                                            is not False
                                        )
                                    if callable(finish_without_compute) and (
                                        approval_entry is None
                                        or not approval_entry.resolved
                                        or explicit_human_denial
                                    ):
                                        # These branches end below without executing a tool
                                        # or calling the provider. Do not queue terminal
                                        # reporting behind unrelated computation. Expiry
                                        # and automatic rule refusals still resume normally.
                                        finish_without_compute()
                            finally:
                                if _total_deadline is not None:
                                    _total_deadline += max(
                                        0.0, _loop.time() - approval_wait_started,
                                    )
                                    if _parent_deadline is not None:
                                        _total_deadline = min(_total_deadline, _parent_deadline)
                            if approval_entry is None or not approval_entry.resolved:
                                self._set_tool_reliability_terminal(
                                    tool_use_id=tc.tool_use_id,
                                    outcome=ToolOutcome.CANCEL,
                                    error_code=ToolErrorCode.CANCELLED,
                                )
                                self._settle_tool_reliability(
                                    tool_use_id=tc.tool_use_id,
                                    result=result,
                                )
                                terminal_error = ErrorEvent(
                                    code="approval_required",
                                    message="The action is waiting for user approval.",
                                )
                                yield terminal_error
                                turn_yielded = True
                                break
                            if not approval_entry.approved:
                                suspended.deny(str(pending_approval["approval_id"]))
                                resolution = str(approval_entry.resolution or "")
                                rationale = str(
                                    approval_entry.params.get("reviewRationale") or ""
                                ).strip()
                                result_status = (
                                    "approval_expired"
                                    if resolution == "expired"
                                    else "approval_denied"
                                )
                                if explicit_human_denial:
                                    self._set_tool_reliability_terminal(
                                        tool_use_id=tc.tool_use_id,
                                        outcome=ToolOutcome.DENIED,
                                        error_code=ToolErrorCode.POLICY_DENIED,
                                    )
                                else:
                                    self._set_tool_reliability_terminal(
                                        tool_use_id=tc.tool_use_id,
                                        outcome=ToolOutcome.CANCEL,
                                        error_code=ToolErrorCode.CANCELLED,
                                    )
                                result = ToolResult(
                                    tool_use_id=tc.tool_use_id,
                                    tool_name=tc.tool_name,
                                    content=json.dumps(
                                        {
                                            "status": result_status,
                                            "approval_id": pending_approval["approval_id"],
                                            "message": rationale
                                            or (
                                                "The approval expired before the exact "
                                                "action was authorized."
                                                if resolution == "expired"
                                                else "The exact elevated action was not approved."
                                            ),
                                        },
                                        ensure_ascii=False,
                                    ),
                                    is_error=False,
                                    terminates_turn=explicit_human_denial,
                                )
                                _record_completed_tool_result(result)
                                projected_result = await self._project_tool_result_for_delivery(
                                    result,
                                    tool_call=tc,
                                )
                                self._settle_tool_reliability(
                                    tool_use_id=tc.tool_use_id,
                                    result=result,
                                )
                                _record_completed_tool_result(projected_result)
                                yield ToolResultEvent(
                                    tool_use_id=projected_result.tool_use_id,
                                    tool_name=projected_result.tool_name,
                                    result=projected_result.content,
                                    execution_log_handle=projected_result.execution_log_handle,
                                    file_snapshot=projected_result.file_snapshot,
                                    is_error=projected_result.is_error,
                                    arguments=tc.arguments,
                                    execution_status=projected_result.execution_status,
                                    effect_outcome=projected_result.effect_outcome,
                                    generation_epoch=generation_epoch,
                                )
                                # Only a deliberate human refusal is terminal. An
                                # expired record or an internal rule decision must
                                # still reach the model as a non-terminal tool result.
                                if explicit_human_denial:
                                    terminal_error = ErrorEvent(
                                        code="approval_required",
                                        message="The user declined the action; execution stopped.",
                                    )
                                    yield terminal_error
                                    turn_yielded = True
                                break

                            resumed_call = suspended.approve(str(pending_approval["approval_id"]))
                            result = await _run_one(suspended.begin_execution())
                            suspended.complete()
                            result_tool_call = resumed_call
                            for artifact in result.artifacts:
                                yield ArtifactEvent(**_artifact_event_kwargs(artifact))
                            _record_completed_tool_result(result)
                            projected_result = await self._project_tool_result_for_delivery(
                                result,
                                tool_call=result_tool_call,
                            )
                            _record_completed_tool_result(projected_result)
                            pending_approval = _pending_approval_payload(result.content)
                            if pending_approval is None:
                                self._settle_tool_reliability(
                                    tool_use_id=tc.tool_use_id,
                                    result=result,
                                )
                                yield ToolResultEvent(
                                    tool_use_id=projected_result.tool_use_id,
                                    tool_name=projected_result.tool_name,
                                    result=projected_result.content,
                                    execution_log_handle=projected_result.execution_log_handle,
                                    file_snapshot=projected_result.file_snapshot,
                                    is_error=projected_result.is_error,
                                    arguments=tc.arguments,
                                    execution_status=projected_result.execution_status,
                                    effect_outcome=projected_result.effect_outcome,
                                    generation_epoch=generation_epoch,
                                )
                                replay_event = router_control_replay_event_from_payload(
                                    result.content
                                )
                                if replay_event is not None:
                                    yield replay_event
                    elif not deferred_user_input_handled:
                        self._settle_tool_reliability(
                            tool_use_id=tc.tool_use_id,
                            result=result,
                        )
                        yield ToolResultEvent(
                            tool_use_id=projected_result.tool_use_id,
                            tool_name=projected_result.tool_name,
                            result=projected_result.content,
                            execution_log_handle=projected_result.execution_log_handle,
                            file_snapshot=projected_result.file_snapshot,
                            is_error=projected_result.is_error,
                            arguments=tc.arguments,
                            execution_status=projected_result.execution_status,
                            effect_outcome=projected_result.effect_outcome,
                            generation_epoch=generation_epoch,
                        )
                        replay_event = router_control_replay_event_from_payload(result.content)
                        if replay_event is not None:
                            yield replay_event
                    executed_results.append(result)
                    while self._pending_warnings:
                        yield self._pending_warnings.pop(0)
                    if (
                        (
                            result.effect_outcome is not None
                            and result.effect_outcome.loop_action == "stop"
                        )
                        or self._is_turn_yield_result(result)
                        or result.terminates_turn
                    ):
                        turn_yielded = True
                    # Preserve authenticated media as typed blocks. Physical
                    # provider projection decides whether to send bytes or markers.
                    _record_completed_tool_result(
                        projected_result, images=_tool_result_images(tc.tool_use_id, consume=True)
                    )

                actual_tool_errors = [
                    result
                    for result in executed_results
                    if result.is_error and not self._is_not_executed_after_dispatch_boundary(result)
                ]
                turn_tool_errors += len(actual_tool_errors)
                failure_anchor_summary = self._failure_anchor_summary_from_tool_results(
                    tool_calls,
                    executed_results,
                )
                runtime_diff_paths: list[str] | None = None
                runtime_diff_fingerprint: str | None = None
                if runtime_diagnostics is not None:
                    self._runtime_git_state = GitRunState.OK
                    runtime_diff_paths = self._workspace_diff_paths_for_runtime_event()
                    if runtime_diff_paths is not None:
                        runtime_diff_fingerprint = (
                            self._workspace_diff_fingerprint_for_runtime_event()
                        )
                runtime_git_observed = bool(
                    runtime_diff_paths is not None and self._runtime_git_state is GitRunState.OK
                )
                if (
                    runtime_diagnostics is not None
                ) and not runtime_git_observed:
                    self._record_runtime_git_observation_skip(
                        consumers=(
                            "runtime_diagnostics",
                        )
                    )
                if (
                    runtime_diagnostics is not None
                    and runtime_git_observed
                    and runtime_diff_paths is not None
                ):
                    for runtime_event in runtime_diagnostics.observe_tool_results(
                        iteration=iterations,
                        provider_call_count=turn_llm_calls,
                        tool_calls=tool_calls,
                        results=executed_results,
                        read_records=self._workspace_read_records(),
                        write_records=self._workspace_write_records(),
                        scratch_records=self._scratch_write_records(),
                        diff_paths=runtime_diff_paths,
                        diff_fingerprint=runtime_diff_fingerprint,
                        failure_anchor_summary=failure_anchor_summary,
                    ):
                        append_runtime_event(self.config.runtime_events_path, runtime_event)
                if install_turn.complete:
                    await _claim_pending_inputs_for_next_call()
                    peek_installs = getattr(pending_input_provider, "peek_pending", None)
                    if callable(peek_installs) and peek_installs():
                        install_turn.finalization_allowed = False
                if install_turn.complete:
                    final_response_text = install_turn.final_text()
                    final_text_parts[:] = [final_response_text]
                    applied_model_call_boundaries.clear()
                    yield TextDeltaEvent(
                        text=final_response_text, presentation="answer",
                        generation_epoch=generation_epoch,
                    )
                    break
                budget_error = (
                    _turn_budget_error()
                )
                if terminal_error is None:
                    terminal_error = budget_error
                if terminal_error is not None:
                    yield self._transition(AgentState.ERROR)
                    yield terminal_error
                    break

                if any(
                    _is_threshold_denial(result) for result in executed_results
                ):
                    yield self._transition(AgentState.ERROR)
                    terminal_error = ErrorEvent(
                        message=(
                            "Autonomous execution paused after repeated sandbox denials. "
                            "Human intervention is required before continuing."
                        ),
                        code="sandbox_threshold_exceeded",
                    )
                    yield terminal_error
                    break

                # Completed results are already in the canonical user message.
                await _claim_pending_inputs_for_next_call()
                peek_installs = getattr(pending_input_provider, "peek_pending", None)
                if callable(peek_installs) and peek_installs():
                    install_turn.finalization_allowed = False
                if terminal_projection_preflight_error:
                    self._write_turn_call_log(
                        "tool_argument_projection_rehydrate_recovery",
                        iteration=iterations,
                        tool_use_ids=sorted(preflight_tool_results),
                    )
                model_policy_recovery.observe_results(tool_calls, executed_results)
                if not turn_yielded and validation_failure(executed_results):
                    pending_model_quality_retry = "validation_failure"
                if turn_yielded:
                    break
                tool_failure_recovery.observe_reads(
                    [] if pending_input_batch_staged else tool_calls, executed_results,
                    image_fingerprints=(
                        hash((block.media_type, block.data))
                        for blocks in recorded_result_blocks.values()
                        for block in blocks
                        if isinstance(block, ContentBlockImage)
                    ),
                )
                if tool_failure_recovery.exhausted:
                    tool_failure_finalization_pending = True
                    self._write_turn_call_log(
                        "turn_policy_decision", action="finalize_without_tools",
                        reason=tool_failure_recovery.terminal_code, iteration=iterations,
                    )
                # ------ TOOL_CALLING → THINKING ------
                yield self._transition(AgentState.THINKING)
                # Loop continues

        except TimeoutError:
            yield self._transition(AgentState.ERROR)
            if self.config.timeout > 0:
                timeout_message = f"Agent turn timed out after {self.config.timeout}s"
            else:
                timeout_message = "Agent turn timed out"
            terminal_error = ErrorEvent(
                message=timeout_message,
                code="agent_runtime_timeout",
            )
            yield terminal_error

        if pending_input_batch_staged and staged_pending_input_message is not None:
            # The turn ended after claim but before a provider call could
            # acknowledge the batch. Keep it out of the agent's canonical
            # history; the owning runtime will reclaim and promote it.
            turn_messages = [
                item for item in turn_messages if item is not staged_pending_input_message
            ]

        if terminal_error is None:
            # Persist successful turns into in-memory history. Error turns are
            # persisted by TurnRunner as system errors, while their usage still
            # flows through the final DoneEvent below when provider usage exists.
            # Restore only the unchanged historical prefix from its canonical,
            # sanitized image-bearing view.  This is deliberately conservative:
            # compaction or recovery may replace a prefix, in which case its
            # authoritative rebuilt form wins instead of being overwritten.
            if len(turn_messages) >= len(initial_provider_history) and all(
                turn_messages[index] is projected_message
                for index, projected_message in enumerate(initial_provider_history)
            ):
                turn_messages[: len(history)] = canonical_history
            self._history = [
                *turn_messages[:current_turn_start_index],
                *project_incomplete_tool_history(turn_messages[current_turn_start_index:]),
            ]
            self._write_context_stage("session:after", self._history)

        # ------ → DONE ------
        # Compute per-turn cost from pricing table
        done_model = last_actual_model
        if not done_model and self._usage_tracker and self._session_key:
            su = self._usage_tracker.get(self._session_key)
            if su and su.model_id:
                done_model = su.model_id
        if not done_model:
            done_model = self.config.model_id or ""
        if not done_model and turn_has_error_usage_receipt:
            done_model = next(
                (
                    str(row.get("model") or "")
                    for row in turn_model_usage_breakdown
                    if isinstance(row, dict) and row.get("model")
                ),
                "",
            )
        done_provider = (
            last_actual_provider
            or self.config.provider_id
            or getattr(self.provider, "provider_id", "")
            or getattr(self.provider, "provider_name", "")
            or ""
        )
        from opensquilla.engine.pricing import estimate_cost, resolve_model_price

        resolved_turn_price = resolve_model_price(done_model, done_provider)
        turn_estimate = (
            estimate_cost(
                input_tokens=total_input_tokens,
                output_tokens=total_output_tokens,
                cache_read_tokens=total_cached_tokens,
                cache_write_tokens=total_cache_write_tokens,
                price=resolved_turn_price.entry,
            )
            if resolved_turn_price.has_accounting_price
            else None
        )
        estimated_cost = turn_estimate.cost_usd if turn_estimate is not None else 0.0
        turn_estimate_basis = turn_estimate.basis if turn_estimate is not None else None
        estimate_basis: str | None
        if total_provider_billed_entries and not total_unbilled_entries:
            done_cost = total_billed_cost
            cost_source = "provider_billed"
            estimate_basis = None
        elif total_provider_billed_entries:
            # The tracker/model breakdown below supplies the exact estimated
            # component when available. Preserve the provider receipt source
            # even when its confirmed amount is zero.
            done_cost = total_billed_cost
            cost_source = "mixed"
            estimate_basis = turn_estimate_basis
        elif estimated_cost > 0.0:
            done_cost = estimated_cost
            cost_source = "opensquilla_static_estimate"
            estimate_basis = turn_estimate_basis
        else:
            done_cost = 0.0
            cost_source = "unavailable"
            has_turn_tokens = bool(
                total_input_tokens
                or total_output_tokens
                or total_cached_tokens
                or total_cache_write_tokens
            )
            estimate_basis = "free" if turn_estimate_basis == "free" and has_turn_tokens else None

        if turn_model_usage_breakdown:
            # Ensemble already includes missing physical receipts in the
            # event's usage_missing_count. Only newly unpriced calls add gaps.
            priced_rows = _with_model_usage_cost_fields(turn_model_usage_breakdown)
            total_missing_cost_entries += sum(
                max(
                    0,
                    _usage_int(priced.get("missing_cost_entries"))
                    - max(
                        _usage_int(row.get("missing_cost_entries")),
                        int(bool(row.get("usage_receipt_missing"))),
                    ),
                )
                for row, priced in zip(turn_model_usage_breakdown, priced_rows, strict=True)
            )
            # Preserve each physical call's price evidence for the final model
            # rollup; a billed sibling cannot hide an unpriced request.
            turn_model_usage_breakdown = [
                {**row, "_opensquilla_reported_cost": True} for row in priced_rows
            ]

        error_usage_report_rows: list[dict[str, Any]] = []
        if turn_has_error_usage_receipt and turn_model_usage_breakdown:
            error_usage_report_rows = _with_model_usage_cost_fields(turn_model_usage_breakdown)
            # Reuse the per-member price resolution below instead of resolving
            # the same rows again during final summarization.
            turn_model_usage_breakdown = [
                {**row, "_opensquilla_reported_cost": True} for row in error_usage_report_rows
            ]

        turn_usage_delta = (
            self._usage_tracker.session_delta_snapshot(self._session_key, usage_turn_baseline)
            if self._usage_tracker and self._session_key
            else None
        )
        done_input_tokens = total_input_tokens
        done_output_tokens = total_output_tokens
        done_cached_tokens = total_cached_tokens
        done_cache_write_tokens = total_cache_write_tokens
        done_billed_cost = total_billed_cost
        if turn_usage_delta and (
            turn_usage_delta.input_tokens
            or turn_usage_delta.output_tokens
            or turn_usage_delta.cache_read_tokens
            or turn_usage_delta.cache_write_tokens
            or turn_usage_delta.cost_usd
            or turn_usage_delta.billed_cost
        ):
            done_input_tokens = turn_usage_delta.input_tokens
            done_output_tokens = turn_usage_delta.output_tokens
            done_cached_tokens = turn_usage_delta.cache_read_tokens
            done_cache_write_tokens = turn_usage_delta.cache_write_tokens
            done_cost = turn_usage_delta.cost_usd
            done_billed_cost = turn_usage_delta.billed_cost
            cost_source = _cost_source_for_usage(
                done_cost,
                done_billed_cost,
                turn_usage_delta.cost_source,
            )
            if cost_source == "provider_billed":
                estimate_basis = None
            elif cost_source in {"mixed", "opensquilla_estimate"}:
                # The delta includes an estimated component; disclose the
                # turn-level estimator basis for it.
                estimate_basis = turn_estimate_basis
            elif estimate_basis != "free":
                # "unavailable": no estimated dollars in the reported cost.
                estimate_basis = None
        elif error_usage_report_rows:
            # UsageTracker is optional.  Error receipts still retain their
            # member deployment identities, so estimate any unbilled rows with
            # those models instead of pricing the whole turn as the outer
            # ensemble/default model.
            report_components: list[tuple[bool, bool, int]] = []
            report_estimated_cost = 0.0
            report_estimate_bases: set[str] = set()
            for row in error_usage_report_rows:
                row_cost = _usage_float(row.get("cost_usd") or row.get("costUsd"))
                row_billed = _usage_float(
                    row.get("billed_cost_usd")
                    or row.get("billedCostUsd")
                    or row.get("billed_cost")
                    or row.get("billedCost")
                )
                report_estimated_cost += max(0.0, row_cost - row_billed)
                row_basis = str(row.get("estimate_basis") or row.get("estimateBasis") or "").strip()
                if row_basis:
                    report_estimate_bases.add(row_basis)
                report_components.append(
                    _cost_component_flags(
                        cost_source=str(row.get("cost_source") or row.get("costSource") or "none"),
                        cost_usd=row_cost,
                        billed_cost=row_billed,
                        missing_cost_entries=_usage_int(row.get("missing_cost_entries") or 0),
                        estimate_basis=row_basis or None,
                    )
                )
            if total_missing_cost_entries:
                report_components.append((False, False, total_missing_cost_entries))
            done_cost = total_billed_cost + report_estimated_cost
            done_billed_cost = total_billed_cost
            cost_source = _model_usage_row_cost_source(report_components)
            estimate_basis = (
                "cache_blind"
                if "cache_blind" in report_estimate_bases
                else "cache_aware"
                if "cache_aware" in report_estimate_bases
                else "free"
                if "free" in report_estimate_bases
                else None
            )

        # Freeze the parent delta before any completed child usage is added to
        # the shared tracker. This keeps the current turn from counting its own
        # child twice while allowing later session snapshots to retain settled
        # child usage even though each production turn gets a new manager.
        message_output_tokens = done_output_tokens
        done_reasoning_tokens = total_reasoning_tokens
        parent_has_usage = bool(
            done_input_tokens
            or done_output_tokens
            or done_reasoning_tokens
            or done_cached_tokens
            or done_cache_write_tokens
            or done_billed_cost
            or total_provider_billed_entries
        )
        has_billed_component, has_estimated_component, missing_cost_entries = _cost_component_flags(
            cost_source=cost_source,
            cost_usd=done_cost,
            billed_cost=done_billed_cost,
            missing_cost_entries=total_missing_cost_entries,
            estimate_basis=estimate_basis,
            infer_missing=parent_has_usage,
        )
        # A confirmed zero receipt remains authoritative alongside missing usage.
        has_billed_component |= total_provider_billed_entries > 0
        estimate_bases = (
            [estimate_basis]
            if has_estimated_component and estimate_basis not in {None, "free"}
            else []
        )
        has_free_cost_component = bool(
            parent_has_usage
            and estimate_basis == "free"
            and missing_cost_entries == 0
            and not has_estimated_component
        )
        estimate_source = (
            cost_source if cost_source in _ESTIMATE_COST_SOURCES else "opensquilla_estimate"
        )
        parent_breakdown_rows: list[dict[str, Any]] = []
        if parent_has_usage and not turn_model_usage_breakdown and done_model:
            parent_estimated_cost = max(0.0, done_cost - done_billed_cost)
            parent_breakdown_rows = [
                {
                    "role": "agent",
                    "label": "agent",
                    "provider": done_provider,
                    "model": done_model,
                    "input_tokens": done_input_tokens,
                    "output_tokens": done_output_tokens,
                    "reasoning_tokens": done_reasoning_tokens,
                    "cached_tokens": done_cached_tokens,
                    "cache_write_tokens": done_cache_write_tokens,
                    "cost_usd": done_cost,
                    "billed_cost": done_billed_cost,
                    "billed_cost_usd": done_billed_cost,
                    "estimated_cost_usd": parent_estimated_cost,
                    "cost_source": cost_source,
                    "estimate_basis": estimate_basis,
                    "missing_cost_entries": missing_cost_entries,
                    "request_count": max(1, turn_llm_calls),
                    "_opensquilla_reported_cost": True,
                }
            ]
        final_ensemble_trace = (
            dict(last_ensemble_trace) if isinstance(last_ensemble_trace, dict) else None
        )
        if final_ensemble_trace is not None and turn_ensemble_request_count > 0:
            final_ensemble_trace["llm_request_count"] = turn_ensemble_request_count
        self._terminalize_pending_durable_compaction(
            status="failed",
            reason="rebuilt_request_not_admitted",
        )
        if runtime_diagnostics is not None and terminal_error is not None:
            self._runtime_git_state = GitRunState.OK
            runtime_diff_paths = self._workspace_diff_paths_for_runtime_event()
            runtime_diff_fingerprint = (
                self._workspace_diff_fingerprint_for_runtime_event()
                if runtime_diff_paths is not None
                else None
            )
            if runtime_diff_paths is not None and self._runtime_git_state is GitRunState.OK:
                for runtime_event in runtime_diagnostics.observe_finish_error(
                    iteration=iterations,
                    provider_call_count=turn_llm_calls,
                    error_code=terminal_error.code,
                    changed_files=self._relative_paths_from_records(
                        self._workspace_write_records()
                    ),
                    diff_paths=runtime_diff_paths,
                    diff_fingerprint=runtime_diff_fingerprint,
                ):
                    append_runtime_event(self.config.runtime_events_path, runtime_event)
            else:
                self._record_runtime_git_observation_skip(consumers=("runtime_diagnostics_finish",))
        if terminal_error is None:
            # This is the final suspension point before child usage is
            # consumed. Cancellation while the DONE state event is being
            # delivered leaves every handle available and unmodified.
            yield self._transition(AgentState.DONE)

        # Do not add an await or another yield between this drain and the
        # terminal DoneEvent. A completed child is marked consumed only inside
        # the same event-loop slice that delivers the aggregate report.
        for preview in discard_tool_previews():
            yield preview
        rolled_subagent_usage = False
        for child_usage in self.subagent_manager.drain_completed_usage():
            rolled_subagent_usage = True
            child_rows = _subagent_usage_breakdown_rows(child_usage)
            turn_model_usage_breakdown.extend(child_rows)
            done_input_tokens += child_usage.input_tokens
            done_output_tokens += child_usage.output_tokens
            done_reasoning_tokens += child_usage.reasoning_tokens
            done_cached_tokens += child_usage.cached_tokens
            done_cache_write_tokens += child_usage.cache_write_tokens
            done_cost += child_usage.cost_usd
            done_billed_cost += child_usage.billed_cost
            child_billed, child_estimated, child_missing = _cost_component_flags(
                cost_source=child_usage.cost_source,
                cost_usd=child_usage.cost_usd,
                billed_cost=child_usage.billed_cost,
                missing_cost_entries=child_usage.missing_cost_entries,
                estimate_basis=child_usage.estimate_basis,
                infer_missing=child_usage.has_usage,
            )
            has_billed_component |= child_billed
            has_estimated_component |= child_estimated
            missing_cost_entries += child_missing
            if child_estimated and child_usage.estimate_basis not in {None, "free"}:
                estimate_bases.append(child_usage.estimate_basis)
            has_free_cost_component |= bool(
                child_usage.has_usage
                and child_usage.estimate_basis == "free"
                and child_missing == 0
                and not child_estimated
            )
            if (
                estimate_source == "opensquilla_estimate"
                and child_usage.cost_source in _ESTIMATE_COST_SOURCES
            ):
                estimate_source = child_usage.cost_source
            if self._usage_tracker and self._session_key:
                _add_subagent_usage_to_tracker(
                    self._usage_tracker,
                    self._session_key,
                    child_usage,
                    child_rows,
                )

        cost_source = _classify_cost_components(
            has_billed=has_billed_component,
            has_estimate=has_estimated_component,
            missing_cost_entries=missing_cost_entries,
            estimate_source=estimate_source,
        )
        if has_estimated_component:
            estimate_basis = estimate_bases[0] if estimate_bases else None
        elif missing_cost_entries:
            estimate_basis = None
        else:
            estimate_basis = "free" if has_free_cost_component else None
        session_totals = (
            self._usage_tracker.session_snapshot(self._session_key)
            if self._usage_tracker and self._session_key
            else None
        )
        summarized_model_usage_breakdown = _summarize_model_usage_breakdown(
            [
                *(parent_breakdown_rows if rolled_subagent_usage else []),
                *turn_model_usage_breakdown,
            ]
        )
        has_usage = bool(
            done_input_tokens
            or done_output_tokens
            or done_reasoning_tokens
            or done_cached_tokens
            or done_cache_write_tokens
            or done_cost
            or done_billed_cost
            or (missing_cost_entries and terminal_error is None)
            or total_provider_billed_entries
        )
        replay_messages = _assistant_replay_tail(turn_messages, current_turn_start_index)
        if terminal_error is None or has_usage or replay_messages:
            final_text = "".join(final_text_parts)
            total_codepoints = len(final_text)
            model_call_segments = [
                {
                    **boundary,
                    "end_codepoint": (
                        applied_model_call_boundaries[index + 1]["start_codepoint"]
                        if index + 1 < len(applied_model_call_boundaries)
                        else total_codepoints
                    ),
                }
                for index, boundary in enumerate(applied_model_call_boundaries)
            ]
            done_event = DoneEvent(
                text=final_text,
                assistant_replay=(
                    _serialize_assistant_replay(replay_messages)
                    if replay_messages else None
                ),
                input_tokens=done_input_tokens,
                output_tokens=done_output_tokens,
                reasoning_tokens=done_reasoning_tokens,
                cached_tokens=done_cached_tokens,
                cache_write_tokens=done_cache_write_tokens,
                iterations=iterations,
                cost_usd=done_cost,
                billed_cost=done_billed_cost,
                cost_source=cost_source,
                model=done_model,
                provider=done_provider,
                runtime_context_hash=runtime_context_hash,
                runtime_context_chars=len(runtime_context),
                reasoning_content=(
                    "\n".join(final_reasoning_parts) if final_reasoning_parts else None
                ),
                session_totals=session_totals,
                model_usage_breakdown=summarized_model_usage_breakdown,
                ensemble_trace=final_ensemble_trace,
                estimate_basis=estimate_basis,
                text_snapshot=final_text,
                message_output_tokens=message_output_tokens,
                missing_cost_entries=missing_cost_entries,
                model_call_segments=model_call_segments,
                generation_epoch=generation_epoch,
                router_model_call_id=router_model_call_id,
                router_iteration=router_iteration,
            )
            yield done_event
        # Reset for next turn
        self._state = AgentState.IDLE

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _workspace_write_records(self) -> list[dict[str, Any]]:
        ctx = self._tool_context or current_tool_context.get()
        if ctx is None:
            return []
        records = getattr(ctx, "workspace_file_writes", []) or []
        return [record for record in records if isinstance(record, dict)]


    def _workspace_relative_path_targets_scratch(self, raw_path: str) -> bool:
        resolved, _ = self._configured_scratch_path_candidate(
            raw_path,
            relative_to="workspace",
        )
        return resolved is not None


    def _workspace_read_records(self) -> list[dict[str, Any]]:
        ctx = self._tool_context or current_tool_context.get()
        if ctx is None:
            return []
        records = getattr(ctx, "workspace_file_reads", []) or []
        return [record for record in records if isinstance(record, dict)]

    def _scratch_write_records(self) -> list[dict[str, Any]]:
        ctx = self._tool_context or current_tool_context.get()
        if ctx is None:
            return []
        records = getattr(ctx, "scratch_file_writes", []) or []
        return [record for record in records if isinstance(record, dict)]


    def _workspace_dir_for_status(self) -> Path | None:
        ctx = self._tool_context or current_tool_context.get()
        workspace_dir = getattr(ctx, "workspace_dir", None) if ctx is not None else None
        if not workspace_dir:
            return None
        workspace = Path(workspace_dir).expanduser().resolve(strict=False)
        if not workspace.exists():
            return None
        return workspace


    @staticmethod
    def _porcelain_status_code(line: str) -> str:
        if len(line) >= 2:
            return line[:2]
        return line

    @staticmethod
    def _porcelain_status_path(line: str) -> str | None:
        raw_status_line = line.rstrip()
        if not raw_status_line.strip():
            return None
        text = raw_status_line[3:].strip() if len(raw_status_line) > 3 else raw_status_line.strip()
        if " -> " in text:
            text = text.split(" -> ", 1)[1].strip()
        return _normalize_workspace_relative_path(text) or None

    @staticmethod
    def _porcelain_status_is_new_file(line: str) -> bool:
        code = Agent._porcelain_status_code(line)
        return code == "??" or "A" in code

    @staticmethod
    def _is_root_scratch_artifact_path(path: str | None) -> bool:
        if not path:
            return False
        normalized = _normalize_workspace_relative_path(path)
        if not normalized or "/" in normalized:
            return False
        name = Path(normalized).name
        if name in _ROOT_SCRATCH_ARTIFACT_NAMES:
            return True
        suffix = Path(name).suffix.lower()
        if suffix not in _ROOT_SCRATCH_ARTIFACT_SUFFIXES:
            return False
        return any(name.startswith(prefix) for prefix in _ROOT_SCRATCH_ARTIFACT_PREFIXES)

    @staticmethod
    def _filter_ignored_porcelain_status(status: str, gitlink_paths: set[str]) -> str:
        if not status:
            return status
        kept: list[str] = []
        for line in status.splitlines():
            path = Agent._porcelain_status_path(line)
            if path and path in gitlink_paths:
                continue
            if (
                path
                and Agent._porcelain_status_is_new_file(line)
                and Agent._is_root_scratch_artifact_path(path)
            ):
                continue
            kept.append(line)
        if not kept:
            return ""
        return "\n".join(kept) + "\n"

    @staticmethod
    def _filter_gitlink_porcelain_status(status: str, gitlink_paths: set[str]) -> str:
        return Agent._filter_ignored_porcelain_status(status, gitlink_paths)

    @staticmethod
    def _workspace_gitlink_paths_observed(
        workspace_dir: Path,
    ) -> tuple[GitRunState, set[str]]:
        result = run_git(["ls-files", "-s"], cwd=workspace_dir, timeout=2.0)
        if not result.ok:
            return result.state, set()
        return GitRunState.OK, Agent._gitlink_paths_from_index_output(result.stdout_text)

    @staticmethod
    def _gitlink_paths_from_index_output(output: str) -> set[str]:
        paths: set[str] = set()
        for line in output.splitlines():
            parts = line.split(None, 3)
            if len(parts) == 4 and parts[0] == "160000":
                paths.add(_normalize_workspace_relative_path(parts[3]))
        return paths

    def _workspace_ignored_diff_paths_observed(
        self,
        workspace_dir: Path,
    ) -> tuple[GitRunState, set[str]]:
        gitlink_state, ignored = self._workspace_gitlink_paths_observed(workspace_dir)
        if gitlink_state is not GitRunState.OK:
            return gitlink_state, set()
        status_result = run_git(
            ["status", "--porcelain=v1", "--untracked-files=all"],
            cwd=workspace_dir,
            timeout=2.0,
        )
        if not status_result.ok:
            return status_result.state, set()
        for line in status_result.stdout_text.splitlines():
            path = self._porcelain_status_path(line)
            if (
                path
                and self._porcelain_status_is_new_file(line)
                and self._is_root_scratch_artifact_path(path)
            ):
                ignored.add(path)
        return GitRunState.OK, ignored


    def _configured_scratch_path_candidate(
        self,
        raw_path: str | None,
        *,
        relative_to: Literal["scratch", "workspace"] | None = None,
    ) -> tuple[Path | None, bool]:
        """Return a contained path and whether it targets configured scratch."""

        if not raw_path:
            return None, False

        ctx = self._tool_context or current_tool_context.get()
        raw_scratch = getattr(ctx, "scratch_dir", None) if ctx is not None else None
        if not raw_scratch:
            return None, False
        try:
            scratch = Path(raw_scratch).expanduser()
            if not scratch.is_absolute():
                scratch = Path.cwd() / scratch

            candidate = Path(raw_path).expanduser()
            if not candidate.is_absolute():
                if relative_to == "scratch":
                    candidate = scratch / candidate
                elif relative_to == "workspace":
                    workspace = self._workspace_dir_for_status()
                    if workspace is None:
                        return None, False
                    candidate = workspace / candidate
                else:
                    return None, False
        except (OSError, RuntimeError, ValueError):
            return None, False

        lexical_scratch_target = False
        try:
            lexical_relative = candidate.relative_to(scratch)
            lexical_scratch_target = True
        except ValueError:
            lexical_relative = None
        if lexical_relative is not None and (
            not lexical_relative.parts or ".." in lexical_relative.parts
        ):
            return None, True

        try:
            resolved_scratch = scratch.resolve(strict=False)
            resolved = candidate.resolve(strict=False)
            resolved_relative = resolved.relative_to(resolved_scratch)
        except (OSError, RuntimeError, ValueError):
            return None, lexical_scratch_target
        if not resolved_relative.parts:
            return None, True

        workspace = self._workspace_dir_for_status()
        if workspace is not None:
            try:
                resolved.relative_to(workspace)
            except ValueError:
                pass
            else:
                try:
                    scratch_relative = resolved_scratch.relative_to(workspace)
                except ValueError:
                    return None, False
                if not scratch_relative.parts:
                    return None, False

        return resolved, True


    def _read_patch_file_snapshot_text(self, tc: ToolCall) -> str | None:
        patch = self._tool_call_string_arg(tc, "patch")
        if patch and patch.strip():
            return patch
        raw_path = self._tool_call_string_arg(tc, "path")
        workspace = self._workspace_dir_for_status()
        if not raw_path or workspace is None:
            return None
        try:
            candidate = Path(raw_path).expanduser()
            if not candidate.is_absolute():
                candidate = workspace / candidate
            resolved = candidate.resolve(strict=False)
            allowed_roots = [workspace]
            ctx = self._tool_context or current_tool_context.get()
            raw_scratch = getattr(ctx, "scratch_dir", None) if ctx is not None else None
            if raw_scratch:
                allowed_roots.append(Path(raw_scratch).expanduser().resolve(strict=False))
            if not any(resolved.is_relative_to(root) for root in allowed_roots):
                return None
            open_flags = os.O_RDONLY
            open_flags |= getattr(os, "O_NONBLOCK", 0)
            open_flags |= getattr(os, "O_CLOEXEC", 0)
            open_flags |= getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(resolved, open_flags)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    return None
                with os.fdopen(fd, encoding="utf-8") as patch_file:
                    fd = -1
                    return patch_file.read()
            finally:
                if fd >= 0:
                    os.close(fd)
        except (OSError, RuntimeError, UnicodeError, ValueError):
            return None

    def _snapshot_apply_patch_path_call(self, tc: ToolCall) -> ToolCall:
        """Bind a path-mode patch to the exact text used by this execution."""

        if tc.tool_name != "apply_patch":
            return tc
        inline_patch = self._tool_call_string_arg(tc, "patch")
        if inline_patch and inline_patch.strip():
            return tc
        if self._tool_call_string_arg(tc, "path") is None:
            return tc
        patch = self._read_patch_file_snapshot_text(tc)
        if patch is None or not patch.strip():
            return tc
        arguments = dict(tc.arguments)
        arguments["patch"] = patch
        return replace(tc, arguments=arguments)


    def _record_tool_context_runtime_event(self, event: dict[str, Any]) -> None:
        if not self.config.runtime_events_path:
            return
        payload = dict(event)
        if payload.get("session_key") is None:
            payload["session_key"] = self._session_key
        if payload.get("agent_id") is None:
            payload["agent_id"] = (
                self.config.tool_result_store_agent_id or self.config.metadata.get("agent_id")
            )
        append_runtime_event(self.config.runtime_events_path, payload)

    def _record_runtime_event(self, name: str, **details: Any) -> None:
        if not self.config.runtime_events_path:
            return
        event = {
            "name": name,
            "session_key": self._session_key,
            "agent_id": self.config.tool_result_store_agent_id
            or self.config.metadata.get("agent_id"),
            **details,
        }
        append_runtime_event(self.config.runtime_events_path, event)

    def _record_runtime_git_observation_skip(
        self,
        *,
        consumers: tuple[str, ...],
    ) -> None:
        """Record one internal-only skip for each unavailable Git state."""

        state = self._runtime_git_state
        if state is GitRunState.OK:
            state = GitRunState.FAILED
            self._runtime_git_state = state
        self.config.metadata["runtime_git_observation_state"] = state.value
        if state in self._runtime_git_skip_states_recorded:
            return
        self._runtime_git_skip_states_recorded.add(state)
        self._record_runtime_event(
            "runtime_git_observation.skipped",
            feature="runtime_git_observation",
            reason="git_state_unavailable",
            git_state=state.value,
            consumers=list(consumers),
            injected_to_model=False,
        )

    @staticmethod
    def _relative_paths_from_records(records: list[dict[str, Any]]) -> list[str]:
        paths: list[str] = []
        seen: set[str] = set()
        for record in records:
            raw = record.get("relative_path")
            if not isinstance(raw, str) or not raw:
                continue
            normalized = _normalize_workspace_relative_path(raw)
            if normalized and normalized not in seen:
                seen.add(normalized)
                paths.append(normalized)
        return paths

    def _workspace_diff_paths_for_runtime_event(self) -> list[str] | None:
        workspace_dir = self._workspace_dir_for_status()
        if workspace_dir is None:
            self._runtime_git_state = GitRunState.NOT_REPOSITORY
            return None
        self._runtime_git_state = GitRunState.OK
        ignored_state, ignored_paths = self._workspace_ignored_diff_paths_observed(workspace_dir)
        if ignored_state is not GitRunState.OK:
            self._runtime_git_state = ignored_state
            return None
        paths: set[str] = set()
        for args in (
            ("diff", "--name-only"),
            ("diff", "--cached", "--name-only"),
            ("status", "--porcelain=v1", "--untracked-files=all"),
        ):
            result = run_git(args, cwd=workspace_dir, timeout=2.0)
            if not result.ok:
                self._runtime_git_state = result.state
                return None
            for line in result.stdout_text.splitlines():
                if args[0] == "status":
                    text = self._porcelain_status_path(line) or ""
                else:
                    text = line.strip()
                if text:
                    normalized = _normalize_workspace_relative_path(text)
                    if normalized in ignored_paths:
                        continue
                    paths.add(normalized)
        return sorted(paths)


    def _workspace_diff_fingerprint_for_runtime_event(self) -> str | None:
        workspace_dir = self._workspace_dir_for_status()
        if workspace_dir is None:
            self._runtime_git_state = GitRunState.NOT_REPOSITORY
            return None
        diff_paths = self._workspace_diff_paths_for_runtime_event()
        if diff_paths is None or not diff_paths:
            return None
        payload_parts: list[str] = []
        for args in (
            ("diff", "--no-ext-diff", "--binary", "--", *diff_paths),
            ("diff", "--cached", "--no-ext-diff", "--binary", "--", *diff_paths),
            ("status", "--porcelain=v1", "--untracked-files=all"),
        ):
            result = run_git(args, cwd=workspace_dir, timeout=2.0)
            if not result.ok:
                self._runtime_git_state = result.state
                return None
            payload_parts.append(f"$ git {' '.join(args)}\n")
            stdout = result.stdout_text
            if args[0] == "status":
                ignored_state, ignored_paths = self._workspace_ignored_diff_paths_observed(
                    workspace_dir
                )
                if ignored_state is not GitRunState.OK:
                    self._runtime_git_state = ignored_state
                    return None
                stdout = self._filter_gitlink_porcelain_status(
                    stdout,
                    ignored_paths,
                )
            payload_parts.append(stdout)
            if result.stderr:
                payload_parts.append("\n[stderr]\n")
                payload_parts.append(result.stderr_text)
        payload = "\n".join(payload_parts)
        if not payload.strip():
            return None
        return hashlib.sha256(payload.encode("utf-8", "replace")).hexdigest()[:16]

    @staticmethod
    def _failure_anchor_summary_from_tool_results(
        tool_calls: list[ToolCall],
        results: list[ToolResult],
    ) -> str:
        summaries: list[str] = []
        for tool_call, result in zip(tool_calls, results, strict=False):
            content = Agent._tool_result_text_for_anchor(result.content)
            if not content:
                continue
            if not result.is_error and not Agent._tool_result_has_failure_signal(content):
                continue
            anchors = Agent._failure_anchor_lines(content)
            if not anchors:
                continue
            summaries.append(f"{tool_call.tool_name}: " + " | ".join(anchors[:3]))
            if len(summaries) >= 3:
                break
        return "\n".join(summaries)

    @staticmethod
    def _tool_result_text_for_anchor(content: object) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, ContentBlockText):
                    parts.append(item.text)
                elif isinstance(item, Mapping):
                    text = item.get("text")
                    if isinstance(text, str):
                        parts.append(text)
                else:
                    parts.append(str(item))
            return "\n".join(parts)
        return str(content)

    @staticmethod
    def _tool_result_has_failure_signal(text: str) -> bool:
        return bool(Agent._failure_anchor_lines(text))


    @staticmethod
    def _failure_anchor_lines(text: str) -> list[str]:
        anchors: list[str] = []
        for raw_line in text.splitlines():
            line = " ".join(raw_line.strip().split())
            if not line:
                continue
            lowered = line.lower()
            if (
                _CLEAN_TEST_SUMMARY_RE.search(line)
                or _CLEAN_PASSED_FAILED_SUMMARY_RE.search(line)
                or _CLEAN_ERROR_COUNT_RE.search(line)
                or "no failures" in lowered
                or "no errors" in lowered
            ):
                continue
            if not any(
                marker in lowered
                for marker in (
                    "failed",
                    "failure",
                    "error",
                    "exception",
                    "traceback",
                    "assert",
                    "expected",
                    "actual",
                )
            ):
                continue
            anchors.append(line[:220])
            if len(anchors) >= 6:
                break
        return anchors


    async def _stream_provider_events_with_deadline(
        self,
        stream: AsyncIterator[Any],
        *,
        loop: asyncio.AbstractEventLoop,
        total_deadline: float | None,
        deadline_provider: Callable[[], float | None] | None = None,
    ) -> AsyncIterator[Any]:
        try:
            stream_iter = stream.__aiter__()
        except (asyncio.CancelledError, UsageAccountingUnavailableError):
            raise
        except Exception as exc:  # noqa: BLE001 - provider boundary
            raise _RaisedProviderBoundaryError(
                timeout=isinstance(exc, TimeoutError),
                connection_failed=is_connection_failure(exc),
                recovery_origin=transport_recovery_origin(exc),
            ) from None
        close_state = {"deferred": False}
        try:
            async for event in self._stream_provider_events_with_deadline_unclosed(
                stream_iter,
                loop=loop,
                total_deadline=total_deadline,
                deadline_provider=deadline_provider,
                close_state=close_state,
            ):
                yield event
        finally:
            if not close_state["deferred"]:
                await self._close_provider_stream(stream_iter)

    async def _stream_provider_events_with_deadline_unclosed(
        self,
        stream_iter: AsyncIterator[Any],
        *,
        loop: asyncio.AbstractEventLoop,
        total_deadline: float | None,
        deadline_provider: Callable[[], float | None] | None = None,
        close_state: dict[str, bool] | None = None,
    ) -> AsyncIterator[Any]:
        while True:
            dynamic_deadline = deadline_provider() if deadline_provider is not None else None
            active_deadline = total_deadline
            if dynamic_deadline is not None:
                active_deadline = (
                    min(active_deadline, dynamic_deadline)
                    if active_deadline is not None
                    else dynamic_deadline
                )
            # Adapters own provider inactivity. This wrapper only enforces the
            # effective task deadline and closes/cancels outstanding stream pulls.
            wait_budget: float | None = None
            if active_deadline is not None:
                wait_budget = active_deadline - loop.time()
                if total_deadline is not None:
                    wait_budget = min(wait_budget, self.config.timeout)
                if wait_budget <= 0:
                    raise _provider_stream_deadline_timeout(
                        timeout_seconds=self.config.timeout,
                        deadline_at_monotonic=active_deadline,
                    )

            next_event: asyncio.Future[Any] = asyncio.ensure_future(stream_iter.__anext__())

            async def _cancel_provider_pull(*, grace_seconds: float) -> None:
                settled = False
                try:
                    settled = await cancel_task(
                        next_event,
                        policy="bounded",
                        operation="provider_stream_pull",
                        grace_seconds=grace_seconds,
                    )
                finally:
                    if (
                        not settled
                        and not next_event.done()
                        and close_state is not None
                        and not close_state["deferred"]
                    ):
                        close_state["deferred"] = True
                        defer_async_cleanup(
                            next_event,
                            lambda: self._close_provider_stream(stream_iter),
                            operation="provider_stream_deferred_close",
                        )

            try:
                done, _ = await asyncio.wait({next_event}, timeout=wait_budget)
            except (asyncio.CancelledError, GeneratorExit):
                await _cancel_provider_pull(grace_seconds=STOP_CANCEL_GRACE_SECONDS)
                raise
            if not done:
                await _cancel_provider_pull(grace_seconds=TIMEOUT_CANCEL_GRACE_SECONDS)
                assert active_deadline is not None
                raise _provider_stream_deadline_timeout(
                    timeout_seconds=self.config.timeout,
                    deadline_at_monotonic=active_deadline,
                )
            try:
                event = next_event.result()
            except StopAsyncIteration:
                return
            except RetryAfterWaitTimeoutError as exc:
                raise _provider_stream_deadline_timeout(
                    timeout_seconds=self.config.timeout,
                    deadline_at_monotonic=exc.deadline_at_monotonic,
                ) from None
            except (
                asyncio.CancelledError,
                UsageAccountingUnavailableError,
                ModelRepetitionLoopError,
            ):
                raise
            except Exception as exc:  # noqa: BLE001 - provider boundary
                # TimeoutError raised *by the provider* is different from
                # the deadline timeouts raised above by this wrapper.
                raise _RaisedProviderBoundaryError(
                    timeout=isinstance(exc, TimeoutError),
                    connection_failed=is_connection_failure(exc),
                    recovery_origin=transport_recovery_origin(exc),
                ) from None
            yield event

    @staticmethod
    async def _close_provider_stream(stream_iter: AsyncIterator[Any]) -> bool:
        return await close_async_iterator_bounded(
            stream_iter,
            timeout=0.25,
            event_prefix="provider_stream",
        )

    def _provider_request_messages(
        self,
        messages: list[Message],
        *,
        request_context_message: Message | None,
        request_context_insert_index: int,
        runtime_context_message: Message,
        runtime_context_insert_index: int,
    ) -> list[Message]:
        request_messages, _ = self._provider_request_messages_with_sanitize(
            messages,
            request_context_message=request_context_message,
            request_context_insert_index=request_context_insert_index,
            runtime_context_message=runtime_context_message,
            runtime_context_insert_index=runtime_context_insert_index,
        )
        return request_messages

    def _provider_request_messages_with_sanitize(
        self,
        messages: list[Message],
        *,
        request_context_message: Message | None,
        request_context_insert_index: int,
        runtime_context_message: Message,
        runtime_context_insert_index: int,
        preview: bool = False,
        batch_snapshots: bool = False,
    ) -> tuple[list[Message], SessionSanitizeResult]:
        source_messages = self._with_request_context_messages(
            messages,
            request_context_message,
            request_context_insert_index,
            runtime_context_message,
            runtime_context_insert_index,
        )
        source_messages = self._apply_provider_tool_result_overrides(source_messages)
        source_messages = self._strip_provider_context_marker_replay_for_provider(
            source_messages,
            record=not preview,
        )
        # These provider projections replace content in place and therefore do
        # not affect message cardinality.  Skip them during a count preview:
        # the normal paths update metadata, logs, and snapshot stores.
        if not preview:
            store = self._snapshot_store_for_config() if batch_snapshots else None
            source_messages = self._compact_aggregate_tool_results_for_provider(
                source_messages, store=store,
            )
        source_messages = self._sanitize_projected_tool_use_arguments_for_provider(
            source_messages,
            record=not preview,
        )
        source_messages = repair_tool_pairing(source_messages)
        request_messages, sanitize_result = sanitize_session_messages(source_messages)
        if not preview:
            self._remember_provider_visible_tool_results(request_messages)
        return request_messages, sanitize_result

    async def _provider_request_messages_with_sanitize_async(
        self,
        messages: list[Message],
        *,
        request_context_message: Message | None,
        request_context_insert_index: int,
        runtime_context_message: Message,
        runtime_context_insert_index: int,
    ) -> tuple[list[Message], SessionSanitizeResult]:
        """Assemble a request in a worker, sharing snapshot cleanup across its history."""

        return await asyncio.to_thread(
            self._provider_request_messages_with_sanitize,
            messages,
            request_context_message=request_context_message,
            request_context_insert_index=request_context_insert_index,
            runtime_context_message=runtime_context_message,
            runtime_context_insert_index=runtime_context_insert_index,
            batch_snapshots=True,
        )

    async def _provider_request_messages_async(
        self,
        messages: list[Message],
        *,
        request_context_message: Message | None,
        request_context_insert_index: int,
        runtime_context_message: Message,
        runtime_context_insert_index: int,
    ) -> list[Message]:
        request_messages, _ = await self._provider_request_messages_with_sanitize_async(
            messages,
            request_context_message=request_context_message,
            request_context_insert_index=request_context_insert_index,
            runtime_context_message=runtime_context_message,
            runtime_context_insert_index=runtime_context_insert_index,
        )
        return request_messages

    def _provider_request_messages_for_count_projection(
        self,
        messages: list[Message],
        *,
        request_context_message: Message | None,
        request_context_insert_index: int,
        runtime_context_message: Message,
        runtime_context_insert_index: int,
    ) -> list[Message]:
        """Assemble the provider view without logs, snapshots, or state writes."""

        request_messages, _ = self._provider_request_messages_with_sanitize(
            messages,
            request_context_message=request_context_message,
            request_context_insert_index=request_context_insert_index,
            runtime_context_message=runtime_context_message,
            runtime_context_insert_index=runtime_context_insert_index,
            preview=True,
        )
        return request_messages

    def _project_provider_request_message_count(
        self,
        messages: list[Message],
        *,
        config: ChatConfig,
        request_context_message: Message | None,
        request_context_insert_index: int,
        runtime_context_message: Message,
        runtime_context_insert_index: int,
    ) -> ProviderMessageCountProjection | None:
        request_messages = self._provider_request_messages_for_count_projection(
            messages,
            request_context_message=request_context_message,
            request_context_insert_index=request_context_insert_index,
            runtime_context_message=runtime_context_message,
            runtime_context_insert_index=runtime_context_insert_index,
        )
        return project_provider_message_count(
            self.provider,
            request_messages,
            config,
        )

    @staticmethod
    def _message_count_headroom(limit: int) -> int:
        return min(16, max(2, math.ceil(limit * 0.10)))

    def _resolve_in_turn_compaction_budget(
        self,
        *,
        config: CompactionConfig,
        project_messages: Callable[
            [str, list[dict[str, Any]]], tuple[list[Message], int, int]
        ],
        consumer_provider: Any | None = None,
        chat_config: ChatConfig | None = None,
        request_context_message: Message | None = None,
        runtime_context_message: Message | None = None,
    ) -> CompactionBudget:
        """Budget the exact request view installed by in-turn recovery.

        These callers retain native messages and replay a summary prefix. The
        shared resolver still owns capacity/trigger/admission arithmetic, while
        this adapter preserves their different wire envelope and insertion sites.
        """
        provider = consumer_provider if consumer_provider is not None else self.provider
        if chat_config is None:
            chat_config = (
                self._compaction_request_context.chat_config
                if self._compaction_request_context is not None
                else self._provider_admission_chat_config(
                    getattr(self, "_current_turn_message", "") or "",
                    context_window_tokens=self.config.context_window_tokens,
                )
            )
        parent_deadline = self._require_compaction_parent_time(chat_config)
        if parent_deadline is not None:
            context = config.request_context or self.build_compaction_request_context()
            existing = context.chat_config.turn_deadline_at_monotonic
            config.request_context = replace(context, chat_config=context.chat_config.model_copy(
                update={"turn_deadline_at_monotonic": min(
                    parent_deadline, existing if existing is not None else parent_deadline,
                )},
            ))
        if request_context_message is None:
            request_context_message = self._current_request_context_message()
        if runtime_context_message is None:
            runtime_context_message = self._freeze_preflight_runtime_context_message()
        tools = (
            list(self._compaction_request_context.tools or ())
            if self._compaction_request_context is not None
            else self.tool_definitions
        )

        def project(summary: str, kept: list[dict[str, Any]]) -> Any:
            messages, request_index, runtime_index = project_messages(summary, kept)
            request_messages = self._provider_request_messages_for_count_projection(
                messages,
                request_context_message=request_context_message,
                request_context_insert_index=request_index,
                runtime_context_message=runtime_context_message,
                runtime_context_insert_index=runtime_index,
            )
            active_index = _active_user_message_index_for_request(
                request_messages,
                current_user_text=getattr(self, "_current_turn_message", "") or "",
            )
            candidate_config = chat_config.model_copy(
                update={"active_user_message_index": active_index},
            )
            return project_provider_final_request(
                provider, request_messages, tools, candidate_config,
            )

        metadata = provider_metadata(provider)
        budget = resolve_compaction_budget(
            project=project,
            physical_context_window_tokens=chat_config.provider_context_window_tokens,
            generation_reserve_tokens=chat_config.max_tokens,
            request_character_limit=chat_config.provider_request_max_chars_explicit_cap or 0,
            provider_identity=f"{metadata.provider_id or metadata.provider_kind}/{metadata.model}:",
            trigger_ratio=self.config.compaction_trigger_ratio,
            # A reused operation config can carry the previous request view's
            # budget. Recompute retention from this view's explicit policy.
            retained_tail_messages=effective_protected_recent_messages(
                replace(config, budget=None),
            ),
            summary_output_tokens=(
                config.llm_plan.primary.max_output_tokens if config.llm_plan else 0
            ),
        )
        config.budget = budget
        return budget

    @staticmethod
    def _adjust_index_after_prefix_summary(original_index: int, cut: int) -> int:
        return 2 + max(0, original_index - cut)

    @staticmethod
    def _message_count_safe_prefix_cuts(
        messages: list[Message],
        *,
        protected_turn_start_index: int,
    ) -> list[int]:
        """Return whole-turn cuts that cannot orphan structured tool state."""

        protected_start = max(0, min(protected_turn_start_index, len(messages)))
        cuts: list[int] = []
        for cut in range(1, protected_start + 1):
            if cut >= len(messages):
                break
            first_kept = messages[cut]
            # A historical turn and the protected current-turn prefix both
            # begin with a run of user-side messages.  Require the preceding
            # assistant boundary so skills context, multimodal inputs, and the
            # actual user message cannot be split into separate turns.  A tool
            # result is never a legal boundary even though its role is ``user``.
            if (
                first_kept.role != "user"
                or _message_has_tool_result(first_kept)
                or messages[cut - 1].role != "assistant"
            ):
                continue
            prefix = messages[:cut]
            tail = messages[cut:]
            if repair_tool_pairing(prefix) != prefix:
                continue
            if repair_tool_pairing(tail) != tail:
                continue
            cuts.append(cut)
        return cuts

    @staticmethod
    def _message_count_compaction_entries(messages: list[Message]) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for message in messages:
            if isinstance(message.content, str):
                flat = message.content
                real_tokens = get_approx_tokens(message.content)
            else:
                flat = "\n".join(
                    block.text for block in message.content if isinstance(block, ContentBlockText)
                )
                budget = project_provider_payload(
                    {"messages": [Agent._live_request_jsonable(message)]},
                    projection_adapter="live_compaction_entry",
                    proof_budget=0,
                )
                real_tokens = int(budget["estimated_tokens"])
            entries.append(
                {
                    "role": message.role,
                    "content": flat,
                    "token_count": real_tokens,
                }
            )
            if isinstance(message.content, list):
                segments: list[dict[str, Any]] = []
                for block in message.content:
                    if isinstance(block, ContentBlockToolUse):
                        segments.append({
                            "type": "tool_use",
                            "tool_use_id": block.id,
                            "name": block.name,
                            "input": copy.deepcopy(block.input),
                        })
                    elif isinstance(block, ContentBlockToolResult):
                        segments.append({
                            "type": "tool_result",
                            "tool_use_id": block.tool_use_id,
                            "result": copy.deepcopy(block.content),
                            "is_error": block.is_error,
                            "execution_status": copy.deepcopy(block.execution_status),
                        })
                if segments:
                    entries[-1]["tool_calls"] = segments
            entries[-1]["_provider_message"] = message.model_copy(deep=True)
        return entries

    @staticmethod
    def _tool_result_requires_raw_preservation(message: Message) -> bool:
        """Keep active protocol state; completed errors may leave a request window."""
        from opensquilla.session.compaction import (
            _execution_status_is_live,
            _tool_result_payload_is_live,
        )

        if not isinstance(message.content, list):
            return False
        for block in message.content:
            if not isinstance(block, ContentBlockToolResult):
                continue
            if _execution_status_is_live(block.execution_status):
                return True
            if _tool_result_payload_is_live(block.content):
                return True
        return False

    def _live_turn_compaction_boundary(
        self,
        messages: list[Message],
        *,
        protected_turn_start_index: int,
    ) -> tuple[int, int] | None:
        """Return the active-user index and raw-tail start for a live tool loop."""

        protected_start = max(
            0,
            min(protected_turn_start_index, len(messages)),
        )
        active_user_index = _active_user_message_index_for_request(
            messages[protected_start:],
            current_user_text=getattr(self, "_current_turn_message", "") or "",
        )
        if active_user_index is None:
            return None
        active_user_index += protected_start

        assistant_starts = [
            index
            for index in range(active_user_index + 1, len(messages))
            if messages[index].role == "assistant"
        ]
        if not assistant_starts:
            return None

        from opensquilla.session.compaction import _api_round_requires_raw

        rounds: list[tuple[int, int, bool]] = []
        for position, start in enumerate(assistant_starts):
            end = (
                assistant_starts[position + 1]
                if position + 1 < len(assistant_starts)
                else len(messages)
            )
            group = [
                message for message in messages[start:end]
                if not isinstance(message, _LiveTurnContinuationMessage)
            ]
            critical = _api_round_requires_raw(
                self._message_count_compaction_entries(group),
            ) or any(self._tool_result_requires_raw_preservation(message) for message in group)
            rounds.append((start, end, critical))

        keep_round = len(rounds)
        critical_rounds = [index for index, (_, _, critical) in enumerate(rounds) if critical]
        if critical_rounds:
            keep_round = min(keep_round, min(critical_rounds))
        if keep_round <= 0:
            return None
        return active_user_index, (
            rounds[keep_round][0] if keep_round < len(rounds) else len(messages)
        )

    @staticmethod
    def _live_turn_receipt_arguments(arguments: dict[str, Any]) -> dict[str, Any]:
        """Retain call identity without pinning completed bulk input in every request.

        This is an explicit, non-executable view of returned tool calls. Source
        messages are not changed; omitted values are unavailable in this view.
        """
        from opensquilla.provider.request_proof import _compact_argument_string

        def serialized(value: Any) -> str:
            return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

        def path_field(key: str) -> bool:
            return key.lower().replace("_", "").replace("-", "").endswith(("path", "paths"))

        def contains_path(value: Any) -> bool:
            if isinstance(value, dict):
                return any(path_field(key) or contains_path(item) for key, item in value.items())
            return isinstance(value, list) and any(contains_path(item) for item in value)

        def project(value: Any) -> Any:
            text = value if isinstance(value, str) else serialized(value)
            if isinstance(value, (str, dict, list)) and not contains_path(value):
                # Reuse the provider's existing eligibility and explicit digest
                # marker, rather than introduce another receipt-size ceiling.
                if _compact_argument_string(text) != text:
                    omitted = _compact_argument_string(text, preview=False)
                    if len(serialized(omitted)) < len(serialized(value)):
                        return omitted
            if isinstance(value, dict):
                return {
                    key: copy.deepcopy(item) if path_field(key) else project(item)
                    for key, item in value.items()
                }
            if isinstance(value, list):
                return [project(item) for item in value]
            return copy.deepcopy(value)

        projected = {
            key: copy.deepcopy(value) if path_field(key) else project(value)
            for key, value in arguments.items()
        }
        intact = {"arguments": copy.deepcopy(arguments)}
        if projected == arguments:
            return intact
        original = serialized(arguments)
        result = {
            "arguments": projected,
            "arguments_complete": False,
            "arguments_projection": {
                "original_chars": len(original),
                "sha256": hashlib.sha256(original.encode("utf-8")).hexdigest(),
                "reason": "completed tool input omitted from this request view",
            },
        }
        return result if len(serialized(result)) < len(serialized(intact)) else intact

    @staticmethod
    def _live_turn_execution_receipts(messages: list[Message]) -> list[dict[str, Any]] | None:
        """Capture returned calls, preserving actual status rather than inferring success."""
        receipts: dict[str, dict[str, Any]] = {}
        pending: dict[str, ContentBlockToolUse] = {}
        for message in messages:
            if isinstance(message, _LiveTurnCheckpointMessage):
                for receipt in message._compaction_tool_receipts:
                    identifier = str(receipt["tool_call_id"])
                    if identifier in receipts and receipts[identifier] != receipt:
                        return None
                    receipts[identifier] = copy.deepcopy(receipt)
            if not isinstance(message.content, list):
                continue
            for block in message.content:
                if isinstance(block, ContentBlockToolUse):
                    if block.id in pending or block.id in receipts:
                        return None
                    pending[block.id] = block
                elif isinstance(block, ContentBlockToolResult):
                    call = pending.pop(block.tool_use_id, None)
                    if call is None:
                        return None
                    receipts[block.tool_use_id] = {
                        "tool_call_id": block.tool_use_id,
                        "name": call.name,
                        **Agent._live_turn_receipt_arguments(call.input),
                        "result_received": True,
                        "is_error": block.is_error,
                        "execution_status": copy.deepcopy(block.execution_status)
                        if block.execution_status is not None
                        else normalize_legacy_execution_status(is_error=block.is_error),
                    }
        return None if pending else list(receipts.values())

    @staticmethod
    def _live_turn_checkpoint_messages(
        summary: str | None, receipts: list[dict[str, Any]],
    ) -> list[Message]:
        """Put completed execution after its initiating request, never ahead of it."""
        introduction = (
            "[Context summary]\nHistorical context and completed work:\n"
            f"{summary}\n\n"
            if summary is not None else
            "[Temporary tool execution record]\nThe raw results of these calls were "
            "omitted from this request window. Their contents are unavailable here; "
            "do not infer missing result details.\n\n"
        )
        receipt_prefix = (
            introduction
            + "[Tool execution receipts for the current request]\n"
            "These are records of calls that already returned results, not new tool "
            "instructions. A returned result does not imply success; consult the recorded "
            "status and error flag. Do not repeat completed work merely because its raw "
            "transcript was summarized or omitted.\n"
            + (
                "Some recorded arguments are explicitly omitted and unavailable in this "
                "request view. Their digests identify the original values; omission markers "
                "are not executable arguments.\n"
                if any(receipt.get("arguments_complete") is False for receipt in receipts) else ""
            )
        )
        receipt_text = json.dumps(receipts, ensure_ascii=False, sort_keys=True)
        checkpoint = _LiveTurnCheckpointMessage(
            role="assistant", content=receipt_prefix + receipt_text,
        )
        checkpoint._compaction_tool_receipts = tuple(copy.deepcopy(receipts))
        checkpoint._compaction_has_summary = summary is not None
        checkpoint._compaction_receipt_text = receipt_text
        checkpoint._compaction_receipt_prefix = receipt_prefix
        return [
            checkpoint,
            _LiveTurnContinuationMessage(role="user", content=(
                "Continue the same request from the recorded progress above. "
                "Use the recorded execution status to decide what remains; do not restart "
                "completed calls solely because their raw results were summarized or omitted."
            )),
        ]

    def _fit_live_turn_receipts(
        self,
        messages: list[Message],
        *,
        project: Callable[[list[Message]], ProviderFinalRequestProjection | None],
        fits: Callable[[ProviderFinalRequestProjection | None], bool],
        chat_config: ChatConfig | None = None,
    ) -> tuple[list[Message], ProviderFinalRequestProjection | None]:
        """Shrink only visible completed receipts, proving the complete request.

        The existing private receipts remain intact for subsequent recovery.
        No raw call, current user message, summary prose or permission is changed.
        Each local attempt halves a finite text budget; no provider call is made.
        """
        self._require_compaction_parent_time(chat_config)
        projection = project(messages)
        if fits(projection):
            return messages, projection
        checkpoints = [
            (index, message) for index, message in enumerate(messages)
            if isinstance(message, _LiveTurnCheckpointMessage)
            and message._compaction_receipt_prefix
            and message._compaction_tool_receipts
        ]
        if not checkpoints:
            return messages, projection
        # This status-only projection is unchanged across budget probes.
        compact_receipts = [
            [{key: value for key, value in receipt.items() if key in (
                "tool_call_id", "name", "result_received", "is_error", "execution_status",
            )} | {"arguments_complete": False} for receipt in message._compaction_tool_receipts]
            for _, message in checkpoints
        ]
        limits = [len(message._compaction_receipt_text) for _, message in checkpoints]
        while any(limits):
            self._require_compaction_parent_time(chat_config)
            limits = [limit // 2 for limit in limits]
            candidate = list(messages)
            for (index, message), compact, limit in zip(
                checkpoints, compact_receipts, limits, strict=True,
            ):
                # Recent returned calls are the most useful continuation evidence.
                # Keep each status intact; never turn omitted/unknown into success.
                def render(count: int) -> str:
                    return json.dumps({
                        "returned_calls": len(compact),
                        "omitted_receipts": len(compact) - count,
                        "note": (
                            "Omitted details are unavailable. Do not repeat work solely because "
                            "details were omitted; use execution status and current instructions."
                        ),
                        "receipts": compact[-count:] if count else [],
                    }, ensure_ascii=False, sort_keys=True)

                low, high = 0, len(compact)
                while low < high:
                    self._require_compaction_parent_time(chat_config)
                    mid = (low + high + 1) // 2
                    if len(render(mid)) <= limit:
                        low = mid
                    else:
                        high = mid - 1
                body = render(low)
                replacement = message.model_copy()
                replacement.content = message._compaction_receipt_prefix + body
                replacement._compaction_receipt_text = body
                candidate[index] = replacement
            projection = project(candidate)
            if fits(projection):
                return candidate, projection
        return candidate, projection

    @staticmethod
    def _live_turn_mapped_index(
        original_index: int | None,
        *,
        protected_start: int,
        active_user_index: int,
        keep_start: int,
        active_prefix_count: int,
    ) -> int | None:
        if original_index is None:
            return None
        if original_index <= active_user_index:
            return max(0, original_index - protected_start)
        if original_index >= keep_start:
            return 2 + active_prefix_count + (original_index - keep_start)
        return 2 + active_prefix_count

    def _recover_local_request_window(
        self,
        messages: list[Message],
        *,
        protected_turn_start_index: int,
        request_context_insert_index: int | None,
        runtime_context_insert_index: int | None,
        config: ChatConfig | None = None,
        request_context_message: Message | None = None,
        runtime_context_message: Message | None = None,
        request_suffix_messages: list[Message] | None = None,
        target_wire_messages: int | None = None,
        input_budget_tokens: int | None = None,
        input_budget_chars: int | None = None,
        allow_unchanged: bool = False,
        compaction_config: CompactionConfig | None = None,
        reason: str = "summary_failed",
        notify_recovery: bool = True,
        rejected_payload: dict[str, Any] | None = None,
    ) -> CompactionOutcome | None:
        """Admit a temporary raw window without changing canonical history."""

        self._require_compaction_parent_time(config)
        protected_start = max(0, min(protected_turn_start_index, len(messages)))
        protected_indexes = {
            index for index, message in enumerate(messages)
            if self._tool_result_requires_raw_preservation(message)
        }
        pending_calls: dict[str, int] = {}
        for index, message in enumerate(messages):
            if not isinstance(message.content, list):
                continue
            for block in message.content:
                if isinstance(block, ContentBlockToolUse):
                    pending_calls[block.id] = index
                elif isinstance(block, ContentBlockToolResult):
                    pending_calls.pop(block.tool_use_id, None)
        protected_indexes.update(pending_calls.values())
        active_user = _active_user_message_index_for_request(
            messages[protected_start:],
            current_user_text=getattr(self, "_current_turn_message", "") or "",
        )
        if active_user is not None:
            active_user += protected_start
            protected_indexes.update(range(protected_start, active_user + 1))
        chat_config = config or self._provider_admission_chat_config(
            getattr(self, "_current_turn_message", "") or "",
            context_window_tokens=self.config.context_window_tokens,
        )
        if request_context_message is None:
            request_context_message = self._current_request_context_message()
        if runtime_context_message is None:
            runtime_context_message = self._freeze_preflight_runtime_context_message()

        last_proof: dict[str, Any] | None = None
        rejected_payload_bytes = (
            len(json.dumps(
                self._live_request_jsonable(rejected_payload),
                ensure_ascii=False, sort_keys=True,
            ).encode()) if rejected_payload is not None else None
        )

        def _fits(projection: ProviderFinalRequestProjection | None) -> bool:
            nonlocal last_proof
            if projection is None:
                return False
            if rejected_payload_bytes is not None and len(json.dumps(
                self._live_request_jsonable(projection.payload),
                ensure_ascii=False, sort_keys=True,
            ).encode()) >= rejected_payload_bytes:
                return False
            proof = projection.proof
            if "estimated_tokens" not in proof or "estimated_chars" not in proof:
                proof = project_provider_payload(
                    projection.payload, projection_adapter="request_window", proof_budget=0,
                )
            budget_fits = bool(proof.get("fits", True)) and (
                input_budget_tokens is None
                or int(proof["estimated_tokens"]) <= input_budget_tokens
            ) and (
                input_budget_chars is None
                or int(proof["estimated_chars"]) <= input_budget_chars
            )
            last_proof = None if budget_fits else proof
            return projection.fits and budget_fits

        unchanged = self._provider_request_messages_for_count_projection(
            [*messages, *(request_suffix_messages or [])],
            request_context_message=request_context_message,
            request_context_insert_index=(
                request_context_insert_index
                if request_context_insert_index is not None else len(messages)
            ),
            runtime_context_message=runtime_context_message,
            runtime_context_insert_index=(
                runtime_context_insert_index
                if runtime_context_insert_index is not None else len(messages)
            ),
        )
        unchanged_projection = project_provider_final_request(
            self.provider, unchanged, self.tool_definitions, chat_config,
            message_limit=target_wire_messages,
        )
        if _fits(unchanged_projection) and allow_unchanged:
            self._require_compaction_parent_time(chat_config)
            return CompactionOutcome(
                messages=messages,
                request_context_insert_index=request_context_insert_index,
                runtime_context_insert_index=runtime_context_insert_index,
                protected_turn_start_index=protected_start,
            )
        user_text_caps = [limit for limit in (
            input_budget_tokens,
            self._positive_int(unchanged_projection.proof.get("effective_proof_token_budget"))
            if unchanged_projection is not None else None,
        ) if limit is not None and limit > 0]
        user_text_max_chars = (
            min(user_text_caps) if user_text_caps else chat_config.provider_context_window_tokens
        )
        pruned_messages = compact_request_window_tools(messages)
        # Prefer complete checkpoints produced by this runtime before discarding
        # raw completed rounds. User-authored prefix strings are not provenance.
        summary_groups: list[set[int]] = []
        for index, message in enumerate(messages):
            if isinstance(message, _CompactionSummaryMessage):
                if (
                    message.role == "assistant"
                    and index
                    and isinstance(messages[index - 1], _CompactionSummaryMessage)
                    and messages[index - 1].role == "user"
                ):
                    summary_groups[-1].add(index)
                else:
                    summary_groups.append({index})
            elif (
                isinstance(message, _LiveTurnCheckpointMessage)
                and message._compaction_has_summary
            ):
                group = {index}
                if (
                    index + 1 < len(messages)
                    and isinstance(messages[index + 1], _LiveTurnContinuationMessage)
                ):
                    group.add(index + 1)
                summary_groups.append(group)
        retained_indexes: set[int] = set().union(*summary_groups)
        candidates = []
        if pruned_messages is not messages:
            candidates.append(RequestWindowCandidate(
                pruned_messages, tuple(range(len(messages))), 0,
            ))

        def preferred_windows() -> Iterator[RequestWindowCandidate]:
            retained = set(retained_indexes)
            # Exhaust complete fitting windows with all checkpoints first. If
            # needed, release older checkpoints one group at a time, preserving
            # newer knowledge before falling back to an explicitly omitted view.
            for released in range(len(summary_groups) + 1):
                yield from iter_request_window_candidates(
                    pruned_messages,
                    protected_start_index=protected_start,
                    protected_indexes=protected_indexes - (retained_indexes - retained),
                    retained_indexes=retained,
                    active_user_index=active_user,
                    retain_user_messages=True,
                    user_text_max_chars=user_text_max_chars,
                )
                if released < len(summary_groups):
                    retained.difference_update(summary_groups[released])

        for candidate in chain(candidates, preferred_windows()):
            self._require_compaction_parent_time(chat_config)
            request_index = candidate.map_index(request_context_insert_index)
            runtime_index = candidate.map_index(runtime_context_insert_index)
            protected_index = (
                candidate.map_index(protected_start)
                if candidate.omitted_count else protected_start
            )
            if not candidate.omitted_count:
                request_index = request_context_insert_index
                runtime_index = runtime_context_insert_index
            candidate_messages = candidate.messages
            if candidate.omitted_count and active_user is not None:
                kept_indices = set(candidate.kept_indices)
                omitted_live_indices = [
                    index for index in range(active_user + 1, len(messages))
                    if index not in kept_indices
                ]
                receipts = self._live_turn_execution_receipts(
                    [messages[index] for index in omitted_live_indices],
                )
                if receipts is None:
                    continue
                if receipts:
                    retained_receipts = self._live_turn_execution_receipts(
                        [messages[index] for index in sorted(kept_indices)
                         if index > active_user],
                    )
                    if retained_receipts is None:
                        continue
                    retained_by_id = {r["tool_call_id"]: r for r in retained_receipts}
                    if any(
                        r["tool_call_id"] in retained_by_id
                        and r != retained_by_id[r["tool_call_id"]]
                        for r in receipts
                    ):
                        continue
                    receipts = [r for r in receipts if r["tool_call_id"] not in retained_by_id]
                if receipts:
                    # Preserve chronological progress: insert omitted receipts
                    # after earlier checkpoints and before later retained rounds.
                    insertion = candidate.map_index(omitted_live_indices[-1] + 1)
                    assert insertion is not None
                    progress = self._live_turn_checkpoint_messages(None, receipts)
                    checkpoint = cast(_LiveTurnCheckpointMessage, progress[0])
                    # The generated window notice belongs with the execution
                    # record. Moving it avoids an extra wire message while
                    # keeping every omission explicit after the current user.
                    checkpoint.content = (
                        f"{candidate_messages[0].content}\n\n{checkpoint.content}"
                    )
                    checkpoint._compaction_receipt_prefix = (
                        f"{candidate_messages[0].content}\n\n"
                        + checkpoint._compaction_receipt_prefix
                    )
                    candidate_messages = [
                        *candidate_messages[1:insertion],
                        *progress,
                        *candidate_messages[insertion:],
                    ]
                    if request_index is not None:
                        request_index += 1 if request_index >= insertion else -1
                    if runtime_index is not None:
                        runtime_index += 1 if runtime_index >= insertion else -1
                    if protected_index is not None:
                        protected_index += 1 if protected_index >= insertion else -1
            def project_receipts(view: list[Message]) -> ProviderFinalRequestProjection | None:
                request_messages = self._provider_request_messages_for_count_projection(
                    [*view, *(request_suffix_messages or [])],
                    request_context_message=request_context_message,
                    request_context_insert_index=(
                        request_index if request_index is not None else len(view)
                    ),
                    runtime_context_message=runtime_context_message,
                    runtime_context_insert_index=(
                        runtime_index if runtime_index is not None else len(view)
                    ),
                )
                active_index = _active_user_message_index_for_request(
                    request_messages,
                    current_user_text=getattr(self, "_current_turn_message", "") or "",
                )
                return project_provider_final_request(
                    self.provider, request_messages, self.tool_definitions,
                    chat_config.model_copy(update={"active_user_message_index": active_index}),
                    message_limit=target_wire_messages,
                )

            candidate_messages, projection = self._fit_live_turn_receipts(
                candidate_messages, project=project_receipts, fits=_fits,
                chat_config=chat_config,
            )
            if not _fits(projection):
                continue
            self._require_compaction_parent_time(chat_config)
            compaction_id = (
                compaction_config.operation_id
                if compaction_config is not None and compaction_config.operation_id
                else new_compaction_id()
            )
            if notify_recovery and self._session_key:
                notify_compaction(
                    self._session_key,
                    source="automatic",
                    phase="agent_request_window",
                    status="emergency_ephemeral",
                    reason=reason,
                    removed_count=candidate.omitted_count,
                    kept_count=len(candidate.kept_indices),
                    **compaction_effect_payload(status="emergency_ephemeral", reason=reason),
                    **compaction_lifecycle_payload(compaction_id, COMPACTION_TRIGGERED_EVENT),
                )
            return CompactionOutcome(
                messages=candidate_messages,
                compacted=True,
                removed_count=candidate.omitted_count,
                compaction_id=compaction_id,
                request_context_insert_index=request_index,
                runtime_context_insert_index=runtime_index,
                protected_turn_start_index=protected_index,
                ephemeral_only=True,
                runtime_compaction_config=compaction_config,
            )
        if last_proof is not None:
            self._last_compaction_refusal_reason = (
                self._request_budget_component_refusal(
                    last_proof, input_budget_chars=input_budget_chars,
                ) or "provider_protected_context_too_large"
            )
        return None

    async def _recover_progressed_request_window(
        self,
        messages: list[Message],
        *,
        rejected_messages: list[Message],
        protected_turn_start_index: int,
        request_context_insert_index: int,
        runtime_context_insert_index: int,
        chat_config: ChatConfig,
        tools: list[ToolDefinition] | None,
        request_context_message: Message | None,
        runtime_context_message: Message,
        request_suffix_messages: list[Message] | None,
        compaction_config: CompactionConfig | None = None,
        reason: str = "later_tool_progress",
        force_shrink: bool = False,
        increase_generation_budget: bool = False,
    ) -> CompactionOutcome | None:
        """Admit a local request window without starting another summary."""
        parent_deadline = self._require_compaction_parent_time(chat_config)
        rejected = project_provider_final_request(
            self.provider, rejected_messages, tools, chat_config,
        )
        if rejected is None or (rejected.fits and not force_shrink):
            return None
        proof = rejected.proof
        token_budget = self._positive_int(proof.get("effective_proof_token_budget"))
        char_budget = self._positive_int(proof.get("effective_proof_budget"))
        if force_shrink:
            # A service rejection or output exhaustion needs a smaller input.
            # Reuse the proof's existing headroom below its current size, so
            # dropping a small wrapper is
            # not sufficient progress. This is a temporary recovery budget,
            # not a calibrated model window or a new compaction trigger.
            before_tokens = self._positive_int(proof.get("estimated_tokens"))
            before_chars = self._positive_int(proof.get("estimated_chars"))
            if before_tokens is None and before_chars is None:
                return None
            recovery_proof = project_provider_payload(
                self._live_request_jsonable(rejected.payload),
                projection_adapter="native_overflow_recovery",
                proof_budget=before_chars or 0,
                token_budget=before_tokens,
            )
            for metric, current, capacity in (
                ("estimated_tokens", token_budget, "effective_proof_token_budget"),
                ("estimated_chars", char_budget, "effective_proof_budget"),
            ):
                before = self._positive_int(proof.get(metric))
                if before is not None:
                    limit = int(recovery_proof[capacity])
                    limit = min(current, limit) if current is not None else limit
                    if metric == "estimated_tokens":
                        token_budget = limit
                    else:
                        char_budget = limit
        outcome = self._recover_local_request_window(
            messages,
            protected_turn_start_index=protected_turn_start_index,
            request_context_insert_index=request_context_insert_index,
            runtime_context_insert_index=runtime_context_insert_index,
            config=chat_config,
            request_context_message=request_context_message,
            runtime_context_message=runtime_context_message,
            request_suffix_messages=request_suffix_messages,
            input_budget_tokens=token_budget,
            input_budget_chars=char_budget,
            reason=reason,
            compaction_config=compaction_config,
            notify_recovery=False,
            rejected_payload=rejected.payload if force_shrink else None,
        )
        if outcome is None:
            return None
        parent_timeout = asyncio.timeout_at(parent_deadline)
        try:
            async with parent_timeout:
                candidate = await self._provider_request_messages_async(
                    [*outcome.messages, *(request_suffix_messages or [])],
                    request_context_message=request_context_message,
                    request_context_insert_index=(
                        outcome.request_context_insert_index
                        if outcome.request_context_insert_index is not None
                        else request_context_insert_index
                    ),
                    runtime_context_message=runtime_context_message,
                    runtime_context_insert_index=(
                        outcome.runtime_context_insert_index
                        if outcome.runtime_context_insert_index is not None
                        else runtime_context_insert_index
                    ),
                )
        except TimeoutError:
            if parent_timeout.expired():
                raise _CompactionParentDeadlineError(
                    "Agent turn expired during local recovery",
                ) from None
            raise
        self._require_compaction_parent_time(chat_config)
        active_index = _active_user_message_index_for_request(
            candidate, current_user_text=self._current_turn_message or "",
        )
        if active_index is None:
            return None
        candidate_config = chat_config.model_copy(
            update={"active_user_message_index": active_index},
        )
        physical = project_provider_final_request(self.provider, candidate, tools, candidate_config)
        stable = self._project_durable_consumer_final_request(
            candidate, tools=tools, active_config=candidate_config,
        )
        if physical is None or not physical.fits or stable is None or not stable.fits:
            return None
        if increase_generation_budget and projected_generation_budget(
            physical.payload, chat_config.max_tokens,
        ) <= projected_generation_budget(rejected.payload, chat_config.max_tokens):
            return None
        # Compare complete inputs under the same model/output ceiling. Do not
        # gain admission merely by moving bytes into tools/system framing.
        # A smaller input may restore a previously lowered wire output cap.
        # Every pressured dimension
        # must shrink; final proofs decide admissibility of the other dimensions.
        pressured = force_shrink
        if force_shrink and len(json.dumps(
            self._live_request_jsonable(physical.payload), ensure_ascii=False, sort_keys=True,
        ).encode()) >= len(json.dumps(
            self._live_request_jsonable(rejected.payload), ensure_ascii=False, sort_keys=True,
        ).encode()):
            return None
        for metric, capacity in (
            ("estimated_chars", "effective_proof_budget"),
            ("estimated_tokens", "effective_proof_token_budget"),
        ):
            metric_before = self._positive_int(proof.get(metric))
            metric_after = self._positive_int(physical.proof.get(metric))
            metric_limit = self._positive_int(proof.get(capacity))
            if metric_before is not None and (
                force_shrink or (metric_limit is not None and metric_before > metric_limit)
            ):
                pressured = True
                if metric_after is None or metric_after >= metric_before:
                    return None
                recovery_limit = char_budget if metric == "estimated_chars" else token_budget
                if force_shrink and recovery_limit is not None and metric_after > recovery_limit:
                    return None
        if not pressured:
            return None
        self._require_compaction_parent_time(chat_config)
        return outcome

    def _notify_admitted_request_window(
        self, outcome: CompactionOutcome, *, source_count: int, reason: str,
    ) -> None:
        """Publish only after the caller installs the admitted request view."""
        if self._session_key:
            notify_compaction(
                self._session_key, source="automatic", phase="agent_request_window",
                status="emergency_ephemeral", reason=reason,
                removed_count=outcome.removed_count,
                kept_count=source_count - outcome.removed_count,
                **compaction_effect_payload(
                    status="emergency_ephemeral", reason=reason,
                ),
                **compaction_lifecycle_payload(
                    outcome.compaction_id or new_compaction_id(), COMPACTION_TRIGGERED_EVENT,
                ),
            )

    async def _recover_live_turn_request_overflow(
        self,
        messages: list[Message],
        *,
        protected_turn_start_index: int,
        context_window_tokens: int,
        context_window_chars: int | None = None,
        request_context_insert_index: int | None,
        runtime_context_insert_index: int | None,
        shared_compaction_config: CompactionConfig | None = None,
        consumer_chat_config: ChatConfig | None = None,
        request_suffix_messages: list[Message] | None = None,
        request_context_message: Message | None = None,
        runtime_context_message: Message | None = None,
        compaction_admitted: bool = False,
    ) -> CompactionOutcome | None:
        """Summarize completed live rounds into an ephemeral provider view."""

        self._require_compaction_parent_time(consumer_chat_config)
        if not compaction_admitted and (unavailable := self._compaction_unavailable_reason()):
            return self._recover_local_request_window(
                messages,
                protected_turn_start_index=protected_turn_start_index,
                request_context_insert_index=request_context_insert_index,
                runtime_context_insert_index=runtime_context_insert_index,
                config=consumer_chat_config,
                request_context_message=request_context_message,
                runtime_context_message=runtime_context_message,
                request_suffix_messages=request_suffix_messages,
                input_budget_tokens=context_window_tokens,
                input_budget_chars=context_window_chars,
                reason=unavailable,
            )
        boundary = self._live_turn_compaction_boundary(
            messages,
            protected_turn_start_index=protected_turn_start_index,
        )
        if boundary is None:
            return None
        active_user_index, keep_start = boundary
        protected_start = max(
            0,
            min(protected_turn_start_index, len(messages)),
        )
        active_prefix = messages[protected_start : active_user_index + 1]
        raw_tail = messages[keep_start:]
        summary_messages = [
            *messages[:protected_start],
            *messages[active_user_index + 1 : keep_start],
        ]
        if not summary_messages:
            return None
        receipts = self._live_turn_execution_receipts(
            messages[active_user_index + 1 : keep_start],
        )
        if receipts is None:
            return None

        config = shared_compaction_config or self._build_compaction_config()
        # Keep failures latched until the turn ends; another recovery entry
        # must not grant the same failed summary a new call budget/deadline.
        self._compaction_failed_this_turn = True
        # This request contains only the already-completed prefix. The caller
        # retains the active user and the verified recent/error raw tail.
        compaction_id = new_compaction_id()
        if shared_compaction_config is None:
            arm_compaction_deadline(config, operation_id=compaction_id)
        original_protect_semantic_tail = config.protect_semantic_tail
        original_protect_profile_tail = config.protect_profile_tail
        original_protected_recent_messages = config.protected_recent_messages
        config.protect_semantic_tail = False
        config.protect_profile_tail = False
        config.protected_recent_messages = 0
        if request_context_message is None:
            request_context_message = self._current_request_context_message()
        if runtime_context_message is None:
            runtime_context_message = self._freeze_preflight_runtime_context_message()
        mapped_request_index = self._live_turn_mapped_index(
            request_context_insert_index,
            protected_start=protected_start,
            active_user_index=active_user_index,
            keep_start=keep_start,
            active_prefix_count=len(active_prefix),
        )
        mapped_runtime_index = self._live_turn_mapped_index(
            runtime_context_insert_index,
            protected_start=protected_start,
            active_user_index=active_user_index,
            keep_start=keep_start,
            active_prefix_count=len(active_prefix),
        )

        def project_messages(summary: str, kept: list[dict[str, Any]]) -> tuple[
            list[Message], int, int
        ]:
            candidate = [
                *active_prefix,
                *self._live_turn_checkpoint_messages(summary, receipts),
                *(summary_messages[-len(kept):] if kept else []),
                *raw_tail,
                *(request_suffix_messages or []),
            ]
            active_config = consumer_chat_config or self._provider_admission_chat_config(
                getattr(self, "_current_turn_message", "") or "",
                context_window_tokens=self.config.context_window_tokens,
            )

            def project_receipts(view: list[Message]) -> ProviderFinalRequestProjection | None:
                assembled = self._provider_request_messages_for_count_projection(
                    view, request_context_message=request_context_message,
                    request_context_insert_index=int(mapped_request_index or 0),
                    runtime_context_message=runtime_context_message,
                    runtime_context_insert_index=int(mapped_runtime_index or 0),
                )
                active_index = _active_user_message_index_for_request(
                    assembled, current_user_text=getattr(self, "_current_turn_message", "") or "",
                )
                return project_provider_final_request(
                    self.provider, assembled, (
                        list(self._compaction_request_context.tools or ())
                        if self._compaction_request_context is not None
                        else self.tool_definitions
                    ),
                    active_config.model_copy(update={"active_user_message_index": active_index}),
                )

            candidate, _ = self._fit_live_turn_receipts(
                candidate, project=project_receipts,
                fits=lambda proof: proof is not None and proof.fits,
                chat_config=active_config,
            )
            return candidate, int(mapped_request_index or 0), int(mapped_runtime_index or 0)

        try:
            budget = self._resolve_in_turn_compaction_budget(
                config=config, project_messages=project_messages,
                chat_config=consumer_chat_config,
                request_context_message=request_context_message,
                runtime_context_message=runtime_context_message,
            )
            result = await self._execute_compaction_request(
                CompactionRequest(
                    session_id="agent-live-turn-request-view",
                    entries=self._message_count_compaction_entries(summary_messages),
                    context_window_tokens=budget.history_capacity_tokens,
                    context_window_chars=budget.history_capacity_chars,
                    config=config,
                    consumer_admission=budget.consumer_admission,
                    forced_prefix_cut=len(summary_messages),
                    trigger="message_count",
                    reason="live_turn_request_overflow",
                    provider_request_correlation=(
                        derive_provider_request_correlation(
                            self._provider_request_correlation,
                            execution_id=uuid.uuid4().hex,
                            call_kind="auxiliary.compaction",
                        )
                    ),
                )
            )
        except asyncio.CancelledError:
            raise
        except (_CompactionParentDeadlineError, UsageAccountingUnavailableError):
            raise
        except Exception:  # noqa: BLE001 - local recovery needs no working summarizer
            return self._recover_local_request_window(
                messages,
                protected_turn_start_index=protected_start,
                request_context_insert_index=request_context_insert_index,
                runtime_context_insert_index=runtime_context_insert_index,
                config=consumer_chat_config,
                request_context_message=request_context_message,
                runtime_context_message=runtime_context_message,
                request_suffix_messages=request_suffix_messages,
                input_budget_tokens=context_window_tokens,
                input_budget_chars=context_window_chars,
                compaction_config=config,
            )
        finally:
            config.protect_profile_tail = original_protect_profile_tail
            if shared_compaction_config is not None:
                config.protect_semantic_tail = original_protect_semantic_tail
                config.protected_recent_messages = original_protected_recent_messages
        if (
            compaction_failure_status(str(getattr(result, "skip_reason", None) or "")) == "skipped"
            and not (
                result.skip_reason in UNPRODUCTIVE_COMPACTION_REASONS
                and config.operation_id
                == getattr(self, "_last_reported_compaction_operation", None)
            )
        ):
            self._compaction_failed_this_turn = False
        replacement_applied = bool(
            result.removed_count > 0 or getattr(result, "replaced_previous_summary", False)
        )
        # Rejected candidates intentionally keep their structured payload for
        # diagnostics. They are not installed state and must never be replayed
        # ahead of the unchanged raw history.
        replay_summary = compaction_replay_summary(result) if replacement_applied else ""
        if result.removed_count != len(summary_messages) or not replay_summary:
            return self._recover_local_request_window(
                messages,
                protected_turn_start_index=protected_start,
                request_context_insert_index=request_context_insert_index,
                runtime_context_insert_index=runtime_context_insert_index,
                config=consumer_chat_config,
                request_context_message=request_context_message,
                runtime_context_message=runtime_context_message,
                request_suffix_messages=request_suffix_messages,
                reason=str(getattr(result, "skip_reason", None) or "summary_failed"),
                input_budget_tokens=context_window_tokens,
                input_budget_chars=context_window_chars,
                compaction_config=config,
            )

        projected, _, _ = project_messages(replay_summary, [])
        if request_suffix_messages:
            projected = projected[:-len(request_suffix_messages)]
        if projected[:len(active_prefix)] != active_prefix:
            return None
        if raw_tail and projected[-len(raw_tail) :] != raw_tail:
            return None
        if repair_tool_pairing(projected) != projected:
            return None

        if self._session_key:
            notify_compaction(
                self._session_key,
                source="automatic",
                phase="agent_live_turn",
                status="emergency_ephemeral",
                reason="live_turn_request_overflow",
                removed_count=result.removed_count,
                kept_count=len(projected),
                tokens_before=result.tokens_before,
                tokens_after=result.tokens_after,
                **compaction_effect_payload(
                    status="emergency_ephemeral",
                    reason="live_turn_request_overflow",
                ),
                **compaction_lifecycle_payload(
                    compaction_id,
                    COMPACTION_TRIGGERED_EVENT,
                ),
            )
        self._compaction_failed_this_turn = False
        return CompactionOutcome(
            messages=projected,
            compacted=True,
            summary=replay_summary,
            removed_count=result.removed_count,
            compaction_id=compaction_id,
            compaction_deadline_at_monotonic=config.deadline_at_monotonic,
            compaction_timeout_seconds=config.total_timeout_seconds,
            request_context_insert_index=mapped_request_index,
            runtime_context_insert_index=mapped_runtime_index,
            protected_turn_start_index=0,
            ephemeral_only=True,
            runtime_compaction_config=config,
        )

    async def _recover_live_turn_message_count_limit(
        self,
        messages: list[Message],
        *,
        request_suffix_messages: list[Message],
        target_wire_messages: int,
        config: ChatConfig,
        request_context_message: Message | None,
        request_context_insert_index: int,
        runtime_context_message: Message,
        runtime_context_insert_index: int,
        protected_turn_start_index: int,
    ) -> tuple[_MessageCountRecoveryOutcome | None, str]:
        """Project completed live rounds when durable count recovery cannot fit.

        The canonical turn remains untouched.  The shared live-turn projector
        preserves the active user plus its recent, error, and unresolved tool
        rounds as raw ``Message`` objects; this adapter only re-runs the exact
        provider wire-count proof for the resulting request view.
        """

        try:
            outcome = await self._recover_live_turn_request_overflow(
                messages,
                protected_turn_start_index=protected_turn_start_index,
                context_window_tokens=self.config.context_window_tokens,
                request_context_insert_index=request_context_insert_index,
                runtime_context_insert_index=runtime_context_insert_index,
                consumer_chat_config=config,
                request_suffix_messages=request_suffix_messages,
                request_context_message=request_context_message,
                runtime_context_message=runtime_context_message,
            )
        except asyncio.CancelledError:
            raise
        except (_CompactionParentDeadlineError, UsageAccountingUnavailableError):
            raise
        except Exception:  # noqa: BLE001 - refusal is surfaced as a stable reason
            outcome = None
        if outcome is None or not outcome.ephemeral_only or not outcome.summary:
            outcome = self._recover_local_request_window(
                messages,
                protected_turn_start_index=protected_turn_start_index,
                request_context_insert_index=request_context_insert_index,
                runtime_context_insert_index=runtime_context_insert_index,
                config=config,
                request_context_message=request_context_message,
                runtime_context_message=runtime_context_message,
                request_suffix_messages=request_suffix_messages,
                target_wire_messages=target_wire_messages,
            )
        if outcome is None:
            return None, "no_safe_cut_or_live_turn_boundary"

        mapped_request_index = (
            outcome.request_context_insert_index
            if outcome.request_context_insert_index is not None
            else request_context_insert_index
        )
        mapped_runtime_index = (
            outcome.runtime_context_insert_index
            if outcome.runtime_context_insert_index is not None
            else runtime_context_insert_index
        )
        verified = self._project_provider_request_message_count(
            [*outcome.messages, *request_suffix_messages],
            config=config,
            request_context_message=request_context_message,
            request_context_insert_index=mapped_request_index,
            runtime_context_message=runtime_context_message,
            runtime_context_insert_index=mapped_runtime_index,
        )
        if verified is None:
            return None, "projection_unavailable_after_live_turn_summary"
        if verified.actual_wire_messages > target_wire_messages:
            window = self._recover_local_request_window(
                messages,
                protected_turn_start_index=protected_turn_start_index,
                request_context_insert_index=request_context_insert_index,
                runtime_context_insert_index=runtime_context_insert_index,
                config=config,
                request_context_message=request_context_message,
                runtime_context_message=runtime_context_message,
                request_suffix_messages=request_suffix_messages,
                target_wire_messages=target_wire_messages,
                compaction_config=outcome.runtime_compaction_config,
                reason="summary_above_message_target",
            )
            if window is None:
                return None, "projection_above_target_after_live_turn_summary"
            outcome = window
            mapped_request_index = int(outcome.request_context_insert_index or 0)
            mapped_runtime_index = int(outcome.runtime_context_insert_index or 0)
            verified = self._project_provider_request_message_count(
                [*outcome.messages, *request_suffix_messages],
                config=config,
                request_context_message=request_context_message,
                request_context_insert_index=mapped_request_index,
                runtime_context_message=runtime_context_message,
                runtime_context_insert_index=mapped_runtime_index,
            )
            if verified is None or verified.actual_wire_messages > target_wire_messages:
                return None, "projection_above_target_after_window"

        return (
            _MessageCountRecoveryOutcome(
                messages=outcome.messages,
                request_context_insert_index=mapped_request_index,
                runtime_context_insert_index=mapped_runtime_index,
                protected_turn_start_index=(
                    outcome.protected_turn_start_index
                    if outcome.protected_turn_start_index is not None
                    else protected_turn_start_index
                ),
                projected_wire_messages=verified.actual_wire_messages,
                removed_count=outcome.removed_count,
            ),
            "recovered_live_turn",
        )

    async def _recover_provider_message_count_limit(
        self,
        messages: list[Message],
        *,
        request_suffix_messages: list[Message],
        proof: ProviderMessageLimitProof,
        config: ChatConfig,
        request_context_message: Message | None,
        request_context_insert_index: int,
        runtime_context_message: Message,
        runtime_context_insert_index: int,
        protected_turn_start_index: int,
    ) -> tuple[_MessageCountRecoveryOutcome | None, str]:
        """Find one safe prefix cut, summarize it once, then re-project.

        This method only returns a request view.  It deliberately does not
        mutate the canonical turn transcript and does not emit a persistent
        ``CompactionEvent``.
        """

        self._require_compaction_parent_time(config)
        limit = int(proof.limit)
        target = limit - self._message_count_headroom(limit)
        if target <= 0:
            return None, "invalid_recovery_target"

        projected_current = self._project_provider_request_message_count(
            [*messages, *request_suffix_messages],
            config=config,
            request_context_message=request_context_message,
            request_context_insert_index=request_context_insert_index,
            runtime_context_message=runtime_context_message,
            runtime_context_insert_index=runtime_context_insert_index,
        )
        if projected_current is None:
            return None, "projection_unavailable"
        if projected_current.actual_wire_messages <= limit:
            return None, "local_wire_count_not_over_limit"

        if self._compaction_unavailable_reason(provider_overflow=True):
            return await self._recover_live_turn_message_count_limit(
                messages,
                request_suffix_messages=request_suffix_messages,
                target_wire_messages=target,
                config=config,
                request_context_message=request_context_message,
                request_context_insert_index=request_context_insert_index,
                runtime_context_message=runtime_context_message,
                runtime_context_insert_index=runtime_context_insert_index,
                protected_turn_start_index=protected_turn_start_index,
            )

        replaces_checkpoint = any(
            isinstance(message, _CompactionSummaryMessage) and message._replaces_checkpoint
            for message in messages
        )
        placeholder_summary = _CompactionSummaryMessage.from_summary(
            "[message-count projection placeholder]", replaces_checkpoint=replaces_checkpoint,
        )
        summary_ack = _CompactionSummaryMessage(
            role="assistant",
            content="Understood. Continuing from summary.",
        )
        selected_cut: int | None = None
        selected_projection: ProviderMessageCountProjection | None = None
        selected_request_idx = 0
        selected_runtime_idx = 0
        protected_start = max(0, min(protected_turn_start_index, len(messages)))
        for cut in self._message_count_safe_prefix_cuts(
            messages,
            protected_turn_start_index=protected_start,
        ):
            candidate = [placeholder_summary, summary_ack, *messages[cut:]]
            request_idx = self._adjust_index_after_prefix_summary(
                request_context_insert_index,
                cut,
            )
            runtime_idx = self._adjust_index_after_prefix_summary(
                runtime_context_insert_index,
                cut,
            )
            projection = self._project_provider_request_message_count(
                [*candidate, *request_suffix_messages],
                config=config,
                request_context_message=request_context_message,
                request_context_insert_index=request_idx,
                runtime_context_message=runtime_context_message,
                runtime_context_insert_index=runtime_idx,
            )
            if projection is None:
                return None, "projection_unavailable"
            if projection.actual_wire_messages <= target:
                selected_cut = cut
                selected_projection = projection
                selected_request_idx = request_idx
                selected_runtime_idx = runtime_idx
                break

        if selected_cut is None or selected_projection is None:
            return await self._recover_live_turn_message_count_limit(
                messages,
                request_suffix_messages=request_suffix_messages,
                target_wire_messages=target,
                config=config,
                request_context_message=request_context_message,
                request_context_insert_index=request_context_insert_index,
                runtime_context_message=runtime_context_message,
                runtime_context_insert_index=runtime_context_insert_index,
                protected_turn_start_index=protected_start,
            )

        compaction_config = self._build_compaction_config()
        self._compaction_failed_this_turn = True
        arm_compaction_deadline(
            compaction_config,
            operation_id=new_compaction_id(),
        )
        protected_tail_count = len(messages) - protected_start
        compaction_config.protected_recent_messages = max(
            int(compaction_config.protected_recent_messages or 0),
            protected_tail_count,
        )

        def project_messages(summary: str, kept: list[dict[str, Any]]) -> tuple[
            list[Message], int, int
        ]:
            cut = len(messages) - len(kept)
            return ([
                _CompactionSummaryMessage.from_summary(
                    summary, replaces_checkpoint=replaces_checkpoint,
                ),
                summary_ack,
                *messages[cut:],
                *request_suffix_messages,
            ], self._adjust_index_after_prefix_summary(request_context_insert_index, cut),
                self._adjust_index_after_prefix_summary(runtime_context_insert_index, cut))

        budget = self._resolve_in_turn_compaction_budget(
            config=compaction_config, project_messages=project_messages,
            chat_config=config,
            request_context_message=request_context_message,
            runtime_context_message=runtime_context_message,
        )
        request = CompactionRequest(
            session_id="agent-turn-message-count",
            entries=self._message_count_compaction_entries(messages),
            context_window_tokens=budget.history_capacity_tokens,
            context_window_chars=budget.history_capacity_chars,
            config=compaction_config,
            consumer_admission=budget.consumer_admission,
            forced_prefix_cut=selected_cut,
            trigger="message_count",
            reason="provider_request_message_limit",
            provider_request_correlation=derive_provider_request_correlation(
                self._provider_request_correlation,
                execution_id=uuid.uuid4().hex,
                call_kind="auxiliary.compaction",
            ),
        )
        try:
            result = await self._execute_compaction_request(request)
        except asyncio.CancelledError:
            raise
        except (_CompactionParentDeadlineError, UsageAccountingUnavailableError):
            raise
        except Exception:  # noqa: BLE001 - refusal is surfaced as a stable terminal state
            result = CompactionResult(
                summary="", kept_entries=request.entries, removed_count=0,
                chunks_processed=0, skip_reason="summary_failed",
            )
        if (
            compaction_failure_status(str(getattr(result, "skip_reason", None) or "")) == "skipped"
            and not (
                result.skip_reason in UNPRODUCTIVE_COMPACTION_REASONS
                and compaction_config.operation_id
                == getattr(self, "_last_reported_compaction_operation", None)
            )
        ):
            self._compaction_failed_this_turn = False
        replacement_applied = bool(
            result.removed_count > 0 or getattr(result, "replaced_previous_summary", False)
        )
        # Quality/coverage rejection returns the candidate payload for
        # diagnostics, but it is not installed state. Replaying that payload
        # while retaining the full raw history would make the request larger.
        replay_summary = compaction_replay_summary(result) if replacement_applied else ""
        kept_start_index = int(
            getattr(result, "kept_start_index", result.removed_count) or result.removed_count
        )
        if (
            result.removed_count != selected_cut
            or kept_start_index != selected_cut
            or not replay_summary
        ):
            window = self._recover_local_request_window(
                messages,
                protected_turn_start_index=protected_start,
                request_context_insert_index=request_context_insert_index,
                runtime_context_insert_index=runtime_context_insert_index,
                config=config,
                request_context_message=request_context_message,
                runtime_context_message=runtime_context_message,
                request_suffix_messages=request_suffix_messages,
                target_wire_messages=target,
                reason=str(getattr(result, "skip_reason", None) or "summary_failed"),
                compaction_config=compaction_config,
            )
            if window is not None:
                request_idx = int(window.request_context_insert_index or 0)
                runtime_idx = int(window.runtime_context_insert_index or 0)
                window_projection = self._project_provider_request_message_count(
                    [*window.messages, *request_suffix_messages],
                    config=config,
                    request_context_message=request_context_message,
                    request_context_insert_index=request_idx,
                    runtime_context_message=runtime_context_message,
                    runtime_context_insert_index=runtime_idx,
                )
                if window_projection is not None:
                    return _MessageCountRecoveryOutcome(
                        messages=window.messages,
                        request_context_insert_index=request_idx,
                        runtime_context_insert_index=runtime_idx,
                        protected_turn_start_index=int(window.protected_turn_start_index or 0),
                        projected_wire_messages=window_projection.actual_wire_messages,
                        removed_count=window.removed_count,
                    ), "recovered_window"
            return None, str(getattr(result, "skip_reason", None) or "summary_failed")

        compacted = [
            _CompactionSummaryMessage.from_summary(
                replay_summary, replaces_checkpoint=replaces_checkpoint,
            ),
            summary_ack,
            *messages[selected_cut:],
        ]
        adjusted_protected_start = self._adjust_index_after_prefix_summary(
            protected_start,
            selected_cut,
        )
        # The protected current turn remains the original structured objects,
        # in the original order.  Refuse rather than repairing or flattening it.
        if compacted[adjusted_protected_start:] != messages[protected_start:]:
            return None, "protected_tail_changed"
        if repair_tool_pairing(compacted) != compacted:
            return None, "tool_pairing_changed"

        verified = self._project_provider_request_message_count(
            [*compacted, *request_suffix_messages],
            config=config,
            request_context_message=request_context_message,
            request_context_insert_index=selected_request_idx,
            runtime_context_message=runtime_context_message,
            runtime_context_insert_index=selected_runtime_idx,
        )
        if verified is None:
            return None, "projection_unavailable_after_summary"
        if verified.actual_wire_messages > target:
            return None, "projection_above_target_after_summary"

        self._compaction_failed_this_turn = False
        return (
            _MessageCountRecoveryOutcome(
                messages=compacted,
                request_context_insert_index=selected_request_idx,
                runtime_context_insert_index=selected_runtime_idx,
                protected_turn_start_index=adjusted_protected_start,
                projected_wire_messages=verified.actual_wire_messages,
                removed_count=result.removed_count,
            ),
            "recovered",
        )

    def _apply_provider_tool_result_overrides(self, messages: list[Message]) -> list[Message]:
        if not self._tool_result_recovery_available():
            return messages
        if (
            not self._provider_tool_result_overrides
            and not self._provider_tool_result_frozen_overrides
        ):
            return messages

        projected: list[Message] = []
        changed = False
        for message in messages:
            if not isinstance(message.content, list):
                projected.append(message)
                continue
            blocks: list[Any] = []
            message_changed = False
            for block in message.content:
                if isinstance(block, ContentBlockToolResult):
                    override = self._provider_tool_result_overrides.get(
                        block.tool_use_id
                    ) or self._provider_tool_result_frozen_overrides.get(block.tool_use_id)
                    if override is not None:
                        blocks.append(override)
                        message_changed = True
                        continue
                blocks.append(block)
            if message_changed:
                projected.append(
                    message.model_copy(update={"content": blocks})
                )
                changed = True
            else:
                projected.append(message)
        return projected if changed else messages

    @staticmethod
    def _provider_request_is_smaller(before: list[Message], after: list[Message]) -> bool:
        return len(after) < len(before) or session_payload_chars(after) < session_payload_chars(
            before
        )

    def _active_execution_identity(self) -> ExecutionIdentity | None:
        identity = self.config.execution_identity
        if identity is None or identity.kind == "multi_model_fusion":
            return identity
        metadata = provider_metadata(self.provider)
        resolver = getattr(self.provider, "active_deployment_config", None)
        deployment = resolver() if callable(resolver) else metadata
        return replace(
            identity,
            provider=str(
                getattr(deployment, "provider", "")
                or metadata.provider_id or identity.provider or metadata.provider_name
            ),
            model=str(getattr(deployment, "model", "") or identity.model),
        )

    def _execution_status_snapshot(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        identity = self.config.execution_identity
        if identity is not None:
            selection = {"kind": identity.kind}
            if identity.kind == "single_model":
                for name in ("provider", "model"):
                    value = getattr(identity, name)
                    if value:
                        selection[name] = value
            result["selection"] = selection
        if self._current_request_execution:
            result["current_request"] = dict(self._current_request_execution)
        return result

    def _runtime_context_block(self) -> str:
        now = datetime.now().astimezone()
        tzinfo = now.tzinfo
        tz_name = getattr(tzinfo, "key", None) or str(tzinfo) if tzinfo is not None else "local"
        lines = [
            "[Runtime context for this turn]",
            f"Current local date/time: {now.isoformat(timespec='minutes')} ({now.strftime('%a')})",
            f"Time zone / location hint: {tz_name}",
            "Use this runtime context for questions about the current date, time, or local "
            "time zone. Do not treat it as a user request.",
        ]
        return "\n".join(lines)

    def _runtime_context_message(self, runtime_context: str) -> Message:
        return with_execution_identity(
            Message(role="user", content=runtime_context), self._active_execution_identity(),
        )

    @staticmethod
    def _request_context_message(request_context: str | None) -> Message | None:
        if not request_context or not request_context.strip():
            return None
        lines = [
            "[Request context for this turn]",
            "This request-scoped context is not a user request and is not transcript history.",
            "Use it only when it is relevant to the current user request.",
            request_context.strip(),
        ]
        return Message(role="user", content="\n".join(lines))


    @staticmethod
    def _with_request_context_messages(
        messages: list[Message],
        request_context_message: Message | None,
        request_context_insert_index: int,
        runtime_context_message: Message,
        runtime_context_insert_index: int,
    ) -> list[Message]:
        result = list(messages)
        if isinstance(request_context_message, _CompactionRequestContextMessage) and any(
            isinstance(message, _CompactionSummaryMessage) and message._replaces_checkpoint
            for message in messages
        ):
            # S1 in the candidate replaces only the old checkpoint contribution.
            # This is a request projection, not evidence that its writer committed.
            request_context_message = Agent._request_context_message(
                request_context_message._dynamic_context,
            )
        runtime_idx = max(0, min(runtime_context_insert_index, len(result)))
        if request_context_message is not None:
            request_idx = max(0, min(request_context_insert_index, len(result)))
            result.insert(request_idx, request_context_message)
            if request_idx <= runtime_idx:
                runtime_idx += 1
        runtime_idx = max(0, min(runtime_idx, len(result)))
        if runtime_idx < len(result) and result[runtime_idx].role == "user":
            result[runtime_idx] = Agent._append_runtime_context_to_user_message(
                result[runtime_idx],
                runtime_context_message,
            )
        else:
            result.insert(runtime_idx, runtime_context_message)
        return result

    @staticmethod
    def _has_provider_context_marker_replay(messages: list[Message]) -> bool:
        for message in messages:
            if not isinstance(message.content, list):
                continue
            for block in message.content:
                if isinstance(
                    block, ContentBlockToolUse
                ) and Agent._has_provider_context_replay_marker(block.input):
                    return True
        return False

    @staticmethod
    def _append_runtime_context_to_user_message(
        message: Message,
        runtime_context_message: Message,
    ) -> Message:
        runtime_content = runtime_context_message.content
        if not isinstance(runtime_content, str):
            return runtime_context_message
        if isinstance(message.content, str):
            prefix = message.content + "\n\n"
            span = runtime_context_message.execution_identity_span
            return with_execution_span(
                message,
                (len(prefix) + span[0], len(prefix) + span[1]) if span is not None else None,
                content=prefix + runtime_content,
            )
        if isinstance(message.content, list):
            span = runtime_context_message.execution_identity_span
            return message.model_copy(
                update={"content": [
                    *message.content,
                    with_execution_span(
                        ContentBlockText(text=f"\n\n{runtime_content}"),
                        (span[0] + 2, span[1] + 2) if span is not None else None,
                    ),
                ]},
            )
        return runtime_context_message

    @staticmethod
    def _cache_breakpoints_without_runtime_context(
        cache_breakpoints: list[dict[str, str]] | None,
    ) -> list[dict[str, str]] | None:
        if not cache_breakpoints:
            return None
        return list(cache_breakpoints)

    def _skills_context_message(self) -> Message | None:
        prompt = self.config.skills_context_prompt
        if not prompt or not prompt.strip():
            return None
        lines = [
            "[Available skills for this turn]",
            "This is runtime-provided context, not a user request.",
            "Use it only to decide whether to call skill_view for the current task.",
            prompt.strip(),
        ]
        return Message(role="user", content="\n".join(lines))

    def _transition(self, to: AgentState) -> StateChangeEvent:
        ev = StateChangeEvent(from_state=self._state, to_state=to)
        self._state = to
        return ev

    @staticmethod
    def _is_turn_yield_result(result: ToolResult) -> bool:
        if result.tool_name != "sessions_yield" or result.is_error:
            return False
        try:
            payload = json.loads(result.content)
        except json.JSONDecodeError:
            return False
        if not isinstance(payload, dict):
            return False
        return payload.get("status") == "yielded"

    @staticmethod
    def _is_not_executed_after_dispatch_boundary(result: ToolResult) -> bool:
        """Return whether an error-shaped result represents an undispatched tail."""

        if not result.is_error:
            return False
        try:
            payload = json.loads(result.content)
        except (TypeError, json.JSONDecodeError):
            return False
        return (
            isinstance(payload, Mapping)
            and payload.get("status") == "not_executed"
            and payload.get("reason") == "prior_tool_dispatch_boundary"
        )

    def _require_compaction_parent_time(self, config: ChatConfig | None = None) -> float | None:
        """Keep summary generation and local recovery inside the owning turn."""
        current = self._compaction_request_context
        deadlines = [
            candidate.turn_deadline_at_monotonic
            for candidate in (config, current.chat_config if current is not None else None)
            if candidate is not None and candidate.turn_deadline_at_monotonic is not None
        ]
        parent_deadline = getattr(self._execution_context, "deadline", None)
        if parent_deadline is not None:
            deadlines.append(parent_deadline)
        deadline = min(deadlines) if deadlines else None
        if deadline is not None and time.monotonic() >= deadline:
            raise _CompactionParentDeadlineError("Agent turn expired during compaction")
        return deadline

    def _compaction_unavailable_reason(self, *, provider_overflow: bool = False) -> str | None:
        if not self.config.compaction_enabled:
            return "disabled"
        if self._compaction_failed_this_turn:
            return "already_attempted_this_turn"
        circuit = self.config.compaction_circuit_open
        if circuit is not None:
            try:
                inspect.signature(circuit).bind(provider_overflow=provider_overflow)
            except (TypeError, ValueError):
                opened = circuit()
            else:
                opened = circuit(provider_overflow=provider_overflow)
            if opened:
                return "durable_compaction_circuit_open"
        return None

    async def _execute_compaction_request(self, request: CompactionRequest) -> CompactionResult:
        """Report each auxiliary operation to the same cross-turn circuit once."""
        config = request.config
        parent_config = config.request_context.chat_config if config.request_context else None
        parent_deadline = self._require_compaction_parent_time(parent_config)
        if not self.config.compaction_enabled:
            return CompactionResult(
                summary="", kept_entries=request.entries, removed_count=0,
                chunks_processed=0, summary_source="skipped", skip_reason="disabled",
            )
        if not config.operation_id:
            arm_compaction_deadline(config, operation_id=new_compaction_id())
        arm_compaction_deadline(config, deadline_at_monotonic=parent_deadline)

        def report(success: bool, failure_kind: str = "") -> None:
            operation_id = config.operation_id
            if operation_id == getattr(self, "_last_reported_compaction_operation", None):
                return
            self._last_reported_compaction_operation = operation_id
            reporter = self.config.compaction_outcome_reporter
            if reporter is not None:
                try:
                    inspect.signature(reporter).bind(success, failure_kind=failure_kind)
                except (TypeError, ValueError):
                    reporter(success)
                else:
                    cast(_ClassifiedCompactionOutcomeReporter, reporter)(
                        success, failure_kind=failure_kind,
                    )

        summary_started = False
        previous_started = config.on_summary_call_started
        previous_recovery = config.on_summary_recovery

        def on_summary_recovery(event: ProviderDomainActivityEvent) -> None:
            from opensquilla.session.compaction import summary_recovery_payload
            if previous_recovery is not None:
                previous_recovery(event)
            if self._session_key:
                notify_compaction(
                    self._session_key, source="automatic", phase="summarizing", status="observed",
                    recovery=summary_recovery_payload(event),
                    **compaction_effect_payload(status="observed"),
                    **compaction_lifecycle_payload(
                        config.operation_id or "", COMPACTION_TRIGGERED_EVENT,
                    ),
                )

        config.on_summary_recovery = on_summary_recovery

        def on_summary_started() -> None:
            nonlocal summary_started
            if previous_started is not None:
                previous_started()
            summary_started = True

        config.on_summary_call_started = on_summary_started
        parent_timeout = asyncio.timeout_at(parent_deadline)
        try:
            async with parent_timeout:
                result = await compact_context(request)
        except (asyncio.CancelledError, UsageAccountingUnavailableError):
            raise
        except Exception as exc:
            if parent_timeout.expired():
                raise _CompactionParentDeadlineError(
                    "Agent turn expired during compaction",
                ) from None
            self._require_compaction_parent_time(parent_config)
            if summary_started and isinstance(exc, CompactionTimeoutError):
                report(False, "operation_timeout")
            raise
        finally:
            config.on_summary_call_started = previous_started
            config.on_summary_recovery = previous_recovery
        self._require_compaction_parent_time(parent_config)
        if not summary_started:
            return result
        if result.removed_count > 0 or result.replaced_previous_summary:
            report(True)
        elif result.skip_reason in UNPRODUCTIVE_COMPACTION_REASONS:
            report(False, "unproductive")
        elif compaction_failure_status(result.skip_reason or "") == "failed":
            report(
                False,
                getattr(result, "failure_kind", "") or result.skip_reason or "summary_failed",
            )
        return result

    def _build_compaction_config(self) -> CompactionConfig:
        compaction_plan = self.config.compaction_execution_plan
        plan_factory = self.config.compaction_execution_plan_factory
        provider_for_compaction: Any | None = self.provider
        if plan_factory is not None:
            # A factory exists specifically because credentials and selector
            # state must be rebound for each logical compaction operation.
            # Never fall back to the previously frozen provider objects when
            # refresh fails or produces no executable deployment.
            compaction_plan = None
            try:
                compaction_plan = plan_factory()
            except Exception as exc:  # noqa: BLE001 - fail closed to deterministic
                logger.warning(
                    "compaction.execution_plan_refresh_failed",
                    error=type(exc).__name__,
                )
            if compaction_plan is None:
                provider_for_compaction = None
        config = build_compaction_config_from_provider(
            provider_for_compaction,
            default_model=self.config.model_id,
            compaction_plan=compaction_plan,
            context_window_tokens=self.config.context_window_tokens,
            active_chat_config=self.build_compaction_request_context().chat_config,
        )
        config.compaction_profile = self.config.compaction_profile
        config.preserve_historical_images = self.config.preserve_historical_images
        config.request_context = self.build_compaction_request_context()
        config.protected_recent_messages = self.config.compaction_protected_recent_messages
        config.timeout_seconds = self.config.compaction_timeout_seconds
        config.total_timeout_seconds = self.config.compaction_total_timeout_seconds
        config.heartbeat_interval_seconds = self.config.compaction_heartbeat_interval_seconds
        # Projection-only manual admission uses its owning session scope, not
        # an unrelated ToolContext currently bound on the event loop.
        tool_context = (
            None if self._compaction_media_root is not None
            else self._tool_context or current_tool_context.get()
        )
        if self._compaction_media_root is not None:
            config.attachment_media_root = self._compaction_media_root
        if tool_context is not None:
            if tool_context.artifact_media_root:
                config.attachment_media_root = Path(tool_context.artifact_media_root)
            gateway_config = tool_context.sandbox_gateway_config
            if (
                tool_context.workspace_dir
                and tool_context.artifact_media_root
                and tool_context.artifact_session_id
                and getattr(
                    getattr(gateway_config, "attachments", None), "persist_transcripts", True
                ) is not False
            ):
                from opensquilla.tools.write_policy import attachment_workspace_write_authorizer

                materializer = AttachmentWorkspaceMaterializer(
                    media_root=Path(tool_context.artifact_media_root),
                    workspace_dir=tool_context.workspace_dir,
                    disk_budget_bytes=workspace_attachment_budget_from_config(gateway_config),
                    authorize_write=attachment_workspace_write_authorizer(tool_context),
                )
                session_id = tool_context.artifact_session_id
                config.attachment_path_resolver = (
                    lambda attachment, _session_id: materializer.materialize_image_path(
                        attachment, session_id
                    )
                )
        return config

    @staticmethod
    def _live_request_jsonable(value: Any) -> Any:
        model_dump = getattr(value, "model_dump", None)
        if callable(model_dump):
            try:
                return model_dump(mode="json", exclude_none=True)
            except TypeError:
                return model_dump(mode="json")
        if isinstance(value, list | tuple):
            return [Agent._live_request_jsonable(item) for item in value]
        if isinstance(value, dict):
            return {str(key): Agent._live_request_jsonable(item) for key, item in value.items()}
        if hasattr(value, "__dict__"):
            return {
                str(key): Agent._live_request_jsonable(item)
                for key, item in vars(value).items()
                if not str(key).startswith("_")
            }
        try:
            json.dumps(value)
        except TypeError:
            return repr(value)
        return value

    def _estimate_live_request_tokens(
        self,
        messages: list[Message],
        *,
        tools: list[ToolDefinition] | None = None,
        config: ChatConfig | None = None,
    ) -> int:
        """Estimate text and native media without counting encoded pixels as prose."""

        return max(1, int(self._project_live_request_budget(
            messages, tools=tools, config=config,
        )["estimated_tokens"]))

    def _estimate_live_request_chars(
        self,
        messages: list[Message],
        *,
        tools: list[ToolDefinition] | None = None,
        config: ChatConfig | None = None,
    ) -> int:
        """Return the same media-aware character budget used by wire admission."""

        return int(self._project_live_request_budget(
            messages, tools=tools, config=config,
        )["estimated_chars"])

    def _project_live_request_budget(
        self,
        messages: list[Message],
        *,
        tools: list[ToolDefinition] | None,
        config: ChatConfig | None,
    ) -> dict[str, Any]:

        payload: dict[str, Any] = {
            "messages": [self._live_request_jsonable(message) for message in messages],
        }
        if tools:
            payload["tools"] = [self._live_request_jsonable(tool) for tool in tools]
        if config is not None:
            if config.system:
                payload["system"] = config.system
            config_payload = config.model_dump(
                mode="json",
                exclude_none=True,
                exclude={"system", "model_capabilities"},
            )
            payload.update(config_payload)

        return project_provider_payload(
            payload, projection_adapter="live_request", proof_budget=0,
        )

    async def _check_context_overflow(
        self,
        messages: list[Message],
        estimated_context_tokens: int,
        *,
        request_context_insert_index: int | None = None,
        runtime_context_insert_index: int | None = None,
        protected_turn_start_index: int | None = None,
        compaction_window_tokens: int | None = None,
        request_window_tokens: int | None = None,
        request_window_chars: int | None = None,
        estimated_context_chars: int | None = None,
        durable_consumer_overflow_proven: bool | None = None,
        provider_overflow: bool = False,
        consumer_chat_config: ChatConfig | None = None,
        request_suffix_messages: list[Message] | None = None,
        request_context_message: Message | None = None,
        runtime_context_message: Message | None = None,
    ) -> CompactionOutcome | None:
        """Check if estimated live context tokens exceed the overflow threshold.

        Preserve canonical history while selecting a provider-compatible request view.
        """
        self._require_compaction_parent_time(consumer_chat_config)
        self._last_compaction_refusal_reason = None
        window_tokens = compaction_window_tokens or self.config.context_window_tokens
        pressure_window_tokens = request_window_tokens or window_tokens
        threshold = self.config.compaction_trigger_ratio * pressure_window_tokens
        char_threshold = (
            self.config.compaction_trigger_ratio * request_window_chars
            if request_window_chars is not None
            else None
        )
        within_character_budget = bool(
            char_threshold is None
            or estimated_context_chars is None
            or estimated_context_chars <= char_threshold
        )
        if estimated_context_tokens <= threshold and within_character_budget:
            return CompactionOutcome(
                messages=messages,
                request_context_insert_index=request_context_insert_index,
                runtime_context_insert_index=runtime_context_insert_index,
                protected_turn_start_index=protected_turn_start_index,
            )

        recovery_config: CompactionConfig | None = None
        recovery_messages = messages
        recovery_request_index = request_context_insert_index
        recovery_runtime_index = runtime_context_insert_index
        recovery_protected_index = protected_turn_start_index

        def _local_after_failure(reason: str) -> CompactionOutcome | None:
            active_index = _active_user_message_index_for_request(
                recovery_messages,
                current_user_text=getattr(self, "_current_turn_message", "") or "",
            )
            boundary = (
                recovery_protected_index
                if recovery_protected_index is not None else active_index
            )
            if boundary is None:
                return None
            outcome = self._recover_local_request_window(
                recovery_messages,
                protected_turn_start_index=boundary,
                request_context_insert_index=recovery_request_index,
                runtime_context_insert_index=recovery_runtime_index,
                config=consumer_chat_config,
                request_context_message=request_context_message,
                runtime_context_message=runtime_context_message,
                request_suffix_messages=request_suffix_messages,
                input_budget_tokens=pressure_window_tokens,
                input_budget_chars=request_window_chars,
                allow_unchanged=not provider_overflow and not (
                    request_scoped_only or routed_window_is_narrower
                ),
                compaction_config=recovery_config,
                reason=reason,
            )
            if (
                outcome is not None and not outcome.compacted
                and recovery_config is not None and self._session_key
            ):
                notify_compaction(
                    self._session_key, source="automatic", phase="agent_inline_overflow",
                    status="skipped", reason=reason,
                    **compaction_effect_payload(status="skipped", reason=reason),
                    **compaction_lifecycle_payload(
                        recovery_config.operation_id or new_compaction_id(),
                        COMPACTION_TRIGGERED_EVENT,
                    ),
                )
            return outcome

        durable_window_tokens = max(
            1,
            int(self._durable_consumer_window_tokens or 0),
        )
        request_scoped_only = durable_consumer_overflow_proven is False
        routed_window_is_narrower = (
            durable_window_tokens > window_tokens and durable_consumer_overflow_proven is not True
        )
        if unavailable := self._compaction_unavailable_reason(provider_overflow=provider_overflow):
            return _local_after_failure(unavailable)
        if request_scoped_only or routed_window_is_narrower:
            # A temporary route/member window is request scope. Preflight has
            # already admitted durable history against the stable session
            # consumer, so rewriting that history to satisfy a deployment-only
            # physical budget would permanently over-compact the session.
            if (
                protected_turn_start_index is not None
                and self._live_turn_compaction_boundary(
                    messages,
                    protected_turn_start_index=protected_turn_start_index,
                )
                is not None
            ):
                try:
                    ephemeral = await self._recover_live_turn_request_overflow(
                        messages,
                        compaction_admitted=True,
                        protected_turn_start_index=protected_turn_start_index,
                        context_window_tokens=pressure_window_tokens,
                        context_window_chars=request_window_chars,
                        request_context_insert_index=request_context_insert_index,
                        runtime_context_insert_index=runtime_context_insert_index,
                        consumer_chat_config=consumer_chat_config,
                        request_context_message=request_context_message,
                        runtime_context_message=runtime_context_message,
                        request_suffix_messages=request_suffix_messages,
                    )
                except asyncio.CancelledError:
                    raise
                except (_CompactionParentDeadlineError, UsageAccountingUnavailableError):
                    raise
                except Exception as exc:  # noqa: BLE001 - refusal remains bounded
                    logger.warning(
                        "compaction.routed_live_turn_projection_failed",
                        error_type=type(exc).__name__,
                        error=str(exc),
                    )
                    ephemeral = None
                if ephemeral is not None:
                    return ephemeral
            self._last_compaction_refusal_reason = "provider_request_budget_exhausted"
            logger.warning(
                "compaction.durable_rewrite_refused_for_routed_window",
                routed_context_window_tokens=window_tokens,
                durable_context_window_tokens=durable_window_tokens,
                durable_consumer_overflow_proven=(durable_consumer_overflow_proven),
                protected_turn_start_index=protected_turn_start_index,
            )
            return _local_after_failure("provider_request_budget_exhausted")

        if protected_turn_start_index is not None:
            protected_tail_start = max(
                0,
                min(protected_turn_start_index, len(messages)),
            )
            protected_tail_tokens = sum(
                int(entry["token_count"])
                for entry in self._message_count_compaction_entries(messages[protected_tail_start:])
            )
            protected_tail_chars = self._estimate_live_request_chars(
                messages[protected_tail_start:],
            )
            protected_tail_over_character_budget = bool(
                char_threshold is not None and protected_tail_chars > char_threshold
            )
            if protected_tail_tokens > threshold or protected_tail_over_character_budget:
                try:
                    ephemeral = await self._recover_live_turn_request_overflow(
                        messages,
                        compaction_admitted=True,
                        protected_turn_start_index=protected_tail_start,
                        context_window_tokens=pressure_window_tokens,
                        context_window_chars=request_window_chars,
                        request_context_insert_index=request_context_insert_index,
                        runtime_context_insert_index=runtime_context_insert_index,
                        consumer_chat_config=consumer_chat_config,
                        request_context_message=request_context_message,
                        runtime_context_message=runtime_context_message,
                        request_suffix_messages=request_suffix_messages,
                    )
                except asyncio.CancelledError:
                    raise
                except (_CompactionParentDeadlineError, UsageAccountingUnavailableError):
                    raise
                except Exception as exc:  # noqa: BLE001 - refusal remains bounded
                    logger.warning(
                        "compaction.live_turn_projection_failed",
                        error_type=type(exc).__name__,
                        error=str(exc),
                    )
                    ephemeral = None
                if ephemeral is not None:
                    return ephemeral
                self._last_compaction_refusal_reason = "provider_recent_tail_too_large"
                logger.warning(
                    "compaction.protected_tail_too_large",
                    protected_tail_tokens=protected_tail_tokens,
                    protected_tail_chars=protected_tail_chars,
                    threshold_tokens=int(threshold),
                    threshold_chars=(int(char_threshold) if char_threshold is not None else None),
                    context_window_tokens=pressure_window_tokens,
                    protected_message_count=len(messages) - protected_tail_start,
                )
                return _local_after_failure("provider_recent_tail_too_large")

        source_snapshot = self._durable_compaction_source
        previous_summary = (
            source_snapshot.previous_summary if source_snapshot is not None else ""
        )
        replaces_checkpoint = bool(previous_summary)
        # Runtime summaries are separate source material, never archived raw rows.
        summary_prefix = 0
        while summary_prefix < len(messages) and isinstance(
            messages[summary_prefix], _CompactionSummaryMessage,
        ):
            summary_message = cast(_CompactionSummaryMessage, messages[summary_prefix])
            if summary_message.role == "user" and not previous_summary:
                previous_summary = str(summary_message.content).partition("\n")[2]
            replaces_checkpoint = (
                replaces_checkpoint or summary_message._replaces_checkpoint
            )
            summary_prefix += 1
        if summary_prefix:
            messages = messages[summary_prefix:]
            request_context_insert_index = (
                max(0, request_context_insert_index - summary_prefix)
                if request_context_insert_index is not None else None
            )
            runtime_context_insert_index = (
                max(0, runtime_context_insert_index - summary_prefix)
                if runtime_context_insert_index is not None else None
            )
            protected_turn_start_index = (
                max(0, protected_turn_start_index - summary_prefix)
                if protected_turn_start_index is not None else None
            )
        protected_start: int | None = None
        compaction_id = new_compaction_id()
        compaction_config = self._build_compaction_config()
        recovery_config = compaction_config
        self._compaction_failed_this_turn = True
        if protected_turn_start_index is not None:
            protected_start = max(
                0,
                min(protected_turn_start_index, len(messages)),
            )
            compaction_config.protected_recent_messages = max(
                int(compaction_config.protected_recent_messages or 0),
                len(messages) - protected_start,
            )

        def project_messages(summary: str, kept: list[dict[str, Any]]) -> tuple[
            list[Message], int, int
        ]:
            cut = len(messages) - len(kept)
            return ([
                _CompactionSummaryMessage.from_summary(
                    summary, replaces_checkpoint=replaces_checkpoint,
                ),
                _CompactionSummaryMessage(
                    role="assistant", content="Understood. Continuing from summary.",
                ),
                *messages[cut:],
                *(request_suffix_messages or []),
            ], int((
                self._adjust_index_after_prefix_compaction(
                    request_context_insert_index, cut, summary_present=True,
                ) if request_context_insert_index is not None else 2 + len(kept)
            ) or 0), int((
                self._adjust_index_after_prefix_compaction(
                    runtime_context_insert_index, cut, summary_present=True,
                ) if runtime_context_insert_index is not None else 2 + len(kept)
            ) or 0))

        consumer_provider = None
        consumer_config = consumer_chat_config
        if durable_consumer_overflow_proven is True:
            # A routed member's smaller envelope must not rewrite durable
            # history. Resolve the physical stable consumer, never the input
            # budget whose generation reserve has already been deducted.
            consumer_provider = self._durable_consumer_provider
            consumer_config = self._provider_admission_chat_config(
                getattr(self, "_current_turn_message", "") or "",
                context_window_tokens=self._durable_consumer_window_tokens,
                context_window_known=self._durable_consumer_window_known,
                max_output_tokens=self._durable_consumer_max_output_tokens,
                model_capabilities=self._durable_consumer_model_capabilities,
                provider_request_proof_max_chars=(
                    self._durable_consumer_provider_request_max_chars
                ),
            )
        budget = self._resolve_in_turn_compaction_budget(
            config=compaction_config, project_messages=project_messages,
            consumer_provider=consumer_provider, chat_config=consumer_config,
            request_context_message=request_context_message,
            runtime_context_message=runtime_context_message,
        )
        arm_compaction_deadline(compaction_config, operation_id=compaction_id)
        if self._session_key:
            notify_compaction(
                self._session_key,
                source="automatic",
                phase="agent_inline_overflow",
                status="started",
                tokens_before=estimated_context_tokens,
                context_window_tokens=window_tokens,
                request_capacity_tokens=pressure_window_tokens,
                request_capacity_chars=request_window_chars,
                request_tokens=estimated_context_tokens,
                request_chars=estimated_context_chars,
                threshold=threshold,
                char_threshold=char_threshold,
                ratio=self.config.compaction_trigger_ratio,
                heartbeat_interval_seconds=compaction_config.heartbeat_interval_seconds,
                **compaction_effect_payload(status="started"),
                **compaction_lifecycle_payload(
                    compaction_id,
                    COMPACTION_TRIGGERED_EVENT,
                ),
            )
        # --- Compaction ---
        # Summaries consume flattened text; retention and cut decisions use
        # the original structured message's text and native-media estimate.
        entries = self._message_count_compaction_entries(messages)

        request = CompactionRequest(
            session_id="agent-turn",
            entries=entries,
            context_window_tokens=budget.history_capacity_tokens,
            context_window_chars=budget.history_capacity_chars,
            config=compaction_config,
            consumer_admission=budget.consumer_admission,
            previous_summary=previous_summary or None,
            previous_attachment_paths=(
                getattr(source_snapshot, "previous_attachment_paths", ())
                if source_snapshot is not None else ()
            ),
            previous_coverage_checkpoints=(
                getattr(source_snapshot, "previous_coverage_checkpoints", ())
                if source_snapshot is not None else ()
            ),
            coverage_session_id=(
                getattr(source_snapshot, "coverage_session_id", None)
                if source_snapshot is not None else None
            ),
            canonical_coverage_entries=(
                tuple(source_snapshot.entries) if source_snapshot is not None else None
            ),
            canonical_coverage_complete=(
                source_snapshot.valid if source_snapshot is not None else True
            ),
            provider_request_correlation=derive_provider_request_correlation(
                self._provider_request_correlation,
                execution_id=uuid.uuid4().hex,
                call_kind="auxiliary.compaction",
            ),
        )

        try:
            result = await self._execute_compaction_request(request)
        except asyncio.CancelledError:
            if self._session_key:
                notify_compaction(
                    self._session_key,
                    source="automatic",
                    phase="agent_inline_overflow",
                    status="cancelled",
                    reason="cancelled",
                    tokens_before=estimated_context_tokens,
                    context_window_tokens=window_tokens,
                    **compaction_effect_payload(status="cancelled"),
                    **compaction_lifecycle_payload(
                        compaction_id,
                        COMPACTION_TRIGGERED_EVENT,
                    ),
                )
            raise
        except (_CompactionParentDeadlineError, UsageAccountingUnavailableError):
            raise
        except CompactionTimeoutError as exc:
            self._last_compaction_refusal_reason = "compaction_deadline_exceeded"
            local = _local_after_failure("compaction_deadline_exceeded")
            if local is not None:
                return local
            if self._session_key:
                notify_compaction(
                    self._session_key,
                    source="automatic",
                    phase=exc.phase,
                    status="timed_out",
                    reason=self._last_compaction_refusal_reason,
                    tokens_before=estimated_context_tokens,
                    context_window_tokens=window_tokens,
                    **compaction_effect_payload(status="timed_out"),
                    **compaction_lifecycle_payload(
                        compaction_id,
                        COMPACTION_TRIGGERED_EVENT,
                    ),
                )
            return None
        except Exception as exc:  # noqa: BLE001
            self._last_compaction_refusal_reason = "compaction_failed"
            local = _local_after_failure("compaction_failed")
            if local is not None:
                return local
            if self._session_key:
                notify_compaction(
                    self._session_key,
                    source="automatic",
                    phase="agent_inline_overflow",
                    status="failed",
                    message=str(exc),
                    reason=self._last_compaction_refusal_reason,
                    tokens_before=estimated_context_tokens,
                    context_window_tokens=window_tokens,
                    **compaction_effect_payload(status="failed"),
                    **compaction_lifecycle_payload(
                        compaction_id,
                        COMPACTION_TRIGGERED_EVENT,
                    ),
                )
            return None

        if (
            compaction_failure_status(str(getattr(result, "skip_reason", None) or "")) == "skipped"
            and not (
                result.skip_reason in UNPRODUCTIVE_COMPACTION_REASONS
                and compaction_config.operation_id
                == getattr(self, "_last_reported_compaction_operation", None)
            )
        ):
            self._compaction_failed_this_turn = False
        replacement_applied = bool(
            result.removed_count > 0 or getattr(result, "replaced_previous_summary", False)
        )
        # Quality/coverage rejection returns the candidate payload for
        # diagnostics, but it is not installed state. Replaying that payload
        # while retaining the full raw history would make the request larger.
        replay_summary = compaction_replay_summary(result) if replacement_applied else ""
        kept_start_index = int(
            getattr(result, "kept_start_index", result.removed_count) or result.removed_count
        )
        if protected_start is not None and (
            int(result.removed_count) > protected_start or kept_start_index > protected_start
        ):
            logger.warning(
                "compaction.protected_tail_change_rejected",
                removed_count=result.removed_count,
                kept_start_index=kept_start_index,
                protected_turn_start_index=protected_start,
            )
            self._last_compaction_refusal_reason = "provider_recent_tail_too_large"
            return None

        if self._session_key and result.removed_count > 0 and replay_summary:
            for event in (
                COMPACTION_CHUNK_SUMMARIZED_EVENT,
                COMPACTION_SUMMARY_VERIFIED_EVENT,
            ):
                observed_payload = compaction_lifecycle_payload(compaction_id, event)
                observed_payload.update(
                    compaction_result_payload(
                        result,
                        tokens_before=estimated_context_tokens,
                    )
                )
                notify_compaction(
                    self._session_key,
                    source="automatic",
                    phase="agent_inline_overflow",
                    status="observed",
                    context_window_tokens=window_tokens,
                    **compaction_effect_payload(status="observed"),
                    **observed_payload,
                )

        # Removing history without a replacement summary is equivalent to
        # bare truncation; reject it so the caller takes the existing
        # compaction failure path instead of silently dropping context.
        if result.removed_count > 0 and not replay_summary:
            logger.warning(
                "compaction.empty_summary_rejected",
                removed_count=result.removed_count,
                kept_count=len(result.kept_entries),
            )
            self._last_compaction_refusal_reason = "empty_summary_rejected"
            local = _local_after_failure("empty_summary_rejected")
            if local is not None:
                return local
            if self._session_key:
                notify_compaction(
                    self._session_key,
                    source="automatic",
                    phase="agent_inline_overflow",
                    status="failed",
                    reason=self._last_compaction_refusal_reason,
                    tokens_before=estimated_context_tokens,
                    context_window_tokens=window_tokens,
                    removed_count=result.removed_count,
                    kept_count=len(result.kept_entries),
                    **compaction_effect_payload(status="failed"),
                    **compaction_lifecycle_payload(
                        compaction_id,
                        COMPACTION_TRIGGERED_EVENT,
                    ),
                )
            return None

        # A skip (nothing removed, no summary) is a no-op regardless of whether
        # the in-memory history is structured or string-only. Reporting it as
        # compacted=True (the old behavior for string-only history) emits a
        # spurious CompactionEvent that rewrites the durable transcript and
        # corrupts row metadata, so short-circuit every no-op skip here.
        if not replacement_applied:
            failure_reason = str(getattr(result, "skip_reason", None) or "summary_failed")
            local = _local_after_failure(failure_reason)
            if local is not None:
                return local
            if (
                durable_consumer_overflow_proven is not None
                or request_window_tokens is not None
                or self._last_compaction_refusal_reason in {
                    "provider_system_prompt_too_large",
                    "provider_tool_schema_too_large",
                    "provider_protected_context_too_large",
                }
            ):
                if self._last_compaction_refusal_reason is None:
                    self._last_compaction_refusal_reason = failure_reason
                if self._session_key:
                    notify_compaction(
                        self._session_key, source="automatic", phase="agent_inline_overflow",
                        status="failed", reason=self._last_compaction_refusal_reason,
                        failure_detail=result.failure_detail,
                        **compaction_effect_payload(
                            status="failed", reason=self._last_compaction_refusal_reason,
                        ),
                        **compaction_lifecycle_payload(
                            compaction_id, COMPACTION_TRIGGERED_EVENT,
                        ),
                    )
                return None
            has_structured_content = any(not isinstance(m.content, str) for m in messages)
            skip_reason = getattr(result, "skip_reason", None) or (
                "structured_content_noop" if has_structured_content else "noop"
            )
            if self._session_key:
                notify_compaction(
                    self._session_key,
                    source="automatic",
                    phase="agent_inline_overflow",
                    status="skipped",
                    reason=skip_reason,
                    tokens_before=estimated_context_tokens,
                    tokens_after=result.tokens_after,
                    remaining_budget_tokens=result.remaining_budget_tokens,
                    context_window_tokens=window_tokens,
                    **compaction_effect_payload(
                        status="skipped",
                        reason=skip_reason,
                        user_visible=False,
                    ),
                    **compaction_lifecycle_payload(
                        compaction_id,
                        COMPACTION_TRIGGERED_EVENT,
                    ),
                )
            return CompactionOutcome(
                messages=recovery_messages,
                request_context_insert_index=recovery_request_index,
                runtime_context_insert_index=recovery_runtime_index,
                protected_turn_start_index=recovery_protected_index,
            )

        # ``compact_context`` is prefix-only. Keep the exact original tail in
        # the live provider view so tool IDs, reasoning signatures, images,
        # and provider-specific content blocks are not flattened by the text
        # projection used solely as summarizer input.
        compacted: list[Message] = []
        if replay_summary:
            compacted.append(_CompactionSummaryMessage.from_summary(
                replay_summary, replaces_checkpoint=replaces_checkpoint,
            ))
            compacted.append(
                _CompactionSummaryMessage(
                    role="assistant", content="Understood. Continuing from summary.",
                )
            )
        compacted.extend(messages[kept_start_index:])


        # Trigger 6: post-compaction sync
        if self._memory_sync_manager is not None:
            try:
                self._memory_sync_manager.mark_dirty()
            except Exception as exc:  # sync refresh is non-authoritative
                logger.warning("memory_sync.mark_dirty_failed", error=str(exc))

        kept_entries = [{"role": e["role"], "content": e["content"]} for e in result.kept_entries]
        # Use the exact cut instead of content matching: duplicate role/content
        # pairs can otherwise move the protected current-turn boundary.
        adjusted_request_idx = self._adjust_index_after_prefix_compaction(
            request_context_insert_index,
            kept_start_index,
            summary_present=bool(replay_summary),
        )
        adjusted_runtime_idx = self._adjust_index_after_prefix_compaction(
            runtime_context_insert_index,
            kept_start_index,
            summary_present=bool(replay_summary),
        )
        adjusted_protected_idx = self._adjust_index_after_prefix_compaction(
            protected_turn_start_index,
            kept_start_index,
            summary_present=bool(replay_summary),
        )
        self._compaction_failed_this_turn = False
        return CompactionOutcome(
            messages=compacted,
            compacted=True,
            summary=str(getattr(result, "summary", "") or ""),
            summary_payload=getattr(result, "summary_payload", None),
            summary_format=str(getattr(result, "summary_format", "text") or "text"),
            coverage_status=str(getattr(result, "coverage_status", "unknown") or "unknown"),
            missing_obligations=getattr(result, "missing_obligations", None),
            critical_carry_forward=getattr(
                result,
                "critical_carry_forward",
                None,
            ),
            kept_entries=kept_entries,
            removed_count=result.removed_count,
            compaction_id=compaction_id,
            compaction_deadline_at_monotonic=compaction_config.deadline_at_monotonic,
            compaction_timeout_seconds=compaction_config.total_timeout_seconds,
            request_context_insert_index=adjusted_request_idx,
            runtime_context_insert_index=adjusted_runtime_idx,
            protected_turn_start_index=adjusted_protected_idx,
            runtime_compaction_config=compaction_config,
            source_snapshot=source_snapshot,
            ephemeral_only=(
                self._durable_compaction_source_bound
                and (source_snapshot is None or not source_snapshot.valid)
            ),
        )


    @staticmethod
    def _adjust_index_after_prefix_compaction(
        original_index: int | None,
        kept_start_index: int,
        *,
        summary_present: bool,
    ) -> int | None:
        """Map an insertion boundary through an exact prefix compaction cut."""
        if original_index is None:
            return None
        summary_prefix = 2 if summary_present and original_index > 0 else 0
        return summary_prefix + max(0, original_index - kept_start_index)


    @staticmethod
    def _has_provider_context_replay_marker(arguments: dict[str, Any]) -> bool:
        if Agent._has_provider_context_argument_marker(arguments):
            return True
        return any(
            isinstance(value, str) and value.startswith(_INVALID_PROVIDER_CONTEXT_PROJECTION_PREFIX)
            for value in arguments.values()
        )

    @staticmethod
    def _is_provider_context_projection_reuse_result(result: ToolResult) -> bool:
        status: Mapping[str, Any] = result.execution_status or {}
        return bool(
            result.is_error
            and isinstance(status, dict)
            and status.get("reason") == _PROVIDER_CONTEXT_PROJECTION_REUSED_REASON
        )

    def _strip_provider_context_marker_replay_for_provider(
        self,
        messages: list[Message],
        *,
        record: bool = True,
    ) -> list[Message]:
        blocked_tool_ids: set[str] = set()
        for message in messages:
            if not isinstance(message.content, list):
                continue
            for block in message.content:
                if (
                    isinstance(block, ContentBlockToolUse)
                    and isinstance(block.id, str)
                    and self._has_provider_context_replay_marker(block.input)
                ):
                    blocked_tool_ids.add(block.id)

        if not blocked_tool_ids:
            return messages

        return self._project_blocked_context_replay_with_feedback(
            messages,
            blocked_tool_ids,
            record=record,
        )

    def _project_blocked_context_replay_with_feedback(
        self,
        messages: list[Message],
        blocked_tool_ids: set[str],
        *,
        record: bool = True,
    ) -> list[Message]:
        """Project blocked compacted-placeholder calls without hiding the rejection.

        Instead of dropping the blocked tool_use and its error tool_result from
        the provider view (which leaves the model with no rejection signal and
        produces byte-identical retry loops), keep the pair: the tool_use input
        becomes the standard compacted-arguments placeholder and the error
        tool_result carrying the rejection and recovery guidance stays visible.
        """
        projected_messages: list[Message] = []
        projected_blocks = 0
        recorded_result_ids = {
            block.tool_use_id
            for message in messages if isinstance(message.content, list)
            for block in message.content if isinstance(block, ContentBlockToolResult)
        }
        for message in messages:
            if not isinstance(message.content, list):
                projected_messages.append(message)
                continue
            next_content: list[Any] = []
            changed = False
            for block in message.content:
                if isinstance(block, ContentBlockToolUse) and block.id in blocked_tool_ids:
                    projected_blocks += 1
                    changed = True
                    next_content.append(
                        ContentBlockToolUse(
                            id=block.id,
                            name=block.name,
                            input=self._provider_compacted_arguments_placeholder(
                                block.name,
                                block.input,
                            ),
                        )
                    )
                    continue
                next_content.append(block)
            if changed:
                projected_message = message.model_copy(update={"content": next_content})
                missing_batch_results = message.role == "assistant" and not any(
                    isinstance(block, ContentBlockToolUse) and block.id in recorded_result_ids
                    for block in next_content
                )
                if missing_batch_results:
                    # Missing results do not prove execution or rejection.
                    # Preserve facts even with trailing runtime/user context,
                    # rather than letting pairing repair discard the call.
                    projected_messages.extend(project_incomplete_tool_history([projected_message]))
                else:
                    projected_messages.append(projected_message)
            else:
                projected_messages.append(message)

        if record:
            self.config.metadata["tool_argument_projection_replay_feedback"] = (
                self.config.metadata.get("tool_argument_projection_replay_feedback", 0)
                + projected_blocks
            )
            self._write_turn_call_log(
                "tool_argument_projection_replay_feedback",
                tool_use_ids=sorted(blocked_tool_ids),
                projected_blocks=projected_blocks,
            )
        return projected_messages


    @staticmethod
    def _provider_projection_placeholder(tool_name: str, field: str) -> str:
        return (
            f"[invalid_provider_context_projection:{tool_name}.{field}] "
            "provider-only compacted tool argument omitted; regenerate the real "
            "argument instead of copying provider context."
        )

    @staticmethod
    def _is_provider_context_marker_value(value: Any) -> bool:
        if value is True:
            return True
        if isinstance(value, str):
            return value.strip().lower() in {"true", "1", "yes", "on"}
        return False

    @staticmethod
    def _has_provider_context_argument_marker(arguments: dict[str, Any]) -> bool:
        return Agent._is_provider_context_marker_value(
            arguments.get(_INVALID_PROVIDER_CONTEXT_ARGUMENTS_KEY)
        ) or any(
            Agent._is_provider_context_marker_value(arguments.get(marker))
            for marker in _COMPACTED_TOOL_ARGUMENT_MARKERS
        )

    @staticmethod
    def _provider_compacted_arguments_placeholder(
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            _INVALID_PROVIDER_CONTEXT_ARGUMENTS_KEY: True,
            "tool": tool_name,
            "reason": "provider_context_omitted",
        }

    def _sanitize_projected_tool_call_arguments(self, tc: ToolCall) -> ToolCall:
        if self._has_provider_context_argument_marker(tc.arguments):
            return ToolCall(
                tool_use_id=tc.tool_use_id,
                tool_name=tc.tool_name,
                arguments=self._provider_compacted_arguments_placeholder(
                    tc.tool_name,
                    tc.arguments,
                ),
                synthetic_from_text=tc.synthetic_from_text,
                origin_trace=tc.origin_trace,
            )
        sanitized = dict(tc.arguments)
        changed = False
        for argument_name, value in tc.arguments.items():
            if find_projected_tool_argument(value, path=argument_name) is None:
                continue
            sanitized[argument_name] = self._provider_projection_placeholder(
                tc.tool_name,
                argument_name,
            )
            changed = True
        if not changed:
            return tc
        return ToolCall(
            tool_use_id=tc.tool_use_id,
            tool_name=tc.tool_name,
            arguments=sanitized,
            synthetic_from_text=tc.synthetic_from_text,
            origin_trace=tc.origin_trace,
        )

    def _projection_rehydrate_error(
        self,
        tc: ToolCall,
        *,
        field: str,
        reason: str,
    ) -> ToolResult:
        self.config.metadata["tool_argument_projection_rehydrate_failures"] = (
            self.config.metadata.get(
                "tool_argument_projection_rehydrate_failures",
                0,
            )
            + 1
        )
        self._write_turn_call_log(
            "tool_argument_projection_rehydrate_failed",
            tool_use_id=tc.tool_use_id,
            tool_name=tc.tool_name,
            field=field,
            reason=reason,
        )
        return ToolResult(
            tool_use_id=tc.tool_use_id,
            tool_name=tc.tool_name,
            content=(
                f"The {tc.tool_name}.{field} input contains a compaction placeholder "
                '(text like "[provider_request_..._compacted: ...]"). The tool was not '
                "run. That placeholder is not real content and the original text cannot "
                "be recovered by copying or retyping it. Re-read the target file or "
                "re-run the command to obtain the real content, then reissue the tool "
                "call with the argument rebuilt from that output."
            ),
            is_error=True,
            execution_status=runtime_execution_status(
                "error",
                reason=_PROVIDER_CONTEXT_PROJECTION_REUSED_REASON,
            ),
        )

    def _provider_compacted_arguments_error(
        self,
        tc: ToolCall,
        *,
        reason: str,
    ) -> ToolResult:
        self.config.metadata["tool_argument_projection_rehydrate_failures"] = (
            self.config.metadata.get(
                "tool_argument_projection_rehydrate_failures",
                0,
            )
            + 1
        )
        self._write_turn_call_log(
            "tool_argument_projection_rehydrate_failed",
            tool_use_id=tc.tool_use_id,
            tool_name=tc.tool_name,
            reason=reason,
        )
        return ToolResult(
            tool_use_id=tc.tool_use_id,
            tool_name=tc.tool_name,
            content=(
                f"The {tc.tool_name} arguments were compacted for provider context and "
                "are not executable. The tool was not run. Do not copy or retype the "
                "compacted placeholder text; re-read the relevant file or re-run the "
                "command to obtain the real content, then reissue the tool call with "
                "complete arguments."
            ),
            is_error=True,
            execution_status=runtime_execution_status(
                "error",
                reason=_PROVIDER_CONTEXT_PROJECTION_REUSED_REASON,
            ),
        )

    def _rehydrate_projected_tool_arguments(
        self,
        tc: ToolCall,
    ) -> ToolCall | ToolResult:
        if self._has_provider_context_argument_marker(tc.arguments):
            return self._provider_compacted_arguments_error(
                tc,
                reason="provider_compacted_arguments_reused",
            )
        projected_match = find_projected_tool_argument(tc.arguments)
        if projected_match is not None:
            return self._projection_rehydrate_error(
                tc,
                field=projected_match.path,
                reason=projected_match.kind,
            )
        return tc

    async def _execute_tool(self, tc: ToolCall) -> ToolResult:
        """Dispatch a tool call to the registered handler."""
        if self.tool_handler is None:
            result = ToolResult(
                tool_use_id=tc.tool_use_id,
                tool_name=tc.tool_name,
                content=f"No tool handler registered for tool '{tc.tool_name}'",
                is_error=True,
                execution_status=runtime_execution_status(
                    "error",
                    reason="runtime_error",
                ),
            )
        else:
            try:
                resolved = self._rehydrate_projected_tool_arguments(tc)
                if isinstance(resolved, ToolResult):
                    result = resolved
                else:
                    tc = resolved
                    result = await self.tool_handler(tc)
            except Exception as exc:  # noqa: BLE001
                result = ToolResult(
                    tool_use_id=tc.tool_use_id,
                    tool_name=tc.tool_name,
                    content=f"Tool '{tc.tool_name}' raised: {exc}",
                    is_error=True,
                    execution_status=runtime_execution_status(
                        "error",
                        reason="runtime_error",
                    ),
                )
        if not result.is_error and tc.tool_name == "tool_search":
            self._sync_progressive_tool_definitions()
        return result

    def _sync_progressive_tool_definitions(self) -> None:
        """Expose successful tool_search matches on the next provider call."""

        ctx = self._tool_context
        registry = self._tool_registry
        if ctx is None or registry is None or not ctx.disclosed_tool_names:
            return
        authorized = ctx.authorized_tool_names or frozenset()
        existing = {definition.name for definition in self.tool_definitions}
        requested = set(ctx.disclosed_tool_names) & set(authorized) - existing
        if not requested:
            return
        authorized_definitions = [
            definition
            for definition in registry.to_tool_definitions(ctx)
            if definition.name in authorized
        ]
        definitions = {
            definition.name: definition
            for definition in registry.to_model_tool_definitions(authorized_definitions, ctx)
            if definition.name in requested
        }
        for name in sorted(requested):
            definition = definitions.get(name)
            if definition is None:
                continue
            self.tool_definitions.append(definition)
            self._tool_definition_by_name[name] = definition

    # ------------------------------------------------------------------
    def _prepare_subagent_execution_task(
        self,
        spec: SubagentSpec,
        *,
        execution_id: str,
        child_target: Any,
        child_context: ToolContext,
        child_tool_definitions: list[ToolDefinition],
    ) -> None:
        """Keep oversized delegated tasks out of the child's initial request."""

        task_bytes = len(spec.task.encode("utf-8"))
        inline_limit = subagent_task_inline_limit_bytes(child_target)
        if task_bytes <= inline_limit:
            spec.execution_task = None
            return
        if task_bytes > MAX_REFERENCED_SUBAGENT_TASK_BYTES:
            raise ValueError(
                "Subagent task exceeds the safe handoff limit "
                f"({task_bytes} > {MAX_REFERENCED_SUBAGENT_TASK_BYTES} bytes). "
                "Publish the material as an artifact or workspace file and pass "
                "a focused reference instead of copying the full parent context."
            )
        reference_slice_limit = subagent_task_reference_slice_limit_chars(child_target)
        if reference_slice_limit < 1:
            raise ValueError(
                "Subagent deployment has no safe capacity for a referenced "
                "task slice. Choose a larger child model or pass a focused "
                "workspace-file reference."
            )
        if self._raw_tool_handler is None:
            raise ValueError(
                "Subagent task exceeds its inline request budget "
                f"({task_bytes} > {inline_limit} bytes), and no retrieval-capable "
                "tool handler is available. Pass an artifact/workspace reference."
            )

        has_retrieval_tool = any(
            definition.name == "retrieve_tool_result" for definition in child_tool_definitions
        )
        if not has_retrieval_tool and self._tool_registry is not None:
            if child_context.surfaced_tools is None:
                child_context.surfaced_tools = set()
            child_context.surfaced_tools.add("retrieve_tool_result")
            retrieval_definition = next(
                (
                    definition
                    for definition in self._tool_registry.to_tool_definitions(child_context)
                    if definition.name == "retrieve_tool_result"
                ),
                None,
            )
            if retrieval_definition is not None:
                child_tool_definitions.append(retrieval_definition)
                has_retrieval_tool = True
        if not has_retrieval_tool:
            raise ValueError(
                "Subagent task exceeds its inline request budget "
                f"({task_bytes} > {inline_limit} bytes), but retrieve_tool_result "
                "is not available under the child tool policy. Pass an artifact "
                "or workspace-file reference."
            )

        stored = self._store_tool_result_snapshot(
            spec.task,
            tool_use_id=f"subagent-task-{execution_id}",
            tool_name="subagent_task_handoff",
        )
        if stored is None:
            raise ValueError(
                "Subagent task exceeds its inline request budget "
                f"({task_bytes} > {inline_limit} bytes), and the configured "
                "reference store could not persist it. Pass an artifact or "
                "workspace-file reference."
            )
        spec.execution_task = render_subagent_task_reference(
            stored,
            slice_limit_chars=reference_slice_limit,
        )
        logger.info(
            "subagent.task_externalized",
            task_bytes=task_bytes,
            inline_limit_bytes=inline_limit,
            handle=stored.handle,
            sha256=stored.sha256,
        )

    # Subagent factory
    # ------------------------------------------------------------------

    def _make_child_agent(
        self,
        spec: SubagentSpec,
        depth: int,
        execution_id: str | None = None,
    ) -> Agent:
        from opensquilla.engine.collaboration_prompt import collaboration_instructions
        from opensquilla.sandbox.run_context import (
            RunContext,
            normalize_scope,
            run_context_for_subagent,
        )
        from opensquilla.session.keys import parse_agent_id
        from opensquilla.tools.types import (
            SUBAGENT_TOOL_DENY,
            CallerKind,
            InteractionMode,
            ToolContext,
            current_tool_context,
        )

        parent_session_key = self._session_key or "unknown"
        subagent_label = spec.label or "subagent"
        child_execution_id = execution_id or uuid.uuid4().hex
        child_target = resolve_subagent_execution_target(
            self.provider,
            self.config,
            spec.model_id,
        )
        child_provider_request_correlation = derive_provider_request_correlation(
            self._provider_request_correlation,
            execution_id=child_execution_id,
            call_kind="subagent.chat",
        )
        parent_ctx = current_tool_context.get() or self._tool_context
        parent_authorized_tool_names = getattr(
            parent_ctx,
            "authorized_tool_names",
            None,
        )
        parent_disclosed_tool_names = set(
            getattr(parent_ctx, "disclosed_tool_names", set()) or set()
        )
        parent_run_context = getattr(parent_ctx, "sandbox_run_context", None)
        if isinstance(parent_run_context, RunContext):
            parent_run_context = run_context_for_subagent(parent_run_context)
        parent_sandbox_mounts = [
            dict(item)
            for item in (getattr(parent_ctx, "sandbox_mounts", None) or [])
            if isinstance(item, dict) and normalize_scope(item.get("scope"), "chat") != "once"
        ]
        parent_run_mode = getattr(parent_ctx, "run_mode", None)
        if parent_run_mode is None:
            run_context_mode = getattr(parent_run_context, "run_mode", None)
            parent_run_mode = getattr(run_context_mode, "value", run_context_mode)
        parent_elevated = getattr(parent_ctx, "elevated", None)
        if parent_run_mode is not None:
            from opensquilla.run_mode import normalize_run_mode

            try:
                parent_run_mode = normalize_run_mode(parent_run_mode).value
            except ValueError:
                parent_run_mode = None
        if parent_run_mode is None:
            if parent_elevated == "full":
                parent_run_mode = "full"
            elif parent_elevated in {"on", "bypass"}:
                parent_run_mode = "safe"
            else:
                parent_run_mode = None

        child_usage_context: UsageExecutionContext | None = None
        if self._usage_event_sink is not None:
            parent_usage_context = self._usage_execution_context
            child_usage_context = UsageExecutionContext(
                execution_id=child_execution_id,
                agent_run_id=child_execution_id,
                turn_id=child_execution_id,
                root_turn_id=(
                    parent_usage_context.root_turn_id
                    or parent_usage_context.turn_id
                    or parent_usage_context.execution_id
                    if parent_usage_context is not None else None
                ),
                parent_turn_id=(
                    parent_usage_context.turn_id or parent_usage_context.execution_id
                    if parent_usage_context is not None
                    else None
                ),
                session_id=(
                    parent_usage_context.session_id if parent_usage_context is not None else None
                ),
                session_epoch=(
                    parent_usage_context.session_epoch if parent_usage_context is not None else 0
                ),
                agent_id=(
                    parent_usage_context.agent_id
                    if parent_usage_context is not None
                    else parse_agent_id(parent_session_key)
                ),
                run_kind="subagent",
            )

        # Schema-time filtering: subagents cannot see dangerous tools
        filtered_defs = [td for td in self.tool_definitions if td.name not in SUBAGENT_TOOL_DENY]
        subagent_ctx = ToolContext(
            collaboration_mode=getattr(parent_ctx, "collaboration_mode", "default"),
            is_owner=True,
            caller_kind=CallerKind.SUBAGENT,
            interaction_mode=InteractionMode.UNATTENDED,
            subagent_depth=depth,
            agent_id=parse_agent_id(parent_session_key),
            workspace_dir=spec.workspace_dir or self.config.workspace_dir,
            session_key=f"subagent:{parent_session_key}",
            channel_kind="subagent",
            channel_id=f"subagent:{parent_session_key}",
            sender_id=parent_session_key,
            denied_tools=set(SUBAGENT_TOOL_DENY),
            allowed_tools=(
                set(parent_authorized_tool_names)
                if parent_authorized_tool_names is not None
                else None
            ),
            disclosed_tool_names=parent_disclosed_tool_names - set(SUBAGENT_TOOL_DENY),
            run_mode=parent_run_mode,
            sandbox_mounts=parent_sandbox_mounts,
            sandbox_run_context=parent_run_context,
            elevated=parent_elevated if parent_run_mode == "full" else None,
            tool_result_store_dir=self.config.tool_result_store_dir,
            tool_result_store_session_id=(
                self.config.tool_result_store_session_id or parent_session_key
            ),
            tool_result_store_max_bytes=self.config.tool_result_store_max_bytes,
            tool_result_store_disk_budget_bytes=self.config.tool_result_store_disk_budget_bytes,
            tool_result_store_retention_seconds=self.config.tool_result_store_retention_seconds,
            tool_run_budget_key=(
                f"subagent:{parent_session_key}:{subagent_label}:{depth}:{uuid.uuid4().hex}"
            ),
            on_runtime_event=self._record_tool_context_runtime_event
            if self.config.runtime_events_path
            else None,
            sandbox_policy=(
                self._tool_context.sandbox_policy if self._tool_context is not None else None
            ),
        )
        if self._tool_registry is not None and parent_authorized_tool_names is not None:
            from opensquilla.tools.filter import filter_tools

            child_authorized_definitions = filter_tools(
                self._tool_registry.to_tool_definitions(subagent_ctx),
                allow=subagent_ctx.allowed_tools,
                deny=subagent_ctx.denied_tools,
            )
            filtered_defs = self._tool_registry.to_model_tool_definitions(
                child_authorized_definitions,
                subagent_ctx,
            )
        self._prepare_subagent_execution_task(
            spec,
            execution_id=child_execution_id,
            child_target=child_target,
            child_context=subagent_ctx,
            child_tool_definitions=filtered_defs,
        )

        async def _subagent_tool_handler(tc: ToolCall) -> ToolResult:
            if self._raw_tool_handler is None:
                return ToolResult(
                    tool_use_id=tc.tool_use_id,
                    tool_name=tc.tool_name,
                    content=f"No tool handler registered for tool '{tc.tool_name}'",
                    is_error=True,
                    execution_status=runtime_execution_status(
                        "error",
                        reason="runtime_error",
                    ),
                )
            with bind_provider_request_correlation(
                child_provider_request_correlation,
            ):
                token = current_tool_context.set(subagent_ctx)
                try:
                    return await self._raw_tool_handler(tc)
                finally:
                    current_tool_context.reset(token)

        setattr(
            _subagent_tool_handler,
            "_opensquilla_available_tools",
            getattr(self._raw_tool_handler, "_opensquilla_available_tools", frozenset()),
        )
        parent_explicit_request_cap = max(
            0,
            int(self.config.provider_request_proof_max_chars or 0),
        )
        child_provider_request_max_chars = child_target.provider_request_max_chars
        if (
            self.config.provider_request_proof_max_chars_explicit
            and parent_explicit_request_cap > 0
        ):
            child_provider_request_max_chars = min(
                child_provider_request_max_chars,
                parent_explicit_request_cap,
            )
        child_cfg = AgentConfig(
            system_prompt=(
                collaboration_instructions(subagent_ctx)
                if subagent_ctx.collaboration_mode == "plan" else None
            ),
            max_iterations=spec.max_iterations,
            timeout=spec.timeout,
            provider_id=child_target.provider_id,
            model_id=child_target.model_id or self.config.model_id,
            max_tokens=child_target.max_output_tokens,
            max_provider_retries=self.config.max_provider_retries,
            temperature=self.config.temperature,
            top_p=self.config.top_p,
            max_turn_llm_calls=self.config.max_turn_llm_calls,
            max_turn_input_tokens=self.config.max_turn_input_tokens,
            max_turn_output_tokens=self.config.max_turn_output_tokens,
            max_turn_billed_cost_usd=self.config.max_turn_billed_cost_usd,
            max_turn_cost_usd=self.config.max_turn_cost_usd,
            max_turn_tool_errors=self.config.max_turn_tool_errors,
            length_capped_continuations=self.config.length_capped_continuations,
            context_window_tokens=child_target.context_window_tokens,
            context_window_known=child_target.context_window_known,
            workspace_dir=spec.workspace_dir or self.config.workspace_dir,
            compaction_profile=self.config.compaction_profile,
            compaction_enabled=self.config.compaction_enabled,
            compaction_trigger_ratio=self.config.compaction_trigger_ratio,
            compaction_protected_recent_messages=(self.config.compaction_protected_recent_messages),
            compaction_total_timeout_seconds=self.config.compaction_total_timeout_seconds,
            compaction_heartbeat_interval_seconds=(
                self.config.compaction_heartbeat_interval_seconds
            ),
            tool_result_projection_max_inline_chars=(
                self.config.tool_result_projection_max_inline_chars
            ),
            tool_result_dispatch_max_chars=self.config.tool_result_dispatch_max_chars,
            tool_result_dispatch_turn_max_chars=(self.config.tool_result_dispatch_turn_max_chars),
            tool_result_provider_request_max_chars=(
                self.config.tool_result_provider_request_max_chars
            ),
            provider_request_proof_max_chars=child_provider_request_max_chars,
            provider_request_proof_max_chars_explicit=(
                self.config.provider_request_proof_max_chars_explicit
            ),
            context_window_tokens_global_override=(
                self.config.context_window_tokens_global_override
            ),
            tool_use_argument_provider_request_max_chars=(
                self.config.tool_use_argument_provider_request_max_chars
            ),
            tool_use_argument_projection_enabled=(self.config.tool_use_argument_projection_enabled),
            reasoning_only_act_now=self.config.reasoning_only_act_now,
            runtime_recovery_mode=self.config.runtime_recovery_mode,
            post_tool_empty_recovery_mode=self.config.post_tool_empty_recovery_mode,
            reasoning_prefill_recovery_mode=self.config.reasoning_prefill_recovery_mode,
            runtime_events_path=self.config.runtime_events_path,
            max_safe_tool_concurrency=self.config.max_safe_tool_concurrency,
            tool_result_external_keep_recent=self.config.tool_result_external_keep_recent,
            tool_result_store_dir=self.config.tool_result_store_dir,
            # Rebind Store identity to the child's live ToolContext. Dispatch
            # snapshots, Agent projections, verifier scope, and retrieval must
            # all address the same session bucket and principal.
            tool_result_store_session_id=subagent_ctx.tool_result_store_session_id,
            tool_result_store_session_key=subagent_ctx.session_key,
            tool_result_store_agent_id=subagent_ctx.agent_id,
            tool_result_store_full_trace=self.config.tool_result_store_full_trace,
            tool_result_store_max_bytes=self.config.tool_result_store_max_bytes,
            tool_result_store_disk_budget_bytes=(self.config.tool_result_store_disk_budget_bytes),
            tool_result_store_retention_seconds=(self.config.tool_result_store_retention_seconds),
            model_capabilities=child_target.model_capabilities,
            model_vision_support=child_target.model_vision_support,
            compaction_execution_plan=child_target.compaction_plan,
        )
        return Agent(
            provider=child_target.provider,
            config=child_cfg,
            tool_definitions=filtered_defs,
            tool_handler=_subagent_tool_handler,
            subagent_manager=SubagentManager(spawn_depth=depth),
            tool_registry=self._tool_registry,
            tool_context=subagent_ctx,
            usage_event_sink=self._usage_event_sink,
            usage_execution_context=child_usage_context,
            provider_request_correlation=child_provider_request_correlation,
        )

    async def spawn_subagent(self, spec: SubagentSpec) -> str:
        """Spawn a subagent and return its run_id."""
        handle = await self.subagent_manager.spawn(spec, self._make_child_agent)
        return handle.run_id
