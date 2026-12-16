"""SPEC-006 §1 / ADR 0005: the GUI localization contract on the read surface.

Search rows carry the full i18n map so the web cards localize client-side with
the same helper as the info drawer; the bundled skills ship a self-translated
zh summary overlay; ``Listing.localized`` resolves zh and falls back to the base
fields.  Offline: synthetic ``demo.*`` listings, the fixture corpus and the
in-repo ``BundledSource`` -- no gateway boot, no network.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from opensquilla.market import contracts, read_surface  # noqa: E402
from opensquilla.market.contracts import Listing  # noqa: E402
from opensquilla.market.sources import BundledSource  # noqa: E402
from opensquilla.market.sources.bundled_i18n import (  # noqa: E402
    BUNDLED_SKILL_ZH_SUMMARIES,
    bundled_skill_i18n,
)

BUNDLED_SLUGS = {
    "browser-use", "deep-research", "docx", "github", "html-coder",
    "pdf-toolkit", "pptx", "skill-creator", "sub-agent", "visualize", "xlsx",
}


def _persona(
    listing_id: str, kind: str, name: str, summary: str, zh_name: str, zh_summary: str
) -> Listing:
    """A neutral expert/team listing carrying a zh + en i18n table."""

    return Listing.from_payload({
        "id": listing_id,
        "kind": kind,
        "name": name,
        "summary": summary,
        "source": {"adapter": "cite", "identifier": "demo/personas.csv"},
        "description_file": "agents/demo.md",
        "artifact": {"mode": "bundle", "ref": "agents/demo.md", "sha256": "0" * 64},
        "i18n": {
            "zh": {"name": zh_name, "summary": zh_summary},
            "en": {"name": name, "summary": summary},
        },
    })


def test_search_row_carries_full_i18n_map() -> None:
    expert = _persona("expert.demo.reviewer", "expert", "Code Reviewer",
                      "Reviews code", "代码审查员", "按约定审查代码")
    team = _persona("team.demo.squad", "team", "Demo Squad",
                    "A demo team", "演示小队", "一个演示团队")
    result = read_surface.search_listings("", listings=[expert, team], limit=-1)
    assert result.success, [d.code for d in result.diagnostics]
    rows = {row["id"]: row for row in result.data}
    for listing in (expert, team):
        row = rows[listing.id]
        # The row carries the complete map, identical to the info payload box.
        assert row["i18n"] == {tag: dict(fields) for tag, fields in listing.i18n.items()}
        assert row["i18n"]["zh"]["name"]
        assert row["i18n"]["zh"]["summary"]
        # Base fields stay for the en fallback and the search haystack.
        assert row["name"] == listing.name
        assert row["summary"] == listing.summary


def test_search_matches_zh_name_and_summary() -> None:
    expert = _persona("expert.demo.reviewer", "expert", "Code Reviewer",
                      "Reviews code", "代码审查员", "按约定审查代码")
    by_name = read_surface.search_listings("代码审查员", listings=[expert], limit=-1)
    assert [r["id"] for r in by_name.data] == ["expert.demo.reviewer"]
    by_summary = read_surface.search_listings("审查代码", listings=[expert], limit=-1)
    assert [r["id"] for r in by_summary.data] == ["expert.demo.reviewer"]
    # The English base field still matches (case-folded substring).
    by_en = read_surface.search_listings("reviewer", listings=[expert], limit=-1)
    assert [r["id"] for r in by_en.data] == ["expert.demo.reviewer"]


def test_bundled_skills_ship_zh_summary_overlay() -> None:
    drafts = BundledSource().discover_result().drafts
    slugs = {d.listing.source.identifier.split("/")[-1] for d in drafts}
    assert slugs == BUNDLED_SLUGS
    assert len(drafts) == 11
    for draft in drafts:
        listing = draft.listing
        slug = listing.source.identifier.split("/")[-1]
        zh = listing.i18n.get("zh", {})
        assert zh.get("summary"), slug
        assert listing.localized("summary", "zh") == zh["summary"]
        # name stays the slug (untranslated); en falls back to the base summary.
        assert listing.localized("name", "zh") == listing.name
        assert listing.localized("summary", "en") == listing.summary
        assert listing.summary
        assert len(zh["summary"]) <= contracts.MAX_I18N_SUMMARY_LENGTH


def test_bundled_skill_search_row_carries_zh_and_matches_zh_query() -> None:
    listings = [d.listing for d in BundledSource().discover_result().drafts]
    result = read_surface.search_listings("", listings=listings, limit=-1)
    assert result.total == 11
    for row in result.data:
        assert row["i18n"]["zh"]["summary"]
    hits = read_surface.search_listings("浏览器", listings=listings, limit=-1)
    assert "skill.browser-use" in {r["id"] for r in hits.data}


def test_overlay_module_covers_exactly_the_bundled_slugs() -> None:
    assert set(BUNDLED_SKILL_ZH_SUMMARIES) == BUNDLED_SLUGS
    for slug, summary in BUNDLED_SKILL_ZH_SUMMARIES.items():
        assert isinstance(summary, str) and summary.strip()
        assert len(summary) <= contracts.MAX_I18N_SUMMARY_LENGTH
        assert bundled_skill_i18n(slug) == {"zh": {"summary": summary}}
    assert bundled_skill_i18n("not-a-bundled-skill") == {}


def test_listing_localized_prefers_zh_then_base() -> None:
    listing = _persona("expert.demo.reviewer", "expert", "Code Reviewer",
                       "Reviews code", "代码审查员", "按约定审查代码")
    assert listing.localized("name", "zh") == "代码审查员"
    assert listing.localized("summary", "zh") == "按约定审查代码"
    assert listing.localized("name", "en") == "Code Reviewer"
    assert listing.localized("name", "fr") == "Code Reviewer"  # ADR 0005 fallback
    assert listing.localized("name") == "Code Reviewer"


def test_corpus_search_rows_carry_zh_name(corpus_run) -> None:
    # Every expert/team row in the fixture corpus localizes: the search row
    # must surface the zh name the cards render (SPEC-002 §3 i18n box).
    listings = [Listing.from_payload(payload) for payload in corpus_run["listings"]]
    result = read_surface.search_listings("", listings=listings, limit=-1)
    assert result.total == len(listings)
    for row in result.data:
        assert row["i18n"].get("zh", {}).get("name"), row["id"]
