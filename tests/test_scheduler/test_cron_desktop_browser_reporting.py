"""Explicitly browser-dependent cron work fails without granting browser access."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from opensquilla.engine.types import DoneEvent, ToolResultEvent
from opensquilla.gateway.rpc import RpcContext
from opensquilla.gateway.rpc_cron import (
    _cron_create_contract,
    _cron_run_contract,
    _cron_runs_contract,
)
from opensquilla.scheduler.engine import SchedulerEngine
from opensquilla.scheduler.handlers import make_agent_run_handler
from opensquilla.scheduler.jobs import execute_with_timeout
from opensquilla.scheduler.persistence import JobStore
from opensquilla.scheduler.types import CronJob, SessionTarget
from opensquilla.session.models import AgentTaskStatus
from opensquilla.tools.types import CallerKind, InteractionMode

SESSION = "agent:main:webchat:cron-test"
BROWSER_TOOL = "mcp__desktop-browser__browser_open"
BLOCKED = "Desktop Browser is unavailable to scheduled tasks."


def _cron_job(target=SessionTarget.CURRENT, *, required=False):
    payload = {"kind": "agent_turn", "task": "Check updates", "agent_id": "main"}
    if required:
        payload["requiresDesktopBrowser"] = True
    return CronJob(
        id="test-browser-work",
        name="Check updates",
        handler_key="agent_run",
        session_target=target,
        session_key=SESSION,
        payload=payload,
    )


def _delivery():
    return SimpleNamespace(notify_start=AsyncMock(), deliver=AsyncMock())


@pytest.mark.parametrize("target", [SessionTarget.CURRENT, SessionTarget.ISOLATED])
async def test_declared_requirement_fails_before_model_or_session_setup(target):
    delivery = _delivery()
    runtime_ref = Mock()
    session_ref = Mock()
    handler = make_agent_run_handler(
        delivery, task_runtime_ref=runtime_ref, session_manager_ref=session_ref
    )

    execution = await execute_with_timeout(_cron_job(target, required=True), handler)

    assert execution.success is False
    assert BLOCKED in execution.error
    assert "interactively" in execution.error
    runtime_ref.assert_not_called()
    session_ref.assert_not_called()
    delivery.notify_start.assert_not_awaited()
    delivery.deliver.assert_awaited_once()
    sent = delivery.deliver.await_args.kwargs
    assert sent["success"] is False
    assert sent["result_text"] == execution.error
    if target is SessionTarget.CURRENT:
        assert sent["session_key"] == SESSION


class StubTaskRuntime:
    def __init__(self, event, *, failure=None):
        self.event = event
        self.failure = failure
        self.envelope = None

    async def enqueue(self, envelope, task, *, mode, run_kind, stream_event_sink=None):
        self.envelope = envelope
        self.stream_event_sink = stream_event_sink
        return SimpleNamespace(task_id="cron-runtime-test")

    async def wait(self, task_id, *, timeout):
        if self.stream_event_sink is not None:
            await self.stream_event_sink(self.event)
        return SimpleNamespace(
            status=AgentTaskStatus.FAILED if self.failure else AgentTaskStatus.SUCCEEDED,
            error_message=self.failure,
            details={"terminal_assistant_message_content": "Done (Desktop Browser mentioned)"},
        )


class StubRunner:
    def __init__(self, event):
        self.event = event
        self.context = None

    async def run(self, *, tool_context, **kwargs):
        self.context = tool_context
        yield self.event
        yield DoneEvent(text="Done (Desktop Browser mentioned)")


@pytest.mark.parametrize("engine", ["modern", "legacy"])
@pytest.mark.parametrize("tool_name", [BROWSER_TOOL, "browser", "ordinary_search"])
async def test_undeclared_job_can_complete_using_an_optional_tool_fallback(engine, tool_name):
    event = ToolResultEvent(tool_name=tool_name, is_error=True, result="tool response")
    delivery = _delivery()
    if engine == "modern":
        stub = StubTaskRuntime(event)
        handler = make_agent_run_handler(delivery, task_runtime_ref=lambda: stub)
    else:
        stub = StubRunner(event)
        handler = make_agent_run_handler(delivery, turn_runner_ref=lambda: stub)

    result = await execute_with_timeout(_cron_job(), handler)

    if engine == "modern":
        assert stub.envelope.session_key == SESSION
        context = stub.envelope.tool_context(is_owner=True, host_execute_allowed=True)
    else:
        assert stub.context.session_key == SESSION
        context = stub.context
    assert context.caller_kind is CallerKind.CRON
    assert context.interaction_mode is InteractionMode.UNATTENDED
    assert context.desktop_browser is None
    assert result.success is True
    sent = delivery.deliver.await_args.kwargs
    assert sent["success"] is True
    assert sent["result_text"] == "Done (Desktop Browser mentioned)"


async def test_existing_task_failure_is_not_overwritten_by_browser_guidance():
    runtime = StubTaskRuntime(
        ToolResultEvent(tool_name=BROWSER_TOOL, is_error=True),
        failure="A different task failure",
    )
    handler = make_agent_run_handler(_delivery(), task_runtime_ref=lambda: runtime)

    result = await execute_with_timeout(_cron_job(), handler)

    assert result.success is False
    assert result.error == "A different task failure"

async def test_manual_run_and_history_publish_failed_browser_requirement(tmp_path):
    async with JobStore(str(tmp_path / "cron.db")) as store:
        engine = SchedulerEngine(store, max_jitter_seconds=0)
        runtime_ref = Mock()
        engine.register_handler(
            "agent_run", make_agent_run_handler(_delivery(), task_runtime_ref=runtime_ref),
        )
        ctx = RpcContext(conn_id="test", cron_scheduler=engine)

        created = await _cron_create_contract({
            "name": "Browser check",
            "schedule": {"kind": "cron", "expr": "*/5 * * * *"},
            "payloadKind": "agent_turn",
            "text": "Check updates",
            "requiresDesktopBrowser": True,
            "sessionTarget": "current",
            "targetSessionKey": SESSION,
        }, ctx)
        job_id = created["id"]
        reloaded = await store.get(job_id)
        assert reloaded is not None
        assert reloaded.payload["requiresDesktopBrowser"] is True
        assert reloaded.session_key == SESSION

        run = await _cron_run_contract({"id": job_id}, ctx)
        history = await _cron_runs_contract({"id": job_id}, ctx)

        runtime_ref.assert_not_called()
        assert run["status"] == "accepted"  # the manual execution did run
        assert run["success"] is False
        assert BLOCKED in run["error"]
        assert len(history) == 1
        assert history[0]["status"] == "error"
        assert history[0]["error"] == run["error"]
