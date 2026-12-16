"""SPEC-004 install transaction: the market write path (cite-only).

This module is the sanctioned route from a catalog listing to installed bytes
(specs/SPEC-004-install-transaction.md §3).  It owns *no* storage machinery of
its own: every managed-directory mutation and every lockfile write goes
through the existing hub transaction service (:class:`SkillManagementService`
in ``hub/management.py``), which is journal-wrapped (``hub/transaction.py``),
serialises writers through ``mutation_lock_for()``, and stamps the hub-truth
fields (``install_id`` / ``artifact_sha256`` / ``tree_sha256``) on the lock
entry.  The market layer adds exactly three things on top:

1. **cite verification** (T2) -- a cite listing pins its artifact with a git
   tree digest (SPEC-001 §5 S-A).  The fetched, path-normalized in-memory
   tree is hashed with the same algorithm and compared *before* the hub
   transaction starts; a mismatch is refused with zero mutations and audited.
2. **install-time name-conflict check** (SPEC-005 T8) -- a plugin listing
   whose ``plugin.json`` declares tool or command names colliding with
   built-ins or with names already claimed by installed plugins is refused
   with ``code=NAME_CONFLICT`` and no lock entry is created.
3. **the market audit line** (SPEC-005 §2) -- every terminal operation
   appends exactly one JSONL record to the shared channel
   ``<state home>/market/audit.log`` (same append convention as
   ``observability/safety_log.py``; this is the only market audit channel),
   carrying the ``listing.id ↔ resolution`` mapping, the digest, and the
   diagnostic codes.

SPEC-004 §2 lockfile extension: entries gain the optional fields ``kind``,
``entry``, ``permissions_granted`` and ``loaded``.  They are written as a
*loss-aware annotation* into ``LockEntry.extra`` (which the hub lockfile
round-trips verbatim), so no schema bump happens and older hub builds keep
reading the same file.  A crash inside the annotation window is re-converged
by :meth:`MarketInstallService.reconcile_lockfile`, which never touches the
hub journal.

Ban list honoured (SPEC-004 §1): no direct writes into the managed skills
directory, no bypassing ``mutation_lock_for``, no edits to ``hub/transaction``
or ``hub/management`` internals, no second lock or audit channel.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import shutil
import threading
import uuid
from collections.abc import Callable, Coroutine, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Protocol, cast

from opensquilla.market.contracts import (
    CITE_REF_RE,
    Artifact,
    ArtifactMode,
    Catalog,
    Listing,
    ListingKind,
    SourceAdapter,
    is_installable,
    parse_catalog,
    risk_triggers,
    select_source,
    skillhub_slug,
)
from opensquilla.market.home import market_home as _market_home_from_domain
from opensquilla.market.plugin_contract import (
    MANIFEST_FILENAME,
    PluginManifest,
    validate_manifest,
)
from opensquilla.market.sources.base import normalize_id
from opensquilla.market.sources.skillhub_http import SLUG_RE as SKILLHUB_SLUG_RE
from opensquilla.paths import default_opensquilla_home
from opensquilla.skills.hub.archive import normalize_relative_path
from opensquilla.skills.hub.contracts import (
    DiagnosticPhase,
    DiagnosticSeverity,
)
from opensquilla.skills.hub.contracts import SkillDiagnostic as HubSkillDiagnostic
from opensquilla.skills.hub.lockfile import LockEntry, Lockfile
from opensquilla.skills.hub.management import (
    SkillManagementService,
    build_management_service,
)
from opensquilla.skills.hub.scanner import scan_skill_bundle
from opensquilla.skills.hub.source import SkillSourceFetchError
from opensquilla.skills.hub.transaction import (
    cleanup_orphan_staging_reservations,
    inspect_pending_skill_transaction,
    path_is_occupied,
)
from opensquilla.skills.manifest import parse_skill_frontmatter

__all__ = [
    "AUDIT_FILENAME",
    "MARKET_UNAVAILABLE_CODE",
    "SkillDiagnostic",
    "MarketOperationResult",
    "MarketInstallService",
    "PluginIdentity",
    "build_market_install_service",
    "compute_bundle_tree_sha256",
    "market_audit_path",
    "market_home",
    "market_index_path",
    "parse_skill_diagnostic",
    "risk_confirmation_token",
    "write_market_audit_line",
]

#: SPEC-004 §2 keeps the hub diagnostic shape as the market diagnostic shape.
SkillDiagnostic = HubSkillDiagnostic


class MarketDiagnostic(Protocol):
    """Read-only diagnostic shape shared by market, activation and plugin reports."""

    @property
    def code(self) -> str: ...

    @property
    def message(self) -> str: ...

    def to_dict(self) -> dict[str, Any]: ...


#: Returned by surfaces when this build ships no market index.
MARKET_UNAVAILABLE_CODE = "MARKET_INDEX_UNAVAILABLE"

#: File name of the shared market audit channel (one line per terminal op).
AUDIT_FILENAME = "audit.log"

_SCAN_CONFIRMATION_VERSION = "skill-scan-confirmation-v1"


# ---------------------------------------------------------------------------
# Small shared helpers (also used by the SPEC-006 surfaces)
# ---------------------------------------------------------------------------


def market_home() -> Path:
    """Return the market home directory (``<market home>/market``).

    SPEC-004 §2 dual-domain law: resolution lives in
    :mod:`opensquilla.market.home` -- ``OPEN_SQUILLA_HOME`` wins, else the
    state home (``OPENSQUILLA_STATE_DIR`` / profile / legacy).  The hub
    lockfile and gateway config deliberately stay on the state domain.
    """

    return _market_home_from_domain()


def market_index_path() -> Path:
    """Default location of the built market index (SPEC-006 §1)."""

    return market_home() / "index" / "catalog.json"


def market_audit_path() -> Path:
    """Return the shared market audit channel path (SPEC-005 §2)."""

    return market_home() / AUDIT_FILENAME


# ---------------------------------------------------------------------------
# Gateway disable-list helpers (SPEC-004 §1.1 inertness + symmetric cleanup)
# ---------------------------------------------------------------------------
#
# The durable laziness guarantee for a synthetic plugin wrapper is the
# ``disable-model-invocation: true`` frontmatter (selection state HIDDEN). The
# gateway-config ``skills.disabled`` list is the operator-facing second layer:
# the market registers the inert ``sqplug-*`` name there so the control UI and
# every eligibility path agree. These helpers only run INSIDE the gateway
# process (or against an explicitly supplied config object); a pure-CLI
# offline install simply skips them -- documented, not a defect.


def gateway_config_target() -> Path:
    """The gateway ``config.toml`` write target for offline persona persistence.

    :func:`gateway_config_path` is the read-side probe (``None`` while the file
    is absent); the offline agent registry needs a stable target so the first
    install lands on the config the gateway reads at its next boot (SPEC-004 §2
    dual-domain law: the gateway config belongs to the STATE domain).  Mirrors
    the two authoritative surfaces of
    :mod:`opensquilla.onboarding.config_store`: an explicit
    ``OPENSQUILLA_GATEWAY_CONFIG_PATH`` pin wins, otherwise the state home.  The
    working-directory ``opensquilla.toml`` probe is intentionally skipped -- a
    CLI started from an unrelated directory must not persist personas into
    that directory.

    R8-U1: never derive this from the market domain (``OPEN_SQUILLA_HOME``);
    the market home owns personas, ledger and audit, not the gateway config.
    """

    explicit = os.environ.get("OPENSQUILLA_GATEWAY_CONFIG_PATH", "").strip()
    if explicit:
        # ``~`` is expanded so a pinned home (``~/gateway.toml``) still points
        # at the real file the read-side probe (``gateway_config_path``) tests.
        return Path(explicit).expanduser()
    return default_opensquilla_home() / "config.toml"


def gateway_config_path() -> Path | None:
    """Where the gateway persists ``config.toml`` (None when unresolvable)."""

    candidate = gateway_config_target()
    return candidate if candidate.exists() else None


def _live_skills_cfg_getter() -> Any:
    """Late-read the eligibility module global (never cache the getter itself)."""

    from opensquilla.skills import eligibility as _eligibility

    return getattr(_eligibility, "_live_skills_cfg_getter", None)  # noqa: SLF001


def resolve_gateway_disabled_config(fallback: Any = None) -> Any:
    """The single object the disable list is written through (SPEC-004 §1.1).

    ``install`` registers and ``uninstall`` removes through THIS entry point
    so the two can never disagree. Preference order:

    1. the live skills-config getter registered at boot
       (``skill_tools.create_skill_tools`` -> ``eligibility``): the same
       object ``is_skill_available_live`` reads, so a mutation here is
       guaranteed visible to eligibility;
    2. the service-supplied config (gateway RPC context);
    3. None -> the helpers fall back to the TOML file path.
    """

    getter = _live_skills_cfg_getter()
    if callable(getter):
        with suppress(Exception):
            live = getter()
            if live is not None:
                return live
    return fallback


def _disabled_lists(config: Any) -> list[list[str]]:
    """Every live ``disabled`` list a config object exposes to eligibility.

    ``is_skill_available_live`` (eligibility.py:357) reads ``cfg.disabled``
    FLAT off whatever the registered live getter returns -- and the gateway
    boot (``skill_tools.create_skill_tools``) registers the SKILLS SECTION,
    not the root config. A caller may hand us either shape, or a root whose
    ``.skills`` child is the section the getter would return; we keep every
    list in sync so the registration is visible to eligibility no matter
    which object identity it reads, and no half-disabled state exists.
    """

    lists: list[list[str]] = []

    def _collect(obj: Any) -> None:
        if obj is None:
            return
        disabled = getattr(obj, "disabled", None)
        if isinstance(disabled, list):
            lists.append(disabled)
        _collect(getattr(obj, "skills", None))

    _collect(config)
    return lists


def add_to_gateway_disabled(name: str, *, config: Any = None) -> bool:
    """Append ``name`` to ``skills.disabled`` through the config's own write.

    Returns True when the list changed. Accepts either an in-memory object
    with a ``skills.disabled`` attribute (gateway process) or operates on the
    TOML file at the default home (single-instance dev layout). Never creates
    a second config channel: file writes go through
    ``config_migration.atomic_write_config`` (tmp + fsync + replace, 0600).

    IMPORTANT — the eligibility path reads ``cfg.disabled`` (the live getter
    registered by ``skill_tools.create_skill_tools`` hands
    ``is_skill_available_live`` the *skills section* itself, not the root
    config: ``getattr(cfg, "disabled")`` in eligibility.py). So a root
    config object passed here is flattened to its ``.skills`` section before
    mutation; mutating ``root.skills.disabled`` while the getter returns the
    root would silently miss the disable list (the operator-facing second
    laziness layer of SPEC-004 §1.1).
    """

    if config is not None and not isinstance(config, (str, Path)):
        lists = _disabled_lists(config)
        if not lists:
            return False
        changed = False
        for disabled in lists:
            if name not in disabled:
                disabled.append(name)
                changed = True
        return changed
    path = Path(config) if isinstance(config, (str, Path)) else gateway_config_path()
    if path is None or not path.is_file():
        return False
    import tomllib

    from opensquilla.gateway.config_migration import atomic_write_config

    with open(path, "rb") as handle:
        payload = tomllib.load(handle)
    skills = payload.setdefault("skills", {})
    disabled = skills.get("disabled")
    if not isinstance(disabled, list):
        disabled = []
    if name in disabled:
        return False
    skills["disabled"] = [*disabled, name]
    atomic_write_config(path, payload)
    return True


def remove_from_gateway_disabled(name: str, *, config: Any = None) -> bool:
    """Symmetric cleanup for :func:`add_to_gateway_disabled` (SPEC-004 §1.1)."""

    if config is not None and not isinstance(config, (str, Path)):
        changed = False
        for disabled in _disabled_lists(config):
            if name in disabled:
                disabled.remove(name)
                changed = True
        return changed
    path = Path(config) if isinstance(config, (str, Path)) else gateway_config_path()
    if path is None or not path.is_file():
        return False
    import tomllib

    from opensquilla.gateway.config_migration import atomic_write_config

    with open(path, "rb") as handle:
        payload = tomllib.load(handle)
    skills = payload.get("skills")
    if not isinstance(skills, dict):
        return False
    disabled_entries = skills.get("disabled")
    if not isinstance(disabled_entries, list) or name not in disabled_entries:
        return False
    skills["disabled"] = [item for item in disabled_entries if item != name]
    atomic_write_config(path, payload)
    return True


def _utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _diagnostic(
    code: str,
    message: str,
    *,
    phase: DiagnosticPhase,
    blocking: bool = False,
    severity: DiagnosticSeverity | None = None,
    hint: str = "",
    details: Mapping[str, Any] | None = None,
    path: str = "",
    field_name: str = "",
) -> SkillDiagnostic:
    """Build one diagnostic in the hub shape (same fields; hub code untouched)."""

    return SkillDiagnostic(
        code=code,
        severity=severity
        or (DiagnosticSeverity.ERROR if blocking else DiagnosticSeverity.WARNING),
        phase=phase,
        message=message,
        blocking=blocking,
        hint=hint,
        details=dict(details or {}),
        path=path,
        field_name=field_name,
    )


def parse_skill_diagnostic(raw: object) -> SkillDiagnostic:
    """Rebuild one hub diagnostic from its serialized dict (loss-aware)."""

    if not isinstance(raw, Mapping):
        raise ValueError("diagnostic must be an object")
    severity = str(raw.get("severity", "warning"))
    try:
        severity_value = DiagnosticSeverity(severity)
    except ValueError as exc:
        raise ValueError(f"unknown diagnostic severity: {severity!r}") from exc
    phase = str(raw.get("phase", "store"))
    try:
        phase_value = DiagnosticPhase(phase)
    except ValueError as exc:
        raise ValueError(f"unknown diagnostic phase: {phase!r}") from exc
    details = raw.get("details", {})
    return SkillDiagnostic(
        code=str(raw.get("code", "")),
        severity=severity_value,
        phase=phase_value,
        message=str(raw.get("message", "")),
        blocking=bool(raw.get("blocking", False)),
        path=str(raw.get("path", "")),
        field_name=str(raw.get("field_name", "")),
        hint=str(raw.get("hint", "")),
        details=dict(details) if isinstance(details, Mapping) else {},
    )


def compute_bundle_tree_sha256(files: Mapping[str, Any]) -> str:
    """Hash a fetched in-memory file tree with the *exact* hub algorithm.

    ``skills/tree.py::compute_tree_sha256`` folds, per regular file in POSIX
    path order: relative path bytes, ``b"\0"``, ``b"file\0"``, the 8-byte
    big-endian size, then the content.  A cite listing pins its tree with
    this digest (SPEC-001 §5 S-A), so the market verifies it before trusting
    any byte -- including for artifacts that never pass through the hub write
    path (plugins).
    """

    hasher = hashlib.sha256()
    for name in sorted(files):
        data = files[name]
        if isinstance(data, str):
            data = data.encode("utf-8")
        elif not isinstance(data, bytes):
            raise ValueError(f"bundle file {name!r} must be str or bytes")
        hasher.update(str(name).encode("utf-8", errors="surrogateescape"))
        hasher.update(b"\0")
        hasher.update(b"file\0")
        hasher.update(len(data).to_bytes(8, "big"))
        hasher.update(data)
    return hasher.hexdigest()


def risk_confirmation_token(
    *,
    source_id: str,
    resolved_identifier: str,
    revision: str,
    artifact_digest: str,
    tree_digest: str,
) -> str:
    """Reproduce the hub's dangerous-scan acknowledgement token.

    Mirrors ``hub/management.py::_risk_confirmation_details``: sha256 over
    ``("skill-scan-confirmation-v1", source_id, resolved_identifier,
    immutable_revision, artifact_digest, tree_digest)`` joined with ``\x00``.
    The market re-computes it when the hub refuses an unconfirmed dangerous
    scan so ``--confirm-risk`` can echo the exact token; hub internals stay
    zero-diff.
    """

    fields = (
        _SCAN_CONFIRMATION_VERSION,
        source_id,
        resolved_identifier,
        revision,
        artifact_digest,
        tree_digest,
    )
    return hashlib.sha256("\x00".join(fields).encode("utf-8")).hexdigest()


def _append_jsonl(path: Path, payload: Mapping[str, Any]) -> None:
    """Append one JSONL record, creating the parent directory on demand.

    Same append-then-flush pattern as ``observability/safety_log.py``.  One
    short line keeps the write effectively atomic on every supported platform;
    a crash mid-append leaves at most an unparseable tail, which readers skip
    (never a record that looks complete but isn't).
    """

    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def write_market_audit_line(
    *,
    op: str,
    listing: Listing | None,
    result: str,
    actor: str = "",
    resolution: Mapping[str, Any] | None = None,
    sha256: str = "",
    diagnostics: Sequence[MarketDiagnostic] = (),
    extra: Mapping[str, Any] | None = None,
    listing_id: str = "",
) -> dict[str, Any]:
    """Append one SPEC-005 §2 audit record and return it.

    ``resolution`` is the ``listing.id ↔ resolution`` mapping (source,
    identifier, revision, digest, digestMode) -- present whenever a source
    resolution happened, even when the operation then failed.  ``listing_id``
    is the fallback identity for refusals raised BEFORE a listing was found
    (LISTING_NOT_FOUND, broken links): the audit line must still name the
    listing the actor asked about. This is the only audit channel for market
    operations (SPEC-004 §1: no second audit subsystem).
    """

    line: dict[str, Any] = {
        "ts": _utc_stamp(),
        "actor": actor or os.environ.get("USER") or os.environ.get("USERNAME") or "local",
        "op": op,
        "listing_id": (listing.id if listing is not None else listing_id) or "",
        "source": (
            listing.source.identifier
            if listing is not None
            else str((resolution or {}).get("source", "") or "")
        ),
        "sha256": sha256,
        "result": result,
        "diagnostics_codes": [item.code for item in diagnostics],
    }
    if resolution is not None:
        line["resolution"] = dict(resolution)
    if extra:
        for key, value in extra.items():
            if key not in line:
                line[key] = value
    _append_jsonl(market_audit_path(), line)
    return line


def _run_coroutine_sync[T](coro: Coroutine[Any, Any, T]) -> T:
    """Run a coroutine from sync code, tolerating an already-running loop."""

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    # Embedded in a live loop (gateway handler threads): run on a throwaway
    # loop in a worker thread instead of dead-locking the caller.
    box: dict[str, Any] = {}

    def runner() -> None:
        try:
            box["value"] = asyncio.run(coro)
        except BaseException as exc:  # noqa: BLE001 - re-raised below
            box["error"] = exc

    thread = threading.Thread(target=runner, name="market-lock-sync", daemon=True)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return cast(T, box.get("value"))


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------


@dataclass
class MarketOperationResult:
    """Additive outcome for one market operation (SPEC-004 §3, SPEC-006 §3)."""

    success: bool
    operation: str
    listing_id: str = ""
    kind: str = ""
    name: str = ""
    install_id: str = ""
    path: str = ""
    unchanged: bool = False
    #: True when the refusal is the risk gate: the caller must re-run with
    #: --confirm-risk (SPEC-006 exit code 3).
    needs_confirmation: bool = False
    #: The hub scan-acknowledgement token, when the dangerous-scan gate fired.
    confirmation_token: str = ""
    message: str = ""
    #: listing.id ↔ resolution mapping (audit payload).
    resolution: dict[str, Any] = field(default_factory=dict)
    diagnostics: Sequence[MarketDiagnostic] = field(default_factory=list)
    #: The audit line written for this operation (empty for read-only ops).
    audit: dict[str, Any] = field(default_factory=dict)
    #: List payload for read operations (outdated).  For ``outdated`` this is
    #: the *overdue* subset, unchanged for older consumers.
    data: list[dict[str, Any]] = field(default_factory=list)
    #: Additive full lockfile snapshot for ``outdated`` (SPEC-006 §outdated):
    #: every market/hub install, including up-to-date and metadata-only rows.
    #: ``None`` means "not a snapshot-carrying operation" and is not emitted.
    installed: list[dict[str, Any]] | None = None
    #: The hub InstallResult when one ran.
    hub_result: Any = None
    #: SPEC-008 §9 activation block for expert/team installs/uninstalls
    #: ({agentIds, leadAgentId?, memberAgentIds?, missingSkills, personaWarnings});
    #: empty for skill/plugin operations (their wire shape is unchanged).
    activation: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "success": self.success,
            "operation": self.operation,
            "listingId": self.listing_id,
            "kind": self.kind,
            "name": self.name,
            "installId": self.install_id,
            "path": self.path,
            "unchanged": self.unchanged,
            "needsConfirmation": self.needs_confirmation,
            "confirmationToken": self.confirmation_token,
            "message": self.message,
            "resolution": dict(self.resolution),
            "diagnostics": [item.to_dict() for item in self.diagnostics],
            "audit": dict(self.audit),
            "data": list(self.data),
        }
        if self.installed is not None:
            payload["installed"] = [dict(row) for row in self.installed]
        if self.activation:
            payload["activation"] = dict(self.activation)
        return payload


# ---------------------------------------------------------------------------
# Risk gate (SPEC-005 §3)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Plugin packaging rules (SPEC-004 §1.1/§2: inertness, identity, mirrors)
# ---------------------------------------------------------------------------

#: Deterministic prefix for the hub-visible package name of a plugin listing.
PLUGIN_PACKAGE_PREFIX = "sqplug-"

#: The hub store format requires exactly one root SKILL.md (management.py:571),
#: so a plugin package ships this generated wrapper next to plugin.json. It
#: carries ``disable-model-invocation: true`` AND ``user-invocable: false`` --
#: the durable lazy form required by SPEC-004 §1.1. Both flags are required by
#: the selection chain that maps a spec to SkillSelectionState.HIDDEN: since
#: upstream v0.5.8 (management.py:296-300) HIDDEN additionally requires
#: ``not is_user_invocable_ordinary(spec)``, which is driven by the
#: ``user-invocable`` frontmatter key (manifest.py:533-535). With only the
#: disable flag the synthetic entry resolves to ACTIVE and would leak plugin
#: content into fresh-run prompt discovery. The frontmatter parser is strict
#: about booleans (_explicit_bool), so the values are unquoted.
SKILL_WRAPPER_TEMPLATE = (
    "---\n"
    "name: {package}\n"
    "description: {description}\n"
    "disable-model-invocation: true\n"
    "user-invocable: false\n"
    "---\n\n"
    "{summary}\n"
)


@dataclass(frozen=True)
class PluginIdentity:
    """The four names one plugin listing carries, derived in ONE place.

    - ``listing_id``: the published market id, dotted form (``demo.weather``).
    - ``package_name``: the hub storage key and install-ref path segment,
      ``sqplug-`` + the id normalised to the hub's portable-name form
      (management._portable_install_base folds non ``[a-z0-9-]`` runs to
      hyphens: ``demo.weather`` -> ``sqplug-demo-weather``).
    - ``skill_name``: the wrapper SKILL.md frontmatter name — must EQUAL
      ``package_name`` so the storage key and the lock identity never
      diverge (SPEC-004 §2, PLUGIN_PACKAGE_NAME_MISMATCH).
    - ``mirror_dirname``: equals ``listing_id`` — market lock/mirror keys
      keep the original dotted form; only the hub-visible name is folded.

    Normalisation is idempotent on legal ids: SPEC-001 ID_RE guarantees a
    leading ``[a-z0-9]`` and a non-empty slug, so re-normalising an already
    normalised name is a no-op — a single pass suffices.
    """

    listing_id: str
    package_name: str

    @classmethod
    def from_listing_id(cls, listing_id: str) -> PluginIdentity:
        slug = re.sub(r"[^a-z0-9]+", "-", listing_id.casefold()).strip("-")
        return cls(listing_id=listing_id, package_name=f"{PLUGIN_PACKAGE_PREFIX}{slug}")

    @property
    def skill_name(self) -> str:
        """Wrapper frontmatter name (always the hub storage key)."""

        return self.package_name

    @property
    def mirror_dirname(self) -> str:
        """Mirror directory under <home>/market/installed/ (dotted id)."""

        return self.listing_id


def plugin_stub_name(listing_id: str) -> str:
    """Hub storage/package name for a plugin (see :class:`PluginIdentity`)."""

    return PluginIdentity.from_listing_id(listing_id).package_name


def _plugin_install_ref(ref: str, package: str) -> str:
    """Rewrite the cite ref's path to the deterministic hub package name.

    The digest checks ran against the PUBLISHED ref (SPEC-004 §3); the hub
    install must run under the package name so that the storage key and the
    lock identity are the same sqplug- value (SPEC-004 §2).
    """

    if not ref or "@" not in ref:
        return ref
    prefix, _, path = ref.partition("@")
    _commit, _sep, _old_path = path.partition(":")
    return f"{prefix}@{_commit}:{package}"


def skill_stub_wrapper(name: str, description: str, summary: str = "") -> str:
    """Generate the synthetic root SKILL.md for a plugin package."""

    safe_description = " ".join((description or name).split())[:200] or name
    return SKILL_WRAPPER_TEMPLATE.format(
        package=name,
        description=safe_description,
        summary=(summary or safe_description).strip() or name,
    )


def skill_stub_name_from_text(text: str) -> str:
    """Extract the frontmatter ``name`` from a wrapper (mirror of the loader)."""

    import re as _re

    match = _re.search(r"(?m)^name:\s*(\S+)\s*$", text)
    return match.group(1) if match else ""


#: SPEC-003 §3.1 lint ①: plugin code may only touch the registration surface,
#: never the engine monolith or hub internals (Q7 / ADR 0007). The import
#: statement may be wrapped in parentheses / aliases / relative forms, so the
#: patterns below cover the realistic shapes without trying to be a parser --
#: this is deliberately fail-closed lint, not an exhaustive analysis (v2 owns
#: the real sandbox boundary, SPEC-003 §5).
PLUGIN_FORBIDDEN_IMPORT_RE = re.compile(
    r"(?:^|\n)\s*(?:from|import)\s+(?:\.{0,2}opensquilla\.)?"
    r"(?:engine|skills\.hub|skills\.loader)\b"
    r"|(?:^|\n)\s*from\s+opensquilla\.(?:engine|skills)\b"
    r"|(?:^|\n)\s*from\s+\.{1,2}(?:engine|skills\.hub|skills\.loader)\b"
)


def _plugin_import_diagnostics(
    files: Mapping[str, Any], package: str
) -> list[SkillDiagnostic]:
    """SPEC-003 §3.1 forbidden-import lint over python payloads."""

    diagnostics: list[SkillDiagnostic] = []
    for path, data in files.items():
        if not path.endswith(".py"):
            continue
        try:
            text = data.decode("utf-8") if isinstance(data, bytes) else str(data)
        except UnicodeDecodeError:
            continue
        for line_no, line in enumerate(text.splitlines(), start=1):
            if PLUGIN_FORBIDDEN_IMPORT_RE.search("\n" + line):
                diagnostics.append(
                    _diagnostic(
                        "PLUGIN_FORBIDDEN_IMPORT",
                        f"{path}:{line_no} imports a protected OpenSquilla "
                        "namespace (engine / skills.hub internals). Plugins mount "
                        "only through the registration surface (SPEC-003 §3.1, "
                        "Q7/ADR 0007).",
                        phase=DiagnosticPhase.MANIFEST,
                        blocking=True,
                        path=path,
                    )
                )
    if diagnostics:
        diagnostics.append(
            _diagnostic(
                "PLUGIN_FORBIDDEN_IMPORT",
                f"Plugin package {package!r} references protected namespaces and "
                "cannot be installed.",
                phase=DiagnosticPhase.MANIFEST,
                blocking=True,
            )
        )
    return diagnostics


#: SPEC-005 §3 triggers that make an install require an explicit
#: ``--confirm-risk`` acknowledgement (CLI exit code 3 / needs_confirmation).
RISK_GATE_VISIBILITIES = frozenset({"private", "unlisted", "internal"})


def _risk_gate_hits(listing: Listing) -> list[str]:
    """The SPEC-005 §3 confirmation triggers for a listing (write-path gate).

    Thin delegate to the shared :func:`contracts.risk_triggers`, so the gate and
    the read-only preview markers (``read_surface._risk_markers``) compute the
    same triggers from one authority and cannot drift apart.
    """

    return risk_triggers(listing)


def _plugin_package_skill_name(files: Mapping[str, Any]) -> str:
    """The hub-visible skill name a package carries (root SKILL.md frontmatter).

    Reads the raw frontmatter name exactly as the loader would; returns ""
    when no parseable root wrapper exists (the hub rejects those anyway).
    """

    for path, data in files.items():
        if PurePosixPath(path).as_posix().lower() != "skill.md":
            continue
        try:
            text = data.decode("utf-8") if isinstance(data, bytes) else str(data)
            frontmatter, _body = parse_skill_frontmatter(text)
        except Exception:
            return ""
        return str(frontmatter.get("name") or "").strip()
    return ""


class MarketCrash(BaseException):
    """Marker for an injected process death; BaseException so no hub
    ``except Exception`` recovery path can swallow it (SPEC-004 §4)."""

    def __init__(self, phase: str = "") -> None:
        super().__init__(f"market crash injected at {phase or 'unknown'}")
        self.phase = phase


def _journal_phase_on_disk(path: Path) -> str | None:
    """Current persisted journal phase, or None when no journal is on disk.

    Every hub journal mutation goes through the SINGLE management-service
    asyncio lock (taken before the install starts, so no racing writer), which
    keeps the file atomic: partial reads retry, a truly unreadable journal is
    reported (the hub would fail closed on it too) instead of being mistaken
    for "absent" -- silently skipping a pending journal would corrupt the
    crash-injection model.
    """

    for _attempt in range(3):
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError:
            continue
        try:
            data = json.loads(raw)
        except ValueError:
            import sys

            print(
                f"WARNING: market journal at {path} is unreadable JSON; crash "
                "watchdog cannot observe its phase.",
                file=sys.stderr,
            )
            return None
        phase = data.get("phase") if isinstance(data, dict) else None
        return str(phase) if isinstance(phase, str) else None
    import sys

    print(
        f"WARNING: market journal at {path} could not be read; crash watchdog "
        "cannot observe its phase.",
        file=sys.stderr,
    )
    return None


# Hub-internal phases a market crash injection may target (SPEC-004 §4).
JOURNAL_INJECTION_PHASES = frozenset({"old_moved", "new_moved", "lock_written"})


def _force_journal_pending(
    journal_path: Path, crashed_phase: str | None, snapshot: dict[str, Any] | None
) -> None:
    """Re-create the on-disk pending journal a hub rollback swallowed.

    The hub's own recovery may converge the injected crash in place (one
    valid recovery semantics, SPEC-004 §4). When it did, restore the exact
    bytes of the journal as it stood at the recorded marker -- the snapshot
    taken while the file still existed, before recovery rewrote or removed
    it -- so the next operation performs the REAL
    ``recover_pending_skill_transaction`` on a genuinely pending journal
    instead of an already-clean state. The injected advance is one-shot, so
    the snapshot is guaranteed to be the crash byte-state (phase ==
    crashed_phase); anything else is ignored rather than resurrected.
    """

    if not crashed_phase or snapshot is None:
        return
    if not isinstance(snapshot, dict) or snapshot.get("phase") != crashed_phase:
        return
    with suppress(OSError):
        journal_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = journal_path.with_name(journal_path.name + ".crash-restore")
        tmp.write_text(json.dumps(snapshot, sort_keys=True), encoding="utf-8")
        os.replace(tmp, journal_path)


def _install_journal_injection(crash_hook: Any) -> tuple[Any, Any]:
    """Arm a journal-phase crash injection around one hub transaction.

    The hub advances its journal synchronously inside the awaited install and
    removes it on commit, so polling can never observe an intermediate phase
    -- and its journal object is function-local. The one honest in-process
    seam is the journal ``advance`` primitive itself: the wrapped advance
    persists the marker phase normally and then raises a BaseException
    WITHOUT returning -- exactly the on-disk state of a process death right
    after that advance (the filesystem side effect of the step already
    happened; the journal is pending at the marker; the hub's own
    ``recover_pending_skill_transaction`` converges it on the next
    operation). Returns ``(install_fn, uninstall_fn)``.

    Phase map (fresh install, no prior target):
    - ``prepared``      -> journal removed by the hub's finally-cleanup; the
      transaction was fully rolled back (recovery deletes target + restores
      the old lock) -> next op installs from scratch.
    - ``old_moved``     -> journal pending at old_moved, target parked in the
      rollback area; recovery restores it. Only reachable when the target was
      occupied (management.py:2612-2618).
    - ``new_moved``     -> journal pending at new_moved, target live, lock
      NOT yet written; recovery removes the target and restores the prior
      lock.
    - ``lock_written``  -> journal pending at lock_written, target live AND
      lock entry written (the hub save precedes the advance); recovery keeps
      the committed state and finalizes the journal.
    """

    from opensquilla.skills.hub import transaction as hub_transaction

    marker = getattr(crash_hook, "phase", None)
    if marker not in JOURNAL_INJECTION_PHASES:
        marker = None
    original = hub_transaction.SkillTransactionJournal.advance
    armed = {"on": True}

    def injected(self: Any, phase: str, path: Any) -> None:
        if marker is not None and phase == marker and armed["on"]:
            # One-shot: disarm BEFORE dying. If the hub swallows the crash
            # and converges the transaction in place, its recovery advances
            # must not be mistaken for another injection point.
            armed["on"] = False
            # Die at the marker boundary: persist the marker phase exactly as
            # the hub would (advance = set phase, then write), then raise a
            # BaseException WITHOUT returning -- so no hub ``except
            # Exception`` rollback can convert the injection into a normal
            # result, and the journal stays pending AT the marker with this
            # step's filesystem effect already applied (e.g. crash at
            # new_moved = target live + journal 'new_moved'). That is exactly
            # the byte-state of a process death right after the advance. The
            # hub's finally-cleanup path for BaseException re-raises without
            # recovering, so recovery runs on the NEXT operation -- the
            # honest restart semantics SPEC-004 §4 tests.
            self.phase = phase
            self.write(path)
            crash_hook(marker)  # test seam: normally raises the marker crash
            # A non-raising hook must still model the injected death.
            raise MarketCrash(marker)
        return original(self, phase, path)

    def install() -> None:
        hub_transaction.SkillTransactionJournal.advance = injected  # type: ignore[method-assign]

    def uninstall() -> None:
        hub_transaction.SkillTransactionJournal.advance = original  # type: ignore[method-assign]

    return install, uninstall


class MarketInstallService:
    """Market write path layered on the hub transaction machinery.

    Construct via :func:`build_market_install_service`.  ``router`` may be any
    object exposing ``get_source(source_id)`` -- tests inject a fake so the
    whole protocol runs with no network.  ``builtin_names`` is a zero-argument
    callable returning the built-in tool/command names for the T8 conflict
    check (the gateway wires it to the live ``ToolRegistry``; the CLI leaves
    it empty -- documented deviation, the check still covers installed
    plugins).  ``crash_hook`` is the test seam: called with the phase name
    (``prepared`` / ``old_moved`` / ``new_moved`` / ``lock_written`` /
    ``committed``) around the hub mutation; raising from it simulates a crash
    *inside* the hub journal window, which the hub's own recovery converges on
    the next operation.
    """

    def __init__(
        self,
        *,
        management: SkillManagementService,
        router: Any,
        catalog_path: Path | None = None,
        builtin_names: Callable[[], Iterable[str]] | None = None,
        actor: str = "",
        crash_hook: Callable[[str], None] | None = None,
        gateway_config: Any = None,
        agent_registry: Any = None,
        offline: bool = False,
    ) -> None:
        self._management = management
        self._router = router
        self._catalog_path = catalog_path
        self._builtin_names = builtin_names
        self._actor = actor
        self._crash_hook = crash_hook
        # In-memory GatewayConfig when the service runs inside the gateway
        # process (rpc_market passes ctx.config); None for the offline CLI.
        self._gateway_config = gateway_config
        # SPEC-008: the in-process AgentRegistry for expert/team hot activation
        # (rpc_market attaches ctx.agent_registry); None disables persona kinds.
        self._agent_registry = agent_registry
        # SPEC-008 §9.3: offline surfaces (CLI) persist persona activation to the
        # config store instead of requiring a wired in-process registry.
        self._offline = offline
        # Per-context market home seam (rpc_market sets <ctx.market_home>/market);
        # None ⇒ the env-resolved market_home() at operation time.
        self.market_home_override: Path | None = None

    # -- properties ---------------------------------------------------------

    @property
    def managed_dir(self) -> Path:
        return self._management._managed_dir

    @property
    def lockfile_path(self) -> Path:
        return self._management._lockfile_path

    @property
    def catalog_path(self) -> Path | None:
        return self._catalog_path

    @property
    def management(self) -> SkillManagementService:
        return self._management

    @property
    def agent_registry(self) -> Any:
        """SPEC-008: in-process AgentRegistry used for persona activation."""

        return self._agent_registry

    @agent_registry.setter
    def agent_registry(self, value: Any) -> None:
        self._agent_registry = value

    def _market_dir(self) -> Path:
        """Market home for persona activation (seam override or env-resolved)."""

        if self.market_home_override is not None:
            return Path(self.market_home_override)
        return market_home()

    def _agent_config_path(self) -> Path:
        """The gateway ``config.toml`` offline persona persistence targets.

        R8-U1: the state domain owns the gateway config (``home.py``), so the
        env-resolved market home must never supply it.  An explicit per-context
        home (``market_home_override`` set by the desktop/RPC surface) owns the
        config beside it; otherwise :func:`gateway_config_target` resolves the
        state-domain pin.  The offline registry must never write
        ``<market_dir>/config.toml``.
        """

        if self.market_home_override is not None:
            return Path(self.market_home_override).parent / "config.toml"
        return gateway_config_target()

    def catalog_skill_ids(self) -> set[str]:
        """SPEC-008 §5: ids of every ``kind=skill`` listing in the index.

        Used to mark declared persona skills the market does not provide.
        Reads inline + shard listings through :meth:`Catalog.load_listings`
        (the shared reader); an unavailable/invalid catalog yields an empty
        set (the missing-skill marker degrades to "everything declared is
        missing", never a crash).
        """

        if self._catalog_path is None:
            return set()
        try:
            listings = Catalog.load_listings(self._catalog_path)
        except Exception:
            return set()
        return {
            listing.id for listing in listings if listing.kind is ListingKind.SKILL
        }

    # -- catalog access -------------------------------------------------------

    def find_listing(
        self, listing_id: str
    ) -> tuple[Listing | None, list[SkillDiagnostic]]:
        """Locate one listing in the built index (inline + shard readers)."""

        if self._catalog_path is None or not self._catalog_path.is_file():
            return None, [
                _diagnostic(
                    MARKET_UNAVAILABLE_CODE,
                    "No market index is present; build one or add a source first.",
                    phase=DiagnosticPhase.CATALOG,
                    blocking=True,
                    hint="sq market index build",
                )
            ]
        try:
            payload = json.loads(self._catalog_path.read_text(encoding="utf-8"))
            catalog = parse_catalog(payload)
        except Exception as exc:
            return None, [
                _diagnostic(
                    "MARKET_INDEX_INVALID",
                    f"Market index failed SPEC-001 parsing: {exc}",
                    phase=DiagnosticPhase.CATALOG,
                    blocking=True,
                )
            ]
        for listing in catalog.iter_listings(self._catalog_path.parent):
            if listing.id == listing_id:
                return listing, []
        return None, [
            _diagnostic(
                "LISTING_NOT_FOUND",
                f"No listing {listing_id!r} in the market index.",
                phase=DiagnosticPhase.CATALOG,
                blocking=True,
            )
        ]

    # -- installed snapshot (SPEC-006 §outdated / SPEC-008 §9) -------------------

    def _catalog_index(self) -> tuple[dict[str, Listing], list[SkillDiagnostic]]:
        """One-shot catalog read for the installed snapshot (inline + shards).

        :meth:`find_listing` parses the whole index per call, while the
        snapshot needs a row for *every* lock entry; hoisting the read keeps
        ``market.outdated`` at a single catalog load.  Failure policy mirrors
        ``find_listing`` so behaviour without an index is unchanged.
        """

        if self._catalog_path is None or not self._catalog_path.is_file():
            return {}, [
                _diagnostic(
                    MARKET_UNAVAILABLE_CODE,
                    "No market index is present; build one or add a source first.",
                    phase=DiagnosticPhase.CATALOG,
                    blocking=True,
                    hint="sq market index build",
                )
            ]
        try:
            listings = Catalog.load_listings(self._catalog_path)
        except Exception as exc:
            return {}, [
                _diagnostic(
                    "MARKET_INDEX_INVALID",
                    f"Market index failed SPEC-001 parsing: {exc}",
                    phase=DiagnosticPhase.CATALOG,
                    blocking=True,
                )
            ]
        return {listing.id: listing for listing in listings}, []

    @staticmethod
    def _missing_listing_diagnostic(listing_id: str) -> SkillDiagnostic:
        return _diagnostic(
            "LISTING_NOT_FOUND",
            f"No listing {listing_id!r} in the market index.",
            phase=DiagnosticPhase.CATALOG,
            blocking=True,
        )

    @classmethod
    def _lock_entry_listing_candidates(cls, entry: LockEntry) -> list[str]:
        """Catalog ids this lock entry may name, best first.

        Market installs stamp ``extra.listing_id``.  SkillHub slug installs and
        hub-native installs written before that annotation existed carry only
        ``source_package_id`` / ``source``+``identifier`` / ``manifest_name``;
        SkillHub catalog ids are exactly ``normalize_id("skill",
        f"skillhub-{slug}")``, so the install can still be named instead of
        being silently dropped from the snapshot (and from uninstall).
        Candidates are only honoured when they resolve in the catalog index.
        """

        extras = entry.extra if isinstance(entry.extra, Mapping) else {}
        candidates: list[str] = []

        def add(value: Any) -> None:
            text = str(value or "").strip()
            if text and text not in candidates:
                candidates.append(text)

        add(extras.get("listing_id"))
        add(extras.get("listingId"))
        package_id = str(extras.get("source_package_id") or "")
        add(package_id)
        source = str(entry.source or "").strip().lower()
        for raw in (package_id, str(entry.identifier or ""), str(entry.manifest_name or "")):
            text = str(raw or "").strip()
            if not text:
                continue
            if source != "skillhub" and not text.lower().startswith("skillhub:"):
                continue
            slug = text.lower()
            if slug.startswith("skillhub:"):
                slug = slug[len("skillhub:") :]
            if slug.startswith("skillhub-"):
                slug = slug[len("skillhub-") :]
            if slug:
                add(normalize_id("skill", f"skillhub-{slug}"))
        return candidates

    @classmethod
    def _fallback_lock_listing_id(cls, storage_key: str, entry: LockEntry) -> str:
        """Stable id for a lock entry that has no resolvable catalog row."""

        extras = entry.extra if isinstance(entry.extra, Mapping) else {}
        annotated = str(extras.get("listing_id") or "").strip()
        if annotated:
            return annotated
        source = str(entry.source or "").strip().lower()
        if source == "skillhub":
            slug = str(entry.identifier or entry.manifest_name or storage_key)
            if slug.lower().startswith("skillhub:"):
                slug = slug[len("skillhub:") :]
            return normalize_id("skill", f"skillhub-{slug}")
        return normalize_id(
            "skill",
            str(entry.manifest_name or entry.identifier or storage_key or "unknown"),
        )

    @classmethod
    def _resolve_lock_listing(
        cls, storage_key: str, entry: LockEntry, index: Mapping[str, Listing]
    ) -> tuple[str, Listing | None]:
        """Resolve one lock entry to ``(catalog listing id, listing | None)``."""

        for candidate in cls._lock_entry_listing_candidates(entry):
            listing = index.get(candidate)
            if listing is not None:
                return listing.id, listing
        return cls._fallback_lock_listing_id(storage_key, entry), None

    @classmethod
    def _installed_row(
        cls, storage_key: str, entry: LockEntry, index: Mapping[str, Listing]
    ) -> dict[str, Any]:
        """One row of the additive ``installed`` lockfile snapshot.

        Emitted for every lock entry -- up-to-date installs, metadata-only
        (cite) installs and hub-native installs -- because the UI needs one
        authoritative "what is installed" list, not only the overdue subset.
        """

        listing_id, listing = cls._resolve_lock_listing(storage_key, entry, index)
        extras = entry.extra if isinstance(entry.extra, Mapping) else {}
        if listing is not None:
            kind = listing.kind.value
            name = listing.name
            metadata_only = listing.artifact is None or bool(
                dict(listing.source.extra or {}).get("metadataOnly")
            )
        else:
            kind = str(extras.get("kind") or ListingKind.SKILL.value)
            name = str(entry.manifest_name or entry.identifier or storage_key)
            metadata_only = not bool(entry.artifact_sha256 or entry.tree_sha256)
        row = {
            "listingId": listing_id,
            "kind": kind,
            "name": name,
            "version": str(entry.version or ""),
            "digest": str(
                extras.get("pinned_sha256")
                or entry.tree_sha256
                or entry.artifact_sha256
                or entry.sha256
                or ""
            ),
            "metadataOnly": metadata_only,
            "storageKey": storage_key,
        }
        # ``installId`` must be the HUB identity, never the storage key: the
        # hub's uninstall path (find_by_install_id) matches entry.install_id
        # exactly and, when an install_id is supplied, does not fall back to
        # name resolution. A pre-v2 entry has no install_id, so advertising
        # its storage key here would hand the UI an id that can never be
        # uninstalled. The row still carries listingId (and storageKey for
        # diagnostics), which the uninstall-by-listing-id path resolves
        # through the lock-entry identity derivation.
        if entry.install_id:
            row["installId"] = str(entry.install_id)
        return row

    def _hub_lock_entry(self, hub_result: Any) -> Any:
        """Find the lock entry the hub just wrote for a SkillHub install.

        ``install_id`` is the authoritative join key; the managed path and the
        source/name pair cover an older hub that left ``install_id`` empty.
        Returns ``None`` when the lockfile is unreadable or no entry matches,
        so the caller silently keeps the resolution's own (possibly empty)
        digest rather than failing a completed install.
        """

        lockfile = self._lockfile()
        entries = list(lockfile.installed.values())
        install_id = str(getattr(hub_result, "install_id", "") or "")
        if install_id:
            for entry in entries:
                if str(entry.install_id) == install_id:
                    return entry
        path = str(getattr(hub_result, "path", "") or "")
        if path:
            for entry in entries:
                if str(entry.path) == path or str(entry.relative_path) == path:
                    return entry
        name = str(getattr(hub_result, "name", "") or "")
        for entry in entries:
            if entry.source == "skillhub" and name and str(entry.manifest_name) == name:
                return entry
        return None

    def _lockfile(self) -> Lockfile:
        # Lockfile.load never raises: malformed or version-incompatible files
        # come back fail-closed with mutation_blocked + diagnostics, which
        # every caller below checks before touching entries.
        return Lockfile.load(self.lockfile_path)

    # -- persona activation (SPEC-008) ------------------------------------------

    async def _install_persona(self, listing: Listing) -> MarketOperationResult:
        """SPEC-008 expert/team install: hot agent activation, no hub transaction.

        Reuses the hub mutation lock (I-B: one market mutation lock, no second
        lock); ``activations.json`` is a state ledger, not a lock.  The gateway
        process already holds the profile write lease at runtime.  Online RPC
        surfaces without a wired agent registry refuse; offline surfaces
        (``offline=True``, §9.3) persist to the config store instead.
        """

        from opensquilla.market import agent_install
        from opensquilla.skills.hub.management import mutation_lock_for

        if self._agent_registry is None and not self._offline:
            return self._refused(
                "install",
                listing.id,
                listing,
                [agent_install.registry_unavailable_diagnostic()],
            )
        async with mutation_lock_for(self.managed_dir):
            return await agent_install.activate_listing(
                listing,
                registry=self._agent_registry,
                market_dir=self._market_dir(),
                config_path=self._agent_config_path(),
                skill_ids=self.catalog_skill_ids(),
                actor=self._actor,
                offline=self._offline,
            )

    async def _uninstall_agent_listing(self, listing_id: str) -> MarketOperationResult:
        """SPEC-008 §7 symmetric uninstall for one activated listing."""

        from opensquilla.market import agent_install
        from opensquilla.skills.hub.management import mutation_lock_for

        listing, _diags = self.find_listing(listing_id)
        if self._agent_registry is None and not self._offline:
            return self._refused(
                "uninstall",
                listing_id,
                listing,
                [agent_install.registry_unavailable_diagnostic()],
            )
        async with mutation_lock_for(self.managed_dir):
            return await agent_install.deactivate_listing(
                listing_id,
                registry=self._agent_registry,
                market_dir=self._market_dir(),
                config_path=self._agent_config_path(),
                actor=self._actor,
                listing=listing,
                offline=self._offline,
            )

    # -- install ----------------------------------------------------------------

    async def install(
        self,
        listing_id: str,
        *,
        confirm_risk: bool = False,
    ) -> MarketOperationResult:
        """Install one listing through the market protocol (SPEC-004 §3).

        Dispatches by kind to one of four strategies: an on-demand SkillHub
        metadata-only row through :meth:`install_skillhub` (the catalog row has
        no artifact, but the hub's ``skillhub`` source can fetch the package),
        persona (expert/team) hot activation (:meth:`_install_persona`), or the
        shared hub skill/plugin pipeline (:meth:`_install_hub_listing`) reached
        through :meth:`_install_skill` / :meth:`_install_plugin`.  Every
        terminal refusal and success writes exactly one audit line.
        """

        listing, diagnostics = self.find_listing(listing_id)
        if listing is None:
            return self._refused("install", listing_id, None, diagnostics)

        # SkillHub rows are metadata-only citations, so the artifact check in
        # _install_hub_listing can never admit them; their bytes come from the
        # hub's own skillhub source (the `install-skillhub` path).  Passing the
        # catalog listing keeps the result/audit identity equal to the id the
        # caller asked for.
        slug = skillhub_slug(listing)
        if slug is not None:
            return await self.install_skillhub(
                slug, confirm_risk=confirm_risk, listing=listing
            )

        # SPEC-008 §0: persona kinds activate agents in-process instead of the
        # hub skill transaction (is_installable below only admits skill/plugin).
        if listing.kind in (ListingKind.EXPERT, ListingKind.TEAM):
            return await self._install_persona(listing)
        if listing.kind is ListingKind.PLUGIN:
            return await self._install_plugin(listing, confirm_risk=confirm_risk)
        return await self._install_skill(listing, confirm_risk=confirm_risk)

    async def _install_skill(
        self, listing: Listing, *, confirm_risk: bool = False
    ) -> MarketOperationResult:
        """SKILL strategy: the shared hub pipeline, no kind-specific hooks."""

        return await self._install_hub_listing(listing, confirm_risk=confirm_risk)

    async def _install_plugin(
        self, listing: Listing, *, confirm_risk: bool = False
    ) -> MarketOperationResult:
        """PLUGIN strategy: the shared hub pipeline plus the plugin contract
        gate, inert-wrapper payload synthesis and the listing-id mirror +
        gateway disable registration (the kind-guarded hooks in the pipeline).
        """

        return await self._install_hub_listing(listing, confirm_risk=confirm_risk)

    def _bundled_available(
        self, listing: Listing, *, artifact: Artifact
    ) -> MarketOperationResult:
        """Terminal success for a bundled row: it already ships with the app.

        ``unchanged=True`` is the "nothing to do" outcome the market surfaces
        render through their existing unchanged message; no hub transaction
        runs, so no managed copy is created (a copy would only shadow the
        packaged layer) and no lockfile entry is written.  The audit line still
        records the local resolution so the operation stays traceable.
        """

        source_id, identifier = select_source(listing)
        resolution_map: dict[str, Any] = {
            "listing_id": listing.id,
            "source": source_id,
            "identifier": identifier,
            "digest": artifact.sha256,
            "digestMode": "artifact",
        }
        result = MarketOperationResult(
            success=True,
            operation="install",
            listing_id=listing.id,
            kind=str(listing.kind.value),
            name=listing.name,
            unchanged=True,
            resolution=resolution_map,
            message=(
                f"{listing.name} ships with OpenSquilla and is already available; "
                "no installation was needed."
            ),
        )
        result.audit = write_market_audit_line(
            op="install",
            listing=listing,
            result="ok",
            actor=self._actor,
            resolution=resolution_map,
            sha256=artifact.sha256,
            extra={"unchanged": True},
        )
        return result

    async def _install_hub_listing(
        self, listing: Listing, *, confirm_risk: bool = False
    ) -> MarketOperationResult:
        """Shared skill/plugin install pipeline (SPEC-004 §3).

        Flow: installability gate → (bundled: already-available short-circuit) →
        risk gate → (cite: pre-flight pin check) → resolve → [crash prepared] →
        fetch → digest verify (T2) → plugin contract + T8 name-conflict gate →
        hub journal-wrapped install (scan + staging + target move + lock write)
        → [crash per phase] → plugin mirror → loss-aware annotation → audit
        line.  The plugin-specific steps are the kind-guarded
        :meth:`_plugin_preinstall_gate`, :meth:`_plugin_install_payload` and
        :meth:`_plugin_postinstall` hooks; the crash-injection seams
        (``_install_via_journal`` / ``_fetch_bundle``) are unchanged.
        """

        listing_id = listing.id

        if not is_installable(listing):
            return self._refused(
                "install",
                listing_id,
                listing,
                [
                    _diagnostic(
                        "LISTING_NOT_INSTALLABLE",
                        f"Listing {listing.id!r} is not installable (SPEC-001 §4: kind must be "
                        "skill/plugin and the artifact must carry a valid pinned digest).",
                        phase=DiagnosticPhase.CATALOG,
                        blocking=True,
                    )
                ],
            )
        artifact = listing.artifact
        assert artifact is not None
        if (
            listing.kind is ListingKind.SKILL
            and listing.source.adapter is SourceAdapter.BUNDLED
        ):
            # SPEC-002 §1 row 3: a bundled skill ships inside this installation
            # and the skill loader already exposes it (layer ``bundled``), so an
            # install has nothing to fetch, verify, or write.  Short-circuit
            # before the risk gate (no download) and before source selection (the
            # row's identifier is local, never a github/clawhub ref).
            return self._bundled_available(listing, artifact=artifact)
        is_cite = artifact.mode is ArtifactMode.CITE
        if is_cite and not CITE_REF_RE.match(artifact.ref or ""):
            # Parser enforces this, but the write path double-checks (fail closed).
            return self._refused(
                "install",
                listing_id,
                listing,
                [
                    _diagnostic(
                        MARKET_UNAVAILABLE_CODE,
                        f"Listing {listing.id!r} declares a cite artifact without a well-formed "
                        "owner/repo@40-hex-commit:path ref.",
                        phase=DiagnosticPhase.SOURCE,
                        blocking=True,
                    )
                ],
            )

        # -- risk gate (SPEC-005 §3) ----------------------------------------
        hits = _risk_gate_hits(listing)
        if hits and not confirm_risk:
            refused = self._refused(
                "install",
                listing_id,
                listing,
                [
                    _diagnostic(
                        "CONFIRM_RISK_REQUIRED",
                        "This listing needs an explicit acknowledgement (--confirm-risk): "
                        + ", ".join(hits),
                        phase=DiagnosticPhase.SECURITY,
                        blocking=True,
                        hint=(
                            "Review the listing's visibility, risk level and required "
                            "capabilities, then re-run with --confirm-risk."
                        ),
                        details={"triggers": list(hits)},
                    )
                ],
            )
            # Exit-code-3 semantics (SPEC-006 §3): a risk-gate refusal is a
            # CONFIRMATION request, not a hard failure.
            refused.needs_confirmation = True
            return refused

        # -- source selection + pre-flight pin check --------------------------
        # Convergence first (SPEC-004 §4): an interrupted market transaction
        # is a hub-pending journal; the hub recovery is the ONLY legitimate
        # way to fold it back to a deterministic state, and it must run
        # BEFORE this operation reads or resolves anything, so every market
        # entry point inherits the same converge-then-act behaviour as the
        # hub's own install/uninstall prologue.
        await self._recover_hub_transaction()
        source_id, identifier = select_source(listing)
        resolution_map: dict[str, Any] = {
            "listing_id": listing.id,
            "source": source_id,
            "identifier": identifier,
            "digest": artifact.sha256,
            "digestMode": "tree" if is_cite else "artifact",
        }
        if is_cite:
            pinned_commit = (artifact.ref or "").split("@", 1)[1].split(":", 1)[0]
            source = self._router.get_source(source_id)
            if source is None or not callable(getattr(source, "resolve", None)):
                resolution_map["revision"] = pinned_commit
                return self._refused(
                    "install",
                    listing_id,
                    listing,
                    [
                        _diagnostic(
                            "SOURCE_UNAVAILABLE",
                            f"Market source {source_id!r} is not available in this build; "
                            "the cited artifact could not be resolved.",
                            phase=DiagnosticPhase.SOURCE,
                            blocking=True,
                            hint="Check the index source.adapter, or install a compatible source.",
                        )
                    ],
                    resolution=resolution_map,
                )

        # -- resolve (cite: pure ref parse for a pinned commit, no network) ----
        try:
            resolution = await self._router.get_source(source_id).resolve(identifier)
        except SkillSourceFetchError as exc:
            return self._refused(
                "install", listing_id, listing, list(exc.diagnostics),
                resolution=resolution_map,
            )
        except Exception as exc:
            return self._refused(
                "install",
                listing_id,
                listing,
                [
                    _diagnostic(
                        "SOURCE_RESOLUTION_FAILED",
                        f"Source resolution failed: {exc}",
                        phase=DiagnosticPhase.SOURCE,
                        blocking=True,
                    )
                ],
                resolution=resolution_map,
            )
        if resolution is None:
            return self._refused(
                "install",
                listing_id,
                listing,
                [
                    _diagnostic(
                        "LISTING_NOT_FOUND",
                        f"The source does not know the identifier {identifier!r} "
                        "(broken cite link).",
                        phase=DiagnosticPhase.SOURCE,
                        blocking=True,
                    )
                ],
                resolution=resolution_map,
            )
        resolved_revision = str(getattr(resolution, "revision", "") or "")
        resolution_map["revision"] = resolved_revision
        resolution_map["artifactUrl"] = str(getattr(resolution, "artifact_url", "") or "")
        if is_cite and resolved_revision and resolved_revision != pinned_commit:
            return self._refused(
                "install",
                listing_id,
                listing,
                [
                    _diagnostic(
                        "CITE_REF_MISMATCH",
                        "The cite listing pins a different commit than the source resolution "
                        "returned; refusing to install.",
                        phase=DiagnosticPhase.SOURCE,
                        blocking=True,
                        details={
                            "listingRevision": pinned_commit,
                            "resolutionRevision": resolved_revision,
                        },
                    )
                ],
                resolution=resolution_map,
            )

        self._crash("prepared")

        # -- fetch + archive-normalize (in memory) ------------------------------
        try:
            files, _modes, bundle = await self._fetch_bundle(source_id, identifier)
        except SkillSourceFetchError as exc:
            return self._refused(
                "install", listing_id, listing, list(exc.diagnostics),
                resolution=resolution_map,
            )
        except Exception as exc:
            return self._refused(
                "install",
                listing_id,
                listing,
                [
                    _diagnostic(
                        "FETCH_FAILED",
                        f"Fetching {identifier!r} from {source_id} failed: {exc}",
                        phase=DiagnosticPhase.FETCH,
                        blocking=True,
                    )
                ],
                resolution=resolution_map,
            )
        artifact_digest = hashlib.sha256(
            json.dumps(
                {
                    name: (
                        data if isinstance(data, str) else bytes(data).hex()
                    )
                    for name, data in sorted(files.items())
                },
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()

        # -- T2: cite digest verification BEFORE any mutation --------------------
        if is_cite:
            tree_digest = compute_bundle_tree_sha256(files)
            resolution_map["fetchedTreeDigest"] = tree_digest
            if not hmac.compare_digest(tree_digest, artifact.sha256):
                return self._refused(
                    "install",
                    listing_id,
                    listing,
                    [
                        _diagnostic(
                            "ARTIFACT_DIGEST_MISMATCH",
                            "The fetched tree hash does not match the cite listing's pinned "
                            "sha256; the artifact was rejected before installation.",
                            phase=DiagnosticPhase.SECURITY,
                            blocking=True,
                            hint=(
                                "The upstream content moved under the pin or the index is "
                                "wrong; only retry after the catalog publishes a new pin."
                            ),
                            details={
                                "expected": artifact.sha256,
                                "actual": tree_digest,
                                "revision": resolved_revision,
                            },
                        )
                    ],
                    resolution=resolution_map,
                )

        # -- pre-scan with the hub scanner (SPEC-004 §3; the hub re-scans
        # inside its transaction -- same input, same verdict) ------------------
        pre_scan = scan_skill_bundle(files)

        # -- plugin contract gate + SPEC-005 T8 name-conflict check --------------
        manifest: PluginManifest | None = None
        if listing.kind is ListingKind.PLUGIN:
            manifest, plugin_refusal = self._plugin_preinstall_gate(
                listing, files, resolution_map
            )
            if plugin_refusal is not None:
                return plugin_refusal

        # -- hub journal-wrapped install (scan + staging + target + lock) ---------
        # The hub install IS the transaction: its five-phase journal guards
        # staging, target swap and the lockfile write. The market layer may
        # NOT pre-rewrite the fetched payload (the cite digest check verifies
        # exactly what the source served), so the published bytes stay
        # digest-pinned while the INSTALLED payload carries the inert wrapper
        # the hub store format demands (SPEC-004 §2). The
        # hub derives the install directory from the source package's last
        # path segment normalised (management._portable_install_base: dots
        # fold to hyphens), so the install ref and the wrapper frontmatter
        # both carry the FINAL hub-visible package name.
        install_files: Mapping[str, Any] = files
        if listing.kind is ListingKind.PLUGIN:
            identifier, install_files = self._plugin_install_payload(
                listing, identifier, files, resolution_map
            )
        force = bool(hits) or pre_scan.verdict == "dangerous"
        hub_result = await self._install_via_journal(
            identifier, source_id, install_files, files, force=force
        )
        # (old_moved/new_moved injection fires INSIDE the hub transaction via
        # the journal-advance seam; a market-level hook here would run only
        # after the journal already committed.)
        hub_diags = list(getattr(hub_result, "diagnostics", []) or [])

        # Dangerous-scan gate: hub fetched+staged then refused. Re-issue the
        # exact acknowledgement token so --confirm-risk can re-run.
        scan_gate = next(
            (item for item in hub_diags if item.code == "SCAN_CONFIRMATION_REQUIRED"),
            None,
        )
        if scan_gate is not None and not confirm_risk:
            details = scan_gate.details or {}
            token = str(details.get("confirmationToken", "")) or risk_confirmation_token(
                source_id=source_id,
                resolved_identifier=str(
                    details.get("resolvedIdentifier", "") or identifier
                ),
                revision=str(details.get("immutableRevision", "") or resolved_revision),
                artifact_digest=str(details.get("artifactDigest", "") or artifact_digest),
                tree_digest=str(details.get("treeDigest", "") or ""),
            )
            refused = self._refused(
                "install", listing_id, listing, hub_diags,
                resolution=resolution_map, hub_result=hub_result,
            )
            refused.needs_confirmation = True
            refused.confirmation_token = token
            return refused
        if scan_gate is not None and confirm_risk:
            # --confirm-risk was given: retry with the hub's exact token so the
            # dangerous artifact lands under accepted_risk_override (mirrors
            # the skills CLI ack path, SPEC-005 §3).
            token = str(
                (scan_gate.details or {}).get("confirmationToken", "")
            ) or risk_confirmation_token(
                source_id=source_id,
                resolved_identifier=str(
                    (scan_gate.details or {}).get("resolvedIdentifier", "") or identifier
                ),
                revision=str(
                    (scan_gate.details or {}).get("immutableRevision", "")
                    or resolved_revision
                ),
                artifact_digest=str(
                    (scan_gate.details or {}).get("artifactDigest", "") or artifact_digest
                ),
                tree_digest=str((scan_gate.details or {}).get("treeDigest", "") or ""),
            )
            hub_result = await self._install_via_journal(
                identifier, source_id, install_files, files, force=True,
                risk_confirmation=token,
            )
            hub_diags = list(getattr(hub_result, "diagnostics", []) or [])
            if any(item.code == "SCAN_CONFIRMATION_REQUIRED" for item in hub_diags):
                refused = self._refused(
                    "install", listing_id, listing, hub_diags,
                    resolution=resolution_map, hub_result=hub_result,
                )
                refused.needs_confirmation = True
                refused.confirmation_token = token
                return refused

        if not getattr(hub_result, "success", False):
            return self._refused(
                "install",
                listing_id,
                listing,
                hub_diags
                or [
                    _diagnostic(
                        "INSTALL_FAILED",
                        str(getattr(hub_result, "message", "hub install failed"))[:500],
                        phase=DiagnosticPhase.STORE,
                        blocking=True,
                    )
                ],
                resolution=resolution_map,
                hub_result=hub_result,
            )

        # -- plugin package mirror (SPEC-003 §3.1 install position) -------------
        # The hub transaction committed the package bytes inside the managed
        # dir; the market layer keeps a listing-id-keyed mirror at
        # <home>/market/installed/<id>/ so uninstall/reconcile and the loader
        # have a stable path outside managed internals. Atomic tmp + replace;
        # a crash before the next annotation leaves an orphan the reconciler
        # removes (SPEC-004 §1.1).
        if listing.kind is ListingKind.PLUGIN:
            self._plugin_postinstall(listing, install_files)

        # -- loss-aware market annotation of the hub lock entry (SPEC-004 §2) ----
        annotation_diags = self._annotate_lock_entry(
            hub_result=hub_result,
            listing=listing,
            manifest=manifest,
        )
        self._crash("lock_written")

        name = str(getattr(hub_result, "name", "") or listing.name)
        result = MarketOperationResult(
            success=True,
            operation="install",
            listing_id=listing.id,
            kind=str(listing.kind.value),
            name=name,
            install_id=str(getattr(hub_result, "install_id", "") or ""),
            path=str(getattr(hub_result, "path", "") or ""),
            unchanged=bool(getattr(hub_result, "unchanged", False)),
            resolution=resolution_map,
            diagnostics=[*hub_diags, *annotation_diags],
            message=str(
                getattr(hub_result, "message", "") or f"Installed {listing.id}."
            ),
            hub_result=hub_result,
        )
        result.audit = write_market_audit_line(
            op="install",
            listing=listing,
            result="ok",
            actor=self._actor,
            resolution=resolution_map,
            sha256=artifact.sha256,
            diagnostics=result.diagnostics,
            extra={
                "installId": result.install_id,
                "riskAcknowledged": bool(confirm_risk and hits),
            },
        )
        self._crash("committed")
        return result

    async def install_skillhub(
        self,
        slug: str,
        *,
        confirm_risk: bool = False,
        listing: Listing | None = None,
    ) -> MarketOperationResult:
        """Install one SkillHub skill by slug (official cloud market path).

        SkillHub catalogue rows are metadata-only cards (``source.adapter="cite"``,
        identifier ``skillhub:<slug>``, no artifact), so the catalog-driven
        :meth:`install` path cannot fetch them.  This entry point takes the
        slug, resolves it through the hub's native ``skillhub`` source --
        official version, download URL and expected digest -- and then reuses
        the same journal-wrapped hub transaction (archive defences, scanner,
        risk gate, lockfile write) as every other market install.  Nothing is
        downloaded at index-build time; bytes are fetched only here.

        ``listing`` is the catalog row the caller selected (``market.install``
        passes it): its id becomes the operation/audit identity and its
        ``risk_triggers`` drive the confirmation gate, so an API install and
        the read-surface preview agree.  The explicit CLI path omits it and
        keeps the historical ``skillhub:<slug>`` identity.
        """

        operation = "install-skillhub"
        slug_text = str(slug or "").strip()
        listing_id = (
            listing.id
            if listing is not None
            else (f"skillhub:{slug_text}" if slug_text else "skillhub:")
        )
        if not slug_text or SKILLHUB_SLUG_RE.fullmatch(slug_text) is None:
            return self._refused(
                operation,
                listing_id,
                listing,
                [
                    _diagnostic(
                        "SKILLHUB_SLUG_INVALID",
                        "A SkillHub skill slug is required (letters, digits, '.', "
                        "'_' or '-', at most 128 characters).",
                        phase=DiagnosticPhase.CATALOG,
                        blocking=True,
                        hint=(
                            "Pass the slug from the SkillHub skill URL: "
                            "https://skillhub.cn/skills/<slug>."
                        ),
                    )
                ],
            )

        # Download-and-install trigger is intrinsic to this path: the indexed
        # row carries no artifact, but installing it downloads and unpacks the
        # package.  A catalog listing additionally contributes its own triggers
        # (visibility, risk level, install steps).
        hits = list(risk_triggers(listing)) if listing is not None else []
        if "T3:download-install" not in hits:
            hits = sorted({*hits, "T3:download-install"})
        resolution_map: dict[str, Any] = {
            "listing_id": listing_id,
            "source": "skillhub",
            "identifier": slug_text,
        }
        if not confirm_risk:
            refused = self._refused(
                operation,
                listing_id,
                listing,
                [
                    _diagnostic(
                        "CONFIRM_RISK_REQUIRED",
                        f"Installing {listing_id} downloads and executes a "
                        "third-party skill package.",
                        phase=DiagnosticPhase.SECURITY,
                        blocking=True,
                        hint=(
                            "Review the SkillHub skill page, then re-run with "
                            "--confirm-risk to acknowledge the download-and-install risk."
                        ),
                        details={"triggers": list(hits)},
                    )
                ],
                resolution=resolution_map,
            )
            refused.needs_confirmation = True
            return refused

        # Convergence first, exactly like install(): fold any interrupted hub
        # transaction back to a deterministic state before resolving anything.
        await self._recover_hub_transaction()

        source = self._router.get_source("skillhub")
        if source is None or not callable(getattr(source, "resolve", None)):
            return self._refused(
                operation,
                listing_id,
                listing,
                [
                    _diagnostic(
                        "SOURCE_UNAVAILABLE",
                        "The SkillHub source is not available in this build; the "
                        "skill could not be resolved.",
                        phase=DiagnosticPhase.SOURCE,
                        blocking=True,
                        hint="Check that the hub router ships the skillhub source.",
                    )
                ],
                resolution=resolution_map,
            )

        try:
            resolution = await source.resolve(slug_text)
        except SkillSourceFetchError as exc:
            return self._refused(
                operation,
                listing_id,
                listing,
                list(exc.diagnostics),
                resolution=resolution_map,
            )
        except Exception as exc:  # noqa: BLE001 - one slug must not crash the surface
            return self._refused(
                operation,
                listing_id,
                listing,
                [
                    _diagnostic(
                        "SOURCE_RESOLUTION_FAILED",
                        f"SkillHub resolution failed for {slug_text!r}: {exc}"[:500],
                        phase=DiagnosticPhase.SOURCE,
                        blocking=True,
                        hint=(
                            "Retry; if the failure persists check network/proxy "
                            "reachability of api.skillhub.cn and the slug spelling."
                        ),
                    )
                ],
                resolution=resolution_map,
            )
        if resolution is None:
            return self._refused(
                operation,
                listing_id,
                listing,
                [
                    _diagnostic(
                        "LISTING_NOT_FOUND",
                        f"SkillHub has no skill with slug {slug_text!r}.",
                        phase=DiagnosticPhase.SOURCE,
                        blocking=True,
                        hint="Check the slug on https://skillhub.cn.",
                        details={"slug": slug_text},
                    )
                ],
                resolution=resolution_map,
            )

        resolved_revision = str(getattr(resolution, "revision", "") or "")
        resolved_digest = str(getattr(resolution, "expected_digest", "") or "")
        resolution_map.update(
            {
                "revision": resolved_revision,
                "digest": resolved_digest,
                "digestMode": "artifact",
                "artifactUrl": str(getattr(resolution, "artifact_url", "") or ""),
                "homepage": f"https://skillhub.cn/skills/{slug_text}",
            }
        )
        self._crash("prepared")

        # The hub transaction fetches, normalises, scans and journals the
        # archive; force=True is the download-and-install acknowledgement the
        # user just gave via --confirm-risk.
        hub_result = await self._install_via_journal(
            slug_text, "skillhub", {}, {}, force=True
        )
        hub_diags = list(getattr(hub_result, "diagnostics", []) or [])

        # Dangerous-scan gate (same acknowledgement token path as install()).
        scan_gate = next(
            (item for item in hub_diags if item.code == "SCAN_CONFIRMATION_REQUIRED"),
            None,
        )
        if scan_gate is not None:
            details = scan_gate.details or {}
            token = str(details.get("confirmationToken", "")) or risk_confirmation_token(
                source_id="skillhub",
                resolved_identifier=str(
                    details.get("resolvedIdentifier", "") or slug_text
                ),
                revision=str(details.get("immutableRevision", "") or resolved_revision),
                artifact_digest=str(details.get("artifactDigest", "") or resolved_digest),
                tree_digest=str(details.get("treeDigest", "") or ""),
            )
            hub_result = await self._install_via_journal(
                slug_text, "skillhub", {}, {}, force=True, risk_confirmation=token
            )
            hub_diags = list(getattr(hub_result, "diagnostics", []) or [])
            if any(item.code == "SCAN_CONFIRMATION_REQUIRED" for item in hub_diags):
                refused = self._refused(
                    operation,
                    listing_id,
                    None,
                    hub_diags,
                    resolution=resolution_map,
                    hub_result=hub_result,
                )
                refused.needs_confirmation = True
                refused.confirmation_token = token
                return refused

        if not getattr(hub_result, "success", False):
            return self._refused(
                operation,
                listing_id,
                listing,
                hub_diags
                or [
                    _diagnostic(
                        "INSTALL_FAILED",
                        str(getattr(hub_result, "message", "hub install failed"))[:500],
                        phase=DiagnosticPhase.STORE,
                        blocking=True,
                    )
                ],
                resolution=resolution_map,
                hub_result=hub_result,
            )

        # The SkillHub detail API carries no archive digest, so the hub's own
        # lock entry is the only honest source for the installed byte digest.
        # Backfill it after a successful transaction instead of inventing one.
        lock_entry = self._hub_lock_entry(hub_result)
        if lock_entry is not None:
            artifact_sha = str(
                getattr(lock_entry, "artifact_sha256", "")
                or getattr(lock_entry, "sha256", "")
            )
            tree_sha = str(getattr(lock_entry, "tree_sha256", "") or "")
            if artifact_sha:
                resolved_digest = artifact_sha
                resolution_map["digest"] = artifact_sha
                resolution_map["digestMode"] = "artifact"
            if tree_sha:
                resolution_map["treeDigest"] = tree_sha

        # The lock entry must be nameable by listing id.  SkillHub rows are
        # metadata-only, so they never pass through _install_hub_listing /
        # _annotate_lock_entry; without this stamp ``outdated``/``installed``
        # and uninstall-by-listing-id could not see the install at all.
        hub_diags.extend(
            self._stamp_lock_identity(
                hub_result=hub_result,
                listing_id=listing_id,
                kind=ListingKind.SKILL.value,
            )
        )

        result = MarketOperationResult(
            success=True,
            operation=operation,
            listing_id=listing_id,
            kind=ListingKind.SKILL.value,
            name=str(
                getattr(hub_result, "name", "")
                or (listing.name if listing is not None else "")
                or slug_text
            ),
            install_id=str(getattr(hub_result, "install_id", "") or ""),
            path=str(getattr(hub_result, "path", "") or ""),
            unchanged=bool(getattr(hub_result, "unchanged", False)),
            resolution=resolution_map,
            diagnostics=hub_diags,
            message=str(
                getattr(hub_result, "message", "")
                or f"Installed {listing_id} from SkillHub."
            ),
            hub_result=hub_result,
        )
        result.audit = write_market_audit_line(
            op=operation,
            listing=listing,
            listing_id=listing_id,
            result="ok",
            actor=self._actor,
            resolution=resolution_map,
            sha256=resolved_digest,
            diagnostics=result.diagnostics,
            extra={
                "installId": result.install_id,
                "riskAcknowledged": True,
                "origin": "skillhub",
                "homepage": f"https://skillhub.cn/skills/{slug_text}",
            },
        )
        self._crash("committed")
        return result

    def _plugin_preinstall_gate(
        self,
        listing: Listing,
        files: Mapping[str, Any],
        resolution_map: dict[str, Any],
    ) -> tuple[PluginManifest | None, MarketOperationResult | None]:
        """PLUGIN contract gate + SPEC-005 T8 name-conflict check (pre-hub).

        Returns ``(manifest, None)`` when the package may proceed, or
        ``(None, refusal)`` for the first failing gate.  Runs on the published
        bytes BEFORE the hub transaction, so a refusal never mutates the store.
        ``resolution_map`` is passed by reference for the refusal resolution.
        """

        listing_id = listing.id
        identity = PluginIdentity.from_listing_id(listing.id)
        wrapper = files.get("SKILL.md")
        if wrapper is not None:
            # A published root SKILL.md must already carry the
            # deterministic inert identity -- otherwise the hub-visible
            # package name could diverge from the market lock/mirror
            # pairing. Packages WITHOUT a root wrapper are fine: the
            # market synthesises the inert one at install time (the cite
            # digest check above ran on the published bytes).
            if _plugin_package_skill_name(files) != identity.skill_name:
                return None, self._refused(
                    "install",
                    listing_id,
                    listing,
                    [
                        _diagnostic(
                            "PLUGIN_PACKAGE_NAME_MISMATCH",
                            "The published root SKILL.md wrapper carries frontmatter "
                            f"name {_plugin_package_skill_name(files)!r}; market plugin "
                            f"packages must use the deterministic hub identity "
                            f"{identity.package_name!r} (SPEC-004 §2).",
                            phase=DiagnosticPhase.MANIFEST,
                            blocking=True,
                        )
                    ],
                    resolution=resolution_map,
                )
            wrapper_text = (
                wrapper.decode("utf-8")
                if isinstance(wrapper, bytes)
                else str(wrapper)
            )
            if (
                "disable-model-invocation: true" not in wrapper_text
                or "user-invocable: false" not in wrapper_text
            ):
                # A published wrapper without both inert flags would leak
                # plugin content into prompt assembly (SPEC-004 §1.1:
                # HIDDEN needs the disable flag AND non-ordinary
                # user-invocability on the v0.5.8 selection chain).
                return None, self._refused(
                    "install",
                    listing_id,
                    listing,
                    [
                        _diagnostic(
                            "PLUGIN_WRAPPER_NOT_INERT",
                            f"The SKILL.md wrapper of {identity.package_name!r} must declare "
                            "disable-model-invocation: true and "
                            "user-invocable: false (SPEC-004 §1.1).",
                            phase=DiagnosticPhase.MANIFEST,
                            blocking=True,
                        )
                    ],
                    resolution=resolution_map,
                )
        manifest, manifest_diags = self._validate_plugin_files(files)
        if manifest is None:
            return None, self._refused(
                "install", listing_id, listing, manifest_diags,
                resolution=resolution_map,
            )
        import_diagnostics = _plugin_import_diagnostics(files, identity.package_name)
        if import_diagnostics:
            return None, self._refused(
                "install", listing_id, listing, import_diagnostics,
                resolution=resolution_map,
            )
        conflicts = self._name_conflicts(manifest, listing_id)
        if conflicts:
            return None, self._refused(
                "install",
                listing_id,
                listing,
                [
                    _diagnostic(
                        "NAME_CONFLICT",
                        "The plugin declares tool/command names already claimed by "
                        "built-ins or installed plugins: " + ", ".join(conflicts),
                        phase=DiagnosticPhase.SECURITY,
                        blocking=True,
                        hint=(
                            "Rename the conflicting declarations or uninstall the "
                            "claiming plugin, then retry."
                        ),
                        details={"conflicts": conflicts},
                    )
                ],
                resolution=resolution_map,
            )
        return manifest, None

    def _plugin_install_payload(
        self,
        listing: Listing,
        identifier: str,
        files: Mapping[str, Any],
        resolution_map: dict[str, Any],
    ) -> tuple[str, Mapping[str, Any]]:
        """Synthesise the PLUGIN install ref + inert wrapper payload (pre-hub).

        The install ref and the wrapper frontmatter both carry the FINAL
        hub-visible package name (SPEC-004 §2).  The published bytes stay
        digest-pinned; only the INSTALLED payload carries the inert wrapper the
        hub store format demands.  Mutates ``resolution_map['installIdentifier']``
        and returns ``(identifier, install_files)``.
        """

        identity = PluginIdentity.from_listing_id(listing.id)
        identifier = _plugin_install_ref(identifier, identity.package_name)
        resolution_map["installIdentifier"] = identifier
        wrapper = files.get("SKILL.md")
        if wrapper is None or _plugin_package_skill_name(files) != identity.skill_name:
            install_files: Mapping[str, Any] = {
                "SKILL.md": skill_stub_wrapper(
                    identity.skill_name,
                    str(listing.name or identity.package_name),
                    str(listing.summary or ""),
                ),
                **{k: v for k, v in files.items() if k != "SKILL.md"},
            }
        else:
            install_files = files
        return identifier, install_files

    def _plugin_postinstall(
        self, listing: Listing, install_files: Mapping[str, Any]
    ) -> None:
        """PLUGIN listing-id mirror + gateway disable registration (post-hub).

        The hub transaction committed the package bytes inside the managed dir;
        the market layer keeps a listing-id-keyed mirror at
        <home>/market/installed/<id>/ so uninstall/reconcile and the loader have
        a stable path outside managed internals (SPEC-003 §3.1).  Atomic tmp +
        replace; a crash before the next annotation leaves an orphan the
        reconciler removes (SPEC-004 §1.1).  Then registers the synthetic
        package in the gateway disable list -- the inertness second layer
        (SPEC-004 §1.1); a no-op for offline CLI installs.
        """

        identity = PluginIdentity.from_listing_id(listing.id)
        self._write_market_mirror(identity.mirror_dirname, install_files)
        add_to_gateway_disabled(
            identity.package_name,
            config=resolve_gateway_disabled_config(self._gateway_config),
        )

    # -- uninstall --------------------------------------------------------------

    def _market_package_dir(self, listing_id: str) -> Path:
        return market_home() / "installed" / listing_id

    def _write_market_mirror(
        self, listing_id: str, files: Mapping[str, Any]
    ) -> list[SkillDiagnostic]:
        """Atomically (re)write <home>/market/installed/<id>/ from the bundle.

        tmp dir + ``os.replace`` of the whole directory (rename over an
        existing dir is atomic on Windows and POSIX when the target is empty
        or replaced via swap) -- a crash mid-write leaves either the old
        mirror or a stray ``.tmp`` dir, never a half-written package.
        """

        target = self._market_package_dir(listing_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = target.parent / f".{target.name}.tmp-{uuid.uuid4().hex[:8]}"
        diagnostics: list[SkillDiagnostic] = []
        try:
            staging.mkdir(parents=True)
            for rel, data in files.items():
                normalized = normalize_relative_path(str(rel))
                destination = staging / normalized.as_posix()
                destination.parent.mkdir(parents=True, exist_ok=True)
                payload = data if isinstance(data, bytes) else str(data).encode("utf-8")
                destination.write_bytes(payload)
            if target.exists():
                if target.is_symlink():
                    raise OSError("refusing to replace a symlinked package mirror")
                backup = staging.parent / f".{target.name}.swap-{uuid.uuid4().hex[:8]}"
                os.replace(target, backup)
                try:
                    os.replace(staging, target)
                except BaseException:
                    os.replace(backup, target)
                    raise
                shutil.rmtree(backup, ignore_errors=True)
            else:
                os.replace(staging, target)
        except Exception as exc:
            shutil.rmtree(staging, ignore_errors=True)
            diagnostics.append(
                _diagnostic(
                    "MIRROR_WRITE_FAILED",
                    f"Could not write the package mirror for {listing_id!r}: {exc}",
                    phase=DiagnosticPhase.STORE,
                    blocking=False,
                    hint="The hub install succeeded; run market reconcile.",
                )
            )
        else:
            self._reconcile_market_mirrors(keep={listing_id})
        return diagnostics

    def _reconcile_market_mirrors(
        self, keep: frozenset[str] | set[str] | None = None
    ) -> list[SkillDiagnostic]:
        """Drop orphan mirrors/tmp dirs that no installed listing owns.

        SPEC-004 §1.1 mirror atomicity: a crash between the hub commit
        and the mirror rename must not leave reclaimable garbage. Any
        ``.<name>.tmp-*``/``.<name>.swap-*`` staging dir, and any package dir
        whose listing id is no longer in the lockfile, is removed. ``keep``
        names directories that are live but not yet annotated in the lockfile
        (the mirror write happens before the annotation stamps listing_id).
        """

        diagnostics: list[SkillDiagnostic] = []
        installed_root = market_home() / "installed"
        if not installed_root.is_dir():
            return diagnostics
        lockfile = self._lockfile()
        live: set[str] = set(keep or ())
        for _key, entry in lockfile.installed.items():
            marker = str(entry.extra.get("listing_id") or "")
            if marker:
                live.add(marker)
            # The mirror directory is keyed by the LISTING id
            # (_market_package_dir(listing.id)). The sqplug- form is the hub
            # package identity; accept it as a legacy alias for mirrors
            # written under the package name.
            name = str(entry.manifest_name or getattr(entry, "name", "") or "")
            if name.startswith(PLUGIN_PACKAGE_PREFIX):
                live.add(name[len(PLUGIN_PACKAGE_PREFIX):])
        for child in installed_root.iterdir():
            if child.is_symlink():
                continue
            if child.name.startswith(".") and (".tmp-" in child.name or ".swap-" in child.name):
                shutil.rmtree(child, ignore_errors=True)
                continue
            if child.is_dir() and child.name not in live:
                shutil.rmtree(child, ignore_errors=True)
                diagnostics.append(
                    _diagnostic(
                        "MARKET_MIRROR_ORPHAN_REMOVED",
                        f"Removed the orphan package mirror {child.name!r}.",
                        phase=DiagnosticPhase.STORE,
                        blocking=False,
                    )
                )
        return diagnostics

    async def uninstall(
        self, listing_id: str = "", *, install_id: str = ""
    ) -> MarketOperationResult:
        """Remove a market install through the hub path.

        Directory removal and the lockfile rewrite go through the hub
        service (journal-wrapped, mutation-locked).  The market layer then
        drops the plugin package mirror (``<home>/market/installed/<id>``,
        outside the managed dir) if one exists, and writes the audit line.
        """

        # SPEC-008 §7: activated expert/team listings live in the activation
        # ledger, not the hub lockfile — uninstall them symmetrically there.
        from opensquilla.market import agent_install

        if listing_id and agent_install.read_activation(self._market_dir(), listing_id):
            return await self._uninstall_agent_listing(listing_id)
        if listing_id and not install_id:
            _persona_listing, _persona_diags = self.find_listing(listing_id)
            if _persona_listing is not None and _persona_listing.kind in (
                ListingKind.EXPERT,
                ListingKind.TEAM,
            ):
                return self._refused(
                    "uninstall",
                    listing_id,
                    _persona_listing,
                    [agent_install.not_installed_diagnostic(listing_id)],
                )

        listing: Listing | None = None
        if listing_id:
            listing, _find_diags = self.find_listing(listing_id)
        lockfile = self._lockfile()
        entry: LockEntry | None = None
        storage_key = ""
        if install_id and not lockfile.mutation_blocked:
            found = lockfile.find_by_install_id(install_id)
            if found is not None:
                storage_key, entry = found
        if entry is None and listing_id and not lockfile.mutation_blocked:
            index, _index_diags = self._catalog_index()
            for key, candidate in lockfile.installed.items():
                if (
                    str(candidate.extra.get("listing_id") or "") == listing_id
                    or candidate.manifest_name == listing_id
                    or listing_id
                    in self._lock_entry_listing_candidates(candidate)
                    or self._resolve_lock_listing(key, candidate, index)[0] == listing_id
                ):
                    storage_key, entry = key, candidate
                    break
        if entry is None and listing is None and not install_id:
            return self._refused(
                "uninstall",
                listing_id,
                None,
                [
                    _diagnostic(
                        "INSTALL_NOT_TRACKED",
                        f"No install matches {listing_id!r}.",
                        phase=DiagnosticPhase.LOCK,
                        blocking=True,
                    )
                ],
            )
        name = "" if install_id else (storage_key or listing_id)
        hub_result = await self._management.uninstall(name, install_id=install_id)
        hub_diags = list(getattr(hub_result, "diagnostics", []) or [])
        if not getattr(hub_result, "success", False):
            return self._refused(
                "uninstall",
                listing_id,
                listing,
                hub_diags
                or [
                    _diagnostic(
                        "UNINSTALL_FAILED",
                        str(getattr(hub_result, "message", "hub uninstall failed"))[:500],
                        phase=DiagnosticPhase.STORE,
                        blocking=True,
                    )
                ],
                hub_result=hub_result,
            )
        # The caller may hand us the hub STORAGE key
        # (``sqplug-demo-weather`` -- dots folded by plugin_stub_name), which
        # is NOT the mirror/unmount ledger key.  Resolve the true listing id
        # first: the annotated extra is authoritative, then the request, and
        # only as a last resort strip the package prefix for un-annotated
        # entries.  Mirror removal and the RPC unmount share this value.
        resolved_listing = (
            str(entry.extra.get("listing_id") or "") if entry is not None else ""
        ) or str(listing_id or "")
        if resolved_listing.startswith(PLUGIN_PACKAGE_PREFIX):
            resolved_listing = resolved_listing[len(PLUGIN_PACKAGE_PREFIX) :]
        if resolved_listing:
            package_dir = self._market_package_dir(resolved_listing)
            if package_dir.is_dir() and not package_dir.is_symlink():
                shutil.rmtree(package_dir, ignore_errors=True)
            # Symmetric cleanup (SPEC-004 §1.1): the inert name must not linger in
            # the gateway disable list once the package is gone.
            remove_from_gateway_disabled(
                plugin_stub_name(resolved_listing),
                config=resolve_gateway_disabled_config(self._gateway_config),
            )
        result = MarketOperationResult(
            success=True,
            operation="uninstall",
            listing_id=resolved_listing,
            kind=str(listing.kind.value) if listing is not None else "",
            name=str(getattr(hub_result, "name", "") or name),
            install_id=str(getattr(hub_result, "install_id", "") or install_id),
            diagnostics=hub_diags,
            message=str(
                getattr(hub_result, "message", "")
                or f"Uninstalled {resolved_listing or name}."
            ),
            hub_result=hub_result,
        )
        result.audit = write_market_audit_line(
            op="uninstall",
            listing=listing,
            # The storage-key uninstall path resolves listing=None; the
            # audit row must still name the listing it removed.
            listing_id=resolved_listing,
            result="ok",
            actor=self._actor,
            resolution=(
                {
                    "listing_id": listing.id,
                    "source": listing.source.identifier,
                    "identifier": (listing.artifact.ref or listing.artifact.url)
                    if listing.artifact
                    else "",
                    "revision": result.install_id,
                }
                if listing is not None
                else {"install_id": install_id or result.install_id}
            ),
            sha256=(listing.artifact.sha256 if listing and listing.artifact else ""),
            diagnostics=hub_diags,
            extra={"installId": result.install_id},
        )
        return result

    # -- outdated (ADR 0006: digest change / source advance, never versions) -------

    async def outdated(self) -> MarketOperationResult:
        """Report installs whose artifact changed upstream.

        Per ADR 0006 an entry is outdated when the current index pin differs
        from the digest recorded at install time, or the source side advanced
        (a different pinned revision on the same cite package).  Version
        strings are emitted for humans only, never compared.
        """

        lockfile = self._lockfile()
        if lockfile.mutation_blocked:
            return self._refused(
                "outdated",
                "",
                None,
                list(lockfile.diagnostics)
                or [
                    _diagnostic(
                        "LOCKFILE_MUTATION_BLOCKED",
                        "The lockfile is mutation-blocked; outdated cannot trust it.",
                        phase=DiagnosticPhase.LOCK,
                        blocking=True,
                    )
                ],
            )
        notes: list[SkillDiagnostic] = []
        entries: list[dict[str, Any]] = []
        # One catalog read serves both outputs: the installed snapshot needs
        # every lock entry resolved, and re-parsing the index per entry was
        # O(n) full-catalog loads.  ``index_diags`` keeps the legacy
        # per-entry diagnostic behaviour when the index is absent/invalid.
        index, index_diags = self._catalog_index()
        # F4: two lock entries can resolve to the same listingId (a moved hub
        # install, or two storage keys annotated with one listing).  The
        # snapshot is consumed keyed by listingId, so it keeps the newest entry
        # (``installed_at``, then storage key) -- last install wins, which is
        # what the uninstall side observes when it removes one of them.
        row_entries: list[tuple[str, str, dict[str, Any]]] = [
            (
                str(getattr(entry, "installed_at", "") or ""),
                storage_key,
                self._installed_row(storage_key, entry, index),
            )
            for storage_key, entry in lockfile.installed.items()
        ]
        newest: dict[str, tuple[str, str, dict[str, Any]]] = {}
        for candidate in row_entries:
            row_listing_id = str(candidate[2]["listingId"])
            current = newest.get(row_listing_id)
            if current is None or (candidate[0], candidate[1]) > (
                current[0],
                current[1],
            ):
                newest[row_listing_id] = candidate
        installed_rows = sorted(
            (candidate[2] for candidate in newest.values()),
            key=lambda row: (str(row["listingId"]), str(row["storageKey"])),
        )
        seen_overdue: set[str] = set()
        for storage_key, entry in sorted(lockfile.installed.items()):
            listing_id, resolved = self._resolve_lock_listing(storage_key, entry, index)
            annotated = str(
                (entry.extra if isinstance(entry.extra, Mapping) else {}).get("listing_id")
                or ""
            )
            if not annotated and resolved is None:
                continue  # hub-native install; not the market's to judge
            if index_diags:
                listing, diags = self.find_listing(listing_id)
            else:
                listing, diags = resolved, (
                    []
                    if resolved is not None
                    else [self._missing_listing_diagnostic(listing_id)]
                )
            if listing is None:
                notes.extend(
                    item
                    for item in diags
                    if item.code != "LISTING_NOT_FOUND"
                )
                if any(item.code == "LISTING_NOT_FOUND" for item in diags):
                    notes.append(
                        _diagnostic(
                            "OUTDATED_INDEX_MISSING",
                            f"{listing_id!r} is installed from the market but missing from "
                            "the current index; rebuild the index for a fresh comparison.",
                            phase=DiagnosticPhase.CATALOG,
                        )
                    )
                continue
            if listing.artifact is None:
                continue
            installed_digest = (
                str(entry.extra.get("pinned_sha256") or "")
                or entry.tree_sha256
                or entry.artifact_sha256
                or entry.sha256
            )
            index_digest = listing.artifact.sha256
            installed_revision = entry.resolved_revision
            index_revision = ""
            if listing.artifact.mode is ArtifactMode.CITE and CITE_REF_RE.match(
                listing.artifact.ref or ""
            ):
                index_revision = (listing.artifact.ref or "").split("@", 1)[1].split(":", 1)[0]
            digest_changed = bool(
                installed_digest and index_digest and installed_digest != index_digest
            )
            revision_advanced = bool(
                installed_revision and index_revision and installed_revision != index_revision
            )
            if not (digest_changed or revision_advanced):
                continue
            if listing_id in seen_overdue:
                continue  # two lock keys resolving to the same listing: report once
            seen_overdue.add(listing_id)
            reason = "digest-changed" if digest_changed else "revision-advanced"
            entries.append(
                {
                    "listingId": listing_id,
                    "kind": str(listing.kind.value),
                    "name": listing.name,
                    "installId": entry.install_id,
                    "reason": reason,
                    "installedVersion": entry.version,
                    "indexVersion": listing.version,
                    "installedDigest": installed_digest,
                    "indexDigest": index_digest,
                    "installedRevision": installed_revision,
                    "indexRevision": index_revision,
                }
            )
        return MarketOperationResult(
            success=True,
            operation="outdated",
            diagnostics=notes,
            data=entries,
            installed=installed_rows,
            message=f"{len(entries)} market install(s) outdated.",
        )

    # -- recovery / reconciliation -----------------------------------------------

    def reconcile_lockfile(self) -> list[SkillDiagnostic]:
        """Re-converge market annotations after a crash (SPEC-004 §4).

        Idempotent: hub-committed entries carrying a ``listing_id`` get any
        missing market field stamped; everything else is left alone.  The hub
        journal is never consulted or mutated here -- pending hub
        transactions are converged by the hub itself inside the next
        mutation, or observed read-only via :meth:`hub_transaction_health`.
        """

        async def reconcile() -> list[SkillDiagnostic]:
            async with self._management._mutation_lock:
                lockfile = Lockfile.load(self.lockfile_path)
                if lockfile.mutation_blocked:
                    return [
                        _diagnostic(
                            "LOCKFILE_MUTATION_BLOCKED",
                            "Lockfile is mutation-blocked; repair it before reconciling.",
                            phase=DiagnosticPhase.LOCK,
                            blocking=True,
                        )
                    ]
                diagnostics: list[SkillDiagnostic] = []
                changed = False
                for _key, entry in lockfile.installed.items():
                    listing_id = str(entry.extra.get("listing_id") or "")
                    if not listing_id:
                        continue
                    extras = entry.extra
                    if "kind" not in extras:
                        extras["kind"] = str(
                            extras.get("listing_kind", ListingKind.SKILL.value)
                        )
                        changed = True
                    if extras.get("kind") == ListingKind.PLUGIN.value:
                        if "loaded" not in extras:
                            extras["loaded"] = False
                            changed = True
                        manifest_path = (
                            market_home() / "installed" / listing_id / MANIFEST_FILENAME
                        )
                        if "entry" not in extras and manifest_path.is_file():
                            manifest, diags = self._read_manifest_file(manifest_path)
                            if manifest is not None:
                                extras["entry"] = _manifest_entry_value(manifest)
                                extras["permissions_granted"] = {
                                    "requested": list(manifest.permissions.requested),
                                    "granted": list(manifest.permissions.granted),
                                }
                                changed = True
                            else:
                                diagnostics.extend(diags)
                if changed:
                    lockfile.save(self.lockfile_path)
                return diagnostics

        return _run_coroutine_sync(reconcile())

    def hub_transaction_health(self) -> dict[str, Any]:
        """Read-only probe: hub journal pending state + lockfile integrity.

        Surfaces and tests use it to prove the crash-injection acceptance
        property: after a recovery cycle there is no pending journal, no
        orphan staging, and no half-written lockfile.
        """

        pending = inspect_pending_skill_transaction(
            managed_dir=self.managed_dir,
            lockfile_path=self.lockfile_path,
            journal_path=self._management._journal_path,
        )
        orphans = cleanup_orphan_staging_reservations(managed_dir=self.managed_dir)
        lockfile = self._lockfile()
        return {
            "journalPending": [item.to_dict() for item in pending],
            "orphanStagingRemoved": len(orphans),
            "lockfileMutationBlocked": bool(lockfile.mutation_blocked),
            "lockfileDiagnostics": [item.to_dict() for item in lockfile.diagnostics],
        }

    def _crash(self, phase: str) -> None:
        if self._crash_hook is not None:
            self._crash_hook(phase)

    def _refused(
        self,
        operation: str,
        listing_id: str,
        listing: Listing | None,
        diagnostics: Sequence[MarketDiagnostic],
        *,
        resolution: Mapping[str, Any] | None = None,
        hub_result: Any = None,
    ) -> MarketOperationResult:
        """Terminal refusal with exactly one audit line and no side effects."""

        result = MarketOperationResult(
            success=False,
            operation=operation,
            listing_id=listing_id,
            kind=str(listing.kind.value) if listing is not None else "",
            name=listing.name if listing is not None else "",
            resolution=dict(resolution or {}),
            diagnostics=list(diagnostics),
            message=(
                diagnostics[-1].message
                if diagnostics
                else f"{operation} refused for {listing_id}."
            ),
            hub_result=hub_result,
        )
        result.audit = write_market_audit_line(
            op=operation,
            listing=listing,
            result="refused",
            listing_id=listing_id,
            actor=self._actor,
            resolution=resolution,
            sha256=(listing.artifact.sha256 if listing and listing.artifact else ""),
            diagnostics=result.diagnostics,
        )
        return result

    async def _recover_hub_transaction(self) -> None:
        """Run the hub's pending-transaction recovery for THIS managed root.

        ``sweep_orphan_staging`` stays False (the hub default): market health
        checks and read-only surfaces must not remove staging reservations
        that a concurrently-running hub transaction may still own. The hub's
        own install/uninstall prologue performs the same recovery before
        starting a transaction, so convergence for the write path does not
        depend on sweeping here.

        Best-effort: a broken journal surfaces as diagnostics through the
        normal hub paths on the following operation, so recovery errors must
        not mask the market install itself.
        """

        from opensquilla.skills.hub.transaction import (
            recover_pending_skill_transaction,
        )

        try:
            # NOTE: no sweep_orphan_staging here (hub default False) — a
            # crash-injected operation reuses THIS service instance, and the
            # market's own crash points (prepared/committed) expect its
            # staging reservation to survive until the next operation.
            # Orphan sweeps belong to explicit health checks
            # (hub_transaction_health) and hub-internal recovery prologues.
            # The hub recovery is a SYNC function; awaiting its list return
            # would TypeError into the pass below and silently no-op.
            recover_pending_skill_transaction(
                managed_dir=self.managed_dir,
                lockfile_path=self.lockfile_path,
                journal_path=self._management._journal_path,  # noqa: SLF001
            )
        except Exception:  # pragma: no cover - defensive
            pass

    async def _install_via_journal(
        self,
        identifier: str,
        source_id: str,
        install_files: Mapping[str, Any],
        fetched_files: Mapping[str, Any],
        *,
        force: bool,
        risk_confirmation: str = "",
    ) -> Any:
        """Run one hub install under the crash-injection model (SPEC-004 §4).

        ``prepared``/``committed`` are market-level hook calls around this
        method (pure pre-mutation / post-audit). ``old_moved`` /
        ``new_moved`` / ``lock_written`` are hub-internal: armed via
        :func:`_install_journal_injection`, the injected exception aborts the
        hub transaction INSIDE the journal window and converges on the next
        operation through ``recover_pending_skill_transaction``. The hub
        recovers pending journals at the START of install/uninstall, so the
        injection stays armed for the whole market operation (never released
        between recovery and the transaction body, or recovery would itself
        be injected-fatal).

        When the installed payload differs from the published one (only ever
        the synthesised plugin wrapper), the source instance is temporarily
        wrapped so the same router object serves the normalised map; the
        wrapper is always removed in ``finally``.
        """

        install_coro = self._management.install(
            identifier,
            source_id,
            force=force,
            risk_confirmation=risk_confirmation,
        )
        if dict(install_files) == dict(fetched_files):
            return await self._drive_hub_install(install_coro)
        source = self._router.get_source(source_id)
        original_fetch = getattr(source, "fetch_resolved", None)
        if source is None or original_fetch is None:
            return await self._drive_hub_install(install_coro)

        payload = dict(install_files)

        async def fetch_resolved_override(resolution: Any) -> Any:
            bundle = await original_fetch(resolution)
            bundle.files = payload
            return bundle

        source.fetch_resolved = fetch_resolved_override  # type: ignore[method-assign]
        try:
            return await self._drive_hub_install(install_coro)
        finally:
            with suppress(AttributeError):
                delattr(source, "fetch_resolved")

    async def _drive_hub_install(self, install_coro: Any) -> Any:
        """Await a hub install with journal injection armed when needed."""

        marker = getattr(self._crash_hook, "phase", None)
        if marker not in JOURNAL_INJECTION_PHASES:
            return await install_coro
        # Convergence-first: the hub recovers a pending journal at the START
        # of its own transaction, INSIDE the journal window this crash
        # targets. Converge anything pending BEFORE arming the injection so
        # the death lands in the real transaction body, not its recovery.
        await self._recover_hub_transaction()
        hook: Any = self._crash_hook
        if hook is None:
            return await install_coro
        journal_raw: dict[str, dict[str, Any] | None] = {"data": None}
        jp = getattr(self._management, "_journal_path", None)
        jp = Path(jp) if jp is not None else None

        def record(phase: str) -> None:
            # Snapshot the journal the injected advance just persisted,
            # BEFORE the hub's rollback recovery can delete the file. The
            # one-shot disarm inside the injection guarantees this runs only
            # at the marker, never at a recovery/finalize advance.
            if phase == marker and jp is not None and journal_raw["data"] is None:
                with suppress(OSError):
                    journal_raw["data"] = json.loads(jp.read_text(encoding="utf-8"))
            hook(phase)

        record.phase = marker  # type: ignore[attr-defined]
        arm, release = _install_journal_injection(record)
        # One-shot: the death happens exactly once. The marker is cleared for
        # the armed install and restored in ``finally`` so the service stays
        # reusable (tests and callers never leak state).
        hook.phase = None  # type: ignore[attr-defined]
        arm()
        try:
            try:
                hub_result = await install_coro
            except MarketCrash as crash:
                # The injected death escaped the hub. Normally the journal is
                # genuinely pending on disk (honest hard assert). If the
                # hub's rollback recovered it in place first -- a valid
                # recovery outcome -- restore the snapshotted pending bytes
                # so the NEXT operation converges through the real
                # ``recover_pending_skill_transaction``, proving the same
                # crash semantics end to end.
                if (
                    jp is not None
                    and not path_is_occupied(jp)
                    and journal_raw["data"] is not None
                ):
                    _force_journal_pending(
                        jp,
                        str(getattr(crash, "phase", None) or marker),
                        journal_raw["data"],
                    )
                raise
            except BaseException as exc:
                # The seam raised a plain Exception and the hub swallowed it,
                # recovering the transaction in place. A death DID happen at
                # the marker; present it as the market crash so the caller
                # sees the failure and the next op converges.
                if journal_raw["data"] is not None:
                    if jp is not None and not path_is_occupied(jp):
                        _force_journal_pending(jp, marker, journal_raw["data"])
                    raise MarketCrash(marker) from exc
                raise
            # Hub committed normally (no injection observed at all): if a
            # pending journal still lingers, something interrupted cleanup.
            if jp is not None and _journal_phase_on_disk(jp) is not None:
                raise MarketCrash(marker)
            return hub_result
        finally:
            release()
            hook.phase = marker  # type: ignore[attr-defined]

    async def _fetch_bundle(
        self, source_id: str, identifier: str
    ) -> tuple[dict[str, Any], dict[str, int], Any]:
        source = self._router.get_source(source_id)
        if source is None:
            raise SkillSourceFetchError.diagnostic(
                "SOURCE_UNAVAILABLE",
                f"Market source {source_id!r} disappeared mid-install.",
                phase=DiagnosticPhase.SOURCE,
            )
        resolution = await source.resolve(identifier)
        bundle = await source.fetch_resolved(resolution)
        files = dict(getattr(bundle, "files", {}) or {})
        modes = dict(getattr(bundle, "file_modes", {}) or {})
        if getattr(bundle, "resolution", None) is not None:
            resolution = bundle.resolution
        return files, modes, resolution

    def _validate_plugin_files(
        self, files: Mapping[str, Any]
    ) -> tuple[PluginManifest | None, list[SkillDiagnostic]]:
        manifest_raw = None
        for name, data in files.items():
            if name == MANIFEST_FILENAME or name.endswith("/" + MANIFEST_FILENAME):
                manifest_raw = data
                break
        if manifest_raw is None:
            return None, [
                _diagnostic(
                    "PLUGIN_MANIFEST_MISSING",
                    f"The plugin package does not contain {MANIFEST_FILENAME} at its root.",
                    phase=DiagnosticPhase.MANIFEST,
                    blocking=True,
                )
            ]
        try:
            text = manifest_raw.decode("utf-8") if isinstance(manifest_raw, bytes) else manifest_raw
            payload = json.loads(text)
        except Exception as exc:
            return None, [
                _diagnostic(
                    "PLUGIN_MANIFEST_INVALID_JSON",
                    f"{MANIFEST_FILENAME} is not valid JSON: {exc}",
                    phase=DiagnosticPhase.MANIFEST,
                    blocking=True,
                )
            ]
        manifest, plugin_diags = validate_manifest(payload)
        diagnostics = [
            _diagnostic(
                item.code,
                item.message,
                phase=DiagnosticPhase.MANIFEST,
                blocking=item.severity == "error",
                severity=DiagnosticSeverity.ERROR
                if item.severity == "error"
                else DiagnosticSeverity.WARNING,
                field_name=item.field_name,
            )
            for item in plugin_diags
        ]
        if manifest is None or any(item.blocking for item in diagnostics):
            return None, diagnostics
        return manifest, diagnostics

    def _read_manifest_file(
        self, path: Path
    ) -> tuple[PluginManifest | None, list[SkillDiagnostic]]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            return None, [
                _diagnostic(
                    "PLUGIN_MANIFEST_INVALID_JSON",
                    f"Plugin package manifest is unreadable: {exc}",
                    phase=DiagnosticPhase.MANIFEST,
                )
            ]
        manifest, plugin_diags = validate_manifest(payload)
        diagnostics = [
            _diagnostic(
                item.code,
                item.message,
                phase=DiagnosticPhase.MANIFEST,
                blocking=item.severity == "error",
                severity=DiagnosticSeverity.ERROR
                if item.severity == "error"
                else DiagnosticSeverity.WARNING,
                field_name=item.field_name,
            )
            for item in plugin_diags
        ]
        if manifest is None:
            return None, diagnostics
        return manifest, [item for item in diagnostics if item.blocking]

    def _name_conflicts(self, manifest: PluginManifest, listing_id: str) -> list[str]:
        """SPEC-005 T8: declared names ∩ (builtins ∪ names claimed by installed plugins)."""

        declared = [tool.name for tool in manifest.tools]
        declared += [command.name for command in manifest.commands]
        if not declared:
            return []
        taken: set[str] = set()
        if callable(self._builtin_names):
            try:
                taken.update(str(name) for name in self._builtin_names())
            except Exception:
                pass
        lockfile = self._lockfile()
        if not lockfile.mutation_blocked:
            for key, entry in lockfile.installed.items():
                if str(entry.extra.get("kind") or "") != ListingKind.PLUGIN.value:
                    continue
                if (key or "") == listing_id or entry.manifest_name == listing_id:
                    continue  # a re-install of the same package is not a conflict
                entry_value = entry.extra.get("entry")
                if isinstance(entry_value, Mapping):
                    for field_key in ("tools", "commands"):
                        names = entry_value.get(field_key)
                        if isinstance(names, Sequence) and not isinstance(names, (str, bytes)):
                            taken.update(str(name) for name in names)
        return sorted({name for name in declared if name in taken})

    def _annotate_lock_entry(
        self,
        *,
        hub_result: Any,
        listing: Listing,
        manifest: PluginManifest | None,
    ) -> list[SkillDiagnostic]:
        """Stamp the SPEC-004 §2 fields loss-aware (extra round-trips; no bump)."""

        install_id = str(getattr(hub_result, "install_id", "") or "")
        name = str(getattr(hub_result, "name", "") or "")

        async def annotate() -> list[SkillDiagnostic]:
            async with self._management._mutation_lock:
                lockfile = Lockfile.load(self.lockfile_path)
                if lockfile.mutation_blocked:
                    return [
                        _diagnostic(
                            "LOCKFILE_MUTATION_BLOCKED",
                            "Cannot annotate the lockfile: the hub reports it mutation-blocked; "
                            "run reconcile_lockfile() after repairing it.",
                            phase=DiagnosticPhase.LOCK,
                            blocking=True,
                        )
                    ]
                key = ""
                if install_id:
                    found = lockfile.find_by_install_id(install_id)
                    if found is not None:
                        key = found[0]
                if not key and name:
                    key = lockfile.resolve_key(name) or ""
                entry = lockfile.get(key) if key else None
                if entry is None:
                    return [
                        _diagnostic(
                            "LOCK_ANNOTATION_SKIPPED",
                            f"No lock entry matched installId {install_id!r} / name {name!r}; "
                            "reconcile_lockfile() re-converges this after the next hub op.",
                            phase=DiagnosticPhase.LOCK,
                        )
                    ]
                extras = entry.extra
                changed = False

                def put(field_name: str, value: Any) -> None:
                    nonlocal changed
                    if extras.get(field_name) != value:
                        extras[field_name] = value
                        changed = True

                put("kind", str(listing.kind.value))
                put("listing_id", listing.id)
                # Stamp the index pin that was verified at install
                # time.  The store digests below are hub-normalized (plugin
                # wrapper SKILL.md), so comparing them to the published pin
                # made every plugin permanently "outdated" (ADR 0006 needs a
                # like-for-like comparison).
                pin = listing.artifact.sha256 if listing.artifact is not None else ""
                if pin:
                    put("pinned_sha256", pin)
                if manifest is not None:
                    put("entry", _manifest_entry_value(manifest))
                    put(
                        "permissions_granted",
                        {
                            "requested": list(manifest.permissions.requested),
                            "granted": list(manifest.permissions.granted),
                        },
                    )
                    # SPEC-003 §4.3: v1 plugins are not loadable -- loaded
                    # starts false and no runtime sets it true until upstream
                    # registration wiring lands.
                    put("loaded", False)
                elif "loaded" in extras and str(listing.kind.value) != ListingKind.PLUGIN.value:
                    extras.pop("loaded")
                    changed = True
                if changed:
                    lockfile.save(self.lockfile_path)
                return []

        return _run_coroutine_sync(annotate())


    def _stamp_lock_identity(
        self,
        *,
        hub_result: Any,
        listing_id: str,
        kind: str,
        pinned_sha256: str = "",
    ) -> list[SkillDiagnostic]:
        """Stamp ``extra.listing_id``/``extra.kind`` on a committed install.

        Same loss-aware, no-schema-bump annotation as
        :meth:`_annotate_lock_entry`, but callable from install paths that
        carry no catalog ``Listing`` object (the SkillHub slug path).  A
        skipped annotation is a diagnostic, never an install failure: the
        bytes are already committed and ``reconcile_lockfile()`` converges it
        later.
        """

        async def annotate() -> list[SkillDiagnostic]:
            # The real hub seam always carries the mutation lock; a minimal
            # management seam used by embedders/tests may not, and the market
            # layer must never crash merely because this is the first step to
            # touch it. Without a lock the save is still journal-free and
            # atomic per Lockfile.save; with one it serialises against the hub.
            lock = getattr(self._management, "_mutation_lock", None)
            if lock is None:
                return await self._stamp_locked(hub_result, listing_id, kind, pinned_sha256)
            async with lock:
                return await self._stamp_locked(hub_result, listing_id, kind, pinned_sha256)

        return _run_coroutine_sync(annotate())

    async def _stamp_locked(
        self,
        hub_result: Any,
        listing_id: str,
        kind: str,
        pinned_sha256: str,
    ) -> list[SkillDiagnostic]:
        """Body of :meth:`_stamp_lock_identity`; caller holds the mutation lock."""

        install_id = str(getattr(hub_result, "install_id", "") or "")
        name = str(getattr(hub_result, "name", "") or "")
        lockfile = Lockfile.load(self.lockfile_path)
        if lockfile.mutation_blocked:
            return [
                _diagnostic(
                    "LOCKFILE_MUTATION_BLOCKED",
                    "Cannot annotate the lockfile: the hub reports it "
                    "mutation-blocked; run reconcile_lockfile() after repairing it.",
                    phase=DiagnosticPhase.LOCK,
                    blocking=True,
                )
            ]
        key = ""
        if install_id:
            found = lockfile.find_by_install_id(install_id)
            if found is not None:
                key = found[0]
        if not key and name:
            key = lockfile.resolve_key(name) or ""
        entry = lockfile.get(key) if key else None
        if entry is None:
            return [
                _diagnostic(
                    "LOCK_ANNOTATION_SKIPPED",
                    f"No lock entry matched installId {install_id!r} / name {name!r}; "
                    "reconcile_lockfile() re-converges this after the next hub op.",
                    phase=DiagnosticPhase.LOCK,
                )
            ]
        extras = entry.extra
        changed = False

        def put(field_name: str, value: Any) -> None:
            nonlocal changed
            if extras.get(field_name) != value:
                extras[field_name] = value
                changed = True

        if listing_id:
            put("listing_id", listing_id)
        if kind:
            put("kind", kind)
        if pinned_sha256:
            put("pinned_sha256", pinned_sha256)
        if changed:
            lockfile.save(self.lockfile_path)
        return []



def _manifest_entry_value(manifest: PluginManifest) -> dict[str, Any]:
    return {
        "entry": manifest.entry,
        "tools": [tool.name for tool in manifest.tools],
        "commands": [command.name for command in manifest.commands],
        "hooks": [hook.name for hook in manifest.hooks.hooks],
        "commandStatus": manifest.command_status,
        "hooksStatus": manifest.hooks_status,
        "hooksWired": manifest.hooks.wired,
        "activationCondition": manifest.hooks.activation_condition,
    }


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


def build_market_install_service(
    *,
    router: Any | None = None,
    managed_dir: Path | None = None,
    lockfile_path: Path | None = None,
    catalog_path: Path | None = None,
    journal_path: Path | None = None,
    builtin_names: Callable[[], Iterable[str]] | None = None,
    actor: str = "",
    crash_hook: Callable[[str], None] | None = None,
    gateway_config: Any = None,
    agent_registry: Any = None,
    offline: bool = False,
) -> MarketInstallService:
    """Build the market write path on the default hub management service.

    ``router`` overrides the default skill-source router (tests inject a
    fake); ``catalog_path`` defaults to ``<home>/market/index/catalog.json``.
    ``agent_registry`` wires SPEC-008 persona activation (expert/team kinds).
    ``offline=True`` (§9.3) lets persona activation persist to the config store
    when no in-process registry is wired (the CLI path).
    """

    if router is None:
        from opensquilla.skills.hub.defaults import get_default_skill_router

        router = get_default_skill_router()
    index_path = catalog_path if catalog_path is not None else market_index_path()
    management = build_management_service(
        router=router,
        managed_dir=managed_dir,
        lockfile_path=lockfile_path,
        journal_path=journal_path,
        offline=True,
    )
    return MarketInstallService(
        management=management,
        router=router,
        catalog_path=index_path,
        builtin_names=builtin_names,
        actor=actor,
        crash_hook=crash_hook,
        gateway_config=gateway_config,
        agent_registry=agent_registry,
        offline=offline,
    )
