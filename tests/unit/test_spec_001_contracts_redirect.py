"""Redirector so the literal acceptance command
``python -m pytest tests/unit -k spec_001`` exercises the real suite.

The implementations live in ``tests/market/test_spec_001_*.py`` (task scope);
this module re-exports them.  ``parents[1]`` is ``tests/``, so
``import tests.market.*`` resolves without any sys.path patching; the
implementation modules already anchor REPO_ROOT at ``parents[2]`` themselves
and put the repo root on sys.path for the ``_tools`` import.
"""

from __future__ import annotations

import sys
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parents[1]
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

import pytest  # noqa: E402,F401

import tests.market.test_spec_001_contracts as _contracts  # noqa: E402
import tests.market.test_spec_001_examples as _examples  # noqa: E402

# The source function already carries its parametrize marks; re-applying them
# raises "duplicate parametrization".  Re-export by reference instead.
test_bad_field_reports_its_own_code = _contracts.test_bad_field_reports_its_own_code
test_golden_example_lints_clean = _examples.test_golden_example_lints_clean
test_broken_example_fails_on_its_targeted_field = (
    _examples.test_broken_example_fails_on_its_targeted_field)

# Plain (non-parametrized) tests, re-exported by reference.
test_extra_convention_keys_validate_types = (
    _contracts.test_extra_convention_keys_validate_types)
test_catalog_envelope_parses_and_keeps_signature_field = (
    _contracts.test_catalog_envelope_parses_and_keeps_signature_field)
test_catalog_future_schema_version_is_rejected_not_relaxed = (
    _contracts.test_catalog_future_schema_version_is_rejected_not_relaxed)
test_catalog_generated_at_requires_offset = (
    _contracts.test_catalog_generated_at_requires_offset)
test_catalog_signature_may_be_non_null_for_future_readers = (
    _contracts.test_catalog_signature_may_be_non_null_for_future_readers)
test_validate_artifact_digest_shape_flags_malformed_values = (
    _contracts.test_validate_artifact_digest_shape_flags_malformed_values)
test_cite_ref_shape_is_spec_pinned = _contracts.test_cite_ref_shape_is_spec_pinned
test_contract_violation_carries_serializable_diagnostics = (
    _contracts.test_contract_violation_carries_serializable_diagnostics)
test_good_listing_parses_and_round_trips = (
    _contracts.test_good_listing_parses_and_round_trips)
test_i18n_localized_lookup_and_tag_validation = (
    _contracts.test_i18n_localized_lookup_and_tag_validation)
test_incremental_rebuild_keeps_listing_bytes_and_replaces_stamp_fields = (
    _contracts.test_incremental_rebuild_keeps_listing_bytes_and_replaces_stamp_fields)
test_installable_entry_without_artifact_is_rejected = (
    _contracts.test_installable_entry_without_artifact_is_rejected)
test_persona_kind_without_artifact_is_rejected = (
    _contracts.test_persona_kind_without_artifact_is_rejected)
test_persona_kinds_are_installable_with_valid_artifact = (
    _contracts.test_persona_kinds_are_installable_with_valid_artifact)
test_relative_path_fields_reject_escapes = (
    _contracts.test_relative_path_fields_reject_escapes)
test_requires_and_install_follow_skill_types_semantics = (
    _contracts.test_requires_and_install_follow_skill_types_semantics)
test_s_a_digest_is_sha256_of_tree_and_order_independent = (
    _contracts.test_s_a_digest_is_sha256_of_tree_and_order_independent)
test_s_b_state_probe_exists_and_s_c_is_eight_hex = (
    _contracts.test_s_b_state_probe_exists_and_s_c_is_eight_hex)
test_source_is_a_required_field = _contracts.test_source_is_a_required_field
test_unknown_field_colliding_with_explicit_extra_is_rejected = (
    _contracts.test_unknown_field_colliding_with_explicit_extra_is_rejected)
test_unknown_listing_fields_are_preserved_in_extra = (
    _contracts.test_unknown_listing_fields_are_preserved_in_extra)
test_version_is_free_form_but_bounded = _contracts.test_version_is_free_form_but_bounded
test_write_catalog_atomic_leaves_previous_file_on_failure = (
    _contracts.test_write_catalog_atomic_leaves_previous_file_on_failure)
test_write_catalog_atomic_replaces_content_in_one_step = (
    _contracts.test_write_catalog_atomic_replaces_content_in_one_step)

test_broken_corpus_covers_the_declared_tokens = (
    _examples.test_broken_corpus_covers_the_declared_fields)
test_broken_corpus_is_present = _examples.test_broken_corpus_is_present
test_broken_corpus_stays_out_of_the_default_golden_run = (
    _examples.test_broken_corpus_stays_out_of_the_default_golden_run)
test_cite_listing_uses_a_pinned_40_hex_commit = (
    _examples.test_cite_listing_uses_a_pinned_40_hex_commit)
test_cli_one_on_a_broken_sample = _examples.test_cli_one_on_a_broken_sample
test_cli_zero_on_the_golden_corpus = _examples.test_cli_zero_on_the_golden_corpus
test_envelope_shard_counts_match_the_shard_documents = (
    _examples.test_envelope_shard_counts_match_the_shard_documents)
test_examples_dir_exists_with_a_catalog_envelope_and_shards = (
    _examples.test_examples_dir_exists_with_a_catalog_envelope_and_shards)
test_golden_examples_parse_through_the_contracts_module = (
    _examples.test_golden_examples_parse_through_the_contracts_module)
