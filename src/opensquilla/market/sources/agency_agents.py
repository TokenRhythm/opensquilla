"""agency-agents style mono-repos → expert/team listings (SPEC-002 §4).

``agency-agents`` repositories are not skill repositories: every markdown
file is one persona (YAML frontmatter with ``name`` / ``description`` /
``color`` / ``emoji`` plus a markdown body), grouped in division
directories.  This adapter reuses :class:`~.base.TapSource` for the pinned
cite-ref plumbing (tree digest, dedupe, ``materialize``) and adds one
injectable *blob* fetcher so the frontmatter can be read without ever
storing the markdown body.

Two granularities are supported, mirroring :class:`~.base.TapSource`:

* ``"repo"`` — the SPEC-002 §4 first-pass shape: one repository-level
  listing (an expert pack).  No file content is fetched at all.
* ``"file"`` — one expert/team listing per markdown manifest; the injected
  ``blob_fetcher`` returns the file text, the adapter keeps metadata fields
  only.  Listings never embed remote body bytes (cite-only contract).

Everything is surface-injected on purpose: no default network transport is
created here, and nothing in this module registers itself with
``configured_sources`` or ``sources.json``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import PurePosixPath
from typing import Any

from opensquilla.market import contracts
from opensquilla.market.contracts import Diagnostic
from opensquilla.market.persona_zh import persona_zh
from opensquilla.market.sources.base import (
    DiscoveryResult,
    DraftRecord,
    ListingDraft,
    TapSource,
    _tree_digest,
    normalize_id,
)
from opensquilla.market.sources.frontmatter import (
    FrontmatterError,
    parse_markdown_frontmatter,
)
from opensquilla.market.sources.local_filters import RowView

__all__ = ["AgencyAgentsSource", "AgencyBlobFetcher"]

AgencyBlobFetcher = Callable[[str, str, str], tuple[str, str]]
"""``(owner_repo, commit, blob_oid) -> (markdown_text, error)``.

An empty error means success; any failure string becomes a per-file
diagnostic and that file is skipped (the rest of the repository still
lists).  The shipped phase-A surfaces inject nothing here.
"""

_SKIPPED_MANIFESTS = frozenset(
    {
        "readme.md",
        "license.md",
        "licence.md",
        "changelog.md",
        "changes.md",
        "contributing.md",
        "code_of_conduct.md",
        "security.md",
        "privacy.md",
        "support.md",
        "authors.md",
        "notice.md",
        "roadmap.md",
        "governance.md",
        "maintainers.md",
    }
)
#: Directories that hold repository documentation, not persona manifests.
#: Their markdown is skipped quietly: a README or a workflow example is not
#: a broken agent, so reporting it as a manifest diagnostic would be noise.
_DOCUMENTATION_DIRECTORIES = frozenset(
    {".github", ".gitlab", ".git", "docs", "doc", "examples", "example", "templates"}
)
#: Root-level documentation stems (``README``, ``SECURITY`` …).
_DOCUMENTATION_STEMS = frozenset(
    {
        "readme",
        "license",
        "licence",
        "changelog",
        "changes",
        "contributing",
        "code_of_conduct",
        "code-of-conduct",
        "security",
        "privacy",
        "support",
        "authors",
        "notice",
        "roadmap",
        "governance",
        "maintainers",
        "faq",
        "installation",
        "install",
        "usage",
        "quickstart",
        "pull_request_template",
        "issue_template",
        "handoff-templates",
        "agent-activation-prompts",
        "executive-brief",
        "nexus-strategy",
    }
)
#: Documentation series named by a prefix rather than a fixed stem
#: (``playbooks/phase-0-discovery.md``, ``runbooks/scenario-…``).  A persona
#: division is never filtered by directory name alone, so a ``strategy/``
#: division still lists its personas.
_DOCUMENTATION_NAME_RE = re.compile(r"^(?:phase-\d|scenario-)")
#: Multi-word documentation stems that stay documentation in a subdirectory
#: (``strategy/coordination/handoff-templates.md``); a one-word stem such as
#: ``support`` is only a doc at the repository root, where personas do not live.
_DOCUMENTATION_ANY_STEMS = frozenset(
    {
        "handoff-templates",
        "agent-activation-prompts",
        "executive-brief",
        "nexus-strategy",
        "quickstart",
    }
)
_TEAM_KINDS = frozenset({"team", "teams"})
_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


class AgencyAgentsSource(TapSource):
    """Cite-only discoverer for agency-agents style expert mono-repos.

    ``granularity="repo"`` (default) is the SPEC-002 §4 first pass and reads
    no file contents.  ``granularity="file"`` additionally needs
    ``blob_fetcher``; it maps every ``*.md`` manifest to one
    ``kind=expert|team`` listing whose cite ref is
    ``owner/repo@commit:path``.
    """

    #: Markdown extensions considered persona manifests.
    suffixes = (".md", ".markdown")

    def __init__(
        self,
        owner_repo: str,
        *,
        commit: str,
        fetcher,
        blob_fetcher=None,
        granularity: str = "repo",
    ) -> None:
        if granularity not in {"file", "repo"}:
            raise ValueError(f"granularity must be 'file' or 'repo': {granularity!r}")
        super().__init__(
            owner_repo,
            commit=commit,
            fetcher=fetcher,
            granularity=granularity,
        )
        if blob_fetcher is not None and not callable(blob_fetcher):
            raise TypeError("blob_fetcher must be callable")
        self._blob_fetcher = blob_fetcher
        self.id = f"agency:{self.owner}/{self.repo}"
        self.last_error = ""

    # -- discovery ---------------------------------------------------------

    def discover_result(self) -> DiscoveryResult:
        entries, error = self._fetcher(f"{self.owner}/{self.repo}", self.commit)
        if error:
            self.last_error = error
            note = Diagnostic(
                "SOURCE_UNAVAILABLE",
                f"agency tree fetch failed: {error}",
                severity="error",
                phase="SOURCE",
                path=self.id,
                hint="SPEC-002 §4: a failed tap discover reports partial, never empty-with-success",
            )
            return DiscoveryResult(
                self.id, [], {"error": error}, [note], ok=False, partial=True
            )

        markdown = sorted(
            (
                (str(path), str(blob))
                for path, blob in entries
                if _is_markdown_manifest(str(path))
            ),
            key=lambda item: item[0],
        )
        manifests = [
            (path, blob)
            for path, blob in markdown
            if not _is_documentation_manifest(path)
        ]
        audit: dict[str, Any] = {
            "files": len(markdown),
            "documentation": len(markdown) - len(manifests),
            "commit": self.commit,
            "granularity": self.granularity,
        }
        if not manifests:
            return DiscoveryResult(self.id, [], audit, [], ok=True)

        if self.granularity == "repo":
            draft = self._agency_repo_listing(manifests)
            audit["listed"] = 1
            audit["skipped"] = 0
            return DiscoveryResult(self.id, [draft], audit, [], ok=True)

        drafts: list[ListingDraft] = []
        notes: list[Diagnostic] = []
        listed = 0
        seen: set[str] = set()
        for index, (path, blob) in enumerate(manifests):
            if self._blob_fetcher is None:
                notes.append(
                    Diagnostic(
                        "SOURCE_UNAVAILABLE",
                        "file granularity requires an injected blob fetcher",
                        severity="error",
                        phase="SOURCE",
                        path=self.id,
                        blocking=False,
                    )
                )
                break
            text, blob_error = self._blob_fetcher(
                f"{self.owner}/{self.repo}", self.commit, blob
            )
            if blob_error:
                notes.append(
                    Diagnostic(
                        "AGENCY_MANIFEST_UNREADABLE",
                        f"cannot read agency manifest: {blob_error}",
                        severity="warning",
                        phase="manifest",
                        path=path,
                        hint=_blob_hint(blob_error),
                        blocking=False,
                    )
                )
                continue
            file_draft = self._agency_file_listing(index, path, blob, text or "")
            if file_draft is None:
                notes.append(
                    Diagnostic(
                        "AGENCY_FRONTMATTER_INVALID",
                        "agency manifest has no usable YAML frontmatter",
                        severity="warning",
                        phase="manifest",
                        path=path,
                        blocking=False,
                    )
                )
                continue
            if file_draft.listing.id in seen:
                notes.append(
                    Diagnostic(
                        "AGENCY_DUPLICATE_ID",
                        "duplicate agency listing id; keeping the first manifest",
                        severity="warning",
                        phase="manifest",
                        path=path,
                        blocking=False,
                    )
                )
                continue
            seen.add(file_draft.listing.id)
            drafts.append(file_draft)
            listed += 1

        audit["listed"] = listed
        audit["skipped"] = len(manifests) - listed
        audit["divisions"] = len({_division(path) for path, _blob in manifests} - {""})
        if self._blob_fetcher is None:
            audit["error"] = "blob fetcher missing"
            return DiscoveryResult(
                self.id, drafts, audit, notes, ok=False, partial=True
            )
        # Every manifest failing its content fetch is unusable in this mode;
        # a few warnings are normal and stay ok=True.
        ok = listed > 0 or not manifests
        return DiscoveryResult(
            self.id, drafts, audit, notes, ok=ok, partial=not ok and bool(manifests)
        )

    # -- mapping -----------------------------------------------------------

    def _agency_repo_listing(self, manifests: list[tuple[str, str]]) -> ListingDraft:
        listing_id = normalize_id("expert", self.repo)
        divisions = sorted({_division(path) for path, _blob in manifests} - {""})
        ref_root = divisions[0] if divisions else "."
        payload: dict[str, Any] = {
            "id": listing_id,
            "kind": "expert",
            "name": self.repo[: contracts.MAX_NAME_LENGTH],
            "summary": (
                f"Repository-level expert pack from {self.owner}/{self.repo} "
                f"({len(manifests)} agent manifests, {len(divisions)} divisions)."
            )[: contracts.MAX_I18N_SUMMARY_LENGTH],
            "source": self._source_payload(),
            "artifact": {
                "mode": "cite",
                "ref": self._cite_ref(ref_root),
                # Tree-of-blobs digest: stable derivation from the pinned
                # object ids, never a fabricated content hash.
                "sha256": _tree_digest([blob for _path, blob in manifests]),
            },
            "extra": {
                "manifest_count": len(manifests),
                "divisions": divisions,
            },
        }
        listing, _notes = contracts.Listing.try_from_payload(payload)
        assert listing is not None, payload
        return ListingDraft(listing=listing)

    def _agency_file_listing(
        self, index: int, path: str, blob_sha: str, markdown: str
    ) -> ListingDraft | None:
        try:
            meta = parse_markdown_frontmatter(markdown)
        except FrontmatterError:
            return None
        if not meta:
            return None
        name = _text(meta.get("name")) or PurePosixPath(path).stem
        if not name:
            return None
        stem = PurePosixPath(path).stem
        division = _division(path)
        kind = _kind_of(meta, path)
        members = _members(meta.get("members"))
        summary = _text(meta.get("description")) or _text(meta.get("summary"))
        if not summary:
            summary = f"{name} — {division or 'agency'} agent from {self.owner}/{self.repo}."
        payload: dict[str, Any] = {
            "id": normalize_id(kind, stem),
            "kind": kind,
            "name": name[: contracts.MAX_NAME_LENGTH],
            "summary": _collapse(summary)[: contracts.MAX_I18N_SUMMARY_LENGTH],
            "source": self._source_payload(),
            "artifact": {
                "mode": "cite",
                "ref": self._cite_ref(path),
                "sha256": _tree_digest([blob_sha]),
                "git_blob_oid": blob_sha,
            },
        }
        tags = _tags(meta.get("tags"), division)
        if tags:
            payload["tags"] = tags
        extra: dict[str, Any] = {"adapter": "agency-agents"}
        if division:
            extra["division"] = division
        category = _first_text(meta, "category", "categories", "division", "industry") or division
        if category:
            extra["category"] = category[:64]
        color = _text(meta.get("color"))
        if color:
            extra["color"] = color[:64]
        emoji = _text(meta.get("emoji"))
        if emoji:
            extra["emoji"] = emoji[:16]
        if members:
            extra["members"] = members
            extra["member_count"] = len(members)
        payload["extra"] = extra
        # Data-level i18n (ADR 0005): the curated zh table is keyed by the
        # listing id, so an untranslated persona simply keeps the upstream
        # English name/summary via ``Listing.localized`` fallback.
        zh_i18n = persona_zh(payload["id"])
        if zh_i18n:
            payload["i18n"] = zh_i18n
        listing, _notes = contracts.Listing.try_from_payload(payload)
        if listing is None:
            return None
        view = RowView(
            row_id=listing.id,
            kind=kind,
            name_fields=(name,),
            category=category[:64],
            display_id=stem,
        )
        return ListingDraft(
            listing=listing,
            record=DraftRecord(path, index, view, payload),
        )

    def _source_payload(self) -> dict[str, Any]:
        return {
            "adapter": "tap",
            "identifier": f"{self.owner}/{self.repo}",
            "homepage": f"https://github.com/{self.owner}/{self.repo}",
        }

    def _cite_ref(self, path: str) -> str:
        return f"{self.owner}/{self.repo}@{self.commit}:{path}"


# ---------------------------------------------------------------------------
# mapping helpers
# ---------------------------------------------------------------------------


def _is_markdown_manifest(path: str) -> bool:
    """True for a markdown file that could carry frontmatter metadata."""

    pure = PurePosixPath(path)
    if pure.suffix.lower() not in AgencyAgentsSource.suffixes:
        return False
    return not pure.name.startswith(".")


def _is_documentation_manifest(path: str) -> bool:
    """True when the markdown is repository documentation, not a persona.

    Documentation trees (``.github/``, ``docs/``, ``examples/``, ``strategy/``
    playbooks …) and the usual root files (README, SECURITY, CONTRIBUTING)
    legitimately have no persona frontmatter; skipping them quietly keeps the
    audit honest without turning every README into a warning.  A manifest in
    a division directory that fails to parse is still a diagnostic.
    """

    pure = PurePosixPath(path)
    parts = pure.parts
    if not parts:
        return True
    if parts[0].lower() in _DOCUMENTATION_DIRECTORIES:
        return True
    lowered = pure.name.lower()
    if lowered in _SKIPPED_MANIFESTS:
        return True
    stem = pure.stem.lower()
    if _DOCUMENTATION_NAME_RE.match(stem) or stem in _DOCUMENTATION_ANY_STEMS:
        return True
    if len(parts) == 1:
        # Root docs localise/version their name (``README.zh-CN``,
        # ``CONTRIBUTING_zh-CN``); the stem's first segment is the doc kind.
        if re.split(r"[._-]", stem)[0] in _DOCUMENTATION_STEMS:
            return True
    return False


def _blob_hint(error: str) -> str:
    """Explain the common blob-read failures instead of echoing the code."""

    lowered = error.lower()
    if "403" in lowered or "429" in lowered or "rate limit" in lowered:
        return (
            "GitHub refused the blob read (HTTP 403/429 rate limit). The rest "
            "of the repository still lists; retry later, pin a smaller commit, "
            "or inject an authenticated transport."
        )
    if "404" in lowered or "not found" in lowered:
        return (
            "The pinned commit does not contain this blob; check the tree/blob "
            "pair or re-pin the commit."
        )
    if "timeout" in lowered or "timed out" in lowered:
        return "The blob read timed out; the repository listing is partial."
    return "The blob read failed; this manifest is skipped, the rest still lists."


def _first_text(meta: dict[str, Any], *keys: str) -> str:
    """First non-empty text among ``keys``; a list yields its first string."""

    for key in keys:
        value = meta.get(key)
        if isinstance(value, list):
            for item in value:
                if isinstance(item, str) and _collapse(item):
                    return _collapse(item)
            continue
        if isinstance(value, str) and _collapse(value):
            return _collapse(value)
    return ""


def _division(path: str) -> str:
    parts = PurePosixPath(path).parts
    if len(parts) < 2:
        return ""
    division = parts[0].strip()
    if division.startswith("."):
        return ""
    return _collapse(division)[:64]


def _kind_of(meta: dict[str, Any], path: str) -> str:
    declared = _text(meta.get("kind")).lower()
    if declared in _TEAM_KINDS:
        return "team"
    if _members(meta.get("members")):
        return "team"
    parts = {part.lower() for part in PurePosixPath(path).parts[:-1]}
    if parts & {"team", "teams"}:
        return "team"
    return "expert"


def _members(value: Any) -> list[str]:
    if isinstance(value, list):
        out = [item.strip() for item in value if isinstance(item, str) and item.strip()]
        return out[:32]
    text = _text(value)
    if not text:
        return []
    return [part.strip() for part in text.split(",") if part.strip()][:32]


def _tags(value: Any, division: str) -> list[str]:
    raw: list[str] = []
    if isinstance(value, list):
        raw = [item for item in value if isinstance(item, str)]
    elif isinstance(value, str):
        raw = value.split(",")
    tags: list[str] = []
    if division and _TAG_RE.match(division.lower()):
        tags.append(division.lower())
    for item in raw:
        tag = _collapse(item).lower()
        if tag and _TAG_RE.match(tag) and tag not in tags:
            tags.append(tag)
        if len(tags) >= contracts.MAX_TAG_COUNT:
            break
    return tags[: contracts.MAX_TAG_COUNT]


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _collapse(text: str) -> str:
    return " ".join(text.split())
