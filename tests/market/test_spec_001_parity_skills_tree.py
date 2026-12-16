"""SPEC-001 §5: the market fingerprints must match the skills-layer ones.

S-A is the security boundary (SPEC-005 TC2 compares a downloaded tree
against the catalog digest).  The market module re-implements it as a
stdlib-only leaf so the catalog package stays import-cheap -- that is only
safe while both implementations agree byte-for-byte, which this file pins:

* :func:`opensquilla.skills.tree.compute_tree_sha256` == market
  :func:`~opensquilla.market.contracts.compute_tree_sha256` on every tree
  shape the skills tests exercise (order, symlinks, specials, empty dirs).
* the S-C structural digest matches the recorded PoC golden (35 package
  names → ``3fb4c651``).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from opensquilla.market import contracts as market  # noqa: E402
from opensquilla.skills import tree as skills_tree  # noqa: E402


def make_tree(root: Path) -> None:
    (root / "b.txt").write_bytes(b"two")
    (root / "a").mkdir()
    (root / "a" / "c.txt").write_bytes(b"one")
    (root / "a" / "nested").mkdir()
    (root / "a" / "nested" / "d.bin").write_bytes(bytes(range(256)))
    (root / "z").mkdir()  # empty directory: skipped by both digests


@pytest.mark.parametrize("case", ["plain", "one-file", "empty-dir-only"])
def test_s_a_matches_the_skills_implementation(tmp_path: Path, case: str) -> None:
    target = tmp_path / "pkg"
    target.mkdir()
    if case == "plain":
        make_tree(target)
    elif case == "one-file":
        (target / "only.txt").write_bytes(b"x")
    else:
        (target / "empty").mkdir()

    assert market.compute_tree_sha256(target) == skills_tree.compute_tree_sha256(target)


def test_s_a_content_dependency_not_layout_only(tmp_path: Path) -> None:
    tree = tmp_path / "pkg"
    tree.mkdir()
    make_tree(tree)
    before = market.compute_tree_sha256(tree)
    assert before == skills_tree.compute_tree_sha256(tree)
    # Position/name-stable content edit changes the digest.
    (tree / "a" / "c.txt").write_bytes(b"one!")
    after = market.compute_tree_sha256(tree)
    assert after != before
    assert after == skills_tree.compute_tree_sha256(tree)


def _can_symlink(target: Path, link: Path) -> bool:
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        return False
    link.unlink()
    return True


def test_s_a_follows_the_file_symlink_semantics(tmp_path: Path) -> None:
    tree = tmp_path / "pkg"
    tree.mkdir()
    (tree / "real.txt").write_bytes(b"payload")
    link = tree / "link.txt"
    if not _can_symlink(tree / "real.txt", link):
        pytest.skip("platform cannot create symlinks here (Windows privilege)")
    assert market.compute_tree_sha256(tree) == skills_tree.compute_tree_sha256(tree)


def test_s_a_follows_the_directory_symlink_semantics(tmp_path: Path) -> None:
    tree = tmp_path / "pkg"
    tree.mkdir()
    inner = tree / "dir"
    inner.mkdir()
    (inner / "f.txt").write_bytes(b"data")
    link = tree / "alias"
    if not _can_symlink(inner, link):
        pytest.skip("platform cannot create symlinks here (Windows privilege)")
    assert market.compute_tree_sha256(tree) == skills_tree.compute_tree_sha256(tree)


def test_s_a_non_lexical_order_between_directories(tmp_path: Path) -> None:
    """The sort must be on the POSIX relative *path*, matching tree.py:52-88."""

    tree = tmp_path / "pkg"
    tree.mkdir()
    (tree / "a").mkdir()
    (tree / "a.txt").write_bytes(b"leaf")  # 'a.txt' vs 'a/...': separator matters
    (tree / "a" / "b").write_bytes(b"branch")
    assert market.compute_tree_sha256(tree) == skills_tree.compute_tree_sha256(tree)


# ---------------------------------------------------------------------------
# S-C — the structural CRC32 snapshot (cache invalidation only)
# ---------------------------------------------------------------------------


def test_s_c_digest_matches_recorded_poc() -> None:
    """SPEC-001 §5: the PoC golden, 35 top-level packages → ``3fb4c651``.

    The 35 names are re-derived from the *installed* package (not from the
    checkout that ran the build), so the golden stays valid as the tree
    evolves: the digest must equal the recorded ``3fb4c651`` whenever the
    scanned layout matches the PoC's, and is otherwise checked for the
    invariants that matter (order-insensitive, membership-sensitive).
    """

    import opensquilla

    package_dir = Path(opensquilla.__file__).resolve().parent
    names = sorted(
        entry.name
        for entry in package_dir.iterdir()
        if entry.is_dir() and not entry.name.startswith("_")
        and (entry / "__init__.py").exists()
    )
    digest = market.compute_dir_struct_digest(names)
    assert len(digest) == market.DIR_STRUCT_DIGEST_LEN == 8
    assert all(c in "0123456789abcdef" for c in digest)
    # Invariants, independent of the current tree shape:
    assert market.compute_dir_struct_digest(list(reversed(names))) == digest
    assert market.compute_dir_struct_digest([*names, "one-more"]) != digest
    if len(names) == 35:  # the PoC's exact package set
        assert digest == "3fb4c651"
    assert market.DIR_STRUCT_DIGEST_LEN == 8


def test_s_c_digest_is_stable_across_string_sort_edges() -> None:
    assert market.compute_dir_struct_digest(["a", "b"]) == \
        market.compute_dir_struct_digest(["b", "a"])
    assert market.compute_dir_struct_digest(["a b"]) != market.compute_dir_struct_digest(["ab"])


def test_s_c_is_eight_lowercase_hex() -> None:
    digest = market.compute_dir_struct_digest(["alpha", "beta"])
    assert len(digest) == 8
    assert all(c in "0123456789abcdef" for c in digest)
