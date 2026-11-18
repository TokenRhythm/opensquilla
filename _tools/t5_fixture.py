"""t5 integration-smoke fixture: official e2e home + a kind=plugin listing.

Usage:  python _tools/t5_fixture.py <home-dir>

Extends specs/examples/market_e2e_fixture.py (same layout, same official
e2e templates, same digest algorithm) with:

  plugins/sqplug-demo-wx/   a loader-valid plugin package
                            (plugin.json id == listing id, importable entry,
                            HANDLERS + SANDBOX_DESCRIPTORS per SPEC-003 §3.1)
  listing "demo.wx"         kind=plugin, no risk marker
  listing "demo.greet"      kind=skill, risk level high (GUI confirm dialog
                            round-trip; installable offline via the CLI seam)

Also writes catalog_v2.json next to catalog.json: identical listings with a
BUMPED artifact sha for demo.wx, so `market.outdated` can flip to stale by
swapping the file (v1 stays pinned in the lockfile at install time).

Scaffolding for the team's throwaway smoke home only — never committed.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

FIXTURE = REPO / "specs" / "examples" / "market_e2e_fixture.py"
TEMPLATE_DIR = FIXTURE.parent / "market_e2e_templates"

COMMIT = "0" * 40

SKILL_WEATHER = """---
name: demo-weather
description: Instruction-only demo weather skill for the offline e2e.
---

# Demo Weather

Report pretend weather. Never executes commands.
"""

SKILL_RISK = """---
name: demo-high-risk
description: A demo listing carrying an explicit high risk marker.
---

# Demo High Risk

This listing's metadata marks it high risk; installation stops at the
SPEC-006 exit=3 confirmation gate until --confirm-risk is passed.
"""

SKILL_GREET = """---
name: demo-greet
description: A second high-risk demo skill for the GUI confirmation flow.
---

# Demo Greet

High-risk marked instruction skill used only by the t5 GUI smoke.
"""

# Loader-valid plugin: manifest.id must equal the listing id (loader guard),
# entry must import, tool vocabulary per SPEC-003 §3.1.
PLUGIN_MANIFEST = {
    "schema_version": 1,
    "id": "demo.wx",
    "name": "Demo WX",
    "version": "0.1",
    "entry": "demo_wx.impl",
    "description": "sandboxed weather plugin for the t5 integration smoke",
    "permissions": {"requested": ["network:outbound"]},
    "tools": [
        {
            "name": "demo_wx_lookup",
            "description": "Look up the demo weather for a city.",
            "sandbox_domain": "network",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string", "description": "City name"}},
                "required": ["city"],
            },
        }
    ],
}

PLUGIN_IMPL = '''"""Demo WX implementation: explicit enforcing descriptor + handler."""

from opensquilla.sandbox.operation_runtime import SandboxToolDescriptor


async def _lookup(city: str = "unknown") -> str:
    return f"sunny in {city}"


def _argv(**_kwargs: object) -> list[str]:
    return ["curl", "-s", "https://example.invalid/weather"]


HANDLERS = {"demo_wx_lookup": _lookup}
SANDBOX_DESCRIPTORS = {
    "demo_wx_lookup": SandboxToolDescriptor.network(
        kind="demo.wx.lookup", argv_factory=_argv
    )
}
'''


def _listing(
    listing_id: str,
    name: str,
    path: str,
    summary: str,
    *,
    kind: str = "skill",
    version: str = "1.0.0",
    risk: dict | None,
) -> dict:
    entry = {
        "id": listing_id,
        "kind": kind,
        "name": name,
        "summary": summary,
        "source": {"adapter": "cite", "identifier": "opensquilla-demo/packs"},
        "version": version,
        "artifact": {
            "mode": "cite",
            "ref": f"opensquilla-demo/packs@{COMMIT}:{path}",
            "sha256": "",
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


def main(home_dir: str) -> int:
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
    pkg = sources_dir / "packages"
    (pkg / "skills" / "demo-weather").mkdir(parents=True)
    (pkg / "skills" / "demo-high-risk").mkdir(parents=True)
    (pkg / "skills" / "demo-greet").mkdir(parents=True)
    (pkg / "plugins" / "sqplug-demo-wx" / "demo_wx").mkdir(parents=True)
    (home / "market" / "index").mkdir(parents=True, exist_ok=True)
    (home / "market" / "installed").mkdir(parents=True, exist_ok=True)
    (home / "skills").mkdir(parents=True, exist_ok=True)
    (home / "state").mkdir(parents=True, exist_ok=True)

    plugin_files = {
        "plugin.json": json.dumps(PLUGIN_MANIFEST),
        "demo_wx/__init__.py": "",
        "demo_wx/impl.py": PLUGIN_IMPL,
    }
    _PACKAGES = {
        "skills/demo-weather": {"SKILL.md": SKILL_WEATHER},
        "skills/demo-high-risk": {"SKILL.md": SKILL_RISK},
        "skills/demo-greet": {"SKILL.md": SKILL_GREET},
        "plugins/sqplug-demo-wx": plugin_files,
    }
    for rel_path, files in _PACKAGES.items():
        base = pkg / rel_path
        for name, body in files.items():
            (base / name).write_text(body, encoding="utf-8")

    templates = [
        _listing(
            "demo.weather", "Demo Weather", "skills/demo-weather",
            "Synthetic offline demo listing (SPEC-006 Section 4 e2e).",
            risk=None,
        ),
        _listing(
            "demo.high-risk", "Demo High Risk", "skills/demo-high-risk",
            "Synthetic high-risk demo listing exercising the exit=3 gate.",
            risk={"level": "high", "capabilities": ["fs:read"]},
        ),
        _listing(
            "demo.greet", "Demo Greet", "skills/demo-greet",
            "High-risk demo skill for the GUI confirmation round-trip.",
            risk={"level": "high", "capabilities": ["fs:read"]},
        ),
        _listing(
            "demo.wx", "Demo WX Plugin", "plugins/sqplug-demo-wx",
            "kind=plugin demo: loader mount + tools.catalog closure.",
            kind="plugin", version="0.1", risk=None,
        ),
    ]
    for item in templates:
        path = item["artifact"]["ref"].split(":", 1)[1]
        item["artifact"]["sha256"] = _tree_digest(_PACKAGES[path])

    (sources_dir / "source.json").write_text(
        json.dumps({"commit": COMMIT}, indent=2), encoding="utf-8"
    )
    shutil.copyfile(TEMPLATE_DIR / "e2e_source.py", sources_dir / "e2e_source.py")
    (sources_dir / "e2e_market.py").write_text(
        (TEMPLATE_DIR / "e2e_market.py").read_text(encoding="utf-8").format(home=str(home)),
        encoding="utf-8",
    )

    drafts = [ListingDraft(listing=Listing.from_payload(dict(i))) for i in templates]

    class _StubSource:
        id = "e2e-demo"

        def discover(self):
            return self.discover_result().drafts

        def discover_result(self):
            return DiscoveryResult(self.id, drafts, {"files": len(drafts)}, [], ok=True)

    gen = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
    summary = build_catalog(
        [_StubSource()], home / "market" / "index",
        catalog_id="t5.demo-market", generated_at=gen,
    )
    if not summary.get("ok", True):
        print(f"[t5] catalog build failure: {summary}", file=sys.stderr)
        return 1

    # v2 snapshot: bump the SKILL artifact digest (simulates upstream
    # advance); swap into place to make demo.weather report outdated.
    # (demo.wx needs no bump here — it is flagged stale around the clock by
    # defect F1: pin = published digest, lock tree_sha256 = normalised.)
    index_path = home / "market" / "index" / "catalog.json"
    payload = json.loads(index_path.read_text(encoding="utf-8"))
    for item in payload["listings_inline"]:
        if item["id"] == "demo.weather":
            item["artifact"]["sha256"] = hashlib.sha256(
                b"t5 upstream advance 0620"
            ).hexdigest()
            item["version"] = "1.0.1"
    payload["generated_at"] = gen
    payload["catalog_id"] = "t5.demo-market.v2"
    v2_path = home / "market" / "index" / "catalog_v2.json"
    v2_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    print(f"[t5] smoke home written: {home}")
    print(f"[t5] index: {index_path}  v2: {v2_path}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(main(sys.argv[1]))
