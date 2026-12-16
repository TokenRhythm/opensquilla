"""Agency-agents style mono-repos → expert/team listings (offline).

The adapter reuses :class:`TapSource` cite plumbing and adds one injectable
blob fetcher.  These tests pin the two granularities (``repo`` reads no file
content at all, ``file`` maps each markdown manifest), the division/category
facets, team detection, and the failure-honest behaviour for broken
manifests and missing transports.
"""

from __future__ import annotations

import re

import pytest

from opensquilla.market.contracts import ArtifactMode
from opensquilla.market.read_surface import unresolvable_tap_fetcher
from opensquilla.market.sources import AgencyAgentsSource

COMMIT = "0123456789abcdef0123456789abcdef01234567"

_UI = """---
name: UI Designer
description: Designs clear product interfaces.
color: blue
emoji: 🎨
tags: [design, ux]
---
# UI Designer

Works on interface systems.
"""

_BACKEND = """---
name: Backend Engineer
description: Builds and operates services.
---
"""

_TEAM_LEAD = """---
name: Product Crew
description: A cross-functional product squad.
kind: team
members: [ui-designer, backend-engineer]
---
"""

_GROWTH = """---
name: Growth Marketer
description: Runs acquisition experiments.
members: [brand-strategist, analyst]
---
"""


def _tree():
    return [
        ("design/ui-designer.md", "a" * 40, _UI),
        ("engineering/backend-engineer.md", "b" * 40, _BACKEND),
        ("product/team-lead.md", "c" * 40, _TEAM_LEAD),
        ("marketing/growth.md", "d" * 40, _GROWTH),
        ("README.md", "e" * 40, "# Repo\n"),
        ("design/notes.txt", "f" * 40, "not a manifest\n"),
    ]


class _Fetchers:
    def __init__(self) -> None:
        self.tree_calls: list[tuple[str, str]] = []
        self.blob_calls: list[tuple[str, str, str]] = []

    def tree(self, owner_repo: str, commit: str):
        self.tree_calls.append((owner_repo, commit))
        return [(path, blob) for path, blob, _text in _tree()], ""

    def blob(self, owner_repo: str, commit: str, blob: str):
        self.blob_calls.append((owner_repo, commit, blob))
        for _path, sha, text in _tree():
            if sha == blob:
                return text, ""
        return "", "not found"


def _source(**kwargs):
    fetchers = _Fetchers()
    defaults = {
        "commit": COMMIT,
        "fetcher": fetchers.tree,
        "blob_fetcher": fetchers.blob,
        "granularity": "file",
    }
    defaults.update(kwargs)
    return AgencyAgentsSource("acme/personas", **defaults), fetchers


def test_repo_granularity_lists_one_pack_and_reads_no_blobs():
    source, fetchers = _source(granularity="repo", blob_fetcher=None)
    result = source.discover_result()
    assert result.ok and not result.partial
    assert fetchers.tree_calls == [("acme/personas", COMMIT)]
    assert fetchers.blob_calls == []
    assert len(result.drafts) == 1
    listing = result.drafts[0].listing
    assert listing.id == "expert.personas"
    assert listing.kind.value == "expert"
    assert listing.name == "personas"
    assert listing.artifact.mode is ArtifactMode.CITE
    assert listing.artifact.ref == f"acme/personas@{COMMIT}:design"
    assert listing.artifact.size is None
    assert re.fullmatch(r"[0-9a-f]{64}", listing.artifact.sha256)
    assert listing.extra["manifest_count"] == 4
    assert listing.extra["divisions"] == ["design", "engineering", "marketing", "product"]
    assert listing.source.adapter == "tap"
    assert listing.source.identifier == "acme/personas"
    assert source.id == "agency:acme/personas"


def test_file_granularity_maps_divisions_teams_and_facets():
    source, fetchers = _source()
    result = source.discover_result()
    assert result.ok and not result.partial
    # README and the non-markdown member are never personas.
    assert len(fetchers.blob_calls) == 4
    by_id = {draft.listing.id: draft.listing for draft in result.drafts}
    assert sorted(by_id) == [
        "expert.backend-engineer",
        "expert.ui-designer",
        "team.growth",
        "team.team-lead",
    ]

    ui = by_id["expert.ui-designer"]
    assert ui.name == "UI Designer"
    assert ui.summary == "Designs clear product interfaces."
    assert ui.artifact.ref == f"acme/personas@{COMMIT}:design/ui-designer.md"
    assert ui.artifact.extra["git_blob_oid"] == "a" * 40
    assert ui.extra["division"] == "design"
    assert ui.extra["category"] == "design"
    assert ui.extra["color"] == "blue"
    assert ui.extra["emoji"] == "🎨"
    assert ui.tags == ("design", "ux")

    crew = by_id["team.team-lead"]
    assert crew.kind.value == "team"
    assert crew.extra["members"] == ["ui-designer", "backend-engineer"]
    assert crew.extra["member_count"] == 2

    growth = by_id["team.growth"]
    assert growth.kind.value == "team"
    assert growth.extra["division"] == "marketing"

    backend = by_id["expert.backend-engineer"]
    assert backend.kind.value == "expert"
    for listing in by_id.values():
        assert listing.artifact.mode is ArtifactMode.CITE
        assert listing.artifact.size is None
        assert listing.source.adapter == "tap"


def test_missing_frontmatter_is_a_diagnostic_not_a_failed_scan():
    class _Broken(_Fetchers):
        def blob(self, owner_repo, commit, blob):
            if blob == "f" * 40:
                return "plain prose without frontmatter\n", ""
            return super().blob(owner_repo, commit, blob)

    fetchers = _Broken()
    tree = [(path, blob) for path, blob, _text in _tree()]
    tree.append(("design/broken.md", "f" * 40))
    source = AgencyAgentsSource(
        "acme/personas",
        commit=COMMIT,
        fetcher=lambda owner_repo, commit: (tree, ""),
        blob_fetcher=fetchers.blob,
        granularity="file",
    )
    result = source.discover_result()
    assert result.ok and not result.partial
    assert len(result.drafts) == 4
    codes = [diag.code for diag in result.diagnostics]
    assert "AGENCY_FRONTMATTER_INVALID" in codes
    diag = next(d for d in result.diagnostics if d.code == "AGENCY_FRONTMATTER_INVALID")
    assert diag.phase == "manifest"
    assert diag.blocking is False
    assert diag.path == "design/broken.md"


def test_blob_failure_skips_only_that_manifest():
    class _Flaky(_Fetchers):
        def blob(self, owner_repo, commit, blob):
            if blob == "b" * 40:
                return "", "network timeout"
            return super().blob(owner_repo, commit, blob)

    fetchers = _Flaky()
    source = AgencyAgentsSource(
        "acme/personas",
        commit=COMMIT,
        fetcher=fetchers.tree,
        blob_fetcher=fetchers.blob,
        granularity="file",
    )
    result = source.discover_result()
    assert result.ok
    assert "expert.backend-engineer" not in {d.listing.id for d in result.drafts}
    diag = next(d for d in result.diagnostics if d.code == "AGENCY_MANIFEST_UNREADABLE")
    assert diag.path == "engineering/backend-engineer.md"


def test_duplicate_persona_id_keeps_the_first_manifest():
    tree = [
        ("design/engineer.md", "a" * 40),
        ("engineering/engineer.md", "b" * 40),
    ]

    def blob(owner_repo, commit, blob):
        return "---\nname: Engineer\ndescription: writes code\n---\n", ""

    source = AgencyAgentsSource(
        "acme/personas",
        commit=COMMIT,
        fetcher=lambda owner_repo, commit: (tree, ""),
        blob_fetcher=blob,
        granularity="file",
    )
    result = source.discover_result()
    assert [d.listing.id for d in result.drafts] == ["expert.engineer"]
    diag = next(d for d in result.diagnostics if d.code == "AGENCY_DUPLICATE_ID")
    assert diag.path == "engineering/engineer.md"


def test_file_granularity_without_blob_fetcher_is_partial_not_silent():
    source = AgencyAgentsSource(
        "acme/personas",
        commit=COMMIT,
        fetcher=_Fetchers().tree,
        granularity="file",
    )
    result = source.discover_result()
    assert result.ok is False
    assert result.partial is True
    assert result.drafts == []
    assert result.audit["error"] == "blob fetcher missing"
    assert result.diagnostics[0].code == "SOURCE_UNAVAILABLE"


def test_all_blobs_failing_yields_partial_report():
    source = AgencyAgentsSource(
        "acme/personas",
        commit=COMMIT,
        fetcher=_Fetchers().tree,
        blob_fetcher=lambda owner_repo, commit, blob: ("", "unauthorized"),
        granularity="file",
    )
    result = source.discover_result()
    assert result.ok is False
    assert result.partial is True
    assert result.drafts == []
    assert len(result.diagnostics) == 4


def test_tree_failure_is_partial_not_fake_empty():
    source = AgencyAgentsSource(
        "acme/personas",
        commit=COMMIT,
        fetcher=lambda owner_repo, commit: ([], "unauthorized"),
        granularity="repo",
    )
    result = source.discover_result()
    assert result.ok is False
    assert result.partial is True
    assert result.drafts == []
    assert result.diagnostics[0].code == "SOURCE_UNAVAILABLE"
    assert result.diagnostics[0].phase == "SOURCE"


def test_transportless_fetcher_keeps_its_unchanged_semantics():
    # read_surface ships no default transport; wiring that fetcher into the
    # new adapter must degrade exactly like TapSource does.
    source = AgencyAgentsSource(
        "acme/personas",
        commit=COMMIT,
        fetcher=unresolvable_tap_fetcher,
        granularity="repo",
    )
    result = source.discover_result()
    assert result.ok is False and result.partial is True
    assert source.last_error.startswith("unreachable")
    assert "SPEC-002" in result.diagnostics[0].hint


def test_constructor_validates_inputs():
    fetcher = _Fetchers().tree
    with pytest.raises(ValueError):
        AgencyAgentsSource("not-a-repo", commit=COMMIT, fetcher=fetcher)
    with pytest.raises(ValueError):
        AgencyAgentsSource("acme/personas", commit="deadbeef", fetcher=fetcher)
    with pytest.raises(ValueError):
        AgencyAgentsSource(
            "acme/personas", commit=COMMIT, fetcher=fetcher, granularity="tree"
        )
    with pytest.raises(TypeError):
        AgencyAgentsSource(
            "acme/personas", commit=COMMIT, fetcher=fetcher, blob_fetcher="nope"
        )
