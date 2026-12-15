"""SPEC-002 §5: mapping a full local corpus through the adapter pipeline.

Runs the 466-row fixture corpus (431 expert + 35 team rows; SPEC-002 §3
headers) through ``LocalSource`` and asserts the row → listing contract:
ids, kinds, i18n maps, tags, risk/provenance, artifact digests, description
files, and the loss-aware ``extra`` boxes (unknown columns, member data).
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path

from opensquilla.market.sources import LocalSource, build_catalog

FIXTURES = Path(__file__).parent / "fixtures"
CORPUS = FIXTURES / "corpus"


def _read_corpus_rows() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for name in ("experts.csv", "teams.csv"):
        with (FIXTURES / "corpus" / name).open("r", encoding="utf-8-sig", newline="") as handle:
            rows.extend(csv.DictReader(handle))
    return rows


def test_corpus_matches_spec_shape():
    """The fixture reproduces the SPEC-002 §3 column set exactly."""

    header = next(
        csv.reader(
            (FIXTURES / "corpus" / "experts.csv").open("r", encoding="utf-8-sig", newline="")
        )
    )
    assert header[:25] == [
        "source", "id", "expertType", "plugin",
        "displayName_zh", "displayName_en", "profession_zh", "profession_en",
        "category", "desc_zh", "desc_en", "author_zh", "author_en",
        "visibility", "isOPC", "createdAt", "updatedAt", "promptFile", "avatar",
        "tags_zh", "tags_en", "quickPrompts_zh", "defaultInitPrompt_zh",
        "memberCount", "members",
    ]
    # plus the two loss-aware extras the fixture exercises
    assert "unknownColumn" in header and "alias_of" in header


def test_full_mapping_counts(corpus_run):
    gt = corpus_run["ground"]
    listings = corpus_run["listings"]
    assert len(listings) == gt["counts"]["kept"] == 367
    ids = [item["id"] for item in listings]
    assert len(ids) == len(set(ids)), "catalog ids must be unique"
    kinds = {item["kind"] for item in listings}
    assert kinds == {"expert", "team"}
    adapters = {item["source"]["adapter"] for item in listings}
    assert adapters == {"local"}


def test_row_maps_to_listing_contract_fields(corpus_run):
    gt = corpus_run["ground"]
    assert len(gt["core_sample_ids"]) >= 20
    for lid in gt["core_sample_ids"]:
        listing = next(item for item in corpus_run["listings"] if item["id"] == lid)
        # SPEC-001 §4: name/summary travel as i18n maps (top-level i18n
        # box); the flat name/summary are the resolved default strings.
        assert isinstance(listing["name"], str) and listing["name"]
        assert isinstance(listing["summary"], str) and listing["summary"]
        # i18n box keyed by language: each language carries name + summary.
        assert {"zh", "en"} <= set(listing["i18n"])
        assert listing["source"]["adapter"] == "local"
        assert listing["source"]["identifier"]
        assert listing["i18n"]["en"]["name"] == listing["name"]
        assert listing["i18n"]["zh"]["name"]
        # SPEC-002 §3: category / plugin / timestamps land in extra
        assert listing["extra"]["category"]
        assert listing["extra"]["plugin"]
        assert re.match(r"^\d{4}-\d{2}-\d{2}T", listing["extra"]["updated_at"])
        # tags respect SPEC-001 limits
        assert len(listing["tags"]) <= 32
        for tag in listing["tags"]:
            assert len(tag) <= 64


def test_visibility_maps_to_risk(corpus_run):
    # SPEC-002 §3: visibility non-public → risk.level high
    privates = [
        item for item in corpus_run["listings"]
        if (item["extra"] or {}).get("visibility") == "private"
    ]
    assert privates, "fixture must carry private rows"
    assert all(item["risk"]["level"] == "high" for item in privates)


def test_provenance_carries_ledger_and_maintainer(corpus_run):
    listing = next(item for item in corpus_run["listings"] if item["id"] == "expert.core-00")
    # SPEC-002 §3 maps the corpus `source` column onto the ledger identifier
    # and the author columns onto provenance.maintained_by.
    assert listing["source"]["identifier"].endswith("-ledger")
    assert listing["provenance"]["origin"] == "local"
    assert listing["provenance"]["maintained_by"].startswith("author-")
    assert listing["extra"]["created_at"] and listing["extra"]["updated_at"]


def test_team_row_maps_kind_and_members(corpus_run):
    rows = {r["id"]: r for r in _read_corpus_rows()}
    raw_id = "team-01"
    listing = next(item for item in corpus_run["listings"] if item["id"] == "team.team-01")
    assert listing["kind"] == "team"
    members = listing["extra"]["members"]
    assert len(members) == 3
    # SPEC-002 §3: the `members` column is a ;;-separated record; the role
    # lives in the [..] marker of the chunk head ("wf_root[lead] …"), and
    # the display name follows the marker.
    assert members[0]["ref"] == "wf_root"
    assert members[0]["role"] == "lead"
    assert members[0]["name"] == "组长1"
    assert members[0]["prompt_file"] == "/plugins/t/agents/boss1.md"
    assert members[0]["avatar"] == "avatars/a.png"
    # member_json is the JSON-stringified view of the same parse
    assert json.loads(listing["extra"]["member_json"]) == members
    assert listing["extra"]["member_count"] == rows[raw_id]["memberCount"]


def test_body_and_avatar_refs_are_relative(corpus_run):
    # SPEC-002 §3: promptFile → relative artifact ref; absolute spellings
    # (the ``/plugins/...`` chunks inside members) never reach the catalog.
    for listing in corpus_run["listings"]:
        ref = (listing.get("artifact") or {}).get("ref") or ""
        assert not ref.startswith("/") and ":" not in ref
        avatar = (listing.get("avatars") or [""])[0]
        assert not avatar.startswith("/") and ":" not in avatar


def test_artifact_digests_are_real(corpus_run):
    target = next(item for item in corpus_run["listings"] if item["id"] == "expert.core-00")
    ref = target["artifact"]["ref"]
    body = (FIXTURES / "corpus" / ref).read_bytes()
    assert target["artifact"]["sha256"] == hashlib.sha256(body).hexdigest()
    assert target["description_file"] == ref
    assert all(
        item["artifact"]["sha256"]
        for item in corpus_run["listings"]
        if item["id"].startswith("expert.") and item.get("artifact")
    )


def test_unknown_columns_survive(corpus_run):
    # SPEC-002 §5: header-driven mapper keeps unrecognised columns loss-aware.
    gt = corpus_run["ground"]
    assert gt["unknown_col_ids"], "fixture must carry unknown-column losers"
    for lid in gt["unknown_col_ids"]:
        listing = next(item for item in corpus_run["listings"] if item["id"] == lid)
        assert "unknownColumn" in listing["extra"]["unknown_columns"]


def test_second_scan_is_identical(corpus_run):
    # SPEC-002 §2.6: filters run on every scan, and a rescan of the same
    # root yields the identical audit ledger (idempotence).
    out2 = corpus_run["out"].parent / "rescan"
    summary2 = build_catalog(
        [LocalSource(root=CORPUS)],
        out2,
        catalog_id="fixture-corpus",
        generated_at="2026-11-17T00:00:00Z",
    )
    assert summary2["excluded"] == corpus_run["summary"]["excluded"]
    assert summary2["kept"] == corpus_run["summary"]["kept"]
    second_brand = json.loads(
        (out2 / "audit" / "branded_excluded.json").read_text(encoding="utf-8")
    )
    second_broken = json.loads((out2 / "audit" / "broken.json").read_text(encoding="utf-8"))
    first_audit = (corpus_run["brand"]["count"], corpus_run["broken"]["count"])
    assert (second_brand["count"], second_broken["count"]) == first_audit
    assert summary2["catalog"]["listings"] == corpus_run["catalog"]["listings"]
