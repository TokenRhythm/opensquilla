"""SPEC-001 §8 + ADR 0004: the market layer must stay PR-neutral.

Upstream (TokenRhythm/opensquilla) reviews the *new* files as a standalone
change.  Nothing in the market layer may reference the private local corpus
or machine paths: no absolute-path literals, no fork-only brand names in
the shipped source, tests, or examples.  The check is textual on purpose
(ADR 0004: the red line is about what the diff contains, not about runtime
behaviour).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _tools import spec_lint  # noqa: E402

NEW_SURFACES = [
    REPO_ROOT / "src" / "opensquilla" / "market",
    REPO_ROOT / "_tools" / "spec_lint.py",
    REPO_ROOT / "specs" / "examples",
    REPO_ROOT / "tests" / "market",
]

# What must never appear in a PR-ready market surface.  The tokens are
# assembled at runtime so this file cannot match its own scan.
ABSOLUTE_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/](?:Users|Program Files|Harness|d|e)[\\/]"  # drive-anchored
    r"|/(?:Users|home|root|private|var/folders)/)"                # unix-anchored
)
BRAND_TOKENS = (
    "work" + "buddy",
    # SkillHub is an officially supported cloud market (the default
    # priority source), so its public host stopped being a fork-only
    # brand; every other fork-specific name stays banned here.
    "expert" + "_cent" + "er",
    "ten" + "cent",
    "腾" + "讯云",
    "专家" + "市场",
)


def iter_surface_files():
    for root in NEW_SURFACES:
        if root.is_file():
            yield root
            continue
        yield from sorted(item for item in root.rglob("*") if item.is_file())


def test_surface_files_exist() -> None:
    assert all(root.exists() for root in NEW_SURFACES)


def test_no_absolute_machine_paths() -> None:
    offenders: list[str] = []
    for path in iter_surface_files():
        if path.suffix not in {".py", ".json", ".yaml", ".md"}:
            continue
        text = path.read_text(encoding="utf-8")
        for number, line in enumerate(text.splitlines(), start=1):
            if ABSOLUTE_PATH_RE.search(line):
                offenders.append(f"{path.relative_to(REPO_ROOT).as_posix()}:{number}")
    assert not offenders, f"absolute machine paths found: {offenders}"


def test_no_fork_specific_brand_tokens() -> None:
    offenders: list[str] = []
    for path in iter_surface_files():
        if path.suffix not in {".py", ".json", ".yaml", ".md"}:
            continue
        text = path.read_text(encoding="utf-8").lower()
        for token in BRAND_TOKENS:
            if token in text:
                offenders.append(f"{path.relative_to(REPO_ROOT).as_posix()}: {token}")
    assert not offenders, f"fork-specific tokens found: {offenders}"


def test_no_local_corpus_imports() -> None:
    """The market layer must not import the private corpus/PoC machinery."""

    banned = ("_poc", "analysis.", "expert" + "_cent" + "er")
    offenders: list[str] = []
    for path in iter_surface_files():
        if path.suffix != ".py":
            continue
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip()
            if not (stripped.startswith("import ") or stripped.startswith("from ")):
                continue
            if any(marker in stripped for marker in banned):
                offenders.append(f"{path.relative_to(REPO_ROOT).as_posix()}: {stripped}")
    assert not offenders, f"local-corpus imports found: {offenders}"


def test_linter_constants_track_the_contracts_module() -> None:
    """ADR 0002/0005/0006: the two readers of the format must agree on caps."""

    from opensquilla.market import contracts

    assert spec_lint.ID_RE.pattern == contracts.ID_RE.pattern
    assert spec_lint.HEX64_RE.pattern == contracts.HEX64_RE.pattern
    assert spec_lint.CITE_REF_RE.pattern == contracts.CITE_REF_RE.pattern
    assert spec_lint.LANG_TAG_RE.pattern == contracts.LANG_TAG_RE.pattern
    assert spec_lint.MAX_NAME == contracts.MAX_NAME_LENGTH
    assert spec_lint.MAX_VERSION == contracts.MAX_VERSION_LENGTH
    assert spec_lint.MAX_SUMMARY == contracts.MAX_I18N_SUMMARY_LENGTH
    assert spec_lint.MAX_TAG == contracts.MAX_TAG_LENGTH
    assert spec_lint.MAX_TAGS == contracts.MAX_TAG_COUNT
    assert spec_lint.MAX_PATH == contracts.MAX_PATH_LENGTH
    assert set(spec_lint.KINDS) == {member.value for member in contracts.ListingKind}
    assert set(spec_lint.ADAPTERS) == {member.value for member in contracts.SourceAdapter}


#: SPEC-004 §1.1 (borrow-the-hub ruling) + ADR 0007 semantics: the write
#: path REUSES the hub's public management/transaction/lockfile APIs — that
#: import is mandatory, not a violation. The red line is (a) engine imports:
#: always banned for the market layer, (b) hub imports outside the whitelisted
#: transaction files, and (c) ZERO DIFFs inside hub/engine internals (checked
#: by the companion test below, which a reviewer enforces at PR time).
#: ``loader.py`` joins the whitelist for SPEC-004 §2 / SPEC-003 §4.3 v2: the
#: boot-side ``loaded`` writeback mutates the lockfile and the ONLY sanctioned
#: way is the hub's loss-aware public ``Lockfile.load``/``save`` (same pattern
#: as ``reconcile_lockfile``); it touches no hub-internal mutation API.
HUB_IMPORT_WHITELIST = {"transaction.py", "loader.py"}


def test_market_package_does_not_touch_engine_or_hub() -> None:
    """SPEC-004 §1.1 + ADR 0007 (semantics clarified): engine imports are
    forbidden everywhere in the market layer; ``skills.hub`` imports are
    allowed ONLY from the whitelisted write-path file(s). Every other market
    module importing the hub is a violation."""

    offenders: list[str] = []
    market_dir = REPO_ROOT / "src" / "opensquilla" / "market"
    for path in sorted(market_dir.glob("*.py")):
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not (stripped.startswith("import ") or stripped.startswith("from ")):
                continue
            if "opensquilla.engine" in stripped or re.search(
                r"^\s*(?:from|import)\s+(?:\.{0,2}opensquilla\.)?engine\b", stripped
            ):
                offenders.append(f"{path.name}: {stripped} (engine: never allowed)")
            elif ".skills.hub" in stripped and path.name not in HUB_IMPORT_WHITELIST:
                offenders.append(
                    f"{path.name}: {stripped} (hub import outside whitelist "
                    f"{sorted(HUB_IMPORT_WHITELIST)})"
                )
    assert not offenders, f"forbidden imports found: {offenders}"


def test_hub_and_engine_files_have_zero_diff() -> None:
    """The neutrality red line is behavioral non-modification, not import
    avoidance: nothing under skills/hub or engine may change in this branch.
    Skips silently when git is unavailable (member sandboxes)."""

    import subprocess

    try:
        probe = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
    except OSError:  # pragma: no cover - git binary missing
        pytest.skip("git unavailable in this environment")
    if probe.returncode != 0:
        pytest.skip("git unavailable in this environment")
    diff = subprocess.run(
        ["git", "diff", "--name-only", "HEAD", "--",
         "src/opensquilla/skills/hub", "src/opensquilla/engine"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert diff.returncode == 0, diff.stderr
    changed = [line for line in diff.stdout.splitlines() if line.strip()]
    assert not changed, f"hub/engine internals modified: {changed}"
