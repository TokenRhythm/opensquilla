"""Cron job handlers — registered at gateway boot time."""

from __future__ import annotations

import asyncio
import inspect
import time
import uuid
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import structlog

from opensquilla.engine.stream_wrappers import wrap_stream
from opensquilla.engine.types import done_text_snapshot
from opensquilla.scheduler.delivery import (
    DeliveryChain,
    build_reply_rendezvous_envelope,
    strip_reply_directives,
)
from opensquilla.scheduler.heartbeat_loop import DEFAULT_HEARTBEAT_PROMPT
from opensquilla.scheduler.payloads import (
    payload_agent_id,
    payload_requires_desktop_browser,
    payload_text,
)
from opensquilla.scheduler.types import (
    CronJob,
    CronWakeMode,
    DeliveryMode,
    HandlerResult,
    SessionTarget,
)
from opensquilla.session.keys import build_main_key
from opensquilla.session.storage import StaleEpochError
from opensquilla.session.terminal_reply import (
    build_terminal_reply,
    is_context_payload_too_large,
    sanitize_agent_error,
)
from opensquilla.tools.types import ToolContext

log = structlog.get_logger(__name__)

_DESKTOP_BROWSER_UNAVAILABLE = (
    "Desktop Browser is unavailable to scheduled tasks. "
    "Run the browser step interactively in Desktop."
)

WorkspaceResolver = Callable[[str], tuple[str | None, bool]]
DefaultElevatedResolver = Callable[[], str | None]


class _ExactOwnerCapabilityError(RuntimeError):
    """Raised when a modern owner cannot cross a compatibility surface."""


def _durable_session_owner(value: Any) -> tuple[str, int] | None:
    """Extract an exact owner from SessionManager lifecycle return values."""

    candidate = value[0] if isinstance(value, tuple) and value else value
    if isinstance(candidate, dict):
        session_id = candidate.get("session_id")
        session_epoch = candidate.get("epoch")
    else:
        session_id = getattr(candidate, "session_id", None)
        session_epoch = getattr(candidate, "epoch", None)
    if (
        not isinstance(session_id, str)
        or not session_id
        or not isinstance(session_epoch, int)
        or isinstance(session_epoch, bool)
        or session_epoch < 0
    ):
        return None
    return session_id, session_epoch


def _accepts_keyword_arg(
    call: Any,
    name: str,
    *,
    allow_var_keyword: bool = True,
) -> bool:
    """Return whether a compatibility adapter accepts one keyword."""

    try:
        parameters = inspect.signature(call).parameters
    except (TypeError, ValueError):
        return False
    parameter = parameters.get(name)
    accepts_named_keyword = parameter is not None and parameter.kind in {
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        inspect.Parameter.KEYWORD_ONLY,
    }
    return accepts_named_keyword or (
        allow_var_keyword
        and any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in parameters.values()
        )
    )


def _resolve_default_elevated(
    default_elevated: str | DefaultElevatedResolver | None,
) -> str | None:
    return default_elevated() if callable(default_elevated) else default_elevated


def _resolve_session_key(job: CronJob) -> str:
    """Compute the session key based on the job's session_target."""
    target = (
        job.session_target
        if isinstance(job.session_target, SessionTarget)
        else SessionTarget(job.session_target)
    )
    match target:
        case SessionTarget.ISOLATED:
            run_id = uuid.uuid4().hex[:8]
            return f"cron:{job.id}:run:{run_id}"
        case SessionTarget.SESSION:
            return job.session_key or f"cron:{job.id}"
        case SessionTarget.MAIN:
            raise NotImplementedError(
                "MAIN target requires heartbeat mechanism, not yet implemented"
            )
        case SessionTarget.CURRENT:
            if job.session_key:
                return job.session_key
            if job.origin_session_key:
                return job.origin_session_key
            raise ValueError("CURRENT target requires a bound session key")
        case _:
            return f"cron:{job.id}"


def _required_delivery_error(job: CronJob, report: Any) -> str | None:
    """Return an error when required primary delivery failed."""
    if job.delivery.best_effort:
        return None
    mode = (
        job.delivery.mode
        if isinstance(job.delivery.mode, DeliveryMode)
        else DeliveryMode(job.delivery.mode)
    )
    channel_status = getattr(report, "channel_status", "skipped")
    session_status = getattr(report, "session_status", "skipped")
    if channel_status == "delivery_failed":
        return f"Cron job '{job.name}' delivery failed"
    if (
        mode in {DeliveryMode.CHANNEL, DeliveryMode.ORIGIN, DeliveryMode.WEBHOOK}
        and channel_status == "skipped"
    ):
        return f"Cron job '{job.name}' delivery was skipped"
    if session_status == "forward_failed":
        return f"Cron job '{job.name}' session delivery failed"
    return None


def _required_heartbeat_delivery_error(
    job: CronJob,
    delivery_override: dict[str, str] | None,
    hb_result: Any,
) -> str | None:
    """Return an error when pinned heartbeat delivery was required but failed."""
    if job.delivery.best_effort or delivery_override is None:
        return None
    hb_status = getattr(hb_result, "status", "")
    delivery_status = getattr(hb_result, "delivery_status", "")
    reason = getattr(hb_result, "reason", "")
    if delivery_status in {"delivery_failed", "forward_failed"}:
        return str(reason or delivery_status)
    if hb_status == "skipped":
        return str(reason or delivery_status or "delivery skipped")
    return None


def _build_cron_tool_context(
    agent_id: str,
    job: CronJob,
    *,
    session_key: str | None = None,
    workspace_resolver: WorkspaceResolver | None = None,
    workspace_dir_override: str | None = None,
    default_elevated: str | DefaultElevatedResolver | None = None,
) -> ToolContext:
    from opensquilla.scheduler.routing import build_cron_route_envelope, tool_context_from_envelope

    resolved_session_key = session_key
    if resolved_session_key is None:
        target = (
            job.session_target
            if isinstance(job.session_target, SessionTarget)
            else SessionTarget(job.session_target)
        )
        resolved_session_key = (
            build_main_key(agent_id) if target == SessionTarget.MAIN else f"cron:{job.id}"
        )
    envelope = build_cron_route_envelope(
        job,
        session_key=resolved_session_key,
        agent_id=agent_id,
    )
    workspace_dir = workspace_dir_override
    workspace_strict = workspace_dir_override is not None
    if workspace_dir is None and workspace_resolver is not None:
        workspace_dir, workspace_strict = workspace_resolver(agent_id)
    return tool_context_from_envelope(
        envelope,
        is_owner=(
            bool(getattr(job, "creator_is_owner", False))
            and bool(getattr(job, "creator_host_execute", False))
        ),
        host_execute_allowed=bool(getattr(job, "creator_host_execute", False)),
        workspace_dir=workspace_dir,
        workspace_strict=workspace_strict,
        default_elevated=_resolve_default_elevated(default_elevated),
    )


def _delivery_override_from_snapshot(job: CronJob) -> dict[str, str] | None:
    snapshot = job.delivery.originating_reply_target
    if snapshot is None or not snapshot.channel_name:
        return None
    return {
        "channel_name": snapshot.channel_name,
        "channel_id": snapshot.to,
        "account_id": snapshot.account_id,
        "thread_id": snapshot.thread_id,
    }


def _delivery_override_from_fields(job: CronJob) -> dict[str, str] | None:
    delivery = job.delivery
    if not delivery.channel_name:
        return None
    return {
        "channel_name": delivery.channel_name,
        "channel_id": delivery.channel_id,
        "account_id": delivery.account_id,
        "thread_id": delivery.thread_id,
    }


def _resolve_system_event_heartbeat_delivery_override(job: CronJob) -> dict[str, str] | None:
    """Resolve main-system-event delivery from persisted job fields only."""
    delivery = job.delivery
    if delivery.mode == DeliveryMode.CHANNEL:
        return _delivery_override_from_fields(job)
    snapshot_override = _delivery_override_from_snapshot(job)
    if snapshot_override is not None:
        return snapshot_override
    if delivery.mode == DeliveryMode.ORIGIN:
        return _delivery_override_from_fields(job)
    return None


def make_agent_run_handler(
    delivery_chain: DeliveryChain,
    turn_runner_ref: Callable[[], Any] | None = None,
    session_manager_ref: Callable[[], Any] | None = None,
    task_runtime_ref: Callable[[], Any] | None = None,
    workspace_resolver: WorkspaceResolver | None = None,
    default_elevated: str | DefaultElevatedResolver | None = None,
) -> Callable:
    """Factory: creates an agent_run_handler with explicit DI.

    Replaces the old pattern that used monkey-patched _scheduler._turn_runner.
    """

    async def agent_run_handler(job: CronJob) -> HandlerResult:
        session_key = _resolve_session_key(job)

        if payload_requires_desktop_browser(job.payload):
            # An existing chat supplies history, not a live Desktop attachment.
            # Stop before admitting an agent turn or writing its prompt.
            await delivery_chain.deliver(
                job,
                result_text=_DESKTOP_BROWSER_UNAVAILABLE,
                success=False,
                summary=_DESKTOP_BROWSER_UNAVAILABLE,
                session_key=session_key,
                route_envelope=build_reply_rendezvous_envelope(job, session_key),
            )
            raise RuntimeError(_DESKTOP_BROWSER_UNAVAILABLE)

        turn_runner = turn_runner_ref() if turn_runner_ref else None
        task_runtime = task_runtime_ref() if task_runtime_ref else None
        if turn_runner is None and task_runtime is None:
            log.error("agent_run_handler.no_turn_runner", job_id=job.id)
            raise RuntimeError("turn_runner not available")

        sm = session_manager_ref() if session_manager_ref else None
        task = payload_text(job.payload, job.session_target)
        agent_id = payload_agent_id(job.payload)

        if not task:
            log.warning("agent_run_handler.empty_task", job_id=job.id)
            return HandlerResult()

        route_envelope = None
        session_owner: tuple[str, int] | None = None
        persisted_user_message_id: str | None = None
        if task_runtime is not None:
            from opensquilla.scheduler.routing import build_cron_route_envelope

            route_envelope = build_cron_route_envelope(
                job,
                session_key=session_key,
                agent_id=agent_id,
            )
            validate_acceptance = getattr(task_runtime, "validate_acceptance", None)
            if callable(validate_acceptance):
                await validate_acceptance(route_envelope)

        # Session setup
        bound_workspace_dir: str | None = None
        workspace_id = job.payload.get("_workspace_id")
        if isinstance(workspace_id, str) and workspace_id and sm is None:
            raise RuntimeError("project workspace storage is unavailable")
        if sm is not None:
            try:
                session_result = await sm.get_or_create(
                    session_key=session_key,
                    agent_id=agent_id,
                    display_name=f"Cron: {job.name[:50]}",
                )
                session_owner = _durable_session_owner(session_result)
                if session_owner is not None and route_envelope is not None:
                    route_envelope = replace(
                        route_envelope,
                        session_id=session_owner[0],
                        session_epoch=session_owner[1],
                    )
                if isinstance(workspace_id, str) and workspace_id:
                    storage = getattr(sm, "_storage", None)
                    if storage is None or not hasattr(storage, "bind_session_workspace"):
                        raise RuntimeError("project workspace storage is unavailable")
                    if hasattr(storage, "get_project_workspace"):
                        from opensquilla.project_workspaces import (
                            resolve_validated_project_workspace,
                        )

                        validated = await resolve_validated_project_workspace(
                            storage,
                            workspace_id,
                        )
                        bound_workspace_dir = str(validated.canonical_path)
                    bind_workspace = storage.bind_session_workspace
                    bind_kwargs: dict[str, Any] = {}
                    if session_owner is not None:
                        if not all(
                            _accepts_keyword_arg(
                                bind_workspace,
                                name,
                                allow_var_keyword=False,
                            )
                            for name in (
                                "expected_session_id",
                                "expected_session_epoch",
                            )
                        ):
                            raise RuntimeError(
                                "Project workspace binding cannot enforce the "
                                "admitted session owner"
                            )
                        bind_kwargs = {
                            "expected_session_id": session_owner[0],
                            "expected_session_epoch": session_owner[1],
                        }
                    await bind_workspace(
                        session_key,
                        workspace_id,
                        **bind_kwargs,
                    )
                append_message = sm.append_message
                append_kwargs: dict[str, Any] = {}
                if session_owner is not None:
                    if not all(
                        _accepts_keyword_arg(
                            append_message,
                            name,
                            allow_var_keyword=False,
                        )
                        for name in (
                            "expected_session_id",
                            "expected_session_epoch",
                        )
                    ):
                        raise _ExactOwnerCapabilityError(
                            "Cron session writer cannot enforce the admitted session owner"
                        )
                    append_kwargs = {
                        "expected_session_id": session_owner[0],
                        "expected_session_epoch": session_owner[1],
                    }
                _persisted = await append_message(
                    session_key,
                    role="user",
                    content=task,
                    provenance={
                        "kind": "cron",
                        "source_session_key": session_key,
                        "source_tool": f"cron:{job.id}",
                    },
                    **append_kwargs,
                )
                if _persisted is not None and isinstance(_persisted.content, str):
                    task = _persisted.content
                persisted_message_id = getattr(_persisted, "message_id", None)
                if isinstance(persisted_message_id, str) and persisted_message_id:
                    persisted_user_message_id = persisted_message_id
            except StaleEpochError:
                log.warning(
                    "agent_run_handler.stale_session_owner",
                    job_id=job.id,
                    session_key=session_key,
                )
                raise
            except _ExactOwnerCapabilityError:
                log.warning(
                    "agent_run_handler.owner_capability_unavailable",
                    job_id=job.id,
                    session_key=session_key,
                )
                raise
            except Exception:
                log.warning(
                    "agent_run_handler.session_setup_failed",
                    job_id=job.id,
                    session_key=session_key,
                    exc_info=True,
                )
                if isinstance(workspace_id, str) and workspace_id:
                    raise

        # Emit cron.run.start (pre-execution notification, best-effort)
        await delivery_chain.notify_start(job, task)

        log.info(
            "agent_run_handler.start",
            job_id=job.id,
            task=task[:80],
            agent_id=agent_id,
            session_target=str(job.session_target),
            session_key=session_key,
        )

        # Agent execution
        collected_text: list[str] = []
        done_text_present = False
        done_text = ""
        success = True
        error_message: str | None = None
        result_text = ""
        summary: str | None = None
        try:
            if task_runtime is not None:
                from opensquilla.session.models import AgentTaskStatus

                assert route_envelope is not None
                enqueue_kwargs: dict[str, Any] = {}
                if (
                    persisted_user_message_id is not None
                    and _accepts_keyword_arg(
                        task_runtime.enqueue,
                        "persisted_user_message_id",
                    )
                ):
                    enqueue_kwargs["persisted_user_message_id"] = (
                        persisted_user_message_id
                    )
                handle = await task_runtime.enqueue(
                    route_envelope,
                    task,
                    mode="followup",
                    run_kind="cron_turn",
                    **enqueue_kwargs,
                )
                try:
                    record = await task_runtime.wait(handle.task_id, timeout=job.timeout_seconds)
                except TimeoutError:
                    await _cancel_runtime_task(task_runtime, handle.task_id)
                    success = False
                    timeout_value = (
                        f"{job.timeout_seconds:g}"
                        if isinstance(job.timeout_seconds, (int, float))
                        else str(job.timeout_seconds)
                    )
                    error_message = f"Cron job '{job.name}' timed out after {timeout_value}s"
                    result_text = error_message
                    summary = result_text[:500]
                else:
                    success = getattr(record, "status", None) == AgentTaskStatus.SUCCEEDED
                    if success:
                        task_details = getattr(record, "details", None)
                        terminal_content = (
                            task_details.get("terminal_assistant_message_content")
                            if isinstance(task_details, dict)
                            else None
                        )
                        if isinstance(terminal_content, str):
                            result_text = terminal_content
                        elif isinstance(task_details, dict) and (
                            "session_epoch" in task_details
                        ):
                            raise RuntimeError(
                                "Cron task completed without durable terminal output"
                            )
                    else:
                        error_message = (
                            getattr(record, "error_message", None)
                            or getattr(record, "terminal_reason", None)
                            or "Agent error"
                        )
                        if is_context_payload_too_large(record):
                            error_message = build_terminal_reply(record)
                        result_text = error_message or ""
                    summary = result_text[:500] if result_text else error_message
            else:
                assert turn_runner is not None
                tool_context = _build_cron_tool_context(
                    agent_id,
                    job,
                    session_key=session_key,
                    workspace_resolver=workspace_resolver,
                    workspace_dir_override=bound_workspace_dir,
                    default_elevated=default_elevated,
                )
                run_kwargs: dict[str, Any] = {
                    "tool_context": tool_context,
                    "agent_id": agent_id,
                    "timeout": job.timeout_seconds,
                    "run_kind": "cron_turn",
                    "input_provenance": {"kind": "cron_job", "job_id": job.id},
                }
                if session_owner is not None:
                    if not all(
                        _accepts_keyword_arg(
                            turn_runner.run,
                            name,
                            allow_var_keyword=False,
                        )
                        for name in (
                            "expected_session_id",
                            "expected_session_epoch",
                        )
                    ):
                        raise RuntimeError(
                            "Cron turn runner cannot enforce the admitted session owner"
                        )
                    run_kwargs.update(
                        expected_session_id=session_owner[0],
                        expected_session_epoch=session_owner[1],
                    )
                async for event in wrap_stream(
                    turn_runner.run(
                        message=task,
                        session_key=session_key,
                        **run_kwargs,
                    ),
                    idle_timeout=None,
                ):
                    event_kind = getattr(event, "kind", "")
                    if event_kind == "error":
                        success = False
                        error_message = getattr(event, "message", "Agent error") or "Agent error"
                        if is_context_payload_too_large(
                            {
                                "terminal_reason": getattr(event, "code", ""),
                                "error_class": getattr(event, "code", ""),
                                "error_message": error_message,
                            }
                        ):
                            error_message = build_terminal_reply(
                                {
                                    "terminal_reason": getattr(event, "code", ""),
                                    "error_class": getattr(event, "code", ""),
                                    "error_message": error_message,
                                }
                            )
                    elif event_kind == "done":
                        snapshot_present, snapshot_text = done_text_snapshot(event)
                        if snapshot_present:
                            done_text_present = True
                            done_text = snapshot_text
                    elif (
                        event_kind not in {"done", "state_change", "tool_use_start", "tool_result"}
                        and hasattr(event, "text")
                        and event.text
                    ):
                        collected_text.append(event.text)
                result_text = done_text if done_text_present else "".join(collected_text)
                if not success and not result_text:
                    result_text = error_message or ""
                summary = result_text[:500] if result_text else error_message
        except Exception as exc:
            _, error_message = sanitize_agent_error(
                {
                    "status": "failed",
                    "terminal_reason": "error",
                    "error_class": getattr(exc, "code", None) or type(exc).__name__,
                    "error_message": str(exc),
                },
                fallback_error_message=str(exc) or "Agent error",
            )
            result_text = f"Cron job '{job.name}' failed: {error_message}"
            summary = result_text[:500]
            success = False

        result_text = strip_reply_directives(result_text) or ""
        summary = strip_reply_directives(summary)

        # Delivery chain — Channel + WS + session forward in parallel
        report = await delivery_chain.deliver(
            job,
            result_text=result_text,
            success=success,
            summary=summary,
            session_key=session_key,
            route_envelope=build_reply_rendezvous_envelope(job, session_key),
        )

        # Signal failure to scheduler pipeline
        if not success:
            raise RuntimeError(error_message or result_text or f"Cron job '{job.name}' failed")
        delivery_error = _required_delivery_error(job, report)
        if delivery_error:
            raise RuntimeError(delivery_error)

        return HandlerResult(
            summary=summary,
            session_key=session_key,
            delivery_status=(
                f"{report.channel_status}|ws:{report.ws_status}|fwd:{report.session_status}"
            ),
        )

    return agent_run_handler


def make_static_message_handler(
    delivery_chain: DeliveryChain,
    session_manager_ref: Callable[[], Any] | None = None,
    session_event_emitter: Callable[[str, str, dict[str, Any]], Any] | None = None,
) -> Callable:
    """Factory for reminder cron jobs that only deliver static text."""

    async def static_message_handler(job: CronJob) -> HandlerResult:
        session_key = _resolve_session_key(job)
        text = payload_text(job.payload, job.session_target)
        if not text.strip():
            log.warning("static_message_handler.empty_text", job_id=job.id)
            return HandlerResult(session_key=session_key)

        session_persisted = False
        sm = session_manager_ref() if session_manager_ref else None
        if sm is not None:
            try:
                await sm.get_or_create(
                    session_key=session_key,
                    agent_id=payload_agent_id(job.payload),
                    display_name=f"Cron: {job.name[:50]}",
                )
                await sm.append_message(
                    session_key,
                    role="assistant",
                    content=text,
                    provenance={
                        "kind": "cron",
                        "source_tool": f"cron:{job.id}",
                    },
                )
                session_persisted = True
            except Exception:
                log.warning(
                    "static_message_handler.session_setup_failed",
                    job_id=job.id,
                    session_key=session_key,
                    exc_info=True,
                )

        async def emit_session_status(status: str) -> None:
            if not session_persisted or session_event_emitter is None:
                return
            try:
                await session_event_emitter(
                    session_key,
                    "sessions.changed",
                    {
                        "key": session_key,
                        "reason": "cron_static_message",
                        "taskId": session_key,
                        "status": status,
                    },
                )
            except Exception:
                log.warning(
                    "static_message_handler.session_event_failed",
                    job_id=job.id,
                    session_key=session_key,
                    status=status,
                    exc_info=True,
                )

        await delivery_chain.notify_start(job, text)
        log.info(
            "static_message_handler.start",
            job_id=job.id,
            session_target=str(job.session_target),
            session_key=session_key,
        )
        try:
            report = await delivery_chain.deliver(
                job,
                result_text=text,
                success=True,
                summary=text[:500],
                session_key=session_key,
                route_envelope=build_reply_rendezvous_envelope(job, session_key),
            )
            delivery_error = _required_delivery_error(job, report)
            if delivery_error:
                raise RuntimeError(delivery_error)
        except Exception:
            await emit_session_status("failed")
            raise

        await emit_session_status("succeeded")
        return HandlerResult(
            summary=text[:500],
            session_key=session_key,
            delivery_status=(
                f"{report.channel_status}|ws:{report.ws_status}|fwd:{report.session_status}"
            ),
        )

    return static_message_handler


async def _cancel_runtime_task(task_runtime: Any, task_id: str) -> None:
    cancel = getattr(task_runtime, "cancel", None)
    if not callable(cancel):
        return
    try:
        await cancel(task_id=task_id)
    except Exception:
        log.warning("agent_run_handler.runtime_cancel_failed", task_id=task_id, exc_info=True)


def make_system_event_handler(
    delivery_chain: DeliveryChain,
    turn_runner_ref: Callable[[], Any] | None = None,
    session_manager_ref: Callable[[], Any] | None = None,
    session_event_emitter: Callable[[str, str, dict[str, Any]], Any] | None = None,
    heartbeat_service_ref: Callable[[], Any] | None = None,
    heartbeat_loop_ref: Callable[[], Any] | None = None,
    workspace_resolver: WorkspaceResolver | None = None,
    default_elevated: str | DefaultElevatedResolver | None = None,
    wake_now_busy_max_wait_seconds: float = 120.0,
    wake_now_busy_retry_delay_seconds: float = 0.25,
) -> Callable:
    """Factory for main-session system event cron jobs."""

    async def system_event_handler(job: CronJob) -> HandlerResult:
        sm = session_manager_ref() if session_manager_ref else None
        text = payload_text(job.payload, job.session_target)
        agent_id = payload_agent_id(job.payload)
        session_key = job.session_key or build_main_key(agent_id)

        if not text:
            log.warning("system_event_handler.empty_text", job_id=job.id)
            return HandlerResult(session_key=session_key)

        if sm is not None:
            await sm.get_or_create(
                session_key=session_key,
                agent_id=agent_id,
                display_name="Main Session",
            )
            await sm.append_message(
                session_key,
                role="system",
                content=text,
                provenance={
                    "kind": "cron",
                    "source_tool": f"cron:{job.id}",
                },
        )

        await delivery_chain.notify_start(job, text)
        heartbeat_loop = heartbeat_loop_ref() if heartbeat_loop_ref else None
        reason = f"cron:{job.id}"
        wake_mode = getattr(job.wake_mode, "value", str(job.wake_mode or CronWakeMode.NOW))
        delivery_override = _resolve_system_event_heartbeat_delivery_override(job)

        if wake_mode == CronWakeMode.NEXT_HEARTBEAT.value:
            await _request_heartbeat_now(
                heartbeat_loop,
                reason=reason,
                agent_id=agent_id,
                session_key=session_key,
            )
            if session_event_emitter is not None:
                await session_event_emitter(
                    session_key,
                    "sessions.changed",
                    {"key": session_key, "reason": "cron_system_event"},
                )
            return HandlerResult(
                summary=text,
                session_key=session_key,
                delivery_status="not-requested",
            )

        heartbeat_service = heartbeat_service_ref() if heartbeat_service_ref else None
        if heartbeat_service is None:
            raise RuntimeError("heartbeat_service not available")

        tool_context = _build_cron_tool_context(
            agent_id,
            job,
            session_key=session_key,
            workspace_resolver=workspace_resolver,
            default_elevated=default_elevated,
        )
        heartbeat_kwargs: dict[str, Any] = {
            "reason": reason,
            "agent_id": agent_id,
            "session_key": session_key,
            "prompt": DEFAULT_HEARTBEAT_PROMPT,
            "target": "last",
            "tool_context": tool_context,
            "timeout": job.timeout_seconds,
        }
        if delivery_override is not None:
            heartbeat_kwargs["delivery_override"] = delivery_override
        run_once_now = getattr(heartbeat_loop, "run_once_now", None)
        if callable(run_once_now):
            async def _run_once():
                run_once_kwargs: dict[str, Any] = {
                    "reason": reason,
                    "agent_id": agent_id,
                    "session_key": session_key,
                    "target": "last",
                    "tool_context": tool_context,
                    "timeout": job.timeout_seconds,
                }
                if delivery_override is not None:
                    run_once_kwargs["delivery_override"] = delivery_override
                return await run_once_now(**run_once_kwargs)

        else:
            async def _run_once():
                return await heartbeat_service.run_once(**heartbeat_kwargs)

        hb_result, busy_fallback = await _run_heartbeat_now_with_busy_retry(
            _run_once,
            heartbeat_loop=heartbeat_loop,
            reason=reason,
            agent_id=agent_id,
            session_key=session_key,
            max_wait_seconds=wake_now_busy_max_wait_seconds,
            retry_delay_seconds=wake_now_busy_retry_delay_seconds,
        )

        hb_status = getattr(hb_result, "status", "")
        hb_reason = getattr(hb_result, "reason", "")
        if hb_status == "failed":
            raise RuntimeError(hb_reason or "heartbeat failed")
        if not busy_fallback:
            delivery_error = _required_heartbeat_delivery_error(
                job,
                delivery_override,
                hb_result,
            )
            if delivery_error:
                raise RuntimeError(delivery_error)

        if session_event_emitter is not None:
            await session_event_emitter(
                session_key,
                "sessions.changed",
                {"key": session_key, "reason": "cron_system_event"},
            )

        return HandlerResult(
            summary=text,
            session_key=session_key,
            delivery_status=(
                "not-requested"
                if busy_fallback
                else getattr(hb_result, "delivery_status", "") or hb_status or "skipped"
            ),
        )

    return system_event_handler


async def _run_heartbeat_now_with_busy_retry(
    run_once: Callable[[], Any],
    *,
    heartbeat_loop: Any,
    reason: str,
    agent_id: str,
    session_key: str,
    max_wait_seconds: float,
    retry_delay_seconds: float,
) -> tuple[Any, bool]:
    started = time.monotonic()
    max_wait = max(0.0, max_wait_seconds)
    retry_delay = max(0.0, retry_delay_seconds)

    while True:
        result = await run_once()
        if (
            getattr(result, "status", "") != "skipped"
            or getattr(result, "reason", "") != "requests-in-flight"
        ):
            return result, False

        if time.monotonic() - started >= max_wait:
            await _request_heartbeat_now(
                heartbeat_loop,
                reason=reason,
                agent_id=agent_id,
                session_key=session_key,
            )
            return result, True

        await asyncio.sleep(retry_delay)


async def _request_heartbeat_now(
    heartbeat_loop: Any,
    *,
    reason: str,
    agent_id: str,
    session_key: str,
) -> None:
    if heartbeat_loop is None:
        return
    request_now = getattr(heartbeat_loop, "request_now", None)
    if callable(request_now):
        result = request_now(reason=reason, agent_id=agent_id, session_key=session_key)
        if inspect.isawaitable(result):
            await result
        return
    nudge = getattr(heartbeat_loop, "nudge", None)
    if callable(nudge):
        result = nudge()
        if inspect.isawaitable(result):
            await result
