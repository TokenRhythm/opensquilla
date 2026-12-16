"""SPEC-007 §7 (L-DUPE clause 4): display-name cluster merge — composite key.

t8 revision + user adjudication m03754: the cluster key is the 5-tuple
``(kind, casefold(strip(zh)), casefold(strip(en)), casefold(strip(profession_zh)),
casefold(strip(profession_en)))`` matched field-by-field.  Empty fields
participate as ""; both display names empty ⇒ no cluster; the t2 en→zh / i18n
fallbacks are gone and profession has no fallback either (symmetric tuple).  The
shared fixture corpus carries no residual composite cluster (its
AishiFu/AishiLegacy pair has *different* display names and merges under the
clause-3 alias_of rule), so every test here builds its own neutral
mini-corpus under tmp_path — the spec's acceptance pair is two experts
sharing zh+en "Demo Guru" with bodies of 200 vs 100 characters.  Rebuild
evidence (count line, kept ids, extra.alias, dedupe sidecar) is asserted
end-to-end through build_catalog; no real corpus path appears in this file.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from opensquilla.market.sources import LocalSource, build_catalog, count_line
from opensquilla.market.sources.base import (
    _displayname_cluster_key,
    coerce_record,
    map_row_to_listing,
    merge_displayname_pairs,
)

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
        "displayName_zh": "",
        "displayName_en": "",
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
    bodies: dict[str, str],
    *,
    lexicon: dict[str, Any] | None = None,
) -> Path:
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


def _build(root: Path, out: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    summary = build_catalog(
        [LocalSource(root=root)], out, catalog_id="mini-corpus", generated_at="2026-11-19T00:00:00Z"
    )
    catalog = json.loads((out / "catalog.json").read_text(encoding="utf-8"))
    listings = {item["id"]: item for item in catalog.get("listings_inline") or []}
    dedupe = json.loads((out / "audit" / "dedupe.json").read_text(encoding="utf-8"))
    return summary, listings, dedupe


def _unit_payload(
    row_id: str,
    *,
    zh: str = "",
    en: str = "",
    kind: str = "agent",
    updated: str = "2026-01-01",
    source: str = "ledger-a",
    row: int = 2,
) -> dict[str, Any]:
    """A mapped listing payload carrying a real DraftRecord (raw columns)."""

    fields = {
        "id": row_id,
        "expertType": kind,
        "source": source,
        "displayName_zh": zh,
        "displayName_en": en,
        "promptFile": f"plugins/{row_id.lower()}/agents/persona.md",
        "updatedAt": updated,
        "category": "02-Engineering",
        "desc_zh": "中性",
        "desc_en": "neutral",
        "source_file": "unit.csv",
        "row": row,
    }
    return map_row_to_listing(coerce_record(fields))


def test_spec007_dedupe_displayname(tmp_path: Path) -> None:
    """Spec acceptance ①: zh+en both equal (case variants), bodies 200 vs 100
    ⇒ keep the 200 one, record the merged id in extra.alias, dupe grows by 1."""

    rich = _row("demo-guru-rich", displayName_en="Demo Guru", displayName_zh="演示导师")
    lite = _row(
        "demo-guru-lite", displayName_en="demo guru", displayName_zh="演示导师",
        source="ledger-b",
    )
    control = _row("control-plain", displayName_en="Control Plain")
    bodies = {"demo-guru-rich": "A" * 200, "demo-guru-lite": "A" * 100}

    # Baseline rebuild without the twin: no clause-4 event.
    base_root = _corpus(tmp_path / "base", [rich, control], bodies)
    base_summary, base_listings, _ = _build(base_root, tmp_path / "base-out")
    assert base_summary["excluded"]["dupe"] == 0
    assert set(base_listings) == {"expert.demo-guru-rich", "expert.control-plain"}

    # Full rebuild with the twin: exactly one new dupe row, one card left.
    root = _corpus(tmp_path / "full", [rich, lite, control], bodies)
    summary, listings, dedupe = _build(root, tmp_path / "full-out")
    assert summary["excluded"] == {"brand": 0, "broken": 0, "dupe": 1, "curated": 0, "mention": 0}
    assert count_line(summary) == "excluded={brand:0,broken:0,dupe:1,curated:0} kept=2"
    assert summary["excluded"]["dupe"] == base_summary["excluded"]["dupe"] + 1
    assert set(listings) == {"expert.demo-guru-rich", "expert.control-plain"}
    survivor = listings["expert.demo-guru-rich"]
    assert survivor["extra"]["alias"] == ["expert.demo-guru-lite"]
    # Clause-1 ledger union: both source ledgers ride on the survivor.
    assert survivor["source"]["extra"]["ledgers"] == ["ledger-a", "ledger-b"]
    assert "dedupe_of" not in survivor["extra"]  # clause-4 never mixes keys
    cluster_entries = [e for e in dedupe["entries"] if e.get("reason") == "display-name cluster"]
    assert len(cluster_entries) == 1
    entry = cluster_entries[0]
    assert entry["id"] == "expert.demo-guru-lite"
    assert entry["survivor"] == "expert.demo-guru-rich"
    assert entry["kept"] == 0 and entry["merged"] == 1
    assert entry["sources"] == ["ledger-b"]


def test_displayname_casefold_and_strip(tmp_path: Path) -> None:
    # strip + casefold apply per field; both zh and en fold to the same key.
    rows = [
        _row("guru-one", displayName_zh="演示导师", displayName_en="Demo Guru"),
        _row("guru-two", displayName_zh="  演示导师  ", displayName_en="  DEMO GURU  "),
    ]
    bodies = {"guru-one": "B" * 150, "guru-two": "B" * 50}
    root = _corpus(tmp_path, rows, bodies)
    summary, listings, _ = _build(root, tmp_path / "out")
    assert summary["excluded"]["dupe"] == 1
    assert set(listings) == {"expert.guru-one"}
    assert listings["expert.guru-one"]["extra"]["alias"] == ["expert.guru-two"]


def test_same_en_different_zh_not_merged(tmp_path: Path) -> None:
    # Spec acceptance ② (shared-en, distinct-zh pattern): shared en, distinct
    # zh ⇒ composite keys differ field-by-field ⇒ every card survives, dupe
    # does not grow.
    rows = [
        _row("board-secretary", displayName_en="Demo Guru", displayName_zh="董秘"),
        _row("long-manuscript", displayName_en="Demo Guru", displayName_zh="长文"),
        _row("investment", displayName_en="Demo Guru", displayName_zh="招商"),
    ]
    root = _corpus(tmp_path, rows, {})
    summary, listings, dedupe = _build(root, tmp_path / "out")
    assert summary["excluded"]["dupe"] == 0
    assert set(listings) == {
        "expert.board-secretary", "expert.long-manuscript", "expert.investment",
    }
    assert [e for e in dedupe["entries"] if e.get("reason") == "display-name cluster"] == []


def test_same_zh_different_en_not_merged(tmp_path: Path) -> None:
    # Spec acceptance ③: shared zh, distinct en ⇒ composite keys differ.
    rows = [
        _row("guru-a", displayName_zh="演示导师", displayName_en="Demo Guru"),
        _row("guru-b", displayName_zh="演示导师", displayName_en="Demo Master"),
    ]
    root = _corpus(tmp_path, rows, {})
    summary, listings, _ = _build(root, tmp_path / "out")
    assert summary["excluded"]["dupe"] == 0
    assert set(listings) == {"expert.guru-a", "expert.guru-b"}


def test_same_name_different_profession_not_merged(tmp_path: Path) -> None:
    # User adjudication m03754 (shared-brand, distinct-profession pattern):
    # identical display zh+en but distinct profession_zh ⇒ the 5-tuple keys
    # differ field-by-field ⇒ all 7 cards survive, dupe does not grow.
    rows = [
        _row(
            f"demo-brand-{i}",
            displayName_zh="演示品牌",
            displayName_en="Demo Brand",
            profession_zh=f"演示职业{i}",
        )
        for i in range(1, 8)
    ]
    root = _corpus(tmp_path, rows, {})
    summary, listings, dedupe = _build(root, tmp_path / "out")
    assert summary["excluded"]["dupe"] == 0
    assert set(listings) == {f"expert.demo-brand-{i}" for i in range(1, 8)}
    assert [e for e in dedupe["entries"] if e.get("reason") == "display-name cluster"] == []


def test_same_name_same_profession_merged(tmp_path: Path) -> None:
    # Same display zh+en AND same (non-default) profession ⇒ 5-tuple equal ⇒
    # merge; the richer body survives, the merged id lands in extra.alias.
    rows = [
        _row(
            "prof-rich", displayName_zh="演示导师", displayName_en="Demo Guru",
            profession_zh="课程制作专家", profession_en="Course Maker",
        ),
        _row(
            "prof-lite", displayName_zh="演示导师", displayName_en="Demo Guru",
            profession_zh="课程制作专家", profession_en="Course Maker",
        ),
    ]
    bodies = {"prof-rich": "P" * 220, "prof-lite": "P" * 80}
    root = _corpus(tmp_path, rows, bodies)
    summary, listings, _ = _build(root, tmp_path / "out")
    assert summary["excluded"]["dupe"] == 1
    assert set(listings) == {"expert.prof-rich"}
    assert listings["expert.prof-rich"]["extra"]["alias"] == ["expert.prof-lite"]


def test_profession_en_difference_not_merged(tmp_path: Path) -> None:
    # Symmetric tuple: profession_en is its own field — same zh+en+profession_zh
    # but distinct profession_en ⇒ keys differ ⇒ no merge (no en→zh fallback).
    rows = [
        _row(
            "prof-en-a", displayName_zh="演示导师", displayName_en="Demo Guru",
            profession_zh="课程制作专家", profession_en="Course Maker",
        ),
        _row(
            "prof-en-b", displayName_zh="演示导师", displayName_en="Demo Guru",
            profession_zh="课程制作专家", profession_en="Lesson Builder",
        ),
    ]
    root = _corpus(tmp_path, rows, {})
    summary, listings, _ = _build(root, tmp_path / "out")
    assert summary["excluded"]["dupe"] == 0
    assert set(listings) == {"expert.prof-en-a", "expert.prof-en-b"}


def test_profession_empty_both_merge(tmp_path: Path) -> None:
    # Empty profession participates as ("", "") on both rows ⇒ equal ⇒ merge
    # when display names match (profession absence does not block clustering).
    rows = [
        _row(
            "prof-empty-a", displayName_zh="演示导师", displayName_en="Demo Guru",
            profession_zh="", profession_en="",
        ),
        _row(
            "prof-empty-b", displayName_zh="演示导师", displayName_en="Demo Guru",
            profession_zh="   ", profession_en="   ",
        ),
    ]
    bodies = {"prof-empty-a": "Q" * 160, "prof-empty-b": "Q" * 60}
    root = _corpus(tmp_path, rows, bodies)
    summary, listings, _ = _build(root, tmp_path / "out")
    assert summary["excluded"]["dupe"] == 1
    assert set(listings) == {"expert.prof-empty-a"}
    assert listings["expert.prof-empty-a"]["extra"]["alias"] == ["expert.prof-empty-b"]


def test_profession_empty_vs_set_not_merged(tmp_path: Path) -> None:
    # ("", "") != (prof, prof): a profession-less twin never merges with a
    # profession-bearing row even when the display names are identical.
    rows = [
        _row(
            "prof-set", displayName_zh="演示导师", displayName_en="Demo Guru",
            profession_zh="课程制作专家", profession_en="Course Maker",
        ),
        _row(
            "prof-none", displayName_zh="演示导师", displayName_en="Demo Guru",
            profession_zh="", profession_en="",
        ),
    ]
    root = _corpus(tmp_path, rows, {})
    summary, listings, _ = _build(root, tmp_path / "out")
    assert summary["excluded"]["dupe"] == 0
    assert set(listings) == {"expert.prof-set", "expert.prof-none"}


def test_zh_empty_vs_set_not_merged(tmp_path: Path) -> None:
    # Spec §7: ("", en) != (zh, en) — an empty zh participates as "", it does
    # NOT fall back to en, so a zh-less twin never merges with a zh-named row.
    rows = [
        _row("with-zh", displayName_zh="演示导师", displayName_en="Demo Guru"),
        _row("no-zh", displayName_zh="", displayName_en="Demo Guru"),
    ]
    root = _corpus(tmp_path, rows, {})
    summary, listings, _ = _build(root, tmp_path / "out")
    assert summary["excluded"]["dupe"] == 0
    assert set(listings) == {"expert.with-zh", "expert.no-zh"}


def test_zh_only_rows_cluster_on_composite_key(tmp_path: Path) -> None:
    # en empty/whitespace ⇒ "" participates; identical zh ⇒ ("演示大师", "")
    # equal on both rows ⇒ merge.  This is composite equality, NOT the removed
    # en→zh fallback.
    rows = [
        _row("zh-rich", displayName_en="", displayName_zh="演示大师"),
        _row("zh-lite", displayName_en="   ", displayName_zh="演示大师"),
    ]
    bodies = {"zh-rich": "C" * 180, "zh-lite": "C" * 90}
    root = _corpus(tmp_path, rows, bodies)
    summary, listings, _ = _build(root, tmp_path / "out")
    assert summary["excluded"]["dupe"] == 1
    assert set(listings) == {"expert.zh-rich"}
    assert listings["expert.zh-rich"]["extra"]["alias"] == ["expert.zh-lite"]


def test_both_names_empty_never_clusters(tmp_path: Path) -> None:
    # Spec acceptance ④: both display names empty ⇒ no clause-4 key.  (Such
    # rows also fail the SPEC-001 I2 non-empty-name parse, which is orthogonal:
    # the assertion here is that clause 4 fabricates no merge event for them.)
    rows = [_row("nameless-one"), _row("nameless-two")]
    root = _corpus(tmp_path, rows, {})
    summary, _, dedupe = _build(root, tmp_path / "out")
    assert summary["excluded"]["dupe"] == 0
    assert [e for e in dedupe["entries"] if e.get("reason") == "display-name cluster"] == []


def test_cross_kind_same_displayname_not_merged(tmp_path: Path) -> None:
    # Spec acceptance ⑤: kind is part of the 5-tuple key — expert/team stay apart.
    rows = [
        _row("guru-expert", displayName_zh="演示导师", displayName_en="Demo Guru"),
        _row("guru-team", displayName_zh="演示导师", displayName_en="Demo Guru", expertType="team"),
    ]
    bodies = {"guru-expert": "D" * 120, "guru-team": "D" * 300}
    root = _corpus(tmp_path, rows, bodies)
    summary, listings, _ = _build(root, tmp_path / "out")
    assert summary["excluded"]["dupe"] == 0
    assert set(listings) == {"expert.guru-expert", "team.guru-team"}
    assert "alias" not in listings["expert.guru-expert"]["extra"]


def test_tiebreak_level2_frontmatter_keys(tmp_path: Path) -> None:
    # Equal body length ⇒ level 2: more known frontmatter keys wins.
    # Unknown keys (customKey) do not count.
    fm_rich = "---\nname: Rich\ndescription: d\nprofession: p\n---\n"
    fm_lite = "---\nname: Lite\ncustomKey: v\n---\n"
    rows = [
        _row("fm-rich", displayName_zh="演示导师", displayName_en="Demo Guru"),
        _row("fm-lite", displayName_zh="演示导师", displayName_en="Demo Guru"),
    ]
    bodies = {"fm-rich": fm_rich + "E" * 120, "fm-lite": fm_lite + "E" * 120}
    root = _corpus(tmp_path, rows, bodies)
    summary, listings, _ = _build(root, tmp_path / "out")
    assert summary["excluded"]["dupe"] == 1
    assert set(listings) == {"expert.fm-rich"}
    assert listings["expert.fm-rich"]["extra"]["alias"] == ["expert.fm-lite"]


def test_tiebreak_level3_updated_at(tmp_path: Path) -> None:
    # Equal bodies and frontmatter ⇒ level 3: newer updatedAt wins, across
    # both ISO and slash date formats (two independent clusters).
    rows = [
        _row("date-old", displayName_en="Date Pair A", updatedAt="2026-01-01T00:00:00Z"),
        _row("date-new", displayName_en="Date Pair A", updatedAt="2026-06-01T00:00:00Z"),
        _row("slash-old", displayName_en="Date Pair B", updatedAt="2026-07-01"),
        _row("slash-new", displayName_en="Date Pair B", updatedAt="2026/8/5"),
    ]
    root = _corpus(tmp_path, rows, {})
    summary, listings, _ = _build(root, tmp_path / "out")
    assert summary["excluded"]["dupe"] == 2
    assert set(listings) == {"expert.date-new", "expert.slash-new"}
    assert listings["expert.date-new"]["extra"]["alias"] == ["expert.date-old"]
    assert listings["expert.slash-new"]["extra"]["alias"] == ["expert.slash-old"]


def test_tiebreak_level4_id_ordinal_and_order_determinism(tmp_path: Path) -> None:
    # Spec acceptance ⑥: equal body / keys / date ⇒ level 4: smaller listing
    # id wins, and the outcome is invariant under CSV row-order reversal.
    rows = [
        _row("zzz-twin", displayName_zh="演示导师", displayName_en="Demo Guru"),
        _row("aaa-twin", displayName_zh="演示导师", displayName_en="Demo Guru"),
    ]
    forward = _build(_corpus(tmp_path / "fwd", rows, {}), tmp_path / "fwd-out")
    backward = _build(_corpus(tmp_path / "bwd", list(reversed(rows)), {}), tmp_path / "bwd-out")
    for summary, listings, _ in (forward, backward):
        assert summary["excluded"]["dupe"] == 1
        assert set(listings) == {"expert.aaa-twin"}
        assert listings["expert.aaa-twin"]["extra"]["alias"] == ["expert.zzz-twin"]
    assert count_line(forward[0]) == count_line(backward[0])
    assert forward[1] == backward[1]


def test_clause3_alias_preserved_and_keys_not_mixed(tmp_path: Path) -> None:
    # A clause-3 survivor (alias_of retirement) that also wins a clause-4
    # cluster keeps BOTH chains: extra.alias carries retired + twin ids,
    # extra.dedupe_of stays untouched, and the audit counts each drop once.
    rows = [
        _row("CurrentEdition", displayName_en="Demo Guru", alias_of="RetiredEdition"),
        _row("RetiredEdition", displayName_en="Demo Guru Legacy"),
        _row("TwinEdition", displayName_en="demo guru"),
    ]
    bodies = {"CurrentEdition": "F" * 300, "RetiredEdition": "F" * 100, "TwinEdition": "F" * 150}
    root = _corpus(tmp_path, rows, bodies)
    summary, listings, dedupe = _build(root, tmp_path / "out")
    assert summary["excluded"]["dupe"] == 2
    assert set(listings) == {"expert.currentedition"}
    alias = listings["expert.currentedition"]["extra"]["alias"]
    assert "expert.retirededition" in alias
    assert "expert.twinedition" in alias
    assert "dedupe_of" not in listings["expert.currentedition"]["extra"]
    assert len(dedupe["entries"]) == 2
    assert sum(e["merged"] for e in dedupe["entries"]) == 2
    by_reason = {e.get("reason", "alias-of") for e in dedupe["entries"]}
    assert by_reason == {"alias-of", "display-name cluster"}
    assert any(e.get("alias_of") == "RetiredEdition" for e in dedupe["entries"])


def test_brand_excluded_twin_does_not_cluster(tmp_path: Path) -> None:
    # L-BRAND runs before clause 4: a brand-excluded row sharing the display
    # name never joins the cluster and never inflates the dupe counter.
    rows = [
        _row("clean-guru", displayName_en="Demo Guru"),
        _row("branded-guru", displayName_en="Demo Guru", displayName_zh="Brandco 导师"),
    ]
    bodies = {"clean-guru": "G" * 200, "branded-guru": "G" * 500}
    lexicon = {"name_tokens": ["brandco"], "zone_categories": [], "body_terms": []}
    root = _corpus(tmp_path, rows, bodies, lexicon=lexicon)
    summary, listings, dedupe = _build(root, tmp_path / "out")
    assert summary["excluded"]["brand"] == 1
    assert summary["excluded"]["dupe"] == 0
    assert set(listings) == {"expert.clean-guru"}
    assert "alias" not in listings["expert.clean-guru"]["extra"]
    assert dedupe["entries"] == []


def test_shared_fixture_corpus_unchanged(corpus_run: dict[str, Any]) -> None:
    # Regression guard: clause 4 is a no-op on the shared fixture baseline
    # (its alias pair has different display names), so the approved SPEC-007
    # §6 counts stand and no residual composite cluster survives.
    assert corpus_run["count_line"] == "excluded={brand:70,broken:12,dupe:17,curated:0} kept=367"
    clusters: dict[tuple[str, str, str], list[str]] = {}
    for item in corpus_run["listings"]:
        i18n = item.get("i18n") or {}
        zh = str((i18n.get("zh") or {}).get("name", "")).strip().casefold()
        en = str((i18n.get("en") or {}).get("name", "")).strip().casefold()
        if zh or en:
            clusters.setdefault((item["kind"], zh, en), []).append(item["id"])
    assert {key: ids for key, ids in clusters.items() if len(ids) > 1} == {}
    aishifu = [item for item in corpus_run["listings"] if item["id"] == "expert.aishifu"]
    assert len(aishifu) == 1
    assert "expert.aishilegacy" in aishifu[0]["extra"]["alias"]


def test_cluster_key_requires_raw_record() -> None:
    # t8 removed the i18n fallback: a bare payload (no DraftRecord) has no raw
    # displayName columns ⇒ both empty ⇒ None ⇒ it never joins a cluster.
    bare = {
        "id": "expert.bare",
        "kind": "expert",
        "i18n": {"en": {"name": "Demo Guru"}},
        "extra": {},
    }
    other = {
        "id": "expert.other",
        "kind": "expert",
        "i18n": {"en": {"name": "demo guru"}},
        "extra": {},
    }
    assert _displayname_cluster_key(bare) is None
    kept, dropped = merge_displayname_pairs([bare, other])
    assert dropped == 0
    assert len(kept) == 2


def test_merge_displayname_pairs_unit_composite_and_id_tiebreak() -> None:
    # With raw records the composite key clusters; root=None degrades richness
    # to (0,0) and equal updatedAt ties level 3 ⇒ level-4 id ordinal decides.
    zeta = _unit_payload("zeta", en="Demo Guru", updated="2026-01-01")
    alpha = _unit_payload("alpha", en="demo guru", updated="2026-01-01")
    assert _displayname_cluster_key(zeta) == ("expert", "", "demo guru", "", "")
    kept, dropped = merge_displayname_pairs([zeta, alpha])
    assert dropped == 1
    assert kept == [alpha]
    assert alpha["extra"]["alias"] == ["expert.zeta"]

    # Distinct zh under a shared en never clusters (composite, not en-first).
    left = _unit_payload("left", zh="董秘", en="Demo Guru")
    right = _unit_payload("right", zh="长文", en="Demo Guru")
    kept, dropped = merge_displayname_pairs([left, right])
    assert dropped == 0
    assert len(kept) == 2


def test_merge_displayname_pairs_transfers_loser_chains() -> None:
    # A clause-4 loser that already carried clause-3 alias / clause-1
    # dedupe_of chains hands them to the winner — no provenance is lost.
    winner = _unit_payload("winner", en="Demo Guru", updated="2026-09-01")
    loser = _unit_payload("loser", en="Demo Guru", updated="2026-01-01")
    loser["extra"]["alias"] = ["expert.older"]
    loser["extra"]["dedupe_of"] = ["ledger-x"]
    kept, dropped = merge_displayname_pairs([loser, winner])
    assert dropped == 1
    assert kept == [winner]
    assert winner["extra"]["alias"] == ["expert.older", "expert.loser"]
    assert winner["extra"]["dedupe_of"] == ["ledger-x"]
