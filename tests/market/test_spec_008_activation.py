"""SPEC-008 expert/team hot activation tests (v3 t4).

Neutral demo fixtures: expert ``demo.code-reviewer`` and team ``demo-squad``
(lead ``demo-lead``, members ``Demo.Dev`` / ``demo-qa``).  Lightweight tests
drive the market service against a tmp home + live AgentRegistry; gateway
tests boot a real in-process gateway (deferred externals, in-memory session
db) to prove hot visibility, persona injection, member spawn and uninstall
symmetry without any restart.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from test_spec_004 import make_service, read_audit_lines, run  # noqa: E402

from opensquilla.agents.registry import AgentRegistry  # noqa: E402
from opensquilla.gateway.config import GatewayConfig  # noqa: E402
from opensquilla.market import agent_install  # noqa: E402
from opensquilla.market.contracts import Listing  # noqa: E402
from opensquilla.market.transaction import MarketOperationResult  # noqa: E402
from opensquilla.tools.types import ToolContext, ToolError, current_tool_context  # noqa: E402

# ---------------------------------------------------------------------------
# Neutral persona corpus (fixture-local; no real-market instance content)
# ---------------------------------------------------------------------------

EXPERT_BODY = "DEMO-EXPERT-BODY-MARKER\n\nSOP: inspect diffs line by line.\n"
EXPERT_MD = (
    "---\n"
    "displayName:\n"
    "  en: Demo Reviewer\n"
    "  zh: 演示评审员\n"
    "profession:\n"
    "  en: Code Reviewer\n"
    "  zh: 代码评审员\n"
    "description: Reviews demo code carefully.\n"
    "vibe: meticulous\n"
    'emoji: "🔍"\n'
    "creature: owl\n"
    "theme: slate\n"
    "avatar: avatars/demo.png\n"
    'color: "#334155"\n'
    "maxTurns: 12\n"
    "skills:\n"
    "  - demo-skill\n"
    "  - absent-skill\n"
    "customKey: custom-value\n"
    "---\n" + EXPERT_BODY
)

LEAD_BODY = (
    "# Demo Squad Lead\n"
    "\n"
    "SOP: review every change before release.\n"
    "\n"
    "- 团队创建（TeamCreate）必须且只能由主理人执行，严禁委派任何成员创建团队。\n"
    "- 流程节点：TeamCreate -> 派发 -> 汇总。\n"
    "- CRITICAL：Agent 工具 name 参数=成员 Agent ID、subagent_type 同值。\n"
    '- 派发：name: "Demo.Dev"\n'
    "- 派发：subagent_type=demo-qa\n"
    "- 派发后等待成员完成，收集结果，并等待所有成员。\n"
    "- 使用 Agent 工具调度成员；也可用 Agent tool。\n"
    "\n"
    "SOP: keep this line byte-identical.\n"
)
LEAD_MD = (
    "---\n"
    "displayName:\n"
    "  en: Demo Lead\n"
    "profession:\n"
    "  en: Lead Organizer\n"
    "description: Coordinates the demo squad.\n"
    "vibe: calm\n"
    'emoji: "🧭"\n'
    "---\n" + LEAD_BODY
)

EXPECTED_REWRITTEN = (
    "# Demo Squad Lead\n"
    "\n"
    "SOP: review every change before release.\n"
    "\n"
    "团队已由市场安装期预建（lead 与全体成员已注册）；主理人直接使用 sessions_spawn 调度成员，"
    "不得再次创建团队或委派成员创建团队。\n"
    "- 流程节点：团队已预建 -> 派发 -> 汇总。\n"
    "调度成员一律使用 sessions_spawn(agent_id=<名册中的 agent_id>, task=<完整上下文>)；"
    "agent_id 必须取自团队名册。\n"
    '- 派发：agent_id:"demo-dev"\n'
    '- 派发：agent_id:"demo-qa"\n'
    "- 派发后调用 sessions_yield()（无 session_key）结束本轮，等待推送的会话事件，"
    "调用 sessions_yield()（无 session_key）结束本轮，等待推送的会话事件，"
    "并调用 sessions_yield()（无 session_key）结束本轮，等待推送的会话事件。\n"
    "- 使用 sessions_spawn 工具调度成员；也可用 sessions_spawn 工具。\n"
    "\n"
    "SOP: keep this line byte-identical.\n"
)

DEV_BODY = (
    "DEMO-DEV-BODY-MARKER\n"
    "\n"
    "SOP: implement the assigned task.\n"
    "工具引用：write_to_file 保持原样。\n"
)
DEV_MD = (
    "---\n"
    "profession:\n"
    "  en: Developer\n"
    "description: Implements demo features.\n"
    "vibe: focused\n"
    'emoji: "🛠"\n'
    "creature: demo-creature-beaver\n"
    "---\n" + DEV_BODY
)

QA_BODY = "DEMO-QA-BODY-MARKER\n\nSOP: verify the assigned task.\n"
QA_MD = (
    "---\n"
    "displayName:\n"
    "  en: Demo QA Override\n"
    "profession:\n"
    "  en: QA Engineer\n"
    "description: Verifies demo quality.\n"
    "---\n" + QA_BODY
)

ROSTER_MAP = {"demo-lead": "demo-lead", "Demo.Dev": "demo-dev", "demo-qa": "demo-qa"}


def expert_listing(**overrides) -> Listing:
    payload = {
        "id": "expert.demo.code-reviewer",
        "kind": "expert",
        "name": "Demo Code Reviewer",
        "summary": "Reviews demo code.",
        "source": {"adapter": "cite", "identifier": "demo/experts.csv"},
        "description_file": "agents/demo-code-reviewer.md",
        "artifact": {
            "mode": "bundle",
            "ref": "agents/demo-code-reviewer.md",
            "sha256": "0" * 64,
        },
        "i18n": {
            "en": {"name": "Demo Code Reviewer", "profession": "Code Reviewer"},
            "zh": {"name": "演示代码评审员"},
        },
        "license": "MIT",
    }
    payload.update(overrides)
    return Listing.from_payload(payload)


def team_listing(members=None, member_count="3", **overrides) -> Listing:
    if members is None:
        members = [
            {
                "ref": "demo-lead",
                "role": "lead",
                "name": "Demo Lead",
                "profession": "Lead Organizer",
                "prompt_file": "/agents/demo-lead.md",
            },
            {
                "ref": "Demo.Dev",
                "role": "worker",
                "name": "Demo Dev",
                "profession": "Developer",
                "prompt_file": "/agents/demo-dev.md",
            },
            {
                "ref": "demo-qa",
                "role": "worker",
                "name": "Demo QA",
                "profession": "QA Engineer",
                "prompt_file": "/agents/demo-qa.md",
            },
        ]
    payload = {
        "id": "team.demo-squad",
        "kind": "team",
        "name": "Demo Squad",
        "summary": "A demo software squad.",
        "source": {"adapter": "cite", "identifier": "demo/teams.csv"},
        "description_file": "agents/demo-lead.md",
        "artifact": {
            "mode": "bundle",
            "ref": "agents/demo-lead.md",
            "sha256": "0" * 64,
        },
        "i18n": {"en": {"name": "Demo Squad"}, "zh": {"name": "演示小队"}},
        "license": "MIT",
        "extra": {"members": members, "member_count": member_count},
    }
    payload.update(overrides)
    return Listing.from_payload(payload)


def demo_skill_listing() -> Listing:
    ref = "octo/demo@" + "a" * 40 + ":skills/demo-skill"
    return Listing.from_payload(
        {
            "id": "skill.demo-skill",
            "kind": "skill",
            "name": "Demo Skill",
            "summary": "A demo skill.",
            "source": {"adapter": "cite", "identifier": ref},
            "version": "1",
            "artifact": {
                "mode": "cite",
                "ref": ref,
                "sha256": hashlib.sha256(b"unpinned-placeholder").hexdigest(),
            },
            "license": "MIT",
        }
    )


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("OPEN_SQUILLA_HOME", str(tmp_path))
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    (tmp_path / "ws").mkdir()
    agents_dir = tmp_path / "corpus" / "agents"
    agents_dir.mkdir(parents=True)
    (agents_dir / "demo-code-reviewer.md").write_text(EXPERT_MD, encoding="utf-8")
    (agents_dir / "demo-lead.md").write_text(LEAD_MD, encoding="utf-8")
    (agents_dir / "demo-dev.md").write_text(DEV_MD, encoding="utf-8")
    (agents_dir / "demo-qa.md").write_text(QA_MD, encoding="utf-8")
    market_dir = tmp_path / "market"
    market_dir.mkdir()
    (market_dir / "sources.json").write_text(
        json.dumps({"local": {"demo-corpus": {"root": str(tmp_path / "corpus")}}}),
        encoding="utf-8",
    )
    config = GatewayConfig(
        config_path=str(tmp_path / "gateway.toml"),
        workspace_dir=str(tmp_path / "ws"),
    )
    registry = AgentRegistry(config, persist_changes=True)
    return SimpleNamespace(tmp=tmp_path, market_dir=market_dir, registry=registry, config=config)


def _stamp_persona_digests(env, listings):
    """SPEC-008 §9.2: expert/team are installable, so their bundle artifact must
    carry a real digest.  Fixtures use a ``"0"*64`` placeholder; stamp the actual
    on-disk persona bytes here (after any test rewrote the md) so install-time
    ``_verify_digest`` matches.  Explicitly-set digests (digest test good/bad) are
    left untouched."""

    stamped = []
    for listing in listings:
        artifact = listing.artifact
        if (
            listing.kind.value in ("expert", "team")
            and artifact is not None
            and artifact.mode.value == "bundle"
            and artifact.sha256 == "0" * 64
            and listing.description_file
        ):
            md_path = env.tmp / "corpus" / listing.description_file
            if md_path.is_file():
                real_sha = hashlib.sha256(md_path.read_bytes()).hexdigest()
                payload = listing.to_payload()
                payload["artifact"] = {**payload["artifact"], "sha256": real_sha}
                listing = Listing.from_payload(payload)
        stamped.append(listing)
    return stamped


def make_env_service(env, monkeypatch, listings):
    listings = _stamp_persona_digests(env, listings)
    service = make_service(env.tmp, monkeypatch, listings=listings)
    service.agent_registry = env.registry
    return service


def listed_ids(registry) -> list[str]:
    return [item["id"] for item in run(registry.list_agents())]


def diag_codes(result) -> list[str]:
    return [item["code"] for item in result.to_dict()["diagnostics"]]


# ---------------------------------------------------------------------------
# §1/§2 expert activation: hot visibility, persona triad, frontmatter handling
# ---------------------------------------------------------------------------


def test_spec008_expert_hot_install(env, monkeypatch):
    service = make_env_service(env, monkeypatch, [expert_listing(), demo_skill_listing()])
    result = run(service.install("expert.demo.code-reviewer"))
    assert result.success, result.to_dict()
    assert result.kind == "expert"
    activation = result.activation
    assert activation["agentIds"] == ["demo-code-reviewer"]
    assert activation["missingSkills"] == ["absent-skill"]
    assert "maxTurns_not_applied" in activation["personaWarnings"]
    # Hot visibility: registered in-process, no restart involved.
    entry = next(a for a in run(env.registry.list_agents()) if a["id"] == "demo-code-reviewer")
    persona_dir = env.market_dir / "personas" / "demo-code-reviewer"
    assert entry["workspace"] == str(persona_dir)
    assert entry["enabled"] is True
    # SPEC-008 §1/§2: the expert registry title is profession-first; the
    # persona name stays in the persona-file heads (see triad test).
    assert entry["name"] == "Code Reviewer"
    assert entry["description"] == "Reviews demo code."
    # Reference-style workspace persisted to TOML (absolute, expanded).
    toml_text = (env.tmp / "gateway.toml").read_text(encoding="utf-8")
    assert "demo-code-reviewer" in toml_text
    toml_agents = tomllib.loads(toml_text).get("agents", [])
    toml_entry = next(a for a in toml_agents if a.get("id") == "demo-code-reviewer")
    assert toml_entry["workspace"] == str(persona_dir)
    assert toml_entry["enabled"] is True
    assert toml_entry["name"] == "Code Reviewer"
    # Ledger entry (state manifest, not a lock).
    ledger = agent_install.read_activation(env.market_dir, "expert.demo.code-reviewer")
    assert ledger["kind"] == "expert"
    assert ledger["agent_ids"] == ["demo-code-reviewer"]
    assert ledger["missing_skills"] == ["absent-skill"]
    assert ledger["workspace_paths"] == [str(persona_dir)]
    assert ledger["source_sha256"] == hashlib.sha256(
        (env.tmp / "corpus" / "agents" / "demo-code-reviewer.md").read_bytes()
    ).hexdigest()
    frontmatter = ledger["persona_frontmatter"]["demo-code-reviewer"]
    assert frontmatter["color"] == "#334155"
    assert frontmatter["maxTurns"] == 12
    assert frontmatter["customKey"] == "custom-value"
    assert "maxTurns_not_applied" in ledger["personaWarnings"]
    # Exactly one audit line, op=agent_install, carrying listing_id+missing_skills.
    lines = [line for line in read_audit_lines() if line["op"] == "agent_install"]
    assert len(lines) == 1
    assert lines[0]["listing_id"] == "expert.demo.code-reviewer"
    assert lines[0]["result"] == "ok"
    assert lines[0]["agent_ids"] == ["demo-code-reviewer"]
    assert lines[0]["missing_skills"] == ["absent-skill"]
    # Wire shape: activation block surfaces through to_dict.
    assert result.to_dict()["activation"]["agentIds"] == ["demo-code-reviewer"]


def test_spec008_persona_triad_layering(env, monkeypatch):
    service = make_env_service(env, monkeypatch, [expert_listing(), demo_skill_listing()])
    assert run(service.install("expert.demo.code-reviewer")).success
    persona_dir = env.market_dir / "personas" / "demo-code-reviewer"
    agents_md = (persona_dir / "AGENTS.md").read_text(encoding="utf-8")
    # AGENTS.md = generated head (<=6 lines) + verbatim corpus body.
    assert agents_md.endswith(EXPERT_BODY)
    head = agents_md[: -len(EXPERT_BODY)]
    assert len([line for line in head.splitlines() if line.strip()]) <= 6
    assert "listing=expert.demo.code-reviewer" in head
    assert "agent=demo-code-reviewer" in head
    assert "body_sha256=" + hashlib.sha256(EXPERT_BODY.encode("utf-8")).hexdigest() in head
    assert "# Demo Reviewer — Code Reviewer" in head
    assert "声明技能当前市场未提供: absent-skill" in head
    # SOUL.md = short frontmatter-derived role card, never a body copy.
    soul = (persona_dir / "SOUL.md").read_text(encoding="utf-8")
    assert len(soul.encode("utf-8")) <= 1024
    assert "DEMO-EXPERT-BODY-MARKER" not in soul
    assert "Description: Reviews demo code carefully." in soul
    assert "Profession: Code Reviewer" in soul
    # IDENTITY.md = known label:value fields only.
    identity = (persona_dir / "IDENTITY.md").read_text(encoding="utf-8")
    assert "- **Name:** Demo Reviewer" in identity
    assert "- **Creature:** owl" in identity
    assert "- **Vibe:** meticulous" in identity
    assert "- **Theme:** slate" in identity
    assert "- **Avatar:** avatars/demo.png" in identity
    assert "Code Reviewer" not in identity  # profession stays out of IDENTITY
    assert "color" not in identity.lower()
    assert "maxturns" not in identity.lower()
    assert "customkey" not in identity.lower()


def test_spec008_display_name_and_id_normalization(env):
    assert agent_install.persona_agent_id("expert.demo.code-reviewer") == "demo-code-reviewer"
    assert agent_install.persona_agent_id("team.demo-squad") == "demo-squad"
    assert agent_install.persona_agent_id("expert.main") == "main"
    # SPEC §1 colon wording and build-time dot form both strip the kind namespace.
    assert agent_install.persona_agent_id("expert:demo.code-reviewer") == "demo-code-reviewer"
    assert agent_install.persona_agent_id("team:demo-squad") == "demo-squad"
    listing = expert_listing()
    fm = {"displayName": {"en": "FM En", "zh": "FM Zh"}}
    assert agent_install.persona_name(listing, fm, "demo-code-reviewer") == "FM En"
    assert agent_install.persona_name(listing, {"displayName": {"zh": "FM Zh"}}, "x") == "FM Zh"
    assert agent_install.persona_name(listing, {}, "x") == "Demo Code Reviewer"  # i18n.en
    assert (
        agent_install.persona_name(expert_listing(i18n={}), {}, "fallback-id")
        == "Demo Code Reviewer"
    )  # listing.name
    stub = SimpleNamespace(i18n={}, name="")
    assert agent_install.persona_name(stub, {}, "fallback-id") == "fallback-id"
    # Team members use the roster name, never the team-level listing name.
    assert (
        agent_install.persona_name(listing, {}, "demo-dev", roster_name="Demo Dev") == "Demo Dev"
    )
    long_name = "n" * 200
    assert len(agent_install.persona_name(listing, {"displayName": {"en": long_name}}, "x")) == 128


def test_spec008_persona_budget_warning(env, monkeypatch):
    big_body = "DEMO-BIG-BODY-MARKER\n" + ("line of demo persona text\n" * 1200)
    assert len(big_body) > 20000
    big_md = "---\ndescription: Big demo persona.\n---\n" + big_body
    (env.tmp / "corpus" / "agents" / "big.md").write_text(big_md, encoding="utf-8")
    listing = expert_listing(id="expert.demo.big", description_file="agents/big.md")
    service = make_env_service(env, monkeypatch, [listing])
    result = run(service.install("expert.demo.big"))
    assert result.success, result.to_dict()
    assert "persona_body_exceeds_injection_budget" in result.activation["personaWarnings"]
    agents_md = (env.market_dir / "personas" / "demo-big" / "AGENTS.md").read_text(encoding="utf-8")
    assert agents_md.endswith(big_body)  # warned, never truncated or refused


def test_spec008_directory_before_registration(env, monkeypatch):
    service = make_env_service(env, monkeypatch, [expert_listing()])
    original = env.registry.create_agent
    seen = []

    async def spy(**kwargs):
        persona_dir = env.market_dir / "personas" / kwargs["agent_id"]
        seen.append(((persona_dir / "AGENTS.md").is_file(), (persona_dir / "SOUL.md").is_file()))
        return await original(**kwargs)

    monkeypatch.setattr(env.registry, "create_agent", spy)
    assert run(service.install("expert.demo.code-reviewer")).success
    assert seen == [(True, True)]  # strict workspace resolve requires the dir first


def test_spec008_persona_digest_verification(env, monkeypatch):
    md_path = env.tmp / "corpus" / "agents" / "demo-code-reviewer.md"
    good_sha = hashlib.sha256(md_path.read_bytes()).hexdigest()
    listing = expert_listing(
        artifact={"mode": "bundle", "ref": "agents/demo-code-reviewer.md", "sha256": good_sha}
    )
    service = make_env_service(env, monkeypatch, [listing])
    assert run(service.install("expert.demo.code-reviewer")).success
    run(service.uninstall("expert.demo.code-reviewer"))
    bad = expert_listing(
        id="expert.demo.code-reviewer",
        artifact={"mode": "bundle", "ref": "agents/demo-code-reviewer.md", "sha256": "f" * 64},
    )
    service = make_env_service(env, monkeypatch, [bad])
    result = run(service.install("expert.demo.code-reviewer"))
    assert not result.success
    assert "PERSONA_DIGEST_MISMATCH" in diag_codes(result)
    assert not (env.market_dir / "personas" / "demo-code-reviewer").exists()


# ---------------------------------------------------------------------------
# §4 contract rewrite: golden output, idempotence, boundaries B1-B8
# ---------------------------------------------------------------------------


def test_spec008_contract_rewrite_golden():
    rewritten = agent_install.rewrite_team_contract(LEAD_BODY, ROSTER_MAP)
    assert rewritten == EXPECTED_REWRITTEN
    # B5: byte-for-byte idempotence.
    assert agent_install.rewrite_team_contract(rewritten, ROSTER_MAP) == rewritten
    # B6: roster source ids normalize (Demo.Dev -> demo-dev) in dispatch literals.
    assert 'agent_id:"demo-dev"' in rewritten


def test_spec008_contract_rewrite_boundaries():
    # B2: text without contract syntax is untouched.
    plain = "SOP: do the work.\n\n- step one\n- step two\n"
    assert agent_install.rewrite_team_contract(plain, ROSTER_MAP) == plain
    # B3: code fences are transformed like any other line (no fence parsing).
    fenced = "```\n" + '- name: "Demo.Dev"\n' + "```\n"
    assert agent_install.rewrite_team_contract(fenced, ROSTER_MAP) == (
        "```\n" + '- agent_id:"demo-dev"\n' + "```\n"
    )
    # B1: a non-roster dispatch id refuses fail-closed (never falls back to main).
    with pytest.raises(agent_install.ContractRewriteError):
        agent_install.rewrite_team_contract('- name: "stranger"\n', ROSTER_MAP)
    with pytest.raises(agent_install.ContractRewriteError):
        agent_install.rewrite_team_contract("- subagent_type=outsider\n", ROSTER_MAP)
    # Whole-line R1 replacement keeps leading whitespace (the list marker is
    # line content, so "整行替换" consumes it too).
    assert agent_install.rewrite_team_contract(
        "  - TeamCreate 必须由主理人执行\n", ROSTER_MAP
    ) == ("  " + agent_install.R1_SENTENCE + "\n")


def test_spec008_team_install(env, monkeypatch):
    service = make_env_service(env, monkeypatch, [team_listing(), demo_skill_listing()])
    order = []
    original = env.registry.create_agent

    async def spy(**kwargs):
        order.append(kwargs["agent_id"])
        return await original(**kwargs)

    monkeypatch.setattr(env.registry, "create_agent", spy)
    result = run(service.install("team.demo-squad"))
    assert result.success, result.to_dict()
    # Members in roster order first, lead last (§3).
    assert order == ["demo-dev", "demo-qa", "demo-lead"]
    activation = result.activation
    assert activation["agentIds"] == ["demo-dev", "demo-qa", "demo-lead"]
    assert activation["leadAgentId"] == "demo-lead"
    assert activation["memberAgentIds"] == ["demo-dev", "demo-qa"]
    assert {"demo-dev", "demo-qa", "demo-lead"} <= set(listed_ids(env.registry))
    # Lead AGENTS.md = rewritten contract + appended market-generated roster.
    lead_md = (env.market_dir / "personas" / "demo-lead" / "AGENTS.md").read_text(encoding="utf-8")
    assert EXPECTED_REWRITTEN in lead_md
    assert "## Team Roster (market-generated)" in lead_md
    assert "| demo-lead | Demo Lead | Lead Organizer |" in lead_md
    assert "| demo-dev | Demo Dev | Developer |" in lead_md
    assert "| demo-qa | Demo QA | QA Engineer |" in lead_md
    assert (
        lead_md.index("| demo-lead |")
        < lead_md.index("| demo-dev |")
        < lead_md.index("| demo-qa |")
    )
    # Member AGENTS.md carries the team affiliation line; body stays verbatim (B8).
    dev_md = (env.market_dir / "personas" / "demo-dev" / "AGENTS.md").read_text(encoding="utf-8")
    assert (
        "You are Demo Dev, Developer of team team.demo-squad; dispatch only via lead demo-lead."
        in dev_md
    )
    assert dev_md.endswith(DEV_BODY)
    assert "write_to_file" in dev_md  # external tool names untouched in member bodies
    # fm displayName beats the roster name for the member display name.
    qa_entry = next(a for a in run(env.registry.list_agents()) if a["id"] == "demo-qa")
    assert qa_entry["name"] == "Demo QA Override"
    ledger = agent_install.read_activation(env.market_dir, "team.demo-squad")
    assert ledger["lead_agent_id"] == "demo-lead"
    assert ledger["agent_ids"] == ["demo-dev", "demo-qa", "demo-lead"]
    lines = [line for line in read_audit_lines() if line["op"] == "team_install"]
    assert len(lines) == 1
    assert lines[0]["listing_id"] == "team.demo-squad"
    assert lines[0]["lead_agent_id"] == "demo-lead"
    assert lines[0]["agent_ids"] == ["demo-dev", "demo-qa", "demo-lead"]


def test_spec008_team_unknown_member_refused(env, monkeypatch):
    bad_lead = LEAD_MD.replace('name: "Demo.Dev"', 'name: "stranger"')
    (env.tmp / "corpus" / "agents" / "demo-lead.md").write_text(bad_lead, encoding="utf-8")
    service = make_env_service(env, monkeypatch, [team_listing()])
    result = run(service.install("team.demo-squad"))
    assert not result.success
    assert "CONTRACT_UNKNOWN_MEMBER" in diag_codes(result)
    # All-or-nothing: zero mutations on refusal.
    assert listed_ids(env.registry) == ["main"]
    assert not (env.market_dir / "personas").exists()
    assert agent_install.read_activations(env.market_dir) == {}


@pytest.mark.parametrize("lead_count", [0, 2])
def test_spec008_team_lead_invalid(env, monkeypatch, lead_count):
    members = [
        {
            "ref": "demo-lead",
            "role": "lead",
            "name": "Demo Lead",
            "prompt_file": "/agents/demo-lead.md",
        },
        {
            "ref": "Demo.Dev",
            "role": "worker",
            "name": "Demo Dev",
            "prompt_file": "/agents/demo-dev.md",
        },
        {
            "ref": "demo-qa",
            "role": "worker",
            "name": "Demo QA",
            "prompt_file": "/agents/demo-qa.md",
        },
    ]
    if lead_count == 0:
        members[0]["role"] = "worker"
    else:
        members[1]["role"] = "lead"
    service = make_env_service(env, monkeypatch, [team_listing(members=members)])
    result = run(service.install("team.demo-squad"))
    assert not result.success
    assert "TEAM_LEAD_INVALID" in diag_codes(result)
    assert listed_ids(env.registry) == ["main"]


def test_spec008_team_member_count_mismatch(env, monkeypatch):
    service = make_env_service(env, monkeypatch, [team_listing(member_count="2")])
    result = run(service.install("team.demo-squad"))
    assert not result.success
    assert "TEAM_MEMBER_COUNT_MISMATCH" in diag_codes(result)
    assert listed_ids(env.registry) == ["main"]


def test_spec008_team_broken_member_link(env, monkeypatch):
    members = [
        {
            "ref": "demo-lead",
            "role": "lead",
            "name": "Demo Lead",
            "prompt_file": "/agents/demo-lead.md",
        },
        {
            "ref": "demo-dev",
            "role": "worker",
            "name": "Demo Dev",
            "prompt_file": "/agents/missing.md",
        },
        {
            "ref": "demo-qa",
            "role": "worker",
            "name": "Demo QA",
            "prompt_file": "/agents/demo-qa.md",
        },
    ]
    service = make_env_service(env, monkeypatch, [team_listing(members=members)])
    result = run(service.install("team.demo-squad"))
    assert not result.success
    assert "TEAM_MEMBER_BROKEN_LINK" in diag_codes(result)
    assert listed_ids(env.registry) == ["main"]
    assert not (env.market_dir / "personas").exists()


# ---------------------------------------------------------------------------
# §5 missing_skills: three-way consistent marking, no fabricated capability
# ---------------------------------------------------------------------------


def test_spec008_missing_skills_consistency(env, monkeypatch):
    listing = expert_listing(extra={"missing_skills": ["index-missing"]})
    service = make_env_service(env, monkeypatch, [listing, demo_skill_listing()])
    result = run(service.install("expert.demo.code-reviewer"))
    assert result.success, result.to_dict()
    # extra.missing_skills first, then frontmatter skills absent from the catalog;
    # demo-skill IS in the catalog (skill: prefix matched) so it is not missing.
    expected = ["index-missing", "absent-skill"]
    assert result.activation["missingSkills"] == expected
    ledger = agent_install.read_activation(env.market_dir, "expert.demo.code-reviewer")
    assert ledger["missing_skills"] == expected
    lines = [line for line in read_audit_lines() if line["op"] == "agent_install"]
    assert lines[0]["missing_skills"] == expected
    agents_md = (env.market_dir / "personas" / "demo-code-reviewer" / "AGENTS.md").read_text(
        encoding="utf-8"
    )
    assert "声明技能当前市场未提供: index-missing, absent-skill" in agents_md
    # Nothing stubbed or auto-installed: no skill lockfile/managed skill appears.
    assert not (env.tmp / "skills-lock.json").exists()
    assert list((env.tmp / "skills").iterdir()) == []


# ---------------------------------------------------------------------------
# §7 uninstall symmetry + idempotence
# ---------------------------------------------------------------------------


def test_spec008_uninstall_symmetric(env, monkeypatch):
    service = make_env_service(env, monkeypatch, [expert_listing(), demo_skill_listing()])
    assert run(service.install("expert.demo.code-reviewer")).success
    before = tomllib.loads((env.tmp / "gateway.toml").read_text(encoding="utf-8"))
    result = run(service.uninstall("expert.demo.code-reviewer"))
    assert result.success, result.to_dict()
    assert "demo-code-reviewer" not in listed_ids(env.registry)
    after_text = (env.tmp / "gateway.toml").read_text(encoding="utf-8")
    assert "demo-code-reviewer" not in after_text
    after = tomllib.loads(after_text)
    assert before.get("skills") == after.get("skills")  # config.skills.disabled untouched
    assert not (env.market_dir / "personas" / "demo-code-reviewer").exists()
    assert agent_install.read_activations(env.market_dir) == {}
    lines = [line for line in read_audit_lines() if line["op"] == "agent_uninstall"]
    assert len(lines) == 1
    assert lines[0]["listing_id"] == "expert.demo.code-reviewer"
    assert lines[0]["missing_skills"] == ["absent-skill"]
    assert not (env.tmp / "skills-lock.json").exists()


def test_spec008_uninstall_idempotent(env, monkeypatch):
    service = make_env_service(env, monkeypatch, [expert_listing()])
    assert run(service.install("expert.demo.code-reviewer")).success
    assert run(service.uninstall("expert.demo.code-reviewer")).success
    again = run(service.uninstall("expert.demo.code-reviewer"))
    assert not again.success
    assert "NOT_INSTALLED" in diag_codes(again)


def test_spec008_uninstall_already_absent(env, monkeypatch):
    service = make_env_service(env, monkeypatch, [expert_listing()])
    assert run(service.install("expert.demo.code-reviewer")).success
    run(env.registry.delete_agent("demo-code-reviewer"))  # agent gone, ledger still tracks it
    result = run(service.uninstall("expert.demo.code-reviewer"))
    assert result.success, result.to_dict()
    codes = diag_codes(result)
    assert "AGENT_ALREADY_ABSENT" in codes
    assert not (env.market_dir / "personas" / "demo-code-reviewer").exists()
    assert agent_install.read_activations(env.market_dir) == {}


def test_spec008_team_uninstall_order(env, monkeypatch):
    service = make_env_service(env, monkeypatch, [team_listing()])
    assert run(service.install("team.demo-squad")).success
    order = []
    original = env.registry.delete_agent

    async def spy(agent_id):
        order.append(agent_id)
        return await original(agent_id)

    monkeypatch.setattr(env.registry, "delete_agent", spy)
    result = run(service.uninstall("team.demo-squad"))
    assert result.success, result.to_dict()
    assert order == ["demo-dev", "demo-qa", "demo-lead"]  # members first, lead last
    assert not (env.market_dir / "personas" / "demo-dev").exists()
    assert not (env.market_dir / "personas" / "demo-lead").exists()
    assert agent_install.read_activations(env.market_dir) == {}
    lines = [line for line in read_audit_lines() if line["op"] == "agent_uninstall"]
    assert len(lines) == 1
    assert lines[0]["kind"] == "team"


# ---------------------------------------------------------------------------
# §8 id-conflict preflight: zero mutations on every refusal path
# ---------------------------------------------------------------------------


def test_spec008_conflict_main_refused(env, monkeypatch):
    service = make_env_service(env, monkeypatch, [expert_listing(id="expert.main")])
    result = run(service.install("expert.main"))
    assert not result.success
    diags = result.to_dict()["diagnostics"]
    assert diags[0]["code"] == "AGENT_ID_CONFLICT"
    assert diags[0]["phase"] == "ACTIVATE"
    assert diags[0]["conflictsWith"] == "main"
    assert listed_ids(env.registry) == ["main"]
    assert not (env.market_dir / "personas").exists()


def test_spec008_conflict_registry_refused(env, monkeypatch):
    (env.tmp / "ws" / "preexisting").mkdir()
    run(
        env.registry.create_agent(
            agent_id="demo-code-reviewer", workspace=str(env.tmp / "ws" / "preexisting")
        )
    )
    service = make_env_service(env, monkeypatch, [expert_listing()])
    result = run(service.install("expert.demo.code-reviewer"))
    assert not result.success
    diags = result.to_dict()["diagnostics"]
    assert diags[0]["code"] == "AGENT_ID_CONFLICT"
    assert diags[0]["conflictsWith"] == "demo-code-reviewer"
    assert diags[0]["details"]["conflictSource"] == "registry"
    assert not (env.market_dir / "personas").exists()
    assert agent_install.read_activations(env.market_dir) == {}


def test_spec008_conflict_normalization_collision(env, monkeypatch):
    (env.tmp / "ws" / "preexisting").mkdir()
    run(
        env.registry.create_agent(
            agent_id="foo-bar", workspace=str(env.tmp / "ws" / "preexisting")
        )
    )
    service = make_env_service(env, monkeypatch, [expert_listing(id="expert.foo.bar")])
    result = run(service.install("expert.foo.bar"))
    assert not result.success
    assert "AGENT_ID_CONFLICT" in diag_codes(result)
    assert not (env.market_dir / "personas").exists()


def test_spec008_conflict_batch_collision(env, monkeypatch):
    # Lead contract must dispatch roster members only, so the refusal under
    # test is the id collision, not CONTRACT_UNKNOWN_MEMBER.
    lead_md = LEAD_MD.replace("subagent_type=demo-qa", "subagent_type=demo.dev")
    (env.tmp / "corpus" / "agents" / "demo-lead.md").write_text(lead_md, encoding="utf-8")
    members = [
        {
            "ref": "demo-lead",
            "role": "lead",
            "name": "Demo Lead",
            "prompt_file": "/agents/demo-lead.md",
        },
        {
            "ref": "Demo.Dev",
            "role": "worker",
            "name": "Demo Dev",
            "prompt_file": "/agents/demo-dev.md",
        },
        {
            "ref": "demo.dev",
            "role": "worker",
            "name": "Demo Dev 2",
            "prompt_file": "/agents/demo-qa.md",
        },
    ]
    service = make_env_service(env, monkeypatch, [team_listing(members=members)])
    result = run(service.install("team.demo-squad"))
    assert not result.success
    diags = [d for d in result.to_dict()["diagnostics"] if d["code"] == "AGENT_ID_CONFLICT"]
    assert len(diags) == 2  # BOTH sides of the normalization collision refused
    assert {d["agentId"] for d in diags} == {"demo-dev"}
    assert {d["details"]["conflictSource"] for d in diags} == {"batch"}
    assert listed_ids(env.registry) == ["main"]
    assert not (env.market_dir / "personas").exists()


def test_spec008_conflict_truncation_collision(env, monkeypatch):
    long_a = "a" * 64 + "-alpha"
    long_b = "a" * 64 + "-beta"
    lead_md = LEAD_MD.replace('name: "Demo.Dev"', f'name: "{long_a}"').replace(
        "subagent_type=demo-qa", f"subagent_type={long_b}"
    )
    (env.tmp / "corpus" / "agents" / "demo-lead.md").write_text(lead_md, encoding="utf-8")
    members = [
        {
            "ref": "demo-lead",
            "role": "lead",
            "name": "Demo Lead",
            "prompt_file": "/agents/demo-lead.md",
        },
        {"ref": long_a, "role": "worker", "name": "Long A", "prompt_file": "/agents/demo-dev.md"},
        {"ref": long_b, "role": "worker", "name": "Long B", "prompt_file": "/agents/demo-qa.md"},
    ]
    service = make_env_service(env, monkeypatch, [team_listing(members=members)])
    result = run(service.install("team.demo-squad"))
    assert not result.success
    diags = [d for d in result.to_dict()["diagnostics"] if d["code"] == "AGENT_ID_CONFLICT"]
    assert len(diags) == 2
    assert {d["agentId"] for d in diags} == {"a" * 64}
    assert listed_ids(env.registry) == ["main"]


# ---------------------------------------------------------------------------
# §9 RPC surface: existing methods only, activation block in the envelope
# ---------------------------------------------------------------------------


def test_spec008_rpc_activation_envelope(env, monkeypatch):
    from opensquilla.gateway.rpc import RpcContext
    from opensquilla.gateway.rpc_market import market_install, market_uninstall

    service = make_env_service(env, monkeypatch, [expert_listing(), demo_skill_listing()])
    ctx = RpcContext(conn_id="t4")
    ctx.market_install_service = service
    ctx.agent_registry = env.registry
    ctx.tool_registry = object()  # persona uninstall must never touch plugin mounts
    envelope = run(market_install({"listingId": "expert.demo.code-reviewer"}, ctx))
    assert envelope["ok"] is True
    assert envelope["data"]["activation"]["agentIds"] == ["demo-code-reviewer"]
    assert envelope["data"]["activation"]["missingSkills"] == ["absent-skill"]
    envelope = run(market_uninstall({"listingId": "expert.demo.code-reviewer"}, ctx))
    assert envelope["ok"] is True
    assert envelope["data"]["kind"] == "expert"
    assert "demo-code-reviewer" not in listed_ids(env.registry)


def test_spec008_rpc_registry_unavailable(env, monkeypatch):
    from opensquilla.gateway.rpc import RpcContext
    from opensquilla.gateway.rpc_market import market_install

    service = make_service(env.tmp, monkeypatch, listings=[expert_listing()])  # no registry wired
    ctx = RpcContext(conn_id="t4")
    ctx.market_install_service = service
    envelope = run(market_install({"listingId": "expert.demo.code-reviewer"}, ctx))
    assert envelope["ok"] is False
    codes = [d["code"] for d in envelope["data"]["diagnostics"]]
    assert "AGENT_REGISTRY_UNAVAILABLE" in codes
    assert not (env.market_dir / "personas").exists()


def test_spec008_no_new_rpc_methods():
    import opensquilla.gateway.rpc_market  # noqa: F401  (registers handlers)
    from opensquilla.gateway.rpc import get_dispatcher

    methods = get_dispatcher()._methods
    assert "market.install" in methods
    assert "market.uninstall" in methods
    assert not any("activat" in name for name in methods if name.startswith("market."))


def test_spec008_activation_block_optional():
    result = MarketOperationResult(
        success=True, operation="install", listing_id="skill:x", kind="skill"
    )
    assert "activation" not in result.to_dict()  # skill/plugin wire shape unchanged
    result.activation = {"agentIds": ["x"]}
    assert result.to_dict()["activation"] == {"agentIds": ["x"]}


# ---------------------------------------------------------------------------
# Gateway-level hot semantics (real in-process boot, deferred externals)
# ---------------------------------------------------------------------------


def _gateway_body(env, monkeypatch, listings, body):
    """Boot a real gateway around the market service and run ``body(g)``."""
    from opensquilla.gateway import boot
    from opensquilla.gateway.rpc import RpcContext, get_dispatcher
    from opensquilla.gateway.session_services import get_session_storage
    from opensquilla.gateway.task_runtime import TaskRuntime
    from opensquilla.tools.builtin import sessions as sessions_tools

    service = make_env_service(env, monkeypatch, listings)

    async def scenario():
        config = GatewayConfig(
            config_path=str(env.tmp / "gateway.toml"),
            workspace_dir=str(env.tmp / "ws"),
            llm={"provider": "tokenrhythm", "model": "deepseek-v4-pro"},
            memory={},
        )
        svc = await boot.build_services(
            config=config,
            session_db_path=":memory:",
            seed_agent_workspaces=False,
            defer_sandbox_startup=True,
            defer_external_services=True,
        )
        turn_runner = boot.build_turn_runner_from_services(svc)
        captured: dict[str, dict] = {}

        def assemble(agent_id, session_key):
            prompt = turn_runner._assemble_prompt(agent_id, [], session_key=session_key)
            if isinstance(prompt, tuple):
                prompt = "\n\n".join(part for part in prompt if part)
            return prompt

        async def capture_handler(run_obj):
            captured[run_obj.task_id] = {
                "session_key": run_obj.session_key,
                "agent_id": run_obj.agent_id,
                "prompt": assemble(run_obj.agent_id, run_obj.session_key),
            }
            return None

        storage = get_session_storage(svc.session_manager) or svc.session_manager
        task_runtime = TaskRuntime(storage=storage, turn_handler=capture_handler)
        lock_provider = getattr(task_runtime, "_get_session_lock_for_turn", None)
        if callable(lock_provider):
            turn_runner.set_session_lock_provider(lock_provider)
        svc.task_runtime = task_runtime
        attach = getattr(svc.session_manager, "attach_task_runtime", None)
        if callable(attach):
            attach(task_runtime)
        sessions_tools.set_task_runtime(task_runtime)
        ctx = RpcContext(
            conn_id="t4-gateway",
            config=svc.config,
            agent_registry=svc.agent_registry,
            session_manager=svc.session_manager,
            turn_runner=turn_runner,
        )
        # Hot install must go through the boot-wired registry instance.
        service.agent_registry = svc.agent_registry

        async def rpc(method, params):
            frame = await get_dispatcher().dispatch("t4", method, params, ctx)
            if frame.error is not None:
                return {"error": frame.error}
            return frame.payload

        async def wait_capture(key_or_task_id, timeout=20.0):
            loop = asyncio.get_event_loop()
            deadline = loop.time() + timeout
            while loop.time() < deadline:
                if key_or_task_id in captured:  # direct task_id hit
                    return captured[key_or_task_id]
                for item in captured.values():
                    if item["session_key"] == key_or_task_id:
                        return item
                await asyncio.sleep(0.05)
            raise AssertionError(f"no captured turn for {key_or_task_id}")

        try:
            await body(
                SimpleNamespace(
                    svc=svc,
                    ctx=ctx,
                    rpc=rpc,
                    assemble=assemble,
                    wait_capture=wait_capture,
                    service=service,
                    turn_runner=turn_runner,
                )
            )
        finally:
            sessions_tools.set_task_runtime(None)
            for name in ("aclose", "close", "shutdown"):
                stop = getattr(task_runtime, name, None)
                if callable(stop):
                    outcome = stop()
                    if inspect.isawaitable(outcome):
                        await outcome
                    break
            await svc.close()

    run(scenario())


def test_spec008_gateway_persona_injection(env, monkeypatch):
    async def body(g):
        result = await g.service.install("expert.demo.code-reviewer")
        assert result.success, result.to_dict()
        listed = await g.rpc("agents.list", {})
        assert "demo-code-reviewer" in [a["id"] for a in listed["agents"]]
        created = await g.rpc(
            "sessions.create", {"agentId": "demo-code-reviewer", "kind": "cli", "message": "hello"}
        )
        key = created["key"]
        assert key.startswith("agent:demo-code-reviewer:")
        # First assemble live-reads the referenced persona dir (and freezes the
        # snapshot for this key — spike t1 check 2/6 pattern).
        prompt = g.assemble("demo-code-reviewer", key)
        assert "DEMO-EXPERT-BODY-MARKER" in prompt  # AGENTS body injected
        assert "Reviews demo code carefully." in prompt  # SOUL role card injected
        assert "# Agent: Demo Reviewer" in prompt  # IDENTITY Name rendered
        # The builtin main agent never sees the market persona.
        main_created = await g.rpc(
            "sessions.create", {"agentId": "main", "kind": "cli", "message": "hi"}
        )
        main_prompt = g.assemble("main", main_created["key"])
        assert "DEMO-EXPERT-BODY-MARKER" not in main_prompt
        # IDENTITY.md is live-read + parsed: editing its Name field changes the
        # rendered "# Agent:" header of a NEW session (creature/vibe fields are
        # parsed but not prompt-rendered, so Name is the observable surface).
        identity_file = env.market_dir / "personas" / "demo-code-reviewer" / "IDENTITY.md"
        identity_file.write_text(
            identity_file.read_text(encoding="utf-8").replace(
                "- **Name:** Demo Reviewer", "- **Name:** IDENTITY-NAME-MARKER"
            ),
            encoding="utf-8",
        )
        id_probe = await g.rpc(
            "sessions.create", {"agentId": "demo-code-reviewer", "kind": "cli", "message": "id"}
        )
        assert "# Agent: IDENTITY-NAME-MARKER" in g.assemble("demo-code-reviewer", id_probe["key"])
        # Frozen snapshot: the same key keeps V1 after a disk edit; a new key live-reads.
        persona_file = env.market_dir / "personas" / "demo-code-reviewer" / "AGENTS.md"
        persona_file.write_text(
            persona_file.read_text(encoding="utf-8") + "\nV2-DISK-MARKER\n", encoding="utf-8"
        )
        assert "V2-DISK-MARKER" not in g.assemble("demo-code-reviewer", key)
        fresh = await g.rpc(
            "sessions.create", {"agentId": "demo-code-reviewer", "kind": "cli", "message": "again"}
        )
        assert "V2-DISK-MARKER" in g.assemble("demo-code-reviewer", fresh["key"])
        # agents.files.set auto-invalidates the frozen snapshot (update path).
        await g.rpc(
            "agents.files.set",
            {
                "agentId": "demo-code-reviewer",
                "name": "AGENTS.md",
                "content": persona_file.read_text(encoding="utf-8") + "\nV3-SET-MARKER\n",
            },
        )
        assert "V3-SET-MARKER" in g.assemble("demo-code-reviewer", key)

    _gateway_body(env, monkeypatch, [expert_listing(), demo_skill_listing()], body)


def test_spec008_gateway_spawn_member(env, monkeypatch):
    from opensquilla.tools.builtin import sessions as sessions_tools

    async def spawn(g, parent_key, agent_id, task):
        token = current_tool_context.set(
            ToolContext(agent_id="main", session_key=parent_key, is_owner=True)
        )
        try:
            raw = await sessions_tools.sessions_spawn(agent_id=agent_id, task=task)
        finally:
            current_tool_context.reset(token)
        return json.loads(raw) if isinstance(raw, str) else raw

    async def body(g):
        result = await g.service.install("team.demo-squad")
        assert result.success, result.to_dict()
        parent = await g.rpc(
            "sessions.create", {"agentId": "main", "kind": "cli", "message": "lead"}
        )
        parent_key = parent["key"]
        spawned = await spawn(g, parent_key, "demo-dev", "implement the demo feature")
        child_key = spawned["session_key"]
        assert child_key.startswith("agent:demo-dev:subagent:")
        item = await g.wait_capture(spawned["task_id"])
        assert item["session_key"] == child_key
        assert "DEMO-DEV-BODY-MARKER" in item["prompt"]  # AGENTS whitelisted for subagents
        assert "Implements demo features." in item["prompt"]  # SOUL whitelisted
        assert "demo-creature-beaver" not in item["prompt"]  # IDENTITY NOT injected
        lead_spawned = await spawn(g, parent_key, "demo-lead", "coordinate")
        lead_item = await g.wait_capture(lead_spawned["task_id"])
        assert "sessions_spawn(agent_id=" in lead_item["prompt"]
        assert "团队创建（TeamCreate）" not in lead_item["prompt"]  # contract rewritten
        # Uninstall symmetry at the spawn surface: hot removal, no restart.
        removed = await g.service.uninstall("team.demo-squad")
        assert removed.success, removed.to_dict()
        token = current_tool_context.set(
            ToolContext(agent_id="main", session_key=parent_key, is_owner=True)
        )
        try:
            with pytest.raises(ToolError, match="Agent not found: demo-dev"):
                await sessions_tools.sessions_spawn(agent_id="demo-dev", task="again")
        finally:
            current_tool_context.reset(token)

    _gateway_body(env, monkeypatch, [team_listing(), demo_skill_listing()], body)


def test_spec008_gateway_uninstall_hot_invisible(env, monkeypatch):
    async def body(g):
        assert (await g.service.install("expert.demo.code-reviewer")).success
        created = await g.rpc(
            "sessions.create", {"agentId": "demo-code-reviewer", "kind": "cli", "message": "hi"}
        )
        assert created.get("key")
        assert (await g.service.uninstall("expert.demo.code-reviewer")).success
        listed = await g.rpc("agents.list", {})
        assert "demo-code-reviewer" not in [a["id"] for a in listed["agents"]]
        refused = await g.rpc(
            "sessions.create", {"agentId": "demo-code-reviewer", "kind": "cli", "message": "hi"}
        )
        error = refused.get("error")
        code = error.get("code") if isinstance(error, dict) else getattr(error, "code", None)
        assert code == "agent.not_found"

    _gateway_body(env, monkeypatch, [expert_listing(), demo_skill_listing()], body)
