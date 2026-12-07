from __future__ import annotations

from types import SimpleNamespace

import pytest

from opensquilla.engine.pipeline import TurnContext
from opensquilla.engine.steps.resolve_model import resolve_model


@pytest.mark.asyncio
async def test_direct_model_survives_global_model_resolution() -> None:
    turn = TurnContext(
        message="hello",
        session_key="agent:main:webchat:direct",
        config=SimpleNamespace(llm=SimpleNamespace(model="glm-5.3-flash")),
        provider=None,
        model="Qwen4-35B-A3B-oQ4e-mtp",
        tool_defs=[],
        system_prompt="",
        metadata={"session_model_pinned": True},
    )

    await resolve_model(turn)

    assert turn.model == "Qwen4-35B-A3B-oQ4e-mtp"


@pytest.mark.asyncio
async def test_global_model_remains_default_for_unpinned_turn() -> None:
    turn = TurnContext(
        message="hello",
        session_key="agent:main:webchat:routed",
        config=SimpleNamespace(llm=SimpleNamespace(model="glm-5.3-flash")),
        provider=None,
        model="",
        tool_defs=[],
        system_prompt="",
    )

    await resolve_model(turn)

    assert turn.model == "glm-5.3-flash"
