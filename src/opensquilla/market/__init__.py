"""Marketplace discoverability layer (SPEC-000 family).

This package holds the stable data contracts defined by SPEC-001: the
catalog envelope, the single listing model shared by every ``kind``
(ADR 0002), and the three fingerprint rules (SPEC-001 §5 S-A/S-B/S-C).
Adapters (SPEC-002), the install transaction (SPEC-004), and surfaces
(SPEC-006) build on these types; this module itself stays a stdlib-only
leaf so it can be imported from anywhere without creating cycles.
"""

from opensquilla.market.contracts import (
    Artifact,
    ArtifactMode,
    Catalog,
    Diagnostic,
    Listing,
    ListingKind,
    Provenance,
    Risk,
    SourceRef,
    compute_dir_struct_digest,
    compute_tree_sha256,
    is_installable,
    parse_catalog,
    parse_listing,
)

__all__ = [
    "Artifact",
    "ArtifactMode",
    "Catalog",
    "Diagnostic",
    "Listing",
    "ListingKind",
    "Provenance",
    "Risk",
    "SourceRef",
    "compute_dir_struct_digest",
    "compute_tree_sha256",
    "is_installable",
    "parse_catalog",
    "parse_listing",
]
