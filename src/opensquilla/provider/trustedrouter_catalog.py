"""TrustedRouter's public ``/v1/models`` listing.

The listing is OpenRouter-shaped and needs no key. It mixes chat models with
image, embedding, speech and rerank products, and says which rows accept chat
completions in ``trustedrouter.supports_chat``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

_TOKENS_PER_MTOK = Decimal("1000000")

_PRICE_FIELDS = {
    "prompt": "input_cost_per_mtok",
    "completion": "output_cost_per_mtok",
    "input_cache_read": "cache_read_cost_per_mtok",
}


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def trustedrouter_chat_rows(rows: Iterable[Any]) -> list[Mapping[str, Any]]:
    """Keep the rows that can answer a chat completion with text."""
    kept: list[Mapping[str, Any]] = []
    for row in rows:
        if not isinstance(row, Mapping) or not row.get("id"):
            continue
        if _mapping(row.get("trustedrouter")).get("supports_chat") is False:
            continue
        outputs = _mapping(row.get("architecture")).get("output_modalities")
        if isinstance(outputs, list) and "text" not in outputs:
            continue
        kept.append(row)
    return kept


def _price_per_mtok(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        price = Decimal(str(value))
    except InvalidOperation:
        return None
    if not price.is_finite() or price < 0:
        return None
    return float(price * _TOKENS_PER_MTOK)


def _cost_fields(pricing: Mapping[str, Any]) -> dict[str, float]:
    # Rows that route to one of several models publish a price range
    # (``prompt``..``prompt_max``). The low end is not what a turn costs, so
    # those rows report no price.
    if "prompt_max" in pricing or "completion_max" in pricing:
        return {}
    costs: dict[str, float] = {}
    for source, target in _PRICE_FIELDS.items():
        cost = _price_per_mtok(pricing.get(source))
        if cost is not None:
            costs[target] = cost
    return costs


def parse_trustedrouter_models(payload: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Map a TrustedRouter ``/v1/models`` payload to catalog entry fields.

    Emitted per chat model: ``context_window``, ``max_output_tokens``,
    ``display_name``, ``supports_tools`` / ``supports_vision`` and USD costs.
    Reasoning fields stay owned by the corrections ladder, as for every other
    live listing.
    """
    data = payload.get("data")
    if not isinstance(data, list):
        return {}
    entries: dict[str, dict[str, Any]] = {}
    for row in trustedrouter_chat_rows(data):
        top_provider = _mapping(row.get("top_provider"))
        fields: dict[str, Any] = {}
        for target, value in (
            ("context_window", row.get("context_length")),
            ("max_output_tokens", top_provider.get("max_completion_tokens")),
        ):
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                fields[target] = value
        name = row.get("name")
        if isinstance(name, str) and name:
            fields["display_name"] = name
        parameters = row.get("supported_parameters")
        if isinstance(parameters, list):
            fields["supports_tools"] = "tools" in parameters
        inputs = _mapping(row.get("architecture")).get("input_modalities")
        if isinstance(inputs, list) and inputs:
            fields["supports_vision"] = "image" in inputs
        fields.update(_cost_fields(_mapping(row.get("pricing"))))
        entries[str(row["id"])] = fields
    return entries
