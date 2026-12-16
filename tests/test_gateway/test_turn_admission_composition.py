from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from opensquilla.application.turn_admission import (
    AdmitTurn,
    CancelTurn,
    SteerTurn,
    TurnAdmission,
)
from opensquilla.gateway import rpc_chat, rpc_sessions
from opensquilla.gateway.adapters.turn_admission import GatewayTurnAdmissionAdapter
from opensquilla.gateway.rpc import RpcContext, get_dispatcher

ROOT = Path(__file__).resolve().parents[2]
TURN_METHODS = (
    "chat.send",
    "chat.abort",
    "sessions.send",
    "sessions.abort",
    "sessions.steer.v2",
)
COMPOSED_CONVERSATION_METHODS = (*TURN_METHODS, "chat.clarify_submit")


class _RecordingPorts:
    def __init__(self) -> None:
        self.commands: list[AdmitTurn | CancelTurn | SteerTurn] = []

    async def admit(self, command: AdmitTurn) -> dict[str, Any]:
        self.commands.append(command)
        return {"status": "accepted", "key": command.session_key}

    async def cancel(self, command: CancelTurn) -> dict[str, Any]:
        self.commands.append(command)
        return {"aborted": True, "key": command.session_key}

    async def steer(self, command: SteerTurn) -> dict[str, Any]:
        self.commands.append(command)
        return {"accepted": True, "key": command.session_key}


async def test_wire_surfaces_execute_one_shared_turn_application_once(
    monkeypatch,
) -> None:
    ports = _RecordingPorts()
    adapter = GatewayTurnAdmissionAdapter(
        TurnAdmission(
            ingress=ports,
            cancellation=ports,
            steering=ports,
        )
    )
    factory = lambda _context: adapter  # noqa: E731 - fixed test composition
    monkeypatch.setattr(rpc_chat, "_turn_admission_adapter_factory", factory)
    monkeypatch.setattr(rpc_sessions, "build_gateway_turn_admission_adapter", factory)

    dispatcher = get_dispatcher()
    context = RpcContext(conn_id="turn-admission-composition")
    cases = (
        (
            "chat.send",
            {"sessionKey": "agent:main:webchat:shared", "message": "hello"},
            AdmitTurn,
            "webchat",
        ),
        (
            "sessions.send",
            {"key": "agent:main:webchat:shared", "message": "hello"},
            AdmitTurn,
            "session",
        ),
        (
            "chat.abort",
            {"sessionKey": "agent:main:webchat:shared"},
            CancelTurn,
            "webchat",
        ),
        (
            "sessions.abort",
            {"key": "agent:main:webchat:shared"},
            CancelTurn,
            "session",
        ),
        (
            "sessions.steer.v2",
            {
                "key": "agent:main:webchat:shared",
                "message": "guide",
                "expected_turn_id": "turn-1",
                "client_request_id": "request-1",
                "client_message_id": "client-1",
            },
            SteerTurn,
            "turn-1",
        ),
    )

    for index, (method, params, command_type, semantic) in enumerate(cases, start=1):
        response = await dispatcher.dispatch(str(index), method, params, context)

        assert response.ok is True
        assert len(ports.commands) == index
        command = ports.commands[-1]
        assert isinstance(command, command_type)
        if isinstance(command, (AdmitTurn, CancelTurn)):
            assert command.surface == semantic
        else:
            assert command.expected_turn_id == semantic


def test_rpc_loader_is_the_only_fixed_turn_composition_boundary() -> None:
    loader = (ROOT / "src/opensquilla/gateway/rpc/__init__.py").read_text(encoding="utf-8")
    chat_import = loader.index("import opensquilla.gateway.rpc_chat as _rpc_chat")
    sessions_import = loader.index("import opensquilla.gateway.rpc_sessions as _rpc_sessions")
    composition = loader.index("_rpc_chat.bind_turn_admission_adapter_factory(")
    classification = loader.index("validate_classification()", composition)
    assert chat_import < sessions_import < composition < classification

    chat_path = ROOT / "src/opensquilla/gateway/rpc_chat.py"
    chat_tree = ast.parse(chat_path.read_text(encoding="utf-8"), filename=str(chat_path))
    assert [
        node
        for node in ast.walk(chat_tree)
        if isinstance(node, ast.ImportFrom) and node.module == "opensquilla.gateway.rpc_sessions"
    ] == []


def test_fresh_rpc_import_preserves_contract_entries_without_an_import_cycle() -> None:
    script = """
import opensquilla.gateway.rpc_chat as rpc_chat
import opensquilla.gateway.rpc_sessions as rpc_sessions
from opensquilla.gateway.rpc import get_dispatcher

methods = (
    "chat.send",
    "chat.abort",
    "sessions.send",
    "sessions.abort",
    "sessions.steer.v2",
    "chat.clarify_submit",
)
assert rpc_chat._turn_admission_adapter_factory is rpc_sessions.build_gateway_turn_admission_adapter
registry = get_dispatcher()
# Includes durable receipts and execution logs after workflow and agent admin retirement.
# The v2 recovery contracts and video discovery add seven production methods.
# Bounded in-conversation search adds sessions.messages.search.
# Interactive terminals add create, write, resize, close, and consume methods.
# Temporary side conversations add their create and close Contracts.
# Workspace creation adds its own write Contract.
# The market catalog/install surface (SPEC-006) adds seven market.* methods.
# Keep the exact count so an unrelated RPC cannot slip into the registry.
assert len(registry.list_methods()) == 295
for method, scope in (
    ("models.recommendations.get", "operator.read"),
    ("models.recommendations.apply", "operator.admin"),
    ("models.recommendations.acknowledge", "operator.write"),
):
    entry = registry.get_entry(method)
    assert entry is not None
    assert entry.required_scope == scope
    assert entry.generated_contract_name == method
    assert entry.handler.__module__ == "opensquilla.gateway.adapters.contract_method"
workspace_entry = registry.get_entry("workspaces.create")
assert workspace_entry is not None
assert workspace_entry.required_scope == "operator.write"
assert workspace_entry.generated_contract_name == "workspaces.create"
assert workspace_entry.handler.__module__ == "opensquilla.gateway.adapters.contract_method"
for method in (
    "terminal.create", "terminal.write", "terminal.resize", "terminal.close",
    "terminal.consume",
):
    terminal_entry = registry.get_entry(method)
    assert terminal_entry is not None
    assert terminal_entry.required_scope == "operator.write"
for method in ("sessions.sidechat.create", "sessions.sidechat.close"):
    sidechat_entry = registry.get_entry(method)
    assert sidechat_entry is not None
    assert sidechat_entry.required_scope == "operator.write"
    assert sidechat_entry.generated_contract_name == method
    assert sidechat_entry.handler.__module__ == "opensquilla.gateway.adapters.contract_method"
search_entry = registry.get_entry("sessions.messages.search")
assert search_entry is not None
assert search_entry.required_scope == "operator.read"
assert search_entry.generated_contract_name == "sessions.messages.search"
assert registry.get_entry("onboarding.videoGeneration.models.discover") is not None
assert registry.get_entry("router.feedback.submit") is None
assert registry.get_entry("router.selflearning.status") is None
assert registry.get_entry("workspaces.references.read") is not None
assert {"skills.candidates", "skills.setEnabled"}.issubset(registry.list_methods())
assert registry.get_entry("plans.setPresentation") is not None
assert registry.get_entry("models.capacity.resolve") is not None
assert registry.get_entry("telemetry.product_active.record") is not None
assert registry.get_entry("sessions.executionLog.read") is not None
receipt_entry = registry.get_entry("turns.receipt.get")
assert receipt_entry is not None
assert receipt_entry.required_scope == "operator.read"
assert receipt_entry.generated_contract_name == "turns.receipt.get"
assert receipt_entry.handler.__module__ == "opensquilla.gateway.adapters.contract_method"
assert receipt_entry.handler.__name__ == "handle_contract_method"
for method in methods:
    entry = registry.get_entry(method)
    assert entry is not None
    assert entry.generated_contract_name == method
    assert entry.handler.__module__ == "opensquilla.gateway.adapters.contract_method"
    assert entry.handler.__name__ == "handle_contract_method"
"""
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(ROOT / "src")
    subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=environment,
        check=True,
        text=True,
        capture_output=True,
    )


def test_composed_conversation_method_fixture_is_exact() -> None:
    registry = get_dispatcher()
    assert tuple(
        method for method in registry.list_methods() if method in COMPOSED_CONVERSATION_METHODS
    ) == tuple(sorted(COMPOSED_CONVERSATION_METHODS))
