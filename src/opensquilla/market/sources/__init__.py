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

__all__ = [
    "BUILDER",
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
    "discover_all",
    "is_broken_row",
    "load_brand_lexicon",
    "materialize_cite_ref",
    "normalize_id",
    "parse_csv_manifest",
    "read_csv_manifest",
    "source_root_from_config",
]
