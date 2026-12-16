"""market.search additive ``categories`` facet (SPEC-006 §1 addendum).

The GUI's category axis used to be a client-side code table over the
``limit``-capped page: a code whose members all sort past row 50 looked empty
(the ``03-GameSpatial`` first-row-#91 symptom) and every new source or kind
needed a hand-maintained table.  These tests pin the server contract:

* ``search_listings`` returns ``categories`` = ``[{"code", "count"}]`` for the
  canonical ``extra.category`` codes of the request's kind scope, counted
  **before** the ``category`` filter, the query match and the ``limit`` cut;
* the facet is additive -- ``total``/``data`` keep their meaning, every row of
  the scope is counted exactly once (a missing category folds to
  ``91-Other``), and an empty facet is a success;
* the bundled skill corpus feeds the same facet from its own manifest
  (``SKILL.md`` frontmatter ``category`` -> ``extra.category``), so the skill
  kind needs no UI-side mapping.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_spec_004 import skill_listing, write_index  # noqa: E402

from opensquilla.gateway import rpc_market  # noqa: E402
from opensquilla.gateway.rpc import RpcContext  # noqa: E402
from opensquilla.market import categories, read_surface  # noqa: E402
from opensquilla.market.categories import OTHER_CODE  # noqa: E402
from opensquilla.market.contracts import Listing  # noqa: E402
from opensquilla.market.sources import BundledSource  # noqa: E402
from opensquilla.market.sources.base import parse_skill_frontmatter_minimal  # noqa: E402

DESIGN = "01-ProductDesign"
ENGINEERING = "02-Engineering"
GAME_SPATIAL = "03-GameSpatial"
BUNDLED_ROOT = SRC / "opensquilla" / "skills" / "bundled"
# The manifests still declare the legacy product codes; the market axis
# folds them onto the official SkillHub taxonomy at index/search time.
BUNDLED_CATEGORIES = {
    "S1-OfficeDocs": 4,
    "S2-DevCoding": 2,
    "S3-ResearchAnalysis": 2,
    "S4-DesignMedia": 1,
    "S5-AgentOps": 2,
}
BUNDLED_FACET = {
    "office-efficiency": 4,
    "dev-programming": 2,
    "data-analysis": 2,
    "design-media": 1,
    "ai-agent": 2,
}


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("OPEN_SQUILLA_HOME", str(tmp_path))
    return tmp_path


def _listing(
    listing_id: str,
    *,
    kind: str = "expert",
    category: str = "",
    name: str = "Facet Fixture",
) -> Listing:
    payload: dict[str, Any] = {
        "id": listing_id,
        "kind": kind,
        "name": name,
        "summary": "category facet fixture",
    }
    if category:
        payload["extra"] = {"category": category}
    return skill_listing(sha256="0" * 64, **payload)


def _many(prefix: str, count: int, category: str, *, kind: str = "expert") -> list[Listing]:
    return [
        _listing(f"{prefix}-{index:02d}", kind=kind, category=category)
        for index in range(count)
    ]


def _codes(result: read_surface.ReadOperationResult) -> dict[str, int]:
    return {entry["code"]: entry["count"] for entry in result.categories}


def test_facet_counts_a_category_whose_members_all_sort_past_the_page_cut(
    home: Path,
) -> None:
    # 55 design rows fill the page; all 24 GameSpatial rows sort after them,
    # so the reported symptom was an empty tab next to a 79-row total.
    rows = _many("expert.a", 55, DESIGN) + _many("expert.z", 24, GAME_SPATIAL)
    write_index(home, rows)

    page = read_surface.search_listings("", limit=read_surface.SEARCH_LIMIT_DEFAULT)
    assert page.total == 79
    assert len(page.data) == read_surface.SEARCH_LIMIT_DEFAULT
    assert "expert.z-00" not in [row["id"] for row in page.data]
    # the facet still reports the real count of the invisible category
    assert _codes(page) == {DESIGN: 55, GAME_SPATIAL: 24}


def test_facet_describes_the_kind_scope_and_unions_when_kind_is_empty(
    home: Path,
) -> None:
    rows = (
        _many("expert.e", 3, ENGINEERING, kind="expert")
        + _many("expert.d", 2, DESIGN, kind="expert")
        + _many("team.e", 4, ENGINEERING, kind="team")
        + [skill_listing(sha256="0" * 64, id="skill.plain", kind="skill")]
    )
    write_index(home, rows)

    experts = read_surface.search_listings("", kind="expert", limit=-1)
    assert _codes(experts) == {ENGINEERING: 3, DESIGN: 2}
    assert experts.total == 5

    teams = read_surface.search_listings("", kind="team", limit=-1)
    assert _codes(teams) == {ENGINEERING: 4}

    union = read_surface.search_listings("", limit=-1)
    # the codeless skill row is still counted: it folds into 91-Other,
    # so the facet partitions the scope instead of summing to a lower bound
    assert _codes(union) == {ENGINEERING: 7, DESIGN: 2, OTHER_CODE: 1}
    assert union.total == 10

    skills = read_surface.search_listings("", kind="skill", limit=-1)
    assert skills.success is True
    assert _codes(skills) == {OTHER_CODE: 1}
    assert sum(entry["count"] for entry in skills.categories) == skills.total


def test_facet_is_stable_across_the_category_filter_and_the_query(home: Path) -> None:
    rows = _many("expert.d", 3, DESIGN) + _many("expert.z", 2, GAME_SPATIAL)
    write_index(home, rows)

    unfiltered = read_surface.search_listings("", limit=-1)
    filtered = read_surface.search_listings("", category=GAME_SPATIAL, limit=-1)
    assert filtered.total == 2
    assert filtered.categories == unfiltered.categories

    # a category with no rows is an empty success whose facet is still whole
    empty = read_surface.search_listings("", category="99-NoSuchCategory", limit=-1)
    assert empty.success is True and empty.total == 0
    assert empty.categories == unfiltered.categories

    # typing a query narrows rows and total only; the axis stays put
    searched = read_surface.search_listings("Fixture", limit=-1)
    assert searched.total == 5
    assert searched.categories == unfiltered.categories


def test_facet_is_sorted_plain_dicts_and_json_serialisable(home: Path) -> None:
    rows = _many("expert.z", 1, GAME_SPATIAL) + _many("expert.d", 2, DESIGN)
    write_index(home, rows)

    result = read_surface.search_listings("", limit=-1)
    assert [entry["code"] for entry in result.categories] == [DESIGN, GAME_SPATIAL]
    assert all(isinstance(entry, dict) for entry in result.categories)
    payload = result.to_dict()
    assert json.loads(json.dumps(payload))["categories"] == [
        {"code": DESIGN, "count": 2},
        {"code": GAME_SPATIAL, "count": 1},
    ]
    # the facet is additive: existing keys keep their shapes
    assert payload["total"] == 3 and isinstance(payload["data"], list)


def test_rpc_market_search_carries_the_facet_in_the_existing_envelope(home: Path) -> None:
    rows = _many("expert.a", 55, DESIGN) + _many("expert.z", 3, GAME_SPATIAL)
    write_index(home, rows)
    ctx = RpcContext(conn_id="category-facet")
    ctx.market_home = home  # type: ignore[attr-defined]

    envelope = asyncio.run(rpc_market.market_search({"query": ""}, ctx))
    assert set(envelope) == {"ok", "data"}  # no new method, no new envelope key
    assert envelope["ok"] is True
    assert envelope["data"]["total"] == 58
    assert {entry["code"]: entry["count"] for entry in envelope["data"]["categories"]} == {
        DESIGN: 55,
        GAME_SPATIAL: 3,
    }

    filtered = asyncio.run(
        rpc_market.market_search({"query": "", "category": GAME_SPATIAL}, ctx)
    )
    assert filtered["data"]["total"] == 3
    assert filtered["data"]["categories"] == envelope["data"]["categories"]


def test_bundled_skills_declare_their_category_in_the_manifest() -> None:
    # Every bundled skill carries the code in its own SKILL.md frontmatter:
    # the market index has a data source, not a client-side mapping.
    discovered = BundledSource(BUNDLED_ROOT).discover_result()
    assert discovered.ok is True
    assert discovered.diagnostics == []
    assert len(discovered.drafts) == 11

    observed: dict[str, int] = {}
    for draft in discovered.drafts:
        listing = draft.listing
        slug = listing.source.identifier.rsplit("/", 1)[-1]
        meta = parse_skill_frontmatter_minimal(
            (BUNDLED_ROOT / slug / "SKILL.md").read_text(encoding="utf-8")
        )
        assert listing.extra["category"] == meta["category"]
        # the source field is additive: the visible copy is untouched
        assert listing.name == meta["name"]
        assert listing.summary == meta["description"]
        observed[listing.extra["category"]] = observed.get(listing.extra["category"], 0) + 1

    assert observed == BUNDLED_CATEGORIES


def test_bundled_skill_facet_matches_the_offline_catalog(home: Path) -> None:
    from opensquilla.market.sources import build_catalog

    index = home / "market" / "index"
    build_catalog(
        [BundledSource(BUNDLED_ROOT)],
        index,
        catalog_id="facet.example-market",
        generated_at="2026-11-23T00:00:00+00:00",
    )
    result = read_surface.search_listings(
        "", kind="skill", limit=-1, catalog_path=index / "catalog.json"
    )
    assert result.total == 11
    assert _codes(result) == BUNDLED_FACET

    catalog = json.loads((index / "catalog.json").read_text(encoding="utf-8"))
    offline: dict[str, int] = {}
    for row in catalog["listings_inline"]:
        # The offline manifest keeps the product code the source declared;
        # the facet reports the official taxonomy it folds onto.
        code = categories.resolve_skill_category(
            category=(row.get("extra") or {}).get("category") or "",
            name=row.get("name") or "",
            summary=row.get("summary") or "",
            tags=row.get("tags") or [],
        )
        offline[code] = offline.get(code, 0) + 1
    assert _codes(result) == offline
