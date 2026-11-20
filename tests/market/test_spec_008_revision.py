"""SPEC-008 v1.1 revision acceptance (t9): F4 installable, F2 R3 guard,
F1 index-time missing_skills / id_collision_with, F6 CLI offline + preview,
plus the cross-shape wire contracts (§9.1 activation, §3.1 members).

Neutral demo fixtures only (expert demo.code-reviewer / team demo-squad with
demo-lead + demo-dev + demo-qa).  No brand literals, no machine paths.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_spec_004 import make_service, read_audit_lines, run
from test_spec_008_activation import (
    LEAD_BODY,
    ROSTER_MAP,
    demo_skill_listing,
    env,  # noqa: F401  (pytest fixture re-export)
    expert_listing,
    listed_ids,
    make_env_service,
    team_listing,
    _stamp_persona_digests,
)

from opensquilla.market import agent_install, read_surface
from opensquilla.market.contracts import Listing, ListingKind
from opensquilla.market.sources.base import LocalSource, _members_of, build_catalog
from opensquilla.market.transaction import MarketOperationResult


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _skill_listing(listing_id: str) -> Listing:
    ref = "octo/demo@" + "a" * 40 + ":skills/" + listing_id.split(".", 1)[-1]
    return Listing.from_payload(
        {
            "id": listing_id,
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


def _persona_md(skills=None, body="SOP: demo body.\n") -> str:
    lines = ["---", "displayName:", "  en: Demo Persona"]
    if skills is not None:
        lines.append("skills:")
        lines.extend(f"  - {sid}" for sid in skills)
    lines.append("---")
    return "\n".join(lines) + "\n" + body


def _write_persona(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _offline_service(env, monkeypatch, listings):
    """Offline CLI surface: no wired agent registry, offline=True (§9.3)."""

    service = make_service(
        env.tmp, monkeypatch, listings=_stamp_persona_digests(env, listings)
    )
    service.agent_registry = None
    service._offline = True
    return service


# ---------------------------------------------------------------------------
# §9.1 activation wire shape (A13)
# ---------------------------------------------------------------------------


def test_spec008_activation_wire(env, monkeypatch):
    # A clean expert (no frontmatter skills / maxTurns, small body) yields empty
    # missingSkills and personaWarnings — the three keys must still be present.
    clean_rel = "agents/demo-clean.md"
    _write_persona(env.tmp / "corpus", clean_rel, "# Demo Clean\n\nSOP: minimal.\n")
    clean = expert_listing(
        id="expert.demo.clean",
        name="Demo Clean",
        description_file=clean_rel,
        artifact={"mode": "bundle", "ref": clean_rel, "sha256": "0" * 64},
        i18n={"en": {"name": "Demo Clean"}},
    )
    service = make_env_service(env, monkeypatch, [clean, team_listing(), demo_skill_listing()])

    expert_result = run(service.install("expert.demo.clean"))
    assert expert_result.success, expert_result.to_dict()
    expert_activation = expert_result.to_dict()["activation"]
    assert expert_activation == {
        "agentIds": ["demo-clean"],
        "missingSkills": [],
        "personaWarnings": [],
    }
    assert "leadAgentId" not in expert_activation
    assert "memberAgentIds" not in expert_activation

    team_result = run(service.install("team.demo-squad"))
    assert team_result.success, team_result.to_dict()
    team_activation = team_result.to_dict()["activation"]
    assert team_activation["agentIds"] == ["demo-dev", "demo-qa", "demo-lead"]
    assert team_activation["leadAgentId"] == "demo-lead"
    assert team_activation["memberAgentIds"] == ["demo-dev", "demo-qa"]
    assert isinstance(team_activation["missingSkills"], list)
    assert isinstance(team_activation["personaWarnings"], list)

    # skill/plugin results carry no activation block at all.
    skill_result = MarketOperationResult(
        success=True, operation="install", listing_id="skill.demo-skill", kind="skill"
    )
    assert "activation" not in skill_result.to_dict()


# ---------------------------------------------------------------------------
# §3.1 extra.members wire shape (A14)
# ---------------------------------------------------------------------------


def test_spec008_members_wire():
    full = _members_of(
        "demo-lead[lead]|Demo Lead|Lead Organizer|/agents/demo-lead.md|avatars/a.png"
    )
    assert full == [
        {
            "ref": "demo-lead",
            "role": "lead",
            "name": "Demo Lead",
            "profession": "Lead Organizer",
            "prompt_file": "/agents/demo-lead.md",
            "avatar": "avatars/a.png",
        }
    ]

    # No [marker] ⇒ no role key; only one name bit ⇒ no profession key.
    no_marker = _members_of("demo-dev|Demo Dev|Developer|/agents/demo-dev.md")
    assert no_marker[0]["ref"] == "demo-dev"
    assert "role" not in no_marker[0]
    assert no_marker[0]["name"] == "Demo Dev"
    assert no_marker[0]["profession"] == "Developer"
    thin = _members_of("demo-x[worker]|Name Only")
    assert thin[0]["name"] == "Name Only"
    assert "profession" not in thin[0]

    # Placeholder cells are skipped entirely.
    assert _members_of("[]") == []

    # The parsed roster round-trips through a team listing's extra.members.
    team = team_listing()
    members = team.extra["members"]
    assert [m["ref"] for m in members] == ["demo-lead", "Demo.Dev", "demo-qa"]
    assert members[0]["role"] == "lead"
    assert all("prompt_file" in m for m in members)


# ---------------------------------------------------------------------------
# §9.2 installable_kind expansion (A15)
# ---------------------------------------------------------------------------


def test_spec008_installable_kind():
    assert ListingKind.EXPERT.installable_kind is True
    assert ListingKind.TEAM.installable_kind is True
    assert ListingKind.SKILL.installable_kind is True
    assert ListingKind.PLUGIN.installable_kind is True

    expert = expert_listing()
    team = team_listing()
    assert expert.installable is True
    assert team.installable is True
    assert len(expert.artifact.sha256) == 64
    # skill/plugin behavior unchanged.
    assert demo_skill_listing().installable is True

    # spec_lint keeps the same four-kind installable set.
    lint_path = Path(__file__).resolve().parents[2] / "_tools" / "spec_lint.py"
    spec = importlib.util.spec_from_file_location("spec_lint", lint_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["spec_lint"] = module
    spec.loader.exec_module(module)
    assert set(module.INSTALLABLE_KINDS) == {"skill", "plugin", "expert", "team"}


# ---------------------------------------------------------------------------
# §5.1 index-time missing_skills (A16)
# ---------------------------------------------------------------------------


def test_spec008_index_missing_skills(tmp_path):
    root_a = tmp_path / "src-a"
    root_b = tmp_path / "src-b"
    root_a.mkdir()
    root_b.mkdir()
    # Skill lives in source A; the expert/team personas live in source B — the
    # catalog-wide skill set must resolve across sources.
    skill = _skill_listing("skill.demo-review-pack")
    _write_persona(root_b, "agents/expert.md", _persona_md(["demo-review-pack", "demo-lint-pack"]))
    expert = expert_listing(
        id="expert.demo.reviewer",
        description_file="agents/expert.md",
        artifact={"mode": "bundle", "ref": "agents/expert.md", "sha256": "0" * 64},
    )
    _write_persona(root_b, "agents/lead.md", _persona_md(["demo-review-pack"]))
    _write_persona(root_b, "agents/dev.md", _persona_md(["demo-lint-pack", "demo-extra"]))
    _write_persona(root_b, "agents/qa.md", _persona_md([]))
    team = team_listing(
        id="team.demo-squad",
        description_file="agents/lead.md",
        artifact={"mode": "bundle", "ref": "agents/lead.md", "sha256": "0" * 64},
        members=[
            {"ref": "demo-lead", "role": "lead", "prompt_file": "/agents/lead.md"},
            {"ref": "demo-dev", "role": "worker", "prompt_file": "/agents/dev.md"},
            {"ref": "demo-qa", "role": "worker", "prompt_file": "/agents/qa.md"},
        ],
    )
    clean = expert_listing(
        id="expert.demo.clean",
        description_file="agents/clean.md",
        artifact={"mode": "bundle", "ref": "agents/clean.md", "sha256": "0" * 64},
    )
    _write_persona(root_b, "agents/clean.md", _persona_md(["demo-review-pack"]))

    sources = [LocalSource(root=root_a), LocalSource(root=root_b)]
    annotated = agent_install.annotate_persona_index(
        [skill, expert, team, clean], sources
    )
    by_id = {item.id: item for item in annotated}
    assert by_id["expert.demo.reviewer"].extra["missing_skills"] == ["demo-lint-pack"]
    # team = union of lead + member declarations, sorted + deduped.
    assert by_id["team.demo-squad"].extra["missing_skills"] == ["demo-extra", "demo-lint-pack"]
    assert by_id["expert.demo.clean"].extra["missing_skills"] == []
    # The annotation keys are persona-scoped: a skill listing passes through
    # unchanged (no missing_skills / id_collision_with injected).
    assert "missing_skills" not in by_id["skill.demo-review-pack"].extra
    assert "id_collision_with" not in by_id["skill.demo-review-pack"].extra


def test_spec008_index_missing_skills_build_integration(tmp_path):
    # End-to-end: build_catalog must run the annotation pass so the keys land in
    # the built catalog (cross-source skill resolution included).
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    root_a.mkdir()
    root_b.mkdir()
    _write_persona(root_a, "skills/review-pack.md", "# Demo Review Pack\n")
    _write_persona(root_b, "agents/reviewer.md", _persona_md(["demo-review-pack", "demo-lint-pack"]))
    skill_row = {
        "source": "demo-src", "id": "demo-review-pack", "expertType": "skill",
        "promptFile": "skills/review-pack.md", "displayName_en": "Demo Review Pack",
        "desc_en": "A demo skill.", "visibility": "public",
    }
    expert_row = {
        "source": "demo-src", "id": "demo.reviewer", "expertType": "agent",
        "promptFile": "agents/reviewer.md", "displayName_en": "Demo Reviewer",
        "desc_en": "Reviews demo code.", "visibility": "public",
    }
    out = tmp_path / "index"
    summary = build_catalog(
        [LocalSource(root=root_a, records=[skill_row]), LocalSource(root=root_b, records=[expert_row])],
        out, catalog_id="t9.demo", generated_at="2026-11-20T00:00:00Z",
    )
    catalog = json.loads((out / "catalog.json").read_text(encoding="utf-8"))
    listings = catalog.get("listings_inline") or []
    by_id = {item["id"]: item for item in listings}
    expert = by_id["expert.demo.reviewer"]
    assert expert["extra"]["missing_skills"] == ["demo-lint-pack"]
    assert expert["extra"]["id_collision_with"] == []
    # The persona artifact was digest-stamped at build time (installable gate).
    assert len(expert["artifact"]["sha256"]) == 64


# ---------------------------------------------------------------------------
# §8.1 index-time id_collision_with (A17)
# ---------------------------------------------------------------------------


def test_spec008_index_id_collision(tmp_path):
    root = tmp_path / "src"
    root.mkdir()

    def _expert(listing_id):
        return expert_listing(
            id=listing_id,
            description_file="agents/x.md",
            artifact={"mode": "bundle", "ref": "agents/x.md", "sha256": "0" * 64},
        )

    # Normalization collision: dots ≡ dashes.
    a = _expert("expert.foo.bar")
    b = _expert("expert.foo-bar")
    # Truncation collision: two long stems sharing the first 64 normalized chars.
    long_stem = "t" * 70
    c = _expert("expert." + long_stem + "aa")
    d = _expert("expert." + long_stem + "bb")
    # normalize → main is flagged against the builtin id.
    m = _expert("expert.main")
    # No collision.
    solo = _expert("expert.solo")

    annotated = agent_install.annotate_persona_index(
        [a, b, c, d, m, solo], [LocalSource(root=root)]
    )
    by_id = {item.id: item for item in annotated}
    assert by_id["expert.foo.bar"].extra["id_collision_with"] == ["expert.foo-bar"]
    assert by_id["expert.foo-bar"].extra["id_collision_with"] == ["expert.foo.bar"]
    assert by_id[c.id].extra["id_collision_with"] == [d.id]
    assert by_id[d.id].extra["id_collision_with"] == [c.id]
    assert by_id["expert.main"].extra["id_collision_with"] == ["main"]
    assert by_id["expert.solo"].extra["id_collision_with"] == []
    # Listings are retained (warning, not rejection).
    assert len(annotated) == 6


# ---------------------------------------------------------------------------
# §4.1 R3 disambiguation golden vectors (A18)
# ---------------------------------------------------------------------------


def test_spec008_r3_disambiguation():
    rewrite = agent_install.rewrite_team_contract
    r3 = agent_install.R3_SENTENCE
    r5 = agent_install.R5_SENTENCE

    # Positive: prose mentions name + subagent_type but no dispatch literal ⇒ R3.
    pos = "子任务命名 CRITICAL：Agent 工具的 name 参数=成员 Agent ID、subagent_type 同值。"
    assert rewrite(pos, ROSTER_MAP) == r3

    # Negative: per-member dispatch literals (roster SOURCE ids) ⇒ R4 per-id,
    # never whole-line R3.  Demo.Dev normalizes to demo-dev (B6).
    neg = 'name:"Demo.Dev", subagent_type:"demo-qa"'
    assert rewrite(neg, ROSTER_MAP) == 'agent_id:"demo-dev", agent_id:"demo-qa"'

    # Mixed: literal + prose skeleton ⇒ R4/R6/R5, prose preserved verbatim.
    mix = '调用 Agent 工具派发（如 name:"Demo.Dev"），subagent_type 同值，等待成员完成。'
    expected = (
        '调用 sessions_spawn 工具派发（如 agent_id:"demo-dev"），subagent_type 同值，'
        + r5
        + "。"
    )
    assert rewrite(mix, ROSTER_MAP) == expected

    # Idempotence (B5) for every vector.
    for text in (pos, neg, mix):
        once = rewrite(text, ROSTER_MAP)
        assert rewrite(once, ROSTER_MAP) == once

    # Live lead corpus: exactly one R3 sentence, per-member literals intact.
    live = rewrite(LEAD_BODY, ROSTER_MAP)
    assert live.count(r3) == 1
    assert 'agent_id:"demo-dev"' in live
    assert 'agent_id:"demo-qa"' in live


# ---------------------------------------------------------------------------
# §9.3 CLI offline activation (A19)
# ---------------------------------------------------------------------------


def test_spec008_cli_offline_activation(env, monkeypatch):
    config_path = env.tmp / "config.toml"
    monkeypatch.setenv("OPENSQUILLA_GATEWAY_CONFIG_PATH", str(config_path))
    service = _offline_service(env, monkeypatch, [expert_listing()])

    result = run(service.install("expert.demo.code-reviewer"))
    assert result.success, result.to_dict()
    assert "restart required" in result.message
    assert "(hot, no restart)" not in result.message

    # Persisted to config.toml [[agents]] via the public config store.
    assert config_path.is_file()
    parsed = tomllib.loads(config_path.read_text(encoding="utf-8"))
    agents = parsed.get("agents", [])
    entry = next(a for a in agents if a.get("id") == "demo-code-reviewer")
    persona_dir = env.market_dir / "personas" / "demo-code-reviewer"
    assert entry["workspace"] == str(persona_dir)
    assert (persona_dir / "AGENTS.md").is_file()
    # The wired (running-gateway) registry does NOT hot-see an offline install.
    assert "demo-code-reviewer" not in listed_ids(env.registry)
    # Ledger + audit still written.
    ledger = json.loads((env.market_dir / "activations.json").read_text(encoding="utf-8"))
    assert "expert.demo.code-reviewer" in ledger["activations"]
    assert any(
        line["op"] == "agent_install" for line in read_audit_lines()
    )

    # Symmetric offline uninstall.
    uninstall = run(service.uninstall("expert.demo.code-reviewer"))
    assert uninstall.success, uninstall.to_dict()
    assert "restart required" in uninstall.message
    parsed = tomllib.loads(config_path.read_text(encoding="utf-8"))
    assert all(a.get("id") != "demo-code-reviewer" for a in parsed.get("agents", []))
    assert not persona_dir.exists()
    ledger = json.loads((env.market_dir / "activations.json").read_text(encoding="utf-8"))
    assert "expert.demo.code-reviewer" not in ledger["activations"]


def test_spec008_online_rpc_registry_unavailable(env, monkeypatch):
    # Online RPC surface without a wired registry still refuses (regression).
    service = make_env_service(env, monkeypatch, [expert_listing()])
    service.agent_registry = None
    result = run(service.install("expert.demo.code-reviewer"))
    assert not result.success
    assert "AGENT_REGISTRY_UNAVAILABLE" in [
        d["code"] for d in result.to_dict()["diagnostics"]
    ]


# ---------------------------------------------------------------------------
# §9.4 info activationPreview (A20)
# ---------------------------------------------------------------------------


def test_spec008_info_activation_preview():
    expert = expert_listing(
        extra={"missing_skills": ["demo-lint-pack"], "id_collision_with": ["expert.other"]}
    )
    team = team_listing()
    skill = demo_skill_listing()
    listings = [expert, team, skill]

    expert_info = read_surface.info_listing("expert.demo.code-reviewer", listings=listings)
    assert expert_info.success, expert_info.to_dict()
    expert_row = expert_info.data[0]
    assert expert_row["installable"] is True
    preview = expert_row["activationPreview"]
    assert preview["agentIds"] == ["demo-code-reviewer"]
    assert preview["missingSkills"] == ["demo-lint-pack"]
    assert preview["idCollisionWith"] == ["expert.other"]
    assert "leadAgentId" not in preview
    assert "memberAgentIds" not in preview

    team_info = read_surface.info_listing("team.demo-squad", listings=listings)
    team_preview = team_info.data[0]["activationPreview"]
    assert team_preview["agentIds"] == ["demo-dev", "demo-qa", "demo-lead"]
    assert team_preview["leadAgentId"] == "demo-lead"
    assert team_preview["memberAgentIds"] == ["demo-dev", "demo-qa"]
    assert isinstance(team_preview["missingSkills"], list)
    assert isinstance(team_preview["idCollisionWith"], list)

    skill_info = read_surface.info_listing("skill.demo-skill", listings=listings)
    assert "activationPreview" not in skill_info.data[0]
