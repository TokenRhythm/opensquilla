"""SPEC-002 §2.6 / SPEC-007 §6/§8: every count line must report the exclusion
totals — ``excluded={brand:N,broken:N,dupe:N,curated:N}`` — per source build.

The corpus build (session fixture) is the canonical case; the bundled source
is the no-filter case (persona/skill rows carry nothing to exclude); a tap
fetch failure must report ``partial`` without inventing a count line of zeros
for a source that never produced rows.
"""

from __future__ import annotations

import re
from pathlib import Path

from opensquilla.market.sources import (
    BundledSource,
    LocalSource,
    TapSource,
    build_catalog,
    count_line,
)

REPO = Path(__file__).resolve().parents[2]
CORPUS = REPO / "tests" / "market" / "fixtures" / "corpus"

COUNT_LINE_RE = re.compile(
    r"^excluded=\{brand:(\d+),broken:(\d+),dupe:(\d+),curated:(\d+)\} kept=(\d+)$"
)


def test_corpus_count_line_reports_baseline(corpus_run):
    line = corpus_run["count_line"]
    match = COUNT_LINE_RE.match(line)
    assert match, f"count line malformed: {line!r}"
    brand, broken, dupe, curated, kept = (int(g) for g in match.groups())
    assert (brand, broken, dupe) == (70, 12, 17), line
    assert curated == 0, line  # L-CURATED is opt-in; the fixture excludes none
    assert kept == corpus_run["summary"]["kept"]
    ground = corpus_run["ground"]["counts"]
    assert {"brand": brand, "broken": broken, "dupe": dupe} == {
        "brand": ground["brand"],
        "broken": ground["broken"],
        "dupe": ground["dupe"],
    }


def test_count_line_format_from_summary(corpus_run):
    line = count_line(corpus_run["summary"])
    assert line == corpus_run["count_line"]


def test_bundled_source_count_line_is_zero_exclusions(tmp_path):
    """The bundled source must report the count line with zero exclusions.

    The kept total is derived from the tree instead of a hard-coded number:
    the upstream bundled skill set changes between releases (v0.5.8 ships 11),
    and this test owns the count-line CONTRACT, not the upstream inventory.
    """

    bundled_root = REPO / "src" / "opensquilla" / "skills" / "bundled"
    expected_kept = sum(
        1 for entry in bundled_root.iterdir()
        if entry.is_dir() and (entry / "SKILL.md").is_file()
    )
    summary = build_catalog(
        [BundledSource(root=bundled_root)],
        tmp_path,
        catalog_id="bundled",
        generated_at="2026-11-17T00:00:00Z",
    )
    line = count_line(summary)
    assert expected_kept > 0, "bundled tree unexpectedly empty"
    assert line == f"excluded={{brand:0,broken:0,dupe:0,curated:0}} kept={expected_kept}"
    assert summary["kept"] == expected_kept


def test_tap_partial_failure_has_no_phantom_rows(tmp_path):
    def boom(owner_repo: str, commit: str):
        return [], "network down"


    tap = TapSource("example/skills", commit="0" * 40, fetcher=boom)
    result = tap.discover_result()
    assert result.ok is False and result.partial is True
    # A failed tap contributes zero drafts — never fabricated rows.
    summary = build_catalog(
        [tap], tmp_path, catalog_id="tap", generated_at="2026-11-17T00:00:00Z"
    )
    assert summary["kept"] == 0
    excluded = summary["excluded"]
    assert (excluded["brand"], excluded["broken"], excluded["dupe"]) == (0, 0, 0)



def test_local_and_bundled_catalogs_both_pass_spec_lint(tmp_path):
    # SPEC-002 §5: three sources each produce a spec-lint-clean catalog.
    import json
    import subprocess

    summaries = corpus_run_catalog(tmp_path)
    for name, path in summaries.items():
        proc = subprocess.run(
            ["python", "_tools/spec_lint.py", str(path)],
            cwd=REPO,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"{name} catalog failed lint:\n{proc.stdout}\n{proc.stderr}"
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["listings"], name


def corpus_run_catalog(tmp_path):
    import subprocess

    out_local = tmp_path / "local"
    build_catalog(
        [LocalSource(root=CORPUS)],
        out_local,
        catalog_id="lint-local",
        generated_at="2026-11-17T00:00:00Z",
    )
    out_bundled = tmp_path / "bundled"
    build_catalog(
        [BundledSource(root=REPO / "src" / "opensquilla" / "skills" / "bundled")],
        out_bundled,
        catalog_id="lint-bundled",
        generated_at="2026-11-17T00:00:00Z",
    )
    out_tap = tmp_path / "tap"
    entries = [
        ("skills/omega/SKILL.md", "a" * 40),
        ("skills/pi/SKILL.md", "b" * 40),
    ]
    tap = TapSource(
        "example/tap",
        commit="1" * 40,
        fetcher=lambda owner_repo, commit: (entries, ""),
    )
    build_catalog([tap], out_tap, catalog_id="lint-tap", generated_at="2026-11-17T00:00:00Z")
    return {
        "local": out_local / "catalog.json",
        "bundled": out_bundled / "catalog.json",
        "tap": out_tap / "catalog.json",
    }
