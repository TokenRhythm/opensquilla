"""Cross-source compatibility matrix for the shipped market adapters.

The three source families read very different corpora and the 058 snapshot
already exercises most of the variance: skill packs are zips whose manifest
may sit at the root or one wrapper directory down and whose metadata field
names drift (``category``/``categories``/``division``/``industry``, ``tags``
vs ``keywords``, English slugs beside Chinese labels and hand-written comment
tails); agency repositories mix persona manifests with documentation trees
that legitimately carry no frontmatter; the local corpus is header-driven CSV.

This matrix pins the contract for every such variant without touching the
machine's real corpus:

* a real sample shape is either loaded with the expected listing fields or
  reported as a concrete diagnostic -- never silently dropped and never a
  crash that aborts the rest of the scan;
* the category axis is one normalizer: every adapter keeps the raw value on
  ``extra.category`` and the read surface folds it through
  :func:`opensquilla.market.categories.resolve_skill_category` (skills) or
  :func:`~opensquilla.market.categories.normalize_category` (other kinds), so
  the facet partitions the kind scope onto the official SkillHub taxonomy and
  every code's filter total equals its facet count (``91-Other`` when nothing
  in the row's own metadata classifies -- there is no ``90`` bucket any more);
* source failures (rate limit, timeout, truncated tree, broken archive) are
  explained in the diagnostic instead of being swallowed.

The optional real-corpus audits at the bottom run only when the matching
``OPENSQUILLA_AUDIT_*`` environment variable points at the audited root; the
default test run stays hermetic.
"""

from __future__ import annotations

import csv
import os
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from opensquilla.market import read_surface  # noqa: E402
from opensquilla.market.categories import (  # noqa: E402
    EXPERT_CATEGORY_CODES,
    OTHER_CODE,
    SKILL_CATEGORY_CODES,
    normalize_category,
)
from opensquilla.market.sources import (  # noqa: E402
    AgencyAgentsSource,
    LocalSource,
    SkillPackSource,
)
from opensquilla.market.sources.frontmatter import (  # noqa: E402
    parse_markdown_frontmatter,
)

COMMIT = "0123456789abcdef0123456789abcdef01234567"


# ---------------------------------------------------------------------------
# fixtures/helpers
# ---------------------------------------------------------------------------


def _write_zip(path: Path, members: dict[str, str | bytes]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, data in members.items():
            raw = data.encode("utf-8") if isinstance(data, str) else data
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, raw)
    return path


def _skill_md(**fields: Any) -> str:
    defaults = {"name": "alpha", "description": "Alpha skill"}
    defaults.update(fields)
    lines = ["---"]
    for key, value in defaults.items():
        if isinstance(value, list):
            lines.append(f"{key}: [{', '.join(str(item) for item in value)}]")
        else:
            lines.append(f"{key}: {value}")
    lines.extend(["---", "", "# Alpha", ""])
    return "\n".join(lines)


def _skill_root(tmp_path: Path) -> Path:
    root = tmp_path / "packs"
    root.mkdir()
    return root


def _skill_listings(drafts) -> list:
    return [draft.listing for draft in drafts]


def _facet(result: read_surface.ReadOperationResult) -> dict[str, int]:
    return {entry["code"]: entry["count"] for entry in result.categories}


def _assert_partition(listings: list, kind: str) -> dict[str, int]:
    result = read_surface.search_listings("", kind=kind, limit=-1, listings=listings)
    facet = _facet(result)
    assert sum(facet.values()) == result.total == len(listings)
    allowed = EXPERT_CATEGORY_CODES if kind != "skill" else SKILL_CATEGORY_CODES
    assert set(facet) <= set(allowed) | {OTHER_CODE}
    for code, count in facet.items():
        filtered = read_surface.search_listings(
            "", kind=kind, category=code, limit=-1, listings=listings
        )
        assert filtered.total == count, (code, count, filtered.total)
    return facet


# ---------------------------------------------------------------------------
# skill packs: manifest discovery and metadata variants
# ---------------------------------------------------------------------------


def test_skill_pack_accepts_root_nested_and_case_variant_manifests(tmp_path: Path):
    root = _skill_root(tmp_path)
    _write_zip(root / "root.zip", {"SKILL.md": _skill_md(name="root-pack")})
    _write_zip(root / "nested.zip", {"inner/SKILL.md": _skill_md(name="nested-pack")})
    _write_zip(root / "legacy.zip", {"Skill.md": _skill_md(name="legacy-pack")})
    result = SkillPackSource(root).discover_result()
    assert result.ok and not result.partial
    by_id = {draft.listing.id: draft for draft in result.drafts}
    assert sorted(by_id) == ["skill.legacy-pack", "skill.nested-pack", "skill.root-pack"]
    assert by_id["skill.nested-pack"].listing.extra["manifest"] == "inner/SKILL.md"
    assert by_id["skill.legacy-pack"].listing.extra["manifest"] == "Skill.md"


def test_skill_pack_prefers_the_shallowest_manifest(tmp_path: Path):
    root = _skill_root(tmp_path)
    _write_zip(
        root / "twice.zip",
        {
            "SKILL.md": _skill_md(name="shallow"),
            "wrapper/SKILL.md": _skill_md(name="deep"),
        },
    )
    result = SkillPackSource(root).discover_result()
    assert [d.listing.id for d in result.drafts] == ["skill.shallow"]
    assert result.drafts[0].listing.extra["manifest"] == "SKILL.md"


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"category": "office"}, "office-efficiency"),
        ({"category": "文档处理"}, "office-efficiency"),
        ({"category": "writing            # 分类之一"}, "content-creation"),
        ({"category": "  S4-DesignMedia  "}, "design-media"),
        ({"category": "08-FinanceInvestment"}, "professional"),
        # An expert-axis canonical code is not a skill bucket: the 91 bucket is
        # the documented landing place for a non-empty value with no fold.
        ({"category": "02-Engineering"}, OTHER_CODE),
        ({"category": "design"}, "design-media"),
        ({"categories": ["design", "media"]}, "design-media"),
        ({"division": "engineering"}, "dev-programming"),
        ({"industry": "finance"}, "professional"),
        ({"category": "情感"}, OTHER_CODE),
        ({"category": ""}, OTHER_CODE),
        ({}, OTHER_CODE),
    ],
)
def test_skill_pack_category_field_matrix(
    tmp_path: Path, fields: dict[str, Any], expected: str
):
    root = _skill_root(tmp_path)
    _write_zip(root / "pack.zip", {"SKILL.md": _skill_md(name="pack", **fields)})
    result = SkillPackSource(root).discover_result()
    assert result.ok and len(result.drafts) == 1
    draft = result.drafts[0]
    raw = (draft.listing.extra or {}).get("category")
    assert normalize_category("skill", raw) == expected
    # the raw value stays on the listing; only the read surface folds it.
    if "category" in fields:
        assert draft.record.view.category == (raw or "")


def test_skill_pack_tags_and_keywords_variants(tmp_path: Path):
    root = _skill_root(tmp_path)
    _write_zip(
        root / "tags.zip",
        {"SKILL.md": _skill_md(name="tags", tags="alpha, beta，gamma；delta")},
    )
    _write_zip(
        root / "keywords.zip",
        {"SKILL.md": _skill_md(name="keywords", keywords=["research", "检索"])},
    )
    result = SkillPackSource(root).discover_result()
    by_id = {d.listing.id: d.listing for d in result.drafts}
    assert by_id["skill.tags"].extra["tags"] == ["alpha", "beta", "gamma", "delta"]
    assert by_id["skill.keywords"].extra["tags"] == ["research", "检索"]


def test_skill_pack_category_facet_and_filter_share_the_normalizer(tmp_path: Path):
    root = _skill_root(tmp_path)
    packs = {
        "office-pack": {"category": "office"},
        "chinese-pack": {"category": "文档处理"},
        "design-pack": {"category": "design"},
        "s2-pack": {"category": "s2-devcoding"},
        "unknown-pack": {"category": "生活服务"},
        "empty-pack": {},
    }
    for index, (name, fields) in enumerate(packs.items()):
        _write_zip(
            root / f"{index}.zip",
            {"SKILL.md": _skill_md(name=name, description="d", **fields)},
        )
    listings = _skill_listings(SkillPackSource(root).discover_result().drafts)
    facet = _assert_partition(listings, "skill")
    # ``unknown-pack`` (``生活服务``) and ``empty-pack`` both land on 91-Other:
    # neither carries a keyword the official taxonomy recognizes.
    assert facet[OTHER_CODE] == 2
    assert facet["office-efficiency"] == 2
    assert facet["dev-programming"] == 1
    assert facet["design-media"] == 1
    # a mistyped filter key stays an empty match instead of the 91 bucket.
    typo = read_surface.search_listings(
        "", kind="skill", category="no-such-code", limit=-1, listings=listings
    )
    assert typo.total == 0


def test_skill_pack_broken_inputs_are_diagnostics_not_crashes(tmp_path: Path):
    root = _skill_root(tmp_path)
    (root / "broken.zip").write_bytes(b"this is not a zip file")
    _write_zip(root / "empty.zip", {"README.md": "no manifest"})
    _write_zip(root / "oversized.zip", {"SKILL.md": "---\nname: big\n---\n" + "x" * 300_000})
    _write_zip(root / "evil.zip", {"SKILL.md": _skill_md(), "../escape.txt": "pwn"})
    _write_zip(root / "alpha-1.zip", {"SKILL.md": _skill_md(name="dual")})
    _write_zip(root / "alpha-2.zip", {"SKILL.md": _skill_md(name="dual")})
    _write_zip(root / "good.zip", {"SKILL.md": _skill_md(name="good")})
    result = SkillPackSource(root).discover_result()
    assert result.ok
    assert [d.listing.id for d in result.drafts] == ["skill.dual", "skill.good"]
    codes = [diag.code for diag in result.diagnostics]
    assert "SKILL_PACK_UNREADABLE" in codes
    assert "SKILL_PACK_MANIFEST_MISSING" in codes
    assert "SKILL_PACK_MANIFEST_UNREADABLE" in codes
    assert "SKILL_PACK_UNSAFE_MEMBER" in codes
    assert "SKILL_PACK_DUPLICATE_ID" in codes
    assert all(diag.blocking is False for diag in result.diagnostics)


# ---------------------------------------------------------------------------
# frontmatter edges: comment-only values and indented comment lines
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "markdown",
    [
        "---\ncategory: # 纯注释\n---\n",
        "---\ncategory:# 纯注释\n---\n",
        "---\ncategory:    # 分类之一\n---\n",
    ],
)
def test_frontmatter_comment_only_value_parses_as_empty(markdown: str):
    metadata = parse_markdown_frontmatter(markdown)
    assert not metadata.get("category")
    assert normalize_category("skill", metadata.get("category")) == OTHER_CODE


def test_frontmatter_comment_only_category_lands_in_other(tmp_path: Path):
    root = _skill_root(tmp_path)
    _write_zip(
        root / "commented.zip",
        {"SKILL.md": _skill_md(name="commented", category="# 分类之一")},
    )
    result = SkillPackSource(root).discover_result()
    assert result.ok and len(result.drafts) == 1
    # The pack source stores the canonical index-time code; a comment-only
    # frontmatter value has nothing to fold, so the row is 91-Other.
    raw = (result.drafts[0].listing.extra or {}).get("category")
    assert raw == OTHER_CODE
    facet = _assert_partition([result.drafts[0].listing], "skill")
    assert facet == {OTHER_CODE: 1}


@pytest.mark.parametrize(
    ("head", "expected"),
    [
        ("description: first line\n  # 注释\n  second line", "first line second line"),
        ("description: >-\n  first line\n  # 注释\n  second line", "first line second line"),
        ("description: |\n  first line\n  # 注释\n  second line", "first line\nsecond line"),
    ],
)
def test_frontmatter_indented_comment_lines_do_not_pollute_scalars(
    head: str, expected: str
):
    markdown = f"---\n{head}\n---\n"
    assert parse_markdown_frontmatter(markdown)["description"] == expected


def test_frontmatter_hash_content_is_never_stripped():
    markdown = (
        "---\n"
        'description: "# keep"\n'
        "title: C# guide\n"
        "homepage: https://example.com/x#frag\n"
        'note: "# keep" # drop tail\n'
        "---\n"
    )
    metadata = parse_markdown_frontmatter(markdown)
    assert metadata == {
        "description": "# keep",
        "title": "C# guide",
        "homepage": "https://example.com/x#frag",
        "note": "# keep",
    }


def test_frontmatter_empty_values_stay_uncategorized():
    for markdown, expected in (
        ("---\ncategory:\n---\n", None),
        ('---\ncategory: ""\n---\n', ""),
    ):
        metadata = parse_markdown_frontmatter(markdown)
        assert metadata["category"] == expected
        assert normalize_category("skill", expected) == OTHER_CODE


# ---------------------------------------------------------------------------
# agency repositories: documentation vs persona manifests
# ---------------------------------------------------------------------------


class _AgencyTree:
    def __init__(self, docs: dict[str, str], *, blob_error: Callable[[str], str] | None = None):
        self.docs = docs
        self.blob_error = blob_error
        self.blob_calls: list[str] = []

    def tree(self, owner_repo: str, commit: str):
        return [(path, f"{index:040x}") for index, path in enumerate(self.docs)], ""

    def blob(self, owner_repo: str, commit: str, blob: str):
        index = int(blob, 16)
        path = list(self.docs)[index]
        self.blob_calls.append(path)
        error = self.blob_error(path) if self.blob_error else ""
        return ("", error) if error else (self.docs[path], "")


def _agency(source_root: _AgencyTree, **kwargs) -> AgencyAgentsSource:
    return AgencyAgentsSource(
        "acme/personas",
        commit=COMMIT,
        fetcher=source_root.tree,
        blob_fetcher=source_root.blob,
        granularity="file",
        **kwargs,
    )


def _persona(name: str, **extra: Any) -> str:
    fields: dict[str, Any] = {"name": name, "description": f"{name} persona"}
    fields.update(extra)
    lines = ["---"]
    for key, value in fields.items():
        if isinstance(value, list):
            lines.append(f"{key}: [{', '.join(value)}]")
        else:
            lines.append(f"{key}: {value}")
    lines.extend(["---", "", f"# {name}"])
    return "\n".join(lines)


def test_agency_documentation_trees_are_skipped_quietly():
    docs = {
        "README.md": "# repo",
        "CONTRIBUTING_zh-CN.md": "guide",
        "SECURITY.md": "policy",
        ".github/PULL_REQUEST_TEMPLATE.md": "template",
        "examples/workflow-startup-mvp.md": "example",
        "strategy/playbooks/phase-1-strategy.md": "playbook",
        "docs/guide.md": "guide",
        "integrations/aider/README.md": "integration",
        "design/ui-designer.md": _persona("UI Designer", category="design"),
        "security/security-architect.md": _persona("Security Architect"),
        "support/support-responder.md": _persona("Support Responder"),
    }
    tree = _AgencyTree(docs)
    result = _agency(tree).discover_result()
    assert result.ok and not result.partial
    assert result.diagnostics == []
    assert result.audit["files"] == 11
    assert result.audit["documentation"] == 8
    assert result.audit["listed"] == 3
    assert result.audit["skipped"] == 0
    assert sorted(d.listing.id for d in result.drafts) == [
        "expert.security-architect",
        "expert.support-responder",
        "expert.ui-designer",
    ]
    # the documentation blobs are never fetched.
    assert sorted(tree.blob_calls) == [
        "design/ui-designer.md",
        "security/security-architect.md",
        "support/support-responder.md",
    ]


def test_agency_same_name_across_divisions_is_an_explained_duplicate():
    docs = {
        "design/ui.md": _persona("UI"),
        "engineering/ui.md": _persona("UI"),
    }
    result = _agency(_AgencyTree(docs)).discover_result()
    assert result.ok
    assert [d.listing.id for d in result.drafts] == ["expert.ui"]
    duplicate = next(d for d in result.diagnostics if d.code == "AGENCY_DUPLICATE_ID")
    assert duplicate.path == "engineering/ui.md"
    assert duplicate.blocking is False


def test_agency_manifest_without_frontmatter_is_a_diagnostic():
    docs = {
        "design/broken.md": "plain prose without frontmatter",
        "design/ok.md": _persona("OK"),
    }
    result = _agency(_AgencyTree(docs)).discover_result()
    assert result.ok and not result.partial
    assert [d.listing.id for d in result.drafts] == ["expert.ok"]
    diag = next(d for d in result.diagnostics if d.code == "AGENCY_FRONTMATTER_INVALID")
    assert diag.path == "design/broken.md"
    assert diag.blocking is False


@pytest.mark.parametrize(
    ("path", "fields", "kind", "raw_category", "expected"),
    [
        (
            "engineering/backend.md",
            {"category": "engineering            # division"},
            "expert",
            "engineering",
            "02-Engineering",
        ),
        ("design/ui.md", {"categories": ["design"]}, "expert", "design", "01-ProductDesign"),
        (
            "finance/analyst.md",
            {"division": "finance"},
            "expert",
            "finance",
            "08-FinanceInvestment",
        ),
        (
            "healthcare/doctor.md",
            {"industry": "healthcare"},
            "expert",
            "healthcare",
            "12-IndustryConsultant",
        ),
        ("marketing/growth.md", {}, "expert", "marketing", "05-MarketingGrowth"),
        (
            "engineering/lead.md",
            {"kind": "team", "members": ["a", "b"]},
            "team",
            "engineering",
            "02-Engineering",
        ),
        ("marketing/squad.md", {"members": "a, b"}, "team", "marketing", "05-MarketingGrowth"),
        ("teams/crew.md", {}, "team", "teams", "91-Other"),
    ],
)
def test_agency_metadata_matrix(path, fields, kind, raw_category, expected):
    docs = {path: _persona("Persona", **fields)}
    result = _agency(_AgencyTree(docs)).discover_result()
    assert result.ok and len(result.drafts) == 1
    listing = result.drafts[0].listing
    assert listing.kind.value == kind
    extra = listing.extra or {}
    assert extra.get("category") == raw_category
    assert normalize_category(kind, extra.get("category")) == expected


@pytest.mark.parametrize(
    ("error", "needle"),
    [
        ("http-403 rate limit exceeded", "rate limit"),
        ("http-404 not found", "pinned commit"),
        ("timeout while reading", "timed out"),
        ("boom", "still lists"),
    ],
)
def test_agency_blob_failures_are_explained(error: str, needle: str):
    docs = {
        "engineering/ok.md": _persona("OK"),
        "engineering/flaky.md": _persona("Flaky"),
    }
    tree = _AgencyTree(docs, blob_error=lambda path: error if "flaky" in path else "")
    result = _agency(tree).discover_result()
    assert result.ok
    assert [d.listing.id for d in result.drafts] == ["expert.ok"]
    diag = next(d for d in result.diagnostics if d.code == "AGENCY_MANIFEST_UNREADABLE")
    assert needle in diag.hint
    assert result.audit["listed"] == 1
    assert result.audit["skipped"] == 1


def test_agency_truncated_tree_is_partial_not_fake_empty():
    source = AgencyAgentsSource(
        "acme/personas",
        commit=COMMIT,
        fetcher=lambda owner_repo, commit: ([], "truncated tree response"),
        granularity="file",
    )
    result = source.discover_result()
    assert result.ok is False and result.partial is True
    assert result.drafts == []
    assert result.diagnostics[0].code == "SOURCE_UNAVAILABLE"
    assert "truncated tree response" in result.diagnostics[0].message


def test_search_limit_cuts_rows_not_totals_or_facet(tmp_path: Path):
    root = _skill_root(tmp_path)
    for index, category in enumerate(["office", "文档处理", ""]):
        _write_zip(
            root / f"{index}.zip",
            {"SKILL.md": _skill_md(name=f"p{index}", category=category)},
        )
    listings = _skill_listings(SkillPackSource(root).discover_result().drafts)
    page = read_surface.search_listings("", kind="skill", limit=1, listings=listings)
    assert page.total == 3 and len(page.data) == 1
    assert sum(entry["count"] for entry in page.categories) == 3
    page = read_surface.search_listings(
        "", kind="skill", category="office", limit=1, listings=listings
    )
    assert page.total == 2 and len(page.data) == 1


# ---------------------------------------------------------------------------
# local CSV corpus
# ---------------------------------------------------------------------------

_LOCAL_HEADER = [
    "source",
    "id",
    "displayName_zh",
    "displayName_en",
    "category",
    "desc_zh",
    "desc_en",
    "visibility",
    "updatedAt",
    "promptFile",
]


def _local_row(row_id: str, category: str, **extra: str) -> dict[str, str]:
    row = {
        "source": "audit-ledger",
        "id": row_id,
        "displayName_zh": f"专家{row_id}",
        "displayName_en": row_id,
        "category": category,
        "desc_zh": "描述",
        "desc_en": "description",
        "visibility": "public",
        "updatedAt": "2026-01-01T00:00:00Z",
        "promptFile": "prompt.md",
    }
    row.update(extra)
    return row


def _local_root(
    tmp_path: Path, rows: list[dict[str, str]], header: list[str] | None = None
) -> Path:
    root = tmp_path / "corpus"
    root.mkdir()
    with (root / "experts.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=header or _LOCAL_HEADER, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    (root / "prompt.md").write_text("body", encoding="utf-8")
    return root


def test_local_source_folds_categories_through_the_same_axis(tmp_path: Path):
    root = _local_root(
        tmp_path,
        [
            _local_row("x-empty", ""),
            _local_row("x-alias", "engineering"),
            _local_row("x-unknown", "生活服务"),
        ],
    )
    result = LocalSource(root=root).discover_result()
    assert result.ok and len(result.drafts) == 3
    facet = _assert_partition([d.listing for d in result.drafts], "expert")
    assert facet == {"02-Engineering": 1, OTHER_CODE: 2}


def test_local_source_tolerates_a_reduced_csv_header(tmp_path: Path):
    header = ["source", "id", "displayName_zh", "category", "visibility", "promptFile"]
    row = {
        "source": "ledger",
        "id": "x1",
        "displayName_zh": "甲",
        "category": "office",
        "visibility": "public",
        "promptFile": "prompt.md",
    }
    root = _local_root(tmp_path, [row], header=header)
    result = LocalSource(root=root).discover_result()
    assert result.ok and len(result.drafts) == 1
    assert result.diagnostics == []
    listing = result.drafts[0].listing
    assert normalize_category("expert", listing.extra.get("category")) == OTHER_CODE


def test_local_source_dedupes_ids_and_reports_the_rule(tmp_path: Path):
    row = _local_row("x1", "")
    root = _local_root(tmp_path, [row, dict(row)])
    result = LocalSource(root=root).discover_result()
    assert result.ok and len(result.drafts) == 1
    assert result.audit["counts"]["dupe"] == 1


def test_local_source_empty_root_is_a_healthy_empty_scan(tmp_path: Path):
    root = tmp_path / "empty"
    root.mkdir()
    result = LocalSource(root=root).discover_result()
    assert result.ok and not result.partial
    assert result.drafts == []
    assert result.audit["counts"]["kept"] == 0


# ---------------------------------------------------------------------------
# optional real-corpus audits (hermetic by default)
# ---------------------------------------------------------------------------


def test_real_skill_pack_corpus_audit():
    root = os.environ.get("OPENSQUILLA_AUDIT_SKILLS_ROOT")
    if not root:
        pytest.skip("set OPENSQUILLA_AUDIT_SKILLS_ROOT to audit the shipped zip corpus")
    result = SkillPackSource(Path(root)).discover_result()
    assert result.ok
    assert result.audit["archives"] == result.audit["listed"] == len(result.drafts)
    assert result.diagnostics == []


def test_real_local_corpus_audit():
    root = os.environ.get("OPENSQUILLA_AUDIT_LOCAL_ROOT")
    if not root:
        pytest.skip("set OPENSQUILLA_AUDIT_LOCAL_ROOT to audit the shipped CSV corpus")
    result = LocalSource(root=Path(root)).discover_result()
    assert result.ok
    assert result.drafts
    listings = [d.listing for d in result.drafts]
    kinds = {listing.kind.value for listing in listings}
    for kind in kinds:
        subset = [listing for listing in listings if listing.kind.value == kind]
        _assert_partition(subset, kind)
