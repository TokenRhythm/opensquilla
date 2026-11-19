"""Synthetic sources for specs/examples/market-e2e.ps1 (SPEC-006, Section 4).

Usage:  python market_e2e_fixture.py <home-dir> [--with-local-corpus]

Fills a throwaway market home (the e2e script points OPENSQUILLA_STATE_DIR
and OPEN_SQUILLA_HOME at it) with:

    <home>/market/sources/e2e/         # offline stub router + CLI hook
    <home>/market/sources/e2e/index/   # staged demo snapshot (swap-in point)
    <home>/market/installed/           # (created later by the install leg)
    <home>/skills/, <home>/state/      # hub-managed dirs for install/uninstall

The catalog is written through the real SPEC-002 builder (:func:`build_
catalog`), so the snapshot passes the same contract self-checks a production
build does, and each demo listing carries the *live* tree digest of its
package bytes — tamper a SKILL.md and a rebuild changes the sha (SPEC-005
TC5 visibility).

``--with-local-corpus`` additionally drops a tiny SPEC-002 local corpus
(experts.csv + prompt body) into ``<home>/fixture`` so the e2e can run the
real ``sq market index build --source`` leg before swapping in the
installable demo snapshot (build -> search -> info -> install -> uninstall).

The install leg uses the ``OPENSQUILLA_MARKET_E2E`` seam in
``opensquilla.cli.market_cmd._build_service``: while that variable names
this directory, the CLI routes install/uninstall/outdated through
:func:`e2e_build_service`, which returns a ready service built over an
offline stub router (the hub ``github`` source id is replaced by the local
stub, so the cite-shaped demo listings resolve without network). Production
and every other run keep the default router untouched — no shipped corpus
seeds (ADR 0004), no network.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

COMMIT = "a" * 40

SKILL_WEATHER = """---
name: demo-weather
description: Look up the weather for a city.
---

# Demo Weather

Return a two-line weather summary.
"""

SKILL_RISK = """---
name: demo-high-risk
description: A demo listing carrying an explicit high risk marker.
---

# Demo High Risk

This listing's metadata marks it high risk; installation stops at the
SPEC-006 exit=3 confirmation gate until --confirm-risk is passed.
"""

_PACKAGES = {
    "skills/demo-weather": {"SKILL.md": SKILL_WEATHER},
    "skills/demo-high-risk": {"SKILL.md": SKILL_RISK},
}

_TEMPLATE_DIR = Path(__file__).resolve().parent / "market_e2e_templates"


def _hook_template() -> str:
    """The CLI-hook module text, with one ``{home!r}`` placeholder.

    Lives as a real file (market_e2e_templates/e2e_market.py) so Python
    syntax-checks the generated hook too: the two ends of the e2e seam
    cannot drift apart silently.
    """

    return (_TEMPLATE_DIR / "e2e_market.py").read_text(encoding="utf-8")


def _listing(listing_id: str, name: str, path: str, summary: str, *, risk: dict | None) -> dict:
    entry = {
        "id": listing_id,
        "kind": "skill",
        "name": name,
        "summary": summary,
        "source": {"adapter": "cite", "identifier": "opensquilla-demo/packs"},
        "version": "1.0.0",
        "artifact": {
            "mode": "cite",
            "ref": f"opensquilla-demo/packs@{COMMIT}:{path}",
            "sha256": "",  # stamped live below
        },
        "tags": ["demo"],
        "license": "MIT",
    }
    if risk is not None:
        entry["risk"] = risk
    return entry


def _tree_digest(files: dict[str, str]) -> str:
    digest = hashlib.sha256()
    for rel in sorted(files):
        body = files[rel].encode("utf-8")
        digest.update(rel.encode("utf-8"))
        digest.update(b"\x00file\x00")
        digest.update(len(body).to_bytes(8, "big"))
        digest.update(body)
    return digest.hexdigest()


def main(home_dir: str, with_local_corpus: bool = False) -> int:
    from opensquilla.market.contracts import Listing
    from opensquilla.market.sources import (
        DiscoveryResult,
        ListingDraft,
        build_catalog,
    )

    home = Path(home_dir)
    sources_dir = home / "market" / "sources" / "e2e"
    if sources_dir.exists():
        shutil.rmtree(sources_dir)
    (sources_dir / "packages" / "skills" / "demo-weather").mkdir(parents=True)
    (sources_dir / "packages" / "skills" / "demo-high-risk").mkdir(parents=True)
    (home / "market" / "index").mkdir(parents=True, exist_ok=True)
    (home / "market" / "installed").mkdir(parents=True, exist_ok=True)
    (home / "skills").mkdir(parents=True, exist_ok=True)
    (home / "state").mkdir(parents=True, exist_ok=True)

    (sources_dir / "packages" / "skills" / "demo-weather" / "SKILL.md").write_text(
        SKILL_WEATHER, encoding="utf-8"
    )
    (sources_dir / "packages" / "skills" / "demo-high-risk" / "SKILL.md").write_text(
        SKILL_RISK, encoding="utf-8"
    )

    templates = [
        _listing(
            "demo.weather", "Demo Weather", "skills/demo-weather",
            "Synthetic offline demo listing (SPEC-006 Section 4 e2e).", risk=None,
        ),
        _listing(
            "demo.high-risk", "Demo High Risk", "skills/demo-high-risk",
            "Synthetic high-risk demo listing exercising the exit=3 gate.",
            risk={"level": "high", "capabilities": ["fs:read"]},
        ),
    ]
    for item in templates:
        path = item["artifact"]["ref"].split(":", 1)[1]
        item["artifact"]["sha256"] = _tree_digest(_PACKAGES[path])

    (sources_dir / "source.json").write_text(
        json.dumps({"commit": COMMIT}, indent=2), encoding="utf-8"
    )
    shutil.copyfile(_TEMPLATE_DIR / "e2e_source.py", sources_dir / "e2e_source.py")
    (sources_dir / "e2e_market.py").write_text(
        _hook_template().format(home=str(home)), encoding="utf-8"
    )

    if with_local_corpus:
        corpus = home / "fixture"
        body = corpus / "plugins" / "general01" / "agents"
        body.mkdir(parents=True, exist_ok=True)
        (corpus / "experts.csv").write_text(
            _CORPUS_CSV_HEADER + "\n" + _CORPUS_ROW + "\n", encoding="utf-8"
        )
        (body / "core-01.md").write_text(_CORPUS_PROMPT, encoding="utf-8")

    # Build the demo snapshot through the real pipeline (self-check + atomic
    # write); the e2e swaps it into the home after exercising the CLI build.
    drafts = [ListingDraft(listing=Listing.from_payload(dict(item))) for item in templates]

    class _StubSource:
        """Synthetic SPEC-002 adapter: the two demo listings, offline."""

        id = "e2e-demo"

        def discover(self):
            return self.discover_result().drafts

        def discover_result(self):
            return DiscoveryResult(self.id, drafts, {"files": len(drafts)}, [], ok=True)

    summary = build_catalog(
        [_StubSource()],
        sources_dir / "index",
        catalog_id="e2e.demo-market",
        generated_at=time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
    )
    if not summary.get("ok", True):
        print(f"[fixture] catalog build reported failure: {summary}", file=sys.stderr)
        return 1
    print(f"[fixture] synthetic e2e market written under {home}")
    return 0


_CORPUS_CSV_HEADER = (
    "source,id,expertType,plugin,displayName_zh,displayName_en,profession_zh,"
    "profession_en,category,desc_zh,desc_en,author_zh,author_en,visibility,"
    "isOPC,createdAt,updatedAt,promptFile,avatar,tags_zh,tags_en,"
    "quickPrompts_zh,defaultInitPrompt_zh,memberCount,members,alias_of"
)

_CORPUS_ROW = (
    "demo-ledger,core-01,agent,general01,演示专家,Demo Expert,演示职业,Demo Profession,"
    "02-Engineering,演示。,a synthetic expert row for the offline market demo,作者,"
    "demo-author,public,false,2026-02-02T08:00:00Z,2026-02-02T09:30:00Z,"
    "plugins/general01/agents/core-01.md,,,,,,,,"
)

_CORPUS_PROMPT = "# Demo Expert\n\nA synthetic expert row for the offline market demo.\n"


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(main(args[0], with_local_corpus="--with-local-corpus" in sys.argv))
