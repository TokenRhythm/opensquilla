"""技能/插件扩展面取证 #2：读 hub 契约与插件装载入口（只读，输出结构化证据）"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(r"D:\Harness专用\DSH\opensquilla构建")
SRC = ROOT / "src" / "opensquilla"
OUT = ROOT / "_tools" / "market_facts2.json"

targets = {
    "skills_hub_contracts": SRC / "skills" / "hub" / "contracts.py",
    "skills_hub_clawhub": SRC / "skills" / "hub" / "clawhub.py",
    "skills_hub_archive": SRC / "skills" / "hub" / "archive.py",
    "skills_hub_init": SRC / "skills" / "hub" / "__init__.py",
    "plugins_init": SRC / "plugins" / "__init__.py",
    "contracts_dir": SRC / "contracts",
    "skills_init": SRC / "skills" / "__init__.py",
}

out: dict = {}
for key, p in targets.items():
    if p.is_file():
        text = p.read_text(encoding="utf-8", errors="replace")
        out[key] = {"lines": text.count("\n") + 1, "chars": len(text),
                    "head": text[:2500]}
    elif p.is_dir():
        out[key] = {"files": sorted(x.name for x in p.glob("*.py"))[:60]}
    else:
        out[key] = {"missing": str(p)}

# 全仓搜「market / marketplace / hub」相关符号，定位既有市场概念实现
hits: dict[str, list[str]] = {}
for pat in ("marketplace", "market", "clawhub", "install_skill", "uninstall", "registry"):
    res = []
    for f in SRC.rglob("*.py"):
        try:
            for i, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if pat in line.lower():
                    res.append(f"{f.relative_to(SRC)}:{i}:{line.strip()[:140]}")
                    if len(res) >= 25:
                        break
        except OSError:
            continue
    hits[pat] = res[:25]
out["symbol_scan"] = hits

OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print("wrote", OUT, OUT.stat().st_size, "bytes")
for k in out:
    if k != "symbol_scan":
        v = out[k]
        print(k, "->", v.get("lines") or len(v.get("files", [])) or v.get("missing"))
for pat, res in hits.items():
    print(f"[{pat}] {len(res)} hits")
