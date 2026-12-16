"""SPEC-001 §8 unit tests for the catalog/listing data contracts.

One class of tests per invariant (I1–I5) plus the §3/§4/§5 field rules, the
installability predicate and the §6 adapter boundary.  Fixtures are the
synthetic ``demo.*`` documents -- SPEC-001 §8 requires the contract to be
testable without any corpus.
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from opensquilla.market import contracts  # noqa: E402
from opensquilla.market.contracts import (  # noqa: E402
    Catalog,
    ContractViolationError,
    Listing,
    ListingKind,
)

GOOD_LISTING: dict[str, Any] = {
    "id": "demo-skill",
    "kind": "skill",
    "name": "Demo Skill",
    "summary": "A synthetic skill used to exercise the SPEC-001 contract.",
    "source": {"adapter": "bundled", "identifier": "demo-skill"},
    "artifact": {
        "mode": "bundle",
        "url": "https://example.invalid/demo-skill.zip",
        "sha256": "a" * 64,
    },
}

PERSONA_LISTING: dict[str, Any] = {
    "id": "demo-persona",
    "kind": "expert",
    "name": "Demo Persona",
    "summary": "A persona entry: a catalog member activated via the market agent-activation path.",
    "source": {"adapter": "bundled", "identifier": "demo-persona"},
}

PINNED_COMMIT = "0123456789abcdef0123456789abcdef01234567"

GOOD_CATALOG: dict[str, Any] = {
    "schema_version": 1,
    "generated_at": "2026-11-13T00:00:00+00:00",
    "builder": "spec-test/demo 0.1",
    "catalog_id": "test-catalog",
    "listings": 0,
    "shards": [],
    "signature": None,
}


def listing_with(**overrides: Any) -> dict[str, Any]:
    payload = json.loads(json.dumps(GOOD_LISTING))
    for key, value in overrides.items():
        if value is None:
            payload.pop(key, None)
        else:
            payload[key] = value
    return payload


def catalog_with(**overrides: Any) -> dict[str, Any]:
    payload = json.loads(json.dumps(GOOD_CATALOG))
    payload.update(overrides)
    return payload


def codes_of(payload: dict[str, Any]) -> list[str]:
    _, diagnostics = Listing.try_from_payload(payload)
    return [item.code for item in diagnostics]


# ---------------------------------------------------------------------------
# §4 field rules (I2 strictness surface)
# ---------------------------------------------------------------------------


def test_good_listing_parses_and_round_trips() -> None:
    parsed = Listing.from_payload(GOOD_LISTING)
    assert parsed.id == "demo-skill"
    assert parsed.kind is ListingKind.SKILL
    assert parsed.installable is True
    assert parsed.to_payload() == GOOD_LISTING
    # I3 round-trip: unknown keys are preserved with their values.
    payload = listing_with(extra={"future_hint": {"on": True}})
    assert Listing.from_payload(payload).to_payload() == payload


def test_source_is_a_required_field() -> None:
    """I2 lists five required fields; source is one of them."""

    _, diagnostics = Listing.try_from_payload(listing_with(source=None))
    assert any(item.code in ("LISTING_SOURCE_MISSING", "LISTING_SOURCE_INVALID")
               and item.field == "source" for item in diagnostics)


@pytest.mark.parametrize(
    ("mutate", "code", "field"),
    [
        (lambda p: p.update(id="Demo Skill"), "LISTING_ID_INVALID", "id"),
        (lambda p: p.update(kind="wizard"), "LISTING_KIND_INVALID", "kind"),
        (lambda p: p.pop("name"), "LISTING_NAME_MISSING", "name"),
        (lambda p: p.update(summary=""), "LISTING_SUMMARY_MISSING", "summary"),
        (lambda p: p.update(source={"adapter": "registry", "identifier": "x"}),
         "LISTING_SOURCE_ADAPTER_INVALID", "source.adapter"),
        (lambda p: p.update(artifact={"mode": "cite", "ref": "owner/repo:skills/x",
                                      "sha256": "a" * 64}),
         "LISTING_ARTIFACT_REF_UNPINNED", "artifact.ref"),
        (lambda p: p.update(extra={"brand_mention": "yes"}),
         "LISTING_EXTRA_BRAND_MENTION_INVALID", "extra.brand_mention"),
    ],
    ids=["id-uppercase", "kind-unknown", "name-missing", "summary-empty",
         "adapter-registry", "cite-unpinned", "brand-mention-string"],
)
def test_bad_field_reports_its_own_code(mutate: Any, code: str, field: str) -> None:
    payload = json.loads(json.dumps(GOOD_LISTING))
    mutate(payload)
    listing, diagnostics = Listing.try_from_payload(payload)
    assert listing is None
    assert code in [item.code for item in diagnostics]
    assert field in [item.field for item in diagnostics]


def test_persona_kinds_are_installable_with_valid_artifact() -> None:
    """SPEC-008 §9.2 extends installability to expert/team (superseding the
    SPEC-001 "persona never installable" rule): with a valid artifact all four
    kinds pass the same installability gate."""

    for kind, installable in (("skill", True), ("plugin", True), ("expert", True), ("team", True)):
        parsed = Listing.from_payload(listing_with(kind=kind))
        assert parsed.installable is installable
        assert contracts.is_installable(parsed) is installable


def test_installable_entry_without_artifact_is_rejected() -> None:
    """I2: installable kinds require artifact{url|ref, sha256}."""

    payload = listing_with(artifact=None)
    _, diagnostics = Listing.try_from_payload(payload)
    assert any(item.code == "LISTING_ARTIFACT_MISSING" and item.field == "artifact"
               for item in diagnostics)


def test_persona_kind_without_artifact_is_rejected() -> None:
    """SPEC-008 §9.2: expert/team are installable, so I2 now requires an
    artifact; a persona payload without one is rejected at parse time."""

    parsed, diagnostics = Listing.try_from_payload(PERSONA_LISTING)
    assert parsed is None
    assert any(item.code == "LISTING_ARTIFACT_MISSING" and item.field == "artifact"
               for item in diagnostics)


METADATA_ONLY_UUID = "11111111-1111-4111-8111-111111111111"


def metadata_only_listing(**source_overrides: Any) -> dict[str, Any]:
    source = {
        "adapter": "cite",
        "identifier": f"linkee:{METADATA_ONLY_UUID}",
        "homepage": f"https://linkee.ac.cn/capabilities/{METADATA_ONLY_UUID}",
        "metadataOnly": True,
    }
    source.update(source_overrides)
    return listing_with(artifact=None, source=source)


def test_metadata_only_snapshot_parses_without_artifact() -> None:
    """A declared metadata-only snapshot is a legal searchable listing even
    though it carries no payload; it is never installable."""

    payload = metadata_only_listing()
    parsed = Listing.from_payload(payload)
    assert parsed.artifact is None
    assert parsed.installable is False
    assert contracts.is_installable(parsed) is False
    # The declaration round-trips through source.extra (I3).
    assert parsed.source.extra["metadataOnly"] is True
    assert parsed.to_payload()["source"]["metadataOnly"] is True


def test_metadata_only_false_does_not_exempt_the_artifact_gate() -> None:
    payload = metadata_only_listing(metadataOnly=False)
    parsed, diagnostics = Listing.try_from_payload(payload)
    assert parsed is None
    assert any(item.code == "LISTING_ARTIFACT_MISSING" for item in diagnostics)


@pytest.mark.parametrize("value", [1, 0, "true", "", [], {}, None])
def test_metadata_only_must_be_a_boolean(value: Any) -> None:
    parsed, diagnostics = Listing.try_from_payload(
        metadata_only_listing(metadataOnly=value)
    )
    assert parsed is None
    assert any(
        item.code == "LISTING_METADATA_ONLY_INVALID"
        and item.field == "source.metadataOnly"
        for item in diagnostics
    )


def test_metadata_only_conflicts_with_an_artifact() -> None:
    payload = metadata_only_listing()
    payload["artifact"] = dict(GOOD_LISTING["artifact"])
    parsed, diagnostics = Listing.try_from_payload(payload)
    assert parsed is None
    assert any(
        item.code == "LISTING_METADATA_ONLY_ARTIFACT_PRESENT"
        and item.field == "artifact"
        for item in diagnostics
    )


def test_sha256_must_be_lowercase_64_hex() -> None:
    for value in ("A" * 64, "abc", "g" * 64, ""):
        parsed, diagnostics = Listing.try_from_payload(
            listing_with(artifact={**GOOD_LISTING["artifact"], "sha256": value})
        )
        if value == "":
            # An empty digest is the same as a missing one: shape check catches it.
            assert parsed is None
        assert any("SHA256" in item.code for item in diagnostics), value


def test_cite_ref_shape_is_spec_pinned() -> None:
    ok = Listing.from_payload(listing_with(artifact={
        "mode": "cite",
        "ref": f"example/repo@{PINNED_COMMIT}:skills/cited/SKILL.md",
        "sha256": "b" * 64,
    }))
    assert ok.artifact is not None and ok.artifact.mode.value == "cite"
    for bad_ref in (
        "example/repo:skills/x",                      # no commit
        f"example/repo@{'0' * 39}:skills/x",          # short commit
        f"example/repo@{'Z' * 40}:skills/x",          # non-hex commit
        f"example/repo@{PINNED_COMMIT}:",             # empty path
    ):
        _, diagnostics = Listing.try_from_payload(listing_with(
            artifact={"mode": "cite", "ref": bad_ref, "sha256": "b" * 64}
        ))
        assert any(item.code == "LISTING_ARTIFACT_REF_UNPINNED" for item in diagnostics), bad_ref


def test_i18n_localized_lookup_and_tag_validation() -> None:
    parsed = Listing.from_payload(listing_with(
        i18n={"zh": {"name": "演示技能"}, "en-GB": {"name": "Demo Skill (UK)"}}
    ))
    assert parsed.localized("name", "zh") == "演示技能"
    assert parsed.localized("name", "fr") == "Demo Skill"  # ADR 0005: falls back to main
    assert parsed.localized("summary", "zh") == GOOD_LISTING["summary"]
    for bad_tag in ("ZH", "ZH-cn", "english"):
        _, diagnostics = Listing.try_from_payload(listing_with(i18n={bad_tag: {"name": "x"}}))
        assert any(item.code == "LISTING_I18N_LANG_INVALID" for item in diagnostics), bad_tag
    # The spec's language-tag rule is case-matching: a non-BCP-47 spelling is
    # rejected rather than case-folded, so producers cannot smuggle variants.


def test_version_is_free_form_but_bounded() -> None:
    """ADR 0006: no semver check; length cap only."""

    assert (
        Listing.from_payload(listing_with(version="nightly-2026-11")).version
        == "nightly-2026-11"
    )
    _, diagnostics = Listing.try_from_payload(listing_with(version="v" * 33))
    assert any(item.code == "LISTING_VERSION_TOO_LONG" for item in diagnostics)


def test_relative_path_fields_reject_escapes() -> None:
    for bad in ("/etc/passwd", "../outside.md", "C:\\artifacts\\x.zip", "sub/../../x"):
        _, diagnostics = Listing.try_from_payload(listing_with(description_file=bad))
        assert any(item.code == "DESCRIPTION_FILE_INVALID" for item in diagnostics), bad
    ok = Listing.from_payload(listing_with(
        description_file="./docs/SKILL.md", avatars=["assets\\avatar.png"]
    ))
    assert ok.description_file == "docs/SKILL.md"  # ./ stripped, POSIX spelling
    assert ok.avatars == ("assets/avatar.png",)  # backslashes normalize to separators


def test_requires_and_install_follow_skill_types_semantics() -> None:
    parsed = Listing.from_payload(listing_with(
        requires={"bins": ["git"], "env": [], "config": ["api_key"]},
        install=[{"kind": "module", "id": "demo_provider", "label": "Install module"}],
    ))
    assert parsed.requires["bins"] == ["git"]
    assert parsed.install[0]["kind"] == "module"
    _, diagnostics = Listing.try_from_payload(listing_with(requires={"bins": "git"}))
    assert any(item.code == "LISTING_REQUIRES_FIELD_INVALID" for item in diagnostics)
    _, diagnostics = Listing.try_from_payload(listing_with(install={"kind": "module"}))
    assert any(item.code == "LISTING_INSTALL_INVALID" for item in diagnostics)


# ---------------------------------------------------------------------------
# I3 — unknown fields preserved, required fields strict
# ---------------------------------------------------------------------------


def test_unknown_listing_fields_are_preserved_in_extra() -> None:
    payload = listing_with(unknown_field={"kept": True}, quality_score=[1, 2, 3])
    parsed = Listing.from_payload(payload)
    assert parsed.extra["unknown_field"] == {"kept": True}
    assert parsed.extra["quality_score"] == [1, 2, 3]
    # I3 round-trip: preserved fields are re-emitted verbatim.
    assert Listing.from_payload(parsed.to_payload()).to_payload() == parsed.to_payload()
    # A bare scalar typo is reported (non-blocking) rather than silently kept.
    _, diagnostics = Listing.try_from_payload(listing_with(summery="typo"))
    warning = [item for item in diagnostics if item.code == "LISTING_UNKNOWN_SCALAR_IGNORED"]
    assert warning and not warning[0].blocking


def test_unknown_field_colliding_with_explicit_extra_is_rejected() -> None:
    payload = listing_with(notes={"a": 1}, extra={"notes": {"b": 2}})
    _, diagnostics = Listing.try_from_payload(payload)
    assert any(item.code == "LISTING_EXTRA_KEY_CONFLICT" for item in diagnostics)


def test_extra_convention_keys_validate_types() -> None:
    ok = Listing.from_payload(listing_with(extra={
        "brand_mention": True,
        "dedupe_of": ["demo-other"],
        "unknown_columns": ["quality_score"],
        "anything_else": {"nested": 1},
    }))
    assert ok.extra["anything_else"] == {"nested": 1}
    for key, bad_value, code in (
        ("brand_mention", "yes", "LISTING_EXTRA_BRAND_MENTION_INVALID"),
        ("dedupe_of", "demo-other", "LISTING_EXTRA_DEDUPE_OF_INVALID"),
        ("unknown_columns", [1, 2], "LISTING_EXTRA_UNKNOWN_COLUMNS_INVALID"),
    ):
        _, diagnostics = Listing.try_from_payload(listing_with(extra={key: bad_value}))
        assert code in [item.code for item in diagnostics], key


# ---------------------------------------------------------------------------
# I1 — immutable content-addressed snapshots
# ---------------------------------------------------------------------------


def test_catalog_envelope_parses_and_keeps_signature_field() -> None:
    catalog = Catalog.from_payload(GOOD_CATALOG)
    assert catalog.schema_version == 1
    assert catalog.signature is None
    payload = catalog.to_payload()
    assert "signature" in payload  # ADR 0001: contract field, always serialized
    assert payload["listings"] == catalog.listing_count


def test_catalog_generated_at_requires_offset() -> None:
    _, diagnostics = Catalog.try_from_payload(catalog_with(generated_at="2026-11-13 00:00:00"))
    assert any(item.code == "CATALOG_GENERATED_AT_INVALID" for item in diagnostics)


def test_catalog_future_schema_version_is_rejected_not_relaxed() -> None:
    _, diagnostics = Catalog.try_from_payload(catalog_with(schema_version=2))
    assert any(item.code.startswith("CATALOG_SCHEMA_VERSION") for item in diagnostics)


def test_catalog_signature_may_be_non_null_for_future_readers() -> None:
    """ADR 0001: presence is the contract; v1 parses any value."""

    catalog = Catalog.from_payload(catalog_with(signature={"alg": "ed25519", "value": "base64"}))
    assert catalog.signature == {"alg": "ed25519", "value": "base64"}


def test_incremental_rebuild_keeps_listing_bytes_and_replaces_stamp_fields() -> None:
    """§5: an incremental rebuild only swaps generated_at/builder/catalog_id/shards."""

    inline = Listing.from_payload(GOOD_LISTING)
    original = Catalog.from_payload(catalog_with(
        listings=1, listings_inline=[inline.to_payload()]
    ))
    rebuilt = original.with_listings(original.listings_inline)
    rebuilt_payload = rebuilt.to_payload()
    original_payload = original.to_payload()
    assert rebuilt_payload["listings_inline"] == original_payload["listings_inline"]
    assert rebuilt.listing_count == original.listing_count == 1


# ---------------------------------------------------------------------------
# I5 — atomic tmp→replace writes
# ---------------------------------------------------------------------------


def test_write_catalog_atomic_replaces_content_in_one_step(tmp_path: Path) -> None:
    target = tmp_path / "catalog.json"
    catalog = Catalog.from_payload(GOOD_CATALOG)
    contracts.write_catalog_atomic(catalog, target)
    assert json.loads(target.read_text(encoding="utf-8"))["catalog_id"] == "test-catalog"
    # rewrite replaces whole file; no leftover tmp siblings
    contracts.write_catalog_atomic(
        Catalog.from_payload(catalog_with(catalog_id="test-catalog-2")), target
    )
    assert json.loads(target.read_text(encoding="utf-8"))["catalog_id"] == "test-catalog-2"
    assert not list(tmp_path.glob("*.tmp"))


def test_write_catalog_atomic_leaves_previous_file_on_failure(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "catalog.json"
    catalog = Catalog.from_payload(GOOD_CATALOG)
    contracts.write_catalog_atomic(catalog, target)
    before = target.read_bytes()

    import os as os_module

    def boom(_src, _dst):  # noqa: ANN001 - simulate a crash at replace time
        raise OSError("simulated crash before replace")

    monkeypatch.setattr(os_module, "replace", boom)
    with pytest.raises(OSError, match="simulated crash"):
        contracts.write_catalog_atomic(
            Catalog.from_payload(catalog_with(catalog_id="never-published")), target
        )
    monkeypatch.undo()
    assert target.read_bytes() == before  # previous snapshot intact
    assert not list(tmp_path.glob("*.tmp"))  # the temp file was cleaned up


# ---------------------------------------------------------------------------
# §5 fingerprints — S-A is the only digest a listing may carry
# ---------------------------------------------------------------------------


def test_s_a_digest_is_sha256_of_tree_and_order_independent(tmp_path: Path) -> None:
    (tmp_path / "b.txt").write_bytes(b"two")
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "c.txt").write_bytes(b"one")
    digest = contracts.compute_tree_sha256(tmp_path)
    assert len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)
    # Same content, different creation order → same digest.
    # Sibling of tmp_path, named after it so the test is collision-free even
    # when collected twice in one session (redirector modules re-export it).
    other = tmp_path.parent / (tmp_path.name + "-reordered")
    other.mkdir()
    (other / "a").mkdir()
    (other / "a" / "c.txt").write_bytes(b"one")
    (other / "b.txt").write_bytes(b"two")
    assert contracts.compute_tree_sha256(other) == digest
    # One byte differs → digest differs.
    (other / "b.txt").write_bytes(b"two!")
    assert contracts.compute_tree_sha256(other) != digest


def test_s_b_state_probe_exists_and_s_c_is_eight_hex() -> None:
    directory = Path(__file__).resolve().parent
    state = contracts.compute_tree_state(directory)
    assert len(state) == 64
    assert contracts.compute_dir_struct_digest(["beta", "alpha"]) == \
        contracts.compute_dir_struct_digest(["alpha", "beta"])
    digest = contracts.compute_dir_struct_digest(["alpha", "beta"])
    assert len(digest) == contracts.DIR_STRUCT_DIGEST_LEN == 8
    assert contracts.compute_dir_struct_digest(["alpha"]) != digest


def test_validate_artifact_digest_shape_flags_malformed_values() -> None:
    ok = Listing.from_payload(GOOD_LISTING)
    assert contracts.validate_artifact_digest_shape(ok) is None
    # validate_artifact_digest_shape is the install-path shape check (TC2) and is
    # kind-agnostic; swap in a malformed digest to exercise it.  (SPEC-008 §9.2
    # made persona kinds installable, so a persona base now needs a valid
    # artifact too -- the skill base exercises the same shape check.)
    artifact = contracts.Artifact(
        mode=contracts.ArtifactMode.BUNDLE,
        url="https://example.invalid/x.zip",
        sha256="not-a-digest",
    )
    suspect = replace(ok, artifact=artifact)
    result = contracts.validate_artifact_digest_shape(suspect)
    assert result is not None
    code, message, field, _path = result
    assert code == "LISTING_ARTIFACT_SHA256_INVALID"
    assert field == "artifact.sha256"
    assert "SHA256" in message.upper() or "digest" in message


# ---------------------------------------------------------------------------
# ContractViolationError diagnostics shape (SPEC-006 §2 serialization)
# ---------------------------------------------------------------------------


def test_contract_violation_carries_serializable_diagnostics() -> None:
    with pytest.raises(ContractViolationError) as excinfo:
        Listing.from_payload(listing_with(id="Bad ID"))
    violation = excinfo.value
    assert "LISTING_ID_INVALID" in violation.codes()
    assert "id" in violation.fields()
    entry = violation.to_list()[0]
    assert set(entry) >= {"code", "severity", "phase", "message", "blocking",
                          "path", "field_name", "hint", "details"}
    json.dumps(violation.to_list())  # diagnostics must serialize for the RPC surface
