"""Phase B: explicit, default-off agency / skill-pack source wiring.

Every test runs offline and against a tmp home: the registry tables are
injected directly (or written through the public ``register_*`` helpers), and
the two network seams (pinning an unpinned ref, reading a tree/blob) are
replaced by fakes.  No test reads or writes the real user home, and no test
depends on a socket.
"""

from __future__ import annotations

import json
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from opensquilla.cli.market_cmd import market_app
from opensquilla.market import agent_install, read_surface
from opensquilla.market.sources import (
    AGENCY_ADAPTER,
    SKILL_PACK_ADAPTER,
    AgencyAgentsSource,
    BundledSource,
    GitHubTransport,
    SkillPackSource,
)

COMMIT = "0123456789abcdef0123456789abcdef01234567"
NEXT_COMMIT = "fedcba9876543210fedcba9876543210fedcba98"
CORPUS = Path(__file__).parent / "fixtures" / "corpus"
STAMP = "2026-11-17T00:00:00Z"

_UI_MD = """---
name: UI Designer
description: Designs clear product interfaces.
tags: [design, ux]
---
# UI Designer

Works on interface systems.
"""

_SKILL_MD = """---
name: alpha
description: Alpha skill
---
# Alpha

Body text.
"""


def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point both market homes at ``tmp_path`` and return it."""

    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("OPEN_SQUILLA_HOME", str(tmp_path))
    return tmp_path


def _run(args: list[str]) -> Any:
    return CliRunner().invoke(market_app, args)


def _write_zip(path: Path, members: dict[str, str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, text in members.items():
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, text.encode("utf-8"))
    return path


class _FakeTransport:
    """Tree/blob fetcher pair with the ``GitHubTransport`` surface."""

    def __init__(self) -> None:
        self.tree_calls: list[tuple[str, str]] = []
        self.blob_calls: list[tuple[str, str, str]] = []

    def fetch_tree(self, owner_repo: str, commit: str) -> tuple[list[tuple[str, str]], str]:
        self.tree_calls.append((owner_repo, commit))
        if owner_repo == "anthropics/skills":
            # The default pinned tap is exercised, but its corpus is not.
            return [], ""
        return [("design/ui-designer.md", "a" * 40)], ""

    def fetch_blob(self, owner_repo: str, commit: str, blob_sha: str) -> tuple[str, str]:
        self.blob_calls.append((owner_repo, commit, blob_sha))
        return _UI_MD, ""


def _agency_registry(granularity: str = "file") -> dict[str, Any]:
    return {
        "agency": {
            "acme/personas": {"commit": COMMIT, "granularity": granularity},
        }
    }


# ---------------------------------------------------------------------------
# default off: the phase-A source set and catalog are untouched
# ---------------------------------------------------------------------------


def test_default_registry_keeps_the_phase_a_source_set() -> None:
    sources, unresolved = read_surface.configured_sources(registry={})
    assert [type(source) for source in sources] == [BundledSource]
    assert unresolved == []

    assert read_surface.configured_sources(include_bundled=False, registry={}) == ([], [])

    empty_tables = {"agency": {}, "skill_pack": {}}
    sources, unresolved = read_surface.configured_sources(registry=empty_tables)
    assert [type(source) for source in sources] == [BundledSource]
    assert unresolved == []


def test_empty_phase_b_tables_do_not_change_the_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    plain = read_surface.build_index(
        source_roots=[str(CORPUS)], registry={}, out_dir=tmp_path / "a", generated_at=STAMP
    )
    tables = read_surface.build_index(
        source_roots=[str(CORPUS)],
        registry={"agency": {}, "skill_pack": {}},
        out_dir=tmp_path / "b",
        generated_at=STAMP,
    )
    assert plain.success is True
    assert tables.success is True
    # Same listings and the same embedded fingerprint: phase B is opt-in only.
    assert (tmp_path / "a" / "catalog.json").read_bytes() == (
        tmp_path / "b" / "catalog.json"
    ).read_bytes()


# ---------------------------------------------------------------------------
# registry -> adapters
# ---------------------------------------------------------------------------


def test_registered_adapters_are_appended_after_the_phase_a_sources(tmp_path: Path) -> None:
    packs = tmp_path / "packs"
    packs.mkdir()
    registry = {
        **_agency_registry(),
        "skill_pack": {"local": {"root": str(packs)}},
    }
    sources, unresolved = read_surface.configured_sources(
        registry=registry, tap_fetcher=lambda owner_repo, commit: ([], "")
    )
    assert unresolved == []
    # The pinned official corpus tap rides along whenever a tap transport is
    # injected; the phase-B adapters keep their registry order behind it.
    assert [type(source) for source in sources] == [
        BundledSource,
        read_surface._CuratedTapSource,
        AgencyAgentsSource,
        SkillPackSource,
    ]
    agency = next(s for s in sources if isinstance(s, AgencyAgentsSource))
    assert agency.id == "agency:acme/personas"
    assert agency.granularity == "file"
    pack = next(s for s in sources if isinstance(s, SkillPackSource))
    assert isinstance(pack._root, Path)
    assert pack._root == packs


def test_registry_entries_without_pin_or_root_are_reported() -> None:
    registry = {
        "agency": {"acme/personas": {"commit": "", "granularity": "file"}},
        "skill_pack": {"ghost": {"root": ""}},
    }
    sources, unresolved = read_surface.configured_sources(registry=registry)
    assert [type(source) for source in sources] == [BundledSource]
    assert unresolved == ["agency:acme/personas", "skillpack:ghost"]


def test_agency_file_granularity_reads_blobs_through_the_injected_fetcher() -> None:
    fake = _FakeTransport()
    sources, unresolved = read_surface.configured_sources(
        registry=_agency_registry("file"),
        tap_fetcher=fake.fetch_tree,
        agency_blob_fetcher=fake.fetch_blob,
    )
    assert unresolved == []
    agency = next(s for s in sources if isinstance(s, AgencyAgentsSource))

    result = agency.discover_result()
    assert result.ok is True
    assert fake.tree_calls == [("acme/personas", COMMIT)]
    assert fake.blob_calls == [("acme/personas", COMMIT, "a" * 40)]
    ids = [draft.listing.id for draft in result.drafts]
    assert ids == ["expert.ui-designer"]
    ref = result.drafts[0].listing.artifact.ref
    assert ref == f"acme/personas@{COMMIT}:design/ui-designer.md"


def test_agency_without_a_blob_fetcher_reports_unavailable() -> None:
    sources, _unresolved = read_surface.configured_sources(
        registry=_agency_registry("file"),
        tap_fetcher=lambda owner_repo, commit: ([("design/ui-designer.md", "a" * 40)], ""),
    )
    agency = next(s for s in sources if isinstance(s, AgencyAgentsSource))
    result = agency.discover_result()
    assert result.ok is False
    assert result.partial is True


def test_registered_skill_pack_discovers_offline(tmp_path: Path) -> None:
    packs = tmp_path / "packs"
    packs.mkdir()
    _write_zip(packs / "alpha.zip", {"SKILL.md": _SKILL_MD})
    sources, unresolved = read_surface.configured_sources(
        registry={"skill_pack": {"local": {"root": str(packs)}}}
    )
    assert unresolved == []
    pack = sources[-1]
    result = pack.discover_result()
    assert result.ok is True
    assert [draft.listing.id for draft in result.drafts] == ["skill.alpha"]


# ---------------------------------------------------------------------------
# registration helpers: pinning, idempotency, validation
# ---------------------------------------------------------------------------


def test_register_agency_is_idempotent_and_preserves_other_tables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    path = read_surface.market_sources_path()
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "tap": {"acme/pack": {"commit": "c" * 40}},
                "local": {"mine": {"root": "corpus"}},
            }
        ),
        encoding="utf-8",
    )

    read_surface.register_agency("acme/personas@" + COMMIT)
    read_surface.register_agency("acme/personas@" + COMMIT)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["agency"] == {
        "acme/personas": {"commit": COMMIT, "granularity": "file"}
    }
    assert payload["tap"] == {"acme/pack": {"commit": "c" * 40}}
    assert payload["local"] == {"mine": {"root": "corpus"}}

    read_surface.register_agency("acme/personas@" + NEXT_COMMIT, granularity="repo")
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert len(payload["agency"]) == 1
    assert payload["agency"]["acme/personas"] == {
        "commit": NEXT_COMMIT,
        "granularity": "repo",
    }


def test_register_agency_pins_a_branch_through_the_injectable_resolver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    calls: list[tuple[str, str]] = []

    def resolver(owner_repo: str, ref: str) -> tuple[str, str]:
        calls.append((owner_repo, ref))
        return COMMIT, ""

    read_surface.register_agency("acme/personas@main", resolver=resolver)
    assert calls == [("acme/personas", "main")]
    payload = json.loads(read_surface.market_sources_path().read_text(encoding="utf-8"))
    assert payload["agency"]["acme/personas"]["commit"] == COMMIT


@pytest.mark.parametrize(
    ("spec", "granularity"),
    [
        ("nonsense", "file"),
        ("acme/personas@../evil", "file"),
        ("acme/personas@" + COMMIT, "directory"),
    ],
)
def test_register_agency_rejects_bad_input_without_writing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    spec: str,
    granularity: str,
) -> None:
    _home(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        read_surface.register_agency(spec, granularity=granularity)
    assert not read_surface.market_sources_path().exists()


def test_register_agency_reports_a_resolver_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="could not pin"):
        read_surface.register_agency(
            "acme/personas@main",
            resolver=lambda owner_repo, ref: ("", "network-error (URLError)"),
        )
    assert not read_surface.market_sources_path().exists()


def test_register_skill_pack_is_idempotent_and_validates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    packs = tmp_path / "packs"
    packs.mkdir()
    _write_zip(packs / "alpha.zip", {"SKILL.md": _SKILL_MD})

    read_surface.register_skill_pack("local", packs)
    read_surface.register_skill_pack("local", packs)
    payload = json.loads(read_surface.market_sources_path().read_text(encoding="utf-8"))
    assert payload["skill_pack"] == {"local": {"root": str(packs.resolve())}}

    with pytest.raises(ValueError):
        read_surface.register_skill_pack("bad name", packs)
    with pytest.raises(ValueError):
        read_surface.register_skill_pack("local", tmp_path / "missing")
    payload = json.loads(read_surface.market_sources_path().read_text(encoding="utf-8"))
    assert payload["skill_pack"] == {"local": {"root": str(packs.resolve())}}


# ---------------------------------------------------------------------------
# surfaces: sources report + agent_install
# ---------------------------------------------------------------------------


def test_sources_report_lists_phase_b_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    packs = tmp_path / "packs"
    packs.mkdir()
    read_surface.register_agency("acme/personas@" + COMMIT, granularity="repo")
    read_surface.register_skill_pack("local", packs)

    result = read_surface.sources_report()
    assert result.success is True
    rows = {row["id"]: row for row in result.data}
    assert rows["agency:acme/personas"]["adapter"] == AGENCY_ADAPTER
    assert rows["agency:acme/personas"]["available"] is True
    assert rows["agency:acme/personas"]["detail"] == f"{COMMIT} (repo)"
    assert rows["skillpack:local"]["adapter"] == SKILL_PACK_ADAPTER
    assert rows["skillpack:local"]["available"] is True


def test_agent_install_picks_up_the_registered_skill_pack_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _home(tmp_path, monkeypatch)
    packs = tmp_path / "packs"
    packs.mkdir()
    read_surface.register_skill_pack("local", packs)

    roots = agent_install._source_roots(home / "market")
    assert packs.resolve() in roots


# ---------------------------------------------------------------------------
# CLI: options, usage errors, and the injected HTTPS transport
# ---------------------------------------------------------------------------


def _fake_transport(monkeypatch: pytest.MonkeyPatch) -> _FakeTransport:
    fake = _FakeTransport()
    monkeypatch.setattr(
        GitHubTransport, "with_default_https", classmethod(lambda cls, **kwargs: fake)
    )
    return fake


def _fake_skillhub(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the SkillHub HTTPS getter with an empty-page transport."""

    calls: list[str] = []

    def _get(url: str) -> tuple[bytes, str]:
        calls.append(url)
        return b'{"data": {"skills": [], "total": 0}}', ""

    monkeypatch.setattr(
        "opensquilla.market.sources.skillhub_http.default_https_get", _get
    )
    return calls


def test_cli_build_registers_agency_and_skill_pack_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _home(tmp_path, monkeypatch)
    fake = _fake_transport(monkeypatch)
    _fake_skillhub(monkeypatch)
    packs = tmp_path / "packs"
    packs.mkdir()
    _write_zip(packs / "alpha.zip", {"SKILL.md": _SKILL_MD})
    out = tmp_path / "idx"

    args = [
        "index",
        "build",
        "--source",
        str(CORPUS),
        "--add-agency",
        "acme/personas@" + COMMIT,
        "--add-skill-pack",
        f"local={packs}",
        "--out",
        str(out),
        "--json",
    ]
    result = _run(args)
    assert result.exit_code == 0, result.output

    registry = json.loads(
        (home / "market" / "sources.json").read_text(encoding="utf-8")
    )
    assert registry["agency"] == {
        "acme/personas": {"commit": COMMIT, "granularity": "file"}
    }
    assert registry["skill_pack"] == {"local": {"root": str(packs.resolve())}}

    catalog = json.loads((out / "catalog.json").read_text(encoding="utf-8"))
    ids = {row["id"] for row in catalog["listings_inline"]}
    assert {"expert.ui-designer", "skill.alpha"} <= ids
    assert fake.tree_calls
    assert set(fake.tree_calls) == {
        ("acme/personas", COMMIT),
        read_surface.DEFAULT_TAP_SOURCES[0],
    }

    # Repeating the same registration is idempotent.
    assert _run(args).exit_code == 0
    assert _run(args).exit_code == 0
    registry = json.loads(
        (home / "market" / "sources.json").read_text(encoding="utf-8")
    )
    assert len(registry["agency"]) == 1
    assert len(registry["skill_pack"]) == 1


def test_cli_pins_an_unpinned_ref_through_the_default_resolver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = _home(tmp_path, monkeypatch)
    _fake_transport(monkeypatch)
    _fake_skillhub(monkeypatch)
    monkeypatch.setattr(
        read_surface, "default_agency_commit_resolver", lambda owner_repo, ref: (COMMIT, "")
    )
    result = _run(
        [
            "index",
            "build",
            "--source",
            str(CORPUS),
            "--add-agency",
            "acme/personas@main",
            "--agency-granularity",
            "repo",
            "--out",
            str(tmp_path / "idx"),
            "--json",
        ]
    )
    assert result.exit_code == 0, result.output
    registry = json.loads(
        (home / "market" / "sources.json").read_text(encoding="utf-8")
    )
    assert registry["agency"]["acme/personas"] == {
        "commit": COMMIT,
        "granularity": "repo",
    }


@pytest.mark.parametrize(
    "args",
    [
        ["index", "build", "--add-agency", "nonsense"],
        [
            "index",
            "build",
            "--add-agency",
            "acme/personas@" + COMMIT,
            "--agency-granularity",
            "directory",
        ],
        ["index", "build", "--add-skill-pack", "missing-separator"],
        ["index", "build", "--add-skill-pack", "bad!=missing-dir"],
    ],
)
def test_cli_usage_errors_leave_the_registry_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    _home(tmp_path, monkeypatch)
    result = _run(args)
    assert result.exit_code == 1
    assert not read_surface.market_sources_path().exists()


def test_cli_default_build_only_uses_the_injected_transports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    fake = _fake_transport(monkeypatch)
    skillhub_calls = _fake_skillhub(monkeypatch)

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a build must only fetch through injected transports")

    monkeypatch.setattr(urllib.request, "urlopen", _boom)
    result = _run(
        [
            "index",
            "build",
            "--source",
            str(CORPUS),
            "--out",
            str(tmp_path / "idx"),
            "--json",
        ]
    )
    assert result.exit_code == 0, result.output
    # Both default network sources went through their injectables: the pinned
    # tap over the tap transport, SkillHub over its HTTPS getter.
    assert set(fake.tree_calls) == {read_surface.DEFAULT_TAP_SOURCES[0]}
    assert skillhub_calls
    assert all(url.startswith("https://api.skillhub.cn/") for url in skillhub_calls)


def test_cli_sources_lists_phase_b_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    packs = tmp_path / "packs"
    packs.mkdir()
    read_surface.register_agency("acme/personas@" + COMMIT, granularity="repo")
    read_surface.register_skill_pack("local", packs)

    result = _run(["sources", "--json"])
    assert result.exit_code == 0, result.output
    rows = json.loads(result.output)["data"]["data"]
    adapters = {row["id"]: row["adapter"] for row in rows}
    assert adapters["agency:acme/personas"] == AGENCY_ADAPTER
    assert adapters["skillpack:local"] == SKILL_PACK_ADAPTER

    human = _run(["sources"])
    assert human.exit_code == 0, human.output
    assert "agency_agents" in human.output
    assert "skill_packs" in human.output
