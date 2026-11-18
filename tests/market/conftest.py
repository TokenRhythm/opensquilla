"""SPEC-002 §5: the corpus pipeline shared by the SPEC-007 filter tests.

Session-scoped so the 466-row fixture corpus is scanned exactly once per
pytest run; each consumer gets the catalog payload plus the three rule
sidecars (branded_excluded.json / broken.json / dedupe.json).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

CORPUS = Path(__file__).parent / "fixtures" / "corpus"


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def corpus_run(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Build one catalog from the fixture corpus; return every artifact."""

    from opensquilla.market.sources import LocalSource, build_catalog, count_line

    out = tmp_path_factory.mktemp("corpus-out")
    source = LocalSource(root=CORPUS)
    summary = build_catalog(
        [source], out, catalog_id="fixture-corpus", generated_at="2026-11-17T00:00:00Z"
    )
    catalog = read_json(out / "catalog.json")
    return {
        "out": out,
        "summary": summary,
        "count_line": count_line(summary),
        "catalog": catalog,
        "listings": catalog.get("listings_inline") or [],
        "ground": read_json(CORPUS / "audit" / "ground-truth.json"),
        "brand": read_json(out / "audit" / "branded_excluded.json"),
        "broken": read_json(out / "audit" / "broken.json"),
        "dedupe": read_json(out / "audit" / "dedupe.json"),
    }
