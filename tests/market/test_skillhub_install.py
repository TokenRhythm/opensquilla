"""``market install-skillhub``: lazy download-install through the hub transaction.

SkillHub catalogue rows are metadata-only, so the catalog-driven install path
cannot fetch them.  These tests pin the dedicated slug entry point (and the
``market.install`` dispatch that reuses it for catalog rows): it resolves
through the hub's native ``skillhub`` source, then reuses the same journaled
hub transaction (archive defences, scanner, risk gate, lockfile) as every other
install.  A fake router/management keeps the whole protocol offline.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from opensquilla.market import transaction as tx  # noqa: E402
from opensquilla.market.contracts import Listing  # noqa: E402
from opensquilla.market.transaction import (  # noqa: E402
    MarketInstallService,
    market_audit_path,
)
from opensquilla.skills.hub.contracts import DiagnosticPhase  # noqa: E402
from opensquilla.skills.hub.source import (  # noqa: E402
    SkillSourceFetchError,
    SourceResolution,
)


class FakeSkillHubSource:
    """Native hub source shape: only ``resolve`` is exercised here."""

    source_id = "skillhub"
    source_name = "SkillHub"

    def __init__(
        self,
        *,
        resolution: SourceResolution | None = None,
        error: SkillSourceFetchError | None = None,
    ) -> None:
        self._resolution = resolution
        self._error = error
        self.resolved: list[str] = []

    async def resolve(self, identifier: str) -> SourceResolution | None:
        self.resolved.append(identifier)
        if self._error is not None:
            raise self._error
        return self._resolution


class FakeRouter:
    def __init__(self, source: Any) -> None:
        self._source = source

    def get_source(self, source_id: str) -> Any:
        return self._source


class FakeManagement:
    """Minimal hub management seam used by ``_install_via_journal``."""

    def __init__(self, results: list[Any], tmp_path: Path) -> None:
        self._results = list(results)
        self.calls: list[dict[str, Any]] = []
        self._managed_dir = tmp_path / "skills"
        self._lockfile_path = tmp_path / "skills-lock.json"
        self._journal_path = tmp_path / "state" / "skill-management" / "journal.json"
        self._managed_dir.mkdir(parents=True, exist_ok=True)

    async def install(
        self,
        identifier: str,
        source_id: str,
        *,
        force: bool = False,
        risk_confirmation: str = "",
    ) -> Any:
        self.calls.append(
            {
                "identifier": identifier,
                "source_id": source_id,
                "force": force,
                "risk_confirmation": risk_confirmation,
            }
        )
        return self._results.pop(0)

    async def recover_pending(self) -> Any:  # pragma: no cover - not used
        return None


def hub_result(
    *,
    success: bool = True,
    name: str = "excel-helper",
    install_id: str = "standalone:skillhub:excel-helper",
    path: str = "",
    diagnostics: list[Any] | None = None,
    unchanged: bool = False,
) -> Any:
    return SimpleNamespace(
        success=success,
        name=name,
        install_id=install_id,
        path=path,
        unchanged=unchanged,
        message="installed" if success else "refused",
        diagnostics=list(diagnostics or []),
    )


def gate(token: str = "tok-123") -> Any:
    return SimpleNamespace(
        code="SCAN_CONFIRMATION_REQUIRED",
        message="dangerous scan",
        details={
            "confirmationToken": token,
            "resolvedIdentifier": "excel-helper",
            "immutableRevision": "1.2.3",
            "artifactDigest": "d" * 64,
            "treeDigest": "e" * 64,
        },
    )


def make_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    source: Any = None,
    results: list[Any] | None = None,
    actor: str = "t-skillhub",
    catalog_path: Path | None = None,
) -> tuple[MarketInstallService, FakeManagement]:
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    management = FakeManagement(results or [hub_result()], tmp_path)
    service = MarketInstallService(
        management=management,
        router=FakeRouter(source or FakeSkillHubSource(resolution=resolution())),
        actor=actor,
        catalog_path=catalog_path,
    )
    return service, management


def resolution(**overrides: Any) -> SourceResolution:
    payload = {
        "source_id": "skillhub",
        "requested_identifier": "excel-helper",
        "canonical_identifier": "excel-helper",
        "immutable": True,
        "revision": "1.2.3",
        "artifact_kind": "archive",
        "artifact_url": "https://api.skillhub.cn/api/v1/download?slug=excel-helper",
        "expected_digest": "a" * 64,
        "version": "1.2.3",
        "upstream_url": "https://skillhub.cn/skills/excel-helper",
    }
    payload.update(overrides)
    return SourceResolution(**payload)


def write_lockfile(tmp_path: Path, *, artifact_sha: str, tree_sha: str) -> None:
    payload = {
        "version": 2,
        "installed": {
            "standalone:skillhub:excel-helper": {
                "source": "skillhub",
                "identifier": "excel-helper",
                "version": "1.2.3",
                "path": "skills/excel-helper",
                "sha256": artifact_sha,
                "license": "unknown",
                "manifest_name": "excel-helper",
                "install_id": "standalone:skillhub:excel-helper",
                "artifact_sha256": artifact_sha,
                "tree_sha256": tree_sha,
            }
        },
    }
    path = tmp_path / "skills-lock.json"
    path.write_text(json.dumps(payload), encoding="utf-8")


def audit_lines() -> list[dict[str, Any]]:
    path = market_audit_path()
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def codes(result: Any) -> list[str]:
    return [item.code for item in result.diagnostics]


def skillhub_listing(slug: str = "excel-helper") -> Listing:
    """The metadata-only catalogue row ``market search`` emits for a skill."""

    return Listing.from_payload(
        {
            "id": f"skill.skillhub-{slug}",
            "kind": "skill",
            "name": "Excel Helper",
            "summary": "Spreadsheet helper",
            "source": {
                "adapter": "cite",
                "identifier": f"skillhub:{slug}",
                "homepage": f"https://skillhub.cn/skills/{slug}",
                "metadataOnly": True,
            },
            "version": "2.1.0",
            "license": "unknown",
        }
    )


def linkee_listing() -> Listing:
    """Another metadata-only citation: it has no install path at all."""

    return Listing.from_payload(
        {
            "id": "skill.linkee-6f1c2b3a",
            "kind": "skill",
            "name": "AI Research Radar",
            "summary": "Research radar",
            "source": {
                "adapter": "cite",
                "identifier": "linkee:6f1c2b3a",
                "homepage": "https://linkee.ac.cn/capabilities/6f1c2b3a",
                "metadataOnly": True,
            },
            "version": "1.0.0",
            "license": "unknown",
        }
    )


def write_catalog(tmp_path: Path, *listings: Listing) -> Path:
    index = tmp_path / "market" / "index" / "catalog.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "generated_at": "2026-12-04T00:00:00+00:00",
                "builder": "test/skillhub-dispatch",
                "catalog_id": "test.skillhub-dispatch",
                "listings": len(listings),
                "shards": [],
                "signature": None,
                "listings_inline": [listing.to_payload() for listing in listings],
            }
        ),
        encoding="utf-8",
    )
    return index


def make_catalog_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    listings: list[Listing],
    results: list[Any] | None = None,
) -> tuple[MarketInstallService, FakeManagement]:
    catalog_path = write_catalog(tmp_path, *listings)
    return make_service(
        tmp_path, monkeypatch, results=results, catalog_path=catalog_path
    )


def test_invalid_slug_is_refused_before_any_network_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = FakeSkillHubSource(resolution=resolution())
    service, management = make_service(tmp_path, monkeypatch, source=source)

    for slug in ("", "   ", "bad slug", "../etc/passwd", "a" * 200):
        result = run(service.install_skillhub(slug, confirm_risk=True))
        assert result.success is False
        assert codes(result) == ["SKILLHUB_SLUG_INVALID"]
        assert result.listing_id.startswith("skillhub:")
    assert source.resolved == [] and management.calls == []


def test_install_requires_an_explicit_risk_acknowledgement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, management = make_service(tmp_path, monkeypatch)
    result = run(service.install_skillhub("excel-helper"))
    assert result.success is False
    assert result.operation == "install-skillhub"
    assert codes(result) == ["CONFIRM_RISK_REQUIRED"]
    assert result.needs_confirmation is True
    assert result.diagnostics[0].details["triggers"] == ["T3:download-install"]
    assert management.calls == []
    assert audit_lines()[-1]["result"] == "refused"


def test_missing_skillhub_source_is_an_explicit_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _ = make_service(tmp_path, monkeypatch)
    service._router = FakeRouter(None)
    result = run(service.install_skillhub("excel-helper", confirm_risk=True))
    assert result.success is False
    assert codes(result) == ["SOURCE_UNAVAILABLE"]
    assert "hub router ships the skillhub source" in result.diagnostics[0].hint


def test_resolution_failure_keeps_the_hub_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = SkillSourceFetchError.diagnostic(
        "SOURCE_NETWORK_ERROR",
        "SkillHub is unreachable",
        phase=DiagnosticPhase.SOURCE,
        hint="retry later",
    )
    service, management = make_service(
        tmp_path, monkeypatch, source=FakeSkillHubSource(error=error)
    )
    result = run(service.install_skillhub("excel-helper", confirm_risk=True))
    assert result.success is False
    assert codes(result) == ["SOURCE_NETWORK_ERROR"]
    assert result.resolution["source"] == "skillhub"
    assert management.calls == []


def test_unknown_slug_is_listing_not_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _ = make_service(
        tmp_path, monkeypatch, source=FakeSkillHubSource(resolution=None)
    )
    result = run(service.install_skillhub("no-such-skill", confirm_risk=True))
    assert result.success is False
    assert codes(result) == ["LISTING_NOT_FOUND"]
    assert result.diagnostics[0].details == {"slug": "no-such-skill"}


def test_successful_install_backfills_the_lockfile_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    artifact_sha = "b" * 64
    tree_sha = "c" * 64
    write_lockfile(tmp_path, artifact_sha=artifact_sha, tree_sha=tree_sha)
    service, management = make_service(tmp_path, monkeypatch)

    result = run(service.install_skillhub("excel-helper", confirm_risk=True))

    assert result.success is True
    assert result.operation == "install-skillhub"
    assert result.listing_id == "skillhub:excel-helper"
    assert result.kind == "skill"
    assert result.install_id == "standalone:skillhub:excel-helper"
    # The detail API carries no archive digest: the lockfile entry is the
    # honest source, so the resolution/audit digest must be backfilled.
    assert result.resolution["digest"] == artifact_sha
    assert result.resolution["digestMode"] == "artifact"
    assert result.resolution["treeDigest"] == tree_sha
    assert result.resolution["revision"] == "1.2.3"
    assert result.resolution["homepage"] == "https://skillhub.cn/skills/excel-helper"
    assert management.calls == [
        {
            "identifier": "excel-helper",
            "source_id": "skillhub",
            "force": True,
            "risk_confirmation": "",
        }
    ]
    line = audit_lines()[-1]
    assert line["op"] == "install-skillhub"
    assert line["sha256"] == artifact_sha
    assert line["listing_id"] == "skillhub:excel-helper"
    assert line["origin"] == "skillhub"


def test_scan_gate_retries_once_with_the_confirmation_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, management = make_service(
        tmp_path,
        monkeypatch,
        results=[hub_result(success=False, diagnostics=[gate("tok-9")]), hub_result()],
    )
    result = run(service.install_skillhub("excel-helper", confirm_risk=True))
    assert result.success is True
    assert [call["risk_confirmation"] for call in management.calls] == ["", "tok-9"]
    assert all(call["force"] is True for call in management.calls)


def test_a_second_scan_gate_needs_confirmation_and_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, management = make_service(
        tmp_path,
        monkeypatch,
        results=[
            hub_result(success=False, diagnostics=[gate("tok-9")]),
            hub_result(success=False, diagnostics=[gate("tok-10")]),
        ],
    )
    result = run(service.install_skillhub("excel-helper", confirm_risk=True))
    assert result.success is False
    assert result.needs_confirmation is True
    assert result.confirmation_token == "tok-9"
    assert len(management.calls) == 2
    assert audit_lines()[-1]["result"] == "refused"


def test_hub_failure_after_resolution_is_reported_not_swallowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _ = make_service(
        tmp_path,
        monkeypatch,
        results=[hub_result(success=False, diagnostics=[])],
    )
    result = run(service.install_skillhub("excel-helper", confirm_risk=True))
    assert result.success is False
    assert codes(result) == ["INSTALL_FAILED"]
    assert result.resolution["digest"] == "a" * 64


def test_install_survives_an_unreadable_lockfile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "skills-lock.json").write_text("{not json", encoding="utf-8")
    service, _ = make_service(tmp_path, monkeypatch)
    result = run(service.install_skillhub("excel-helper", confirm_risk=True))
    assert result.success is True
    # No honest source for a digest: keep the resolution's own value.
    assert result.resolution["digest"] == "a" * 64


def test_catalog_install_dispatches_skillhub_rows_through_the_slug_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``market.install`` on a metadata-only SkillHub row must not refuse at the
    artifact gate: it reuses the skillhub source transaction, keeps the risk
    confirmation gate, and reports the catalog listing id throughout."""

    listing = skillhub_listing()
    service, management = make_catalog_service(
        tmp_path, monkeypatch, listings=[listing]
    )

    refused = run(service.install(listing.id))
    assert refused.success is False
    assert refused.operation == "install-skillhub"
    assert refused.listing_id == listing.id
    assert codes(refused) == ["CONFIRM_RISK_REQUIRED"]
    assert refused.needs_confirmation is True
    assert refused.diagnostics[0].details["triggers"] == ["T3:download-install"]
    assert management.calls == []
    assert audit_lines()[-1]["listing_id"] == listing.id

    result = run(service.install(listing.id, confirm_risk=True))
    assert result.success is True
    assert result.operation == "install-skillhub"
    # Result identity follows the catalog id the caller asked for, not the
    # CLI's synthetic skillhub:<slug> identity.
    assert result.listing_id == listing.id
    assert result.kind == "skill"
    assert result.resolution["identifier"] == "excel-helper"
    assert management.calls == [
        {
            "identifier": "excel-helper",
            "source_id": "skillhub",
            "force": True,
            "risk_confirmation": "",
        }
    ]
    line = audit_lines()[-1]
    assert line["op"] == "install-skillhub"
    assert line["result"] == "ok"
    assert line["listing_id"] == listing.id
    assert line["source"] == "skillhub:excel-helper"
    assert line["origin"] == "skillhub"


def test_catalog_install_keeps_other_metadata_only_citations_uninstallable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Linkee rows are metadata-only too, but only SkillHub rows are actionable:
    the catalog install path must still refuse them before any source call."""

    listing = linkee_listing()
    service, management = make_catalog_service(
        tmp_path, monkeypatch, listings=[listing]
    )

    result = run(service.install(listing.id, confirm_risk=True))

    assert result.success is False
    assert result.operation == "install"
    assert codes(result) == ["LISTING_NOT_INSTALLABLE"]
    assert management.calls == []


def test_catalog_install_unknown_id_stays_listing_not_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, management = make_catalog_service(
        tmp_path, monkeypatch, listings=[skillhub_listing()]
    )

    result = run(service.install("skill.missing", confirm_risk=True))

    assert result.success is False
    assert codes(result) == ["LISTING_NOT_FOUND"]
    assert management.calls == []
