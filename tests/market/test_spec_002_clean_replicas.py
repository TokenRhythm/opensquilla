"""Clean replicas: flagged corpus rows are swapped for repo-authored copies.

The audit (round 5, t5) marks corpus rows whose card identity is a company,
product or persona brand.  Rows that still work without the brand get an
authored replica under ``sources/clean_replicas/``: same id, same role
structure, de-branded name/summary/profession and prompt body.  The builder
overlays it at index level (``extra.provenance.replica`` records the swap), so
the corpus itself is never edited and an unflagged row stays byte-identical.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace

from opensquilla.market import agent_install
from opensquilla.market.sources import base
from opensquilla.market.sources.base import map_row_to_listing

MANIFEST_PATH = Path(base.__file__).with_name(base.CLEAN_REPLICAS_FILENAME)
REPLICA_DIR = Path(base.__file__).with_name(base.CLEAN_REPLICA_DIR)
TEXT_FIELDS = ("name", "summary", "profession")
#: Brand/persona nouns the audit flagged.  A replica must not mention them in
#: any card field or in its prompt body (the neutrality test covers the rest).
ENTITY_TOKENS = (
    "FBSir",
    "Qclaw",
    "ChaoGeek",
    "EdgeOne",
    "TanYuan",
    "SkillHub",
    "MAI Deal",
    "相信光么",
    "苍何",
    "花叔",
    "组小学",
    "独董会",
    "刺桐说",
    "万得",
    "剑桥",
)


def _table() -> dict[str, dict]:
    return base.clean_replica_overrides()


def _manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def _payload(raw_id: str, **overrides: str) -> dict[str, str]:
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
        "promptFile": "/plugins/believe-in-light/agents/believe-in-light-team-lead.md",
        "avatar": "/avatars/BelieveInLight.png",
        "tags_zh": "光模块,信号链",
        "plugin": "believe-in-light",
        "quickPrompts_zh": "扫一遍光模块产业链信号",
        "members": (
            "believe-in-light-team-lead[lead] 何光候|He Guanghou|首席光通讯分析师"
            "|/plugins/believe-in-light/agents/believe-in-light-team-lead.md"
            "||causal-verifier[agent] 因果链验证员|Causal Verifier|因果链验证员"
            "|/plugins/believe-in-light/agents/causal-verifier.md"
        ),
    }
    payload.update(overrides)
    return payload


def _map(payload: dict[str, str]) -> dict:
    raw = dict(payload)
    raw["id"] = payload["id"].split(".", 1)[-1]
    record = base._row_from_mapping(raw, "teams.csv", 1)
    return map_row_to_listing(record)


def _entity_pattern(token: str) -> re.Pattern[str]:
    if token.isascii():
        return re.compile(rf"(?<![A-Za-z]){re.escape(token)}(?![A-Za-z])", re.IGNORECASE)
    return re.compile(re.escape(token))


def _prompt_text(entry: dict) -> str:
    files = [REPLICA_DIR / str(entry["prompt"]).split("/", 1)[1]]
    files += [
        REPLICA_DIR / str(member["prompt"]).split("/", 1)[1]
        for member in (entry.get("members") or {}).values()
    ]
    return "\n".join(path.read_text(encoding="utf-8") for path in files)


def test_manifest_is_well_formed() -> None:
    entries = _manifest()["entries"]
    assert len(entries) == 32
    assert set(entries) == set(_table())
    for listing_id, entry in entries.items():
        assert listing_id.startswith(("expert.", "team.")), listing_id
        assert entry["kind"] in {"expert", "team"}, listing_id
        assert set(entry) <= {
            "kind",
            "name",
            "profession",
            "summary",
            "prompt",
            "source_file",
            "members",
        }, listing_id
        for field in TEXT_FIELDS:
            pairs = entry[field]
            assert set(pairs) == {"zh", "en"}, (listing_id, field)
            assert all(text.strip() for text in pairs.values()), (listing_id, field)
        prompt = REPLICA_DIR / entry["prompt"].split("/", 1)[1]
        assert entry["prompt"].startswith(f"{base.CLEAN_REPLICA_DIR}/")
        assert prompt.is_file(), prompt
        for ref, member in (entry.get("members") or {}).items():
            member_prompt = REPLICA_DIR / member["prompt"].split("/", 1)[1]
            assert member_prompt.is_file(), member_prompt
            assert member["name"].strip() and member["profession"].strip(), (listing_id, ref)


def test_flagged_team_is_replaced_field_by_field() -> None:
    payload = _map(_payload("team.believeinlight"))
    assert payload["id"] == "team.believeinlight"
    assert payload["kind"] == "team"
    assert payload["name"] == "Optical Module Industry Chain Signal Monitoring Team"
    assert payload["summary"].startswith("Optical module")
    assert payload["i18n"]["zh"]["name"] == "光模块产业链信号监控专家团"
    assert payload["i18n"]["zh"]["profession"] == "光模块产业链信号监控专家团"
    assert payload["i18n"]["en"]["profession"] == (
        "Optical Module Industry Chain Signal Monitoring Team"
    )
    assert payload["description_file"] == "clean_replicas/team-believeinlight.md"
    assert payload["prompt_ref"] == "clean_replicas/team-believeinlight.md"
    assert "artifact" not in payload  # re-stamped from the replica file
    assert "avatars" not in payload
    assert "tags" not in payload
    extra = payload["extra"]
    assert "plugin" not in extra
    assert "quick_prompts" not in extra
    assert extra["provenance"]["replica"] == {
        "of": "team.believeinlight",
        "curated": base.CLEAN_REPLICAS_FILENAME,
    }
    assert payload["provenance"]["maintained_by"] == "community replica"
    roster = {member["ref"]: member for member in extra["members"]}
    lead = roster["lightchain-lead"]  # the corpus ref is renamed in the replica
    assert lead["name"] == "首席光通讯分析师"
    assert lead["profession"] == "首席光通讯分析师"
    assert lead["prompt_file"].startswith("clean_replicas/team-believeinlight--")
    assert "avatar" not in lead
    assert roster["causal-verifier"]["name"] == "因果链验证员"


def test_unflagged_row_keeps_the_corpus_identity() -> None:
    payload = _map(
        _payload(
            "team.aidatacopilot",
            displayName_zh="智数分析专家团",
            displayName_en="Data Copilot Team",
            profession_zh="智数分析专家团",
            profession_en="Data Copilot Team",
            desc_zh="把数据问题拆成可执行分析步骤。",
            desc_en="Turn data questions into analysis steps.",
            promptFile="/plugins/data-copilot/agents/team-lead.md",
            avatar="/avatars/DataCopilot.png",
            tags_zh="数据分析",
            plugin="data-copilot",
            quickPrompts_zh="分析这张表",
            members="",
        )
    )
    assert payload["name"] == "Data Copilot Team"
    assert payload["i18n"]["zh"]["profession"] == "智数分析专家团"
    assert payload["description_file"] == "plugins/data-copilot/agents/team-lead.md"
    assert payload["avatars"] == ["avatars/DataCopilot.png"]
    assert payload["tags"] == ["数据分析"]
    assert payload["extra"]["plugin"] == "data-copilot"
    assert payload["extra"]["quick_prompts"] == ["分析这张表"]
    assert "replica" not in payload["extra"].get("provenance", {})
    assert payload["provenance"]["maintained_by"] == ""


def test_only_flagged_ids_are_touched() -> None:
    assert "team.aidatacopilot" not in _table()
    assert "expert.aidatacopilot" not in _table()
    assert _table()["expert.maidealadvisor"]["kind"] == "expert"
    expert = _map(
        _payload(
            "expert.aidatacopilot",
            expertType="agent",
            displayName_zh="数据副驾",
            displayName_en="Data Copilot",
            profession_zh="数据分析师",
            profession_en="Data Analyst",
            promptFile="/plugins/data-copilot/agents/expert.md",
            members="",
        )
    )
    assert expert["kind"] == "expert"
    assert expert["name"] == "Data Copilot"
    assert "replica" not in expert["extra"].get("provenance", {})
    flagged = _map(
        _payload(
            "expert.maidealadvisor",
            expertType="agent",
            displayName_zh="并购交易助手",
            displayName_en="M&A Deal Assistant",
            profession_zh="并购交易全流程顾问",
            profession_en="End-to-End M&A Deal Advisor",
            promptFile="/plugins/mai-deal-advisor/agents/mai-deal-advisor.md",
            members="",
        )
    )
    assert flagged["name"] == "M&A Deal Advisor"
    assert flagged["description_file"].startswith("clean_replicas/")


def test_replica_fields_and_prompts_are_entity_free() -> None:
    for listing_id, entry in _manifest()["entries"].items():
        fields = " ".join(
            text for field in TEXT_FIELDS for text in entry[field].values()
        )
        prompt = _prompt_text(entry)
        for token in ENTITY_TOKENS:
            pattern = _entity_pattern(token)
            assert not pattern.search(fields), (listing_id, token, "fields")
            assert not pattern.search(prompt), (listing_id, token, "prompt")


def test_replica_prompts_keep_the_role_structure() -> None:
    for listing_id, entry in _manifest()["entries"].items():
        lead_file = REPLICA_DIR / entry["prompt"].split("/", 1)[1]
        lead = lead_file.read_text(encoding="utf-8")
        assert lead.startswith("---\n"), lead_file
        assert f' zh: "{entry["profession"]["zh"]}"' in lead, lead_file
        assert len(lead) > 200, lead_file
        for ref, member in (entry.get("members") or {}).items():
            path = REPLICA_DIR / member["prompt"].split("/", 1)[1]
            text = path.read_text(encoding="utf-8")
            clean_ref = member.get("ref") or ref
            assert f"\nname: {clean_ref}\n" in text, (listing_id, ref)
            assert f' zh: "{member["profession"]}"' in text, (listing_id, ref)
            assert len(text) > 100, path


def test_team_replicas_agree_with_the_curated_team_titles() -> None:
    titles = base.team_title_overrides()
    overlap = set(titles) & set(_table())
    assert overlap  # the two curation layers do meet
    for listing_id in overlap:
        assert _table()[listing_id]["profession"] == titles[listing_id]


def test_digest_comes_from_the_replica_file() -> None:
    expected = hashlib.sha256(
        (REPLICA_DIR / "team-believeinlight.md").read_bytes()
    ).hexdigest()
    draft = SimpleNamespace(record=object(), listing=SimpleNamespace(id="team.believeinlight"))
    assert base._digest_for(draft, []) == expected


def test_package_replica_dir_resolves_at_install_time(tmp_path: Path) -> None:
    roots = agent_install._source_roots(tmp_path)
    assert Path(base.__file__).parent in roots
