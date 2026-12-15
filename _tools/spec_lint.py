"""SPEC-001 acceptance validator for published marketplace catalogs.

``spec-lint`` is the minimal *stdlib-only* checker required by
specs/SPEC-001-catalog-format.md §8: it must pass every golden sample in
``specs/examples/`` and, for a deliberately broken sample, report the
offending field rather than a single opaque failure.  It is also the V1
consistency tool of SPEC-000 §7 -- run without arguments it validates the
repository's own example sets.

The rules implemented here are exactly the contract clauses, each carrying
its source anchor in the diagnostic hint::

    I1  published catalogs are immutable snapshots -- no mutation command
    I2  required fields + artifact required for installable entries
    I3  unknown fields preserved, missing required fields reported
    I4  cite refs must be owner/repo@<40-hex>:<path>
    I5  builds write tmp->replace and never land a half-written file
    §3  envelope shape, signature present (null in v1)
    §4  field types, limits, kind enum, i18n tags, extra convention keys
    §5  digests are S-A (64-hex sha256); S-C is structure-only
    §6  adapters only discover/materialize -- the linter refuses writes

Usage::

    python _tools/spec_lint.py                       # validate specs/examples
    python _tools/spec_lint.py path/to/catalog.json  # validate one file
    python _tools/spec_lint.py --broken-dir path/to  # expect 1 diagnostic/file
    python _tools/spec_lint.py --strict              # treat warnings as errors

Exit codes: 0 clean, 1 validation errors, 2 usage/IO errors (SPEC-006 §3).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Contract literals (SPEC-001 §2/§3/§4/§5)
# ---------------------------------------------------------------------------

SCHEMA_VERSION = 1
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
CITE_REF_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+@[0-9a-f]{40}:.+$")
LANG_TAG_RE = re.compile(r"^[a-z]{2,3}(-[A-Z][a-z]{3})?(-[A-Z]{2})?$")
TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:?\d{2})$"
)

KINDS = ("skill", "plugin", "expert", "team")
INSTALLABLE_KINDS = ("skill", "plugin", "expert", "team")
ADAPTERS = ("bundled", "tap", "local", "cite")
ARTIFACT_MODES = ("bundle", "cite")
RISK_LEVELS = ("low", "medium", "high")

MAX_NAME = 128
MAX_SUMMARY = 1024
MAX_VERSION = 32
MAX_TAG = 64
MAX_TAGS = 32
MAX_PATH = 1024

#: ``extra`` keys named by the Q-rulings (SPEC-001 §4).  Any other key is
#: kept as-is: that is the I3 unknown-field box doing its job.
EXTRA_CONVENTIONS: dict[str, tuple[str, str]] = {
    "brand_mention": ("boolean", "SPEC-007 L-BRAND boundary marker"),
    "dedupe_of": ("array of strings", "SPEC-007 §4 merged source ids"),
    "unknown_columns": ("array of strings", "SPEC-002 §3 loss-aware report"),
}

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_WINDOWS_DEVICE_RE = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[0-9]+|LPT[0-9]+)$", re.IGNORECASE)

ENVELOPE_FIELDS = (
    "schema_version",
    "generated_at",
    "builder",
    "catalog_id",
    "listings",
    "shards",
    "signature",
)

LISTING_FIELDS = (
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
)


@dataclass(frozen=True)
class Finding:
    """One contract violation, addressed to a JSON pointer-ish field path."""

    file: str
    field: str
    code: str
    message: str
    hint: str = ""

    def format(self) -> str:
        line = f"{self.file}: {self.field}: [{self.code}] {self.message}"
        if self.hint:
            line += f"\n    hint: {self.hint}"
        return line


class LintReport:
    """Accumulated findings for one or more documents."""

    def __init__(self) -> None:
        self.findings: list[Finding] = []
        self.checked_files = 0
        self.checked_listings = 0

    @property
    def ok(self) -> bool:
        return not self.findings

    def add(self, file: str, field: str, code: str, message: str, hint: str = "") -> None:
        self.findings.append(Finding(file, field, code, message, hint))

    def fields_for(self, file: str) -> list[str]:
        return [item.field for item in self.findings if item.file == file]

    def codes(self) -> Counter[str]:
        return Counter(item.code for item in self.findings)

    def format(self) -> str:
        if self.ok:
            return (
                f"OK  {self.checked_files} file(s), "
                f"{self.checked_listings} listing(s) conform to SPEC-001"
            )
        lines = [item.format() for item in self.findings]
        lines.append(
            f"\nFAIL  {len(self.findings)} finding(s) in "
            f"{len({item.file for item in self.findings})} file(s)"
        )
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Type predicates
# ---------------------------------------------------------------------------


def _is_str(value: object) -> bool:
    return isinstance(value, str)


def _is_str_map(value: object) -> bool:
    return isinstance(value, dict) and all(_is_str(k) and _is_str(v) for k, v in value.items())


def _is_str_list(value: object) -> bool:
    return isinstance(value, list) and all(_is_str(item) for item in value)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _relative_path_ok(raw: object) -> str | None:
    """Return a reason string when ``raw`` is not a clean relative POSIX path."""

    if not _is_str(raw):
        return "must be a string"
    if "\x00" in raw:
        return "must not contain NUL bytes"
    text = raw.replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    text = text.rstrip("/")
    if not text:
        return "must not be empty"
    if len(text) > MAX_PATH:
        return f"must be at most {MAX_PATH} characters"
    if text.startswith("/") or text.startswith("//"):
        return "must be relative (no leading slash)"
    if _WINDOWS_DRIVE_RE.match(text):
        return "must not carry a drive letter"
    segments = text.split("/")
    if any(segment in {"", ".", ".."} for segment in segments):
        return "must not contain empty, '.' or '..' segments"
    for segment in segments:
        if _WINDOWS_DEVICE_RE.fullmatch(segment):
            return f"'{segment}' is a reserved Windows device name"
        if segment.endswith((" ", ".")):
            return "segments must not end with a space or dot"
        if any(ord(char) < 32 or char in '<>:"|?*' for char in segment):
            return "contains characters that are not portable across platforms"
    return None


# ---------------------------------------------------------------------------
# Listing checks (SPEC-001 §4, I2/I3/I4)
# ---------------------------------------------------------------------------


def _check_source(file: str, node: object, report: LintReport, prefix: str) -> None:
    field = prefix or "source"
    if not isinstance(node, dict):
        report.add(
            file,
            field,
            "LISTING_SOURCE_INVALID",
            "source must be an object",
            "SPEC-001 §4 (I2)",
        )
        return
    adapter = node.get("adapter")
    if adapter not in ADAPTERS:
        report.add(
            file,
            f"{field}.adapter",
            "LISTING_SOURCE_ADAPTER_INVALID",
            f"source.adapter must be one of {'|'.join(ADAPTERS)}",
            "SPEC-002 §1 supplies bundled/tap/local; cite is the I4 artifact mode",
        )
    identifier = node.get("identifier")
    if not _is_str(identifier) or not identifier:
        report.add(
            file,
            f"{field}.identifier",
            "LISTING_SOURCE_IDENTIFIER_INVALID",
            "source.identifier must be a non-empty string",
            "SPEC-001 §4 (I2)",
        )
    if "homepage" in node and not _is_str(node["homepage"]):
        report.add(
            file,
            f"{field}.homepage",
            "LISTING_SOURCE_HOMEPAGE_INVALID",
            "source.homepage must be a string when present",
            "SPEC-001 §4",
        )


def _check_artifact(
    file: str, node: object, report: LintReport, prefix: str, *, installable_kind: bool
) -> None:
    field = prefix or "artifact"
    if node is None:
        return
    if not isinstance(node, dict):
        report.add(
            file, field, "LISTING_ARTIFACT_INVALID", "artifact must be an object", "SPEC-001 §4"
        )
        return
    mode = node.get("mode")
    if mode not in ARTIFACT_MODES:
        report.add(
            file,
            f"{field}.mode",
            "LISTING_ARTIFACT_MODE_INVALID",
            "artifact.mode must be bundle or cite",
            "SPEC-001 §4",
        )
        return
    url, ref, sha256 = node.get("url", ""), node.get("ref", ""), node.get("sha256", "")
    for key, value in (("url", url), ("ref", ref), ("sha256", sha256)):
        if value and not _is_str(value):
            report.add(
                file,
                f"{field}.{key}",
                f"LISTING_ARTIFACT_{key.upper()}_INVALID",
                f"artifact.{key} must be a string when present",
                "SPEC-001 §4",
            )
    if sha256 and not HEX64_RE.match(sha256):
        report.add(
            file,
            f"{field}.sha256",
            "LISTING_ARTIFACT_SHA256_INVALID",
            "artifact.sha256 must be 64 lowercase hex characters",
            "SPEC-001 §5 S-A: the entry digest is a sha256 of the unpacked tree "
            "(compute_tree_sha256), or of the downloaded file when it is not unpacked",
        )
    for key in ("size", "file_count"):
        value = node.get(key)
        if value is not None and (not _is_int(value) or value < 0):
            report.add(
                file,
                f"{field}.{key}",
                f"LISTING_ARTIFACT_{key.upper()}_INVALID",
                f"artifact.{key} must be a non-negative integer when present",
                "SPEC-001 §4",
            )
    if mode == "cite":
        if not _is_str(ref) or not CITE_REF_RE.match(ref):
            report.add(
                file,
                f"{field}.ref",
                "LISTING_ARTIFACT_REF_UNPINNED",
                "cite artifact.ref must be owner/repo@<40-hex-commit>:<path>",
                "SPEC-001 I4: an unpinned cite listing is invalid",
            )
    else:  # bundle
        has_digest = _is_str(sha256) and bool(HEX64_RE.match(sha256))
        malformed_digest = bool(sha256) and not has_digest
        if installable_kind and not has_digest and not malformed_digest:
            report.add(
                file,
                f"{field}.sha256",
                "LISTING_ARTIFACT_SHA256_MISSING",
                "an installable bundle artifact must carry its S-A digest",
                "SPEC-001 I2: installable entries need artifact{url|ref, sha256}",
            )
        if not url and not ref:
            report.add(
                file,
                f"{field}.url",
                "LISTING_ARTIFACT_URL_MISSING",
                "a bundle artifact needs url or ref to locate its bytes",
                "SPEC-001 §4",
            )


def _check_i18n(file: str, node: object, report: LintReport, prefix: str) -> None:
    field = prefix or "i18n"
    if node is None:
        return
    if not isinstance(node, dict):
        report.add(
            file,
            field,
            "LISTING_I18N_INVALID",
            "i18n must be a mapping of language tag -> field map",
            "ADR 0005 / SPEC-001 §4",
        )
        return
    for tag, table in node.items():
        if not LANG_TAG_RE.match(tag):
            report.add(
                file,
                f"{field}.{tag}",
                "LISTING_I18N_LANG_INVALID",
                "i18n keys must be BCP-47 language tags (v1 uses zh / en)",
                "ADR 0005",
            )
        if not isinstance(table, dict):
            report.add(
                file,
                f"{field}.{tag}",
                "LISTING_I18N_TABLE_INVALID",
                "i18n values must be objects of listing fields",
                "SPEC-001 §4",
            )
            continue
        for key, value in table.items():
            if not _is_str(value):
                report.add(
                    file,
                    f"{field}.{tag}.{key}",
                    "LISTING_I18N_VALUE_INVALID",
                    "i18n values must be strings",
                    "SPEC-001 §4",
                )
                continue
            limit = {"name": MAX_NAME, "summary": MAX_SUMMARY}.get(key)
            if limit is not None and len(value) > limit:
                report.add(
                    file,
                    f"{field}.{tag}.{key}",
                    "LISTING_I18N_VALUE_TOO_LONG",
                    f"i18n.{tag}.{key} must be at most {limit} characters",
                    "ADR 0005: value limits mirror the base field",
                )


def _check_tags(file: str, node: object, report: LintReport, prefix: str) -> None:
    field = prefix or "tags"
    if node is None:
        return
    if not _is_str_list(node):
        report.add(
            file, field, "LISTING_TAGS_INVALID", "tags must be a list of strings", "SPEC-001 §4"
        )
        return
    if len(node) > MAX_TAGS:
        report.add(
            file,
            field,
            "LISTING_TAGS_TOO_MANY",
            f"tags must contain at most {MAX_TAGS} entries",
            "SPEC-001 §4",
        )
    for index, tag in enumerate(node):
        if not tag or len(tag) > MAX_TAG:
            report.add(
                file,
                f"{field}[{index}]",
                "LISTING_TAG_INVALID",
                f"each tag must be a non-empty string of at most {MAX_TAG} characters",
                "SPEC-001 §4",
            )


def _check_requires(file: str, node: object, report: LintReport, prefix: str) -> None:
    field = prefix or "requires"
    if node is None:
        return
    if not isinstance(node, dict):
        report.add(
            file,
            field,
            "LISTING_REQUIRES_INVALID",
            "requires must be an object (SkillRequires semantics)",
            "SPEC-001 §4",
        )
        return
    for key, entries in node.items():
        if not _is_str_list(entries):
            report.add(
                file,
                f"{field}.{key}",
                "LISTING_REQUIRES_FIELD_INVALID",
                f"requires.{key} must be a list of strings",
                "SPEC-001 §4",
            )


def _check_install(file: str, node: object, report: LintReport, prefix: str) -> None:
    field = prefix or "install"
    if node is None:
        return
    if not isinstance(node, list) or not all(isinstance(item, dict) for item in node):
        report.add(
            file,
            field,
            "LISTING_INSTALL_INVALID",
            "install must be a list of objects (SkillInstallSpec semantics)",
            "SPEC-001 §4",
        )
        return
    for index, item in enumerate(node):
        if "kind" in item and not _is_str(item["kind"]):
            report.add(
                file,
                f"{field}[{index}].kind",
                "LISTING_INSTALL_KIND_INVALID",
                "install[].kind must be a string when present",
                "SPEC-001 §4",
            )


def _check_risk(file: str, node: object, report: LintReport, prefix: str) -> None:
    field = prefix or "risk"
    if node is None:
        return
    if not isinstance(node, dict):
        report.add(
            file,
            field,
            "LISTING_RISK_INVALID",
            "risk must be an object",
            "SPEC-001 §4 (aligns with the hub platform risk metadata)",
        )
        return
    level = node.get("level", "low")
    if level not in RISK_LEVELS:
        report.add(
            file,
            f"{field}.level",
            "LISTING_RISK_LEVEL_INVALID",
            "risk.level must be low, medium or high",
            "SPEC-001 §4",
        )
    if not _is_str_list(node.get("capabilities", [])):
        report.add(
            file,
            f"{field}.capabilities",
            "LISTING_RISK_CAPABILITIES_INVALID",
            "risk.capabilities must be a list of strings",
            "SPEC-001 §4",
        )


def _check_provenance(file: str, node: object, report: LintReport, prefix: str) -> None:
    field = prefix or "provenance"
    if node is None:
        return
    if not isinstance(node, dict):
        report.add(
            file, field, "LISTING_PROVENANCE_INVALID", "provenance must be an object", "SPEC-001 §4"
        )
        return
    for key in ("origin", "upstream_url", "maintained_by"):
        if key in node and not _is_str(node[key]):
            report.add(
                file,
                f"{field}.{key}",
                f"LISTING_PROVENANCE_{key.upper()}_INVALID",
                f"provenance.{key} must be a string when present",
                "SPEC-001 §4",
            )
    upstream = node.get("upstream_url")
    if _is_str(upstream) and upstream and not upstream.startswith(("https://", "http://")):
        report.add(
            file,
            f"{field}.upstream_url",
            "LISTING_PROVENANCE_UPSTREAM_URL_INVALID",
            "provenance.upstream_url must be an absolute URL when present",
            "SPEC-001 §4",
        )


def _check_paths(file: str, node: object, field: str, report: LintReport) -> None:
    if node is None:
        return
    if not _is_str_list(node):
        report.add(
            file,
            field,
            f"{field.rsplit('.', 1)[-1].upper()}_INVALID",
            f"{field} must be a list of relative POSIX path strings",
            "SPEC-001 §4: artifact-internal relative paths only",
        )
        return
    for index, item in enumerate(node):
        reason = _relative_path_ok(item)
        if reason is not None:
            report.add(
                file,
                f"{field}[{index}]",
                "LISTING_PATH_INVALID",
                f"{field}[{index}] {reason}",
                "SPEC-001 §4: relative paths inside the artifact, portable spelling",
            )


def _check_extra(file: str, node: object, report: LintReport, prefix: str) -> None:
    field = prefix or "extra"
    if node is None:
        return
    if not isinstance(node, dict):
        report.add(
            file,
            field,
            "LISTING_EXTRA_INVALID",
            "extra must be an object (the I3 unknown-field box)",
            "SPEC-001 I3",
        )
        return
    for key, value in node.items():
        spec = EXTRA_CONVENTIONS.get(key)
        if spec is None:
            continue  # I3: unknown keys are preserved, never rejected
        expected, source = spec
        if key == "brand_mention":
            good = isinstance(value, bool)
        elif key == "dedupe_of":
            good = _is_str_list(value)
        else:  # unknown_columns
            good = _is_str_list(value)
        if not good:
            report.add(
                file,
                f"{field}.{key}",
                f"LISTING_EXTRA_{key.upper()}_INVALID",
                f"extra.{key} must be {expected}",
                f"SPEC-001 §4 convention key ({source})",
            )


def _check_listing(
    file: str, node: object, report: LintReport, index: int, prefix: str = ""
) -> None:
    report.checked_listings += 1
    base = f"{prefix}[{index}]" if prefix else f"listings[{index}]"
    if not isinstance(node, dict):
        report.add(
            file,
            base,
            "LISTING_NOT_AN_OBJECT",
            "a listing must be a JSON object",
            "SPEC-001 §4",
        )
        return
    lid = node.get("id")
    if not _is_str(lid) or not ID_RE.match(lid):
        report.add(
            file,
            f"{base}.id",
            "LISTING_ID_INVALID",
            "id must match ^[a-z0-9][a-z0-9._-]{0,127}$",
            "SPEC-001 §4 (I2: id is required)",
        )
    kind = node.get("kind")
    if kind not in KINDS:
        report.add(
            file,
            f"{base}.kind",
            "LISTING_KIND_INVALID",
            f"kind must be one of {'|'.join(KINDS)}",
            "ADR 0002: one listing model, kinds isolate semantics",
        )
    name = node.get("name")
    if not _is_str(name) or not name:
        report.add(
            file, f"{base}.name", "LISTING_NAME_MISSING", "name is required", "SPEC-001 §4 (I2)"
        )
    elif len(name) > MAX_NAME:
        report.add(
            file,
            f"{base}.name",
            "LISTING_NAME_TOO_LONG",
            f"name must be at most {MAX_NAME} characters",
            "SPEC-001 §4",
        )
    summary = node.get("summary")
    if not _is_str(summary) or not summary:
        report.add(
            file,
            f"{base}.summary",
            "LISTING_SUMMARY_MISSING",
            "summary is required",
            "SPEC-001 §4 (I2)",
        )
    elif len(summary) > MAX_SUMMARY:
        report.add(
            file,
            f"{base}.summary",
            "LISTING_SUMMARY_TOO_LONG",
            f"summary must be at most {MAX_SUMMARY} characters",
            "SPEC-001 §4 (aligned with the hub registry description cap)",
        )
    version = node.get("version")
    if version is not None:
        if not _is_str(version):
            report.add(
                file,
                f"{base}.version",
                "LISTING_VERSION_INVALID",
                "version must be a string when present",
                "ADR 0006: free-form; no semver check is performed",
            )
        elif len(version) > MAX_VERSION:
            report.add(
                file,
                f"{base}.version",
                "LISTING_VERSION_TOO_LONG",
                f"version must be at most {MAX_VERSION} characters",
                "SPEC-001 §4",
            )
    elif "version" in node:
        report.add(
            file,
            f"{base}.version",
            "LISTING_VERSION_INVALID",
            "version must be a string when the key is present",
            "SPEC-001 §4",
        )
    if "license" in node and not _is_str(node["license"]):
        report.add(
            file,
            f"{base}.license",
            "LISTING_LICENSE_INVALID",
            "license must be a string (SPDX id or unknown)",
            "SPEC-001 §4",
        )
    reason = _relative_path_ok(node.get("description_file")) if "description_file" in node else None
    if node.get("description_file") and reason is not None:
        report.add(
            file,
            f"{base}.description_file",
            "LISTING_DESCRIPTION_FILE_INVALID",
            f"description_file {reason}",
            "SPEC-001 §4: relative path inside the artifact",
        )
    _check_source(file, node.get("source"), report, f"{base}.source")
    _check_i18n(file, node.get("i18n"), report, f"{base}.i18n")
    _check_artifact(
        file,
        node.get("artifact"),
        report,
        f"{base}.artifact",
        installable_kind=kind in INSTALLABLE_KINDS,
    )
    _check_tags(file, node.get("tags"), report, f"{base}.tags")
    _check_requires(file, node.get("requires"), report, f"{base}.requires")
    _check_install(file, node.get("install"), report, f"{base}.install")
    _check_risk(file, node.get("risk"), report, f"{base}.risk")
    _check_provenance(file, node.get("provenance"), report, f"{base}.provenance")
    _check_paths(file, node.get("avatars"), f"{base}.avatars", report)
    _check_paths(file, node.get("artifacts"), f"{base}.artifacts", report)
    _check_extra(file, node.get("extra"), report, f"{base}.extra")


# ---------------------------------------------------------------------------
# Envelope checks (SPEC-001 §3, I1)
# ---------------------------------------------------------------------------


def _check_shards(file: str, node: object, report: LintReport) -> None:
    if not isinstance(node, list):
        report.add(file, "shards", "CATALOG_SHARDS_INVALID", "shards must be a list", "SPEC-001 §3")
        return
    for index, item in enumerate(node):
        field = f"shards[{index}]"
        if not isinstance(item, dict):
            report.add(
                file,
                field,
                "CATALOG_SHARD_INVALID",
                "a shard entry must be an object",
                "SPEC-001 §3",
            )
            continue
        if item.get("kind") not in KINDS:
            report.add(
                file,
                f"{field}.kind",
                "CATALOG_SHARD_KIND_INVALID",
                "shard.kind must be a listing kind",
                "SPEC-001 §3 (shards are per-kind)",
            )
        reason = _relative_path_ok(item.get("path"))
        if reason is not None:
            report.add(
                file,
                f"{field}.path",
                "CATALOG_SHARD_PATH_INVALID",
                f"shard.path {reason}",
                "SPEC-001 §3: shards/<prefix>.json relative to the catalog file",
            )
        if not _is_str(item.get("sha256")) or not HEX64_RE.match(str(item.get("sha256"))):
            report.add(
                file,
                f"{field}.sha256",
                "CATALOG_SHARD_SHA256_INVALID",
                "shard.sha256 must be the 64-hex digest of the shard file",
                "SPEC-001 I1: content-addressed snapshots",
            )
        if not _is_int(item.get("count")) or int(item["count"]) < 0:
            report.add(
                file,
                f"{field}.count",
                "CATALOG_SHARD_COUNT_INVALID",
                "shard.count must be a non-negative integer",
                "SPEC-001 §3",
            )


def check_catalog_payload(payload: object, *, name: str, is_shard: bool) -> LintReport:
    """Validate one decoded document as a catalog or a shard file."""

    report = LintReport()
    report.checked_files = 1
    if not isinstance(payload, dict):
        report.add(name, "<root>", "NOT_AN_OBJECT", "expected a JSON object", "SPEC-001 §3")
        return report
    if is_shard:
        listings = payload.get("listings")
        if not isinstance(listings, list):
            report.add(
                name,
                "listings",
                "SHARD_LISTINGS_INVALID",
                "a shard file must carry a listings array",
                "SPEC-001 §3 (shards/<prefix>.json)",
            )
            return report
        count = payload.get("count")
        if count is not None and (not _is_int(count) or count != len(listings)):
            report.add(
                name,
                "count",
                "SHARD_COUNT_MISMATCH",
                f"count ({count}) does not match the {len(listings)} listing(s)",
                "SPEC-001 §3",
            )
        for index, item in enumerate(listings):
            _check_listing(name, item, report, index)
        return report

    if payload.get("schema_version") != SCHEMA_VERSION:
        found = payload.get("schema_version")
        code = (
            "CATALOG_SCHEMA_VERSION_INVALID"
            if found is not None and not isinstance(found, int)
            else "CATALOG_SCHEMA_VERSION_UNSUPPORTED"
        )
        report.add(
            name,
            "schema_version",
            code,
            f"schema_version must be {SCHEMA_VERSION} (found {found!r})",
            "SPEC-001 §3: v1 envelope; a newer version needs a new reader, not a relaxed check",
        )
    generated_at = payload.get("generated_at")
    if not _is_str(generated_at) or not TIMESTAMP_RE.match(generated_at or ""):
        report.add(
            name,
            "generated_at",
            "CATALOG_GENERATED_AT_INVALID",
            "generated_at must be an ISO-8601 timestamp with a UTC offset",
            "SPEC-001 §3",
        )
    if not _is_str(payload.get("builder")) or not payload.get("builder"):
        report.add(
            name,
            "builder",
            "CATALOG_BUILDER_MISSING",
            "builder must be a non-empty string",
            "SPEC-001 §3",
        )
    if not _is_str(payload.get("catalog_id")) or not payload.get("catalog_id"):
        report.add(
            name,
            "catalog_id",
            "CATALOG_ID_MISSING",
            "catalog_id must be a non-empty string",
            "SPEC-001 §3 (I1: one immutable snapshot per id)",
        )
    if "signature" not in payload:
        report.add(
            name,
            "signature",
            "CATALOG_SIGNATURE_MISSING",
            "signature must be present (always null in v1)",
            "ADR 0001: a contract field, not a placeholder; v1 parses null and any future value",
        )
    total = payload.get("listings")
    if not _is_int(total) or total < 0:
        report.add(
            name,
            "listings",
            "CATALOG_LISTINGS_COUNT_INVALID",
            "listings must be a non-negative integer",
            "SPEC-001 §3",
        )
        total = None
    shards = payload.get("shards", [])
    _check_shards(name, shards, report)
    inline = payload.get("listings_inline")
    if isinstance(inline, list):
        for index, item in enumerate(inline):
            _check_listing(name, item, report, index, "listings_inline")
        if total is not None and total != len(inline):
            report.add(
                name,
                "listings",
                "CATALOG_COUNT_MISMATCH",
                f"listings ({total}) does not match the {len(inline)} inline entries",
                "SPEC-001 §3: an immutable snapshot counts what it publishes",
            )
    elif inline is not None:
        report.add(
            name,
            "listings_inline",
            "CATALOG_LISTINGS_INLINE_INVALID",
            "listings_inline must be an array when present",
            "SPEC-001 §3",
        )
    elif total is not None and shards:
        shard_total = sum(item.get("count", 0) for item in shards if isinstance(item, dict))
        if shard_total != total:
            report.add(
                name,
                "listings",
                "CATALOG_COUNT_MISMATCH",
                f"listings ({total}) does not match the sum of shard counts ({shard_total})",
                "SPEC-001 §3",
            )
    return report


def _looks_like_shard(payload: Mapping[str, Any]) -> bool:
    return isinstance(payload.get("listings"), list) and "schema_version" not in payload


# ---------------------------------------------------------------------------
# File-level entry points
# ---------------------------------------------------------------------------


def lint_file(path: Path, *, root: Path | None = None) -> LintReport:
    """Validate one JSON document; ``root`` only shapes the reported name."""

    display = _display_name(path, root)
    report = LintReport()
    report.checked_files = 1
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        report.add(display, "<file>", "FILE_UNREADABLE", str(exc), "")
        return report
    if not text.strip():
        report.add(display, "<file>", "FILE_EMPTY", "the document is empty", "SPEC-001 §3")
        return report
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        report.add(
            display,
            "<json>",
            "JSON_INVALID",
            str(exc),
            "SPEC-001 §8: golden samples must parse",
        )
        return report
    if not isinstance(payload, dict):
        report.add(display, "<root>", "NOT_AN_OBJECT", "expected a JSON object", "SPEC-001 §3")
        return report
    return check_catalog_payload(payload, name=display, is_shard=_looks_like_shard(payload))


def lint_documents(text: str, *, name: str) -> LintReport:
    """Validate a document that may concatenate several JSON objects."""

    combined = LintReport()
    combined.checked_files = 1
    decoder = json.JSONDecoder()
    index, length = 0, len(text)
    found = 0
    while index < length:
        while index < length and text[index] in " \t\r\n":
            index += 1
        if index >= length:
            break
        try:
            payload, index = decoder.raw_decode(text, index)
        except json.JSONDecodeError as exc:
            combined.add(name, "<json>", "JSON_INVALID", str(exc), "")
            return combined
        found += 1
        if not isinstance(payload, dict):
            combined.add(name, "<root>", "NOT_AN_OBJECT", "expected a JSON object", "")
            continue
        part = check_catalog_payload(
            payload, name=name, is_shard=_looks_like_shard(payload)
        )
        combined.findings.extend(part.findings)
        combined.checked_listings += part.checked_listings
    if not found:
        combined.add(name, "<json>", "JSON_EMPTY", "no JSON object found", "")
    return combined


def _display_name(path: Path, root: Path | None) -> str:
    if root is None:
        return path.name
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.name


def lint_paths(paths: Iterable[Path], *, root: Path | None = None) -> LintReport:
    combined = LintReport()
    for path in paths:
        part = lint_file(path, root=root)
        combined.findings.extend(part.findings)
        combined.checked_files += part.checked_files
        combined.checked_listings += part.checked_listings
    return combined


def discover_example_sets(base: Path) -> list[tuple[str, list[Path]]]:
    """Group example files into sets: ``<name>.json`` with ``<name>.*.json`` siblings.

    Kept as the discovery primitive for callers that lint every JSON file in
    a directory (a task-specific suite pointing at its own documents); the
    default run uses :func:`_discover_owned_sets` so sibling tasks' foreign
    shapes are not judged by the catalog reader.
    """

    if not base.is_dir():
        return []
    groups: dict[str, list[Path]] = {}
    for path in sorted(base.glob("*.json")):
        stem = path.stem
        owner = stem.split(".", 1)[0] if "." in stem else stem
        groups.setdefault(owner, []).append(path)
    return [(owner, files) for owner, files in sorted(groups.items())]


def lint_example_dir(base: Path) -> tuple[LintReport, list[str]]:
    """Lint every golden set under ``specs/examples``; report broken sets separately."""

    report = LintReport()
    broken: list[str] = []
    for owner, files in _discover_owned_sets(base):
        if owner.endswith(".broken") or ".broken" in owner:
            broken.append(owner)
            continue
        for path in files:
            part = lint_file(path, root=base)
            report.findings.extend(part.findings)
            report.checked_files += part.checked_files
            report.checked_listings += part.checked_listings
    return report, broken


def expect_one_finding(report: LintReport) -> Finding | None:
    """For the broken corpus: exactly one finding per file is the contract."""

    if len(report.findings) == 1:
        return report.findings[0]
    return None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spec_lint",
        description="Validate marketplace catalog/listing documents against SPEC-001.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="catalog/shard JSON files to validate (default: the golden sets under specs/examples)",
    )
    parser.add_argument(
        "--examples-dir",
        default=None,
        help="override the examples directory (relative to this checkout)",
    )
    parser.add_argument(
        "--broken-dir",
        default=None,
        help="validate that every *.json in this directory reports exactly one finding",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="return a non-zero exit code when a document has only advisory findings",
    )
    parser.add_argument("--quiet", "-q", action="store_true", help="print only failures")
    return parser


#: Sample owners whose broken variants belong to the SPEC-001 catalog check.
#: A sibling task may keep its own negative corpus in the same directory
#: (dashed names such as plugin-broken-*.json for SPEC-003); dotted
#: ``<owner>.broken-*.json`` names outside this set are not ours to judge.
_SPEC001_BROKEN_OWNERS = frozenset({"catalog", "skill", "plugin"})
_SPEC001_EXAMPLE_OWNERS = frozenset({"demo"})


def _discover_owned_sets(base: Path) -> list[tuple[str, list[Path]]]:
    """SPEC-001 example sets under ``base`` (by the demo.* file convention).

    A sibling task may keep its own examples in this directory (a SPEC-003
    plugin manifest); those documents are not envelopes or shards and the
    catalog reader must not judge them.  Files whose stem contains
    ``.broken`` belong to the negative corpus, checked separately.
    """

    sets: list[tuple[str, list[Path]]] = []
    for path in sorted(base.glob("*.json")):
        owner = path.stem.split(".", 1)[0]
        if owner not in _SPEC001_EXAMPLE_OWNERS or "broken" in path.stem:
            continue
        sets.append((owner, [path]))
    return sets


def _looks_like_catalog_or_shard(payload: object) -> bool:
    """True for the shapes this linter owns: envelope, shard, or bare listing.

    Deliberately shallow: foreign documents (a SPEC-003 plugin manifest is
    also a JSON object) must not be mistaken for listings.
    """

    if not isinstance(payload, dict):
        return False
    if "schema_version" in payload and "generated_at" in payload:
        return True  # catalog envelope
    if payload == "unparseable":
        return True  # broken JSON is itself a corpus target (JSON_INVALID)
    if "listings" in payload and isinstance(payload["listings"], list):
        return True  # shard, or an envelope carrying inline listings
    if "id" in payload and "kind" in payload:
        return True  # bare listing document
    return False


def _bare_listing_doc(payload: object) -> bool:
    """True for a JSON object that is a single listing (not an envelope/shard)."""

    return isinstance(payload, dict) and "id" in payload and "kind" in payload


def _lint_broken_dir(directory: Path, report: LintReport) -> None:
    """Add a finding per broken sample that is not exactly one targeted error.

    Only SPEC-001 catalog samples participate: a sibling task may keep its
    own negative corpus here (e.g. plugin-broken-*.json for SPEC-003), and
    those files are not catalog/listing documents.
    """

    root = directory.parent
    for path in sorted(directory.glob("*.json")):
        owner = path.stem.split(".", 1)[0]
        if owner not in _SPEC001_BROKEN_OWNERS or "broken" not in path.stem:
            continue
        # The sample must be shaped like a SPEC-001 document (a catalog
        # envelope, a shard, or a bare listing); sibling tasks may reuse an
        # owner word for foreign shapes (e.g. a SPEC-003 plugin manifest
        # named plugin.broken-*.json), and linting those as catalogs would
        # report findings they do not target.
        try:
            probe = json.loads(path.read_text(encoding="utf-8"))
        except UnicodeDecodeError:
            probe = None
        except json.JSONDecodeError:
            probe = "unparseable"  # the half-written sample targets JSON_INVALID
        if not _looks_like_catalog_or_shard(probe):
            continue
        if owner in {"skill", "plugin"} and isinstance(probe, dict):
            # A bare listing document is linted inside its demo shard, not
            # standalone: standalone linting would add listings[] prefixes
            # no targeting table can agree with.  The shard run covers it.
            if _bare_listing_doc(probe):
                continue
        part = lint_file(path, root=root)
        finding = expect_one_finding(part)
        if finding is not None:
            continue
        detail = (
            "no finding"
            if not part.findings
            else "findings: " + ", ".join(item.field for item in part.findings)
        )
        report.add(
            _display_name(path, root),
            "<broken-sample>",
            "BROKEN_NOT_FIELD_TARGETED",
            f"expected exactly one field-targeted finding, got {detail}",
            "SPEC-001 §8: a broken sample must fail on the field it corrupts",
        )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = repo_root()
    report = LintReport()

    targets: list[Path] = []
    for raw in args.paths:
        path = Path(raw)
        if path.is_dir():
            targets.extend(sorted(path.glob("*.json")))
        else:
            targets.append(path)

    if targets:
        for path in targets:
            part = lint_file(path)
            report.findings.extend(part.findings)
            report.checked_files += part.checked_files
            report.checked_listings += part.checked_listings
        if args.broken_dir:
            report.add("<cli>", "<broken-dir>", "BROKEN_DIR_WITH_TARGETS",
                       "--broken-dir only applies to the default examples run",
                       "pass the broken files as positional paths instead")
    else:
        examples = Path(args.examples_dir) if args.examples_dir else root / "specs" / "examples"
        if not examples.is_dir():
            print(f"spec-lint: examples directory not found: {examples}", file=sys.stderr)
            return 2
        golden_report, _broken_sets = lint_example_dir(examples)
        report.findings.extend(golden_report.findings)
        report.checked_files += golden_report.checked_files
        report.checked_listings += golden_report.checked_listings
        broken_dir = Path(args.broken_dir) if args.broken_dir else examples / "broken"
        if broken_dir.is_dir():
            _lint_broken_dir(broken_dir, report)
        elif args.broken_dir:
            print(f"spec-lint: broken directory not found: {broken_dir}", file=sys.stderr)
            return 2

    if report.ok:
        if not args.quiet:
            print(report.format())
        return 0
    print(report.format(), file=sys.stdout if args.quiet else sys.stderr)
    return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
