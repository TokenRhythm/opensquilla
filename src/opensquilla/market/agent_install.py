"""SPEC-008: hot activation of expert/team listings (market-owned module).

Install semantics for the persona kinds (SPEC-008 §0): ``market.install`` on
an ``expert`` or ``team`` listing does NOT run the hub skill transaction --
it activates agents in the running gateway process through the public
:class:`opensquilla.agents.registry.AgentRegistry` API:

* expert: one persona directory under ``<market home>/market/personas/``
  (market-owned, referenced by ``entry.workspace``) + one ``create_agent``.
* team: lead + every roster member, members registered first (roster order),
  lead last; the lead corpus passes the deterministic contract rewrite
  (§4 R1-R6) and gains a generated roster section.
* uninstall: symmetric ``delete_agent`` + persona-dir + ledger cleanup (§7).

Hard invariants honoured here:

* No hub/engine internals are touched -- only the public registry API and
  market-owned files.  No new HTTP endpoints or RPC methods (the existing
  ``market.install`` / ``market.uninstall`` surfaces branch on listing kind).
* Directory before registration (§1): execution workspaces resolve strict,
  so the persona files must exist before ``create_agent`` runs.
* All-or-nothing preflight (§3/§8): id conflicts, roster integrity and the
  contract rewrite are validated with zero mutations; a mid-registration
  failure rolls back the agents/dirs created so far.
* ``activations.json`` is a state ledger, NOT a lock (I-B); mutual exclusion
  reuses the hub ``mutation_lock_for`` the caller already holds.
* Every terminal outcome writes exactly one ``audit.log`` line through
  :func:`opensquilla.market.transaction.write_market_audit_line`
  (ops ``agent_install`` / ``team_install`` / ``agent_uninstall``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from opensquilla.agent_ids import normalize_agent_id
from opensquilla.market.contracts import (
    MAX_I18N_SUMMARY_LENGTH,
    MAX_NAME_LENGTH,
    ArtifactMode,
    Listing,
    ListingKind,
)
from opensquilla.market.home import market_home
from opensquilla.market.transaction import (
    MarketOperationResult,
    gateway_config_target,
    write_market_audit_line,
)

__all__ = [
    "AGENT_ID_CONFLICT_CHECK",
    "PERSONA_BODY_BUDGET",
    "ActivationDiagnostic",
    "ContractRewriteError",
    "activate_listing",
    "activation_preview",
    "activations_path",
    "annotate_persona_index",
    "deactivate_listing",
    "not_installed_diagnostic",
    "persona_agent_id",
    "preflight_agent_ids",
    "read_activation",
    "read_activations",
    "registry_unavailable_diagnostic",
    "rewrite_team_contract",
]

#: SPEC-008 §8 diagnostic code for every id-conflict refusal flavour.
AGENT_ID_CONFLICT_CHECK = "AGENT_ID_CONFLICT"

#: SPEC-008 §2 budget guardrail: per-file injection budget (characters).
#: Over-budget bodies are WARNED about, never refused or truncated.
PERSONA_BODY_BUDGET = 20000

#: SOUL role-card ceiling (§2: short card, no body duplication).
SOUL_CARD_BUDGET_BYTES = 1024

PERSONAS_DIRNAME = "personas"
ACTIVATIONS_FILENAME = "activations.json"
#: SPEC-008 §2.6: pinned cite persona bodies cached under ``<market dir>``.
PERSONA_CACHE_DIRNAME = "persona-cache"

# -- diagnostic codes (market-owned; the hub enum is never extended) ---------
AGENT_REGISTRY_UNAVAILABLE = "AGENT_REGISTRY_UNAVAILABLE"
TEAM_LEAD_INVALID = "TEAM_LEAD_INVALID"
TEAM_MEMBER_INVALID = "TEAM_MEMBER_INVALID"
TEAM_MEMBER_COUNT_MISMATCH = "TEAM_MEMBER_COUNT_MISMATCH"
TEAM_MEMBER_BROKEN_LINK = "TEAM_MEMBER_BROKEN_LINK"
CONTRACT_UNKNOWN_MEMBER = "CONTRACT_UNKNOWN_MEMBER"
PERSONA_DIGEST_MISMATCH = "PERSONA_DIGEST_MISMATCH"
PERSONA_SOURCE_UNAVAILABLE = "PERSONA_SOURCE_UNAVAILABLE"
PERSONA_FETCH_UNAVAILABLE = "PERSONA_FETCH_UNAVAILABLE"
AGENT_CREATE_FAILED = "AGENT_CREATE_FAILED"
AGENT_ALREADY_ABSENT = "AGENT_ALREADY_ABSENT"
NOT_INSTALLED = "NOT_INSTALLED"

#: SPEC-008 §2 known IDENTITY label:value fields (identity/parser.py:20).
_IDENTITY_LABELS: tuple[tuple[str, str], ...] = (
    ("name", "Name"),
    ("emoji", "Emoji"),
    ("creature", "Creature"),
    ("vibe", "Vibe"),
    ("theme", "Theme"),
    ("avatar", "Avatar"),
)

_FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*\r?\n?", re.DOTALL)

# SPEC-008 §4 R4 dispatch literals: name/subagent_type with := and optional
# quotes.  The lookbehind keeps ``filename:`` / ``surname=`` out of the match.
_DISPATCH_LITERAL_RE = re.compile(
    r"(?<![A-Za-z0-9_])(name|subagent_type)\s*[:=]\s*[\"']?([A-Za-z0-9_.\-]+)[\"']?"
)
_OBLIGATION_RE = re.compile(r"必须|只能|严禁")
_WAIT_PHRASE_RE = re.compile(r"等待成员完成|等待所有成员|收集结果")

R1_SENTENCE = (
    "团队已由市场安装期预建（lead 与全体成员已注册）；主理人直接使用 sessions_spawn "
    "调度成员，不得再次创建团队或委派成员创建团队。"
)
R3_SENTENCE = (
    "调度成员一律使用 sessions_spawn(agent_id=<名册中的 agent_id>, task=<完整上下文>)；"
    "agent_id 必须取自团队名册。"
)
R5_SENTENCE = "调用 sessions_yield()（无 session_key）结束本轮，等待推送的会话事件"


def _utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class ActivationDiagnostic:
    """Market-owned diagnostic with the hub wire shape plus activation keys.

    The hub ``DiagnosticPhase`` enum has no ACTIVATE member and hub internals
    are off-limits (SPEC-008 §0), so activation diagnostics carry the phase as
    a plain string while keeping ``SkillDiagnostic.to_dict``'s exact key set
    (additive ``agentId`` / ``conflictsWith`` per SPEC-008 §8).
    """

    code: str
    message: str
    phase: str = "ACTIVATE"
    blocking: bool = True
    severity: str = "error"
    hint: str = ""
    details: Mapping[str, Any] = field(default_factory=dict)
    path: str = ""
    field_name: str = ""
    agent_id: str = ""
    conflicts_with: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "phase": self.phase,
            "message": self.message,
            "blocking": self.blocking,
            "path": self.path,
            "field_name": self.field_name,
            "hint": self.hint,
            "details": dict(self.details),
        }
        if self.agent_id:
            payload["agentId"] = self.agent_id
        if self.conflicts_with:
            payload["conflictsWith"] = self.conflicts_with
        return payload


def registry_unavailable_diagnostic() -> ActivationDiagnostic:
    return ActivationDiagnostic(
        code=AGENT_REGISTRY_UNAVAILABLE,
        message=(
            "Expert/team activation needs the in-process agent registry; "
            "this gateway RPC context was built without one (unwired surface)."
        ),
        hint=(
            "Wire agent_registry into the gateway RPC context (boot). The offline "
            "CLI path persists to the config store instead and loads at next boot."
        ),
    )


def not_installed_diagnostic(listing_id: str) -> ActivationDiagnostic:
    return ActivationDiagnostic(
        code=NOT_INSTALLED,
        message=f"Listing {listing_id!r} has no market activation to uninstall.",
    )


# ---------------------------------------------------------------------------
# §1 mapping helpers
# ---------------------------------------------------------------------------


def persona_agent_id(listing_id: str) -> str:
    """SPEC-008 §1: strip the kind prefix, then normalize (dots→dashes, 64)."""

    text = str(listing_id or "").strip()
    # SPEC-008 §1 wording uses ``expert:``/``team:``; the build-time
    # normalize_id (sources/base.py:126-145) actually emits the dot form
    # ``expert.<stem>``/``team.<stem>`` (ID_RE forbids ':').  Strip either.
    for prefix in ("expert:", "team:", "expert.", "team."):
        if text.startswith(prefix):
            text = text[len(prefix) :]
            break
    return normalize_agent_id(text)


def _first_text(*candidates: Any) -> str:
    for candidate in candidates:
        text = str(candidate or "").strip()
        if text:
            return text
    return ""


def persona_name(
    listing: Listing,
    frontmatter: Mapping[str, Any],
    agent_id: str,
    *,
    roster_name: str = "",
) -> str:
    """Internal persona name: §1 name chain + §2 displayName precedence,
    truncated to 128 chars. This is NOT the outward agent title — experts
    display their profession via :func:`role_display_name`.

    Expert: fm.displayName.en→zh → listing i18n.en→zh → listing.name → agent_id.
    Team member/lead: the roster name is member-specific and replaces the
    team-level listing candidates (fm.displayName.en→zh → roster name →
    agent_id) so members never inherit the team's display name.
    """

    display = frontmatter.get("displayName")
    fm_en = fm_zh = ""
    if isinstance(display, Mapping):
        fm_en = str(display.get("en") or "").strip()
        fm_zh = str(display.get("zh") or "").strip()
    elif isinstance(display, str):
        fm_en = display.strip()
    if roster_name:
        name = _first_text(fm_en, fm_zh, roster_name, agent_id)
        return (name or agent_id)[:128]
    i18n_en = str((listing.i18n.get("en") or {}).get("name") or "").strip()
    i18n_zh = str((listing.i18n.get("zh") or {}).get("name") or "").strip()
    name = _first_text(fm_en, fm_zh, i18n_en, i18n_zh, listing.name, agent_id)
    return (name or agent_id)[:128]


def _profession(frontmatter: Mapping[str, Any], listing: Listing) -> str:
    value = frontmatter.get("profession")
    if isinstance(value, Mapping):
        return _first_text(value.get("en"), value.get("zh"))
    if isinstance(value, str):
        return value.strip()
    return ""


def role_display_name(
    listing: Listing,
    frontmatter: Mapping[str, Any],
    agent_id: str,
) -> str:
    """Outward expert title = profession (direction/role); ``persona_name``
    is the internal persona name, kept as fallback and in persona-file heads.

    Chain: fm.profession.en→zh → listing i18n.en→zh.profession →
    persona_name() (internal persona name) → agent_id, truncated to 128 chars.
    Team members/lead never enter this helper: they keep the roster_name
    chain via persona_name().
    """

    i18n_en = str((listing.i18n.get("en") or {}).get("profession") or "").strip()
    i18n_zh = str((listing.i18n.get("zh") or {}).get("profession") or "").strip()
    name = _first_text(
        _profession(frontmatter, listing),
        i18n_en,
        i18n_zh,
        persona_name(listing, frontmatter, agent_id),
    )
    return (name or agent_id)[:128]


_ENTRY_I18N_FIELDS = ("name", "profession", "summary")
_ENTRY_I18N_LIMITS = {
    "name": MAX_NAME_LENGTH,
    "profession": MAX_NAME_LENGTH,
    "summary": MAX_I18N_SUMMARY_LENGTH,
}


def entry_i18n(
    listing: Listing,
    frontmatter: Mapping[str, Any],
) -> dict[str, dict[str, str]]:
    """Locale-keyed display fields persisted on the registry entry.

    Thin, lossless counterpart of :func:`role_display_name`: instead of
    collapsing the two locales into one English-first title, it keeps the
    per-locale ``name``/``profession`` tables so the UI can render the chip in
    the active locale. Precedence per locale mirrors the helpers above
    (frontmatter first, then the listing's data-level i18n) and the listing
    table also supplies ``summary`` and the ``persona_zh`` fallback products
    (ADR 0005). Empty values and empty locales are dropped; an unlocalized
    agent returns ``{}`` and persists no i18n block at all.
    """

    tables: dict[str, dict[str, str]] = {}

    def put(locale: str, field_name: str, value: Any) -> None:
        text = _single_line(value or "")[: _ENTRY_I18N_LIMITS[field_name]]
        if text:
            tables.setdefault(locale, {}).setdefault(field_name, text)

    for locale in ("zh", "en"):
        display = frontmatter.get("displayName")
        if isinstance(display, Mapping):
            put(locale, "name", display.get(locale))
        elif isinstance(display, str) and locale == "en":
            # A single-string displayName is one language, never both.
            put(locale, "name", display)
        profession = frontmatter.get("profession")
        if isinstance(profession, Mapping):
            put(locale, "profession", profession.get(locale))
        elif isinstance(profession, str) and locale == "en":
            put(locale, "profession", profession)
        listing_fields = listing.i18n.get(locale) or {}
        for field_name in _ENTRY_I18N_FIELDS:
            put(locale, field_name, listing_fields.get(field_name))
    return {locale: fields for locale, fields in tables.items() if fields}


def parse_persona_markdown(text: str) -> tuple[dict[str, Any], str, list[str]]:
    """Split YAML frontmatter from the verbatim body.

    Invalid frontmatter degrades to ``{}`` plus a ``persona_frontmatter_invalid``
    warning (I3 tolerance) -- the body is still installed verbatim.
    """

    warnings: list[str] = []
    match = _FRONTMATTER_RE.match(text)
    if match is None:
        return {}, text, warnings
    try:
        data = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        data = None
        warnings.append("persona_frontmatter_invalid")
    if data is None:
        data = {}
    if not isinstance(data, dict):
        data = {}
        if "persona_frontmatter_invalid" not in warnings:
            warnings.append("persona_frontmatter_invalid")
    return data, text[match.end() :], warnings


# ---------------------------------------------------------------------------
# §4 deterministic contract rewrite (pure text, idempotent, SOP preserved)
# ---------------------------------------------------------------------------


class ContractRewriteError(ValueError):
    """B1 fail-closed: a dispatch literal names a non-roster member."""

    def __init__(self, unknown_id: str) -> None:
        super().__init__(f"dispatch literal references non-roster member {unknown_id!r}")
        self.unknown_id = unknown_id


def rewrite_team_contract(text: str, roster_map: Mapping[str, str]) -> str:
    """Rewrite legacy source-platform dispatch syntax to sessions_spawn/sessions_yield.

    ``roster_map`` maps roster SOURCE ids to normalized agent ids (B6).
    Rules R1-R6 apply per line; whole-line replacements (R1/R3) keep the
    leading indentation.  Dispatch literals are validated BEFORE any line is
    replaced so a non-roster id anywhere refuses the whole team (B1).
    Code fences are transformed like any other line (B3); everything the
    rules do not match -- the SOP body -- stays byte-identical (B2/B8).
    The output matches no source pattern, so rewrite(rewrite(x)) == rewrite(x)
    holds byte-for-byte (B5).
    """

    lines = text.split("\n")
    # B1 pre-pass: every dispatch literal must name a roster member.
    for line in lines:
        for match in _DISPATCH_LITERAL_RE.finditer(line):
            source_id = match.group(2)
            if source_id not in roster_map:
                raise ContractRewriteError(source_id)
    out: list[str] = []
    for line in lines:
        indent = line[: len(line) - len(line.lstrip())]
        if "TeamCreate" in line and _OBLIGATION_RE.search(line):
            out.append(indent + R1_SENTENCE)  # R1
            continue
        # R3 fires only on prose lines that mention both tokens WITHOUT a
        # dispatch literal (SPEC-008 §4.1): a line carrying name:/subagent_type=
        # literals is a per-member dispatch and falls through to R4 so each id
        # is rewritten individually and the surrounding prose survives.
        if (
            "name" in line
            and "subagent_type" in line
            and not _DISPATCH_LITERAL_RE.search(line)
        ):
            out.append(indent + R3_SENTENCE)  # R3
            continue
        rewritten = _DISPATCH_LITERAL_RE.sub(
            lambda m: 'agent_id:"' + roster_map[m.group(2)] + '"', line
        )  # R4
        rewritten = rewritten.replace("TeamCreate", "团队已预建")  # R2
        rewritten = rewritten.replace("Agent 工具", "sessions_spawn 工具")  # R6
        rewritten = rewritten.replace("Agent tool", "sessions_spawn 工具")  # R6
        rewritten = _WAIT_PHRASE_RE.sub(R5_SENTENCE, rewritten)  # R5
        out.append(rewritten)
    return "\n".join(out)


# ---------------------------------------------------------------------------
# §2 persona file generation (deterministic, no body duplication)
# ---------------------------------------------------------------------------


def _single_line(value: Any) -> str:
    return " ".join(str(value).split())


def agents_document(
    *,
    listing_id: str,
    agent_id: str,
    name: str,
    profession: str,
    body: str,
    missing_skills: Sequence[str] = (),
    team_listing_id: str = "",
    lead_agent_id: str = "",
    member_role: str = "",
    roster_section: str = "",
) -> str:
    """AGENTS.md = generated head (≤6 lines) + verbatim body (+ roster)."""

    body_sha = hashlib.sha256(body.encode("utf-8")).hexdigest()
    head = [
        f"<!-- market-persona listing={listing_id} agent={agent_id} body_sha256={body_sha} -->",
        f"# {name}" + (f" — {profession}" if profession else ""),
    ]
    if team_listing_id:
        head.append(
            f"You are {name}, {member_role} of team {team_listing_id}; "
            f"dispatch only via lead {lead_agent_id}."
        )
    if missing_skills:
        head.append("声明技能当前市场未提供: " + ", ".join(missing_skills))
    document = "\n".join(head) + "\n\n" + body
    if roster_section:
        document = document.rstrip("\n") + "\n\n" + roster_section
    return document


def soul_card(
    *,
    name: str,
    profession: str,
    description: str,
    vibe: str,
    emoji: str,
) -> str:
    """SOUL.md = short frontmatter-derived role card (≤1KB, no body copy)."""

    prefix_lines = [f"# {name}"]
    if profession:
        prefix_lines.append(f"Profession: {profession}")
    suffix_lines: list[str] = []
    if vibe:
        suffix_lines.append(f"Vibe: {vibe}")
    if emoji:
        suffix_lines.append(f"Emoji: {emoji}")
    prefix = "\n".join(prefix_lines) + "\n"
    suffix = ("\n".join(suffix_lines) + "\n") if suffix_lines else ""
    budget = SOUL_CARD_BUDGET_BYTES - len(prefix.encode("utf-8")) - len(suffix.encode("utf-8"))
    desc = _single_line(description)
    desc_line = f"Description: {desc}\n" if desc else ""
    if desc_line and len(desc_line.encode("utf-8")) > max(budget, 0):
        # Deterministic shrink: keep the longest prefix that fits the budget.
        allowed = max(budget - len(b"Description: \n"), 0)
        trimmed = desc.encode("utf-8")[:allowed].decode("utf-8", errors="ignore")
        desc_line = f"Description: {trimmed}\n" if trimmed else ""
    return prefix + desc_line + suffix


def identity_document(name: str, frontmatter: Mapping[str, Any]) -> str:
    """IDENTITY.md = known label:value lines only (free text is dropped)."""

    lines = [f"- **Name:** {_single_line(name)}"]
    for key, label in _IDENTITY_LABELS:
        if key == "name":
            continue
        value = frontmatter.get(key)
        if value is None:
            continue
        text = _single_line(value)
        if text:
            lines.append(f"- **{label}:** {text}")
    return "\n".join(lines) + "\n"


def missing_skills_for(
    listing: Listing, frontmatter: Mapping[str, Any], skill_ids: Iterable[str]
) -> list[str]:
    """§5: index-time extra.missing_skills ∪ frontmatter skills absent from the
    catalog's skill ids; declaration order preserved, deduplicated.  Nothing is
    stubbed or auto-installed."""

    known = set(skill_ids)
    # Catalog skill listings carry a ``skill:``/``skill.`` kind prefix; persona
    # frontmatter declares bare skill names.  Accept both forms (§5).
    known |= {sid[len("skill:") :] for sid in set(skill_ids) if sid.startswith("skill:")}
    known |= {sid[len("skill.") :] for sid in set(skill_ids) if sid.startswith("skill.")}
    declared: list[str] = []
    extra_missing = listing.extra.get("missing_skills")
    if isinstance(extra_missing, (list, tuple)):
        declared.extend(str(item).strip() for item in extra_missing if str(item).strip())
    skills = frontmatter.get("skills")
    if isinstance(skills, str):
        skills = [skills]
    if isinstance(skills, (list, tuple)):
        for item in skills:
            sid = str(item).strip()
            if sid and sid not in known:
                declared.append(sid)
    seen: set[str] = set()
    ordered: list[str] = []
    for sid in declared:
        if sid not in seen:
            seen.add(sid)
            ordered.append(sid)
    return ordered


# ---------------------------------------------------------------------------
# §8 id-conflict preflight (zero mutations)
# ---------------------------------------------------------------------------


def preflight_agent_ids(
    candidates: Sequence[tuple[str, str]], existing_ids: Iterable[str]
) -> list[ActivationDiagnostic]:
    """Check (source_id, agent_id) pairs against main / registry / batch.

    Normalization collisions (``Foo.Bar`` ≡ ``foo-bar``, 64-char truncation)
    surface as batch collisions because both candidates carry the same
    normalized id; BOTH sides are refused (SPEC-008 §8).
    """

    existing = set(existing_ids)
    diagnostics: list[ActivationDiagnostic] = []
    groups: dict[str, list[str]] = {}
    for source_id, agent_id in candidates:
        groups.setdefault(agent_id, []).append(source_id)
    for source_id, agent_id in candidates:
        if agent_id == "main":
            diagnostics.append(
                ActivationDiagnostic(
                    code=AGENT_ID_CONFLICT_CHECK,
                    message=(
                        f"Listing {source_id!r} normalizes to the builtin agent id 'main'."
                    ),
                    agent_id=agent_id,
                    conflicts_with="main",
                    details={"sourceId": source_id, "conflictSource": "builtin"},
                )
            )
            continue
        if agent_id in existing:
            diagnostics.append(
                ActivationDiagnostic(
                    code=AGENT_ID_CONFLICT_CHECK,
                    message=f"Agent {agent_id!r} already exists in the registry.",
                    agent_id=agent_id,
                    conflicts_with=agent_id,
                    details={"sourceId": source_id, "conflictSource": "registry"},
                )
            )
        peers = groups.get(agent_id, [])
        if len(peers) > 1:
            other = next((peer for peer in peers if peer != source_id), peers[0])
            diagnostics.append(
                ActivationDiagnostic(
                    code=AGENT_ID_CONFLICT_CHECK,
                    message=(
                        f"Listings {source_id!r} and {other!r} normalize to the same "
                        f"agent id {agent_id!r}."
                    ),
                    agent_id=agent_id,
                    conflicts_with=other,
                    details={"sourceId": source_id, "conflictSource": "batch"},
                )
            )
    return diagnostics


# ---------------------------------------------------------------------------
# Persona plan (pure preflight: source resolution + roster + contract)
# ---------------------------------------------------------------------------


@dataclass
class _PersonaPlan:
    source_id: str
    agent_id: str
    name: str
    description: str
    profession: str
    frontmatter: dict[str, Any]
    body: str
    source_sha256: str
    missing_skills: list[str]
    warnings: list[str]
    is_lead: bool = False
    member_role: str = ""
    persona_name: str = ""
    roster_section: str = ""
    files: dict[str, str] = field(default_factory=dict)
    i18n: dict[str, dict[str, str]] = field(default_factory=dict)


class _PlanError(Exception):
    def __init__(self, diagnostics: list[ActivationDiagnostic]) -> None:
        super().__init__(diagnostics[0].message if diagnostics else "activation refused")
        self.diagnostics = diagnostics


def _source_roots(market_dir: Path) -> list[Path]:
    """Local source roots registered in ``<market dir>/sources.json`` (+bundled).

    Mirrors the build-time resolution order (read_surface.configured_sources):
    bundled first, then registered local entries in file order.
    """

    from opensquilla.market import read_surface

    registry = read_surface._read_sources_file(market_dir / "sources.json")
    sources, _unpinned = read_surface.configured_sources(registry=registry)
    roots: list[Path] = []
    for source in sources:
        root = getattr(source, "_root", None)
        if isinstance(root, Path) and root.is_dir():
            roots.append(root)
    # Clean replicas are repo-authored rows inside this package.  Their prompt
    # bodies travel in the package's clean_replicas.json container (materialized
    # by ``_PersonaSource.resolve``); the package directory is appended last so
    # any loose file still resolves the same way.  Corpus roots keep winning
    # for their own rows.
    from opensquilla.market.sources import base as _sources_base

    package_root = Path(_sources_base.__file__).parent
    if package_root.is_dir() and package_root not in roots:
        roots.append(package_root)
    return roots


def _resolve_persona_file(roots: Sequence[Path], ref: str) -> Path | None:
    from opensquilla.market.sources.base import _resolve_under

    rel = str(ref or "").replace("\\", "/").strip().lstrip("/")
    if not rel:
        return None
    for root in roots:
        target = _resolve_under(root, rel)
        if target is not None and target.is_file():
            return target
    return None


def _read_persona(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# Pinned cite persona bodies (§2.2 adapters + §2.6 precondition, R3-safe)
# ---------------------------------------------------------------------------


def default_cite_transport() -> Any:
    """The market's own pinned transport, used to materialize persona bodies.

    Reuses the exact :class:`GitHubTransport` the tap/agency adapters already
    fetch trees and blobs with (``cli/market_cmd.py`` wiring) -- no second HTTP
    client is introduced.  ``None`` means "no transport configured", which
    refuses activation with an actionable diagnostic instead of skipping.
    """

    try:
        from opensquilla.market.sources.github_transport import GitHubTransport
    except ImportError:  # pragma: no cover - transport ships with the package
        return None
    try:
        return GitHubTransport.with_default_https()
    except ValueError:  # pragma: no cover - token/config parse failure
        return None


def _git_blob_sha1(content: bytes) -> str:
    """Git blob object id of a body (``git hash-object`` semantics)."""

    header = b"blob " + str(len(content)).encode("ascii") + b"\x00"
    return hashlib.sha1(header + content).hexdigest()


def _cite_persona_ref(listing: Listing) -> str:
    """Pinned cite ref of a persona listing (``""`` for local/bundle rows)."""

    artifact = listing.artifact
    if artifact is None or artifact.mode is not ArtifactMode.CITE:
        return ""
    return str(artifact.ref or "").strip()


def _cite_ref_path(ref: str) -> str:
    """Path component of a pinned cite ref (``owner/repo@commit:path``)."""

    _, sep, path = str(ref or "").partition(":")
    return path.strip() if sep else ""


def _cited_relative_path(path: str) -> str:
    """Normalize a repo-relative cite path; ``""`` when unsafe/empty.

    Containment (F8): the path component of a pinned ref is index data, and on
    Windows a drive-anchored segment makes ``Path.__truediv__`` reset to that
    drive, escaping the persona cache root.  Every spelling the hub archive
    layer rejects (absolute, UNC, ``C:`` drive, ``..``, NUL/control chars,
    reserved devices, trailing dots/spaces) is refused here by reusing
    :func:`opensquilla.market.contracts.normalize_relative_posix_path`; the
    returned value is the NFC-normalized relative POSIX spelling.
    """

    from opensquilla.market.contracts import normalize_relative_posix_path

    raw = str(path or "").strip()
    if not raw or raw.startswith(("/", "\\")):
        return ""
    try:
        normalized = normalize_relative_posix_path(raw)
    except ValueError:
        return ""
    return str(normalized)


def _tree_once(result: Any) -> tuple[list[tuple[str, str]], str]:
    """Normalize a ``(entries, error)`` tree fetch into ``(entries, error)``."""

    try:
        entries, error = result
    except (TypeError, ValueError):
        return [], "the pinned tree could not be fetched"
    clean = [
        (str(entry_path), str(blob_sha))
        for entry_path, blob_sha in (entries or [])
        if entry_path and blob_sha
    ]
    return clean, str(error or "")


class CitePersonaCache:
    """Materialize persona markdown for pinned cite listings (§2.2/§2.6).

    The body is fetched through the *same* pinned transport the agency/tap
    adapters use, never through a new client, and is written into a
    market-owned, commit-addressed cache
    ``<market dir>/persona-cache/<owner>/<repo>/<commit>/<path>``.  A pinned
    commit is immutable, so a cached body is final: re-activation works fully
    offline once cached.  Every cache write is terminal (temp file + replace);
    a fetch failure leaves the cache untouched.
    """

    def __init__(self, root: Path, *, transport: Any = None) -> None:
        self._root = Path(root)
        self._transport = transport
        self._trees: dict[tuple[str, str], tuple[list[tuple[str, str]], str]] = {}

    @property
    def root(self) -> Path:
        return self._root

    def path_for(self, ref: str) -> Path:
        """Deterministic cache path for a pinned ref (no filesystem access)."""

        from opensquilla.market.sources.base import materialize_cite_ref

        owner, repo, commit = materialize_cite_ref(str(ref or "").strip())
        relative = _cited_relative_path(_cite_ref_path(ref))
        if not relative:
            raise ValueError(
                f"the pinned cite ref carries no safe persona file path: {ref!r}"
            )
        return self._root / owner / repo / commit / Path(*relative.split("/"))

    @staticmethod
    def _oid_path(target: Path) -> Path:
        """Sidecar holding the pinned git object id of a cached body (F9)."""

        return target.with_name(target.name + ".oid")

    def _contained(self, target: Path) -> bool:
        """True when ``target`` stays inside the cache root (F8 belt+braces)."""

        try:
            root = self._root.resolve(strict=False)
            resolved = target.resolve(strict=False)
        except (OSError, RuntimeError):
            return False
        return resolved == root or root in resolved.parents

    def _verify_cached(self, target: Path) -> tuple[Path | None, str]:
        """Re-verify a cache hit against its persisted pinned oid (F9)."""

        sidecar = self._oid_path(target)
        try:
            pinned_oid = sidecar.read_text(encoding="ascii").strip()
        except OSError:
            return None, (
                f"the cached persona body {target} has no pinned oid sidecar; "
                "refusing an unverifiable cache hit"
            )
        try:
            body = target.read_bytes()
        except OSError:
            return None, f"the cached persona body {target} could not be read"
        if not pinned_oid or _git_blob_sha1(body) != pinned_oid:
            return None, (
                f"the cached persona body {target} no longer hashes to its pinned "
                f"git object id {pinned_oid or '<missing>'}"
            )
        return target, ""

    def fetch(self, ref: str) -> tuple[Path | None, str, str]:
        """Return ``(path, '', '')`` or ``(None, reason, diagnostic_code)``.

        A cache hit is re-verified every time (F9): the pinned git object id is
        persisted beside the body as ``<name>.oid`` by the writer that fetched
        it, and a hit whose body no longer hashes to that id is refused with
        ``PERSONA_DIGEST_MISMATCH`` instead of being trusted -- offline
        re-activation is exactly where a tampered cache would otherwise win.
        The target must also stay inside the cache root (F8), using the same
        normalization the hub archive layer applies to listing paths.
        """

        from opensquilla.market.sources.base import materialize_cite_ref

        try:
            owner, repo, commit = materialize_cite_ref(str(ref or "").strip())
        except ValueError:
            return (
                None,
                "the cite ref is not pinned (a moving ref cannot be trusted)",
                PERSONA_FETCH_UNAVAILABLE,
            )
        relative = _cited_relative_path(_cite_ref_path(ref))
        if not relative:
            return (
                None,
                f"the pinned cite ref {str(ref or '')!r} carries no safe persona file path",
                PERSONA_FETCH_UNAVAILABLE,
            )
        target = self._root / owner / repo / commit / Path(*relative.split("/"))
        if not self._contained(target):
            return (
                None,
                f"the persona cache target for {relative!r} escapes the cache root",
                PERSONA_FETCH_UNAVAILABLE,
            )
        if target.is_file():
            hit, reason = self._verify_cached(target)
            if hit is not None:
                return hit, "", ""
            return None, reason, PERSONA_DIGEST_MISMATCH
        transport = (
            self._transport if self._transport is not None else default_cite_transport()
        )
        if transport is None:
            return (
                None,
                "no pinned transport is available for the cite source",
                PERSONA_FETCH_UNAVAILABLE,
            )
        tree_key = (f"{owner}/{repo}", commit)
        if tree_key not in self._trees:
            try:
                fetched_tree = transport.fetch_tree(f"{owner}/{repo}", commit)
            except Exception as exc:  # noqa: BLE001 - transport faults become diagnostics
                fetched_tree = ([], f"transport-error ({type(exc).__name__})")
            self._trees[tree_key] = _tree_once(fetched_tree)
        entries, error = self._trees[tree_key]
        if error:
            return None, error, PERSONA_FETCH_UNAVAILABLE
        blob_sha = next((blob for entry, blob in entries if entry == relative), "")
        if not blob_sha:
            is_directory = any(entry.startswith(relative + "/") for entry, _ in entries)
            if is_directory:
                return (
                    None,
                    f"pinned path {relative!r} is a directory, not a persona file",
                    PERSONA_FETCH_UNAVAILABLE,
                )
            return (
                None,
                f"pinned path {relative!r} is not in commit {commit}",
                PERSONA_FETCH_UNAVAILABLE,
            )
        try:
            text, error = transport.fetch_blob(f"{owner}/{repo}", commit, blob_sha)
        except Exception as exc:  # noqa: BLE001 - transport faults become diagnostics
            return None, f"transport-error ({type(exc).__name__})", PERSONA_FETCH_UNAVAILABLE
        if not text:
            return (
                None,
                error or "the pinned persona body could not be fetched",
                PERSONA_FETCH_UNAVAILABLE,
            )
        body = text.encode("utf-8")
        if _git_blob_sha1(body) != blob_sha:
            return (
                None,
                "the fetched body does not match the pinned git object id",
                PERSONA_DIGEST_MISMATCH,
            )
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            # Write the sidecar first: a body without its pinned oid is refused
            # on the next hit (F9), while an orphan sidecar is simply overwritten.
            sidecar = self._oid_path(target)
            sidecar_tmp = sidecar.with_name(sidecar.name + ".part")
            sidecar_tmp.write_text(blob_sha + "\n", encoding="ascii")
            os.replace(sidecar_tmp, sidecar)
            temporary = target.with_name(target.name + ".part")
            temporary.write_bytes(body)
            os.replace(temporary, target)
        except OSError as exc:
            return (
                None,
                f"the persona cache is not writable ({type(exc).__name__})",
                PERSONA_FETCH_UNAVAILABLE,
            )
        return target, "", ""

@dataclass
class _PersonaSource:
    """Resolve a persona ref: local source roots first, pinned cite body second.

    Local/bundle rows keep today's behavior exactly (roots-only resolution and
    the same refusal codes).  Cite rows whose ``description_file`` is empty --
    or whose ref is not present in a root -- fall back to the persona file path
    of the pinned ``artifact.ref`` and materialize it through
    :class:`CitePersonaCache`.  The fallback is never silent: a failed fetch
    records ``failure`` so the caller can refuse with an actionable diagnostic.
    """

    roots: Sequence[Path]
    cite_ref: str = ""
    cache: CitePersonaCache | None = None
    failure: str = ""
    failure_code: str = ""

    @classmethod
    def for_listing(
        cls,
        listing: Listing,
        roots: Sequence[Path],
        *,
        market_dir: Path | None = None,
        transport: Any = None,
    ) -> _PersonaSource:
        cite_ref = _cite_persona_ref(listing)
        cache: CitePersonaCache | None = None
        if cite_ref and market_dir is not None:
            cache = CitePersonaCache(
                Path(market_dir) / PERSONA_CACHE_DIRNAME, transport=transport
            )
        return cls(roots=tuple(roots), cite_ref=cite_ref, cache=cache)

    @property
    def cite_root_path(self) -> str:
        return _cited_relative_path(_cite_ref_path(self.cite_ref))

    def _cite_relative(self, ref: str) -> str:
        return _cited_relative_path(ref) or self.cite_root_path

    def resolve(self, ref: str) -> Path | None:
        """Resolve ``ref`` locally, else fetch the pinned cite body to cache."""

        from opensquilla.market.sources.base import clean_replica_file

        self.failure = ""
        self.failure_code = ""
        original = str(ref or "").strip()
        candidates = [original]
        if self.cite_ref:
            candidates.append(self._cite_relative(original))
        for candidate in candidates:
            if not candidate:
                continue
            found = _resolve_persona_file(self.roots, candidate)
            if found is not None:
                return found
            # A curated clean replica's prompt ref is a key into the package's
            # json container, not a file on disk.  Materialize its body so the
            # digest check and persona parser below see the same bytes the
            # index build hashed.
            materialized = clean_replica_file(candidate)
            if materialized is not None:
                return materialized
        if not self.cite_ref:
            return None
        if self.cache is None:
            self.failure = "the pinned cite cache is not configured"
            return None
        relative = self._cite_relative(original)
        if not relative:
            self.failure = (
                "the listing pins a cite repository without a persona file path"
            )
            return None
        from opensquilla.market.sources.base import materialize_cite_ref

        try:
            owner, repo, commit = materialize_cite_ref(self.cite_ref)
        except ValueError:
            self.failure = "the cite ref is not pinned (a moving ref cannot be trusted)"
            return None
        fetched, error, code = self.cache.fetch(
            f"{owner}/{repo}@{commit}:{relative}"
        )
        if fetched is None:
            self.failure = error
            self.failure_code = code
        return fetched


def _roster_entries(listing: Listing) -> list[dict[str, Any]]:
    """§3 roster validation over the build-time parsed ``extra.members``."""

    members = listing.extra.get("members")
    if not isinstance(members, (list, tuple)) or not members:
        raise _PlanError(
            [
                ActivationDiagnostic(
                    code=TEAM_LEAD_INVALID,
                    message=f"Team {listing.id!r} declares no parseable members.",
                )
            ]
        )
    entries: list[dict[str, Any]] = []
    for member in members:
        if (
            not isinstance(member, Mapping)
            or "raw" in member
            or not str(member.get("ref") or "").strip()
        ):
            raise _PlanError(
                [
                    ActivationDiagnostic(
                        code=TEAM_MEMBER_INVALID,
                        message=f"Team {listing.id!r} has a malformed members cell.",
                        phase="source",
                        details={
                            "member": (
                                dict(member) if isinstance(member, Mapping) else str(member)
                            )
                        },
                    )
                ]
            )
        entries.append(dict(member))
    leads = [entry for entry in entries if str(entry.get("role") or "").strip() == "lead"]
    if len(leads) != 1:
        raise _PlanError(
            [
                ActivationDiagnostic(
                    code=TEAM_LEAD_INVALID,
                    message=(
                        f"Team {listing.id!r} must declare exactly one [lead]; "
                        f"found {len(leads)}."
                    ),
                )
            ]
        )
    try:
        expected = int(str(listing.extra.get("member_count") or "0"))
    except ValueError:
        expected = -1
    if expected != len(entries):
        raise _PlanError(
            [
                ActivationDiagnostic(
                    code=TEAM_MEMBER_COUNT_MISMATCH,
                    message=(
                        f"Team {listing.id!r} declares memberCount={expected} "
                        f"but {len(entries)} members parse."
                    ),
                    phase="source",
                )
            ]
        )
    return entries


def _roster_section(entries: Sequence[Mapping[str, Any]]) -> str:
    lines = [
        "## Team Roster (market-generated)",
        "",
        "| agent_id | name | role |",
        "|---|---|---|",
    ]
    for entry in entries:
        agent_id = normalize_agent_id(str(entry.get("ref") or ""))
        name = _single_line(entry.get("name") or entry.get("ref") or "")
        role = _single_line(entry.get("profession") or entry.get("role") or "")
        lines.append(f"| {agent_id} | {name} | {role} |")
    return "\n".join(lines) + "\n"


def _plan_persona(
    *,
    listing: Listing,
    source_id: str,
    agent_id: str,
    md_path: Path,
    skill_ids: Iterable[str],
    is_lead: bool = False,
    member_role: str = "",
    team_listing_id: str = "",
    lead_agent_id: str = "",
    roster_section: str = "",
    roster_name: str = "",
    contract_roster: Mapping[str, str] | None = None,
) -> _PersonaPlan:
    text = _read_persona(md_path)
    frontmatter, body, warnings = parse_persona_markdown(text)
    if len(body) > PERSONA_BODY_BUDGET:
        warnings.append("persona_body_exceeds_injection_budget")
    if "maxTurns" in frontmatter:
        warnings.append("maxTurns_not_applied")
    persona = persona_name(listing, frontmatter, agent_id, roster_name=roster_name)
    # Experts display their profession (direction/role) as the agent title;
    # the persona name stays in the persona-file heads.  Team members/lead
    # keep the roster_name chain unchanged.
    name = (
        role_display_name(listing, frontmatter, agent_id)
        if listing.kind is ListingKind.EXPERT and not roster_name
        else persona
    )
    profession = _profession(frontmatter, listing)
    missing = missing_skills_for(listing, frontmatter, skill_ids)
    if contract_roster is not None:
        body = rewrite_team_contract(body, contract_roster)
    plan = _PersonaPlan(
        source_id=source_id,
        agent_id=agent_id,
        name=name,
        persona_name=persona,
        description=str(listing.summary or "")[:1024],
        profession=profession,
        frontmatter=frontmatter,
        body=body,
        source_sha256=_file_sha256(md_path),
        missing_skills=missing,
        warnings=warnings,
        is_lead=is_lead,
        member_role=member_role,
        roster_section=roster_section,
        i18n=entry_i18n(listing, frontmatter),
    )
    plan.files = {
        "AGENTS.md": agents_document(
            listing_id=listing.id,
            agent_id=agent_id,
            name=persona,
            profession=profession,
            body=body,
            missing_skills=missing,
            team_listing_id=team_listing_id if not is_lead else "",
            lead_agent_id=lead_agent_id,
            member_role=member_role,
            roster_section=roster_section,
        ),
        "SOUL.md": soul_card(
            name=persona,
            profession=profession,
            description=_first_text(frontmatter.get("description"), listing.summary),
            vibe=_single_line(frontmatter.get("vibe") or ""),
            emoji=_single_line(frontmatter.get("emoji") or ""),
        ),
        "IDENTITY.md": identity_document(persona, frontmatter),
    }
    return plan



def _persona_source_diagnostic(
    listing: Listing, ref: str, source: _PersonaSource
) -> ActivationDiagnostic:
    """Refusal for an unresolvable persona: actionable for cite, legacy text else."""

    if source.cite_ref:
        pinned = source.cite_root_path or str(ref or "")
        code = source.failure_code or PERSONA_FETCH_UNAVAILABLE
        if code == PERSONA_DIGEST_MISMATCH:
            return ActivationDiagnostic(
                code=code,
                message=(
                    f"Persona body {pinned!r} for {listing.id!r} no longer matches its "
                    f"pinned git object id ({source.failure or 'unknown mismatch'}); "
                    "the install is refused instead of trusting a tampered cache."
                ),
                phase="fetch",
                hint=(
                    "delete the stale persona-cache entry and reactivate from the "
                    "pinned commit, or re-seed "
                    "<market dir>/persona-cache/<owner>/<repo>/<commit>/<path> from a "
                    "trusted checkout"
                ),
            )
        return ActivationDiagnostic(
            code=code,
            message=(
                f"Persona body {pinned!r} for {listing.id!r} could not be materialized "
                f"from its pinned cite source ({source.failure or 'unknown failure'}); "
                "the install is refused instead of silently skipped."
            ),
            phase="fetch",
            hint=(
                "verify network access to the pinned host (offline/rate limit), or "
                "pre-seed <market dir>/persona-cache/<owner>/<repo>/<commit>/<path>"
            ),
        )
    return ActivationDiagnostic(
        code=PERSONA_SOURCE_UNAVAILABLE,
        message=(
            f"Persona file {str(ref or '')!r} for {listing.id!r} is not present in "
            "any registered source root."
        ),
        phase="source",
    )


def _build_plan(
    listing: Listing,
    roots: Sequence[Path],
    skill_ids: Iterable[str],
    *,
    persona_source: _PersonaSource | None = None,
) -> list[_PersonaPlan]:
    """Pure preflight: resolve every persona md, validate the roster and the
    contract rewrite, and derive all file contents.

    Registry/persona-directory mutations stay out of here.  The only writes are
    commit-addressed cite persona cache bodies (§2.6), which are replayable
    content, never live agent state.
    """

    skill_ids = set(skill_ids)
    source = persona_source or _PersonaSource(roots=tuple(roots))
    if listing.kind is ListingKind.EXPERT:
        md_path = source.resolve(listing.description_file)
        if md_path is None:
            raise _PlanError(
                [_persona_source_diagnostic(listing, listing.description_file, source)]
            )
        _verify_digest(listing, md_path)
        agent_id = persona_agent_id(listing.id)
        return [
            _plan_persona(
                listing=listing,
                source_id=listing.id,
                agent_id=agent_id,
                md_path=md_path,
                skill_ids=skill_ids,
            )
        ]

    # -- team ----------------------------------------------------------------
    entries = _roster_entries(listing)
    lead_entry = next(e for e in entries if str(e.get("role") or "").strip() == "lead")
    lead_agent_id = normalize_agent_id(str(lead_entry.get("ref") or ""))
    roster_map = {
        str(entry.get("ref") or ""): normalize_agent_id(str(entry.get("ref") or ""))
        for entry in entries
    }
    # Resolve every member md first (broken link ⇒ whole-team refusal, §3).
    resolved: list[tuple[dict[str, Any], Path]] = []
    for entry in entries:
        is_lead = entry is lead_entry
        ref = str(entry.get("prompt_file") or "")
        if is_lead and not ref:
            ref = listing.description_file
        md_path = source.resolve(ref)
        if md_path is None:
            if source.cite_ref:
                # F10: ActivationDiagnostic is frozen -- build a new instance
                # instead of assigning ``.message`` (FrozenInstanceError would
                # escape activate_listing and surface as INTERNAL_ERROR).
                diagnostic = replace(
                    _persona_source_diagnostic(listing, ref, source),
                    message=(
                        f"Team {listing.id!r} member {entry.get('ref')!r} "
                        f"promptFile {ref!r} could not be materialized from the pinned "
                        f"cite source ({source.failure or 'unknown failure'})."
                    ),
                )
            else:
                diagnostic = ActivationDiagnostic(
                    code=TEAM_MEMBER_BROKEN_LINK,
                    message=(
                        f"Team {listing.id!r} member {entry.get('ref')!r} "
                        f"promptFile {ref!r} does not resolve in any source root."
                    ),
                    phase="source",
                )
            raise _PlanError([diagnostic])
        resolved.append((entry, md_path))
    lead_md = next(path for entry, path in resolved if entry is lead_entry)
    _verify_digest(listing, lead_md)
    roster_section = _roster_section(entries)
    plans: list[_PersonaPlan] = []
    # Registration order: members in roster order first, lead last (§3).
    for entry, md_path in resolved:
        if entry is lead_entry:
            continue
        member_id = normalize_agent_id(str(entry.get("ref") or ""))
        plans.append(
            _plan_persona(
                listing=listing,
                source_id=str(entry.get("ref") or ""),
                agent_id=member_id,
                md_path=md_path,
                skill_ids=skill_ids,
                member_role=_single_line(entry.get("profession") or entry.get("role") or "member"),
                team_listing_id=listing.id,
                lead_agent_id=lead_agent_id,
                roster_name=_single_line(entry.get("name") or ""),
            )
        )
    try:
        lead_plan = _plan_persona(
            listing=listing,
            source_id=str(lead_entry.get("ref") or ""),
            agent_id=lead_agent_id,
            md_path=lead_md,
            skill_ids=skill_ids,
            is_lead=True,
            roster_section=roster_section,
            roster_name=_single_line(lead_entry.get("name") or ""),
            contract_roster=roster_map,
        )
    except ContractRewriteError as exc:
        raise _PlanError(
            [
                ActivationDiagnostic(
                    code=CONTRACT_UNKNOWN_MEMBER,
                    message=(
                        f"Team {listing.id!r} lead contract dispatches non-roster "
                        f"member {exc.unknown_id!r}; refusing the whole team (fail-closed)."
                    ),
                    details={"unknownId": exc.unknown_id},
                )
            ]
        ) from exc
    plans.append(lead_plan)
    return plans


def _verify_digest(listing: Listing, md_path: Path) -> None:
    """Refuse a persona body that does not match the index-time artifact digest.

    Bundle/local rows carry a content ``sha256``.  Cite rows carry the S-A tree
    digest of the pinned git blob (``sha256(git_blob_oid + "\\n")``), so the
    same body is verified by recomputing its git object id -- no network round
    trip and no weaker check for cached bodies.
    """

    artifact = listing.artifact
    if artifact is None or not artifact.sha256:
        return
    body = md_path.read_bytes()
    actual = hashlib.sha256(body).hexdigest()
    if actual == artifact.sha256:
        return
    blob_oid = _git_blob_sha1(body)
    if artifact.mode is ArtifactMode.CITE:
        from opensquilla.market.sources.base import _tree_digest

        if _tree_digest([blob_oid]) == artifact.sha256:
            return
    raise _PlanError(
        [
            ActivationDiagnostic(
                code=PERSONA_DIGEST_MISMATCH,
                message=(
                    f"Persona file for {listing.id!r} changed since the index build "
                    f"(expected {artifact.sha256}, got content sha256 {actual} / "
                    f"git blob {blob_oid})."
                ),
                phase="fetch",
                path=str(md_path),
                details={"expected": artifact.sha256, "actual": actual, "blobOid": blob_oid},
            )
        ]
    )


# ---------------------------------------------------------------------------
# Ledger (state manifest, NOT a lock — I-B) + atomic writes
# ---------------------------------------------------------------------------


def activations_path(market_dir: Path) -> Path:
    return Path(market_dir) / ACTIVATIONS_FILENAME


def read_activations(market_dir: Path) -> dict[str, Any]:
    path = activations_path(market_dir)
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    entries = payload.get("activations") if isinstance(payload, dict) else None
    return dict(entries) if isinstance(entries, dict) else {}


def read_activation(market_dir: Path, listing_id: str) -> dict[str, Any] | None:
    entry = read_activations(market_dir).get(str(listing_id))
    return dict(entry) if isinstance(entry, dict) else None


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp)
        raise


def _write_activations(market_dir: Path, entries: Mapping[str, Any]) -> None:
    _atomic_write_text(
        activations_path(market_dir),
        json.dumps(
            {"schema_version": 1, "activations": dict(entries)},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
    )


def _persona_dir(market_dir: Path, agent_id: str) -> Path:
    return Path(market_dir) / PERSONAS_DIRNAME / agent_id


def _offline_config_path(market_dir: Path, config_path: Path | None) -> Path:
    """Resolve the gateway ``config.toml`` the offline registry persists into.

    ``config_path`` is the explicit surface: the market service threads down
    the file the gateway reads (state domain, or the config beside an explicit
    per-context home).  When omitted (direct callers), classify the market home
    per the dual-domain law in :mod:`opensquilla.market.home`: the env-resolved
    market home (``OPEN_SQUILLA_HOME``) never owns the gateway config, so it
    defers to :func:`opensquilla.market.transaction.gateway_config_target`
    (the same precedence as :mod:`opensquilla.onboarding.config_store`: an
    explicit ``OPENSQUILLA_GATEWAY_CONFIG_PATH`` pin wins, otherwise the state
    home); any other market home is an explicit context and owns
    ``<market_dir>.parent/config.toml``.
    """

    if config_path is not None:
        return Path(config_path)
    market_dir = Path(market_dir)
    if market_dir == market_home():
        return gateway_config_target()
    return market_dir.parent / "config.toml"


def _offline_registry(market_dir: Path, *, config_path: Path | None = None) -> Any:
    """SPEC-008 §9.3: offline CLI activation persists through the public config
    store.  A fresh :class:`AgentRegistry` over the on-disk config is NOT wired
    into any running gateway, so ``create_agent``/``delete_agent`` persist the
    ``[[agents]]`` entries via the public ``persist_config(restart_required=True)``
    without hot-loading; the change takes effect at the next gateway boot.  No
    TOML is hand-written here — the registry's public persistence path is reused.

    The registry is bound to the gateway ``config.toml`` — the STATE-domain file
    the gateway reads at boot (SPEC-004 §2, ``home.py``), NEVER a market-domain
    guess such as ``market_dir.parent/config.toml``.  ``config_path`` is the
    explicit surface threaded down by the market service; when omitted,
    :func:`_offline_config_path` classifies the market home (env-resolved market
    home → state home; explicit per-context home → the config beside it).
    R8-U1: the previous unconditional ``market_dir.parent`` binding wrote the
    wrong file whenever ``OPEN_SQUILLA_HOME`` and ``OPENSQUILLA_STATE_DIR``
    pointed at different homes (install entries never reached the gateway and
    uninstall left a stale ``[[agents]]`` entry behind).
    """

    from opensquilla.agents.registry import AgentRegistry
    from opensquilla.onboarding.config_store import load_config

    target = _offline_config_path(market_dir, config_path)
    config = load_config(target)
    return AgentRegistry(config, config_path=target, persist_changes=True)


# ---------------------------------------------------------------------------
# §0/§6 activation (install) — directory before registration, hot visibility
# ---------------------------------------------------------------------------


def _refused_result(
    operation: str,
    listing: Listing | None,
    listing_id: str,
    diagnostics: Sequence[ActivationDiagnostic],
    actor: str,
) -> MarketOperationResult:
    result = MarketOperationResult(
        success=False,
        operation=operation,
        listing_id=listing_id,
        kind=str(listing.kind.value) if listing is not None else "",
        name=listing.name if listing is not None else "",
        diagnostics=list(diagnostics),
        message=diagnostics[-1].message if diagnostics else f"{operation} refused.",
    )
    result.audit = write_market_audit_line(
        op=operation,
        listing=listing,
        result="refused",
        listing_id=listing_id,
        actor=actor,
        sha256=(listing.artifact.sha256 if listing and listing.artifact else ""),
        diagnostics=result.diagnostics,
    )
    return result


async def activate_listing(
    listing: Listing,
    *,
    registry: Any,
    market_dir: Path,
    config_path: Path | None = None,
    skill_ids: Iterable[str] = (),
    actor: str = "",
    source_roots: Sequence[Path] | None = None,
    persona_source: _PersonaSource | None = None,
    cite_transport: Any = None,
    offline: bool = False,
) -> MarketOperationResult:
    """SPEC-008 install for one expert/team listing (hot, in-process).

    The caller holds the market mutation lock.  Preflight is all-or-nothing;
    persona directories land BEFORE ``create_agent`` (strict workspace
    resolve); members register before the lead.  Updates after install must
    go through ``agents.files.set`` (§6) — never a re-install over a live id.

    ``offline=True`` (§9.3) is the CLI path: with no wired registry a fresh
    registry over the on-disk config persists ``[[agents]]`` via the public
    config store; the change loads at the next gateway boot, not hot.
    ``config_path`` is the gateway ``config.toml`` that registry targets
    (threaded down by :class:`opensquilla.market.transaction.MarketInstallService`);
    when omitted, :func:`_offline_config_path` classifies ``market_dir``.
    """

    market_dir = Path(market_dir)
    if registry is None:
        if not offline:
            return _refused_result(
                "install", listing, listing.id, [registry_unavailable_diagnostic()], actor
            )
        registry = _offline_registry(market_dir, config_path=config_path)
    roots = list(source_roots) if source_roots is not None else _source_roots(market_dir)
    if persona_source is None:
        persona_source = _PersonaSource.for_listing(
            listing, roots, market_dir=market_dir, transport=cite_transport
        )
    try:
        plans = _build_plan(listing, roots, skill_ids, persona_source=persona_source)
    except _PlanError as exc:
        return _refused_result("install", listing, listing.id, exc.diagnostics, actor)

    existing = {str(item.get("id")) for item in await registry.list_agents()}
    conflicts = preflight_agent_ids(
        [(plan.source_id, plan.agent_id) for plan in plans], existing
    )
    if conflicts:
        return _refused_result("install", listing, listing.id, conflicts, actor)

    is_team = listing.kind is ListingKind.TEAM
    op = "team_install" if is_team else "agent_install"
    lead_plan = next((plan for plan in plans if plan.is_lead), None)

    # §1 ordering invariant: persona files first, registration second.
    for plan in plans:
        directory = _persona_dir(market_dir, plan.agent_id)
        for filename, content in plan.files.items():
            _atomic_write_text(directory / filename, content)

    registered: list[_PersonaPlan] = []
    try:
        for plan in plans:  # plans are already members-first, lead-last
            await registry.create_agent(
                agent_id=plan.agent_id,
                name=plan.name,
                description=plan.description,
                workspace=str(_persona_dir(market_dir, plan.agent_id)),
                enabled=True,
                i18n=plan.i18n or None,
            )
            registered.append(plan)
    except Exception as exc:
        # All-or-nothing rollback of the partial batch: every persona dir was
        # written before registration, so every dir goes back too.
        for plan in reversed(registered):
            with suppress(Exception):
                await registry.delete_agent(plan.agent_id)
        for plan in plans:
            shutil.rmtree(_persona_dir(market_dir, plan.agent_id), ignore_errors=True)
        return _refused_result(
            "install",
            listing,
            listing.id,
            [
                ActivationDiagnostic(
                    code=AGENT_CREATE_FAILED,
                    message=f"Agent registration failed for {listing.id!r}: {exc}",
                )
            ],
            actor,
        )

    agent_ids = [plan.agent_id for plan in plans]
    missing_skills: list[str] = []
    persona_warnings: list[str] = []
    frontmatter_by_agent: dict[str, Any] = {}
    for plan in plans:
        for sid in plan.missing_skills:
            if sid not in missing_skills:
                missing_skills.append(sid)
        for warning in plan.warnings:
            if warning not in persona_warnings:
                persona_warnings.append(warning)
        frontmatter_by_agent[plan.agent_id] = plan.frontmatter
    entry: dict[str, Any] = {
        "listing_id": listing.id,
        "kind": listing.kind.value,
        "agent_ids": agent_ids,
        "workspace_paths": [str(_persona_dir(market_dir, aid)) for aid in agent_ids],
        "source_sha256": (lead_plan or plans[0]).source_sha256,
        "missing_skills": missing_skills,
        "persona_frontmatter": frontmatter_by_agent,
        "personaWarnings": persona_warnings,
        "installed_at": _utc_stamp(),
    }
    if lead_plan is not None:
        entry["lead_agent_id"] = lead_plan.agent_id
    entries = read_activations(market_dir)
    entries[listing.id] = entry
    _write_activations(market_dir, entries)

    activation: dict[str, Any] = {
        "agentIds": agent_ids,
        "missingSkills": missing_skills,
        "personaWarnings": persona_warnings,
    }
    if lead_plan is not None:
        activation["leadAgentId"] = lead_plan.agent_id
        activation["memberAgentIds"] = [aid for aid in agent_ids if aid != lead_plan.agent_id]
    result = MarketOperationResult(
        success=True,
        operation="install",
        listing_id=listing.id,
        kind=listing.kind.value,
        name=listing.name,
        path=str(_persona_dir(market_dir, agent_ids[0])),
        message=(
            f"Activated {len(agent_ids)} agent(s) for {listing.id!r} "
            + ("(offline; restart required to load)." if offline else "(hot, no restart).")
        ),
        activation=activation,
    )
    result.audit = write_market_audit_line(
        op=op,
        listing=listing,
        result="ok",
        listing_id=listing.id,
        actor=actor,
        sha256=entry["source_sha256"],
        extra={
            "agent_ids": agent_ids,
            "missing_skills": missing_skills,
            "personaWarnings": persona_warnings,
            **({"lead_agent_id": lead_plan.agent_id} if lead_plan is not None else {}),
        },
    )
    return result


# ---------------------------------------------------------------------------
# §7 uninstall — symmetric delete_agent + dir + ledger cleanup
# ---------------------------------------------------------------------------


async def deactivate_listing(
    listing_id: str,
    *,
    registry: Any,
    market_dir: Path,
    config_path: Path | None = None,
    actor: str = "",
    listing: Listing | None = None,
    offline: bool = False,
) -> MarketOperationResult:
    """Remove one activation: agents (members first, lead last), persona dirs,
    ledger entry; one ``agent_uninstall`` audit line.  ``config.skills.disabled``
    is never touched (personas are not skills); v3 has no disable surface.

    ``offline=True`` (§9.3) mirrors :func:`activate_listing`: the removal is
    persisted to the config store and takes effect at the next gateway boot.
    ``config_path`` is the gateway ``config.toml`` the offline registry targets;
    when omitted, :func:`_offline_config_path` classifies ``market_dir``.
    """

    market_dir = Path(market_dir)
    entry = read_activation(market_dir, listing_id)
    if entry is None:
        return _refused_result(
            "uninstall", listing, listing_id, [not_installed_diagnostic(listing_id)], actor
        )
    if registry is None:
        if not offline:
            return _refused_result(
                "uninstall", listing, listing_id, [registry_unavailable_diagnostic()], actor
            )
        registry = _offline_registry(market_dir, config_path=config_path)

    agent_ids = [str(aid) for aid in entry.get("agent_ids") or []]
    lead = str(entry.get("lead_agent_id") or "")
    # agent_ids is stored in registration order (members first, lead last).
    order = [aid for aid in agent_ids if aid != lead] + (
        [lead] if lead and lead in agent_ids else []
    )
    diagnostics: list[ActivationDiagnostic] = []
    already_absent: list[str] = []
    for agent_id in order:
        try:
            await registry.delete_agent(agent_id)
        except KeyError:
            already_absent.append(agent_id)
            diagnostics.append(
                ActivationDiagnostic(
                    code=AGENT_ALREADY_ABSENT,
                    message=f"Agent {agent_id!r} was already absent; cleaning up the ledger.",
                    blocking=False,
                    severity="info",
                    agent_id=agent_id,
                )
            )
    for agent_id in agent_ids:
        shutil.rmtree(_persona_dir(market_dir, agent_id), ignore_errors=True)
    entries = read_activations(market_dir)
    entries.pop(listing_id, None)
    _write_activations(market_dir, entries)

    kind = str(entry.get("kind") or "")
    missing_skills = [str(sid) for sid in entry.get("missing_skills") or []]
    activation: dict[str, Any] = {
        "agentIds": order,
        "missingSkills": missing_skills,
        "personaWarnings": [],
    }
    if lead:
        activation["leadAgentId"] = lead
        activation["memberAgentIds"] = [aid for aid in order if aid != lead]
    result = MarketOperationResult(
        success=True,
        operation="uninstall",
        listing_id=listing_id,
        kind=kind,
        name=listing.name if listing is not None else "",
        message=(
            f"Deactivated {len(order)} agent(s) for {listing_id!r}"
            + (f" (already absent: {', '.join(already_absent)})" if already_absent else "")
            + (" (offline; restart required to unload)." if offline else ".")
        ),
        diagnostics=diagnostics,
        activation=activation,
    )
    result.audit = write_market_audit_line(
        op="agent_uninstall",
        listing=listing,
        result="ok",
        listing_id=listing_id,
        actor=actor,
        sha256=str(entry.get("source_sha256") or ""),
        diagnostics=diagnostics,
        extra={
            "agent_ids": order,
            "missing_skills": missing_skills,
            "kind": kind,
            "already_absent": already_absent,
        },
    )
    return result


# ---------------------------------------------------------------------------
# §5.1/§8.1 index-time annotation + §9.4 offline activation preview
# ---------------------------------------------------------------------------


def annotate_persona_index(
    listings: Sequence[Listing], sources: Sequence[Any]
) -> list[Listing]:
    """SPEC-008 §5.1/§8.1 index-time annotation pass (called by build_catalog).

    Runs after merge + digest stamping over the whole built catalog.  For every
    expert/team listing it writes two ``extra`` keys (always present, even when
    empty):

    * ``missing_skills`` — ``sorted(set(declared persona skills) - catalog skill
      ids)``; a team unions the lead and every member persona.  Catalog skill ids
      carry a ``skill.``/``skill:`` kind prefix while frontmatter declares bare
      names, so both forms are matched (same rule as install-time
      :func:`missing_skills_for`).
    * ``id_collision_with`` — ``sorted(set(other listing ids whose normalized
      agent id collides with this one))``; a listing normalizing to ``main`` is
      flagged against the builtin.  Advisory only — the install preflight still
      refuses (§8).

    Non-persona listings pass through untouched.  Persona markdown is read from
    the local source roots (first hit), exactly like install time.
    """

    from opensquilla.market.sources.base import LocalSource

    roots: list[Path] = []
    for source in sources:
        root = getattr(source, "_root", None)
        if isinstance(source, LocalSource) and isinstance(root, Path) and root.is_dir():
            roots.append(root)

    skill_known: set[str] = set()
    for listing in listings:
        if listing.kind is ListingKind.SKILL:
            skill_known.add(listing.id)
            for prefix in ("skill:", "skill."):
                if listing.id.startswith(prefix):
                    skill_known.add(listing.id[len(prefix) :])

    personas = [item for item in listings if item.kind in (ListingKind.EXPERT, ListingKind.TEAM)]

    def _declared_skills(listing: Listing) -> set[str]:
        refs: list[str] = []
        if listing.kind is ListingKind.EXPERT:
            ref = listing.description_file or (listing.artifact.ref if listing.artifact else "")
            if ref:
                refs.append(ref)
        else:
            if listing.description_file:
                refs.append(listing.description_file)
            for member in listing.extra.get("members") or []:
                if isinstance(member, Mapping) and "raw" not in member:
                    prompt_file = member.get("prompt_file")
                    if prompt_file:
                        refs.append(str(prompt_file))
        declared: set[str] = set()
        for ref in refs:
            path = _resolve_persona_file(roots, ref)
            if path is None:
                continue
            try:
                text = _read_persona(path)
            except OSError:
                continue
            frontmatter, _body, _warnings = parse_persona_markdown(text)
            skills = frontmatter.get("skills")
            if isinstance(skills, str):
                skills = [skills]
            if isinstance(skills, (list, tuple)):
                declared |= {str(item).strip() for item in skills if str(item).strip()}
        return declared

    declared_by_id = {listing.id: _declared_skills(listing) for listing in personas}

    groups: dict[str, list[str]] = {}
    for listing in personas:
        groups.setdefault(persona_agent_id(listing.id), []).append(listing.id)

    annotated: list[Listing] = []
    for listing in listings:
        if listing.kind not in (ListingKind.EXPERT, ListingKind.TEAM):
            annotated.append(listing)
            continue
        missing = sorted(declared_by_id[listing.id] - skill_known)
        agent_id = persona_agent_id(listing.id)
        peers = set(groups[agent_id]) - {listing.id}
        if agent_id == "main":
            # Normalizing to the builtin id collides with the builtin itself.
            peers.add("main")
        payload = listing.to_payload()
        extra = dict(payload.get("extra") or {})
        extra["missing_skills"] = missing
        extra["id_collision_with"] = sorted(peers)
        payload["extra"] = extra
        reparsed, _diags = Listing.try_from_payload(payload)
        annotated.append(reparsed if reparsed is not None else listing)
    return annotated


def activation_preview(listing: Listing) -> dict[str, Any]:
    """SPEC-008 §9.4: offline-computable activation preview for ``market.info``.

    Derives the agent ids statically (no registry needed): an expert maps to one
    agent; a team to its lead + members (members first, lead last) from the
    build-time parsed ``extra.members``.  ``missingSkills``/``idCollisionWith``
    echo the index-time ``extra`` annotations (§5.1/§8.1).
    """

    missing = [str(sid) for sid in (listing.extra.get("missing_skills") or [])]
    collisions = [str(cid) for cid in (listing.extra.get("id_collision_with") or [])]
    if listing.kind is ListingKind.EXPERT:
        return {
            "agentIds": [persona_agent_id(listing.id)],
            "missingSkills": missing,
            "idCollisionWith": collisions,
        }
    lead_id = ""
    member_ids: list[str] = []
    for member in listing.extra.get("members") or []:
        if not isinstance(member, Mapping) or "raw" in member:
            continue
        ref = str(member.get("ref") or "").strip()
        if not ref:
            continue
        agent_id = normalize_agent_id(ref)
        if str(member.get("role") or "").strip() == "lead":
            lead_id = agent_id
        else:
            member_ids.append(agent_id)
    preview: dict[str, Any] = {
        "agentIds": member_ids + ([lead_id] if lead_id else []),
        "missingSkills": missing,
        "idCollisionWith": collisions,
        "memberAgentIds": member_ids,
    }
    if lead_id:
        preview["leadAgentId"] = lead_id
    return preview
