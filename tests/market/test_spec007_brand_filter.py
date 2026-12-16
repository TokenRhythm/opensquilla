"""SPEC-007 §6 / SPEC-002 §2.6: L-BRAND exclusion ledger.

Name-level hits (63 corpus rows), zone-category hits (9), and team-member
name hits (union 70) are excluded from the catalog and reported in
``audit/branded_excluded.json``; body-only mentions are kept uncleaned with
``extra.brand_mention=true`` (SPEC-007 §2).
"""

from __future__ import annotations

import re


def _listing_ids(run):
    return {item["id"] for item in run["listings"]}


def test_all_ground_truth_brands_excluded(corpus_run):
    gt = corpus_run["ground"]
    ids = _listing_ids(corpus_run)
    brand_ids = (
        set(gt["brand_name_ids"]) | set(gt["brand_zone_ids"]) | set(gt["brand_member_ids"])
    ) - set(gt["brand_id_survivors"])
    assert brand_ids, "fixture must carry brand ground truth"
    assert not (brand_ids & ids), f"branded ids leaked into catalog: {sorted(brand_ids & ids)}"


def test_core_samples_survive(corpus_run):
    gt = corpus_run["ground"]
    ids = _listing_ids(corpus_run)
    present = [c for c in gt["core_sample_ids"] if c in ids]
    assert len(present) >= 20, "the 20 core samples must survive the filters"


def test_zone_categories_excluded(corpus_run):
    gt = corpus_run["ground"]
    zone = set(gt["brand_zone_ids"])
    ids = _listing_ids(corpus_run)
    assert zone and not (zone & ids)


def test_team_member_hits_excluded(corpus_run):
    gt = corpus_run["ground"]
    member_hits = set(gt["brand_member_ids"])
    ids = _listing_ids(corpus_run)
    assert member_hits, "fixture must carry team-member brand hits"
    assert not (member_hits & ids)


def test_body_mentions_kept_uncleaned(corpus_run):
    gt = corpus_run["ground"]
    assert gt["mention_only_ids"], "fixture must carry body-only mention rows"
    listings = {item["id"]: item for item in corpus_run["listings"]}
    lexicon = re.compile(r"(?i)aurora|nimbus|rivercity|harborlink")
    for mid in gt["mention_only_ids"]:
        listing = listings[mid]
        assert listing["extra"]["brand_mention"] is True
        # body text is NOT cleaned: the brand word still sits in the summary
        assert lexicon.search(listing["summary"]), mid
        # and in the i18n box too (we keep the original text, loss-aware)
        assert any(
            lexicon.search(v)
            for entry in listing["i18n"].values()
            for v in entry.values()
            if isinstance(v, str)
        )


def test_exclusion_reasons_are_name_zone_member(corpus_run):
    reasons = {e["reason"] for e in corpus_run["brand"]["entries"]}
    assert reasons <= {"name", "zone", "member"}
    counts: dict[str, int] = {}
    for e in corpus_run["brand"]["entries"]:
        counts[e["reason"]] = counts.get(e["reason"], 0) + 1
    gt = corpus_run["ground"]
    assert counts.get("name", 0) >= len(gt["brand_name_ids"]) - len(gt["brand_id_survivors"])
    assert counts.get("zone", 0) >= len(gt["brand_zone_ids"])
    assert counts.get("member", 0) >= len(gt["brand_member_ids"])


def test_audit_entries_carry_evidence(corpus_run):
    for entry in corpus_run["brand"]["entries"]:
        assert entry["reason"] in {"name", "zone", "member"}
        assert re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,127}", entry["id"]), entry["id"]
        # SPEC-007 §6 evidence: name/member exclusions quote the matched
        # tokens; zone exclusions quote the offending category instead.
        if entry["reason"] == "zone":
            assert entry.get("category")
        else:
            assert entry.get("matched"), f"brand entry without evidence: {entry}"
