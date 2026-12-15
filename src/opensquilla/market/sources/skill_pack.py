"""Local skill-pack (``*.zip``) source for the market (SPEC-002 §2 adapters).

A *skill pack* is a zip archive whose manifest is one ``SKILL.md`` file
carrying the standard skill frontmatter (``name`` / ``description`` plus the
optional ``display_name`` / ``display_name_en`` / ``description_zh`` /
``description_en`` / ``category`` / ``tags`` / ``author`` / ``version``
locale keys used by agency-agents and the hub).  This adapter turns every
such archive under a caller-supplied ``root`` into one ``kind=skill``
listing whose artifact is the **local zip** itself:

* ``ref`` is the archive file name relative to ``root`` (the same shape
  :class:`~.base.LocalSource` uses for expert packages);
* ``sha256`` is the S-A tree digest of the archive's file entries — the
  exact ``path\\0 "file\\0" size(8B big-endian) + bytes`` construction of
  :func:`opensquilla.market.contracts.compute_tree_sha256`, so a pack that
  an installer later unpacks to a directory digests identically;
* ``size`` / ``file_count`` make the digest reproducible without unzipping.

The source is **offline and opt-in**: it performs no network I/O, reads
only under ``root``, and is never registered by
:func:`opensquilla.market.read_surface.configured_sources`.  A broken
archive never aborts discovery — it becomes one diagnostic and the
remaining packs still list (SPEC-002 §2.6 L-BROKEN).
"""

from __future__ import annotations

import hashlib
import re
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from typing import Any

from .. import categories, contracts
from . import local_filters as lf
from .base import (
    Diagnostic,
    DiscoveryResult,
    DraftRecord,
    ListingDraft,
    normalize_id,
)
from .frontmatter import FrontmatterError, parse_markdown_frontmatter

__all__ = ["SkillPackSource", "SKILL_MANIFEST_NAME"]

SKILL_MANIFEST_NAME = "SKILL.md"

# Bounds keep a hostile archive from exhausting memory during discovery.
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_MANIFEST_BYTES = 256 * 1024
MAX_MEMBER_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 128 * 1024 * 1024
MAX_MEMBERS = 4096

_MAX_TAGS = 32


class SkillPackUnavailable(contracts.ContractViolationError):
    """A pack vanished or became unreadable after the catalog was built."""

    def __init__(self, diagnostic: Diagnostic) -> None:
        self.diagnostic = diagnostic
        super().__init__(diagnostic.message)


class _PackRejectedError(Exception):
    """One archive could not produce a trustworthy listing."""

    def __init__(self, code: str, message: str, *, hint: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint


class SkillPackSource:
    """``ListingSource`` over ``<root>/*.zip`` (caller supplies ``root``)."""

    def __init__(self, root: str | Path | None = None) -> None:
        self._root = Path(root) if root is not None else None
        self.id = "skillpack:" + (self._root.name if self._root is not None else "unconfigured")
        self.last_error = ""

    @property
    def root(self) -> Path | None:
        return self._root

    # -- discovery ---------------------------------------------------------

    def discover(self) -> list[ListingDraft]:
        return self.discover_result().drafts

    def discover_result(self) -> DiscoveryResult:
        if self._root is None or not self._root.is_dir():
            message = (
                "skill-pack source needs an explicit existing directory "
                "(offline adapter, no default root; SPEC-002 §4)"
            )
            self.last_error = message
            return DiscoveryResult(
                self.id,
                ok=False,
                audit={"source": self.id, "ok": False, "error": message},
                diagnostics=[
                    Diagnostic(
                        "SOURCE_UNAVAILABLE",
                        message,
                        severity="error",
                        phase="SOURCE",
                        path=self.id,
                    )
                ],
            )
        archives = sorted(
            (
                item
                for item in self._root.glob("*.zip")
                if item.is_file() and not item.is_symlink()
            ),
            key=lambda item: item.name.lower(),
        )
        drafts: list[ListingDraft] = []
        notes: list[Diagnostic] = []
        seen: dict[str, str] = {}
        listed = 0
        for archive in archives:
            try:
                payload = self._payload(archive)
            except _PackRejectedError as exc:
                notes.append(
                    Diagnostic(
                        exc.code,
                        exc.message,
                        severity="warning",
                        phase="SOURCE",
                        path=archive.name,
                        blocking=False,
                        hint=exc.hint,
                    )
                )
                continue
            except (OSError, zipfile.BadZipFile, zlib.error) as exc:
                notes.append(
                    Diagnostic(
                        "SKILL_PACK_UNREADABLE",
                        f"cannot read archive: {exc}",
                        severity="warning",
                        phase="SOURCE",
                        path=archive.name,
                        blocking=False,
                    )
                )
                continue
            listing, _wrong = contracts.Listing.try_from_payload(payload, path=archive.name)
            if listing is None:
                notes.append(
                    Diagnostic(
                        "SKILL_PACK_LISTING_INVALID",
                        "pack metadata does not satisfy SPEC-001 listing rules",
                        severity="warning",
                        phase="SOURCE",
                        path=archive.name,
                        blocking=False,
                    )
                )
                continue
            first = seen.get(listing.id)
            if first is not None:
                notes.append(
                    Diagnostic(
                        "SKILL_PACK_DUPLICATE_ID",
                        f"pack id {listing.id} already listed from {first}; skipped",
                        severity="warning",
                        phase="SOURCE",
                        path=archive.name,
                        blocking=False,
                        details={"id": listing.id, "first": first},
                    )
                )
                continue
            seen[listing.id] = archive.name
            drafts.append(
                ListingDraft(
                    listing=listing,
                    record=DraftRecord(
                        archive.name,
                        len(drafts),
                        lf.RowView(
                            row_id=listing.id,
                            kind=listing.kind.value,
                            name_fields=(listing.name,),
                            category=_category_of(payload),
                            prompt_ref=archive.name,
                            display_id=archive.stem.lower(),
                        ),
                        payload,
                    ),
                )
            )
            listed += 1
        self.last_error = ""
        return DiscoveryResult(
            self.id,
            drafts=drafts,
            audit={
                "source": self.id,
                "ok": True,
                "archives": len(archives),
                "listed": listed,
            },
            diagnostics=notes,
            ok=True,
        )

    # -- one archive -------------------------------------------------------

    def _payload(self, archive: Path) -> dict[str, Any]:
        stat = archive.stat()
        if stat.st_size > MAX_ARCHIVE_BYTES:
            raise _PackRejectedError(
                "SKILL_PACK_TOO_LARGE",
                f"archive is {stat.st_size} bytes; limit is {MAX_ARCHIVE_BYTES}",
            )
        with zipfile.ZipFile(archive) as bundle:
            infos = bundle.infolist()
            if len(infos) > MAX_MEMBERS:
                raise _PackRejectedError(
                    "SKILL_PACK_TOO_LARGE",
                    f"archive has {len(infos)} members; limit is {MAX_MEMBERS}",
                )
            files = [info for info in infos if not info.is_dir()]
            for info in infos:
                _check_member(info)
            digest, file_count = _tree_digest(bundle, files)
            manifest = _select_manifest(files)
            text = _read_manifest(bundle, manifest)
        try:
            meta = parse_markdown_frontmatter(text)
        except FrontmatterError as exc:
            raise _PackRejectedError(
                "SKILL_PACK_FRONTMATTER_INVALID",
                f"SKILL.md frontmatter is invalid: {exc}",
            ) from exc
        if not meta:
            raise _PackRejectedError(
                "SKILL_PACK_FRONTMATTER_MISSING",
                "SKILL.md has no YAML frontmatter block",
            )
        return _build_payload(
            archive,
            meta,
            manifest=str(manifest.filename),
            digest=digest,
            file_count=file_count,
            size=stat.st_size,
        )

    # -- materialize -------------------------------------------------------

    def materialize(self, draft: ListingDraft) -> contracts.Artifact:
        artifact = draft.listing.artifact
        if artifact is None:
            raise ValueError("skill-pack draft has no artifact to materialize")
        if artifact.mode is not contracts.ArtifactMode.BUNDLE or not artifact.ref:
            raise ValueError("skill-pack artifacts are bundle-mode local zip refs")
        if self._root is None:
            raise SkillPackUnavailable(
                Diagnostic(
                    "SOURCE_UNAVAILABLE",
                    "cannot materialize a skill pack without the source root",
                    severity="error",
                    phase="SOURCE",
                    path=self.id,
                )
            )
        target = _resolve_under(self._root, artifact.ref)
        if target is None or not target.is_file():
            raise SkillPackUnavailable(
                Diagnostic(
                    "SOURCE_UNAVAILABLE",
                    f"pack missing at resolve time: {artifact.ref}",
                    severity="error",
                    phase="SOURCE",
                    path=self.id,
                    hint="SPEC-002 §2.6: a post-build deletion must error, never claim 'not found'",
                )
            )
        digest = _file_tree_digest(target)
        return contracts.Artifact(
            mode=contracts.ArtifactMode.BUNDLE,
            ref=artifact.ref,
            sha256=digest,
            size=target.stat().st_size,
        )


# ---------------------------------------------------------------------------
# archive helpers
# ---------------------------------------------------------------------------


def _check_member(info: zipfile.ZipInfo) -> None:
    name = info.filename
    if "\x00" in name:
        raise _PackRejectedError("SKILL_PACK_UNSAFE_MEMBER", "member name contains NUL")
    if info.flag_bits & 0x1:
        raise _PackRejectedError(
            "SKILL_PACK_ENCRYPTED",
            f"member {name!r} is encrypted; encrypted packs cannot be indexed",
        )
    if name.startswith(("/", "\\")) or (len(name) > 1 and name[1] == ":"):
        raise _PackRejectedError("SKILL_PACK_UNSAFE_MEMBER", f"absolute member path {name!r}")
    parts = PurePosixPath(name.replace("\\", "/")).parts
    if any(part == ".." for part in parts):
        raise _PackRejectedError("SKILL_PACK_UNSAFE_MEMBER", f"path traversal member {name!r}")
    mode = info.external_attr >> 16
    if mode & 0o170000 == 0o120000:
        raise _PackRejectedError("SKILL_PACK_UNSAFE_MEMBER", f"symlink member {name!r}")


def _select_manifest(files: list[zipfile.ZipInfo]) -> zipfile.ZipInfo:
    """Pick the shallowest ``SKILL.md``; the filename match is case-insensitive.

    Exports from mixed toolchains spell the manifest ``Skill.md``/``skill.md``;
    the shallowest copy wins so a pack that ships the manifest both at the
    root and inside a wrapper directory still lists once.
    """

    wanted = SKILL_MANIFEST_NAME.casefold()
    candidates = [
        info
        for info in files
        if info.filename.replace("\\", "/").split("/")[-1].casefold() == wanted
    ]
    if not candidates:
        raise _PackRejectedError(
            "SKILL_PACK_MANIFEST_MISSING",
            f"archive contains no {SKILL_MANIFEST_NAME}",
        )
    return min(
        candidates,
        key=lambda info: (
            len(PurePosixPath(info.filename.replace("\\", "/")).parts),
            info.filename,
        ),
    )


def _read_manifest(bundle: zipfile.ZipFile, info: zipfile.ZipInfo) -> str:
    if info.file_size > MAX_MANIFEST_BYTES:
        raise _PackRejectedError(
            "SKILL_PACK_MANIFEST_UNREADABLE",
            f"{SKILL_MANIFEST_NAME} is {info.file_size} bytes; limit is {MAX_MANIFEST_BYTES}",
        )
    try:
        raw = bundle.read(info)
    except (zipfile.BadZipFile, OSError, zlib.error) as exc:
        raise _PackRejectedError(
            "SKILL_PACK_MANIFEST_UNREADABLE", f"cannot extract {SKILL_MANIFEST_NAME}: {exc}"
        ) from exc
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _PackRejectedError(
            "SKILL_PACK_MANIFEST_UNREADABLE",
            f"{SKILL_MANIFEST_NAME} is not valid utf-8: {exc}",
        ) from exc


def _tree_digest(bundle: zipfile.ZipFile, files: list[zipfile.ZipInfo]) -> tuple[str, int]:
    hasher = hashlib.sha256()
    total = 0
    ordered = sorted(files, key=lambda info: info.filename.replace("\\", "/"))
    for info in ordered:
        if info.file_size > MAX_MEMBER_BYTES:
            raise _PackRejectedError(
                "SKILL_PACK_TOO_LARGE",
                f"member {info.filename!r} is {info.file_size} bytes; limit is {MAX_MEMBER_BYTES}",
            )
        try:
            data = bundle.read(info)
        except (zipfile.BadZipFile, OSError, zlib.error) as exc:
            raise _PackRejectedError(
                "SKILL_PACK_UNREADABLE",
                f"cannot extract member {info.filename!r}: {exc}",
            ) from exc
        total += len(data)
        if total > MAX_TOTAL_BYTES:
            raise _PackRejectedError(
                "SKILL_PACK_TOO_LARGE",
                f"unpacked members exceed {MAX_TOTAL_BYTES} bytes",
            )
        relative = info.filename.replace("\\", "/")
        hasher.update(relative.encode("utf-8", "surrogateescape"))
        hasher.update(b"\0file\0")
        hasher.update(len(data).to_bytes(8, "big"))
        hasher.update(data)
    return hasher.hexdigest(), len(ordered)


def _file_tree_digest(archive: Path) -> str:
    """S-A digest of the archive's file entries (materialize-time check)."""

    with zipfile.ZipFile(archive) as bundle:
        files = [info for info in bundle.infolist() if not info.is_dir()]
        digest, _count = _tree_digest(bundle, files)
    return digest


# ---------------------------------------------------------------------------
# listing payload
# ---------------------------------------------------------------------------


def _build_payload(
    archive: Path,
    meta: dict[str, Any],
    *,
    manifest: str,
    digest: str,
    file_count: int,
    size: int,
) -> dict[str, Any]:
    title = _text(meta, "name") or archive.stem
    display_zh = _text(meta, "display_name")
    display_en = _text(meta, "display_name_en")
    summary_zh = _text(meta, "description") or f"Skill pack {title}."
    summary_en = _text(meta, "description_en") or summary_zh
    name = (display_zh or display_en or title)[: contracts.MAX_NAME_LENGTH]
    listing_id = normalize_id("skill", title)
    payload: dict[str, Any] = {
        "id": listing_id,
        "kind": "skill",
        "name": name,
        "summary": summary_zh[: contracts.MAX_I18N_SUMMARY_LENGTH],
        "source": {"adapter": "local", "identifier": "skill-pack"},
        "artifact": {
            "mode": "bundle",
            "ref": archive.name,
            "sha256": digest,
            "size": size,
            "file_count": file_count,
        },
    }
    zh = {"name": name, "summary": summary_zh[: contracts.MAX_I18N_SUMMARY_LENGTH]}
    en = {
        "name": (display_en or title)[: contracts.MAX_NAME_LENGTH],
        "summary": summary_en[: contracts.MAX_I18N_SUMMARY_LENGTH],
    }
    if zh != en:
        payload["i18n"] = {"zh": zh, "en": en}
    extra: dict[str, Any] = {
        "package": archive.name,
        "manifest": manifest,
        "file_count": file_count,
    }
    tags = _tags(meta.get("tags")) or _tags(meta.get("keywords"))
    # The manifest category is free text (division labels, legacy codes,
    # localized names), so it is always written canonical: a recognised value
    # keeps its bucket and a missing one is classified from the manifest's own
    # name/summary/description/tags/subCategories.
    sub_categories = (
        meta.get("sub_categories")
        or meta.get("subCategories")
        or meta.get("sub_categories_zh")
        or []
    )
    extra["category"] = categories.resolve_skill_category(
        category=_category_of_meta(meta),
        name=name,
        summary=summary_zh,
        description=summary_en or summary_zh,
        tags=tags,
        sub_categories=sub_categories if isinstance(sub_categories, list) else [],
    )
    author = _text(meta, "author")
    if author:
        extra["author"] = author
    version = _text(meta, "version")
    if version:
        extra["version"] = version
    if tags:
        extra["tags"] = tags
    payload["extra"] = extra
    return payload


def _category_of(payload: dict[str, Any]) -> str:
    extra = payload.get("extra")
    if isinstance(extra, dict):
        category = extra.get("category")
        if isinstance(category, str):
            return category
    return ""


def _category_of_meta(meta: dict[str, Any]) -> str:
    """Category from the manifest, most specific key first.

    ``category`` is the SPEC-006 spelling; hand-written packs also use a
    ``categories`` list, ``division`` or an ``industry`` label.  A list keeps
    its first usable entry: the market axis is one value, and the category
    normalizer owns aliasing (unknown text still folds to ``91-Other``).
    """

    for key in ("category", "categories", "division", "industry"):
        value = meta.get(key)
        if isinstance(value, list):
            for item in value:
                if isinstance(item, str) and " ".join(item.split()):
                    return " ".join(item.split())
            continue
        if isinstance(value, str):
            text = " ".join(value.split())
            if text:
                return text
    return ""


def _text(meta: dict[str, Any], key: str) -> str:
    value = meta.get(key)
    if isinstance(value, str):
        return " ".join(value.split())
    return ""


def _tags(value: Any) -> list[str]:
    raw: list[Any]
    if isinstance(value, list):
        raw = value
    elif isinstance(value, str):
        raw = re.split(r"[,;，；、\s]+", value)
    else:
        raw = []
    tags: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        tag = item.strip()
        if not tag or len(tag) > contracts.MAX_TAG_LENGTH or tag in tags:
            continue
        tags.append(tag)
        if len(tags) >= _MAX_TAGS:
            break
    return tags


def _resolve_under(root: Path, ref: str) -> Path | None:
    if not ref or ref != Path(ref).name:
        return None
    target = root / ref
    try:
        target.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return None
    return target
