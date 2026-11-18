"""t8 regressions: F-A (uninstall via the hub storage key) and F-B (outdated digest yardstick).

F-A: the hub storage key for a plugin is ``sqplug-<slug>`` with dots folded
(``demo.weather`` -> ``sqplug-demo-weather``), while the package mirror dir
and the loader's mount ledger are keyed by the *listing id*.  Before the fix
``MarketInstallService.uninstall`` fed the raw request into the mirror path
and the RPC handler fed it into ``unmount_plugin``, so uninstalling by the
storage key returned success while (a) the mirror dir lingered on disk
(violating SPEC-004 §1.1 symmetric removal) and (b) the just-uninstalled
plugin's tools kept serving from the live registry (ghost tools).

F-B: ``outdated()`` compared the hub's *normalized* store digest against the
index's *published* pin -- two different yardsticks for plugins (the hub
store carries the synthesized wrapper SKILL.md), so every plugin install
looked outdated forever.  The install annotation now stamps the verified
index pin as ``extra.pinned_sha256`` and ``outdated()`` prefers it.

tmp homes + in-memory stub sources only; no network, no gateway boot.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from opensquilla.gateway.rpc import RpcContext  # noqa: E402
from opensquilla.gateway.rpc_market import market_uninstall  # noqa: E402
from opensquilla.market import transaction as tx  # noqa: E402
from opensquilla.market.loader import (  # noqa: E402
    load_installed_plugins,
    reset_plugin_loader_state,
)
from opensquilla.skills.hub.lockfile import Lockfile  # noqa: E402
from opensquilla.skills.hub.router import SourceRouter  # noqa: E402
from opensquilla.tools.registry import ToolRegistry  # noqa: E402

from test_spec_003_loader import (  # noqa: E402
    COMMIT_A,
    StubSource,
    demo_files,
    install_demo,
    lock_entry,
    read_audit_lines,
    run,
    write_index,
    _listing,
)
from test_spec_004 import SAFE_SKILL, make_service, skill_listing  # noqa: E402

DEMO_TOOL = "demo_weather_lookup"
STORAGE_KEY = tx.plugin_stub_name("demo.weather")  # 'sqplug-demo-weather'


@pytest.fixture(autouse=True)
def _fresh_loader_state() -> Any:
    reset_plugin_loader_state()
    for name in [n for n in sys.modules if n == "demo_weather" or n.startswith("demo_weather.")]:
        del sys.modules[name]
    yield
    reset_plugin_loader_state()
    for name in [n for n in sys.modules if n == "demo_weather" or n.startswith("demo_weather.")]:
        del sys.modules[name]


# ---------------------------------------------------------------------------
# F-A: uninstall by the hub storage key removes mirror + lock + live tools
# ---------------------------------------------------------------------------


def test_uninstall_by_storage_key_removes_mirror_and_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = install_demo(tmp_path, monkeypatch)
    mirror = tmp_path / "market" / "installed" / "demo.weather"
    assert mirror.is_dir()
    assert STORAGE_KEY == "sqplug-demo-weather"  # dots folded: prefix-strip alone is NOT enough

    result = run(service.uninstall(STORAGE_KEY))

    assert result.success is True, result.to_dict()
    # The result carries the RESOLVED listing id -- the same value the RPC
    # layer feeds to unmount_plugin (single source of truth).
    assert result.listing_id == "demo.weather"
    # ① mirror dir is gone (SPEC-004 §1.1 symmetric removal)
    assert not mirror.exists()
    # ③ the lockfile entry is gone
    lockfile = Lockfile.load(tmp_path / "skills-lock.json")
    assert STORAGE_KEY not in lockfile.installed
    assert not any(
        str(getattr(entry, "extra", {}).get("listing_id") or "") == "demo.weather"
        for entry in lockfile.installed.values()
    )
    ops = [line.get("op") for line in read_audit_lines()]
    assert ops.count("uninstall") == 1


def test_rpc_uninstall_by_storage_key_unmounts_live_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Full loop: mount at boot, uninstall via RPC with the STORAGE key, the
    live registry must stop serving the plugin's tools (no ghosts)."""

    service = install_demo(tmp_path, monkeypatch)
    registry = ToolRegistry()
    reports = load_installed_plugins(registry)
    assert reports and reports[0].ok is True
    assert registry.get(DEMO_TOOL) is not None

    ctx = RpcContext(conn_id="t8-fa")
    ctx.skill_management_service = service.management  # type: ignore[attr-defined]
    ctx.tool_registry = registry  # type: ignore[attr-defined]

    envelope = asyncio.run(market_uninstall({"listingId": STORAGE_KEY}, ctx))

    data = envelope["data"]
    assert data["success"] is True, data
    # ② no ghost tools: the unmount ledger keys by listing id and must be hit
    assert registry.get(DEMO_TOOL) is None
    assert DEMO_TOOL not in registry.list_names()
    # ① + ③ still hold through the RPC path
    assert not (tmp_path / "market" / "installed" / "demo.weather").exists()
    assert STORAGE_KEY not in Lockfile.load(tmp_path / "skills-lock.json").installed
    # An RPC-uninstalled plugin also must not remount on the next boot.
    fresh_registry = ToolRegistry()
    assert load_installed_plugins(fresh_registry) == []


def test_rpc_uninstall_by_listing_id_still_unmounts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dotted-id call path keeps working after the resolution flip
    (guarded against a regression where extra.listing_id is preferred)."""

    service = install_demo(tmp_path, monkeypatch)
    registry = ToolRegistry()
    assert load_installed_plugins(registry)

    ctx = RpcContext(conn_id="t8-fa2")
    ctx.skill_management_service = service.management  # type: ignore[attr-defined]
    ctx.tool_registry = registry  # type: ignore[attr-defined]

    envelope = asyncio.run(market_uninstall({"listingId": "demo.weather"}, ctx))

    assert envelope["data"]["success"] is True, envelope["data"]
    assert registry.get(DEMO_TOOL) is None
    assert not (tmp_path / "market" / "installed" / "demo.weather").exists()


# ---------------------------------------------------------------------------
# F-B: outdated compares like-for-like (installed-time pin vs index pin)
# ---------------------------------------------------------------------------


def test_plugin_not_outdated_after_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = install_demo(tmp_path, monkeypatch)

    result = run(service.outdated())

    assert result.success is True, result.to_dict()
    assert result.data == []  # same version, same pin -> fresh, not outdated
    entry = lock_entry(tmp_path)
    assert entry.extra["pinned_sha256"] == tx.compute_bundle_tree_sha256(demo_files())


def test_plugin_outdated_after_index_pin_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = install_demo(tmp_path, monkeypatch)
    old_pin = lock_entry(tmp_path).extra["pinned_sha256"]

    # Publish a new artifact under the same listing id/revision: the index
    # pin moves, the install-time pin must not silently follow.
    new_files = demo_files()
    new_files["demo_weather/impl.py"] = new_files["demo_weather/impl.py"] + "# v2\n"
    new_pin = tx.compute_bundle_tree_sha256(new_files)
    assert new_pin and new_pin != old_pin
    cite = f"octo/demo@{COMMIT_A}:plugins/weather"
    write_index(tmp_path, [_listing("demo.weather", "plugin", cite, new_pin)])
    reborn = tx.build_market_install_service(
        router=SourceRouter([StubSource(new_files)]),
        managed_dir=tmp_path / "skills",
        lockfile_path=tmp_path / "skills-lock.json",
        journal_path=tmp_path / "state" / "skill-management" / "t3.journal.json",
    )

    result = run(reborn.outdated())

    assert result.success is True, result.to_dict()
    assert len(result.data) == 1
    row = result.data[0]
    assert row["listingId"] == "demo.weather"
    assert row["reason"] == "digest-changed"
    assert row["installedDigest"] == old_pin
    assert row["indexDigest"] == new_pin


def test_legacy_entry_without_pin_falls_back_to_store_digests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pre-fix installs carry no ``pinned_sha256``; the old store-digest chain
    must still run (documented behavior, not a silent skip)."""

    service = install_demo(tmp_path, monkeypatch)
    lockfile_path = tmp_path / "skills-lock.json"
    lockfile = Lockfile.load(lockfile_path)
    key, entry = next(iter(lockfile.installed.items()))
    del entry.extra["pinned_sha256"]
    lockfile.save(lockfile_path)

    result = run(service.outdated())

    assert result.success is True, result.to_dict()
    assert len(result.data) == 1  # normalized tree != published pin -> flagged
    row = result.data[0]
    assert row["installedDigest"] == (entry.tree_sha256 or entry.artifact_sha256 or entry.sha256)


def test_skill_outdated_semantics_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Skills have no wrapper normalization; the stamp must not change the
    verdict either way (fresh install clean, pin move flagged)."""

    files = {"SKILL.md": SAFE_SKILL}
    listing = skill_listing(sha256=tx.compute_bundle_tree_sha256(files))
    service = make_service(tmp_path, monkeypatch, files=files, listings=[listing])
    assert run(service.install('demo.skill')).success is True

    assert run(service.outdated()).data == []

    moved = dict(files)
    moved["SKILL.md"] = SAFE_SKILL + "extra line\n"
    new_pin = tx.compute_bundle_tree_sha256(moved)
    cite = listing.artifact.ref if listing.artifact is not None else ""
    write_index(tmp_path, [skill_listing(sha256=new_pin)])
    reborn = tx.build_market_install_service(
        router=SourceRouter([StubSource(moved)]),
        managed_dir=tmp_path / "skills",
        lockfile_path=tmp_path / "skills-lock.json",
        journal_path=tmp_path / "state" / "skill-management" / "t17.journal.json",
    )
    result = run(reborn.outdated())
    assert len(result.data) == 1
    assert result.data[0]["listingId"] == listing.id
    assert result.data[0]["reason"] == "digest-changed"


# ---------------------------------------------------------------------------
# Reinforcement (vreviewer-verified behavior pinned as a test, not a defect):
# a plugin that mounted successfully rewrites loaded=True + op=load on the
# SECOND boot as well, not just the first.
# ---------------------------------------------------------------------------


def test_second_boot_remarks_loaded_and_appends_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_demo(tmp_path, monkeypatch)

    # Boot 1.
    registry_one = ToolRegistry()
    reports = load_installed_plugins(registry_one)
    assert reports[0].ok is True
    assert lock_entry(tmp_path).extra["loaded"] is True

    # Boot 2 (fresh process equivalent: new registry, loader state reset).
    reset_plugin_loader_state()
    for name in [n for n in sys.modules if n == "demo_weather" or n.startswith("demo_weather.")]:
        del sys.modules[name]
    registry_two = ToolRegistry()
    reports_two = load_installed_plugins(registry_two)

    assert [r.listing_id for r in reports_two] == ["demo.weather"]
    assert reports_two[0].ok is True
    assert reports_two[0].tools_registered == [DEMO_TOOL]
    assert lock_entry(tmp_path).extra["loaded"] is True  # re-marked, not stale-cleared
    load_lines = [line for line in read_audit_lines() if line.get("op") == "load"]
    assert len(load_lines) == 2
    assert [line.get("result") for line in load_lines] == ["loaded", "loaded"]
    assert registry_two.get(DEMO_TOOL) is not None
