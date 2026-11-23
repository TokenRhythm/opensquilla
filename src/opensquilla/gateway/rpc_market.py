"""SPEC-006 §2: the ``market.*`` Gateway RPC namespace (write path).

Registered through the public decorator surface exactly like every other
method module (``@_d.method(name, scope=...)``), classified in
``gateway/scopes.py`` (7 entries, mirroring ``skills.install`` = admin), and
imported from ``gateway/rpc/__init__.py`` so ``validate_classification``
audits the names at boot.  No HTTP endpoints (SPEC-006 §2).

Handlers reuse the request's shared ``ctx.skill_management_service`` when the
gateway injected one -- SPEC-004 §1: one hub service, one mutation lock, one
journal -- and always route through the same
:class:`opensquilla.market.transaction.MarketInstallService` the CLI uses, so
the cite protocol, risk gate, annotation and audit line behave identically on
both surfaces.  ``market.install`` additionally wires the built-in tool names
from ``ctx.tool_registry`` into the SPEC-005 T8 conflict check.

Envelope: every response is ``{"ok": bool, "data": {...}}`` (SPEC-006 §3);
refusals are *results*, not RPC errors, so the client can map
``needsConfirmation`` onto exit code 3.
"""

from __future__ import annotations

import pathlib
from typing import Any

from opensquilla.gateway.rpc import RpcContext, get_dispatcher
from opensquilla.market import read_surface
from opensquilla.market.transaction import (
    MarketOperationResult,
    MarketInstallService,
    build_market_install_service,
)

_d = get_dispatcher()


def _params(params: Any) -> dict[str, Any]:
    return dict(params) if isinstance(params, dict) else {}


def _service(ctx: RpcContext, *, write: bool) -> MarketInstallService:
    # Test/embedded seam: a fully built market service may be injected on the
    # context; production never sets it and falls through to the shared hub
    # service below.
    injected = getattr(ctx, "market_install_service", None)
    shared = getattr(ctx, "skill_management_service", None)
    if isinstance(injected, MarketInstallService):
        service = injected
    elif isinstance(shared, MarketInstallService):  # compatibility: some call
        service = shared  # sites hand the market service in directly
    else:
        registry = getattr(ctx, "tool_registry", None)
        builtin_names = None
        if registry is not None:
            try:
                builtin_names = [
                    str(item.spec.name)
                    for item in registry.all_tools()
                    if getattr(item, "spec", None) is not None
                ]
            except Exception:  # pragma: no cover - defensive: keep the gate usable
                builtin_names = None

        def _builtins() -> list[str]:
            return list(builtin_names or [])

        service = build_market_install_service(builtin_names=_builtins, actor="gateway")
        if write and shared is not None:
            service = MarketInstallService(
                management=shared,
                router=getattr(shared, "_router", None),
                catalog_path=service.catalog_path,
                builtin_names=_builtins,
                actor=getattr(getattr(ctx, "principal", None), "role", "gateway"),
            )
    # SPEC-008: persona kinds (expert/team) activate agents through the wired
    # in-process AgentRegistry; attach it (and the per-context home seam) on
    # every path so injected/shared services behave like the built one.
    if service.agent_registry is None:
        agent_registry = getattr(ctx, "agent_registry", None)
        if agent_registry is not None:
            service.agent_registry = agent_registry
    home = _home_for(ctx)
    if home is not None and service.market_home_override is None:
        service.market_home_override = pathlib.Path(str(home)) / "market"
    return service


def _envelope(result: MarketOperationResult) -> dict[str, Any]:
    return {"ok": result.success, "data": result.to_dict()}


def _read_envelope(result: read_surface.ReadOperationResult) -> dict[str, Any]:
    return {"ok": result.success, "data": result.to_dict()}


def _home_for(ctx: RpcContext) -> Any:
    """Per-context home seam (tests / embedded); None ⇒ the env-resolved home."""

    return getattr(ctx, "market_home", None)


def _registry_for_ctx(ctx: RpcContext) -> dict[str, Any]:
    home = _home_for(ctx)
    path = (
        pathlib.Path(str(home)) / "market" / "sources.json"
        if home is not None
        else read_surface.market_sources_path()
    )
    return read_surface._read_sources_file(path)


@_d.method("market.install", scope="operator.admin")
async def market_install(params: Any, ctx: RpcContext) -> dict[str, Any]:
    """Install one listing through the SPEC-004 cite protocol."""

    body = _params(params)
    listing_id = str(body.get("listingId") or body.get("id") or "")
    if not listing_id:
        raise ValueError("market.install requires params.listingId")
    result = await _service(ctx, write=True).install(
        listing_id, confirm_risk=bool(body.get("confirmRisk"))
    )
    return _envelope(result)


@_d.method("market.uninstall", scope="operator.admin")
async def market_uninstall(params: Any, ctx: RpcContext) -> dict[str, Any]:
    """Remove a market install (hub transaction path, audited)."""

    body = _params(params)
    listing_id = str(body.get("listingId") or body.get("id") or "")
    install_id = str(body.get("installId") or "")
    if not listing_id and not install_id:
        raise ValueError("market.uninstall requires listingId or installId")
    result = await _service(ctx, write=True).uninstall(listing_id, install_id=install_id)
    # Uninstall symmetry (SPEC-004 §1.1): the lock entry and mirror dir are
    # already gone, so the next boot will not remount; drop the tools from
    # THIS process' registry too so the current session stops serving them.
    registry = getattr(ctx, "tool_registry", None)
    # F-A (t8): unmount with the listing id the transaction RESOLVED (the
    # request may carry the hub storage key), so mirror removal and the
    # loader's mount ledger -- keyed by the listing id -- stay in sync.
    resolved = str(getattr(result, "listing_id", "") or "") or listing_id
    # SPEC-008 §7: persona kinds have no plugin mount — agent deletion already
    # happened in the activation path; only plugin installs unmount tools.
    if (
        result.success
        and registry is not None
        and resolved
        and result.kind not in ("expert", "team")
    ):
        from opensquilla.market.loader import unmount_plugin

        unmount_plugin(registry, resolved)
    return _envelope(result)


@_d.method("market.outdated", scope="operator.read")
async def market_outdated(params: Any, ctx: RpcContext) -> dict[str, Any]:
    """Market installs whose pinned artifact changed upstream (ADR 0006)."""

    result = await _service(ctx, write=False).outdated()
    return _envelope(result)


@_d.method("market.index.build", scope="operator.admin")
async def market_index_build(params: Any, ctx: RpcContext) -> dict[str, Any]:
    """Rebuild the market index (SPEC-006 §1, real builder — t14).

    Delegates to :func:`opensquilla.market.read_surface.build_index`, which
    drives the SPEC-002/007 source adapters (bundled / registered local /
    taps) and writes ``catalog.json`` atomically (SPEC-001 I5).  The bundled
    source only joins when ``includeBundled`` is requested — a bare request
    with no ``sources`` / ``addTaps`` / registered entry stays a refusal
    (nothing is wired to build from) and leaves the previous snapshot
    untouched.  Test/embedded seam (mirrors ``market_install_service``):
    ``ctx.market_tap_fetcher`` or ``ctx.market_registry`` inject the tap
    transport / registry mapping.
    """

    body = _params(params)
    registry = getattr(ctx, "market_registry", None)
    fetcher = getattr(ctx, "market_tap_fetcher", None)
    sources = [str(item) for item in (body.get("sources") or [])]
    add_taps = [str(item) for item in (body.get("addTaps") or body.get("add_taps") or [])]
    include_bundled = bool(body.get("includeBundled", False))
    if not sources and not add_taps and not include_bundled:
        if registry is None:
            registry = _registry_for_ctx(ctx)
        if not registry.get("local") and not registry.get("tap"):
            return {
                "ok": False,
                "data": {
                    "operation": "index.build",
                    "message": (
                        "Index building is not wired yet: no sources given "
                        "and none registered in <home>/market/sources.json."
                    ),
                },
            }
    home = _home_for(ctx)
    result = read_surface.build_index(
        source_roots=sources,
        add_taps=add_taps,
        out_dir=(
            pathlib.Path(str(body["outDir"]))
            if body.get("outDir")
            else (read_surface.catalog_path_for(home).parent if home is not None else None)
        ),
        include_bundled=include_bundled,
        tap_fetcher=fetcher,
        registry=registry,
        catalog_id=str(body.get("catalogId") or "local-market"),
        generated_at=str(body.get("generatedAt") or ""),
    )
    return _read_envelope(result)


# ---------------------------------------------------------------------------
# SPEC-006 §2 read-only methods (t14): search / info / sources.
# ---------------------------------------------------------------------------


@_d.method("market.search", scope="operator.read")
async def market_search(params: Any, ctx: RpcContext) -> dict[str, Any]:
    """Substring search over the built index (SPEC-006 §1; SPEC-005 T7 cap).

    ``category`` is additive: when supplied, rows are filtered by
    ``extra.category`` inside the read surface, before the ``limit`` cut.
    """

    body = _params(params)
    result = read_surface.search_listings(
        str(body.get("query") or body.get("q") or ""),
        kind=str(body.get("kind") or ""),
        category=str(body.get("category") or ""),
        limit=int(body.get("limit", read_surface.SEARCH_LIMIT_DEFAULT)),
        catalog_path=read_surface.catalog_path_for(_home_for(ctx)),
    )
    return _read_envelope(result)


@_d.method("market.info", scope="operator.read")
async def market_info(params: Any, ctx: RpcContext) -> dict[str, Any]:
    """One listing: raw entry + risk markers + source resolution preview."""

    body = _params(params)
    listing_id = str(body.get("listingId") or body.get("id") or "")
    if not listing_id:
        raise ValueError("market.info requires params.listingId")
    result = read_surface.info_listing(
        listing_id, catalog_path=read_surface.catalog_path_for(_home_for(ctx))
    )
    return _read_envelope(result)


@_d.method("market.sources", scope="operator.read")
async def market_sources(params: Any, ctx: RpcContext) -> dict[str, Any]:
    """Registered sources (tap/local/bundled) + the last build stamp."""

    home = _home_for(ctx)
    registry = None
    if home is not None:
        registry = _registry_for_ctx(ctx)
    result = read_surface.sources_report(
        catalog_path=read_surface.catalog_path_for(home), registry=registry
    )
    return _read_envelope(result)
