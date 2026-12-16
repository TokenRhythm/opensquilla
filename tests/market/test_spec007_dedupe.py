"""SPEC-007 §6: L-DUPE merge accounting on the corpus run (SPEC-002 §2.6).

The corpus designs three merge flavours: same-ledger exact pairs, cross-ledger
pairs, a body-identical cluster (kept once), an AiShifu-style alias merge, and
three cross-source id collisions folded at build time.  Dupe accounting is in
MERGED ROWS (audit ``merged`` sums), matching the count line's dupe:17.
"""

from __future__ import annotations


def _by_id(corpus_run):
    return {item["id"]: item for item in corpus_run["listings"]}


def test_same_ledger_pairs_kept_once(corpus_run):
    ground = corpus_run["ground"]
    by_id = _by_id(corpus_run)
    # Six same-ledger pairs share (id, promptFile): the survivor stays and
    # records the merged twin in extra.dedupe_of.
    survivors = [f"expert.clean-50{i}" for i in range(1, 7)]
    for ident in survivors:
        listing = by_id[ident]
        assert listing["extra"]["dedupe_of"], ident
        assert listing["source"]["extra"]["ledgers"], ident
    # No other id from the exact-pair ground duplicates a catalog entry.
    ids = [item["id"] for item in corpus_run["listings"]]
    for ident in ground["dupe_exact_ids"]:
        assert ids.count(ident) == 1, ident


def test_cross_ledger_pairs_merge_ledgers(corpus_run):
    by_id = _by_id(corpus_run)
    for i in range(1, 6):
        listing = by_id[f"expert.clean-51{i}"]
        assert sorted(listing["source"]["extra"]["ledgers"]) == [
            "nimbus-ledger",
            "rivercity-ledger",
        ]
        assert listing["extra"]["dedupe_of"] == ["nimbus-ledger"]


def test_migraq_cluster_merged_once(corpus_run):
    by_id = _by_id(corpus_run)
    ids = [item["id"] for item in corpus_run["listings"]]
    assert ids.count("expert.migraqcluster") == 1  # 3 body-identical rows -> 1
    cluster = by_id["expert.migraqcluster"]
    assert sorted(cluster["source"]["extra"]["ledgers"]) == [
        "harborlink-ledger",
        "nimbus-ledger",
        "rivercity-ledger",
    ]
    assert cluster["extra"]["dedupe_of"] == ["nimbus-ledger", "harborlink-ledger"]


def test_ali_shifu_merge_leaves_alias(corpus_run):
    ground = corpus_run["ground"]
    by_id = _by_id(corpus_run)
    survivor = by_id["expert.aishifu"]
    assert "expert.aishilegacy" in survivor["extra"]["alias"]
    for retired in ground["alias_retired_ids"]:
        assert retired not in by_id  # the retired side never ships
    assert "expert.aishilegacy" not in by_id


def test_cross_source_collision_survivors(corpus_run):
    ground = corpus_run["ground"]
    by_id = _by_id(corpus_run)
    for ident in ground["collision_ids"]:
        survivor = by_id[ident]
        # First-seen (nimbus mirror) keeps its slot; the later rivercity
        # copy is recorded as merged, and both ledgers are unioned (I3).
        assert survivor["source"]["identifier"] == "nimbus-ledger"
        assert "rivercity-ledger" in survivor["source"]["extra"]["ledgers"]
        assert "nimbus-ledger" in survivor["source"]["extra"]["ledgers"]
        assert "rivercity-ledger" in survivor["extra"]["dedupe_of"]


def test_duplicate_survivors_are_loss_aware(corpus_run):
    # SPEC-002 §2.6 (I3 loss-aware): every survivor of an L-DUPE merge must
    # carry provenance — extra.dedupe_of (merged-away id/ledger) plus the
    # full ledger union on source.extra.ledgers — so the merge is auditable
    # from the catalog alone.
    by_id = _by_id(corpus_run)
    dedupe = corpus_run["dedupe"]
    audited_survivors = {
        entry["id"] for entry in dedupe["entries"] if entry["kept"] == 1
    }
    assert len(audited_survivors) == 15  # 11 pairs + cluster + 3 collisions
    for ident in audited_survivors:
        listing = by_id[ident]
        assert listing["extra"].get("dedupe_of"), f"{ident} merged without provenance"
        ledgers = listing["source"]["extra"]["ledgers"]
        assert listing["source"]["identifier"] in ledgers
        # Same-ledger twins merge within one ledger (len 1); cross-ledger
        # pairs, the cluster and collisions carry the full union.
        assert len(ledgers) >= 1, ident
    # The alias survivor is provenance-bearing the other way: extra.alias.
    survivor = by_id["expert.aishifu"]
    assert "expert.aishilegacy" in survivor["extra"]["alias"]






def test_dedupe_audit_merged_rows_sum_seventeen(corpus_run):
    dedupe = corpus_run["dedupe"]
    assert dedupe["count"] == 16  # merge EVENTS (groups), not rows
    total_merged = sum(entry["merged"] for entry in dedupe["entries"])
    assert total_merged == 17  # SPEC-007 §6 count line: dupe:17 rows
    for entry in dedupe["entries"]:
        assert entry["sources"], entry
        assert isinstance(entry["kept"], int)


def test_dedupe_audit_covers_every_rule(corpus_run):
    ground = corpus_run["ground"]
    dedupe = corpus_run["dedupe"]
    entries = {entry["id"]: entry for entry in dedupe["entries"]}
    # same-ledger + cross-ledger survivors, the cluster, both collision forms
    for i in range(1, 7):
        assert f"expert.clean-50{i}" in entries
    for i in range(1, 6):
        assert f"expert.clean-51{i}" in entries
    assert entries["expert.migraqcluster"]["merged"] == 2
    alias_entry = entries["expert.aishilegacy"]
    assert alias_entry["kept"] == 0 and alias_entry["alias_of"] == "AishiLegacy"
    for ident in ground["collision_ids"]:
        assert entries[ident]["reason"] == "cross-source id collision"


def test_no_broken_row_counts_as_dupe(corpus_run):
    ground = corpus_run["ground"]
    dedupe_ids = {entry["id"] for entry in dedupe_entries(corpus_run)}
    for ident in ground["broken_ids"]:
        assert ident not in dedupe_ids


def dedupe_entries(corpus_run):
    return corpus_run["dedupe"]["entries"]
