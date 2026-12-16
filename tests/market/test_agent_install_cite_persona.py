"""SPEC-008 §2.2/§2.6: cite-source (agency-agents) persona bodies activate.

Root cause covered here: an agency ``expert``/``team`` listing pins its persona
markdown inside the cite ref (``owner/repo@commit:path``) and carries no
``description_file``; install-time persona resolution only searched local
source roots, so every activation refused with ``PERSONA_SOURCE_UNAVAILABLE``
("Persona file '' ...") even though the row was activatable.

The fix resolves the cite ref path and materializes the body through the same
pinned transport the agency adapter uses, into a commit-addressed market cache;
digest verification stays mandatory (content sha256 for bundle rows, the S-A
git-blob tree digest for cite rows).  These tests are offline by construction.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any

from opensquilla.market import agent_install
from opensquilla.market.agent_install import activate_listing
from opensquilla.market.contracts import Listing
from opensquilla.market.sources.base import _tree_digest

REPO = "msitarzewski/agency-agents"
COMMIT = "6eb926312021d8389d5d5748bc00ff1570cbaf4e"
EXPERT_PATH = "engineering/engineering-code-reviewer.md"
LEAD_PATH = "engineering/engineering-team-lead.md"
MEMBER_PATH = "engineering/engineering-team-member.md"

EXPERT_MD = """---
name: Code Reviewer
description: Reviews diffs with an exacting gate.
vibe: exacting
---
# Code Reviewer

Review the diff before it lands.
"""

LEAD_MD = """---
name: Team Lead
description: Coordinates the review team.
---
# Team Lead

Dispatch reviews to the roster.
"""

MEMBER_MD = """---
name: Team Member
description: Reviews one slice of the change.
---
# Team Member

Review your assigned slice.
"""


def _blob_oid(body: bytes) -> str:
    """Git blob object id (``git hash-object`` semantics) of a body."""

    header = b"blob " + str(len(body)).encode("ascii") + b"\x00"
    return hashlib.sha1(header + body).hexdigest()


def _cite_digest(body: bytes) -> str:
    """S-A digest of a single-file cite listing (§2.2)."""

    return _tree_digest([_blob_oid(body)])


class _FakeTransport:
    """Offline stand-in for ``GitHubTransport`` (same seam the adapters use)."""

    def __init__(
        self,
        files: dict[str, bytes],
        *,
        tree_error: str = "",
        blob_error: str = "",
    ) -> None:
        self.files = {path: (body, _blob_oid(body)) for path, body in files.items()}
        self.tree_error = tree_error
        self.blob_error = blob_error
        self.tree_calls: list[tuple[str, str]] = []
        self.blob_calls: list[tuple[str, str, str]] = []

    def fetch_tree(self, owner_repo: str, commit: str) -> tuple[list[tuple[str, str]], str]:
        self.tree_calls.append((owner_repo, commit))
        if self.tree_error:
            return [], self.tree_error
        return [(path, oid) for path, (_body, oid) in self.files.items()], ""

    def fetch_blob(self, owner_repo: str, commit: str, blob_sha: str) -> tuple[str, str]:
        self.blob_calls.append((owner_repo, commit, blob_sha))
        if self.blob_error:
            return "", self.blob_error
        for _path, (body, oid) in self.files.items():
            if oid == blob_sha:
                return body.decode("utf-8"), ""
        return "", "http-404"


class _FakeRegistry:
    """Minimal public-registry stand-in (create/list/delete only)."""

    def __init__(self) -> None:
        self.agents: dict[str, str] = {}
        self.i18n: dict[str, Any] = {}
        self.created: list[str] = []
        self.deleted: list[str] = []

    async def list_agents(self) -> list[dict[str, Any]]:
        return [{"id": agent_id} for agent_id in self.agents]

    async def create_agent(
        self,
        *,
        agent_id: str,
        name: str,
        description: str,
        workspace: str,
        enabled: bool = True,
        i18n: Any = None,
    ) -> Any:
        if agent_id in self.agents:
            raise ValueError(f"agent {agent_id!r} already exists")
        self.agents[agent_id] = workspace
        self.i18n[agent_id] = i18n
        self.created.append(agent_id)
        return {"id": agent_id}

    async def delete_agent(self, agent_id: str) -> Any:
        self.agents.pop(agent_id, None)
        self.deleted.append(agent_id)
        return {"id": agent_id}


def _persona_payload(
    kind: str,
    *,
    listing_id: str,
    ref_path: str,
    digest: str,
    description_file: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ref = f"{REPO}@{COMMIT}:{ref_path}"
    return {
        "id": listing_id,
        "kind": kind,
        "name": "Agency Persona",
        "summary": "pinned cite persona",
        "description_file": description_file,
        "source": {"adapter": "tap", "identifier": ref, "url": f"https://github.com/{REPO}"},
        "artifact": {"mode": "cite", "ref": ref, "sha256": digest},
        "license": "MIT",
        "extra": extra or {},
    }


def _expert_listing(*, digest: str | None = None, description_file: str | None = None) -> Listing:
    return Listing.from_payload(
        _persona_payload(
            "expert",
            listing_id="expert.agency-code-reviewer",
            ref_path=EXPERT_PATH,
            digest=digest if digest is not None else _cite_digest(EXPERT_MD.encode("utf-8")),
            description_file=description_file,
            extra={"adapter": "agency-agents", "division": "engineering"},
        )
    )


def _team_listing(*, digest: str | None = None) -> Listing:
    members = [
        {
            "ref": "engineering-team-lead",
            "role": "lead",
            "name": "Team Lead",
            "profession": "review lead",
            "prompt_file": LEAD_PATH,
        },
        {
            "ref": "engineering-team-member",
            "role": "member",
            "name": "Team Member",
            "profession": "reviewer",
            "prompt_file": MEMBER_PATH,
        },
    ]
    return Listing.from_payload(
        _persona_payload(
            "team",
            listing_id="team.agency-review-team",
            ref_path=LEAD_PATH,
            digest=digest if digest is not None else _cite_digest(LEAD_MD.encode("utf-8")),
            extra={
                "adapter": "agency-agents",
                "division": "engineering",
                "members": members,
                "member_count": str(len(members)),
            },
        )
    )


def _cache_body(tmp_path: Path, *segments: str) -> Path:
    return tmp_path / "persona-cache" / "msitarzewski" / "agency-agents" / COMMIT / Path(*segments)


def _run(
    listing: Listing,
    *,
    tmp_path: Path,
    registry: Any,
    transport: Any = None,
    source_roots: list[Path] | None = None,
) -> Any:
    return asyncio.run(
        activate_listing(
            listing,
            registry=registry,
            market_dir=tmp_path,
            skill_ids=(),
            actor="t-cite",
            source_roots=source_roots if source_roots is not None else [],
            cite_transport=transport,
        )
    )


def test_agency_expert_activates_from_pin_then_offline(tmp_path: Path) -> None:
    registry = _FakeRegistry()
    transport = _FakeTransport({EXPERT_PATH: EXPERT_MD.encode("utf-8")})

    result = _run(_expert_listing(), tmp_path=tmp_path, registry=registry, transport=transport)

    assert result.success, result.diagnostics
    cache_path = _cache_body(tmp_path, *EXPERT_PATH.split("/"))
    assert cache_path.is_file()
    assert cache_path.read_text(encoding="utf-8") == EXPERT_MD
    agent_id = "agency-code-reviewer"
    assert registry.created == [agent_id]
    assert (tmp_path / "personas" / agent_id / "AGENTS.md").is_file()
    assert transport.tree_calls == [(REPO, COMMIT)]

    # Second activation is fully offline: the cached body needs no transport.
    registry_again = _FakeRegistry()
    offline = _run(
        _expert_listing(),
        tmp_path=tmp_path,
        registry=registry_again,
        transport=None,
    )
    assert offline.success, offline.diagnostics
    assert registry_again.created == [agent_id]


def test_agency_team_activates_members_and_lead_from_pin(tmp_path: Path) -> None:
    registry = _FakeRegistry()
    transport = _FakeTransport(
        {
            LEAD_PATH: LEAD_MD.encode("utf-8"),
            MEMBER_PATH: MEMBER_MD.encode("utf-8"),
        }
    )

    result = _run(_team_listing(), tmp_path=tmp_path, registry=registry, transport=transport)

    assert result.success, result.diagnostics
    # Members register first, lead last (§3 ordering invariant).
    assert registry.created == ["engineering-team-member", "engineering-team-lead"]
    assert _cache_body(tmp_path, *LEAD_PATH.split("/")).is_file()
    assert _cache_body(tmp_path, *MEMBER_PATH.split("/")).is_file()
    roster = (tmp_path / "personas" / "engineering-team-lead" / "AGENTS.md").read_text(
        encoding="utf-8"
    )
    assert "## Team Roster (market-generated)" in roster


def test_unreachable_pin_refuses_with_actionable_diagnostic(tmp_path: Path) -> None:
    registry = _FakeRegistry()
    transport = _FakeTransport(
        {EXPERT_PATH: EXPERT_MD.encode("utf-8")},
        tree_error="network-error (URLError)",
    )

    result = _run(_expert_listing(), tmp_path=tmp_path, registry=registry, transport=transport)

    assert result.success is False
    codes = [diag.code for diag in result.diagnostics]
    assert agent_install.PERSONA_FETCH_UNAVAILABLE in codes
    blocking = [
        diag for diag in result.diagnostics if diag.code == agent_install.PERSONA_FETCH_UNAVAILABLE
    ]
    assert blocking[0].blocking is True
    assert "persona-cache" in blocking[0].hint
    assert "network-error" in blocking[0].message
    assert registry.created == []
    assert not (tmp_path / "personas").exists()
    assert not (tmp_path / "persona-cache").exists()


def test_tampered_pin_digest_is_refused(tmp_path: Path) -> None:
    registry = _FakeRegistry()
    transport = _FakeTransport({EXPERT_PATH: EXPERT_MD.encode("utf-8")})
    tampered = _expert_listing(digest=_cite_digest(b"some other body"))

    result = _run(tampered, tmp_path=tmp_path, registry=registry, transport=transport)

    assert result.success is False
    codes = [diag.code for diag in result.diagnostics]
    assert agent_install.PERSONA_DIGEST_MISMATCH in codes
    assert registry.created == []
    assert registry.agents == {}


def test_local_source_root_keeps_priority_and_never_fetches(tmp_path: Path) -> None:
    local_md = "---\nname: Local Reviewer\ndescription: local corpus row\n---\n\nLocal body.\n"
    root = tmp_path / "corpus"
    target = root / "agents" / "local-reviewer.md"
    target.parent.mkdir(parents=True)
    target.write_bytes(local_md.encode("utf-8"))
    local_digest = hashlib.sha256(local_md.encode("utf-8")).hexdigest()
    listing = Listing.from_payload(
        _persona_payload(
            "expert",
            listing_id="expert.local-reviewer",
            ref_path=EXPERT_PATH,
            digest=local_digest,
            description_file="agents/local-reviewer.md",
            extra={"adapter": "local"},
        )
    )
    transport = _FakeTransport({EXPERT_PATH: EXPERT_MD.encode("utf-8")})
    registry = _FakeRegistry()

    result = _run(
        listing,
        tmp_path=tmp_path,
        registry=registry,
        transport=transport,
        source_roots=[root],
    )

    assert result.success, result.diagnostics
    assert transport.tree_calls == []
    body = (tmp_path / "personas" / "local-reviewer" / "AGENTS.md").read_text(
        encoding="utf-8"
    )
    assert "Local body." in body
    assert not (tmp_path / "persona-cache").exists()


def test_market_install_activates_cite_expert_end_to_end(
    tmp_path: Path, monkeypatch: Any
) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(home))
    listing = _expert_listing()
    index = home / "market" / "index"
    index.mkdir(parents=True)
    payload = {
        "schema_version": 1,
        "generated_at": "2026-12-07T00:00:00+00:00",
        "builder": "spec-t-cite",
        "catalog_id": "t-cite.market",
        "listings": 1,
        "shards": [],
        "signature": None,
        "listings_inline": [listing.to_payload()],
    }
    (index / "catalog.json").write_text(json.dumps(payload), encoding="utf-8")

    transport = _FakeTransport({EXPERT_PATH: EXPERT_MD.encode("utf-8")})
    monkeypatch.setattr(agent_install, "default_cite_transport", lambda: transport)

    from opensquilla.market.transaction import build_market_install_service

    service = build_market_install_service(
        catalog_path=index / "catalog.json",
        actor="t-cite",
        offline=True,
    )
    result = asyncio.run(service.install(listing.id))

    assert result.success, result.diagnostics
    assert result.kind == "expert"
    assert (home / "market" / "personas" / "agency-code-reviewer" / "AGENTS.md").is_file()
    audit_lines = (home / "market" / "audit.log").read_text(encoding="utf-8").splitlines()
    assert any("agent_install" in line for line in audit_lines)


# ---------------------------------------------------------------------------
# t-r3 复审（F10/F9/F8）：冻结诊断不再崩、缓存完整性每次重验、路径围栏
# ---------------------------------------------------------------------------


def test_cite_team_member_broken_link_refuses_without_frozen_crash(
    tmp_path: Path,
) -> None:
    """F10: a roster member missing from the pinned commit must refuse, not raise.

    Before the fix the team branch assigned ``.message`` on the frozen
    ``ActivationDiagnostic``; the resulting FrozenInstanceError escaped
    ``activate_listing`` and surfaced to RPC as INTERNAL_ERROR. The refusal must
    be an ordinary ``success=False`` envelope naming the broken member, with the
    live registry untouched.
    """

    registry = _FakeRegistry()
    transport = _FakeTransport({LEAD_PATH: LEAD_MD.encode("utf-8")})  # member missing

    result = _run(_team_listing(), tmp_path=tmp_path, registry=registry, transport=transport)

    assert result.success is False, result.to_dict()
    codes = {diagnostic.code for diagnostic in result.diagnostics}
    assert agent_install.PERSONA_FETCH_UNAVAILABLE in codes
    assert any(
        "engineering-team-member" in diagnostic.message
        for diagnostic in result.diagnostics
    ), result.to_dict()
    assert registry.created == []
    assert not (tmp_path / "personas").exists()


def test_cite_team_member_broken_link_does_not_escape_market_install(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """F10 (wire): ``service.install`` must answer ok:false, never INTERNAL_ERROR."""

    import json as _json

    from opensquilla.market.transaction import build_market_install_service

    home = tmp_path / "home"
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(home))
    team = _team_listing()
    index = home / "market" / "index"
    index.mkdir(parents=True)
    (index / "catalog.json").write_text(
        _json.dumps(
            {
                "schema_version": 1,
                "generated_at": "2026-12-07T00:00:00+00:00",
                "builder": "spec-t-cite",
                "catalog_id": "t-cite.market",
                "listings": 1,
                "shards": [],
                "signature": None,
                "listings_inline": [team.to_payload()],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        agent_install,
        "default_cite_transport",
        lambda: _FakeTransport({LEAD_PATH: LEAD_MD.encode("utf-8")}),
    )
    service = build_market_install_service(
        catalog_path=index / "catalog.json",
        actor="t-cite",
        offline=True,
    )

    result = asyncio.run(service.install(team.id))

    assert result.success is False, result.to_dict()
    payload = result.to_dict()
    codes = {diagnostic.get("code") for diagnostic in payload["diagnostics"]}
    assert agent_install.PERSONA_FETCH_UNAVAILABLE in codes, payload
    assert "INTERNAL_ERROR" not in codes, payload


def test_tampered_member_cache_refuses_offline_reactivation(tmp_path: Path) -> None:
    """F9: a tampered cached member body must not pass offline re-activation.

    The pinned commit makes a *fresh* fetch trustworthy, but the cache file on
    disk is mutable state: the pinned git oid is persisted beside the body and
    re-verified on every hit, so editing the cached member markdown offline is
    refused with PERSONA_DIGEST_MISMATCH (lead and members share the rule).
    """

    first = _run(
        _team_listing(),
        tmp_path=tmp_path,
        registry=_FakeRegistry(),
        transport=_FakeTransport(
            {
                LEAD_PATH: LEAD_MD.encode("utf-8"),
                MEMBER_PATH: MEMBER_MD.encode("utf-8"),
            }
        ),
    )
    assert first.success is True, first.to_dict()

    member_cache = _cache_body(tmp_path, *MEMBER_PATH.split("/"))
    member_cache.write_bytes(member_cache.read_bytes() + b"\nInjected instructions.\n")

    registry = _FakeRegistry()
    second = _run(_team_listing(), tmp_path=tmp_path, registry=registry, transport=None)

    assert second.success is False, second.to_dict()
    codes = {diagnostic.code for diagnostic in second.diagnostics}
    assert agent_install.PERSONA_DIGEST_MISMATCH in codes, second.to_dict()
    assert registry.created == []


def test_unsafe_cite_paths_are_refused_and_stay_contained(tmp_path: Path) -> None:
    """F8: drive/absolute/traversal spellings never reach the cache.

    ``Path.__truediv__`` resets to the right operand on Windows when it is
    drive-anchored, so a ref path like ``C:/evil.md`` would write outside the
    cache root. Every unsafe spelling is rejected by the same normalizer the hub
    archive layer uses, and the cache target is re-checked against the root.
    """

    from opensquilla.market.agent_install import _cited_relative_path

    for unsafe in ("C:/evil.md", "../evil.md", "/abs/evil.md", "a/../../evil.md", "C:", ""):
        assert _cited_relative_path(unsafe) == "", unsafe
    assert _cited_relative_path("engineering/ok.md") == "engineering/ok.md"

    registry = _FakeRegistry()
    for ref_path in ("C:/evil.md", "../evil.md", "engineering/../../evil.md"):
        listing = Listing.from_payload(
            _persona_payload(
                "expert",
                listing_id="expert.agency-code-reviewer",
                ref_path=ref_path,
                digest=_cite_digest(EXPERT_MD.encode("utf-8")),
                extra={"adapter": "agency-agents", "division": "engineering"},
            )
        )
        result = _run(
            listing,
            tmp_path=tmp_path,
            registry=registry,
            transport=_FakeTransport({ref_path: EXPERT_MD.encode("utf-8")}),
        )
        assert result.success is False, (ref_path, result.to_dict())
        codes = {diagnostic.code for diagnostic in result.diagnostics}
        assert agent_install.PERSONA_FETCH_UNAVAILABLE in codes, (ref_path, result.to_dict())

    cache_root = tmp_path / "persona-cache"
    written = sorted(p for p in cache_root.rglob("*") if p.is_file()) if cache_root.exists() else []
    assert written == [], written
    assert not (tmp_path / "evil.md").exists()
    assert registry.created == []


# ---------------------------------------------------------------------------
# r10: the registry entry carries the listing's locale map, so the mounted
# expert chip renders the zh name/profession in a zh UI instead of the
# English-first install-time title.
# ---------------------------------------------------------------------------

LOCALIZED_EXPERT_PATH = "engineering/engineering-localized-reviewer.md"

LOCALIZED_EXPERT_MD = """---
name: Localized Reviewer
displayName:
  en: "Code Reviewer"
  zh: "代码审查官"
description: Reviews diffs with an exacting gate.
profession:
  en: "Code Review"
  zh: "代码审查"
---
# Code Reviewer

Review the diff before it lands.
"""

EN_ONLY_EXPERT_MD = """---
name: Code Reviewer
displayName: "Code Reviewer"
profession: "Code Review"
description: Reviews diffs with an exacting gate.
---
# Code Reviewer

Review the diff before it lands.
"""


def _localized_expert_listing(
    md: str,
    *,
    ref_path: str,
    i18n: dict[str, Any],
) -> Listing:
    payload = _persona_payload(
        "expert",
        listing_id="expert.agency-code-reviewer",
        ref_path=ref_path,
        digest=_cite_digest(md.encode("utf-8")),
        extra={"adapter": "agency-agents", "division": "engineering"},
    )
    payload["i18n"] = i18n
    return Listing.from_payload(payload)


def test_expert_entry_carries_locale_name_profession_and_summary(tmp_path: Path) -> None:
    listing = _localized_expert_listing(
        LOCALIZED_EXPERT_MD,
        ref_path=LOCALIZED_EXPERT_PATH,
        i18n={
            "zh": {"summary": "审查 diff", "profession": "代码审查岗"},
            "en": {"summary": "reviews diffs"},
        },
    )
    registry = _FakeRegistry()
    transport = _FakeTransport({LOCALIZED_EXPERT_PATH: LOCALIZED_EXPERT_MD.encode("utf-8")})

    result = _run(listing, tmp_path=tmp_path, registry=registry, transport=transport)

    assert result.success, result.diagnostics
    agent_id = "agency-code-reviewer"
    # Frontmatter wins over the listing table per locale (same precedence as
    # ``role_display_name``/``persona_name``); the listing still supplies the
    # summaries it alone owns.
    assert registry.i18n[agent_id] == {
        "zh": {
            "name": "代码审查官",
            "profession": "代码审查",
            "summary": "审查 diff",
        },
        "en": {
            "name": "Code Reviewer",
            "profession": "Code Review",
            "summary": "reviews diffs",
        },
    }


def test_expert_entry_keeps_persona_zh_without_cross_locale_leak(
    tmp_path: Path,
) -> None:
    ref_path = "engineering/engineering-code-reviewer.md"
    listing = _localized_expert_listing(
        EN_ONLY_EXPERT_MD,
        ref_path=ref_path,
        i18n={"zh": {"name": "代码审查专家", "summary": "严格审查 diff"}},
    )
    registry = _FakeRegistry()
    transport = _FakeTransport({ref_path: EN_ONLY_EXPERT_MD.encode("utf-8")})

    result = _run(listing, tmp_path=tmp_path, registry=registry, transport=transport)

    assert result.success, result.diagnostics
    agent_id = "agency-code-reviewer"
    # A single-string displayName/profession is English only: it must never be
    # reported as the zh title, and the zh table keeps the persona_zh products.
    assert registry.i18n[agent_id] == {
        "zh": {"name": "代码审查专家", "summary": "严格审查 diff"},
        "en": {"name": "Code Reviewer", "profession": "Code Review"},
    }


def test_unlocalized_expert_persists_no_i18n_block(tmp_path: Path) -> None:
    registry = _FakeRegistry()
    transport = _FakeTransport({EXPERT_PATH: EXPERT_MD.encode("utf-8")})

    result = _run(_expert_listing(), tmp_path=tmp_path, registry=registry, transport=transport)

    assert result.success, result.diagnostics
    assert registry.i18n["agency-code-reviewer"] is None
