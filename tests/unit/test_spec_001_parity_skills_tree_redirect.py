"""Redirector for ``python -m pytest tests/unit -k spec_001`` (see
tests/unit/test_spec_001_contracts_redirect.py for the rationale)."""

from __future__ import annotations

import sys
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parents[1]
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

import pytest  # noqa: E402

import tests.market.test_spec_001_parity_skills_tree as _parity  # noqa: E402

# The source function carries its own parametrize marks; re-applying them
# raises "duplicate parametrization".  Re-export by reference instead.
test_s_a_matches_the_skills_implementation = (
    _parity.test_s_a_matches_the_skills_implementation)

test_s_a_content_dependency_not_layout_only = (
    _parity.test_s_a_content_dependency_not_layout_only)
test_s_a_follows_the_file_symlink_semantics = (
    _parity.test_s_a_follows_the_file_symlink_semantics)
test_s_a_follows_the_directory_symlink_semantics = (
    _parity.test_s_a_follows_the_directory_symlink_semantics)
test_s_a_non_lexical_order_between_directories = (
    _parity.test_s_a_non_lexical_order_between_directories)
test_s_c_digest_matches_recorded_poc = _parity.test_s_c_digest_matches_recorded_poc
test_s_c_digest_is_stable_across_string_sort_edges = (
    _parity.test_s_c_digest_is_stable_across_string_sort_edges)
test_s_c_is_eight_lowercase_hex = _parity.test_s_c_is_eight_lowercase_hex
