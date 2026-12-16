"""SPEC-006 §3: CLI exit-code semantics for the market write surface.

The Typer app is invoked in-process (CliRunner) against the same tmp-home
fixtures the RPC suite uses -- no gateway, no network. Exit codes are the
contract: 0 ok / 1 usage / 2 runtime / 3 needs --confirm-risk.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_spec_004 import (  # noqa: E402
    SAFE_SKILL,
    skill_listing,
    write_index,
)
from test_spec_004 import (  # noqa: E402
    compute_bundle_tree_sha256 as _tree,  # noqa: F401 - keep fixture parity
)
from typer.testing import CliRunner  # noqa: E402

from opensquilla.cli.market_cmd import market_app  # noqa: E402
from opensquilla.market import transaction as tx  # noqa: E402
from opensquilla.market.contracts import Listing  # noqa: E402
from opensquilla.market.transaction import compute_bundle_tree_sha256  # noqa: E402


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A market home with one installable listing + a stub source router."""

    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    (tmp_path / "skills").mkdir(parents=True, exist_ok=True)
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    files = {"SKILL.md": SAFE_SKILL}
    write_index(tmp_path, [skill_listing(sha256=compute_bundle_tree_sha256(files))])
    return tmp_path


def _patch_service(monkeypatch: pytest.MonkeyPatch, home: Path, **kwargs) -> None:
    from test_spec_004 import StubSource  # noqa: PLC0415

    from opensquilla.skills.hub.router import SourceRouter  # noqa: PLC0415

    stub = StubSource({"SKILL.md": SAFE_SKILL})

    def _build(*args, **kw):
        return tx.build_market_install_service(
            router=SourceRouter([stub]),
            actor="cli",
            managed_dir=home / "skills",
            lockfile_path=home / "skills-lock.json",
            journal_path=home / "state" / "skill-management" / "cli.journal.json",
            **kwargs,
        )

    monkeypatch.setattr("opensquilla.cli.market_cmd.build_market_install_service", _build)


def test_cli_install_then_uninstall_exit_zero(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_service(monkeypatch, home)
    runner = CliRunner()
    result = runner.invoke(market_app, ["install", "demo.skill"])
    assert result.exit_code == 0, result.output
    lock = (home / "skills-lock.json").read_text(encoding="utf-8")
    assert "demo.skill" in lock
    result = runner.invoke(market_app, ["uninstall", "demo.skill"])
    assert result.exit_code == 0, result.output


def test_cli_missing_listing_exit_two(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_service(monkeypatch, home)
    write_index(home, [])
    runner = CliRunner()
    result = runner.invoke(market_app, ["install", "demo.skill", "--json"])
    assert result.exit_code == 2  # runtime refusal, not a usage error
    envelope = json.loads(result.stdout)
    assert envelope["ok"] is False
    codes = [item["code"] for item in envelope["data"]["diagnostics"]]
    assert "LISTING_NOT_FOUND" in codes


def test_cli_risk_gate_exit_three(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    files = {"SKILL.md": SAFE_SKILL}
    payload = json.loads(json.dumps(_raw(skill_listing(sha256=compute_bundle_tree_sha256(files)))))
    payload["risk"] = {"level": "high", "capabilities": ["fs:read"]}
    write_index(home, [Listing.from_payload(payload)])
    _patch_service(monkeypatch, home)
    runner = CliRunner()
    result = runner.invoke(market_app, ["install", "demo.skill", "--json"])
    assert result.exit_code == 3
    envelope = json.loads(result.stdout)
    assert envelope["ok"] is False
    assert envelope["data"]["needsConfirmation"] is True
    again = runner.invoke(market_app, ["install", "demo.skill", "--confirm-risk", "--json"])
    assert again.exit_code == 0, again.output


def test_cli_uninstall_usage_error(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_service(monkeypatch, home)
    runner = CliRunner()
    result = runner.invoke(market_app, ["uninstall"])
    assert result.exit_code == 1


def test_cli_outdated_json_envelope(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_service(monkeypatch, home)
    runner = CliRunner()
    assert runner.invoke(market_app, ["install", "demo.skill"]).exit_code == 0
    result = runner.invoke(market_app, ["outdated", "--json"])
    assert result.exit_code == 0
    envelope = json.loads(result.output)
    assert envelope["ok"] is True
    assert envelope["data"]["data"] == []  # nothing changed since install


def _raw(listing: Listing) -> dict:
    from test_spec_004 import _listing_dict  # noqa: PLC0415

    return _listing_dict(listing)
