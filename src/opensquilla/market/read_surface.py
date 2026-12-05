"""SPEC-006 read-only surfaces: catalog query (search/info/sources) + index build.

The CLI (``cli/market_cmd.py``) and the Gateway RPC namespace
(``gateway/rpc_market.py``) are thin adapters over the operations here, so both
surfaces answer from the same catalog reader and the same build pipeline.
Nothing in this module touches the lockfile, the managed skills directory or
the audit channel -- reads stay reads (SPEC-006 §1/§2), and the only write the
build performs is the index snapshot itself, written through the SPEC-001 I5
atomic path inside :func:`opensquilla.market.sources.build_catalog`.

Index build (SPEC-006 §1) consumes the SPEC-002/007 adapters exactly as they
ship: ``BundledSource`` / ``LocalSource`` / ``TapSource`` feed
``sources.build_catalog``, which stamps digests, runs the §2.6 local filters,
writes ``catalog.json`` + per-source audit documents atomically, and returns
the summary :func:`opensquilla.market.sources.count_line` renders.  No parsing
logic lives here.

Tap registry (SPEC-006 §1 ``--add-tap owner/repo``): SPEC-002 leaves the on-disk
format open, so the surfaces layer follows the adapters' ``base.py`` status
quo -- both read ``<market home>/market/sources.json`` through
:mod:`opensquilla.market.home` (one door for the market domain)
(``{"local": {"<name>": {"root": ...}}}``); this module adds the sibling
``"tap"`` table to the same file, ``{"tap": {"owner/repo": {"commit":
"<40-hex>"}}}``, and registers entries there.  A tap without a pinned commit
is stored with ``"commit": ""`` and surfaces as SOURCE_UNAVAILABLE at build
time -- SPEC-001 I4 pins cite listings to a commit, so an unpinned tap is a
registration to fix, not a source to guess at.

Phase B adds two opt-in tables beside it, both *default-off*: ``{"agency":
{"owner/repo": {"commit": "<40-hex>", "granularity": "file"|"repo"}}}`` for
agency-agents repositories and ``{"skill_pack": {"name": {"root": "<dir>"}}}``
for local zip packs.  ``--add-agency`` resolves the ref to a 40-hex commit at
*registration* time (the only networked step, and only when the user asks for
it) so every later build cites an exact revision; ``--add-skill-pack NAME=PATH``
records a local directory.  A registry without those tables produces exactly
the phase-A source list, so the default catalog and its fingerprint are
unchanged.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from opensquilla.market import categories, contracts
from opensquilla.market.categories import normalize_category
from opensquilla.market.contracts import (
    Catalog,
    Diagnostic,
    Listing,
    ListingKind,
)
from opensquilla.market.sources import linkee_http
from opensquilla.market.sources import (
    AGENCY_ADAPTER,
    BUILDER,
    SKILLHUB_ADAPTER,
    SKILL_PACK_ADAPTER,
    BundledSource,
    DiscoveryResult,
    LocalSource,
    SkillHubSource,
    TapSource,
    build_catalog,
    count_line,
    default_agency_commit_resolver,
    registered_adapters,
)

__all__ = [
    "ReadOperationResult",
    "build_index",
    "catalog_path_for",
    "configured_sources",
    "default_index_path",
    "info_listing",
    "load_catalog",
    "market_sources_path",
    "registry_path_for",
    "register_agency",
    "register_linkee",
    "register_skill_pack",
    "register_tap",
    "remove_linkee",
    "search_listings",
    "sources_report",
]

#: SPEC-005 T7: the search result cap the surfaces ship by default.
SEARCH_LIMIT_DEFAULT = 50

_SOURCES_RELATIVE = Path("market") / "sources.json"
_OWNER_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_AGENCY_REF_RE = re.compile(r"^[A-Za-z0-9_.\-/]{1,255}$")
_SKILL_PACK_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

#: Default GitHub taps: official corpora that ship with the product.
#:
#: ``anthropics/skills`` is pinned to one commit so every citation carries an
#: exact revision (SPEC-001 I4); the tap is metadata-only, so indexing it never
#: copies a skill body.  A transport is still required -- without one the tap
#: reports SOURCE_UNAVAILABLE partial instead of pretending the repository is
#: empty.
DEFAULT_TAP_SOURCES: tuple[tuple[str, str], ...] = (
    ("anthropics/skills", "c82f95bc9d46711013adb11f692bcd915f559ce0"),
)

#: Listing ids a default tap must never index.
#:
#: Apache-2.0 grants the 18 licensed Anthropic skills; ``doc-coauthoring`` has
#: neither a LICENSE file nor a frontmatter license, so the default
#: all-rights-reserved applies and the row cannot be presented as usable.
DEFAULT_TAP_EXCLUDED_SKILLS: Mapping[str, tuple[str, ...]] = {
    # Only explicitly licensed skills may enter the index: ``doc-coauthoring``
    # ships without a LICENSE file or a frontmatter license (all rights
    # reserved by default) and ``template`` is an unlicensed scaffolding stub.
    "anthropics/skills": ("skill.doc-coauthoring", "skill.template"),
}

DEFAULT_TAP_EXCLUSION_REASON = (
    "skills/doc-coauthoring ships no LICENSE file and no frontmatter license "
    "and the template/ scaffold is not a licensed skill either, so neither "
    "grants a use right: they stay out of the index instead of being implied "
    "usable. The other 18 anthropics skills are Apache-2.0 (keep their "
    "LICENSE/NOTICE when redistributing)."
)


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Result envelope
# ---------------------------------------------------------------------------


@dataclass
class ReadOperationResult:
    """Outcome of one read-only market operation (SPEC-006 §2 envelope).

    Shares the camelCase serialization style of the write-path result so both
    surfaces print one kind of JSON; ``item`` carries the raw single-object
    payload (I3: verbatim listing/catalog content), ``data`` the row lists.
    """

    success: bool
    operation: str
    message: str = ""
    #: Row list for search / sources.
    data: list[dict[str, Any]] = field(default_factory=list)
    #: Single-object payload for info / index.build (raw content per I3).
    item: dict[str, Any] | None = None
    #: Diagnostics in the SPEC-001 SkillDiagnostic shape.
    diagnostics: list[Diagnostic] = field(default_factory=list)
    #: True when a partial result shipped (failed sources are reported, T6).
    partial: bool = False
    #: Total matches before the limit cut (SPEC-005 T7: limit + total).
    total: int = 0
    #: Category facet for a search response: one ``{"code", "count"}`` entry
    #: per canonical category code in the request's kind scope, counted before
    #: the ``limit`` cut.  Codes are folded through
    #: :func:`opensquilla.market.categories.normalize_category`, so they are
    #: canonical only and the counts include ``90-Uncategorized`` /
    #: ``91-Other``; they therefore add up to the kind scope total.  Empty for
    #: non-search operations.
    categories: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "operation": self.operation,
            "message": self.message,
            "data": list(self.data),
            "item": dict(self.item) if self.item is not None else None,
            "diagnostics": [item.to_dict() for item in self.diagnostics],
            "partial": self.partial,
            "total": self.total,
            # SPEC-006 §1 addendum: additive facet beside ``total``/``data``;
            # consumers that do not know the key ignore it unchanged.
            "categories": [dict(item) for item in self.categories],
        }


# ---------------------------------------------------------------------------
# Catalog reader (shared by search / info)
# ---------------------------------------------------------------------------


def default_index_path() -> Path:
    """The built index location: ``<opensquilla home>/market/index/catalog.json``.

    Same rule the write path uses (:func:`opensquilla.market.transaction.
    market_index_path`): both resolve through the market-domain helper,
    kept as a lazy import so the read surface stays a leaf over the contracts.
    """

    from opensquilla.market.home import market_home

    return market_home() / "index" / "catalog.json"


def _iter_json_documents(path: Path) -> list[Any]:
    text = path.read_text(encoding="utf-8-sig")
    try:
        payload = json.loads(text)
    except ValueError:
        return contracts.iter_json_objects(text)
    return payload if isinstance(payload, list) else [payload]


def load_catalog(
    catalog_path: Path | None = None,
) -> tuple[Catalog | None, list[Listing], list[Diagnostic], ReadOperationResult | None]:
    """Read the snapshot: parse ``catalog.json`` + resolve every shard file.

    Returns ``(catalog, listings, diagnostics, failure)``.  ``failure`` is a
    ready-to-return :class:`ReadOperationResult` when the index is missing or
    breaks SPEC-001 (the surfaces stop there); otherwise ``None``.  Shard files
    are located relative to the catalog directory and parsed leniently per
    document: a broken shard adds diagnostics and drops its rows; a
    shard-only catalog that resolves nothing fails as MARKET_INDEX_INVALID.

    This tolerant read policy is deliberately separate from the write path's
    :meth:`contracts.Catalog.iter_listings` (silent-skip, single-document
    list-only): the surface must report per-entry diagnostics and accept a BOM
    / multi-document JSON/JSONL, which the install reader does not.  Unifying
    them would change one side's behavior, so they stay distinct.
    """

    path = Path(catalog_path) if catalog_path is not None else default_index_path()
    if not path.is_file():
        failure = ReadOperationResult(
            success=False,
            operation="",
            diagnostics=[
                Diagnostic(
                    "MARKET_INDEX_UNAVAILABLE",
                    "No market index is present; build one or add a source first.",
                    severity="error",
                    phase="CATALOG",
                    path=str(path),
                    hint="sq market index build",
                )
            ],
        )
        return None, [], list(failure.diagnostics), failure
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        diagnostics = [
            Diagnostic(
                "MARKET_INDEX_INVALID",
                f"Market index could not be read: {exc}",
                severity="error",
                phase="CATALOG",
                path=str(path),
            )
        ]
        return (
            None,
            [],
            diagnostics,
            ReadOperationResult(success=False, operation="", diagnostics=diagnostics),
        )
    catalog, parse_errors = Catalog.try_from_payload(payload)
    if catalog is None:
        diagnostics = list(parse_errors) or [
            Diagnostic(
                "MARKET_INDEX_INVALID",
                "Market index failed SPEC-001 parsing.",
                severity="error",
                phase="CATALOG",
                path=str(path),
            )
        ]
        return (
            None,
            [],
            diagnostics,
            ReadOperationResult(success=False, operation="", diagnostics=diagnostics),
        )
    listings: list[Listing] = list(catalog.listings_inline)
    diagnostics: list[Diagnostic] = list(parse_errors)
    for shard in catalog.shards:
        shard_path = path.parent / shard.path
        if not shard_path.is_file():
            diagnostics.append(
                Diagnostic(
                    "MARKET_SHARD_MISSING",
                    f"Shard {shard.path!r} declared by the catalog is not present.",
                    severity="warning",
                    phase="CATALOG",
                    path=shard.path,
                )
            )
            continue
        for document in _iter_json_documents(shard_path):
            raw = document.get("listings") if isinstance(document, Mapping) else None
            if not isinstance(raw, list):
                raw = document if isinstance(document, list) else [document]
            for item in raw:
                listing, errors = Listing.try_from_payload(item)
                if listing is None:
                    diagnostics.extend(errors)
                else:
                    listings.append(listing)
    if not listings and catalog.shards and not catalog.listings_inline:
        failure = ReadOperationResult(
            success=False,
            operation="",
            diagnostics=diagnostics
            + [
                Diagnostic(
                    "MARKET_INDEX_INVALID",
                    "No shard resolved any listing; the index carries nothing to search.",
                    severity="error",
                    phase="CATALOG",
                    path=str(path),
                )
            ],
        )
        return catalog, [], failure.diagnostics, failure
    return catalog, listings, diagnostics, None


def catalog_path_for(ctx_home: Path | None = None) -> Path:
    """Resolve the catalog path for an RPC context (read methods).

    The write path resolves ``<home>/market/index/catalog.json`` from the
    environment home (``OPENSQUILLA_STATE_DIR`` →
    :func:`opensquilla.paths.default_opensquilla_home`).  A gateway context
    carries no home attribute today, so the seam is ``ctx.market_home`` (a
    Path, honored by the read methods) and otherwise the env rule applies.
    """

    if ctx_home is not None:
        return Path(ctx_home) / "market" / "index" / "catalog.json"
    return default_index_path()


def registry_path_for(ctx_home: Path | None = None) -> Path:
    if ctx_home is not None:
        return Path(ctx_home) / _SOURCES_RELATIVE
    return market_sources_path()


# ---------------------------------------------------------------------------
# search (SPEC-006 §1: name/tags/summary substring, stable order; SPEC-005 T7)
# ---------------------------------------------------------------------------


def _category_for_listing(item: Listing) -> str:
    """The canonical category a listing renders under (facet + filter share it).

    A skill row carries the official 13-category axis: a canonical/alias
    ``extra.category`` wins, and a missing or unrecognised value is classified
    deterministically from the row's own name/summary/description/tags/
    subCategories, so an old catalog or an unknown adapter still lands in an
    official bucket instead of a catch-all.  Every other kind keeps the plain
    ``normalize_category`` fold.
    """

    extra = item.extra or {}
    kind = item.kind.value
    if kind != "skill":
        return categories.normalize_category(kind, extra.get("category"))
    sub_categories = extra.get("sub_categories") or extra.get("subCategories") or []
    extra_tags = extra.get("tags")
    tags = list(item.tags)
    if isinstance(extra_tags, (list, tuple)):
        tags.extend(str(tag) for tag in extra_tags if str(tag) not in tags)
    description = extra.get("description") or extra.get("summary") or ""
    localized = [
        str(value)
        for fields in (item.i18n or {}).values()
        if isinstance(fields, Mapping)
        for value in fields.values()
        if isinstance(value, str) and value.strip()
    ]
    return categories.resolve_skill_category(
        category=extra.get("category"),
        name=item.name,
        summary=item.summary,
        description=description,
        tags=tags,
        sub_categories=sub_categories,
        localized=" ".join(localized),
    )


def _ordering_adapter(listing: Listing) -> str:
    """The source id that decides this listing's search priority.

    Metadata-only citations all share ``source.adapter == "cite"``, so the
    adapter alone cannot tell the official SkillHub market apart from every
    other cite row.  The stable ``skillhub:`` identifier prefix does, and the
    CLI/registry report already calls that source ``skillhub``; reuse that id
    here so promotion and the reported row agree.
    """

    if listing.source.identifier.startswith(f"{SKILLHUB_ADAPTER}:"):
        return SKILLHUB_ADAPTER
    return listing.source.adapter.value


def _row(listing: Listing) -> dict[str, Any]:
    """The compact search row: the discovery fields, nothing more."""

    return {
        "id": listing.id,
        "kind": listing.kind.value,
        "name": listing.name,
        "summary": listing.summary,
        "tags": list(listing.tags),
        "version": listing.version,
        "adapter": _ordering_adapter(listing),
        # Operationally installable: SkillHub metadata-only rows have no
        # artifact (strict is_installable is false) but the install entry point
        # fulfils them through the hub's skillhub source, so the GUI must show
        # the install action.  Linkee and other citations stay false.
        "installable": contracts.is_operationally_installable(listing),
        # SPEC-006 §1 / ADR 0005: carry the full i18n map so the GUI localizes
        # cards client-side with the same helper as the info drawer.  name and
        # summary stay the base fields (fallback + search haystack).
        "i18n": {tag: dict(fields) for tag, fields in sorted(listing.i18n.items())},
    }


def _category_facet(listings: Sequence[Listing]) -> list[dict[str, Any]]:
    """Count the canonical category codes the kind scope offers.

    SPEC-006 §1 addendum: the GUI's category axis is an index-time
    ``extra.category`` value, so the search response carries the facet that
    axis renders.  Counts describe the whole kind-scoped catalog -- before the
    ``category`` filter, the query match and the ``limit`` cut -- so a code
    whose members all sort past the page boundary still reports its real
    count, and the axis does not flicker while a query is typed.

    Raw catalog values are free text (division tags, localized labels, whole
    sentences, codes of the other axis), so every row goes through the same
    :func:`opensquilla.market.categories.normalize_category` the ``category``
    filter uses: the facet only ever ships canonical codes.  The skill axis is
    the official SkillHub 13 categories and a value that folds to no bucket
    lands in ``91-Other``; only the explicit ``91-Other`` bucket exists (the old
    ``90-Uncategorized`` bucket is gone, so missing metadata is classified from
    the row's own name/summary/tags before it can reach it).  The codes are
    emitted in the official taxonomy order rather than alphabetical, so the GUI
    chips match the official market's order.
    """

    counts: dict[str, int] = {}
    kinds = {item.kind.value for item in listings}
    scope = kinds.pop() if len(kinds) == 1 else ""
    for item in listings:
        code = _category_for_listing(item)
        counts[code] = counts.get(code, 0) + 1
    ordered = [code for code in categories.category_order(scope) if code in counts]
    ordered.extend(code for code in sorted(counts) if code not in ordered)
    return [{"code": code, "count": counts[code]} for code in ordered]


def search_listings(
    query: str,
    *,
    kind: str = "",
    category: str = "",
    limit: int = SEARCH_LIMIT_DEFAULT,
    catalog_path: Path | None = None,
    listings: Sequence[Listing] | None = None,
    priorities: Mapping[str, int] | None = None,
) -> ReadOperationResult:
    """Search the built index by name / tags / summary / profession substring.

    Matching is case-folded substring across the base fields and the localized
    name/summary/profession tables (SPEC-006 §1);
    ``kind`` restricts to one listing kind; the result is ordered by source
    priority first (the SkillHub official market sorts ahead of every other
    adapter when ``priorities``/the registry promote it), then by ``id`` so two
    runs over the same snapshot print the same sequence.  ``total`` counts
    every match and ``data`` is cut at ``limit`` (SPEC-005 T7: 50 by default).
    ``category`` (additive, default empty) restricts to rows whose
    ``extra.category`` folds to it through
    :func:`opensquilla.market.categories.normalize_category` -- the same fold
    the facet uses, so a canonical code behaves exactly as the GUI chip does
    and ``total`` always equals that code's facet count; it filters *before*
    the ``limit`` cut, so a category whose members sit past the page boundary
    still reports its real ``total`` and ships its rows.  An unknown or
    empty-match category is a successful empty result, not an error.
    ``categories`` (additive) is the facet beside ``total``/``data``: the
    canonical category codes of the kind-scoped catalog with their counts,
    ordered by code and counted before both the ``category`` filter and the
    ``limit`` cut, so the GUI axis is driven by catalog data rather than a
    client-side code table.  Every row of the scope is counted exactly once
    (``91-Other`` when nothing in the row's own metadata classifies), so the
    counts add up to the scope total.
    ``listings`` lets a test hand rows directly without touching disk.
    """

    needle = (query or "").casefold()
    diagnostics: list[Diagnostic] = []
    if listings is None:
        _catalog, rows, read_diagnostics, failure = load_catalog(catalog_path)
        if failure is not None:
            failure.operation = "search"
            return failure
        listings = rows
        diagnostics.extend(read_diagnostics)
    if kind:
        known = {member.value for member in ListingKind}
        if kind not in known:
            diagnostics.append(
                Diagnostic(
                    "SEARCH_KIND_INVALID",
                    f"kind must be one of {'|'.join(sorted(known))} (got {kind!r}).",
                    severity="error",
                    phase="CATALOG",
                    field="kind",
                )
            )
            return ReadOperationResult(
                success=False, operation="search", diagnostics=diagnostics
            )
        listings = [item for item in listings if item.kind.value == kind]
    # The facet describes the kind scope the caller asked for (the union of
    # all kinds when ``kind`` is empty), before any row filter narrows it.
    facet = _category_facet(listings)
    if category:
        # SPEC-006 §1 addendum: the GUI's category axis is an index-time
        # ``extra.category`` code.  Filter here, before ``limit`` cuts the
        # page, so category counts and rows describe the whole catalog rather
        # than the first page of an unfiltered result (the empty-category bug:
        # members past row 50 never reached the client-side filter).
        # Both sides go through ``normalize_category``, the same fold the
        # facet applies, so a filter's ``total`` always equals that code's
        # facet count (and a raw alias in the filter answers the bucket it
        # folds into).  ``resolve_category`` validates the key first: a value
        # that folds to nothing is an empty match, never a hit on 91-Other.
        wanted = categories.resolve_category(kind, category)
        listings = (
            [
                item
                for item in listings
                if _category_for_listing(item) == wanted
            ]
            if wanted is not None
            else []
        )
    matches: list[dict[str, Any]] = []
    for listing in listings:
        if needle:
            haystacks = [listing.name, listing.summary, *listing.tags]
            # ADR 0005: also match the localized name/summary/profession so a
            # zh query finds listings whose base fields are English (experts
            # are searchable by their direction/role title).
            for table in listing.i18n.values():
                for field_name in ("name", "summary", "profession"):
                    value = table.get(field_name)
                    if isinstance(value, str) and value:
                        haystacks.append(value)
            if not any(needle in str(value).casefold() for value in haystacks):
                continue
        matches.append(_row(listing))
    matches.sort(
        key=lambda row: (
            -contracts.source_priority(row["adapter"], priorities=priorities),
            row["id"],
        )
    )
    total = len(matches)
    shown = matches if limit < 0 else matches[:limit]
    message = f"{total} match(es)" + (
        f", showing {len(shown)}" if total > len(shown) else ""
    )
    return ReadOperationResult(
        success=True,
        operation="search",
        message=message,
        data=shown,
        diagnostics=diagnostics,
        total=total,
        categories=facet,
    )


# ---------------------------------------------------------------------------
# info (SPEC-006 §1: raw entry + risk markers + source resolution preview)
# ---------------------------------------------------------------------------


def _source_resolution_preview(listing: Listing) -> dict[str, Any]:
    """Where an install of this listing would resolve (SPEC-004 §4 preview).

    Shares :func:`contracts.select_source` with the write path, so the preview
    cannot drift from what an install actually resolves: a cite artifact streams
    a pinned tree through the hub's ``github`` source at the commit in the ref;
    a bundle resolves through the source id the write path would pick.  The
    revision/digest fields below are presentation only.
    """

    artifact = listing.artifact
    source_id, resolved = contracts.select_source(listing)
    identifier = resolved or listing.source.identifier
    if artifact is not None and artifact.mode is contracts.ArtifactMode.CITE:
        ref = artifact.ref or ""
        revision = ref.split("@", 1)[1].split(":", 1)[0] if "@" in ref else ""
        return {
            "source": source_id,
            "identifier": identifier,
            "revision": revision,
            "digest": artifact.sha256,
            "digestMode": "tree",
        }
    return {
        "source": source_id,
        "identifier": identifier,
        "revision": listing.version or "",
        "digest": (artifact.sha256 if artifact is not None else ""),
        "digestMode": "artifact",
    }


def _risk_markers(listing: Listing) -> list[str]:
    """The SPEC-005 §3 confirmation triggers an install would hit (advisory).

    Thin delegate to the shared :func:`contracts.risk_triggers` (the write-path
    gate's authority), computed read-only so ``sq market info`` can warn before
    an attempt -- it never replaces the gate itself.
    """

    return contracts.risk_triggers(listing)


def info_listing(
    listing_id: str,
    *,
    catalog_path: Path | None = None,
    listings: Sequence[Listing] | None = None,
) -> ReadOperationResult:
    """One listing: the raw entry (I3 verbatim) + risk markers + resolution."""

    diagnostics: list[Diagnostic] = []
    if listings is None:
        _catalog, rows, read_diagnostics, failure = load_catalog(catalog_path)
        if failure is not None:
            failure.operation = "info"
            return failure
        listings = rows
        diagnostics.extend(read_diagnostics)
    for listing in listings:
        if listing.id == listing_id:
            info = {
                "riskMarkers": _risk_markers(listing),
                "sourceResolution": _source_resolution_preview(listing),
                "installable": contracts.is_operationally_installable(listing),
            }
            if listing.kind in (ListingKind.EXPERT, ListingKind.TEAM):
                # SPEC-008 §9.4: offline-computable activation preview.
                from opensquilla.market import agent_install

                info["activationPreview"] = agent_install.activation_preview(listing)
            return ReadOperationResult(
                success=True,
                operation="info",
                message=f"{listing.id} ({listing.kind.value})",
                item=listing.to_payload(),
                data=[info],
                diagnostics=diagnostics,
                total=1,
            )
    diagnostics = diagnostics + [
        Diagnostic(
            "LISTING_NOT_FOUND",
            f"No listing {listing_id!r} in the market index.",
            severity="error",
            phase="CATALOG",
            field="id",
        )
    ]
    return ReadOperationResult(
        success=False, operation="info", diagnostics=diagnostics
    )


# ---------------------------------------------------------------------------
# Source registry (SPEC-006 §1 ``--add-tap``; ADR 0004 explicit entries)
# ---------------------------------------------------------------------------


def _home_or_none() -> Path | None:
    from opensquilla.market.home import opensquilla_home

    try:
        return opensquilla_home()
    except Exception:  # pragma: no cover - defensive: surfaces report, not crash
        return None


def market_sources_path() -> Path:
    """``<market home>/market/sources.json`` — the user's source registry file.

    The adapters resolve the SAME file through
    :func:`opensquilla.market.home.market_home` (``OPEN_SQUILLA_HOME`` wins,
    else the state home), so a registry written by one surface is always
    visible to the other regardless of which environment variable is set.
    """

    home = _home_or_none()
    if home is None:
        raise RuntimeError("no opensquilla home could be resolved for the source registry")
    return home / _SOURCES_RELATIVE


def _read_sources_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_sources_file(path: Path, payload: Mapping[str, Any]) -> None:
    """Atomically replace the registry file (tmp + fsync + rename)."""

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def register_tap(owner_repo: str, *, commit: str = "") -> Path:
    """Add ``--add-tap owner/repo`` to the registry (SPEC-006 §1).

    Creates the file with the ``tap`` table when missing and writes
    ``{"owner/repo": {"commit": "<40-hex>" | ""}}``.  Idempotent: re-adding a
    tap updates its commit pin; every other entry survives untouched.
    """

    if not _OWNER_REPO_RE.match(owner_repo or ""):
        raise ValueError(f"--add-tap expects owner/repo, got {owner_repo!r}")
    if commit and not _HEX40_RE.match(commit):
        raise ValueError(f"tap commit must be a 40-hex sha, got {commit!r}")
    path = market_sources_path()
    payload = _read_sources_file(path)
    taps = payload.get("tap")
    if not isinstance(taps, dict):
        taps = {}
    existing = taps.get(owner_repo)
    entry = dict(existing) if isinstance(existing, dict) else {}
    entry["commit"] = commit
    taps[owner_repo] = entry
    payload["tap"] = taps
    _write_sources_file(path, payload)
    return path


def _table(payload: Mapping[str, Any], name: str) -> dict[str, Any]:
    table = payload.get(name)
    return table if isinstance(table, dict) else {}


def register_agency(
    spec: str,
    *,
    granularity: str = "file",
    resolver: Any = None,
) -> Path:
    """Add ``--add-agency owner/repo[@ref]`` to the registry (phase B).

    The ref is pinned to a 40-hex commit *now*: a 40-hex ref is stored as-is,
    any other ref (a branch, a tag, or the default branch when no ``@ref`` is
    given) is resolved through ``resolver`` -- the injectable HTTPS transport
    by default.  Later builds therefore cite the exact revision without ever
    needing the network.  Idempotent: re-registering the same ``owner/repo``
    replaces only that entry, and every other table survives untouched.
    """

    granularity = (granularity or "").strip().lower() or "file"
    if granularity not in ("file", "repo"):
        raise ValueError(
            f"--agency-granularity must be file or repo, got {granularity!r}"
        )
    repo, _, ref = (spec or "").strip().partition("@")
    if not _OWNER_REPO_RE.match(repo):
        raise ValueError(f"--add-agency expects owner/repo[@ref], got {spec!r}")
    ref = ref.strip()
    if ref and not _HEX40_RE.match(ref):
        if not _AGENCY_REF_RE.match(ref) or ".." in ref.split("/"):
            raise ValueError(f"agency ref must be a sha, branch or tag, got {ref!r}")
    if _HEX40_RE.match(ref):
        commit = ref
    else:
        resolve = resolver if callable(resolver) else default_agency_commit_resolver
        commit, error = resolve(repo, ref)
        if error or not _HEX40_RE.match(str(commit or "")):
            raise ValueError(
                f"--add-agency could not pin {spec!r}: {error or 'no 40-hex commit'}"
            )
    path = market_sources_path()
    payload = _read_sources_file(path)
    agency = _table(payload, "agency")
    existing = agency.get(repo)
    entry = dict(existing) if isinstance(existing, dict) else {}
    entry["commit"] = commit
    entry["granularity"] = granularity
    agency[repo] = entry
    payload["agency"] = agency
    _write_sources_file(path, payload)
    return path


def register_skill_pack(name: str, root: str | Path) -> Path:
    """Add ``--add-skill-pack NAME=PATH`` to the registry (phase B).

    ``NAME`` must be a plain identifier (letters, digits, ``.``, ``_``, ``-``)
    and ``PATH`` an existing local directory of ``*.zip`` packs.  Idempotent:
    re-registering a name updates only its root.
    """

    clean = (name or "").strip()
    if not _SKILL_PACK_NAME_RE.match(clean):
        raise ValueError(
            "--add-skill-pack expects a 1-64 char name of letters, digits, "
            f"'.', '_' or '-', got {name!r}"
        )
    raw = str(root or "").strip()
    if not raw:
        raise ValueError("--add-skill-pack expects NAME=PATH, got an empty path")
    directory = Path(raw).expanduser()
    if not directory.is_dir():
        raise ValueError(f"--add-skill-pack root is not a directory: {raw!r}")
    directory = directory.resolve()
    path = market_sources_path()
    payload = _read_sources_file(path)
    packs = _table(payload, "skill_pack")
    existing = packs.get(clean)
    entry = dict(existing) if isinstance(existing, dict) else {}
    entry["root"] = str(directory)
    packs[clean] = entry
    payload["skill_pack"] = packs
    _write_sources_file(path, payload)
    return path


#: One injected Linkee detail fetcher: ``fetch(uuid, locale)`` returns
#: ``(snapshot, error)``.  The surfaces layer passes the stdlib-HTTPS
#: implementation; tests pass a fake and never touch a socket.
LinkeeDetailFetcher = Callable[[str, str], tuple[Mapping[str, Any] | None, str]]


def _default_linkee_fetcher(uuid: str, locale: str) -> tuple[Mapping[str, Any] | None, str]:
    return linkee_http.fetch_detail_via_https(
        uuid, locale=locale, fetched_at=_utc_stamp()
    )


def register_linkee(
    ref: str,
    *,
    locale: str = linkee_http.DEFAULT_LOCALE,
    fetcher: LinkeeDetailFetcher | None = None,
    fetched_at: str = "",
) -> Path:
    """Register one Linkee capability snapshot (``sq market add-linkee``).

    ``ref`` must be a single capability UUID or an ``https://linkee.ac.cn``
    detail URL; the fetch happens **once**, through the injected ``fetcher``
    (the stdlib HTTPS getter by default), and only a fully normalised
    snapshot is written to the ``linkee`` table.  A fetch failure raises
    before the registry is read, so a failed registration can never leave a
    half-written snapshot behind.  Re-registering the same UUID is
    idempotent: only that entry is replaced, every other table survives.
    """

    uuid, error = linkee_http.parse_capability_ref(ref)
    if error:
        raise ValueError(
            "add-linkee expects one Linkee UUID or https://linkee.ac.cn "
            f"detail URL: {error}"
        )
    fetch = fetcher if callable(fetcher) else _default_linkee_fetcher
    try:
        snapshot, error = fetch(uuid, locale)
    except Exception as exc:  # noqa: BLE001 - surfaces report, never crash
        raise ValueError(
            "Linkee detail fetch failed: unexpected {} ({})".format(
                type(exc).__name__, uuid
            )
        ) from exc
    if error:
        raise ValueError(f"Linkee detail fetch failed: {error}")
    if not isinstance(snapshot, Mapping):
        raise ValueError("Linkee detail fetch failed: invalid-payload (no snapshot)")
    entry = dict(snapshot)
    stamp = fetched_at or str(entry.get("fetchedAt") or "") or _utc_stamp()
    entry["uuid"] = uuid
    entry["locale"] = locale
    entry["fetchedAt"] = stamp
    path = market_sources_path()
    payload = _read_sources_file(path)
    linkee = _table(payload, "linkee")
    linkee[uuid] = entry
    payload["linkee"] = linkee
    _write_sources_file(path, payload)
    return path


def remove_linkee(ref: str) -> Path:
    """Remove one registered Linkee snapshot (``sq market remove-linkee``).

    The registry is rewritten atomically once; a UUID that is not registered
    raises ``ValueError`` without touching the file.
    """

    uuid, error = linkee_http.parse_capability_ref(ref)
    if error:
        raise ValueError(
            "remove-linkee expects one Linkee UUID or https://linkee.ac.cn "
            f"detail URL: {error}"
        )
    path = market_sources_path()
    payload = _read_sources_file(path)
    linkee = _table(payload, "linkee")
    if uuid not in linkee:
        raise ValueError(f"no Linkee entry registered for {uuid}")
    del linkee[uuid]
    payload["linkee"] = linkee
    _write_sources_file(path, payload)
    return path


def _tap_entries(payload: Mapping[str, Any]) -> dict[str, Any]:
    taps = payload.get("tap")
    return taps if isinstance(taps, dict) else {}


def _local_entries(payload: Mapping[str, Any]) -> dict[str, Any]:
    local = payload.get("local")
    return local if isinstance(local, dict) else {}


def _linkee_entries(payload: Mapping[str, Any]) -> dict[str, Any]:
    linkee = payload.get("linkee")
    return linkee if isinstance(linkee, dict) else {}


class _CuratedTapSource(TapSource):
    """A default tap that drops rows whose license grants no use right.

    A default source is curated by this product, so a row with no license text
    must not look installable: the drop is reported as an ``info`` diagnostic
    (with the ids) rather than silently shrinking the source, and the remaining
    Apache-2.0 rows keep their own citation and license attribution.
    """

    def __init__(
        self,
        owner_repo: str,
        *,
        commit: str,
        fetcher: Any,
        excluded_ids: Sequence[str],
        reason: str,
    ) -> None:
        super().__init__(owner_repo, commit=commit, fetcher=fetcher)
        self._excluded_ids = frozenset(str(item) for item in excluded_ids)
        self._exclusion_reason = reason

    def discover_result(self) -> DiscoveryResult:
        result = super().discover_result()
        if not self._excluded_ids or not result.drafts:
            return result
        kept = [
            draft
            for draft in result.drafts
            if draft.listing.id not in self._excluded_ids
        ]
        dropped = sorted(
            draft.listing.id
            for draft in result.drafts
            if draft.listing.id in self._excluded_ids
        )
        if not dropped:
            return result
        note = Diagnostic(
            "TAP_ROW_EXCLUDED",
            f"{len(dropped)} skill(s) of {self.id} carry no license and are "
            "excluded from the index",
            severity="info",
            phase="SOURCE",
            path=self.id,
            hint=self._exclusion_reason,
            details={"excluded": dropped},
        )
        audit = dict(result.audit)
        audit["excluded"] = dropped
        audit["listed"] = len(kept)
        return DiscoveryResult(
            self.id,
            kept,
            audit,
            [*result.diagnostics, note],
            ok=result.ok,
            partial=result.partial,
        )


def _tap_source(repo: str, commit: str, fetcher: Any) -> Any:
    """Build the tap adapter for ``repo``, curating the default entries."""

    excluded = DEFAULT_TAP_EXCLUDED_SKILLS.get(repo)
    if excluded:
        return _CuratedTapSource(
            repo,
            commit=commit,
            fetcher=fetcher,
            excluded_ids=excluded,
            reason=DEFAULT_TAP_EXCLUSION_REASON,
        )
    return TapSource(repo, commit=commit, fetcher=fetcher)


def unresolvable_tap_fetcher(
    owner_repo: str, commit: str
) -> tuple[list[tuple[str, str]], str]:
    """The transport-less fetcher: every tap fails as ``unreachable``.

    SPEC-002 §4 keeps all network I/O behind the injectable
    ``TapTreeFetcher``; the read surface ships no default transport, so an
    un-fed tap reports SOURCE_UNAVAILABLE partial instead of pretending the
    repository is empty.
    """

    return [], "unreachable (no tap transport configured; SPEC-002 §4: surfaces inject)"


def configured_sources(
    *,
    source_roots: Sequence[str] = (),
    add_taps: Sequence[str] = (),
    include_bundled: bool = True,
    tap_fetcher: Any = None,
    agency_blob_fetcher: Any = None,
    brand_lexicon: Any = None,
    registry: Mapping[str, Any] | None = None,
    include_skillhub: bool = True,
    skillhub_http_get: Any = None,
    include_default_taps: bool = True,
) -> tuple[list[Any], list[str]]:
    """Translate the surface arguments into adapter instances.

    ``source_roots`` (CLI ``--source``) and ``add_taps`` (CLI ``--add-tap``)
    are the ADR-0004 explicit entries; everything else comes from the user's
    registry file (or an injected ``registry`` mapping).  ``tap_fetcher`` is
    the transport injectable (``TapTreeFetcher``) the caller provides -- this
    module never touches the network itself.  ``agency_blob_fetcher`` is the
    matching blob injectable for ``file``-granularity agency sources; with it
    unset those sources report SOURCE_UNAVAILABLE instead of guessing file
    contents.

    The phase-B ``agency``/``skill_pack`` registry tables are read here too.
    Both default to empty, so a registry without them yields exactly the
    phase-A source list (and the same default catalog fingerprint).

    SkillHub is the exception: it is the preferred official cloud market, so
    its adapter is on by default (``include_skillhub=False`` is the
    ``--no-skillhub`` offline switch, and the registry ``skillhub`` table can
    disable or re-bound it).  ``skillhub_http_get`` is its transport injectable
    (``sources.skillhub_http.HttpGetter``) so tests never touch the network.

    The official ``anthropics/skills`` tap is a default *pinned* entry: it
    carries a 40-hex commit and only joins when a tap transport was injected
    (``include_default_taps=False`` restricts a build to explicitly named
    sources).

    Returns ``(sources, unresolved)``: a tap without a 40-hex commit pin can
    never resolve (SPEC-001 I4 requires cite refs to carry the exact commit),
    so it is reported instead of silently built as an empty tree.  The same
    list carries prefixed registry ids (``agency:owner/repo`` /
    ``skillpack:name``) for phase-B entries lacking a usable pin or root.
    """

    sources: list[Any] = []
    if include_bundled:
        sources.append(BundledSource())
    for raw in source_roots:
        root = Path(str(raw)).expanduser()
        # Keep an explicit missing root on the LocalSource (its own
        # discover_result reports SOURCE_UNAVAILABLE against local:<name>);
        # the pre-build probe in :func:`build_index` drops it from the build.
        sources.append(LocalSource(root, brand_lexicon=brand_lexicon))
    if registry is None:
        try:
            registry = _read_sources_file(market_sources_path())
        except RuntimeError:
            registry = {}
    for name, entry in _local_entries(registry).items():
        root_raw = str(entry.get("root") or "") if isinstance(entry, dict) else ""
        root = Path(root_raw) if root_raw else None
        # L-CURATED (SPEC-007 §8): the source-level exclude_ids list rides
        # beside root in the user's registry; absent/empty ⇒ no-op.
        exclude_raw = entry.get("exclude_ids") if isinstance(entry, dict) else None
        exclude_ids = (
            [str(item) for item in exclude_raw]
            if isinstance(exclude_raw, (list, tuple))
            else []
        )
        sources.append(LocalSource(root, brand_lexicon=brand_lexicon, exclude_ids=exclude_ids))
    pending_taps: list[tuple[str, str]] = []
    for repo in add_taps:
        pending_taps.append((str(repo), ""))
    # Official Anthropic skills corpus (metadata + citation only): a default
    # pinned tap, so the first build already carries the upstream source.  It
    # still needs a tap transport -- a surface without one reports the tap as
    # SOURCE_UNAVAILABLE instead of promising a network fetch it cannot make.
    if include_default_taps and callable(tap_fetcher):
        for repo, commit in DEFAULT_TAP_SOURCES:
            pending_taps.append((repo, commit))
    for repo, entry in _tap_entries(registry).items():
        commit = str(entry.get("commit") or "") if isinstance(entry, dict) else ""
        pending_taps.append((str(repo), commit))
    fetcher = tap_fetcher if callable(tap_fetcher) else unresolvable_tap_fetcher
    seen: set[str] = set()
    unpinned: list[str] = []
    for repo, commit in pending_taps:
        if repo in seen or not _OWNER_REPO_RE.match(repo):
            continue
        seen.add(repo)
        if not _HEX40_RE.fullmatch(commit):
            unpinned.append(repo)
            continue
        sources.append(_tap_source(repo, commit, fetcher))
    adapters, unresolved_registry = registered_adapters(
        registry,
        fetcher=fetcher,
        blob_fetcher=agency_blob_fetcher,
        skillhub_http_get=skillhub_http_get,
        # SPEC-002 §4: this surface performs no network I/O of its own, so the
        # SkillHub adapter joins the default source list when the caller injects
        # its transport (the CLI passes the HTTPS getter).  ``--no-skillhub``
        # still removes it explicitly.
        include_skillhub=include_skillhub and callable(skillhub_http_get),
    )
    # Priority order: the official cloud market first, then the rest in the
    # order the surfaces declared them (bundled/local/taps/phase-B adapters).
    sources.extend(adapters)
    sources.sort(key=lambda source: -getattr(source, "priority", 0))
    return sources, [*unpinned, *unresolved_registry]


# ---------------------------------------------------------------------------
# sources (SPEC-006 §1: adapters + last build time; only registered entries)
# ---------------------------------------------------------------------------


def sources_report(
    *,
    catalog_path: Path | None = None,
    registry: Mapping[str, Any] | None = None,
) -> ReadOperationResult:
    """The ``sq market sources`` table: adapters, pins, and the last build time.

    Lists the *registered* entries only (ADR 0004: a local root appears
    because the user registered it, never because something defaulted it in),
    plus the bundled source's availability and the last build stamp read from
    the catalog envelope.
    """

    if registry is None:
        try:
            registry = _read_sources_file(market_sources_path())
        except RuntimeError:
            registry = {}
    index_path = Path(catalog_path) if catalog_path is not None else default_index_path()
    built, _rows, _diags, _failure = load_catalog(index_path)
    last_build = built.generated_at if built is not None else ""
    diagnostics: list[Diagnostic] = []
    if built is None:
        diagnostics.append(
            Diagnostic(
                "MARKET_INDEX_UNAVAILABLE",
                "No market index has been built yet; last build time is unknown.",
                severity="warning",
                phase="CATALOG",
                blocking=False,
                hint="sq market index build",
            )
        )
    rows: list[dict[str, Any]] = []
    bundled_root = BundledSource().root
    rows.append(
        {
            "adapter": "bundled",
            "id": "bundled",
            "detail": bundled_root.as_posix(),
            "registered": True,
            "available": bundled_root.is_dir(),
        }
    )
    # The official cloud market is a default source, so it is visible even with
    # an untouched registry: the row carries the effective bounds and whether
    # the registry switched it off.
    skillhub_entry = registry.get("skillhub") if isinstance(registry, Mapping) else None
    skillhub = SkillHubSource.from_registry(
        skillhub_entry if isinstance(skillhub_entry, Mapping) else None
    )
    skillhub_options = skillhub.options
    skillhub_detail = (
        f"{skillhub_options.base_url} (priority {skillhub_options.priority}, "
        f"{len(skillhub_options.categories)} categor{'y' if len(skillhub_options.categories) == 1 else 'ies'}, "
        f"top {skillhub_options.per_category or 'all'}/category, "
        f"page_size {skillhub_options.page_size or 'all'}, "
        f"max_pages {skillhub_options.max_pages or 'all'})"
    )
    if not skillhub.enabled:
        skillhub_detail = f"{skillhub_detail} — disabled in registry"
    rows.append(
        {
            "adapter": SKILLHUB_ADAPTER,
            "id": "skillhub",
            "detail": skillhub_detail,
            "registered": skillhub.enabled,
            "available": skillhub.enabled,
        }
    )
    for name, entry in sorted(_local_entries(registry).items()):
        root_raw = str(entry.get("root") or "") if isinstance(entry, dict) else ""
        root = Path(root_raw) if root_raw else None
        rows.append(
            {
                "adapter": "local",
                "id": f"local:{name}",
                "detail": root_raw,
                "registered": True,
                "available": bool(root is not None and root.is_dir()),
            }
        )
    # Default taps and registry taps share one table: a registry entry for the
    # same repository overrides the default commit.
    tap_pins: dict[str, str] = dict(DEFAULT_TAP_SOURCES)
    for repo, entry in _tap_entries(registry).items():
        tap_pins[str(repo)] = str(entry.get("commit") or "") if isinstance(entry, dict) else ""
    for repo, commit in sorted(tap_pins.items()):
        rows.append(
            {
                "adapter": "tap",
                "id": f"tap:{repo}",
                "detail": commit,
                "registered": True,
                "available": bool(_HEX40_RE.match(commit)),
            }
        )
    for repo, entry in sorted(_table(registry, "agency").items()):
        record = entry if isinstance(entry, dict) else {}
        commit = str(record.get("commit") or "")
        granularity = str(record.get("granularity") or "file")
        rows.append(
            {
                "adapter": AGENCY_ADAPTER,
                "id": f"agency:{repo}",
                "detail": f"{commit} ({granularity})" if commit else "(no pinned commit)",
                "registered": True,
                "available": bool(_HEX40_RE.match(commit)),
            }
        )
    for name, entry in sorted(_table(registry, "skill_pack").items()):
        root_raw = str(entry.get("root") or "") if isinstance(entry, dict) else ""
        root = Path(root_raw).expanduser() if root_raw else None
        rows.append(
            {
                "adapter": SKILL_PACK_ADAPTER,
                "id": f"skillpack:{name}",
                "detail": root_raw,
                "registered": True,
                "available": bool(root is not None and root.is_dir()),
            }
        )
    for uuid, entry in sorted(_linkee_entries(registry).items()):
        snapshot = entry if isinstance(entry, dict) else {}
        name = str(snapshot.get("name") or "").strip()
        rows.append(
            {
                "adapter": "linkee",
                "id": f"linkee:{uuid}",
                "detail": name or "(snapshot)",
                "registered": True,
                "available": bool(name or snapshot.get("summary")),
            }
        )
    item: dict[str, Any] = {
        "lastBuild": last_build,
        "builder": built.builder if built is not None else BUILDER,
        "catalogId": built.catalog_id if built is not None else "",
        "listings": built.listing_count if built is not None else 0,
    }
    return ReadOperationResult(
        success=True,
        operation="sources",
        message=f"{len(rows)} source(s) registered; last build: {last_build or 'never'}",
        data=rows,
        item=item,
        diagnostics=diagnostics,
        total=len(rows),
    )


# ---------------------------------------------------------------------------
# index build (SPEC-006 §1: the read surface's only write — the snapshot)
# ---------------------------------------------------------------------------


def _discover_failure(source: Any) -> str:
    """Probe one configured source before the build (SPEC-002 §4 partial).

    ``LocalSource._iter_records`` raises on a missing or unreadable root
    inside ``build_catalog`` — too deep to catch there (the builder is read-only from
    this surface) — so the read surface asks each source ``discover_result()``
    first: anything failing (or without a root) is reported and dropped from
    the build instead of aborting it.  The probe is pure filesystem I/O — no
    network — so double discovery costs nothing a build wouldn't pay anyway.
    """

    try:
        result = source.discover_result()
    except Exception:  # pragma: no cover - defensive: LocalSource raise path
        return "unavailable"
    if getattr(result, "ok", True) is False:
        return "unavailable"
    return ""


def _unresolved_diagnostics(entries: Sequence[str]) -> list[Diagnostic]:
    """One diagnostic per registered entry that has no usable pin or root."""

    diagnostics: list[Diagnostic] = []
    for entry in entries:
        if ":" in entry:
            # Prefixed phase-B id (agency:owner/repo / skillpack:name).
            diagnostics.append(
                Diagnostic(
                    "SOURCE_UNAVAILABLE",
                    f"Registered source {entry} has no usable pin or root; "
                    "SPEC-002 §4 keeps it out of the snapshot until it is "
                    "registered again with a resolvable value.",
                    severity="warning",
                    phase="SOURCE",
                    blocking=False,
                    path=entry,
                )
            )
            continue
        diagnostics.append(
            Diagnostic(
                "SOURCE_UNAVAILABLE",
                f"Tap {entry} has no commit pin; SPEC-001 I4 cites need the exact "
                "commit, so it was skipped (pin it in the registry before the "
                "next build).",
                severity="warning",
                phase="SOURCE",
                blocking=False,
                path=f"tap:{entry}",
            )
        )
    return diagnostics


def build_index(
    *,
    source_roots: Sequence[str] = (),
    add_taps: Sequence[str] = (),
    out_dir: Path | None = None,
    include_bundled: bool = True,
    tap_fetcher: Any = None,
    agency_blob_fetcher: Any = None,
    brand_lexicon: Any = None,
    registry: Mapping[str, Any] | None = None,
    include_skillhub: bool = True,
    skillhub_http_get: Any = None,
    include_default_taps: bool = True,
    catalog_id: str = "local-market",
    generated_at: str = "",
) -> ReadOperationResult:
    """Run ``sq market index build``: discover, filter, atomically write.

    Delegates the whole pipeline to the SPEC-002 adapters
    (:func:`opensquilla.market.sources.build_catalog`); this function only
    assembles and probes the source list, picks the output directory,
    timestamps the snapshot and renders the SPEC-006 §3 human line (count
    line + partial sources).  A source-less run (nothing to build from) and an
    all-sources-failed run both leave the previous snapshot untouched (I5: no
    half product) and report ok=False naming the adapters.

    The official SkillHub market is a default source: pass its
    ``skillhub_http_get`` transport (the CLI wires the HTTPS getter) and the
    bounded per-category index is merged ahead of the other adapters;
    ``include_skillhub=False`` is the ``--no-skillhub`` offline switch.  The
    default pinned ``anthropics/skills`` tap behaves the same way: it joins
    when a tap transport is supplied, and ``include_default_taps=False``
    keeps a build to exactly the sources the caller named.
    """

    configured, unresolved_entries = configured_sources(
        source_roots=source_roots,
        add_taps=add_taps,
        include_bundled=include_bundled,
        tap_fetcher=tap_fetcher,
        agency_blob_fetcher=agency_blob_fetcher,
        brand_lexicon=brand_lexicon,
        registry=registry,
        include_skillhub=include_skillhub,
        skillhub_http_get=skillhub_http_get,
        include_default_taps=include_default_taps,
    )
    # ``unresolved_entries`` holds bare tap repos (phase A) and prefixed
    # phase-B ids (agency:owner/repo / skillpack:name); only the former needs
    # the "tap:" namespace when it is named in the report.
    unpinned = [
        entry if ":" in entry else f"tap:{entry}" for entry in unresolved_entries
    ]
    if not configured and not unpinned:
        return ReadOperationResult(
            success=False,
            operation="index.build",
            message=(
                "Nothing to build: no --source, no registered tap/local entry "
                "and the bundled source is disabled."
            ),
        )
    failed_probed: list[str] = []
    sources: list[Any] = []
    for source in configured:
        reason = _discover_failure(source)
        if reason:
            failed_probed.append(str(getattr(source, "id", "source")))
        else:
            sources.append(source)
    if not sources:
        all_failed = [*failed_probed, *unpinned]
        if not all_failed:
            return ReadOperationResult(
                success=False,
                operation="index.build",
                message="Nothing to build: no usable source was configured.",
            )
        return ReadOperationResult(
            success=False,
            operation="index.build",
            message=(
                f"Every source failed ({', '.join(all_failed)}); "
                "previous index untouched."
            ),
            diagnostics=[
                Diagnostic(
                    "SOURCE_UNAVAILABLE",
                    f"Source {name} failed before the build (SPEC-002 §4 partial).",
                    severity="error",
                    phase="SOURCE",
                    path=name,
                )
                for name in all_failed
            ],
            partial=True,
        )
    out = Path(out_dir) if out_dir is not None else default_index_path().parent
    stamp = generated_at or _utc_stamp()
    try:
        summary = build_catalog(
            sources, out, catalog_id=catalog_id, generated_at=stamp
        )
    except contracts.ContractViolation as exc:  # pragma: no cover - defensive
        return ReadOperationResult(
            success=False,
            operation="index.build",
            message="The assembled catalog breaks SPEC-001.",
            diagnostics=list(getattr(exc, "diagnostics", []) or []),
        )
    failed = [
        str(audit.get("source", "source"))
        for audit in summary.get("audits", [])
        if audit.get("ok") is False
    ] + failed_probed + unpinned
    partial = bool(failed)
    diagnostics = [
        Diagnostic(
            "SOURCE_UNAVAILABLE",
            f"Source {name} failed; the snapshot ships without it (SPEC-002 §4 partial).",
            severity="warning",
            phase="SOURCE",
            blocking=False,
            path=name,
        )
        for name in failed_probed
    ] + _unresolved_diagnostics(unresolved_entries)
    if summary.get("kept", 0) == 0 and failed:
        # Nothing survived and something failed: shipping an empty snapshot
        # would hide that (SPEC-002 §2.6 L-BROKEN: report, never disguise as
        # "no entries") — refuse and keep the previous index untouched.
        return ReadOperationResult(
            success=False,
            operation="index.build",
            message=count_line(summary)
            + f" — every source failed ({', '.join(failed)}); previous index untouched.",
            diagnostics=diagnostics,
            partial=True,
        )
    message = count_line(summary)
    if partial:
        message += f" — partial: failed source(s) {', '.join(failed)}"
    return ReadOperationResult(
        success=True,
        operation="index.build",
        message=message,
        item={
            "catalogId": catalog_id,
            "generatedAt": stamp,
            "kept": summary.get("kept", 0),
            "excluded": dict(summary.get("excluded") or {}),
            "outDir": out.as_posix(),
            "failedSources": failed,
            "builder": BUILDER,
        },
        data=[],
        diagnostics=diagnostics,
        partial=partial,
        total=int(summary.get("kept", 0)),
    )
