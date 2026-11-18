"""t14 fixture hD: t5 flow (5 listings, offline stub source) + risk demo.hx.

Run AFTER `python _tools/t5_fixture.py <hD>` and AFTER installing
demo.weather + demo.wx into hD with current (t8/t13) code, then RE-APPLY
this script before installing demo.hx/demo.greet. It keeps every existing
package + pin byte-identical (so pinned_sha256 stays valid) and only APPENDS:

  - packages/plugins/sqplug-demo-hx/          (loader-valid, risk=high)
  - e2e_source.py: demo.hx manifest tree entry (id = ROOT package name)
  - source.json: demo.hx in the commit's `files` list
  - catalog.json / catalog_v2.json: demo.hx appended to listings_inline
    (v2 keeps its weather bump untouched)

The t5 e2e_source keys listings by ROOT DIRECTORY name, so an id like
"demo.hx" must sit at the tree top level as "demo.hx/" (the sqplug-
normalized hub package dir). We therefore place the package under
packages/plugins/sqplug-demo-hx but register it as root "demo.hx", whose
tree == the published _tree_digest (same files).

Usage: python _tools/t14_fixture_extra.py <home>
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

TEMPLATE_DIR = REPO / "specs" / "examples" / "market_e2e_templates"

PLUGIN_MANIFEST = {
    "schema_version": 1,
    "id": "demo.hx",
    "name": "Demo HX",
    "version": "0.1",
    "entry": "demo_hx.impl",
    "description": "high-risk sandboxed plugin for the t14 risk-modal leg",
    "permissions": {"requested": ["network:outbound"]},
    "tools": [
        {
            "name": "demo_hx_lookup",
            "description": "Look up the demo hazard for a city.",
            "sandbox_domain": "network",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string", "description": "City name"}},
                "required": ["city"],
            },
        }
    ],
}

PLUGIN_IMPL = '''"""Demo HX implementation: explicit enforcing descriptor + handler."""

from opensquilla.sandbox.operation_runtime import SandboxToolDescriptor


async def _lookup(city: str = "unknown") -> str:
    return f"hazard-clear in {city}"


def _argv(**_kwargs: object) -> list[str]:
    return ["curl", "-s", "https://example.invalid/hazard"]


HANDLERS = {"demo_hx_lookup": _lookup}
SANDBOX_DESCRIPTORS = {
    "demo_hx_lookup": SandboxToolDescriptor.network(
        kind="demo.hx.lookup", argv_factory=_argv
    )
}
'''


def main(home_dir: str) -> int:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "t5_fixture", REPO / "_tools" / "t5_fixture.py"
    )
    t5 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(t5)

    home = Path(home_dir)
    sources_dir = home / "market" / "sources" / "e2e"
    pkg = sources_dir / "packages"
    hx_dir = pkg / "plugins" / "sqplug-demo-hx"
    (hx_dir / "demo_hx").mkdir(parents=True, exist_ok=True)
    files = {
        "plugin.json": json.dumps(PLUGIN_MANIFEST),
        "demo_hx/__init__.py": "",
        "demo_hx/impl.py": PLUGIN_IMPL,
    }
    for name, body in files.items():
        (hx_dir / name).write_text(body, encoding="utf-8")

    # --- source.json manifest: add demo.hx tree entry (id == dir name) ---
    sj_path = sources_dir / "source.json"
    sj = json.loads(sj_path.read_text(encoding="utf-8"))
    root = sj["commit"]["root_tree"]

    # --- e2e_source.py: tree + blob content for demo.hx (top-level package) ---
    es_path = sources_dir / "e2e_source.py"
    es = es_path.read_text(encoding="utf-8")
    if '"demo.hx"' not in es:
        needle = '    "skills/demo-greet": {'
        assert needle in es, "e2e_source layout changed"
        block = (
            '    "demo.hx": {\n'
            '        "kind": "tree",\n'
            '        "children": {\n'
            '            "plugin.json": ' + json.dumps(json.dumps(PLUGIN_MANIFEST)) + ',\n'
            '            "demo_hx": {\n'
            '                "kind": "tree",\n'
            '                "children": {\n'
            '                    "__init__.py": "",\n'
            '                    "impl.py": ' + json.dumps(PLUGIN_IMPL) + ',\n'
            '                },\n'
            '            },\n'
            '        },\n'
            '    },\n'
        )
        es = es.replace(needle, block + needle, 1)
        es_path.write_text(es, encoding="utf-8")
    # clear stale bytecode so the gateway picks the edited module
    pyc = sources_dir / "__pycache__"
    if pyc.is_dir():
        shutil.rmtree(pyc, ignore_errors=True)

    # --- catalogs: append demo.hx listing (digest = published tree) ---
    rel = "demo.hx"
    root["files"] = [
        f for f in root["files"]
        if not (f["path"] == "demo.hx" or f["path"].startswith("demo.hx/"))
    ] + [{"path": rel, "kind": "tree", "oid": "t14hx" + "0" * 36}]
    digest = t5._tree_digest(files)
    listing = t5._listing(
        "demo.hx", "Demo HX Plugin", rel,
        "kind=plugin + risk=high demo: gateway confirm-risk modal.",
        kind="plugin", version="0.1",
        risk={"level": "high", "capabilities": ["fs:read"]},
    )
    listing["artifact"]["sha256"] = digest
    for name in ("catalog.json", "catalog_v2.json"):
        p = home / "market" / "index" / name
        payload = json.loads(p.read_text(encoding="utf-8"))
        payload["listings_inline"] = [
            l for l in payload["listings_inline"] if l["id"] != "demo.hx"
        ] + [listing]
        p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    # --- verify pin preservation (F-B invariant) ---
    lock = json.loads((home / "skills-lock.json").read_text(encoding="utf-8"))
    cat = json.loads((home / "market" / "index" / "catalog.json").read_text(encoding="utf-8"))
    pins = {l["id"]: l["artifact"]["sha256"] for l in cat["listings_inline"]}
    problems = []
    for key, lid in (("demo-weather", "demo.weather"), ("sqplug-demo-wx", "demo.wx")):
        entry = lock["installed"].get(key)
        if entry is None:
            continue  # absent = not part of the pin check
        if entry.get("pinned_sha256") != pins[lid]:
            problems.append(f"{key}: pin {str(entry.get('pinned_sha256'))[:12]} != catalog {pins[lid][:12]}")
    print("[t14] hD appended demo.hx (digest", digest[:12] + "); pin check:", problems or "OK")
    return 1 if problems else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(main(sys.argv[1]))
