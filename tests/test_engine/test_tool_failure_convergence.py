"""Deterministic shared-loop recovery boundaries without a live model."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import pytest

from opensquilla.engine import Agent, AgentConfig, DoneEvent, ErrorEvent, ToolCall, ToolResult
from opensquilla.provider import DoneEvent as ProviderDone
from opensquilla.provider import TextDeltaEvent as ProviderText
from opensquilla.provider import ToolDefinition, ToolInputSchema
from opensquilla.provider import ToolUseEndEvent as ProviderToolEnd
from opensquilla.provider import ToolUseStartEvent as ProviderToolStart


class ScriptedProvider:
    provider_name = "offline"

    def __init__(self, calls: list[list[tuple[str, dict[str, Any]]]], *, honors_stop=True):
        self.calls = calls
        self.honors_stop = honors_stop
        self.requests: list[dict[str, Any]] = []
        self.fallbacks = 0

    async def chat(self, messages, **kwargs) -> AsyncIterator[Any]:
        index = len(self.requests)
        self.requests.append({"messages": messages, **kwargs})
        if (self.honors_stop and not kwargs.get("tools")) or index >= len(self.calls):
            yield ProviderText(text="const twice = (n: number): number => n * 2; // unverified")
            yield ProviderDone(stop_reason="stop")
            return
        for offset, (name, arguments) in enumerate(self.calls[index]):
            call_id = f"call-{index}-{offset}"
            yield ProviderToolStart(tool_use_id=call_id, tool_name=name)
            yield ProviderToolEnd(tool_use_id=call_id, tool_name=name, arguments=arguments)
        yield ProviderDone(stop_reason="tool_calls")

    def fallback_after_invalid_response(self, reason):
        self.fallbacks += 1
        return True

    async def list_models(self):
        return []


def make_agent(provider, handler):
    return Agent(
        provider=provider,
        config=AgentConfig(timeout=2, max_provider_retries=0),
        tool_definitions=[
            ToolDefinition(name=name, description="Synthetic tool", input_schema=ToolInputSchema())
            for name in ("probe", "repair", "exec_command", "read_file", "list_dir")
        ],
        tool_handler=handler,
    )


def failure(call, **fields):
    return ToolResult(call.tool_use_id, call.tool_name, json.dumps(fields), is_error=True)


@pytest.mark.parametrize("paths,limit", [("A" * 12, 6), ("AB" * 6, 10)])
@pytest.mark.parametrize("honors_stop", [True, False])
async def test_unchanged_reads_hint_once_then_finalize(paths, limit, honors_stop):
    provider = ScriptedProvider(
        [[("read_file", {"path": path})] for path in paths], honors_stop=honors_stop,
    )
    reads = []

    async def handler(call):
        reads.append(call.arguments["path"])
        return ToolResult(call.tool_use_id, call.tool_name, reads[-1])

    events = [event async for event in make_agent(provider, handler).run_turn("Read files.")]
    assert "".join(reads) == paths[:limit]
    assert len(provider.requests) == limit + 1
    assert provider.requests[-1]["tools"] is None
    assert sum(
        "Try a different approach" in str(request["messages"]) for request in provider.requests
    ) == 1
    errors = [event.code for event in events if isinstance(event, ErrorEvent)]
    assert errors == ([] if honors_stop else ["tool_read_loop_exhausted"])


@pytest.mark.parametrize("change", ["contents", "other_tool", "batch"])
async def test_read_progress_keeps_tools_available(change):
    read = ("list_dir", {"path": "."})
    calls = [[read] for _ in range(12)]
    if change == "other_tool":
        calls[3::4] = [[("repair", {})]] * 3
    if change == "batch":
        calls = [[read, ("probe", {})] for _ in calls]
    provider = ScriptedProvider(calls)

    async def handler(call):
        output = str(len(provider.requests) % 2) if change == "contents" else "same"
        return ToolResult(call.tool_use_id, call.tool_name, output)

    events = [event async for event in make_agent(provider, handler).run_turn("Check files.")]
    assert len(provider.requests) == len(calls) + 1
    assert all(request["tools"] for request in provider.requests)
    assert not any(isinstance(event, ErrorEvent) for event in events)


@pytest.mark.parametrize("changing", [True, False])
async def test_read_loop_compares_images_when_read_file_text_is_unchanged(tmp_path, changing):
    from opensquilla.provider.types import ContentBlockImage, ModelCapabilities
    from opensquilla.tools.builtin.filesystem import read_file
    from opensquilla.tools.types import ToolContext, current_tool_context
    from tests.helpers.image_bytes import image_bytes

    context = ToolContext(workspace_dir=str(tmp_path))
    read = ("read_file", {"path": "frame.png"})
    provider = ScriptedProvider([[read] for _ in range(8)])
    receipts = []

    async def handler(call):
        color = f"#{len(receipts):06x}" if changing else "blue"
        (tmp_path / "frame.png").write_bytes(image_bytes(color=color))
        token = current_tool_context.set(context)
        try:
            text = await read_file(call.arguments["path"], _tool_use_id=call.tool_use_id)
        finally:
            current_tool_context.reset(token)
        receipts.append(text)
        return ToolResult(call.tool_use_id, call.tool_name, text)

    agent = Agent(
        provider=provider,
        config=AgentConfig(
            model_vision_support="supported",
            model_capabilities=ModelCapabilities(supports_vision=True),
        ),
        tool_definitions=[
            ToolDefinition(
                name="read_file", description="Read image", input_schema=ToolInputSchema(),
            ),
        ],
        tool_handler=handler,
        tool_context=context,
    )
    events = [event async for event in agent.run_turn("Inspect the frames.")]
    assert not any(isinstance(event, ErrorEvent) for event in events)
    assert len(set(receipts)) == 1
    assert len(receipts) == (8 if changing else 6)
    assert bool(provider.requests[-1]["tools"]) is changing
    images = {
        block.data
        for request in provider.requests
        for message in request["messages"]
        if isinstance(message.content, list)
        for block in message.content
        if isinstance(block, ContentBlockImage)
    }
    assert len(images) == (8 if changing else 1)


@pytest.mark.parametrize("honors_stop", [False, True])
@pytest.mark.parametrize("batched", [False, True])
async def test_repeated_failures_have_a_bound_and_a_final_response(honors_stop, batched):
    repetitions = [("probe", {"target": "offline"})] * 12
    provider = ScriptedProvider(
        [repetitions] if batched else [[call] for call in repetitions], honors_stop=honors_stop,
    )
    executed = []

    async def handler(call):
        executed.append(call)
        return failure(call, error="unavailable", attempt=len(executed))

    events = [event async for event in make_agent(provider, handler).run_turn("Provide code.")]
    assert len(executed) == 3
    assert len(provider.requests) <= 4
    assert provider.requests[-1]["tools"] is None
    assert provider.fallbacks == 0
    assert any(isinstance(event, DoneEvent) for event in events)
    if honors_stop or batched:
        assert "const twice" in next(event.text for event in events if isinstance(event, DoneEvent))
    else:
        assert any(
            isinstance(event, ErrorEvent) and event.code == "tool_failure_loop_exhausted"
            for event in events
        )


async def test_runtime_failure_variants_share_recovery_bound():
    provider = ScriptedProvider([
        [("exec_command", {"command": "node --version"})],
        [("exec_command", {"command": "npm --version"})],
        [("exec_command", {"command": "npx tsc --version"})],
    ])
    executed = []

    async def handler(call):
        executed.append(call)
        return failure(call, code="RUNTIME_UNAVAILABLE", componentId="node", retryable=False)

    events = [event async for event in make_agent(provider, handler).run_turn("Provide code.")]
    assert len(executed) == 2
    assert provider.requests[-1]["tools"] is None
    assert any(isinstance(event, DoneEvent) and "const twice" in event.text for event in events)


async def test_nonretryable_exact_call_is_not_dispatched_twice():
    provider = ScriptedProvider([[('probe', {"target": "offline"})]] * 12)
    executed = []

    async def handler(call):
        executed.append(call)
        return failure(call, code="MISSING_DEPENDENCY", retryable=False)

    events = [event async for event in make_agent(provider, handler).run_turn("Provide code.")]
    assert len(executed) == 1
    assert len(provider.requests) == 3
    assert any(isinstance(event, DoneEvent) for event in events)


async def test_different_calls_and_successful_repair_remain_available():
    sequence = [
        ("probe", {"target": "a"}), ("repair", {"target": "a"}),
        ("probe", {"target": "a"}), ("probe", {"target": "b"}),
        ("repair", {"target": "b"}), ("probe", {"target": "b"}),
    ]
    provider = ScriptedProvider([[call] for call in sequence])
    executed = []
    repaired = set()

    async def handler(call: ToolCall):
        executed.append((call.tool_name, call.arguments))
        target = call.arguments["target"]
        if call.tool_name == "repair":
            repaired.add(target)
        if target not in repaired:
            return failure(call, error="missing")
        return ToolResult(call.tool_use_id, call.tool_name, "ready")

    events = [event async for event in make_agent(provider, handler).run_turn("Repair both.")]
    assert executed == sequence
    assert not any(isinstance(event, ErrorEvent) for event in events)
