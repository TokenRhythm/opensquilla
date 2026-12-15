"""Source adapters for the OpenSquilla market (SPEC-002).

Three :class:`~opensquilla.market.sources.base.ListingSource` shapes —
``bundled`` (the shipped skill tree), ``tap`` (cite-only GitHub manifests)
and ``local`` (an explicit ``--source`` corpus with the three hard row
filters of SPEC-002 §2.6) — plus the index-build merge that turns their
drafts into one SPEC-001 catalog and the audit documents beside it.

The L-BRAND / L-BROKEN / L-DUPE rules live in :mod:`.local_filters` so a
new source format only needs a new mapper, not new filter code.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from opensquilla.market.sources.agency_agents import (
    AgencyAgentsSource,
    AgencyBlobFetcher,
)
from opensquilla.market.sources.base import (
    BUILDER,
    BundledSource,
    DiscoveryResult,
    DraftRecord,
    ListingDraft,
    LocalSource,
    TapSource,
    build_catalog,
    build_catalog_payload,
    coerce_record,
    count_line,
    discover_all,
    materialize_cite_ref,
    normalize_id,
    parse_csv_manifest,
    read_csv_manifest,
    source_root_from_config,
)
from opensquilla.market.sources.frontmatter import (
    FrontmatterError,
    parse_markdown_frontmatter,
    split_markdown_frontmatter,
)
from opensquilla.market.sources.github_transport import GitHubTransport, HttpGetter
from opensquilla.market.sources.linkee import LINKEE_ADAPTER, LinkeeSource
from opensquilla.market.sources.local_filters import (
    EMPTY_PROMPT_REF,
    BrandLexicon,
    Exclusion,
    FilterOutcome,
    RowView,
    apply_row_filters,
    brand_check,
    build_exclusion_report,
    dedupe_records,
    is_broken_row,
    load_brand_lexicon,
)
from opensquilla.market.sources.skill_pack import SkillPackSource
from opensquilla.market.sources.skillhub import (
    SKILLHUB_ADAPTER,
    SkillHubOptions,
    SkillHubSource,
)

__all__ = [
    "AGENCY_ADAPTER",
    "BUILDER",
    "LINKEE_ADAPTER",
    "SKILLHUB_ADAPTER",
    "SKILL_PACK_ADAPTER",
    "AgencyAgentsSource",
    "AgencyBlobFetcher",
    "FrontmatterError",
    "GitHubTransport",
    "HttpGetter",
    "LinkeeSource",
    "SkillHubOptions",
    "SkillHubSource",
    "SkillPackSource",
    "BrandLexicon",
    "BundledSource",
    "DiscoveryResult",
    "DraftRecord",
    "EMPTY_PROMPT_REF",
    "Exclusion",
    "FilterOutcome",
    "ListingDraft",
    "LocalSource",
    "RowView",
    "TapSource",
    "apply_row_filters",
    "brand_check",
    "build_catalog",
    "build_catalog_payload",
    "build_exclusion_report",
    "coerce_record",
    "count_line",
    "dedupe_records",
    "default_agency_commit_resolver",
    "discover_all",
    "is_broken_row",
    "load_brand_lexicon",
    "materialize_cite_ref",
    "normalize_id",
    "parse_csv_manifest",
    "parse_markdown_frontmatter",
    "registered_adapters",
    "registry_tables",
    "split_markdown_frontmatter",
    "read_csv_manifest",
    "source_root_from_config",
]


# ---------------------------------------------------------------------------
# Phase B: explicit, default-off registry wiring (SPEC-002 §4 opt-in entries)
# ---------------------------------------------------------------------------

AGENCY_ADAPTER = "agency_agents"
"""Adapter column for ``agency-agents`` repositories registered by the user."""

SKILL_PACK_ADAPTER = "skill_packs"
"""Adapter column for local ``<root>/*.zip`` skill packs registered by the user."""

_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_OWNER_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def registry_tables(
    registry: Mapping[str, Any] | None,
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    """Return the ``(agency, skill_pack)`` tables of one registry payload."""

    if not isinstance(registry, Mapping):
        return {}, {}
    agency = registry.get("agency")
    skill_pack = registry.get("skill_pack")
    return (
        agency if isinstance(agency, Mapping) else {},
        skill_pack if isinstance(skill_pack, Mapping) else {},
    )


def registered_adapters(
    registry: Mapping[str, Any] | None,
    *,
    fetcher: Any,
    blob_fetcher: Any = None,
    skillhub_http_get: Any = None,
    include_skillhub: bool = True,
) -> tuple[list[Any], list[str]]:
    """Build the adapters the registry's phase-B tables declare.

    ``registry`` is the parsed ``market/sources.json`` payload, so an absent
    or empty table yields ``([], [])``: the default source set -- and with it
    the default catalog fingerprint -- never changes just because the phase-B
    adapters exist.  Entries the user registered without a usable pin or root
    are skipped and named in the second item (``agency:owner/repo`` /
    ``skillpack:name``) so the build reports them instead of guessing a
    revision or silently building an empty source.

    SkillHub is the one source that is on by default: it is the official cloud
    market and carries the priority the search ordering honours.  The
    ``skillhub`` registry table can switch it off (``enabled: false``) or tune
    its bounds (``per_category`` / ``page_size`` / ``max_pages``); an untouched
    registry therefore still indexes the official market, while an explicit
    ``include_skillhub=False`` (``--no-skillhub``) keeps a build fully offline.
    """

    agency_entries, skill_pack_entries = registry_tables(registry)
    adapters: list[Any] = []
    unresolved: list[str] = []
    if include_skillhub:
        skillhub_entry = (
            registry.get("skillhub") if isinstance(registry, Mapping) else None
        )
        skillhub = SkillHubSource.from_registry(
            skillhub_entry if isinstance(skillhub_entry, Mapping) else None,
            http_get=skillhub_http_get,
        )
        if skillhub.enabled:
            adapters.append(skillhub)
    for owner_repo, entry in sorted(agency_entries.items()):
        record = entry if isinstance(entry, Mapping) else {}
        commit = str(record.get("commit") or "").strip()
        granularity = str(record.get("granularity") or "file").strip().lower()
        if granularity not in ("file", "repo"):
            granularity = "file"
        if not _OWNER_REPO_RE.match(str(owner_repo)) or not _HEX40_RE.match(commit):
            unresolved.append(f"agency:{owner_repo}")
            continue
        adapters.append(
            AgencyAgentsSource(
                str(owner_repo),
                commit=commit,
                fetcher=fetcher,
                blob_fetcher=blob_fetcher,
                granularity=granularity,
            )
        )
    for name, entry in sorted(skill_pack_entries.items()):
        record = entry if isinstance(entry, Mapping) else {}
        root_raw = str(record.get("root") or "").strip()
        if not root_raw or not Path(root_raw).expanduser().is_dir():
            unresolved.append(f"skillpack:{name}")
            continue
        adapters.append(SkillPackSource(root_raw))
    # Linkee is the third phase-B table: snapshots registered by the explicit
    # ``sq market add-linkee`` command.  No table ⇒ no adapter, so an untouched
    # registry keeps exactly the phase-A source list.
    linkee_entries = registry.get("linkee") if isinstance(registry, Mapping) else None
    if isinstance(linkee_entries, Mapping) and linkee_entries:
        adapters.append(LinkeeSource(linkee_entries))
    return adapters, unresolved


def default_agency_commit_resolver(owner_repo: str, ref: str = "") -> tuple[str, str]:
    """Resolve a branch/tag/default-branch ref to a pinned 40-hex commit.

    The only networked helper in this package and it is never on a default
    path: ``--add-agency`` calls it once at registration time to *pin* the
    sha, after which builds stay offline-addressable.  Returns
    ``(commit_sha, error)``; the token, when present, rides the transport's
    ``Authorization`` header and never appears in the returned error.
    """

    return GitHubTransport.with_default_https().resolve_commit(owner_repo, ref)
