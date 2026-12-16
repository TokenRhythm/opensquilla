"""SPEC-006 §2/§3: the shape of the ``market.*`` write-path RPC surface.

Covers captain ruling for t17: envelope ``{ok,data}``, refusals are
*results* (never RPC errors), the risk gate maps to exit-code-3 semantics
through ``needsConfirmation``, and every method carries the scope the
boot-time classifier enforces (install/uninstall/index.build = admin,
outdated = read). Handlers run offline against the same tmp-home fixtures
the transaction suite uses -- no network, no gateway boot.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from opensquilla.gateway.rpc import RpcContext, get_dispatcher  # noqa: E402
from opensquilla.gateway.rpc_market import (  # noqa: E402
    market_index_build,
    market_install,
    market_outdated,
    market_uninstall,
)
from opensquilla.market.contracts import Listing  # noqa: E402
from opensquilla.market.transaction import (  # noqa: E402
    MarketInstallService,
    compute_bundle_tree_sha256,
)

# Reuse the fixture vocabulary from the SPEC-004 suite (same directory on
# sys.path via the file import below keeps one definition of SAFE_SKILL/…).
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_spec_004 import (  # noqa: E402
    SAFE_SKILL,
    make_service,
    skill_listing,
)


@pytest.fixture()
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MarketInstallService:
    files = {"SKILL.md": SAFE_SKILL}
    listing = skill_listing(sha256=compute_bundle_tree_sha256(files))
    return make_service(tmp_path, monkeypatch, files=files, listings=[listing])


def _registry_scopes() -> dict[str, str]:
    registry = get_dispatcher()
    scopes: dict[str, str] = {}
    for name, entry in getattr(registry, "_methods", {}).items():
        scopes[name] = getattr(entry, "required_scope", "") or ""
    return scopes


def test_rpc_market_methods_registered_with_scopes() -> None:
    scopes = _registry_scopes()
    assert scopes.get("market.install") == "operator.admin"
    assert scopes.get("market.uninstall") == "operator.admin"
    assert scopes.get("market.outdated") == "operator.read"
    assert scopes.get("market.index.build") == "operator.admin"


def test_rpc_market_methods_classified_in_scopes_table() -> None:
    """Boot audits registration against scopes.py; assert the table itself."""

    from opensquilla.gateway.scopes import resolve_required_scope

    assert resolve_required_scope("market.install") == "operator.admin"
    assert resolve_required_scope("market.uninstall") == "operator.admin"
    assert resolve_required_scope("market.outdated") == "operator.read"
    assert resolve_required_scope("market.index.build") == "operator.admin"


def test_rpc_install_envelope_success(service: MarketInstallService) -> None:
    ctx = RpcContext(conn_id="t17")
    # Inject the tmp-home service; the handler must use it verbatim (one
    # hub service, one lock -- SPEC-004 §1).
    service._gateway_config = None  # noqa: SLF001 - offline shape
    envelope = asyncio.run(market_install({"listingId": "demo.skill"}, _ctx_with(ctx, service)))
    assert envelope["ok"] is True
    data = envelope["data"]
    assert data["operation"] == "install"
    assert data["listingId"] == "demo.skill"
    assert data["needsConfirmation"] is False
    assert isinstance(data["diagnostics"], list)


def test_rpc_missing_listing_id_is_protocol_error(service: MarketInstallService) -> None:
    ctx = _ctx_with(RpcContext(conn_id="t17"), service)
    with pytest.raises(ValueError, match="listingId"):
        asyncio.run(market_install({}, ctx))


def test_rpc_unknown_listing_is_refused_result_not_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = make_service(tmp_path, monkeypatch, listings=[])
    ctx = _ctx_with(RpcContext(conn_id="t17"), service)
    envelope = asyncio.run(market_install({"listingId": "demo.skill"}, ctx))
    # Refusals are results: ok=False with diagnostics, never an RPC error.
    assert envelope["ok"] is False
    assert envelope["data"]["needsConfirmation"] is False
    codes = [item["code"] for item in envelope["data"]["diagnostics"]]
    assert "LISTING_NOT_FOUND" in codes


def test_rpc_risk_gate_maps_to_exit_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {"SKILL.md": SAFE_SKILL}
    high_risk = json.loads(json.dumps(_listing_payload(files)))
    high_risk["risk"] = {"level": "high", "capabilities": ["fs:read"]}
    listing = Listing.from_payload(high_risk)
    service = make_service(tmp_path, monkeypatch, files=files, listings=[listing])
    ctx = _ctx_with(RpcContext(conn_id="t17"), service)
    envelope = asyncio.run(market_install({"listingId": "demo.skill"}, ctx))
    assert envelope["ok"] is False
    assert envelope["data"]["needsConfirmation"] is True  # CLI exit code 3
    assert envelope["data"]["message"]
    # confirm-risk flips it to success (still a result envelope, not an error).
    again = asyncio.run(
        market_install({"listingId": "demo.skill", "confirmRisk": True}, ctx)
    )
    assert again["ok"] is True, again


def test_rpc_uninstall_and_outdated_envelopes(service: MarketInstallService) -> None:
    ctx = _ctx_with(RpcContext(conn_id="t17"), service)
    assert asyncio.run(market_install({"listingId": "demo.skill"}, ctx))["ok"] is True
    outdated = asyncio.run(market_outdated({}, ctx))
    assert outdated["ok"] is True and isinstance(outdated["data"]["data"], list)
    gone = asyncio.run(market_uninstall({"listingId": "demo.skill"}, ctx))
    assert gone["ok"] is True
    assert gone["data"]["operation"] == "uninstall"


def test_rpc_index_build_zero_sources_not_wired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # t14: index.build drives the real adapters (SPEC-006 §1); the placeholder
    # assertion becomes a tmp-home refusal — with no sources given, nothing
    # registered and the bundled source NOT requested, the method stays
    # ok=False and says "not wired" (the refusal semantics the placeholder
    # guarded).  Assertion changed per the t14 captain ruling.
    monkeypatch.setenv("OPEN_SQUILLA_HOME", str(tmp_path))
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    envelope = asyncio.run(market_index_build({}, RpcContext(conn_id="t17")))
    assert envelope["ok"] is False
    assert "not wired" in envelope["data"]["message"].lower()
    # And a bundled-only build succeeds without touching the real home.
    ok = asyncio.run(
        market_index_build(
            {"includeBundled": True, "outDir": str(tmp_path / "idx")},
            RpcContext(conn_id="t17"),
        )
    )
    assert ok["ok"] is True
    assert (tmp_path / "idx" / "catalog.json").is_file()


# ---------------------------------------------------------------------------


def _ctx_with(ctx: RpcContext, service: MarketInstallService) -> RpcContext:
    # The handler prefers ctx.skill_management_service for write ops; wire
    # the *market* service directly so the test drives the tmp-home stack.
    ctx.skill_management_service = service  # type: ignore[attr-defined]
    ctx.market_install_service = service  # type: ignore[attr-defined]
    return ctx


def _listing_payload(files: dict[str, str]) -> dict[str, Any]:
    listing = skill_listing(sha256=compute_bundle_tree_sha256(files))
    return json.loads(json.dumps(_payload_of(listing)))


def _payload_of(listing: Listing) -> dict[str, Any]:
    from test_spec_004 import _listing_dict  # noqa: PLC0415 - same-suite helper

    return _listing_dict(listing)
