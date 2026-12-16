"""Source adapters (SPEC-002): ``bundled`` / ``tap`` / ``local``, one interface.

Every adapter implements the SPEC-001 §6 / SPEC-002 §2 protocol::

    class ListingSource(Protocol):
        id: str
        def discover(self) -> list[ListingDraft]: ...
        def materialize(self, draft) -> Artifact: ...

* :class:`BundledSource` reads in-repo ``SKILL.md`` manifests (metadata
  only; the tree digest is computed on demand in ``materialize``).
* :class:`TapSource` is cite-only: it enumerates a repository tree through an
  injectable fetcher and stores ``owner/repo@commit:path`` refs.  A cite
  listing never carries remote bytes (SPEC-002 §1 hard constraint), and a
  transport failure yields a ``partial`` report instead of a fake-empty
  catalog (SPEC-001 I5 diagnostics: ``phase=SOURCE`` / ``SOURCE_UNAVAILABLE``).
* :class:`LocalSource` scans a user-passed corpus root (ADR 0004: explicit
  ``--source`` only, never a default) and applies the §2.6 hard filters —
  every call, not once at build time.

PR neutrality (ADR 0004): zero brand names, zero corpus paths, zero
fork-specific identifiers in this package.  The local mapper is header-driven:
unknown CSV columns survive as ``extra.unknown_columns`` (loss-aware).
"""

from __future__ import annotations

import atexit
import csv
import hashlib
import io
import json
import re
import shutil
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from opensquilla.market import categories, contracts
from opensquilla.market.contracts import (
    Artifact,
    ArtifactMode,
    Diagnostic,
    ListingKind,
)
from opensquilla.market.sources import local_filters as lf
from opensquilla.market.sources.bundled_i18n import bundled_skill_i18n

__all__ = [
    "BundledSource",
    "CLEAN_REPLICAS_FILENAME",
    "CLEAN_REPLICA_DIR",
    "DiscoveryResult",
    "DraftRecord",
    "ListingDraft",
    "LocalSource",
    "TapSource",
    "TapTreeFetcher",
    "MAX_TEAM_TITLE_LENGTH",
    "MAX_TEAM_TITLE_LENGTH_EN",
    "TEAM_TITLES_FILENAME",
    "build_catalog",
    "build_catalog_payload",
    "clean_replica_bodies",
    "clean_replica_body",
    "clean_replica_file",
    "clean_replica_overrides",
    "count_line",
    "discover_all",
    "materialize_cite_ref",
    "normalize_id",
    "source_root_from_config",
    "team_title_overrides",
]

BUILDER = "opensquilla-market-build/0.2.0"

#: Absolute-spelling prefixes stripped from corpus path columns before they
#: become relative artifact refs (the audit corpus writes absolute-looking
#: ``/plugins/...`` paths; SPEC-002 §3 maps promptFile to a *relative* ref).
_ABS_ROOT_RE = re.compile(r"^(?:[A-Za-z]:)?/{1,2}")

#: Repo-authored team titles live beside this module (``{id: {zh, en}}``).
#: A team card must name the *profession* ("光模块产业链信号监控专家团") while
#: the corpus keeps the creator's persona name ("相信光么"): the corpus fills
#: both profession columns from one value, so 39 of 46 team professions simply
#: repeat the display name.  Curation stays in the repo — the corpus is never
#: rewritten, and only ``i18n.*.profession`` is overlaid, so name/summary keep
#: travelling verbatim (SPEC-002 §3).
TEAM_TITLES_FILENAME = "team_titles.json"

#: One-line card-title ceilings for a curated override.  A longer entry is
#: dropped instead of truncated: a bad row must degrade to the corpus
#: profession, never to a chopped title.  ``zh`` is the tight one.
MAX_TEAM_TITLE_LENGTH = 20
MAX_TEAM_TITLE_LENGTH_EN = 80
_TEAM_TITLE_LENGTHS = {"zh": MAX_TEAM_TITLE_LENGTH, "en": MAX_TEAM_TITLE_LENGTH_EN}
_team_title_cache: dict[str, dict[str, str]] | None = None

#: Repo-authored clean replica for a corpus row whose identity was a brand or a
#: persona name.  ``entries`` is ``{id: {name, summary, profession, prompt,
#: members}}``: the builder swaps these onto the same id at index level.  The
#: prompt ref (``clean_replicas/<name>.md``, SPEC-002 §3) is a logical key into
#: the same container's top-level ``bodies`` map, not a loose file beside this
#: module: one json travels in the wheel where unwhitelisted markdown would be
#: rejected by the release guard.  The corpus is never edited, so a refresh
#: stays a straight copy and the audit keeps one row per id;
#: ``extra.provenance.replica`` records where the row came from.
CLEAN_REPLICAS_FILENAME = "clean_replicas.json"
CLEAN_REPLICA_DIR = "clean_replicas"
_clean_replica_cache: dict[str, dict[str, Any]] | None = None
_clean_replica_body_cache: dict[str, str] | None = None
_clean_replica_files: dict[str, Path] | None = None
_clean_replica_spool: Path | None = None


# ---------------------------------------------------------------------------
# Drafts
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DraftRecord:
    """One discovered row, before mapping into a listing.

    ``payload`` is the mapping-table product (dict → listing payload).  The
    parallel ``view`` is what the §2.6 filters inspect; keeping the two apart
    means a filter never has to re-parse a half-built listing.
    """

    source_file: str
    row: int
    view: lf.RowView
    payload: dict[str, Any]


@dataclass(frozen=True)
class ListingDraft:
    """SPEC-002 §2 ``discover()`` item: a listing + the record it came from."""

    listing: contracts.Listing
    record: DraftRecord | None = None


@dataclass(frozen=True)
class DiscoveryResult:
    """Adapter output with its audit trail.

    ``diagnostics`` carries every per-row problem found during discovery
    (broken refs, unreadable rows); an adapter that could not reach its
    source at all returns ``ok=False`` with a SOURCE_UNAVAILABLE diagnostic
    rather than pretending the source is empty (SPEC-002 §2.6 L-BROKEN).
    """

    source_id: str
    drafts: list[ListingDraft] = field(default_factory=list)
    audit: dict[str, Any] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    ok: bool = True
    partial: bool = False


# ---------------------------------------------------------------------------
# id normalization
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# curated team titles (a team card names the function, not the persona)
# ---------------------------------------------------------------------------


def _clean_team_title(value: object, limit: int) -> str:
    """Collapse a curated title to one line, or "" when it breaks the cap."""

    if not isinstance(value, str):
        return ""
    flat = " ".join(value.split())
    return flat if flat and len(flat) <= limit else ""


def _normalize_team_title_table(raw: object) -> dict[str, dict[str, str]]:
    """Validate the curated table: it is data, never a build gate.

    Malformed rows (non-mapping entry, non-string title, over-long title,
    unknown locale) are dropped row-locally, so one bad line cannot cost the
    whole override set.
    """

    if not isinstance(raw, Mapping):
        return {}
    table: dict[str, dict[str, str]] = {}
    for listing_id, titles in raw.items():
        if not isinstance(listing_id, str) or not isinstance(titles, Mapping):
            continue
        clean = {
            locale: text
            for locale, limit in _TEAM_TITLE_LENGTHS.items()
            if (text := _clean_team_title(titles.get(locale), limit))
        }
        if clean:
            table[listing_id.strip().lower()] = clean
    return table


def team_title_overrides() -> dict[str, dict[str, str]]:
    """The curated ``{listing id: {zh, en}}`` table, loaded once per process.

    Fail-open: a missing or unreadable file yields no overrides and team cards
    keep the corpus profession — an index build must not fail over a packaging
    slip.
    """

    global _team_title_cache
    cached = _team_title_cache
    if cached is None:
        try:
            raw = json.loads(
                Path(__file__).with_name(TEAM_TITLES_FILENAME).read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            raw = {}
        cached = _normalize_team_title_table(raw)
        _team_title_cache = cached
    return cached


def _apply_team_title(
    kind: ListingKind,
    listing_id: str,
    i18n: dict[str, dict[str, str]],
    titles: Mapping[str, Mapping[str, str]],
) -> None:
    """Overlay a curated title onto a TEAM listing's ``i18n.*.profession``.

    Teams only: no other kind is ever retitled, even if the table happened to
    hold a matching key.  A curated row REPLACES the corpus profession (the
    corpus often repeats the persona name there); without a row nothing is
    written and the corpus value keeps travelling.
    """

    if kind != ListingKind.TEAM:
        return
    curated = titles.get(listing_id.strip().lower())
    if not curated:
        return
    for locale, title in curated.items():
        i18n.setdefault(locale, {})["profession"] = title


def clean_replica_root() -> Path:
    """Location whose name prefixes replica refs (SPEC-002 §3).

    Bodies now travel in ``clean_replicas.json``; nothing is read from this
    directory, and it is absent from a built checkout.
    """

    return Path(__file__).with_name(CLEAN_REPLICA_DIR)


def _clean_replica_text(value: object) -> str:
    return " ".join(str(value or "").split())


def _clean_replica_pair(value: object) -> dict[str, str]:
    if not isinstance(value, Mapping):
        return {}
    pairs = {
        locale: _clean_replica_text(value.get(locale))
        for locale in ("zh", "en")
        if _clean_replica_text(value.get(locale))
    }
    return pairs


def _clean_replica_prompt(value: object) -> str:
    """A replica ref must stay inside the package directory (SPEC-002 §3)."""

    prompt = _clean_replica_text(value)
    if not prompt or not prompt.startswith(f"{CLEAN_REPLICA_DIR}/"):
        return ""
    if ".." in PurePosixPath(prompt).parts:
        return ""
    return prompt


def _normalize_clean_replica_table(raw: object) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, Mapping):
        return {}
    entries = raw.get("entries")
    if not isinstance(entries, Mapping):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, value in entries.items():
        if not isinstance(key, str) or not isinstance(value, Mapping):
            continue
        prompt = _clean_replica_prompt(value.get("prompt"))
        if not prompt:
            continue
        entry: dict[str, Any] = {"prompt": prompt}
        kind = _clean_replica_text(value.get("kind"))
        if kind:
            entry["kind"] = kind
        for field_name in ("name", "summary", "profession"):
            pairs = _clean_replica_pair(value.get(field_name))
            if pairs:
                entry[field_name] = pairs
        members_raw = value.get("members")
        roster: dict[str, dict[str, str]] = {}
        if isinstance(members_raw, Mapping):
            for ref, member in members_raw.items():
                if not isinstance(ref, str) or not isinstance(member, Mapping):
                    continue
                clean = {
                    "name": _clean_replica_text(member.get("name")),
                    "profession": _clean_replica_text(member.get("profession")),
                    "prompt": _clean_replica_prompt(member.get("prompt")),
                    "ref": _clean_replica_text(member.get("ref")),
                }
                clean = {name: text for name, text in clean.items() if text}
                if clean.get("prompt"):
                    roster[_clean_replica_text(ref)] = clean
        if roster:
            entry["members"] = roster
        out[key.strip().lower()] = entry
    return out


def _read_clean_replicas_raw() -> Mapping[str, Any]:
    """Decode the replica container once; a missing or broken file is ``{}``."""

    try:
        raw = json.loads(
            Path(__file__).with_name(CLEAN_REPLICAS_FILENAME).read_text(
                encoding="utf-8"
            )
        )
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, Mapping) else {}


def _normalize_clean_replica_bodies(raw: object) -> dict[str, str]:
    """The container's ``bodies`` map: ``{clean_replicas/... ref: markdown}``.

    Fail-open: a missing table, a missing ``bodies`` key or a malformed row
    drops the body instead of failing an index build.
    """

    if not isinstance(raw, Mapping):
        return {}
    bodies = raw.get("bodies")
    if not isinstance(bodies, Mapping):
        return {}
    out: dict[str, str] = {}
    for ref, text in bodies.items():
        if not isinstance(ref, str) or not isinstance(text, str) or not text:
            continue
        prompt = _clean_replica_prompt(ref)
        if prompt:
            out[prompt] = text
    return out


def clean_replica_overrides() -> dict[str, dict[str, Any]]:
    """Curated replicas, loaded once.  A broken table degrades to ``{}``."""

    global _clean_replica_cache
    if _clean_replica_cache is None:
        _clean_replica_cache = _normalize_clean_replica_table(_read_clean_replicas_raw())
    return _clean_replica_cache


def clean_replica_bodies() -> dict[str, str]:
    """Replica prompt bodies, loaded once.  A missing key degrades to ``{}``."""

    global _clean_replica_body_cache
    if _clean_replica_body_cache is None:
        _clean_replica_body_cache = _normalize_clean_replica_bodies(
            _read_clean_replicas_raw()
        )
    return _clean_replica_body_cache


def clean_replica_body(ref: str) -> str | None:
    """Markdown body for one ``clean_replicas/...`` ref, or ``None``."""

    prompt = _clean_replica_prompt(ref)
    if not prompt:
        return None
    return clean_replica_bodies().get(prompt)


def _clean_replica_spool_dir() -> Path:
    global _clean_replica_spool
    if _clean_replica_spool is None:
        spool = tempfile.mkdtemp(prefix="opensquilla-clean-replicas-")
        atexit.register(shutil.rmtree, spool, ignore_errors=True)
        _clean_replica_spool = Path(spool)
    return _clean_replica_spool


def clean_replica_file(ref: str) -> Path | None:
    """Materialize one container body as a file for the path-based installer.

    The body is written byte-for-byte (UTF-8) into a per-process temp
    directory, so ``sha256(file)`` equals the index-time digest computed over
    ``body.encode("utf-8")``.  ``None`` when the ref has no body or the spool
    cannot be written.
    """

    global _clean_replica_files
    prompt = _clean_replica_prompt(ref)
    if not prompt:
        return None
    body = clean_replica_bodies().get(prompt)
    if body is None:
        return None
    if _clean_replica_files is None:
        _clean_replica_files = {}
    cached = _clean_replica_files.get(prompt)
    if cached is not None and cached.is_file():
        return cached
    try:
        spool = _clean_replica_spool_dir()
        target = spool / PurePosixPath(prompt).name
        if target.parent != spool:
            return None
        target.write_bytes(body.encode("utf-8"))
    except OSError:
        return None
    _clean_replica_files[prompt] = target
    return target


def _apply_clean_replica(listing_id: str, payload: dict[str, Any]) -> None:
    """Overlay a curated replica onto a flagged row, in place.

    Same id and kind: only the display identity, the prompt ref and the
    roster's member labels move.  Fields a card cannot help showing but that
    the replica does not own (avatar file name, plugin id, quick prompts,
    author credit) are dropped rather than half-replaced.
    """

    entry = clean_replica_overrides().get(listing_id.strip().lower())
    if not entry:
        return
    prompt = str(entry["prompt"])
    names = entry.get("name") or {}
    payload["name"] = names.get("en") or names.get("zh") or payload.get("name", listing_id)
    summaries = entry.get("summary") or {}
    summary = summaries.get("en") or summaries.get("zh")
    if summary:
        payload["summary"] = summary
    i18n = payload.setdefault("i18n", {})
    for field_name in ("name", "summary", "profession"):
        for locale, text in (entry.get(field_name) or {}).items():
            i18n.setdefault(locale, {})[field_name] = text
    payload["description_file"] = prompt
    payload["prompt_ref"] = prompt
    payload.pop("artifact", None)
    payload.pop("avatars", None)
    payload.pop("tags", None)
    payload.setdefault("provenance", {})["maintained_by"] = "community replica"
    extra = payload.setdefault("extra", {})
    for stale in ("plugin", "quick_prompts", "default_init_prompt"):
        extra.pop(stale, None)
    roster = entry.get("members") or {}
    members = extra.get("members")
    if roster and isinstance(members, list):
        for member in members:
            if not isinstance(member, dict):
                continue
            clean = roster.get(_clean_replica_text(member.get("ref")))
            if not clean:
                continue
            if clean.get("name"):
                member["name"] = clean["name"]
            if clean.get("profession"):
                member["profession"] = clean["profession"]
            if clean.get("ref"):
                member["ref"] = clean["ref"]
            member["prompt_file"] = clean["prompt"]
            member.pop("avatar", None)
    previous = extra.get("provenance")
    extra["provenance"] = {
        **(previous if isinstance(previous, Mapping) else {}),
        "replica": {"of": listing_id, "curated": CLEAN_REPLICAS_FILENAME},
    }


def normalize_id(kind: str, raw_id: str) -> str:
    """Corpus display id → SPEC-001 §4 listing id (lowercase, I2-legal).

    ``^[a-z0-9][a-z0-9._-]{0,127}$`` — every other character folds to ``-``,
    runs collapse, and the kind namespace prefix (``expert:`` / ``team:``)
    becomes ``expert.`` so two rows sharing a name across kinds never
    collide (SPEC-007 §4: id space is shared between team and agent rows).
    """

    stem = str(raw_id).strip().lower()
    stem = re.sub(r"[^a-z0-9._-]+", "-", stem)
    stem = re.sub(r"-{2,}", "-", stem).strip("-.")
    if not stem:
        stem = "unnamed"
    prefix = str(kind).strip().lower() or "item"
    prefix = re.sub(r"[^a-z0-9._-]+", "-", prefix).strip("-.") or "item"
    candidate = f"{prefix}.{stem}"
    if not candidate[0].isalnum():
        candidate = "item-" + candidate
    return candidate[:128]


# ---------------------------------------------------------------------------
# bundled
# ---------------------------------------------------------------------------


_FRONTMATTER_RE = re.compile(r"^---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|\Z)", re.DOTALL)
_FM_FIELD_RE = re.compile(r"^(name|description|category):\s*(.*)$")


def _frontmatter_scalar(text: str) -> str:
    value = text.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def parse_skill_frontmatter_minimal(markdown: str) -> dict[str, str]:
    """Read only ``name``/``description``/``category`` from a SKILL.md frontmatter block.

    Deliberately tiny and stdlib-only: the market layer must not import the
    hub loader (ADR 0007 / SPEC-002 §1 metadata-only rule).  Quoted scalars
    are unquoted; everything else (including folded values spanning lines)
    keeps its first line, which is all the indexer needs for name/summary and
    the category facet.  ``category`` is the market's index-time category code
    (SPEC-006 §1 addendum): the skill tree declares it once, here, and the
    builder carries it into ``extra.category``.
    """

    match = _FRONTMATTER_RE.match(markdown)
    out: dict[str, str] = {}
    if not match:
        return out
    for line in match.group(1).splitlines():
        fm = _FM_FIELD_RE.match(line)
        if fm and fm.group(1) not in out:
            out[fm.group(1)] = _frontmatter_scalar(fm.group(2))
    return out


class BundledSource:
    """In-repo ``skills/bundled`` discoverer (SPEC-002 §1 row 3).

    Reads SKILL.md metadata only during ``discover``; ``materialize``
    computes the S-A tree digest of the skill directory on demand, so a
    catalog build never pays for trees it does not publish.
    """

    def __init__(self, root: Path | None = None, *, identifier: str = "opensquilla") -> None:
        self._root = Path(root) if root is not None else _default_bundled_root()
        self._identifier = identifier
        self.id = "bundled"

    @property
    def root(self) -> Path:
        return self._root

    def discover(self) -> list[ListingDraft]:
        return self.discover_result().drafts

    def discover_result(self, *, diagnostics: bool = True) -> DiscoveryResult:
        drafts: list[ListingDraft] = []
        notes: list[Diagnostic] = []
        if not self._root.is_dir():
            note = Diagnostic(
                "SOURCE_UNAVAILABLE",
                f"bundled skill root not found: {self._root.name}",
                severity="error",
                phase="SOURCE",
                path=self._root.as_posix(),
                hint="SPEC-002 §1: bundled discover reads SKILL.md manifests",
            )
            if diagnostics:
                notes.append(note)
            return DiscoveryResult(self.id, [], {}, notes, ok=False)
        seen: dict[str, contracts.Listing] = {}
        for skill_dir in sorted(path for path in self._root.iterdir() if path.is_dir()):
            skill_md = skill_dir / "SKILL.md"
            if not skill_md.is_file():
                continue
            try:
                text = skill_md.read_text(encoding="utf-8-sig", errors="replace")
            except OSError as error:  # unreadable metadata: report, keep going
                if diagnostics:
                    notes.append(
                        Diagnostic(
                            "SOURCE_UNAVAILABLE",
                            f"cannot read {skill_dir.name}/SKILL.md: {error}",
                            severity="warning",
                            phase="SOURCE",
                            path=skill_dir.name,
                            blocking=False,
                        )
                    )
                continue
            meta = parse_skill_frontmatter_minimal(text)
            name = meta.get("name") or skill_dir.name
            listing_id = normalize_id("skill", skill_dir.name)
            rel = skill_md.relative_to(self._root).as_posix()
            payload: dict[str, Any] = {
                "id": listing_id,
                "kind": "skill",
                "name": name[: contracts.MAX_NAME_LENGTH],
                "summary": (meta.get("description") or f"Bundled skill {name}.")[
                    : contracts.MAX_I18N_SUMMARY_LENGTH
                ],
                "source": {
                    "adapter": "bundled",
                    "identifier": f"{self._identifier}/{skill_dir.name}",
                },
                "description_file": rel,
                "artifact": {"mode": "bundle", "ref": rel, "sha256": _file_sha256(skill_md)},
                "license": "Apache-2.0",
            }
            # SPEC-002 §1 / ADR 0005: merge the self-translated zh summary
            # overlay so bundled skills localize in the GUI (name stays slug).
            overlay = bundled_skill_i18n(skill_dir.name)
            if overlay:
                payload["i18n"] = overlay
            # SPEC-006 §1 addendum: a bundled skill declares its market
            # category in the manifest frontmatter; carry it as the index-time
            # ``extra.category`` code so the skill kind feeds the same facet as
            # the expert/team corpora (no client-side code table).
            category = _frontmatter_scalar(meta.get("category") or "")
            if category:
                payload["extra"] = {"category": category}
            record = DraftRecord(
                "SKILL.md",
                0,
                lf.RowView(row_id=listing_id, kind="skill", display_id=skill_dir.name),
                payload,
            )
            listing, _ = contracts.Listing.try_from_payload(payload)
            if listing is None or listing.id in seen:
                continue
            seen[listing.id] = listing
            drafts.append(ListingDraft(listing=listing, record=record))
        return DiscoveryResult(self.id, drafts, {}, notes)

    def materialize(self, draft: ListingDraft) -> Artifact:
        name = PurePosixPath(draft.listing.source.identifier).parts[-1]
        skill_dir = self._root / name
        digest = contracts.compute_tree_sha256(skill_dir) if skill_dir.is_dir() else ""
        return Artifact(mode=ArtifactMode.BUNDLE, ref=f"bundled:{name}", sha256=digest)


def _default_bundled_root() -> Path:
    return Path(__file__).resolve().parents[2] / "skills" / "bundled"


# ---------------------------------------------------------------------------
# tap (cite-only)
# ---------------------------------------------------------------------------

#: A tree fetcher returns ``(entries, error)`` for one pinned tap revision.
#: ``entries`` are ``(path, object_id)``; ``error`` is a short machine string
#: (``unauthorized`` / ``unreachable`` / ``rate-limited`` / …).  Tests and
#: the surfaces layer inject their own; nothing here touches the network.
TapTreeFetcher = Callable[[str, str], tuple[Sequence[tuple[str, str]], str]]


@dataclass(frozen=True)
class _TapFile:
    path: str
    blob_sha: str


class TapSource:
    """GitHub repository tap, cite-only (SPEC-002 §1 + §4).

    ``discover`` lists the repository tree at one pinned commit and keeps
    only the *paths and object ids* -- never file contents (the transport
    injectable is tree-level by contract).  Each SKILL.md/plugin.json
    becomes a cite listing ``owner/repo@commit:path`` (I4); a transport
    failure produces ``ok=False, partial=True`` with a SOURCE-phase
    diagnostic so the builder can emit a partial catalog explicitly.

    agency-agents style mono-repos: SPEC-002 §4 says the first pass
    registers the *repository-level* listing only (one expert-pack entry),
    not one per file.  Pass ``granularity="repo"`` for that; the default
    ``"file"`` builds one cite listing per manifest file.
    """

    def __init__(
        self,
        owner_repo: str,
        *,
        commit: str,
        fetcher: TapTreeFetcher,
        granularity: str = "file",
    ) -> None:
        owner, _, repo = owner_repo.partition("/")
        if not owner or not repo:
            raise ValueError(f"tap id must be owner/repo: {owner_repo!r}")
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise ValueError(f"tap commit must be a 40-hex sha: {commit!r}")
        self.owner = owner
        self.repo = repo
        self.commit = commit
        self.granularity = granularity
        self._fetcher = fetcher
        self.id = f"tap:{owner}/{repo}"
        self.last_error = ""

    def discover(self) -> list[ListingDraft]:
        return self.discover_result().drafts

    def discover_result(self) -> DiscoveryResult:
        entries, error = self._fetcher(f"{self.owner}/{self.repo}", self.commit)
        if error:
            self.last_error = error
            note = Diagnostic(
                "SOURCE_UNAVAILABLE",
                f"tap {self.owner}/{self.repo} tree fetch failed: {error}",
                severity="error",
                phase="SOURCE",
                path=self.id,
                hint="SPEC-002 §4: a failed tap discover reports partial, never empty-with-success",
            )
            return DiscoveryResult(self.id, [], {"error": error}, [note], ok=False, partial=True)
        files = [
            _TapFile(path, blob)
            for path, blob in entries
            if PurePosixPath(path).name in {"SKILL.md", "plugin.json"}
        ]
        drafts: list[ListingDraft] = []
        if not files:
            # An empty pinned tree is a fact, not a failure; the surfaces
            # layer reports zero entries from the audit (files=0).
            audit = {"files": 0, "commit": self.commit, "granularity": self.granularity}
            return DiscoveryResult(self.id, [], audit, [], ok=True)
        if self.granularity == "repo":
            drafts.append(self._repo_listing(files))
        else:
            seen_tap: set[str] = set()
            for index, item in enumerate(sorted(files, key=lambda entry: entry.path)):
                draft = self._file_listing(index, item)
                if draft.listing.id in seen_tap:
                    continue
                seen_tap.add(draft.listing.id)
                drafts.append(draft)
        audit = {"files": len(files), "commit": self.commit, "granularity": self.granularity}
        return DiscoveryResult(self.id, drafts, audit, [], ok=True)

    def _cite_ref(self, path: str) -> str:
        return f"{self.owner}/{self.repo}@{self.commit}:{path}"

    def _file_listing(self, index: int, item: _TapFile) -> ListingDraft:
        stem = PurePosixPath(item.path).parent.name or self.repo
        listing_id = normalize_id("skill", stem)
        summary = (
            f"Cited skill manifest {item.path} from {self.owner}/{self.repo} "
            "(discovered by file name; fetch the pinned ref for the manifest)."
        )[: contracts.MAX_I18N_SUMMARY_LENGTH]
        payload: dict[str, Any] = {
            "id": listing_id,
            "kind": "skill",
            "name": stem[: contracts.MAX_NAME_LENGTH],
            "summary": summary,
            "source": {
                "adapter": "tap",
                "identifier": f"{self.owner}/{self.repo}",
                "homepage": f"https://github.com/{self.owner}/{self.repo}",
            },
            "artifact": {
                "mode": "cite",
                "ref": self._cite_ref(item.path),
                # SPEC-001 §4 requires an installable cite listing to carry a
                # 64-hex artifact.sha256. Discovery reads metadata APIs only,
                # never blob contents (SPEC-002 §2.3), so the digest is the
                # tree digest over the single cited blob id (S-A of a
                # tree-of-one) — a stable, verifiable derivation, not a
                # fabricated content hash. The raw git blob id rides on the
                # I3 box for resolve-time verification.
                "sha256": _tree_digest([item.blob_sha]),
                "git_blob_oid": item.blob_sha,
            },
            # A tap row has no manifest text at discovery time, so its category
            # is classified from the cited file's own directory/name; the read
            # surface re-classifies as a defence for older catalogs.
            "extra": {
                "category": categories.resolve_skill_category(
                    name=stem, summary=summary, description=item.path
                )
            },
        }
        listing, notes = contracts.Listing.try_from_payload(payload)
        assert listing is not None, (payload, [note.code for note in notes])
        record = DraftRecord(
            item.path,
            index,
            lf.RowView(row_id=listing_id, kind="skill", display_id=stem),
            payload,
        )
        return ListingDraft(listing=listing, record=record)

    def _repo_listing(self, files: list[_TapFile]) -> ListingDraft:
        listing_id = normalize_id("skill", self.repo)
        first_dir = ""
        for item in files:
            parts = PurePosixPath(item.path).parts
            if len(parts) > 1:
                first_dir = parts[0]
                break
        ref_root = first_dir or self.repo
        payload: dict[str, Any] = {
            "id": listing_id,
            "kind": "skill",
            "name": self.repo[: contracts.MAX_NAME_LENGTH],
            "summary": (
                f"Repository-level pack from {self.owner}/{self.repo} "
                f"({len(files)} manifests)."
            ),
            "source": {
                "adapter": "tap",
                "identifier": f"{self.owner}/{self.repo}",
                "homepage": f"https://github.com/{self.owner}/{self.repo}",
            },
            "artifact": {
                "mode": "cite",
                "ref": self._cite_ref(ref_root),
                # tree-of-blobs digest (S-A over the cited file set); the
                # install path re-checks per-file blob ids from the API.
                "sha256": _tree_digest([item.blob_sha for item in files]),
            },
            "extra": {
                "manifest_count": len(files),
                "category": categories.resolve_skill_category(
                    name=self.repo,
                    summary=f"Repository-level pack from {self.owner}/{self.repo}",
                ),
            },
        }
        listing, _ = contracts.Listing.try_from_payload(payload)
        assert listing is not None, payload
        return ListingDraft(listing=listing)

    def materialize(self, draft: ListingDraft) -> Artifact:
        """SPEC-001 §6: a cite adapter materializes to a ref, never to disk."""

        artifact = draft.listing.artifact
        if artifact is None or artifact.mode is not ArtifactMode.CITE:
            raise ValueError("tap drafts must carry a cite artifact")
        return Artifact(mode=ArtifactMode.CITE, ref=artifact.ref, sha256=artifact.sha256)


def _tree_digest(sorted_hexes: Iterable[str]) -> str:
    hasher = hashlib.sha256()
    for item in sorted(hexes for hexes in sorted_hexes if re.fullmatch(r"[0-9a-f]{40}", hexes)):
        hasher.update(item.encode("ascii"))
        hasher.update(b"\n")
    return hasher.hexdigest()


def materialize_cite_ref(ref: str) -> tuple[str, str, str]:
    """Parse a pinned cite ref → ``(owner, repo, commit)`` (I4 shape check)."""

    match = contracts.CITE_REF_RE.match(ref)
    if not match:
        raise ValueError(f"cite ref is not pinned (SPEC-001 I4): {ref!r}")
    head, _, path = ref.partition(":")
    repo_part, _, commit = head.partition("@")
    owner, _, repo = repo_part.partition("/")
    return owner, repo, commit


# ---------------------------------------------------------------------------
# local
# ---------------------------------------------------------------------------

#: CSV columns the SPEC-002 §3 mapping table knows how to route.  Anything
#: else in a header survives as ``extra.unknown_columns`` — the mapper never
#: silently drops a column (loss-aware, I3).
KNOWN_COLUMNS = frozenset(
    {
        "source",
        "id",
        "experttype",
        "plugin",
        "displayname_zh",
        "displayname_en",
        "profession_zh",
        "profession_en",
        "category",
        "desc_zh",
        "desc_en",
        "author_zh",
        "author_en",
        "visibility",
        "isopc",
        "createdat",
        "updatedat",
        "promptfile",
        "avatar",
        "tags_zh",
        "tags_en",
        "quickprompts_zh",
        "defaultinitprompt_zh",
        "membercount",
        "members",
        "version",
        "lastupdated",
        "description",
        "scenes",
    }
)

#: Cell multi-value separator: `` || `` (tags, quick prompts) or `` ;; ``
#: (team member records).  Single pipes stay *inside* a value (member
#: fields), so the split is on doubled pipes only.
_SPLIT_RE = re.compile(r"\|\||;;")

#: A member cell must carry at least one word character.  The corpus writes
#: ``[] ||||`` / ``||||`` for "no members"; counting those placeholder cells as
#: members would map every solo agent to ``team`` (SPEC-002 §3 row mapping).
_MEMBER_TEXT_RE = re.compile(r"\w", re.UNICODE)


def _split_field(value: str) -> list[str]:
    text = (value or "").strip()
    if not text:
        return []
    parts = [part.strip() for part in _SPLIT_RE.split(text)]
    return [part for part in parts if part]


def _i18n_pair(
    zh: str, en: str, *, field_name: str, cut: int
) -> tuple[str, dict[str, dict[str, str]]]:
    table: dict[str, dict[str, str]] = {}
    base = (en or zh).strip()[:cut]
    if zh.strip():
        table["zh"] = {field_name: zh.strip()[:cut]}
    if en.strip():
        table["en"] = {field_name: en.strip()[:cut]}
    return base, table


def _listing_safe_payload(payload: dict[str, Any]) -> tuple[dict[str, Any], DraftRecord | None]:
    """Strip the adapter's side-channel keys into a parseable listing payload.

    map_row_to_listing rides a DraftRecord on ``_record``, the L-DUPE key on
    ``prompt_ref``, the merged ledger chain on ``source_ledgers`` and the
    alias marker on ``alias_of``/``_alias_dropped``; none are SPEC-001 §4
    fields (a bare scalar at top level is even rejected as a typo), so they
    are removed *before* Listing.parse — the ledger chain and alias land in
    their I3 boxes instead (``source.extra``, ``extra.alias``).
    """

    safe = dict(payload)
    record = safe.pop("_record", None)
    safe.pop("prompt_ref", None)
    safe.pop("display_id", None)
    safe.pop("_alias_dropped", None)
    ledgers = safe.pop("source_ledgers", None)
    if isinstance(ledgers, list) and ledgers:
        source_obj = safe.get("source")
        if isinstance(source_obj, dict):
            source_extra = source_obj.setdefault("extra", {})
            source_extra["ledgers"] = sorted({str(part) for part in ledgers if str(part)})
    alias_of = safe.pop("alias_of", None)
    if alias_of:
        extras = safe.setdefault("extra", {})
        alias = extras.setdefault("alias", [])
        if isinstance(alias_of, str) and alias_of and alias_of not in alias:
            alias.append(alias_of)
    return safe, record if isinstance(record, DraftRecord) else None


def _pending_bundle_digest(payload: dict[str, Any], diagnostics: Sequence[Any]) -> bool:
    """SPEC-008 §9.2: a local bundle row whose only parse failure is the missing
    artifact digest.  Local rows intentionally carry no digest until index-build
    stamping (``map_row_to_listing`` drops the empty-sha artifact), so the
    transient I2 ``LISTING_ARTIFACT_MISSING`` must not drop the draft before the
    stamp loop supplies the real sha256.
    """

    if not payload.get("description_file") or payload.get("artifact") is not None:
        return False
    return {getattr(d, "code", "") for d in diagnostics} == {"LISTING_ARTIFACT_MISSING"}


def _parse_listing_payload(
    payload: dict[str, Any],
) -> tuple[contracts.Listing | None, DraftRecord | None]:
    safe, record = _listing_safe_payload(payload)
    listing, diagnostics = contracts.Listing.try_from_payload(safe)
    if listing is None and _pending_bundle_digest(safe, diagnostics):
        # Parse with a transient well-formed bundle artifact so the draft
        # survives, then null it: the stamp loop keys on ``artifact is None or
        # not artifact.sha256`` and fills the real digest (a placeholder sha
        # would otherwise short-circuit stamping).
        probe = dict(safe)
        probe["artifact"] = {
            "mode": "bundle",
            "ref": str(safe.get("description_file", "")),
            "sha256": "0" * 64,
        }
        candidate, _probe_diags = contracts.Listing.try_from_payload(probe)
        if candidate is not None:
            listing = replace(candidate, artifact=None)
    return listing, record


def _split_tags(value: str) -> list[str]:
    out = []
    for tag in _split_field(value):
        if tag:
            out.append(tag[: contracts.MAX_TAG_LENGTH])
    return out[: contracts.MAX_TAG_COUNT]


def _kind_of(expert_type: str, has_members: bool) -> tuple[ListingKind, str]:
    lowered = (expert_type or "").strip().lower()
    if has_members or lowered == "team":
        return ListingKind.TEAM, ""
    if lowered in {"skill", "skill-pack", "skillpack"}:
        return ListingKind.SKILL, ""
    if lowered in {"agent", "expert", "plugin", ""}:
        return ListingKind.EXPERT, ""
    return ListingKind.EXPERT, lowered


def _members_of(raw: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for chunk in _split_field(raw):
        if not _MEMBER_TEXT_RE.search(chunk):
            # Placeholder cell such as "[]" — the row declares no member.
            continue
        member: dict[str, Any] = {}
        head = chunk.split("|", 1)[0]  # marker form: "wf_root[lead] 组长1"
        if head.startswith("["):  # malformed; keep raw
            member["raw"] = chunk
            out.append(member)
            continue
        if "[" in head and "]" in head:
            # ref before the marker, role inside it, display name after.
            name_part, _, rest = head.partition("[")
            role_part, _, tail = rest.partition("]")
            member["ref"] = name_part.strip()
            member["role"] = role_part.strip()
            if tail.strip():
                member["name"] = tail.strip()
        else:
            member["ref"] = head.strip()
        bits = [bit.strip() for bit in chunk.split("|")[1:]]
        if bits and "name" not in member:
            member["name"] = bits[0]
        if len(bits) > 1:
            member["profession"] = bits[1]
        for bit in bits[2:]:
            if bit.startswith("/"):
                member.setdefault("prompt_file", bit)
            elif bit.endswith(".png") or bit.endswith(".jpg"):
                member.setdefault("avatar", bit)
        out.append(member)
    return out


def _relativize(path_value: str) -> str:
    text = (path_value or "").strip()
    if not text:
        return lf.EMPTY_PROMPT_REF
    text = _ABS_ROOT_RE.sub("", text.replace("\\", "/"))
    return text or lf.EMPTY_PROMPT_REF


class LocalSource:
    """External-corpus directory scanner + mapper + hard filters (SPEC-002 §3).

    Root handling per ADR 0004: the caller *always* passes a root (or a
    pre-read record list).  There is no default path and nothing is scanned
    when no root is supplied.

    ``records`` lets a caller (a test or a surface) hand in already-read
    rows -- dicts keyed by the header names -- which keeps the CSV reader and
    the mapping/filter logic independently testable.
    """

    def __init__(
        self,
        root: Path | None = None,
        *,
        brand_lexicon: lf.BrandLexicon | None = None,
        brand_lexicon_path: Path | None = None,
        records: Sequence[Mapping[str, Any]] | None = None,
        exclude_ids: Sequence[str] | None = None,
    ) -> None:
        if brand_lexicon is None and brand_lexicon_path is not None:
            brand_lexicon = lf.load_brand_lexicon(brand_lexicon_path)
        if brand_lexicon is None and root is not None:
            # A corpus ships its lexicon beside the data (SPEC-002 §2.6: the
            # rule is data, not an adapter constant); explicit args win.
            default_lexicon = Path(root) / "audit" / "brand-lexicon.json"
            if default_lexicon.is_file():
                brand_lexicon = lf.load_brand_lexicon(default_lexicon)
        self._root = Path(root) if root is not None else None
        self._lexicon = brand_lexicon
        self._records = list(records) if records is not None else None
        #: L-CURATED (SPEC-007 §8): listing ids the user's local source config
        #: excludes at build time.  Exact, case-sensitive ordinal match against
        #: the normalized listing.id; empty/missing ⇒ no-op.
        self._exclude_ids = frozenset(str(item) for item in (exclude_ids or ()))
        self.id = f"local:{self._root.name}" if self._root is not None else "local:records"
        self.last_audit: dict[str, Any] = {}
        #: featuredScenes.csv drafts, kept out of the row pipeline (see
        #: _read_rows); the surfaces layer reads them off the source.
        self.scene_rows: list[DraftRecord] = []

    # -- discovery -----------------------------------------------------------

    def discover(self) -> list[ListingDraft]:
        return self.discover_result().drafts

    def discover_result(self) -> DiscoveryResult:
        if self._root is None and self._records is None:
            note = Diagnostic(
                "SOURCE_UNAVAILABLE",
                "local source requires an explicit root "
                "(ADR 0004: --source <path> or a registered entry)",
                severity="error",
                phase="SOURCE",
                path=self.id,
                hint="never defaults to a hidden directory; pass --source",
            )
            return DiscoveryResult(self.id, [], {}, [note], ok=False)
        if self._root is not None and not self._root.is_dir():
            note = Diagnostic(
                "SOURCE_UNAVAILABLE",
                f"local source root not found: {self.id}",
                severity="error",
                phase="SOURCE",
                path=self.id,
                hint=(
                    "SPEC-002 §2.6 L-BROKEN: a parse-time failure is reported, "
                    "not disguised as 'no entries'"
                ),
            )
            return DiscoveryResult(self.id, [], {}, [note], ok=False)

        raw_rows = self._records if self._records is not None else self._read_rows()
        drafts, audit = self._map_and_filter(raw_rows)
        self.last_audit = audit
        return DiscoveryResult(self.id, drafts, audit, [], ok=True)

    def _read_rows(self) -> list[DraftRecord]:
        assert self._root is not None
        rows: list[DraftRecord] = []
        for path in sorted(self._root.rglob("*.csv")):
            if path.name == "featuredScenes.csv":
                # The scene surface is curated *references* to listings
                # (SPEC-002 §3): it annotates the catalog, it is not a row
                # source.  LocalSource keeps it aside for the surfaces layer.
                self.scene_rows = read_csv_manifest(path, relative_to=self._root)
                continue
            rows.extend(read_csv_manifest(path, relative_to=self._root))
        return rows

    # -- mapping + filters ----------------------------------------------------

    def _iter_records(self) -> list[DraftRecord]:
        """The source's rows as DraftRecords (coercing plain mappings).

        build_catalog pulls rows through this so several local roots feed ONE
        filter/merge pipeline; discovery errors (missing root) surface later
        via an empty row stream plus the adapter's own audit, never as a
        crash.
        """

        rows: Sequence[Any]
        if self._records is not None:
            rows = list(self._records)
        elif self._root is not None and self._root.is_dir():
            rows = self._read_rows()
        else:
            rows = []
        return [row if isinstance(row, DraftRecord) else coerce_record(row) for row in rows]

    def _map_and_filter(
        self, raw_rows: Sequence[Any]
    ) -> tuple[list[ListingDraft], dict[str, Any]]:
        records: list[DraftRecord] = [
            row if isinstance(row, DraftRecord) else coerce_record(row) for row in raw_rows
        ]

        # L-BRAND + L-BROKEN on the *rows*, before any listing exists.
        outcome = lf.apply_row_filters(
            [(record.view, record) for record in records],
            self._lexicon,
            root=self._root,
        )

        # Map survivors to listing payloads.
        mapped: list[dict[str, Any]] = []
        for view, record in outcome.kept:
            assert isinstance(record, DraftRecord)
            payload = map_row_to_listing(record, mention=view.row_id in outcome.brand_mention_ids)
            # L-DUPE identity key (SPEC-002 §2.6: (id, promptFile)) plus the
            # raw corpus id; map_row_to_listing owns all side-channel keys so
            # the standalone mapper API (and its tests) exercise the same
            # shape the pipeline dedupes on.
            mapped.append(payload)

        # L-DUPE clause 1+3: exact (id, promptFile) identity.
        kept, dropped_id = lf.dedupe_records(mapped, merge_fn=lf.merge_into)

        # L-DUPE exact identity (SPEC-002 §2.6 / SPEC-007 §4): same id + same
        # promptFile folds the ledger twins and records provenance.  Only when
        # rows survive the brand/broken filters — an empty list merges nothing.
        kept, dropped_ref = dedupe_same_id_ref(kept) if kept else (kept, 0)

        # Cross-id near-duplicate merge (SPEC-007 §4 alias rule).
        kept, alias_merged = merge_alias_pairs(kept)

        # L-DUPE clause 4 (SPEC-007 §7): display-name clusters, after 1–3
        # so earlier drops never cluster (and never double-count).
        kept, displayname_merged = merge_displayname_pairs(kept, root=self._root)

        # L-CURATED (SPEC-007 §8): pipeline-last exclusion by the user's
        # source-configured listing ids.  Runs on the clause-4 survivors, so
        # rows earlier rules already dropped never reach here (no double
        # count).  ``kept`` stays the pre-curated survivor list for the dedupe
        # audit below — a cluster whose survivor is curated away still keeps
        # its merge provenance; curation is a separate rule with its own tally.
        curated_entries: list[dict[str, Any]] = []
        kept_for_drafts = kept
        if self._exclude_ids:
            kept_for_drafts = []
            for payload in kept:
                listing_id = str(payload.get("id", ""))
                if listing_id in self._exclude_ids:
                    source_obj = payload.get("source")
                    identifier = (
                        str(source_obj.get("identifier", ""))
                        if isinstance(source_obj, dict)
                        else str(source_obj or "")
                    )
                    curated_entries.append(
                        {"id": listing_id, "reason": "curated", "source": identifier}
                    )
                else:
                    kept_for_drafts.append(payload)

        drafts: list[ListingDraft] = []
        for payload in kept_for_drafts:
            listing, record = _parse_listing_payload(payload)
            if listing is None:
                continue
            drafts.append(ListingDraft(listing=listing, record=record))

        dedupe_entries = collect_dedupe_entries(
            mapped, kept, dropped_id + dropped_ref + alias_merged + displayname_merged
        )
        audit = lf.build_exclusion_report(
            outcome.excluded,
            builder=BUILDER,
            source_id=self.id,
            dedupe_pairs=dedupe_entries,
            extra_sections={
                "mention": mention_entries(outcome.brand_mention_ids, outcome.kept),
                "curated": curated_entries,
            },
            row_id_of=None,
        )
        audit["counts"]["kept"] = len(drafts)
        audit["kept_ids"] = [draft.listing.id for draft in drafts]
        audit["before_ids"] = [str(payload.get("id", "")) for payload in mapped]
        return drafts, audit

    def _audit_listing_id(self, exclusion: lf.Exclusion) -> str:
        """The listing id an excluded row *would* have carried.

        Audit and catalog must live in one id space (SPEC-007 §6 tests match
        excluded ids against catalog ids).  The view already carries the
        normalized listing id; the corpus id rides on display_id.
        """

        return exclusion.row_id if "." in exclusion.row_id else normalize_id(
            exclusion.kind or "expert", exclusion.row_id
        )

    # -- materialize -----------------------------------------------------------

    def materialize(self, draft: ListingDraft) -> Artifact:
        artifact = draft.listing.artifact
        if artifact is None:
            raise ValueError("local draft has no artifact to materialize")
        if artifact.mode is not ArtifactMode.BUNDLE or not artifact.ref:
            raise ValueError("local artifacts are bundle-mode local refs")
        if self._root is None:
            note = Diagnostic(
                "SOURCE_UNAVAILABLE",
                "cannot materialize a local artifact without the source root",
                severity="error",
                phase="SOURCE",
                path=self.id,
            )
            raise _SourceUnavailable(note)
        target = _resolve_under(self._root, artifact.ref)
        if target is None or not target.is_file():
            note = Diagnostic(
                "SOURCE_UNAVAILABLE",
                f"prompt file missing at resolve time: {artifact.ref}",
                severity="error",
                phase="SOURCE",
                path=self.id,
                hint="SPEC-002 §2.6: a post-build deletion must error, never claim 'not found'",
            )
            raise _SourceUnavailable(note)
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        return Artifact(
            mode=ArtifactMode.BUNDLE,
            ref=artifact.ref,
            sha256=digest,
            size=target.stat().st_size,
        )


class _SourceUnavailable(contracts.ContractViolationError):
    def __init__(self, diagnostic: Diagnostic) -> None:
        self.diagnostic = diagnostic
        super().__init__(diagnostic.message)


def _resolve_under(root: Path, ref: str) -> Path | None:
    candidate = root
    for part in PurePosixPath(ref.replace("\\", "/")).parts:
        if part == "..":
            return None
        candidate = candidate / part
    return candidate


def coerce_record(row: Mapping[str, Any]) -> DraftRecord:
    """Wrap a plain dict row (from a fixture/test) into a DraftRecord.

    The row keys must be the header spellings; ``source_file``/``row`` give
    the deterministic L-DUPE ordering.
    """

    view = row.get("_view")  # type: ignore[arg-type]
    if isinstance(view, lf.RowView):
        return DraftRecord(
            source_file=str(row.get("source_file", "")),
            row=int(row.get("row", 0)),
            view=view,
            payload={key: value for key, value in row.items() if key != "_view"},
        )
    return _row_from_mapping(dict(row), str(row.get("source_file", "")), int(row.get("row", 0)))


def _safe_relative_ref(value: object) -> str:
    """Return a SPEC-001 §4-legal relative path, or "" when it is not one.

    A corpus value may arrive absolute (``/plugins/...``) or traversal-y
    after relativization; description_file must be a clean relative POSIX
    path, so an illegal spelling is dropped from that field (the row-level
    audit still records the raw promptFile under L-BROKEN).
    """

    text = str(value or "")
    if not text or text == lf.EMPTY_PROMPT_REF:
        return ""
    try:
        return contracts.normalize_relative_posix_path(text).as_posix()
    except ValueError:
        return ""


def _row_from_mapping(fields: dict[str, str], source_file: str, row_number: int) -> DraftRecord:
    payload: dict[str, Any] = {str(key): value for key, value in fields.items()}
    payload.setdefault("source_file", source_file)
    payload.setdefault("row", row_number)
    # §3 headers are camelCase (promptFile, displayName_zh, …); every reader
    # path funnels through here, so lookups match case-insensitively while
    # the original keys stay visible for the unknown-column report.
    lowered = {str(key).lower(): value for key, value in payload.items()}

    def get(name: str, default: str = "") -> str:
        return str(payload.get(name, lowered.get(name.lower(), default)) or "")

    kind, _ = _kind_of(get("expertType"), bool(_members_of(get("members"))))
    listing_id = normalize_id(kind.value, get("id"))
    body = "\n".join(
        part
        for part in (
            get("desc_zh"), get("desc_en"), get("defaultInitPrompt_zh"),
            get("quickPrompts_zh"), get("members"),
        )
        if part
    )
    view = lf.RowView(
        row_id=listing_id,
        kind=kind.value,
        name_fields=_name_fields(payload),
        category=get("category"),
        prompt_ref=_relativize(get("promptFile")),
        members=_member_views(payload),
        body_text=body,
        display_id=get("id"),
    )
    return DraftRecord(source_file=source_file, row=row_number, view=view, payload=payload)


def _row_get(payload: Mapping[str, Any], name: str, default: Any = "") -> str:
    """Read a §3 column regardless of header case.

    The corpus exports camelCase (promptFile, displayName_zh); a fixture or
    a hand-written manifest may use any spelling, so every mapping-stage
    read goes through this lookup (original keys stay intact for the
    unknown-column report).  The §3 presence checks (visibility, isOPC)
    keep using the exact camelCase header spellings.
    """

    if name in payload:
        return str(payload[name] if payload[name] is not None else default)
    lowered = {str(key).lower(): value for key, value in payload.items()}
    value = lowered.get(name.lower())
    return str(value if value is not None else default)


def _name_fields(payload: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(
        _row_get(payload, key)
        for key in (
            "displayName_zh",
            "displayName_en",
            "profession_zh",
            "profession_en",
            "plugin",
        )
    )


def _member_views(payload: Mapping[str, Any]) -> tuple[tuple[str, tuple[str, ...]], ...]:
    out = []
    for member in _members_of(_row_get(payload, "members")):
        names = tuple(str(value) for key in ("ref", "name", "profession", "raw")
                      if (value := member.get(key)) not in (None, ""))
        out.append((str(member.get("ref", "")), names))
    return tuple(out)


def map_row_to_listing(record: DraftRecord, *, mention: bool = False) -> dict[str, Any]:
    """SPEC-002 §3 mapping table → listing payload.  Header-driven: unknown
    columns are reported in ``extra.unknown_columns``, never dropped."""

    payload = record.payload
    view = record.view
    kind, extra_type = _kind_of(
        payload.get("expertType", ""), bool(_members_of(payload.get("members", "")))
    )
    listing_id = view.row_id
    name, names_i18n = _i18n_pair(
        payload.get("displayName_zh", ""),
        payload.get("displayName_en", ""),
        field_name="name",
        cut=contracts.MAX_NAME_LENGTH,
    )
    summary, summaries_i18n = _i18n_pair(
        payload.get("desc_zh", ""),
        payload.get("desc_en", ""),
        field_name="summary",
        cut=contracts.MAX_I18N_SUMMARY_LENGTH,
    )
    # profession = the expert's direction/role title (corpus profession_*
    # columns); ``name`` stays the persona name (fallback + internal identity).
    _, profession_i18n = _i18n_pair(
        payload.get("profession_zh", ""),
        payload.get("profession_en", ""),
        field_name="profession",
        cut=contracts.MAX_NAME_LENGTH,
    )
    if not summary:
        summary = name or listing_id
    i18n: dict[str, dict[str, str]] = {}
    for locale, table in names_i18n.items():
        i18n.setdefault(locale, {}).update({"name": table["name"]})
    for locale, table in summaries_i18n.items():
        i18n.setdefault(locale, {}).update({"summary": table["summary"]})
    for locale, table in profession_i18n.items():
        i18n.setdefault(locale, {}).update({"profession": table["profession"]})
    _apply_team_title(kind, listing_id, i18n, team_title_overrides())

    visibility = str(payload.get("visibility", "")).strip()
    risk_level = "high" if visibility and visibility.lower() not in {"all", "public"} else "low"

    extra: dict[str, Any] = {}
    if payload.get("category"):
        extra["category"] = payload["category"]
    if "visibility" in payload:
        extra["visibility"] = visibility
    if "isOPC" in payload:
        extra["isOPC"] = payload["isOPC"]
    if payload.get("createdAt"):
        extra["created_at"] = payload["createdAt"]
    if payload.get("updatedAt"):
        extra["updated_at"] = payload["updatedAt"]
    quick = _split_field(payload.get("quickPrompts_zh", ""))
    if quick:
        extra["quick_prompts"] = quick
    if payload.get("defaultInitPrompt_zh"):
        extra["default_init_prompt"] = payload["defaultInitPrompt_zh"]
    members = _members_of(payload.get("members", ""))
    if members:
        extra["members"] = members
        extra["member_json"] = json.dumps(members, ensure_ascii=False)
    member_count = str(payload.get("memberCount", "")).strip()
    if member_count:
        extra["member_count"] = member_count
    if extra_type:
        extra["source_expertType"] = extra_type
    if mention:
        extra["brand_mention"] = True

    unknown = sorted(
        key
        for key in payload
        if (
            key.lower() not in KNOWN_COLUMNS
            and not key.startswith("_")
            and key not in {"source_file", "row"}
        )
    )
    if unknown:
        extra["unknown_columns"] = unknown

    listing_payload: dict[str, Any] = {
        "id": listing_id,
        "kind": kind.value,
        "name": name or listing_id,
        "summary": summary,
        "source": {
            "adapter": "local",
            # The corpus ``source`` column names the row's ledger; a merged
            # duplicate unions every ledger into source.extra.ledgers at
            # parse time (SPEC-007 §4 "source 合并"), while identifier keeps
            # the kept row's own label (SPEC-001 §4 source.identifier is a
            # single label; the merge never rewrites it).
            "identifier": str(payload.get("source", "")).strip() or listing_id,
        },
        "source_ledgers": (
            [str(payload.get("source", "")).strip()]
            if str(payload.get("source", "")).strip()
            else []
        ),
        # Raw corpus id — the alias_of column names survivors by it, and the
        # audit trail reports it next to the normalized listing id.
        "display_id": view.display_id,
        # L-DUPE identity key (SPEC-002 §2.6: (id, promptFile)) — the
        # relativized row ref; an unsafe/absolute promptFile is EMPTY here but
        # such rows are already excluded by L-BROKEN before this stage.
        "prompt_ref": "" if view.prompt_ref == lf.EMPTY_PROMPT_REF else view.prompt_ref,
        "risk": {"level": risk_level, "capabilities": []},
        "provenance": {
            "origin": "local",
            "upstream_url": "",
            "maintained_by": str(payload.get("author_en", "") or payload.get("author_zh", "")),
        },
    }
    safe_ref = _safe_relative_ref(view.prompt_ref)
    if safe_ref:
        listing_payload["description_file"] = safe_ref
    if i18n:
        listing_payload["i18n"] = i18n
    tags = _split_tags(payload.get("tags_en", "")) or _split_tags(payload.get("tags_zh", ""))
    if tags:
        listing_payload["tags"] = tags
    avatar = _relativize(payload.get("avatar", ""))
    if avatar != lf.EMPTY_PROMPT_REF:
        listing_payload["avatars"] = [avatar]
    plugin = str(payload.get("plugin", "")).strip()
    if plugin:
        listing_payload["extra"] = {**extra, "plugin": plugin}
    elif extra:
        listing_payload["extra"] = extra
    if listing_payload["description_file"]:
        listing_payload["artifact"] = {
            "mode": "bundle",
            "ref": listing_payload["description_file"],
            "sha256": "",
        }
        if not listing_payload["artifact"]["sha256"]:
            del listing_payload["artifact"]  # digest lands at index-build time
    _apply_clean_replica(listing_id, listing_payload)
    listing_payload["_record"] = record
    if payload.get("alias_of"):
        listing_payload["alias_of"] = str(payload["alias_of"]).strip()
    return listing_payload


def _sort_key_of(payload: Mapping[str, Any]) -> tuple:
    record = payload.get("_record")
    if isinstance(record, DraftRecord):
        return (record.source_file, record.row)
    return lf.record_sort_key(record or {})


def dedupe_same_id_ref(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Exact-identity dedup (SPEC-002 §2.6 / SPEC-007 §4): same id + same ref.

    Key = (id, prompt_ref or description_file); a row missing either component
    is its own identity, so body-less rows never cluster.  The first row for a
    key wins (discovery order); each merged twin folds its ledger into the
    winner's ``source_ledgers`` union and its ledger label into
    ``extra.dedupe_of`` (I3 loss-aware provenance).  Load-bearing, not a
    redundant re-scan: the upstream ``dedupe_records`` exact-key pass currently
    clusters nothing, so this pass carries the whole (id, promptFile) merge.
    """

    seen: dict[tuple, dict[str, Any]] = {}
    order: list[tuple] = []
    dropped = 0
    for record in sorted(records, key=lambda item: _sort_key_of(item)):
        key = (
            str(record.get("id", "")),
            str(record.get("prompt_ref", "")) or str(record.get("description_file", "")),
        )
        if not key[0] or not key[1]:
            # The clause keys on (id, promptFile): a row without either is
            # its own identity — never cluster body-less rows together.
            key = (key[0], f"<unique:{id(record)}>")
        if key not in seen:
            seen[key] = record
            order.append(key)
            continue
        winner = seen[key]
        extras = winner.setdefault("extra", {})
        dedupe_of = extras.setdefault("dedupe_of", [])
        token = _dedupe_token_of(record)
        if token and token not in dedupe_of:
            dedupe_of.append(token)
        lf.union_ledgers(winner, record)
        dropped += 1
    return [seen[key] for key in order], dropped


def _dedupe_token_of(payload: Mapping[str, Any]) -> str:
    ledgers = payload.get("source_ledgers")
    if isinstance(ledgers, list) and ledgers:
        return str(ledgers[0])
    source = payload.get("source")
    identifier = source.get("identifier") if isinstance(source, dict) else ""
    return str(identifier or payload.get("id", ""))


def merge_alias_pairs(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Cross-id functional near-duplicate merge (SPEC-007 §4 alias rule).

    A row carries the *retired* corpus id in its ``alias_of`` column; that
    row is the survivor and the retired twin drops out, its id kept in the
    survivor's ``extra.alias`` — nothing is silently dropped.  The retired
    row is matched by *raw* display id first (map_row_to_listing mirrors it
    on ``display_id``), then by normalized listing id as a fallback.
    """

    by_id = {str(record.get("display_id", "")): record for record in records}
    by_listing_id = {str(record.get("id", "")): record for record in records}
    dropped = 0
    for record in records:
        if record.get("_alias_dropped"):
            continue
        alias_target = str(record.get("alias_of", "")).strip()
        if not alias_target:
            continue
        # alias_of names the *retired* corpus row; the current row is the
        # survivor (SPEC-007 §4: the old edition keeps its id inside the new
        # one's extra.alias).  Raw corpus id first, normalized listing id as
        # a fallback.
        retired = by_id.get(alias_target) or by_listing_id.get(alias_target)
        if retired is None or retired is record or retired.get("_alias_dropped"):
            continue
        extras = record.setdefault("extra", {})
        alias = extras.setdefault("alias", [])
        if retired.get("id") and retired["id"] not in alias:
            alias.append(retired["id"])
        lf.union_ledgers(record, retired)
        dropped += 1
        retired["_alias_dropped"] = True
    kept = [record for record in records if not record.get("_alias_dropped")]
    return kept, dropped


# ---------------------------------------------------------------------------
# L-DUPE clause 4: display-name clusters (SPEC-007 §7)
# ---------------------------------------------------------------------------


#: Frontmatter keys counted by the clause-4 richness tie-break (level 2).
_DISPLAYNAME_FM_KEYS = frozenset(
    {
        "name",
        "description",
        "displayname",
        "profession",
        "color",
        "vibe",
        "emoji",
        "maxturns",
        "skills",
    }
)

_FM_KEY_LINE_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*)\s*:")

_UPDATED_AT_FORMATS = (
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d",
)


def _displayname_cluster_key(payload: Mapping[str, Any]) -> tuple[str, str, str, str, str] | None:
    """``(kind, casefold(strip(zh)), casefold(strip(en)),
    casefold(strip(profession_zh)), casefold(strip(profession_en)))`` —
    SPEC-007 §7 composite cluster key (display name + profession pair).

    The 5-tuple must match field-by-field: the same display name with a
    different profession (or vice versa) never merges.  Empty/missing fields
    participate as the empty string ``""`` (no fallback, no single-field
    skip); display ``zh`` and ``en`` both empty ⇒ ``None`` (the row never
    joins a clause-4 cluster).  Profession fields are symmetric — no en→zh
    fallback; two rows whose profession is empty on both sides match on
    ``("", "")``.  Only the raw row ``displayName_*``/``profession_*`` values
    are read — the earlier en→zh and i18n-table fallbacks stay removed, and the
    listing ``name`` field is deliberately NOT a fallback (it defaults to id).
    """

    record = payload.get("_record")
    raw = record.payload if isinstance(record, DraftRecord) else {}
    zh = _row_get(raw, "displayName_zh").strip().casefold()
    en = _row_get(raw, "displayName_en").strip().casefold()
    if not zh and not en:
        return None
    prof_zh = _row_get(raw, "profession_zh").strip().casefold()
    prof_en = _row_get(raw, "profession_en").strip().casefold()
    return (str(payload.get("kind", "")), zh, en, prof_zh, prof_en)


def _prompt_richness_of(payload: Mapping[str, Any], root: Path | None) -> tuple[int, int]:
    """``(body_len, frontmatter_known_key_count)`` for the clause-4 tie-break.

    ``body_len`` counts characters AFTER stripping the leading frontmatter
    block (SPEC-007 §7 level 1).  A missing root/ref/file degrades to
    ``(0, 0)`` so the chain falls through to updatedAt / id instead of
    fabricating richness.
    """

    ref = str(payload.get("prompt_ref", "")) or str(payload.get("description_file", ""))
    if root is None or not ref:
        return (0, 0)
    target = _resolve_under(Path(root), ref)
    if target is None or not target.is_file():
        return (0, 0)
    try:
        text = target.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return (0, 0)
    match = _FRONTMATTER_RE.match(text)
    if match is None:
        return (len(text), 0)
    keys = set()
    for line in match.group(1).splitlines():
        key_match = _FM_KEY_LINE_RE.match(line)
        if key_match:
            keys.add(key_match.group(1).lower())
    return (len(text[match.end():]), len(keys & _DISPLAYNAME_FM_KEYS))


def _updated_at_of(payload: Mapping[str, Any]) -> str:
    extra = payload.get("extra")
    if isinstance(extra, dict) and extra.get("updated_at"):
        return str(extra["updated_at"])
    record = payload.get("_record")
    if isinstance(record, DraftRecord):
        return _row_get(record.payload, "updatedAt")
    return ""


def _updated_at_rank(value: str) -> int:
    """Monotonic, negatable ``YYYYMMDDHHMMSS`` rank; unparseable ⇒ minimum.

    Aware timestamps normalize to UTC so mixed offsets compare honestly;
    the integer form avoids platform timestamp-overflow on early dates.
    """

    text = (value or "").strip()
    parsed: datetime | None = None
    if text:
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            for fmt in _UPDATED_AT_FORMATS:
                try:
                    parsed = datetime.strptime(text, fmt)
                    break
                except ValueError:
                    continue
    if parsed is None:
        parsed = datetime.min
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return int(parsed.strftime("%Y%m%d%H%M%S"))


def merge_displayname_pairs(
    records: list[dict[str, Any]], *, root: Path | None = None
) -> tuple[list[dict[str, Any]], int]:
    """Display-name cluster merge (SPEC-007 §7, L-DUPE clause 4).

    Runs AFTER clauses 1–3 (``dedupe_records`` / ``dedupe_same_id_ref`` /
    ``merge_alias_pairs``): rows those rules already dropped never reach
    this pass, so nothing is counted twice.  Within one ``kind``, rows whose
    composite key ``(kind, casefold(strip(displayName_zh)),
    casefold(strip(displayName_en)), casefold(strip(profession_zh)),
    casefold(strip(profession_en)))`` matches field-by-field (empty fields
    participate as ""; display zh+en both empty ⇒ no cluster) fold into the
    richest survivor under a four-level deterministic tie-break:

    1. prompt body length (frontmatter stripped) — longer wins;
    2. frontmatter known-key count — more wins;
    3. updatedAt — newer wins;
    4. listing.id ordinal — smaller wins (terminal determinism).

    Merged listing ids land in the survivor's ``extra.alias`` (the clause-4
    key, never mixed with clauses 1–3 ``extra.dedupe_of``); ledgers union
    under the clause-1 rule, and a loser's own alias/dedupe_of chains ride
    along so no earlier provenance is lost.  Returns ``(kept, merged_away)``.
    """

    slots: dict[Any, list[dict[str, Any]]] = {}
    order: list[Any] = []
    for record in sorted(records, key=lambda item: _sort_key_of(item)):
        key = _displayname_cluster_key(record)
        slot: Any = key if key is not None else f"<unique:{id(record)}>"
        if slot not in slots:
            slots[slot] = []
            order.append(slot)
        slots[slot].append(record)
    kept: list[dict[str, Any]] = []
    dropped = 0
    for slot in order:
        members = slots[slot]
        if len(members) == 1:
            kept.append(members[0])
            continue
        ranked = {
            id(member): (
                *_prompt_richness_of(member, root),
                _updated_at_rank(_updated_at_of(member)),
            )
            for member in members
        }
        winner = min(
            members,
            key=lambda item: (
                -ranked[id(item)][0],
                -ranked[id(item)][1],
                -ranked[id(item)][2],
                str(item.get("id", "")),
            ),
        )
        extras = winner.setdefault("extra", {})
        alias = extras.setdefault("alias", [])
        for loser in members:
            if loser is winner:
                continue
            loser_extras = loser.get("extra") or {}
            for inherited in loser_extras.get("alias", []):
                if inherited not in alias:
                    alias.append(inherited)
            for token in loser_extras.get("dedupe_of", []):
                dedupe_of = extras.setdefault("dedupe_of", [])
                if token not in dedupe_of:
                    dedupe_of.append(token)
            loser_id = str(loser.get("id", ""))
            if loser_id and loser_id not in alias:
                alias.append(loser_id)
            lf.union_ledgers(winner, loser)
            dropped += 1
        kept.append(winner)
    return kept, dropped


def collect_dedupe_entries(
    before: Sequence[Mapping[str, Any]], after: Sequence[Mapping[str, Any]], merged_count: int
) -> list[dict[str, Any]]:
    """Audit rows for L-DUPE: exact (id, promptFile) merges, alias merges,
    and display-name clusters (SPEC-007 §7 clause 4).

    One entry per merge *event* (SPEC-002 §2.6 counts events): same-id
    clusters carry the merged-row tally; an alias pair keeps the retired id
    and points at the survivor.  ``after`` is the kept payload list, so a
    cluster of three rows yields one entry with merged=2.
    """

    if merged_count <= 0:
        return []
    kept_ids = {str(record.get("id", "")) for record in after}
    tally: dict[tuple[str, str], list[str]] = {}
    order: list[tuple[str, str]] = []
    for record in before:
        key = (str(record.get("id", "")), str(record.get("prompt_ref", "")))
        ledger = (
            str((record.get("source") or {}).get("identifier", ""))
            if isinstance(record.get("source"), dict)
            else str(record.get("source", ""))
        )
        if key not in tally:
            order.append(key)
        tally.setdefault(key, []).append(ledger)
    entries = []
    for key in order:
        listing_id, ref = key
        ledgers = tally[key]
        if len(ledgers) > 1:
            entries.append(
                {
                    "id": listing_id,
                    "prompt_ref": ref,
                    "sources": sorted(set(ledgers)),
                    "kept": 1,
                    "merged": len(ledgers) - 1,
                }
            )
    # Alias pairs: a retired id whose survivor carries it in extra.alias
    # *after* the merges (merge_alias_pairs) — i.e. the survivor made it
    # through brand/broken filtering.  A survivor excluded by another rule
    # resolves the alias to a no-op: not a merge event.
    alias_keys = {
        str(record.get("alias_of", "")).strip()
        for record in before
        if str(record.get("alias_of", "")).strip()
    }
    for retired_raw in sorted(alias_keys):
        retired = next(
            (
                record
                for record in before
                if str(record.get("display_id", "")) == retired_raw
            ),
            None,
        )
        if retired is None or str(retired.get("id", "")) in kept_ids:
            continue
        survivor = next(
            (
                record
                for record in after
                if retired_raw
                in " ".join(str(x) for x in (record.get("extra") or {}).get("alias", []))
            ),
            None,
        )
        if survivor is None:
            continue
        entries.append(
            {
                "id": str(retired.get("id", "")),
                "prompt_ref": str(retired.get("prompt_ref", "")),
                "alias_of": retired_raw,
                "sources": sorted({str((retired.get("source") or {}).get("identifier", ""))}),
                "kept": 0,
                "merged": 1,
            }
        )
    # Clause 4 (SPEC-007 §7): display-name clusters.  Each merged id rides
    # on a survivor's extra.alias; clause-3 retirements (rows an alias_of
    # column names) are already accounted above, so they are skipped here —
    # one merge event per dropped row, never double-counted.
    for survivor in after:
        for merged_id in (survivor.get("extra") or {}).get("alias", []):
            merged_id = str(merged_id)
            if merged_id in kept_ids or merged_id in alias_keys:
                continue
            loser = next(
                (record for record in before if str(record.get("id", "")) == merged_id),
                None,
            )
            if loser is None or str(loser.get("display_id", "")) in alias_keys:
                continue
            entries.append(
                {
                    "id": merged_id,
                    "prompt_ref": str(loser.get("prompt_ref", "")),
                    "sources": sorted({str((loser.get("source") or {}).get("identifier", ""))}),
                    "kept": 0,
                    "merged": 1,
                    "reason": "display-name cluster",
                    "survivor": str(survivor.get("id", "")),
                }
            )
    return entries


def mention_entries(
    mention_ids: set[str], kept: Sequence[tuple[lf.RowView, Any]]
) -> list[dict[str, Any]]:
    if not mention_ids:
        return []
    return [
        {
            "id": view.display_id or view.row_id,
            "listing_id": view.row_id,
            "reason": "body-term mention",
        }
        for view, _ in kept
        if view.row_id in mention_ids
    ]


# ---------------------------------------------------------------------------
# CSV reading (stdlib only)
# ---------------------------------------------------------------------------


def read_csv_manifest(path: Path, *, relative_to: Path | None = None) -> list[DraftRecord]:
    """Parse one CSV with a header row into DraftRecords (utf-8-sig, SPEC-002 §3)."""

    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        text = handle.read()
    return parse_csv_manifest(text, source_file=_rel(path, relative_to))


def _rel(path: Path, root: Path | None) -> str:
    if root is None:
        return Path(path).name
    try:
        return Path(path).relative_to(root).as_posix()
    except ValueError:
        return Path(path).name


def parse_csv_manifest(text: str, *, source_file: str = "rows.csv") -> list[DraftRecord]:
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader)
    except StopIteration:
        return []
    names = [str(name).strip() for name in header]
    rows: list[DraftRecord] = []
    for number, values in enumerate(reader, start=2):
        if not any(str(value).strip() for value in values):
            continue
        fields = {names[i]: (values[i] if i < len(values) else "") for i in range(len(names))}
        rows.append(_row_from_mapping(fields, source_file, number))
    return rows


# ---------------------------------------------------------------------------
# Registry helpers + index build (SPEC-006 §1 consumes these)
# ---------------------------------------------------------------------------


def source_root_from_config(name: str) -> Path:
    """Resolve a *user-registered* local root from the market config file.

    ADR 0004 allows exactly two entry points for a local root: the explicit
    ``--source`` argument (handled by the surface, never here) and an entry
    the user registered themselves.  This reads the latter::

        {"local": {"<name>": {"root": "..."}}}

    at ``<market home>/market/sources.json`` (the same market-domain
    resolution the registry write side uses — ``OPEN_SQUILLA_HOME`` wins, else
    the state home).  Missing file, missing name, or a non-directory root all
    return ``None`` — surfaces translate that into SOURCE_UNAVAILABLE.  No
    default roots exist.
    """

    from opensquilla.market.home import market_home

    config = market_home() / "sources.json"
    if not config.is_file():
        return None  # type: ignore[return-value]
    try:
        payload = json.loads(config.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None  # type: ignore[return-value]
    entry = (payload.get("local") or {}).get(name)
    if not isinstance(entry, dict) or not entry.get("root"):
        return None  # type: ignore[return-value]
    root = Path(str(entry["root"]))
    return root if root.is_dir() else None  # type: ignore[return-value]


def discover_all(
    sources: Sequence[Any],
) -> tuple[list[ListingDraft], list[dict[str, Any]], list[Diagnostic]]:
    """Fan out discover() across adapters; collect drafts + per-source audits.

    A failed source contributes its audit/diagnostics and *no* drafts; the
    caller sees ``partial`` in the audit entry and decides (SPEC-006 surfaces
    exit 1 when every source failed, ship the snapshot when some succeeded).
    """

    drafts: list[ListingDraft] = []
    audits: list[dict[str, Any]] = []
    diagnostics: list[Diagnostic] = []
    for source in sources:
        result = source.discover_result()
        drafts.extend(result.drafts)
        entry = dict(result.audit)
        entry.setdefault("source", result.source_id)
        entry["ok"] = result.ok
        if not result.ok:
            entry["partial"] = result.partial
        audits.append(entry)
        diagnostics.extend(result.diagnostics)
    return drafts, audits, diagnostics


def build_catalog_payload(
    listings: Sequence[Any], *, catalog_id: str, generated_at: str
) -> dict[str, Any]:
    """One-shot catalog envelope (inline listings) for surfaces and tests.

    ``listings`` are listing payloads (mappings) or already-parsed
    :class:`contracts.Listing` objects; mappings carrying the adapter's
    side-channel keys go through the same safe-parse as the local path.

    Always emits ``listings_inline``; ``shards`` stays empty (reserved -- no
    shard producer exists yet, see :class:`contracts.Catalog`).  This is the
    sole catalog writer, so every built snapshot is single-file inline.
    """

    items: list[contracts.Listing] = []
    for entry in listings:
        if isinstance(entry, contracts.Listing):
            items.append(entry)
            continue
        listing, _ = _parse_listing_payload(dict(entry))
        if listing is None:
            continue
        items.append(listing)
    catalog = contracts.Catalog(
        schema_version=contracts.CATALOG_SCHEMA_VERSION,
        generated_at=generated_at,
        builder=BUILDER,
        catalog_id=catalog_id,
        listing_count=len(items),
        signature=None,
        listings_inline=tuple(items),
    )
    return catalog.to_payload()


def _map_and_filter_records(
    records: Sequence[Any],
    lexicon: lf.BrandLexicon,
    *,
    root: Path | None,
    exclude_ids: Sequence[str] = (),
) -> tuple[list[ListingDraft], dict[str, Any]]:
    """The shared local pipeline: filter → map → merge → parse (SPEC-002 §2.6).

    LocalSource runs it over its discovered rows; build_catalog runs it once
    over ALL local rows from every local source so duplicate ``(id,
    promptFile)`` rows living in two roots merge in a single pass.  Returns
    the drafts and the source audit (which carries ``before_ids`` /
    ``kept_ids`` so the caller can retarget collision provenance into it).
    """

    drafts_source = LocalSource(
        root, brand_lexicon=lexicon, records=records, exclude_ids=exclude_ids
    )
    if root is not None:
        drafts_source.id = f"local:{Path(root).name}"
    drafts, audit = drafts_source._map_and_filter(records)
    return drafts, audit





def _dupe_rows_from_audit(audit: Mapping[str, Any]) -> int:
    return sum(
        int(entry.get("merged", 1) or 1)
        for entry in (audit.get("rules") or {}).get("dupe", [])
    )


def _fold_collisions_into_local_audits(
    local_audits: Sequence[dict[str, Any]],
    collisions: Sequence[tuple[str, str]],
) -> None:
    """Record cross-source id collisions in the local audit + dedupe.json.

    A collision is an L-DUPE event like any other (SPEC-007 §4): attach it to
    the audit whose row stream contains the id, bumping that entry's merged
    tally — or append a fresh entry when the loser came from a non-local
    source.
    """

    if not collisions or not local_audits:
        return
    for listing_id, loser_token in collisions:
        owner = None
        for audit in local_audits:
            if listing_id in set(audit.get("before_ids", ())):
                owner = audit
                break
        if owner is None:
            # loser from a non-local source: fold into the last local audit
            # (the count line is a build total; the file stays one per build).
            owner = local_audits[-1]
        entries = owner.setdefault("rules", {}).setdefault("dupe", [])
        merged = False
        for entry in entries:
            if str(entry.get("id", "")) != listing_id:
                continue
            sources = set(entry.get("sources") or ())
            sources.add(loser_token)
            entry["sources"] = sorted(sources)
            entry["merged"] = int(entry.get("merged", 1) or 1) + 1
            merged = True
            break
        if not merged:
            entries.append(
                {
                    "id": listing_id,
                    "prompt_ref": "",
                    "sources": sorted({loser_token}),
                    "kept": 1,
                    "merged": 1,
                    "reason": "cross-source id collision",
                }
            )
        counts = owner.setdefault("counts", {})
        counts["dupe"] = _dupe_rows_from_audit(owner)


def build_catalog(
    sources: Sequence[Any],
    out_dir: Path,
    *,
    catalog_id: str,
    generated_at: str,
) -> dict[str, Any]:
    """Index build (SPEC-006 ``sq market index build`` core): discover all
    sources, merge drafts, stamp bundle digests, write catalog.json atomically
    and one audit document per local source.

    Returns the summary the CLI line reads::

        excluded={brand:70,broken:12,dupe:17} kept=365

    L-DUPE is the count of *dropped rows* (SPEC-002 §2.6): the local audit
    reports per-event merge tallies and id-collision merges add their own,
    so an event that folded two extra rows counts twice.  The *format* of
    the line is what SPEC-002 §2.6 pins; the numbers are each corpus's own
    baseline.
    """

    out_dir = Path(out_dir)
    local, foreign = _partition_sources(sources)
    drafts, audits, totals, local_audits = _discover_foreign(foreign)
    _extend_with_local(local, drafts, audits, totals, local_audits)
    payloads, collisions = _stamp_and_merge(drafts, sources, totals)
    _fold_collisions_into_local_audits(local_audits, collisions)

    # SPEC-008 §5.1/§8.1: index-time persona annotation (missing_skills +
    # id_collision_with) over the whole merged + digest-stamped catalog.
    from opensquilla.market import agent_install

    payloads = agent_install.annotate_persona_index(payloads, sources)

    catalog_payload = build_catalog_payload(
        payloads, catalog_id=catalog_id, generated_at=generated_at
    )
    contracts.write_catalog_atomic(
        contracts.Catalog.from_payload(catalog_payload), out_dir / "catalog.json"
    )
    _write_audit_documents(audits, out_dir)
    return {
        "excluded": totals,
        "kept": catalog_payload["listings"],
        "catalog": catalog_payload,
        "audits": audits,
    }


@dataclass
class _LocalSources:
    """The local-source partition of a build: four parallel per-key maps.

    ``records``/``roots``/``lexicons``/``excludes`` are keyed by the local
    source key (``local:<root>`` or the source id).  Bundled so the partition
    and mapping stages share one object instead of four positional dicts.
    """

    records: dict[str, list[Any]] = field(default_factory=dict)
    roots: dict[str, Path | None] = field(default_factory=dict)
    lexicons: dict[str, lf.BrandLexicon] = field(default_factory=dict)
    excludes: dict[str, frozenset[str]] = field(default_factory=dict)


def _partition_sources(sources: Sequence[Any]) -> tuple[_LocalSources, list[Any]]:
    """Split sources into the local partition and the foreign list.

    Local sources are grouped by key; the first non-empty lexicon per key
    wins, and a ``default`` lexicon is seeded only while no key has one yet
    (the build's lexicon resolution order is preserved verbatim).
    """

    local = _LocalSources()
    foreign: list[Any] = []
    for source in sources:
        if isinstance(source, LocalSource):
            records = source._iter_records()
            key = f"local:{source._root}" if source._root is not None else source.id
            local.records.setdefault(key, []).extend(records)
            local.roots.setdefault(key, source._root)
            local.excludes[key] = local.excludes.get(key, frozenset()) | source._exclude_ids
            lex = source._lexicon
            if lex is not None and key not in local.lexicons:
                local.lexicons[key] = lex
            if not local.lexicons:
                local.lexicons.setdefault("default", lex or lf.BrandLexicon())
        else:
            foreign.append(source)
    return local, foreign


def _discover_foreign(
    foreign: Sequence[Any],
) -> tuple[list[ListingDraft], list[dict[str, Any]], dict[str, int], list[dict[str, Any]]]:
    """Discover foreign sources and seed the running exclusion totals.

    Returns ``(drafts, audits, totals, local_audits)``.  Each audit's dupe
    count is re-derived from its per-event rows (SPEC-002 §2.6 L-DUPE counts
    dropped rows, not merge events); ``local:``-prefixed audits are collected
    for the later collision fold.
    """

    drafts, audits, _ = discover_all(foreign)
    audits = list(audits)
    totals = {"brand": 0, "broken": 0, "dupe": 0, "curated": 0, "mention": 0}
    local_audits: list[dict[str, Any]] = []
    for audit in audits:
        counts = audit.setdefault("counts", {})
        for rule in ("brand", "broken", "dupe", "curated", "mention"):
            value = counts.get(rule)
            if isinstance(value, int):
                totals[rule] += value
        if isinstance(counts.get("dupe"), int):
            dupe_rows = _dupe_rows_from_audit(audit)
            totals["dupe"] += dupe_rows - counts["dupe"]
            counts["dupe"] = dupe_rows
        if str(audit.get("source", "")).startswith("local:"):
            local_audits.append(audit)
    return drafts, audits, totals, local_audits


def _extend_with_local(
    local: _LocalSources,
    drafts: list[ListingDraft],
    audits: list[dict[str, Any]],
    totals: dict[str, int],
    local_audits: list[dict[str, Any]],
) -> None:
    """Map + filter each local source's records into the shared draft/audit lists.

    Mutates ``drafts``/``audits``/``totals``/``local_audits`` in place.  A key's
    lexicon falls back to the ``default`` lexicon, then to an empty
    :class:`lf.BrandLexicon`; the dupe tally is re-derived from audit rows.
    """

    local_records = local.records
    local_roots = local.roots
    local_lexicons = local.lexicons
    local_excludes = local.excludes
    for key, records in local_records.items():
        lexicon = local_lexicons.get(key) or local_lexicons.get("default") or lf.BrandLexicon()
        local_drafts, audit = _map_and_filter_records(
            records,
            lexicon,
            root=local_roots[key],
            exclude_ids=sorted(local_excludes.get(key, frozenset())),
        )
        drafts.extend(local_drafts)
        audits.append(audit)
        local_audits.append(audit)
        audit_counts = audit.setdefault("counts", {})
        for rule in ("brand", "broken", "curated", "mention"):
            value = audit_counts.get(rule)
            if isinstance(value, int):
                totals[rule] += value
        dupe_rows = _dupe_rows_from_audit(audit)
        audit_counts["dupe"] = dupe_rows
        totals["dupe"] += dupe_rows
        audit_counts["kept"] = len(local_drafts)


def _stamp_and_merge(
    drafts: Sequence[ListingDraft],
    sources: Sequence[Any],
    totals: dict[str, int],
) -> tuple[list[contracts.Listing], list[tuple[str, str]]]:
    """Stamp bundle digests and fold same-id collisions into first-seen winners.

    Returns ``(payloads, collisions)`` and mutates ``totals['dupe']`` for each
    id-collision fold.  A draft whose referenced local file has a digest gets a
    bundle artifact stamped (S-A); a same-id/different-promptFile pair merges
    the loser's ledger into the survivor's source.extra.ledgers chain and its
    token into extra.dedupe_of (SPEC-002 §2.6 / SPEC-007 §4).
    """

    payloads: list[contracts.Listing] = []
    seen_ids: dict[str, contracts.Listing] = {}
    collisions: list[tuple[str, str]] = []
    for draft in drafts:
        listing = draft.listing
        # stamp the S-A digest of the referenced local file (bundle mode)
        digest = _digest_for(draft, sources)
        if digest and (listing.artifact is None or not listing.artifact.sha256):
            ref = listing.artifact.ref if listing.artifact is not None else listing.description_file
            payload = listing.to_payload()
            payload["artifact"] = {"mode": "bundle", "ref": ref, "sha256": digest}
            rebuilt, _ = contracts.Listing.try_from_payload(payload)
            if rebuilt is None:
                continue
            listing = rebuilt
        if listing.id in seen_ids:
            # collision of a same-id/different-promptFile pair (SPEC-002 §2.6
            # L-DUPE: 同 id 双账本冗余 … 正文完全重复簇同规则).  The row-level
            # (id, promptFile) key keeps both rows — two ledgers carrying a
            # different body under one id is a redundancy to merge, not a
            # corrupt duplicate.  First-seen wins; the loser folds in as a
            # source merge: its ledger joins the survivor's
            # source.extra.ledgers chain and its foreign token lands in
            # extra.dedupe_of (SPEC-007 §4).
            winner = seen_ids[listing.id]
            winner_payload = winner.to_payload()
            winner_extra = dict(winner_payload.get("extra") or {})
            dedupe_of = list(winner_extra.get("dedupe_of") or [])
            source_obj = dict(winner_payload.get("source") or {})
            source_extra = dict(source_obj.get("extra") or {})
            winner_identifier = str(source_obj.get("identifier") or "")
            ledgers = {str(part) for part in source_extra.get("ledgers") or []}
            ledgers.add(winner_identifier)
            # Prefer the loser's ledger for the dedupe_of token; a loser
            # without one (a listing whose source.identifier equals the
            # shared id) falls back to the id so provenance is never empty.
            loser_token = str(listing.source.identifier or listing.id)
            if loser_token != listing.id and loser_token not in dedupe_of:
                dedupe_of.append(loser_token)
                ledgers.add(loser_token)
            else:
                # Same ledger label as the survivor (or no foreign label at
                # all): distinguish the fold by the loser's own artifact ref.
                loser_ref = (
                    listing.artifact.ref
                    if listing.artifact is not None
                    else listing.description_file
                )
                loser_token = (
                    f"{listing.id}@{loser_ref}"
                    if loser_ref
                    else str(listing.source.identifier or listing.id)
                )
                if loser_token not in dedupe_of:
                    dedupe_of.append(loser_token)
            winner_extra["dedupe_of"] = dedupe_of
            winner_payload["extra"] = winner_extra
            source_extra["ledgers"] = sorted(part for part in ledgers if part)
            source_obj["extra"] = source_extra
            winner_payload["source"] = source_obj
            merged, _ = contracts.Listing.try_from_payload(winner_payload)
            if merged is None:
                merged = winner
            seen_ids[listing.id] = merged
            payloads = [merged if item.id == listing.id else item for item in payloads]
            totals["dupe"] += 1
            collisions.append((listing.id, loser_token))
            continue
        seen_ids[listing.id] = listing
        payloads.append(listing)
    return payloads, collisions


def _write_audit_documents(audits: Sequence[Mapping[str, Any]], out_dir: Path) -> None:
    """Write one audit document per source plus the four local-rule files.

    SPEC-002 §2.6: ``<source>.audit.json`` for every source (``:``→``-`` in the
    name), and for ``local`` sources the branded_excluded / broken / dedupe /
    curated_excluded rule files.
    """

    for audit in audits:
        source_name = str(audit.get("source", "source")).replace(":", "-")
        audit_dir = out_dir / "audit"
        audit_dir.mkdir(parents=True, exist_ok=True)
        _write_json_atomic(audit_dir / f"{source_name}.audit.json", audit)
        # SPEC-002 §2.6 audit file names for the local rules
        if str(audit.get("source", "")).startswith("local"):
            rule_files = (
                ("brand", "branded_excluded.json"),
                ("broken", "broken.json"),
                ("dupe", "dedupe.json"),
                ("curated", "curated_excluded.json"),
            )
            for rule, file_name in rule_files:
                entries = (audit.get("rules") or {}).get(rule) or []
                _write_json_atomic(
                    audit_dir / file_name,
                    {
                        "builder": BUILDER,
                        "source": audit.get("source"),
                        "count": len(entries),
                        "entries": entries,
                    },
                )


def _digest_for(draft: ListingDraft, sources: Sequence[Any]) -> str:
    record = draft.record
    if record is None:
        return ""
    replica = clean_replica_overrides().get(str(draft.listing.id).strip().lower())
    if replica:
        body = clean_replica_body(str(replica["prompt"]))
        if body is not None:
            return hashlib.sha256(body.encode("utf-8")).hexdigest()
    for source in sources:
        if not isinstance(source, LocalSource) or source._root is None:
            continue
        ref = _row_get(record.payload, "promptFile")
        rel = _relativize(ref)
        if rel == lf.EMPTY_PROMPT_REF:
            continue
        target = _resolve_under(source._root, rel)
        if target is not None and target.is_file():
            return _file_sha256(target)
    return ""


def _file_sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    import os

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def count_line(summary: Mapping[str, Any]) -> str:
    """The SPEC-002 §2.6 / SPEC-007 §6 count line: ``excluded={...} kept=N``.

    Rules print in their §2.6 declaration order (brand, broken, dupe) plus
    the SPEC-007 §8 L-CURATED tally (curated), regardless of the order totals
    happen to carry.
    """

    excluded = summary.get("excluded", {})
    parts = ",".join(
        f"{rule}:{excluded.get(rule, 0)}" for rule in ("brand", "broken", "dupe", "curated")
    )
    return f"excluded={{{parts}}} kept={summary.get('kept', 0)}"
