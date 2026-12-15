"""SPEC-006 §2: the ``market.*`` Gateway RPC namespace (write path).

Registered through the public decorator surface exactly like every other
method module (``@_d.method(name, scope=...)``), classified in
``gateway/scopes.py`` (7 entries, mirroring ``skills.install`` = admin), and
imported from ``gateway/rpc/__init__.py`` so ``validate_classification``
audits the names at boot.  No HTTP endpoints (SPEC-006 §2).

The gateway owns this registration surface but not the market implementation:
the architecture import contract forbids ``gateway -> market``.  Handler bodies
are thin delegates to the implementation provider
(:mod:`opensquilla.market.gateway_rpc`) injected through
:mod:`opensquilla.gateway.market_seam` by the composition roots (CLI
``gateway run`` and the test conftest).  Envelope, risk gate,
``needsConfirmation`` and exit-code semantics are unchanged — they live in the
provider, which routes through the same
:class:`opensquilla.market.transaction.MarketInstallService` the CLI uses, so
the cite protocol, risk gate, annotation and audit line behave identically on
both surfaces.  ``market.install`` additionally wires the built-in tool names
from ``ctx.tool_registry`` into the SPEC-005 T8 conflict check.

Envelope: every response is ``{"ok": bool, "data": {...}}`` (SPEC-006 §3);
refusals are *results*, not RPC errors, so the client can map
``needsConfirmation`` onto exit code 3.
"""

from __future__ import annotations

from typing import Any, cast

from opensquilla.gateway.market_seam import get_market_rpc_provider
from opensquilla.gateway.rpc import RpcContext, RpcHandlerError, get_dispatcher

_d = get_dispatcher()


def _provider() -> Any:
    """Return the injected market implementation, or fail with a clear RPC error."""

    provider = get_market_rpc_provider()
    if provider is None:
        raise RpcHandlerError(
            "MARKET_RPC_UNAVAILABLE",
            "market RPC implementation is not wired; the composition root must "
            "inject opensquilla.market.gateway_rpc via set_market_rpc_provider.",
        )
    return provider


def _service(ctx: RpcContext, *, write: bool) -> Any:
    """Compatibility seam: build the market service through the injected provider.

    Kept as a module-level name because embedded/test callers import it
    directly; the factory logic itself lives in the provider.
    """

    return _provider().service(ctx, write=write)


@_d.method("market.install", scope="operator.admin")
async def market_install(params: Any, ctx: RpcContext) -> dict[str, Any]:
    """Install one listing through the SPEC-004 cite protocol."""

    return cast(dict[str, Any], await _provider().market_install(params, ctx))


@_d.method("market.uninstall", scope="operator.admin")
async def market_uninstall(params: Any, ctx: RpcContext) -> dict[str, Any]:
    """Remove a market install (hub transaction path, audited)."""

    return cast(dict[str, Any], await _provider().market_uninstall(params, ctx))


@_d.method("market.outdated", scope="operator.read")
async def market_outdated(params: Any, ctx: RpcContext) -> dict[str, Any]:
    """Market installs whose pinned artifact changed upstream (ADR 0006)."""

    return cast(dict[str, Any], await _provider().market_outdated(params, ctx))


@_d.method("market.index.build", scope="operator.admin")
async def market_index_build(params: Any, ctx: RpcContext) -> dict[str, Any]:
    """Rebuild the market index (SPEC-006 §1, real builder — t14)."""

    return cast(dict[str, Any], await _provider().market_index_build(params, ctx))


# ---------------------------------------------------------------------------
# SPEC-006 §2 read-only methods (t14): search / info / sources.
# ---------------------------------------------------------------------------


@_d.method("market.search", scope="operator.read")
async def market_search(params: Any, ctx: RpcContext) -> dict[str, Any]:
    """Substring search over the built index (SPEC-006 §1; SPEC-005 T7 cap)."""

    return cast(dict[str, Any], await _provider().market_search(params, ctx))


@_d.method("market.info", scope="operator.read")
async def market_info(params: Any, ctx: RpcContext) -> dict[str, Any]:
    """One listing: raw entry + risk markers + source resolution preview."""

    return cast(dict[str, Any], await _provider().market_info(params, ctx))


@_d.method("market.sources", scope="operator.read")
async def market_sources(params: Any, ctx: RpcContext) -> dict[str, Any]:
    """Registered sources (tap/local/bundled) + the last build stamp."""

    return cast(dict[str, Any], await _provider().market_sources(params, ctx))
