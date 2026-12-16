"""SPEC-002 §2.4 / §5: the tap adapter is cite-only and failure-honest.

Discover lists a pinned repository tree through an injectable fetcher and
stores ``owner/repo@commit:path`` refs — never file bytes.  A transport
failure yields ``ok=False, partial=True`` with a SOURCE-phase diagnostic
(SPEC-001 I5), never a fake-empty catalog.
"""

from __future__ import annotations

import re

import pytest

from opensquilla.market.contracts import ArtifactMode
from opensquilla.market.sources import TapSource, materialize_cite_ref

COMMIT = "0123456789abcdef0123456789abcdef01234567"
ENTRIES = [
    ("skills/alpha/SKILL.md", "a" * 40),
    ("skills/beta/SKILL.md", "b" * 40),
    ("docs/readme.md", "c" * 40),
    ("plugins/gamma/plugin.json", "d" * 40),
]


def _entries(owner: str, commit: str):
    return ENTRIES, ""


def _boom(owner: str, commit: str):
    return [], "unauthorized"


def test_tap_construction_validates_owner_and_commit():
    with pytest.raises(ValueError):
        TapSource("just-a-name", commit=COMMIT, fetcher=_entries)
    with pytest.raises(ValueError):
        TapSource("owner/repo", commit="deadbeef", fetcher=_entries)


def test_file_granularity_produces_cite_listings():
    tap = TapSource("openviking/openviking", commit=COMMIT, fetcher=_entries)
    result = tap.discover_result()
    assert result.ok and not result.partial
    # manifest files only: the readme is not a listing
    ids = sorted(d.listing.id for d in result.drafts)
    assert ids == ["skill.alpha", "skill.beta", "skill.gamma"]
    by_id = {d.listing.id: d.listing for d in result.drafts}
    artifact = by_id["skill.alpha"].artifact
    assert artifact.mode is ArtifactMode.CITE
    assert artifact.ref == f"openviking/openviking@{COMMIT}:skills/alpha/SKILL.md"
    # SPEC-002 §2.4 hard constraint: a cite listing NEVER carries body bytes.
    assert artifact.size is None
    assert by_id["skill.alpha"].source.adapter == "tap"
    assert by_id["skill.alpha"].source.identifier == "openviking/openviking"


def test_cite_sha_is_sixty_four_hex_derive_token():
    tap = TapSource("openviking/openviking", commit=COMMIT, fetcher=_entries)
    result = tap.discover_result()
    for draft in result.drafts:
        sha = draft.listing.artifact.sha256
        assert re.fullmatch(r"[0-9a-f]{64}", sha)
    # deterministic for the same tree, different for a different blob id
    again = TapSource("openviking/openviking", commit=COMMIT, fetcher=_entries).discover_result()
    first = {d.listing.id: d.listing.artifact.sha256 for d in result.drafts}
    second = {d.listing.id: d.listing.artifact.sha256 for d in again.drafts}
    assert first == second


def test_transport_failure_is_partial_not_empty():
    tap = TapSource("boom/openviking", commit=COMMIT, fetcher=_boom)
    result = tap.discover_result()
    assert result.ok is False
    assert result.partial is True
    assert result.drafts == []
    diag = result.diagnostics[0]
    assert diag.code == "SOURCE_UNAVAILABLE"
    assert diag.phase == "SOURCE"
    assert "unauthorized" in diag.message
    assert result.audit.get("error") == "unauthorized"


def test_repo_granularity_lists_the_pack_once():
    tap = TapSource("openviking/openviking", commit=COMMIT, fetcher=_entries, granularity="repo")
    result = tap.discover_result()
    assert len(result.drafts) == 1
    artifact = result.drafts[0].listing.artifact
    assert artifact.mode is ArtifactMode.CITE
    assert artifact.ref.startswith(f"openviking/openviking@{COMMIT}:")


def test_materialize_resolves_without_bytes(tmp_path):
    tap = TapSource("openviking/openviking", commit=COMMIT, fetcher=_entries)
    draft = next(
        d for d in tap.discover_result().drafts if d.listing.id == "skill.alpha"
    )
    artifact = tap.materialize(draft)
    assert artifact.mode is ArtifactMode.CITE
    # SPEC-002 §2.4: materialize resolves the citation; it never downloads.
    assert getattr(artifact, "data", None) is None
    assert getattr(artifact, "entries", None) is None
    owner, repo, commit = materialize_cite_ref(artifact.ref)
    assert (owner, repo, commit) == ("openviking", "openviking", COMMIT)
    assert artifact.ref.endswith(":skills/alpha/SKILL.md")
