"""Generate the SPEC-001 §8 broken corpus from the golden documents.

Each output file is a golden document with *exactly one* corruption, so that
``python _tools/spec_lint.py --broken-dir specs/examples/broken`` must report
exactly one field-targeted finding per file (the per-field contract).  This
script doubles as executable documentation of the corpus: rerun it after
editing a golden sample, then commit both.  Run from the repository root::

    python - <<'PY'
    import sys; sys.path.insert(0, "_tools")
    import gen_broken  # or paste the body
    PY

It is not imported by tests; the committed JSON files are the artifacts.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

EXAMPLES = Path("specs/examples")
BROKEN = EXAMPLES / "broken"
PAD = "x" * 2000


def load(name: str):
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


CORRUPTIONS: list[tuple[str, str, callable]] = [
    # (output stem, source document, mutate(payload))
    ("catalog.broken-signature-missing", "demo.catalog.json",
     lambda p: p.pop("signature")),
    ("catalog.broken-count-mismatch", "demo.catalog.json",
     lambda p: p.update(listings=99)),
    ("catalog.broken-shard-path-escape", "demo.catalog.json",
     lambda p: p["shards"][0].update(path="../secrets/skill.json")),
    ("catalog.broken-shard-sha256-short", "demo.catalog.json",
     lambda p: p["shards"][0].update(sha256="0f4e")),
    ("catalog.broken-generated-at-no-tz", "demo.catalog.json",
     lambda p: p.update(generated_at="2026-11-13T00:00:00")),
    ("catalog.broken-schema-version-zero", "demo.catalog.json",
     lambda p: p.update(schema_version=0)),
    ("skill.broken-id-uppercase", "demo.skill.shard.json",
     lambda p: p["listings"][0].update(id="Demo.PDF-Tools")),
    ("skill.broken-name-missing", "demo.skill.shard.json",
     lambda p: p["listings"][0].pop("name")),
    ("skill.broken-summary-too-long", "demo.skill.shard.json",
     lambda p: p["listings"][0].update(summary=PAD)),
    ("skill.broken-adapter-registry", "demo.skill.shard.json",
     lambda p: p["listings"][0]["source"].update(adapter="registry")),
    ("skill.broken-artifact-sha256-upper", "demo.skill.shard.json",
     lambda p: p["listings"][0]["artifact"].update(sha256="A" * 64)),
    ("skill.broken-cite-ref-unpinned", "demo.skill.shard.json",
     lambda p: p["listings"][1]["artifact"].update(ref="example/repo:skills/cited/SKILL.md")),
    ("skill.broken-artifact-bundle-no-url", "demo.skill.shard.json",
     lambda p: p["listings"][0]["artifact"].pop("url")),
    ("skill.broken-extra-brand-mention-str", "demo.skill.shard.json",
     lambda p: p["listings"][1].setdefault("extra", {}).update(brand_mention="yes")),
    ("skill.broken-i18n-lang-tag", "demo.skill.shard.json",
     lambda p: p["listings"][0].setdefault("i18n", {}).update({"ZH-cn": {"name": "x"}})),
    ("skill.broken-install-not-list", "demo.skill.shard.json",
     lambda p: p["listings"][0].update(install={"kind": "module"})),
    ("skill.broken-avatars-absolute", "demo.skill.shard.json",
     lambda p: p["listings"][0].update(avatars=["/etc/passwd"])),
    ("plugin.broken-kind-persona", "demo.plugin.shard.json",
     lambda p: p["listings"][0].update(kind="wizard")),
    ("plugin.broken-version-too-long", "demo.plugin.shard.json",
     lambda p: p["listings"][0].update(version=PAD)),
    ("plugin.broken-risk-level-unknown", "demo.plugin.shard.json",
     lambda p: p["listings"][0]["risk"].update(level="critical")),
]


def main() -> None:
    BROKEN.mkdir(parents=True, exist_ok=True)
    for old in BROKEN.glob("*.json"):
        old.unlink()
    for stem, source, mutate in CORRUPTIONS:
        payload = copy.deepcopy(load(source))
        mutate(payload)
        path = BROKEN / f"{stem}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("wrote", path)
    # One hand-written case the copy-mutator cannot express: half-written JSON
    # (SPEC-001 I5: a truncated write must never reach a publishable state).
    text = (EXAMPLES / "demo.catalog.json").read_text(encoding="utf-8")
    cut = text[: len(text) // 2]
    (BROKEN / "catalog.broken-half-written.json").write_text(cut, encoding="utf-8")
    print("wrote truncated catalog.broken-half-written.json")


if __name__ == "__main__":
    main()
