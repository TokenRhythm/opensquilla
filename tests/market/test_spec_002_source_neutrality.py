"""SPEC-002 §5: adapter-source neutrality (test_spec_002_source_neutrality).

The market adapters and their fixture *code* must carry zero absolute machine
paths and zero fork-specific names — the same red line SPEC-001 enforces for
contracts (ADR: PR-friendly neutrality).  Invented brand tokens (used by the
filters) are allowed ONLY in fixture DATA files (csv/json/tsv), never in
adapter source.  Brand-word assembly mirrors test_spec_001_neutrality.py: the
banned fork tokens are built at runtime so this file cannot flag itself.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SOURCES_DIR = REPO / "src" / "opensquilla" / "market" / "sources"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "corpus"

# Mirrors test_spec_001_neutrality.py: drive-letter homes and unix homes.
ABSOLUTE_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/](?:Users|Program Files|Harness|d|e)[\\/]"
    r"|/(?:Users|home|root|private|var/folders)/)"
)

# Fork-specific names that must never appear in shipped adapter code.
# Assembled at runtime so this source file does not contain the literals.
BRAND_TOKENS = (
    "work" + "buddy",
    # SkillHub is an officially supported cloud market (the default
    # priority source), so its public host stopped being a fork-only
    # brand; every other fork-specific name stays banned here.
    "expert" + "_" + "cent" + "er",
    "ten" + "cent",
    "腾" + "讯云",
    "专家" + "市场",
)

# The invented fixture brand vocabulary (data-only by contract, SPEC-002 §5).
INVENTED_BRAND_TOKENS = ("aurora", "nimbus", "rivercity", "harborlink")


def _python_files(base: Path):
    return sorted(p for p in base.rglob("*.py") if p.is_file())


def test_adapter_sources_have_no_absolute_paths():
    offenders = []
    for path in _python_files(SOURCES_DIR):
        text = path.read_text(encoding="utf-8")
        for match in ABSOLUTE_PATH_RE.finditer(text):
            line = text[: match.start()].count("\n") + 1
            offenders.append(f"{path.name}:{line}: {match.group(0)!r}")
    assert not offenders, "absolute machine paths in adapters: " + "; ".join(offenders)


def test_adapter_sources_have_no_fork_names():
    offenders = []
    for path in _python_files(SOURCES_DIR):
        text = path.read_text(encoding="utf-8").lower()
        for token in BRAND_TOKENS:
            if token.lower() in text:
                offenders.append(f"{path.name}: contains {token!r}")
    assert not offenders, "fork-specific names in adapters: " + "; ".join(offenders)


def test_adapter_sources_have_no_invented_brand_tokens():
    # The fixture lexicon vocabulary must stay inside fixture data.
    offenders = []
    for path in _python_files(SOURCES_DIR):
        text = path.read_text(encoding="utf-8").lower()
        for token in INVENTED_BRAND_TOKENS:
            if token in text:
                offenders.append(f"{path.name}: contains {token!r}")
    assert not offenders, "brand vocabulary leaked into adapter code: " + "; ".join(
        offenders
    )


def test_fixture_code_has_no_fork_names():
    # gen_corpus.py is fixture CODE: neutral like the adapters, so a PR can
    # ship it. Only the generated DATA files may carry invented brand words.
    offenders = []
    for path in _python_files(REPO / "tests" / "market"):
        text = path.read_text(encoding="utf-8").lower()
        for token in BRAND_TOKENS:
            if token.lower() in text:
                offenders.append(f"{path.relative_to(REPO)}: contains {token!r}")
    assert not offenders, "fork-specific names in tests: " + "; ".join(offenders)


def test_fixture_data_carries_only_invented_brands():
    # Positive control: the corpus really exercises L-BRAND, via invented
    # tokens only (never a fork name).
    csv_text = (FIXTURES_DIR / "experts.csv").read_text(encoding="utf-8-sig").lower()
    teams_text = (FIXTURES_DIR / "teams.csv").read_text(encoding="utf-8-sig").lower()
    assert any(token in csv_text for token in INVENTED_BRAND_TOKENS)
    assert "07-aurorazone" in csv_text
    assert any(token in teams_text for token in INVENTED_BRAND_TOKENS)
    for token in BRAND_TOKENS:
        assert token.lower() not in csv_text
        assert token.lower() not in teams_text
