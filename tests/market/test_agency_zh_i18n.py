"""Curated zh display names + one-line summaries for agency-agents personas.

r8 data-level i18n (ADR 0005): :mod:`opensquilla.market.persona_zh` carries a
human-authored zh ``name``/``summary`` per pinned persona, keyed by listing id
(``expert.<manifest slug>``).  The agency adapter writes it into
``Listing.i18n`` and ``Listing.localized`` renders zh, falling back to the
upstream English base for every other locale and for personas without an
entry (a missing translation is never an error, a malformed one is).

The 284 persona ids are the pinned ``msitarzewski/agency-agents`` manifests at
commit ``6eb926312021d8389d5d5748bc00ff1570cbaf4e``; ``EXPECTED_KEY_DIGEST``
pins that one-to-one coverage so an accidental key rename/loss fails here
instead of silently dropping a Chinese name from the market.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from typing import cast

from opensquilla.market.contracts import (
    MAX_I18N_SUMMARY_LENGTH,
    MAX_NAME_LENGTH,
    Catalog,
    Listing,
)
from opensquilla.market.persona_zh import PERSONA_ZH, persona_zh
from opensquilla.market.sources import AgencyAgentsSource, build_catalog_payload

COMMIT = "0123456789abcdef0123456789abcdef01234567"
OWNER_REPO = "acme/personas"
EXPECTED_COUNT = 284
# sha256 over the newline-joined sorted listing ids of the pinned catalog.
EXPECTED_KEY_DIGEST = "2a6e0d648a0519c85237820f8c52d43fa7a58a7cf6f4c13e1384e6e10c2e8bcf"

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_KEY_RE = re.compile(r"^expert\.[a-z0-9][a-z0-9-]*$")
_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")


def _digest(keys: Iterable[str]) -> str:
    return hashlib.sha256("\n".join(sorted(keys)).encode("utf-8")).hexdigest()


def _manifest_tree(ids: Iterable[str]) -> list[tuple[str, str, str]]:
    """One upstream-style markdown manifest per listing id (English base text)."""

    tree: list[tuple[str, str, str]] = []
    for index, listing_id in enumerate(sorted(ids)):
        slug = listing_id.split(".", 1)[1]
        markdown = (
            "---\n"
            f"name: Upstream {slug}\n"
            f"description: Upstream summary for {slug}.\n"
            "---\n"
            f"# Upstream {slug}\n"
        )
        tree.append((f"engineering/{slug}.md", f"{index + 1:040x}", markdown))
    return tree


class _Fetchers:
    def __init__(self, tree: list[tuple[str, str, str]]) -> None:
        self.tree = tree
        self.tree_calls: list[tuple[str, str]] = []
        self.blob_calls: list[tuple[str, str, str]] = []

    def fetch_tree(self, owner_repo: str, commit: str):
        self.tree_calls.append((owner_repo, commit))
        return [(path, blob) for path, blob, _text in self.tree], ""

    def fetch_blob(self, owner_repo: str, commit: str, blob: str):
        self.blob_calls.append((owner_repo, commit, blob))
        assert _SHA40_RE.match(blob)
        for _path, sha, text in self.tree:
            if sha == blob:
                return text, ""
        return "", "not found"


def _source(
    tree: list[tuple[str, str, str]], *, granularity: str = "file"
) -> tuple[AgencyAgentsSource, _Fetchers]:
    fetchers = _Fetchers(tree)
    source = AgencyAgentsSource(
        OWNER_REPO,
        commit=COMMIT,
        fetcher=fetchers.fetch_tree,
        blob_fetcher=fetchers.fetch_blob,
        granularity=granularity,
    )
    return source, fetchers


def _catalog_payload_for(ids: Iterable[str]) -> dict[str, object]:
    """Adapter-produced listing payloads as a catalog envelope (inline)."""

    source, _ = _source(_manifest_tree(ids))
    result = source.discover_result()
    assert result.ok
    records = [draft.record for draft in result.drafts if draft.record is not None]
    assert len(records) == len(result.drafts)
    payloads = [record.payload for record in records]
    return build_catalog_payload(
        payloads, catalog_id="r8-zh-test", generated_at="2026-12-12T00:00:00Z"
    )


# ---------------------------------------------------------------------------
# curated table
# ---------------------------------------------------------------------------


def test_curated_table_covers_the_pinned_284_personas():
    keys = list(PERSONA_ZH)
    assert len(keys) == EXPECTED_COUNT
    assert len(set(keys)) == EXPECTED_COUNT
    assert _digest(keys) == EXPECTED_KEY_DIGEST
    assert all(_KEY_RE.match(key) for key in keys), [key for key in keys if not _KEY_RE.match(key)]
    # listing ids are unique per manifest slug: one zh row per persona.
    slugs = [key.split(".", 1)[1] for key in keys]
    assert len(set(slugs)) == EXPECTED_COUNT


def test_every_entry_is_a_chinese_name_and_one_line_summary():
    for listing_id, entry in PERSONA_ZH.items():
        assert set(entry) == {"name", "summary"}, listing_id
        name = entry["name"]
        summary = entry["summary"]
        assert isinstance(name, str) and isinstance(summary, str), listing_id
        assert name.strip() == name and summary.strip() == summary, listing_id
        assert _CJK_RE.search(name), listing_id
        assert _CJK_RE.search(summary), listing_id
        assert len(name) <= MAX_NAME_LENGTH, listing_id
        assert len(summary) <= MAX_I18N_SUMMARY_LENGTH, listing_id
        # one sentence, rendered on a single line in the picker
        assert "\n" not in name and "\n" not in summary, listing_id
        assert summary.endswith("。"), listing_id


def test_persona_zh_wraps_entries_in_the_zh_i18n_block():
    listing_id = "expert.engineering-backend-architect"
    entry = PERSONA_ZH[listing_id]
    assert persona_zh(listing_id) == {"zh": {"name": entry["name"], "summary": entry["summary"]}}
    assert persona_zh("expert.not-a-real-persona") == {}
    assert persona_zh("") == {}


def test_persona_zh_drops_a_malformed_row_locally(monkeypatch):
    table = cast(dict[str, dict[str, str]], PERSONA_ZH)
    listing_id = "expert.engineering-backend-architect"
    monkeypatch.setitem(
        table, listing_id, {"name": "超" * (MAX_NAME_LENGTH + 1), "summary": "摘要。"}
    )
    assert persona_zh(listing_id) == {}

    monkeypatch.setitem(table, listing_id, {"name": "名字", "summary": "  "})
    assert persona_zh(listing_id) == {}

    monkeypatch.setitem(table, listing_id, {"name": "名字", "summary": 42})
    assert persona_zh(listing_id) == {}


# ---------------------------------------------------------------------------
# adapter wiring: every curated persona carries its zh block
# ---------------------------------------------------------------------------


def test_adapter_emits_zh_i18n_for_every_curated_persona():
    tree = _manifest_tree(PERSONA_ZH)
    source, _ = _source(tree)
    result = source.discover_result()

    assert result.ok and not result.partial
    assert result.diagnostics == []
    assert result.audit["files"] == EXPECTED_COUNT
    assert result.audit["listed"] == EXPECTED_COUNT
    assert result.audit["skipped"] == 0
    assert result.audit["granularity"] == "file"
    assert len(result.drafts) == EXPECTED_COUNT

    drafts = {draft.listing.id: draft for draft in result.drafts}
    assert set(drafts) == set(PERSONA_ZH)
    for listing_id, entry in PERSONA_ZH.items():
        draft = drafts[listing_id]
        listing = draft.listing
        assert dict(listing.i18n) == {"zh": dict(entry)}
        assert listing.localized("name", "zh") == entry["name"]
        assert listing.localized("summary", "zh") == entry["summary"]
        # non-zh locales keep the upstream English base
        assert listing.localized("name", "en") == listing.name
        assert listing.localized("summary", "en") == listing.summary
        assert listing.localized("name", "zh-CN") == listing.name
        assert listing.localized("name", None) == listing.name
        # the emitted payload re-parses without a single contract diagnostic
        reparsed, notes = Listing.try_from_payload(draft.record.payload)
        assert notes == [], (listing_id, [note.code for note in notes])
        assert reparsed is not None
        assert reparsed.localized("name", "zh") == entry["name"]


def test_catalog_built_from_curated_personas_keeps_zh_fields():
    payload = _catalog_payload_for(PERSONA_ZH)
    assert payload["listings"] == EXPECTED_COUNT
    inline_raw = payload["listings_inline"]
    assert isinstance(inline_raw, list) and len(inline_raw) == EXPECTED_COUNT
    catalog, notes = Catalog.try_from_payload(payload, verify_inline=True)
    assert notes == [], [note.code for note in notes]
    assert catalog is not None
    inline = list(catalog.listings_inline)
    assert len(inline) == EXPECTED_COUNT
    for listing in inline:
        entry = PERSONA_ZH[listing.id]
        assert listing.localized("name", "zh") == entry["name"]
        assert listing.localized("summary", "zh") == entry["summary"]


# ---------------------------------------------------------------------------
# fallback + boundaries
# ---------------------------------------------------------------------------


def test_persona_without_entry_falls_back_to_the_english_base():
    listing_id = "expert.engineering-brand-new-persona"
    assert listing_id not in PERSONA_ZH
    tree = [
        (
            "engineering/engineering-brand-new-persona.md",
            "f" * 40,
            "---\nname: Brand New Persona\ndescription: Fresh upstream persona.\n---\n",
        )
    ]
    source, _ = _source(tree)
    result = source.discover_result()

    assert result.ok and result.diagnostics == []
    assert len(result.drafts) == 1
    draft = result.drafts[0]
    assert draft.listing.id == listing_id
    assert dict(draft.listing.i18n) == {}
    assert "i18n" not in draft.record.payload
    assert draft.listing.localized("name", "zh") == "Brand New Persona"
    assert draft.listing.localized("summary", "zh") == "Fresh upstream persona."


def test_repo_granularity_listing_carries_no_zh_block():
    source, _ = _source(_manifest_tree(PERSONA_ZH), granularity="repo")
    result = source.discover_result()
    assert result.ok and len(result.drafts) == 1
    assert dict(result.drafts[0].listing.i18n) == {}
    assert result.drafts[0].listing.localized("name", "zh") == result.drafts[0].listing.name


def test_contract_rejects_malformed_zh_entries_instead_of_rendering_them():
    """Boundary proof: over-long / bad-tag zh values never reach a surface."""

    def payload(**i18n: object) -> dict[str, object]:
        return {
            "id": "expert.engineering-sample-persona",
            "kind": "expert",
            "name": "Sample Persona",
            "summary": "Sample summary.",
            "source": {
                "adapter": "tap",
                "identifier": OWNER_REPO,
                "homepage": f"https://github.com/{OWNER_REPO}",
            },
            "artifact": {
                "mode": "cite",
                "ref": f"{OWNER_REPO}@{COMMIT}:engineering/sample-persona.md",
                "sha256": "0" * 64,
            },
            "i18n": {
                "zh": {
                    "name": i18n.get("name", "示例专家"),
                    "summary": i18n.get("summary", "示例摘要。"),
                }
            },
        }

    listing, notes = Listing.try_from_payload(payload())
    assert notes == [] and listing is not None
    assert listing.localized("name", "zh") == "示例专家"

    too_long, notes = Listing.try_from_payload(payload(name="名" * (MAX_NAME_LENGTH + 1)))
    assert too_long is None
    assert [note.code for note in notes] == ["LISTING_I18N_VALUE_TOO_LONG"]

    bad_tag = payload()
    bad_tag["i18n"] = {"not a tag!": {"name": "示例专家"}}
    bad_listing, notes = Listing.try_from_payload(bad_tag)
    assert bad_listing is None
    assert [note.code for note in notes] == ["LISTING_I18N_LANG_INVALID"]
