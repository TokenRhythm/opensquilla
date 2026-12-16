"""market.search additive ``category`` filter (SPEC-006 §1 addendum).

The GUI renders its expert/team category axis from index-time
``extra.category`` codes.  Filtering that axis client-side over the
``limit``-capped page leaves a category empty whenever its members sort past
row 50 (the ``03-GameSpatial`` first-row-#91 symptom).  These tests pin the
server-side contract: ``search_listings(category=...)`` filters before the
``limit`` cut and reports ``total`` as the filtered match count, while an
empty category leaves the existing behaviour byte-identical.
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
from opensquilla.market import read_surface  # noqa: E402
from opensquilla.market.contracts import Listing  # noqa: E402

DESIGN = "01-ProductDesign"
ENGINEERING = "02-Engineering"
GAME_SPATIAL = "03-GameSpatial"
DATA_AI = "04-DataAI"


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
    name: str = "Category Fixture",
) -> Listing:
    payload: dict[str, Any] = {
        "id": listing_id,
        "kind": kind,
        "name": name,
        "summary": "category filter fixture",
    }
    if category:
        payload["extra"] = {"category": category}
    return skill_listing(sha256="0" * 64, **payload)


def _many(prefix: str, count: int, category: str, *, kind: str = "expert") -> list[Listing]:
    return [
        _listing(f"{prefix}-{index:02d}", kind=kind, category=category)
        for index in range(count)
    ]


def test_category_filters_before_the_limit_cut(home: Path) -> None:
    # 55 design rows sort first; the three GameSpatial rows land past row 50
    # in the unfiltered ordering — exactly the reported empty-tab shape.
    rows = _many("expert.a", 55, DESIGN) + _many("expert.z", 3, GAME_SPATIAL)
    write_index(home, rows)

    unfiltered = read_surface.search_listings("", limit=read_surface.SEARCH_LIMIT_DEFAULT)
    assert unfiltered.total == 58
    assert len(unfiltered.data) == read_surface.SEARCH_LIMIT_DEFAULT
    unfiltered_ids = [row["id"] for row in unfiltered.data]
    assert "expert.z-00" not in unfiltered_ids  # member sits past the page cut

    filtered = read_surface.search_listings(
        "", category=GAME_SPATIAL, limit=read_surface.SEARCH_LIMIT_DEFAULT
    )
    assert filtered.success is True
    assert filtered.total == 3  # total is the filtered count, not the cap
    assert [row["id"] for row in filtered.data] == [
        "expert.z-00",
        "expert.z-01",
        "expert.z-02",
    ]


def test_category_total_counts_every_match_while_the_page_is_capped(home: Path) -> None:
    rows = _many("expert.c", 55, DATA_AI) + _many("expert.b", 5, ENGINEERING)
    write_index(home, rows)

    filtered = read_surface.search_listings("", category=DATA_AI)
    assert filtered.total == 55
    assert len(filtered.data) == read_surface.SEARCH_LIMIT_DEFAULT
    assert filtered.message == "55 match(es), showing 50"
    # an explicit additive limit still cuts after the filter
    capped = read_surface.search_listings("", category=DATA_AI, limit=7)
    assert capped.total == 55 and len(capped.data) == 7


def test_kind_and_category_combine(home: Path) -> None:
    rows = (
        _many("expert.k", 2, ENGINEERING, kind="expert")
        + _many("team.k", 3, ENGINEERING, kind="team")
        + _many("expert.d", 1, DESIGN, kind="expert")
    )
    write_index(home, rows)

    category_only = read_surface.search_listings("", category=ENGINEERING, limit=-1)
    assert category_only.total == 5
    assert {row["kind"] for row in category_only.data} == {"expert", "team"}

    experts = read_surface.search_listings("", kind="expert", category=ENGINEERING, limit=-1)
    assert experts.total == 2
    assert all(row["kind"] == "expert" for row in experts.data)

    teams = read_surface.search_listings("", kind="team", category=ENGINEERING, limit=-1)
    assert teams.total == 3
    assert all(row["kind"] == "team" for row in teams.data)

    skills = read_surface.search_listings("", kind="skill", category=ENGINEERING, limit=-1)
    assert skills.success is True and skills.data == [] and skills.total == 0


def test_unknown_category_is_an_empty_success(home: Path) -> None:
    write_index(home, _many("expert.u", 3, DESIGN))
    result = read_surface.search_listings("", category="99-NoSuchCategory")
    assert result.success is True
    assert result.data == []
    assert result.total == 0
    assert result.diagnostics == []
    assert result.message == "0 match(es)"


def test_empty_category_keeps_existing_behaviour(home: Path) -> None:
    rows = (
        _many("expert.e", 55, DESIGN)
        + _many("team.e", 2, GAME_SPATIAL, kind="team")
        + [skill_listing(sha256="0" * 64)]  # no extra.category at all
    )
    write_index(home, rows)

    baseline = read_surface.search_listings("", limit=-1)
    explicit_empty = read_surface.search_listings("", category="", limit=-1)
    assert json.dumps(explicit_empty.to_dict(), sort_keys=True) == json.dumps(
        baseline.to_dict(), sort_keys=True
    )
    # a query + kind run is equally untouched by the additive default
    baseline_narrow = read_surface.search_listings("fixture", kind="expert")
    empty_narrow = read_surface.search_listings("fixture", kind="expert", category="")
    assert json.dumps(empty_narrow.to_dict(), sort_keys=True) == json.dumps(
        baseline_narrow.to_dict(), sort_keys=True
    )


def test_rpc_market_search_passes_category_through(home: Path) -> None:
    rows = _many("expert.a", 55, DESIGN) + _many("expert.z", 3, GAME_SPATIAL)
    write_index(home, rows)
    ctx = RpcContext(conn_id="category-filter")
    ctx.market_home = home  # type: ignore[attr-defined]

    unset = asyncio.run(rpc_market.market_search({"query": ""}, ctx))
    assert unset["ok"] is True
    assert unset["data"]["total"] == 58
    assert len(unset["data"]["data"]) == read_surface.SEARCH_LIMIT_DEFAULT

    filtered = asyncio.run(
        rpc_market.market_search({"query": "", "category": GAME_SPATIAL}, ctx)
    )
    assert filtered["ok"] is True
    assert filtered["data"]["total"] == 3
    assert [row["id"] for row in filtered["data"]["data"]] == [
        "expert.z-00",
        "expert.z-01",
        "expert.z-02",
    ]

    missing = asyncio.run(rpc_market.market_search({"category": "99-NoSuchCategory"}, ctx))
    assert missing["ok"] is True
    assert missing["data"]["total"] == 0 and missing["data"]["data"] == []


def test_rpc_category_with_invalid_kind_still_rejects_kind(home: Path) -> None:
    write_index(home, _many("expert.a", 60, DESIGN))
    ctx = RpcContext(conn_id="category-filter")
    ctx.market_home = home  # type: ignore[attr-defined]
    envelope = asyncio.run(
        rpc_market.market_search({"kind": "bogus", "category": DESIGN}, ctx)
    )
    assert envelope["ok"] is False
    assert envelope["data"]["diagnostics"][0]["code"] == "SEARCH_KIND_INVALID"
