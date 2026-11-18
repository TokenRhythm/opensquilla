"""SPEC-002 §5: the bundled adapter reads in-repo SKILL.md manifests.

Discovery is metadata-only (ADR 0007: the market layer must not import the
hub loader), every listing is installable, and a catalog built purely from
BundledSource passes spec-lint.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path

from opensquilla.market.contracts import ArtifactMode
from opensquilla.market.sources import BundledSource, build_catalog, normalize_id

REPO = Path(__file__).resolve().parents[2]


def test_bundled_source_finds_skills():
    source = BundledSource()
    result = source.discover_result()
    assert result.ok and result.drafts
    assert all(d.listing.kind == "skill" for d in result.drafts)
    assert all(d.listing.source.adapter == "bundled" for d in result.drafts)
    names = {d.listing.name for d in result.drafts}
    assert len(names) == len(result.drafts), "bundled ids must be unique"


def test_bundled_id_normalization_shape():
    # normalize_id: kind prefix, lowercase, illegal chars folded to '-',
    # capped at the SPEC-001 §4 128-char id limit (I2).
    assert normalize_id("skill", "Hello World") == "skill.hello-world"
    assert normalize_id("expert", "Foo:Bar Baz") == "expert.foo-bar-baz"
    long_id = normalize_id("skill", "x" * 200)
    assert len(long_id) <= 128
    assert re.match(r"^[a-z0-9][a-z0-9._-]{0,127}$", long_id)


def test_bundled_artifact_is_bundle_digest():
    source = BundledSource()
    result = source.discover_result()
    draft = result.drafts[0]
    artifact = draft.listing.artifact
    assert artifact is not None and artifact.mode is ArtifactMode.BUNDLE
    assert re.fullmatch(r"[0-9a-f]{64}", artifact.sha256)


def test_bundled_catalog_passes_spec_lint(tmp_path: Path):
    source = BundledSource()
    out = tmp_path / "bundled-out"
    summary = build_catalog([source], out, catalog_id="bundled", generated_at="2026-11-17T00:00:00Z")
    assert summary["kept"] == len(source.discover_result().drafts)
    lint = subprocess.run(
        [sys.executable, "_tools/spec_lint.py", str(out / "catalog.json")],
        cwd=REPO, capture_output=True, text=True,
    )
    assert lint.returncode == 0, lint.stdout + lint.stderr
