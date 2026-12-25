"""TrustedRouter's public listing: live catalog parsing and the model picker.

Rows are trimmed copies of ``https://api.trustedrouter.com/v1/models``.
Everything is offline: HTTP goes through ``httpx.MockTransport``.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from opensquilla.onboarding.probe import discover_selectable_provider_models
from opensquilla.provider.live_catalog import warm_live_provider_catalogs
from opensquilla.provider.model_catalog import ModelCatalog
from opensquilla.provider.trustedrouter_catalog import parse_trustedrouter_models

_LISTING: dict[str, Any] = {
    "object": "list",
    "data": [
        {
            "id": "trustedrouter/auto",
            "name": "TrustedRouter Auto",
            "context_length": 1048576,
            "architecture": {
                "input_modalities": ["text", "image"],
                "output_modalities": ["text"],
            },
            "pricing": {
                "prompt": "0.000000026375",
                "completion": "0.00000007385",
                "prompt_max": "0.000003165",
                "completion_max": "0.000015825",
            },
            "top_provider": {"context_length": 1048576, "max_completion_tokens": None},
            "supported_parameters": ["tools", "tool_choice", "max_tokens"],
            "trustedrouter": {"supports_chat": True},
        },
        {
            "id": "anthropic/claude-sonnet-5.5",
            "name": "Anthropic: Claude Sonnet 5.5",
            "context_length": 1000000,
            "architecture": {
                "input_modalities": ["text", "image"],
                "output_modalities": ["text"],
            },
            "pricing": {
                "prompt": "0.00000211",
                "completion": "0.00001055",
                "input_cache_read": "0.0000001055",
            },
            "top_provider": {"context_length": 1000000, "max_completion_tokens": 128000},
            "supported_parameters": ["tools", "tool_choice", "max_tokens", "reasoning"],
            "trustedrouter": {"supports_chat": True},
        },
        {
            "id": "synthetic/embedding",
            "name": "Synthetic embedding",
            "context_length": 8192,
            "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
            "trustedrouter": {"supports_chat": False},
        },
        {
            "id": "synthetic/image",
            "name": "Synthetic image",
            "context_length": 8192,
            "architecture": {"input_modalities": ["text"], "output_modalities": ["image"]},
            "trustedrouter": {"supports_chat": True},
        },
    ],
}

_CHAT_IDS = ["trustedrouter/auto", "anthropic/claude-sonnet-5.5"]


def _serve_listing(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=_LISTING)

    real_async_client = httpx.AsyncClient

    def patched(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", patched)
    return requests


def test_parse_maps_published_fields_and_keeps_only_chat_rows() -> None:
    entries = parse_trustedrouter_models(_LISTING)

    assert list(entries) == _CHAT_IDS
    fields = entries["anthropic/claude-sonnet-5.5"]
    assert fields["context_window"] == 1_000_000
    assert fields["max_output_tokens"] == 128_000
    assert fields["display_name"] == "Anthropic: Claude Sonnet 5.5"
    assert fields["supports_tools"] is True
    assert fields["supports_vision"] is True
    assert fields["input_cost_per_mtok"] == pytest.approx(2.11)
    assert fields["output_cost_per_mtok"] == pytest.approx(10.55)
    assert fields["cache_read_cost_per_mtok"] == pytest.approx(0.1055)
    assert "supports_reasoning" not in fields
    assert "reasoning_format" not in fields


def test_price_ranges_report_no_price() -> None:
    fields = parse_trustedrouter_models(_LISTING)["trustedrouter/auto"]

    assert fields["context_window"] == 1_048_576
    assert not any(name.endswith("_cost_per_mtok") for name in fields)


@pytest.mark.parametrize("payload", [{}, {"data": "junk"}, {"data": ["junk", {"name": "x"}]}])
def test_malformed_listing_yields_no_entries(payload: dict[str, Any]) -> None:
    assert parse_trustedrouter_models(payload) == {}


@pytest.mark.asyncio
async def test_warm_feeds_the_scoped_live_layer(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = _serve_listing(monkeypatch)
    catalog = ModelCatalog()

    counts = await warm_live_provider_catalogs(catalog, ["trustedrouter"])

    assert counts == {"trustedrouter": 2}
    assert [str(request.url) for request in requests] == [
        "https://api.trustedrouter.com/v1/models"
    ]
    assert "authorization" not in requests[0].headers
    assert catalog.resolve_context_window("anthropic/claude-sonnet-5.5", "trustedrouter") == (
        1_000_000
    )


@pytest.mark.asyncio
async def test_picker_lists_every_chat_model(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = _serve_listing(monkeypatch)

    result = await discover_selectable_provider_models(
        provider_id="trustedrouter", api_key="test-key"
    )

    assert result.ok
    assert result.source == "live"
    assert [model["id"] for model in result.models] == _CHAT_IDS
    assert [str(request.url) for request in requests] == [
        "https://api.trustedrouter.com/v1/models"
    ]
