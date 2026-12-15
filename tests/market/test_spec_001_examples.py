"""SPEC-001 §8 acceptance: the shipped examples must lint clean, per field.

Golden sets under ``specs/examples`` are validated by the stdlib-only
``_tools/spec_lint.py``; the ``broken/`` corpus must fail with *exactly one*
field-targeted finding per file, which is what "fails broken samples per
field" means contractually.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _tools import spec_lint  # noqa: E402

EXAMPLES_DIR = REPO_ROOT / "specs" / "examples"
BROKEN_DIR = EXAMPLES_DIR / "broken"

# token after ``broken-`` in the file name -> the lint code it must trigger.
TARGETED_BY_TOKEN = {
    "id-uppercase": "LISTING_ID_INVALID",
    "name-missing": "LISTING_NAME_MISSING",
    "summary-too-long": "LISTING_SUMMARY_TOO_LONG",
    "adapter-registry": "LISTING_SOURCE_ADAPTER_INVALID",
    "artifact-sha256-upper": "LISTING_ARTIFACT_SHA256_INVALID",
    "cite-ref-unpinned": "LISTING_ARTIFACT_REF_UNPINNED",
    "artifact-bundle-no-url": "LISTING_ARTIFACT_URL_MISSING",
    "extra-brand-mention-str": "LISTING_EXTRA_BRAND_MENTION_INVALID",
    "i18n-lang-tag": "LISTING_I18N_LANG_INVALID",
    "install-not-list": "LISTING_INSTALL_INVALID",
    "avatars-absolute": "LISTING_PATH_INVALID",
    "kind-persona": "LISTING_KIND_INVALID",
    "version-too-long": "LISTING_VERSION_TOO_LONG",
    "risk-level-unknown": "LISTING_RISK_LEVEL_INVALID",
    "signature-missing": "CATALOG_SIGNATURE_MISSING",
    "count-mismatch": "CATALOG_COUNT_MISMATCH",
    "shard-path-escape": "CATALOG_SHARD_PATH_INVALID",
    "shard-sha256-short": "CATALOG_SHARD_SHA256_INVALID",
    "generated-at-no-tz": "CATALOG_GENERATED_AT_INVALID",
    "schema-version-zero": "CATALOG_SCHEMA_VERSION_UNSUPPORTED",
    "half-written": "JSON_INVALID",
}


def golden_files() -> list[Path]:
    """The SPEC-001 demo set: demo.catalog.json + demo.*.shard.json.

    Other JSON files may live beside them (e.g. a SPEC-003 plugin manifest);
    they are not catalogs or shards and belong to their own tests.
    """

    return sorted(EXAMPLES_DIR.glob("demo.*.json"))


def broken_files() -> list[Path]:
    """SPEC-001 catalog/listing samples (``<owner>.broken-*.json``).

    A sibling task keeps its own negative corpus in the same directory
    (``plugin-broken-*.json`` for SPEC-003); the dashed name never matches
    this dotted pattern, so the two corpora stay independent.
    """

    return sorted(
        path
        for path in BROKEN_DIR.glob("*.broken-*.json")
        if path.stem.split(".", 1)[0] in {"catalog", "skill", "plugin"}
    )


# ---------------------------------------------------------------------------
# Golden corpus
# ---------------------------------------------------------------------------


def test_examples_dir_exists_with_a_catalog_envelope_and_shards() -> None:
    names = {path.name for path in golden_files()}
    assert "demo.catalog.json" in names
    shard_names = {n for n in names if n.endswith(".shard.json")}
    assert {
        "demo.skill.shard.json",
        "demo.plugin.shard.json",
        "demo.expert.shard.json",
    } <= shard_names


@pytest.mark.parametrize("path", golden_files(), ids=lambda p: p.name)
def test_golden_example_lints_clean(path: Path) -> None:
    report = spec_lint.lint_file(path, root=EXAMPLES_DIR)
    assert report.findings == []


def test_golden_examples_parse_through_the_contracts_module() -> None:
    """The pydantic-style model and the linter must agree on the golden docs."""

    from opensquilla.market.contracts import Catalog, Listing

    catalog = Catalog.from_payload(
        json.loads((EXAMPLES_DIR / "demo.catalog.json").read_text(encoding="utf-8"))
    )
    assert catalog.signature is None
    assert catalog.listing_count == 4
    kinds = {shard.kind for shard in catalog.shards}
    assert kinds == {"skill", "plugin", "expert"}

    for shard in ("skill", "plugin", "expert"):
        payload = json.loads(
            (EXAMPLES_DIR / f"demo.{shard}.shard.json").read_text(encoding="utf-8")
        )
        for item in payload["listings"]:
            Listing.from_payload(item)  # must not raise


def test_envelope_shard_counts_match_the_shard_documents() -> None:
    catalog = json.loads((EXAMPLES_DIR / "demo.catalog.json").read_text(encoding="utf-8"))
    for shard in catalog["shards"]:
        doc = json.loads((EXAMPLES_DIR / Path(shard["path"]).name).read_text(encoding="utf-8"))
        assert doc["count"] == len(doc["listings"]) == shard["count"]


def test_cite_listing_uses_a_pinned_40_hex_commit() -> None:
    doc = json.loads((EXAMPLES_DIR / "demo.skill.shard.json").read_text(encoding="utf-8"))
    cited = next(item for item in doc["listings"] if item["artifact"]["mode"] == "cite")
    ref = cited["artifact"]["ref"]
    assert spec_lint.CITE_REF_RE.match(ref), ref


# ---------------------------------------------------------------------------
# Broken corpus
# ---------------------------------------------------------------------------


def test_broken_corpus_is_present() -> None:
    assert broken_files(), "specs/examples/broken must hold the negative corpus"


def test_broken_corpus_covers_the_declared_fields() -> None:
    tokens = {path.stem.split("broken-", 1)[1] for path in broken_files()}
    assert tokens == set(TARGETED_BY_TOKEN), (
        "broken corpus drifted: "
        f"missing {sorted(set(TARGETED_BY_TOKEN) - tokens)}, "
        f"unknown {sorted(tokens - set(TARGETED_BY_TOKEN))}"
    )


@pytest.mark.parametrize("path", broken_files(), ids=lambda p: p.name)
def test_broken_example_fails_on_its_targeted_field(path: Path) -> None:
    report = spec_lint.lint_file(path, root=EXAMPLES_DIR)
    assert len(report.findings) == 1, [f.field for f in report.findings]
    finding = report.findings[0]
    token = path.stem.split("broken-", 1)[1]
    assert finding.code == TARGETED_BY_TOKEN[token]
    if token != "half-written":
        assert finding.field not in {"<root>", "<file>", "<json>"}, finding.field
    assert finding.file.endswith(".json") and finding.file != path.name


def test_broken_corpus_stays_out_of_the_default_golden_run() -> None:
    report, broken_sets = spec_lint.lint_example_dir(EXAMPLES_DIR)
    # This task owns the demo.* set; sibling tasks may add their own example
    # sets (e.g. a SPEC-003 manifest) which are theirs to judge.
    demo_findings = [f for f in report.findings if f.file.startswith("demo.")]
    assert demo_findings == []
    assert broken_sets == [] or all(".broken" in name for name in broken_sets)


# ---------------------------------------------------------------------------
# CLI behaviour (SPEC-006 §3 exit codes)
# ---------------------------------------------------------------------------


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "_tools" / "spec_lint.py"), *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )


def test_cli_zero_on_the_golden_corpus() -> None:
    # The default run is SPEC-001's owned acceptance set only (demo.* files;
    # foreign example docs are excluded by the owner convention, see
    # _discover_owned_sets), so it must be green as-is.
    proc = run_cli()
    assert proc.returncode == 0, proc.stderr
    assert "conform to SPEC-001" in proc.stdout


def test_cli_one_on_a_broken_sample() -> None:
    proc = run_cli("specs/examples/broken/skill.broken-id-uppercase.json")
    assert proc.returncode == 1
    assert "LISTING_ID_INVALID" in proc.stderr
    assert "listings[0].id" in proc.stderr
