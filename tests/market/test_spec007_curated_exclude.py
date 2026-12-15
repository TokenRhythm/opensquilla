"""SPEC-007 §8 (L-CURATED): source-configured listing-id exclusion.

The user's ``sources.json`` local entry may carry an ``exclude_ids`` array
beside ``root``.  Those listing ids are dropped at the END of the pipeline
(L-BRAND → L-BROKEN → clauses 1–4 → L-CURATED), tagged ``reason="curated"``,
tallied in the independent ``excluded.curated`` counter, and written to the
``curated_excluded.json`` sidecar.  Rows an earlier rule already dropped never
reach curation (no double count).  Matching is by the normalized listing id
(``expert.<stem>``, dot prefix, lowercased) — exact, case-sensitive ordinal.

Every id here is a neutral demo id; no real corpus identifier appears in this
file (the production exclude list lives only in the user's local config).
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from opensquilla.market.read_surface import configured_sources
from opensquilla.market.sources import LocalSource, build_catalog, count_line

HEADER = [
    "source", "id", "expertType", "plugin",
    "displayName_zh", "displayName_en", "profession_zh", "profession_en",
    "category", "desc_zh", "desc_en", "author_zh", "author_en",
    "visibility", "isOPC", "createdAt", "updatedAt", "promptFile", "avatar",
    "tags_zh", "tags_en", "quickPrompts_zh", "defaultInitPrompt_zh",
    "memberCount", "members", "alias_of", "unknownColumn",
]


def _row(row_id: str, **overrides: Any) -> dict[str, str]:
    base = {
        "source": "ledger-a",
        "id": row_id,
        "expertType": "agent",
        "plugin": f"plug-{row_id.lower()}",
        "displayName_zh": f"演示{row_id}",
        "displayName_en": f"Demo {row_id}",
        "profession_zh": "演示职业",
        "profession_en": "Demo Profession",
        "category": "02-Engineering",
        "desc_zh": "中性演示描述。",
        "desc_en": "Neutral demo description.",
        "author_zh": "作者",
        "author_en": "author",
        "visibility": "public",
        "isOPC": "false",
        "createdAt": "2026-01-01T00:00:00Z",
        "updatedAt": "2026-01-02T00:00:00Z",
        "promptFile": f"plugins/{row_id.lower()}/agents/persona.md",
        "avatar": "",
        "tags_zh": "标签",
        "tags_en": "tag",
        "quickPrompts_zh": "",
        "defaultInitPrompt_zh": "",
        "memberCount": "",
        "members": "",
        "alias_of": "",
        "unknownColumn": "",
    }
    base.update(overrides)
    return base


def _corpus(
    parent: Path,
    rows: list[dict[str, str]],
    bodies: dict[str, str] | None = None,
    *,
    lexicon: dict[str, Any] | None = None,
) -> Path:
    bodies = bodies or {}
    root = parent / "corpus"
    (root / "audit").mkdir(parents=True)
    if lexicon is not None:
        (root / "audit" / "brand-lexicon.json").write_text(
            json.dumps(lexicon, ensure_ascii=False), encoding="utf-8"
        )
    with (root / "experts.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=HEADER)
        writer.writeheader()
        writer.writerows(rows)
    for row in rows:
        target = root / row["promptFile"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(bodies.get(row["id"], "Neutral persona body.\n"), encoding="utf-8")
    return root


def _build(
    root: Path, out: Path, *, exclude_ids: list[str] | None = None
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    summary = build_catalog(
        [LocalSource(root=root, exclude_ids=exclude_ids)],
        out,
        catalog_id="mini-curated",
        generated_at="2026-11-20T00:00:00Z",
    )
    catalog = json.loads((out / "catalog.json").read_text(encoding="utf-8"))
    listings = {item["id"]: item for item in catalog.get("listings_inline") or []}
    curated = json.loads((out / "audit" / "curated_excluded.json").read_text(encoding="utf-8"))
    return summary, listings, curated


def test_spec007_curated_exclude(tmp_path: Path) -> None:
    """Spec acceptance: a configured listing id disappears from the catalog,
    is tagged reason=curated in its own sidecar, and increments the
    independent curated counter (leaving brand/broken/dupe untouched)."""

    rows = [_row("demo-keep"), _row("demo-low-value")]
    root = _corpus(tmp_path, rows)
    summary, listings, curated = _build(
        root, tmp_path / "out", exclude_ids=["expert.demo-low-value"]
    )
    assert summary["excluded"] == {"brand": 0, "broken": 0, "dupe": 0, "curated": 1, "mention": 0}
    assert count_line(summary) == "excluded={brand:0,broken:0,dupe:0,curated:1} kept=1"
    assert set(listings) == {"expert.demo-keep"}
    assert curated["count"] == 1
    assert curated["entries"] == [
        {"id": "expert.demo-low-value", "reason": "curated", "source": "ledger-a"}
    ]


def test_curated_unlisted_id_is_noop(tmp_path: Path) -> None:
    rows = [_row("demo-keep"), _row("demo-other")]
    root = _corpus(tmp_path, rows)
    summary, listings, curated = _build(root, tmp_path / "out", exclude_ids=["expert.not-present"])
    assert summary["excluded"]["curated"] == 0
    assert set(listings) == {"expert.demo-keep", "expert.demo-other"}
    assert curated["count"] == 0 and curated["entries"] == []


def test_curated_empty_and_absent_list_is_noop(tmp_path: Path) -> None:
    rows = [_row("demo-keep")]
    root = _corpus(tmp_path, rows)
    for exclude in ([], None):
        summary, listings, curated = _build(root, tmp_path / f"out-{exclude}", exclude_ids=exclude)
        assert summary["excluded"]["curated"] == 0
        assert set(listings) == {"expert.demo-keep"}
        assert curated["count"] == 0


def test_curated_does_not_double_count_brand_drop(tmp_path: Path) -> None:
    # L-BRAND runs first: a branded row named in exclude_ids is already gone
    # before curation, so it counts as brand only — never curated.
    rows = [_row("demo-keep"), _row("branded-card", displayName_zh="Brandco 导师")]
    lexicon = {"name_tokens": ["brandco"], "zone_categories": [], "body_terms": []}
    root = _corpus(tmp_path, rows, lexicon=lexicon)
    summary, listings, curated = _build(
        root, tmp_path / "out", exclude_ids=["expert.branded-card"]
    )
    assert summary["excluded"]["brand"] == 1
    assert summary["excluded"]["curated"] == 0
    assert set(listings) == {"expert.demo-keep"}
    assert curated["entries"] == []


def test_curated_does_not_double_count_dupe_loser(tmp_path: Path) -> None:
    # Clause 4 merges the twin (loser) into the survivor first.  Naming the
    # LOSER in exclude_ids is a no-op for curation — it is already dropped.
    rows = [
        _row("demo-rich", displayName_zh="演示导师", displayName_en="Demo Guru"),
        _row("demo-lite", displayName_zh="演示导师", displayName_en="Demo Guru"),
    ]
    bodies = {"demo-rich": "A" * 200, "demo-lite": "A" * 100}
    root = _corpus(tmp_path, rows, bodies)
    summary, listings, curated = _build(root, tmp_path / "out", exclude_ids=["expert.demo-lite"])
    assert summary["excluded"]["dupe"] == 1
    assert summary["excluded"]["curated"] == 0
    assert set(listings) == {"expert.demo-rich"}
    assert curated["entries"] == []


def test_curated_survivor_keeps_dupe_provenance(tmp_path: Path) -> None:
    # Naming the SURVIVOR in exclude_ids curates it away (curated=1) while the
    # clause-4 merge of its twin still counts in dupe (dupe=1) — independent
    # counters, and the dedupe sidecar keeps the merge provenance.
    rows = [
        _row("demo-rich", displayName_zh="演示导师", displayName_en="Demo Guru"),
        _row("demo-lite", displayName_zh="演示导师", displayName_en="Demo Guru"),
    ]
    bodies = {"demo-rich": "A" * 200, "demo-lite": "A" * 100}
    root = _corpus(tmp_path, rows, bodies)
    summary, listings, curated = _build(root, tmp_path / "out", exclude_ids=["expert.demo-rich"])
    assert summary["excluded"]["dupe"] == 1
    assert summary["excluded"]["curated"] == 1
    assert count_line(summary) == "excluded={brand:0,broken:0,dupe:1,curated:1} kept=0"
    assert listings == {}
    assert curated["entries"] == [
        {"id": "expert.demo-rich", "reason": "curated", "source": "ledger-a"}
    ]
    dedupe = json.loads((tmp_path / "out" / "audit" / "dedupe.json").read_text(encoding="utf-8"))
    cluster = [e for e in dedupe["entries"] if e.get("reason") == "display-name cluster"]
    assert len(cluster) == 1 and cluster[0]["id"] == "expert.demo-lite"


def test_curated_team_kind(tmp_path: Path) -> None:
    rows = [_row("demo-keep"), _row("demo-team", expertType="team")]
    root = _corpus(tmp_path, rows)
    summary, listings, curated = _build(root, tmp_path / "out", exclude_ids=["team.demo-team"])
    assert summary["excluded"]["curated"] == 1
    assert set(listings) == {"expert.demo-keep"}
    assert curated["entries"][0]["id"] == "team.demo-team"


def test_curated_match_is_exact_normalized_id(tmp_path: Path) -> None:
    # The listing id is the dot-prefixed lowercase normalization.  A colon
    # form or an uppercase form is a DIFFERENT string ⇒ no match ⇒ no drop.
    rows = [_row("demo-low-value")]
    root = _corpus(tmp_path, rows)
    wrong_ids = ("expert:demo-low-value", "EXPERT.DEMO-LOW-VALUE", "demo-low-value")
    for idx, wrong in enumerate(wrong_ids):
        # idx (not the raw id) names the out dir: a colon is illegal in a
        # Windows path component, but is a perfectly valid exclude_ids value.
        summary, listings, curated = _build(root, tmp_path / f"out-{idx}", exclude_ids=[wrong])
        assert summary["excluded"]["curated"] == 0, wrong
        assert set(listings) == {"expert.demo-low-value"}, wrong
        assert curated["entries"] == [], wrong


def test_curated_threads_through_configured_sources(tmp_path: Path) -> None:
    # The registry's source-level exclude_ids reaches the LocalSource and the
    # build end-to-end (the path build_index uses).
    rows = [_row("demo-keep"), _row("demo-low-value")]
    root = _corpus(tmp_path, rows)
    registry = {"local": {"corpus": {"root": str(root), "exclude_ids": ["expert.demo-low-value"]}}}
    sources, unpinned = configured_sources(registry=registry, include_bundled=False)
    assert unpinned == []
    assert len(sources) == 1
    assert sources[0]._exclude_ids == frozenset({"expert.demo-low-value"})
    summary = build_catalog(
        sources,
        tmp_path / "out",
        catalog_id="registry-curated",
        generated_at="2026-11-20T00:00:00Z",
    )
    assert summary["excluded"]["curated"] == 1
    assert count_line(summary) == "excluded={brand:0,broken:0,dupe:0,curated:1} kept=1"
    catalog = json.loads((tmp_path / "out" / "catalog.json").read_text(encoding="utf-8"))
    assert {item["id"] for item in catalog["listings_inline"]} == {"expert.demo-keep"}


def test_curated_registry_without_exclude_ids_is_noop(tmp_path: Path) -> None:
    rows = [_row("demo-keep")]
    root = _corpus(tmp_path, rows)
    registry = {"local": {"corpus": {"root": str(root)}}}
    sources, _ = configured_sources(registry=registry, include_bundled=False)
    assert sources[0]._exclude_ids == frozenset()
    summary = build_catalog(
        sources, tmp_path / "out", catalog_id="registry-plain", generated_at="2026-11-20T00:00:00Z"
    )
    assert summary["excluded"]["curated"] == 0
    assert summary["kept"] == 1
