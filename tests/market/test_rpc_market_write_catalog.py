"""F2 regression: the gateway RPC *write* path must resolve the catalog.

Production wires only ``ctx.skill_management_service`` (the hub management
service) on the RpcContext; the market service factory is then responsible
for attaching the default catalog path.  A first ``if write and shared is
not None:`` branch returned a bare ``MarketInstallService`` *without*
``catalog_path``, so every gateway ``market.install`` died at the catalog
gate (``MARKET_INDEX_UNAVAILABLE``) even when a valid index sat on disk --
and the correct second branch, which copies ``catalog_path`` from the
factory-built service, was unreachable dead code.  The existing RPC-shape
suite cannot catch this: it injects ``ctx.market_install_service``, a seam
production never sets.  These tests therefore wire **only** the production
attribute and assert the install completes offline.

tmp home + real index file only; no network, no gateway boot, no touching
the operator's ``~/.opensquilla``.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from opensquilla.gateway.rpc import RpcContext  # noqa: E402
from opensquilla.gateway.rpc_market import (  # noqa: E402
    _service,
    market_install,
    market_uninstall,
)
from opensquilla.market.transaction import (  # noqa: E402
    compute_bundle_tree_sha256,
    market_index_path,
)

# Reuse the fixture vocabulary from the SPEC-004 suite (the same cross-file
# pattern test_spec_006_rpc_shape.py established).
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_spec_004 import (  # noqa: E402
    SAFE_SKILL,
    make_service,
    skill_listing,
)


def _production_ctx(tmp_path, monkeypatch):
    """Service built the SPEC-004 way, ctx wired the *production* way.

    Only ``skill_management_service`` is set -- no ``market_install_service``
    injection -- so the factory's write branch is the code under test.
    """

    files = {"SKILL.md": SAFE_SKILL}
    listing = skill_listing(sha256=compute_bundle_tree_sha256(files))
    service = make_service(tmp_path, monkeypatch, files=files, listings=[listing])
    ctx = RpcContext(conn_id="t7-f2")
    ctx.skill_management_service = service.management  # type: ignore[attr-defined]
    return ctx, service


def test_write_service_resolves_default_catalog(tmp_path, monkeypatch) -> None:
    ctx, service = _production_ctx(tmp_path, monkeypatch)

    built = _service(ctx, write=True)

    assert built.catalog_path is not None
    # The gateway resolves the env-based default index -- the very file the
    # fixture wrote (tmp home pinned by make_service).
    assert built.catalog_path == market_index_path()
    assert built.catalog_path.is_file()
    assert built.catalog_path == service.catalog_path


def test_read_service_still_resolves_catalog(tmp_path, monkeypatch) -> None:
    ctx, service = _production_ctx(tmp_path, monkeypatch)

    built = _service(ctx, write=False)

    assert built.catalog_path == market_index_path()


def test_gateway_install_completes_through_catalog_gate(tmp_path, monkeypatch) -> None:
    ctx, _service_ref = _production_ctx(tmp_path, monkeypatch)

    envelope = asyncio.run(market_install({"listingId": "demo.skill"}, ctx))

    data = envelope["data"]
    # Pre-fix this was success=False with MARKET_INDEX_UNAVAILABLE from the
    # catalog gate (the F2 evidence response shape).
    assert data["success"] is True, data
    codes = {item.get("code") for item in data.get("diagnostics", [])}
    assert "MARKET_INDEX_UNAVAILABLE" not in codes
    assert data["installId"]
    assert Path(data["path"]).is_dir()


def test_gateway_uninstall_write_path_paired(tmp_path, monkeypatch) -> None:
    ctx, _service_ref = _production_ctx(tmp_path, monkeypatch)

    installed = asyncio.run(market_install({"listingId": "demo.skill"}, ctx))["data"]
    assert installed["success"] is True, installed

    envelope = asyncio.run(
        market_uninstall(
            {"listingId": "demo.skill", "installId": installed["installId"]}, ctx
        )
    )

    data = envelope["data"]
    assert data["success"] is True, data
    codes = {item.get("code") for item in data.get("diagnostics", [])}
    assert "MARKET_INDEX_UNAVAILABLE" not in codes
