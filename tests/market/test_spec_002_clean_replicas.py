"""Clean replicas: flagged corpus rows are swapped for repo-authored copies.

The audit (round 5, t5) marks corpus rows whose card identity is a company,
product or persona brand.  Rows that still work without the brand get an
authored replica carried by ``sources/clean_replicas.json``: ``entries`` holds
the de-branded name/summary/profession, and the top-level ``bodies`` map holds
each prompt body under its ``clean_replicas/...`` ref (no loose markdown ships
in the package).  The builder overlays it at index level
(``extra.provenance.replica`` records the swap), so the corpus itself is never
edited and an unflagged row stays byte-identical.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from opensquilla.market import agent_install
from opensquilla.market.contracts import ArtifactMode
from opensquilla.market.sources import base
from opensquilla.market.sources.base import map_row_to_listing

SOURCES_DIR = Path(base.__file__).parent
MANIFEST_PATH = SOURCES_DIR / base.CLEAN_REPLICAS_FILENAME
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


def _bodies() -> dict[str, str]:
    return _manifest()["bodies"]


def _body(ref: str) -> str:
    return _bodies()[ref]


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
    bodies = _bodies()
    refs = [str(entry["prompt"])]
    refs += [
        str(member["prompt"])
        for member in (entry.get("members") or {}).values()
    ]
    return "\n".join(bodies[ref] for ref in refs)


def test_manifest_is_well_formed() -> None:
    manifest = _manifest()
    entries = manifest["entries"]
    bodies = manifest["bodies"]
    assert manifest["version"] == 1
    assert len(entries) == 32
    assert set(entries) == set(_table())
    referenced: set[str] = set()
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
        assert entry["prompt"].startswith(f"{base.CLEAN_REPLICA_DIR}/")
        referenced.add(entry["prompt"])
        for ref, member in (entry.get("members") or {}).items():
            referenced.add(member["prompt"])
            assert member["name"].strip() and member["profession"].strip(), (listing_id, ref)
    assert len(bodies) == 81
    assert set(bodies) == referenced
    for ref, text in bodies.items():
        assert ref.startswith(f"{base.CLEAN_REPLICA_DIR}/"), ref
        assert isinstance(text, str) and text.startswith("---\n"), ref
    assert not (SOURCES_DIR / base.CLEAN_REPLICA_DIR).exists()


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
    bodies = _bodies()
    for listing_id, entry in _manifest()["entries"].items():
        lead_ref = entry["prompt"]
        lead = bodies[lead_ref]
        assert lead.startswith("---\n"), lead_ref
        assert f' zh: "{entry["profession"]["zh"]}"' in lead, lead_ref
        assert len(lead) > 200, lead_ref
        for ref, member in (entry.get("members") or {}).items():
            member_ref = member["prompt"]
            text = bodies[member_ref]
            clean_ref = member.get("ref") or ref
            assert f"\nname: {clean_ref}\n" in text, (listing_id, ref)
            assert f' zh: "{member["profession"]}"' in text, (listing_id, ref)
            assert len(text) > 100, member_ref


def test_team_replicas_agree_with_the_curated_team_titles() -> None:
    titles = base.team_title_overrides()
    overlap = set(titles) & set(_table())
    assert overlap  # the two curation layers do meet
    for listing_id in overlap:
        assert _table()[listing_id]["profession"] == titles[listing_id]


def test_digest_comes_from_the_container_body() -> None:
    expected = hashlib.sha256(
        _body("clean_replicas/team-believeinlight.md").encode("utf-8")
    ).hexdigest()
    draft = SimpleNamespace(record=object(), listing=SimpleNamespace(id="team.believeinlight"))
    assert base._digest_for(draft, []) == expected


def test_package_replica_dir_resolves_at_install_time(tmp_path: Path) -> None:
    roots = agent_install._source_roots(tmp_path)
    assert Path(base.__file__).parent in roots


def _reset_replica_caches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base, "_clean_replica_cache", None)
    monkeypatch.setattr(base, "_clean_replica_body_cache", None)
    monkeypatch.setattr(base, "_clean_replica_files", None)


def test_bodies_materialize_byte_for_byte(monkeypatch, tmp_path: Path) -> None:
    _reset_replica_caches(monkeypatch)
    monkeypatch.setattr(base, "_clean_replica_spool", tmp_path)
    bodies = base.clean_replica_bodies()
    assert bodies == _bodies()
    for ref, text in bodies.items():
        path = base.clean_replica_file(ref)
        assert path is not None and path.is_file(), ref
        assert path.parent == tmp_path
        assert path.read_bytes() == text.encode("utf-8"), ref
        assert base.clean_replica_file(ref) == path
    assert base.clean_replica_file("clean_replicas/not-there.md") is None
    assert base.clean_replica_file("plugins/x.md") is None
    assert base.clean_replica_file("clean_replicas/../escape.md") is None


def test_missing_container_degrades_to_empty(monkeypatch) -> None:
    _reset_replica_caches(monkeypatch)
    monkeypatch.setattr(base, "CLEAN_REPLICAS_FILENAME", "clean_replicas-missing.json")
    assert base.clean_replica_overrides() == {}
    assert base.clean_replica_bodies() == {}
    assert base.clean_replica_body("clean_replicas/team-believeinlight.md") is None
    assert base.clean_replica_file("clean_replicas/team-believeinlight.md") is None
    draft = SimpleNamespace(record=object(), listing=SimpleNamespace(id="team.believeinlight"))
    assert base._digest_for(draft, []) == ""


def test_table_without_bodies_keeps_overrides_but_has_no_bodies(
    monkeypatch, tmp_path: Path
) -> None:
    _reset_replica_caches(monkeypatch)
    manifest = tmp_path / base.CLEAN_REPLICAS_FILENAME
    manifest.write_text(
        json.dumps({"version": 1, "entries": _manifest()["entries"]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(base, "__file__", str(tmp_path / "base.py"))
    assert set(base.clean_replica_overrides()) == set(_manifest()["entries"])
    assert base.clean_replica_bodies() == {}
    assert base.clean_replica_file("clean_replicas/team-believeinlight.md") is None
    draft = SimpleNamespace(record=object(), listing=SimpleNamespace(id="team.believeinlight"))
    assert base._digest_for(draft, []) == ""


def test_broken_container_degrades_to_empty(monkeypatch, tmp_path: Path) -> None:
    _reset_replica_caches(monkeypatch)
    (tmp_path / base.CLEAN_REPLICAS_FILENAME).write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(base, "__file__", str(tmp_path / "base.py"))
    assert base.clean_replica_overrides() == {}
    assert base.clean_replica_bodies() == {}


def test_body_normalizer_drops_missing_or_malformed_bodies() -> None:
    assert base._normalize_clean_replica_bodies({}) == {}
    assert base._normalize_clean_replica_bodies({"entries": {}}) == {}
    assert base._normalize_clean_replica_bodies({"bodies": []}) == {}
    assert base._normalize_clean_replica_bodies(
        {
            "bodies": {
                "clean_replicas/empty.md": "",
                "clean_replicas/number.md": 3,
                "other/c.md": "x",
                "clean_replicas/../d.md": "x",
                "clean_replicas/ok.md": "---\nhi\n",
            }
        }
    ) == {"clean_replicas/ok.md": "---\nhi\n"}


def test_install_resolves_replica_body_from_the_container() -> None:
    ref = "clean_replicas/team-believeinlight.md"
    body = _body(ref)
    source = agent_install._PersonaSource(roots=())
    path = source.resolve(ref)
    assert path is not None and path.is_file()
    assert path.read_bytes() == body.encode("utf-8")
    assert agent_install._read_persona(path) == body
    assert agent_install._file_sha256(path) == hashlib.sha256(body.encode("utf-8")).hexdigest()
    assert source.resolve("prompts/not-there.md") is None
    for ref in _bodies():
        resolved = agent_install._PersonaSource(roots=()).resolve(ref)
        assert resolved is not None and resolved.read_bytes() == _body(ref).encode("utf-8")


def test_digest_verification_accepts_materialized_replica() -> None:
    ref = "clean_replicas/team-believeinlight.md"
    body = _body(ref)
    path = agent_install._PersonaSource(roots=()).resolve(ref)
    assert path is not None
    good = SimpleNamespace(
        id="team.believeinlight",
        artifact=SimpleNamespace(
            sha256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
            mode=ArtifactMode.BUNDLE,
        ),
    )
    agent_install._verify_digest(good, path)
    bad = SimpleNamespace(
        id="team.believeinlight",
        artifact=SimpleNamespace(sha256="0" * 64, mode=ArtifactMode.BUNDLE),
    )
    with pytest.raises(agent_install._PlanError):
        agent_install._verify_digest(bad, path)
