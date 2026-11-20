# -*- coding: utf-8 -*-
"""v3 display-name dedupe rebuild probe (SPEC-007 §7 clause 4 + §8 L-CURATED).

Neutral, argument-driven: the corpus root, every id checked, and the curated
exclude list all come from argv / an out-of-repo file, so this file carries no
corpus paths and no brand names (ADR 0004 / PR neutrality).  Fork-local audit
rerun helper — NOT a pytest test.

Usage::

    python _poc/v3_displayname_rebuild.py <corpus-root> [out-dir]
        [--check SURVIVOR_ID:MERGED_ID ...] [--exclude-file ids.json] [--strict]

Prints the SPEC-002 §2.6 count line (brand/broken/dupe/curated), the dupe audit
tally, every survivor carrying ``extra.alias``, the curated exclusion tally, and
a residual cluster scan over the kept listings using the §7 5-tuple composite
key (kind, displayName_zh/en, profession_zh/en; casefold+strip), re-derived from
the raw rows so profession-distinct cards are correctly NOT flagged.  ``--check``
asserts a survivor keeps the merged id in ``extra.alias`` and the merged id never
ships; ``--exclude-file`` loads a JSON array of listing ids for L-CURATED;
``--strict`` exits 1 on any failed check.
"""

from __future__ import annotations

import csv
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opensquilla.market.sources import LocalSource, build_catalog, count_line  # noqa: E402
from opensquilla.market.sources.base import (  # noqa: E402
    _displayname_cluster_key,
    coerce_record,
    map_row_to_listing,
)


def raw_key_by_id(root: Path) -> dict[str, tuple[str, str, str, str, str] | None]:
    """Re-map every raw corpus row to its §7 5-tuple cluster key, by listing id.

    Uses the real pipeline key function (displayName_zh/en + profession_zh/en,
    casefold+strip) so the residual scan matches the merge rule exactly — a
    shared display name with distinct professions is NOT a residual cluster.
    """

    keys: dict[str, tuple[str, str, str, str, str] | None] = {}
    for csv_path in sorted(root.glob("*.csv")):
        with csv_path.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                try:
                    payload = map_row_to_listing(coerce_record(row))
                except Exception:
                    continue
                keys[str(payload.get("id", ""))] = _displayname_cluster_key(payload)
    return keys


def main(argv: list[str]) -> int:
    args: list[str] = []
    checks: list[tuple[str, str]] = []
    exclude_ids: list[str] = []
    strict = False
    it = iter(argv)
    for token in it:
        if token == "--check":
            survivor, _, merged = next(it).partition(":")
            checks.append((survivor, merged))
        elif token == "--exclude-file":
            exclude_ids = [str(x) for x in json.loads(Path(next(it)).read_text("utf-8"))]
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
        [LocalSource(root=root, exclude_ids=exclude_ids)], out,
        catalog_id="dn-rebuild-probe", generated_at="2026-11-19T00:00:00Z",
    )
    listings = summary["catalog"].get("listings_inline") or []
    by_id = {item["id"]: item for item in listings}
    print(count_line(summary))
    print(f"kept={len(listings)} out={out}")

    dupe_entries = []
    curated_entries = []
    for audit in summary["audits"]:
        dupe_entries.extend((audit.get("rules") or {}).get("dupe") or [])
        curated_entries.extend((audit.get("rules") or {}).get("curated") or [])
    print(f"dupe_events={len(dupe_entries)} dupe_rows={sum(int(e.get('merged', 1) or 1) for e in dupe_entries)}")
    for entry in dupe_entries:
        if entry.get("reason") == "display-name cluster":
            print(f"  clause4: {entry.get('id')} -> merged={entry.get('merged')} sources={entry.get('sources')}")
    print(f"curated_events={len(curated_entries)}")
    for entry in curated_entries:
        print(f"  curated: {entry.get('id')} reason={entry.get('reason')} source={entry.get('source')}")

    alias_bearers = {item["id"]: item["extra"]["alias"] for item in listings if (item.get("extra") or {}).get("alias")}
    print(f"alias_bearers={alias_bearers}")

    key_by_id = raw_key_by_id(root)
    clusters: dict[tuple[str, str, str, str, str], list[str]] = {}
    for item in listings:
        key = key_by_id.get(item["id"])
        if key is not None:
            clusters.setdefault(key, []).append(item["id"])
    residual = {key: ids for key, ids in clusters.items() if len(ids) > 1}
    print(f"residual_composite_clusters={residual}")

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
