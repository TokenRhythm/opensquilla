"""Bundled install routing (SPEC-002 §1 row 3) -- the GitHub 404 regression.

A ``source.adapter == "bundled"`` row ships its bytes inside this installation
(``opensquilla/skills/bundled``) and the skill loader already exposes them at
layer ``bundled``.  Before this fix :func:`contracts.select_source` fell through
to the ``owner/repo`` heuristic, so ``opensquilla/browser-use`` resolved through
the hub ``github`` source as ``browser-use/SKILL.md`` -> ``GET
/repos/browser-use/SKILL.md/commits/HEAD`` -> 404 -> "GitHub could not find the
requested Skill artifact." in the market toast.

These tests pin the contract end to end: local source routing, no download-risk
marker, an ``unchanged`` success that writes neither a managed copy nor a
lockfile entry, the CLI exit code, and the cite path still resolving through the
hub ``github`` source.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from typer.testing import CliRunner  # noqa: E402

from opensquilla.cli.market_cmd import market_app  # noqa: E402
from opensquilla.market import transaction as tx  # noqa: E402
from opensquilla.market.contracts import (  # noqa: E402
    Listing,
    risk_triggers,
    select_source,
)
from opensquilla.skills.hub.router import SourceRouter  # noqa: E402
from opensquilla.skills.hub.source import SkillBundle, SkillMeta, SkillSource  # noqa: E402

from test_spec_004 import SAFE_SKILL, StubSource, skill_listing, write_index  # noqa: E402

BUNDLED_LISTING_ID = "skill.browser-use"
BUNDLED_IDENTIFIER = "opensquilla/browser-use"
BUNDLED_REF = "browser-use/SKILL.md"
BUNDLED_SHA = hashlib.sha256(SAFE_SKILL.encode("utf-8")).hexdigest()


class TrapSource(SkillSource):
    """A hub source that fails the test the moment it is touched."""

    def __init__(self, source_id: str) -> None:
        self._source_id = source_id
        self.calls: list[str] = []

    @property
    def source_id(self) -> str:
        return self._source_id

    @property
    def trust_level(self) -> str:
        return "community"

    async def search(self, query: str, limit: int = 20) -> list[SkillMeta]:
        self.calls.append("search")
        return []

    async def resolve(self, identifier: str) -> Any:
        self.calls.append(f"resolve:{identifier}")
        raise AssertionError(f"{self._source_id} must not resolve {identifier!r} for a bundled row")

    async def fetch_resolved(self, resolution: Any) -> SkillBundle | None:
        self.calls.append("fetch_resolved")
        raise AssertionError(f"{self._source_id} must not fetch a bundled row")

    async def fetch(self, identifier: str) -> SkillBundle | None:
        self.calls.append(f"fetch:{identifier}")
        raise AssertionError(f"{self._source_id} must not fetch {identifier!r}")

    async def inspect(self, identifier: str) -> SkillMeta | None:
        self.calls.append(f"inspect:{identifier}")
        return None


def bundled_listing(**overrides: Any) -> Listing:
    """The catalog row the bundled discoverer emits (SPEC-002 §1 row 3)."""

    payload: dict[str, Any] = {
        "id": BUNDLED_LISTING_ID,
        "kind": "skill",
        "name": "browser-use",
        "summary": "Bundled browser automation skill.",
        "source": {"adapter": "bundled", "identifier": BUNDLED_IDENTIFIER},
        "description_file": BUNDLED_REF,
        "artifact": {"mode": "bundle", "ref": BUNDLED_REF, "sha256": BUNDLED_SHA},
        "license": "Apache-2.0",
    }
    payload.update(overrides)
    return Listing.from_payload(payload)


def make_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    listings: list[Listing],
    router: SourceRouter,
) -> tx.MarketInstallService:
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    (tmp_path / "skills").mkdir(parents=True, exist_ok=True)
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    write_index(tmp_path, listings)
    return tx.build_market_install_service(
        router=router,
        actor="bundled-test",
        managed_dir=tmp_path / "skills",
        lockfile_path=tmp_path / "skills-lock.json",
        journal_path=tmp_path / "state" / "skill-management" / "bundled.journal.json",
    )


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def read_lock(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Routing: a bundled row never borrows the github/clawhub identifier
# ---------------------------------------------------------------------------


def test_select_source_routes_bundled_rows_locally() -> None:
    assert select_source(bundled_listing()) == ("bundled", BUNDLED_REF)


def test_select_source_keeps_cite_rows_on_github() -> None:
    listing = skill_listing(sha256=BUNDLED_SHA)
    assert select_source(listing)[0] == "github"


def test_bundled_rows_carry_no_download_risk_marker() -> None:
    assert risk_triggers(bundled_listing()) == []


# ---------------------------------------------------------------------------
# Install: bundled success is an "already available" no-op, not a transaction
# ---------------------------------------------------------------------------


def test_install_bundled_reports_unchanged_without_store_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trap = TrapSource("github")
    service = make_service(
        tmp_path, monkeypatch, listings=[bundled_listing()], router=SourceRouter([trap])
    )

    result = run(service.install(BUNDLED_LISTING_ID))

    assert result.success is True, result.message
    assert result.unchanged is True
    assert result.resolution["source"] == "bundled"
    assert result.resolution["identifier"] == BUNDLED_REF
    assert result.needs_confirmation is False
    assert "ships with OpenSquilla" in result.message
    # No remote source was asked to resolve or fetch the row.
    assert trap.calls == []
    # No managed copy and no lockfile entry: the packaged layer stays the only
    # copy the loader sees.
    assert not (tmp_path / "skills" / "browser-use").exists()
    assert list((tmp_path / "skills").iterdir()) == []
    assert read_lock(tmp_path / "skills-lock.json").get("installed", {}) == {}
    # The audit channel still records the local resolution.
    assert result.audit["result"] == "ok"
    assert result.audit["resolution"]["source"] == "bundled"
    assert result.audit["unchanged"] is True


def test_install_bundled_runs_state_level_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The short-circuit still honours the shared state lock contract.

    Bundled installs write audit lines like every other market operation, so
    the state-level mutation lock must be acquirable (no nested lock deadlock).
    """

    listing = bundled_listing()
    service = make_service(
        tmp_path, monkeypatch, listings=[listing], router=SourceRouter([TrapSource("github")])
    )
    first = run(service.install(listing.id))
    second = run(service.install(listing.id))
    assert first.success is True and second.success is True
    assert first.unchanged is True and second.unchanged is True


# ---------------------------------------------------------------------------
# CLI: the plain command exits 0 (no --confirm-risk needed)
# ---------------------------------------------------------------------------


def test_cli_install_bundled_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    (tmp_path / "skills").mkdir(parents=True, exist_ok=True)
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    write_index(tmp_path, [bundled_listing()])
    trap = TrapSource("github")

    def _build(*args: Any, **kwargs: Any) -> tx.MarketInstallService:
        return tx.build_market_install_service(
            router=SourceRouter([trap]),
            actor="cli",
            managed_dir=tmp_path / "skills",
            lockfile_path=tmp_path / "skills-lock.json",
            journal_path=tmp_path / "state" / "skill-management" / "cli.journal.json",
        )

    monkeypatch.setattr("opensquilla.cli.market_cmd.build_market_install_service", _build)

    result = CliRunner().invoke(market_app, ["install", BUNDLED_LISTING_ID, "--json"])

    assert result.exit_code == 0, result.output
    envelope = json.loads(result.stdout)
    assert envelope["ok"] is True
    assert envelope["data"]["unchanged"] is True
    assert envelope["data"]["resolution"]["source"] == "bundled"
    assert trap.calls == []
    assert read_lock(tmp_path / "skills-lock.json").get("installed", {}) == {}


# ---------------------------------------------------------------------------
# Cite regression: the shared pipeline still resolves through the hub source
# ---------------------------------------------------------------------------


def test_cite_install_still_requires_confirm_risk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = StubSource({"SKILL.md": SAFE_SKILL})
    service = make_service(
        tmp_path,
        monkeypatch,
        listings=[
            skill_listing(
                sha256=tx.compute_bundle_tree_sha256({"SKILL.md": SAFE_SKILL}),
                risk={"level": "high", "capabilities": []},
            )
        ],
        router=SourceRouter([stub]),
    )

    gate = run(service.install("demo.skill"))
    assert gate.success is False
    assert gate.needs_confirmation is True
    assert gate.diagnostics[-1].code == "CONFIRM_RISK_REQUIRED"

    installed = run(service.install("demo.skill", confirm_risk=True))
    assert installed.success is True, installed.message
    assert installed.unchanged is False
    assert installed.resolution["source"] == "github"
    lock = read_lock(tmp_path / "skills-lock.json")
    assert lock["installed"], "a cite install must still write the hub lock entry"
    (entry,) = lock["installed"].values()
    assert entry["listing_id"] == "demo.skill"
    assert entry["pinned_sha256"]
