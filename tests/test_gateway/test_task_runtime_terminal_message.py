from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Awaitable, Callable, Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from opensquilla.engine import Agent, AgentConfig
from opensquilla.engine.runtime import TurnRunner
from opensquilla.engine.types import AgentState, ErrorEvent, RouterDecisionEvent, StateChangeEvent
from opensquilla.gateway.boot import (
    TaskRuntimeStreamError,
    _emit_task_runtime_stream_events,
    dispatch_task_runtime_turn,
)
from opensquilla.gateway.config import GatewayConfig
from opensquilla.gateway.routing import RouteEnvelope, SourceKind
from opensquilla.gateway.task_runtime import SubagentCompletionEvent, TaskRuntime
from opensquilla.provider import DoneEvent as ProviderDone
from opensquilla.session.models import AgentTaskRecord, AgentTaskStatus
from opensquilla.session.storage import SessionStorage
from opensquilla.silent_reply import (
    SILENT_REPLY_NOT_ALLOWED_CODE,
    SILENT_REPLY_NOT_ALLOWED_MESSAGE,
)
from opensquilla.tools.types import CallerKind, ToolContext


@pytest.fixture(autouse=True)
def isolated_approval_queue(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from opensquilla.application import approval_queue

    # Terminal settlement expires session approvals. Keep that real async path,
    # without timing default database initialization or sharing another test's
    # singleton and event-loop state in these message-contract tests.
    queue = approval_queue.ApprovalQueue(db_path=":memory:")
    monkeypatch.setattr(approval_queue, "_queue", queue)
    try:
        yield
    finally:
        queue.close()


def _make_envelope(
    session_key: str = "agent-1::sess-1",
    *,
    session_id: str | None = None,
    session_epoch: int | None = None,
    metadata: dict[str, Any] | None = None,
    input_provenance: dict[str, Any] | None = None,
) -> RouteEnvelope:
    return RouteEnvelope(
        source_kind=SourceKind.WEB,
        source_name="test",
        agent_id="agent-1",
        session_key=session_key,
        session_id=session_id,
        input_provenance=input_provenance or {"kind": "test"},
        metadata=metadata or {},
        session_epoch=session_epoch,
    )


def _make_storage() -> Any:
    storage = MagicMock()
    task_db: dict[str, AgentTaskRecord] = {}

    async def create(
        record: AgentTaskRecord,
        *,
        expected_session_id: str | None = None,
        expected_session_epoch: int | None = None,
    ) -> None:
        del expected_session_id, expected_session_epoch
        task_db[record.task_id] = record

    async def update(
        task_id: str,
        *,
        expected_session_id: str | None = None,
        expected_session_epoch: int | None = None,
        **kwargs: Any,
    ) -> None:
        del expected_session_id, expected_session_epoch
        rec = task_db.get(task_id)
        if rec is None:
            return
        for key, value in kwargs.items():
            if hasattr(rec, key):
                object.__setattr__(rec, key, value)

    async def get(task_id: str) -> AgentTaskRecord | None:
        return task_db.get(task_id)

    storage.create_agent_task = create
    storage.update_agent_task = update
    storage.get_agent_task = get
    return storage


def _make_runtime(
    turn_handler: Callable[..., Awaitable[Any]],
    *,
    event_emitter: Callable[[str, str, dict[str, Any]], Awaitable[None]] | None = None,
    terminal_listener: Callable[[SubagentCompletionEvent], Awaitable[None]] | None = None,
    storage: Any | None = None,
) -> TaskRuntime:
    return TaskRuntime(
        storage=storage or _make_storage(),
        turn_handler=turn_handler,
        event_emitter=event_emitter,
        terminal_listener=terminal_listener,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("reasoning", "stop_reason", "expected"), [
    (False, "stop", "The model provider returned an empty response."),
    (True, "stop", "The model returned reasoning without a visible answer."),
    (True, "length", "The model used its output budget for reasoning"),
])
async def test_agent_empty_response_keeps_cause_through_task_terminal(
    reasoning: bool, stop_reason: str, expected: str,
) -> None:
    class EmptyProvider:
        provider_name = "synthetic"
        calls = 0

        async def chat(self, messages, tools=None, config=None):
            self.calls += 1
            yield ProviderDone(
                stop_reason=stop_reason, input_tokens=3,
                output_tokens=2 if reasoning else 0,
                reasoning_tokens=2 if reasoning else 0,
                reasoning_content="Synthetic reasoning" if reasoning else None,
            )

    provider = EmptyProvider()
    agent = Agent(provider=provider, config=AgentConfig(
        max_provider_retries=1, retry_base_backoff_ms=0, retry_max_backoff_ms=0,
    ))
    emitted: list[tuple[str, dict[str, Any]]] = []

    async def emitter(_session: str, name: str, payload: dict[str, Any]) -> None:
        emitted.append((name, payload))

    async def handler(run: Any) -> None:
        await _emit_task_runtime_stream_events(
            agent.run_turn("Synthetic request"), run.envelope.session_key, emitter,
            task_id=run.task_id, idle_timeout=1.0, heartbeat_interval=0.0,
        )

    runtime = _make_runtime(handler, event_emitter=emitter)
    handle = await runtime.enqueue(_make_envelope(), "Synthetic request")
    record = await runtime.wait(handle.task_id, timeout=2.0)
    assert provider.calls == 2
    assert record.status == AgentTaskStatus.FAILED
    assert record.details["turn_outcome"]["failure_kind"] == "empty_response"
    for name in ("session.event.error", "task.failed"):
        payload = next(payload for event, payload in emitted if event == name)
        assert payload["turn_outcome"]["failure_kind"] == "empty_response"
        assert payload["terminal_message"].startswith(expected)
        assert payload["code"] == "empty_response"


@pytest.mark.asyncio
@pytest.mark.parametrize("writer_mode", ["absent", "rejected", "raises", "recorded"])
async def test_no_provider_classification_does_not_depend_on_diagnostics(writer_mode: str) -> None:
    class Writer:
        def record_error(self, _record):
            if writer_mode == "raises":
                raise RuntimeError("PRIVATE_DIAGNOSTIC_FAILURE")
            return writer_mode == "recorded"

    runner = TurnRunner(
        provider_selector=None,
        turn_error_writer=None if writer_mode == "absent" else Writer(),
        config=SimpleNamespace(context_window_tokens=100_000),
    )
    emitted: list[tuple[str, dict[str, Any]]] = []

    async def emitter(_session: str, name: str, payload: dict[str, Any]) -> None:
        emitted.append((name, payload))

    async def handler(run: Any) -> None:
        await _emit_task_runtime_stream_events(
            runner.run(
                "Synthetic request", run.envelope.session_key,
                ToolContext(is_owner=True, caller_kind=CallerKind.WEB),
                no_memory_capture=True, input_mode="text",
            ),
            run.envelope.session_key, emitter, task_id=run.task_id,
            idle_timeout=1.0, heartbeat_interval=0.0,
        )

    runtime = _make_runtime(handler, event_emitter=emitter)
    handle = await runtime.enqueue(_make_envelope(), "Synthetic request")
    record = await runtime.wait(handle.task_id, timeout=2.0)

    assert record.status == AgentTaskStatus.FAILED
    assert record.error_class == "no_provider"
    assert record.details["turn_outcome"]["reason"] == "no_provider"
    for name in ("session.event.error", "task.failed"):
        payloads = [payload for event, payload in emitted if event == name]
        assert len(payloads) == 1
        payload = payloads[0]
        assert payload["code"] == "no_provider"
        assert payload["turn_outcome"]["kind"] == "failed"
        assert payload["turn_outcome"]["reason"] == "no_provider"
        assert payload["turn_outcome"]["error_class"] == "no_provider"
        assert bool(payload["turn_outcome"].get("error_id")) == (writer_mode == "recorded")
        assert "PRIVATE_DIAGNOSTIC_FAILURE" not in repr(payload)


@pytest.mark.asyncio
async def test_unclassified_task_error_publishes_facts_without_raw_exception_text() -> None:
    emitted: list[tuple[str, dict[str, Any]]] = []

    async def emitter(_session: str, name: str, payload: dict[str, Any]) -> None:
        emitted.append((name, payload))

    async def handler(_run: Any) -> None:
        raise RuntimeError("PRIVATE_EXCEPTION_DETAIL")

    runtime = _make_runtime(handler, event_emitter=emitter)
    handle = await runtime.enqueue(_make_envelope(), "Synthetic request")
    record = await runtime.wait(handle.task_id, timeout=2.0)

    assert record.error_message == "PRIVATE_EXCEPTION_DETAIL"
    payload = next(payload for name, payload in emitted if name == "task.failed")
    assert payload["code"] == "RuntimeError"
    assert payload["turn_outcome"]["kind"] == "failed"
    assert "PRIVATE_EXCEPTION_DETAIL" not in repr(payload)


@pytest.mark.asyncio
async def test_mark_terminal_emits_additive_terminal_message_for_timeout_payload() -> None:
    emitted: list[tuple[str, str, dict[str, Any]]] = []

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    async def _timeout_handler(_run: Any) -> None:
        raise TimeoutError("Gateway task timeout: Stream idle for more than 60s")

    runtime = _make_runtime(_timeout_handler, event_emitter=_emitter)
    handle = await runtime.enqueue(_make_envelope(), "hello")

    record = await runtime.wait(handle.task_id, timeout=2.0)

    terminal_events = [event for event in emitted if event[1] == "task.timeout"]
    assert len(terminal_events) == 1
    payload = terminal_events[0][2]
    assert payload["task_id"] == handle.task_id
    assert payload["terminal_reason"] == "timeout"
    assert payload["terminal_message"]
    assert "timed out" in payload["terminal_message"].lower()
    assert "Gateway task timeout" not in payload["terminal_message"]
    assert "Stream idle for more than" not in payload["terminal_message"]
    assert record.terminal_reason == "timeout"
    assert record.error_class == "TimeoutError"
    assert record.error_message == "The task timed out before it could finish."
    assert record.details is not None
    assert record.details["turn_outcome"]["kind"] == "interrupted"
    assert record.details["turn_outcome"]["error_class"] == "TimeoutError"
    assert payload["turn_outcome"]["kind"] == "interrupted"
    assert payload["turn_outcome"]["reason"] == "timeout"


@pytest.mark.asyncio
async def test_typed_provider_exception_is_sanitized_in_task_record_and_wire_event() -> None:
    raw_marker = "RAW_PROVIDER_BODY_FROM_STREAM_EXCEPTION"
    emitted: list[tuple[str, str, dict[str, Any]]] = []

    async def _emitter(
        session_key: str,
        event_name: str,
        payload: dict[str, Any],
    ) -> None:
        emitted.append((session_key, event_name, payload))

    async def _provider_failure_handler(_run: Any) -> None:
        raise TaskRuntimeStreamError(
            raw_marker,
            code="PRIVATE_UPSTREAM_CODE",
            terminal_reason="error",
            failure_kind="transport_transient",
            error_id="abcd1234",
        )

    runtime = _make_runtime(_provider_failure_handler, event_emitter=_emitter)
    handle = await runtime.enqueue(_make_envelope(), "hello")

    record = await runtime.wait(handle.task_id, timeout=2.0)

    assert record.status == AgentTaskStatus.FAILED
    assert record.error_class == "provider_transport_transient"
    assert record.error_message == (
        "The connection to the model provider was interrupted. Try again."
    )
    assert raw_marker not in repr(record)
    terminal_event = next(event for event in emitted if event[1] == "task.failed")
    assert raw_marker not in repr(terminal_event)
    assert terminal_event[2]["terminal_message"] == (
        "The connection to the model provider was interrupted. Try again. (ref: abcd1234)"
    )
    assert terminal_event[2]["code"] == "provider_transport_transient"
    assert record.details is not None
    assert record.details["turn_outcome"]["retryable"] is True
    assert record.details["turn_outcome"]["error_id"] == "abcd1234"
    assert terminal_event[2]["turn_outcome"] == record.details["turn_outcome"]


@pytest.mark.asyncio
async def test_human_silent_reply_error_marks_task_failed_without_retry_hint(
    tmp_path: Any,
) -> None:
    emitted: list[tuple[str, str, dict[str, Any]]] = []
    db_path = tmp_path / "silent-reply-task.sqlite"

    async def _emitter(
        session_key: str,
        event_name: str,
        payload: dict[str, Any],
    ) -> None:
        emitted.append((session_key, event_name, payload))

    async def _silent_reply_handler(_run: Any) -> None:
        raise TaskRuntimeStreamError(
            SILENT_REPLY_NOT_ALLOWED_MESSAGE,
            code=SILENT_REPLY_NOT_ALLOWED_CODE,
            terminal_reason="error",
        )

    storage = await SessionStorage.open(str(db_path))
    try:
        runtime = _make_runtime(
            _silent_reply_handler,
            event_emitter=_emitter,
            storage=storage,
        )
        handle = await runtime.enqueue(_make_envelope(), "hello")

        record = await runtime.wait(handle.task_id, timeout=2.0)

        assert record.status == AgentTaskStatus.FAILED
        assert record.error_class == SILENT_REPLY_NOT_ALLOWED_CODE
        assert record.error_message == SILENT_REPLY_NOT_ALLOWED_MESSAGE
        assert record.details is not None
        assert record.details["turn_outcome"]["retryable"] is False
        terminal_event = next(event for event in emitted if event[1] == "task.failed")
        assert terminal_event[2]["terminal_message"] == SILENT_REPLY_NOT_ALLOWED_MESSAGE
        assert "retryable" not in terminal_event[2]
        task_id = handle.task_id
    finally:
        await storage.close()

    restarted = await SessionStorage.open(str(db_path))
    try:
        recovered = await restarted.get_agent_task(task_id)
        assert recovered is not None
        assert recovered.status == AgentTaskStatus.FAILED
        assert recovered.error_class == SILENT_REPLY_NOT_ALLOWED_CODE
        assert recovered.error_message == SILENT_REPLY_NOT_ALLOWED_MESSAGE
        assert recovered.details is not None
        assert recovered.details["turn_outcome"]["retryable"] is False
    finally:
        await restarted.close()


@pytest.mark.asyncio
async def test_usage_barrier_stream_error_emits_typed_retry_and_activity_snapshot() -> None:
    emitted: list[tuple[str, str, dict[str, Any]]] = []

    async def _stream():
        yield RouterDecisionEvent(tier="c1")
        yield StateChangeEvent(from_state=AgentState.IDLE, to_state=AgentState.THINKING)
        yield ErrorEvent(
            message="usage ledger temporarily unavailable; provider request was not sent",
            code="usage_accounting_busy",
            retry_after_ms=125,
            usage_call_index=1,
            no_prior_provider_dispatch=True,
            replay_safe=True,
        )

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    with pytest.raises(TaskRuntimeStreamError) as caught:
        await _emit_task_runtime_stream_events(
            _stream(),
            "agent:main:test",
            _emitter,
            task_id="task-usage-busy",
            user_message_id="user-primary",
            idle_timeout=1.0,
            heartbeat_interval=0.0,
        )

    payload = emitted[-1][2]
    assert emitted[-1][1] == "session.event.error"
    assert payload["code"] == payload["error_class"] == "usage_accounting_busy"
    assert payload["retryable"] is True
    assert payload["retry_after_ms"] == 125
    assert payload["usage_call_index"] == 1
    assert payload["no_prior_provider_dispatch"] is True
    assert payload["request_diagnostics"]["phase"] == "pre_dispatch"
    assert payload["request_diagnostics"]["retries"] == 0
    assert payload["request_diagnostics"] == caught.value.request_diagnostics
    assert payload["replay_safe"] is True
    assert payload["user_message_id"] == "user-primary"
    assert payload["turn_outcome"]["user_message_id"] == "user-primary"
    assert payload["turn_outcome"]["kind"] == "blocked"
    assert payload["turn_outcome"]["retryable"] is True
    snapshot = payload["activity_snapshot"]
    assert snapshot["version"] == 1
    assert snapshot["task_id"] == snapshot["turn_id"] == "task-usage-busy"
    assert [
        (phase["kind"], phase["phase"])
        for phase in snapshot["phases"]
    ] == [("router", "decided"), ("state", "thinking")]
    assert all(phase["at"] > 0 for phase in snapshot["phases"])
    assert "safe to retry" in payload["terminal_message"].lower()
    assert caught.value.retry_after_ms == 125
    assert caught.value.usage_call_index == 1
    assert caught.value.no_prior_provider_dispatch is True
    assert caught.value.replay_safe is True
    assert caught.value.activity_snapshot == payload["activity_snapshot"]


@pytest.mark.asyncio
async def test_usage_barrier_task_failed_matches_rich_terminal_contract() -> None:
    emitted: list[tuple[str, str, dict[str, Any]]] = []
    activity = {
        "version": 1,
        "task_id": "ignored",
        "turn_id": "ignored",
        "phases": [{"kind": "state", "phase": "thinking", "at": 1_000}],
    }

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    async def _handler(_run: Any) -> None:
        raise TaskRuntimeStreamError(
            "usage ledger temporarily unavailable; provider request was not sent",
            code="usage_accounting_busy",
            terminal_reason="error",
            retry_after_ms=125,
            activity_snapshot=activity,
            usage_call_index=1,
            no_prior_provider_dispatch=True,
            replay_safe=True,
        )

    runtime = _make_runtime(_handler, event_emitter=_emitter)
    handle = await runtime.enqueue(
        _make_envelope(),
        "hello",
        persisted_user_message_id="user-primary",
        persisted_user_message_ids=("user-primary", "user-steer"),
    )
    record = await runtime.wait(handle.task_id, timeout=2.0)

    payload = next(event[2] for event in emitted if event[1] == "task.failed")
    assert record.status == AgentTaskStatus.FAILED
    assert record.error_class == "usage_accounting_busy"
    assert record.details is not None
    assert record.details["turn_outcome"]["kind"] == "blocked"
    assert record.details["retry_after_ms"] == 125
    assert record.details["activity_snapshot"]["task_id"] == handle.task_id
    assert payload["code"] == payload["error_class"] == "usage_accounting_busy"
    assert payload["retryable"] is True
    assert payload["retry_after_ms"] == 125
    assert payload["replay_safe"] is True
    assert payload["user_message_id"] == "user-primary"
    assert payload["turn_outcome"]["user_message_id"] == "user-primary"
    assert record.details["turn_outcome"]["user_message_id"] == "user-primary"
    assert payload["turn_outcome"] == record.details["turn_outcome"]
    assert payload["activity_snapshot"] == record.details["activity_snapshot"]
    assert "safe to retry" in payload["terminal_message"].lower()


@pytest.mark.asyncio
async def test_later_usage_barrier_does_not_claim_whole_turn_replay_is_safe() -> None:
    emitted: list[tuple[str, str, dict[str, Any]]] = []

    async def _handler(_run: Any) -> None:
        raise TaskRuntimeStreamError(
            "usage ledger temporarily unavailable; provider request was not sent",
            code="usage_accounting_busy",
            terminal_reason="error",
            retry_after_ms=125,
            usage_call_index=2,
            # Even inconsistent upstream booleans cannot override call-index
            # authority at the terminal boundary.
            no_prior_provider_dispatch=True,
            replay_safe=True,
        )

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    runtime = _make_runtime(_handler, event_emitter=_emitter)
    handle = await runtime.enqueue(_make_envelope(), "hello")
    record = await runtime.wait(handle.task_id, timeout=2.0)

    payload = next(event[2] for event in emitted if event[1] == "task.failed")
    assert record.details is not None
    assert record.details["usage_call_index"] == 2
    assert record.details["no_prior_provider_dispatch"] is False
    assert "request_diagnostics" not in payload
    assert record.details["replay_safe"] is False
    assert payload["turn_outcome"]["retryable"] is True
    assert payload["replay_safe"] is False
    assert "earlier work" in payload["terminal_message"].lower()
    assert "safe to retry" not in payload["terminal_message"].lower()


@pytest.mark.asyncio
async def test_terminal_event_still_emits_when_terminal_persistence_is_locked() -> None:
    emitted: list[tuple[str, str, dict[str, Any]]] = []
    storage = _make_storage()
    base_update = storage.update_agent_task

    async def _locked_terminal_update(task_id: str, **kwargs: Any) -> None:
        if kwargs.get("finished_at") is not None:
            raise sqlite3.OperationalError("database is locked")
        await base_update(task_id, **kwargs)

    storage.update_agent_task = _locked_terminal_update

    async def _failing_handler(_run: Any) -> None:
        raise RuntimeError("boom")

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    runtime = _make_runtime(_failing_handler, event_emitter=_emitter, storage=storage)
    handle = await runtime.enqueue(_make_envelope(), "hello")

    record = await runtime.wait(handle.task_id, timeout=2.0)

    assert record.status == AgentTaskStatus.FAILED
    assert record.terminal_reason == "error"
    terminal_events = [event for event in emitted if event[1] == "task.failed"]
    assert len(terminal_events) == 1
    payload = terminal_events[0][2]
    assert payload["task_id"] == handle.task_id
    assert payload["terminal_reason"] == "error"
    assert "failed" in payload["terminal_message"].lower()


@pytest.mark.asyncio
async def test_usage_barrier_terminal_fallback_keeps_retry_hint_when_persistence_is_locked(
) -> None:
    emitted: list[tuple[str, str, dict[str, Any]]] = []
    storage = _make_storage()
    base_update = storage.update_agent_task

    async def _locked_terminal_update(task_id: str, **kwargs: Any) -> None:
        if kwargs.get("finished_at") is not None:
            raise sqlite3.OperationalError("database is locked")
        await base_update(task_id, **kwargs)

    storage.update_agent_task = _locked_terminal_update

    async def _failing_handler(_run: Any) -> None:
        raise TaskRuntimeStreamError(
            "usage ledger temporarily unavailable; provider request was not sent",
            code="usage_accounting_busy",
            terminal_reason="error",
            retry_after_ms=125,
            usage_call_index=1,
            no_prior_provider_dispatch=True,
            replay_safe=True,
        )

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    runtime = _make_runtime(_failing_handler, event_emitter=_emitter, storage=storage)
    handle = await runtime.enqueue(_make_envelope(), "hello")

    record = await runtime.wait(handle.task_id, timeout=2.0)

    assert record.status == AgentTaskStatus.FAILED
    payload = next(event[2] for event in emitted if event[1] == "task.failed")
    assert payload["code"] == payload["error_class"] == "usage_accounting_busy"
    assert payload["retryable"] is True
    assert payload["retry_after_ms"] == 125
    assert payload["turn_outcome"]["retry_after_ms"] == 125


@pytest.mark.asyncio
async def test_usage_barrier_terminal_compensation_survives_lock_release_and_restart(
    tmp_path: Any,
) -> None:
    db_path = tmp_path / "terminal-compensation.sqlite"
    storage = await SessionStorage.open(str(db_path))
    handler_started = asyncio.Event()
    fail_turn = asyncio.Event()
    lock_released = False
    activity = {
        "version": 1,
        "task_id": "ignored",
        "turn_id": "ignored",
        "phases": [
            {"kind": "router", "phase": "decided", "at": 1_000},
            {"kind": "state", "phase": "thinking", "at": 1_100},
        ],
    }

    async def _failing_handler(_run: Any) -> None:
        handler_started.set()
        await fail_turn.wait()
        raise TaskRuntimeStreamError(
            "usage ledger temporarily unavailable; provider request was not sent",
            code="usage_accounting_busy",
            terminal_reason="error",
            retry_after_ms=125,
            activity_snapshot=activity,
            usage_call_index=1,
            no_prior_provider_dispatch=True,
            replay_safe=True,
        )

    lock_connection = sqlite3.connect(db_path, isolation_level=None)

    async def _emitter(
        _session_key: str,
        event_name: str,
        _payload: dict[str, Any],
    ) -> None:
        nonlocal lock_released
        if event_name == "task.failed" and not lock_released:
            lock_connection.execute("ROLLBACK")
            lock_released = True

    runtime = _make_runtime(_failing_handler, event_emitter=_emitter, storage=storage)
    handle = await runtime.enqueue(_make_envelope(), "hello")
    await asyncio.wait_for(handler_started.wait(), timeout=2.0)
    lock_connection.execute("BEGIN IMMEDIATE")
    fail_turn.set()

    record = await runtime.wait(handle.task_id, timeout=6.0)
    assert lock_released is True
    assert record.status == AgentTaskStatus.FAILED
    assert record.error_class == "usage_accounting_busy"
    assert record.details is not None
    assert record.details["retry_after_ms"] == 125
    assert record.details["turn_outcome"]["retryable"] is True
    assert record.details["activity_snapshot"]["phases"] == activity["phases"]

    await storage.close()
    lock_connection.close()

    restarted = await SessionStorage.open(str(db_path))
    try:
        recovered = await restarted.get_agent_task(handle.task_id)
        assert recovered is not None
        assert recovered.status == AgentTaskStatus.FAILED
        assert recovered.terminal_reason == "error"
        assert recovered.error_class == "usage_accounting_busy"
        assert recovered.details is not None
        assert recovered.details["retry_after_ms"] == 125
        assert recovered.details["turn_outcome"]["retryable"] is True
        assert recovered.details["activity_snapshot"]["phases"] == activity["phases"]
    finally:
        await restarted.close()


@pytest.mark.asyncio
async def test_cancelled_task_persists_cancel_source_details() -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    async def _blocking_handler(_run: Any) -> None:
        started.set()
        await release.wait()

    runtime = _make_runtime(_blocking_handler)
    handle = await runtime.enqueue(_make_envelope(), "hello")
    await asyncio.wait_for(started.wait(), timeout=2.0)

    cancelled = await runtime.cancel(
        task_id=handle.task_id,
        source="webui_escape",
        reason="user_abort",
    )
    record = await runtime.wait(handle.task_id, timeout=2.0)

    assert cancelled == 1
    assert record.status == AgentTaskStatus.CANCELLED
    assert record.terminal_reason == "cancelled"
    assert record.details is not None
    assert record.details["cancellation"] == {
        "source": "webui_escape",
        "reason": "user_abort",
    }
    assert record.details["turn_outcome"]["kind"] == "interrupted"
    assert record.details["turn_outcome"]["reason"] == "cancelled"
    assert record.details["turn_outcome"]["cancellation_source"] == "webui_escape"


@pytest.mark.asyncio
async def test_context_overflow_failure_is_sanitized_in_record_and_subagent_event() -> None:
    raw_error = (
        "Context overflow is in the current turn's recent tool calls or "
        "reasoning tail; history compaction cannot reduce it."
    )
    terminal_events: list[SubagentCompletionEvent] = []

    async def _listener(event: SubagentCompletionEvent) -> None:
        terminal_events.append(event)

    async def _overflow_handler(_run: Any) -> None:
        raise RuntimeError(raw_error)

    runtime = _make_runtime(_overflow_handler, terminal_listener=_listener)
    handle = await runtime.enqueue(
        _make_envelope(
            session_key="agent:worker:subagent:overflow",
            session_id="child-owner-a",
            session_epoch=3,
            metadata={
                "parent_session_key": "agent:main:webchat:parent",
                "parent_task_id": "parent-task",
                "parent_session_id": "parent-owner-a",
                "parent_session_epoch": 5,
            },
        ),
        "summarize a very large result",
        run_kind="subagent",
    )

    record = await runtime.wait(handle.task_id, timeout=2.0)

    assert record.status == AgentTaskStatus.FAILED
    assert record.error_class == "provider_request_too_large"
    assert record.error_message is not None
    assert "too large" in record.error_message.lower()
    assert raw_error not in record.error_message
    assert "history compaction cannot reduce it" not in record.error_message
    assert record.details is not None
    assert record.details["turn_outcome"]["kind"] == "budgetLimited"
    assert record.details["turn_outcome"]["reason"] == "provider_request_too_large"
    assert terminal_events
    event = terminal_events[-1]
    assert (event.child_session_id, event.child_session_epoch) == (
        "child-owner-a",
        3,
    )
    assert (event.parent_session_id, event.parent_session_epoch) == (
        "parent-owner-a",
        5,
    )
    event_payload = event.to_payload()
    assert "child_session_id" not in event_payload
    assert "child_session_epoch" not in event_payload
    assert "parent_session_id" not in event_payload
    assert "parent_session_epoch" not in event_payload
    assert event_payload["error_class"] == "provider_request_too_large"
    assert "too large" in event_payload["error_message"].lower()
    assert raw_error not in event_payload["error_message"]


@pytest.mark.asyncio
async def test_successful_parent_task_persists_subagent_group_outcome_details() -> None:
    outcome = {
        "total": 2,
        "succeeded": 1,
        "failed": 1,
        "timeout": 0,
        "cancelled": 0,
        "abandoned": 0,
        "non_success": 1,
        "failed_children": [
            {
                "child_session_key": "agent:worker:subagent:failed",
                "task_id": "task-failed",
                "status": "failed",
                "terminal_reason": "tool_error",
                "error_class": "RuntimeError",
                "error_message": "boom",
            }
        ],
    }

    async def _success_handler(run: Any) -> None:
        assert run.input_provenance["subagent_group_outcome"] == outcome

    runtime = _make_runtime(_success_handler)
    handle = await runtime.enqueue(
        _make_envelope(
            input_provenance={
                "kind": "internal_system",
                "source_tool": "subagent_completion",
                "runtime_partial_failure_disclosure_required": True,
                "subagent_group_outcome": outcome,
            },
            metadata={"existing": "metadata"},
        ),
        "synthesize",
    )

    record = await runtime.wait(handle.task_id, timeout=2.0)

    assert record.status == AgentTaskStatus.SUCCEEDED
    assert record.details is not None
    assert record.details["source_name"] == "test"
    assert record.details["metadata"] == {"existing": "metadata"}
    assert record.details["input_provenance"]["source_tool"] == "subagent_completion"
    assert record.details["subagent_group_outcome"] == outcome
    assert record.details["turn_outcome"]["kind"] == "completed"




def test_subagent_completion_payload_adds_terminal_message_for_non_success() -> None:
    event = SubagentCompletionEvent(
        parent_session_key="agent:main:parent",
        child_session_key="agent:worker:child",
        task_id="task-child",
        status=AgentTaskStatus.FAILED,
        terminal_reason="error",
        error_class="RuntimeError",
        error_message="boom",
    )

    payload = event.to_payload()

    assert payload["terminal_reason"] == "error"
    assert payload["error_class"] == "RuntimeError"
    assert payload["error_message"] == "boom"
    assert payload["terminal_message"]
    assert "failed" in payload["terminal_message"].lower()


def test_subagent_completion_payload_keeps_success_payload_unchanged() -> None:
    event = SubagentCompletionEvent(
        parent_session_key="agent:main:parent",
        child_session_key="agent:worker:child",
        task_id="task-child",
        status=AgentTaskStatus.SUCCEEDED,
        terminal_reason="completed",
    )

    assert "terminal_message" not in event.to_payload()


@pytest.mark.asyncio
async def test_task_runtime_stream_error_emits_sanitized_terminal_message() -> None:
    emitted: list[tuple[str, str, dict[str, Any]]] = []

    async def _stream():
        yield ErrorEvent(
            message="Iteration 1 exceeded iteration_timeout",
            code="iteration_timeout",
        )

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    with pytest.raises(RuntimeError, match="The task timed out before it could finish"):
        await _emit_task_runtime_stream_events(
            _stream(),
            "agent:main:test",
            _emitter,
            stream_event_sink=None,
            idle_timeout=1.0,
            heartbeat_interval=0.0,
        )

    assert emitted == [
        (
            "agent:main:test",
            "session.event.error",
            {
                "message": "The task timed out before it could finish.",
                "code": "iteration_timeout",
                # Additive wire field: durable turn_errors reference id
                # (empty when no record was written for this error).
                "error_id": "",
                # Answer replacement remains on the same assistant message.
                "generation_epoch": 0,
                "terminal_message": "The task timed out before it could finish.",
                "terminal_reason": "timeout",
                "error_message": "The task timed out before it could finish.",
                "turn_outcome": {
                    "kind": "interrupted",
                    "reason": "iteration_timeout",
                    "error_class": "iteration_timeout",
                    "error_message": "The task timed out before it could finish.",
                    "retryable": True,
                },
            },
        )
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_kind", [None, "empty_response"])
@pytest.mark.parametrize("budget", ["configured", "available"])
async def test_task_runtime_stream_reasoning_budget_error_emits_actionable_terminal_message(
    failure_kind: str | None, budget: str,
) -> None:
    emitted: list[tuple[str, str, dict[str, Any]]] = []
    engine_message = (
        f"The provider used the {budget} output budget for reasoning without returning a "
        "visible answer. Increase llm.max_tokens or choose another model or provider."
    )

    async def _stream():
        yield ErrorEvent(message=engine_message, code="empty_response", failure_kind=failure_kind)

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    with pytest.raises(TaskRuntimeStreamError) as exc_info:
        await _emit_task_runtime_stream_events(
            _stream(),
            "agent:main:test",
            _emitter,
            stream_event_sink=None,
            idle_timeout=1.0,
            heartbeat_interval=0.0,
        )

    assert exc_info.value.code == "empty_response"
    payload = emitted[-1][2]
    assert payload["code"] == "empty_response"
    assert payload["message"] == (
        "The model used its output budget for reasoning without returning a visible answer. "
        "Increase llm.max_tokens or choose another model or provider."
    )
    assert payload["terminal_message"] == payload["message"]
    assert payload["error_message"] == engine_message


@pytest.mark.asyncio
async def test_task_runtime_stream_error_terminal_message_carries_error_ref() -> None:
    # Additive: when the turn loop stamped an error_id, the stream emitter
    # suffixes the user-facing text with the durable turn_errors reference.
    # An empty error_id (test above) must leave the text untouched.
    emitted: list[tuple[str, str, dict[str, Any]]] = []

    async def _stream():
        yield ErrorEvent(message="Agent error", code="agent_error", error_id="abcd1234")

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    with pytest.raises(TaskRuntimeStreamError) as raised:
        await _emit_task_runtime_stream_events(
            _stream(),
            "agent:main:test",
            _emitter,
            stream_event_sink=None,
            idle_timeout=1.0,
            heartbeat_interval=0.0,
        )

    payload = emitted[-1][2]
    assert raised.value.error_id == "abcd1234"
    assert payload["turn_outcome"]["error_id"] == "abcd1234"
    assert payload["error_id"] == "abcd1234"
    assert payload["message"].endswith("(ref: abcd1234)")
    assert payload["terminal_message"].endswith("(ref: abcd1234)")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code", ["timeout", "llm_timeout", "iteration_timeout", "stream_idle_timeout"]
)
async def test_timeout_translation_keeps_priority_over_preserved_provider_kind(code: str) -> None:
    emitted: list[dict[str, Any]] = []

    async def stream():
        yield ErrorEvent(
            message="synthetic provider timeout", code=code,
            failure_kind="transport_transient", error_id="abcd1234",
        )

    async def emitter(_session: str, _event: str, payload: dict[str, Any]) -> None:
        emitted.append(payload)

    with pytest.raises(TaskRuntimeStreamError) as raised:
        await _emit_task_runtime_stream_events(
            stream(), "agent:main:test", emitter,
            stream_event_sink=None, idle_timeout=1.0, heartbeat_interval=0.0,
        )
    assert raised.value.code == code
    assert raised.value.terminal_reason == "timeout"
    assert emitted[0]["message"] == "The task timed out before it could finish. (ref: abcd1234)"
    assert emitted[0]["turn_outcome"]["failure_kind"] == "transport_transient"


@pytest.mark.asyncio
async def test_task_runtime_stream_error_keeps_failure_kind_internal() -> None:
    emitted: list[tuple[str, str, dict[str, Any]]] = []

    async def _stream():
        yield ErrorEvent(
            message="Provider quota exhausted",
            code="usage_limit_reached",
            failure_kind="insufficient_credits",
        )

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    with pytest.raises(TaskRuntimeStreamError) as exc_info:
        await _emit_task_runtime_stream_events(
            _stream(),
            "agent:main:test",
            _emitter,
            stream_event_sink=None,
            idle_timeout=1.0,
            heartbeat_interval=0.0,
        )

    assert exc_info.value.failure_kind == "insufficient_credits"
    assert "failure_kind" not in emitted[-1][2]
    assert emitted[-1][2]["turn_outcome"]["failure_kind"] == "insufficient_credits"


@pytest.mark.asyncio
async def test_task_runtime_transient_provider_error_is_retryable_on_wire() -> None:
    emitted: list[tuple[str, str, dict[str, Any]]] = []

    async def _stream():
        yield ErrorEvent(
            message="Synthetic rate limit",
            code="PRIVATE_PROVIDER_CODE_BODY",
            failure_kind="rate_limited",
        )

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    with pytest.raises(TaskRuntimeStreamError):
        await _emit_task_runtime_stream_events(
            _stream(),
            "agent:main:test",
            _emitter,
            stream_event_sink=None,
            idle_timeout=1.0,
            heartbeat_interval=0.0,
        )

    assert emitted[-1][2]["turn_outcome"] == {
        "kind": "failed",
        "reason": "provider_rate_limited",
        "error_class": "provider_rate_limited",
        "error_message": "The model provider is rate-limiting requests. Try again later.",
        "failure_kind": "rate_limited",
        "retryable": True,
    }
    assert "Synthetic rate limit" not in repr(emitted[-1][2])
    assert "PRIVATE_PROVIDER_CODE_BODY" not in repr(emitted[-1][2])


@pytest.mark.asyncio
async def test_task_runtime_error_is_sanitized_before_internal_stream_sink() -> None:
    raw_marker = "RAW_PROVIDER_BODY_FOR_STREAM_SINK"
    emitted: list[tuple[str, str, dict[str, Any]]] = []
    sunk: list[Any] = []

    async def _stream():
        yield ErrorEvent(
            message=raw_marker,
            code="PRIVATE_PROVIDER_CODE_BODY",
            failure_kind="transport_transient",
        )

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    async def _sink(event: Any) -> None:
        sunk.append(event)

    with pytest.raises(TaskRuntimeStreamError):
        await _emit_task_runtime_stream_events(
            _stream(),
            "agent:main:test",
            _emitter,
            stream_event_sink=_sink,
            idle_timeout=1.0,
            heartbeat_interval=0.0,
        )

    assert len(sunk) == 1
    assert sunk[0]["kind"] == "error"
    assert sunk[0]["code"] == "provider_transport_transient"
    assert raw_marker not in repr(sunk)
    assert "PRIVATE_PROVIDER_CODE_BODY" not in repr(sunk)


@pytest.mark.asyncio
async def test_task_runtime_stream_output_truncation_is_terminal_state() -> None:
    emitted: list[tuple[str, str, dict[str, Any]]] = []

    async def _stream():
        yield ErrorEvent(
            message="Provider output limit reached before completion",
            code="provider_output_truncated",
        )

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    with pytest.raises(TaskRuntimeStreamError) as exc_info:
        await _emit_task_runtime_stream_events(
            _stream(),
            "agent:main:test",
            _emitter,
            stream_event_sink=None,
            idle_timeout=1.0,
            heartbeat_interval=0.0,
        )

    assert exc_info.value.code == "provider_output_truncated"
    assert exc_info.value.terminal_reason == "output_truncated"
    payload = emitted[-1][2]
    assert payload["code"] == "provider_output_truncated"
    assert payload["terminal_reason"] == "output_truncated"
    assert "output limit" in payload["terminal_message"].lower()
    assert payload["error_message"] == (
        "The provider stopped because the output limit was reached before the task finished."
    )
    assert "Provider output limit reached before completion" not in payload["error_message"]


@pytest.mark.asyncio
async def test_task_runtime_stream_repetition_is_stable_failed_terminal() -> None:
    emitted: list[tuple[str, str, dict[str, Any]]] = []

    async def _stream():
        yield ErrorEvent(
            message="The model began repeating the same output.",
            code="model_repetition_loop_detected",
        )

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    with pytest.raises(TaskRuntimeStreamError) as exc_info:
        await _emit_task_runtime_stream_events(
            _stream(),
            "agent:main:test",
            _emitter,
            stream_event_sink=None,
            idle_timeout=1.0,
            heartbeat_interval=0.0,
        )

    assert exc_info.value.code == "model_repetition_loop_detected"
    assert exc_info.value.terminal_reason == "model_repetition_loop_detected"
    payload = emitted[-1][2]
    assert payload["code"] == "model_repetition_loop_detected"
    assert payload["terminal_reason"] == "model_repetition_loop_detected"
    assert "repeating" in payload["terminal_message"].lower()


@pytest.mark.asyncio
async def test_task_runtime_records_repetition_as_failed_not_succeeded() -> None:
    async def _repetition_handler(_run: Any) -> None:
        raise TaskRuntimeStreamError(
            "The model began repeating the same output.",
            code="model_repetition_loop_detected",
            terminal_reason="model_repetition_loop_detected",
        )

    runtime = _make_runtime(_repetition_handler)
    handle = await runtime.enqueue(_make_envelope(), "read a file")

    record = await runtime.wait(handle.task_id, timeout=2.0)

    assert record.status == AgentTaskStatus.FAILED
    assert record.terminal_reason == "model_repetition_loop_detected"
    assert record.error_class == "model_repetition_loop_detected"
    assert "repeating" in str(record.error_message).lower()
    assert record.details["turn_outcome"] == {
        "kind": "failed",
        "reason": "model_repetition_loop_detected",
        "error_class": "model_repetition_loop_detected",
        "error_message": "The model began repeating the same output.",
        "retryable": False,
    }


@pytest.mark.asyncio
async def test_task_runtime_records_output_truncation_as_failed_not_succeeded() -> None:
    async def _truncated_handler(_run: Any) -> None:
        raise TaskRuntimeStreamError(
            "Provider output limit reached before completion",
            code="provider_output_truncated",
            terminal_reason="output_truncated",
        )

    runtime = _make_runtime(_truncated_handler)
    handle = await runtime.enqueue(_make_envelope(), "make a deck")

    record = await runtime.wait(handle.task_id, timeout=2.0)

    assert record.status == AgentTaskStatus.FAILED
    assert record.terminal_reason == "output_truncated"
    assert record.error_class == "provider_output_truncated"
    assert record.error_message == (
        "The provider stopped because the output limit was reached before the task finished."
    )
    assert "Provider output limit reached before completion" not in record.error_message


@pytest.mark.asyncio
async def test_task_runtime_records_stream_timeout_reason_as_timeout() -> None:
    async def _timeout_handler(_run: Any) -> None:
        raise TaskRuntimeStreamError(
            "Iteration 1 exceeded iteration_timeout",
            code="iteration_timeout",
            terminal_reason="timeout",
        )

    runtime = _make_runtime(_timeout_handler)
    handle = await runtime.enqueue(_make_envelope(), "hello")

    record = await runtime.wait(handle.task_id, timeout=2.0)

    assert record.status == AgentTaskStatus.TIMEOUT
    assert record.terminal_reason == "timeout"
    assert record.error_class == "iteration_timeout"
    assert record.error_message == "The task timed out before it could finish."


@pytest.mark.asyncio
async def test_task_runtime_stream_context_overflow_hides_raw_agent_error() -> None:
    raw_error = (
        "Context overflow is in the current turn's recent tool calls or "
        "reasoning tail; history compaction cannot reduce it."
    )
    emitted: list[tuple[str, str, dict[str, Any]]] = []

    async def _stream():
        yield ErrorEvent(message=raw_error, code="current_turn_context_exhausted")

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    with pytest.raises(TaskRuntimeStreamError) as exc_info:
        await _emit_task_runtime_stream_events(
            _stream(),
            "agent:main:test",
            _emitter,
            stream_event_sink=None,
            idle_timeout=1.0,
            heartbeat_interval=0.0,
        )

    assert exc_info.value.code == "provider_request_too_large"
    assert raw_error not in str(exc_info.value)
    assert "current_turn_context_exhausted" not in str(exc_info.value)
    payload = emitted[-1][2]
    assert payload["code"] == "provider_request_too_large"
    assert "too large" in payload["message"].lower()
    assert "too large" in payload["error_message"].lower()
    assert raw_error not in payload["error_message"]
    assert "current_turn_context_exhausted" not in payload["error_message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("error_code", [
    "provider_request_budget_exhausted",
    "provider_request_too_large",
    "current_turn_context_exhausted",
])
async def test_task_runtime_preserves_accepted_inputs_on_provider_budget_error(
    error_code: str,
) -> None:
    emitted: list[tuple[str, str, dict[str, Any]]] = []

    receipts: list[bool] = []

    class RecordingSessionManager:
        def __init__(self) -> None:
            self.messages = {
                "msg-1": "first input", "msg-2": "second input", "msg-3": "third input",
            }

        async def get_session(self, session_key: str) -> Any:  # noqa: ARG002
            return None

        async def remove_message(self, session_key: str, message_id: str) -> bool:  # noqa: ARG002
            return self.messages.pop(message_id, None) is not None

    class ProviderBudgetErrorRunner:
        async def run(self, message: str, session_key: str, **kwargs: Any):  # noqa: ARG002
            yield ErrorEvent(message="Context cannot fit the provider request", code=error_code)

    async def _emitter(session_key: str, event_name: str, payload: dict[str, Any]) -> None:
        emitted.append((session_key, event_name, payload))

    manager = RecordingSessionManager()
    runner = ProviderBudgetErrorRunner()
    run = SimpleNamespace(
        agent_id="main",
        task_id="task-1",
        session_key="agent:main:test",
        message="large paste",
        envelope=_make_envelope("agent:main:test"),
        attachments=[],
        input_provenance={},
        run_kind="interactive",
        no_memory_capture=False,
        ingress_pipeline_steps=[],
        semantic_message=None,
        persisted_user_message_id="msg-1",
        persisted_user_message_ids=("msg-1", "msg-2", "msg-3"),
        stream_event_sink=None,
        finalizer_receipt_sink=lambda: receipts.append(True),
    )

    with pytest.raises(TaskRuntimeStreamError) as exc_info:
        await dispatch_task_runtime_turn(
            run,
            config=GatewayConfig(
                agent_stream_heartbeat_interval_seconds=0.0,
                agent_stream_idle_timeout_seconds=1.0,
            ),
            session_manager=manager,
            turn_runner=runner,
            event_emitter=_emitter,
        )

    assert exc_info.value.code == "provider_request_too_large"
    assert manager.messages == {
        "msg-1": "first input", "msg-2": "second input", "msg-3": "third input",
    }
    assert receipts == []
    assert [name for _, name, _ in emitted] == ["session.event.error"]
    payload = emitted[0][2]
    assert payload["code"] == "provider_request_too_large"
    assert "too large" in payload["terminal_message"]
    assert "automatic context compaction" in payload["terminal_message"]
    assert "send less text" not in payload["terminal_message"]
    assert "failed before" not in payload["terminal_message"]


@pytest.mark.parametrize("http_status", [429, 503, None, "429", True, 200, 700])
async def test_http_status_survives_stream_and_durable_task_without_inference(http_status):
    emitted = []

    async def emitter(_session, name, payload):
        emitted.append((name, payload))

    async def stream():
        yield ErrorEvent(message="PRIVATE_PROVIDER_BODY", code="429",
                         failure_kind="rate_limited", http_status=http_status)

    async def handler(run):
        await _emit_task_runtime_stream_events(
            stream(), run.envelope.session_key, emitter, task_id=run.task_id,
            idle_timeout=1.0, heartbeat_interval=0.0,
        )

    runtime = _make_runtime(handler, event_emitter=emitter)
    handle = await runtime.enqueue(_make_envelope(), "synthetic request")
    record = await runtime.wait(handle.task_id, timeout=2.0)
    expected = http_status if type(http_status) is int and 400 <= http_status <= 599 else None
    assert record.details["turn_outcome"].get("http_status") == expected
    for name in ("session.event.error", "task.failed"):
        payload = next(payload for event, payload in emitted if event == name)
        assert payload.get("http_status") == expected
        assert payload["turn_outcome"].get("http_status") == expected
        assert "PRIVATE_PROVIDER_BODY" not in repr(payload)
    assert "PRIVATE_PROVIDER_BODY" not in repr(record.details)
