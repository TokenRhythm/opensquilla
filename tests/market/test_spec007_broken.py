"""SPEC-007 §6 L-BROKEN: rows whose prompt body cannot be resolved are
excluded with an audit trail, never silently dropped — and a *source* that
cannot be resolved at all fails as SOURCE_UNAVAILABLE (SPEC-002 §2.6: a
missing source is never disguised as "no entries")."""

from __future__ import annotations

import shutil
from pathlib import Path, PurePosixPath

import pytest

from opensquilla.market.sources import LocalSource

CORPUS = Path(__file__).resolve().parent / "fixtures" / "corpus"


def test_broken_ids_absent_from_catalog(corpus_run):
    ground = corpus_run["ground"]
    ids = {listing["id"] for listing in corpus_run["listings"]}
    assert set(ground["broken_ids"]) & ids == set()


def test_broken_audit_lists_every_excluded_row(corpus_run):
    ground = corpus_run["ground"]
    entries = corpus_run["broken"]["entries"]
    assert {entry["id"] for entry in entries} == set(ground["broken_ids"])
    reasons = {entry["reason"] for entry in entries}
    assert reasons <= {"missing_ref", "unsafe_ref", "not_found"}
    assert any(entry["reason"] == "missing_ref" for entry in entries)
    assert any(entry["reason"] == "not_found" for entry in entries)


def test_brand_priority_over_broken(corpus_run):
    # twin rows are BOTH branded and broken-pointing: L-BRAND fires first,
    # so they appear in the brand audit only (SPEC-007 §4 rule priority).
    brand_ids = {entry["id"] for entry in corpus_run["brand"]["entries"]}
    broken_ids = {entry["id"] for entry in corpus_run["broken"]["entries"]}
    twins = {f"expert.twin-{n}" for n in (20, 21, 22)}
    assert twins <= brand_ids
    assert twins & broken_ids == set()


def test_unsafe_prompt_ref_is_broken_not_crash():
    from opensquilla.market.sources import coerce_record

    row = {
        "source": "rivercity-ledger",
        "id": "EscaperExpert",
        "displayName_zh": "越界专家",
        "displayName_en": "Escaper Expert",
        "desc_zh": "引用越出根目录的提示词文件。",
        "desc_en": "Prompt file escapes the corpus root.",
        "promptFile": "../../outside/secret.md",
        "visibility": "public",
        "expertType": "expert",
    }
    src = LocalSource(root=None, records=[coerce_record(row)])
    result = src.discover_result()
    ids = {draft.listing.id for draft in result.drafts}
    assert "expert.escaperexpert" not in ids
    assert result.audit["rules"]["broken"], "unsafe ref must land in the audit"
    entry = result.audit["rules"]["broken"][0]
    assert entry["reason"] == "unsafe_ref"


def test_missing_root_is_source_unavailable_not_empty(tmp_path):
    # SPEC-002 §2.6: an unresolvable source reports SOURCE_UNAVAILABLE.
    src = LocalSource(root=tmp_path / "no-such-corpus")
    result = src.discover_result()
    assert result.ok is False
    assert result.partial is not True
    codes = [diagnostic.code for diagnostic in result.diagnostics]
    assert "SOURCE_UNAVAILABLE" in codes
    phases = {diagnostic.phase for diagnostic in result.diagnostics}
    assert "SOURCE" in phases
    assert result.drafts == []


def test_materialize_missing_body_raises_source_unavailable(tmp_path):
    # resolve-time: a catalog built while the body existed, then the body
    # deleted — materializing the *built* draft must report
    # SOURCE_UNAVAILABLE (never "doesn't exist" / never a fake empty).
    from opensquilla.market.contracts import ContractViolationError
    from opensquilla.market.sources import (
        ListingDraft,
        LocalSource,
        build_catalog,
    )
    from opensquilla.market.sources.base import _parse_listing_payload

    ref = "plugins/general01/agents/core-00.md"
    root = tmp_path / "vanish-root"
    (root / "audit").mkdir(parents=True)
    shutil.copy(CORPUS / "experts.csv", root / "experts.csv")
    shutil.copy(
        CORPUS / "audit" / "brand-lexicon.json", root / "audit" / "brand-lexicon.json"
    )
    body = root / PurePosixPath(ref)
    body.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(CORPUS / PurePosixPath(ref), body)
    src = LocalSource(root=root)
    out = tmp_path / "out"
    summary = build_catalog(
        [src], out, catalog_id="vanish", generated_at="2026-11-17T00:00:00Z"
    )
    built = next(
        listing
        for listing in summary["catalog"]["listings_inline"]
        if listing["id"] == "expert.core-00"
    )
    assert built["artifact"]["sha256"], "build must stamp the body digest"
    body.unlink()  # post-build deletion (the resolve-time race)
    # The listing object keeps the stamped artifact; resolve-time re-checks
    # the file and must fail loudly.
    listing_obj, _ = _parse_listing_payload(built)
    assert listing_obj is not None and listing_obj.artifact is not None
    ref = listing_obj.artifact.ref
    with pytest.raises(ContractViolationError) as excinfo:
        src.materialize(ListingDraft(listing=listing_obj, record=None))
    assert excinfo.value.diagnostic.code == "SOURCE_UNAVAILABLE"
    assert excinfo.value.diagnostic.phase == "SOURCE"
    assert ref in excinfo.value.diagnostic.message
