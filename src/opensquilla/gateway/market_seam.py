"""Gateway-owned seam for the market RPC implementation provider.

The gateway package owns the ``market.*`` RPC registration surface
(:mod:`opensquilla.gateway.rpc_market`) but must not import the market
implementation package: the architecture import contract keeps
``gateway -> market`` out of the approved edge set.  Composition roots (the
CLI ``gateway run`` command and the test conftest) inject the implementation
module :mod:`opensquilla.market.gateway_rpc` through this slot after boot; the
registered handlers delegate to it at call time.  This module deliberately
contains no market import.
"""

from __future__ import annotations

from typing import Any

_market_rpc_provider: Any = None


def set_market_rpc_provider(provider: Any) -> None:
    """Install the market RPC implementation provider (composition roots only)."""

    global _market_rpc_provider
    _market_rpc_provider = provider


def get_market_rpc_provider() -> Any:
    """Return the injected provider, or ``None`` when no composition root wired it."""

    return _market_rpc_provider
