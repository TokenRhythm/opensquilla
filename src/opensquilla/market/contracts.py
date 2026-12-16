"""SPEC-001 data contracts: catalog envelope, listing model, fingerprints.

This module is the *typed* half of the catalog/listing format contract
(specs/SPEC-001-catalog-format.md, APPROVED 0.2).  The validating half
lives in ``_tools/spec_lint.py`` (stdlib-only, run over the JSON files);
this module is what adapters (SPEC-002), the install transaction
(SPEC-004) and the surfaces (SPEC-006) import at runtime.

Hard constraints carried here:

* One listing model for every kind -- ``skill | plugin | expert | team``
  are enum values, not schema forks (ADR 0002, SPEC-001 §4).
* ``signature`` is a contract field, always ``null`` in v1.  Parsing
  accepts ``null`` and any future non-null value without error
  (ADR 0001, SPEC-001 §9); this module only records the field, it never
  validates a signature.
* ``version`` is an optional free-form string capped at 32 chars and is
  **not** semver-checked (ADR 0006).  Staleness is decided from the
  artifact sha256 plus source-side timestamps, never from version
  ordering.
* Unknown fields are preserved in ``Listing.extra`` /
  ``Catalog.extra`` and unknown *keys* of known sub-objects are
  preserved inside those objects' own ``extra`` maps (I3, loss-aware);
  missing required fields raise :class:`ContractViolationError` instead of
  being tolerated (I3 second half).
* Cite references must be fully pinned: ``owner/repo@commit:path`` with
  a 40-hex commit (I4).  An unpinned cite listing is invalid.
* Relative-path fields (``description_file``, ``artifacts``, avatars,
  shard paths) must be clean relative POSIX paths -- no drive letters,
  no UNC, no leading ``/``, no ``.``/``..`` segments, no empty or
  trailing-dot segments, no Windows reserved device names, no control
  characters.  The same spellings are rejected on every platform.

The fingerprint rules (SPEC-001 §5) are deliberately separated by role:

* S-A (:func:`compute_tree_sha256`) -- security boundary; the only digest
  that may be written into a catalog as an entry summary.  It mirrors
  ``opensquilla.skills.tree.compute_tree_sha256`` byte-for-byte.
  This module intentionally does **not** import that helper: market code
  is a leaf that the loader can import without pulling hub internals, and
  the equivalence itself is guarded by
  ``tests/market/test_spec_001_parity_skills_tree.py``.
* S-B (:func:`compute_tree_state`) -- cheap change probe; reads stat
  only, never contents; must not be used for trust.
* S-C (:func:`compute_dir_struct_digest`) -- CRC-32 directory-structure
  snapshot; a cache-invalidation signal only.  It answers "did the set
  of names change since the last build" and must never participate in a
  trust decision.

No absolute paths, no corpus-specific identifiers, and no third-party
dependencies appear in this file (ADR 0004 PR-neutrality red line;
SPEC-000 V5: stdlib only).
"""

from __future__ import annotations

import hashlib
import re
import stat as stat_module
import unicodedata
import zlib
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any, TypeGuard

__all__ = [
    "ARTIFACT_SHA256_RE",
    "CATALOG_SCHEMA_VERSION",
    "CITE_REF_RE",
    "DIR_STRUCT_DIGEST_LEN",
    "HEX64_RE",
    "ID_RE",
    "LANG_TAG_RE",
    "MAX_DESCRIPTION_FILE_LENGTH",
    "MAX_I18N_SUMMARY_LENGTH",
    "MAX_NAME_LENGTH",
    "MAX_PATH_LENGTH",
    "MAX_TAG_COUNT",
    "MAX_TAG_LENGTH",
    "MAX_VERSION_LENGTH",
    "SKILLHUB_IDENTIFIER_PREFIX",
    "Artifact",
    "ArtifactMode",
    "Catalog",
    "ContractViolationError",
    "Diagnostic",
    "Listing",
    "ListingKind",
    "Provenance",
    "Risk",
    "RiskLevel",
    "SourceAdapter",
    "SourceRef",
    "compute_dir_struct_digest",
    "compute_tree_sha256",
    "compute_tree_state",
    "is_installable",
    "is_operationally_installable",
    "normalize_relative_posix_path",
    "parse_catalog",
    "parse_listing",
    "risk_triggers",
    "select_source",
    "skillhub_slug",
    "source_priority",
]

# --------------------------------------------------------------------------
# Limits and patterns (SPEC-001 §2 / §4)
# --------------------------------------------------------------------------

CATALOG_SCHEMA_VERSION = 1

#: Listing ``id`` -- mirrors the tracked-name guard in
#: ``opensquilla.skills.hub.management`` (SPEC-001 §4).
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")

#: S-A / artifact digests: lowercase SHA-256 hex.
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

#: ``artifact.sha256`` must be a complete digest, so the tight alias is kept.
ARTIFACT_SHA256_RE = HEX64_RE

#: I4 -- a cite ref is a fully pinned pointer into one repository.
CITE_REF_RE = re.compile(
    r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+@[0-9a-f]{40}:.+$"
)

#: ADR 0005: BCP-47 language tags in the shape the spec actually needs.
LANG_TAG_RE = re.compile(r"^[a-z]{2,3}(-[A-Z][a-z]{3})?(-[A-Z]{2})?$")

MAX_NAME_LENGTH = 128
MAX_VERSION_LENGTH = 32
MAX_I18N_SUMMARY_LENGTH = 1024
MAX_DESCRIPTION_FILE_LENGTH = 1024
MAX_PATH_LENGTH = 1024
MAX_TAG_LENGTH = 64
MAX_TAG_COUNT = 32

_WINDOWS_DEVICE_RE = re.compile(
    r"^(?:CON|PRN|AUX|NUL|COM[0-9]+|LPT[0-9]+)$", re.IGNORECASE
)
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_UNSAFE_PATH_CHARS_RE = re.compile(r"[\x00-\x1f<>:\"|?*]")


class ContractViolationError(ValueError):
    """A contract rule was broken; carries every field-level diagnostic.

    The exception keeps the diagnostics attached so a caller can react to
    the first problem while a surface (CLI/RPC) can still render the whole
    list.  ``str(exc)`` names the offending fields, which is what makes
    "fails per field" observable in tests and logs.
    """

    def __init__(self, message: str, diagnostics: Sequence[Diagnostic] = ()) -> None:
        self.message = message
        self.diagnostics: tuple[Diagnostic, ...] = tuple(diagnostics)
        fields = ", ".join(dict.fromkeys(item.field for item in self.diagnostics if item.field))
        super().__init__(f"{message}: {fields}" if fields else message)

    def codes(self) -> tuple[str, ...]:
        return tuple(item.code for item in self.diagnostics)

    def fields(self) -> tuple[str, ...]:
        return tuple(item.field for item in self.diagnostics)

    def to_list(self) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.diagnostics]


class Diagnostic:
    """One machine-readable contract observation.

    The field set follows the hub lifecycle diagnostics (code / severity /
    phase / message / path / field_name / hint / details) without
    importing them, so market diagnostics serialize in the same shape as
    the rest of the surfaces (SPEC-006 §2).
    """

    __slots__ = (
        "code",
        "severity",
        "phase",
        "message",
        "blocking",
        "path",
        "field",
        "hint",
        "details",
    )

    def __init__(
        self,
        code: str,
        message: str,
        *,
        field: str = "",
        path: str = "",
        severity: str = "error",
        phase: str = "manifest",
        blocking: bool = True,
        hint: str = "",
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.severity = severity
        self.phase = phase
        self.message = message
        self.blocking = blocking
        self.path = path
        self.field = field
        self.hint = hint
        self.details: dict[str, Any] = dict(details or {})

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "phase": self.phase,
            "message": self.message,
            "blocking": self.blocking,
            "path": self.path,
            "field_name": self.field,
            "hint": self.hint,
            "details": dict(self.details),
        }

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Diagnostic {self.code} field={self.field!r}>"


class ListingKind(StrEnum):
    """SPEC-001 §4 kind enum (ADR 0002: one model, kinds isolate semantics).

    ``expert`` and ``team`` are persona listings: catalog members activated
    through the market agent-activation path (SPEC-008 §9.2); their bundle
    artifact is the persona prompt file, digest-stamped at index-build time.
    """

    SKILL = "skill"
    PLUGIN = "plugin"
    EXPERT = "expert"
    TEAM = "team"

    @property
    def installable_kind(self) -> bool:
        """Whether this kind *may* carry an installable artifact.

        SPEC-008 §9.2: expert/team join skill/plugin — persona activation is
        an install, gated by the same artifact-validity gate.
        """

        return self in (
            ListingKind.SKILL,
            ListingKind.PLUGIN,
            ListingKind.EXPERT,
            ListingKind.TEAM,
        )


class SourceAdapter(StrEnum):
    """SPEC-001 §4 ``source.adapter`` plus the in-repo ``bundled`` source.

    SPEC-002 §1 lists three supply sources: ``bundled`` (this repository),
    ``tap`` (a registered GitHub repository, cite-only) and ``local`` (an
    explicitly passed directory).  ``cite`` is the artifact *mode* pinned by
    I4 and is accepted as an adapter alias so a source that only cites an
    upstream commit round-trips without inventing a new enum member.
    """

    BUNDLED = "bundled"
    TAP = "tap"
    LOCAL = "local"
    CITE = "cite"

    @classmethod
    def accepts(cls, value: object) -> bool:
        return isinstance(value, str) and value in {member.value for member in cls}


class ArtifactMode(StrEnum):
    """SPEC-001 §4 ``artifact.mode``."""

    BUNDLE = "bundle"
    CITE = "cite"


class RiskLevel(StrEnum):
    """SPEC-001 §4 ``risk.level`` (aligned with the hub platform metadata)."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


# --------------------------------------------------------------------------
# Path and value helpers
# --------------------------------------------------------------------------


def normalize_relative_posix_path(raw: object) -> PurePosixPath:
    """Return a canonical relative POSIX path or raise ``ValueError``.

    Mirrors the portable-spelling rules used by the hub archive layer so a
    listing path is valid on every supported platform: backslashes are
    separators, ``./`` is stripped, segments are NFC-normalized, and
    absolute/UNC/drive/dot/dot-dot/reserved-device/control-character/
    trailing-dot-or-space spellings are rejected.
    """

    if not isinstance(raw, str) or "\x00" in raw:
        raise ValueError(f"path must be a string without NUL bytes: {raw!r}")
    text = raw.replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    text = text.rstrip("/")
    if (
        not text
        or text.startswith("/")
        or _WINDOWS_DRIVE_RE.match(text)
    ):
        raise ValueError(f"path is not relative: {raw!r}")
    segments = [unicodedata.normalize("NFC", part) for part in text.split("/")]
    if any(part in {"", ".", ".."} for part in segments):
        raise ValueError(f"path has an unsafe segment: {raw!r}")
    for part in segments:
        if len(part) > 255:
            raise ValueError(f"path segment too long: {raw!r}")
        if part.endswith((" ", ".")):
            raise ValueError(f"path segment has a trailing space or dot: {raw!r}")
        if any(ord(char) < 32 or char in '<>:"|?*' for char in part):
            raise ValueError(f"path segment has unsafe characters: {raw!r}")
        if _WINDOWS_DEVICE_RE.fullmatch(part):
            raise ValueError(f"path segment is a reserved device name: {raw!r}")
    return PurePosixPath(*segments)


def _is_plain_mapping(value: object) -> TypeGuard[dict[str, Any]]:
    return isinstance(value, dict)


def _is_str(value: object) -> TypeGuard[str]:
    return isinstance(value, str)


def _is_str_list(value: object) -> TypeGuard[list[str]]:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


# --------------------------------------------------------------------------
# Listing sub-objects
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceRef:
    """SPEC-001 §4 ``source``: ``{adapter, identifier, homepage?}``."""

    adapter: SourceAdapter
    identifier: str
    homepage: str = ""
    extra: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_payload(
        cls, payload: object, *, path: str = "source", sink: list[Diagnostic]
    ) -> SourceRef | None:
        if not _is_plain_mapping(payload):
            sink.append(
                Diagnostic(
                    "LISTING_SOURCE_INVALID",
                    "source must be an object with adapter and identifier",
                    field="source",
                    path=path,
                )
            )
            return None
        diagnostics_start = len(sink)
        adapter = payload.get("adapter")
        identifier = payload.get("identifier")
        homepage = payload.get("homepage", "")
        if not SourceAdapter.accepts(adapter):
            sink.append(
                Diagnostic(
                    "LISTING_SOURCE_ADAPTER_INVALID",
                    "source.adapter must be one of bundled|tap|local|cite",
                    field="source.adapter",
                    path=f"{path}.adapter",
                    details={"found": adapter if isinstance(adapter, str) else None},
                )
            )
        if not _is_str(identifier) or not identifier:
            sink.append(
                Diagnostic(
                    "LISTING_SOURCE_IDENTIFIER_INVALID",
                    "source.identifier must be a non-empty string",
                    field="source.identifier",
                    path=f"{path}.identifier",
                )
            )
        if not _is_str(homepage):
            sink.append(
                Diagnostic(
                    "LISTING_SOURCE_HOMEPAGE_INVALID",
                    "source.homepage must be a string when present",
                    field="source.homepage",
                    path=f"{path}.homepage",
                )
            )
            homepage = ""
        known = {"adapter", "identifier", "homepage"}
        extra = {key: value for key, value in payload.items() if key not in known}
        if sink_len_grew(sink, diagnostics_start):
            return None
        if (
            not isinstance(adapter, str)
            or not isinstance(identifier, str)
            or not isinstance(homepage, str)
        ):
            return None
        return cls(
            adapter=SourceAdapter(adapter),
            identifier=identifier,
            homepage=homepage,
            extra=extra,
        )

    def to_payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "adapter": self.adapter.value,
            "identifier": self.identifier,
        }
        if self.homepage:
            out["homepage"] = self.homepage
        out.update(self.extra)
        return out


def sink_len_grew(sink: Sequence[Diagnostic], before: int) -> bool:
    return len(sink) > before


@dataclass(frozen=True)
class Artifact:
    """SPEC-001 §4 ``artifact``: the byte payload pointer of one listing.

    ``mode=bundle`` describes an unpacked tree -- ``url`` is where the
    bundle is fetched from and ``sha256`` is the S-A tree digest of the
    normalized unpacked directory.  ``mode=cite`` stores only a pinned
    reference (I4) and never any remote bytes.
    """

    mode: ArtifactMode
    url: str = ""
    ref: str = ""
    sha256: str = ""
    size: int | None = None
    file_count: int | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    @property
    def digest(self) -> str:
        """The only digest a catalog may compare against (S-A)."""

        return self.sha256

    @classmethod
    def from_payload(
        cls,
        payload: object,
        *,
        path: str = "artifact",
        sink: list[Diagnostic],
        require_digest: bool = True,
    ) -> Artifact | None:
        if payload is None:
            # Absent artifact: legal for persona kinds, rejected by the
            # installable-kind gate in Listing._from_payload (I2).
            return None
        if not _is_plain_mapping(payload):
            sink.append(
                Diagnostic(
                    "LISTING_ARTIFACT_INVALID",
                    "artifact must be an object",
                    field="artifact",
                    path=path,
                )
            )
            return None
        diagnostics_start = len(sink)
        mode = payload.get("mode")
        if mode not in {member.value for member in ArtifactMode}:
            sink.append(
                Diagnostic(
                    "LISTING_ARTIFACT_MODE_INVALID",
                    "artifact.mode must be bundle or cite",
                    field="artifact.mode",
                    path=f"{path}.mode",
                    details={"found": mode if isinstance(mode, str) else None},
                )
            )
            return None
        mode_enum = ArtifactMode(mode)
        url = payload.get("url", "")
        ref = payload.get("ref", "")
        sha256 = payload.get("sha256", "")
        size = payload.get("size")
        file_count = payload.get("file_count")
        if not _is_str(url):
            sink.append(
                Diagnostic(
                    "LISTING_ARTIFACT_URL_INVALID",
                    "artifact.url must be a string when present",
                    field="artifact.url",
                    path=f"{path}.url",
                )
            )
            url = ""
        if not _is_str(ref):
            sink.append(
                Diagnostic(
                    "LISTING_ARTIFACT_REF_INVALID",
                    "artifact.ref must be a string when present",
                    field="artifact.ref",
                    path=f"{path}.ref",
                )
            )
            ref = ""
        if not _is_str(sha256):
            sink.append(
                Diagnostic(
                    "LISTING_ARTIFACT_SHA256_INVALID",
                    "artifact.sha256 must be a string when present",
                    field="artifact.sha256",
                    path=f"{path}.sha256",
                )
            )
            sha256 = ""
        elif not HEX64_RE.match(sha256):
            sink.append(
                Diagnostic(
                    "LISTING_ARTIFACT_SHA256_INVALID",
                    "artifact.sha256 must be 64 lowercase hex characters (SPEC-001 §5 S-A)",
                    field="artifact.sha256",
                    path=f"{path}.sha256",
                    details={"length": len(sha256)},
                )
            )
        elif require_digest and mode_enum is ArtifactMode.BUNDLE and not url:
            sink.append(
                Diagnostic(
                    "LISTING_ARTIFACT_URL_MISSING",
                    "a bundle artifact needs url or ref to locate its bytes",
                    field="artifact.url",
                    path=f"{path}.url",
                )
            )
        if size is not None and (isinstance(size, bool) or not isinstance(size, int) or size < 0):
            sink.append(
                Diagnostic(
                    "LISTING_ARTIFACT_SIZE_INVALID",
                    "artifact.size must be a non-negative integer when present",
                    field="artifact.size",
                    path=f"{path}.size",
                )
            )
        if file_count is not None and (
            isinstance(file_count, bool) or not isinstance(file_count, int) or file_count < 0
        ):
            sink.append(
                Diagnostic(
                    "LISTING_ARTIFACT_FILE_COUNT_INVALID",
                    "artifact.file_count must be a non-negative integer when present",
                    field="artifact.file_count",
                    path=f"{path}.file_count",
                )
            )
        if require_digest and mode_enum is ArtifactMode.BUNDLE and not HEX64_RE.match(sha256):
            sink.append(
                Diagnostic(
                    "LISTING_ARTIFACT_SHA256_MISSING",
                    "a bundle artifact must carry the S-A tree digest",
                    field="artifact.sha256",
                    path=f"{path}.sha256",
                )
            )
        if mode_enum is ArtifactMode.CITE:
            # I4: a cite entry is only meaningful when fully pinned.
            if not CITE_REF_RE.match(ref):
                sink.append(
                    Diagnostic(
                        "LISTING_ARTIFACT_REF_UNPINNED",
                        "cite artifact.ref must be owner/repo@<40-hex-commit>:<path> (SPEC-001 I4)",
                        field="artifact.ref",
                        path=f"{path}.ref",
                        details={"found": ref},
                    )
                )
        known = {"mode", "url", "ref", "sha256", "size", "file_count"}
        extra = {key: value for key, value in payload.items() if key not in known}
        if sink_len_grew(sink, diagnostics_start):
            return None
        return cls(
            mode=mode_enum,
            url=url,
            ref=ref,
            sha256=sha256,
            size=size if isinstance(size, int) and not isinstance(size, bool) else None,
            file_count=(
                file_count
                if isinstance(file_count, int) and not isinstance(file_count, bool)
                else None
            ),
            extra=extra,
        )

    def to_payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {"mode": self.mode.value}
        if self.url:
            out["url"] = self.url
        if self.ref:
            out["ref"] = self.ref
        if self.sha256:
            out["sha256"] = self.sha256
        if self.size is not None:
            out["size"] = self.size
        if self.file_count is not None:
            out["file_count"] = self.file_count
        out.update(self.extra)
        return out


@dataclass(frozen=True)
class Risk:
    """SPEC-001 §4 ``risk``: advisory level plus declared capabilities."""

    level: RiskLevel = RiskLevel.LOW
    capabilities: tuple[str, ...] = ()
    extra: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: object, *, sink: list[Diagnostic]) -> Risk | None:
        if not _is_plain_mapping(payload):
            sink.append(
                Diagnostic(
                    "LISTING_RISK_INVALID",
                    "risk must be an object",
                    field="risk",
                    path="risk",
                )
            )
            return None
        diagnostics_start = len(sink)
        level = payload.get("level", RiskLevel.LOW.value)
        capabilities = payload.get("capabilities", [])
        if level not in {member.value for member in RiskLevel}:
            sink.append(
                Diagnostic(
                    "LISTING_RISK_LEVEL_INVALID",
                    "risk.level must be low, medium or high",
                    field="risk.level",
                    path="risk.level",
                    details={"found": level if isinstance(level, str) else None},
                )
            )
        if not _is_str_list(capabilities):
            sink.append(
                Diagnostic(
                    "LISTING_RISK_CAPABILITIES_INVALID",
                    "risk.capabilities must be a list of strings",
                    field="risk.capabilities",
                    path="risk.capabilities",
                )
            )
            capabilities = []
        known = {"level", "capabilities"}
        extra = {key: value for key, value in payload.items() if key not in known}
        if sink_len_grew(sink, diagnostics_start):
            return None
        return cls(
            level=RiskLevel(level),
            capabilities=tuple(capabilities),
            extra=extra,
        )

    def to_payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {"level": self.level.value, "capabilities": list(self.capabilities)}
        out.update(self.extra)
        return out


@dataclass(frozen=True)
class Provenance:
    """SPEC-001 §4 ``provenance``: ``{origin, upstream_url, maintained_by}``."""

    origin: str = "unknown"
    upstream_url: str = ""
    maintained_by: str = ""
    extra: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: object, *, sink: list[Diagnostic]) -> Provenance | None:
        if not _is_plain_mapping(payload):
            sink.append(
                Diagnostic(
                    "LISTING_PROVENANCE_INVALID",
                    "provenance must be an object",
                    field="provenance",
                    path="provenance",
                )
            )
            return None
        diagnostics_start = len(sink)
        out: dict[str, str] = {}
        for key in ("origin", "upstream_url", "maintained_by"):
            value = payload.get(key, "")
            if not _is_str(value):
                sink.append(
                    Diagnostic(
                        f"LISTING_PROVENANCE_{key.upper()}_INVALID",
                        f"provenance.{key} must be a string when present",
                        field=f"provenance.{key}",
                        path=f"provenance.{key}",
                    )
                )
                value = ""
            out[key] = value
        if not _is_str(out["upstream_url"]) or (
            out["upstream_url"]
            and not out["upstream_url"].startswith(("https://", "http://"))
        ):
            if out["upstream_url"]:
                sink.append(
                    Diagnostic(
                        "LISTING_PROVENANCE_UPSTREAM_URL_INVALID",
                        "provenance.upstream_url must be an absolute URL when present",
                        field="provenance.upstream_url",
                        path="provenance.upstream_url",
                    )
                )
        known = {"origin", "upstream_url", "maintained_by"}
        extra = {key: value for key, value in payload.items() if key not in known}
        if sink_len_grew(sink, diagnostics_start):
            return None
        return cls(
            origin=out["origin"] or "unknown",
            upstream_url=out["upstream_url"],
            maintained_by=out["maintained_by"],
            extra=extra,
        )

    def to_payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "origin": self.origin,
            "upstream_url": self.upstream_url,
            "maintained_by": self.maintained_by,
        }
        out.update(self.extra)
        return out


# --------------------------------------------------------------------------
# Listing
# --------------------------------------------------------------------------

#: Field name -> validator used for the three ``extra`` keys named by the
#: Q-ruling (SPEC-001 §4).  Anything else inside ``extra`` is preserved
#: untouched (I3).
_EXTRA_CONVENTIONS: dict[str, tuple[str, Any]] = {
    "brand_mention": ("LISTING_EXTRA_BRAND_MENTION_INVALID", lambda v: isinstance(v, bool)),
    "dedupe_of": ("LISTING_EXTRA_DEDUPE_OF_INVALID", _is_str_list),
    "unknown_columns": ("LISTING_EXTRA_UNKNOWN_COLUMNS_INVALID", _is_str_list),
}


@dataclass(frozen=True)
class Listing:
    """SPEC-001 §4 -- one discoverable object in the marketplace.

    Required: ``id, kind, name, summary, source`` (I2).  An installable
    listing additionally carries a valid ``artifact`` (I2 + §4
    installability rule).  Fields the format does not know about are
    preserved in :attr:`extra` and re-emitted verbatim (I3).
    """

    id: str
    kind: ListingKind
    name: str
    summary: str
    source: SourceRef
    i18n: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    description_file: str = ""
    version: str = ""
    artifact: Artifact | None = None
    tags: tuple[str, ...] = ()
    requires: Mapping[str, Any] = field(default_factory=dict)
    install: tuple[Mapping[str, Any], ...] = ()
    risk: Risk | None = None
    license: str = "unknown"
    provenance: Provenance | None = None
    avatars: tuple[str, ...] = ()
    artifacts: tuple[str, ...] = ()
    extra: Mapping[str, Any] = field(default_factory=dict)

    # -- derived views -----------------------------------------------------

    @property
    def installable(self) -> bool:
        """SPEC-001 §4 installability rule."""

        return is_installable(self)

    def localized(self, field_name: str, locale: str | None = None) -> str:
        """Return the requested field for ``locale`` falling back to the base.

        Render priority is ``i18n[locale][field] -> base field`` (ADR 0005);
        a missing translation is not an error.
        """

        if locale:
            table = self.i18n.get(locale)
            if table and field_name in table:
                value = table[field_name]
                if isinstance(value, str) and value:
                    return value
        base = getattr(self, field_name, None)
        return base if isinstance(base, str) else ""

    # -- construction ------------------------------------------------------

    @classmethod
    def from_payload(cls, payload: object, *, path: str = "") -> Listing:
        diagnostics: list[Diagnostic] = []
        listing = cls._from_payload(payload, path=path, sink=diagnostics)
        if diagnostics:
            raise ContractViolationError(
                f"listing at {path or '<root>'} breaks SPEC-001", diagnostics
            )
        assert listing is not None  # narrow for type-checkers
        return listing

    @classmethod
    def try_from_payload(
        cls, payload: object, *, path: str = ""
    ) -> tuple[Listing | None, list[Diagnostic]]:
        """Parse without raising; return ``(listing|None, diagnostics)``.

        Surfaces use this to report every field problem in one pass while
        the strict :meth:`from_payload` stays convenient for builders that
        would rather crash than ship a bad catalog.
        """

        sink: list[Diagnostic] = []
        return cls._from_payload(payload, path=path, sink=sink), sink

    @classmethod
    def _from_payload(
        cls, payload: object, *, path: str, sink: list[Diagnostic]
    ) -> Listing | None:
        def field_path(name: str) -> str:
            return f"{path}.{name}" if path else name

        if not _is_plain_mapping(payload):
            sink.append(
                Diagnostic(
                    "LISTING_NOT_AN_OBJECT",
                    "a listing must be a JSON object",
                    field=path or "<root>",
                    path=path,
                )
            )
            return None

        base = len(sink)
        raw_id = payload.get("id")
        if not _is_str(raw_id) or not ID_RE.match(raw_id):
            sink.append(
                Diagnostic(
                    "LISTING_ID_INVALID",
                    "id must match ^[a-z0-9][a-z0-9._-]{0,127}$ (SPEC-001 §4)",
                    field="id",
                    path=field_path("id"),
                    details={"found": raw_id if isinstance(raw_id, str) else None},
                )
            )
            raw_id = ""
        raw_kind = payload.get("kind")
        kind: ListingKind | None = None
        if raw_kind not in {member.value for member in ListingKind}:
            sink.append(
                Diagnostic(
                    "LISTING_KIND_INVALID",
                    "kind must be one of skill|plugin|expert|team (ADR 0002)",
                    field="kind",
                    path=field_path("kind"),
                    details={"found": raw_kind if isinstance(raw_kind, str) else None},
                )
            )
        else:
            kind = ListingKind(raw_kind)
        name = payload.get("name")
        if not _is_str(name) or not name:
            sink.append(
                Diagnostic(
                    "LISTING_NAME_MISSING",
                    "name is required and must be a non-empty string (SPEC-001 I2)",
                    field="name",
                    path=field_path("name"),
                )
            )
            name = ""
        elif len(name) > MAX_NAME_LENGTH:
            sink.append(
                Diagnostic(
                    "LISTING_NAME_TOO_LONG",
                    f"name must be at most {MAX_NAME_LENGTH} characters",
                    field="name",
                    path=field_path("name"),
                    details={"length": len(name)},
                )
            )
        summary = payload.get("summary")
        if not _is_str(summary) or not summary:
            sink.append(
                Diagnostic(
                    "LISTING_SUMMARY_MISSING",
                    "summary is required and must be a non-empty string (SPEC-001 I2)",
                    field="summary",
                    path=field_path("summary"),
                )
            )
            summary = ""
        elif len(summary) > MAX_I18N_SUMMARY_LENGTH:
            sink.append(
                Diagnostic(
                    "LISTING_SUMMARY_TOO_LONG",
                    f"summary must be at most {MAX_I18N_SUMMARY_LENGTH} characters",
                    field="summary",
                    path=field_path("summary"),
                    details={"length": len(summary)},
                )
            )
        source = SourceRef.from_payload(payload.get("source"), path=field_path("source"), sink=sink)
        if "source" not in payload or payload.get("source") is None:
            sink.append(
                Diagnostic(
                    "LISTING_SOURCE_MISSING",
                    "source is required (SPEC-001 §4: id, kind, name, summary, source)",
                    field="source",
                    path=field_path("source"),
                )
            )
        i18n = _parse_i18n(payload.get("i18n"), path=field_path("i18n"), sink=sink)
        version = payload.get("version", "")
        if not _is_str(version):
            sink.append(
                Diagnostic(
                    "LISTING_VERSION_INVALID",
                    "version must be a string when present (ADR 0006: free-form, not semver)",
                    field="version",
                    path=field_path("version"),
                )
            )
            version = ""
        elif len(version) > MAX_VERSION_LENGTH:
            sink.append(
                Diagnostic(
                    "LISTING_VERSION_TOO_LONG",
                    f"version must be at most {MAX_VERSION_LENGTH} characters",
                    field="version",
                    path=field_path("version"),
                    details={"length": len(version)},
                )
            )
        description_file = _parse_relative_path(
            payload.get("description_file", ""),
            field="description_file",
            path=field_path("description_file"),
            max_length=MAX_DESCRIPTION_FILE_LENGTH,
            sink=sink,
        )
        artifact = Artifact.from_payload(
            payload.get("artifact"),
            path=field_path("artifact"),
            sink=sink,
            require_digest=False,
        )
        if "artifact" in payload and payload["artifact"] is not None and artifact is None:
            # The sub-object reported its own problem already.
            pass
        metadata_only = False
        if source is not None and "metadataOnly" in source.extra:
            declared = source.extra.get("metadataOnly")
            if not isinstance(declared, bool):
                sink.append(
                    Diagnostic(
                        "LISTING_METADATA_ONLY_INVALID",
                        "source.metadataOnly must be a boolean when present (SPEC-001 §4)",
                        field="source.metadataOnly",
                        path=field_path("source.metadataOnly"),
                        details={
                            "found": declared
                            if isinstance(declared, (bool, int, float, str))
                            else None
                        },
                    )
                )
            elif declared and artifact is not None:
                sink.append(
                    Diagnostic(
                        "LISTING_METADATA_ONLY_ARTIFACT_PRESENT",
                        "a metadata-only listing must not carry an artifact (SPEC-001 §4)",
                        field="artifact",
                        path=field_path("artifact"),
                    )
                )
            else:
                metadata_only = declared
        if (
            kind is not None
            and kind.installable_kind
            and artifact is None
            and not metadata_only
        ):
            sink.append(
                Diagnostic(
                    "LISTING_ARTIFACT_MISSING",
                    "an installable listing (kind skill|plugin|expert|team) requires an artifact "
                    "with url or ref plus the S-A digest (SPEC-001 I2)",
                    field="artifact",
                    path=field_path("artifact"),
                )
            )
        if (
            kind is not None
            and kind.installable_kind
            and artifact is not None
            and artifact.mode is ArtifactMode.BUNDLE
            and not HEX64_RE.match(artifact.sha256)
        ):
            sink.append(
                Diagnostic(
                    "LISTING_ARTIFACT_SHA256_INVALID",
                    "an installable bundle listing must carry the S-A tree digest (SPEC-001 I2)",
                    field="artifact.sha256",
                    path=field_path("artifact.sha256"),
                )
            )
        tags = _parse_tags(payload.get("tags"), path=field_path("tags"), sink=sink)
        requires = _parse_requires(payload.get("requires"), path=field_path("requires"), sink=sink)
        install = _parse_install(payload.get("install"), path=field_path("install"), sink=sink)
        risk = (
            Risk.from_payload(payload["risk"], sink=sink)
            if "risk" in payload and payload["risk"] is not None
            else None
        )
        license_value = payload.get("license", "unknown")
        if not _is_str(license_value):
            sink.append(
                Diagnostic(
                    "LISTING_LICENSE_INVALID",
                    "license must be a string (SPDX id or unknown) when present",
                    field="license",
                    path=field_path("license"),
                )
            )
            license_value = "unknown"
        elif not license_value:
            license_value = "unknown"
        provenance = (
            Provenance.from_payload(payload["provenance"], sink=sink)
            if "provenance" in payload and payload["provenance"] is not None
            else None
        )
        avatars = _parse_relative_path_list(
            payload.get("avatars"),
            field="avatars",
            path=field_path("avatars"),
            sink=sink,
        )
        artifacts = _parse_relative_path_list(
            payload.get("artifacts"),
            field="artifacts",
            path=field_path("artifacts"),
            sink=sink,
        )
        extra = _parse_extra(payload.get("extra"), path=field_path("extra"), sink=sink)
        unknown = _split_top_level_unknowns(payload, path=path, sink=sink)
        if unknown:
            collision = sorted(set(unknown) & set(extra))
            if collision:
                sink.append(
                    Diagnostic(
                        "LISTING_EXTRA_KEY_CONFLICT",
                        "unknown top-level fields collide with explicit extra keys: "
                        + ", ".join(collision),
                        field="extra",
                        path=field_path("extra"),
                        details={"keys": collision},
                    )
                )
            extra = {**unknown, **extra}
        if sink_len_grew(sink, base):
            return None
        return cls(
            id=raw_id,
            kind=kind or ListingKind.SKILL,
            name=name,
            summary=summary,
            source=source,  # type: ignore[arg-type]  # validated above
            i18n=i18n,
            description_file=description_file,
            version=version,
            artifact=artifact,
            tags=tags,
            requires=requires,
            install=install,
            risk=risk,
            license=license_value,
            provenance=provenance,
            avatars=avatars,
            artifacts=artifacts,
            extra=extra,
        )

    def to_payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind.value,
            "name": self.name,
            "summary": self.summary,
            "source": self.source.to_payload(),
        }
        if self.i18n:
            out["i18n"] = {k: dict(v) for k, v in sorted(self.i18n.items())}
        if self.description_file:
            out["description_file"] = self.description_file
        if self.version:
            out["version"] = self.version
        if self.artifact is not None:
            out["artifact"] = self.artifact.to_payload()
        if self.tags:
            out["tags"] = list(self.tags)
        if self.requires:
            out["requires"] = dict(self.requires)
        if self.install:
            out["install"] = [dict(item) for item in self.install]
        if self.risk is not None:
            out["risk"] = self.risk.to_payload()
        if self.license != "unknown":
            out["license"] = self.license
        if self.provenance is not None:
            out["provenance"] = self.provenance.to_payload()
        if self.avatars:
            out["avatars"] = list(self.avatars)
        if self.artifacts:
            out["artifacts"] = list(self.artifacts)
        if self.extra:
            out["extra"] = dict(self.extra)
        return out


def is_installable(listing: Listing) -> bool:
    """SPEC-001 §4 / SPEC-008 §9.2: installable ⇔ kind ∈ {skill, plugin,
    expert, team} and artifact is valid.

    "Valid" means the artifact exists and carries a well-formed S-A sha256;
    a cite artifact is additionally checked for its pinned ref, which the
    parser already enforces (I4).  ``source.metadataOnly: true`` declares a
    searchable snapshot with no payload, so it is never installable.
    """

    if listing.source is not None and listing.source.extra.get("metadataOnly") is True:
        return False
    if not listing.kind.installable_kind:
        return False
    artifact = listing.artifact
    if artifact is None:
        return False
    if not HEX64_RE.match(artifact.sha256):
        return False
    if artifact.mode is ArtifactMode.CITE:
        return bool(CITE_REF_RE.match(artifact.ref))
    return bool(artifact.url or artifact.ref)


def _parse_i18n(
    payload: object, *, path: str, sink: list[Diagnostic]
) -> dict[str, dict[str, str]]:
    if payload is None:
        return {}
    if not _is_plain_mapping(payload):
        sink.append(
            Diagnostic(
                "LISTING_I18N_INVALID",
                "i18n must be a mapping of language tag -> field map (ADR 0005)",
                field="i18n",
                path=path,
            )
        )
        return {}
    out: dict[str, dict[str, str]] = {}
    base = len(sink)
    for tag, table in payload.items():
        tag_path = f"{path}.{tag}"
        if not _is_str(tag) or not LANG_TAG_RE.match(tag):
            sink.append(
                Diagnostic(
                    "LISTING_I18N_LANG_INVALID",
                    "i18n keys must be BCP-47 language tags (v1 uses zh / en)",
                    field="i18n",
                    path=tag_path,
                    details={"found": tag if isinstance(tag, str) else None},
                )
            )
            continue
        if not _is_plain_mapping(table):
            sink.append(
                Diagnostic(
                    "LISTING_I18N_TABLE_INVALID",
                    "i18n values must be objects of listing fields",
                    field=f"i18n.{tag}",
                    path=tag_path,
                )
            )
            continue
        clean: dict[str, str] = {}
        for key, value in table.items():
            if not _is_str(value):
                sink.append(
                    Diagnostic(
                        "LISTING_I18N_VALUE_INVALID",
                        "i18n values must be strings",
                        field=f"i18n.{tag}.{key}",
                        path=f"{tag_path}.{key}",
                    )
                )
                continue
            if key == "name" and len(value) > MAX_NAME_LENGTH:
                sink.append(
                    Diagnostic(
                        "LISTING_I18N_VALUE_TOO_LONG",
                        f"i18n.{tag}.name must be at most {MAX_NAME_LENGTH} characters",
                        field=f"i18n.{tag}.name",
                        path=f"{tag_path}.name",
                        details={"length": len(value)},
                    )
                )
                continue
            if key == "summary" and len(value) > MAX_I18N_SUMMARY_LENGTH:
                sink.append(
                    Diagnostic(
                        "LISTING_I18N_VALUE_TOO_LONG",
                        f"i18n.{tag}.summary must be at most {MAX_I18N_SUMMARY_LENGTH} characters",
                        field=f"i18n.{tag}.summary",
                        path=f"{tag_path}.summary",
                        details={"length": len(value)},
                    )
                )
                continue
            clean[key] = value
        if clean:
            out[tag] = clean
    if sink_len_grew(sink, base) and not out:
        return {}
    return out


def _parse_relative_path(
    value: object,
    *,
    field: str,
    path: str,
    max_length: int,
    sink: list[Diagnostic],
) -> str:
    if value is None or value == "":
        return ""
    if not _is_str(value):
        sink.append(
            Diagnostic(
                f"{field.upper()}_INVALID",
                f"{field} must be a relative POSIX path string",
                field=field,
                path=path,
            )
        )
        return ""
    if len(value) > max_length:
        sink.append(
            Diagnostic(
                f"{field.upper()}_TOO_LONG",
                f"{field} must be at most {max_length} characters",
                field=field,
                path=path,
                details={"length": len(value)},
            )
        )
        return ""
    try:
        normalized = normalize_relative_posix_path(value)
    except ValueError as exc:
        sink.append(
            Diagnostic(
                f"{field.upper()}_INVALID",
                f"{field}: {exc}",
                field=field,
                path=path,
                details={"raw": value},
            )
        )
        return ""
    return normalized.as_posix()


def _parse_relative_path_list(
    value: object, *, field: str, path: str, sink: list[Diagnostic]
) -> tuple[str, ...]:
    if value is None:
        return ()
    if not _is_str_list(value):
        sink.append(
            Diagnostic(
                f"{field.upper()}_INVALID",
                f"{field} must be a list of relative POSIX path strings",
                field=field,
                path=path,
            )
        )
        return ()
    out: list[str] = []
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        normalized = _parse_relative_path(
            item,
            field=f"{field}[{index}]",
            path=item_path,
            max_length=MAX_PATH_LENGTH,
            sink=sink,
        )
        if normalized:
            out.append(normalized)
    return tuple(out)


def _parse_tags(value: object, *, path: str, sink: list[Diagnostic]) -> tuple[str, ...]:
    if value is None:
        return ()
    if not _is_str_list(value):
        sink.append(
            Diagnostic(
                "LISTING_TAGS_INVALID",
                "tags must be a list of strings",
                field="tags",
                path=path,
            )
        )
        return ()
    if len(value) > MAX_TAG_COUNT:
        sink.append(
            Diagnostic(
                "LISTING_TAGS_TOO_MANY",
                f"tags must contain at most {MAX_TAG_COUNT} entries",
                field="tags",
                path=path,
                details={"count": len(value)},
            )
        )
        return ()
    out: list[str] = []
    for index, tag in enumerate(value):
        if not _is_str(tag) or not tag or len(tag) > MAX_TAG_LENGTH:
            sink.append(
                Diagnostic(
                    "LISTING_TAG_INVALID",
                    f"each tag must be a non-empty string of at most {MAX_TAG_LENGTH} characters",
                    field="tags",
                    path=f"{path}[{index}]",
                )
            )
            continue
        out.append(tag)
    return tuple(out)


def _parse_requires(value: object, *, path: str, sink: list[Diagnostic]) -> dict[str, Any]:
    if value is None:
        return {}
    if not _is_plain_mapping(value):
        sink.append(
            Diagnostic(
                "LISTING_REQUIRES_INVALID",
                "requires must be an object of string lists (SkillRequires semantics)",
                field="requires",
                path=path,
            )
        )
        return {}
    out: dict[str, Any] = {}
    for key, entries in value.items():
        if not _is_str_list(entries):
            sink.append(
                Diagnostic(
                    "LISTING_REQUIRES_FIELD_INVALID",
                    f"requires.{key} must be a list of strings",
                    field=f"requires.{key}",
                    path=f"{path}.{key}",
                )
            )
            continue
        out[key] = list(entries)
    # Loss-aware: bad keys were reported into ``sink`` above and the good ones
    # stay in ``out``.
    return out


def _parse_install(
    value: object, *, path: str, sink: list[Diagnostic]
) -> tuple[Mapping[str, Any], ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(_is_plain_mapping(item) for item in value):
        sink.append(
            Diagnostic(
                "LISTING_INSTALL_INVALID",
                "install must be a list of objects (SkillInstallSpec semantics)",
                field="install",
                path=path,
            )
        )
        return ()
    for index, item in enumerate(value):
        kind = item.get("kind")
        if kind is not None and not _is_str(kind):
            sink.append(
                Diagnostic(
                    "LISTING_INSTALL_KIND_INVALID",
                    f"install[{index}].kind must be a string when present",
                    field=f"install[{index}].kind",
                    path=f"{path}[{index}].kind",
                )
            )
    return tuple(dict(item) for item in value)


LISTING_FIELDS: frozenset[str] = frozenset({
    "id",
    "kind",
    "name",
    "i18n",
    "summary",
    "description_file",
    "version",
    "source",
    "artifact",
    "tags",
    "requires",
    "install",
    "risk",
    "license",
    "provenance",
    "avatars",
    "artifacts",
    "extra",
})


def _split_top_level_unknowns(
    payload: Mapping[str, Any], *, path: str, sink: list[Diagnostic]
) -> dict[str, Any]:
    """I3: top-level keys the §4 field list does not know go to ``extra``.

    Only JSON-container values are carried over -- a bare scalar hiding in
    the top level is more likely a typo of a real field (a misspelt
    ``summery``) than a deliberate extension, so it is reported rather than
    silently preserved.
    """

    carried: dict[str, Any] = {}
    for key, value in payload.items():
        if key in LISTING_FIELDS:
            continue
        if isinstance(value, (dict, list)):
            carried[key] = value
        else:
            sink.append(
                Diagnostic(
                    "LISTING_UNKNOWN_SCALAR_IGNORED",
                    f"unknown top-level field {key!r} holds a scalar; move it into extra",
                    field=str(key),
                    path=f"{path}.{key}" if path else str(key),
                    severity="warning",
                    blocking=False,
                )
            )
    return carried


def _parse_extra(value: object, *, path: str, sink: list[Diagnostic]) -> dict[str, Any]:
    if value is None:
        return {}
    if not _is_plain_mapping(value):
        sink.append(
            Diagnostic(
                "LISTING_EXTRA_INVALID",
                "extra must be an object (I3 unknown-field box)",
                field="extra",
                path=path,
            )
        )
        return {}
    out = dict(value)
    for key, (code, check) in _EXTRA_CONVENTIONS.items():
        if key not in out:
            continue
        if not check(out[key]):
            sink.append(
                Diagnostic(
                    code,
                    f"extra.{key} has the wrong type (SPEC-001 §4 convention keys)",
                    field=f"extra.{key}",
                    path=f"{path}.{key}",
                    details={"found_type": type(out[key]).__name__},
                )
            )
    return out


# --------------------------------------------------------------------------
# Shared install-preview pure helpers (write path + read surface)
# --------------------------------------------------------------------------


#: Identifier prefix shared by SkillHub metadata-only catalogue rows.
SKILLHUB_IDENTIFIER_PREFIX = "skillhub:"


def skillhub_slug(listing: Listing) -> str | None:
    """The SkillHub slug when ``listing`` is installable on demand.

    SkillHub catalogue rows are metadata-only citations: ``source.identifier``
    is ``skillhub:<slug>``, ``source.extra.metadataOnly`` is true and there is
    no artifact, so :func:`is_installable` is false by contract.  Their bytes
    are still reachable through the hub's own ``skillhub`` transaction -- the
    explicit ``sq market install-skillhub <slug>`` path -- so the catalog
    install entry point can fulfil them.  Only a ``kind=skill`` row carrying a
    non-empty ``skillhub:`` slug counts; every other metadata-only citation
    (Linkee etc.) keeps the strict not-installable semantics.
    """

    if listing.kind is not ListingKind.SKILL or listing.source is None:
        return None
    identifier = (listing.source.identifier or "").strip()
    if not identifier.startswith(SKILLHUB_IDENTIFIER_PREFIX):
        return None
    slug = identifier[len(SKILLHUB_IDENTIFIER_PREFIX) :].strip()
    return slug or None


def is_operationally_installable(listing: Listing) -> bool:
    """Whether the install **entry point** can fulfil this listing.

    Read-surface dialogs and cards need this answer, not the strict SPEC-001
    §4 artifact check: a SkillHub metadata-only row has no artifact but is
    installable on demand through the hub's ``skillhub`` source, so the GUI
    must offer the install button.  Strict ``is_installable`` still governs
    artifact downloads inside :meth:`MarketInstallService._install_hub_listing`
    and stays false for every other metadata-only citation.
    """

    return is_installable(listing) or skillhub_slug(listing) is not None


def select_source(listing: Listing) -> tuple[str, str]:
    """The ``(source_id, identifier)`` an install of this listing resolves through.

    Single authority shared by the write path (``MarketInstallService.install``)
    and the read-only preview (``read_surface._source_resolution_preview``), so
    the preview cannot drift from what an install actually does (SPEC-004 §4).

    A ``bundled`` row resolves to the local ``bundled`` source at its own
    artifact ref: those bytes ship inside this installation, so the row must
    never borrow a remote source (SPEC-002 §1 row 3).  A cite artifact streams a
    pinned tree through the hub's ``github`` source at ``artifact.ref``.
    Otherwise the source id is ``github`` when the adapter is CITE or the source
    identifier is github-shaped (a cite ref or ``owner/repo[@ref]``), else the
    hub's ``clawhub`` default; the resolved identifier is the artifact's
    url/ref (empty when there is no artifact).
    """

    artifact = listing.artifact
    if listing.source.adapter is SourceAdapter.BUNDLED:
        return "bundled", (artifact.ref or "") if artifact is not None else ""
    if artifact is not None and artifact.mode is ArtifactMode.CITE:
        return "github", (artifact.ref or "")
    identifier = listing.source.identifier or ""
    # SkillHub rows are metadata-only catalogue entries: the install path is
    # the explicit ``sq market install-skillhub <slug>`` command, which resolves
    # the slug through the hub's own ``skillhub`` source (official version and
    # digest), so the preview must name that source instead of falling through
    # to the cite→github default.
    if identifier.startswith(SKILLHUB_IDENTIFIER_PREFIX):
        slug = identifier[len(SKILLHUB_IDENTIFIER_PREFIX) :].strip()
        return "skillhub", slug or identifier
    # owner/repo[@ref] shapes are github; registry-style slugs are clawhub.
    if (
        listing.source.adapter is SourceAdapter.CITE
        or CITE_REF_RE.match(identifier)
        or re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(@.*)?$", identifier)
    ):
        source_id = "github"
    else:
        source_id = "clawhub"
    resolved = (artifact.url or artifact.ref) if artifact is not None else ""
    return source_id, resolved


#: Default search-ordering weight per source adapter.
#:
#: The official cloud market (SkillHub) is the preferred source, so its rows
#: sort first; every other adapter keeps weight 0, which preserves the previous
#: ``id``-only order for catalogs that carry no SkillHub rows.  The table lives
#: here (not in ``sources``) because the read surface and the registry report
#: need it without importing an adapter, and a listing only carries its adapter
#: string.
SOURCE_PRIORITIES: dict[str, int] = {
    "skillhub": 100,
}


def source_priority(
    adapter: str, *, priorities: Mapping[str, int] | None = None
) -> int:
    """The ordering weight of ``adapter`` (higher sorts first).

    ``priorities`` lets a caller overlay a registry-configured weight (the
    ``skillhub`` table's ``priority``); an adapter without a weight keeps the
    historical ``id``-only order, so promoting the official market never
    reshuffles the other sources against each other.
    """

    if priorities is not None:
        override = priorities.get(adapter)
        if isinstance(override, int):
            return override
    return SOURCE_PRIORITIES.get(adapter, 0)


def risk_triggers(listing: Listing) -> list[str]:
    """The SPEC-005 §3 confirmation triggers an install of this listing hits.

    Single authority shared by the write-path gate (``transaction._risk_gate_hits``)
    and the read-only advisory markers (``read_surface._risk_markers``):

    - ``T1:visibility`` — the listing is not public (extra.visibility).
    - ``T1:risk-level-high`` — the index declares a high risk level.
    - ``T3:download-install`` — a bundle artifact must be downloaded and unpacked
      (cite refs stream a pinned tree instead, and ``bundled`` rows ship inside
      this installation, so neither reaches a remote fetch).
    - ``T3:requires-download`` — the install spec requests a download step.
    - ``T3:download-install`` — a SkillHub metadata-only row: no artifact is
      indexed, but installing it downloads and unpacks the package through the
      hub's ``skillhub`` source.
    """

    hits: list[str] = []
    visibility = str((listing.extra or {}).get("visibility") or "public").lower()
    if visibility not in ("", "public"):
        hits.append("T1:visibility")
    if listing.risk is not None and listing.risk.level is RiskLevel.HIGH:
        hits.append("T1:risk-level-high")
    artifact = listing.artifact
    if (
        artifact is not None
        and artifact.mode is ArtifactMode.BUNDLE
        and listing.source.adapter is not SourceAdapter.BUNDLED
    ):
        hits.append("T3:download-install")
    install: Any = listing.install or ()
    steps = (install,) if isinstance(install, Mapping) else install
    for step in steps:
        if isinstance(step, Mapping) and (
            step.get("requires_download") or step.get("kind") == "download"
        ):
            hits.append("T3:requires-download")
            break
    if skillhub_slug(listing) is not None:
        hits.append("T3:download-install")
    return sorted(set(hits))


# --------------------------------------------------------------------------
# Catalog envelope + shards
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ShardRef:
    """One entry of the top-level ``shards`` list (SPEC-001 §3)."""

    kind: str
    path: str
    sha256: str
    count: int

    @classmethod
    def from_payload(
        cls, payload: object, *, index: int, path: str, sink: list[Diagnostic]
    ) -> ShardRef | None:
        base = len(sink)
        item_path = f"{path}[{index}]"
        if not _is_plain_mapping(payload):
            sink.append(
                Diagnostic(
                    "CATALOG_SHARD_INVALID",
                    "each shard entry must be an object",
                    field="shards",
                    path=item_path,
                )
            )
            return None
        kind = payload.get("kind")
        shard_path = payload.get("path")
        sha256 = payload.get("sha256")
        count = payload.get("count")
        if kind not in {member.value for member in ListingKind}:
            sink.append(
                Diagnostic(
                    "CATALOG_SHARD_KIND_INVALID",
                    "shard.kind must be a listing kind",
                    field="shards.kind",
                    path=f"{item_path}.kind",
                    details={"found": kind if isinstance(kind, str) else None},
                )
            )
        normalized = _parse_relative_path(
            shard_path,
            field="shards.path",
            path=f"{item_path}.path",
            max_length=MAX_PATH_LENGTH,
            sink=sink,
        )
        if not _is_str(sha256) or not HEX64_RE.match(sha256):
            sink.append(
                Diagnostic(
                    "CATALOG_SHARD_SHA256_INVALID",
                    "shard.sha256 must be the 64-hex digest of the shard file (SPEC-001 I1)",
                    field="shards.sha256",
                    path=f"{item_path}.sha256",
                )
            )
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            sink.append(
                Diagnostic(
                    "CATALOG_SHARD_COUNT_INVALID",
                    "shard.count must be a non-negative integer",
                    field="shards.count",
                    path=f"{item_path}.count",
                )
            )
        if sink_len_grew(sink, base):
            return None
        if (
            not isinstance(kind, str)
            or not isinstance(sha256, str)
            or isinstance(count, bool)
            or not isinstance(count, int)
        ):
            return None
        return cls(kind=kind, path=normalized, sha256=sha256, count=count)

    def to_payload(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "path": self.path,
            "sha256": self.sha256,
            "count": self.count,
        }


@dataclass(frozen=True)
class Catalog:
    """SPEC-001 §3 -- the top-level ``catalog.json`` envelope.

    ``listing_count`` counts the entries this snapshot publishes.  The entries
    themselves live inline (``listings_inline``) or in shards; both shapes
    are legal so a small catalog stays one file while a large one splits
    by kind (SPEC-000 §2.3: full single-directory is feasible, shards are
    the optimization).

    Shards are RESERVED, not yet emitted: the only builder
    (``sources.base.build_catalog_payload``) always writes ``listings_inline``
    and leaves ``shards`` empty.  The shard read path (parsed here, iterated in
    ``transaction``/``read_surface``) is kept forward-compatible and exercised
    by tests, so a future sharding builder needs no contract change.
    """

    schema_version: int
    generated_at: str
    builder: str
    catalog_id: str
    listing_count: int
    shards: tuple[ShardRef, ...] = ()
    signature: Any = None
    listings_inline: tuple[Listing, ...] = ()
    extra: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: object, *, verify_inline: bool = False) -> Catalog:
        diagnostics: list[Diagnostic] = []
        catalog = cls._from_payload(
            payload, sink=diagnostics, verify_inline_digests=verify_inline
        )
        if diagnostics:
            raise ContractViolationError("catalog.json breaks SPEC-001", diagnostics)
        assert catalog is not None
        return catalog

    @classmethod
    def try_from_payload(
        cls, payload: object, *, verify_inline: bool = False
    ) -> tuple[Catalog | None, list[Diagnostic]]:
        sink: list[Diagnostic] = []
        return (
            cls._from_payload(payload, sink=sink, verify_inline_digests=verify_inline),
            sink,
        )

    @classmethod
    def _from_payload(
        cls, payload: object, *, sink: list[Diagnostic], verify_inline_digests: bool
    ) -> Catalog | None:
        if not _is_plain_mapping(payload):
            sink.append(
                Diagnostic(
                    "CATALOG_NOT_AN_OBJECT",
                    "catalog.json must be a JSON object",
                    field="<root>",
                    path="",
                )
            )
            return None
        base = len(sink)
        schema_version = payload.get("schema_version")
        if isinstance(schema_version, bool) or not isinstance(schema_version, int):
            sink.append(
                Diagnostic(
                    "CATALOG_SCHEMA_VERSION_INVALID",
                    "schema_version must be an integer",
                    field="schema_version",
                    path="schema_version",
                )
            )
        elif schema_version != CATALOG_SCHEMA_VERSION:
            sink.append(
                Diagnostic(
                    "CATALOG_SCHEMA_VERSION_UNSUPPORTED",
                    f"this build understands schema_version {CATALOG_SCHEMA_VERSION} only",
                    field="schema_version",
                    path="schema_version",
                    details={"found": schema_version},
                )
            )
        generated_at = payload.get("generated_at")
        if not _is_str(generated_at) or not _is_timestamp(generated_at):
            sink.append(
                Diagnostic(
                    "CATALOG_GENERATED_AT_INVALID",
                    "generated_at must be an ISO-8601 timestamp with a UTC offset",
                    field="generated_at",
                    path="generated_at",
                    details={"found": generated_at if isinstance(generated_at, str) else None},
                )
            )
        builder = payload.get("builder")
        if not _is_str(builder) or not builder:
            sink.append(
                Diagnostic(
                    "CATALOG_BUILDER_MISSING",
                    "builder must be a non-empty string",
                    field="builder",
                    path="builder",
                )
            )
        catalog_id = payload.get("catalog_id")
        if not _is_str(catalog_id) or not catalog_id:
            sink.append(
                Diagnostic(
                    "CATALOG_ID_MISSING",
                    "catalog_id must be a non-empty string",
                    field="catalog_id",
                    path="catalog_id",
                )
            )
        total = payload.get("listings")
        if isinstance(total, bool) or not isinstance(total, int) or total < 0:
            sink.append(
                Diagnostic(
                    "CATALOG_LISTINGS_COUNT_INVALID",
                    "listings must be a non-negative integer",
                    field="listings",
                    path="listings",
                )
            )
            total = None
        shards: list[ShardRef] = []
        raw_shards = payload.get("shards", [])
        if not isinstance(raw_shards, list):
            sink.append(
                Diagnostic(
                    "CATALOG_SHARDS_INVALID",
                    "shards must be a list",
                    field="shards",
                    path="shards",
                )
            )
            raw_shards = []
        for index, item in enumerate(raw_shards):
            shard = ShardRef.from_payload(
                item, index=index, path="shards", sink=sink
            )
            if shard is not None:
                shards.append(shard)
        if "signature" not in payload:
            sink.append(
                Diagnostic(
                    "CATALOG_SIGNATURE_MISSING",
                    "signature is a contract field and must be present "
                    "(always null in v1, ADR 0001)",
                    field="signature",
                    path="signature",
                )
            )
        inline: list[Listing] = []
        raw_listings = payload.get("listings_inline")
        if isinstance(raw_listings, list):
            for index, item in enumerate(raw_listings):
                listing = Listing._from_payload(
                    item, path=f"listings_inline[{index}]", sink=sink
                )
                if listing is not None:
                    inline.append(listing)
            if total is not None and total != len(inline):
                sink.append(
                    Diagnostic(
                        "CATALOG_COUNT_MISMATCH",
                        "listings does not match the number of inline entries",
                        field="listings",
                        path="listings",
                        details={"declared": total, "found_inline": len(inline)},
                    )
                )
        elif raw_listings is not None:
            sink.append(
                Diagnostic(
                    "CATALOG_LISTINGS_INLINE_INVALID",
                    "listings_inline must be a list when present",
                    field="listings_inline",
                    path="listings_inline",
                )
            )
        if (
            total is not None
            and not isinstance(raw_listings, list)
            and shards
            and sum(shard.count for shard in shards) != total
        ):
            sink.append(
                Diagnostic(
                    "CATALOG_COUNT_MISMATCH",
                    "listings does not match the sum of shard counts",
                    field="listings",
                    path="listings",
                    details={
                        "declared": total,
                        "found_shards": sum(shard.count for shard in shards),
                    },
                )
            )
        if verify_inline_digests:
            for listing in inline:
                finding = validate_artifact_digest_shape(listing)
                if finding is not None:
                    sink.append(
                        Diagnostic(
                            finding[0],
                            finding[1],
                            field=finding[2],
                            path=f"{finding[3]}",
                        )
                    )
        known = {
            "schema_version",
            "generated_at",
            "builder",
            "catalog_id",
            "listings",
            "shards",
            "signature",
            "listings_inline",
        }
        extra = {key: value for key, value in payload.items() if key not in known}
        if sink_len_grew(sink, base):
            return None
        return cls(
            schema_version=(
                schema_version if isinstance(schema_version, int) else CATALOG_SCHEMA_VERSION
            ),
            generated_at=generated_at if isinstance(generated_at, str) else "",
            builder=builder if isinstance(builder, str) else "",
            catalog_id=catalog_id if isinstance(catalog_id, str) else "",
            listing_count=total if total is not None else len(inline),
            shards=tuple(shards),
            signature=payload.get("signature"),
            listings_inline=tuple(inline),
            extra=extra,
        )

    def to_payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema_version": self.schema_version,
            "generated_at": self.generated_at,
            "builder": self.builder,
            "catalog_id": self.catalog_id,
            "listings": self.listing_count,
            "shards": [shard.to_payload() for shard in self.shards],
            "signature": self.signature,
        }
        if self.listings_inline:
            out["listings_inline"] = [item.to_payload() for item in self.listings_inline]
        out.update(self.extra)
        return out

    def merged_listings(self, shard_listings: Sequence[Listing] = ()) -> tuple[Listing, ...]:
        """Inline entries plus already-read shard entries, in shard order."""

        return (*self.listings_inline, *shard_listings)

    def with_listings(self, listings: Iterable[Listing]) -> Catalog:
        """Return a catalog whose inline entries and count follow ``listings``.

        Used by the builder for the incremental rebuild rule (SPEC-001 §5
        last paragraph): only ``generated_at/builder/shards/catalog_id``
        change between snapshots; the entry set is re-derived here so a
        count can never drift out of sync with the payloads.
        """

        items = tuple(listings)
        return replace(self, listings_inline=items, listing_count=len(items))

    def iter_listings(self, base_dir: Path) -> Iterator[Listing]:
        """Yield inline entries, then each shard's entries in declared order.

        The single read-side authority for the write path (install
        transaction): inline first, then shards resolved relative to
        ``base_dir`` (the catalog file's directory).  A shard that is missing,
        unreadable, not a JSON list (or a ``{"listings": [...]}`` envelope), or
        holds malformed entries is skipped silently -- the write path degrades
        rather than crashing.  Lazy: a caller looking for one id stops at the
        first match without reading later shards.

        The read-only surface (``read_surface.load_catalog``) deliberately
        keeps a more tolerant, diagnostics-collecting policy (BOM,
        multi-document JSON/JSONL, per-entry error reporting) and does not
        share this iterator.
        """

        import json

        yield from self.listings_inline
        for shard in self.shards:
            shard_path = base_dir / shard.path
            if not shard_path.is_file():
                continue
            try:
                payload = json.loads(shard_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            items = payload.get("listings") if isinstance(payload, dict) else payload
            if not isinstance(items, list):
                continue
            for item in items:
                try:
                    listing = parse_listing(item)
                except Exception:
                    continue
                yield listing

    @staticmethod
    def load_listings(catalog_path: Path) -> list[Listing]:
        """Parse a catalog file and return every inline + shard listing.

        Eager convenience over :meth:`iter_listings` for callers that need the
        whole entry set (e.g. ``catalog_skill_ids``).  Raises on a missing or
        SPEC-001-invalid catalog file; callers that must degrade silently wrap
        this in their own error policy.
        """

        import json

        catalog = parse_catalog(json.loads(catalog_path.read_text(encoding="utf-8")))
        return list(catalog.iter_listings(catalog_path.parent))


def _is_timestamp(value: str) -> bool:
    if not value:
        return False
    try:
        from datetime import datetime

        parsed = datetime.fromisoformat(value)
    except ValueError:
        return False
    return parsed.tzinfo is not None


# --------------------------------------------------------------------------
# Fingerprints (SPEC-001 §5)
# --------------------------------------------------------------------------


def _stream_file_into_digest(path: Path, hasher: Any) -> None:
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            hasher.update(chunk)


def _read_stable_target(path: Path) -> str:
    return Path(path.resolve(strict=False)).as_posix()


def compute_tree_sha256(root: Path) -> str:
    """S-A: content fingerprint of one unpacked artifact tree (security).

    Byte-for-byte the same construction as
    ``opensquilla.skills.tree.compute_tree_sha256``: entries are walked
    with ``rglob("*")`` ordered by POSIX relative path; directories are
    skipped; regular files feed ``path\\0 "file\\0" size(8B big-endian)``
    then the bytes; symlinks feed ``path\\0 "symlink\\0" len(8B) target``;
    anything else feeds ``path\\0 "special:<S_IFMT:o>"\\0``.  POSIX mode
    bits are deliberately excluded so the same logical tree digests
    identically on every platform.  Links are never followed.
    """

    root = Path(root)
    hasher = hashlib.sha256()
    entries = sorted(
        root.rglob("*"),
        key=lambda item: item.relative_to(root).as_posix(),
    )
    for path in entries:
        relative = path.relative_to(root).as_posix()
        info = path.lstat()
        mode = info.st_mode
        if stat_module.S_ISDIR(mode):
            continue
        hasher.update(relative.encode("utf-8", errors="surrogateescape"))
        hasher.update(b"\0")
        if stat_module.S_ISREG(mode):
            hasher.update(b"file\0")
            hasher.update(info.st_size.to_bytes(8, "big"))
            _stream_file_into_digest(path, hasher)
        elif stat_module.S_ISLNK(mode):
            target = _read_stable_target(path).encode("utf-8", errors="surrogateescape")
            hasher.update(b"symlink\0")
            hasher.update(len(target).to_bytes(8, "big"))
            hasher.update(target)
        else:
            hasher.update(f"special:{stat_module.S_IFMT(mode):o}".encode("ascii"))
            hasher.update(b"\0")
    return hasher.hexdigest()


def compute_tree_state(directory: Path) -> str:
    """S-B: cheap change probe.  Reads stat only, never contents.

    A changed state says "recompute S-A"; it says nothing about trust, and
    must never be stored in a catalog as an entry digest.
    """

    directory = Path(directory)
    hasher = hashlib.sha256()
    entries = sorted(
        directory.rglob("*"),
        key=lambda item: item.relative_to(directory).as_posix(),
    )
    for path in entries:
        relative = path.relative_to(directory).as_posix()
        info = path.lstat()
        mode = info.st_mode
        if stat_module.S_ISDIR(mode):
            continue
        hasher.update(relative.encode("utf-8", errors="surrogateescape"))
        hasher.update(b"\0")
        hasher.update(str(stat_module.S_IFMT(mode)).encode("ascii"))
        hasher.update(b"\0")
        hasher.update(str(info.st_size).encode("ascii"))
        hasher.update(b"\0")
        hasher.update(str(info.st_mtime_ns).encode("ascii"))
        hasher.update(b"\0")
    return hasher.hexdigest()


DIR_STRUCT_DIGEST_LEN = 8


def compute_dir_struct_digest(names: Iterable[str]) -> str:
    """S-C: CRC-32 snapshot of a directory's *name set*.

    ``sorted(names)`` joined with ``\\n``, utf-8 encoded, ``zlib.crc32``,
    zero-padded to 8 lowercase hex characters.  This is a cache-invalidation
    signal for "did the catalog structure change since the last build" and
    nothing else -- crc32 collides, so trust always rests on S-A.
    """

    payload = "\n".join(sorted(str(name) for name in names)).encode("utf-8")
    return format(zlib.crc32(payload), "08x")


def validate_artifact_digest_shape(listing: Listing) -> tuple[str, str, str, str] | None:
    """Validate the shape of the S-A digest in ``listing.artifact.sha256``.

    Returns ``(code, message, field, path)`` when the digest is not a
    well-formed lowercase sha256, else ``None``.  Callers that have the
    unpacked tree on disk compare that value with
    :func:`compute_tree_sha256` and reject the install on mismatch (TC2);
    the catalog contract itself only pins the *shape*, because a published
    snapshot is content-addressed and immutable (I1).
    """

    artifact = listing.artifact
    if artifact is None:
        return None
    if not HEX64_RE.match(artifact.sha256):
        return (
            "LISTING_ARTIFACT_SHA256_INVALID",
            "artifact.sha256 must be 64 lowercase hex characters (SPEC-001 §5 S-A)",
            "artifact.sha256",
            f"listings[{listing.id}].artifact.sha256",
        )
    return None


def parse_listing(payload: Mapping[str, Any], *, path: str = "") -> Listing:
    """Strict SPEC-001 §4 parse of one listing object."""

    return Listing.from_payload(payload, path=path)


def parse_catalog(payload: Mapping[str, Any], *, verify_inline: bool = False) -> Catalog:
    """Strict SPEC-001 §3 parse of one catalog envelope."""

    return Catalog.from_payload(payload, verify_inline=verify_inline)


def write_catalog_atomic(catalog: Catalog, target: Path) -> None:
    """Serialize a catalog with the tmp→replace pattern (SPEC-001 I5).

    The payload lands in ``<target>.<pid>.tmp`` in the same directory and is
    moved onto ``target`` with ``os.replace`` after a successful flush +
    fsync, so a reader either sees the previous file or the complete new
    one -- never a half-written index.  A failure before the replace leaves
    the previous snapshot intact (I5: no half product, no rollback needed).
    """

    import json
    import os

    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(catalog.to_payload(), handle, ensure_ascii=False, indent=2, sort_keys=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def iter_json_objects(text: str) -> list[dict[str, Any]]:
    """Parse a document that concatenates several JSON objects (shards).

    Used by the linter so one bad object cannot hide the rest of the file.
    """

    import json

    decoder = json.JSONDecoder()
    out: list[dict[str, Any]] = []
    index = 0
    length = len(text)
    while index < length:
        while index < length and text[index] in " \t\r\n":
            index += 1
        if index >= length:
            break
        value, index = decoder.raw_decode(text, index)
        if not _is_plain_mapping(value):
            raise ValueError("expected a JSON object")
        out.append(value)
    return out
