"""Opt-in model selection using synthetic credentials and an offline HTTP transport."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from opensquilla.gateway.config import GatewayConfig
from opensquilla.gateway.llm_runtime import resolve_llm_credential, resolve_llm_runtime_config
from opensquilla.onboarding.probe import discover_provider_models
from opensquilla.onboarding.provider_specs import get_provider_setup_spec
from opensquilla.provider.selector import (
    ModelSelector,
    ProviderConfig,
    ProviderNotConfiguredError,
    SelectorConfig,
    build_provider,
)
from opensquilla.provider.types import ChatConfig, Message


def test_xindu_is_experimental_and_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XINDU_API_KEY", "fixture-xindu")
    assert GatewayConfig().llm.provider == "tokenrhythm"
    setup = get_provider_setup_spec("xindu")
    assert setup.verification == "experimental"
    assert setup.label == "Xindu (experimental)"
    assert setup.requires_api_key
    assert setup.env_key == "XINDU_API_KEY"
    assert setup.default_base_url == "https://xindu.xyz/v1"
    assert setup.default_direct_model == "gpt-6.3-astra"
    runtime = resolve_llm_runtime_config(GatewayConfig(llm={"provider": "xindu"}))
    assert runtime.api_key == "fixture-xindu"
    assert runtime.base_url == setup.default_base_url
    assert runtime.model == setup.default_direct_model


async def test_xindu_does_not_inherit_another_key(monkeypatch: pytest.MonkeyPatch) -> None:
    async def unexpected_request(*args: Any, **kwargs: Any) -> None:
        pytest.fail("No provider request is allowed without a dedicated key")

    monkeypatch.setattr(httpx.AsyncClient, "send", unexpected_request)
    monkeypatch.delenv("XINDU_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-openai")
    monkeypatch.setenv("OPENSQUILLA_LLM_API_KEY", "fixture-unrelated")
    monkeypatch.setenv("OPENSQUILLA_LLM_API_KEY_ENV", "OPENAI_API_KEY")
    cfg = GatewayConfig(llm={"provider": "xindu"})
    direct = resolve_llm_credential(cfg)
    assert direct.env_name == "XINDU_API_KEY"
    assert not direct.api_key
    runtime = resolve_llm_runtime_config(cfg)
    assert not runtime.api_key
    primary = ProviderConfig("xindu", runtime.model, api_key=runtime.api_key)
    selector = ModelSelector(SelectorConfig(primary=primary))
    assert not selector.is_configured
    assert await selector.list_models() == []
    assert not (await discover_provider_models(provider_id="xindu")).ok
    for key in ("", "  "):
        with pytest.raises(ProviderNotConfiguredError):
            build_provider("xindu", "gpt-6.3-astra", api_key=key)


def test_xindu_respects_explicit_credential_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XINDU_API_KEY", "fixture-default")
    monkeypatch.setenv("MY_GATEWAY_KEY", "fixture-selected")
    monkeypatch.setenv("OPENSQUILLA_LLM_API_KEY", "fixture-unrelated")
    named = GatewayConfig(llm={"provider": "xindu", "api_key_env": "MY_GATEWAY_KEY"})
    assert resolve_llm_runtime_config(named).api_key == "fixture-selected"
    pasted = GatewayConfig(llm={"provider": "xindu", "api_key": "fixture-pasted"})
    assert resolve_llm_runtime_config(pasted).api_key == "fixture-pasted"


@pytest.mark.parametrize(
    "model,path",
    [
        ("gpt-6.3-astra", "responses"),
        ("claude-opus-5-6", "chat/completions"),
        ("gemini-4-argon", "chat/completions"),
    ],
)
async def test_xindu_transport(monkeypatch: pytest.MonkeyPatch, model: str, path: str) -> None:
    requests: list[httpx.Request] = []

    def serve(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": model}]}, request=request)
        return httpx.Response(400, json={"error": {"message": "fixture"}}, request=request)

    client = httpx.AsyncClient

    def offline_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        return client(*args, **kwargs, transport=httpx.MockTransport(serve))

    monkeypatch.setattr(httpx, "AsyncClient", offline_client)
    adapter = build_provider("xindu", model, api_key="fixture-xindu")
    models = await adapter.list_models()
    assert [(row.provider, row.model_id) for row in models] == [("xindu", model)]
    async for _ in adapter.chat([Message(role="user", content="fixture")], config=ChatConfig()):
        pass
    assert [str(request.url) for request in requests] == [
        "https://xindu.xyz/v1/models",
        f"https://xindu.xyz/v1/{path}",
    ]
    for request in requests:
        assert request.headers["Authorization"] == "Bearer fixture-xindu"
    body = json.loads(requests[-1].content)
    assert body["model"] == model
    assert ("input" if path == "responses" else "messages") in body
