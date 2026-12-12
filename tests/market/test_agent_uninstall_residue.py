"""R8-U1 regression: offline persona persistence must target the STATE domain.

Evidence (desktop home): a stale ``[[agents]]`` entry survived
``opensquilla agent uninstall``.  The uninstall audit line reported
``AGENT_ALREADY_ABSENT`` even though the persona had been registered, because
the offline registry loaded the process-default gateway config
(``load_config()``) while the activation ledger and persona live under an
explicitly-passed market home.  Cross-home, ``delete_agent`` raised ``KeyError``
and the ``[[agents]]`` entry stayed behind: ``agents.list`` kept exposing a
persona-less agent, the picker still considered the listing installed, and
``直接对话`` jumped to an agent with no persona file.

The second-round fix (R8-U1-F1) binds the offline registry to the gateway
``config.toml`` that the gateway actually reads — the STATE domain from
:mod:`opensquilla.market.home` (``OPENSQUILLA_STATE_DIR`` → profile →
``~/.opensquilla``), or the config beside an explicit per-context home.  It is
never derived from the env-resolved market domain (``OPEN_SQUILLA_HOME``),
because a split (``OPEN_SQUILLA_HOME != OPENSQUILLA_STATE_DIR``) would write
``<market home>/config.toml`` while the gateway reads the state config.

These tests pin:

* split-domain install: a new ``[[agents]]`` entry lands in the state config
  and the market domain gains no stray ``config.toml``;
* split-domain uninstall: the state entry is removed (so ``agents.list`` no
  longer reports it) while the market domain is untouched;
* the service threads the state target down explicitly (and follows an
  explicit per-context home when one is set);
* cross-home isolation for a direct caller with an explicit market home:
  uninstall cleans that home and never touches the process-default home;
* the persona-already-missing path still removes the same config entry;
* a genuinely absent agent degrades to a non-blocking ``AGENT_ALREADY_ABSENT``
  info diagnostic while still cleaning the ledger;
* team listings clean every lead/member entry;
* the online path keeps using the caller-wired registry (no rebinding);
* the no-``config_path`` fallback honours an explicit
  ``OPENSQUILLA_GATEWAY_CONFIG_PATH`` pin (``~`` expanded) instead of
  hard-coding the state home, matching config-store precedence.
"""

from __future__ import annotations

import asyncio
import json
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest
from test_spec_004 import make_service

from opensquilla.agents.registry import AgentRegistry
from opensquilla.market import agent_install, transaction
from opensquilla.market.home import market_home
from opensquilla.onboarding.config_store import load_config

EXPERT_LISTING = "expert.academic-anthropologist"
EXPERT_AGENT = "academic-anthropologist"
TEAM_LISTING = "team.demo-squad"
LEAD_AGENT = "demo-lead"
MEMBER_AGENTS = ("demo-dev", "demo-qa")


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


def _write_config(path: Path, agent_ids: list[str]) -> None:
    """Write the minimal valid ``[[agents]]`` config the gateway accepts."""

    blocks: list[str] = []
    for agent_id in agent_ids:
        blocks.extend(
            [
                "[[agents]]",
                f'id = "{agent_id}"',
                f'name = "{agent_id}"',
                f'workspace = "/personas/{agent_id}"',
                "enabled = true",
                "",
            ]
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(blocks), encoding="utf-8")


def _config_agent_ids(path: Path) -> list[str]:
    if not path.exists():
        return []
    parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    return [str(entry.get("id") or "") for entry in parsed.get("agents", [])]


def _write_ledger(
    market_dir: Path,
    listing_id: str,
    *,
    agent_ids: tuple[str, ...] | list[str],
    lead: str = "",
    kind: str = "expert",
) -> None:
    entry: dict[str, object] = {
        "kind": kind,
        "agent_ids": list(agent_ids),
        "missing_skills": [],
        "personaWarnings": [],
        "source_sha256": "0" * 64,
    }
    if lead:
        entry["lead_agent_id"] = lead
    market_dir.mkdir(parents=True, exist_ok=True)
    (market_dir / "activations.json").write_text(
        json.dumps({"schema_version": 1, "activations": {listing_id: entry}}, indent=2),
        encoding="utf-8",
    )


def _persona_dir(market_dir: Path, agent_id: str) -> Path:
    return market_dir / "personas" / agent_id


def _make_persona(market_dir: Path, agent_id: str) -> Path:
    root = _persona_dir(market_dir, agent_id)
    root.mkdir(parents=True, exist_ok=True)
    (root / "AGENTS.md").write_text(f"# {agent_id}\n", encoding="utf-8")
    return root


def _pin_split_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Pin the split domain pair: market home (``OPEN_SQUILLA_HOME``) ≠ state.

    Returns ``(market_root, state_root)``.  No gateway-config pin is left in
    the environment so the state domain is the only config owner.
    """

    market_root = tmp_path / "market-home"
    state_root = tmp_path / "state-home"
    market_root.mkdir()
    state_root.mkdir()
    monkeypatch.setenv("OPEN_SQUILLA_HOME", str(market_root))
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(state_root))
    monkeypatch.delenv("OPENSQUILLA_GATEWAY_CONFIG_PATH", raising=False)
    return market_root, state_root


def _listed_agent_ids(config_path: Path) -> list[str]:
    registry = AgentRegistry(
        load_config(config_path), config_path=config_path, persist_changes=False
    )
    return [str(item.get("id")) for item in asyncio.run(registry.list_agents())]


@pytest.fixture
def override_homes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Path, Path, Path]]:
    """An explicit market home that differs from the single process home.

    ``home_a`` owns the market_dir (ledger + personas) and the config beside
    it; ``home_b`` is BOTH the state and market home of the process env.  This
    is the cross-home isolation case, NOT the split-domain case (both envs
    share one value here by construction); split coverage lives in the
    ``test_split_env_*`` tests below.
    """

    home_a = tmp_path / "homeA"
    home_b = tmp_path / "homeB"
    market_dir = home_a / "market"
    market_dir.mkdir(parents=True)
    home_b.mkdir()
    monkeypatch.setenv("OPEN_SQUILLA_HOME", str(home_b))
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(home_b))
    monkeypatch.delenv("OPENSQUILLA_GATEWAY_CONFIG_PATH", raising=False)
    yield home_a, home_b, market_dir


def _uninstall(
    listing_id: str,
    market_dir: Path,
    *,
    registry: object | None = None,
    offline: bool = True,
):
    return asyncio.run(
        agent_install.deactivate_listing(
            listing_id,
            registry=registry,
            market_dir=market_dir,
            actor="test",
            offline=offline,
        )
    )


# ---------------------------------------------------------------------------
# Split domain: the gateway config lives in the state domain (R8-U1-F1)
# ---------------------------------------------------------------------------


def test_split_env_offline_install_lands_in_state_domain_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Offline install writes ``state_home()/config.toml``, never the market home."""

    market_root, state_root = _pin_split_env(tmp_path, monkeypatch)
    decoy = market_root / "config.toml"
    _write_config(decoy, ["stray-market-agent"])
    decoy_before = decoy.read_bytes()

    registry = agent_install._offline_registry(market_home())
    assert Path(str(registry.config_path)) == state_root / "config.toml"
    asyncio.run(
        registry.create_agent(
            agent_id="probe-persona",
            name="Probe Persona",
            workspace=str(market_root / "market" / "personas" / "probe-persona"),
        )
    )

    assert _config_agent_ids(state_root / "config.toml") == ["probe-persona"]
    assert _listed_agent_ids(state_root / "config.toml").count("probe-persona") == 1
    # The market domain gained no entry and its stray config was not touched.
    assert decoy.read_bytes() == decoy_before
    assert "probe-persona" not in decoy.read_text(encoding="utf-8")


def test_split_env_offline_uninstall_cleans_state_domain_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The CLI surface (service, offline) removes the state entry only."""

    market_root, state_root = _pin_split_env(tmp_path, monkeypatch)
    service = make_service(state_root, monkeypatch)
    service.agent_registry = None
    service._offline = True
    market_dir = market_home()
    _write_config(state_root / "config.toml", [EXPERT_AGENT])
    _write_ledger(market_dir, EXPERT_LISTING, agent_ids=[EXPERT_AGENT])
    persona = _make_persona(market_dir, EXPERT_AGENT)

    result = asyncio.run(service.uninstall(EXPERT_LISTING))

    assert result.success, result.to_dict()
    assert [diag.code for diag in result.diagnostics] == []
    assert _config_agent_ids(state_root / "config.toml") == []
    assert EXPERT_AGENT not in _listed_agent_ids(state_root / "config.toml")
    # The market home owns no gateway config and was never asked to.
    assert not (market_root / "config.toml").exists()
    assert not persona.exists()
    assert agent_install.read_activations(market_dir) == {}


def test_service_threads_state_target_and_follows_explicit_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The service passes the config path down; an explicit home owns its own."""

    market_root, state_root = _pin_split_env(tmp_path, monkeypatch)
    service = make_service(state_root, monkeypatch)
    assert Path(service._agent_config_path()) == state_root / "config.toml"

    override_home = tmp_path / "desktop-home"
    service.market_home_override = override_home / "market"
    assert Path(service._agent_config_path()) == override_home / "config.toml"


# ---------------------------------------------------------------------------
# Config pin: precedence and ``~`` expansion (N5/N6)
# ---------------------------------------------------------------------------


def test_gateway_config_target_expands_tilde_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``~`` resolves to the real file; a literal ``~`` directory is never used."""

    home = tmp_path / "user-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("OPENSQUILLA_GATEWAY_CONFIG_PATH", "~/gateway.toml")

    target = transaction.gateway_config_target()

    assert target == home / "gateway.toml"
    # The read-side probe only reports the pin once the expanded file exists;
    # an unexpanded pin used to fail ``exists()`` forever.
    assert transaction.gateway_config_path() is None
    target.write_text("", encoding="utf-8")
    assert transaction.gateway_config_path() == target
    assert not Path("~/gateway.toml").exists()


def test_offline_fallback_respects_config_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without an explicit ``config_path`` the fallback honours the env pin.

    The env-resolved market home used to hard-code ``state_home()/config.toml``
    and silently ignored ``OPENSQUILLA_GATEWAY_CONFIG_PATH``, diverging from
    :mod:`opensquilla.onboarding.config_store` precedence.
    """

    market_root, state_root = _pin_split_env(tmp_path, monkeypatch)
    pinned = tmp_path / "pinned" / "gateway.toml"
    monkeypatch.setenv("OPENSQUILLA_GATEWAY_CONFIG_PATH", str(pinned))

    assert agent_install._offline_config_path(market_home(), None) == pinned

    registry = agent_install._offline_registry(market_home())
    assert Path(str(registry.config_path)) == pinned
    asyncio.run(
        registry.create_agent(
            agent_id="pin-probe",
            name="Pin Probe",
            workspace=str(market_root / "market" / "personas" / "pin-probe"),
        )
    )

    assert _config_agent_ids(pinned) == ["pin-probe"]
    # The pin is the only owner: the state home config was never created.
    assert not (state_root / "config.toml").exists()
    # Read and write agree on the same expanded file.
    assert transaction.gateway_config_path() == pinned


def test_tilde_pin_offline_registry_writes_expanded_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end ``~`` pin: the registry persists to the expanded path only."""

    market_root, _state_root = _pin_split_env(tmp_path, monkeypatch)
    home = tmp_path / "user-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("OPENSQUILLA_GATEWAY_CONFIG_PATH", "~/gateway.toml")

    registry = agent_install._offline_registry(market_home())
    assert Path(str(registry.config_path)) == home / "gateway.toml"

    asyncio.run(
        registry.create_agent(
            agent_id="tilde-probe",
            name="Tilde Probe",
            workspace=str(market_root / "market" / "personas" / "tilde-probe"),
        )
    )

    assert _config_agent_ids(home / "gateway.toml") == ["tilde-probe"]
    assert transaction.gateway_config_path() == home / "gateway.toml"
    assert not Path("~/gateway.toml").exists()


# ---------------------------------------------------------------------------
# Explicit market home: cross-home isolation for direct callers
# ---------------------------------------------------------------------------


def test_offline_uninstall_cleans_market_home_config(
    override_homes: tuple[Path, Path, Path],
) -> None:
    home_a, home_b, market_dir = override_homes
    _write_config(home_a / "config.toml", [EXPERT_AGENT])
    _write_config(home_b / "config.toml", ["env-home-only-agent"])
    env_home_before = (home_b / "config.toml").read_bytes()
    _write_ledger(market_dir, EXPERT_LISTING, agent_ids=[EXPERT_AGENT])
    persona = _make_persona(market_dir, EXPERT_AGENT)

    result = _uninstall(EXPERT_LISTING, market_dir)

    assert result.success, result.to_dict()
    assert [diag.code for diag in result.diagnostics] == []
    # The [[agents]] entry in the explicit market home is gone and persisted.
    assert _config_agent_ids(home_a / "config.toml") == []
    assert EXPERT_AGENT not in (home_a / "config.toml").read_text(encoding="utf-8")
    # The process-default home was never touched.
    assert (home_b / "config.toml").read_bytes() == env_home_before
    # Ledger + persona cleanup keep their pre-existing behavior.
    assert not persona.exists()
    assert agent_install.read_activations(market_dir) == {}


def test_offline_uninstall_cleans_config_when_persona_already_missing(
    override_homes: tuple[Path, Path, Path],
) -> None:
    """AGENT_ALREADY_ABSENT must not skip the same-config cleanup.

    The persona directory is gone (already cleaned by an earlier partial
    uninstall) while the ``[[agents]]`` entry is still registered; the entry
    must still be removed from the explicit market home config.
    """

    home_a, home_b, market_dir = override_homes
    _write_config(home_a / "config.toml", [EXPERT_AGENT])
    _write_config(home_b / "config.toml", ["env-home-only-agent"])
    env_home_before = (home_b / "config.toml").read_bytes()
    _write_ledger(market_dir, EXPERT_LISTING, agent_ids=[EXPERT_AGENT])
    assert not _persona_dir(market_dir, EXPERT_AGENT).exists()

    result = _uninstall(EXPERT_LISTING, market_dir)

    assert result.success, result.to_dict()
    assert _config_agent_ids(home_a / "config.toml") == []
    assert result.activation is not None
    assert result.activation["agentIds"] == [EXPERT_AGENT]
    assert agent_install.read_activations(market_dir) == {}
    assert (home_b / "config.toml").read_bytes() == env_home_before


def test_offline_uninstall_agent_truly_absent_cleans_ledger(
    override_homes: tuple[Path, Path, Path],
) -> None:
    home_a, home_b, market_dir = override_homes
    _write_config(home_a / "config.toml", [])
    _write_config(home_b / "config.toml", ["env-home-only-agent"])
    env_home_before = (home_b / "config.toml").read_bytes()
    _write_ledger(market_dir, EXPERT_LISTING, agent_ids=[EXPERT_AGENT])

    result = _uninstall(EXPERT_LISTING, market_dir)

    assert result.success, result.to_dict()
    codes = [diag.code for diag in result.diagnostics]
    assert codes == [agent_install.AGENT_ALREADY_ABSENT]
    assert all(not diag.blocking for diag in result.diagnostics)
    assert (home_b / "config.toml").read_bytes() == env_home_before
    assert _config_agent_ids(home_a / "config.toml") == []
    assert agent_install.read_activations(market_dir) == {}


def test_offline_uninstall_team_cleans_lead_and_members(
    override_homes: tuple[Path, Path, Path],
) -> None:
    home_a, home_b, market_dir = override_homes
    _write_config(home_a / "config.toml", [*MEMBER_AGENTS, LEAD_AGENT])
    _write_config(home_b / "config.toml", ["env-home-only-agent"])
    env_home_before = (home_b / "config.toml").read_bytes()
    _write_ledger(
        market_dir,
        TEAM_LISTING,
        agent_ids=[*MEMBER_AGENTS, LEAD_AGENT],
        lead=LEAD_AGENT,
        kind="team",
    )
    personas = [_make_persona(market_dir, agent_id) for agent_id in (*MEMBER_AGENTS, LEAD_AGENT)]

    result = _uninstall(TEAM_LISTING, market_dir)

    assert result.success, result.to_dict()
    assert [diag.code for diag in result.diagnostics] == []
    assert _config_agent_ids(home_a / "config.toml") == []
    assert result.activation is not None
    assert result.activation["leadAgentId"] == LEAD_AGENT
    assert result.activation["memberAgentIds"] == list(MEMBER_AGENTS)
    for persona in personas:
        assert not persona.exists()
    assert agent_install.read_activations(market_dir) == {}
    assert (home_b / "config.toml").read_bytes() == env_home_before


def test_offline_registry_binds_explicit_market_home_config(
    override_homes: tuple[Path, Path, Path],
) -> None:
    """A direct caller's explicit market home owns the config beside it."""

    home_a, home_b, market_dir = override_homes
    _write_config(home_a / "config.toml", [EXPERT_AGENT])

    registry = agent_install._offline_registry(market_dir)

    assert Path(str(registry.config_path)) == home_a / "config.toml"
    assert not (home_b / "config.toml").exists()
    asyncio.run(registry.delete_agent(EXPERT_AGENT))
    assert _config_agent_ids(home_a / "config.toml") == []
    assert not (home_b / "config.toml").exists()


def test_offline_registry_honours_explicit_config_path(
    override_homes: tuple[Path, Path, Path],
    tmp_path: Path,
) -> None:
    """The explicit ``config_path`` surface always wins over inference."""

    home_a, _home_b, market_dir = override_homes
    pinned = tmp_path / "pinned" / "config.toml"
    _write_config(pinned, [EXPERT_AGENT])

    registry = agent_install._offline_registry(market_dir, config_path=pinned)

    assert Path(str(registry.config_path)) == pinned


# ---------------------------------------------------------------------------
# Online: behavior unchanged — the caller-wired registry owns persistence
# ---------------------------------------------------------------------------


def test_online_uninstall_uses_wired_registry_only(
    override_homes: tuple[Path, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home_a, home_b, market_dir = override_homes
    wired_agent = "wired-only-agent"
    _write_config(home_a / "config.toml", [wired_agent])
    registry = AgentRegistry(
        load_config(home_a / "config.toml"),
        config_path=home_a / "config.toml",
        persist_changes=True,
    )
    _write_ledger(market_dir, EXPERT_LISTING, agent_ids=[wired_agent])
    _make_persona(market_dir, wired_agent)

    def _forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("online uninstall must not build an offline registry")

    monkeypatch.setattr(agent_install, "_offline_registry", _forbidden)

    result = _uninstall(EXPERT_LISTING, market_dir, registry=registry, offline=False)

    assert result.success, result.to_dict()
    assert [diag.code for diag in result.diagnostics] == []
    # Persisted through the wired registry's own config, as before the fix.
    assert _config_agent_ids(home_a / "config.toml") == []
    assert not (home_b / "config.toml").exists()
