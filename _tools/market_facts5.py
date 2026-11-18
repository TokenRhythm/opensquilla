"""取证 #5：plugins 插件协议 / skills 加载面 / CLI 命令面 / 专家市场 CSV 结构"""
from __future__ import annotations

import csv
import json
from pathlib import Path

ROOT = Path(r"D:\Harness专用\DSH\opensquilla构建")
SRC = ROOT / "src" / "opensquilla"
MARKET = Path(r"D:\Harness专用\专家市场")
OUT = ROOT / "_tools" / "market_facts5.txt"
L: list[str] = []
emit = L.append


def head(rel: str, n: int = 70) -> None:
    p = SRC / rel
    emit(f"\n===== HEAD src/opensquilla/{rel} =====")
    if not p.is_file():
        emit("[missing]")
        return
    txt = p.read_text(encoding="utf-8", errors="replace").splitlines()
    emit(f"(total {len(txt)} lines)")
    emit("\n".join(txt[:n]))


# 插件协议
head("plugins/tokenjuice/plugin.py", 60)
head("engine/plugin_hooks.py", 80)
head("gateway/rpc_plugins.py", 50)
head("application/plugins.py", 60)

# 技能加载与清单
head("skills/manifest.py", 45)
head("skills/loader.py", 60)
head("skills/types.py", 80)

# CLI 命令注册面（找 skills/plugins 子命令怎么挂）
emit("\n===== CLI main.py: skill/plugin/market 相关行 =====")
for i, line in enumerate((SRC / "cli" / "main.py").read_text(encoding="utf-8", errors="replace").splitlines(), 1):
    low = line.lower()
    if any(k in low for k in ("skill", "plugin", "market", "hub", "tap")) and ("def " in low or "add_parser" in low or "command" in low or "group" in low):
        emit(f"{i}:{line.strip()[:150]}")

# gateway RPC 方法名注册
emit("\n===== gateway/boot.py: skills/plugins RPC 注册行 =====")
for i, line in enumerate((SRC / "gateway" / "boot.py").read_text(encoding="utf-8", errors="replace").splitlines(), 1):
    low = line.lower()
    if ("skill" in low or "plugin" in low) and ("register" in low or '"skills.' in low or '"plugins.' in low or "add_method" in low):
        emit(f"{i}:{line.strip()[:160]}")

# 专家市场 CSV 结构
emit("\n===== 专家市场 CSV 清单 =====")
for p in MARKET.rglob("*.csv"):
    sz = p.stat().st_size
    with p.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
        rd = csv.reader(f)
        header = next(rd, [])
        rows = sum(1 for _ in rd)
    emit(f"{p.relative_to(MARKET)} bytes={sz} rows={rows}")
    emit(f"  header={header}")

OUT.write_text("\n".join(L), encoding="utf-8")
print("wrote", OUT, OUT.stat().st_size, "B", len(L), "lines")
