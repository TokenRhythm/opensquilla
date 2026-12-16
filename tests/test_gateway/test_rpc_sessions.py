"""Tests for sessions domain RPC handlers."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import ANY, AsyncMock

import pytest
from starlette.websockets import WebSocketState

import opensquilla.engine.cache_break_monitor as cache_break_monitor
import opensquilla.gateway.adapters.session_maintenance as session_maintenance_adapter
from opensquilla.agents.registry import AgentRegistry
from opensquilla.agents.scope import default_workspace_dir
from opensquilla.attachment_refs import transcript_material_path
from opensquilla.contracts.gateway_transport import (
    ANSWER_GENERATION_RESET_CAPABILITY,
    TURN_COMMITTED_CAPABILITY,
    TURN_COMMITTED_EVENT,
)
from opensquilla.engine.types import AnswerGenerationResetEvent, DoneEvent, ErrorEvent
from opensquilla.gateway import rpc_chat, rpc_sessions
from opensquilla.gateway.agent_tasks import get_agent_task_registry
from opensquilla.gateway.attachment_ingest import (
    MAX_STAGED_PDF_BYTES,
    MAX_TOTAL_ATTACHMENT_BYTES,
)
from opensquilla.gateway.auth import Principal
from opensquilla.gateway.config import AgentEntryConfig, GatewayConfig, LlmProviderProfile
from opensquilla.gateway.guest_rpc_policy import guest_owned_session_key
from opensquilla.gateway.input_normalization import LARGE_PASTE_CHARS, estimate_text_tokens
from opensquilla.gateway.routing import tool_context_from_envelope
from opensquilla.gateway.rpc import RpcContext, RpcHandlerError, get_dispatcher
from opensquilla.gateway.rpc_sessions import _normalize_terminal_event_payload
from opensquilla.gateway.scopes import METHOD_SCOPES, READ_SCOPE, WRITE_SCOPE
from opensquilla.gateway.session_lifecycle import SessionTaskSnapshot
from opensquilla.gateway.session_streams import (
    BufferedSessionEvent,
    LiveTurnSnapshot,
    SessionStreamRegistry,
    get_session_streams,
)
from opensquilla.gateway.turn_ingress import request_fingerprint
from opensquilla.gateway.uploads import set_upload_store
from opensquilla.gateway.websocket import SubscriptionManager, WsConnection, get_registry
from opensquilla.project_workspaces import ProjectWorkspaceStateError, project_path_key
from opensquilla.provider.protocol import provider_connection_config
from opensquilla.provider.selector import ModelSelector, ProviderConfig, SelectorConfig
from opensquilla.run_mode import RunMode
from opensquilla.sandbox.capability_service import CapabilityReport
from opensquilla.sandbox.guest_profile import (
    GuestProfileBoundaryError,
    cleanup_guest_profile_root,
)
from opensquilla.sandbox.run_context import RUN_CONTEXT_ORIGIN_KEY
from opensquilla.session import storage as session_storage
from opensquilla.session.compaction import CompactionConfig
from opensquilla.session.goals import (
    GoalCommandRequest,
    StartGoalMutation,
    goal_snapshot,
    new_goal,
)
from opensquilla.session.models import (
    AgentTaskRecord,
    AgentTaskStatus,
    SessionNode,
    TranscriptEntry,
)
from opensquilla.session.storage import SessionStorage
from opensquilla.tools.visibility import guest_safe_tool_allowlist
from tests.helpers.image_bytes import image_bytes

_DEFAULT_PRINCIPAL = Principal(
    role="operator", scopes=frozenset(["operator.admin"]), is_owner=True, authenticated=True
)


def test_sessions_messages_hydrate_scope_contract() -> None:
    assert METHOD_SCOPES["sessions.messages.hydrate"] == READ_SCOPE


def test_sessions_steer_v2_scope_contract() -> None:
    assert METHOD_SCOPES["sessions.steer.v2"] == WRITE_SCOPE


def test_sessions_pending_inputs_steer_scope_contract() -> None:
    assert METHOD_SCOPES["sessions.pending_inputs.steer"] == WRITE_SCOPE


@dataclass
class FakeSession:
    session_key: str = "agent:main:abc123"
    session_id: str = "abc123"
    status: str = "running"
    agent_id: str = "main"
    created_at: int = 1000
    updated_at: int = 2000
    display_name: str | None = None
    derived_title: str | None = None
    channel: str | None = None
    chat_type: str = "unknown"
    group_id: str | None = None
    subject: str | None = None
    last_channel: str | None = None
    last_to: str | None = None
    last_account_id: str | None = None
    last_thread_id: str | None = None
    delivery_context: dict | None = None
    parent_session_key: str | None = None
    spawned_by: str | None = None
    origin: dict | None = None
    model: str | None = None
    model_provider: str | None = None
    provider_override: str | None = None
    model_override: str | None = None
    auth_profile_override: str | None = None
    auth_profile_override_source: str | None = None
    epoch: int = 0
    workspace_id: str | None = None
    execution_workspace: dict[str, Any] | None = None


@pytest.mark.parametrize(
    ("reason", "expected_code"),
    [
        ("not_found", "WORKSPACE_NOT_FOUND"),
        ("removed", "WORKSPACE_NOT_FOUND"),
        ("untrusted", "WORKSPACE_NOT_FOUND"),
        ("unavailable", "WORKSPACE_UNAVAILABLE"),
        ("canonical_changed", "WORKSPACE_UNAVAILABLE"),
        ("guard_required", "WORKSPACE_UNAVAILABLE"),
        ("binding_changed", "WORKSPACE_UNAVAILABLE"),
    ],
)
def test_project_workspace_error_mapping_is_stable(
    reason: str,
    expected_code: str,
) -> None:
    from opensquilla.gateway.project_workspace_runtime import (
        map_project_workspace_error,
    )

    mapped = map_project_workspace_error(
        ProjectWorkspaceStateError(reason),  # type: ignore[arg-type]
        owner=True,
    )

    assert mapped.code == expected_code
    assert mapped.details == {"reason": reason}


def test_project_workspace_error_mapping_does_not_leak_path_to_non_owner() -> None:
    from opensquilla.gateway.project_workspace_runtime import (
        map_project_workspace_error,
    )

    secret_path = "/private/owner/project"
    low_level = "permission denied while opening inode 42"
    source = OSError(f"{low_level}: {secret_path}")
    error = ProjectWorkspaceStateError("unavailable")
    error.__cause__ = source

    mapped = map_project_workspace_error(error, owner=False)
    rendered = f"{mapped.message} {mapped.details}"

    assert secret_path not in rendered
    assert low_level not in rendered
    assert mapped.details == {"reason": "unavailable"}


@pytest.mark.asyncio
async def test_project_workspace_snapshot_retains_missing_binding_id() -> None:
    from opensquilla.gateway.project_workspace_runtime import (
        project_workspace_snapshot,
    )

    class MissingStorage:
        async def get_project_workspace(self, workspace_id: str) -> None:
            return None

    snapshot = await project_workspace_snapshot(
        MissingStorage(),  # type: ignore[arg-type]
        FakeSession(workspace_id="missing-project"),
    )

    assert snapshot == {
        "id": "missing-project",
        "name": None,
        "path": None,
        "available": False,
        "removed": False,
        "availabilityReason": "not_found",
    }


@pytest.mark.asyncio
async def test_project_workspace_snapshot_retains_removed_name_and_path() -> None:
    from opensquilla.gateway.project_workspace_runtime import (
        project_workspace_snapshot,
    )

    removed = SimpleNamespace(
        workspace_id="removed-project",
        display_name="Removed project",
        path="/retained/project/path",
        removed_at=123,
        trusted_at=1,
    )

    class RemovedStorage:
        async def get_project_workspace(self, workspace_id: str) -> Any:
            return removed

    snapshot = await project_workspace_snapshot(
        RemovedStorage(),  # type: ignore[arg-type]
        FakeSession(workspace_id=removed.workspace_id),
    )

    assert snapshot == {
        "id": removed.workspace_id,
        "name": removed.display_name,
        "path": removed.path,
        "available": False,
        "removed": True,
        "availabilityReason": "removed",
    }


class FakeStorage:
    def __init__(self, sessions: list[FakeSession] | None = None):
        self._sessions = {s.session_key: s for s in (sessions or [])}
        self._transcripts: dict[str, list] = {}
        self._agent_tasks: dict[str, list[SimpleNamespace]] = {}
        self.memory_durable_receipts: list[Any] = []
        self.list_agent_tasks_calls: list[str | None] = []
        self.list_agent_tasks_for_sessions_calls: list[tuple[str, ...]] = []
        self.last_transcript_content_batch_calls: list[tuple[tuple[str, ...], int]] = []

    async def list_sessions(self, limit: int | None = None) -> list[FakeSession]:
        result = list(self._sessions.values())
        if limit:
            result = result[:limit]
        return result

    async def count_sessions(self, guest_owner_id: str | None = None) -> int:
        if guest_owner_id is not None:
            prefix = f"agent:main:webchat:guest:{guest_owner_id}:"
            return sum(key.startswith(prefix) for key in self._sessions)
        return len(self._sessions)

    async def get_session(self, key: str) -> FakeSession | None:
        return self._sessions.get(key)

    async def delete_session(self, key: str) -> None:
        if key not in self._sessions:
            raise KeyError(f"Session not found: {key}")
        del self._sessions[key]

    async def delete_transcript(self, session_id: str) -> None:
        self._transcripts.pop(session_id, None)

    async def increment_epoch(self, key: str) -> int:
        session = self._sessions[key]
        session.epoch += 1
        return session.epoch

    async def get_transcript(
        self, session_id: str, limit: int | None = None, offset: int = 0
    ) -> list[Any]:
        rows = list(self._transcripts.get(session_id, []))
        if offset:
            rows = rows[offset:]
        if limit is not None:
            rows = rows[:limit]
        return rows

    async def list_last_transcript_content_batch(
        self,
        session_ids: list[str],
        *,
        max_chars: int = 120,
    ) -> dict[str, str]:
        self.last_transcript_content_batch_calls.append((tuple(session_ids), max_chars))
        result: dict[str, str] = {session_id: "" for session_id in session_ids}
        for session_id in session_ids:
            for entry in reversed(self._transcripts.get(session_id, [])):
                if (
                    getattr(entry, "role", None) in ("user", "assistant")
                    and getattr(entry, "content", None)
                ):
                    result[session_id] = str(entry.content)[:max_chars]
                    break
        return result

    async def list_user_transcript_content_batch(
        self,
        session_ids: list[str],
        *,
        limit_per_session: int = 3,
    ) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        for session_id in session_ids:
            values = [
                str(getattr(row, "content", "") or "")
                for row in self._transcripts.get(session_id, [])
                if str(getattr(row, "role", "") or "").lower() == "user"
                and getattr(row, "content", None)
            ]
            result[session_id] = values[:limit_per_session]
        return result

    async def list_agent_tasks(
        self,
        session_key: str | None = None,
        status: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[SimpleNamespace]:
        self.list_agent_tasks_calls.append(session_key)
        if session_key is None:
            rows = [row for values in self._agent_tasks.values() for row in values]
        else:
            rows = list(self._agent_tasks.get(session_key, []))
        if status is not None:
            rows = [row for row in rows if getattr(row, "status", None) == status]
        return rows[offset : offset + limit]

    async def list_agent_tasks_for_sessions(
        self,
        session_keys: list[str],
        limit_per_session: int = 100,
    ) -> dict[str, list[SimpleNamespace]]:
        self.list_agent_tasks_for_sessions_calls.append(tuple(session_keys))
        return {
            key: list(self._agent_tasks.get(key, []))[:limit_per_session] for key in session_keys
        }

    async def list_memory_durable_receipts(
        self,
        session_key: str | None = None,
        session_id: str | None = None,
        scope: str | None = None,
        status: str | None = None,
        coverage_turn_id: str | None = None,
        coverage_hash: str | None = None,
        coverage_entry_count: int | None = None,
        idempotency_key: str | None = None,
        limit: int = 100,
    ) -> list[Any]:
        rows = list(self.memory_durable_receipts)
        if session_key is not None:
            rows = [row for row in rows if getattr(row, "session_key", None) == session_key]
        if session_id is not None:
            rows = [row for row in rows if getattr(row, "session_id", None) == session_id]
        if scope is not None:
            rows = [row for row in rows if getattr(row, "scope", None) == scope]
        if status is not None:
            rows = [row for row in rows if getattr(row, "status", None) == status]
        if coverage_turn_id is not None:
            rows = [
                row for row in rows if getattr(row, "coverage_turn_id", None) == coverage_turn_id
            ]
        if coverage_hash is not None:
            rows = [row for row in rows if getattr(row, "coverage_hash", None) == coverage_hash]
        if coverage_entry_count is not None:
            rows = [
                row
                for row in rows
                if getattr(row, "coverage_entry_count", None) == coverage_entry_count
            ]
        if idempotency_key is not None:
            rows = [row for row in rows if getattr(row, "idempotency_key", None) == idempotency_key]
        return rows[:limit]


class FakeSessionManager:
    def __init__(self, sessions: list[FakeSession] | None = None):
        self._storage = FakeStorage(sessions)
        self.created_messages: list[tuple[str, str, str]] = []
        self.removed_messages: list[tuple[str, str]] = []
        self.updated_turn_contexts: list[tuple[str, str, dict[str, Any]]] = []
        self.applied_intents: list[tuple[str, str]] = []
        self.truncate_calls: list[tuple[str, int]] = []
        self.compact_calls: list[tuple[str, int, object | None]] = []
        self.compact_kwargs: list[dict[str, Any]] = []
        self.compact_instructions: list[str | None] = []
        self.compact_summary = "summary for compacted context"
        self.compact_summary_source = "fallback"
        self.transcript: list[Any] = []

    async def append_message(self, key: str, role: str = "user", content: str = "") -> Any:
        self.created_messages.append((key, role, content))
        return SimpleNamespace(
            message_id=f"msg-{len(self.created_messages)}",
            role=role,
            content=content,
        )

    async def remove_message(self, key: str, message_id: str) -> bool:
        self.removed_messages.append((key, message_id))
        return True

    async def update_message_turn_context(
        self,
        key: str,
        message_id: str,
        context: dict[str, Any],
    ) -> bool:
        self.updated_turn_contexts.append((key, message_id, dict(context)))
        return True

    async def create(
        self,
        session_key: str,
        agent_id: str = "main",
        display_name: str | None = None,
        model: str | None = None,
        model_provider: str | None = None,
        provider_override: str | None = None,
        model_override: str | None = None,
        auth_profile_override: str | None = None,
        auth_profile_override_source: str | None = None,
        workspace_id: str | None = None,
        origin: dict[str, Any] | None = None,
        reuse_existing: bool = False,
    ):
        if reuse_existing and session_key in self._storage._sessions:
            return self._storage._sessions[session_key]
        session = FakeSession(
            session_key=session_key,
            session_id=session_key.rsplit(":", 1)[-1],
            agent_id=agent_id,
            display_name=display_name,
            model=model,
            model_provider=model_provider,
            provider_override=provider_override,
            model_override=model_override,
            auth_profile_override=auth_profile_override,
            auth_profile_override_source=auth_profile_override_source,
            workspace_id=workspace_id,
            origin=origin,
        )
        self._storage._sessions[session_key] = session
        return session

    async def get_or_create(
        self,
        session_key: str,
        agent_id: str = "main",
        display_name: str | None = None,
    ):
        session = await self._storage.get_session(session_key)
        if session is not None:
            return session
        return await self.create(
            session_key=session_key,
            agent_id=agent_id,
            display_name=display_name,
        )

    async def get_transcript(self, key: str) -> list:
        return list(self.transcript)

    async def truncate(self, session_key: str, max_messages: int = 20) -> dict:
        session = await self._storage.get_session(session_key)
        if session is None:
            raise KeyError(f"Session not found: {session_key}")
        self.truncate_calls.append((session_key, max_messages))
        return {"truncated": False, "before_count": 0, "after_count": 0}

    async def compact(self, session_key: str, context_window_tokens: int, config=None) -> str:
        session = await self._storage.get_session(session_key)
        if session is None:
            raise KeyError(f"Session not found: {session_key}")
        self.compact_calls.append((session_key, context_window_tokens, config))
        return self.compact_summary

    async def compact_with_result(
        self,
        session_key: str,
        context_window_tokens: int,
        config=None,
        custom_instructions: str | None = None,
        **kwargs: Any,
    ):
        self.compact_kwargs.append(dict(kwargs))
        self.compact_instructions.append(custom_instructions)
        summary = await self.compact(session_key, context_window_tokens, config)
        return SimpleNamespace(
            summary=summary,
            removed_count=1 if summary else 0,
            kept_entries=[],
            summary_source=self.compact_summary_source if summary else "skipped",
            tokens_before=1200,
            tokens_after=400,
            remaining_budget_tokens=max(context_window_tokens - 400, 0),
        )

    async def record_memory_checkpoint(self, session_key, transcript, **kwargs):
        session = await self._storage.get_session(session_key)
        assert session.session_id == kwargs["expected_session_id"]
        assert session.epoch == kwargs["expected_session_epoch"]
        receipt = _checkpoint_receipt(session, turn_id="rewrite", entries=transcript)
        self._storage.memory_durable_receipts.append(receipt)
        return receipt

    async def apply_intent(self, session_key: str, intent: str, **kwargs):
        self.applied_intents.append((session_key, str(intent)))
        session = await self._storage.get_session(session_key)
        if session is None:
            session = await self.create(session_key, agent_id=kwargs.get("agent_id", "main"))
            return session, True
        if str(intent) == "new_chat":
            raise ValueError("session_key conflict")
        if str(intent) == "continue":
            return session, False
        if str(intent) != "reset_same_key":
            raise KeyError(f"Session not found: {session_key}")
        old_id = session.session_id
        session.epoch = await self._storage.increment_epoch(session_key)
        await self._storage.delete_transcript(old_id)
        session.session_id = f"{old_id}-rotated"
        return session, True


class SlowCompactionSessionManager(FakeSessionManager):
    def __init__(self, sessions: list[FakeSession] | None = None):
        super().__init__(sessions)
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def compact(self, session_key: str, context_window_tokens: int, config=None) -> str:
        self.started.set()
        await self.release.wait()
        return await super().compact(session_key, context_window_tokens, config)


def make_ctx(session_manager=None, **kwargs) -> RpcContext:
    role = kwargs.pop("role", "operator")
    scopes = kwargs.pop("scopes", None)
    if scopes is not None:
        principal = Principal(
            role=role, scopes=frozenset(scopes), is_owner=role == "operator", authenticated=True
        )
    else:
        principal = _DEFAULT_PRINCIPAL
    defaults = {
        "conn_id": "test-conn",
        "principal": principal,
        "config": GatewayConfig(),
    }
    defaults.update(kwargs)
    ctx = RpcContext(**defaults)
    ctx.session_manager = session_manager
    return ctx


async def _reset_durable_session(
    storage: SessionStorage,
    current: SessionNode,
    *,
    replacement_session_id: str,
) -> SessionNode:
    replacement = current.model_copy(deep=True)
    replacement.session_id = replacement_session_id
    replacement.epoch = int(current.epoch or 0) + 1

    async def _ignore_archive(_snapshot: Any) -> None:
        return None

    await storage.reset_session(
        replacement,
        expected_session_id=current.session_id,
        expected_epoch=int(current.epoch or 0),
        archive_writer=_ignore_archive,
    )
    return replacement


def _capture_compaction_emits(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[str, str, dict[str, Any]]]:
    emitted: list[tuple[str, str, dict[str, Any]]] = []

    async def _record_emit(
        _ctx: RpcContext,
        session_key: str,
        event_name: str,
        payload: dict[str, Any],
    ) -> None:
        emitted.append((session_key, event_name, payload))

    monkeypatch.setattr(rpc_sessions, "_send_prepared_to_subscribers", _record_emit)
    monkeypatch.setattr(
        session_maintenance_adapter,
        "send_prepared_to_subscribers",
        _record_emit,
    )
    return emitted


def _checkpoint_receipt(
    session: FakeSession,
    *,
    turn_id: str,
    entries: list[Any],
    status: str = "checkpoint_saved",
) -> SimpleNamespace:
    from opensquilla.memory.checkpoint import checkpoint_coverage_hash, checkpoint_turn_id

    return SimpleNamespace(
        session_key=session.session_key,
        session_id=session.session_id,
        turn_id=turn_id,
        scope="checkpoint",
        status=status,
        source_path="memory/.checkpoints/agent-main-webchat-abc/turn-1.jsonl",
        content_hash="h1",
        coverage_turn_id=checkpoint_turn_id(entries),
        coverage_hash=checkpoint_coverage_hash(entries),
        coverage_entry_count=len(entries),
    )


class _FakeCompactionProvider:
    provider_name = "openai"

    def __init__(
        self,
        *,
        api_key: str = "provider-key",
        model: str = "provider/model",
        base_url: str = "https://openrouter.ai/api/v1",
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url

    @property
    def model(self) -> str:
        return self._model

    def project_final_request(self, messages, tools, config, *, message_limit=None):
        from opensquilla.provider.openai import OpenAIProvider

        return OpenAIProvider(
            api_key=self._api_key, model=self._model, base_url=self._base_url,
        ).project_final_request(messages, tools, config, message_limit=message_limit)


class _FakeSelectorClone:
    def __init__(self, provider: _FakeCompactionProvider) -> None:
        self.provider = provider
        self.override_calls: list[str] = []

    def override_model(self, model: str) -> None:
        self.override_calls.append(model)
        self.provider._model = model

    def resolve(self) -> _FakeCompactionProvider:
        return self.provider


class _FakeProviderSelector:
    def __init__(self, provider: _FakeCompactionProvider | None = None) -> None:
        self.provider = provider or _FakeCompactionProvider()
        self.clone_instance = _FakeSelectorClone(self.provider)
        self.override_calls: list[str] = []

    def clone(self) -> _FakeSelectorClone:
        return self.clone_instance

    def override_model(self, model: str) -> None:
        self.override_calls.append(model)

    def resolve(self) -> _FakeCompactionProvider:
        return self.provider


class _LegacyCompactManager:
    def __init__(self, session: FakeSession) -> None:
        self._storage = FakeStorage([session])
        self.compact_calls: list[tuple[str, int]] = []

    async def compact(self, session_key: str, context_window_tokens: int) -> str:
        self.compact_calls.append((session_key, context_window_tokens))
        return "legacy summary"


class _ReplayConn:
    def __init__(
        self,
        conn_id: str,
        *,
        client_caps: frozenset[str] = frozenset(),
    ) -> None:
        self.conn_id = conn_id
        self.client_caps = client_caps
        self.events: list[tuple[str, dict, dict | None]] = []

    def _register_flow_subscription_epoch(self, key: str) -> bool:
        assert "transport.flow.v1" not in self.client_caps
        return True

    def _retire_flow_subscription(self, key: str) -> None:
        """This replay-only fake has no negotiated consumption-flow state."""
        assert "transport.flow.v1" not in self.client_caps

    async def send_event(
        self,
        event: str,
        payload: dict | None = None,
        meta: dict | None = None,
    ) -> None:
        self.events.append((event, payload or {}, meta))


def _turn_committed_payload(session_key: str, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_version": 1,
        "session_key": session_key,
        "task_id": "task-committed",
        "turn_id": "turn-committed",
        "status": "succeeded",
        "terminal_reason": "completed",
        "finished_at": 1_234,
        "text": "must not cross the public boundary",
    }
    payload.update(overrides)
    return payload


class _CaptureSocket:
    client_state = WebSocketState.CONNECTED

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_text(self, text: str) -> None:
        self.sent.append(text)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.client_state = WebSocketState.DISCONNECTED

    def event_frames(self) -> list[dict[str, Any]]:
        return [
            frame
            for frame in (json.loads(text) for text in self.sent)
            if frame.get("type") == "event"
        ]


@asynccontextmanager
async def _open_goal_hydration_context(
    db_path: Path,
    *,
    session_key: str,
    conn_id: str,
) -> AsyncIterator[SimpleNamespace]:
    """Create one real durable Goal plus an isolated subscribed connection."""

    storage = SessionStorage(str(db_path))
    await storage.connect()
    session_id = f"session-{hashlib.sha256(session_key.encode()).hexdigest()[:12]}"
    await storage.upsert_session(
        SessionNode(
            session_key=session_key,
            session_id=session_id,
            agent_id="main",
            status="idle",
            epoch=0,
            created_at=100,
            updated_at=100,
        )
    )
    task_id = f"task-{hashlib.sha256(session_key.encode()).hexdigest()[:12]}"
    objective = "Hydrate the authoritative Goal snapshot."
    command = GoalCommandRequest(
        source_scope="gateway:goal-hydration-test",
        request_session_key=session_key,
        client_request_id="00000000-0000-4000-8000-000000000901",
        action="set",
        request_fingerprint=hashlib.sha256(
            f"set:{session_key}".encode()
        ).hexdigest(),
    )
    await storage.accept_turn(
        TranscriptEntry(
            session_id=session_id,
            session_key=session_key,
            message_id=f"message-{hashlib.sha256(session_key.encode()).hexdigest()[:12]}",
            role="user",
            content=objective,
            created_at=200,
        ),
        expected_epoch=0,
        updated_at=200,
        task_record=AgentTaskRecord(
            task_id=task_id,
            session_key=session_key,
            agent_id="main",
            source_kind="webui",
            queue_mode="followup",
            run_kind="goal",
            status=AgentTaskStatus.QUEUED,
            created_at=200,
            updated_at=200,
        ),
        source_scope=command.source_scope,
        request_session_key=session_key,
        client_request_id=command.client_request_id,
        request_fingerprint=command.request_fingerprint,
        goal_mutation=StartGoalMutation(
            goal=new_goal(
                goal_id=f"goal-{hashlib.sha256(session_key.encode()).hexdigest()[:12]}",
                session_key=session_key,
                session_id=session_id,
                session_epoch=0,
                objective=objective,
                task_id=task_id,
                created_at_ms=200,
            ),
            command=command,
        ),
    )
    subscriptions = SubscriptionManager()
    manager = SimpleNamespace(_storage=storage, _epoch_cache={})
    context = make_ctx(
        session_manager=manager,
        conn_id=conn_id,
        subscription_manager=subscriptions,
    )
    conn = _ReplayConn(conn_id)
    registry = get_registry()
    registry.register(conn)
    try:
        yield SimpleNamespace(
            storage=storage,
            context=context,
            subscriptions=subscriptions,
            connection=conn,
            objective=objective,
        )
    finally:
        subscriptions.unsubscribe_messages(conn_id, session_key)
        registry.unregister(conn_id)
        await storage.close()


class _RecordingTurnRunner:
    def __init__(self) -> None:
        self.run_calls: list[dict[str, Any]] = []
        self._locks: dict[str, asyncio.Lock] = {}

    def _get_session_lock(self, session_key: str) -> asyncio.Lock:
        return self._locks.setdefault(session_key, asyncio.Lock())

    async def run(self, message: str, session_key: str, **kwargs):
        self.run_calls.append({"message": message, "session_key": session_key, **kwargs})
        yield DoneEvent()


class _FakeUploadStore:
    def __init__(self, entries: dict[str, tuple[bytes, dict[str, Any]]]) -> None:
        self.entries = entries
        self.evicted: list[str] = []

    async def get(self, file_uuid: str) -> tuple[bytes, dict[str, Any]]:
        return self.entries[file_uuid]

    async def evict(self, file_uuid: str) -> bool:
        self.evicted.append(file_uuid)
        return self.entries.pop(file_uuid, None) is not None


def _exact_pdf(size: int) -> bytes:
    header = b"%PDF-1.4\n"
    return header + b"a" * (size - len(header))


def _ctx_config_with_media_root(tmp_path) -> GatewayConfig:
    cfg = GatewayConfig()
    cfg.attachments.media_root = str(tmp_path)
    return cfg


@pytest.fixture
def dispatcher():
    return get_dispatcher()


@pytest.fixture
def session():
    return FakeSession()


@pytest.fixture
def ctx_with_sessions(session):
    return make_ctx(session_manager=FakeSessionManager([session]))


@pytest.fixture
def ctx_no_manager():
    return make_ctx(session_manager=None)


class TestSessionsCreate:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("conflicting_workspace", [False, True])
    async def test_materialize_draft_does_not_overwrite_concurrent_durable_creation(
        self, dispatcher, monkeypatch: pytest.MonkeyPatch, conflicting_workspace: bool
    ):
        from opensquilla.session.manager import SessionManager

        async with SessionStorage(":memory:") as storage:
            manager = SessionManager(storage, inject_time_prefix=False)
            independent_writer = SessionManager(storage, inject_time_prefix=False)
            entered = asyncio.Event()
            release = asyncio.Event()
            key = "agent:main:webchat:creation-race"

            async def pause_after_absence_check(node):
                entered.set()
                await release.wait()
                return None

            monkeypatch.setattr(manager, "_prepare_execution_workspace", pause_after_absence_check)
            request = asyncio.create_task(dispatcher.dispatch(
                "race", "sessions.create",
                {"agentId": "main", "kind": "webchat", "session_key": key, "model": "loser"},
                make_ctx(session_manager=manager, turn_runner=_RecordingTurnRunner()),
            ))
            try:
                await asyncio.wait_for(entered.wait(), timeout=5)
                winner = await independent_writer.create(
                    key, model="winner",
                    workspace_id="another-project" if conflicting_workspace else None,
                )
                await independent_writer.append_message(key, "user", "accepted turn")
            finally:
                release.set()
            response = await request
            current = await storage.get_session(key)
            assert current.session_id == winner.session_id
            assert current.model == "winner"
            assert [entry.content for entry in await independent_writer.get_transcript(key)] == [
                "accepted turn"
            ]
            if conflicting_workspace:
                assert response.ok is False
                assert response.error.code == "INVALID_PARAMS"
            else:
                assert response.ok is True
                assert response.payload["sessionId"] == winner.session_id

    @pytest.mark.asyncio
    async def test_materialize_project_draft_reuses_key_without_rebinding(
        self, dispatcher, monkeypatch: pytest.MonkeyPatch
    ):
        manager = FakeSessionManager()
        runner = _RecordingTurnRunner()

        async def resolve_workspace(storage: Any, workspace_id: str) -> Any:
            return SimpleNamespace(workspace=SimpleNamespace(
                workspace_id=workspace_id, path=f"/synthetic/{workspace_id}"
            ))

        monkeypatch.setattr(rpc_sessions, "resolve_validated_project_workspace", resolve_workspace)
        ctx = make_ctx(session_manager=manager, turn_runner=runner)
        key = "agent:main:webchat:provisional-draft"
        params = {"agentId": "main", "kind": "webchat", "session_key": key,
                  "workspaceId": "project-a", "model": "first-model"}
        first = await dispatcher.dispatch("first", "sessions.create", params, ctx)
        assert first.ok is True
        original = manager._storage._sessions[key]
        retry = await dispatcher.dispatch(
            "retry", "sessions.create",
            {**params, "model": "changed-model", "displayName": "changed"}, ctx,
        )
        assert retry.ok is True
        assert retry.payload == first.payload
        assert manager._storage._sessions[key] is original
        assert original.model == "first-model"
        assert original.display_name is None
        assert original.origin[RUN_CONTEXT_ORIGIN_KEY]["workspace"] == "/synthetic/project-a"
        for workspace in ("project-b", None):
            conflicting = {**params, "workspaceId": workspace}
            failed = await dispatcher.dispatch("conflict", "sessions.create", conflicting, ctx)
            assert failed.ok is False
            assert failed.error.code == "INVALID_PARAMS"
        assert original.workspace_id == "project-a"
        assert manager.created_messages == []
        assert runner.run_calls == []

    @pytest.mark.asyncio
    async def test_materialize_draft_serializes_retries_with_session_runtime(self, dispatcher):
        manager = FakeSessionManager()
        runner = _RecordingTurnRunner()
        key = "agent:main:webchat:concurrent-draft"
        entered = asyncio.Event()
        release = asyncio.Event()
        create = manager.create
        calls = 0

        async def delayed_create(**kwargs):
            nonlocal calls
            calls += 1
            entered.set()
            await release.wait()
            return await create(**kwargs)

        manager.create = delayed_create
        ctx = make_ctx(session_manager=manager, turn_runner=runner)
        params = {"agentId": "main", "kind": "webchat", "session_key": key}
        lock = runner._get_session_lock(key)
        await lock.acquire()
        first = asyncio.create_task(dispatcher.dispatch("first", "sessions.create", params, ctx))
        await asyncio.sleep(0)
        assert not entered.is_set()
        lock.release()
        await entered.wait()
        second = asyncio.create_task(dispatcher.dispatch("second", "sessions.create", params, ctx))
        await asyncio.sleep(0)
        assert calls == 1
        release.set()
        results = await asyncio.gather(first, second)
        assert all(result.ok for result in results)
        assert results[0].payload == results[1].payload
        assert calls == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize("fields", [
        {"agent_id": "other"},
        {"guest_owner_id": "guest-owner"},
    ])
    async def test_materialize_draft_rejects_incompatible_durable_owner(
        self, dispatcher, fields
    ):
        key = "agent:main:webchat:existing-draft"
        existing = FakeSession(session_key=key)
        for name, value in fields.items():
            setattr(existing, name, value)
        manager = FakeSessionManager([existing])
        response = await dispatcher.dispatch(
            "conflict", "sessions.create",
            {"agentId": "main", "kind": "webchat", "session_key": key},
            make_ctx(session_manager=manager, turn_runner=_RecordingTurnRunner()),
        )
        assert response.ok is False
        assert response.error.code == "INVALID_PARAMS"
        assert manager._storage._sessions[key] is existing

    @pytest.mark.asyncio
    @pytest.mark.parametrize("params", [
        {"session_key": "agent:other:webchat:draft"},
        {"session_key": "agent:main:main"},
        {"session_key": "agent:main:webchat:guest:owner:draft"},
        {"session_key": "agent:main:webchat:default"},
        {"session_key": "agent:main:webchat:draft", "kind": "cli"},
        {"session_key": "agent:main:webchat:draft", "message": "hello"},
        {"session_key": ""},
        {"session_key": 123},
    ])
    async def test_materialize_draft_rejects_other_namespaces_and_initial_messages(
        self, dispatcher, params
    ):
        manager = FakeSessionManager()
        result = await dispatcher.dispatch(
            "invalid", "sessions.create", {"agentId": "main", "kind": "webchat", **params},
            make_ctx(session_manager=manager, turn_runner=_RecordingTurnRunner()),
        )
        assert result.ok is False
        assert result.error.code == "INVALID_REQUEST"
        assert manager._storage._sessions == {}

    @pytest.mark.asyncio
    async def test_materialize_draft_requires_owner_and_runtime(self, dispatcher):
        params = {"agentId": "main", "kind": "webchat", "session_key": "agent:main:webchat:draft"}
        manager = FakeSessionManager()
        guest = await dispatcher.dispatch(
            "guest", "sessions.create", params,
            make_ctx(session_manager=manager, role="guest", scopes=["operator.write"]),
        )
        assert guest.ok is False
        assert guest.error.code == "OWNER_REQUIRED"
        for ctx in (make_ctx(session_manager=manager), make_ctx(session_manager=None)):
            unavailable = await dispatcher.dispatch("missing", "sessions.create", params, ctx)
            assert unavailable.ok is False
            assert unavailable.error.code == "UNAVAILABLE"
        assert manager._storage._sessions == {}

    @pytest.mark.asyncio
    async def test_create_stub(self, dispatcher, ctx_no_manager):
        res = await dispatcher.dispatch(
            "r1", "sessions.create", {"agentId": "myagent"}, ctx_no_manager
        )
        assert res.ok is True
        assert res.payload["key"].startswith("agent:myagent:")
        assert "sessionId" in res.payload

    @pytest.mark.asyncio
    async def test_create_defaults(self, dispatcher, ctx_no_manager):
        res = await dispatcher.dispatch("r1", "sessions.create", None, ctx_no_manager)
        assert res.ok is True
        assert res.payload["key"].startswith("agent:main:")

    @pytest.mark.asyncio
    async def test_create_cli_kind_uses_cli_session_namespace(self, dispatcher, ctx_no_manager):
        res = await dispatcher.dispatch(
            "r1", "sessions.create", {"agentId": "myagent", "kind": "cli"}, ctx_no_manager
        )
        assert res.ok is True
        assert res.payload["key"].startswith("agent:myagent:cli:")

    @pytest.mark.asyncio
    async def test_create_webchat_kind_uses_webchat_session_namespace(
        self, dispatcher, ctx_no_manager
    ):
        res = await dispatcher.dispatch(
            "r1", "sessions.create", {"agentId": "myagent", "kind": "webchat"}, ctx_no_manager
        )
        assert res.ok is True
        assert res.payload["key"].startswith("agent:myagent:webchat:")

    @pytest.mark.asyncio
    async def test_create_project_task_persists_workspace_and_run_context(
        self,
        dispatcher,
        monkeypatch: pytest.MonkeyPatch,
    ):
        session_manager = FakeSessionManager()
        project = SimpleNamespace(
            workspace_id="project-a",
            path="/synthetic/project-a",
        )

        async def resolve_workspace(storage: Any, workspace_id: str) -> Any:
            assert storage is session_manager._storage
            assert workspace_id == "project-a"
            return SimpleNamespace(workspace=project)

        monkeypatch.setattr(
            rpc_sessions,
            "resolve_validated_project_workspace",
            resolve_workspace,
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.create",
            {
                "agentId": "main",
                "kind": "webchat",
                "workspaceId": "project-a",
            },
            make_ctx(session_manager=session_manager),
        )

        assert res.ok is True
        session = session_manager._storage._sessions[res.payload["key"]]
        assert session.workspace_id == "project-a"
        assert session.origin is not None
        run_context = session.origin[RUN_CONTEXT_ORIGIN_KEY]
        assert run_context["workspace"] == "/synthetic/project-a"
        assert run_context["run_mode"] == "full"

    @pytest.mark.asyncio
    async def test_create_project_task_requires_local_owner(self, dispatcher):
        session_manager = FakeSessionManager()
        res = await dispatcher.dispatch(
            "r1",
            "sessions.create",
            {"agentId": "main", "workspaceId": "project-a"},
            make_ctx(
                session_manager=session_manager,
                role="guest",
                scopes=["operator.write"],
            ),
        )

        assert res.ok is False
        assert res.error.code == "OWNER_REQUIRED"
        assert session_manager._storage._sessions == {}

    @pytest.mark.asyncio
    async def test_create_with_message_requires_manager(self, dispatcher, ctx_no_manager):
        res = await dispatcher.dispatch(
            "r1",
            "sessions.create",
            {"agentId": "myagent", "message": "hello"},
            ctx_no_manager,
        )
        assert res.ok is False
        assert res.error.code == "UNAVAILABLE"

    @pytest.mark.asyncio
    async def test_create_with_message_seeds_transcript(self, dispatcher):
        session_manager = FakeSessionManager()
        ctx = make_ctx(session_manager=session_manager)
        res = await dispatcher.dispatch(
            "r1",
            "sessions.create",
            {"agentId": "myagent", "message": "hello"},
            ctx,
        )
        assert res.ok is True
        assert res.payload["seededMessage"] is True
        assert session_manager.created_messages == [(res.payload["key"], "user", "hello")]

    @pytest.mark.asyncio
    async def test_create_with_message_passes_owner_to_capable_storage_proxy(
        self,
        dispatcher,
    ) -> None:
        class OwnerCapableManager(FakeSessionManager):
            owner: tuple[str | None, int | None] | None = None

            async def append_message(
                self,
                key: str,
                role: str = "user",
                content: str = "",
                *,
                expected_session_id: str | None = None,
                expected_session_epoch: int | None = None,
            ) -> Any:
                self.owner = (expected_session_id, expected_session_epoch)
                return await super().append_message(key, role, content)

        session_manager = OwnerCapableManager()
        response = await dispatcher.dispatch(
            "r-create-owner-proxy",
            "sessions.create",
            {"agentId": "myagent", "message": "hello"},
            make_ctx(session_manager=session_manager),
        )

        assert response.ok is True
        assert session_manager.owner == (response.payload["sessionId"], 0)

    @pytest.mark.asyncio
    async def test_create_with_message_keeps_kwargs_only_legacy_writer_ownerless(
        self,
        dispatcher,
    ) -> None:
        class LegacyKwargsManager(FakeSessionManager):
            append_kwargs: dict[str, Any] | None = None

            async def append_message(
                self,
                key: str,
                role: str = "user",
                content: str = "",
                **kwargs: Any,
            ) -> Any:
                self.append_kwargs = kwargs
                return await super().append_message(key, role, content)

        session_manager = LegacyKwargsManager()
        response = await dispatcher.dispatch(
            "r-create-ownerless-kwargs",
            "sessions.create",
            {"agentId": "legacy", "message": "hello"},
            make_ctx(session_manager=session_manager),
        )

        assert response.ok is True
        assert session_manager.append_kwargs == {}

    @pytest.mark.asyncio
    async def test_create_with_message_rejects_dropping_durable_writer(
        self,
        dispatcher,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from opensquilla.session.manager import SessionManager

        storage = await SessionStorage.open(str(tmp_path / "create-dropping-writer.db"))
        manager = SessionManager(storage, inject_time_prefix=False)
        append_calls: list[dict[str, Any]] = []

        async def _dropping_append(*_args: Any, **kwargs: Any) -> None:
            append_calls.append(dict(kwargs))

        monkeypatch.setattr(manager, "append_message", _dropping_append)
        try:
            response = await dispatcher.dispatch(
                "r-create-dropping-writer",
                "sessions.create",
                {"agentId": "main", "message": "must not persist"},
                make_ctx(session_manager=manager),
            )
        finally:
            await storage.close()

        assert response.ok is False
        assert response.error.code == "INTERNAL_ERROR"
        assert "cannot enforce a durable owner" in response.error.message
        assert append_calls == []

    @pytest.mark.asyncio
    async def test_create_with_message_reset_before_append_preserves_replacement(
        self,
        dispatcher,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from opensquilla.session.manager import SessionManager

        key = "agent:main:create-owner-race"
        storage = await SessionStorage.open(str(tmp_path / "create-owner-race.db"))
        manager = SessionManager(storage, inject_time_prefix=False)
        original_append = manager.append_message
        admitted: SessionNode | None = None
        original_create = manager.create

        async def _capture_create(*args: Any, **kwargs: Any) -> SessionNode:
            nonlocal admitted
            admitted = await original_create(*args, **kwargs)
            return admitted

        async def _reset_before_append(
            session_key: str,
            role: str = "user",
            content: str = "",
            *,
            expected_session_id: str | None = None,
            expected_session_epoch: int | None = None,
            **kwargs: Any,
        ) -> TranscriptEntry:
            assert admitted is not None
            assert (expected_session_id, expected_session_epoch) == (
                admitted.session_id,
                int(admitted.epoch or 0),
            )
            replacement = await _reset_durable_session(
                storage,
                admitted,
                replacement_session_id="create-replacement-session",
            )
            await original_append(
                key,
                role="assistant",
                content="replacement transcript",
                message_id="create-replacement-message",
                expected_session_id=replacement.session_id,
                expected_session_epoch=int(replacement.epoch or 0),
            )
            return await original_append(
                session_key,
                role=role,
                content=content,
                expected_session_id=expected_session_id,
                expected_session_epoch=expected_session_epoch,
                **kwargs,
            )

        monkeypatch.setattr(rpc_sessions, "_create_session_key", lambda _agent, _kind=None: key)
        monkeypatch.setattr(manager, "create", _capture_create)
        monkeypatch.setattr(manager, "append_message", _reset_before_append)
        try:
            response = await dispatcher.dispatch(
                "r-create-owner-race",
                "sessions.create",
                {"agentId": "main", "message": "stale seed"},
                make_ctx(session_manager=manager),
            )
            replacement = await storage.get_session(key)
            assert replacement is not None
            replacement_transcript = await storage.get_transcript(replacement.session_id)
        finally:
            await storage.close()

        assert response.ok is False
        assert response.error.code == "INTERNAL_ERROR"
        assert "owner mismatch" in response.error.message.lower()
        assert replacement.session_id == "create-replacement-session"
        assert [entry.content for entry in replacement_transcript] == [
            "replacement transcript"
        ]

    @pytest.mark.asyncio
    async def test_create_uses_agent_registry_model_when_model_not_explicit(self, dispatcher):
        cfg = GatewayConfig(agents=[AgentEntryConfig(id="ops", model="agent/default")])
        registry = AgentRegistry(cfg, persist_changes=False)
        session_manager = FakeSessionManager()
        ctx = make_ctx(session_manager=session_manager, config=cfg, agent_registry=registry)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.create",
            {"agentId": "ops"},
            ctx,
        )

        assert res.ok is True
        session = session_manager._storage._sessions[res.payload["key"]]
        assert session.model == "agent/default"

    @pytest.mark.asyncio
    async def test_create_explicit_model_overrides_agent_registry_model(self, dispatcher):
        cfg = GatewayConfig(agents=[AgentEntryConfig(id="ops", model="agent/default")])
        registry = AgentRegistry(cfg, persist_changes=False)
        session_manager = FakeSessionManager()
        ctx = make_ctx(session_manager=session_manager, config=cfg, agent_registry=registry)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.create",
            {"agentId": "ops", "model": "explicit/model"},
            ctx,
        )

        assert res.ok is True
        session = session_manager._storage._sessions[res.payload["key"]]
        assert session.model == "explicit/model"

    @pytest.mark.asyncio
    async def test_create_provider_does_not_inherit_agent_registry_model(self, dispatcher):
        cfg = GatewayConfig(agents=[AgentEntryConfig(id="ops", model="claude/default")])
        registry = AgentRegistry(cfg, persist_changes=False)
        session_manager = FakeSessionManager()

        res = await dispatcher.dispatch(
            "r1",
            "sessions.create",
            {"agentId": "ops", "provider": "openai"},
            make_ctx(
                session_manager=session_manager,
                config=cfg,
                agent_registry=registry,
            ),
        )

        assert res.ok is False
        assert res.error.code == "INVALID_PARAMS"
        assert res.error.details == {
            "reason": "session_deployment_requires_explicit_model"
        }
        assert session_manager._storage._sessions == {}

    @pytest.mark.asyncio
    async def test_create_persists_complete_named_profile_deployment(self, dispatcher):
        cfg = GatewayConfig()
        cfg.llm_profiles["openai:work"] = LlmProviderProfile(
            api_key="synthetic-named-secret",
            base_url="https://api.openai.com/v1",
        )
        session_manager = FakeSessionManager()

        res = await dispatcher.dispatch(
            "r1",
            "sessions.create",
            {
                "agentId": "main",
                "provider": "OpenAI",
                "model": "gpt-session",
                "authProfile": "openai:work",
            },
            make_ctx(session_manager=session_manager, config=cfg),
        )

        assert res.ok is True
        session = session_manager._storage._sessions[res.payload["key"]]
        assert session.provider_override == "openai"
        assert session.model == "gpt-session"
        assert session.auth_profile_override == "openai:work"
        assert session.auth_profile_override_source == "rpc"
        assert session.model_provider is None
        assert "synthetic-named-secret" not in repr(res.payload)
        assert "openai:work" not in repr(res.payload)

    @pytest.mark.asyncio
    async def test_create_rejects_incomplete_named_profile_deployment(self, dispatcher):
        session_manager = FakeSessionManager()

        res = await dispatcher.dispatch(
            "r1",
            "sessions.create",
            {
                "agentId": "main",
                "model": "gpt-session",
                "authProfile": "openai:work",
            },
            make_ctx(session_manager=session_manager),
        )

        assert res.ok is False
        assert res.error.code == "INVALID_PARAMS"
        assert res.error.details == {
            "reason": "named_auth_profile_requires_provider"
        }
        assert session_manager._storage._sessions == {}

    @pytest.mark.asyncio
    async def test_create_rejects_named_profile_provider_mismatch(self, dispatcher):
        cfg = GatewayConfig()
        cfg.llm_profiles["anthropic:work"] = LlmProviderProfile(
            api_key="synthetic-named-secret",
            base_url="https://api.anthropic.com",
        )
        session_manager = FakeSessionManager()

        res = await dispatcher.dispatch(
            "r1",
            "sessions.create",
            {
                "agentId": "main",
                "provider": "openai",
                "model": "gpt-session",
                "authProfile": "anthropic:work",
            },
            make_ctx(session_manager=session_manager, config=cfg),
        )

        assert res.ok is False
        assert res.error.code == "INVALID_PARAMS"
        assert res.error.details == {
            "reason": "named_auth_profile_provider_mismatch"
        }
        assert "synthetic-named-secret" not in repr(res.error)
        assert session_manager._storage._sessions == {}

    @pytest.mark.asyncio
    async def test_create_rejects_missing_agent_when_registry_present(self, dispatcher):
        cfg = GatewayConfig(agents=[AgentEntryConfig(id="ops", model="agent/default")])
        registry = AgentRegistry(cfg, persist_changes=False)
        session_manager = FakeSessionManager()
        ctx = make_ctx(session_manager=session_manager, config=cfg, agent_registry=registry)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.create",
            {"agentId": "ghost"},
            ctx,
        )

        assert res.ok is False
        assert res.error.code == "agent.not_found"
        assert res.error.details == {"agentId": "ghost"}

    @pytest.mark.asyncio
    async def test_create_with_create_if_missing_does_not_create_agent(self, dispatcher):
        cfg = GatewayConfig()
        registry = AgentRegistry(cfg, persist_changes=False)
        session_manager = FakeSessionManager()
        ctx = make_ctx(
            session_manager=session_manager,
            config=cfg,
            agent_registry=registry,
            scopes=["operator.write"],
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.create",
            {
                "agentId": "dragons",
                "agentName": "Dragons",
                "createAgentIfMissing": True,
                "model": "openai/test",
            },
            ctx,
        )

        assert res.ok is False
        assert res.error.code == "agent.not_found"
        assert res.error.details == {"agentId": "dragons"}
        assert cfg.agents == []
        assert session_manager._storage._sessions == {}

    @pytest.mark.asyncio
    async def test_create_with_create_if_missing_existing_agent_no_duplicate(self, dispatcher):
        cfg = GatewayConfig(agents=[AgentEntryConfig(id="ops", model="agent/default")])
        registry = AgentRegistry(cfg, persist_changes=False)
        session_manager = FakeSessionManager()
        ctx = make_ctx(session_manager=session_manager, config=cfg, agent_registry=registry)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.create",
            {"agentId": "ops", "createAgentIfMissing": True},
            ctx,
        )

        assert res.ok is True
        assert sum(1 for a in cfg.agents if a.id == "ops") == 1

    @pytest.mark.asyncio
    async def test_create_main_agent_passes_without_registry(self, dispatcher):
        # No agent_registry on ctx; agentId="main" must always pass through.
        session_manager = FakeSessionManager()
        ctx = make_ctx(session_manager=session_manager)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.create",
            {"agentId": "main"},
            ctx,
        )

        assert res.ok is True


class TestSessionsList:
    @staticmethod
    def _assert_contract_base(row: dict[str, object]) -> None:
        for key in (
            "key",
            "agent_id",
            "agentId",
            "status",
            "updated_at",
            "updatedAt",
            "message_count",
            "entry_count",
            "effectiveAgentId",
            "sessionKind",
            "surface",
            "conversationKind",
            "title",
            "groupLabel",
            "messageCount",
            "runStatus",
            "interactive",
        ):
            assert key in row

    @pytest.mark.asyncio
    async def test_list_contract_webchat_row(self, dispatcher):
        session = FakeSession(session_key="agent:main:webchat:default")
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        self._assert_contract_base(row)
        assert row["effectiveAgentId"] == "main"
        assert row["sessionKind"] == "chat"
        assert row["surface"] == "webchat"
        assert row["conversationKind"] == "direct"
        assert row["groupLabel"] == "Web chat"
        assert row["messageCount"] == row["message_count"]
        assert row["runStatus"] == "idle"
        assert row["interactive"] is True

    @pytest.mark.asyncio
    async def test_count_view_returns_exact_total_beyond_list_page_limit(self, dispatcher):
        sessions = [
            FakeSession(
                session_key=f"agent:main:webchat:session-{index}",
                session_id=f"session-{index}",
            )
            for index in range(201)
        ]
        ctx = make_ctx(session_manager=FakeSessionManager(sessions))

        res = await dispatcher.dispatch(
            "r1",
            "sessions.list",
            {"limit": 200, "view": "session-count-v1"},
            ctx,
        )

        assert res.ok is True
        assert res.payload["sessions"] == []
        assert res.payload["count"] == 0
        assert res.payload["totalCount"] == 201

    @pytest.mark.asyncio
    async def test_session_list_view_pages_all_401_rows_without_gaps(
        self, dispatcher, tmp_path
    ):
        storage = SessionStorage(str(tmp_path / "sessions-page.db"))
        await storage.connect()
        try:
            for index in range(401):
                await storage.upsert_session(
                    SessionNode(
                        session_key=f"agent:main:webchat:session-{index:03d}",
                        session_id=f"session-{index:03d}",
                        agent_id="main",
                        status="idle",
                        created_at=1000,
                        updated_at=1000,
                    )
                )
            ctx = make_ctx(session_manager=SimpleNamespace(storage=storage))

            first = await dispatcher.dispatch(
                "page-1",
                "sessions.list",
                {"limit": 200, "view": "session-list-v1"},
                ctx,
            )
            assert first.ok is True
            assert first.payload["count"] == 200
            assert first.payload["has_more"] is True
            assert first.payload["hasMore"] is True
            assert first.payload["next_cursor"] == first.payload["nextCursor"]

            pages = [first]
            cursor = first.payload["next_cursor"]
            for page_number in (2, 3):
                page = await dispatcher.dispatch(
                    f"page-{page_number}",
                    "sessions.list",
                    {
                        "limit": 200,
                        "view": "session-list-v1",
                        "cursor": cursor,
                    },
                    ctx,
                )
                assert page.ok is True
                pages.append(page)
                cursor = page.payload["next_cursor"]

            second, third = pages[1:]
            assert second.ok is True
            assert second.payload["count"] == 200
            assert second.payload["has_more"] is True
            assert second.payload["next_cursor"] is not None
            assert third.payload["count"] == 1
            assert third.payload["has_more"] is False
            assert third.payload["next_cursor"] is None

            keys = [
                row["key"]
                for page in pages
                for row in page.payload["sessions"]
            ]
            assert len(keys) == len(set(keys)) == 401
            assert keys == sorted(keys, reverse=True)
        finally:
            await storage.close()

    @pytest.mark.asyncio
    async def test_session_list_view_round_trips_max_length_unicode_cursor_key(
        self, dispatcher, tmp_path
    ):
        storage = SessionStorage(str(tmp_path / "sessions-unicode-cursor.db"))
        await storage.connect()
        long_key = "agent:main:webchat:" + ("😀" * 493)
        assert len(long_key) == 512
        try:
            for session_key in (long_key, "agent:main:webchat:a"):
                await storage.upsert_session(
                    SessionNode(
                        session_key=session_key,
                        session_id=session_key,
                        agent_id="main",
                        status="idle",
                        created_at=1000,
                        updated_at=1000,
                    )
                )
            ctx = make_ctx(session_manager=SimpleNamespace(storage=storage))

            first = await dispatcher.dispatch(
                "unicode-page-1",
                "sessions.list",
                {"limit": 1, "view": "session-list-v1"},
                ctx,
            )
            assert first.ok is True
            assert first.payload["sessions"][0]["key"] == long_key
            assert first.payload["has_more"] is True
            assert len(first.payload["next_cursor"]) > 2048

            second = await dispatcher.dispatch(
                "unicode-page-2",
                "sessions.list",
                {
                    "limit": 1,
                    "view": "session-list-v1",
                    "cursor": first.payload["next_cursor"],
                },
                ctx,
            )
            assert second.ok is True
            assert [row["key"] for row in second.payload["sessions"]] == [
                "agent:main:webchat:a"
            ]
            assert second.payload["has_more"] is False
        finally:
            await storage.close()

    @pytest.mark.asyncio
    async def test_session_list_view_rejects_malformed_cursor(self, dispatcher):
        ctx = make_ctx(session_manager=FakeSessionManager())

        res = await dispatcher.dispatch(
            "bad-cursor",
            "sessions.list",
            {"limit": 200, "view": "session-list-v1", "cursor": "not-a-cursor"},
            ctx,
        )

        assert res.ok is False
        assert res.error.code == "INVALID_PARAMS"

    @pytest.mark.parametrize(
        ("timestamp_field", "timestamp_value"),
        [("a", -1), ("a", 1 << 63), ("u", -1), ("u", 1 << 63)],
    )
    @pytest.mark.asyncio
    async def test_session_list_view_rejects_cursor_timestamps_outside_sqlite_range(
        self,
        dispatcher,
        timestamp_field,
        timestamp_value,
    ):
        ctx = make_ctx(session_manager=FakeSessionManager())
        payload = {
            "v": 1,
            "a": 1,
            "u": 1,
            "k": "agent:main:webchat:cursor-range",
        }
        payload[timestamp_field] = timestamp_value
        cursor = base64.urlsafe_b64encode(
            json.dumps(payload, separators=(",", ":")).encode()
        ).decode().rstrip("=")

        res = await dispatcher.dispatch(
            "out-of-range-cursor",
            "sessions.list",
            {"limit": 200, "view": "session-list-v1", "cursor": cursor},
            ctx,
        )

        assert res.ok is False
        assert res.error.code == "INVALID_PARAMS"

    @pytest.mark.asyncio
    async def test_session_list_view_rejects_non_utf8_cursor_key(self, dispatcher):
        ctx = make_ctx(session_manager=FakeSessionManager())
        cursor = base64.urlsafe_b64encode(
            b'{"v":1,"a":1,"u":1,"k":"\\ud800"}'
        ).decode().rstrip("=")

        res = await dispatcher.dispatch(
            "non-utf8-cursor",
            "sessions.list",
            {"limit": 200, "view": "session-list-v1", "cursor": cursor},
            ctx,
        )

        assert res.ok is False
        assert res.error.code == "INVALID_PARAMS"

    @pytest.mark.asyncio
    async def test_session_list_view_marks_legacy_storage_page_terminal(self, dispatcher):
        ctx = make_ctx(
            session_manager=FakeSessionManager(
                [FakeSession(session_key="agent:main:webchat:legacy")]
            )
        )

        res = await dispatcher.dispatch(
            "legacy-page",
            "sessions.list",
            {"limit": 200, "view": "session-list-v1"},
            ctx,
        )

        assert res.ok is True
        assert len(res.payload["sessions"]) == 1
        assert res.payload["has_more"] is False
        assert res.payload["next_cursor"] is None

    @pytest.mark.asyncio
    async def test_count_view_is_scoped_to_the_guest_owner(self, dispatcher):
        owner_id = "a" * 64
        other_owner_id = "b" * 64
        sessions = [
            FakeSession(
                session_key=guest_owned_session_key(owner_id, "one"),
                session_id="guest-one",
            ),
            FakeSession(
                session_key=guest_owned_session_key(owner_id, "two"),
                session_id="guest-two",
            ),
            FakeSession(
                session_key=guest_owned_session_key(other_owner_id, "other"),
                session_id="guest-other",
            ),
            FakeSession(session_key="agent:main:webchat:host", session_id="host"),
        ]
        guest = Principal(
            role="operator",
            scopes=frozenset({"operator.read"}),
            is_owner=False,
            authenticated=False,
            auth_state="guest",
            guest_owner_id=owner_id,
            guest_session_key="osqg_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        )
        ctx = make_ctx(
            session_manager=FakeSessionManager(sessions),
            principal=guest,
        )

        res = await dispatcher.dispatch(
            "guest-count",
            "sessions.list",
            {"limit": 200, "view": "session-count-v1"},
            ctx,
        )

        assert res.ok is True
        assert res.payload["sessions"] == []
        assert res.payload["totalCount"] == 2

    @pytest.mark.asyncio
    async def test_count_view_rejects_guest_without_owner_before_listing(
        self, dispatcher
    ):
        sessions = [
            FakeSession(session_key="agent:main:webchat:host", session_id="host"),
        ]
        guest = Principal(
            role="operator",
            scopes=frozenset({"operator.read"}),
            is_owner=False,
            authenticated=False,
            auth_state="guest",
            guest_owner_id=None,
            guest_session_key="osqg_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        )
        ctx = make_ctx(
            session_manager=FakeSessionManager(sessions),
            principal=guest,
        )

        res = await dispatcher.dispatch(
            "guest-count-without-owner",
            "sessions.list",
            {"limit": 200, "view": "session-count-v1"},
            ctx,
        )

        assert res.ok is False
        assert res.error.code == "UNAUTHORIZED"

    @pytest.mark.asyncio
    async def test_list_includes_workspace_from_run_context(self, dispatcher, tmp_path):
        workspace = tmp_path / "project-alpha"
        workspace.mkdir()
        session = FakeSession(
            session_key="agent:main:webchat:workspace",
            origin={
                RUN_CONTEXT_ORIGIN_KEY: {
                    "workspace": str(workspace),
                    "run_mode": "trusted",
                }
            },
        )
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        assert row["workspace"] == str(workspace)
        assert row["workspaceLabel"] == "project-alpha"
        assert row["workspaceDisplayPath"] == str(workspace)

    @pytest.mark.asyncio
    async def test_list_resolves_shared_paths_once_per_request(
        self, dispatcher, tmp_path, monkeypatch,
    ):
        default = tmp_path / "default"
        shared = tmp_path / "shared"
        monkeypatch.setattr(rpc_sessions, "default_workspace_dir", lambda: default)
        sessions = [
            FakeSession(session_key=f"agent:main:webchat:{i}", session_id=str(i))
            for i in range(20)
        ]
        sessions[-1].origin = {RUN_CONTEXT_ORIGIN_KEY: {"workspace": str(default)}}
        ctx = make_ctx(
            session_manager=FakeSessionManager(sessions),
            config=GatewayConfig(workspace_dir=str(shared)),
        )
        calls = []
        resolve = Path.resolve

        def resolve_path(path, strict=False):
            if path in (default, shared):
                calls.append(path)
                return target if path == shared else default
            return resolve(path, strict=strict)

        monkeypatch.setattr(Path, "resolve", resolve_path)
        params = {"view": "session-list-v1", "limit": 200, "includeTasks": False}
        for target in (tmp_path / "first", tmp_path / "second"):
            calls.clear()
            result = await dispatcher.dispatch("page", "sessions.list", params, ctx)
            assert result.ok
            assert calls.count(shared) == calls.count(default) == 1
            rows = result.payload["sessions"]
            assert len(rows) == 20
            assert all(row["workspace"] == str(target) for row in rows[:-1])
            assert "workspace" not in rows[-1]

    def test_list_workspace_resolution_isolates_agents_and_falls_back_on_errors(
        self, tmp_path, monkeypatch,
    ):
        root = tmp_path / "team"
        ops = root / "agents" / "ops"
        resolved = tmp_path / "resolved"
        calls = []

        def resolve_path(path, strict=False):
            calls.append(path)
            if path == ops:
                raise OSError("unavailable workspace")
            return resolved if path == root else path

        workspaces = rpc_sessions._SessionListWorkspaces(GatewayConfig(workspace_dir=str(root)))
        monkeypatch.setattr(Path, "resolve", resolve_path)
        for agent, expected in (("main", resolved), ("ops", ops), ("ops", ops)):
            # The canonical key wins over an old row's stale main agent id.
            session = FakeSession(session_key=f"agent:{agent}:webchat:task", agent_id="main")
            row = rpc_sessions._workspace_metadata_for_session(session, workspaces)
            assert row["workspace"] == str(expected)
        assert calls.count(ops) == 1

    @pytest.mark.asyncio
    async def test_list_uses_explicit_config_workspace(self, dispatcher, tmp_path):
        workspace = tmp_path / "project-beta"
        workspace.mkdir()
        session = FakeSession(session_key="agent:main:webchat:workspace-config")
        ctx = make_ctx(
            session_manager=FakeSessionManager([session]),
            config=GatewayConfig(workspace_dir=str(workspace)),
        )

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        assert row["workspace"] == str(workspace)
        assert row["workspaceLabel"] == "project-beta"
        assert row["workspaceDisplayPath"] == str(workspace)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("saved_context", [False, True])
    async def test_list_uses_bound_task_workspace(self, dispatcher, tmp_path, saved_context):
        workspace = tmp_path / "tasks" / "bound-task"
        # No filesystem creation: metadata remains useful if the directory is
        # temporarily unavailable, and must not display the shared fallback.
        session = FakeSession(
            session_key="agent:main:webchat:bound-workspace",
            execution_workspace={
                "version": 1,
                "id": "6a56c8c1be4a496f9813150a71ba1ac2",
                "kind": "managed",
                "root": str(workspace),
            },
            origin={RUN_CONTEXT_ORIGIN_KEY: {"workspace": str(tmp_path / "old-shared")}}
            if saved_context else None,
        )
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        assert row["workspace"] == str(workspace)
        assert row["workspaceLabel"] == "bound-task"
        assert row["workspaceDisplayPath"] == str(workspace)

    @pytest.mark.asyncio
    async def test_list_project_workspace_takes_precedence_over_task_binding(
        self, dispatcher, tmp_path,
    ):
        project = tmp_path / "selected-project"
        session = FakeSession(
            session_key="agent:main:webchat:project-workspace",
            workspace_id="project-id",
            execution_workspace={
                "version": 1,
                "id": "6a56c8c1be4a496f9813150a71ba1ac2",
                "kind": "managed",
                "root": str(tmp_path / "old-task"),
            },
            origin={RUN_CONTEXT_ORIGIN_KEY: {"workspace": str(project)}},
        )
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        assert res.payload["sessions"][0]["workspace"] == str(project)

    def test_list_invalid_task_binding_does_not_display_shared_fallback(self, tmp_path):
        session = FakeSession(
            execution_workspace={"root": str(tmp_path / "invalid")},
            origin={RUN_CONTEXT_ORIGIN_KEY: {"workspace": str(tmp_path / "old-shared")}},
        )

        workspaces = rpc_sessions._SessionListWorkspaces(GatewayConfig())
        assert rpc_sessions._workspace_metadata_for_session(session, workspaces) == {}

    @pytest.mark.asyncio
    async def test_list_keeps_default_opensquilla_workspace_flat(
        self, dispatcher, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path / "opensquilla-home"))
        workspace = default_workspace_dir()
        workspace.mkdir(parents=True)
        session = FakeSession(
            session_key="agent:main:webchat:default-workspace",
            origin={
                RUN_CONTEXT_ORIGIN_KEY: {
                    "workspace": str(workspace),
                    "run_mode": "trusted",
                }
            },
        )
        ctx = make_ctx(
            session_manager=FakeSessionManager([session]),
            config=GatewayConfig(),
        )

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        assert "workspace" not in row
        assert "workspaceLabel" not in row
        assert "workspaceDisplayPath" not in row

    @pytest.mark.asyncio
    async def test_list_returns_each_session_once(self, dispatcher):
        sessions = [
            FakeSession(session_key="agent:main:webchat:first"),
            FakeSession(session_key="agent:main:webchat:second"),
        ]
        ctx = make_ctx(session_manager=FakeSessionManager(sessions))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        assert [row["key"] for row in res.payload["sessions"]] == [
            "agent:main:webchat:first",
            "agent:main:webchat:second",
        ]
        assert res.payload["count"] == 2

    @pytest.mark.asyncio
    async def test_list_webchat_title_uses_first_user_message(self, dispatcher):
        session = FakeSession(
            session_key="agent:main:webchat:semantic-title",
            display_name="WebChat",
        )
        manager = FakeSessionManager([session])
        manager._storage._transcripts[session.session_id] = [
            SimpleNamespace(role="system", content="runtime note"),
            SimpleNamespace(
                role="user",
                content="[2026-06-04T19:25+08:00 Thu Asia/Shanghai]\nLLM位置编码方式",
            ),
        ]
        ctx = make_ctx(session_manager=manager)

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        assert row["display_name"] == "WebChat"
        assert row["title"] == "LLM位置编码方式"

    @pytest.mark.asyncio
    async def test_list_webchat_title_extracts_json_text(self, dispatcher):
        session = FakeSession(session_key="agent:main:webchat:json-title")
        manager = FakeSessionManager([session])
        manager._storage._transcripts[session.session_id] = [
            SimpleNamespace(
                role="user",
                content=json.dumps({"text": "Agent PM面试清单"}, ensure_ascii=False),
            ),
        ]
        ctx = make_ctx(session_manager=manager)

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        assert res.payload["sessions"][0]["title"] == "Agent PM面试清单"

    @pytest.mark.asyncio
    async def test_list_webchat_title_skips_flattened_tool_result(self, dispatcher):
        session = FakeSession(
            session_key="agent:main:webchat:tool-result-title",
            display_name="WebChat",
        )
        manager = FakeSessionManager([session])
        manager._storage._transcripts[session.session_id] = [
            SimpleNamespace(
                role="user",
                content="[Tool result (call-1): internal result projection]",
            ),
            SimpleNamespace(role="user", content="Keep the visible request as the title"),
        ]
        ctx = make_ctx(session_manager=manager)

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        assert res.payload["sessions"][0]["title"] == "Keep the visible request as the..."

    @pytest.mark.asyncio
    async def test_list_contract_cli_current_tui_compatible_row(self, dispatcher):
        session = FakeSession(session_key="agent:main:cli:a1b2c3d4")
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        self._assert_contract_base(row)
        assert row["sessionKind"] == "chat"
        assert row["surface"] == "cli"
        assert row["conversationKind"] == "main"
        assert row["groupLabel"] == "CLI"
        assert row["interactive"] is False

    @pytest.mark.asyncio
    async def test_list_contract_main_agent_chat_row(self, dispatcher):
        session = FakeSession(session_key="agent:ops:main", agent_id="ops")
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        self._assert_contract_base(row)
        assert row["effectiveAgentId"] == "ops"
        assert row["sessionKind"] == "chat"
        assert row["surface"] == "unknown"
        assert row["conversationKind"] == "main"
        assert row["groupLabel"] == "Chats"
        assert row["interactive"] is False

    @pytest.mark.asyncio
    async def test_list_contract_direct_agent_chat_row(self, dispatcher):
        session = FakeSession(session_key="agent:main:direct:user-1")
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        self._assert_contract_base(row)
        assert row["sessionKind"] == "chat"
        assert row["surface"] == "unknown"
        assert row["conversationKind"] == "direct"
        assert row["groupLabel"] == "Chats"
        assert row["interactive"] is False

    @pytest.mark.asyncio
    async def test_list_classifies_custom_named_channel_sessions(self, dispatcher):
        # Operators name channels freely ("飞书", "slack-eng"); the session key
        # and last_channel carry that NAME, not the platform type. The view must
        # resolve it through the configured name->type map or every custom-named
        # channel's sessions land in the sidebar as unclassifiable "unknown".
        session = FakeSession(
            session_key="agent:main:飞书:direct:ou_demo_user",
            last_channel="飞书",
            last_to="ou_demo_user",
        )
        config = GatewayConfig(
            channels={
                "channels": [
                    {
                        "type": "feishu",
                        "name": "飞书",
                        "app_id": "cli_dummy",
                        "app_secret": "dummy",
                    }
                ]
            },
        )
        ctx = make_ctx(session_manager=FakeSessionManager([session]), config=config)

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        assert row["sessionKind"] == "channel"
        assert row["surface"] == "feishu"
        assert row["conversationKind"] == "direct"

    @pytest.mark.asyncio
    async def test_list_contract_slack_channel_thread_row(self, dispatcher):
        thread_id = "1717000000.000100"
        session = FakeSession(
            session_key=f"agent:main:slack:group:C123:thread:{thread_id}",
            last_channel="slack",
            last_to="C123",
            last_thread_id=thread_id,
        )
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        self._assert_contract_base(row)
        assert row["sessionKind"] == "channel"
        assert row["surface"] == "slack"
        assert row["conversationKind"] == "group"
        assert row["thread"] == {"id": thread_id, "kind": "thread"}
        assert row["channel"] is None
        assert row["channelContext"] == {
            "name": "slack",
            "id": "C123",
            "threadId": thread_id,
        }
        assert row["groupLabel"] == "Slack"
        assert row["interactive"] is False

    @pytest.mark.asyncio
    async def test_list_contract_preserves_legacy_channel_field(self, dispatcher):
        session = FakeSession(
            session_key="agent:main:slack:group:C123",
            channel="slack",
            last_to="C123",
        )
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        self._assert_contract_base(row)
        assert row["channel"] == "slack"
        assert row["channelContext"] == {"name": "slack", "id": "C123"}

    @pytest.mark.asyncio
    async def test_list_contract_telegram_topic_row(self, dispatcher):
        session = FakeSession(
            session_key="agent:main:telegram:group:chat-1:topic:topic-9",
            last_channel="telegram",
            last_to="chat-1",
            last_thread_id="topic-9",
        )
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        self._assert_contract_base(row)
        assert row["sessionKind"] == "channel"
        assert row["surface"] == "telegram"
        assert row["conversationKind"] == "group"
        assert row["thread"] == {"id": "topic-9", "kind": "topic"}
        assert row["groupLabel"] == "Telegram"

    @pytest.mark.asyncio
    async def test_list_contract_subagent_task_row(self, dispatcher):
        parent_key = "agent:main:webchat:default"
        session = FakeSession(
            session_key="agent:main:subagent:760b927a",
            parent_session_key=parent_key,
            spawned_by="task-123",
            derived_title="Analyze Issue #1130 search readiness",
            origin={
                "kind": "subagent",
                "spawnDepth": 1,
                "task": "Analyze Issue #1130 search readiness",
            },
        )
        manager = FakeSessionManager([session])
        manager._storage._agent_tasks[session.session_key] = [
            SimpleNamespace(
                task_id="task-123",
                status="running",
                queue_mode="followup",
                run_kind="subagent",
                source_kind="subagent",
                created_at=100,
                started_at=110,
                finished_at=None,
                terminal_reason=None,
            )
        ]
        ctx = make_ctx(session_manager=manager, task_runtime=None)

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        self._assert_contract_base(row)
        assert row["sessionKind"] == "task"
        assert row["surface"] == "subagent"
        assert row["title"] == "Analyze Issue #1130 search readiness"
        assert row["conversationKind"] == "unknown"
        assert row["runStatus"] == "running"
        assert row["interactive"] is False
        assert row["parent"] == {
            "key": parent_key,
            "taskId": "task-123",
            "spawnDepth": 1,
        }

    @pytest.mark.asyncio
    async def test_list_contract_run_status_matches_legacy_interrupted_state(self, dispatcher):
        session = FakeSession(session_key="agent:main:webchat:interrupted")
        manager = FakeSessionManager([session])
        manager._storage._agent_tasks[session.session_key] = [
            SimpleNamespace(
                task_id="task-abandoned",
                status="abandoned",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=100,
                started_at=110,
                finished_at=120,
                terminal_reason="process_restart",
            )
        ]
        ctx = make_ctx(session_manager=manager, task_runtime=None)

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        self._assert_contract_base(row)
        assert row["run_status"] == "interrupted"
        assert row["runStatus"] == "interrupted"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "session_key", ["cron:daily-summary", "cron:daily-summary:run:abc123"]
    )
    async def test_list_contract_cron_isolated_row(self, dispatcher, session_key):
        session = FakeSession(
            session_key=session_key,
            display_name="Daily summary",
            origin={
                "kind": "cron",
                "jobId": "daily-summary",
                "sessionTarget": "isolated",
            },
        )
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        self._assert_contract_base(row)
        assert row["sessionKind"] == "cron"
        assert row["surface"] == "cron"
        assert row["groupLabel"] == "Cron"
        assert row["interactive"] is True
        assert row["cron"] == {
            "jobId": "daily-summary",
            "sessionTarget": "isolated",
        }

    @pytest.mark.asyncio
    async def test_list_contract_cron_delivery_keeps_feishu_channel_identity(self, dispatcher):
        session_key = "agent:main:feishu:group:oc_123"
        session = FakeSession(
            session_key=session_key,
            last_channel="feishu",
            last_to="oc_123",
            origin={
                "kind": "channel",
                "cron": {
                    "jobId": "launch-check",
                    "sessionTarget": "session",
                    "targetSessionKey": session_key,
                },
            },
        )
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        self._assert_contract_base(row)
        assert row["sessionKind"] == "channel"
        assert row["surface"] == "feishu"
        assert row["conversationKind"] == "group"
        assert row["channel"] is None
        assert row["channelContext"] == {"name": "feishu", "id": "oc_123"}
        assert row["cron"] == {
            "jobId": "launch-check",
            "sessionTarget": "session",
            "targetSessionKey": session_key,
        }

    @pytest.mark.asyncio
    async def test_list_contract_legacy_agent_mismatch_uses_effective_agent(self, dispatcher):
        session = FakeSession(
            session_key="agent:kid-project:webchat:test",
            agent_id="main",
        )
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        self._assert_contract_base(row)
        assert row["agentId"] == "main"
        assert row["effectiveAgentId"] == "kid-project"
        assert row["sessionKind"] == "chat"
        assert row["surface"] == "webchat"
        assert row["conversationKind"] == "direct"
        assert row["interactive"] is True

    @pytest.mark.asyncio
    async def test_list_contract_unknown_fallback_row(self, dispatcher):
        session = FakeSession(
            session_key="legacy-weird-session",
            session_id="legacy-weird-session-id",
            status="running",
            display_name=None,
            origin=None,
        )
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        self._assert_contract_base(row)
        assert row["sessionKind"] == "unknown"
        assert row["surface"] == "unknown"
        assert row["conversationKind"] == "unknown"
        assert row["title"] == "legacy-weird-session"
        assert row["groupLabel"] == "Other"
        assert row["runStatus"] == "idle"
        assert row["interactive"] is False

    @pytest.mark.asyncio
    async def test_list_includes_source_and_delivery_metadata(self, dispatcher):
        session = FakeSession(
            session_key="agent:main:webchat:abc12345",
            display_name="WebChat",
            last_channel="slack",
            last_to="C123",
            last_account_id="acct-1",
            last_thread_id="1700.1",
            delivery_context={"channel_id": "C123"},
        )
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        assert row["agent_id"] == "main"
        assert row["display_name"] == "WebChat"
        assert row["source_kind"] == "webui"
        assert row["channel_kind"] == "slack"
        assert row["last_channel"] == "slack"
        assert row["last_to"] == "C123"
        assert row["delivery_context"] == {"channel_id": "C123"}

    @pytest.mark.asyncio
    async def test_list_exposes_persisted_active_task_without_runtime(self, dispatcher):
        session = FakeSession(session_key="agent:main:webchat:task-ledger")
        manager = FakeSessionManager([session])
        manager._storage._agent_tasks[session.session_key] = [
            SimpleNamespace(
                task_id="task-1",
                status="running",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=100,
                started_at=110,
                finished_at=None,
                terminal_reason=None,
            )
        ]
        ctx = make_ctx(session_manager=manager, task_runtime=None)

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        assert row["tasks"][0]["task_id"] == "task-1"
        assert row["active_task"]["task_id"] == "task-1"
        assert row["last_task"]["task_id"] == "task-1"
        assert row["run_status"] == "running"

    @pytest.mark.asyncio
    async def test_list_uses_active_task_activity_for_recents_sort_key(self, dispatcher):
        session = FakeSession(
            session_key="agent:main:webchat:active-sort",
            updated_at=100,
        )
        manager = FakeSessionManager([session])
        manager._storage._agent_tasks[session.session_key] = [
            SimpleNamespace(
                task_id="task-running",
                status="running",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=300,
                updated_at=450,
                started_at=400,
                finished_at=None,
                terminal_reason=None,
            )
        ]
        ctx = make_ctx(session_manager=manager, task_runtime=None)

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        assert row["runStatus"] == "running"
        assert row["lastActivityAt"] == 450
        assert row["updatedAt"] == 450
        assert row["updated_at"] == 100

    @pytest.mark.asyncio
    async def test_list_prefers_running_active_task_over_newer_queued_task(self, dispatcher):
        session = FakeSession(session_key="agent:main:webchat:running-priority")
        manager = FakeSessionManager([session])
        manager._storage._agent_tasks[session.session_key] = [
            SimpleNamespace(
                task_id="task-running",
                status="running",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=100,
                started_at=110,
                finished_at=None,
                terminal_reason=None,
            ),
            SimpleNamespace(
                task_id="task-queued",
                status="queued",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=200,
                started_at=None,
                finished_at=None,
                terminal_reason=None,
            ),
        ]
        ctx = make_ctx(session_manager=manager, task_runtime=None)

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        assert row["active_task"]["task_id"] == "task-running"
        assert row["run_status"] == "running"

    @pytest.mark.asyncio
    async def test_list_prefers_oldest_queued_task_as_fifo_foreground(self, dispatcher):
        session = FakeSession(session_key="agent:main:webchat:queued-fifo")
        manager = FakeSessionManager([session])
        manager._storage._agent_tasks[session.session_key] = [
            SimpleNamespace(
                task_id="task-first",
                status="queued",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=100,
                started_at=None,
                finished_at=None,
                terminal_reason=None,
            ),
            SimpleNamespace(
                task_id="task-second",
                status="queued",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=200,
                started_at=None,
                finished_at=None,
                terminal_reason=None,
            ),
        ]
        ctx = make_ctx(session_manager=manager, task_runtime=None)

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        row = res.payload["sessions"][0]
        assert row["active_task"]["task_id"] == "task-first"
        assert row["run_status"] == "queued"

    @pytest.mark.asyncio
    async def test_list_batches_persisted_task_state_for_visible_sessions(self, dispatcher):
        one = FakeSession(session_key="agent:main:webchat:one")
        two = FakeSession(session_key="agent:main:webchat:two")
        manager = FakeSessionManager([one, two])
        manager._storage._agent_tasks[one.session_key] = [
            SimpleNamespace(
                task_id="task-one",
                status="running",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=100,
                started_at=110,
                finished_at=None,
                terminal_reason=None,
            )
        ]
        manager._storage._agent_tasks[two.session_key] = [
            SimpleNamespace(
                task_id="task-two",
                status="succeeded",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=90,
                started_at=95,
                finished_at=120,
                terminal_reason="completed",
            )
        ]
        ctx = make_ctx(session_manager=manager, task_runtime=None)

        res = await dispatcher.dispatch("r1", "sessions.list", None, ctx)

        assert res.ok is True
        by_key = {row["key"]: row for row in res.payload["sessions"]}
        assert by_key[one.session_key]["active_task"]["task_id"] == "task-one"
        assert by_key[two.session_key]["last_task"]["task_id"] == "task-two"
        assert manager._storage.list_agent_tasks_for_sessions_calls == [
            (one.session_key, two.session_key)
        ]
        assert manager._storage.list_agent_tasks_calls == []


class TestSessionsSend:
    # This background-turn lifecycle contract waits on a real two-second
    # terminal-event budget. Keep it out of the xdist pool so saturated
    # Windows workers cannot starve the durable runner before it emits.
    @pytest.mark.ci_serial
    @pytest.mark.asyncio
    async def test_direct_send_rejects_dropping_durable_runner(
        self,
        dispatcher,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from opensquilla.session.manager import SessionManager

        storage = await SessionStorage.open(str(tmp_path / "send-dropping-runner.db"))
        manager = SessionManager(storage, inject_time_prefix=False)
        session = await manager.create(
            session_key="agent:main:webchat:send-dropping-runner",
            agent_id="main",
        )
        terminal = asyncio.Event()

        class DroppingRunner:
            called = False

            async def run(self, *_args: Any, **_kwargs: Any):
                self.called = True
                yield DoneEvent(text="must not run")

        async def _emit(
            _ctx: RpcContext,
            _session_key: str,
            event_name: str,
            _payload: dict[str, Any],
        ) -> None:
            if event_name == "session.event.error":
                terminal.set()

        runner = DroppingRunner()
        monkeypatch.setattr(rpc_sessions, "_send_prepared_to_subscribers", _emit)
        try:
            response = await dispatcher.dispatch(
                "r-send-dropping-runner",
                "sessions.send",
                {"key": session.session_key, "message": "must remain fenced"},
                make_ctx(
                    session_manager=manager,
                    task_runtime=None,
                    turn_runner=runner,
                ),
            )
            await asyncio.wait_for(terminal.wait(), timeout=2.0)
        finally:
            await storage.close()

        assert response.ok is True
        assert runner.called is False

    @pytest.mark.asyncio
    async def test_direct_send_serializes_generation_reset_without_error(
        self,
        dispatcher,
        monkeypatch,
    ):
        session = FakeSession(session_key="agent:main:webchat:direct-generation-reset")
        manager = FakeSessionManager([session])
        emitted: list[tuple[str, str, dict[str, Any]]] = []

        async def emit(
            _ctx: RpcContext,
            session_key: str,
            event_name: str,
            payload: dict[str, Any],
        ) -> None:
            emitted.append((session_key, event_name, payload))

        class ResetRunner:
            async def run(self, _message: str, _session_key: str, **kwargs: Any):
                yield AnswerGenerationResetEvent(
                    turn_id=kwargs["root_turn_id"],
                    assistant_message_id="assistant-direct-1",
                    old_generation_epoch=0,
                    new_generation_epoch=1,
                    safe_reason="direct fallback",
                    sequence=12,
                    terminal_error_message="INTERNAL_ONLY_MESSAGE",
                    terminal_error_code="INTERNAL_ONLY_CODE",
                    terminal_failure_kind="INTERNAL_ONLY_KIND",
                )
                yield DoneEvent()

        monkeypatch.setattr(rpc_sessions, "_send_prepared_to_subscribers", emit)
        ctx = make_ctx(
            session_manager=manager,
            task_runtime=None,
            turn_runner=ResetRunner(),
        )

        response = await dispatcher.dispatch(
            "direct-generation-reset",
            "sessions.send",
            {"key": session.session_key, "message": "hello"},
            ctx,
        )
        task = get_agent_task_registry().get(session.session_key)
        if task is not None:
            await task

        assert response.ok is True
        reset_events = [
            (event_name, payload)
            for _session_key, event_name, payload in emitted
            if event_name == "session.event.answer_generation_reset"
        ]
        assert len(reset_events) == 1
        event_name, payload = reset_events[0]
        assert event_name == "session.event.answer_generation_reset"
        assert payload["turn_id"] == response.payload["turn_id"]
        assert payload["assistant_message_id"] == "assistant-direct-1"
        assert payload["old_generation_epoch"] == 0
        assert payload["new_generation_epoch"] == 1
        assert payload["sequence"] == 12
        assert "terminal_error_message" not in payload
        assert "terminal_error_code" not in payload
        assert "terminal_failure_kind" not in payload
        assert not any(
            event_name == "session.event.error"
            for _session_key, event_name, _payload in emitted
        )

    @pytest.mark.asyncio
    async def test_direct_send_terminal_reset_is_one_public_terminal_and_drains(
        self,
        dispatcher,
        monkeypatch,
    ):
        session = FakeSession(session_key="agent:main:webchat:direct-terminal-reset")
        manager = FakeSessionManager([session])
        emitted: list[tuple[str, str, dict[str, Any]]] = []
        drained = False

        async def emit(
            _ctx: RpcContext,
            session_key: str,
            event_name: str,
            payload: dict[str, Any],
        ) -> None:
            emitted.append((session_key, event_name, payload))

        class TerminalResetRunner:
            async def run(self, _message: str, _session_key: str, **kwargs: Any):
                nonlocal drained
                yield AnswerGenerationResetEvent(
                    turn_id=kwargs["root_turn_id"],
                    assistant_message_id="assistant-direct-terminal",
                    old_generation_epoch=1,
                    new_generation_epoch=2,
                    safe_reason="fixed provider final failure",
                    sequence=13,
                    terminal=True,
                    terminal_text_snapshot=(
                        "The fixed model could not complete this answer."
                    ),
                    terminal_error_message="INTERNAL_ONLY_MESSAGE",
                    terminal_error_code="INTERNAL_ONLY_CODE",
                    terminal_failure_kind="INTERNAL_ONLY_KIND",
                )
                await asyncio.sleep(0.01)
                drained = True

        monkeypatch.setattr(rpc_sessions, "_send_prepared_to_subscribers", emit)
        ctx = make_ctx(
            session_manager=manager,
            task_runtime=None,
            turn_runner=TerminalResetRunner(),
        )

        response = await dispatcher.dispatch(
            "direct-terminal-reset",
            "sessions.send",
            {"key": session.session_key, "message": "hello"},
            ctx,
        )
        task = get_agent_task_registry().get(session.session_key)
        if task is not None:
            await task

        assert response.ok is True
        assert drained is True
        terminal_events = [
            (event_name, payload)
            for _session_key, event_name, payload in emitted
            if event_name
            in {
                "session.event.answer_generation_reset",
                "session.event.done",
                "session.event.error",
            }
        ]
        assert [event_name for event_name, _payload in terminal_events] == [
            "session.event.answer_generation_reset"
        ]
        payload = terminal_events[0][1]
        assert payload["terminal"] is True
        assert "terminal_error_message" not in payload
        assert "terminal_error_code" not in payload
        assert "terminal_failure_kind" not in payload
        assert not any(role == "system" for _key, role, _content in manager.created_messages)

    @pytest.mark.asyncio
    async def test_direct_send_projects_terminal_reset_for_capable_and_legacy_clients(
        self,
        dispatcher,
    ):
        session = FakeSession(session_key="agent:main:webchat:direct-cap-projection")
        manager = FakeSessionManager([session])

        class TerminalResetRunner:
            async def run(self, _message: str, _session_key: str, **kwargs: Any):
                yield AnswerGenerationResetEvent(
                    turn_id=kwargs["root_turn_id"],
                    assistant_message_id="assistant-direct-projection",
                    old_generation_epoch=1,
                    new_generation_epoch=2,
                    safe_reason="fixed provider final failure",
                    sequence=14,
                    terminal=True,
                    terminal_text_snapshot="The model could not complete this answer.",
                    terminal_error_message="INTERNAL_ONLY_MESSAGE",
                    terminal_error_code="INTERNAL_ONLY_CODE",
                    terminal_failure_kind="INTERNAL_ONLY_KIND",
                )

        capable_socket = _CaptureSocket()
        legacy_socket = _CaptureSocket()
        capable = WsConnection(
            conn_id="direct-capable",
            ws=capable_socket,  # type: ignore[arg-type]
            client_caps=frozenset({ANSWER_GENERATION_RESET_CAPABILITY}),
        )
        legacy = WsConnection(
            conn_id="direct-legacy",
            ws=legacy_socket,  # type: ignore[arg-type]
        )
        subscriptions = SubscriptionManager()
        subscriptions.subscribe_messages(capable.conn_id, session.session_key)
        subscriptions.subscribe_messages(legacy.conn_id, session.session_key)
        registry = get_registry()
        registry.register(capable)
        registry.register(legacy)
        ctx = make_ctx(
            session_manager=manager,
            task_runtime=None,
            turn_runner=TerminalResetRunner(),
            conn_id=capable.conn_id,
            subscription_manager=subscriptions,
        )
        try:
            response = await dispatcher.dispatch(
                "direct-cap-projection",
                "sessions.send",
                {"key": session.session_key, "message": "hello"},
                ctx,
            )
            task = get_agent_task_registry().get(session.session_key)
            if task is not None:
                await task
        finally:
            registry.unregister(capable.conn_id)
            registry.unregister(legacy.conn_id)

        assert response.ok is True
        terminal_names = {
            "session.event.answer_generation_reset",
            "session.event.done",
            "session.event.error",
        }
        capable_terminal = [
            frame
            for frame in capable_socket.event_frames()
            if frame["event"] in terminal_names
        ]
        legacy_terminal = [
            frame
            for frame in legacy_socket.event_frames()
            if frame["event"] in terminal_names
        ]
        assert [frame["event"] for frame in capable_terminal] == [
            "session.event.answer_generation_reset"
        ]
        assert [frame["event"] for frame in legacy_terminal] == [
            "session.event.error"
        ]
        assert (
            capable_terminal[0]["payload"]["stream_seq"]
            == legacy_terminal[0]["payload"]["stream_seq"]
        )
        assert legacy_terminal[0]["payload"]["message"] == (
            "The model could not complete this answer."
        )
        for frame in (*capable_terminal, *legacy_terminal):
            assert "terminal_error_message" not in frame["payload"]
            assert "terminal_error_code" not in frame["payload"]
            assert "terminal_failure_kind" not in frame["payload"]

    @pytest.mark.asyncio
    async def test_context_bound_wrapper_timeout_does_not_append_second_terminal(
        self,
        dispatcher,
        monkeypatch,
    ):
        session = FakeSession(session_key="agent:main:webchat:context-bound-timeout")
        manager = FakeSessionManager([session])
        emitted: list[tuple[str, str, dict[str, Any]]] = []

        async def emit(
            _ctx: RpcContext,
            session_key: str,
            event_name: str,
            payload: dict[str, Any],
        ) -> None:
            emitted.append((session_key, event_name, payload))

        class DelayedCanonicalRunner:
            context_bound = True

            async def run(self, _message: str, _session_key: str, **kwargs: Any):
                await asyncio.sleep(0.04)
                yield AnswerGenerationResetEvent(
                    turn_id=kwargs["root_turn_id"],
                    assistant_message_id="assistant-context-bound",
                    old_generation_epoch=0,
                    new_generation_epoch=1,
                    safe_reason="canonical ensemble takeover",
                    sequence=3,
                )
                yield DoneEvent(text="fixed answer")

        monkeypatch.setattr(rpc_sessions, "_send_prepared_to_subscribers", emit)
        ctx = make_ctx(
            session_manager=manager,
            task_runtime=None,
            turn_runner=DelayedCanonicalRunner(),
            config=GatewayConfig(
                    agent_stream_idle_timeout_seconds=0.001,
                agent_stream_heartbeat_interval_seconds=0.0,
            ),
        )

        response = await dispatcher.dispatch(
            "context-bound-timeout",
            "sessions.send",
            {"key": session.session_key, "message": "hello"},
            ctx,
        )
        task = get_agent_task_registry().get(session.session_key)
        if task is not None:
            await task

        assert response.ok is True
        terminal_events = [
            event_name
            for _session_key, event_name, _payload in emitted
            if event_name
            in {
                "session.event.answer_generation_reset",
                "session.event.done",
                "session.event.error",
            }
        ]
        assert terminal_events == [
            "session.event.answer_generation_reset",
            "session.event.done",
        ]
        assert not any(event_name == "session.event.error" for _, event_name, _ in emitted)
        assert not any(role == "system" for _key, role, _content in manager.created_messages)

    @pytest.mark.asyncio
    async def test_send_valid(self, dispatcher, ctx_with_sessions, session):
        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {"key": session.session_key, "message": "hello"},
            ctx_with_sessions,
        )
        assert res.ok is True
        assert ctx_with_sessions.session_manager.applied_intents == [
            (session.session_key, "continue")
        ]

    @pytest.mark.asyncio
    async def test_owner_existing_safe_session_uses_global_full_default(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ):
        unavailable = CapabilityReport(
            available=False,
            backend="windows_default",
            platform="win32",
            code="backend_unavailable",
            reason="not available",
            setup_supported=True,
            restart_required=False,
            probe_version=1,
            capabilities=frozenset(),
        )

        async def report(_config):
            return unavailable

        monkeypatch.setattr(
            "opensquilla.gateway.admission_preparation.current_sandbox_capability_report", report
        )
        session = FakeSession(
            session_key="agent:main:webchat:safe-fallback",
            origin={
                "sandbox_run_context": {
                    "run_mode": "safe",
                    "workspace": "/workspace",
                }
            },
        )

        class RecordingTaskRuntime:
            def __init__(self) -> None:
                self.enqueue_calls: list[dict[str, Any]] = []

            async def enqueue(self, envelope, message: str, **kwargs: Any):
                self.enqueue_calls.append({"envelope": envelope, "message": message, **kwargs})
                return SimpleNamespace(
                    task_id="task-safe-fallback",
                    session_key=envelope.session_key,
                    status="queued",
                )

        runtime = RecordingTaskRuntime()
        ctx = make_ctx(
            session_manager=FakeSessionManager([session]),
            task_runtime=runtime,
        )
        result = await rpc_sessions._handle_sessions_send_contract(
            {"key": session.session_key, "message": "hello"},
            ctx,
        )

        assert result["task_id"] == "task-safe-fallback"
        assert len(runtime.enqueue_calls) == 1
        accepted = runtime.enqueue_calls[0]
        assert accepted["envelope"].metadata["run_mode"] == "full"
        assert accepted["accepted_run_mode_override"].run_mode is RunMode.FULL
        assert session.origin["sandbox_run_context"]["run_mode"] == "safe"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "source_hint",
        [
            None,
            {"caller_kind": "web", "channel_kind": "web"},
            {"caller_kind": "cli", "channel_kind": "cli"},
        ],
    )
    async def test_guest_safe_send_never_soft_lands_to_host(
        self,
        monkeypatch: pytest.MonkeyPatch,
        source_hint: dict[str, str] | None,
    ):
        unavailable = CapabilityReport(
            available=False,
            backend="windows_default",
            platform="win32",
            code="backend_unavailable",
            reason="not available",
            setup_supported=True,
            restart_required=False,
            probe_version=1,
            capabilities=frozenset(),
        )

        async def report(_config):
            return unavailable

        monkeypatch.setattr(
            "opensquilla.gateway.admission_preparation.current_sandbox_capability_report", report
        )
        session = FakeSession(session_key="agent:main:webchat:guest-no-fallback")
        guest = Principal(
            role="operator",
            scopes=frozenset(["operator.read", "operator.write"]),
            is_owner=False,
            authenticated=False,
            auth_state="guest",
        )
        ctx = make_ctx(
            session_manager=FakeSessionManager([session]),
            task_runtime=None,
            principal=guest,
        )

        params: dict[str, Any] = {"key": session.session_key, "message": "hello"}
        if source_hint is not None:
            params["_source"] = source_hint
        with pytest.raises(rpc_sessions.RpcHandlerError) as raised:
            await rpc_sessions._handle_sessions_send_contract(params, ctx)

        assert raised.value.code == "SANDBOX_UNAVAILABLE"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("auth_state", ["guest", "invalid"])
    async def test_unauthenticated_ingress_uses_guest_workspace_and_hard_tool_allowlist(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        auth_state: str,
    ) -> None:
        available = CapabilityReport(
            available=True,
            backend="windows_default",
            platform="win32",
            code="ready",
            reason="ready",
            setup_supported=True,
            restart_required=False,
            probe_version=1,
            capabilities=frozenset(
                {"process", "filesystem-worker", "denyWriteCarveout", "authorityDenyRead"}
            ),
        )

        async def report(_config):
            return available

        class RecordingTaskRuntime:
            def __init__(self) -> None:
                self.enqueue_calls: list[dict[str, Any]] = []

            async def enqueue(self, envelope, message: str, **kwargs: Any):
                self.enqueue_calls.append({"envelope": envelope, "message": message, **kwargs})
                return SimpleNamespace(
                    task_id="task-guest-managed-workspace",
                    session_key=envelope.session_key,
                    status="queued",
                )

        monkeypatch.setattr(
            "opensquilla.gateway.admission_preparation.current_sandbox_capability_report", report
        )
        configured_workspace = tmp_path / "real-project"
        configured_workspace.mkdir()
        state_dir = tmp_path / "state"
        config = GatewayConfig(
            workspace_dir=str(configured_workspace),
            state_dir=str(state_dir),
        )
        session = FakeSession(session_key="agent:main:webchat:guest-ingress")
        runtime = RecordingTaskRuntime()
        guest = Principal(
            role="operator",
            scopes=frozenset(["operator.read", "operator.write"]),
            is_owner=False,
            authenticated=False,
            auth_state=auth_state,
        )
        ctx = make_ctx(
            session_manager=FakeSessionManager([session]),
            task_runtime=runtime,
            principal=guest,
            config=config,
        )

        if auth_state == "invalid":
            with pytest.raises(RpcHandlerError) as rejected:
                await rpc_sessions._handle_sessions_send_contract(
                    {"key": session.session_key, "message": "hello"}, ctx,
                )
            assert rejected.value.code == "UNAUTHORIZED"
            assert rejected.value.accepted is False
            assert runtime.enqueue_calls == []
            return

        await rpc_sessions._handle_sessions_send_contract(
            {"key": session.session_key, "message": "hello"},
            ctx,
        )

        envelope = runtime.enqueue_calls[0]["envelope"]
        tool_context = tool_context_from_envelope(
            envelope,
            is_owner=False,
            workspace_dir=str(configured_workspace),
        )
        managed_root = state_dir.with_name(f"{state_dir.name}-guest-workspaces")
        effective_workspace = Path(tool_context.workspace_dir or "")
        assert effective_workspace != configured_workspace.resolve()
        assert effective_workspace.parent.parent == managed_root.resolve()
        assert effective_workspace.name == "workspace"
        assert tool_context.guest_safe is True
        assert tool_context.allowed_tools == set(guest_safe_tool_allowlist())
        assert "sessions_send" not in tool_context.allowed_tools
        assert "exec_command" not in tool_context.allowed_tools

        cleanup_guest_profile_root(
            envelope.metadata["guest_profile_root"],
            managed_root=managed_root,
        )

    @pytest.mark.asyncio
    async def test_guest_scratch_boundary_failure_is_a_stable_rpc_error(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ):
        available = CapabilityReport(
            available=True,
            backend="windows_default",
            platform="win32",
            code="ready",
            reason="ready",
            setup_supported=True,
            restart_required=False,
            probe_version=1,
            capabilities=frozenset(
                {"process", "filesystem-worker", "denyWriteCarveout", "authorityDenyRead"}
            ),
        )

        async def report(_config):
            return available

        def fail_profile(*_args, **_kwargs):
            raise GuestProfileBoundaryError(
                "GUEST_DEFAULT_WORKSPACE_UNSAFE: guest scratch directory is retargeted"
            )

        monkeypatch.setattr(
            "opensquilla.gateway.admission_preparation.current_sandbox_capability_report", report
        )
        monkeypatch.setattr(rpc_sessions, "_guest_profile_for_principal", fail_profile)
        session = FakeSession(session_key="agent:main:webchat:guest-boundary")
        guest = Principal(
            role="operator",
            scopes=frozenset(["operator.read", "operator.write"]),
            is_owner=False,
            authenticated=False,
            auth_state="guest",
        )
        ctx = make_ctx(
            session_manager=FakeSessionManager([session]),
            task_runtime=None,
            principal=guest,
            config=GatewayConfig(
                workspace_dir=str(tmp_path / "workspace"),
                ),
        )

        with pytest.raises(rpc_sessions.RpcHandlerError) as raised:
            await rpc_sessions._handle_sessions_send_contract(
                {"key": session.session_key, "message": "hello"},
                ctx,
            )

        assert raised.value.code == "GUEST_DEFAULT_WORKSPACE_UNSAFE"

    @pytest.mark.asyncio
    async def test_legacy_direct_send_holds_registry_admission_through_register(
        self,
        dispatcher,
        monkeypatch: pytest.MonkeyPatch,
    ):
        session = FakeSession(session_key="agent:main:webchat:legacy-direct-admission")
        manager = FakeSessionManager([session])
        runner = _RecordingTurnRunner()
        ctx = make_ctx(
            session_manager=manager,
            task_runtime=None,
            turn_runner=runner,
        )
        registry = get_agent_task_registry()
        admission_attempted = asyncio.Event()
        append_called = asyncio.Event()
        original_admission = registry.admission
        original_append = manager.append_message
        original_register = registry.register
        admission_active = False

        @asynccontextmanager
        async def observed_admission(session_key: str) -> AsyncIterator[None]:
            nonlocal admission_active
            admission_attempted.set()
            async with original_admission(session_key):
                admission_active = True
                try:
                    yield
                finally:
                    admission_active = False

        async def observed_append(*args: Any, **kwargs: Any) -> Any:
            append_called.set()
            return await original_append(*args, **kwargs)

        def observed_register(
            session_key: str,
            task: asyncio.Task,
            **kwargs: Any,
        ) -> None:
            assert admission_active is True
            original_register(session_key, task, **kwargs)

        monkeypatch.setattr(registry, "admission", observed_admission)
        monkeypatch.setattr(registry, "register", observed_register)
        monkeypatch.setattr(manager, "append_message", observed_append)
        admission_lock = registry._admission_locks.setdefault(
            session.session_key,
            asyncio.Lock(),
        )

        async with admission_lock:
            sending = asyncio.create_task(
                dispatcher.dispatch(
                    "r-legacy-direct-admission",
                    "sessions.send",
                    {"key": session.session_key, "message": "hello"},
                    ctx,
                )
            )
            admission_wait = asyncio.create_task(admission_attempted.wait())
            append_wait = asyncio.create_task(append_called.wait())
            done, _pending = await asyncio.wait(
                {admission_wait, append_wait},
                timeout=2.0,
                return_when=asyncio.FIRST_COMPLETED,
            )
            assert admission_wait in done
            assert append_wait not in done
            assert sending.done() is False

        response = await asyncio.wait_for(sending, timeout=2.0)
        background = registry.get(session.session_key)
        if background is not None:
            await background
        admission_wait.cancel()
        append_wait.cancel()

        assert response.ok is True

    @pytest.mark.asyncio
    async def test_send_apply_intent_waits_for_session_lock(self, dispatcher, session):
        manager = FakeSessionManager([session])
        turn_runner = _RecordingTurnRunner()
        lock = turn_runner._get_session_lock(session.session_key)
        await lock.acquire()
        ctx = make_ctx(session_manager=manager, turn_runner=turn_runner)

        send_task = asyncio.create_task(
            dispatcher.dispatch(
                "r1",
                "sessions.send",
                {"key": session.session_key, "message": "hello"},
                ctx,
            )
        )
        await asyncio.sleep(0)

        assert manager.applied_intents == []
        assert send_task.done() is False

        lock.release()
        res = await send_task
        background = get_agent_task_registry().get(session.session_key)
        if background is not None:
            await background

        assert res.ok is True
        assert manager.applied_intents == [(session.session_key, "continue")]

    @pytest.mark.asyncio
    async def test_send_preserves_persisted_message_on_context_budget_terminal_error(
        self, dispatcher, session
    ):
        class _BudgetErrorTurnRunner(_RecordingTurnRunner):
            async def run(self, message: str, session_key: str, **kwargs):
                self.run_calls.append({"message": message, "session_key": session_key, **kwargs})
                yield ErrorEvent(
                    message='{"fallback_reason":"provider_request_budget_exhausted"}',
                    code="provider_request_budget_exhausted",
                )

        manager = FakeSessionManager([session])
        runner = _BudgetErrorTurnRunner()
        ctx = make_ctx(session_manager=manager, turn_runner=runner)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {"key": session.session_key, "message": "keep this overlong input"},
            ctx,
        )
        task = get_agent_task_registry().get(session.session_key)
        if task is not None:
            await task

        assert res.ok is True
        assert manager.created_messages == [
            (session.session_key, "user", "keep this overlong input")
        ]
        assert manager.removed_messages == []

    @pytest.mark.asyncio
    async def test_send_passes_persisted_user_message_id_to_task_runtime(self, dispatcher, session):
        class RecordingTaskRuntime:
            def __init__(self) -> None:
                self.enqueue_calls: list[dict[str, Any]] = []

            async def enqueue(self, envelope, message: str, **kwargs: Any):
                self.enqueue_calls.append({"envelope": envelope, "message": message, **kwargs})
                return SimpleNamespace(
                    task_id="task-1",
                    session_key=envelope.session_key,
                    status="queued",
                )

        runtime = RecordingTaskRuntime()
        manager = FakeSessionManager([session])
        ctx = make_ctx(session_manager=manager, task_runtime=runtime)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {"key": session.session_key, "message": "hello"},
            ctx,
        )

        assert res.ok is True
        assert runtime.enqueue_calls[0]["persisted_user_message_id"] == "msg-1"
        assert (
            runtime.enqueue_calls[0]["envelope"].metadata.get("persisted_user_message_id") is None
        )

    @pytest.mark.asyncio
    async def test_send_returns_stable_turn_and_surface_identity(self, dispatcher, session):
        class RecordingTaskRuntime:
            def __init__(self) -> None:
                self.envelope = None
                self.turn_id = None

            async def enqueue(self, envelope, message: str, **kwargs: Any):
                self.envelope = envelope
                self.turn_id = kwargs["task_id"]
                return SimpleNamespace(
                    task_id=self.turn_id,
                    session_key=envelope.session_key,
                    status="queued",
                )

        runtime = RecordingTaskRuntime()
        manager = FakeSessionManager([session])
        ctx = make_ctx(session_manager=manager, task_runtime=runtime)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {
                "key": session.session_key,
                "message": "hello",
                "clientMessageId": "client-msg-1",
                "surfaceId": "tui:process-1",
            },
            ctx,
        )

        assert res.ok is True
        assert res.payload == {
            "status": "accepted",
            "key": session.session_key,
            "session_key": session.session_key,
            "session_id": session.session_id,
            "task_id": runtime.turn_id,
            "turn_id": runtime.turn_id,
            "client_message_id": "client-msg-1",
            "user_message_id": "msg-1",
            "surface_id": "tui:process-1",
        }
        assert runtime.envelope.metadata["client_message_id"] == "client-msg-1"
        assert runtime.envelope.metadata["surface_id"] == "tui:process-1"
        assert isinstance(runtime.turn_id, str) and runtime.turn_id

    @pytest.mark.asyncio
    async def test_send_collect_keeps_preallocated_turn_identity(self, dispatcher, session):
        from opensquilla.gateway.routing import RouteEnvelope, SourceKind
        from opensquilla.gateway.task_runtime import TaskRuntime

        class RuntimeStorage:
            def __init__(self) -> None:
                self.records: dict[str, AgentTaskRecord] = {}
                self.turn_context_updates: list[tuple[str, str, dict[str, Any]]] = []
                self.owner_cas_calls: list[tuple[str | None, int | None]] = []
                self.activation_claims: list[str] = []

            async def claim_activation_permit(self, task_id: str, **kwargs: Any) -> None:
                assert kwargs["session_key"] == session.session_key
                assert kwargs["session_id"] == session.session_id
                assert kwargs["session_epoch"] == session.epoch
                assert kwargs["authorization_revision"] == 1
                assert kwargs["permission_fingerprint"]
                self.activation_claims.append(task_id)

            async def create_agent_task(
                self,
                record: AgentTaskRecord,
                *,
                expected_session_id: str | None = None,
                expected_session_epoch: int | None = None,
            ) -> None:
                self.owner_cas_calls.append(
                    (expected_session_id, expected_session_epoch)
                )
                self.records[record.task_id] = record

            async def update_agent_task(self, task_id: str, **kwargs: Any) -> None:
                record = self.records[task_id]
                for key, value in kwargs.items():
                    if hasattr(record, key):
                        object.__setattr__(record, key, value)

            async def get_agent_task(self, task_id: str) -> AgentTaskRecord | None:
                return self.records.get(task_id)

            async def list_agent_tasks(self, **_kwargs: Any) -> list[AgentTaskRecord]:
                return list(self.records.values())

            async def update_transcript_turn_context(
                self,
                session_key: str,
                message_id: str,
                context: dict[str, Any],
            ) -> bool:
                self.turn_context_updates.append((session_key, message_id, dict(context)))
                return True

        blocker_started = asyncio.Event()
        release_blocker = asyncio.Event()
        runs: list[tuple[str, str]] = []

        async def handler(run: Any) -> None:
            runs.append((run.task_id, run.message))
            if run.message == "blocker":
                blocker_started.set()
                await release_blocker.wait()

        runtime_storage = RuntimeStorage()
        runtime = TaskRuntime(
            storage=runtime_storage,
            turn_handler=handler,
            max_concurrency=1,
        )
        blocker_envelope = RouteEnvelope(
            source_kind=SourceKind.WEB,
            source_name="test",
            agent_id="main",
            session_key=session.session_key,
            input_provenance={"kind": "test"},
        )
        blocker = await runtime.enqueue(blocker_envelope, "blocker")
        await asyncio.wait_for(blocker_started.wait(), timeout=2.0)

        manager = FakeSessionManager([session])
        ctx = make_ctx(session_manager=manager, task_runtime=runtime)
        first = await dispatcher.dispatch(
            "r-collect-1",
            "sessions.send",
            {
                "key": session.session_key,
                "message": "first",
                "queueMode": "collect",
                "clientRequestId": "request-collect-1",
                "clientMessageId": "client-collect-1",
            },
            ctx,
        )
        second = await dispatcher.dispatch(
            "r-collect-2",
            "sessions.send",
            {
                "key": session.session_key,
                "message": "second",
                "queueMode": "collect",
                "clientRequestId": "request-collect-2",
                "clientMessageId": "client-collect-2",
            },
            ctx,
        )

        assert first.ok is True
        assert second.ok is True
        assert first.payload["task_id"] == first.payload["turn_id"]
        assert second.payload["task_id"] == second.payload["turn_id"]
        assert second.payload["turn_id"] == first.payload["turn_id"]
        assert runtime_storage.owner_cas_calls == [
            (None, None),
            (session.session_id, session.epoch),
        ]
        assert runtime_storage.turn_context_updates[-1][2] == {
            "turn_id": first.payload["turn_id"],
            "client_request_id": "request-collect-2",
            "client_message_id": "client-collect-2",
            "surface_id": "web:test-conn",
            "intent": "send",
            "disposition": "queued",
            "target_turn_id": first.payload["turn_id"],
            "revision": 2,
        }

        release_blocker.set()
        await runtime.wait(blocker.task_id, timeout=2.0)
        await runtime.wait(first.payload["task_id"], timeout=2.0)
        completed = runtime_storage.records[first.payload["task_id"]]
        assert completed.status == AgentTaskStatus.SUCCEEDED, completed
        assert runs == [
            (blocker.task_id, "blocker"),
            (first.payload["task_id"], "first\nsecond"),
        ]
        assert runtime_storage.activation_claims == [first.payload["task_id"]]

    @pytest.mark.asyncio
    async def test_send_marks_empty_transcript_as_fresh_user_session(self, dispatcher, session):
        class RecordingTaskRuntime:
            def __init__(self) -> None:
                self.enqueue_calls: list[dict[str, Any]] = []

            async def enqueue(self, envelope, message: str, **kwargs: Any):
                self.enqueue_calls.append({"envelope": envelope, "message": message, **kwargs})
                return SimpleNamespace(
                    task_id="task-1",
                    session_key=envelope.session_key,
                    status="queued",
                )

        runtime = RecordingTaskRuntime()
        manager = FakeSessionManager([session])
        manager.transcript = []
        ctx = make_ctx(session_manager=manager, task_runtime=runtime)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {"key": session.session_key, "message": "hello"},
            ctx,
        )

        assert res.ok is True
        assert runtime.enqueue_calls[0]["fresh_user_session"] is True

    @pytest.mark.asyncio
    async def test_send_marks_non_empty_transcript_as_not_fresh_user_session(
        self, dispatcher, session
    ):
        class RecordingTaskRuntime:
            def __init__(self) -> None:
                self.enqueue_calls: list[dict[str, Any]] = []

            async def enqueue(self, envelope, message: str, **kwargs: Any):
                self.enqueue_calls.append({"envelope": envelope, "message": message, **kwargs})
                return SimpleNamespace(
                    task_id="task-1",
                    session_key=envelope.session_key,
                    status="queued",
                )

        runtime = RecordingTaskRuntime()
        manager = FakeSessionManager([session])
        manager.transcript = [SimpleNamespace(role="user", content="previous")]
        ctx = make_ctx(session_manager=manager, task_runtime=runtime)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {"key": session.session_key, "message": "hello"},
            ctx,
        )

        assert res.ok is True
        assert runtime.enqueue_calls[0]["fresh_user_session"] is False

    @pytest.mark.asyncio
    async def test_send_persists_source_run_mode_to_session(self, dispatcher):
        class RecordingTaskRuntime:
            def __init__(self) -> None:
                self.enqueue_calls: list[dict[str, Any]] = []

            async def enqueue(self, envelope, message: str, **kwargs: Any):
                self.enqueue_calls.append({"envelope": envelope, "message": message, **kwargs})
                return SimpleNamespace(
                    task_id="task-1",
                    session_key=envelope.session_key,
                    status="queued",
                )

        class UpdatingFakeSessionManager(FakeSessionManager):
            def __init__(self, sessions: list[FakeSession]) -> None:
                super().__init__(sessions)
                self.updates: list[tuple[str, dict[str, Any]]] = []

            async def update(self, session_key: str, **fields: Any):
                self.updates.append((session_key, fields))
                session = await self._storage.get_session(session_key)
                if session is None:
                    raise KeyError(f"Session not found: {session_key}")
                for key, value in fields.items():
                    setattr(session, key, value)
                return session

        session = FakeSession(
            session_key="agent:main:webchat:run-mode-source",
            origin={
                "sandbox_run_context": {
                    "run_mode": "standard",
                    "workspace": "/workspace",
                }
            },
        )
        runtime = RecordingTaskRuntime()
        manager = UpdatingFakeSessionManager([session])
        ctx = make_ctx(session_manager=manager, task_runtime=runtime)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {
                "key": session.session_key,
                "message": "hello",
                "_source": {
                    "caller_kind": "web",
                    "channel_kind": "web",
                    "runMode": "full",
                },
            },
            ctx,
        )

        assert res.ok is True
        envelope = runtime.enqueue_calls[0]["envelope"]
        assert envelope.metadata["run_mode"] == "full"
        assert envelope.metadata["sandbox_run_context"]["run_mode"] == "full"
        assert envelope.metadata["elevated"] == "full"
        assert session.origin["sandbox_run_context"]["run_mode"] == "full"
        assert session.origin["sandbox_run_context"]["run_mode_source"] == "user"
        assert session.origin["sandbox_run_context"]["workspace"] == "/workspace"
        assert manager.updates == [
            (
                session.session_key,
                {"origin": session.origin},
            )
        ]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("requested_run_mode", "expected_run_mode"),
        [
            ("full", "full"),
            ("trusted", None),
            ("standard", None),
        ],
    )
    async def test_send_host_capable_token_never_soft_lands_safe_to_full(
        self,
        dispatcher,
        requested_run_mode: str,
        expected_run_mode: str | None,
        monkeypatch: pytest.MonkeyPatch,
    ):
        unavailable = CapabilityReport(
            available=False,
            backend="test",
            platform="test",
            code="backend_unavailable",
            reason="not available",
            setup_supported=False,
            restart_required=False,
            probe_version=1,
            capabilities=frozenset(),
        )

        async def report(_config):
            return unavailable

        monkeypatch.setattr(
            "opensquilla.gateway.admission_preparation.current_sandbox_capability_report", report
        )

        class RecordingTaskRuntime:
            def __init__(self) -> None:
                self.enqueue_calls: list[dict[str, Any]] = []

            async def enqueue(self, envelope, message: str, **kwargs: Any):
                self.enqueue_calls.append({"envelope": envelope, "message": message, **kwargs})
                return SimpleNamespace(
                    task_id="task-1",
                    session_key=envelope.session_key,
                    status="queued",
                )

        session = FakeSession(
            session_key=f"agent:main:webchat:non-owner-{requested_run_mode}",
            origin={
                "sandbox_run_context": {
                    "run_mode": "standard",
                    "workspace": "/workspace",
                }
            },
        )
        runtime = RecordingTaskRuntime()
        manager = FakeSessionManager([session])
        principal = Principal(
            role="operator",
            scopes=frozenset(["operator.write", "operator.read"]),
            is_owner=False,
            authenticated=True,
        )
        ctx = make_ctx(
            session_manager=manager,
            task_runtime=runtime,
            principal=principal,
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {
                "key": session.session_key,
                "message": "hello",
                "_source": {
                    "caller_kind": "web",
                    "channel_kind": "web",
                    "runMode": requested_run_mode,
                },
            },
            ctx,
        )

        if expected_run_mode is None:
            assert res.ok is False
            assert res.error is not None
            assert res.error.code == "SANDBOX_MODE_UNAVAILABLE"
            assert runtime.enqueue_calls == []
            assert session.origin["sandbox_run_context"]["run_mode"] == "standard"
            return

        assert res.ok is True
        envelope = runtime.enqueue_calls[0]["envelope"]
        assert envelope.metadata["run_mode"] == expected_run_mode
        assert envelope.metadata["sandbox_run_context"]["run_mode"] == expected_run_mode
        assert envelope.metadata.get("elevated") != "full"
        assert session.origin["sandbox_run_context"]["run_mode"] == "standard"

    @pytest.mark.asyncio
    async def test_chat_send_forwards_source_run_mode_to_sessions_send(self, dispatcher):
        chat_session = FakeSession(
            session_key="agent:main:webchat:chat-run-mode-source",
            session_id="chat-run-mode-source",
            origin={
                "sandbox_run_context": {
                    "run_mode": "standard",
                    "workspace": "/workspace",
                }
            },
        )
        chat_manager = FakeSessionManager([chat_session])
        chat_runner = _RecordingTurnRunner()
        chat_ctx = make_ctx(session_manager=chat_manager, turn_runner=chat_runner)

        res = await dispatcher.dispatch(
            "r-chat-run-mode",
            "chat.send",
            {
                "sessionKey": chat_session.session_key,
                "message": "hello",
                "_source": {"runMode": "full"},
            },
            chat_ctx,
        )

        assert res.ok is True
        chat_task = get_agent_task_registry().get(chat_session.session_key)
        if chat_task is not None:
            await chat_task
        assert chat_runner.run_calls[0]["tool_context"].run_mode == "full"
        assert chat_runner.run_calls[0]["tool_context"].elevated == "full"
        assert chat_session.origin["sandbox_run_context"]["run_mode"] == "standard"

    @pytest.mark.asyncio
    async def test_chat_send_host_capable_token_keeps_full_without_owner_authority(
        self, dispatcher
    ):
        chat_session = FakeSession(
            session_key="agent:main:webchat:chat-non-owner-full-source",
            session_id="chat-non-owner-full-source",
            origin={
                "sandbox_run_context": {
                    "run_mode": "standard",
                    "workspace": "/workspace",
                }
            },
        )
        chat_manager = FakeSessionManager([chat_session])
        chat_runner = _RecordingTurnRunner()
        principal = Principal(
            role="operator",
            scopes=frozenset(["operator.write", "operator.read"]),
            is_owner=False,
            authenticated=True,
        )
        chat_ctx = make_ctx(
            session_manager=chat_manager,
            turn_runner=chat_runner,
            principal=principal,
        )

        res = await dispatcher.dispatch(
            "r-chat-non-owner-run-mode",
            "chat.send",
            {
                "sessionKey": chat_session.session_key,
                "message": "hello",
                "_source": {"runMode": "full"},
            },
            chat_ctx,
        )

        assert res.ok is True
        chat_task = get_agent_task_registry().get(chat_session.session_key)
        if chat_task is not None:
            await chat_task
        tool_context = chat_runner.run_calls[0]["tool_context"]
        assert tool_context.run_mode == "full"
        assert tool_context.elevated == "full"
        assert tool_context.is_owner is False
        assert chat_session.origin["sandbox_run_context"]["run_mode"] == "standard"

    @pytest.mark.asyncio
    async def test_send_preserves_message_before_task_runtime_with_web_display_text(
        self, dispatcher, session
    ):
        class RecordingTaskRuntime:
            def __init__(self) -> None:
                self.enqueue_calls: list[dict[str, Any]] = []

            async def enqueue(self, envelope, message: str, **kwargs: Any):
                self.enqueue_calls.append({"envelope": envelope, "message": message, **kwargs})
                return SimpleNamespace(
                    task_id="task-1",
                    session_key=envelope.session_key,
                    status="queued",
                )

        runtime = RecordingTaskRuntime()
        manager = FakeSessionManager([session])
        ctx = make_ctx(session_manager=manager, task_runtime=runtime)
        message = "Summarize these notes.\n\nMeeting notes: review the release checklist."
        display_text = "Summarize these notes."

        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {
                "key": session.session_key,
                "message": message,
                "displayText": display_text,
                "_source": {"caller_kind": "web", "channel_kind": "webchat"},
            },
            ctx,
        )

        assert res.ok is True
        assert runtime.enqueue_calls[0]["message"] == message
        assert runtime.enqueue_calls[0]["semantic_message"] == message
        persisted = json.loads(manager.created_messages[0][2])
        assert persisted["text"] == message
        assert persisted["display_text"] == display_text

    @pytest.mark.asyncio
    async def test_send_marks_direct_runner_empty_transcript_as_fresh_user_session(
        self, dispatcher
    ):
        session = FakeSession(session_key="agent:main:webchat:fresh-direct")
        manager = FakeSessionManager([session])
        manager.transcript = []
        runner = _RecordingTurnRunner()
        ctx = make_ctx(
            session_manager=manager,
            task_runtime=None,
            turn_runner=runner,
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {"key": session.session_key, "message": "hello"},
            ctx,
        )
        task = get_agent_task_registry().get(session.session_key)
        if task is not None:
            await task

        assert res.ok is True
        assert runner.run_calls[0]["fresh_user_session"] is True

    def test_send_prefers_agent_encoded_in_session_key_for_routing(self, dispatcher):
        class RecordingTaskRuntime:
            def __init__(self) -> None:
                self.enqueue_calls: list[dict[str, Any]] = []

            async def enqueue(self, envelope, message: str, **kwargs: Any):
                self.enqueue_calls.append({"envelope": envelope, "message": message, **kwargs})
                return SimpleNamespace(
                    task_id="task-1",
                    session_key=envelope.session_key,
                    status="queued",
                )

        session = FakeSession(
            session_key="agent:kid-project:webchat:test",
            session_id="test",
            agent_id="main",
        )
        runtime = RecordingTaskRuntime()
        manager = FakeSessionManager([session])
        ctx = make_ctx(session_manager=manager, task_runtime=runtime)

        async def _run():
            return await dispatcher.dispatch(
                "r1",
                "sessions.send",
                {"key": session.session_key, "message": "hello"},
                ctx,
            )

        res = asyncio.run(_run())

        assert res.ok is True
        assert runtime.enqueue_calls[0]["envelope"].agent_id == "kid-project"

    def test_legacy_session_error_payload_is_terminal_message_normalized(self):
        payload = _normalize_terminal_event_payload(
            "session.event.error",
            {
                "message": "Session event stream idle before terminal event",
                "code": "stream_idle_timeout",
            },
        )

        assert payload["message"] == "The task timed out before it could finish."
        assert payload["terminal_message"] == "The task timed out before it could finish."
        assert payload["terminal_reason"] == "timeout"
        assert payload["error_message"] == "The task timed out before it could finish."

    def test_terminal_error_payload_carries_typed_turn_outcome(self):
        # Every terminal error must ship the typed TurnOutcome so surfaces can
        # render a specific cause + retryability, not just the human string.
        payload = _normalize_terminal_event_payload(
            "session.event.error",
            {
                "message": "Autonomous execution paused after repeated sandbox denials.",
                "code": "sandbox_threshold_exceeded",
            },
        )

        outcome = payload["turn_outcome"]
        assert outcome["kind"] == "blocked"
        assert outcome["reason"] == "sandbox_threshold_exceeded"
        assert outcome["retryable"] is True
        # And the human message is the actionable, resume-oriented phrasing.
        assert "resume" in payload["message"].lower()

    def test_terminal_error_turn_outcome_defaults_to_failed_for_unknown_code(self):
        payload = _normalize_terminal_event_payload(
            "session.event.error",
            {"message": "boom", "code": "SomeRuntimeError"},
        )
        assert payload["turn_outcome"]["kind"] == "failed"

    def test_terminal_error_preserves_transient_retryability(self):
        payload = _normalize_terminal_event_payload(
            "session.event.error",
            {
                "message": "raw provider body with private prompt material",
                "code": "PRIVATE_PROVIDER_CODE_BODY",
                "response_body": "private upstream response body",
                "request_payload_head": "private prompt payload",
                "turn_outcome": {
                    "failure_kind": "rate_limited",
                },
            },
        )

        assert payload["turn_outcome"]["failure_kind"] == "rate_limited"
        assert payload["turn_outcome"]["retryable"] is True
        assert payload["code"] == "provider_rate_limited"
        assert payload["error_message"] == (
            "The model provider is rate-limiting requests. Try again later."
        )
        assert "private" not in repr(payload).lower()

    @pytest.mark.asyncio
    async def test_send_reset_same_key_intent_applies_before_append(
        self, dispatcher, ctx_with_sessions, session
    ):
        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {
                "key": session.session_key,
                "message": "fresh start",
                "intent": "reset_same_key",
            },
            ctx_with_sessions,
        )

        assert res.ok is True
        assert ctx_with_sessions.session_manager.applied_intents == [
            (session.session_key, "reset_same_key")
        ]
        assert ctx_with_sessions.session_manager.created_messages[0] == (
            session.session_key,
            "user",
            "fresh start",
        )

    @pytest.mark.asyncio
    async def test_send_new_chat_intent_creates_missing_key(self, dispatcher):
        manager = FakeSessionManager()
        ctx = make_ctx(session_manager=manager)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {
                "key": "agent:default:fresh",
                "message": "fresh",
                "intent": "new_chat",
            },
            ctx,
        )

        assert res.ok is True
        assert manager.applied_intents == [("agent:main:fresh", "new_chat")]
        assert manager.created_messages[0] == ("agent:main:fresh", "user", "fresh")

    @pytest.mark.asyncio
    async def test_send_missing_message(self, dispatcher, ctx_with_sessions, session):
        res = await dispatcher.dispatch(
            "r1", "sessions.send", {"key": session.session_key}, ctx_with_sessions
        )
        assert res.ok is False
        assert res.error.code == "INVALID_REQUEST"

    @pytest.mark.asyncio
    async def test_send_missing_key(self, dispatcher, ctx_with_sessions):
        res = await dispatcher.dispatch("r1", "sessions.send", {"message": "hi"}, ctx_with_sessions)
        assert res.ok is False
        assert res.error.code == "INVALID_REQUEST"

    @pytest.mark.asyncio
    async def test_send_not_found(self, dispatcher, ctx_with_sessions):
        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {"key": "nonexistent", "message": "hi"},
            ctx_with_sessions,
        )
        assert res.ok is False
        assert res.error.code == "NOT_FOUND"

    @pytest.mark.asyncio
    async def test_send_rejects_too_many_attachments(self, dispatcher, ctx_with_sessions, session):
        # The per-turn cap is 10; 11 must be rejected.
        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {
                "key": session.session_key,
                "message": "hi",
                "attachments": [{"type": "image/png", "data": "QQ=="}] * 11,
            },
            ctx_with_sessions,
        )
        assert res.ok is False
        assert res.error.code == "INVALID_REQUEST"

    @pytest.mark.asyncio
    async def test_send_persists_web_attachment_display_text_without_changing_cli(
        self,
        dispatcher,
    ):
        attachment = {
            "type": "image/png",
            "data": base64.b64encode(image_bytes()).decode("ascii"),
            "name": "image.png",
        }

        web_session = FakeSession(
            session_key="agent:main:webchat:web-display",
            session_id="web-display",
        )
        web_manager = FakeSessionManager([web_session])
        web_runner = _RecordingTurnRunner()
        web_ctx = make_ctx(session_manager=web_manager, turn_runner=web_runner)
        web_res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {
                "key": web_session.session_key,
                "message": "Describe these attachments",
                "displayText": "",
                "attachments": [attachment],
                "_source": {"caller_kind": "web", "channel_kind": "webchat"},
            },
            web_ctx,
        )
        web_task = get_agent_task_registry().get(web_session.session_key)
        if web_task is not None:
            await web_task

        assert web_res.ok is True
        web_persisted = json.loads(web_manager.created_messages[0][2])
        assert web_persisted["text"] == "Describe these attachments"
        assert web_persisted["display_text"] == ""
        assert web_runner.run_calls[0]["message"] == "Describe these attachments"

        cli_session = FakeSession(
            session_key="agent:main:cli:cli-display",
            session_id="cli-display",
        )
        cli_manager = FakeSessionManager([cli_session])
        cli_runner = _RecordingTurnRunner()
        cli_ctx = make_ctx(session_manager=cli_manager, turn_runner=cli_runner)
        cli_res = await dispatcher.dispatch(
            "r2",
            "sessions.send",
            {
                "key": cli_session.session_key,
                "message": "Describe these attachments",
                "displayText": "",
                "attachments": [attachment],
                "_source": {"caller_kind": "cli", "channel_kind": "cli"},
            },
            cli_ctx,
        )
        cli_task = get_agent_task_registry().get(cli_session.session_key)
        if cli_task is not None:
            await cli_task

        assert cli_res.ok is True
        cli_persisted = json.loads(cli_manager.created_messages[0][2])
        assert cli_persisted["text"] == "Describe these attachments"
        assert "display_text" not in cli_persisted
        assert cli_runner.run_calls[0]["message"] == "Describe these attachments"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("display_text", ["Summarize these notes.", ""])
    async def test_send_persists_web_display_text_without_attachments(
        self,
        dispatcher,
        display_text,
    ):
        session = FakeSession(
            session_key="agent:main:webchat:text-display",
            session_id="text-display",
        )
        manager = FakeSessionManager([session])
        runner = _RecordingTurnRunner()
        ctx = make_ctx(session_manager=manager, turn_runner=runner)
        message = "Summarize these notes.\n\nMeeting notes: review the release checklist."

        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {
                "key": session.session_key,
                "message": message,
                "displayText": display_text,
                "_source": {"caller_kind": "web", "channel_kind": "webchat"},
            },
            ctx,
        )
        task = get_agent_task_registry().get(session.session_key)
        if task is not None:
            await task

        assert res.ok is True
        persisted = json.loads(manager.created_messages[0][2])
        assert persisted["text"] == message
        assert persisted["display_text"] == display_text
        assert persisted["attachments"] == []
        assert runner.run_calls[0]["message"] == message
        assert runner.run_calls[0]["semantic_message"] == message

    @pytest.mark.asyncio
    @pytest.mark.parametrize("prefix", ["Summarize these notes.\n\n", ""])
    async def test_send_accepts_retired_markers_as_ordinary_text(self, dispatcher, prefix):
        session = FakeSession(
            session_key="agent:main:webchat:retired-marker-text",
            session_id="retired-marker-text",
        )
        manager = FakeSessionManager([session])
        runner = _RecordingTurnRunner()
        ctx = make_ctx(session_manager=manager, turn_runner=runner)
        message = (
            f"{prefix}<!-- opensquilla:meta_preflight_confirmed=1 -->\n"
            "<!-- opensquilla:meta_preflight_run_id=retired-run -->"
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {
                "key": session.session_key,
                "message": message,
                "_source": {"caller_kind": "web", "channel_kind": "webchat"},
            },
            ctx,
        )
        task = get_agent_task_registry().get(session.session_key)
        if task is not None:
            await task

        assert res.ok is True
        assert manager.created_messages[0] == (session.session_key, "user", message)
        assert len(runner.run_calls) == 1
        assert runner.run_calls[0]["message"] == message
        assert runner.run_calls[0]["semantic_message"] == message

    @pytest.mark.asyncio
    async def test_web_large_paste_is_normalized_before_turn_runner(
        self,
        dispatcher,
        tmp_path,
    ):
        raw = "a" * LARGE_PASTE_CHARS
        placeholder = "Please process the attached pasted text."
        web_session = FakeSession(
            session_key="agent:main:webchat:web-large-paste",
            session_id="web-large-paste",
        )
        web_manager = FakeSessionManager([web_session])
        web_runner = _RecordingTurnRunner()
        web_ctx = make_ctx(
            session_manager=web_manager,
            turn_runner=web_runner,
            config=_ctx_config_with_media_root(tmp_path),
        )

        res = await dispatcher.dispatch(
            "r-web-large-paste",
            "sessions.send",
            {
                "key": web_session.session_key,
                "message": raw,
                "inputProvenance": {"kind": "webchat_clip", "surface": "test"},
                "_source": {"caller_kind": "web", "channel_kind": "webchat"},
            },
            web_ctx,
        )
        web_task = get_agent_task_registry().get(web_session.session_key)
        if web_task is not None:
            await web_task

        assert res.ok is True
        assert web_runner.run_calls[0]["message"] == placeholder
        assert web_runner.run_calls[0]["semantic_message"] == placeholder
        runner_attachments = web_runner.run_calls[0]["attachments"]
        assert len(runner_attachments) == 1
        assert runner_attachments[0]["kind"] == "attachment_ref"
        assert runner_attachments[0]["source"] == "input_normalization"
        assert runner_attachments[0]["type"] == "text/plain"
        assert runner_attachments[0]["name"].startswith("webchat-paste-")
        assert "data" not in runner_attachments[0]
        assert runner_attachments[0]["_provider_inline_policy"] == "preview_only"
        material_path = transcript_material_path(
            tmp_path,
            web_session.session_id,
            runner_attachments[0]["sha256"],
        )
        assert material_path.read_text(encoding="utf-8") == raw

        persisted = json.loads(web_manager.created_messages[0][2])
        assert persisted["text"] == placeholder
        assert len(persisted["attachments"]) == 1
        assert persisted["attachments"][0]["sha256_ref"] == runner_attachments[0]["sha256"]
        assert persisted["attachments"][0]["name"].startswith("webchat-paste-")

        provenance = web_runner.run_calls[0]["input_provenance"]
        assert provenance["kind"] == "webchat_clip"
        assert provenance["surface"] == "test"
        assert provenance["input_normalization"]["guard_action"] == ("generated_text_attachment")
        assert provenance["input_normalization"]["original_chars"] == len(raw)
        assert provenance["input_normalization"]["generated_attachment_count"] == 1
        assert provenance["input_normalization"]["material_estimated_tokens"] == (
            estimate_text_tokens(raw)
        )

    @pytest.mark.asyncio
    async def test_web_large_paste_material_uses_canonical_session_id(
        self,
        dispatcher,
        tmp_path,
    ):
        raw = "a" * LARGE_PASTE_CHARS
        web_session = FakeSession(
            session_key="agent:main:webchat:web-large-paste",
            session_id="canonical-transcript-id",
        )
        web_manager = FakeSessionManager([web_session])
        web_runner = _RecordingTurnRunner()
        web_ctx = make_ctx(
            session_manager=web_manager,
            turn_runner=web_runner,
            config=_ctx_config_with_media_root(tmp_path),
        )

        res = await dispatcher.dispatch(
            "r-web-large-paste-canonical-id",
            "sessions.send",
            {
                "key": web_session.session_key,
                "message": raw,
                "_source": {"caller_kind": "web", "channel_kind": "webchat"},
            },
            web_ctx,
        )
        web_task = get_agent_task_registry().get(web_session.session_key)
        if web_task is not None:
            await web_task

        assert res.ok is True
        runtime_attachment = web_runner.run_calls[0]["attachments"][0]
        assert runtime_attachment["scope"] == web_session.session_id
        canonical_path = transcript_material_path(
            tmp_path,
            web_session.session_id,
            runtime_attachment["sha256"],
        )
        suffix_path = transcript_material_path(
            tmp_path,
            web_session.session_key.rsplit(":", 1)[-1],
            runtime_attachment["sha256"],
        )
        assert canonical_path.read_text(encoding="utf-8") == raw
        assert not suffix_path.exists()

    @pytest.mark.asyncio
    async def test_sessions_send_large_paste_defaults_to_web_guard(
        self,
        dispatcher,
        tmp_path,
    ):
        raw = "a" * LARGE_PASTE_CHARS
        placeholder = "Please process the attached pasted text."
        web_session = FakeSession(
            session_key="agent:main:webchat:untagged-large-paste",
            session_id="untagged-large-paste",
        )
        web_manager = FakeSessionManager([web_session])
        web_runner = _RecordingTurnRunner()
        web_ctx = make_ctx(
            session_manager=web_manager,
            turn_runner=web_runner,
            config=_ctx_config_with_media_root(tmp_path),
        )

        res = await dispatcher.dispatch(
            "r-untagged-large-paste",
            "sessions.send",
            {
                "key": web_session.session_key,
                "message": raw,
            },
            web_ctx,
        )
        web_task = get_agent_task_registry().get(web_session.session_key)
        if web_task is not None:
            await web_task

        assert res.ok is True
        assert web_runner.run_calls[0]["message"] == placeholder
        assert web_runner.run_calls[0]["semantic_message"] == placeholder
        runner_attachments = web_runner.run_calls[0]["attachments"]
        assert len(runner_attachments) == 1
        assert runner_attachments[0]["kind"] == "attachment_ref"
        assert runner_attachments[0]["source"] == "input_normalization"
        assert runner_attachments[0]["type"] == "text/plain"
        assert runner_attachments[0]["name"].startswith("webchat-paste-")
        assert "data" not in runner_attachments[0]

        persisted = json.loads(web_manager.created_messages[0][2])
        assert persisted["text"] == placeholder
        assert len(persisted["attachments"]) == 1
        assert persisted["attachments"][0]["sha256_ref"] == runner_attachments[0]["sha256"]
        assert persisted["attachments"][0]["name"].startswith("webchat-paste-")

        provenance = web_runner.run_calls[0]["input_provenance"]
        assert provenance["input_normalization"]["guard_action"] == ("generated_text_attachment")
        assert provenance["input_normalization"]["original_chars"] == len(raw)
        assert provenance["input_normalization"]["generated_attachment_count"] == 1
        assert provenance["input_normalization"]["material_estimated_tokens"] == (
            estimate_text_tokens(raw)
        )

    @pytest.mark.asyncio
    async def test_cli_large_message_is_not_auto_attachmentized(
        self,
        dispatcher,
    ):
        raw = "a" * LARGE_PASTE_CHARS
        cli_session = FakeSession(
            session_key="agent:main:cli:cli-large-paste",
            session_id="cli-large-paste",
        )
        cli_manager = FakeSessionManager([cli_session])
        cli_runner = _RecordingTurnRunner()
        cli_ctx = make_ctx(session_manager=cli_manager, turn_runner=cli_runner)

        res = await dispatcher.dispatch(
            "r-cli-large-paste",
            "sessions.send",
            {
                "key": cli_session.session_key,
                "message": raw,
                "_source": {"caller_kind": "cli", "channel_kind": "cli"},
            },
            cli_ctx,
        )
        cli_task = get_agent_task_registry().get(cli_session.session_key)
        if cli_task is not None:
            await cli_task

        assert res.ok is True
        assert cli_manager.created_messages[0][2] == raw
        assert cli_runner.run_calls[0]["message"] == raw
        assert cli_runner.run_calls[0]["semantic_message"] == raw
        assert cli_runner.run_calls[0]["attachments"] == []
        assert "input_normalization" not in cli_runner.run_calls[0]["input_provenance"]

    @pytest.mark.asyncio
    async def test_chat_send_large_web_paste_uses_sessions_guard(
        self,
        dispatcher,
        tmp_path,
    ):
        assert rpc_chat._handle_chat_send is not None
        raw = "a" * LARGE_PASTE_CHARS
        placeholder = "Please process the attached pasted text."
        attachment = {"type": "text/plain", "data": "bm90ZQ==", "name": "note.txt"}
        chat_session = FakeSession(
            session_key="agent:main:webchat:chat-large-paste",
            session_id="chat-large-paste",
        )
        chat_manager = FakeSessionManager([chat_session])
        chat_runner = _RecordingTurnRunner()
        chat_ctx = make_ctx(
            session_manager=chat_manager,
            turn_runner=chat_runner,
            config=_ctx_config_with_media_root(tmp_path),
        )

        res = await dispatcher.dispatch(
            "r-chat-large-paste",
            "chat.send",
            {
                "sessionKey": chat_session.session_key,
                "message": raw,
                "displayText": "",
                "attachments": [attachment],
            },
            chat_ctx,
        )
        chat_task = get_agent_task_registry().get(chat_session.session_key)
        if chat_task is not None:
            await chat_task

        assert res.ok is True
        assert chat_runner.run_calls[0]["message"] == placeholder
        assert chat_runner.run_calls[0]["semantic_message"] == placeholder
        assert len(chat_runner.run_calls[0]["attachments"]) == 2
        assert chat_runner.run_calls[0]["attachments"][0]["kind"] == "attachment_ref"
        assert "data" not in chat_runner.run_calls[0]["attachments"][0]
        assert chat_runner.run_calls[0]["attachments"][0]["name"].startswith("webchat-paste-")
        assert chat_runner.run_calls[0]["attachments"][1]["name"] == "note.txt"
        persisted = json.loads(chat_manager.created_messages[0][2])
        assert persisted["text"] == placeholder
        assert persisted["display_text"] == ""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("display_text", ["Summarize these notes.", ""])
    async def test_chat_send_forwards_display_text_without_attachments(
        self,
        dispatcher,
        display_text,
    ):
        assert rpc_chat._handle_chat_send is not None
        chat_session = FakeSession(
            session_key="agent:main:webchat:chat-text-display",
            session_id="chat-text-display",
        )
        chat_manager = FakeSessionManager([chat_session])
        chat_runner = _RecordingTurnRunner()
        chat_ctx = make_ctx(session_manager=chat_manager, turn_runner=chat_runner)
        message = "Summarize these notes.\n\nMeeting notes: review the release checklist."

        res = await dispatcher.dispatch(
            "r-chat-text-display",
            "chat.send",
            {
                "sessionKey": chat_session.session_key,
                "message": message,
                "displayText": display_text,
            },
            chat_ctx,
        )
        chat_task = get_agent_task_registry().get(chat_session.session_key)
        if chat_task is not None:
            await chat_task

        assert res.ok is True
        persisted = json.loads(chat_manager.created_messages[0][2])
        assert persisted["text"] == message
        assert persisted["display_text"] == display_text
        assert persisted["attachments"] == []
        assert chat_runner.run_calls[0]["message"] == message
        assert chat_runner.run_calls[0]["semantic_message"] == message

    @pytest.mark.asyncio
    async def test_chat_send_client_normalized_paste_preserves_provenance(
        self,
        dispatcher,
        tmp_path,
    ):
        assert rpc_chat._handle_chat_send is not None
        raw = "a" * LARGE_PASTE_CHARS
        placeholder = "Please process the attached pasted text."
        attachment = {
            "type": "text/plain",
            "mime": "text/plain",
            "data": base64.b64encode(raw.encode("utf-8")).decode("ascii"),
            "name": "webchat-paste-20260531-000000.txt",
        }
        client_provenance = {
            "kind": "web_message",
            "source": "WebChat",
            "input_normalization": {
                "source": "input_normalization",
                "original_chars": len(raw),
                "material_estimated_tokens": estimate_text_tokens(raw),
                "marker_score": 0,
                "generated_attachment_count": 1,
                "guard_action": "generated_text_attachment",
            },
        }
        chat_session = FakeSession(
            session_key="agent:main:webchat:client-normalized-paste",
            session_id="client-normalized-paste",
        )
        chat_manager = FakeSessionManager([chat_session])
        chat_runner = _RecordingTurnRunner()
        chat_ctx = make_ctx(
            session_manager=chat_manager,
            turn_runner=chat_runner,
            config=_ctx_config_with_media_root(tmp_path),
        )

        res = await dispatcher.dispatch(
            "r-chat-client-normalized-paste",
            "chat.send",
            {
                "sessionKey": chat_session.session_key,
                "message": placeholder,
                "displayText": placeholder,
                "attachments": [attachment],
                "inputProvenance": client_provenance,
            },
            chat_ctx,
        )
        chat_task = get_agent_task_registry().get(chat_session.session_key)
        if chat_task is not None:
            await chat_task

        assert res.ok is True
        assert chat_runner.run_calls[0]["message"] == placeholder
        assert chat_runner.run_calls[0]["semantic_message"] == placeholder
        attachments = chat_runner.run_calls[0]["attachments"]
        assert len(attachments) == 1
        assert attachments[0]["kind"] == "attachment_ref"
        assert attachments[0]["source"] == "input_normalization"
        assert "data" not in attachments[0]
        assert attachments[0]["_provider_inline_policy"] == "preview_only"
        provenance = chat_runner.run_calls[0]["input_provenance"]
        assert provenance["kind"] == "web_message"
        assert provenance["source"] == "WebChat"
        assert provenance["input_normalization"]["guard_action"] == ("generated_text_attachment")
        assert provenance["input_normalization"]["original_chars"] == len(raw)
        assert provenance["input_normalization"]["material_estimated_tokens"] == (
            estimate_text_tokens(raw)
        )

    @pytest.mark.asyncio
    async def test_chat_send_client_normalized_paste_without_provenance_is_inferred(
        self,
        dispatcher,
        tmp_path,
    ):
        assert rpc_chat._handle_chat_send is not None
        raw = "界" * LARGE_PASTE_CHARS
        placeholder = "Please process the attached pasted text."
        attachment = {
            "type": "text/plain",
            "mime": "text/plain",
            "data": base64.b64encode(raw.encode("utf-8")).decode("ascii"),
            "name": "webchat-paste-20260531-000000.txt",
        }
        chat_session = FakeSession(
            session_key="agent:main:webchat:client-normalized-no-provenance",
            session_id="client-normalized-no-provenance",
        )
        chat_manager = FakeSessionManager([chat_session])
        chat_runner = _RecordingTurnRunner()
        chat_ctx = make_ctx(
            session_manager=chat_manager,
            turn_runner=chat_runner,
            config=_ctx_config_with_media_root(tmp_path),
        )

        res = await dispatcher.dispatch(
            "r-chat-client-normalized-no-provenance",
            "chat.send",
            {
                "sessionKey": chat_session.session_key,
                "message": placeholder,
                "displayText": placeholder,
                "attachments": [attachment],
            },
            chat_ctx,
        )
        chat_task = get_agent_task_registry().get(chat_session.session_key)
        if chat_task is not None:
            await chat_task

        assert res.ok is True
        assert chat_runner.run_calls[0]["message"] == placeholder
        assert chat_runner.run_calls[0]["semantic_message"] == placeholder
        attachments = chat_runner.run_calls[0]["attachments"]
        assert len(attachments) == 1
        assert attachments[0]["kind"] == "attachment_ref"
        assert attachments[0]["source"] == "input_normalization"
        assert "data" not in attachments[0]
        material_path = transcript_material_path(
            tmp_path,
            chat_session.session_id,
            attachments[0]["sha256"],
        )
        assert material_path.read_text(encoding="utf-8") == raw
        provenance = chat_runner.run_calls[0]["input_provenance"]
        assert provenance["input_normalization"]["guard_action"] == ("generated_text_attachment")
        assert provenance["input_normalization"]["original_chars"] == len(raw)
        assert provenance["input_normalization"]["material_estimated_tokens"] == (
            estimate_text_tokens(raw)
        )

    @pytest.mark.asyncio
    async def test_chat_send_client_normalized_paste_server_metadata_wins(
        self,
        dispatcher,
        tmp_path,
    ):
        assert rpc_chat._handle_chat_send is not None
        raw = "界" * LARGE_PASTE_CHARS
        placeholder = "Please process the attached pasted text."
        attachment = {
            "type": "text/plain",
            "mime": "text/plain",
            "data": base64.b64encode(raw.encode("utf-8")).decode("ascii"),
            "name": "webchat-paste-20260531-000000.txt",
        }
        client_provenance = {
            "kind": "web_message",
            "input_normalization": {
                "source": "input_normalization",
                "original_chars": 1,
                "material_estimated_tokens": 1,
                "marker_score": 0,
                "generated_attachment_count": 1,
                "guard_action": "generated_text_attachment",
            },
        }
        chat_session = FakeSession(
            session_key="agent:main:webchat:client-normalized-server-wins",
            session_id="client-normalized-server-wins",
        )
        chat_manager = FakeSessionManager([chat_session])
        chat_runner = _RecordingTurnRunner()
        chat_ctx = make_ctx(
            session_manager=chat_manager,
            turn_runner=chat_runner,
            config=_ctx_config_with_media_root(tmp_path),
        )

        res = await dispatcher.dispatch(
            "r-chat-client-normalized-server-wins",
            "chat.send",
            {
                "sessionKey": chat_session.session_key,
                "message": placeholder,
                "displayText": placeholder,
                "attachments": [attachment],
                "inputProvenance": client_provenance,
            },
            chat_ctx,
        )
        chat_task = get_agent_task_registry().get(chat_session.session_key)
        if chat_task is not None:
            await chat_task

        assert res.ok is True
        provenance = chat_runner.run_calls[0]["input_provenance"]
        assert provenance["kind"] == "web_message"
        assert provenance["input_normalization"]["original_chars"] == len(raw)
        assert provenance["input_normalization"]["material_estimated_tokens"] == (
            estimate_text_tokens(raw)
        )

    @pytest.mark.asyncio
    async def test_send_rejects_aggregate_attachment_cap_before_start_and_evict(
        self, dispatcher, ctx_with_sessions, session
    ):
        one_pdf = _exact_pdf(MAX_TOTAL_ATTACHMENT_BYTES // 3 + 1)
        assert len(one_pdf) < MAX_STAGED_PDF_BYTES
        entries = {
            f"u-pdf-{index}": (
                one_pdf,
                {
                    "mime": "application/pdf",
                    "name": f"{index}.pdf",
                    "sha256": "x",
                    "size": len(one_pdf),
                },
            )
            for index in range(3)
        }
        store = _FakeUploadStore(entries)
        set_upload_store(store)  # type: ignore[arg-type]
        try:
            res = await dispatcher.dispatch(
                "r1",
                "sessions.send",
                {
                    "key": session.session_key,
                    "message": "hi",
                    "attachments": [
                        {
                            "file_uuid": file_uuid,
                            "mime": "application/pdf",
                            "name": meta["name"],
                        }
                        for file_uuid, (_payload, meta) in entries.items()
                    ],
                },
                ctx_with_sessions,
            )
        finally:
            set_upload_store(None)

        assert res.ok is False
        assert res.error.code == "INVALID_REQUEST"
        assert ctx_with_sessions.session_manager.created_messages == []
        assert store.evicted == []
        assert set(store.entries) == set(entries)

    @pytest.mark.asyncio
    async def test_send_staged_upload_persists_and_runs_with_material_ref(
        self,
        dispatcher,
        tmp_path,
        session,
    ):
        payload = b"%PDF-1.4\nbody\n"
        sha = hashlib.sha256(payload).hexdigest()
        store = _FakeUploadStore(
            {
                "u-pdf": (
                    payload,
                    {
                        "mime": "application/pdf",
                        "name": "r.pdf",
                        "sha256": sha,
                        "size": len(payload),
                    },
                )
            }
        )
        manager = FakeSessionManager([session])
        runner = _RecordingTurnRunner()
        cfg = GatewayConfig()
        cfg.attachments.media_root = str(tmp_path)
        ctx = make_ctx(session_manager=manager, config=cfg, turn_runner=runner)
        set_upload_store(store)  # type: ignore[arg-type]
        try:
            res = await dispatcher.dispatch(
                "r1",
                "sessions.send",
                {
                    "key": session.session_key,
                    "message": "summarise",
                    "attachments": [
                        {"file_uuid": "u-pdf", "mime": "application/pdf", "name": "r.pdf"}
                    ],
                },
                ctx,
            )
            task = get_agent_task_registry().get(session.session_key)
            if task is not None:
                await task
        finally:
            set_upload_store(None)

        assert res.ok is True
        assert store.evicted == ["u-pdf"]
        persisted = json.loads(manager.created_messages[0][2])
        persisted_att = persisted["attachments"][0]
        attachment_id = persisted_att.pop("attachment_id")
        assert re.fullmatch(r"att_[A-Za-z0-9_-]{24}", attachment_id)
        assert persisted_att == {
            "sha256_ref": sha,
            "name": "r.pdf",
            "mime": "application/pdf",
            "size": len(payload),
        }
        runtime_att = runner.run_calls[0]["attachments"][0]
        assert runtime_att["kind"] == "attachment_ref"
        assert runtime_att["sha256"] == sha
        assert runtime_att["scope"] == session.session_id
        assert "data" not in runtime_att
        assert "file_uuid" not in runtime_att
        assert (tmp_path / "transcripts" / session.session_id / sha).read_bytes() == payload

    @pytest.mark.asyncio
    async def test_send_admits_opaque_attachment_by_default(
        self, dispatcher, ctx_with_sessions, session
    ):
        # Default config: an unrendered binary attachment is admitted as an
        # opaque item instead of failing the send with INVALID_REQUEST.
        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {
                "key": session.session_key,
                "message": "hi",
                "attachments": [
                    {"type": "application/x-shellscript", "data": "AA==", "name": "x.sh"}
                ],
            },
            ctx_with_sessions,
        )
        assert res.ok is True

    @pytest.mark.asyncio
    async def test_send_rejects_opaque_attachment_when_admission_disabled(
        self, dispatcher, session
    ):
        # attachments.accept_opaque=false restores the legacy fail-closed
        # admission gate for unrendered media types end-to-end.
        ctx = make_ctx(
            session_manager=FakeSessionManager([session]),
            config=GatewayConfig(
                    attachments={"accept_opaque": False},
            ),
        )
        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {
                "key": session.session_key,
                "message": "hi",
                "attachments": [{"type": "application/x-shellscript", "data": "AA=="}],
            },
            ctx,
        )
        assert res.ok is False
        assert res.error.code == "INVALID_REQUEST"

    @pytest.mark.asyncio
    async def test_send_uses_agent_registry_model_when_session_model_missing(
        self, dispatcher, tmp_path
    ):
        session = FakeSession(session_key="agent:ops:abc123", agent_id="ops", model=None)
        manager = FakeSessionManager([session])
        agent_workspace = tmp_path / "ops-workspace"
        cfg = GatewayConfig(
            agents=[
                AgentEntryConfig(
                    id="ops",
                    model="agent/default",
                    workspace=str(agent_workspace),
                )
            ]
        )
        registry = AgentRegistry(cfg, persist_changes=False)
        runner = _RecordingTurnRunner()
        ctx = make_ctx(
            session_manager=manager,
            config=cfg,
            agent_registry=registry,
            turn_runner=runner,
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.send",
            {"key": session.session_key, "message": "hello"},
            ctx,
        )
        task = get_agent_task_registry().get(session.session_key)
        if task is not None:
            await task

        assert res.ok is True
        assert runner.run_calls[0]["model"] == "agent/default"
        assert runner.run_calls[0]["tool_context"].workspace_dir == str(agent_workspace)


class TestSessionsSteer:
    @pytest.mark.asyncio
    async def test_pending_input_steer_atomically_consumes_durable_row(
        self,
        dispatcher,
        tmp_path,
    ) -> None:
        from opensquilla.gateway.routing import RouteEnvelope, SourceKind
        from opensquilla.gateway.task_runtime import TaskRuntime
        from opensquilla.session.manager import SessionManager
        from opensquilla.session.models import SessionNode
        from opensquilla.session.storage import SessionStorage

        key = "agent:main:webchat:pending-steer"
        store = SessionStorage(str(tmp_path / "pending-steer.db"))
        await store.connect()
        project = tmp_path / "pending-steer-project"
        project.mkdir()
        workspace = await store.create_or_restore_project_workspace(
            path=str(project.resolve()),
            path_key=project_path_key(project, strict=True),
            display_name="pending-steer-project",
            trusted_at=100,
            now_ms=100,
        )
        await store.upsert_session(
            SessionNode(
                session_key=key,
                session_id="session-pending-steer",
                agent_id="main",
                created_at=100,
                updated_at=100,
                workspace_id=workspace.workspace_id,
            )
        )
        manager = SessionManager(store, inject_time_prefix=False)
        started = asyncio.Event()
        blocker = asyncio.Event()

        async def _handler(_run: Any) -> None:
            started.set()
            await blocker.wait()

        runtime = TaskRuntime(storage=store, turn_handler=_handler)
        handle = await runtime.enqueue(
            RouteEnvelope(
                source_kind=SourceKind.WEB,
                source_name="test",
                agent_id="main",
                session_key=key,
                input_provenance={"kind": "test"},
            ),
            "first",
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)
        ctx = make_ctx(session_manager=manager, task_runtime=runtime)
        payload = {
            "key": key,
            "message": "queued guidance",
            "attachments": [],
            "queueMode": "followup",
            "clientRequestId": "request-pending-steer",
            "clientMessageId": "client-pending-steer",
            "_source": {"caller_kind": "web", "channel_kind": "web"},
        }
        fingerprint = request_fingerprint(payload)
        row, replayed = await store.enqueue_pending_chat_input(
            pending_input_id="pending-steer-1",
            session_key=key,
            source_scope="web:web:operator",
            client_request_id="request-pending-steer",
            client_message_id="client-pending-steer",
            request_fingerprint=fingerprint,
            payload=payload,
        )
        assert replayed is False
        params = {
            "key": key,
            "message": "client echo must not replace the staged text",
            "pendingInputId": row.pending_input_id,
            "clientRequestId": row.client_request_id,
            "clientMessageId": row.client_message_id,
            "requestFingerprint": row.request_fingerprint,
            "expectedRevision": row.state_revision,
            "expected_turn_id": handle.task_id,
            "surface_id": "webui",
            "_source": {"caller_kind": "web", "channel_kind": "web"},
        }
        try:
            mismatch = await dispatcher.dispatch(
                "r-pending-steer-mismatch",
                "sessions.pending_inputs.steer",
                {**params, "expected_turn_id": "another-turn"},
                ctx,
            )
            assert mismatch.ok is True
            assert mismatch.payload["accepted"] is False
            assert mismatch.payload["failure_code"] == "EXPECTED_TURN_MISMATCH"
            assert [
                item.pending_input_id
                for item in await store.list_pending_chat_inputs(key)
            ] == [row.pending_input_id]

            accepted = await dispatcher.dispatch(
                "r-pending-steer",
                "sessions.pending_inputs.steer",
                params,
                ctx,
            )
            replay = await dispatcher.dispatch(
                "r-pending-steer-replay",
                "sessions.pending_inputs.steer",
                params,
                ctx,
            )

            assert accepted.ok is True
            assert accepted.payload["accepted"] is True
            assert accepted.payload["replayed"] is False
            assert accepted.payload["turn_id"] == handle.task_id
            assert replay.ok is True
            assert replay.payload["accepted"] is True
            assert replay.payload["replayed"] is True
            assert replay.payload["user_message_id"] == accepted.payload["user_message_id"]
            assert await store.list_pending_chat_inputs(key) == []

            # A stale client may still try to drain the identity it hydrated
            # before steer acceptance. The receipt is a completion tombstone:
            # replay it instead of admitting a second session turn.
            stale_dispatch = await dispatcher.dispatch(
                "r-pending-steer-stale-dispatch",
                "sessions.pending_inputs.dispatch",
                {
                    "key": key,
                    "pendingInputId": row.pending_input_id,
                    "clientRequestId": row.client_request_id,
                    "requestFingerprint": row.request_fingerprint,
                    "_source": {"caller_kind": "web", "channel_kind": "web"},
                },
                ctx,
            )
            assert stale_dispatch.ok is True
            assert stale_dispatch.payload["accepted"] is True
            assert stale_dispatch.payload["replayed"] is True
            assert stale_dispatch.payload["task_id"] == handle.task_id

            receipt = await store.get_pending_chat_input_dispatch_receipt(
                row.pending_input_id
            )
            assert receipt is not None
            assert receipt.client_request_id == row.client_request_id
            transcript = await store.get_transcript("session-pending-steer")
            assert len(transcript) == 1
            assert transcript[0].content == "queued guidance"
            assert transcript[0].turn_context["disposition"] == "steering"
        finally:
            await runtime.cancel(task_id=handle.task_id, source="test_cleanup")
            await runtime.wait(handle.task_id, timeout=2.0)
            await store.close()

    @pytest.mark.asyncio
    async def test_steer_v2_is_expected_turn_bound_and_idempotent(
        self,
        dispatcher,
        tmp_path,
    ) -> None:
        from opensquilla.gateway.routing import RouteEnvelope, SourceKind
        from opensquilla.gateway.task_runtime import TaskRuntime
        from opensquilla.session.manager import SessionManager
        from opensquilla.session.models import SessionNode
        from opensquilla.session.storage import SessionStorage

        key = "agent:main:webchat:steer-v2"
        store = SessionStorage(str(tmp_path / "steer-v2.db"))
        await store.connect()
        project = tmp_path / "steer-v2-project"
        project.mkdir()
        workspace = await store.create_or_restore_project_workspace(
            path=str(project.resolve()),
            path_key=project_path_key(project, strict=True),
            display_name="steer-v2-project",
            trusted_at=100,
            now_ms=100,
        )
        await store.upsert_session(
            SessionNode(
                session_key=key,
                session_id="session-steer-v2",
                agent_id="main",
                created_at=100,
                updated_at=100,
                workspace_id=workspace.workspace_id,
            )
        )
        manager = SessionManager(store, inject_time_prefix=False)
        started = asyncio.Event()
        blocker = asyncio.Event()

        async def _handler(_run: Any) -> None:
            started.set()
            await blocker.wait()

        runtime = TaskRuntime(storage=store, turn_handler=_handler)
        handle = await runtime.enqueue(
            RouteEnvelope(
                source_kind=SourceKind.WEB,
                source_name="test",
                agent_id="main",
                session_key=key,
                input_provenance={"kind": "test"},
            ),
            "first",
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)
        ctx = make_ctx(session_manager=manager, task_runtime=runtime)
        params = {
            "key": key,
            "message": "change direction",
            "expected_turn_id": handle.task_id,
            "client_request_id": "request-steer-v2",
            "client_message_id": "client-steer-v2",
            "surface_id": "webui",
        }
        try:
            accepted = await dispatcher.dispatch(
                "r-steer-v2",
                "sessions.steer.v2",
                params,
                ctx,
            )
            mismatch = await dispatcher.dispatch(
                "r-steer-v2-mismatch",
                "sessions.steer.v2",
                {
                    **params,
                    "client_request_id": "request-steer-v2-mismatch",
                    "client_message_id": "client-steer-v2-mismatch",
                    "expected_turn_id": "another-turn",
                },
                ctx,
            )
            original_accept_turn = store.accept_turn
            store.accept_turn = AsyncMock(  # type: ignore[method-assign]
                side_effect=ProjectWorkspaceStateError("binding_changed")
            )
            try:
                raced = await dispatcher.dispatch(
                    "r-steer-v2-workspace-race",
                    "sessions.steer.v2",
                    {
                        **params,
                        "client_request_id": "request-steer-v2-workspace-race",
                        "client_message_id": "client-steer-v2-workspace-race",
                    },
                    ctx,
                )
            finally:
                store.accept_turn = original_accept_turn  # type: ignore[method-assign]
            await store.remove_project_workspace(workspace.workspace_id, now_ms=200)
            replayed = await dispatcher.dispatch(
                "r-steer-v2-replay",
                "sessions.steer.v2",
                params,
                ctx,
            )
            unavailable = await dispatcher.dispatch(
                "r-steer-v2-workspace-unavailable",
                "sessions.steer.v2",
                {
                    **params,
                    "client_request_id": "request-steer-v2-workspace-unavailable",
                    "client_message_id": "client-steer-v2-workspace-unavailable",
                },
                ctx,
            )

            assert accepted.ok is True
            assert accepted.payload["accepted"] is True
            assert accepted.payload["replayed"] is False
            assert accepted.payload["turn_id"] == handle.task_id
            assert accepted.payload["disposition"] == "steering"
            assert accepted.payload["revision"] == 1
            assert replayed.ok is True
            assert replayed.payload["accepted"] is True
            assert replayed.payload["replayed"] is True
            assert replayed.payload["revision"] == 1
            assert replayed.payload["user_message_id"] == accepted.payload["user_message_id"]
            assert unavailable.ok is False
            assert unavailable.error.accepted is False
            assert unavailable.error.details == {
                "reason": "removed",
                "fallback_safe": True,
            }
            assert mismatch.ok is True
            assert mismatch.payload["accepted"] is False
            assert mismatch.payload["failure_code"] == "EXPECTED_TURN_MISMATCH"
            assert mismatch.payload["fallback_safe"] is True
            assert raced.ok is False
            assert raced.error.accepted is False
            assert raced.error.retryable is False
            assert raced.error.details == {
                "reason": "binding_changed",
                "fallback_safe": True,
            }

            transcript = await store.get_transcript("session-steer-v2")
            assert len(transcript) == 1
            assert transcript[0].content == "change direction"
            assert transcript[0].turn_context == {
                "turn_id": handle.task_id,
                "target_turn_id": handle.task_id,
                "client_request_id": "request-steer-v2",
                "client_message_id": "client-steer-v2",
                "surface_id": "webui",
                "intent": "steer",
                "disposition": "steering",
                "revision": 1,
            }
        finally:
            try:
                await runtime.cancel(task_id=handle.task_id, source="test_cleanup")
                # This drains durable terminal writes after the steering assertions;
                # it is a cleanup watchdog, not a cancellation latency requirement.
                await runtime.wait(handle.task_id, timeout=15.0 if os.name == "nt" else 2.0)
            finally:
                await store.close()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("message", ["/compact", "!model openai/test"])
    async def test_steer_v2_routes_control_text_to_visible_fallback(
        self,
        dispatcher,
        session,
        message: str,
    ) -> None:
        manager = FakeSessionManager([session])
        ctx = make_ctx(session_manager=manager, task_runtime=SimpleNamespace())

        response = await dispatcher.dispatch(
            "r-steer-v2-control",
            "sessions.steer.v2",
            {
                "key": session.session_key,
                "message": message,
                "expected_turn_id": "turn-running",
                "client_request_id": f"request-{message}",
                "client_message_id": f"client-{message}",
            },
            ctx,
        )

        assert response.ok is True
        assert response.payload["accepted"] is False
        assert response.payload["failure_code"] == "STEER_UNSUPPORTED_INPUT"
        assert response.payload["fallback_safe"] is True
        assert manager.created_messages == []

class TestSessionsAbort:
    @pytest.mark.asyncio
    async def test_abort_valid(self, dispatcher, ctx_with_sessions, session):
        res = await dispatcher.dispatch(
            "r1", "sessions.abort", {"key": session.session_key}, ctx_with_sessions
        )
        assert res.ok is True

    @pytest.mark.asyncio
    async def test_abort_passes_cancel_source_to_runtime(self, dispatcher, session):
        class Runtime:
            def __init__(self) -> None:
                self.calls: list[dict[str, Any]] = []

            async def cancel(
                self,
                session_key: str | None = None,
                source: str | None = None,
                reason: str | None = None,
            ) -> int:
                self.calls.append({"session_key": session_key, "source": source, "reason": reason})
                return 1

        runtime = Runtime()
        ctx = make_ctx(session_manager=FakeSessionManager([session]), task_runtime=runtime)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.abort",
            {"key": session.session_key, "source": "webui_escape"},
            ctx,
        )

        assert res.ok is True
        assert runtime.calls == [
            {
                "session_key": session.session_key,
                "source": "webui_escape",
                "reason": "user_abort",
            }
        ]

    @pytest.mark.asyncio
    async def test_abort_with_task_id_returns_without_waiting_for_terminal(
        self,
        dispatcher,
        session,
        monkeypatch,
    ):
        auxiliary_started = asyncio.Event()
        descendant_started = asyncio.Event()
        release_cleanup = asyncio.Event()

        async def blocked_auxiliary_cleanup(**_kwargs: Any) -> int:
            auxiliary_started.set()
            await release_cleanup.wait()
            return 0

        async def blocked_descendant_cleanup(*_args: Any, **_kwargs: Any) -> int:
            descendant_started.set()
            await release_cleanup.wait()
            return 0

        monkeypatch.setattr(
            rpc_sessions,
            "_cancel_task_owned_auxiliary_work",
            blocked_auxiliary_cleanup,
        )
        monkeypatch.setattr(
            rpc_sessions,
            "_cancel_task_owned_descendants",
            blocked_descendant_cleanup,
        )

        class Runtime:
            def __init__(self) -> None:
                self.cancel_calls: list[dict[str, Any]] = []
                self.wait_calls: list[str] = []

            async def list(self, session_key: str | None = None):
                assert session_key == session.session_key
                return [
                    SimpleNamespace(task_id="task-old", status="running"),
                    SimpleNamespace(task_id="task-new", status="queued"),
                ]

            async def cancel(
                self,
                task_id: str | None = None,
                session_key: str | None = None,
                source: str | None = None,
                reason: str | None = None,
            ) -> int:
                self.cancel_calls.append(
                    {
                        "task_id": task_id,
                        "session_key": session_key,
                        "source": source,
                        "reason": reason,
                    }
                )
                return 1

            async def wait(self, task_id: str):
                self.wait_calls.append(task_id)
                await asyncio.Event().wait()

        runtime = Runtime()
        ctx = make_ctx(session_manager=FakeSessionManager([session]), task_runtime=runtime)

        response_task = asyncio.create_task(
            dispatcher.dispatch(
                "r1",
                "sessions.abort",
                {
                    "key": session.session_key,
                    "task_id": "task-old",
                    "source": "webui_stop",
                },
                ctx,
            )
        )
        await asyncio.wait_for(auxiliary_started.wait(), timeout=0.2)
        await asyncio.wait_for(descendant_started.wait(), timeout=0.2)
        res = await asyncio.wait_for(response_task, timeout=0.2)

        assert res.ok is True
        assert runtime.cancel_calls == [
            {
                "task_id": "task-old",
                "session_key": session.session_key,
                "source": "webui_stop",
                "reason": "user_abort",
            }
        ]
        assert runtime.wait_calls == []
        release_cleanup.set()
        await asyncio.sleep(0)

    @pytest.mark.asyncio
    async def test_guest_chat_abort_binds_task_id_to_owned_session(self, dispatcher):
        owner_id = "a" * 64
        session = FakeSession(session_key=guest_owned_session_key(owner_id, "mine"))

        class Runtime:
            def __init__(self) -> None:
                self.cancel_calls: list[dict[str, Any]] = []

            async def list(self, session_key: str | None = None):
                assert session_key == session.session_key
                return [SimpleNamespace(task_id="owned-task", status="running")]

            async def cancel(self, **kwargs) -> int:
                self.cancel_calls.append(kwargs)
                return int(
                    kwargs.get("task_id") == "owned-task"
                    and kwargs.get("session_key") == session.session_key
                )

            async def wait(self, task_id: str):
                return SimpleNamespace(task_id=task_id, status="cancelled")

        runtime = Runtime()
        guest = Principal(
            role="operator",
            scopes=frozenset({"operator.read", "operator.write"}),
            is_owner=False,
            authenticated=False,
            auth_state="guest",
            guest_owner_id=owner_id,
            guest_session_key="osqg_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        )
        ctx = make_ctx(
            session_manager=FakeSessionManager([session]),
            task_runtime=runtime,
            principal=guest,
        )

        response = await dispatcher.dispatch(
            "guest-abort",
            "chat.abort",
            {
                "sessionKey": session.session_key,
                "taskId": "owned-task",
                "scope": "task",
            },
            ctx,
        )

        assert response.ok is True
        assert response.payload["aborted"] is True
        assert runtime.cancel_calls == [
            {
                "task_id": "owned-task",
                "session_key": session.session_key,
                "source": "webui_abort",
                "reason": "user_abort",
            }
        ]

    @pytest.mark.asyncio
    async def test_chat_user_stop_with_stale_task_id_cleans_only_exact_auxiliary_owner(
        self, dispatcher, session, monkeypatch
    ):
        class Runtime:
            def __init__(self) -> None:
                self.cancel_calls: list[dict[str, Any]] = []

            async def list(self, session_key: str | None = None):
                assert session_key == session.session_key
                return [SimpleNamespace(task_id="task-new", status="running")]

            async def cancel(
                self,
                task_id: str | None = None,
                session_key: str | None = None,
                source: str | None = None,
                reason: str | None = None,
            ) -> int:
                self.cancel_calls.append(
                    {
                        "task_id": task_id,
                        "session_key": session_key,
                        "source": source,
                        "reason": reason,
                    }
                )
                return int(task_id == "task-new" and session_key == session.session_key)

            async def wait(self, task_id: str):
                return SimpleNamespace(task_id=task_id, status="cancelled")

        runtime = Runtime()
        ctx = make_ctx(session_manager=FakeSessionManager([session]), task_runtime=runtime)
        task_background_cancel_calls: list[tuple[str, str]] = []
        approval_cancel_calls: list[str] = []

        async def cancel_task_background(session_key: str, task_id: str) -> int:
            task_background_cancel_calls.append((session_key, task_id))
            return 1

        class ApprovalQueue:
            def resolve_pending_for_session(self, session_key: str, *, approved: bool) -> int:
                approval_cancel_calls.append(session_key)
                return 1

        monkeypatch.setattr(
            "opensquilla.gateway.subagent_announce.cancel_background_completion_for_task",
            cancel_task_background,
        )
        monkeypatch.setattr(
            "opensquilla.gateway.approval_queue.get_approval_queue",
            lambda: ApprovalQueue(),
        )

        res = await dispatcher.dispatch(
            "r1",
            "chat.abort",
            {
                "sessionKey": session.session_key,
                "taskId": "task-old",
                "source": "webui_stop",
                "scope": "task",
            },
            ctx,
        )

        assert res.ok is True
        assert res.payload["aborted"] is True
        # Runtime cancellation remains a no-op for the stale identity, while
        # exact task-keyed auxiliary cleanup is safe and prevents already
        # detached work from surviving a Stop retry.
        assert runtime.cancel_calls == [
            {
                "task_id": "task-old",
                "session_key": session.session_key,
                "source": "webui_stop",
                "reason": "user_abort",
            }
        ]
        assert task_background_cancel_calls == [
            (session.session_key, "task-old"),
        ]
        assert approval_cancel_calls == []

    @pytest.mark.asyncio
    async def test_chat_user_stop_cancels_only_the_bound_runtime_task(
        self, dispatcher, session
    ):
        class Runtime:
            def __init__(self) -> None:
                self.cancel_calls: list[dict[str, Any]] = []
                self.wait_calls: list[str] = []

            async def list(self, session_key: str | None = None):
                assert session_key == session.session_key
                return [
                    SimpleNamespace(task_id="task-current", status="running"),
                    SimpleNamespace(task_id="task-followup", status="queued"),
                ]

            async def cancel(self, **kwargs) -> int:
                self.cancel_calls.append(kwargs)
                return int(
                    kwargs.get("task_id") == "task-current"
                    and kwargs.get("session_key") == session.session_key
                )

            async def wait(self, task_id: str):
                self.wait_calls.append(task_id)
                return SimpleNamespace(task_id=task_id, status="cancelled")

        class Manager(FakeSessionManager):
            async def list_sessions(self, **_kwargs):
                raise AssertionError("task-scoped Stop must not traverse the session tree")

        runtime = Runtime()
        ctx = make_ctx(session_manager=Manager([session]), task_runtime=runtime)

        res = await dispatcher.dispatch(
            "r1",
            "chat.abort",
            {
                "sessionKey": session.session_key,
                "taskId": "task-current",
                "source": "webui_stop",
                "scope": "task",
            },
            ctx,
        )

        assert res.ok is True
        assert res.payload["aborted"] is True
        assert "cancelled_sessions" not in res.payload
        assert runtime.cancel_calls == [
            {
                "task_id": "task-current",
                "session_key": session.session_key,
                "source": "webui_stop",
                "reason": "user_abort",
            }
        ]
        assert runtime.wait_calls == []

    @pytest.mark.asyncio
    async def test_cancel_queued_task_preserves_running_task_session_registries(
        self, dispatcher, session, monkeypatch
    ):
        class Runtime:
            def __init__(self) -> None:
                self.cancel_calls: list[dict[str, Any]] = []
                self.wait_calls: list[str] = []

            async def list(self, session_key: str | None = None):
                assert session_key == session.session_key
                return [
                    SimpleNamespace(task_id="task-running", status="running"),
                    SimpleNamespace(task_id="task-queued", status="queued"),
                ]

            async def cancel(self, **kwargs: Any) -> int:
                self.cancel_calls.append(kwargs)
                return int(kwargs.get("task_id") == "task-queued")

            async def wait(self, task_id: str):
                self.wait_calls.append(task_id)
                return SimpleNamespace(task_id=task_id, status="cancelled")

        task_background_cancel_calls: list[tuple[str, str]] = []
        approval_cancel_calls: list[str] = []

        async def cancel_task_background(session_key: str, task_id: str) -> int:
            task_background_cancel_calls.append((session_key, task_id))
            return 1

        class ApprovalQueue:
            def resolve_pending_for_session(self, session_key: str, *, approved: bool) -> int:
                assert approved is False
                approval_cancel_calls.append(session_key)
                return 1

        monkeypatch.setattr(
            "opensquilla.gateway.subagent_announce.cancel_background_completion_for_task",
            cancel_task_background,
        )
        monkeypatch.setattr(
            "opensquilla.gateway.approval_queue.get_approval_queue",
            lambda: ApprovalQueue(),
        )
        runtime = Runtime()
        ctx = make_ctx(session_manager=FakeSessionManager([session]), task_runtime=runtime)

        res = await dispatcher.dispatch(
            "r1",
            "chat.abort",
            {
                "sessionKey": session.session_key,
                "taskId": "task-queued",
                "source": "webui_stop",
                "scope": "task",
            },
            ctx,
        )

        assert res.ok is True
        assert res.payload["aborted"] is True
        assert runtime.cancel_calls == [
            {
                "task_id": "task-queued",
                "session_key": session.session_key,
                "source": "webui_stop",
                "reason": "user_abort",
            }
        ]
        assert runtime.wait_calls == []
        assert task_background_cancel_calls == [(session.session_key, "task-queued")]
        assert approval_cancel_calls == []

    @pytest.mark.asyncio
    async def test_chat_task_scoped_stop_without_valid_task_id_never_widens_to_session_abort(
        self, dispatcher, session
    ):
        class Runtime:
            def __init__(self) -> None:
                self.list_calls = 0
                self.cancel_calls: list[dict[str, Any]] = []

            async def list(self, session_key: str | None = None):
                self.list_calls += 1
                return [SimpleNamespace(task_id="task-live", status="running")]

            async def cancel(self, **kwargs) -> int:
                self.cancel_calls.append(kwargs)
                return 1

        runtime = Runtime()
        ctx = make_ctx(session_manager=FakeSessionManager([session]), task_runtime=runtime)

        payloads = (
            {
                "sessionKey": session.session_key,
                "source": "webui_stop",
                "scope": "task",
            },
            {
                "sessionKey": session.session_key,
                "source": "webui_stop",
                "taskId": 17,
            },
            {
                "sessionKey": session.session_key,
                "source": "webui_stop",
                "taskId": " ",
            },
        )
        for index, payload in enumerate(payloads):
            res = await dispatcher.dispatch(
                f"r{index}",
                "chat.abort",
                payload,
                ctx,
            )
            assert res.ok is True
            assert res.payload["aborted"] is False
            assert res.payload["reason"] == "task_id_required"
        assert runtime.list_calls == 0
        assert runtime.cancel_calls == []

    @pytest.mark.asyncio
    async def test_chat_user_stop_cancels_all_descendant_subagent_sessions(
        self, dispatcher, session, monkeypatch
    ):
        child_key = "agent:worker:subagent:child"
        grandchild_key = "agent:reviewer:subagent:grandchild"
        unrelated_key = "agent:worker:subagent:unrelated"
        sessions = [
            session,
            FakeSession(
                session_key=child_key,
                spawned_by=session.session_key,
                parent_session_key=session.session_key,
            ),
            FakeSession(
                session_key=grandchild_key,
                spawned_by=child_key,
                parent_session_key=child_key,
            ),
            FakeSession(session_key=unrelated_key, spawned_by="agent:main:webchat:other"),
        ]

        class TreeSessionManager(FakeSessionManager):
            async def list_sessions(
                self,
                *,
                spawned_by: str | None = None,
                limit: int = 100,
                offset: int = 0,
            ) -> list[dict[str, Any]]:
                rows = list(self._storage._sessions.values())
                if spawned_by is not None:
                    rows = [row for row in rows if row.spawned_by == spawned_by]
                return [row.__dict__ for row in rows[offset : offset + limit]]

        class Runtime:
            def __init__(self) -> None:
                self.cancel_calls: list[str] = []
                self.successful_cancel_calls: list[str] = []
                self.wait_calls: list[str] = []
                self.active_tasks = {
                    session.session_key: "task-parent",
                    grandchild_key: "task-grandchild",
                }
                self.cancelled_tasks: dict[str, str] = {}

            async def list(self, session_key: str | None = None):
                task_id = self.active_tasks.get(session_key or "")
                if task_id is None:
                    return []
                status = "queued" if session_key == grandchild_key else "running"
                return [SimpleNamespace(task_id=task_id, status=status)]

            async def cancel(
                self,
                session_key: str | None = None,
                source: str | None = None,
                reason: str | None = None,
            ) -> int:
                assert source == "webui_stop"
                assert reason == "user_abort"
                assert session_key is not None
                self.cancel_calls.append(session_key)
                task_id = self.active_tasks.get(session_key)
                if task_id is None:
                    return 0
                self.successful_cancel_calls.append(session_key)
                self.cancelled_tasks[task_id] = session_key
                return 1

            async def wait(self, task_id: str):
                self.wait_calls.append(task_id)
                session_key = self.cancelled_tasks.pop(task_id)
                self.active_tasks.pop(session_key, None)
                if task_id == "task-parent":
                    # Reproduce the spawn race: the child session row existed
                    # during the first scan, but its runtime task appears only
                    # while the parent cancellation is draining.
                    self.active_tasks[child_key] = "task-child"
                return SimpleNamespace(task_id=task_id, status="cancelled")

        background_cancel_calls: list[str] = []
        persisted_cancel_calls: list[str] = []
        approval_cancel_calls: list[str] = []
        emitted: list[tuple[str, str, dict[str, Any]]] = []

        async def cancel_background(session_key: str) -> int:
            background_cancel_calls.append(session_key)
            return 1

        async def cancel_persisted(_state_dir: object, session_key: str) -> int:
            persisted_cancel_calls.append(session_key)
            return 1

        class ApprovalQueue:
            def resolve_pending_for_session(self, session_key: str, *, approved: bool) -> int:
                assert approved is False
                approval_cancel_calls.append(session_key)
                return 1

        async def emit(
            _ctx: RpcContext,
            session_key: str,
            event_name: str,
            payload: dict[str, Any],
        ) -> None:
            emitted.append((session_key, event_name, payload))

        monkeypatch.setattr(
            "opensquilla.gateway.subagent_announce.cancel_background_completion_for_session",
            cancel_background,
        )
        monkeypatch.setattr(
            "opensquilla.process_tree.cancel_persisted_processes_for_session",
            cancel_persisted,
        )
        monkeypatch.setattr(
            "opensquilla.gateway.approval_queue.get_approval_queue",
            lambda: ApprovalQueue(),
        )
        monkeypatch.setattr(rpc_sessions, "_emit_to_subscribers", emit)

        runtime = Runtime()
        manager = TreeSessionManager(sessions)
        ctx = make_ctx(session_manager=manager, task_runtime=runtime)

        res = await dispatcher.dispatch(
            "r1",
            "chat.abort",
            {"sessionKey": session.session_key, "source": "webui_stop"},
            ctx,
        )

        assert res.ok is True
        assert res.payload["aborted"] is True
        assert res.payload["cancelled_tasks"] == 3
        assert res.payload["cancelled_sessions"] == 3
        assert runtime.cancel_calls == [
            session.session_key,
            child_key,
            grandchild_key,
            child_key,
        ]
        assert runtime.successful_cancel_calls == [session.session_key, grandchild_key, child_key]
        assert runtime.wait_calls == ["task-parent", "task-grandchild", "task-child"]
        assert background_cancel_calls == [session.session_key, child_key, grandchild_key]
        assert persisted_cancel_calls == [session.session_key, child_key, grandchild_key]
        assert approval_cancel_calls == [
            session.session_key,
            child_key,
            grandchild_key,
            child_key,
        ]
        assert unrelated_key not in runtime.cancel_calls
        assert emitted == [
            (
                session.session_key,
                "sessions.changed",
                {
                    "schema_version": 1,
                    "key": session.session_key,
                    "reason": "cancellation_completed",
                },
            )
        ]

    async def test_task_scoped_stop_cancels_only_task_owned_subagent_descendants(
        self,
        dispatcher,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        root_key = "agent:main:webchat:owned-tree"
        child_key = "agent:worker:subagent:owned-child"
        grandchild_key = "agent:reviewer:subagent:owned-grandchild"
        finished_child_key = "agent:worker:subagent:owned-finished-child"
        sibling_key = "agent:worker:subagent:unrelated-sibling"
        session = FakeSession(session_key=root_key)

        def record(
            task_id: str,
            session_key: str,
            *,
            parent_task_id: str | None = None,
            parent_session_key: str | None = None,
            run_kind: str = "default",
            status: str = "running",
        ) -> SimpleNamespace:
            metadata = {}
            if parent_task_id is not None:
                metadata = {
                    "parent_task_id": parent_task_id,
                    "parent_session_key": parent_session_key,
                }
            return SimpleNamespace(
                task_id=task_id,
                session_key=session_key,
                status=status,
                run_kind=run_kind,
                details={"metadata": metadata},
            )

        rows = [
            record("task-root", root_key),
            record(
                "task-child",
                child_key,
                parent_task_id="task-root",
                parent_session_key=root_key,
                run_kind="subagent",
            ),
            record(
                "task-grandchild",
                grandchild_key,
                parent_task_id="task-child",
                parent_session_key=child_key,
                run_kind="subagent",
            ),
            record(
                "task-finished-child",
                finished_child_key,
                parent_task_id="task-root",
                parent_session_key=root_key,
                run_kind="subagent",
                status="succeeded",
            ),
            record(
                "task-sibling",
                sibling_key,
                parent_task_id="task-other-root",
                parent_session_key=root_key,
                run_kind="subagent",
            ),
        ]

        class Runtime:
            def __init__(self) -> None:
                self.cancel_calls: list[tuple[str, str]] = []

            async def status(self, task_id: str):
                return next(row for row in rows if row.task_id == task_id)

            async def list(
                self,
                session_key: str | None = None,
                status: str | None = None,
            ):
                return [
                    row
                    for row in rows
                    if (session_key is None or row.session_key == session_key)
                    and (status is None or row.status == status)
                ]

            async def cancel_exact(
                self,
                *,
                task_id: str,
                session_key: str,
                source: str,
                reason: str,
            ) -> int:
                assert source == "webui_stop"
                assert reason == "user_abort"
                row = next(
                    (
                        candidate
                        for candidate in rows
                        if candidate.task_id == task_id
                        and candidate.session_key == session_key
                        and candidate.status in {"queued", "running"}
                    ),
                    None,
                )
                if row is None:
                    return 0
                self.cancel_calls.append((session_key, task_id))
                row.status = "cancelled"
                return 1

            async def wait(self, task_id: str):
                return next(row for row in rows if row.task_id == task_id)

        completion_calls: list[tuple[str, str]] = []
        process_calls: list[tuple[str, str]] = []
        owned_cleanup_complete = asyncio.Event()

        async def cancel_completion(session_key: str, task_id: str) -> int:
            completion_calls.append((session_key, task_id))
            return 0

        async def cancel_processes(session_key: str, task_id: str) -> int:
            process_calls.append((session_key, task_id))
            if (session_key, task_id) == (
                finished_child_key,
                "task-finished-child",
            ):
                owned_cleanup_complete.set()
            return 0

        monkeypatch.setattr(
            "opensquilla.gateway.subagent_announce.cancel_background_completion_for_task",
            cancel_completion,
        )
        monkeypatch.setattr(
            "opensquilla.tools.builtin.shell.cancel_background_processes_for_task",
            cancel_processes,
        )
        monkeypatch.setattr(
            "opensquilla.tools.builtin.shell.active_background_process_task_owners",
            lambda: ((finished_child_key, "task-finished-child"),),
        )

        runtime = Runtime()
        response = await dispatcher.dispatch(
            "task-owned-tree",
            "chat.abort",
            {
                "sessionKey": root_key,
                "taskId": "task-root",
                "scope": "task",
                "source": "webui_stop",
            },
            make_ctx(
                session_manager=FakeSessionManager([session]),
                task_runtime=runtime,
            ),
        )

        assert response.ok is True
        assert response.payload["aborted"] is True
        # Exact Stop acknowledges once the root cancellation is accepted;
        # task-owned descendant and process cleanup continues in the background.
        await asyncio.wait_for(owned_cleanup_complete.wait(), timeout=0.2)
        assert runtime.cancel_calls == [
            (root_key, "task-root"),
            (child_key, "task-child"),
            (grandchild_key, "task-grandchild"),
        ]
        assert completion_calls == process_calls == [
            (root_key, "task-root"),
            (child_key, "task-child"),
            (grandchild_key, "task-grandchild"),
            (finished_child_key, "task-finished-child"),
        ]

    @pytest.mark.asyncio
    async def test_abort_waits_for_runtime_task_to_settle(self, dispatcher, session):
        class Runtime:
            def __init__(self) -> None:
                self.status = "running"
                self.cancel_calls: list[dict[str, Any]] = []
                self.wait_calls: list[str] = []

            async def list(self, session_key: str | None = None):
                assert session_key == session.session_key
                return [SimpleNamespace(task_id="task-live", status=self.status)]

            async def cancel(
                self,
                session_key: str | None = None,
                source: str | None = None,
                reason: str | None = None,
            ) -> int:
                self.cancel_calls.append(
                    {"session_key": session_key, "source": source, "reason": reason}
                )
                return 1

            async def wait(self, task_id: str):
                self.wait_calls.append(task_id)
                self.status = "cancelled"
                return SimpleNamespace(task_id=task_id, status=self.status)

        runtime = Runtime()
        ctx = make_ctx(session_manager=FakeSessionManager([session]), task_runtime=runtime)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.abort",
            {"key": session.session_key, "source": "webui_stop"},
            ctx,
        )

        assert res.ok is True
        assert runtime.cancel_calls == [
            {
                "session_key": session.session_key,
                "source": "webui_stop",
                "reason": "user_abort",
            }
        ]
        assert runtime.wait_calls == ["task-live"]

    @pytest.mark.ci_serial
    @pytest.mark.asyncio
    async def test_abort_runtime_drain_waits_concurrently_under_one_deadline(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ):
        class Runtime:
            def __init__(self) -> None:
                self.entered: set[str] = set()
                self.cancelled: set[str] = set()
                self.active_waits = 0
                self.peak_active_waits = 0
                self.never_release = asyncio.Event()

            async def wait(self, task_id: str):
                self.entered.add(task_id)
                self.active_waits += 1
                self.peak_active_waits = max(self.peak_active_waits, self.active_waits)
                try:
                    await self.never_release.wait()
                finally:
                    self.active_waits -= 1
                    self.cancelled.add(task_id)

        monkeypatch.setattr(rpc_sessions, "_ABORT_RUNTIME_CANCEL_DRAIN_SECONDS", 0.25)
        runtime = Runtime()
        started_at = rpc_sessions.time.monotonic()
        deadline = started_at + 0.05

        await asyncio.wait_for(
            rpc_sessions._drain_cancelled_task_runtime(
                runtime,
                session_key="agent:main:shared-drain",
                task_ids=("task-one", "task-two"),
                deadline_at_monotonic=deadline,
            ),
            timeout=0.5,
        )
        elapsed = rpc_sessions.time.monotonic() - started_at

        assert runtime.entered == {"task-one", "task-two"}
        assert runtime.peak_active_waits == 2
        assert runtime.cancelled == {"task-one", "task-two"}
        assert runtime.active_waits == 0
        assert elapsed < 0.15

    @pytest.mark.ci_serial
    @pytest.mark.asyncio
    async def test_abort_runtime_drain_does_not_join_stubborn_cancelled_waiter(
        self,
    ):
        release = asyncio.Event()
        cancellation_seen = asyncio.Event()
        finished = asyncio.Event()

        class Runtime:
            async def wait(self, _task_id: str):
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    cancellation_seen.set()
                    await release.wait()
                finally:
                    finished.set()

        started_at = rpc_sessions.time.monotonic()
        await asyncio.wait_for(
            rpc_sessions._drain_cancelled_task_runtime(
                Runtime(),
                session_key="agent:main:stubborn-drain",
                task_ids=("task-stubborn",),
                deadline_at_monotonic=started_at + 0.02,
            ),
            timeout=0.15,
        )
        elapsed = rpc_sessions.time.monotonic() - started_at

        assert cancellation_seen.is_set()
        assert finished.is_set() is False
        assert elapsed < 0.1

        release.set()
        await asyncio.wait_for(finished.wait(), timeout=0.2)

    @pytest.mark.ci_serial
    @pytest.mark.asyncio
    async def test_abort_slow_session_lookup_does_not_delay_compaction_cancel(
        self,
        dispatcher,
        monkeypatch: pytest.MonkeyPatch,
    ):
        from opensquilla.application import turn_cancellation

        session_key = "agent:main:abort-slow-lookup"
        owner_started = asyncio.Event()
        owner_release = asyncio.Event()
        lookup_started = asyncio.Event()
        lookup_cancelled = asyncio.Event()
        real_time = rpc_sessions.time
        real_wait = asyncio.wait
        wait_budgets: list[tuple[str, float | None]] = []

        class ControlledAbortClock:
            now = 0.0

            def monotonic(self) -> float:
                return self.now

            def __getattr__(self, name: str) -> Any:
                return getattr(real_time, name)

        clock = ControlledAbortClock()

        async def compaction_owner() -> None:
            owner_started.set()
            await owner_release.wait()

        class SlowStorage:
            async def get_session(self, key: str):
                assert key == session_key
                # Cancellation must already be requested before storage blocks.
                assert owner.cancelling() > 0
                lookup_started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    lookup_cancelled.set()

        class Manager:
            storage = SlowStorage()

        async def observe_wait(tasks, *, timeout=None, return_when=asyncio.ALL_COMPLETED):
            operation = "compaction_drain" if owner in tasks else "session_lookup"
            wait_budgets.append((operation, timeout))
            if operation == "session_lookup":
                await asyncio.wait_for(lookup_started.wait(), timeout=1.0)
            result = await real_wait(tasks, timeout=timeout, return_when=return_when)
            if operation == "session_lookup":
                # Account for the lookup's budget without counting host
                # scheduling delays against the shared Stop deadline.
                clock.now = 0.01
            return result

        monkeypatch.setattr(rpc_sessions, "_ABORT_RUNTIME_CANCEL_DRAIN_SECONDS", 0.05)
        monkeypatch.setattr(rpc_sessions, "_ABORT_SESSION_LOOKUP_SECONDS", 0.01)
        monkeypatch.setattr(rpc_sessions, "time", clock)
        observed_asyncio = SimpleNamespace(**(vars(asyncio) | {"wait": observe_wait}))
        monkeypatch.setattr(rpc_sessions, "asyncio", observed_asyncio)
        monkeypatch.setattr(turn_cancellation, "asyncio", observed_asyncio)
        owner = asyncio.create_task(compaction_owner())
        await asyncio.wait_for(owner_started.wait(), timeout=1.0)
        cache_break_monitor.register_active_compaction(
            session_key,
            "cmp-slow-lookup",
            owner,
        )
        try:
            # This outer watchdog catches an unbounded await; the actual
            # product timeouts and cancellation order are asserted below.
            res = await asyncio.wait_for(
                dispatcher.dispatch(
                    "r1",
                    "sessions.abort",
                    {"key": session_key},
                    make_ctx(session_manager=Manager()),
                ),
                timeout=1.0,
            )
            await asyncio.wait_for(asyncio.gather(owner, return_exceptions=True), timeout=1.0)
            await asyncio.wait_for(lookup_cancelled.wait(), timeout=1.0)
        finally:
            if not owner.done():
                owner.cancel()
                await asyncio.wait_for(asyncio.gather(owner, return_exceptions=True), timeout=1.0)

        assert res.ok is True
        assert res.payload["aborted"] is True
        assert res.payload["cancelled_compactions"] == 1
        assert owner.cancelled() is True
        assert [operation for operation, _ in wait_budgets] == [
            "session_lookup", "compaction_drain",
        ]
        assert [timeout for _, timeout in wait_budgets] == pytest.approx([0.01, 0.04])

    @pytest.mark.ci_serial
    @pytest.mark.asyncio
    async def test_abort_slow_runtime_cancel_cannot_extend_shared_stop_budget(
        self,
        dispatcher,
        session,
        monkeypatch: pytest.MonkeyPatch,
    ):
        cancel_entered = asyncio.Event()
        cancel_cancelled = asyncio.Event()
        real_time = rpc_sessions.time

        class ControlledAbortClock:
            expired = False

            def monotonic(self) -> float:
                return 1.0 if self.expired else 0.0

            def __getattr__(self, name: str) -> Any:
                return getattr(real_time, name)

        clock = ControlledAbortClock()

        class Runtime:
            async def list(self, session_key: str | None = None):
                assert session_key == session.session_key
                return [SimpleNamespace(task_id="task-stuck", status="running")]

            async def cancel(self, **_kwargs: Any) -> int:
                cancel_entered.set()
                clock.expired = True
                try:
                    await asyncio.Event().wait()
                finally:
                    cancel_cancelled.set()
                return 1

        async def cancel_background(_session_key: str) -> int:
            return 0

        async def session_tree_keys(_session_manager: Any, root_key: str) -> tuple[str, ...]:
            return (root_key,)

        async def emit(*_args: Any, **_kwargs: Any) -> None:
            return None

        monkeypatch.setattr(rpc_sessions, "_ABORT_RUNTIME_CANCEL_DRAIN_SECONDS", 0.05)
        monkeypatch.setattr(
            "opensquilla.gateway.subagent_announce.cancel_background_completion_for_session",
            cancel_background,
        )
        # Keep setup operations inside the shared budget regardless of runner
        # scheduling, then expire that same budget once Runtime.cancel starts.
        # asyncio's own monotonic clock remains real, so its timeout still
        # drives cancellation of the deliberately stuck runtime call.
        monkeypatch.setattr(rpc_sessions, "time", clock)
        monkeypatch.setattr(rpc_sessions, "_session_tree_keys", session_tree_keys)
        monkeypatch.setattr(rpc_sessions, "_emit_to_subscribers", emit)
        # The runtime cancellation intentionally never completes.  The
        # production handler must return on its shared budget, but a strict
        # wall-clock assertion is flaky on loaded Windows runners (scheduler
        # hand-off alone can exceed 150 ms).  A one-second outer bound still
        # catches an unbounded await while keeping the contract deterministic.
        res = await asyncio.wait_for(
            dispatcher.dispatch(
                "r1",
                "sessions.abort",
                {"key": session.session_key},
                make_ctx(
                    session_manager=FakeSessionManager([session]),
                    task_runtime=Runtime(),
                ),
            ),
            timeout=1.0,
        )
        await asyncio.wait_for(cancel_entered.wait(), timeout=1.0)
        await asyncio.wait_for(cancel_cancelled.wait(), timeout=1.0)

        assert res.ok is True

    @pytest.mark.asyncio
    async def test_abort_no_manager(self, dispatcher, ctx_no_manager):
        res = await dispatcher.dispatch("r1", "sessions.abort", {"key": "any"}, ctx_no_manager)
        assert res.ok is True  # no-op

    @pytest.mark.asyncio
    async def test_abort_not_found(self, dispatcher, ctx_with_sessions):
        res = await dispatcher.dispatch(
            "r1", "sessions.abort", {"key": "nonexistent"}, ctx_with_sessions
        )
        assert res.ok is False
        assert res.error.code == "NOT_FOUND"


class TestSessionsPatch:
    @pytest.mark.asyncio
    async def test_patch_valid(self, dispatcher, ctx_with_sessions, session):
        res = await dispatcher.dispatch(
            "r1",
            "sessions.patch",
            {"key": session.session_key, "displayName": "New Name"},
            ctx_with_sessions,
        )
        assert res.ok is True
        assert res.payload["key"] == session.session_key
        assert "displayName" in res.payload["updated"]

    @pytest.mark.asyncio
    async def test_patch_model_to_none_clears_canonical_session_pin(
        self,
        dispatcher,
        ctx_with_sessions,
        session,
    ):
        session.model = "provider/pinned"

        patched = await dispatcher.dispatch(
            "r1",
            "sessions.patch",
            {"key": session.session_key, "model": None},
            ctx_with_sessions,
        )
        resolved = await dispatcher.dispatch(
            "r2",
            "sessions.resolve",
            {"key": session.session_key},
            ctx_with_sessions,
        )

        assert patched.ok is True
        assert "model" in patched.payload["updated"]
        assert resolved.ok is True
        assert resolved.payload["model"] is None

    @pytest.mark.asyncio
    async def test_patch_rebinds_complete_named_profile_and_clears_stale_actual_pair(
        self,
        dispatcher,
    ):
        cfg = GatewayConfig()
        cfg.llm_profiles["openai:work"] = LlmProviderProfile(
            api_key="synthetic-named-secret",
            base_url="https://api.openai.com/v1",
        )
        session = FakeSession(
            provider_override="anthropic",
            model="claude-pin",
            model_provider="anthropic",
            model_override="claude-actual",
        )
        manager = FakeSessionManager([session])

        res = await dispatcher.dispatch(
            "r1",
            "sessions.patch",
            {
                "key": session.session_key,
                "provider": "openai",
                "model": "gpt-pin",
                "authProfile": "openai:work",
            },
            make_ctx(session_manager=manager, config=cfg),
        )

        assert res.ok is True
        assert res.payload["updated"] == ["model", "provider", "authProfile"]
        assert session.provider_override == "openai"
        assert session.model == "gpt-pin"
        assert session.auth_profile_override == "openai:work"
        assert session.auth_profile_override_source == "rpc"
        assert session.model_provider is None
        assert session.model_override is None
        assert "synthetic-named-secret" not in repr(res.payload)
        assert "openai:work" not in repr(res.payload)

    @pytest.mark.asyncio
    async def test_patch_provider_change_requires_model_in_same_request(
        self,
        dispatcher,
    ):
        session = FakeSession(
            provider_override="anthropic",
            model="claude-old",
            model_provider="anthropic",
            model_override="claude-actual",
        )
        manager = FakeSessionManager([session])

        res = await dispatcher.dispatch(
            "r1",
            "sessions.patch",
            {
                "key": session.session_key,
                "provider": "openai",
            },
            make_ctx(session_manager=manager),
        )

        assert res.ok is False
        assert res.error.code == "INVALID_PARAMS"
        assert res.error.details == {
            "reason": "session_deployment_requires_explicit_model"
        }
        assert session.provider_override == "anthropic"
        assert session.model == "claude-old"
        assert session.model_provider == "anthropic"
        assert session.model_override == "claude-actual"

    @pytest.mark.asyncio
    async def test_patch_auth_profile_change_requires_model_in_same_request(
        self,
        dispatcher,
    ):
        cfg = GatewayConfig()
        cfg.llm_profiles["openai:work"] = LlmProviderProfile(
            api_key="synthetic-named-secret",
            base_url="https://api.openai.com/v1",
        )
        session = FakeSession(
            provider_override="openai",
            model="gpt-old",
        )
        manager = FakeSessionManager([session])

        res = await dispatcher.dispatch(
            "r1",
            "sessions.patch",
            {
                "key": session.session_key,
                "authProfile": "openai:work",
            },
            make_ctx(session_manager=manager, config=cfg),
        )

        assert res.ok is False
        assert res.error.code == "INVALID_PARAMS"
        assert res.error.details == {
            "reason": "session_deployment_requires_explicit_model"
        }
        assert session.auth_profile_override is None

    @pytest.mark.asyncio
    async def test_patch_can_atomically_clear_complete_deployment(self, dispatcher):
        session = FakeSession(
            provider_override="openai",
            model="gpt-old",
            model_provider="openai",
            model_override="gpt-actual",
            auth_profile_override="openai:work",
            auth_profile_override_source="rpc",
        )
        manager = FakeSessionManager([session])

        res = await dispatcher.dispatch(
            "r1",
            "sessions.patch",
            {
                "key": session.session_key,
                "provider": None,
                "model": None,
                "authProfile": None,
            },
            make_ctx(session_manager=manager),
        )

        assert res.ok is True
        assert session.provider_override is None
        assert session.model is None
        assert session.auth_profile_override is None
        assert session.auth_profile_override_source is None
        assert session.model_provider is None
        assert session.model_override is None

    @pytest.mark.asyncio
    async def test_model_only_patch_clears_stale_physical_provenance(self, dispatcher):
        session = FakeSession(
            model="gpt-old",
            model_provider="openai",
            model_override="gpt-actual",
        )
        manager = FakeSessionManager([session])

        res = await dispatcher.dispatch(
            "r1",
            "sessions.patch",
            {
                "key": session.session_key,
                "model": "gpt-new",
            },
            make_ctx(session_manager=manager),
        )

        assert res.ok is True
        assert session.model == "gpt-new"
        assert session.model_provider is None
        assert session.model_override is None

    @pytest.mark.asyncio
    async def test_deployment_patch_waits_for_turn_lock_before_read_and_update(
        self,
        dispatcher,
    ):
        session = FakeSession(
            provider_override="anthropic",
            model="claude-old",
        )
        manager = FakeSessionManager([session])
        turn_runner = _RecordingTurnRunner()
        lock = turn_runner._get_session_lock(session.session_key)
        await lock.acquire()

        patch_task = asyncio.create_task(
            dispatcher.dispatch(
                "r1",
                "sessions.patch",
                {
                    "key": session.session_key,
                    "provider": "openai",
                    "model": "gpt-new",
                },
                make_ctx(session_manager=manager, turn_runner=turn_runner),
            )
        )
        await asyncio.sleep(0)

        assert patch_task.done() is False
        # Simulate the active turn finalizer persisting its old physical pair
        # while it still owns the same per-session turn lock.
        session.model_provider = "anthropic"
        session.model_override = "claude-actual"
        lock.release()

        res = await patch_task

        assert res.ok is True
        assert session.provider_override == "openai"
        assert session.model == "gpt-new"
        assert session.model_provider is None
        assert session.model_override is None

    @pytest.mark.asyncio
    async def test_patch_rejects_profile_mismatch_without_partial_mutation(
        self,
        dispatcher,
    ):
        cfg = GatewayConfig()
        cfg.llm_profiles["openai:work"] = LlmProviderProfile(
            api_key="synthetic-named-secret",
            base_url="https://api.openai.com/v1",
        )
        session = FakeSession(
            provider_override="openai",
            model="gpt-old",
            auth_profile_override="openai:work",
            auth_profile_override_source="rpc",
        )
        manager = FakeSessionManager([session])

        res = await dispatcher.dispatch(
            "r1",
            "sessions.patch",
            {
                "key": session.session_key,
                "provider": "anthropic",
                "model": "claude-new",
            },
            make_ctx(session_manager=manager, config=cfg),
        )

        assert res.ok is False
        assert res.error.code == "INVALID_PARAMS"
        assert res.error.details == {
            "reason": "named_auth_profile_provider_mismatch"
        }
        assert session.provider_override == "openai"
        assert session.model == "gpt-old"
        assert session.auth_profile_override == "openai:work"

    @pytest.mark.asyncio
    async def test_patch_not_found(self, dispatcher, ctx_with_sessions):
        res = await dispatcher.dispatch(
            "r1",
            "sessions.patch",
            {"key": "nonexistent", "displayName": "x"},
            ctx_with_sessions,
        )
        assert res.ok is False
        assert res.error.code == "NOT_FOUND"


class TestSessionsRename:
    @pytest.mark.asyncio
    async def test_rename_is_available_to_operator_write(
        self,
        dispatcher,
        session,
    ):
        ctx = make_ctx(
            session_manager=FakeSessionManager([session]),
            scopes=["operator.read", "operator.write"],
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.rename",
            {"key": session.session_key, "displayName": "  Renamed task  "},
            ctx,
        )

        assert res.ok is True
        assert res.payload == {
            "key": session.session_key,
            "updated": ["displayName"],
        }
        assert session.display_name == "Renamed task"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("display_name", "expected_ok"),
        [
            pytest.param("界" * 512, True, id="unicode-512"),
            pytest.param("界" * 513, False, id="unicode-513"),
            pytest.param("界" * 100_000, False, id="unicode-100000"),
        ],
    )
    async def test_rename_enforces_bounded_display_name(
        self,
        dispatcher,
        session,
        display_name: str,
        expected_ok: bool,
    ):
        ctx = make_ctx(
            session_manager=FakeSessionManager([session]),
            scopes=["operator.read", "operator.write"],
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.rename",
            {"key": session.session_key, "displayName": display_name},
            ctx,
        )

        assert res.ok is expected_ok
        if expected_ok:
            assert session.display_name == display_name
        else:
            assert res.error.code == "INVALID_PARAMS"
            assert res.error.details == {"field": "displayName", "maxLength": 512}
            assert session.display_name is None

    @pytest.mark.asyncio
    async def test_rename_rejects_admin_patch_fields(self, dispatcher, session):
        session.model = "original-model"
        ctx = make_ctx(
            session_manager=FakeSessionManager([session]),
            scopes=["operator.read", "operator.write"],
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.rename",
            {
                "key": session.session_key,
                "displayName": "Renamed task",
                "model": "unauthorized-model",
            },
            ctx,
        )

        assert res.ok is False
        assert res.error.code == "INVALID_PARAMS"
        assert res.error.details == {"unexpected_fields": ["model"]}
        assert session.display_name is None
        assert session.model == "original-model"


@pytest.mark.parametrize("checkpoint_fails", [False, True])
async def test_truncate_preserves_transcript_checkpoint(
    dispatcher, tmp_path, monkeypatch, checkpoint_fails
):
    from opensquilla.session.manager import SessionManager

    workspace = tmp_path / "workspace"
    monkeypatch.setenv("OPENSQUILLA_SESSION_ARCHIVE_DIR", str(tmp_path / "archives"))
    storage = await SessionStorage.open(tmp_path / "sessions.db")
    manager = SessionManager(storage, checkpoint_workspace_dir=workspace)
    try:
        key = "agent:main:webchat:checkpoint-rewrite"
        original = await manager.create(key)
        await manager.append_message(key, role="user", content="synthetic transcript to preserve")
        original_content = [entry.content for entry in await manager.get_transcript(key)]
        if checkpoint_fails:
            def fail_checkpoint(*_args, **_kwargs):
                raise OSError("synthetic disk failure")

            monkeypatch.setattr(
                "opensquilla.memory.checkpoint.append_checkpoint_events", fail_checkpoint,
            )

        result = await dispatcher.dispatch(
            "r1", "sessions.truncate", {"key": key, "maxMessages": 0},
            make_ctx(session_manager=manager),
        )

        current = await storage.get_session(key)
        transcript = await manager.get_transcript(key)
        if checkpoint_fails:
            assert result.ok is False
            assert result.error.code == "CHECKPOINT_FAILED"
            assert current.session_id == original.session_id
            assert current.epoch == original.epoch
            assert [entry.content for entry in transcript] == original_content
        else:
            assert result.ok is True
            assert transcript == []
            receipts = await storage.list_memory_durable_receipts(
                session_key=key, session_id=original.session_id,
                scope="checkpoint", status="checkpoint_saved",
            )
            assert len(receipts) == 1
            events = [
                json.loads(line)
                for line in (workspace / receipts[0].source_path).read_text().splitlines()
            ]
            assert [event["content"] for event in events] == original_content
    finally:
        await storage.close()


@pytest.mark.parametrize("checkpoint_setup", ["unconfigured", "unavailable", "long_session_key"])
async def test_reset_archives_canonical_history_without_memory_checkpoint(
    dispatcher, tmp_path, monkeypatch, checkpoint_setup
):
    from opensquilla.paths import native_io_path
    from opensquilla.session.manager import SessionManager

    archive_dir = tmp_path / "archives"
    monkeypatch.setenv("OPENSQUILLA_SESSION_ARCHIVE_DIR", str(archive_dir))
    workspace = tmp_path / "workspace"
    if checkpoint_setup == "unavailable":
        workspace.mkdir()
        (workspace / "memory").write_text("occupied", encoding="utf-8")
    storage = await SessionStorage.open(tmp_path / "sessions.db")
    manager = SessionManager(
        storage,
        checkpoint_workspace_dir=None if checkpoint_setup == "unconfigured" else workspace,
    )
    try:
        suffix = "a" * 260 if checkpoint_setup == "long_session_key" else "archive-reset"
        key = f"agent:main:webchat:{suffix}"
        original = await manager.create(key)
        for index in range(4):
            await manager.append_message(key, "user", f"synthetic message {index}")
        await manager.persist_compaction_result(
            key,
            "synthetic summary",
            [{"role": "assistant", "content": "synthetic latest reply"}],
            compaction_id="cmp_reset_archive",
        )
        canonical_before_reset = [
            entry.model_dump(mode="json") for entry in await manager.get_canonical_transcript(key)
        ]

        result = await dispatcher.dispatch(
            "r1", "sessions.reset", {"key": key}, make_ctx(session_manager=manager)
        )

        assert result.ok is True, result.error
        current = await storage.get_session(key)
        assert current.session_id != original.session_id
        assert current.epoch == original.epoch + 1
        assert await manager.get_transcript(key) == []
        archives = list(archive_dir.glob("*.json"))
        assert len(archives) == 1
        archived = json.loads(native_io_path(archives[0]).read_text(encoding="utf-8"))
        assert archived["session_key"] == key
        assert archived["session_id"] == original.session_id
        assert archived["transcript_entries"] == canonical_before_reset
        assert archived["summaries"][0]["compaction_id"] == "cmp_reset_archive"
    finally:
        await storage.close()


@pytest.mark.parametrize("force", [False, True])
async def test_reset_archive_failure_preserves_history_and_generation(
    dispatcher, tmp_path, monkeypatch, force
):
    from opensquilla.session.manager import SessionManager
    from opensquilla.session.models import SessionSummary

    archive_path = tmp_path / "not-a-directory"
    archive_path.write_text("occupied", encoding="utf-8")
    monkeypatch.setenv("OPENSQUILLA_SESSION_ARCHIVE_DIR", str(archive_path))
    storage = await SessionStorage.open(tmp_path / "sessions.db")
    manager = SessionManager(storage)
    try:
        key = "agent:main:webchat:archive-failure"
        original = await manager.create(key)
        await manager.append_message(key, "user", "synthetic message to preserve")
        await storage.save_summary(
            SessionSummary(
                session_key=key, session_id=original.session_id,
                summary_text="synthetic summary to preserve",
            )
        )
        transcript_before_reset = await manager.get_transcript(key)
        summaries_before_reset = await storage.get_all_summaries(original.session_id)

        result = await dispatcher.dispatch(
            "r1", "sessions.reset", {"key": key, "force": force},
            make_ctx(session_manager=manager),
        )

        assert result.ok is False
        assert result.error.code == "INTERNAL_ERROR"
        current = await storage.get_session(key)
        assert current.session_id == original.session_id
        assert current.epoch == original.epoch
        assert await manager.get_transcript(key) == transcript_before_reset
        assert await storage.get_all_summaries(original.session_id) == summaries_before_reset
    finally:
        await storage.close()


class TestSessionsReset:
    @pytest.mark.asyncio
    async def test_reset_valid(self, dispatcher, ctx_with_sessions, session):
        before = session.session_id
        res = await dispatcher.dispatch(
            "r1", "sessions.reset", {"key": session.session_key}, ctx_with_sessions
        )
        assert res.ok is True
        assert res.payload["session_id"] != before
        assert res.payload["previous_session_id"] == before
        assert res.payload["epoch"] == 1

    @pytest.mark.asyncio
    async def test_reset_allowed_for_operator_write_scope(self, dispatcher, session):
        ctx = make_ctx(
            session_manager=FakeSessionManager([session]),
            scopes=["operator.read", "operator.write"],
        )

        res = await dispatcher.dispatch("r1", "sessions.reset", {"key": session.session_key}, ctx)

        assert res.ok is True
        assert ctx.session_manager.applied_intents == [(session.session_key, "reset_same_key")]

    @pytest.mark.asyncio
    async def test_reset_lets_recently_completed_runtime_task_settle(self, dispatcher, session):
        class RuntimeSettlesAfterDoneRace:
            def __init__(self) -> None:
                self.status = "running"
                self.wait_calls: list[str] = []
                self.cancel_calls = 0
                self.cancelled = False

            async def list(self, session_key: str | None = None):
                assert session_key == session.session_key
                return [SimpleNamespace(task_id="task-race", status=self.status)]

            async def wait(self, task_id: str):
                self.wait_calls.append(task_id)
                self.status = "succeeded"
                return SimpleNamespace(task_id=task_id, status=self.status)

            async def cancel(self, session_key: str | None = None):
                self.cancel_calls += 1
                assert session_key == session.session_key
                if self.status in {"queued", "running"}:
                    self.cancelled = True
                    self.status = "cancelled"
                    return 1
                return 0

        runtime = RuntimeSettlesAfterDoneRace()
        ctx = make_ctx(session_manager=FakeSessionManager([session]), task_runtime=runtime)

        res = await dispatcher.dispatch("r1", "sessions.reset", {"key": session.session_key}, ctx)

        assert res.ok is True
        assert runtime.wait_calls == ["task-race"]
        assert runtime.cancel_calls == 1
        assert runtime.cancelled is False

    @pytest.mark.asyncio
    async def test_reset_uses_session_lock(
        self, dispatcher, session
    ):
        manager = FakeSessionManager([session])
        turn_runner = _RecordingTurnRunner()
        lock = turn_runner._get_session_lock(session.session_key)
        await lock.acquire()
        ctx = make_ctx(
            session_manager=manager,
            turn_runner=turn_runner,
        )
        reset_task = asyncio.create_task(
            dispatcher.dispatch(
                "r1",
                "sessions.reset",
                {"key": session.session_key},
                ctx,
            )
        )
        await asyncio.sleep(0)

        assert manager.applied_intents == []
        assert reset_task.done() is False

        lock.release()
        res = await reset_task

        assert res.ok is True
        assert manager.applied_intents == [(session.session_key, "reset_same_key")]

    @pytest.mark.asyncio
    async def test_reset_not_found(self, dispatcher, ctx_with_sessions):
        res = await dispatcher.dispatch(
            "r1", "sessions.reset", {"key": "nonexistent"}, ctx_with_sessions
        )
        assert res.ok is False
        assert res.error.code == "NOT_FOUND"


class TestSessionsDelete:
    @pytest.fixture(autouse=True)
    def _isolated_approval_queue(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ):
        from opensquilla.application.approval_queue import ApprovalQueue

        queue = ApprovalQueue(db_path=str(tmp_path / "approval_queue.sqlite"))
        monkeypatch.setattr(
            "opensquilla.gateway.approval_queue.get_approval_queue",
            lambda: queue,
        )
        try:
            yield queue
        finally:
            queue.close()

    @pytest.mark.asyncio
    async def test_delete_valid(self, dispatcher, ctx_with_sessions, session):
        res = await dispatcher.dispatch(
            "r1", "sessions.delete", {"key": session.session_key}, ctx_with_sessions
        )
        assert res.ok is True

    @pytest.mark.asyncio
    async def test_delete_not_found(
        self,
        dispatcher,
        ctx_with_sessions,
        _isolated_approval_queue,
    ):
        missing_key = "agent:main:webchat:nonexistent"
        approval_id = _isolated_approval_queue.request(
            "exec",
            {"sessionKey": missing_key, "toolName": "orphaned-shell"},
        )
        res = await dispatcher.dispatch(
            "r1", "sessions.delete", {"key": missing_key}, ctx_with_sessions
        )
        # Bulk-delete returns ok=True but populates errors list for missing keys
        assert res.ok is True
        assert res.payload["deleted"] == []
        assert len(res.payload["errors"]) == 1
        assert _isolated_approval_queue.get(approval_id).resolution == "expired"

    @pytest.mark.asyncio
    async def test_delete_waits_for_session_lock(self, dispatcher, session):
        manager = FakeSessionManager([session])
        turn_runner = _RecordingTurnRunner()
        lock = turn_runner._get_session_lock(session.session_key)
        await lock.acquire()
        ctx = make_ctx(session_manager=manager, turn_runner=turn_runner)

        delete_task = asyncio.create_task(
            dispatcher.dispatch(
                "r1",
                "sessions.delete",
                {"key": session.session_key},
                ctx,
            )
        )
        await asyncio.sleep(0)

        assert await manager._storage.get_session(session.session_key) is session
        assert delete_task.done() is False

        lock.release()
        res = await delete_task

        assert res.ok is True
        assert await manager._storage.get_session(session.session_key) is None

    @pytest.mark.asyncio
    async def test_delete_legacy_alias_uses_canonical_session_lock(self, dispatcher):
        session = FakeSession(session_key="agent:main:webchat:default")
        manager = FakeSessionManager([session])
        turn_runner = _RecordingTurnRunner()
        canonical_lock = turn_runner._get_session_lock(session.session_key)
        await canonical_lock.acquire()
        ctx = make_ctx(session_manager=manager, turn_runner=turn_runner)

        delete_task = asyncio.create_task(
            dispatcher.dispatch(
                "r1",
                "sessions.delete",
                {"key": "webchat:default"},
                ctx,
            )
        )
        await asyncio.sleep(0)

        assert delete_task.done() is False
        assert await manager._storage.get_session(session.session_key) is session

        canonical_lock.release()
        res = await delete_task

        assert res.ok is True
        assert res.payload["deleted"] == ["webchat:default"]
        assert await manager._storage.get_session(session.session_key) is None

    @pytest.mark.asyncio
    async def test_delete_legacy_alias_expires_canonical_session_approval(
        self,
        dispatcher,
        _isolated_approval_queue,
    ):
        session = FakeSession(session_key="agent:main:webchat:default")
        manager = FakeSessionManager([session])
        approval_id = _isolated_approval_queue.request(
            "exec",
            {"sessionKey": session.session_key, "toolName": "synthetic-shell"},
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.delete",
            {"key": "webchat:default"},
            make_ctx(session_manager=manager),
        )

        assert res.ok is True
        assert res.payload == {"deleted": ["webchat:default"], "errors": []}
        assert _isolated_approval_queue.get(approval_id).resolution == "expired"

    @pytest.mark.asyncio
    async def test_delete_expires_owned_approvals_and_evicts_runtime_state(
        self,
        dispatcher,
        session,
        _isolated_approval_queue,
    ):
        queue = _isolated_approval_queue
        events: list[tuple[str, dict[str, Any]]] = []
        queue.add_event_listener(lambda event, info: events.append((event, info)))
        matching_ids = [
            queue.request(
                "exec",
                {"sessionKey": session.session_key, "toolName": "synthetic-shell"},
            ),
            queue.request(
                "plugin",
                {"session_key": session.session_key, "pluginId": "synthetic-plugin"},
            ),
        ]
        queue.claim_resolution(matching_ids[-1])
        unrelated_id = queue.request(
            "exec",
            {"sessionKey": "agent:main:webchat:unrelated", "toolName": "other-shell"},
        )
        unscoped_id = queue.request("plugin", {"pluginId": "unscoped-plugin"})

        manager = FakeSessionManager([session])
        evicted: list[tuple[str, str | None]] = []

        def evict_runtime_state(
            session_key: str,
            *,
            session_id: str | None = None,
        ) -> None:
            evicted.append((session_key, session_id))

        manager.evict_session_runtime_state = evict_runtime_state  # type: ignore[attr-defined]
        res = await dispatcher.dispatch(
            "r1",
            "sessions.delete",
            {"key": session.session_key},
            make_ctx(session_manager=manager),
        )

        assert res.ok is True
        assert res.payload == {"deleted": [session.session_key], "errors": []}
        assert await manager._storage.get_session(session.session_key) is None
        assert evicted == [(session.session_key, session.session_id)]
        for approval_id in matching_ids:
            entry = queue.get(approval_id)
            assert entry.resolved is True
            assert entry.approved is False
            assert entry.resolution == "expired"
        assert queue.get(unrelated_id).resolved is False
        assert queue.get(unscoped_id).resolved is False
        assert {
            info["id"]
            for event, info in events
            if event == "resolved"
        } == set(matching_ids)

    @pytest.mark.asyncio
    async def test_delete_evicts_only_the_deleted_session_stream(
        self,
        dispatcher,
        session,
        monkeypatch: pytest.MonkeyPatch,
    ):
        sibling_key = "agent:main:subagent:delete-stream-sibling"
        streams = SessionStreamRegistry()
        streams.record(
            session.session_key,
            "task.failed",
            {"task_id": "task-deleted", "status": "failed"},
        )
        streams.record(
            sibling_key,
            "task.failed",
            {"task_id": "task-sibling", "status": "failed"},
        )
        monkeypatch.setattr(rpc_sessions, "get_session_streams", lambda: streams)

        res = await dispatcher.dispatch(
            "delete-stream-eviction",
            "sessions.delete",
            {"key": session.session_key},
            make_ctx(session_manager=FakeSessionManager([session])),
        )

        assert res.ok is True
        assert streams.replay(session.session_key, 0).events == []
        assert [
            event.event_name for event in streams.replay(sibling_key, 0).events
        ] == ["task.failed"]

    @pytest.mark.asyncio
    async def test_delete_holds_lifecycle_fences_through_cleanup(
        self,
        dispatcher,
        monkeypatch: pytest.MonkeyPatch,
        session,
        _isolated_approval_queue,
    ):
        order: list[str] = []
        active_fences: set[str] = set()

        @asynccontextmanager
        async def fence(name: str, keys: list[str]):
            assert keys == [session.session_key]
            order.append(f"{name}:enter")
            active_fences.add(name)
            try:
                yield
            finally:
                active_fences.remove(name)
                order.append(f"{name}:exit")

        class WriteLock:
            async def __aenter__(self):
                order.append("write:enter")
                active_fences.add("write")

            async def __aexit__(self, *_args):
                active_fences.remove("write")
                order.append("write:exit")

        manager = FakeSessionManager([session])
        original_delete = manager._storage.delete_session

        async def observed_delete(key: str) -> None:
            assert active_fences == {"background", "runtime", "direct", "write"}
            order.append("delete")
            await original_delete(key)

        manager._storage.delete_session = observed_delete  # type: ignore[method-assign]

        def evict_runtime_state(
            session_key: str,
            *,
            session_id: str | None = None,
        ) -> None:
            assert session_key == session.session_key
            assert session_id == session.session_id
            assert active_fences == {"background", "runtime", "direct", "write"}
            order.append("evict")

        manager.evict_session_runtime_state = evict_runtime_state  # type: ignore[attr-defined]

        async def drain_router(keys: list[str]) -> None:
            assert keys == [session.session_key]
            assert active_fences == {"background", "runtime", "direct", "write"}
            order.append("router-drain")

        original_expire = _isolated_approval_queue.expire_pending_for_session

        def observed_expire(key: str) -> int:
            assert key == session.session_key
            assert active_fences == {"background", "runtime", "direct", "write"}
            order.append("expire")
            return original_expire(key)

        monkeypatch.setattr(
            rpc_sessions,
            "quiesce_background_completion_sessions",
            lambda keys: fence("background", keys),
        )
        monkeypatch.setattr(
            rpc_sessions,
            "get_agent_task_registry",
            lambda: SimpleNamespace(
                quiesce_sessions=lambda keys: fence("direct", keys),
            ),
        )
        monkeypatch.setattr(
            rpc_sessions,
            "drain_pending_flushes_for_sessions",
            drain_router,
        )
        monkeypatch.setattr(
            _isolated_approval_queue,
            "expire_pending_for_session",
            observed_expire,
        )
        ctx = make_ctx(
            session_manager=manager,
            task_runtime=SimpleNamespace(
                quiesce_sessions=lambda keys: fence("runtime", keys),
            ),
            turn_runner=SimpleNamespace(
                get_session_lock=lambda _key: WriteLock(),
            ),
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.delete",
            {"key": session.session_key},
            ctx,
        )

        assert res.ok is True
        assert order == [
            "background:enter",
            "runtime:enter",
            "direct:enter",
            "write:enter",
            "router-drain",
            "expire",
            "delete",
            "evict",
            "write:exit",
            "direct:exit",
            "runtime:exit",
            "background:exit",
        ]

    @pytest.mark.asyncio
    async def test_delete_keeps_admission_fenced_until_material_worker_finishes(
        self, dispatcher, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ):
        from opensquilla.artifacts import ArtifactStore
        from opensquilla.attachment_refs import write_transcript_material
        from opensquilla.gateway.agent_tasks import AgentTaskRegistry
        from opensquilla.gateway.boot import build_session_material_cleanup
        from opensquilla.gateway.task_runtime import TaskRuntime
        from opensquilla.session import material_cleanup
        from opensquilla.session.manager import SessionManager

        config = _ctx_config_with_media_root(tmp_path / "media")
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        config.workspace_dir = str(workspace)
        node = SessionNode(session_key="agent:main:webchat:fenced-cleanup", session_id="old")
        loop = asyncio.get_running_loop()
        worker_started = asyncio.Event()
        worker_finished = threading.Event()
        release_worker = threading.Event()
        second_delete_started = asyncio.Event()
        admission_started = asyncio.Event()
        admitted = asyncio.Event()
        original_delete_artifacts = ArtifactStore.delete_session_artifacts

        def slow_delete_artifacts(store, session_id):
            loop.call_soon_threadsafe(worker_started.set)
            try:
                if not release_worker.wait(timeout=10):
                    raise TimeoutError("test did not release material worker")
                return original_delete_artifacts(store, session_id)
            finally:
                worker_finished.set()

        async def unexpected_turn(_run):
            pytest.fail("this test only exercises the admission boundary")

        registry = AgentTaskRegistry()
        monkeypatch.setattr(rpc_sessions, "get_agent_task_registry", lambda: registry)
        monkeypatch.setattr(ArtifactStore, "delete_session_artifacts", slow_delete_artifacts)
        monkeypatch.setattr(material_cleanup, "_hook", build_session_material_cleanup(config))
        async with SessionStorage(tmp_path / "sessions.db") as storage:
            await storage.upsert_session(node)
            write_transcript_material(
                media_root=Path(config.attachments.media_root), session_id=node.session_id,
                payload=b"deleted session material",
            )
            runtime = TaskRuntime(
                storage=storage, turn_handler=unexpected_turn, running_heartbeat_interval_s=None,
            )
            original_quiesce = runtime.quiesce_sessions
            delete_count = 0

            @asynccontextmanager
            async def observed_quiesce(keys):
                nonlocal delete_count
                delete_count += 1
                if delete_count == 2:
                    second_delete_started.set()
                async with original_quiesce(keys):
                    yield

            monkeypatch.setattr(runtime, "quiesce_sessions", observed_quiesce)
            ctx = make_ctx(
                session_manager=SessionManager(storage, inject_time_prefix=False),
                config=config, task_runtime=runtime,
                turn_runner=SimpleNamespace(get_session_lock=runtime._get_session_lock_for_turn),
            )

            async def enter_admission():
                admission_started.set()
                async with runtime.collect_admission(node.session_key):
                    assert worker_finished.is_set()
                    admitted.set()

            deleting = asyncio.create_task(dispatcher.dispatch(
                "first-delete", "sessions.delete", {"key": node.session_key}, ctx,
            ))
            pending = [deleting]
            try:
                await asyncio.wait_for(worker_started.wait(), timeout=5)
                assert not worker_finished.is_set()
                assert await storage.get_session(node.session_key) is None
                admission = asyncio.create_task(enter_admission())
                second_delete = asyncio.create_task(dispatcher.dispatch(
                    "second-delete", "sessions.delete", {"key": node.session_key}, ctx,
                ))
                pending.extend((admission, second_delete))
                await asyncio.wait_for(admission_started.wait(), timeout=2)
                await asyncio.wait_for(second_delete_started.wait(), timeout=2)
                for _ in range(2):
                    deleting.cancel()
                    await asyncio.sleep(0)
                    assert not deleting.done()
                    assert not second_delete.done()
                    assert not admitted.is_set()
                release_worker.set()
                with pytest.raises(asyncio.CancelledError):
                    await deleting
                await asyncio.wait_for(admission, timeout=2)
                assert (await asyncio.wait_for(second_delete, timeout=2)).ok
                assert admitted.is_set()
                assert worker_finished.is_set()
            finally:
                release_worker.set()
                await asyncio.gather(*pending, return_exceptions=True)

    @pytest.mark.asyncio
    async def test_delete_finishes_after_rpc_cancellation(
        self,
        dispatcher,
        session,
        _isolated_approval_queue,
    ):
        manager = FakeSessionManager([session])
        delete_started = asyncio.Event()
        release_delete = asyncio.Event()
        original_delete = manager._storage.delete_session
        evicted: list[tuple[str, str | None]] = []

        async def paused_delete(key: str) -> None:
            delete_started.set()
            await release_delete.wait()
            await original_delete(key)

        manager._storage.delete_session = paused_delete  # type: ignore[method-assign]
        manager.evict_session_runtime_state = (  # type: ignore[attr-defined]
            lambda key, *, session_id=None: evicted.append((key, session_id))
        )
        approval_id = _isolated_approval_queue.request(
            "plugin",
            {"session_key": session.session_key, "pluginId": "synthetic-plugin"},
        )

        deleting = asyncio.create_task(
            dispatcher.dispatch(
                "r1",
                "sessions.delete",
                {"key": session.session_key},
                make_ctx(session_manager=manager),
            )
        )
        await asyncio.wait_for(delete_started.wait(), timeout=1)
        deleting.cancel()
        await asyncio.sleep(0)
        assert deleting.done() is False

        release_delete.set()
        with pytest.raises(asyncio.CancelledError):
            await deleting

        assert await manager._storage.get_session(session.session_key) is None
        assert _isolated_approval_queue.get(approval_id).resolution == "expired"
        assert evicted == [(session.session_key, session.session_id)]

    @pytest.mark.asyncio
    async def test_bulk_delete_isolates_failures_and_repeated_cleanup_is_idempotent(
        self,
        dispatcher,
        session,
        _isolated_approval_queue,
    ):
        missing_key = "agent:main:webchat:missing-bulk"
        manager = FakeSessionManager([session])
        matching_ids = [
            _isolated_approval_queue.request(
                "exec",
                {"sessionKey": session.session_key, "toolName": "existing-shell"},
            ),
            _isolated_approval_queue.request(
                "plugin",
                {"session_key": missing_key, "pluginId": "orphaned-plugin"},
            ),
        ]
        resolved_events: list[str] = []
        _isolated_approval_queue.add_event_listener(
            lambda event, info: (
                resolved_events.append(str(info["id"]))
                if event == "resolved"
                else None
            )
        )
        ctx = make_ctx(session_manager=manager)

        first = await dispatcher.dispatch(
            "r1",
            "sessions.delete",
            {"keys": [session.session_key, missing_key]},
            ctx,
        )
        second = await dispatcher.dispatch(
            "r2",
            "sessions.delete",
            {"keys": [session.session_key, missing_key]},
            ctx,
        )

        assert first.ok is True
        assert first.payload["deleted"] == [session.session_key]
        assert len(first.payload["errors"]) == 1
        assert second.ok is True
        assert second.payload["deleted"] == []
        assert len(second.payload["errors"]) == 2
        assert {
            _isolated_approval_queue.get(approval_id).resolution
            for approval_id in matching_ids
        } == {"expired"}
        assert resolved_events == matching_ids


class TestSessionsTruncate:
    @pytest.mark.asyncio
    async def test_truncate_valid_preserves_hard_truncate_semantics(
        self, dispatcher, ctx_with_sessions, session
    ):
        res = await dispatcher.dispatch(
            "r1", "sessions.truncate", {"key": session.session_key}, ctx_with_sessions
        )

        assert res.ok is True
        assert res.payload["mode"] == "truncate"
        assert ctx_with_sessions.session_manager.truncate_calls == [(session.session_key, 20)]
        assert ctx_with_sessions.session_manager.compact_calls == []

    @pytest.mark.asyncio
    async def test_truncate_noop_does_not_require_checkpoint(self, dispatcher, session):
        manager = FakeSessionManager([session])
        manager.transcript = [SimpleNamespace(id=1, content="message to keep")]
        manager.record_memory_checkpoint = AsyncMock(side_effect=OSError("disk full"))

        result = await dispatcher.dispatch(
            "r1", "sessions.truncate", {"key": session.session_key, "maxMessages": 1},
            make_ctx(session_manager=manager),
        )

        assert result.ok is True
        manager.record_memory_checkpoint.assert_not_awaited()
        assert manager.truncate_calls == [(session.session_key, 1)]

    @pytest.mark.asyncio
    async def test_truncate_force_requires_admin_even_without_transcript(self, dispatcher, session):
        manager = FakeSessionManager([session])

        result = await dispatcher.dispatch(
            "r1", "sessions.truncate", {"key": session.session_key, "force": True},
            make_ctx(session_manager=manager, scopes=["operator.read", "operator.write"]),
        )

        assert result.ok is False
        assert result.error.code == "permission_denied"
        assert manager.truncate_calls == []


    @pytest.mark.asyncio
    async def test_truncate_refuses_stale_checkpoint_for_later_removed_messages(
        self, dispatcher, session
    ):
        manager = FakeSessionManager([session])
        manager.transcript = [
            SimpleNamespace(id=1, content="checkpointed"),
            SimpleNamespace(id=2, content="not checkpointed"),
        ]
        manager._storage.memory_durable_receipts.append(
            _checkpoint_receipt(
                session,
                turn_id="cmp-truncate-old",
                entries=manager.transcript[:1],
            )
        )
        manager.record_memory_checkpoint = AsyncMock(side_effect=OSError("disk full"))
        ctx = make_ctx(session_manager=manager)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.truncate",
            {"key": session.session_key, "maxMessages": 0},
            ctx,
        )

        assert res.ok is False
        assert res.error.code == "CHECKPOINT_FAILED"
        assert manager.truncate_calls == []


    @pytest.mark.asyncio
    async def test_truncate_reuses_covering_checkpoint(
        self, dispatcher, session
    ):
        manager = FakeSessionManager([session])
        manager.transcript = [
            SimpleNamespace(id=1, content="message to remove"),
            SimpleNamespace(id=2, content="message to keep"),
        ]
        manager._storage.memory_durable_receipts.append(
            _checkpoint_receipt(
                session,
                turn_id="cmp-truncate",
                entries=manager.transcript[:1],
            )
        )
        manager.record_memory_checkpoint = AsyncMock(side_effect=AssertionError("duplicate write"))
        ctx = make_ctx(session_manager=manager)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.truncate",
            {"key": session.session_key, "maxMessages": 1},
            ctx,
        )

        assert res.ok is True
        assert manager.truncate_calls == [(session.session_key, 1)]
        manager.record_memory_checkpoint.assert_not_awaited()


    @pytest.mark.asyncio
    async def test_truncate_refuses_orphaned_checkpoint_receipt(self, dispatcher, session):
        manager = FakeSessionManager([session])
        manager.transcript = [SimpleNamespace(content="message to preserve")]
        manager._storage.memory_durable_receipts.append(
            _checkpoint_receipt(
                session,
                turn_id="cmp-orphaned",
                entries=manager.transcript,
                status="receipt_orphaned",
            )
        )
        manager.record_memory_checkpoint = AsyncMock(side_effect=OSError("disk full"))
        ctx = make_ctx(session_manager=manager)

        res = await dispatcher.dispatch(
            "r1", "sessions.truncate", {"key": session.session_key, "maxMessages": 0}, ctx
        )

        assert res.ok is False
        assert res.error.code == "CHECKPOINT_FAILED"
        assert manager.truncate_calls == []


class TestSessionsContextCompact:
    @pytest.mark.asyncio
    async def test_context_compact_summarizes_instead_of_truncating(
        self, dispatcher, ctx_with_sessions, session
    ):
        ctx_with_sessions.provider_selector = _FakeProviderSelector()
        res = await dispatcher.dispatch(
            "r1",
            "sessions.contextCompact",
            {"key": session.session_key, "contextWindowTokens": 1234},
            ctx_with_sessions,
        )

        assert res.ok is True
        assert res.payload["key"] == session.session_key
        assert res.payload["compacted"] is True
        assert res.payload["applied"] is True
        assert res.payload["durability"] == "durable"
        assert res.payload["user_visible"] is True
        assert res.payload["mode"] == "summary"
        assert res.payload["summary_len"] == len(ctx_with_sessions.session_manager.compact_summary)
        assert res.payload["context_window_tokens"] == 1234
        compact_call = ctx_with_sessions.session_manager.compact_calls[0]
        assert compact_call[:2] == (session.session_key, 1234)
        assert ctx_with_sessions.session_manager.truncate_calls == []
        assert res.payload["tokens_before"] == 1200
        assert res.payload["tokens_after"] == 400
        assert res.payload["remaining_budget_tokens"] == 834
        assert res.payload["removed_count"] == 1
        assert res.payload["kept_count"] == 0
        correlation = ctx_with_sessions.session_manager.compact_kwargs[0][
            "provider_request_correlation"
        ]
        assert correlation.session_id == session.session_id
        assert correlation.turn_id.startswith("cmp_")
        assert correlation.execution_id
        assert correlation.call_kind == "auxiliary.compaction"

    @pytest.mark.asyncio
    async def test_context_compact_client_window_cannot_expand_stable_consumer(
        self,
        dispatcher,
        session,
    ):
        manager = FakeSessionManager([session])
        config = GatewayConfig(
            llm={
                "provider": "openai",
                "model": "gpt-stable",
                "api_key": "dummy-key",
                "base_url": "https://api.openai.com/v1",
                "context_window_tokens": 4096,
                "max_tokens": 512,
            },
            context_budget_tokens=100_000,
        )
        current = ProviderConfig(
            provider="openai",
            model="gpt-stable",
            api_key="dummy-key",
            base_url="https://api.openai.com/v1",
        )
        selector = SimpleNamespace(
            current_config=current,
            remaining_chain=lambda: [current],
        )
        ctx = make_ctx(
            session_manager=manager,
            provider_selector=selector,
            config=config,
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.contextCompact",
            {
                "key": session.session_key,
                "contextWindowTokens": 999_999,
            },
            ctx,
        )

        assert res.ok is True
        _, history_capacity, compaction_config = manager.compact_calls[0]
        assert compaction_config.budget.physical_context_window_tokens == 4096
        assert history_capacity == compaction_config.budget.history_capacity_tokens
        assert 0 < history_capacity < 4096 - 512
        assert res.payload["context_window_tokens"] == history_capacity
        assert manager.compact_calls[0][0] == session.session_key
        compact_kwargs = manager.compact_kwargs[0]
        assert compact_kwargs["context_window_chars"] > 0
        assert callable(compact_kwargs["consumer_admission"])
        assert len(compact_kwargs["consumer_admission_fingerprint"]) == 64

    @pytest.mark.asyncio
    async def test_context_compact_emits_started_and_completed_events(
        self,
        dispatcher,
        ctx_with_sessions,
        session,
        monkeypatch: pytest.MonkeyPatch,
    ):
        events: list[tuple[str, dict[str, Any]]] = []
        monkeypatch.setattr(
            session_maintenance_adapter,
            "notify_compaction",
            lambda session_key, **payload: events.append((session_key, payload)),
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.contextCompact",
            {"key": session.session_key, "contextWindowTokens": 1234},
            ctx_with_sessions,
        )

        assert res.ok is True
        assert [(key, payload["status"]) for key, payload in events] == [
            (session.session_key, "started"),
            (session.session_key, "observed"),
            (session.session_key, "observed"),
            (session.session_key, "completed"),
        ]
        assert all(payload["source"] == "manual" for _, payload in events)
        assert all(payload["phase"] == "manual" for _, payload in events)
        compaction_ids = {payload.get("compaction_id") for _, payload in events}
        assert len(compaction_ids) == 1
        assert None not in compaction_ids
        assert [payload["event"] for _, payload in events] == [
            "compaction.triggered",
            "compaction.chunk_summarized",
            "compaction.summary_verified",
            "compaction.persisted",
        ]

    @pytest.mark.asyncio
    async def test_context_compact_emits_started_while_slow_compaction_is_running(
        self,
        dispatcher,
        session,
        monkeypatch: pytest.MonkeyPatch,
    ):
        manager = SlowCompactionSessionManager([session])
        ctx = make_ctx(session_manager=manager)
        events: list[tuple[str, dict[str, Any]]] = []
        emitted = _capture_compaction_emits(monkeypatch)
        monkeypatch.setattr(
            session_maintenance_adapter,
            "notify_compaction",
            lambda session_key, **payload: events.append((session_key, payload)),
        )

        task = asyncio.create_task(
            dispatcher.dispatch(
                "r1",
                "sessions.contextCompact",
                {"key": session.session_key, "contextWindowTokens": 1234},
                ctx,
            )
        )

        await asyncio.wait_for(manager.started.wait(), timeout=1.0)
        assert [payload["status"] for _, payload in events] == ["started"]
        assert [(key, event, payload["status"]) for key, event, payload in emitted] == [
            (session.session_key, "session.event.compaction", "started")
        ]
        assert task.done() is False

        manager.release.set()
        res = await asyncio.wait_for(task, timeout=1.0)

        assert res.ok is True
        assert [payload["status"] for _, payload in events] == [
            "started",
            "observed",
            "observed",
            "completed",
        ]
        assert [payload["status"] for _, _, payload in emitted] == [
            "started",
            "observed",
            "observed",
            "completed",
        ]

    @pytest.mark.asyncio
    async def test_context_compact_emits_cancelled_when_slow_compaction_is_cancelled(
        self,
        dispatcher,
        session,
        monkeypatch: pytest.MonkeyPatch,
    ):
        manager = SlowCompactionSessionManager([session])
        ctx = make_ctx(session_manager=manager)
        events: list[tuple[str, dict[str, Any]]] = []
        emitted = _capture_compaction_emits(monkeypatch)
        monkeypatch.setattr(
            session_maintenance_adapter,
            "notify_compaction",
            lambda session_key, **payload: events.append((session_key, payload)),
        )

        task = asyncio.create_task(
            dispatcher.dispatch(
                "r1",
                "sessions.contextCompact",
                {"key": session.session_key, "contextWindowTokens": 1234},
                ctx,
            )
        )
        await asyncio.wait_for(manager.started.wait(), timeout=1.0)

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert [payload["status"] for _, payload in events] == [
            "started",
            "cancelled",
        ]
        assert [payload["status"] for _, _, payload in emitted] == [
            "started",
            "cancelled",
        ]
        assert manager.compact_calls == []

    @pytest.mark.asyncio
    async def test_context_compact_background_is_cancelled_by_session_abort(
        self,
        dispatcher,
        session,
        monkeypatch: pytest.MonkeyPatch,
    ):
        manager = SlowCompactionSessionManager([session])
        ctx = make_ctx(session_manager=manager)
        emitted = _capture_compaction_emits(monkeypatch)

        compact_response = await dispatcher.dispatch(
            "r-compact",
            "sessions.contextCompact",
            {
                "key": session.session_key,
                "contextWindowTokens": 1234,
                "wait": False,
            },
            ctx,
        )

        assert compact_response.ok is True
        assert compact_response.payload["status"] == "started"
        compaction_id = compact_response.payload["compaction_id"]
        await asyncio.wait_for(manager.started.wait(), timeout=1.0)

        loop = asyncio.get_running_loop()
        abort_started = loop.time()
        abort_response = await asyncio.wait_for(
            dispatcher.dispatch(
                "r-abort",
                "sessions.abort",
                {"key": session.session_key, "source": "webui_stop"},
                ctx,
            ),
            timeout=2.1,
        )
        abort_elapsed = loop.time() - abort_started

        assert abort_response.ok is True
        assert abort_response.payload["aborted"] is True
        assert abort_response.payload["cancelled_compactions"] == 1
        assert abort_elapsed < 2.1
        compaction_events = [
            payload
            for key, event_name, payload in emitted
            if key == session.session_key and event_name == "session.event.compaction"
        ]
        assert [payload["status"] for payload in compaction_events] == [
            "started",
            "cancelled",
        ]
        assert {payload["compaction_id"] for payload in compaction_events} == {
            compaction_id
        }
        assert all(payload["status"] != "completed" for payload in compaction_events)
        assert manager.compact_calls == []

    @pytest.mark.asyncio
    async def test_context_compact_stop_during_started_broadcast_emits_one_terminal(
        self,
        dispatcher,
        session,
        monkeypatch: pytest.MonkeyPatch,
    ):
        manager = SlowCompactionSessionManager([session])
        ctx = make_ctx(session_manager=manager)
        started_broadcast_entered = asyncio.Event()
        release_started_broadcast = asyncio.Event()
        emitted: list[tuple[str, str, dict[str, Any]]] = []
        stream_cursor = get_session_streams().current_seq(session.session_key)

        async def _block_started_broadcast(
            _ctx: RpcContext,
            session_key: str,
            event_name: str,
            payload: dict[str, Any],
        ) -> None:
            emitted.append((session_key, event_name, payload))
            if payload["status"] == "started":
                started_broadcast_entered.set()
                await release_started_broadcast.wait()

        monkeypatch.setattr(
            session_maintenance_adapter,
            "send_prepared_to_subscribers",
            _block_started_broadcast,
        )
        monkeypatch.setattr(rpc_sessions, "_ABORT_RUNTIME_CANCEL_DRAIN_SECONDS", 0.1)
        compact_task = asyncio.create_task(
            dispatcher.dispatch(
                "r-compact-started-broadcast",
                "sessions.contextCompact",
                {
                    "key": session.session_key,
                    "contextWindowTokens": 1234,
                    "wait": False,
                },
                ctx,
            )
        )
        try:
            await asyncio.wait_for(started_broadcast_entered.wait(), timeout=1.0)
            compaction_id = emitted[0][2]["compaction_id"]

            abort_response = await asyncio.wait_for(
                dispatcher.dispatch(
                    "r-abort-started-broadcast",
                    "sessions.abort",
                    {"key": session.session_key, "source": "webui_stop"},
                    ctx,
                ),
                timeout=0.5,
            )
            release_started_broadcast.set()
            compact_response = await asyncio.wait_for(compact_task, timeout=0.5)

            assert abort_response.ok is True
            assert abort_response.payload["aborted"] is True
            assert abort_response.payload["cancelled_compactions"] == 1
            assert compact_response.ok is True
            assert compact_response.payload["status"] == "started"

            operation_events = [
                payload
                for key, event_name, payload in emitted
                if key == session.session_key
                and event_name == "session.event.compaction"
                and payload["compaction_id"] == compaction_id
            ]
            terminal_events = [
                payload
                for payload in operation_events
                if payload["status"]
                in {"completed", "skipped", "failed", "cancelled", "timed_out"}
            ]
            assert [payload["status"] for payload in operation_events] == [
                "started",
                "cancelled",
            ]
            assert [payload["status"] for payload in terminal_events] == ["cancelled"]
            assert manager.started.is_set() is False
            assert manager.compact_calls == []

            replay = get_session_streams().replay(session.session_key, stream_cursor)
            replayed_terminals = [
                event.payload
                for event in replay.events
                if event.event_name == "session.event.compaction"
                and event.payload.get("compaction_id") == compaction_id
                and event.payload.get("status")
                in {"completed", "skipped", "failed", "cancelled", "timed_out"}
            ]
            assert [payload["status"] for payload in replayed_terminals] == ["cancelled"]
        finally:
            release_started_broadcast.set()
            manager.release.set()
            if not compact_task.done():
                compact_task.cancel()
            await asyncio.gather(compact_task, return_exceptions=True)

    @pytest.mark.asyncio
    async def test_context_compact_cancelled_during_observed_emit_reconciles_durable_commit(
        self,
        dispatcher,
        session,
        monkeypatch: pytest.MonkeyPatch,
    ):
        class DurableResultManager(FakeSessionManager):
            def __init__(self, sessions: list[FakeSession]) -> None:
                super().__init__(sessions)
                self.durable_result_returned = asyncio.Event()

            async def compact_with_result(
                self,
                session_key: str,
                context_window_tokens: int,
                config=None,
                custom_instructions: str | None = None,
                **kwargs: Any,
            ) -> Any:
                result = await super().compact_with_result(
                    session_key,
                    context_window_tokens,
                    config,
                    custom_instructions=custom_instructions,
                    **kwargs,
                )
                self.durable_result_returned.set()
                return result

        manager = DurableResultManager([session])
        ctx = make_ctx(session_manager=manager)
        emitted: list[tuple[str, str, dict[str, Any]]] = []
        observed_emit_started = asyncio.Event()
        hold_observed_emit = asyncio.Event()
        stream_cursor = get_session_streams().current_seq(session.session_key)

        async def _block_first_observed_emit(
            _ctx: RpcContext,
            session_key: str,
            event_name: str,
            payload: dict[str, Any],
        ) -> None:
            emitted.append((session_key, event_name, payload))
            if payload["status"] == "observed" and not observed_emit_started.is_set():
                observed_emit_started.set()
                await hold_observed_emit.wait()

        monkeypatch.setattr(
            session_maintenance_adapter,
            "send_prepared_to_subscribers",
            _block_first_observed_emit,
        )

        task = asyncio.create_task(
            dispatcher.dispatch(
                "r-compact-post-commit-cancel",
                "sessions.contextCompact",
                {"key": session.session_key, "contextWindowTokens": 1234},
                ctx,
            )
        )
        await asyncio.wait_for(observed_emit_started.wait(), timeout=1.0)
        assert manager.durable_result_returned.is_set()

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        compaction_id = emitted[0][2]["compaction_id"]
        terminal_events = [
            payload
            for key, event_name, payload in emitted
            if key == session.session_key
            and event_name == "session.event.compaction"
            and payload["compaction_id"] == compaction_id
            and payload["status"]
            in {"completed", "skipped", "failed", "cancelled", "timed_out"}
        ]
        assert len(terminal_events) == 1
        assert terminal_events[0]["status"] == "completed"
        assert terminal_events[0]["reason"] == "cancelled_after_commit"
        assert terminal_events[0]["cancellation_reconciled"] is True

        replay = get_session_streams().replay(session.session_key, stream_cursor)
        replayed_terminals = [
            event.payload
            for event in replay.events
            if event.event_name == "session.event.compaction"
            and event.payload.get("compaction_id") == compaction_id
            and event.payload.get("status")
            in {"completed", "skipped", "failed", "cancelled", "timed_out"}
        ]
        assert [payload["status"] for payload in replayed_terminals] == ["completed"]

    @pytest.mark.asyncio
    async def test_context_compact_cancelled_during_terminal_epoch_resolve_retries_terminal(
        self,
        dispatcher,
        monkeypatch: pytest.MonkeyPatch,
    ):
        session = FakeSession(
            session_key="agent:main:terminal-epoch-cancel",
            session_id="terminal-epoch-cancel",
        )
        manager = FakeSessionManager([session])
        manager.compact_summary = ""
        ctx = make_ctx(session_manager=manager)
        terminal_epoch_resolve_started = asyncio.Event()
        hold_terminal_epoch_resolve = asyncio.Event()
        epoch_calls = 0

        async def _resolve_epoch(session_key: str) -> int:
            nonlocal epoch_calls
            assert session_key == session.session_key
            epoch_calls += 1
            if epoch_calls == 2:
                terminal_epoch_resolve_started.set()
                await hold_terminal_epoch_resolve.wait()
            return session.epoch

        monkeypatch.setattr(manager._storage, "get_epoch", _resolve_epoch, raising=False)
        stream_cursor = get_session_streams().current_seq(session.session_key)

        compact_response = await dispatcher.dispatch(
            "r-compact-terminal-epoch",
            "sessions.contextCompact",
            {
                "key": session.session_key,
                "contextWindowTokens": 1234,
                "wait": False,
            },
            ctx,
        )
        compaction_id = compact_response.payload["compaction_id"]
        await asyncio.wait_for(terminal_epoch_resolve_started.wait(), timeout=1.0)

        assert cache_break_monitor.compaction_terminal_status(compaction_id) is None
        replay_before_cancel = get_session_streams().replay(session.session_key, stream_cursor)
        assert not any(
            event.payload.get("compaction_id") == compaction_id
            and event.payload.get("status")
            in {"completed", "skipped", "failed", "cancelled", "timed_out"}
            for event in replay_before_cancel.events
        )

        abort_response = await asyncio.wait_for(
            dispatcher.dispatch(
                "r-abort-terminal-epoch",
                "sessions.abort",
                {"key": session.session_key, "source": "webui_stop"},
                ctx,
            ),
            timeout=2.1,
        )

        assert abort_response.ok is True
        assert abort_response.payload["cancelled_compactions"] == 1
        assert epoch_calls >= 3
        replay = get_session_streams().replay(session.session_key, stream_cursor)
        replayed_terminals = [
            event.payload
            for event in replay.events
            if event.event_name == "session.event.compaction"
            and event.payload.get("compaction_id") == compaction_id
            and event.payload.get("status")
            in {"completed", "skipped", "failed", "cancelled", "timed_out"}
        ]
        assert [payload["status"] for payload in replayed_terminals] == ["cancelled"]
        assert cache_break_monitor.compaction_terminal_status(compaction_id) == "cancelled"

    @pytest.mark.asyncio
    async def test_context_compact_emits_skipped_when_summary_is_empty(
        self,
        dispatcher,
        session,
        monkeypatch: pytest.MonkeyPatch,
    ):
        manager = FakeSessionManager([session])
        manager.compact_summary = ""
        ctx = make_ctx(session_manager=manager)
        events: list[tuple[str, dict[str, Any]]] = []
        emitted = _capture_compaction_emits(monkeypatch)
        monkeypatch.setattr(
            session_maintenance_adapter,
            "notify_compaction",
            lambda session_key, **payload: events.append((session_key, payload)),
        )

        res = await dispatcher.dispatch(
            "r1", "sessions.contextCompact", {"key": session.session_key}, ctx
        )

        assert res.ok is True
        assert res.payload["status"] == "skipped"
        assert res.payload["reason"] == "empty_summary"
        assert res.payload["compacted"] is False
        assert res.payload["applied"] is False
        assert res.payload["durability"] == "none"
        assert res.payload["skip_reason"] == "empty_summary"
        assert res.payload["user_visible"] is True
        assert [payload["status"] for _, payload in events] == ["started", "skipped"]
        assert events[-1][1]["applied"] is False
        assert events[-1][1]["durability"] == "none"
        assert events[-1][1]["reason"] == "empty_summary"
        assert [payload["status"] for _, _, payload in emitted] == [
            "started",
            "skipped",
        ]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("skip_reason", ["within_budget", "no_entries"])
    async def test_context_compact_emits_skipped_for_benign_noop(
        self,
        dispatcher,
        session,
        skip_reason: str,
        monkeypatch: pytest.MonkeyPatch,
    ):
        manager = FakeSessionManager([session])

        async def _noop(*_args: Any, **_kwargs: Any) -> Any:
            return SimpleNamespace(
                summary="", removed_count=0, kept_entries=[], summary_source="skipped",
                tokens_before=100, tokens_after=100, chunks_processed=0,
                coverage_status="unknown", skip_reason=skip_reason,
            )

        manager.compact_with_result = _noop  # type: ignore[method-assign]
        ctx = make_ctx(session_manager=manager)
        events: list[tuple[str, dict[str, Any]]] = []
        emitted = _capture_compaction_emits(monkeypatch)
        monkeypatch.setattr(
            session_maintenance_adapter,
            "notify_compaction",
            lambda session_key, **payload: events.append((session_key, payload)),
        )

        res = await dispatcher.dispatch(
            "r1", "sessions.contextCompact", {"key": session.session_key}, ctx
        )

        assert res.ok is True
        assert res.payload["status"] == "skipped"
        assert res.payload["reason"] == skip_reason
        assert res.payload["compacted"] is False
        assert res.payload["applied"] is False
        assert res.payload["durability"] == "none"
        assert [payload["status"] for _, payload in events] == ["started", "skipped"]
        assert events[-1][1]["skip_reason"] == skip_reason
        assert [payload["status"] for _, _, payload in emitted] == ["started", "skipped"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "stale_reason",
        [
            "stale_preimage",
            "stale_context_state",
            "consumer_admission_stale_or_failed",
        ],
    )
    async def test_context_compact_maps_stale_noop_to_one_stale_terminal(
        self,
        dispatcher,
        session,
        stale_reason: str,
        monkeypatch: pytest.MonkeyPatch,
    ):
        manager = FakeSessionManager([session])

        async def _stale(*_args: Any, **_kwargs: Any) -> Any:
            return SimpleNamespace(
                summary="",
                removed_count=0,
                kept_entries=[],
                summary_source="skipped",
                tokens_before=1200,
                tokens_after=1200,
                remaining_budget_tokens=0,
                chunks_processed=0,
                coverage_status="unknown",
                skip_reason=stale_reason,
            )

        manager.compact_with_result = _stale  # type: ignore[method-assign]
        ctx = make_ctx(session_manager=manager)
        events: list[tuple[str, dict[str, Any]]] = []
        monkeypatch.setattr(
            session_maintenance_adapter,
            "notify_compaction",
            lambda session_key, **payload: events.append((session_key, payload)),
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.contextCompact",
            {"key": session.session_key},
            ctx,
        )

        assert res.ok is True
        assert res.payload["status"] == "skipped"
        assert res.payload["reason"] == stale_reason
        assert [payload["status"] for _, payload in events] == [
            "started",
            "skipped",
        ]

    @pytest.mark.asyncio
    async def test_context_compact_timeout_emits_exactly_one_terminal(
        self,
        dispatcher,
        session,
        monkeypatch: pytest.MonkeyPatch,
    ):
        manager = FakeSessionManager([session])
        blocked = asyncio.Event()

        async def _blocked(*_args: Any, **_kwargs: Any) -> Any:
            await blocked.wait()

        manager.compact_with_result = _blocked  # type: ignore[method-assign]
        config = GatewayConfig(
            compaction={
                "total_timeout_seconds": 0.02,
                "heartbeat_interval_seconds": 1.0,
            },
        )
        ctx = make_ctx(session_manager=manager, config=config)
        events: list[tuple[str, dict[str, Any]]] = []
        monkeypatch.setattr(
            session_maintenance_adapter,
            "notify_compaction",
            lambda session_key, **payload: events.append((session_key, payload)),
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.contextCompact",
            {"key": session.session_key},
            ctx,
        )

        assert res.ok is True
        assert res.payload["status"] == "skipped"
        assert res.payload["reason"] == "compaction_deadline_exceeded"
        assert res.payload["applied"] is False
        assert res.payload["durability"] == "none"
        assert [payload["status"] for _, payload in events] == [
            "started",
            "skipped",
        ]
        assert {payload["compaction_id"] for _, payload in events} == {
            res.payload["compaction_id"],
        }

    @pytest.mark.asyncio
    async def test_context_compact_emits_failed_when_compaction_raises(
        self,
        dispatcher,
        session,
        monkeypatch: pytest.MonkeyPatch,
    ):
        manager = FakeSessionManager([session])

        async def _boom(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("compact boom")

        manager.compact_with_result = _boom  # type: ignore[method-assign]
        ctx = make_ctx(session_manager=manager)
        events: list[tuple[str, dict[str, Any]]] = []
        emitted = _capture_compaction_emits(monkeypatch)
        monkeypatch.setattr(
            session_maintenance_adapter,
            "notify_compaction",
            lambda session_key, **payload: events.append((session_key, payload)),
        )

        res = await dispatcher.dispatch(
            "r1", "sessions.contextCompact", {"key": session.session_key}, ctx
        )

        assert res.ok is False
        assert [payload["status"] for _, payload in events] == ["started", "failed"]
        assert [payload["status"] for _, _, payload in emitted] == [
            "started",
            "failed",
        ]
        assert "compact boom" in events[-1][1]["message"]

    @pytest.mark.asyncio
    async def test_context_compact_passes_custom_instructions(
        self, dispatcher, ctx_with_sessions, session
    ):
        res = await dispatcher.dispatch(
            "r1",
            "sessions.contextCompact",
            {
                "key": session.session_key,
                "contextWindowTokens": 1234,
                "instructions": "Preserve architecture decisions.",
            },
            ctx_with_sessions,
        )

        assert res.ok is True
        assert ctx_with_sessions.session_manager.compact_instructions == [
            "Preserve architecture decisions."
        ]


    @pytest.mark.asyncio
    async def test_context_compact_allowed_for_operator_write_scope(self, dispatcher, session):
        ctx = make_ctx(
            session_manager=FakeSessionManager([session]),
            scopes=["operator.read", "operator.write"],
        )

        res = await dispatcher.dispatch(
            "r1", "sessions.contextCompact", {"key": session.session_key}, ctx
        )

        assert res.ok is True
        compact_key, history_capacity, compaction_config = ctx.session_manager.compact_calls[0]
        assert compact_key == session.session_key
        assert history_capacity == compaction_config.budget.history_capacity_tokens
        # This scope-only fixture has no provider proof; capacity remains zero.
        assert history_capacity == 0

    @pytest.mark.asyncio
    async def test_context_compact_passes_provider_config(self, dispatcher):
        session = FakeSession(session_key="agent:main:abc123", model="session/model")
        manager = FakeSessionManager([session])
        selected = ProviderConfig(
            provider="openrouter", model="provider/model", api_key="provider-key",
            base_url="https://openrouter.ai/api/v1",
        )
        selector = ModelSelector(SelectorConfig(primary=selected))
        ctx = make_ctx(
            session_manager=manager,
            provider_selector=selector,
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.contextCompact",
            {"key": session.session_key, "contextWindowTokens": 1234},
            ctx,
        )

        assert res.ok is True
        assert res.payload["summary_source"] == "fallback"
        config = manager.compact_calls[0][2]
        assert isinstance(config, CompactionConfig)
        assert config.llm_plan is not None
        target = config.llm_plan.deployment
        connection = provider_connection_config(target.provider)
        assert target.provider_id == "openrouter"
        assert target.model == "session/model"
        assert connection.api_key == "provider-key"
        assert connection.base_url == "https://openrouter.ai/api/v1"
        assert config.llm_plan.candidates == (target,)
        assert selector.current_config == selected

    @pytest.mark.asyncio
    async def test_context_compact_uses_session_model_without_mutating_selector(self, dispatcher):
        session = FakeSession(
            session_key="agent:main:abc123",
            model="session/model",
            model_override="routed/model",
        )
        manager = FakeSessionManager([session])
        selected = ProviderConfig(
            provider="openrouter", model="provider/model", api_key="provider-key",
            base_url="https://openrouter.ai/api/v1",
        )
        selector = ModelSelector(SelectorConfig(primary=selected))
        ctx = make_ctx(session_manager=manager, provider_selector=selector)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.contextCompact",
            {"key": session.session_key, "contextWindowTokens": 1234},
            ctx,
        )

        assert res.ok is True
        config = manager.compact_calls[0][2]
        assert isinstance(config, CompactionConfig)
        assert config.llm_plan is not None
        assert config.llm_plan.deployment.model == "session/model"
        assert config.llm_plan.deployment.provider_id == "openrouter"
        assert selector.current_config == selected
        assert selector.current_config.model == "provider/model"
        assert session.model == "session/model"
        assert session.model_override == "routed/model"

    @pytest.mark.asyncio
    async def test_context_compact_legacy_manager_reports_unknown_source(self, dispatcher):
        session = FakeSession(session_key="agent:main:abc123")
        manager = _LegacyCompactManager(session)
        ctx = make_ctx(session_manager=manager, provider_selector=_FakeProviderSelector())

        res = await dispatcher.dispatch(
            "r1",
            "sessions.contextCompact",
            {"key": session.session_key, "contextWindowTokens": 1234},
            ctx,
        )

        assert res.ok is True
        assert res.payload["summary_source"] == "unknown"
        assert manager.compact_calls == [(session.session_key, 1234)]

    @pytest.mark.asyncio
    async def test_context_compact_missing_ephemeral_webchat_session_skips(
        self,
        dispatcher,
        ctx_with_sessions,
        monkeypatch: pytest.MonkeyPatch,
    ):
        events: list[tuple[str, dict[str, Any]]] = []
        emitted = _capture_compaction_emits(monkeypatch)
        monkeypatch.setattr(
            session_maintenance_adapter,
            "notify_compaction",
            lambda session_key, **payload: events.append((session_key, payload)),
        )

        key = "agent:main:webchat:58x01oc0"
        res = await dispatcher.dispatch(
            "r1", "sessions.contextCompact", {"key": key}, ctx_with_sessions
        )

        assert res.ok is True
        assert res.payload["key"] == key
        assert res.payload["compacted"] is False
        assert res.payload["status"] == "skipped"
        assert res.payload["reason"] == "empty_ephemeral_webchat_session"
        assert ctx_with_sessions.session_manager.compact_calls == []
        assert [(event_key, payload["status"]) for event_key, payload in events] == [
            (key, "started"),
            (key, "skipped"),
        ]
        assert [(event_key, payload["status"]) for event_key, _, payload in emitted] == [
            (key, "started"),
            (key, "skipped"),
        ]

    @pytest.mark.asyncio
    async def test_context_compact_not_found(self, dispatcher, ctx_with_sessions):
        res = await dispatcher.dispatch(
            "r1", "sessions.contextCompact", {"key": "nonexistent"}, ctx_with_sessions
        )
        assert res.ok is False
        assert res.error.code == "NOT_FOUND"


class TestSessionsSubscribe:
    @pytest.mark.asyncio
    async def test_subscribe(self, dispatcher, ctx_with_sessions):
        res = await dispatcher.dispatch("r1", "sessions.subscribe", None, ctx_with_sessions)
        assert res.ok is True

    @pytest.mark.asyncio
    async def test_unsubscribe(self, dispatcher, ctx_with_sessions):
        res = await dispatcher.dispatch("r1", "sessions.unsubscribe", None, ctx_with_sessions)
        assert res.ok is True


class TestSessionsMessagesSubscribe:
    @pytest.mark.asyncio
    async def test_missing_subagent_is_rejected_before_replaying_failed_task(
        self,
        dispatcher,
    ):
        key = "agent:main:subagent:missing-replay"
        streams = get_session_streams()
        streams.record(
            key,
            "task.failed",
            {"task_id": "task-missing", "status": "failed"},
        )
        subscriptions = SubscriptionManager()
        try:
            response = await dispatcher.dispatch(
                "missing-subagent-subscribe",
                "sessions.messages.subscribe",
                {"key": key, "since_stream_seq": 0},
                make_ctx(
                    session_manager=FakeSessionManager([]),
                    subscription_manager=subscriptions,
                ),
            )

            assert response.ok is False
            assert response.error.code == "SESSION_NOT_FOUND"
            assert subscriptions.get_message_subscribers(key) == set()
        finally:
            streams.evict(key)

    @pytest.mark.asyncio
    async def test_messages_hydrate_uses_bounded_interactive_storage_scope(
        self,
        dispatcher,
        ctx_with_sessions,
        monkeypatch: pytest.MonkeyPatch,
    ):
        observed_bounded_scope = False

        async def _observe_scope(_ctx, key: str, **_kwargs):
            nonlocal observed_bounded_scope
            observed_bounded_scope = session_storage._BOUNDED_INTERACTIVE_READS.get()
            return {
                **rpc_sessions._deferred_sessions_messages_metadata(),
                "key": key,
                "hydration_complete": True,
                "deferred_fields": [],
            }

        monkeypatch.setattr(
            rpc_sessions,
            "_hydrate_sessions_messages_metadata",
            _observe_scope,
        )

        response = await dispatcher.dispatch(
            "hydrate-bounded",
            "sessions.messages.hydrate",
            {"key": "agent:main:webchat:hydrate-bounded"},
            ctx_with_sessions,
        )

        assert response.ok is True
        assert observed_bounded_scope is True

    @pytest.mark.asyncio
    async def test_messages_snapshot_returns_compact_live_turn_and_cursor(
        self,
        dispatcher,
        ctx_with_sessions,
    ):
        key = "agent:main:live-snapshot-rpc"
        stream_registry = get_session_streams()
        stream_registry.record(
            key,
            "session.event.thinking",
            {"task_id": "task-live-snapshot", "text": "Inspect"},
        )
        stream_registry.record(
            key,
            "session.event.thinking",
            {"task_id": "task-live-snapshot", "text": "ing"},
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.messages.snapshot",
            {"key": key},
            ctx_with_sessions,
        )

        assert res.ok is True
        assert res.payload == {
            "key": key,
            "task_id": "task-live-snapshot",
            "stream_generation": stream_registry.stream_generation,
            "current_stream_seq": 2,
            "events": [
                {
                    "event": "session.event.thinking",
                    "payload": {
                        "task_id": "task-live-snapshot",
                        "text": "Inspecting",
                        "session_key": key,
                        "stream_generation": stream_registry.stream_generation,
                        "stream_seq": 1,
                        "emitted_at": ANY,
                        "ended_at": ANY,
                    },
                }
            ],
        }

    @pytest.mark.asyncio
    async def test_messages_snapshot_projects_terminal_reset_without_mutating_buffer(
        self,
        dispatcher,
    ):
        key = "agent:main:live-terminal-reset-snapshot"
        streams = get_session_streams()
        canonical = streams.record(
            key,
            "session.event.answer_generation_reset",
            {
                "kind": "answer_generation_reset",
                "task_id": "task-terminal-snapshot",
                "turn_id": "turn-terminal-snapshot",
                "assistant_message_id": "assistant-terminal-snapshot",
                "terminal": True,
                "terminal_text_snapshot": "The model could not complete this answer.",
                "terminal_error_message": "INTERNAL_MESSAGE",
                "terminal_error_code": "INTERNAL_CODE",
                "terminal_failure_kind": "INTERNAL_KIND",
            },
        )
        registry = get_registry()

        async def _snapshot_for(conn: WsConnection) -> dict[str, Any]:
            registry.register(conn)
            try:
                response = await dispatcher.dispatch(
                    f"snapshot-{conn.conn_id}",
                    "sessions.messages.snapshot",
                    {"key": key},
                    make_ctx(conn_id=conn.conn_id),
                )
            finally:
                registry.unregister(conn.conn_id)
            assert response.ok is True
            return response.payload

        legacy_payload = await _snapshot_for(
            WsConnection(
                conn_id="snapshot-legacy",
                ws=_CaptureSocket(),  # type: ignore[arg-type]
            )
        )
        capable_payload = await _snapshot_for(
            WsConnection(
                conn_id="snapshot-capable",
                ws=_CaptureSocket(),  # type: ignore[arg-type]
                client_caps=frozenset({ANSWER_GENERATION_RESET_CAPABILITY}),
            )
        )

        assert legacy_payload["task_id"] is None
        assert capable_payload["task_id"] is None
        assert legacy_payload["events"][0]["event"] == "session.event.error"
        assert capable_payload["events"][0]["event"] == (
            "session.event.answer_generation_reset"
        )
        assert (
            legacy_payload["events"][0]["payload"]["stream_seq"]
            == capable_payload["events"][0]["payload"]["stream_seq"]
            == canonical["stream_seq"]
        )
        for payload in (legacy_payload, capable_payload):
            projected = payload["events"][0]["payload"]
            assert "terminal_error_message" not in projected
            assert "terminal_error_code" not in projected
            assert "terminal_failure_kind" not in projected

        buffered = streams.live_snapshot(key).events[0]
        assert buffered.event_name == "session.event.answer_generation_reset"
        assert buffered.payload["terminal_error_message"] == "INTERNAL_MESSAGE"

    @pytest.mark.asyncio
    async def test_messages_snapshot_capability_gates_injected_turn_committed(
        self,
        dispatcher,
        monkeypatch: pytest.MonkeyPatch,
    ):
        key = "agent:main:turn-committed-snapshot"
        payload = _turn_committed_payload(
            key,
            stream_generation="snapshot-generation",
            stream_seq=7,
            emitted_at=1_235,
        )
        snapshot = LiveTurnSnapshot(
            stream_generation="snapshot-generation",
            current_stream_seq=7,
            task_id=None,
            events=[BufferedSessionEvent(TURN_COMMITTED_EVENT, payload, 7)],
        )
        monkeypatch.setattr(
            rpc_sessions,
            "get_session_streams",
            lambda: SimpleNamespace(live_snapshot=lambda _key: snapshot),
        )
        registry = get_registry()

        async def _snapshot_for(conn: _ReplayConn) -> dict[str, Any]:
            registry.register(conn)  # type: ignore[arg-type]
            try:
                response = await dispatcher.dispatch(
                    f"snapshot-{conn.conn_id}",
                    "sessions.messages.snapshot",
                    {"key": key},
                    make_ctx(conn_id=conn.conn_id),
                )
            finally:
                registry.unregister(conn.conn_id)
            assert response.ok is True
            return response.payload

        legacy = await _snapshot_for(_ReplayConn("turn-committed-snapshot-legacy"))
        capable = await _snapshot_for(
            _ReplayConn(
                "turn-committed-snapshot-capable",
                client_caps=frozenset({TURN_COMMITTED_CAPABILITY}),
            )
        )

        assert legacy["events"] == []
        assert capable["events"] == [
            {
                "event": TURN_COMMITTED_EVENT,
                "payload": {
                    field: value for field, value in payload.items() if field != "text"
                },
            }
        ]

    @pytest.mark.asyncio
    async def test_messages_subscribe(self, dispatcher, ctx_with_sessions, session):
        session.epoch = 4
        res = await dispatcher.dispatch(
            "r1",
            "sessions.messages.subscribe",
            {"key": session.session_key},
            ctx_with_sessions,
        )
        assert res.ok is True
        assert res.payload["subscribed"] is False
        assert res.payload["key"] == session.session_key
        assert isinstance(res.payload["current_stream_seq"], int)
        assert res.payload["replay_complete"] is True
        assert res.payload["replayed_count"] == 0
        assert res.payload["epoch"] == 4
        assert res.payload["run_mode_lock"] == {"locked": False}
        assert res.payload["hydration_complete"] is True
        assert res.payload["projectWorkspaceDeferred"] is False
        assert res.payload["deferred_fields"] == []

    @pytest.mark.asyncio
    async def test_legacy_messages_subscribe_bounds_storage_wait_and_recovers(
        self,
        dispatcher,
        tmp_path: Path,
    ):
        from opensquilla.session.models import SessionNode
        from opensquilla.session.storage import SessionStorage

        key = "agent:main:webchat:legacy-subscribe-busy"
        store = SessionStorage(str(tmp_path / "legacy-subscribe-busy.db"))
        await store.connect()
        await store.upsert_session(
            SessionNode(
                session_key=key,
                session_id="legacy-subscribe-busy",
                agent_id="main",
                status="idle",
                created_at=1,
                updated_at=1,
            )
        )
        store._busy_budget_seconds = 0.05
        subscriptions = SubscriptionManager()
        conn_id = "legacy-subscribe-busy-conn"
        context = make_ctx(
            session_manager=SimpleNamespace(_storage=store),
            conn_id=conn_id,
            subscription_manager=subscriptions,
        )

        await store._operation_lock.acquire()
        try:
            response = await asyncio.wait_for(
                dispatcher.dispatch(
                    "legacy-busy",
                    "sessions.messages.subscribe",
                    {"key": key},
                    context,
                ),
                timeout=0.5,
            )
            assert response.ok is False
            assert response.error.code == "STORAGE_BUSY"
            assert response.error.retryable is True
            assert response.error.details["resource"] == "session_storage_operation_lock"
            assert subscriptions.get_message_subscribers(key) == set()
        finally:
            store._operation_lock.release()

        try:
            # Recovery performs ordinary SQLite commits; allow Windows disk I/O
            # headroom without relaxing the blocked admission deadline above.
            recovered = await asyncio.wait_for(
                dispatcher.dispatch(
                    "legacy-retry",
                    "sessions.messages.subscribe",
                    {"key": key},
                    context,
                ),
                timeout=5.0 if os.name == "nt" else 0.5,
            )
            assert recovered.ok is True
            assert recovered.payload["hydration_complete"] is True
            assert subscriptions.get_message_subscribers(key) == {conn_id}
        finally:
            subscriptions.unsubscribe_messages(conn_id, key)
            await store.close()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("preexisting", [False, True])
    async def test_messages_subscribe_rolls_back_only_new_registration_on_failure(
        self,
        dispatcher,
        preexisting: bool,
        monkeypatch: pytest.MonkeyPatch,
    ):
        key = "agent:main:webchat:subscribe-registration-rollback"
        manager = FakeSessionManager([FakeSession(session_key=key)])
        subscriptions = SubscriptionManager()
        conn_id = "subscribe-registration-conn"
        if preexisting:
            subscriptions.subscribe_messages(conn_id, key)

        class _BrokenStreams:
            def replay(self, _key: str, _cursor: int | None):
                raise RuntimeError("synthetic replay failure")

        monkeypatch.setattr(
            rpc_sessions,
            "get_session_streams",
            lambda: _BrokenStreams(),
        )

        ctx = make_ctx(
            session_manager=manager,
            conn_id=conn_id,
            subscription_manager=subscriptions,
        )

        response = await dispatcher.dispatch(
            "r1",
            "sessions.messages.subscribe",
            {"key": key},
            ctx,
        )

        assert response.ok is False
        assert subscriptions.get_message_subscribers(key) == (
            {conn_id} if preexisting else set()
        )

    @pytest.mark.asyncio
    async def test_messages_subscribe_skips_hanging_metadata_and_allows_next_rpc(
        self,
        dispatcher,
        monkeypatch: pytest.MonkeyPatch,
    ):
        key = "agent:main:webchat:subscribe-slow-workspace"
        session = FakeSession(session_key=key, workspace_id="workspace-slow")
        manager = FakeSessionManager([session])
        metadata_called = False

        async def _hanging_metadata(*_args, **_kwargs):
            nonlocal metadata_called
            metadata_called = True
            await asyncio.Event().wait()

        manager._storage.get_session = _hanging_metadata
        manager._storage.list_agent_tasks = _hanging_metadata
        manager.get_session_routing = _hanging_metadata
        monkeypatch.setattr(
            rpc_sessions,
            "project_workspace_snapshot",
            _hanging_metadata,
        )

        context = make_ctx(
            session_manager=manager,
            task_runtime=SimpleNamespace(
                list=_hanging_metadata,
                pending_user_inputs=_hanging_metadata,
            ),
        )
        response = await asyncio.wait_for(
            dispatcher.dispatch(
                "r1",
                "sessions.messages.subscribe",
                {"key": key, "fast_ack": True},
                context,
            ),
            timeout=0.1,
        )
        snapshot = await asyncio.wait_for(
            dispatcher.dispatch(
                "r2",
                "sessions.messages.snapshot",
                {"key": key},
                context,
            ),
            timeout=0.1,
        )

        assert response.ok is True
        assert response.payload["workspaceId"] is None
        assert response.payload["projectWorkspace"] is None
        assert response.payload["hydration_complete"] is False
        assert response.payload["routing"] is None
        assert "routing" in response.payload["deferred_fields"]
        assert snapshot.ok is True
        assert metadata_called is False

    @pytest.mark.asyncio
    async def test_messages_fast_subscribe_defers_both_goal_snapshot_fields(
        self,
        dispatcher,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        key = "agent:main:webchat:goal-fast-ack"
        streams = SessionStreamRegistry()
        monkeypatch.setattr(rpc_sessions, "get_session_streams", lambda: streams)

        async with _open_goal_hydration_context(
            tmp_path / "goal-fast-ack.sqlite",
            session_key=key,
            conn_id="goal-fast-ack-conn",
        ) as stack:
            goal_reads = 0
            original_get_goal = stack.storage.get_goal

            async def observed_get_goal(session_key: str) -> Any:
                nonlocal goal_reads
                goal_reads += 1
                return await original_get_goal(session_key)

            monkeypatch.setattr(stack.storage, "get_goal", observed_get_goal)
            response = await dispatcher.dispatch(
                "goal-fast-ack",
                "sessions.messages.subscribe",
                {"key": key, "fast_ack": True},
                stack.context,
            )

            assert response.ok is True
            assert response.payload["goal"] is None
            assert response.payload["goalSnapshotStreamSeq"] is None
            assert {"goal", "goalSnapshotStreamSeq"}.issubset(
                response.payload["deferred_fields"]
            )
            assert response.payload["hydration_complete"] is False
            assert goal_reads == 0
            assert stack.subscriptions.get_message_subscribers(key) == {
                stack.context.conn_id
            }

    @pytest.mark.asyncio
    async def test_messages_subscribe_registers_before_legacy_goal_read(
        self,
        dispatcher,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        key = "agent:main:webchat:goal-register-before-read"
        streams = SessionStreamRegistry()
        monkeypatch.setattr(rpc_sessions, "get_session_streams", lambda: streams)

        async with _open_goal_hydration_context(
            tmp_path / "goal-register-before-read.sqlite",
            session_key=key,
            conn_id="goal-register-before-read-conn",
        ) as stack:
            original_get_goal = stack.storage.get_goal
            observed_registration = False

            async def observed_get_goal(session_key: str) -> Any:
                nonlocal observed_registration
                observed_registration = stack.context.conn_id in (
                    stack.subscriptions.get_message_subscribers(session_key)
                )
                return await original_get_goal(session_key)

            monkeypatch.setattr(stack.storage, "get_goal", observed_get_goal)
            response = await dispatcher.dispatch(
                "goal-register-before-read",
                "sessions.messages.subscribe",
                {"key": key},
                stack.context,
            )

            assert response.ok is True
            assert observed_registration is True
            assert response.payload["goal"]["objective"] == stack.objective

    @pytest.mark.asyncio
    async def test_messages_hydrate_goal_snapshot_uses_pre_read_stream_watermark(
        self,
        dispatcher,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        key = "agent:main:webchat:goal-hydrate-watermark"
        streams = SessionStreamRegistry()
        monkeypatch.setattr(rpc_sessions, "get_session_streams", lambda: streams)

        async with _open_goal_hydration_context(
            tmp_path / "goal-hydrate-watermark.sqlite",
            session_key=key,
            conn_id="goal-hydrate-watermark-conn",
        ) as stack:
            initial = streams.record(
                key,
                "session.event.thinking",
                {"task_id": "goal-hydrate-watermark-task", "text": "before"},
            )
            subscribed = await dispatcher.dispatch(
                "goal-watermark-subscribe",
                "sessions.messages.subscribe",
                {"key": key, "fast_ack": True},
                stack.context,
            )
            assert subscribed.ok is True

            durable_goal = await stack.storage.get_goal(key)
            assert durable_goal is not None
            original_get_goal = stack.storage.get_goal
            goal_read_started = asyncio.Event()
            release_goal_read = asyncio.Event()

            async def blocked_get_goal(session_key: str) -> Any:
                assert stack.context.conn_id in (
                    stack.subscriptions.get_message_subscribers(session_key)
                )
                goal_read_started.set()
                await release_goal_read.wait()
                return await original_get_goal(session_key)

            monkeypatch.setattr(stack.storage, "get_goal", blocked_get_goal)
            hydration_task = asyncio.create_task(
                dispatcher.dispatch(
                    "goal-watermark-hydrate",
                    "sessions.messages.hydrate",
                    {"key": key},
                    stack.context,
                )
            )
            await asyncio.wait_for(goal_read_started.wait(), timeout=2.0)
            try:
                await rpc_sessions._emit_to_subscribers(
                    stack.context,
                    key,
                    "session.event.goal",
                    {
                        "session_key": key,
                        "session_id": durable_goal.session_id,
                        "epoch": durable_goal.session_epoch,
                        "event_type": "updated",
                        "state_revision": durable_goal.state_revision,
                        "progress_revision": durable_goal.progress_revision,
                        "previous_goal_id": None,
                        "goal": goal_snapshot(durable_goal),
                    },
                )
            finally:
                release_goal_read.set()
            hydrated = await asyncio.wait_for(hydration_task, timeout=2.0)

            assert hydrated.ok is True
            assert hydrated.payload["goal"]["goalId"] == durable_goal.goal_id
            assert hydrated.payload["goal"]["objective"] == stack.objective
            assert hydrated.payload["goalSnapshotStreamSeq"] == initial["stream_seq"]
            assert len(stack.connection.events) == 1
            event_name, event_payload, event_meta = stack.connection.events[0]
            assert event_name == "session.event.goal"
            assert event_meta is None
            assert event_payload["stream_seq"] > hydrated.payload[
                "goalSnapshotStreamSeq"
            ]

    @pytest.mark.asyncio
    async def test_messages_hydrate_recovers_goal_snapshot_after_replay_gap(
        self,
        dispatcher,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        key = "agent:main:webchat:goal-replay-gap"
        streams = SessionStreamRegistry(max_events_per_session=1)
        monkeypatch.setattr(rpc_sessions, "get_session_streams", lambda: streams)

        async with _open_goal_hydration_context(
            tmp_path / "goal-replay-gap.sqlite",
            session_key=key,
            conn_id="goal-replay-gap-conn",
        ) as stack:
            streams.record(
                key,
                "session.event.goal",
                {"event_type": "created", "goal": {"goalId": "older"}},
            )
            latest = streams.record(
                key,
                "session.event.goal",
                {"event_type": "updated", "goal": {"goalId": "buffered"}},
            )
            subscribed = await dispatcher.dispatch(
                "goal-replay-gap-subscribe",
                "sessions.messages.subscribe",
                {"key": key, "since_stream_seq": 0, "fast_ack": True},
                stack.context,
            )

            assert subscribed.ok is True
            assert subscribed.payload["replay_complete"] is False
            assert subscribed.payload["replay_gap_reason"] == "buffer_window_missed"
            assert subscribed.payload["goal"] is None
            hydrated = await dispatcher.dispatch(
                "goal-replay-gap-hydrate",
                "sessions.messages.hydrate",
                {"key": key},
                stack.context,
            )

            assert hydrated.ok is True
            assert hydrated.payload["goal"]["objective"] == stack.objective
            assert hydrated.payload["goalSnapshotStreamSeq"] == latest["stream_seq"]
            assert "goal" not in hydrated.payload["deferred_fields"]
            assert "goalSnapshotStreamSeq" not in hydrated.payload["deferred_fields"]

    @pytest.mark.asyncio
    async def test_messages_hydrate_returns_authoritative_enrichment_without_subscribing(
        self,
        dispatcher,
    ):
        key = "agent:main:webchat:hydrate-authoritative"
        session = FakeSession(
            session_key=key,
            workspace_id="workspace-authoritative",
            epoch=7,
        )
        manager = FakeSessionManager([session])
        manager._storage.get_project_workspace = AsyncMock(return_value=SimpleNamespace(
            workspace_id="workspace-authoritative", display_name="Authoritative",
            path="/registered/project", trusted_at=1, removed_at=None,
        ))
        manager._storage._agent_tasks[key] = [
            SimpleNamespace(
                task_id="task-hydrate",
                status="running",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=100,
                started_at=110,
                finished_at=None,
                terminal_reason=None,
                details={
                    "cancellation_requested": {
                        "source": "webui_stop",
                        "reason": "user_abort",
                    }
                },
            )
        ]
        subscriptions = SubscriptionManager()
        pending = [{"kind": "user_input", "request_id": "request-hydrate"}]
        steer_capability = {
            "mode": "same_turn",
            "expected_turn_id": "task-hydrate",
            "input_kinds": ["text"],
            "reason": None,
        }
        context = make_ctx(
            session_manager=manager,
            subscription_manager=subscriptions,
            task_runtime=SimpleNamespace(
                pending_user_inputs=lambda candidate: pending if candidate == key else [],
                steer_capability=lambda candidate: (
                    steer_capability if candidate == key else None
                ),
            ),
        )

        response = await dispatcher.dispatch(
            "hydrate",
            "sessions.messages.hydrate",
            {"key": key},
            context,
        )

        assert response.ok is True
        assert response.payload["key"] == key
        assert response.payload["workspaceId"] == "workspace-authoritative"
        assert response.payload["projectWorkspace"]["path"] == "/registered/project"
        assert response.payload["projectWorkspaceDeferred"] is False
        assert response.payload["active_task"]["task_id"] == "task-hydrate"
        assert response.payload["active_task"]["cancel_requested"] is True
        assert (
            response.payload["active_task"]["steer_capability"]
            == steer_capability
        )
        assert response.payload["tasks"][0]["steer_capability"] == steer_capability
        assert response.payload["tasks"][0]["cancel_requested"] is True
        assert response.payload["run_status"] == "running"
        assert response.payload["pendingUserInputs"] == pending
        assert response.payload["epoch"] == 7
        assert response.payload["hydration_complete"] is True
        assert response.payload["deferred_fields"] == []
        assert subscriptions.get_message_subscribers(key) == set()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "method",
        ["sessions.messages.hydrate", "sessions.bootstrap"],
    )
    async def test_hydration_uses_runtime_fifo_for_same_timestamp_queued_tasks(
        self,
        dispatcher,
        method: str,
    ) -> None:
        key = "agent:main:webchat:runtime-fifo-hydration"
        session = FakeSession(session_key=key, session_id="runtime-fifo-hydration")
        manager = FakeSessionManager([session])
        manager._storage._agent_tasks[key] = [
            SimpleNamespace(
                task_id="task-z-first",
                status="queued",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=100,
                started_at=None,
                finished_at=None,
                terminal_reason=None,
                details={},
            ),
            SimpleNamespace(
                task_id="task-a-second",
                status="queued",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=100,
                started_at=None,
                finished_at=None,
                terminal_reason=None,
                details={},
            ),
        ]
        runtime = SimpleNamespace(
            session_task_snapshot=lambda candidate: (
                SessionTaskSnapshot(
                    running_task_id=None,
                    queued_task_ids=("task-z-first", "task-a-second"),
                )
                if candidate == key
                else SessionTaskSnapshot(None, ())
            ),
            pending_user_inputs=lambda _candidate: [],
            steer_capability=lambda _candidate: None,
        )
        context = make_ctx(session_manager=manager, task_runtime=runtime)

        response = await dispatcher.dispatch("hydrate-fifo", method, {"key": key}, context)

        assert response.ok is True
        assert response.payload["active_task"]["task_id"] == "task-z-first"
        assert response.payload["active_task"]["status"] == "queued"
        assert response.payload["queued_task_ids"] == [
            "task-z-first",
            "task-a-second",
        ]
        assert response.payload["run_status"] == "queued"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "method",
        ["sessions.messages.hydrate", "sessions.bootstrap"],
    )
    async def test_hydration_keeps_durable_queue_during_runtime_activation_window(
        self,
        dispatcher,
        method: str,
    ) -> None:
        key = "agent:main:webchat:runtime-activation-window"
        session = FakeSession(session_key=key, session_id="runtime-activation-window")
        manager = FakeSessionManager([session])
        manager._storage._agent_tasks[key] = [
            SimpleNamespace(
                task_id="task-durable-before-activation",
                status="queued",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=100,
                started_at=None,
                finished_at=None,
                terminal_reason=None,
                details={},
            ),
            SimpleNamespace(
                task_id="task-second-before-activation",
                status="queued",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=200,
                started_at=None,
                finished_at=None,
                terminal_reason=None,
                details={},
            ),
        ]
        runtime = SimpleNamespace(
            # The SQLite acceptance transaction committed, but activate() has
            # not yet inserted the task into TaskRuntime's in-memory lane.
            session_task_snapshot=lambda _candidate: SessionTaskSnapshot(None, ()),
            pending_user_inputs=lambda _candidate: [],
            steer_capability=lambda _candidate: None,
        )
        context = make_ctx(session_manager=manager, task_runtime=runtime)

        response = await dispatcher.dispatch(
            "hydrate-activation-window",
            method,
            {"key": key},
            context,
        )

        assert response.ok is True
        assert response.payload["active_task"]["task_id"] == "task-durable-before-activation"
        assert response.payload["active_task"]["status"] == "queued"
        assert response.payload["queued_task_ids"] == [
            "task-durable-before-activation",
            "task-second-before-activation",
        ]
        assert response.payload["run_status"] == "queued"

    @pytest.mark.asyncio
    async def test_messages_subscribe_reports_persisted_task_run_mode_lock(
        self, dispatcher
    ):
        key = "agent:main:webchat:active-mode"
        session = FakeSession(session_key=key)
        manager = FakeSessionManager([session])
        manager._storage._agent_tasks[key] = [
            SimpleNamespace(
                task_id="task-active-mode",
                status="running",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=100,
                started_at=110,
                finished_at=None,
                terminal_reason=None,
                details={
                    "accepted_run_mode": {
                        "run_mode": "standard",
                        "run_mode_source": "user",
                    }
                },
            )
        ]
        ctx = make_ctx(session_manager=manager)

        res = await dispatcher.dispatch(
            "r1",
            "sessions.messages.subscribe",
            {"key": key},
            ctx,
        )

        assert res.ok is True
        assert res.payload["run_mode_lock"] == {
            "locked": True,
            "runMode": "safe",
            "source": "task",
        }
        assert manager._storage.list_agent_tasks_calls == [key]

    @pytest.mark.asyncio
    async def test_messages_subscribe_reports_background_run_mode_lock(
        self, dispatcher, ctx_with_sessions, session, monkeypatch
    ):
        background_called = False

        async def _active_group_ids(_key: str) -> list[str]:
            nonlocal background_called
            background_called = True
            return ["group-live"]

        async def _active_override(_key: str):
            nonlocal background_called
            background_called = True
            return SimpleNamespace(run_mode=SimpleNamespace(value="trusted"))

        monkeypatch.setattr(
            "opensquilla.gateway.subagent_announce.active_background_completion_group_ids",
            _active_group_ids,
        )
        monkeypatch.setattr(
            "opensquilla.gateway.subagent_announce."
            "active_background_completion_run_mode_override",
            _active_override,
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.messages.subscribe",
            {"key": session.session_key},
            ctx_with_sessions,
        )

        assert res.ok is True
        assert res.payload["run_mode_lock"] == {
            "locked": True,
            "runMode": "safe",
            "source": "background",
        }
        assert background_called is True

    @pytest.mark.asyncio
    async def test_messages_subscribe_reports_authoritative_active_task_groups(
        self, dispatcher, ctx_with_sessions, session, monkeypatch
    ):
        async def _active_group_ids(key: str) -> list[str]:
            assert key == session.session_key
            return ["group-live"]

        monkeypatch.setattr(
            "opensquilla.gateway.subagent_announce.active_background_completion_group_ids",
            _active_group_ids,
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.messages.subscribe",
            {"key": session.session_key},
            ctx_with_sessions,
        )

        assert res.ok is True
        assert res.payload["active_task_group_ids"] == ["group-live"]

    @pytest.mark.asyncio
    async def test_messages_subscribe_hydrates_pending_user_input(
        self, dispatcher, ctx_with_sessions, session
    ):
        payload = {
            "kind": "user_input",
            "status": "input_required",
            "paused": True,
            "request_id": "request-1",
            "clarify_schema": {"fields": [{"name": "scope", "type": "string"}]},
        }
        pending_called = False

        def _pending_user_inputs(key):
            nonlocal pending_called
            pending_called = True
            return [payload] if key == session.session_key else []

        ctx_with_sessions.task_runtime = SimpleNamespace(
            pending_user_inputs=_pending_user_inputs
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.messages.subscribe",
            {"key": session.session_key},
            ctx_with_sessions,
        )

        assert res.ok is True
        assert res.payload["pendingUserInputs"] == [payload]
        assert pending_called is True

    @pytest.mark.asyncio
    async def test_messages_subscribe_replays_buffered_events_after_cursor(self, dispatcher):
        key = "agent:main:replay-test"
        stream_registry = get_session_streams()
        first = stream_registry.record(key, "session.event.text_delta", {"text": "old"})
        second = stream_registry.record(key, "session.event.done", {"reason": "stop"})

        conn_id = "replay-test-conn"
        conn = _ReplayConn(conn_id)
        registry = get_registry()
        registry.register(conn)
        try:
            ctx = make_ctx(
                session_manager=FakeSessionManager([FakeSession(session_key=key)]),
                conn_id=conn_id,
                subscription_manager=SubscriptionManager(),
            )

            res = await dispatcher.dispatch(
                "r1",
                "sessions.messages.subscribe",
                {"key": key, "since_stream_seq": first["stream_seq"]},
                ctx,
            )
        finally:
            registry.unregister(conn_id)

        assert res.ok is True
        assert res.payload["subscribed"] is True
        assert res.payload["current_stream_seq"] == second["stream_seq"]
        assert res.payload["replay_complete"] is True
        assert res.payload["replayed_count"] == 1
        assert conn.events == [("session.event.done", second, {"replayed": True})]

    @pytest.mark.asyncio
    async def test_messages_subscribe_replays_turn_committed_only_to_capable_clients(
        self,
        dispatcher,
    ):
        key = "agent:main:turn-committed-replay"
        streams = get_session_streams()
        done = streams.record(
            key,
            "session.event.done",
            {"task_id": "task-committed", "turn_id": "turn-committed"},
        )
        committed = streams.record(key, TURN_COMMITTED_EVENT, _turn_committed_payload(key))
        legacy = _ReplayConn("turn-committed-replay-legacy")
        capable = _ReplayConn(
            "turn-committed-replay-capable",
            client_caps=frozenset({TURN_COMMITTED_CAPABILITY}),
        )
        registry = get_registry()
        subscriptions = SubscriptionManager()
        registry.register(legacy)  # type: ignore[arg-type]
        registry.register(capable)  # type: ignore[arg-type]
        responses = []
        try:
            for conn in (legacy, capable):
                response = await dispatcher.dispatch(
                    f"subscribe-{conn.conn_id}",
                    "sessions.messages.subscribe",
                    {
                        "key": key,
                        "since_stream_seq": done["stream_seq"],
                        "fast_ack": True,
                    },
                    make_ctx(
                        session_manager=FakeSessionManager([FakeSession(session_key=key)]),
                        conn_id=conn.conn_id,
                        subscription_manager=subscriptions,
                    ),
                )
                assert response.ok is True
                responses.append(response.payload)
        finally:
            registry.unregister(legacy.conn_id)
            registry.unregister(capable.conn_id)

        assert responses[0]["current_stream_seq"] == committed["stream_seq"]
        assert [response["replayed_count"] for response in responses] == [0, 1]
        assert legacy.events == []
        event_name, payload, meta = capable.events[0]
        assert event_name == TURN_COMMITTED_EVENT
        assert meta == {"replayed": True}
        assert payload["stream_seq"] == committed["stream_seq"]
        assert "text" not in payload

    @pytest.mark.asyncio
    async def test_messages_subscribe_drops_bad_committed_without_aborting_replay(
        self,
        dispatcher,
    ):
        key = "agent:main:turn-committed-bad-replay"
        streams = get_session_streams()
        streams.record(key, TURN_COMMITTED_EVENT, {"finished_at": True})
        done = streams.record(key, "session.event.done", {"task_id": "task-following"})
        conn = _ReplayConn(
            "turn-committed-bad-replay",
            client_caps=frozenset({TURN_COMMITTED_CAPABILITY}),
        )
        registry = get_registry()
        registry.register(conn)  # type: ignore[arg-type]
        try:
            response = await dispatcher.dispatch(
                "subscribe-turn-committed-bad-replay",
                "sessions.messages.subscribe",
                {"key": key, "since_stream_seq": 0, "fast_ack": True},
                make_ctx(
                    session_manager=FakeSessionManager([FakeSession(session_key=key)]),
                    conn_id=conn.conn_id,
                    subscription_manager=SubscriptionManager(),
                ),
            )
        finally:
            registry.unregister(conn.conn_id)

        assert response.ok is True
        assert response.payload["current_stream_seq"] == done["stream_seq"]
        assert response.payload["replayed_count"] == 1
        assert [event for event, _payload, _meta in conn.events] == ["session.event.done"]

    @pytest.mark.asyncio
    async def test_messages_subscribe_replay_projects_terminal_reset_per_connection(
        self,
        dispatcher,
    ):
        key = "agent:main:terminal-reset-replay-projection"
        streams = get_session_streams()
        canonical = streams.record(
            key,
            "session.event.answer_generation_reset",
            {
                "kind": "answer_generation_reset",
                "task_id": "task-terminal-replay",
                "turn_id": "turn-terminal-replay",
                "assistant_message_id": "assistant-terminal-replay",
                "terminal": True,
                "terminal_text_snapshot": "The model could not complete this answer.",
                "terminal_error_message": "INTERNAL_MESSAGE",
                "terminal_error_code": "INTERNAL_CODE",
                "terminal_failure_kind": "INTERNAL_KIND",
            },
        )
        legacy_socket = _CaptureSocket()
        capable_socket = _CaptureSocket()
        legacy = WsConnection(
            conn_id="replay-legacy",
            ws=legacy_socket,  # type: ignore[arg-type]
        )
        capable = WsConnection(
            conn_id="replay-capable",
            ws=capable_socket,  # type: ignore[arg-type]
            client_caps=frozenset({ANSWER_GENERATION_RESET_CAPABILITY}),
        )
        registry = get_registry()
        subscriptions = SubscriptionManager()
        registry.register(legacy)
        registry.register(capable)
        try:
            for conn in (legacy, capable):
                response = await dispatcher.dispatch(
                    f"subscribe-{conn.conn_id}",
                    "sessions.messages.subscribe",
                    {"key": key, "since_stream_seq": 0, "fast_ack": True},
                    make_ctx(
                        session_manager=FakeSessionManager(
                            [FakeSession(session_key=key)]
                        ),
                        conn_id=conn.conn_id,
                        subscription_manager=subscriptions,
                    ),
                )
                assert response.ok is True
                assert response.payload["replayed_count"] == 1
        finally:
            registry.unregister(legacy.conn_id)
            registry.unregister(capable.conn_id)

        legacy_frame = legacy_socket.event_frames()[0]
        capable_frame = capable_socket.event_frames()[0]
        assert legacy_frame["event"] == "session.event.error"
        assert capable_frame["event"] == "session.event.answer_generation_reset"
        assert legacy_frame["meta"] == capable_frame["meta"] == {"replayed": True}
        assert (
            legacy_frame["payload"]["stream_seq"]
            == capable_frame["payload"]["stream_seq"]
            == canonical["stream_seq"]
        )
        for frame in (legacy_frame, capable_frame):
            assert "terminal_error_message" not in frame["payload"]
            assert "terminal_error_code" not in frame["payload"]
            assert "terminal_failure_kind" not in frame["payload"]

        buffered = streams.replay(key, 0).events[0]
        assert buffered.event_name == "session.event.answer_generation_reset"
        assert buffered.payload["terminal_error_message"] == "INTERNAL_MESSAGE"

    @pytest.mark.asyncio
    async def test_messages_subscribe_reports_generation_change_without_legacy_promotion(
        self,
        dispatcher,
        monkeypatch: pytest.MonkeyPatch,
    ):
        key = "agent:main:generation-restart"
        streams = SessionStreamRegistry(stream_generation="gateway-generation-new")
        monkeypatch.setattr(rpc_sessions, "get_session_streams", lambda: streams)
        current = streams.record(
            key,
            "session.event.text_delta",
            {"task_id": "task-new", "text": "new"},
        )
        context = make_ctx(
            session_manager=FakeSessionManager([FakeSession(session_key=key)]),
            conn_id="generation-restart-conn",
            subscription_manager=SubscriptionManager(),
        )

        response = await dispatcher.dispatch(
            "generation-restart",
            "sessions.messages.subscribe",
            {
                "key": key,
                "since_stream_generation": "gateway-generation-old",
                "since_stream_seq": 9_000,
                "fast_ack": True,
            },
            context,
        )

        assert response.ok is True
        assert response.payload["stream_generation"] == "gateway-generation-new"
        assert response.payload["current_stream_seq"] == current["stream_seq"]
        assert response.payload["replay_complete"] is False
        assert response.payload["replay_gap_reason"] == "stream_generation_changed"
        assert response.payload["replayed_count"] == 0
        assert streams.current_seq(key) == current["stream_seq"]

    @pytest.mark.asyncio
    async def test_messages_subscribe_promotes_legacy_cursor_before_next_event(
        self,
        dispatcher,
        monkeypatch: pytest.MonkeyPatch,
    ):
        key = "agent:main:legacy-generation-restart"
        streams = SessionStreamRegistry(stream_generation="gateway-generation-new")
        monkeypatch.setattr(rpc_sessions, "get_session_streams", lambda: streams)
        context = make_ctx(
            session_manager=FakeSessionManager([FakeSession(session_key=key)]),
            conn_id="legacy-generation-restart-conn",
            subscription_manager=SubscriptionManager(),
        )

        response = await dispatcher.dispatch(
            "legacy-generation-restart",
            "sessions.messages.subscribe",
            {"key": key, "since_stream_seq": 9_000, "fast_ack": True},
            context,
        )
        following = streams.record(
            key,
            "session.event.text_delta",
            {"task_id": "task-new", "text": "visible"},
        )

        assert response.ok is True
        assert response.payload["stream_generation"] == "gateway-generation-new"
        assert response.payload["current_stream_seq"] == 9_000
        assert response.payload["replay_complete"] is True
        assert following["stream_seq"] == 9_001

    @pytest.mark.asyncio
    async def test_messages_subscribe_ack_is_not_blocked_by_writer_queue_socket(
        self,
        dispatcher,
    ):
        key = "agent:main:webchat:writer-queue-subscribe"
        stream_registry = get_session_streams()
        stream_registry.record(key, "session.event.text_delta", {"text": "queued"})

        class _BlockingSocket:
            client_state = WebSocketState.CONNECTED

            def __init__(self) -> None:
                self.started = asyncio.Event()
                self.release = asyncio.Event()

            async def send_text(self, _text: str) -> None:
                self.started.set()
                await self.release.wait()

            async def close(self, code: int = 1000, reason: str = "") -> None:
                self.client_state = WebSocketState.DISCONNECTED
                self.release.set()

        socket = _BlockingSocket()
        conn_id = "writer-queue-subscribe-conn"
        conn = WsConnection(conn_id=conn_id, ws=socket)  # type: ignore[arg-type]
        conn._start_writer(maxsize=8, enabled=True)
        registry = get_registry()
        registry.register(conn)
        context = make_ctx(
            session_manager=FakeSessionManager([FakeSession(session_key=key)]),
            conn_id=conn_id,
            subscription_manager=SubscriptionManager(),
        )
        try:
            subscribed = await asyncio.wait_for(
                dispatcher.dispatch(
                    "r1",
                    "sessions.messages.subscribe",
                    {"key": key, "since_stream_seq": 0, "fast_ack": True},
                    context,
                ),
                timeout=0.1,
            )
            snapshot = await asyncio.wait_for(
                dispatcher.dispatch(
                    "r2",
                    "sessions.messages.snapshot",
                    {"key": key},
                    context,
                ),
                timeout=0.1,
            )

            assert subscribed.ok is True
            assert subscribed.payload["replayed_count"] == 1
            assert subscribed.payload["hydration_complete"] is False
            assert snapshot.ok is True
        finally:
            socket.release.set()
            registry.unregister(conn_id)
            await conn._stop_writer()

    @pytest.mark.asyncio
    async def test_messages_subscribe_replays_task_group_events(self, dispatcher):
        key = "agent:main:task-group-replay-test"
        stream_registry = get_session_streams()
        waiting = stream_registry.record(
            key,
            "session.event.task_group.waiting",
            {"group_id": "group-1", "parent_task_id": "task-parent", "status": "waiting"},
        )
        done = stream_registry.record(
            key,
            "session.event.task_group.done",
            {
                "group_id": "group-1",
                "parent_task_id": "task-parent",
                "status": "done",
                "delivery_status": "sent",
            },
        )

        conn_id = "task-group-replay-test-conn"
        conn = _ReplayConn(conn_id)
        registry = get_registry()
        registry.register(conn)
        try:
            ctx = make_ctx(
                session_manager=FakeSessionManager([FakeSession(session_key=key)]),
                conn_id=conn_id,
                subscription_manager=SubscriptionManager(),
            )

            res = await dispatcher.dispatch(
                "r1",
                "sessions.messages.subscribe",
                {"key": key, "since_stream_seq": waiting["stream_seq"]},
                ctx,
            )
        finally:
            registry.unregister(conn_id)

        assert res.ok is True
        assert res.payload["replayed_count"] == 1
        assert conn.events == [("session.event.task_group.done", done, {"replayed": True})]

    @pytest.mark.asyncio
    async def test_messages_subscribe_reports_task_state_and_replay_gap(
        self,
        dispatcher,
    ):
        key = "agent:main:webchat:restarted"
        session = FakeSession(session_key=key)
        manager = FakeSessionManager([session])
        manager._storage._agent_tasks[key] = [
            SimpleNamespace(
                task_id="task-abandoned",
                status="abandoned",
                queue_mode="followup",
                run_kind="web_turn",
                source_kind="webui",
                created_at=100,
                started_at=110,
                finished_at=120,
                terminal_reason="process_restart",
            )
        ]
        ctx = make_ctx(session_manager=manager, subscription_manager=SubscriptionManager())

        res = await dispatcher.dispatch(
            "r1",
            "sessions.messages.subscribe",
            {
                "key": key,
                "since_stream_generation": "retired-gateway-generation",
                "since_stream_seq": 7,
            },
            ctx,
        )

        assert res.ok is True
        assert res.payload["replay_complete"] is False
        assert res.payload["replay_gap_reason"] == "stream_generation_changed"
        assert res.payload["last_task"]["task_id"] == "task-abandoned"
        assert res.payload["run_status"] == "interrupted"
        assert res.payload["hydration_complete"] is True
        assert manager._storage.list_agent_tasks_calls == [key]

    @pytest.mark.asyncio
    async def test_messages_subscribe_missing_key(self, dispatcher, ctx_with_sessions):
        res = await dispatcher.dispatch(
            "r1", "sessions.messages.subscribe", None, ctx_with_sessions
        )
        assert res.ok is False
        assert res.error.code == "INVALID_REQUEST"

    @pytest.mark.asyncio
    async def test_messages_unsubscribe(self, dispatcher, ctx_with_sessions, session):
        res = await dispatcher.dispatch(
            "r1",
            "sessions.messages.unsubscribe",
            {"key": session.session_key},
            ctx_with_sessions,
        )
        assert res.ok is True


class _SearchStorage(FakeStorage):
    """FakeStorage plus the FTS hook that sessions.search wraps."""

    def __init__(self, sessions=None, transcript_rows=None):
        super().__init__(sessions)
        self._search_rows = transcript_rows or []
        self.search_calls: list[tuple[str, str | None, int]] = []

    async def search_transcript(self, query, session_id=None, limit=20):
        self.search_calls.append((query, session_id, limit))
        return list(self._search_rows)[:limit]


class _SearchManager(FakeSessionManager):
    def __init__(self, sessions=None, transcript_rows=None):
        super().__init__(sessions)
        self._storage = _SearchStorage(sessions, transcript_rows)


class TestSessionsSearchRpc:
    @staticmethod
    def _sessions():
        return [
            FakeSession(
                session_key="agent:main:s1",
                session_id="s1",
                display_name="Deploy planning",
                updated_at=2000,
            ),
            FakeSession(
                session_key="agent:main:s2",
                session_id="s2",
                display_name="Grocery list",
                updated_at=3000,
            ),
        ]

    @pytest.mark.asyncio
    async def test_empty_query_returns_empty(self, dispatcher):
        ctx = make_ctx(session_manager=_SearchManager(self._sessions()))
        res = await dispatcher.dispatch("r1", "sessions.search", {"query": "   "}, ctx)
        assert res.ok is True
        assert res.payload["sessions"] == []
        assert res.payload["messages"] == []

    @pytest.mark.asyncio
    async def test_no_manager_returns_empty(self, dispatcher, ctx_no_manager):
        res = await dispatcher.dispatch(
            "r1", "sessions.search", {"query": "deploy"}, ctx_no_manager
        )
        assert res.ok is True
        assert res.payload["sessions"] == []
        assert res.payload["messages"] == []

    @pytest.mark.asyncio
    async def test_title_hit_matches_one_session(self, dispatcher):
        ctx = make_ctx(session_manager=_SearchManager(self._sessions()))
        res = await dispatcher.dispatch("r1", "sessions.search", {"query": "deploy"}, ctx)
        assert res.ok is True
        keys = [row["key"] for row in res.payload["sessions"]]
        assert keys == ["agent:main:s1"]
        assert res.payload["sessions"][0]["title"] == "Deploy planning"
        assert res.payload["sessions"][0]["reference"] == {
            "version": 1,
            "kind": "session",
            "id": "agent:main:s1",
            "label": "Deploy planning",
            "scope": {"sessionKey": "agent:main:s1"},
            "state": {"available": True, "runStatus": "idle"},
            "capabilities": {"open": True, "copy": True},
        }
        # No transcript rows configured -> no content hits.
        assert res.payload["messages"] == []

    @pytest.mark.asyncio
    async def test_content_hit_is_enriched_with_session_title(self, dispatcher):
        rows = [
            {
                "id": 10,
                "session_key": "agent:main:s2",
                "role": "user",
                "snippet": "buy >>>milk<<< today",
                "created_at": 1234,
            }
        ]
        manager = _SearchManager(self._sessions(), transcript_rows=rows)
        ctx = make_ctx(session_manager=manager)
        res = await dispatcher.dispatch("r1", "sessions.search", {"query": "milk", "limit": 5}, ctx)
        assert res.ok is True
        messages = res.payload["messages"]
        assert len(messages) == 1
        hit = messages[0]
        assert hit["key"] == "agent:main:s2"
        assert hit["title"] == "Grocery list"  # joined from the session metadata
        assert hit["snippet"] == "buy >>>milk<<< today"
        assert hit["role"] == "user"
        assert hit["reference"]["id"] == "agent:main:s2"
        assert hit["reference"]["label"] == "Grocery list"
        # The FTS hook received the raw query and the clamped limit.
        assert manager._storage.search_calls == [("milk", None, 5)]

    @pytest.mark.asyncio
    async def test_read_scope_is_sufficient(self, dispatcher):
        ctx = make_ctx(
            scopes=["operator.read"],
            session_manager=_SearchManager(self._sessions()),
        )
        res = await dispatcher.dispatch("r1", "sessions.search", {"query": "deploy"}, ctx)
        assert res.ok is True

    @pytest.mark.asyncio
    async def test_real_storage_fts_end_to_end(self, dispatcher):
        """Drive the handler against a real SQLite FTS store (not the fake).

        Exercises the real list_sessions + transcript FTS + title derivation that
        the other tests stub, so a schema/SQL drift in search_transcript is caught
        here rather than only in a live gateway.
        """
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace

        from opensquilla.session.models import SessionNode, TranscriptEntry
        from opensquilla.session.storage import SessionStorage

        with tempfile.TemporaryDirectory() as tmpdir:
            store = SessionStorage(str(Path(tmpdir) / "s.db"))
            await store.connect()
            try:

                async def seed(sid: str, name: str, text: str) -> None:
                    await store.upsert_session(
                        SessionNode(
                            session_key=f"agent:main:{sid}",
                            session_id=sid,
                            agent_id="main",
                            status="idle",
                            created_at=1,
                            updated_at=1,
                            display_name=name,
                        )
                    )
                    await store.append_transcript_entry(
                        TranscriptEntry(
                            session_id=sid,
                            session_key=f"agent:main:{sid}",
                            message_id=f"{sid}-m0",
                            role="user",
                            content=text,
                            created_at=1,
                        )
                    )

                await seed("d1", "Deploy planning", "we should deploy the gateway")
                await seed("g1", "Grocery list", "remember to buy milk today")

                ctx = make_ctx(session_manager=SimpleNamespace(_storage=store))

                # Content hit via the real FTS index.
                res = await dispatcher.dispatch("r1", "sessions.search", {"query": "milk"}, ctx)
                assert res.ok is True
                messages = res.payload["messages"]
                assert [m["key"] for m in messages] == ["agent:main:g1"]
                assert "milk" in messages[0]["snippet"].lower()
                assert messages[0]["title"] == "Grocery list"

                # Title hit (display_name) for a different term.
                res2 = await dispatcher.dispatch("r1", "sessions.search", {"query": "deploy"}, ctx)
                assert res2.ok is True
                assert "agent:main:d1" in [s["key"] for s in res2.payload["sessions"]]
            finally:
                await store.close()

    @pytest.mark.asyncio
    async def test_cjk_content_search_real_storage(self, dispatcher):
        """Chinese (non-ASCII) message content is searchable via the LIKE path,
        which the FTS sanitizer would otherwise strip to nothing."""
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace

        from opensquilla.session.models import SessionNode, TranscriptEntry
        from opensquilla.session.storage import SessionStorage

        with tempfile.TemporaryDirectory() as tmpdir:
            store = SessionStorage(str(Path(tmpdir) / "s.db"))
            await store.connect()
            try:
                await store.upsert_session(
                    SessionNode(
                        session_key="agent:main:c1",
                        session_id="c1",
                        agent_id="main",
                        status="idle",
                        created_at=1,
                        updated_at=1,
                        display_name="部署讨论",
                    )
                )
                await store.append_transcript_entry(
                    TranscriptEntry(
                        session_id="c1",
                        session_key="agent:main:c1",
                        message_id="c1-m0",
                        role="user",
                        content="我们需要尽快完成部署计划并通知团队",
                        created_at=1,
                    )
                )
                # Baseline: the FTS index alone cannot find the Chinese term.
                assert await store.search_transcript("部署") == []

                ctx = make_ctx(session_manager=SimpleNamespace(_storage=store))
                # A content-only Chinese phrase (absent from any title) must come
                # back as a message hit with a highlighted snippet.
                res = await dispatcher.dispatch("r1", "sessions.search", {"query": "通知团队"}, ctx)
                assert res.ok is True
                assert [m["key"] for m in res.payload["messages"]] == ["agent:main:c1"]
                snippet = res.payload["messages"][0]["snippet"]
                assert ">>>" in snippet and "通知团队" in snippet
            finally:
                await store.close()

    @pytest.mark.asyncio
    async def test_title_search_scans_beyond_200_sessions(self, dispatcher):
        """Title search is global -- an old conversation past any recent window
        is still findable by name (no silent 200-session cap)."""
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace

        from opensquilla.session.models import SessionNode
        from opensquilla.session.storage import SessionStorage

        with tempfile.TemporaryDirectory() as tmpdir:
            store = SessionStorage(str(Path(tmpdir) / "s.db"))
            await store.connect()
            try:
                # Target is the OLDEST row; 220 newer noise rows bury it well past
                # any recent-200 page.
                await store.upsert_session(
                    SessionNode(
                        session_key="agent:main:old",
                        session_id="old",
                        agent_id="main",
                        status="idle",
                        created_at=1,
                        updated_at=1,
                        display_name="Zephyr migration notes",
                    )
                )
                for i in range(220):
                    await store.upsert_session(
                        SessionNode(
                            session_key=f"agent:main:n{i}",
                            session_id=f"n{i}",
                            agent_id="main",
                            status="idle",
                            created_at=1000 + i,
                            updated_at=1000 + i,
                            display_name=f"noise {i}",
                        )
                    )
                ctx = make_ctx(session_manager=SimpleNamespace(_storage=store))
                res = await dispatcher.dispatch("r1", "sessions.search", {"query": "zephyr"}, ctx)
                assert res.ok is True
                assert [s["key"] for s in res.payload["sessions"]] == ["agent:main:old"]
            finally:
                await store.close()

    @pytest.mark.asyncio
    async def test_message_hits_deduped_and_exclude_title_hits(self, dispatcher):
        """Many matches in one session collapse to a single message row, and a
        session already shown as a title hit is not repeated under messages."""
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace

        from opensquilla.session.models import SessionNode, TranscriptEntry
        from opensquilla.session.storage import SessionStorage

        with tempfile.TemporaryDirectory() as tmpdir:
            store = SessionStorage(str(Path(tmpdir) / "s.db"))
            await store.connect()
            try:
                # Session A: three messages all matching -> one message row.
                await store.upsert_session(
                    SessionNode(
                        session_key="agent:main:a",
                        session_id="a",
                        agent_id="main",
                        status="idle",
                        created_at=1,
                        updated_at=2,
                        display_name="Daily standup",
                    )
                )
                for i in range(3):
                    await store.append_transcript_entry(
                        TranscriptEntry(
                            session_id="a",
                            session_key="agent:main:a",
                            message_id=f"a-m{i}",
                            role="user",
                            content=f"the report number {i}",
                            created_at=10 + i,
                        )
                    )
                # Session B: title AND content match -> appears as a title hit
                # only, never duplicated under messages.
                await store.upsert_session(
                    SessionNode(
                        session_key="agent:main:b",
                        session_id="b",
                        agent_id="main",
                        status="idle",
                        created_at=1,
                        updated_at=3,
                        display_name="Quarterly report",
                    )
                )
                await store.append_transcript_entry(
                    TranscriptEntry(
                        session_id="b",
                        session_key="agent:main:b",
                        message_id="b-m0",
                        role="user",
                        content="the report is attached",
                        created_at=20,
                    )
                )
                ctx = make_ctx(session_manager=SimpleNamespace(_storage=store))
                res = await dispatcher.dispatch("r1", "sessions.search", {"query": "report"}, ctx)
                assert res.ok is True
                msg_keys = [m["key"] for m in res.payload["messages"]]
                sess_keys = [s["key"] for s in res.payload["sessions"]]
                assert "agent:main:b" in sess_keys
                assert msg_keys.count("agent:main:a") == 1
                assert "agent:main:b" not in msg_keys
            finally:
                await store.close()

    @pytest.mark.asyncio
    async def test_mixed_ascii_cjk_query_ands_terms(self, dispatcher):
        """A mixed query ("deploy 部署") must match a transcript containing both
        terms even when they are not adjacent, and must NOT match when a term is
        absent -- i.e. terms are AND-ed, not matched as one contiguous substring."""
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace

        from opensquilla.session.models import SessionNode, TranscriptEntry
        from opensquilla.session.storage import SessionStorage

        with tempfile.TemporaryDirectory() as tmpdir:
            store = SessionStorage(str(Path(tmpdir) / "s.db"))
            await store.connect()
            try:
                await store.upsert_session(
                    SessionNode(
                        session_key="agent:main:m1",
                        session_id="m1",
                        agent_id="main",
                        status="idle",
                        created_at=1,
                        updated_at=1,
                        display_name="Ops chat",
                    )
                )
                await store.append_transcript_entry(
                    TranscriptEntry(
                        session_id="m1",
                        session_key="agent:main:m1",
                        message_id="m1-m0",
                        role="user",
                        # "deploy" and "部署" present but NOT adjacent.
                        content="please deploy the service, the 部署 will finish soon",
                        created_at=1,
                    )
                )
                ctx = make_ctx(session_manager=SimpleNamespace(_storage=store))

                hit = await dispatcher.dispatch(
                    "r1", "sessions.search", {"query": "deploy 部署"}, ctx
                )
                assert hit.ok is True
                assert [m["key"] for m in hit.payload["messages"]] == ["agent:main:m1"]

                # A term that is absent ("缓存") must exclude the row.
                miss = await dispatcher.dispatch(
                    "r1", "sessions.search", {"query": "deploy 缓存"}, ctx
                )
                assert miss.ok is True
                assert miss.payload["messages"] == []
            finally:
                await store.close()

    @pytest.mark.asyncio
    async def test_non_ascii_title_search_is_case_insensitive(self, dispatcher):
        """Cased non-Latin scripts (e.g. Cyrillic) fold case in title search --
        a lowercase query finds an upper-cased title."""
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace

        from opensquilla.session.models import SessionNode
        from opensquilla.session.storage import SessionStorage

        with tempfile.TemporaryDirectory() as tmpdir:
            store = SessionStorage(str(Path(tmpdir) / "s.db"))
            await store.connect()
            try:
                await store.upsert_session(
                    SessionNode(
                        session_key="agent:main:ru",
                        session_id="ru",
                        agent_id="main",
                        status="idle",
                        created_at=1,
                        updated_at=1,
                        display_name="ПРИВЕТ Команда",
                    )
                )
                ctx = make_ctx(session_manager=SimpleNamespace(_storage=store))
                res = await dispatcher.dispatch("r1", "sessions.search", {"query": "привет"}, ctx)
                assert res.ok is True
                assert [s["key"] for s in res.payload["sessions"]] == ["agent:main:ru"]
            finally:
                await store.close()


class TestSessionsPreview:
    @pytest.mark.asyncio
    async def test_preview_all(self, dispatcher, ctx_with_sessions):
        res = await dispatcher.dispatch("r1", "sessions.preview", None, ctx_with_sessions)
        assert res.ok is True
        assert "ts" in res.payload
        assert "previews" in res.payload
        assert len(res.payload["previews"]) == 1

    @pytest.mark.asyncio
    async def test_preview_by_keys(self, dispatcher, ctx_with_sessions, session):
        res = await dispatcher.dispatch(
            "r1",
            "sessions.preview",
            {"keys": [session.session_key]},
            ctx_with_sessions,
        )
        assert res.ok is True
        assert len(res.payload["previews"]) == 1

    @pytest.mark.asyncio
    async def test_preview_uses_one_bounded_latest_message_projection(
        self,
        dispatcher,
    ):
        session = FakeSession(session_key="agent:main:preview", session_id="preview-id")
        manager = FakeSessionManager([session])
        manager._storage._transcripts[session.session_id] = [
            SimpleNamespace(role="system", content="ignore this"),
            SimpleNamespace(role="user", content="older message"),
            SimpleNamespace(role="assistant", content="newest message"),
        ]

        async def fail_full_transcript_read(*args, **kwargs):
            raise AssertionError("sessions.preview must not load the full transcript")

        manager._storage.get_transcript = fail_full_transcript_read
        ctx = make_ctx(session_manager=manager)

        res = await dispatcher.dispatch("r1", "sessions.preview", None, ctx)

        assert res.ok is True
        assert res.payload["previews"][0]["lastMessage"] == "newest message"
        assert manager._storage.last_transcript_content_batch_calls == [
            ((session.session_id,), 120)
        ]

    @pytest.mark.asyncio
    async def test_preview_does_not_hide_projection_failures(
        self,
        dispatcher,
        ctx_with_sessions,
    ):
        async def fail_projection(*args, **kwargs):
            raise RuntimeError("projection failed")

        ctx_with_sessions.session_manager._storage.list_last_transcript_content_batch = (
            fail_projection
        )

        res = await dispatcher.dispatch("r1", "sessions.preview", None, ctx_with_sessions)

        assert res.ok is False
        assert res.error is not None
        assert res.error.code == "INTERNAL_ERROR"
        assert "projection failed" in res.error.message

    @pytest.mark.asyncio
    async def test_preview_no_manager(self, dispatcher, ctx_no_manager):
        res = await dispatcher.dispatch("r1", "sessions.preview", None, ctx_no_manager)
        assert res.ok is True
        assert res.payload["previews"] == []


class TestSessionsResolve:
    @pytest.mark.asyncio
    async def test_resolve_reference_recovers_custom_channel_title_from_canonical_history(
        self, dispatcher,
    ):
        session = FakeSession(
            session_key="custom-channel-reference", channel="team-chat",
            derived_title="I cannot assist with that request",
        )
        manager = FakeSessionManager([session])
        canonical = AsyncMock(return_value={session.session_id: ["Original request"]})
        manager._storage.list_canonical_user_transcript_content_batch = canonical
        manager._storage.list_user_transcript_content_batch = AsyncMock(
            return_value={session.session_id: ["Unrelated active tail"]},
        )
        config = GatewayConfig(channels={"channels": [{
            "type": "feishu", "name": "team-chat", "app_id": "cli_dummy",
            "app_secret": "dummy",
        }]})
        ctx = make_ctx(session_manager=manager, config=config)

        result = await dispatcher.dispatch(
            "r1", "sessions.resolve", {"key": session.session_key}, ctx,
        )

        assert result.ok, result.error
        assert result.payload["reference"]["label"] == "Original request"
        canonical.assert_awaited_once_with([session.session_id], limit_per_session=3)

    @pytest.mark.asyncio
    async def test_resolve_reference_has_title_and_runtime_state(self, dispatcher):
        session = FakeSession(
            session_key="agent:main:webchat:reference",
            display_name="Deployment review", status="active",
        )
        ctx = make_ctx(session_manager=FakeSessionManager([session]))
        ctx.task_runtime = SimpleNamespace(session_task_snapshot=AsyncMock(
            return_value=SimpleNamespace(running_task_id="task-1", queued_task_ids=()),
        ))
        res = await dispatcher.dispatch(
            "r1", "sessions.resolve", {"key": session.session_key}, ctx,
        )
        assert res.ok is True
        assert res.payload["title"] == "Deployment review"
        assert res.payload["runStatus"] == "running"
        assert res.payload["reference"]["label"] == "Deployment review"
        assert res.payload["reference"]["state"]["runStatus"] == "running"

    @pytest.mark.asyncio
    async def test_resolve_valid(self, dispatcher, ctx_with_sessions, session):
        res = await dispatcher.dispatch(
            "r1",
            "sessions.resolve",
            {"key": session.session_key},
            ctx_with_sessions,
        )
        assert res.ok is True
        assert res.payload["session_key"] == session.session_key
        assert res.payload["workspaceId"] is None
        assert res.payload["projectWorkspaceDeferred"] is False

    @pytest.mark.asyncio
    async def test_resolve_returns_bound_workspace_without_path_validation(
        self,
        dispatcher,
    ):
        session = FakeSession(
            session_key="agent:main:webchat:resolve-project",
            workspace_id="project-bound",
        )
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch(
            "r1",
            "sessions.resolve",
            {"key": session.session_key},
            ctx,
        )

        assert res.ok is True
        assert res.payload["workspaceId"] == "project-bound"
        assert res.payload["projectWorkspaceDeferred"] is True

    @pytest.mark.asyncio
    async def test_resolve_by_session_id(self, dispatcher):
        session = FakeSession(session_key="agent:default:abc123", session_id="abc123")
        ctx = make_ctx(session_manager=FakeSessionManager([session]))

        res = await dispatcher.dispatch(
            "r1",
            "sessions.resolve",
            {"key": "abc123"},
            ctx,
        )

        assert res.ok is True
        assert res.payload["session_key"] == "agent:default:abc123"

    @pytest.mark.asyncio
    async def test_resolve_by_unique_short_prefix(self, dispatcher):
        session = FakeSession(session_key="agent:default:abc123", session_id="abc123")
        other = FakeSession(session_key="agent:default:def456", session_id="def456")
        ctx = make_ctx(session_manager=FakeSessionManager([session, other]))

        res = await dispatcher.dispatch(
            "r1",
            "sessions.resolve",
            {"key": "abc"},
            ctx,
        )

        assert res.ok is True
        assert res.payload["session_key"] == "agent:default:abc123"

    @pytest.mark.asyncio
    async def test_resolve_rejects_ambiguous_prefix(self, dispatcher):
        one = FakeSession(session_key="agent:default:abc123", session_id="abc123")
        two = FakeSession(session_key="agent:bench:abc999", session_id="abc999")
        ctx = make_ctx(session_manager=FakeSessionManager([one, two]))

        res = await dispatcher.dispatch(
            "r1",
            "sessions.resolve",
            {"key": "abc"},
            ctx,
        )

        assert res.ok is False
        assert res.error.code == "INVALID_REQUEST"
        assert res.error.message == (
            "Ambiguous session id 'abc'; matches: "
            "agent:default:abc123, agent:bench:abc999"
        )

    @pytest.mark.asyncio
    async def test_resolve_not_found(self, dispatcher, ctx_with_sessions):
        res = await dispatcher.dispatch(
            "r1", "sessions.resolve", {"key": "nonexistent"}, ctx_with_sessions
        )
        assert res.ok is False
        assert res.error.code == "NOT_FOUND"
        assert res.error.message == "'Session not found: nonexistent'"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("params", "message"),
        [
            (None, "params.key is required"),
            ({}, "params.key is required"),
            ({"key": 42}, "params.key must be a string"),
        ],
    )
    async def test_resolve_preserves_invalid_request_messages(
        self,
        dispatcher,
        ctx_with_sessions,
        params,
        message,
    ):
        res = await dispatcher.dispatch("r1", "sessions.resolve", params, ctx_with_sessions)

        assert res.ok is False
        assert res.error.code == "INVALID_REQUEST"
        assert res.error.message == message

    @pytest.mark.asyncio
    async def test_resolve_preserves_missing_manager_error(self, dispatcher, ctx_no_manager):
        res = await dispatcher.dispatch(
            "r1", "sessions.resolve", {"key": "abc"}, ctx_no_manager
        )

        assert res.ok is False
        assert res.error.code == "NOT_FOUND"
        assert res.error.message == "'No session manager available'"

    @pytest.mark.asyncio
    async def test_resolve_requires_operator_read_scope(self, dispatcher, session):
        ctx = make_ctx(
            scopes=[],
            session_manager=FakeSessionManager([session]),
        )

        res = await dispatcher.dispatch(
            "r1", "sessions.resolve", {"key": session.session_key}, ctx
        )

        assert res.ok is False
        assert res.error.code == "UNAUTHORIZED"
        assert res.error.message == (
            "Insufficient scope for method: sessions.resolve: missing operator.read"
        )

    @pytest.mark.asyncio
    async def test_scope_enforcement(self, dispatcher, session):
        """sessions.create requires operator.write."""
        ctx = make_ctx(
            scopes=["operator.read"],
            session_manager=FakeSessionManager([session]),
        )
        res = await dispatcher.dispatch("r1", "sessions.create", {"agentId": "test"}, ctx)
        assert res.ok is False
        assert res.error.code == "UNAUTHORIZED"


class TestSessionsBootstrap:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("auth_state", ["guest", "invalid"])
    async def test_guest_bootstrap_never_resolves_or_returns_host_workspace(
        self,
        dispatcher,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        auth_state: str,
    ) -> None:
        owner_id = "b" * 64
        key = guest_owned_session_key(owner_id, "bootstrap")
        session = FakeSession(
            session_key=key,
            session_id="guest-bootstrap",
            workspace_id="real-workspace-id",
        )
        host_workspace = tmp_path / "real-project"
        calls: list[str] = []

        from opensquilla.agents import scope as agent_scope

        def resolve_workspace(*_args, **_kwargs):
            calls.append("resolve_agent_workspace_dir")
            return host_workspace

        async def project_snapshot(*_args, **_kwargs):
            calls.append("project_workspace_snapshot")
            return {"id": "real-workspace-id", "path": str(host_workspace)}

        async def authoritative_context(*_args, **_kwargs):
            calls.append("authoritative_project_run_context")
            raise AssertionError("guest bootstrap must not resolve project authority")

        monkeypatch.setattr(agent_scope, "resolve_agent_workspace_dir", resolve_workspace)
        monkeypatch.setattr(rpc_sessions, "project_workspace_snapshot", project_snapshot)
        monkeypatch.setattr(
            rpc_sessions,
            "authoritative_project_run_context",
            authoritative_context,
        )
        principal = Principal(
            role="operator",
            scopes=frozenset({"operator.read", "operator.write"}),
            is_owner=False,
            authenticated=False,
            capabilities=frozenset({"guest.safe"}),
            auth_state=auth_state,
            guest_owner_id=owner_id,
            guest_session_key="osqg_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        )
        ctx = make_ctx(
            session_manager=FakeSessionManager([session]),
            principal=principal,
            config=GatewayConfig(
                workspace_dir=str(host_workspace),
                state_dir=str(tmp_path / "state"),
            ),
        )

        res = await dispatcher.dispatch(
            "guest-bootstrap",
            "sessions.bootstrap",
            {"key": key},
            ctx,
        )

        assert res.ok is True
        assert calls == []
        assert "workspace" not in res.payload["session"]
        assert "workspace_id" not in res.payload["session"]
        assert "workspaceId" not in res.payload["session"]
        assert "projectWorkspace" not in res.payload["session"]
        assert str(host_workspace) not in json.dumps(res.payload)
        assert "real-workspace-id" not in json.dumps(res.payload)

    @pytest.mark.asyncio
    async def test_bootstrap_composes_history_tasks_epoch_and_stream_cursor(
        self, dispatcher, tmp_path
    ):
        key = "agent:main:webchat:bootstrap-contract"
        session = FakeSession(
            session_key=key,
            session_id="bootstrap-contract",
            status="running",
            model="provider/model",
            epoch=3,
        )
        manager = FakeSessionManager([session])
        manager.transcript = [
            TranscriptEntry(
                id=1,
                session_id=session.session_id,
                session_key=key,
                role="user",
                content="hello",
                created_at=100,
                message_id="msg-1",
            )
        ]
        manager._storage._agent_tasks[key] = [
            SimpleNamespace(
                task_id="task-1",
                status="queued",
                queue_mode="followup",
                run_kind="session_turn",
                source_kind="cli",
                created_at=110,
                started_at=None,
                details={
                    "turn_id": "task-1",
                    "client_message_id": "msg-1",
                    "user_message_id": "durable-msg-1",
                    "surface_id": "cli:chat",
                    "session_id": session.session_id,
                },
            )
        ]
        stream = get_session_streams().record(
            key,
            "session.event.text_delta",
            {"text": "partial"},
        )
        steer_capability = {
            "mode": "same_turn",
            "expected_turn_id": "task-1",
            "input_kinds": ["text"],
            "reason": None,
        }
        workspace = tmp_path / "workspace"
        ctx = make_ctx(
            session_manager=manager,
            task_runtime=SimpleNamespace(
                steer_capability=lambda candidate: (
                    steer_capability if candidate == key else None
                ),
            ),
            config=GatewayConfig(workspace_dir=str(workspace)),
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.bootstrap",
            {"key": key, "limit": 25},
            ctx,
        )

        assert res.ok is True
        assert res.payload["session"]["session_key"] == key
        assert res.payload["session"]["session_id"] == session.session_id
        assert res.payload["session"]["model"] == "provider/model"
        assert res.payload["session"]["effective_model"] == "provider/model"
        assert res.payload["session"]["workspace"] == str(workspace)
        assert res.payload["agent_identity"] == {
            "agent_id": "main",
            "name": "main",
            "emoji": None,
            "theme": None,
        }
        assert res.payload["history"]["messages"][0]["message_id"] == "msg-1"
        assert res.payload["history"]["history_scope"] == "complete"
        assert res.payload["active_task"]["turn_id"] == "task-1"
        assert res.payload["active_task"]["user_message_id"] == "durable-msg-1"
        assert res.payload["active_task"]["steer_capability"] == steer_capability
        assert res.payload["tasks"][0]["steer_capability"] == steer_capability
        assert res.payload["queue"] == {
            "mode": "followup",
            "queued_count": 1,
            "running_count": 0,
        }
        assert res.payload["runtime"]["model_routing"]["mode"] == "router"
        assert res.payload["epoch"] == 3
        assert res.payload["stream_cursor"] == stream["stream_seq"]

    @pytest.mark.asyncio
    async def test_bootstrap_overlays_live_llm_for_session_direct_image_capability(
        self,
        dispatcher,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        class _Catalog:
            def resolve_deployment_vision_support(self, *_args, **_kwargs) -> str:
                return "supported"

        monkeypatch.setattr(
            "opensquilla.provider.model_catalog.shared_catalog",
            lambda: _Catalog(),
        )
        key = "agent:main:webchat:bootstrap-direct-vision"
        session = FakeSession(session_key=key, session_id="bootstrap-direct-vision")
        manager = FakeSessionManager([session])

        async def get_session_routing(
            candidate: str,
            *,
            fallback_mode: str,
        ) -> dict[str, Any]:
            assert candidate == key
            assert fallback_mode == "ensemble"
            return {
                "mode": "direct",
                "revision": 3,
                "source": "session",
                "initialized": True,
            }

        manager.get_session_routing = get_session_routing  # type: ignore[attr-defined]
        ctx = make_ctx(
            session_manager=manager,
            config=GatewayConfig(
                workspace_dir=str(tmp_path / "workspace"),
                llm={"provider": "openrouter", "model": "direct-vision"},
                llm_ensemble={
                    "enabled": True,
                    "selection_mode": "static_openrouter_b5",
                },
                squilla_router={"enabled": False, "rollout_phase": "observe"},
            ),
        )

        res = await dispatcher.dispatch(
            "bootstrap-direct-vision",
            "sessions.bootstrap",
            {"key": key},
            ctx,
        )

        assert res.ok is True
        assert res.payload["routing"]["mode"] == "direct"
        assert res.payload["routing"]["revision"] == 3
        assert res.payload["runtime"]["model_routing"]["mode"] == "direct"
        assert res.payload["runtime"]["model_routing"]["image_input"] == {
            "admission": "allowed",
            "reason": "model_vision_supported",
        }

    @pytest.mark.asyncio
    async def test_legacy_bootstrap_preserves_transcript_larger_than_one_mib(
        self, dispatcher
    ):
        key = "agent:main:webchat:synthetic-large-bootstrap"
        session = FakeSession(
            session_key=key,
            session_id="synthetic-large-bootstrap",
            status="running",
        )
        manager = FakeSessionManager([session])
        manager.transcript = [
            TranscriptEntry(
                id=index + 1,
                session_id=session.session_id,
                session_key=key,
                role="user",
                content=f"{index:02d}:" + "x" * 17_997,
                created_at=100 + index,
                message_id=f"synthetic-message-{index:02d}",
            )
            for index in range(64)
        ]
        ctx = make_ctx(session_manager=manager)

        res = await dispatcher.dispatch(
            "large-bootstrap",
            "sessions.bootstrap",
            {"key": key, "limit": 64},
            ctx,
        )

        assert res.ok is True
        assert len(res.model_dump_json().encode("utf-8")) > 1024 * 1024
        assert res.payload["history"]["loaded_count"] == 64
        messages = res.payload["history"]["messages"]
        assert messages[0]["message_id"] == "synthetic-message-00"
        assert messages[-1]["message_id"] == "synthetic-message-63"

    @pytest.mark.asyncio
    async def test_bootstrap_includes_only_sanitized_agent_identity_display_fields(
        self, dispatcher, session, tmp_path
    ):
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        (workspace / "IDENTITY.md").write_text(
            "\n".join(
                [
                    "Name:  Mira\x1b[31m\tOperator  ",
                    "Emoji:  🦐  ",
                    "Theme:  ember\t dark  ",
                    "Avatar: /private/agent.png",
                    "Soul: must not cross bootstrap",
                ]
            ),
            encoding="utf-8",
        )
        config = GatewayConfig(workspace_dir=str(workspace))
        registry = AgentRegistry(config, persist_changes=False)
        ctx = make_ctx(
            session_manager=FakeSessionManager([session]),
            config=config,
            agent_registry=registry,
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.bootstrap",
            {"key": session.session_key},
            ctx,
        )

        assert res.ok is True
        assert res.payload["agent_identity"] == {
            "agent_id": "main",
            "name": "Mira Operator",
            "emoji": "🦐",
            "theme": "ember dark",
        }
        assert "avatar" not in res.payload["agent_identity"]
        assert "soul" not in res.payload["agent_identity"]

    @pytest.mark.asyncio
    async def test_bootstrap_is_read_scoped(self, dispatcher, session):
        ctx = make_ctx(
            scopes=[],
            session_manager=FakeSessionManager([session]),
        )

        res = await dispatcher.dispatch(
            "r1",
            "sessions.bootstrap",
            {"key": session.session_key},
            ctx,
        )

        assert res.ok is False
        assert res.error.code == "UNAUTHORIZED"


def test_session_view_plugin_channel_type_degrades_to_unknown_surface():
    # docs/session-view-contract.md pins `surface` as a closed union: a
    # configured name mapping to an out-of-enum plugin type (entry-point
    # adapters) must degrade to "unknown", never widen the contract.
    from opensquilla.gateway.session_view import build_session_view_item

    session = FakeSession(
        session_key="agent:main:whats-bot:direct:u-1",
        last_channel="whats-bot",
        last_to="u-1",
    )
    view = build_session_view_item(
        session,
        entry_count=0,
        task_rows=[],
        now_ms=0,
        channel_types={"whats-bot": "whatsapp"},
    )
    assert view["surface"] == "unknown"

    # A configured builtin type keeps resolving through the same map.
    feishu_session = FakeSession(
        session_key="agent:main:飞书:direct:u-1",
        last_channel="飞书",
        last_to="u-1",
    )
    feishu_view = build_session_view_item(
        feishu_session,
        entry_count=0,
        task_rows=[],
        now_ms=0,
        channel_types={"飞书": "feishu"},
    )
    assert feishu_view["surface"] == "feishu"
    assert feishu_view["sessionKind"] == "channel"


@pytest.mark.asyncio
async def test_search_classifies_custom_named_channel_sessions(dispatcher):
    # sessions.search must thread the configured name->type map exactly like
    # sessions.list: a custom-named channel session's title hit carries the
    # platform surface, not "unknown".
    session = FakeSession(
        session_key="agent:main:飞书:direct:ou_demo_user",
        session_id="s-feishu",
        display_name="Deploy planning",
        last_channel="飞书",
        last_to="ou_demo_user",
        updated_at=2000,
    )
    config = GatewayConfig(
        channels={
            "channels": [
                {
                    "type": "feishu",
                    "name": "飞书",
                    "app_id": "cli_dummy",
                    "app_secret": "dummy",
                }
            ]
        },
    )
    ctx = make_ctx(session_manager=_SearchManager([session]), config=config)

    res = await dispatcher.dispatch("r1", "sessions.search", {"query": "deploy"}, ctx)

    assert res.ok is True
    hits = res.payload["sessions"]
    assert [row["key"] for row in hits] == ["agent:main:飞书:direct:ou_demo_user"]
    assert hits[0]["surface"] == "feishu"
