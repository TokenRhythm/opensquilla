"""L-BRAND / L-BROKEN / L-DUPE filters for the ``local`` source (SPEC-002 §2.6).

The three hard rules of specs/SPEC-002-source-adapters.md §2.6 live here, in
the *adapter*, so every ``--source`` rescan re-applies them (ADR 0004: the
filter is code, not a one-off manual cleaning of the corpus).

None of the numbers from SPEC-007 (70/12/17/365) are constants in this
module.  They are the acceptance baseline of *one audited corpus instance*;
here the rules run on data-driven lexicons, and the fixture corpus in
``tests/market/fixtures/corpus`` reproduces the same shape with a smaller
neutral scale (SPEC-002 §3 定位注: 审计数字仅为 fixture 基线).

PR neutrality (ADR 0004): this file contains zero brand names, zero corpus
paths, zero fork-specific identifiers.  Lexicon *values* ship as fixture
data; the matching code below knows only categories, not contents.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

__all__ = [
    "BrandLexicon",
    "BrandVerdict",
    "Exclusion",
    "FilterCounts",
    "FilterOutcome",
    "FilterReport",
    "RowView",
    "apply_row_filters",
    "brand_check",
    "build_exclusion_report",
    "dedupe_records",
    "is_broken_row",
    "load_brand_lexicon",
    "record_sort_key",
]


# ---------------------------------------------------------------------------
# Neutral row view
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RowView:
    """Everything the filters need to know about one source row.

    Adapters build this from their raw records so the filter rules stay a
    pure function of the view; a new source format only needs a new mapper,
    never a new filter.
    """

    row_id: str
    kind: str
    name_fields: tuple[str, ...] = ()
    category: str = ""
    prompt_ref: str = ""
    members: tuple[tuple[str, tuple[str, ...]], ...] = ()
    """Team members as ``(member_id, member_name_fields)`` — L-BRAND applies
    to the member composition too (SPEC-002 §2.6: 品牌成员构成的团一并剔)."""

    body_text: str = ""
    display_id: str = ""
    """Original-corpus id before lowercasing; recorded in audit artifacts."""


# ---------------------------------------------------------------------------
# L-BRAND
# ---------------------------------------------------------------------------

_ASCII_WORD_RE = re.compile(r"^[a-z0-9_.-]+$")


def _compile_ascii(token: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])")


@dataclass(frozen=True)
class BrandLexicon:
    """Data-driven brand vocabulary (SPEC-002 §2.6 L-BRAND).

    ``name_tokens``  — matched case-insensitively against id/name/profession
                       fields; entries are ASCII words (word-boundary scoped,
                       so ``doc`` must not fire inside ``dockerfile``).  CJK
                       words have no word separators, so they live in
                       ``body_terms`` and never exclude by themselves.
    ``zone_categories`` — a row whose category is in this set is excluded
                       regardless of its name (the boundary samples: a
                       generic name parked in a branded category).
    ``body_terms``   — presence sets ``extra.brand_mention`` but never
                       excludes (正文品牌词保留并标记).

    The lexicon is *loaded*, never embedded: real vocabularies live in audit
    artifacts (fork-local) or test fixtures, not in shipped source.
    """

    name_tokens: tuple[str, ...] = ()
    zone_categories: frozenset[str] = frozenset()
    body_terms: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        ascii_parts = [t for t in self.name_tokens if _ASCII_WORD_RE.match(t)]
        # name-level matching is ASCII-word-scoped by design (SPEC-002 §2.6:
        # the rule fires on identifier-shaped brand tokens).  CJK brand words
        # live in body_terms — they still light extra.brand_mention, and a CJK
        # hit inside a *name* field is still a body term because name text is
        # part of the body scan.
        cjk_parts = sorted(
            (t for t in self.name_tokens if t not in ascii_parts),
            key=len,
            reverse=True,
        )
        object.__setattr__(
            self,
            "_ascii_res",
            tuple(_compile_ascii(t) for t in ascii_parts),
        )
        object.__setattr__(self, "_cjk_tuple", tuple(cjk_parts))

    # -- name-level ---------------------------------------------------------

    def name_token_hits(self, texts: Iterable[str]) -> tuple[str, ...]:
        found: set[str] = set()
        joined = "\n".join(text for text in texts if text)
        if not joined:
            return ()
        low = joined.lower()
        for rx in self._ascii_res:  # type: ignore[attr-defined]
            if rx.search(low):
                found.add(rx.pattern)
        for token in self._cjk_tuple:  # type: ignore[attr-defined]
            if token in joined:
                found.add(token)
        return tuple(sorted(found))

    # -- body-level ---------------------------------------------------------

    def body_term_hits(self, text: str) -> tuple[str, ...]:
        if not text or not self.body_terms:
            return ()
        low = text.lower()
        hits = []
        for term in self.body_terms:
            t = term.lower()
            if _ASCII_WORD_RE.match(term):
                if _compile_ascii(t).search(low):
                    hits.append(term)
            elif term in text:
                hits.append(term)
        return tuple(sorted(set(hits)))


def load_brand_lexicon(path: Path) -> BrandLexicon:
    """Read ``{"name_tokens": [...], "zone_categories": [...], "body_terms": [...]}``.

    Any key may be absent.  The file is untrusted input in the general case,
    so every entry is coerced to a stripped string and empties are dropped.
    """

    payload = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError(f"brand lexicon at {path!r} must be a JSON object")

    def _strs(key: str) -> tuple[str, ...]:
        raw = payload.get(key, [])
        if not isinstance(raw, list):
            raise ValueError(f"brand lexicon key {key!r} must be a list")
        return tuple(
            str(item).strip().lower() if key == "name_tokens" or key == "body_terms" else str(item).strip()
            for item in raw
            if isinstance(item, str) and str(item).strip()
        )

    return BrandLexicon(
        name_tokens=_strs("name_tokens"),
        zone_categories=frozenset(_zone_raw(payload)),
        body_terms=_strs("body_terms"),
    )


def _zone_raw(payload: Mapping[str, Any]) -> list[str]:
    raw = payload.get("zone_categories", [])
    if not isinstance(raw, list):
        raise ValueError("brand lexicon key 'zone_categories' must be a list")
    return [str(item).strip() for item in raw if isinstance(item, str) and str(item).strip()]


@dataclass(frozen=True)
class BrandVerdict:
    excluded: bool
    reason: str = ""  # "name" | "zone" | "member" | ""
    tokens: tuple[str, ...] = ()
    category: str = ""
    mention: bool = False


def brand_check(row: RowView, lexicon: BrandLexicon, *, check_body: bool = False) -> BrandVerdict:
    """One row against the lexicon: exclude, keep-and-mark, or keep.

    Name-level (id + all name fields) is checked first; a zone-category hit
    is checked next; finally a team whose *members* hit name-level is itself
    excluded (the composition rule).  Body terms never exclude — with
    ``check_body`` they only light ``mention`` (extra.brand_mention).
    """

    name_side = (row.row_id, *row.name_fields, row.display_id)
    token_hits = lexicon.name_token_hits(name_side)
    if token_hits:
        return BrandVerdict(True, "name", token_hits, row.category)
    if row.category and row.category in lexicon.zone_categories:
        return BrandVerdict(True, "zone", (), row.category)
    if row.kind == "team":
        member_names: list[str] = []
        for member_id, fields in row.members:
            member_names.append(member_id)
            member_names.extend(fields)
        if member_names:
            hits = lexicon.name_token_hits(member_names)
            if hits:
                return BrandVerdict(True, "member", hits, row.category)
    if check_body and lexicon.body_terms:
        if row.body_text:
            if lexicon.body_term_hits(row.body_text):
                return BrandVerdict(False, mention=True)
        for _, fields in row.members:
            for value in fields:
                if lexicon.body_term_hits(value):
                    return BrandVerdict(False, mention=True)
    return BrandVerdict(False)


# ---------------------------------------------------------------------------
# L-BROKEN
# ---------------------------------------------------------------------------

# The audit baseline counts empty promptFile values as broken too, so the
# sentinel below is what a mapper stores when the column was blank.
EMPTY_PROMPT_REF = "\x00empty"


def is_broken_row(row: RowView, root: Path | None) -> str:
    """Return "" when the row's prompt file is resolvable, else the reason.

    Reasons: ``missing_ref`` (column empty or absent), ``unsafe_ref`` (the
    value cannot be a relative path — absolute, traversal, …), ``not_found``
    (no root given or the file does not exist under it).  The caller decides
    between *excluded* (construction-time, → audit/broken.json) and *error*
    (resolve-time, → phase=SOURCE / SOURCE_UNAVAILABLE); this only answers
    "can the referenced bytes be seen right now".
    """

    if not row.prompt_ref or row.prompt_ref == EMPTY_PROMPT_REF:
        return "missing_ref"
    try:
        PurePosixPath(row.prompt_ref.replace("\\", "/"))
        normalized = row.prompt_ref.replace("\\", "/")
    except ValueError:
        return "unsafe_ref"
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        return "unsafe_ref"
    if ".." in PurePosixPath(normalized).parts:
        return "unsafe_ref"
    if root is None:
        return "not_found"
    candidate = Path(root)
    for part in PurePosixPath(normalized).parts:
        candidate = candidate / part
    return "" if candidate.is_file() else "not_found"


# ---------------------------------------------------------------------------
# Row-level pipeline: L-BRAND then L-BROKEN
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Exclusion:
    rule: str  # "brand" | "broken"
    row_id: str
    display_id: str
    kind: str
    reason: str
    detail: str = ""
    tokens: tuple[str, ...] = ()
    category: str = ""

    def to_audit(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            # id = the listing id the row would have carried: audit and
            # catalog speak one namespace (SPEC-007 §6 id-equality checks).
            "id": self.row_id,
            "source_id": self.display_id or self.row_id,
            "kind": self.kind,
            "reason": self.reason,
        }
        if self.category:
            out["category"] = self.category
        if self.tokens:
            out["matched"] = list(self.tokens)
        if self.detail:
            out["detail"] = self.detail
        return out


@dataclass(frozen=True)
class FilterOutcome:
    """Rows that survived the hard filters, plus the audit trail."""

    kept: list[tuple[RowView, Any]]
    excluded: list[Exclusion]
    brand_mention_ids: set[str] = field(default_factory=set)

    @property
    def brand_count(self) -> int:
        return sum(1 for item in self.excluded if item.rule == "brand")

    @property
    def broken_count(self) -> int:
        return sum(1 for item in self.excluded if item.rule == "broken")


def apply_row_filters(
    rows: Sequence[tuple[RowView, Any]],
    lexicon: BrandLexicon | None,
    *,
    root: Path | None,
    check_body: bool = True,
) -> FilterOutcome:
    """L-BRAND then L-BROKEN, in that order (a branded broken row is a brand
    exclusion — the stricter audit).  L-DUPE runs after, on mapped listings.
    """

    kept: list[tuple[RowView, Any]] = []
    excluded: list[Exclusion] = []
    mentions: set[str] = set()
    for view, payload in rows:
        verdict = (
            brand_check(view, lexicon, check_body=check_body)
            if lexicon is not None
            else BrandVerdict(False)
        )
        if verdict.excluded:
            excluded.append(
                Exclusion(
                    rule="brand",
                    row_id=view.row_id,
                    display_id=view.display_id,
                    kind=view.kind,
                    reason=verdict.reason,
                    tokens=verdict.tokens,
                    category=verdict.category,
                )
            )
            continue
        broken = is_broken_row(view, root)
        if broken:
            excluded.append(
                Exclusion(
                    rule="broken",
                    row_id=view.row_id,
                    display_id=view.display_id,
                    kind=view.kind,
                    reason=broken,
                    detail=view.prompt_ref if view.prompt_ref != EMPTY_PROMPT_REF else "",
                )
            )
            continue
        if verdict.mention:
            mentions.add(view.row_id)
        kept.append((view, payload))
    return FilterOutcome(kept=kept, excluded=excluded, brand_mention_ids=mentions)


# ---------------------------------------------------------------------------
# L-DUPE (post-mapping, on listing payloads)
# ---------------------------------------------------------------------------


def record_sort_key(record: Any) -> tuple:
    """Stable discovery order: source file, then row number.

    Row order inside one source file is trusted (the corpus export is
    deterministic), so "keep the first seen" (SPEC-002 §2.6 L-DUPE) is a
    reproducible decision, not an accident of filesystem ordering.  Accepts
    a mapping, a DraftRecord-shaped object, or the listing payload (whose
    ``row`` is the corpus row number mirrored by the mapper).
    """

    if hasattr(record, "source_file"):
        return (str(record.source_file), int(record.row))
    return (str(record.get("source_file", "")), int(record.get("row", 0) or 0))


def _merged_sources(existing: list[str], incoming: list[str]) -> list[str]:
    seen = dict.fromkeys([*existing, *incoming])
    return sorted(seen)


def _merge_ledger(winner: str, loser: str) -> str:
    """Merge two ledger labels (the listing ``source.identifier``) into one.

    SPEC-007 §4 says a duplicate merged across ledgers keeps *both*
    provenances; SPEC-001 §4 pins source.identifier to a string, so the
    merged value is the sorted ``a + b`` spelling (idempotent: merging an
    already-merged ledger with itself changes nothing).
    """

    parts = {part.strip() for part in winner.split("+") if part.strip()}
    if loser.strip():
        parts.add(loser.strip())
    return " + ".join(sorted(parts))


def merge_into(winner: dict[str, Any], loser: Mapping[str, Any]) -> None:
    """Default L-DUPE merge: the loser's ledgers join the winner's
    ``source_ledgers`` list (the side-channel the safe-parse turns into
    ``source.extra.ledgers``, SPEC-007 §4 "source 合并") and — for a
    *foreign* id (alias/near-duplicate) — its id lands in extra.dedupe_of.
    """

    loser_id = str(loser.get("id", ""))
    if loser_id and loser_id != str(winner.get("id", "")):
        extras = winner.setdefault("extra", {})
        dedupe_of = extras.setdefault("dedupe_of", [])
        if loser_id not in dedupe_of:
            dedupe_of.append(loser_id)
    union_ledgers(winner, loser)


def _merge_ledger(winner: str, loser: str) -> str:
    """Merge two ledger labels into one provenance string.

    SPEC-007 §4 requires a cross-ledger duplicate to keep BOTH provenances;
    SPEC-001 §4 pins source.identifier to a string, so the merged value is
    the sorted ``a + b`` spelling.  Idempotent: ``a + b`` merged with ``a``
    or ``b`` stays ``a + b``.
    """

    parts = {part.strip() for part in winner.split("+") if part.strip()}
    if loser.strip():
        parts.add(loser.strip())
    return " + ".join(sorted(parts))


def union_ledgers(winner: dict[str, Any], loser: Mapping[str, Any]) -> None:
    """Merge the loser's ledger list into the winner's (deduped, sorted)."""

    merged = list(winner.get("source_ledgers") or [])
    for ledger in loser.get("source_ledgers") or []:
        if ledger and ledger not in merged:
            merged.append(ledger)
    winner["source_ledgers"] = sorted(merged)


def _winner_ledger_of(record: Mapping[str, Any]) -> str:
    ledgers = record.get("source_ledgers")
    if isinstance(ledgers, list) and ledgers:
        return str(ledgers[0])
    return str(record.get("source_ledger", ""))


def _dedupe_token(record: Mapping[str, Any]) -> str:
    """Ledger label of a *distinct* identity merged into a kept listing.

    The listing id is shared by an exact (id, promptFile) duplicate, so the
    foreign provenance is its ledger (the corpus ``source`` column); an
    empty identifier falls back to the id.
    """

    listing_id = str(record.get("id", ""))
    ledger = str(record.get("source_ledger", ""))
    if ledger and ledger != listing_id:
        return ledger
    return listing_id


def dedupe_records(
    records: Sequence[Mapping[str, Any]],
    *,
    exact_keys: Sequence[tuple[str, ...]] = (("id", "prompt_ref"),),
    merge_fn: Callable[[dict[str, Any], Mapping[str, Any]], None] | None = None,
) -> tuple[list[Mapping[str, Any]], int]:
    """Exact-key dedupe (L-DUPE first clause + identical-body cluster).

    Records are *listing payloads*: ``source`` is the
    ``{adapter, identifier}`` object of SPEC-001 §4, and ``prompt_ref`` is
    the relativized promptFile the caller mirrors next to
    ``description_file``.  The first record for a key wins (source_file,
    row order); the loser's ledger is merged into the winner's
    ``source.identifier`` (``a + b``, sorted) and its foreign token into
    ``extra.dedupe_of`` (SPEC-007 §4).  Returns ``(kept, merged_away)``.
    """

    kept: dict[tuple, Mapping[str, Any]] = {}
    order: list[tuple] = []
    dropped = 0
    for record in sorted(records, key=record_sort_key):
        key = tuple(str(record.get(part, "") or "") for part in exact_keys)
        if all(not part for part in key):
            # No identity at all on any key component: never cluster such
            # rows together (two body-less entries do not "share" an
            # empty promptFile — SPEC-002 §2.6 L-DUPE keys on a real ref).
            kept[f"<unique:{id(record)}>"] = record
            order.append(f"<unique:{id(record)}>")
            continue
        if key not in kept:
            kept[key] = record
            order.append(key)
            continue
        winner = kept[key]
        if not isinstance(winner, dict):  # defensive: callers pass dicts
            continue
        token = _dedupe_token(record)
        extras = winner.setdefault("extra", {})
        dedupe_of = extras.setdefault("dedupe_of", [])
        if token and token not in dedupe_of:
            dedupe_of.append(token)
        union_ledgers(winner, record)
        if merge_fn is not None:
            merge_fn(winner, record)
        dropped += 1
    return [kept[key] for key in order], dropped


# ---------------------------------------------------------------------------
# Audit artifacts
# ---------------------------------------------------------------------------


def build_exclusion_report(
    exclusions: Sequence[Exclusion],
    *,
    builder: str,
    source_id: str,
    dedupe_pairs: Sequence[Mapping[str, Any]] = (),
    extra_sections: Mapping[str, Sequence[Mapping[str, Any]]] = {},
    row_id_of: Callable[[Exclusion], str] | None = None,
) -> dict[str, Any]:
    """The shared audit-document shape (SPEC-002 §2.6, SPEC-007 §6).

    ``rules`` maps each rule name to its entries; ``counts`` mirrors it with
    plain integers so a reader (or a test) never has to re-tally.  Written
    under a stable key order, so the same input digests the same every time.

    ``row_id_of`` lets the caller report the *listing id* an excluded row
    would have carried (``kind.slug``), keeping audit ids and catalog ids in
    one namespace; the default keeps the raw corpus id.
    """

    by_rule: dict[str, list[dict[str, Any]]] = {}
    for item in exclusions:
        entry = item.to_audit()
        if row_id_of is not None:
            entry["id"] = row_id_of(item)
        by_rule.setdefault(item.rule, []).append(entry)
    by_rule.setdefault("dupe", []).extend(dict(entry) for entry in dedupe_pairs)
    for name, entries in extra_sections.items():
        by_rule.setdefault(name, []).extend(dict(entry) for entry in entries)
    return {
        "builder": builder,
        "source": source_id,
        "counts": {rule: len(entries) for rule, entries in by_rule.items()},
        "rules": by_rule,
    }
