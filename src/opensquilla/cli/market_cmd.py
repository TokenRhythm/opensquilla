"""SPEC-006 write-path surfaces: ``sq market install / install-skillhub /
uninstall / outdated``.

These commands are thin adapters over :class:`opensquilla.market.transaction.M
arketInstallService` (SPEC-004 §3): the service owns the cite protocol, the
risk gate, the lockfile annotation and the audit line -- the CLI owns only
argument parsing and the SPEC-006 §3 exit-code mapping.

Exit codes (SPEC-006 §3):

* ``0`` -- success (including "already current").
* ``1`` -- usage error (bad arguments).
* ``2`` -- runtime error (source failure, digest mismatch, transaction error).
* ``3`` -- the SPEC-005 §3 risk gate refused the install; re-run the same
  command with ``--confirm-risk`` (aligns with the hub
  ``accepted_risk_override`` semantics).

Results print ``{"ok": bool, "data": {...}}`` JSON with ``--json`` and a
compact human summary otherwise.  Every operation appends exactly one market
audit line inside the service layer (SPEC-005 §2) -- the CLI never writes the
audit channel itself, and it never touches the managed skills directory or
the lockfile directly (SPEC-004 §1).
"""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
from collections.abc import Coroutine
from typing import Any

import typer

from opensquilla.market import read_surface
from opensquilla.market.transaction import (
    MarketInstallService,
    MarketOperationResult,
    build_market_install_service,
)

market_app = typer.Typer(
    name="market",
    help="Discover and install community skills and plugins (SPEC-004/006).",
    no_args_is_help=True,
)

_EXIT_USAGE = 1
_EXIT_RUNTIME = 2
_EXIT_NEEDS_CONFIRM = 3


def _emit(payload: dict[str, Any], as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    data = payload.get("data") or {}
    if payload.get("ok"):
        for item in data.get("data") or []:
            typer.echo(
                "outdated: {listingId} ({kind}) {installedVersion} -> "
                "{indexVersion} [{reason}]".format(**item)
            )
        message = str(data.get("message") or "")
        if message:
            typer.secho(f"✔ {message}", fg=typer.colors.GREEN)
    else:
        for item in data.get("diagnostics") or []:
            typer.secho(
                f"✖ [{item.get('phase')}/{item.get('code')}] {item.get('message')}",
                fg=typer.colors.RED,
                err=True,
            )
        if data.get("needsConfirmation"):
            # SPEC-006 §3: exit 3 means "re-run with --confirm-risk" — say so.
            typer.secho(
                "Re-run with --confirm-risk to acknowledge the listing risk.",
                fg=typer.colors.YELLOW,
                err=True,
            )


def _envelope(result: MarketOperationResult) -> dict[str, Any]:
    return {"ok": result.success, "data": result.to_dict()}


def _build_service(**kwargs: Any) -> MarketInstallService:
    """Default service factory with one documented demo seam.

    ``OPENSQUILLA_MARKET_E2E`` (specs/examples/market-e2e.ps1, SPEC-006 §4)
    points at a generated fixture directory carrying ``e2e_market.py`` with
    a ``e2e_build_service()`` entry: it wires an offline stub router so the
    whole command chain runs without network or a real home.  Never set in
    production or CI except the e2e demo; a malformed hook fails loudly —
    only when the variable is unset or the file is missing does the default
    build run unchanged.
    """

    hook_dir = os.environ.get("OPENSQUILLA_MARKET_E2E", "").strip()
    if hook_dir:
        hook = pathlib.Path(hook_dir) / "e2e_market.py"
        if hook.is_file():
            import importlib.util

            spec = importlib.util.spec_from_file_location("opensquilla_market_e2e", hook)
            if spec is None or spec.loader is None:  # pragma: no cover - defensive
                raise RuntimeError(f"e2e hook {hook} is not importable")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            built = module.e2e_build_service(**kwargs)
            if not isinstance(built, MarketInstallService):
                raise TypeError(
                    "e2e hook must return a MarketInstallService, "
                    f"got {type(built).__name__}"
                )
            return built
    return build_market_install_service(**kwargs)


def _exit_code(result: MarketOperationResult) -> int:
    if result.success:
        return 0
    return _EXIT_NEEDS_CONFIRM if result.needs_confirmation else _EXIT_RUNTIME


def _run(coro: Coroutine[Any, Any, Any]) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    # Sync Typer callback invoked while a loop is already running (embedded
    # harness): hand the coroutine to a throwaway loop on a worker thread.
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


@market_app.command("install")
def market_install(
    listing_id: str = typer.Argument(..., help="Listing id from the market index."),
    confirm_risk: bool = typer.Option(
        False,
        "--confirm-risk",
        help=(
            "Acknowledge the SPEC-005 risk gate (non-public visibility, high "
            "risk level, or a download-required install). Mirrors the hub "
            "accepted_risk_override semantics."
        ),
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """Install one listing through the SPEC-004 cite protocol."""

    result = _run(
        _build_service(actor="cli", offline=True).install(
            listing_id, confirm_risk=confirm_risk
        )
    )
    _emit(_envelope(result), as_json)
    raise typer.Exit(_exit_code(result))


@market_app.command("install-skillhub")
def market_install_skillhub(
    slug: str = typer.Argument(
        ...,
        help=(
            "SkillHub skill slug from https://skillhub.cn/skills/<slug>. "
            "SkillHub catalogue rows are metadata-only cards, so they install "
            "only through this explicit official-market command."
        ),
    ),
    confirm_risk: bool = typer.Option(
        False,
        "--confirm-risk",
        help=(
            "Acknowledge the download-and-install risk (T3) for this third-party "
            "package. Mirrors the hub accepted_risk_override semantics."
        ),
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """Install one SkillHub skill by slug (official version + digest, audited)."""

    result = _run(
        _build_service(actor="cli", offline=True).install_skillhub(
            slug, confirm_risk=confirm_risk
        )
    )
    if not as_json:
        # License boundary: the SkillHub API exposes no license field, so the
        # market layer cannot vouch for the package's terms of use.
        typer.secho(
            "NOTE: this package's license is the LICENSE shipped inside the "
            "package or published on SkillHub; OpenSquilla does not relicense it.",
            fg=typer.colors.YELLOW,
            err=True,
        )
    _emit(_envelope(result), as_json)
    raise typer.Exit(_exit_code(result))


@market_app.command("uninstall")
def market_uninstall(
    listing_id: str = typer.Argument("", help="Listing id to remove."),
    install_id: str = typer.Option(
        "", "--install-id", help="Exact install identity (overrides listing match)."
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """Remove a market install (hub transaction path, audited)."""

    if not listing_id and not install_id:
        typer.secho(
            "Provide a listing id or --install-id.", fg=typer.colors.RED, err=True
        )
        raise typer.Exit(_EXIT_USAGE)
    result = _run(
        _build_service(actor="cli", offline=True).uninstall(
            listing_id, install_id=install_id
        )
    )
    _emit(_envelope(result), as_json)
    raise typer.Exit(_exit_code(result))


@market_app.command("outdated")
def market_outdated(
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """List market installs whose pinned artifact changed upstream (ADR 0006)."""

    result = _run(_build_service(actor="cli").outdated())
    _emit(_envelope(result), as_json)
    raise typer.Exit(_exit_code(result))


# ---------------------------------------------------------------------------
# SPEC-006 read-only surfaces (t14): index build / search / info / sources.
# Thin adapters over opensquilla.market.read_surface -- the module owns the
# catalog reader and the build pipeline; the CLI owns parsing + exit codes.
# ---------------------------------------------------------------------------

index_app = typer.Typer(
    name="index",
    help="Build and inspect the local market index (SPEC-006 §1).",
    no_args_is_help=True,
)
market_app.add_typer(index_app, name="index")


def _emit_read(result: Any, as_json: bool) -> None:
    """Print one :class:`read_surface.ReadOperationResult` (SPEC-006 §3)."""

    envelope = {"ok": result.success, "data": result.to_dict()}
    if as_json:
        typer.echo(json.dumps(envelope, ensure_ascii=False, indent=2))
        return
    if result.success:
        for row in result.data:
            if result.operation == "search":
                typer.echo("{id}  {kind:<7} {name}  [{adapter}]".format(**row))
            elif result.operation == "sources":
                state = "ok" if row.get("available") else "unavailable"
                typer.echo(
                    "{adapter:<8} {id}  [{state}]  {detail}".format(
                        state=state, **row
                    )
                )
        if result.item is not None and result.operation in ("info", "index.build"):
            for line in json.dumps(
                result.item, ensure_ascii=False, indent=2
            ).splitlines():
                typer.echo(line)
        if result.operation == "info" and result.data:
            extra = result.data[0]
            typer.echo(f"installable: {extra.get('installable')}")
            typer.echo(
                "risk markers: "
                + (", ".join(extra.get("riskMarkers") or []) or "none")
            )
            resolution = extra.get("sourceResolution") or {}
            typer.echo("resolves via: {source} {identifier}".format(**resolution))
        if result.message:
            typer.secho(f"OK {result.message}", fg=typer.colors.GREEN)
        # SPEC-006 §3: partial runs must say so in the human output (T6).
        if result.partial:
            typer.secho(
                f"PARTIAL build: {result.message}", fg=typer.colors.YELLOW, err=True
            )
    else:
        for item in [entry.to_dict() for entry in result.diagnostics]:
            typer.secho(
                f"ERR [{item.get('phase')}/{item.get('code')}] {item.get('message')}",
                fg=typer.colors.RED,
                err=True,
            )
        if result.message:
            typer.secho(f"ERR {result.message}", fg=typer.colors.RED, err=True)


@index_app.command("build")
def market_index_build(
    source: list[str] = typer.Option(
        [],
        "--source",
        help=(
            "Local corpus root to index (ADR 0004: the only entry point for a "
            "local root; repeatable)."
        ),
    ),
    add_tap: list[str] = typer.Option(
        [],
        "--add-tap",
        help="Register a tap owner/repo in <home>/market/sources.json (repeatable).",
    ),
    add_agency: list[str] = typer.Option(
        [],
        "--add-agency",
        help=(
            "Register an agency-agents repository owner/repo[@ref] in "
            "<home>/market/sources.json; the ref (default branch when omitted) "
            "is pinned to a 40-hex commit (repeatable)."
        ),
    ),
    agency_granularity: str = typer.Option(
        "file",
        "--agency-granularity",
        help="Granularity for every --add-agency entry: file (default) or repo.",
    ),
    add_skill_pack: list[str] = typer.Option(
        [],
        "--add-skill-pack",
        help=(
            "Register a local zip skill-pack root NAME=PATH in "
            "<home>/market/sources.json (repeatable)."
        ),
    ),
    out: str = typer.Option(
        "", "--out", help="Output directory (defaults to <home>/market/index)."
    ),
    no_skillhub: bool = typer.Option(
        False,
        "--no-skillhub",
        help=(
            "Skip the SkillHub official market source (enabled by default as the "
            "priority source, bounded to 100 listings per official category)."
        ),
    ),
    full: bool = typer.Option(
        False,
        "--full",
        help="Reserved for the incremental rule (SPEC-001 §5); v1 always builds full.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """Build catalog.json from the configured sources (SPEC-006 §1).

    The builder is inline-only: it always writes ``listings_inline`` and leaves
    ``shards`` empty (shards are reserved for forward compatibility, see
    ``contracts.Catalog``; SPEC-000 §2.3).
    """

    from opensquilla.market import read_surface
    from opensquilla.market.sources import GitHubTransport

    for tap in add_tap:
        try:
            read_surface.register_tap(tap)
        except ValueError as exc:
            typer.secho(f"ERR --add-tap: {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(_EXIT_USAGE) from exc
    for entry in add_agency:
        try:
            read_surface.register_agency(entry, granularity=agency_granularity)
        except ValueError as exc:
            typer.secho(f"ERR --add-agency: {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(_EXIT_USAGE) from exc
    for spec in add_skill_pack:
        name, separator, pack_root = spec.partition("=")
        if not separator or not pack_root:
            typer.secho(
                f"ERR --add-skill-pack: expected NAME=PATH, got {spec!r}",
                fg=typer.colors.RED,
                err=True,
            )
            raise typer.Exit(_EXIT_USAGE)
        try:
            read_surface.register_skill_pack(name, pack_root)
        except ValueError as exc:
            typer.secho(f"ERR --add-skill-pack: {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(_EXIT_USAGE) from exc
    # Phase B: the CLI is the surface that injects the real GitHub HTTPS
    # transport (SPEC-002 §4).  Nothing is fetched unless a registered source
    # actually needs it, so an unmodified registry still builds the phase-A
    # bundled+local catalog offline.
    transport = GitHubTransport.with_default_https()
    from opensquilla.market.sources.skillhub_http import default_https_get

    result = read_surface.build_index(
        source_roots=source,
        add_taps=add_tap,
        out_dir=None if not out else pathlib.Path(out),
        tap_fetcher=transport.fetch_tree,
        agency_blob_fetcher=transport.fetch_blob,
        include_skillhub=not no_skillhub,
        skillhub_http_get=default_https_get,
    )
    _emit_read(result, as_json)
    raise typer.Exit(0 if result.success else _EXIT_RUNTIME)


@market_app.command("search")
def market_search(
    query: str = typer.Argument("", help="Substring over name / tags / summary."),
    kind: str = typer.Option(
        "", "--kind", help="Restrict to one listing kind (skill|plugin|expert|team)."
    ),
    limit: int = typer.Option(
        read_surface.SEARCH_LIMIT_DEFAULT, "--limit", help="Result cap (SPEC-005 T7)."
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """Search the built market index (SPEC-006 §1: stable order, limit + total)."""

    from opensquilla.market import read_surface

    result = read_surface.search_listings(query, kind=kind, limit=limit)
    _emit_read(result, as_json)
    raise typer.Exit(0 if result.success else _EXIT_RUNTIME)


@market_app.command("info")
def market_info(
    listing_id: str = typer.Argument(..., help="Listing id from the market index."),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """Show one listing: raw entry + risk markers + source resolution preview."""

    from opensquilla.market import read_surface

    result = read_surface.info_listing(listing_id)
    _emit_read(result, as_json)
    raise typer.Exit(0 if result.success else _EXIT_RUNTIME)


@market_app.command("add-linkee")
def market_add_linkee(
    ref: str = typer.Argument(
        ...,
        help=(
            "One Linkee capability UUID or https://linkee.ac.cn detail URL "
            "(single explicit entry only; bulk crawling is not supported)."
        ),
    ),
    locale: str = typer.Option(
        "zh-CN", "--locale", help="Locale sent with the one detail request."
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """Fetch one Linkee capability detail once and store its offline snapshot.

    The snapshot lands in ``<home>/market/sources.json`` (``linkee`` table);
    every later ``sq market index build`` reads it offline and emits a
    metadata-only, non-installable skill listing.  To honour the user
    agreement's ban on bulk crawling, this integration only performs an
    explicit single-detail request (never bulk enumeration); package bodies
    are not downloaded automatically and must be obtained from the source
    site under its accompanying license.  The command therefore accepts only
    one UUID or detail URL.
    """

    from opensquilla.market import read_surface

    try:
        path = read_surface.register_linkee(ref, locale=locale)
    except ValueError as exc:
        typer.secho(f"ERR --add-linkee: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(_EXIT_USAGE) from exc
    payload = {"ok": True, "path": str(path), "ref": ref, "locale": locale}
    notice = (
        "NOTE: metadata-only snapshot; not installable. Obtain the package from "
        "the Linkee source site under its accompanying license."
    )
    if as_json:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        # stdout stays pure JSON for scripts; the human notice goes to stderr.
        typer.secho(notice, fg=typer.colors.YELLOW, err=True)
    else:
        typer.secho(
            f"OK registered Linkee snapshot in {path}", fg=typer.colors.GREEN
        )
        typer.echo(notice)
    raise typer.Exit(0)


@market_app.command("remove-linkee")
def market_remove_linkee(
    ref: str = typer.Argument(
        ..., help="Registered Linkee capability UUID (or its detail URL)."
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """Atomically remove one registered Linkee snapshot from sources.json."""

    from opensquilla.market import read_surface

    try:
        path = read_surface.remove_linkee(ref)
    except ValueError as exc:
        typer.secho(f"ERR --remove-linkee: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(_EXIT_USAGE) from exc
    payload = {"ok": True, "path": str(path), "ref": ref}
    if as_json:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        typer.secho(f"OK removed Linkee snapshot from {path}", fg=typer.colors.GREEN)
    raise typer.Exit(0)


@market_app.command("sources")
def market_sources(
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON."),
) -> None:
    """List registered sources (skillhub/tap/agency/skill-pack/linkee/local/bundled)
    and the last build time."""

    from opensquilla.market import read_surface

    result = read_surface.sources_report()
    _emit_read(result, as_json)
    raise typer.Exit(0 if result.success else _EXIT_RUNTIME)
