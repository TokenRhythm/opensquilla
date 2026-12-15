"""Canonical market categories: the normalizer, the facet and the real catalog.

The skill axis is SkillHub's official 13 categories
(``pay-skill`` … ``life-service``); the expert/team axis keeps the numeric
product taxonomy.  The retired ``90-Uncategorized`` bucket is gone: a row
without a usable category is classified from its own
name/summary/description/tags/subCategories (deterministically, first by
keyword score, then ``91-Other`` only when nothing matches), so the facet is a
total partition of the kind scope.

These tests pin the contract implemented by
:mod:`opensquilla.market.categories` and consumed by
:func:`opensquilla.market.read_surface.search_listings`:

* ``normalize_category(kind, raw)`` is total: canonical code -> itself, known
  alias (including the legacy ``S1-…S5-`` codes) -> its bucket, a missing/empty
  value or the retired ``90-Uncategorized`` -> ``91-Other``, anything else
  -> ``91-Other``; the two axes never leak into each other;
* ``resolve_skill_category`` classifies missing rows from their text and keeps
  SkillHub's official order on ties;
* the facet is computed through the same resolution, so every row of the kind
  scope is counted exactly once and every code is canonical -- never raw free
  text -- and the official order is preserved;
* the ``category`` filter folds both sides through the same code, so a
  filter's ``total`` equals that code's facet count;
* the machine's built CLI catalog partitions cleanly, contains no retired
  bucket, and leaves at most a handful of rows in ``91-Other``.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_spec_004 import skill_listing  # noqa: E402

from opensquilla.market import read_surface  # noqa: E402
from opensquilla.market.categories import (  # noqa: E402
    EXPERT_CATEGORY_CODES,
    OTHER_CODE,
    SKILL_CATEGORY_CODES,
    canonical_codes,
    category_order,
    classify_skill,
    normalize_category,
    resolve_category,
    resolve_skill_category,
)
from opensquilla.market.contracts import Listing  # noqa: E402

DESIGN = "01-ProductDesign"
ENGINEERING = "02-Engineering"
GAME_SPATIAL = "03-GameSpatial"
OTHER = OTHER_CODE
RETIRED = "90-Uncategorized"

#: SkillHub's official category order; every skill facet is a subsequence.
OFFICIAL_SKILL_ORDER = (
    "pay-skill",
    "office-efficiency",
    "content-creation",
    "dev-programming",
    "data-analysis",
    "design-media",
    "ai-agent",
    "knowledge-management",
    "business-ops",
    "education",
    "professional",
    "it-ops-security",
    "life-service",
)

#: The kinds whose catalog rows carry a category axis; the real-catalog
#: invariants run once per kind and once over the union scope.  No totals are
#: pinned here: the shipped index is rebuilt from its sources, so the tests
#: assert the partition law, not a snapshot count (report the numbers from the
#: run instead).
_CATEGORY_KINDS = ("expert", "team", "skill")

#: The sparse-corpus tolerance: a handful of rows may genuinely say nothing
#: classifiable, but the retired bucket's 300-row pile must not come back.
MAX_OTHER_IN_REAL_SKILLS = 10


def _listing(listing_id: str, *, kind: str = "expert", category: Any = None) -> Listing:
    payload: dict[str, Any] = {
        "id": listing_id,
        "kind": kind,
        "name": "Category Fixture",
        "summary": "category normalization fixture",
    }
    if category is not None:
        payload["extra"] = {"category": category}
    return skill_listing(sha256="0" * 64, **payload)


def _facet(result: read_surface.ReadOperationResult) -> dict[str, int]:
    return {entry["code"]: entry["count"] for entry in result.categories}


# ---------------------------------------------------------------------------
# taxonomy shape
# ---------------------------------------------------------------------------


def test_the_two_axes_keep_their_codes() -> None:
    assert EXPERT_CATEGORY_CODES == (
        "01-ProductDesign",
        "02-Engineering",
        "03-GameSpatial",
        "04-DataAI",
        "05-MarketingGrowth",
        "06-ContentCreative",
        "07-SalesCommerce",
        "08-FinanceInvestment",
        "09-OperationsHR",
        "10-ProjectQuality",
        "11-SecurityCompliance",
        "12-IndustryConsultant",
        "14-GlobalDevelopment",
        "15-BackToSchool",
    )
    assert SKILL_CATEGORY_CODES == OFFICIAL_SKILL_ORDER
    # the catch-all bucket is not a taxonomy member: it is added on top, and
    # the retired bucket is not offered anywhere.
    assert OTHER not in EXPERT_CATEGORY_CODES + SKILL_CATEGORY_CODES
    assert RETIRED not in EXPERT_CATEGORY_CODES + SKILL_CATEGORY_CODES
    # expert and team answer to one axis; the union scope offers both.
    assert canonical_codes("expert") == canonical_codes("team") == EXPERT_CATEGORY_CODES
    assert canonical_codes("skill") == SKILL_CATEGORY_CODES
    assert set(canonical_codes("")) == set(EXPERT_CATEGORY_CODES + SKILL_CATEGORY_CODES)
    # facet order: official 13 order, catch-all last; the union lists experts
    # then skills.
    assert category_order("skill") == OFFICIAL_SKILL_ORDER + (OTHER,)
    assert category_order("expert") == EXPERT_CATEGORY_CODES + (OTHER,)
    assert category_order("") == EXPERT_CATEGORY_CODES + OFFICIAL_SKILL_ORDER + (OTHER,)


# ---------------------------------------------------------------------------
# normalize_category: aliases, missing, unknown, cross-axis, free text
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "raw", "expected"),
    [
        # the aliases the SPEC-006 addendum names explicitly
        ("expert", "engineering", ENGINEERING),
        ("expert", "design", DESIGN),
        ("expert", "marketing", "05-MarketingGrowth"),
        ("expert", "finance", "08-FinanceInvestment"),
        ("expert", "security", "11-SecurityCompliance"),
        ("skill", "writing", "content-creation"),
        ("skill", "office", "office-efficiency"),
        ("skill", "document", "office-efficiency"),
        ("skill", "coding", "dev-programming"),
        ("skill", "testing", "dev-programming"),
        ("skill", "research", "data-analysis"),
        ("skill", "data-analysis", "data-analysis"),
        ("skill", "media", "content-creation"),
        ("skill", "content", "content-creation"),
        ("skill", "tools", "ai-agent"),
        ("skill", "browser", "ai-agent"),
        ("skill", "search", "ai-agent"),
        # common division tags in the shipped expert/team catalog
        ("expert", "paid-media", "05-MarketingGrowth"),
        ("expert", "specialized", "12-IndustryConsultant"),
        ("expert", "academic", "15-BackToSchool"),
        ("expert", "gis", GAME_SPATIAL),
        ("expert", "spatial-computing", GAME_SPATIAL),
        ("expert", "game-development", GAME_SPATIAL),
        ("expert", "project-management", "10-ProjectQuality"),
        ("expert", "product", DESIGN),
        ("expert", "integrations", ENGINEERING),
        ("expert", "support", "09-OperationsHR"),
        ("team", "engineering", ENGINEERING),
        # common tags in the shipped skill catalog, folded onto the official 13
        ("skill", "productivity", "office-efficiency"),
        ("skill", "办公协同", "office-efficiency"),
        ("skill", "效率工具", "office-efficiency"),
        ("skill", "文档处理", "office-efficiency"),
        ("skill", "知识与学习", "knowledge-management"),
        ("skill", "投资理财", "professional"),
        ("skill", "Design Tools", "design-media"),
        ("skill", "内容创作", "content-creation"),
        # the legacy five-bucket codes stay resolvable as aliases
        ("skill", "S1-OfficeDocs", "office-efficiency"),
        ("skill", "S2-DevCoding", "dev-programming"),
        ("skill", "S3-ResearchAnalysis", "data-analysis"),
        ("skill", "S4-DesignMedia", "design-media"),
        ("skill", "S5-AgentOps", "ai-agent"),
        # an expert-axis code also has a legacy skill alias in the corpus
        ("skill", "08-FinanceInvestment", "professional"),
        ("skill", "10-ProjectQuality", "dev-programming"),
        # free text: per-token resolution when every recognised token agrees
        ("skill", "writing # 分类之一", "content-creation"),
    ],
)
def test_known_tags_fold_into_their_bucket(kind: str, raw: str, expected: str) -> None:
    assert normalize_category(kind, raw) == expected


def test_canonical_codes_are_identities_and_case_folded() -> None:
    for kind in ("expert", "team", "skill"):
        for code in canonical_codes(kind):
            assert normalize_category(kind, code) == code
            assert normalize_category(kind, code.lower()) == code
            assert normalize_category(kind, f"  {code.upper()}  ") == code
    # the catch-all is accepted as itself, so the GUI can filter on the chip
    # the facet reported.
    for kind in ("expert", "skill", ""):
        assert normalize_category(kind, OTHER) == OTHER


@pytest.mark.parametrize("raw", [None, "", "   ", "\t\n"])
def test_missing_or_empty_category_is_other(raw: Any) -> None:
    assert normalize_category("expert", raw) == OTHER
    assert normalize_category("skill", raw) == OTHER


def test_the_retired_bucket_is_gone() -> None:
    # A stored 90 value is *missing* metadata, not a category: the normalizer
    # reaches the catch-all, the filter guard refuses the key (an empty match),
    # and the row is re-classified from its own text on the next index build.
    assert normalize_category("skill", RETIRED) == OTHER
    assert normalize_category("expert", "90-uncategorized") == OTHER
    assert resolve_category("skill", RETIRED) is None
    assert classify_skill(
        name="Excel 表格助手", summary="批量处理表格并生成图表"
    ) == "office-efficiency"


def test_unrecognised_non_empty_category_is_other() -> None:
    assert normalize_category("expert", "quantum basket weaving") == OTHER
    assert normalize_category("skill", "triangle|square") == OTHER
    assert normalize_category("skill", "zzz-unknown") == OTHER
    # conflicting free text never guesses a bucket
    assert normalize_category("skill", "writing coding 啥都干") == OTHER
    # a non-string value is corrupt metadata, not a missing one
    assert normalize_category("skill", 42) == OTHER


def test_axes_do_not_leak_into_each_other() -> None:
    assert normalize_category("expert", "S1-OfficeDocs") == OTHER
    assert normalize_category("skill", "02-Engineering") == OTHER
    # the union scope resolves a shared English word only when both axes agree
    assert normalize_category("", "engineering") == OTHER
    assert normalize_category("", "02-Engineering") == ENGINEERING
    assert normalize_category("", "S1-OfficeDocs") == "office-efficiency"


# ---------------------------------------------------------------------------
# resolve_skill_category: taxonomy first, deterministic text classification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"name": "Excel 表格助手", "summary": "批量处理表格"}, "office-efficiency"),
        (
            {"name": "Kubernetes deploy", "summary": "deploy clusters safely"},
            "it-ops-security",
        ),
        (
            {"name": "技能检查大师", "summary": "skill检查大师 — 检查skill的skill"},
            "ai-agent",
        ),
        (
            {
                "name": "Nuwa",
                "summary": "Distill thinking frameworks from people and generate "
                "runnable persona Skills",
            },
            "ai-agent",
        ),
        ({"name": "投标文件审计", "summary": "投标 招标 合规 审查"}, "professional"),
        (
            {"name": "论文阅读助手", "summary": "research paper literature review"},
            "knowledge-management",
        ),
        ({"name": "Thing", "summary": "does something"}, OTHER),
    ],
)
def test_resolve_skill_category_classifies_from_text(
    fields: dict[str, str], expected: str
) -> None:
    assert resolve_skill_category(**fields) == expected


def test_classify_skill_keeps_the_official_order_on_a_tie() -> None:
    # 'browser' (ai-agent) and 'excel' (office-efficiency) both score 4 in the
    # name; the earlier official category wins.
    assert classify_skill(name="browser excel") == "office-efficiency"


# ---------------------------------------------------------------------------
# facet + filter share the resolution (synthetic listings, no disk)
# ---------------------------------------------------------------------------


def _fixture_rows() -> list[Listing]:
    return (
        [_listing(f"expert.eng.{index}", category="engineering") for index in range(3)]
        + [_listing(f"expert.code.{index}", category=ENGINEERING) for index in range(2)]
        + [_listing("expert.design.0", category="design")]
        + [_listing("expert.unknown.0", category="quantum basket weaving")]
        + [_listing("expert.empty.0")]
        + [_listing("skill.writing.0", kind="skill", category="writing")]
        + [_listing("skill.empty.0", kind="skill", category="")]
        + [_listing("skill.legacy.0", kind="skill", category=RETIRED)]
        + [_listing("skill.conflict.0", kind="skill", category="writing coding 啥都干")]
    )


def test_facet_partitions_the_kind_scope() -> None:
    rows = _fixture_rows()

    experts = read_surface.search_listings("", kind="expert", limit=-1, listings=rows)
    assert _facet(experts) == {DESIGN: 1, ENGINEERING: 5, OTHER: 2}
    assert sum(_facet(experts).values()) == experts.total == 8

    skills = read_surface.search_listings("", kind="skill", limit=-1, listings=rows)
    assert _facet(skills) == {
        "content-creation": 1,
        OTHER: 3,
    }
    assert sum(_facet(skills).values()) == skills.total == 4


def test_facet_keeps_the_official_order() -> None:
    rows = _fixture_rows()
    skills = read_surface.search_listings("", kind="skill", limit=-1, listings=rows)
    assert [entry["code"] for entry in skills.categories] == [
        "content-creation",
        OTHER,
    ]


def test_every_facet_code_filters_back_to_its_own_count() -> None:
    rows = _fixture_rows()
    for kind in ("expert", "team", "skill", ""):
        facet = read_surface.search_listings("", kind=kind, limit=-1, listings=rows)
        scope_total = facet.total
        assert sum(entry["count"] for entry in facet.categories) == scope_total
        for entry in facet.categories:
            filtered = read_surface.search_listings(
                "", kind=kind, category=entry["code"], limit=-1, listings=rows
            )
            assert filtered.total == entry["count"], (kind, entry["code"])
            assert filtered.categories == facet.categories


def test_facet_defence_classifies_old_catalog_rows() -> None:
    """An old catalog row with a missing or free-text category still lands in
    an official bucket when its own name/summary says enough."""

    rows = [
        skill_listing(
            sha256="0" * 64,
            id="skill.excel",
            kind="skill",
            name="Excel 表格助手",
            summary="批量处理表格并生成图表",
        ),
        skill_listing(
            sha256="0" * 64,
            id="skill.unknown",
            kind="skill",
            name="Thing",
            summary="does something",
            extra={"category": "quantum basket weaving"},
        ),
    ]
    result = read_surface.search_listings("", kind="skill", limit=-1, listings=rows)
    assert _facet(result) == {"office-efficiency": 1, OTHER: 1}


def test_filter_folds_a_raw_alias_like_the_facet_does() -> None:
    rows = _fixture_rows()

    alias = read_surface.search_listings(
        "", kind="expert", category="engineering", limit=-1, listings=rows
    )
    canonical = read_surface.search_listings(
        "", kind="expert", category=ENGINEERING, limit=-1, listings=rows
    )
    assert alias.total == canonical.total == 5
    assert {row["id"] for row in alias.data} == {row["id"] for row in canonical.data}


def test_filter_on_the_catch_all_bucket_returns_its_rows() -> None:
    rows = _fixture_rows()

    other = read_surface.search_listings(
        "", kind="skill", category=OTHER, limit=-1, listings=rows
    )
    assert {row["id"] for row in other.data} == {
        "skill.empty.0",
        "skill.legacy.0",
        "skill.conflict.0",
    }

    # the retired bucket is not a filter key: an empty success, not a hit.
    retired = read_surface.search_listings(
        "", kind="skill", category=RETIRED, limit=-1, listings=rows
    )
    assert retired.success is True and retired.total == 0

    # a mistyped key is an empty success, not a hit on the 91 bucket: the
    # filter validates the key with ``resolve_category`` before folding rows.
    unfiltered = read_surface.search_listings("", kind="skill", limit=-1, listings=rows)
    unknown = read_surface.search_listings(
        "", kind="skill", category="no-such-category", limit=-1, listings=rows
    )
    assert unknown.success is True and unknown.total == 0
    assert unknown.categories == unfiltered.categories


def test_resolve_category_only_resolves_recognised_values() -> None:
    """The filter guard: known keys fold, acknowledged free text stays ``None``."""

    assert resolve_category("expert", "engineering") == ENGINEERING
    assert resolve_category("expert", "02-Engineering") == ENGINEERING
    assert resolve_category("skill", "office") == "office-efficiency"
    assert resolve_category("skill", "writing # 分类之一") == "content-creation"
    assert resolve_category("skill", OTHER) == OTHER
    assert resolve_category("skill", RETIRED) is None
    assert resolve_category("skill", None) is None
    assert resolve_category("skill", "  ") is None
    assert resolve_category("expert", "no-such-category") is None
    assert resolve_category("expert", "quantum basket weaving") is None
    # shared English words stay ambiguous across the union scope
    assert resolve_category("", "engineering") is None
    # a non-string value is corrupt metadata, not a filter key
    assert resolve_category("expert", 7) is None


# ---------------------------------------------------------------------------
# the machine's built catalog (CLI ``market index build`` output); skipped on
# a machine without one, so nothing here pins a snapshot count
# ---------------------------------------------------------------------------


#: Environment a developer may export to point the read surfaces at a
#: non-default market home; the installed-catalog test resolves the CLI default
#: with these unset (pytest's own temp state root is one of them).
_HOME_ENV = (
    "OPEN_SQUILLA_HOME",
    "OPENSQUILLA_STATE_DIR",
    "OPENSQUILLA_HOME",
    "OPENSQUILLA_PROFILE",
)


def _installed_catalog_path() -> Path:
    """Locate the machine's built catalog as ``market index build`` would.

    ``tests/conftest.py`` points ``OPENSQUILLA_STATE_DIR`` at a throwaway
    directory so no test touches the user's index, which also hides the real
    one from :func:`read_surface.default_index_path`.  Resolve the market home
    with the overrides removed instead; the caller skips when this machine has
    no index.
    """

    with pytest.MonkeyPatch.context() as patch:
        for name in _HOME_ENV:
            patch.delenv(name, raising=False)
        from opensquilla.market.home import market_home

        return market_home() / "index" / "catalog.json"


@pytest.fixture(scope="module")
def real_catalog() -> list[Listing]:
    path = _installed_catalog_path()
    if not path.is_file():
        pytest.skip(f"no built market index at {path}")
    _catalog, rows, diagnostics, failure = read_surface.load_catalog(path)
    assert failure is None, failure.message
    return rows


@pytest.mark.parametrize("kind", _CATEGORY_KINDS)
def test_real_catalog_scope_is_a_total_partition(
    real_catalog: list[Listing], kind: str
) -> None:
    scope = [row for row in real_catalog if row.kind.value == kind]
    result = read_surface.search_listings("", kind=kind, limit=-1, listings=scope)

    assert result.total == len(scope)
    allowed = set(canonical_codes(kind)) | {OTHER}
    for entry in result.categories:
        assert entry["code"] in allowed, f"raw category leaked: {entry['code']!r}"
        assert entry["code"] != RETIRED
        assert entry["count"] > 0
    # the official order is preserved (only non-empty buckets are reported).
    order = [code for code in category_order(kind) if code in _facet(result)]
    assert [entry["code"] for entry in result.categories] == order
    assert sum(entry["count"] for entry in result.categories) == result.total

    if kind == "skill":
        # the retired bucket used to swallow every uncategorised row; the
        # classifier must leave only genuinely uninformative rows behind.
        assert _facet(result).get(RETIRED, 0) == 0
        assert _facet(result).get(OTHER, 0) <= MAX_OTHER_IN_REAL_SKILLS


@pytest.mark.parametrize("kind", _CATEGORY_KINDS)
def test_real_catalog_every_facet_code_filters_to_its_count(
    real_catalog: list[Listing], kind: str
) -> None:
    scope = [row for row in real_catalog if row.kind.value == kind]
    facet = read_surface.search_listings("", kind=kind, limit=-1, listings=scope)
    for entry in facet.categories:
        filtered = read_surface.search_listings(
            "", kind=kind, category=entry["code"], limit=-1, listings=scope
        )
        assert filtered.total == entry["count"], (kind, entry["code"])
        assert filtered.categories == facet.categories


def test_real_catalog_union_facet_covers_every_row(real_catalog: list[Listing]) -> None:
    result = read_surface.search_listings("", limit=-1, listings=real_catalog)
    assert result.total == len(real_catalog)
    assert sum(entry["count"] for entry in result.categories) == result.total
    allowed = set(canonical_codes("")) | {OTHER}
    assert {entry["code"] for entry in result.categories} <= allowed
    assert RETIRED not in _facet(result)
