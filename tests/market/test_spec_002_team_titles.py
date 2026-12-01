"""Curated team titles: a team card names the function, not the persona name.

The corpus fills ``profession_zh``/``profession_en`` from the same value as the
display name for most teams (39 of 46), so their cards would read "相信光么"
instead of "光模块产业链信号监控专家团".  The override is repo data
(``sources/team_titles.json``) merged by the mapper into
``i18n.*.profession`` for TEAM listings only; name/summary are never rewritten.
"""

from __future__ import annotations

import json
from pathlib import Path

from opensquilla.market.contracts import ListingKind
from opensquilla.market.sources import base
from opensquilla.market.sources.base import map_row_to_listing

TITLES_PATH = Path(base.__file__).with_name(base.TEAM_TITLES_FILENAME)
FUNCTIONAL_SUFFIXES = ("团队", "专家团", "顾问团", "工作室", "研究院")


def _team_payload(raw_id: str, **overrides: str) -> dict[str, str]:
    payload = {
        "id": raw_id,
        "source": "ledger-team",
        "expertType": "team",
        "displayName_zh": "相信光么",
        "displayName_en": "Believe in Light",
        "profession_zh": "相信光么",
        "profession_en": "Believe in Light",
        "desc_zh": "光模块产业链信号监控专家团。主理人 + 6 位成员 Agent 三端采集信号。",
        "desc_en": "Optical module industry chain signal monitoring team.",
        "promptFile": "prompts/team/believeinlight.md",
        "members": "believer-lead[lead] 何光候|He Guanghou|首席光通讯分析师",
    }
    payload.update(overrides)
    return payload


def _map(payload: dict[str, str]) -> dict:
    record = base._row_from_mapping(payload, "teams.csv", 1)
    return map_row_to_listing(record)


# ---------------------------------------------------------------------------
# curated data (the table itself)
# ---------------------------------------------------------------------------


def test_curated_table_is_well_formed():
    raw = json.loads(TITLES_PATH.read_text(encoding="utf-8"))
    assert raw, "the curated title table must not be empty"
    for listing_id, titles in raw.items():
        assert listing_id.startswith("team."), f"{listing_id}: only teams are curated"
        assert set(titles) == {"zh", "en"}, f"{listing_id}: both locales are required"
        zh, en = titles["zh"], titles["en"]
        assert zh == zh.strip() and zh, listing_id
        assert len(zh) <= base.MAX_TEAM_TITLE_LENGTH, f"{listing_id}: zh title too long"
        assert zh.endswith(FUNCTIONAL_SUFFIXES), f"{listing_id}: {zh} is not a profession"
        assert en == en.strip() and en, listing_id
        assert len(en) <= base.MAX_TEAM_TITLE_LENGTH_EN, f"{listing_id}: en title too long"


def test_curated_team_gets_its_profession_title():
    # game development studio: the corpus title is the vendor name, the card
    # should name the function.  (Flagship teams such as believeinlight also
    # carry a clean replica that rewrites name/summary on top of this layer.)
    listing = _map(
        _team_payload(
            "GameDevelopmentStudio",
            displayName_zh="鹏城信息AI专家",
            displayName_en="PCL AI Expert",
            profession_zh="游戏开发工作室",
            profession_en="Game Studio",
        )
    )
    assert listing["id"] == "team.gamedevelopmentstudio"
    assert listing["kind"] == "team"
    # The persona stays the name; the title is curated over the corpus value.
    assert listing["i18n"]["zh"]["name"] == "鹏城信息AI专家"
    assert listing["i18n"]["en"]["name"] == "PCL AI Expert"
    assert listing["i18n"]["zh"]["profession"] == "游戏研发专家团"
    assert listing["i18n"]["en"]["profession"] == "Game Development Expert Team"


def test_uncurated_team_keeps_the_corpus_profession():
    listing = _map(
        _team_payload("UnlistedTeam", profession_zh="数据工程专家团", profession_en="Data Team")
    )
    assert listing["kind"] == "team"
    assert listing["i18n"]["zh"]["profession"] == "数据工程专家团"
    assert listing["i18n"]["en"]["profession"] == "Data Team"
    # An empty corpus profession stays empty: curation never invents a title.
    blank = _map(_team_payload("UnlistedEmpty", profession_zh="", profession_en=""))
    assert "profession" not in blank["i18n"].get("zh", {})
    assert "profession" not in blank["i18n"].get("en", {})


def test_curated_title_survives_the_contract_parser():
    listing = _map(
        _team_payload(
            "GameDevelopmentStudio",
            displayName_zh="鹏城信息AI专家",
            displayName_en="PCL AI Expert",
            profession_zh="游戏开发工作室",
            profession_en="Game Studio",
        )
    )
    parsed, _ = base._parse_listing_payload(dict(listing))
    assert parsed is not None
    assert parsed.localized("profession", "zh") == "游戏研发专家团"
    assert parsed.localized("name", "zh") == "鹏城信息AI专家"


# ---------------------------------------------------------------------------
# merge rules (replace / fallback / teams only)
# ---------------------------------------------------------------------------


def test_override_replaces_the_corpus_profession_only():
    i18n = {
        "zh": {"name": "相信光么", "summary": "摘要", "profession": "相信光么"},
        "en": {"name": "Believe in Light", "profession": "Believe in Light"},
    }
    base._apply_team_title(
        ListingKind.TEAM,
        "team.believeinlight",
        i18n,
        {"team.believeinlight": {"zh": "光模块产业链信号监控专家团"}},
    )
    assert i18n["zh"] == {
        "name": "相信光么",
        "summary": "摘要",
        "profession": "光模块产业链信号监控专家团",
    }
    # A locale with no curated title keeps its corpus profession.
    assert i18n["en"] == {"name": "Believe in Light", "profession": "Believe in Light"}


def test_override_is_skipped_for_non_team_kinds():
    # Even an id collision must not retitle an expert/skill/plugin listing.
    titles = {"team.believeinlight": {"zh": "光模块产业链信号监控专家团"}}
    for kind in (ListingKind.EXPERT, ListingKind.SKILL, ListingKind.PLUGIN):
        i18n: dict = {}
        base._apply_team_title(kind, "team.believeinlight", i18n, titles)
        assert i18n == {}
    # And the mapper keeps an expert's own corpus profession untouched.
    listing = _map(
        _team_payload(
            "BelieveInLight",
            expertType="agent",
            members="",
            profession_zh="UI设计师",
            profession_en="UI Designer",
        )
    )
    assert listing["kind"] == "expert"
    assert listing["i18n"]["zh"]["profession"] == "UI设计师"


def test_override_ignores_unusable_rows():
    too_long = "长" * (base.MAX_TEAM_TITLE_LENGTH + 1)
    too_long_en = "x" * (base.MAX_TEAM_TITLE_LENGTH_EN + 1)
    table = base._normalize_team_title_table(
        {
            "team.long": {"zh": too_long, "en": too_long_en},
            "team.not-a-mapping": "nope",
            "team.blank": {"zh": "   ", "en": ""},
            "team.foreign": {"fr": "Equipe"},
            "team.ok": {"zh": "  数据  分析专家团  ", "en": " Data Analysis Team "},
        }
    )
    assert set(table) == {"team.ok"}
    assert table["team.ok"] == {"zh": "数据 分析专家团", "en": "Data Analysis Team"}
    # A non-mapping document is not a crash either.
    assert base._normalize_team_title_table([]) == {}


def test_overrides_are_loaded_once():
    assert base.team_title_overrides() is base.team_title_overrides()
    assert "team.believeinlight" in base.team_title_overrides()
