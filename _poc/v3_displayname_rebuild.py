# -*- coding: utf-8 -*-
"""v3 display-name dedupe rebuild probe (SPEC-007 §7, L-DUPE clause 4).

Neutral, argument-driven: the corpus root and every id checked come from
argv, so this file carries no corpus paths and no brand names (ADR 0004 /
PR neutrality).  Fork-local audit rerun helper — NOT a pytest test.

Usage::

    python _poc/v3_displayname_rebuild.py <corpus-root> [out-dir]
        [--check SURVIVOR_ID:MERGED_ID ...] [--strict]

Prints the SPEC-002 §2.6 count line, the dupe audit tally, every survivor
carrying ``extra.alias``, and a residual display-name cluster scan over the
kept listings (same kind + casefold(strip(displayName_en)) with zh fallback
— the clause-4 key).  ``--check`` asserts a survivor keeps the merged id in
``extra.alias`` and the merged id never ships; ``--strict`` exits 1 on any
failed check.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opensquilla.market.sources import LocalSource, build_catalog, count_line  # noqa: E402


def display_key(listing: dict) -> tuple[str, str] | None:
    i18n = listing.get("i18n") or {}
    en = str((i18n.get("en") or {}).get("name", "")).strip()
    zh = str((i18n.get("zh") or {}).get("name", "")).strip()
    label = en or zh
    if not label:
        return None
    return (str(listing.get("kind", "")), label.casefold())


def main(argv: list[str]) -> int:
    args: list[str] = []
    checks: list[tuple[str, str]] = []
    strict = False
    it = iter(argv)
    for token in it:
        if token == "--check":
            survivor, _, merged = next(it).partition(":")
            checks.append((survivor, merged))
        elif token == "--strict":
            strict = True
        else:
            args.append(token)
    if not args:
        print(__doc__)
        return 2
    root = Path(args[0])
    out = Path(args[1]) if len(args) > 1 else Path(tempfile.mkdtemp(prefix="dn-rebuild-"))
    out.mkdir(parents=True, exist_ok=True)

    summary = build_catalog(
        [LocalSource(root=root)], out,
        catalog_id="dn-rebuild-probe", generated_at="2026-11-19T00:00:00Z",
    )
    listings = summary["catalog"].get("listings_inline") or []
    by_id = {item["id"]: item for item in listings}
    print(count_line(summary))
    print(f"kept={len(listings)} out={out}")

    dupe_entries = []
    for audit in summary["audits"]:
        dupe_entries.extend((audit.get("rules") or {}).get("dupe") or [])
    print(f"dupe_events={len(dupe_entries)} dupe_rows={sum(int(e.get('merged', 1) or 1) for e in dupe_entries)}")
    for entry in dupe_entries:
        if entry.get("reason") == "display-name cluster":
            print(f"  clause4: {entry.get('id')} -> merged={entry.get('merged')} sources={entry.get('sources')}")

    alias_bearers = {item["id"]: item["extra"]["alias"] for item in listings if (item.get("extra") or {}).get("alias")}
    print(f"alias_bearers={alias_bearers}")

    clusters: dict[tuple[str, str], list[str]] = {}
    for item in listings:
        key = display_key(item)
        if key is not None:
            clusters.setdefault(key, []).append(item["id"])
    residual = {key: ids for key, ids in clusters.items() if len(ids) > 1}
    print(f"residual_displayname_clusters={residual}")

    failed = 0
    for survivor, merged in checks:
        ok = (
            survivor in by_id
            and merged not in by_id
            and merged in ((by_id.get(survivor) or {}).get("extra") or {}).get("alias", [])
        )
        print(f"check {survivor} keeps alias {merged}: {'PASS' if ok else 'FAIL'}")
        failed += 0 if ok else 1
    return 1 if (strict and failed) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
