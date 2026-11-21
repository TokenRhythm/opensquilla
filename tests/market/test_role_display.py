"""Profession-first expert titles: corpus i18n, search, install display name.

SPEC-002 §3 fills ``i18n.profession`` from the corpus profession columns while
``name`` keeps the persona name (internal identity + fallback); SPEC-006 §1
searches the localized profession tables; SPEC-008 §1/§2 registers experts
under their profession (direction/role) and keeps the persona name in the
persona-file heads.  Team members/lead keep the roster_name chain unchanged.
Neutral demo fixtures only.
"""

from __future__ import annotations

from opensquilla.market import agent_install
from opensquilla.market.contracts import Listing
from opensquilla.market.read_surface import search_listings
from opensquilla.market.sources import LocalSource


def _row(**overrides) -> dict[str, str]:
    row = {
        "source": "demo",
        "id": "demo-ui",
        "expertType": "expert",
        "displayName_zh": "像素君",
        "displayName_en": "Pixel Kid",
        "profession_zh": "UI设计师",
        "profession_en": "UI Designer",
        "desc_zh": "演示界面设计。",
        "desc_en": "Demo interface design.",
        "promptFile": "agents/demo-ui.md",
        "tags_zh": "设计",
        "tags_en": "design",
    }
    row.update(overrides)
    return row


def _listing(**overrides) -> Listing:
    payload = {
        "id": "expert.demo.ui-designer",
        "kind": "expert",
        "name": "Pixel Kid",
        "summary": "Demo interface design.",
        "source": {"adapter": "cite", "identifier": "demo/experts.csv"},
        "description_file": "agents/demo-ui.md",
        "artifact": {
            "mode": "bundle",
            "ref": "agents/demo-ui.md",
            "sha256": "0" * 64,
        },
        "i18n": {
            "en": {"name": "Pixel Kid", "profession": "UI Designer"},
            "zh": {"name": "像素君", "profession": "UI设计师"},
        },
        "license": "MIT",
    }
    payload.update(overrides)
    return Listing.from_payload(payload)


# ---------------------------------------------------------------------------
# SPEC-002 §3: the mapper fills i18n.profession; name stays the persona name
# ---------------------------------------------------------------------------


def test_mapper_fills_profession_i18n_and_keeps_persona_name(tmp_path):
    agents = tmp_path / "agents"
    agents.mkdir()
    for stem in ("demo-ui", "demo-writer"):
        (agents / f"{stem}.md").write_text("---\ndescription: demo\n---\nbody\n", encoding="utf-8")
    rows = [
        _row(),
        _row(
            id="demo-writer",
            displayName_zh="墨墨",
            displayName_en="Ink Ink",
            profession_zh="内容创作专家",
            profession_en="",
            promptFile="agents/demo-writer.md",
        ),
    ]
    drafts = LocalSource(root=tmp_path, records=rows).discover()
    by_id = {draft.listing.id: draft.listing for draft in drafts}
    ui = by_id["expert.demo-ui"]
    assert ui.i18n["zh"]["profession"] == "UI设计师"
    assert ui.i18n["en"]["profession"] == "UI Designer"
    # name remains the persona name (internal identity + title fallback).
    assert ui.i18n["zh"]["name"] == "像素君"
    assert ui.name == "Pixel Kid"
    writer = by_id["expert.demo-writer"]
    assert writer.i18n["zh"]["profession"] == "内容创作专家"
    # empty en column ⇒ no en entry (i18n tables only carry non-empty values).
    assert "profession" not in writer.i18n.get("en", {})


def test_corpus_experts_all_carry_profession_i18n(corpus_run):
    experts = [item for item in corpus_run["listings"] if item["kind"] == "expert"]
    assert experts
    for listing in experts:
        assert listing["i18n"]["zh"]["profession"].strip()
        assert listing["i18n"]["en"]["profession"].strip()
        # persona name still travels beside the profession.
        assert listing["i18n"]["zh"]["name"].strip()


# ---------------------------------------------------------------------------
# SPEC-008 §1/§2: role_display_name profession-first chain
# ---------------------------------------------------------------------------


def test_role_display_name_prefers_profession_chain():
    listing = _listing()
    fm = {
        "profession": {"en": "FM Role", "zh": "FM 角色"},
        "displayName": {"en": "Pixel Kid"},
    }
    assert agent_install.role_display_name(listing, fm, "demo-ui") == "FM Role"
    # no fm profession ⇒ listing i18n en then zh.
    assert (
        agent_install.role_display_name(listing, {"displayName": {"en": "Pixel Kid"}}, "demo-ui")
        == "UI Designer"
    )
    zh_only = _listing(i18n={"zh": {"name": "像素君", "profession": "UI设计师"}})
    assert agent_install.role_display_name(zh_only, {}, "demo-ui") == "UI设计师"
    # no profession anywhere ⇒ persona name fallback (display_name chain).
    no_prof = _listing(i18n={"en": {"name": "Pixel Kid"}, "zh": {"name": "像素君"}})
    assert agent_install.role_display_name(no_prof, {}, "demo-ui") == "Pixel Kid"
    zh_persona = _listing(i18n={"zh": {"name": "像素君"}})
    assert agent_install.role_display_name(zh_persona, {}, "demo-ui") == "像素君"


# ---------------------------------------------------------------------------
# SPEC-008 §2: plan.name = profession, persona-file heads keep persona name
# ---------------------------------------------------------------------------

EXPERT_MD = (
    "---\n"
    "displayName:\n"
    "  en: Pixel Kid\n"
    "  zh: 像素君\n"
    "profession:\n"
    "  en: UI Designer\n"
    "  zh: UI设计师\n"
    "description: Designs demo interfaces.\n"
    "---\n"
    "DEMO-UI-BODY-MARKER\n"
)


def test_plan_expert_registers_profession_and_keeps_persona_heads(tmp_path):
    md = tmp_path / "demo-ui.md"
    md.write_text(EXPERT_MD, encoding="utf-8")
    plan = agent_install._plan_persona(
        listing=_listing(),
        source_id="local:records",
        agent_id="demo-ui",
        md_path=md,
        skill_ids=(),
    )
    assert plan.name == "UI Designer"
    assert plan.persona_name == "Pixel Kid"
    assert "# Pixel Kid — UI Designer" in plan.files["AGENTS.md"]
    assert plan.files["SOUL.md"].startswith("# Pixel Kid\n")
    assert "- **Name:** Pixel Kid" in plan.files["IDENTITY.md"]
    assert "UI Designer" not in plan.files["IDENTITY.md"]


def test_plan_expert_profession_falls_back_to_listing_i18n(tmp_path):
    md = tmp_path / "demo-ui.md"
    md.write_text(
        "---\ndisplayName:\n  en: Pixel Kid\n  zh: 像素君\n---\nDEMO-UI-BODY-MARKER\n",
        encoding="utf-8",
    )
    plan = agent_install._plan_persona(
        listing=_listing(),
        source_id="local:records",
        agent_id="demo-ui",
        md_path=md,
        skill_ids=(),
    )
    assert plan.name == "UI Designer"
    assert plan.persona_name == "Pixel Kid"
    # frontmatter carries no profession: the head keeps the persona name alone.
    assert "# Pixel Kid\n" in plan.files["AGENTS.md"]
    assert "— UI Designer" not in plan.files["AGENTS.md"]


def test_plan_team_member_keeps_roster_name(tmp_path):
    md = tmp_path / "demo-dev.md"
    md.write_text(
        "---\nprofession:\n  en: Developer\ndescription: Implements demo features.\n---\nbody\n",
        encoding="utf-8",
    )
    team = _listing(id="team.demo-squad", kind="team")
    plan = agent_install._plan_persona(
        listing=team,
        source_id="local:records",
        agent_id="demo-dev",
        md_path=md,
        skill_ids=(),
        member_role="member",
        team_listing_id="team.demo-squad",
        lead_agent_id="demo-lead",
        roster_name="Demo Dev",
    )
    # roster_name chain wins even though the frontmatter declares a profession.
    assert plan.name == "Demo Dev"
    assert plan.persona_name == "Demo Dev"
    assert "# Demo Dev — Developer" in plan.files["AGENTS.md"]


# ---------------------------------------------------------------------------
# SPEC-006 §1: search haystack includes the localized profession tables
# ---------------------------------------------------------------------------


def test_search_matches_localized_profession():
    listings = [
        _listing(),
        _listing(
            id="skill.demo-tool",
            kind="skill",
            name="demo-tool",
            i18n={"zh": {"summary": "演示工具。"}},
        ),
    ]
    zh = search_listings("UI设计师", listings=listings)
    assert zh.success
    assert [row["id"] for row in zh.data] == ["expert.demo.ui-designer"]
    # search rows carry the full i18n map, profession included.
    assert zh.data[0]["i18n"]["zh"]["profession"] == "UI设计师"
    en = search_listings("ui designer", listings=listings)
    assert [row["id"] for row in en.data] == ["expert.demo.ui-designer"]
    # persona name still searchable (fallback identity).
    persona = search_listings("像素君", listings=listings)
    assert [row["id"] for row in persona.data] == ["expert.demo.ui-designer"]
    skill = search_listings("demo-tool", listings=listings)
    assert [row["id"] for row in skill.data] == ["skill.demo-tool"]
