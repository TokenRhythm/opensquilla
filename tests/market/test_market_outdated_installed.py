"""SPEC-006 §outdated -- the additive ``installed`` lockfile snapshot.

Root cause of the m04302 defect ① (install card button/badge never updates):

``market.outdated`` answered with the *overdue* subset only, and that subset
silently skipped (a) up-to-date rows and (b) metadata-only SkillHub rows (no
``artifact`` pin). A successful install therefore produced NO authoritative
"this listing is installed" signal at all, so the GUI's activation gate had
nothing to read and the install button stayed put.

The fix keeps the wire compatible: ``data`` still means "overdue entries",
and a NEW additive ``data.installed`` carries a full lockfile snapshot --
up-to-date, metadata-only, and legacy un-annotated entries included -- so the
UI can resolve install state and the uninstall ``installId`` in one call.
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
for _path in (SRC, Path(__file__).resolve().parent):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from test_skillhub_install import (  # noqa: E402
    FakeManagement,
    FakeRouter,
    FakeSkillHubSource,
    hub_result,
    resolution,
    skillhub_listing,
    write_catalog,
)
from test_spec_004 import (  # noqa: E402
    SAFE_SKILL,
    run,
    skill_listing,
)
from test_spec_004 import (  # noqa: E402
    make_service as make_cite_service,
)

from opensquilla.market.contracts import Listing  # noqa: E402
from opensquilla.market.transaction import (  # noqa: E402
    MarketInstallService,
    compute_bundle_tree_sha256,
)
from opensquilla.skills.hub.lockfile import Lockfile  # noqa: E402

TREE_SHA = "1" * 64
ARTIFACT_SHA = "2" * 64


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _installed_rows(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rows = payload.get("installed")
    assert isinstance(rows, list), payload
    return {str(row["listingId"]): row for row in rows}


def _write_lock(path: Path, installed: dict[str, dict[str, Any]]) -> None:
    path.write_text(json.dumps({"version": 2, "installed": installed}), encoding="utf-8")


def _legacy_entry(
    *,
    identifier: str,
    manifest_name: str,
    install_id: str,
    version: str = "0.4.0",
    source: str = "skillhub",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A hub lock entry exactly as an installer wrote it.

    SkillHub installs historically stored NO ``extra.listing_id`` (that
    annotation is only written by the cite/plugin pipeline), so this shape is
    the real-world migration baseline rather than a synthetic edge case.
    """

    return {
        "source": source,
        "identifier": identifier,
        "version": version,
        "path": f"skills/{identifier}",
        "sha256": ARTIFACT_SHA,
        "license": "unknown",
        "manifest_name": manifest_name,
        "install_id": install_id,
        "artifact_sha256": ARTIFACT_SHA,
        "tree_sha256": TREE_SHA,
        "extra": dict(extra or {}),
    }


class _LockWritingManagement(FakeManagement):
    """Fake hub seam that materialises the lock entry its install would write."""

    def __init__(self, results: list[Any], tmp_path: Path) -> None:
        super().__init__(results, tmp_path)
        self._mutation_lock = asyncio.Lock()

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
        result = self._results.pop(0)
        _write_lock(
            self._lockfile_path,
            {
                identifier: _legacy_entry(
                    identifier=identifier,
                    manifest_name=str(getattr(result, "name", identifier)),
                    install_id=str(getattr(result, "install_id", identifier)),
                    version="1.2.3",
                    extra={"source_package_id": f"skillhub:{identifier}"},
                )
            },
        )
        return result


class _UninstallManagement(FakeManagement):
    """Records the hub uninstall call so the legacy-key resolution is provable."""

    def __init__(self, results: list[Any], tmp_path: Path) -> None:
        super().__init__(results, tmp_path)
        self._mutation_lock = asyncio.Lock()
        self.uninstall_calls: list[dict[str, str]] = []

    async def uninstall(self, name: str = "", *, install_id: str = "") -> Any:
        self.uninstall_calls.append({"name": name, "install_id": install_id})
        return SimpleNamespace(
            success=True,
            name=name,
            install_id=install_id or "standalone:skillhub:001-new",
            message="uninstalled",
            diagnostics=[],
        )


def _skillhub_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    management: FakeManagement,
    listings: list[Listing],
) -> MarketInstallService:
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    catalog_path = write_catalog(tmp_path, *listings)
    return MarketInstallService(
        management=management,
        router=FakeRouter(FakeSkillHubSource(resolution=resolution())),
        actor="t-outdated",
        catalog_path=catalog_path,
    )


# ---------------------------------------------------------------------------
# installed snapshot: the authoritative install-state signal
# ---------------------------------------------------------------------------


def test_up_to_date_install_appears_in_installed_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An installed, NOT-outdated skill is invisible in ``data`` but present.

    This is the core regression: ``data`` stays empty (old consumers keep
    working), while ``installed`` names the listing, its lock version, the
    pinned digest and the hub installId the UI needs for uninstall.
    """

    digest = compute_bundle_tree_sha256({"SKILL.md": SAFE_SKILL})
    service = make_cite_service(tmp_path, monkeypatch, listings=[skill_listing(sha256=digest)])

    install = run(service.install("demo.skill"))
    assert install.success is True, install.to_dict()
    # The snapshot is an ``outdated``-only payload key: install wire unchanged.
    assert "installed" not in install.to_dict()

    payload = run(service.outdated()).to_dict()
    assert payload["success"] is True
    assert payload["data"] == []
    (row,) = payload["installed"]
    assert row["listingId"] == "demo.skill"
    assert row["kind"] == "skill"
    assert row["name"] == "Demo Skill"
    assert row["installId"] == install.install_id
    assert row["digest"] == digest
    assert row["metadataOnly"] is False

    (entry,) = Lockfile.load(service.lockfile_path).installed.values()
    assert row["version"] == entry.version


def test_installed_snapshot_is_empty_for_a_clean_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing installed -> ``installed`` is an empty list, never omitted."""

    service = make_cite_service(tmp_path, monkeypatch, listings=[])
    payload = run(service.outdated()).to_dict()
    assert payload["data"] == []
    assert payload["installed"] == []


def test_uninstall_removes_the_listing_from_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest = compute_bundle_tree_sha256({"SKILL.md": SAFE_SKILL})
    service = make_cite_service(tmp_path, monkeypatch, listings=[skill_listing(sha256=digest)])
    assert run(service.install("demo.skill")).success is True
    assert "demo.skill" in _installed_rows(run(service.outdated()).to_dict())

    removed = run(service.uninstall("demo.skill"))
    assert removed.success is True, removed.to_dict()
    assert run(service.outdated()).to_dict()["installed"] == []


def test_overdue_semantics_are_unchanged_while_installed_keeps_the_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Re-indexing with a new pin flips ``data`` (overdue) but not ``installed``.

    ``data`` keeps its previous contract (one digest-changed row with the
    installed/index digest pair); the snapshot reports the digest that is
    ACTUALLY installed, so the UI can render "installed / update available".
    """

    digest = compute_bundle_tree_sha256({"SKILL.md": SAFE_SKILL})
    service = make_cite_service(tmp_path, monkeypatch, listings=[skill_listing(sha256=digest)])
    assert run(service.install("demo.skill")).success is True

    # Rebuild the same home with a moved upstream pin.
    service2 = make_cite_service(tmp_path, monkeypatch, listings=[skill_listing(sha256="9" * 64)])
    payload = run(service2.outdated()).to_dict()

    (overdue,) = payload["data"]
    assert overdue["listingId"] == "demo.skill"
    assert overdue["reason"] == "digest-changed"
    assert overdue["installedDigest"] == digest
    assert overdue["indexDigest"] == "9" * 64

    row = _installed_rows(payload)["demo.skill"]
    assert row["digest"] == digest


# ---------------------------------------------------------------------------
# metadata-only + legacy lock entries must not vanish
# ---------------------------------------------------------------------------


def test_metadata_only_skillhub_install_appears_in_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A SkillHub lock entry has no artifact -> ``outdated`` used to skip it.

    The snapshot must still surface it (metadataOnly=True) so an installed
    SkillHub skill flips its card. The listing id is derived from the hub's
    ``source_package_id`` ("skillhub:001-new") because the entry carries no
    ``extra.listing_id``.
    """

    listing = skillhub_listing("001-new")
    management = _UninstallManagement([hub_result()], tmp_path)
    service = _skillhub_service(tmp_path, monkeypatch, management=management, listings=[listing])
    _write_lock(
        tmp_path / "skills-lock.json",
        {
            "001-new": _legacy_entry(
                identifier="001-new",
                manifest_name="jieti-report-writer",
                install_id="standalone:skillhub:001-new",
                extra={"source_package_id": "skillhub:001-new"},
            )
        },
    )

    payload = run(service.outdated()).to_dict()
    assert payload["data"] == []
    row = _installed_rows(payload)["skill.skillhub-001-new"]
    assert row["kind"] == "skill"
    assert row["installId"] == "standalone:skillhub:001-new"
    assert row["digest"] == TREE_SHA
    assert row["metadataOnly"] is True


def test_legacy_unannotated_entry_derives_its_listing_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pre-t8 agent install wrote no ``extra`` at all; it must still appear.

    ``find-skill-skillhub`` carries neither ``extra.listing_id`` nor
    ``source_package_id``, and its identifier has no ``skillhub:`` prefix --
    the historical SkillHub naming. The fallback normalises the identifier to
    ``skill.skillhub-find-skill-skillhub`` (the catalog id form).
    """

    listing = skillhub_listing("find-skill-skillhub")
    management = _UninstallManagement([hub_result()], tmp_path)
    service = _skillhub_service(tmp_path, monkeypatch, management=management, listings=[listing])
    _write_lock(
        tmp_path / "skills-lock.json",
        {
            "find-skill-skillhub": _legacy_entry(
                identifier="find-skill-skillhub",
                manifest_name="find-skill-skillhub",
                install_id="standalone:skillhub:find-skill-skillhub",
                version="1.0.2",
            )
        },
    )

    payload = run(service.outdated()).to_dict()
    assert payload["data"] == []
    row = _installed_rows(payload)["skill.skillhub-find-skill-skillhub"]
    assert row["version"] == "1.0.2"
    assert row["metadataOnly"] is True


def test_unannotated_entry_keeps_hub_native_rows_visible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hub-native install (no market identity) still shows up, not silently lost."""

    service = make_cite_service(tmp_path, monkeypatch, listings=[])
    _write_lock(
        tmp_path / "skills-lock.json",
        {
            "office-helper": _legacy_entry(
                identifier="office-helper",
                manifest_name="office-helper",
                install_id="standalone:github:office-helper",
                source="github",
            )
        },
    )

    row = _installed_rows(run(service.outdated()).to_dict())["skill.office-helper"]
    assert row["installId"] == "standalone:github:office-helper"
    # No catalog row -> "metadataOnly" is inferred from the absence of pins;
    # a hub-recorded tree digest means the artifact itself is comparable.
    assert row["metadataOnly"] is False


# ---------------------------------------------------------------------------
# the same lock-identity derivation repairs uninstall-by-listing-id
# ---------------------------------------------------------------------------


def test_legacy_entry_uninstall_resolves_the_hub_storage_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``market uninstall skill.skillhub-001-new`` must reach the hub entry.

    Companion root cause: the market layer matched only
    ``extra.listing_id``/``manifest_name``; a SkillHub entry matched neither,
    so the hub got ``name=<listing id>`` and reported "not tracked". The
    derived identity now hands the hub its real storage key.
    """

    listing = skillhub_listing("001-new")
    management = _UninstallManagement([hub_result()], tmp_path)
    service = _skillhub_service(tmp_path, monkeypatch, management=management, listings=[listing])
    _write_lock(
        tmp_path / "skills-lock.json",
        {
            "001-new": _legacy_entry(
                identifier="001-new",
                manifest_name="jieti-report-writer",
                install_id="standalone:skillhub:001-new",
                extra={"source_package_id": "skillhub:001-new"},
            )
        },
    )

    result = run(service.uninstall("skill.skillhub-001-new"))
    assert result.success is True, result.to_dict()
    assert result.listing_id == "skill.skillhub-001-new"
    assert management.uninstall_calls == [{"name": "001-new", "install_id": ""}]


def test_v1_entry_without_install_id_emits_no_unusable_install_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pre-v2 entry has no hub ``install_id``; the row must not fake one.

    The hub's uninstall path matches ``find_by_install_id`` exactly and does
    not fall back to name resolution when an install_id is supplied, so
    advertising the storage key as an installId would hand the UI an id that
    can never be uninstalled. listingId stays authoritative for that case.
    """

    entry = _legacy_entry(
        identifier="office-helper",
        manifest_name="office-helper",
        install_id="",
        source="github",
    )
    entry.pop("install_id")
    _write_lock(tmp_path / "skills-lock.json", {"office-helper": entry})

    service = make_cite_service(tmp_path, monkeypatch, listings=[])
    row = _installed_rows(run(service.outdated()).to_dict())["skill.office-helper"]
    assert "installId" not in row
    assert row["listingId"] == "skill.office-helper"
    assert row["storageKey"] == "office-helper"


def test_v1_entry_without_install_id_still_uninstalls_by_listing_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The UI fallback (listingId) must reach the hub even without install_id."""

    listing = skillhub_listing("001-new")
    management = _UninstallManagement([hub_result()], tmp_path)
    service = _skillhub_service(tmp_path, monkeypatch, management=management, listings=[listing])
    entry = _legacy_entry(
        identifier="001-new",
        manifest_name="jieti-report-writer",
        install_id="",
        extra={"source_package_id": "skillhub:001-new"},
    )
    entry.pop("install_id")
    _write_lock(tmp_path / "skills-lock.json", {"001-new": entry})

    result = run(service.uninstall("skill.skillhub-001-new"))
    assert result.success is True, result.to_dict()
    assert management.uninstall_calls == [{"name": "001-new", "install_id": ""}]


# ---------------------------------------------------------------------------


def test_install_skillhub_stamps_the_listing_id_for_the_cli_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SLUG form: ``sq market install <slug>`` stamps the synthetic id."""

    management = _LockWritingManagement([hub_result(name="excel-helper")], tmp_path)
    service = _skillhub_service(
        tmp_path,
        monkeypatch,
        management=management,
        listings=[skillhub_listing("excel-helper")],
    )

    result = run(service.install_skillhub("excel-helper", confirm_risk=True))
    assert result.success is True, result.to_dict()
    assert result.listing_id == "skillhub:excel-helper"

    (entry,) = Lockfile.load(tmp_path / "skills-lock.json").installed.values()
    assert entry.extra["listing_id"] == "skillhub:excel-helper"
    assert entry.extra["kind"] == "skill"


def test_install_skillhub_stamps_the_listing_id_for_the_rpc_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LISTING-ID form: ``market.install`` resolves and stamps the catalog id."""

    listing = skillhub_listing("001-new")
    management = _LockWritingManagement([hub_result(name="jieti-report-writer")], tmp_path)
    service = _skillhub_service(
        tmp_path, monkeypatch, management=management, listings=[listing]
    )

    result = run(service.install(listing.id, confirm_risk=True))
    assert result.success is True, result.to_dict()
    assert result.listing_id == listing.id

    (entry,) = Lockfile.load(tmp_path / "skills-lock.json").installed.values()
    assert entry.extra["listing_id"] == listing.id
    assert entry.extra["kind"] == "skill"


def test_duplicate_lock_entries_for_one_listing_keep_the_newest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F4: one listingId with two lock entries yields exactly one snapshot row.

    The snapshot is consumed keyed by listingId (the UI badge/uninstall id), so
    a second lock entry for the same listing -- a moved hub install, a re-merged
    lockfile -- must not produce two competing rows. The newest entry
    (``installed_at``, then storage key) wins; after it is uninstalled the badge
    follows the remaining entry instead of pointing at a ghost.
    """

    import copy as _copy

    digest = compute_bundle_tree_sha256({"SKILL.md": SAFE_SKILL})
    service = make_cite_service(tmp_path, monkeypatch, listings=[skill_listing(sha256=digest)])
    install = run(service.install("demo.skill"))
    assert install.success is True, install.to_dict()

    lock_path = Path(service.lockfile_path)
    payload = json.loads(lock_path.read_text(encoding="utf-8"))
    assert len(payload["installed"]) == 1
    real_key, real_entry = next(iter(payload["installed"].items()))

    stale = _copy.deepcopy(real_entry)
    stale["install_id"] = "standalone:demo-backup"
    stale["identifier"] = "demo-backup"
    stale["manifest_name"] = "demo-backup"
    stale["directory_name"] = "demo-backup"
    stale["relative_path"] = "demo-backup"
    stale["path"] = "demo-backup"
    stale["version"] = "0.9.0"
    stale["installed_at"] = "2020-01-01T00:00:00Z"
    stale["tree_sha256"] = "5" * 64
    stale["extra"] = {"listing_id": "demo.skill"}
    payload["installed"]["demo-backup"] = stale
    lock_path.write_text(json.dumps(payload), encoding="utf-8")

    snapshot = run(service.outdated()).to_dict()
    assert len(snapshot["installed"]) == 1, snapshot
    (row,) = snapshot["installed"]
    assert row["listingId"] == "demo.skill"
    assert row["storageKey"] == real_key  # newest install wins
    assert row["digest"] == digest

    removed = run(service.uninstall("demo.skill", install_id=install.install_id))
    assert removed.success is True, removed.to_dict()

    snapshot = run(service.outdated()).to_dict()
    assert len(snapshot["installed"]) == 1, snapshot
    (row,) = snapshot["installed"]
    assert row["listingId"] == "demo.skill"
    assert row["storageKey"] == "demo-backup"
    # The hub lockfile loader repairs digests from on-disk state, so the
    # identity fields -- not the digest spelling -- prove which entry won.
    assert row["version"] == "0.9.0"
    assert row["installId"] == "standalone:demo-backup"
    assert len(row["digest"]) == 64
