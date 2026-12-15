"""t13 (v2.1): one door for market-home resolution (F6) + dual-domain law.

The market domain (mirror / index / audit / source registry) resolves through
:mod:`opensquilla.market.home`: ``OPEN_SQUILLA_HOME`` wins, else the state
home (``OPENSQUILLA_STATE_DIR`` -> profile -> legacy ``$HOME/.opensquilla``).
The hub lockfile and the gateway ``config.toml`` STAY on the state domain --
these tests pin that boundary too, plus the legacy-home upgrade path (a home
whose plugin mirror is gone but whose lock entry remains) and the tap/local
registry read/write闭环 that the F6 fix opened: before it,
``source_root_from_config`` returned None whenever only
``OPENSQUILLA_STATE_DIR`` was exported, so a registry written through the
state home was invisible to the adapters.

Everything runs in tmp homes; no network.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

TESTS_DIR = Path(__file__).resolve().parent
SRC_DIR = TESTS_DIR.parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from test_spec_003_loader import (  # noqa: E402
    install_demo,
    lock_entry,
    read_audit_lines,
    run,
)

from opensquilla.market import home as home_mod  # noqa: E402
from opensquilla.market import loader as market_loader  # noqa: E402
from opensquilla.market import read_surface  # noqa: E402
from opensquilla.market import transaction as tx  # noqa: E402
from opensquilla.market.sources.base import source_root_from_config  # noqa: E402
from opensquilla.tools.registry import ToolRegistry  # noqa: E402

_HOME_ENVS = (
    "OPENSQUILLA_STATE_DIR",
    "OPEN_SQUILLA_HOME",
    "OPENSQUILLA_HOME",
    "OPENSQUILLA_PROFILE",
    "OPENSQUILLA_PROFILES_ROOT",
)


def _pin_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    state: Path | None = None,
    osh: Path | None = None,
) -> Path:
    """Clear every home input, then set exactly the combination under test.

    Returns the fake legacy home (``$HOME``) so no case can leak into the
    real user directory.
    """

    for name in _HOME_ENVS:
        monkeypatch.delenv(name, raising=False)
    legacy = tmp_path / "legacy-home"
    legacy.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(legacy))
    monkeypatch.setenv("USERPROFILE", str(legacy))
    if state is not None:
        monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(state))
    if osh is not None:
        monkeypatch.setenv("OPEN_SQUILLA_HOME", str(osh))
    return legacy


@pytest.fixture(autouse=True)
def _fresh_loader_state() -> Any:
    market_loader.reset_plugin_loader_state()
    for name in [
        n for n in sys.modules if n == "demo_weather" or n.startswith("demo_weather.")
    ]:
        del sys.modules[name]
    yield
    market_loader.reset_plugin_loader_state()
    for name in [
        n for n in sys.modules if n == "demo_weather" or n.startswith("demo_weather.")
    ]:
        del sys.modules[name]


# ---------------------------------------------------------------------------
# 1. Env matrix: one door, three states
# ---------------------------------------------------------------------------


def test_state_only_home_resolves_market_under_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "stateA"
    state.mkdir()
    _pin_env(monkeypatch, tmp_path, state=state)

    assert home_mod.state_home() == state
    assert home_mod.opensquilla_home() == state
    assert tx.market_home() == state / "market"
    assert read_surface.default_index_path() == state / "market" / "index" / "catalog.json"
    assert read_surface.market_sources_path() == state / "market" / "sources.json"


def test_open_squilla_home_wins_but_state_domain_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "stateA"
    osh = tmp_path / "homeB"
    state.mkdir()
    osh.mkdir()
    _pin_env(monkeypatch, tmp_path, state=state, osh=osh)

    # Market domain follows OPEN_SQUILLA_HOME...
    assert home_mod.opensquilla_home() == osh
    assert tx.market_home() == osh / "market"
    assert read_surface.default_index_path() == osh / "market" / "index" / "catalog.json"
    assert read_surface.market_sources_path() == osh / "market" / "sources.json"
    # ...while the STATE domain keeps tracking OPENSQUILLA_STATE_DIR: the hub
    # lockfile must stay exactly where the gateway/hub annotate it
    # (dual-domain law from home.py).
    assert home_mod.state_home() == state
    assert market_loader.default_lockfile_path() == state / "skills-lock.json"


def test_neither_env_falls_back_to_legacy_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy = _pin_env(monkeypatch, tmp_path)

    expected = legacy / ".opensquilla"
    assert home_mod.state_home() == expected
    assert home_mod.opensquilla_home() == expected
    assert tx.market_home() == expected / "market"
    assert read_surface.default_index_path() == expected / "market" / "index" / "catalog.json"


def test_blank_open_squilla_home_counts_as_unset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "stateA"
    state.mkdir()
    _pin_env(monkeypatch, tmp_path, state=state)
    monkeypatch.setenv("OPEN_SQUILLA_HOME", "   ")

    assert home_mod.opensquilla_home() == state


# ---------------------------------------------------------------------------
# 2. F-G: the uninstall audit row names its listing on the storage-key path
# ---------------------------------------------------------------------------


def test_uninstall_audit_row_names_listing_for_storage_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = install_demo(tmp_path, monkeypatch)
    # Uninstall through the hub storage key: the catalog lookup yields
    # listing=None, which is exactly the path that used to write an empty
    # listing_id into the audit channel (t10 F-G).
    result = run(service.uninstall("sqplug-demo-weather"))
    assert result.success is True, result.to_dict()
    lines = [line for line in read_audit_lines() if line.get("op") == "uninstall"]
    assert len(lines) == 1
    assert lines[0]["listing_id"] == "demo.weather"


# ---------------------------------------------------------------------------
# 3. Boundary 3: source registry read/write闭环 under a state-only home
# ---------------------------------------------------------------------------


def test_tap_registry_write_and_read_share_state_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "stateA"
    state.mkdir()
    _pin_env(monkeypatch, tmp_path, state=state)

    written = read_surface.register_tap("octo/demo")
    assert written == state / "market" / "sources.json"
    assert written.is_file()
    # The reader side resolves the SAME file (no O_S_H, no second door).
    registry = read_surface._read_sources_file(read_surface.registry_path_for())
    assert "octo/demo" in (registry.get("tap") or {})


def test_local_root_resolves_under_state_only_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "stateA"
    root = tmp_path / "local-src"
    root.mkdir()
    state.mkdir()
    _pin_env(monkeypatch, tmp_path, state=state)

    # Pre-fix (口径 C) this returned None whenever OPEN_SQUILLA_HOME was unset.
    config = state / "market" / "sources.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        json.dumps({"local": {"mine": {"root": str(root)}}}), encoding="utf-8"
    )
    assert source_root_from_config("mine") == root
    assert source_root_from_config("absent") is None


# ---------------------------------------------------------------------------
# 4. Boundary 2: legacy home upgrade path (lock entry, mirror gone) + boot
# ---------------------------------------------------------------------------


def test_legacy_home_missing_mirror_boots_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_demo(tmp_path, monkeypatch)  # pins OPENSQUILLA_STATE_DIR=tmp_path
    # Simulate the F6 upgrade state: mirror directory gone, lock entry stays.
    shutil.rmtree(tx.market_home() / "installed" / "demo.weather")
    market_loader.reset_plugin_loader_state()
    for name in [
        n for n in sys.modules if n == "demo_weather" or n.startswith("demo_weather.")
    ]:
        del sys.modules[name]

    registry = ToolRegistry()
    reports = market_loader.load_installed_plugins(registry)  # env-resolved defaults
    assert [r.listing_id for r in reports] == ["demo.weather"]
    (report,) = reports
    assert report.ok is False
    assert market_loader.MOUNT_PACKAGE_MISSING in report.codes
    assert registry.list_names() == []

    # The old lockfile stays readable and the loaded flag is (re-)written False.
    assert lock_entry(tmp_path).extra["loaded"] is False

    # Unmount against an absent mirror is idempotent (never raises).
    assert market_loader.unmount_plugin(registry, "demo.weather") == []
    assert market_loader.unmount_plugin(registry, "demo.weather") == []


def test_full_chain_under_state_only_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # install -> mirror -> boot-load -> loaded writeback -> audit, with ONLY
    # OPENSQUILLA_STATE_DIR exported (the bare-gateway scenario from F6).
    service = install_demo(tmp_path, monkeypatch)
    assert (tx.market_home() / "installed" / "demo.weather").is_dir()

    registry = ToolRegistry()
    reports = market_loader.load_installed_plugins(registry)
    assert [r.listing_id for r in reports] == ["demo.weather"]
    assert reports[0].ok is True, reports[0].diagnostics
    assert registry.get("demo_weather_lookup") is not None
    assert lock_entry(tmp_path).extra["loaded"] is True
    load_lines = [line for line in read_audit_lines() if line.get("op") == "load"]
    assert load_lines and load_lines[-1]["result"] == "loaded"
    assert service.lockfile_path == tmp_path / "skills-lock.json"
