# -*- coding: utf-8 -*-
"""audit5.py — 终补: ai-shifu 两文件实身; 17 组 id 重复的 plugin 列分布; _meta/_failed_final 核对"""
import csv, json
from collections import Counter, defaultdict
from pathlib import Path

BASE = Path(r"D:\Harness专用\专家市场")
rows = list(csv.DictReader((BASE / "experts.csv").open(encoding="utf-8-sig")))

# ai-shifu 两条到底谁引用了哪个文件
for r in rows:
    if r["id"] in ("AiShifu", "AIShifuExpert"):
        print("csv:", r["id"], "| plugin=", r["plugin"], "| promptFile=", r["promptFile"], "| author=", r["author_zh"], "| updated=", r["updatedAt"])
for rel in ["/plugins/ai-shifu/agents/ai-shifu.md", "/plugins/ai-shifu-expert/agents/ai-shifu-expert.md"]:
    p = BASE / rel.lstrip("/")
    print(rel, "exists=", p.exists(), "size=", p.stat().st_size if p.exists() else None)
print("ls ai-shifu dir:", [x.name for x in (BASE/"plugins/ai-shifu").rglob("*.md")])
print("ls ai-shifu-expert dir:", [x.name for x in (BASE/"plugins/ai-shifu-expert").rglob("*")])

# 17 组 id 重复: source 列分布
byid = defaultdict(list)
for r in rows: byid[r["id"]].append(r)
dupes = {k: v for k, v in byid.items() if len(v) > 1}
print("dup id count:", len(dupes), "extra rows:", sum(len(v)-1 for v in dupes.values()))
srcpair = Counter(tuple(sorted(x["source"] for x in v)) for v in dupes.values())
print("source pairs:", dict(srcpair))
externals = sorted(k for k, v in dupes.items() if any(x["source"] == "externalExpert.json" for x in v))
print("duplicated ids (all/also external):", externals[:20])

# _meta 与 _failed_final
fm = BASE / "_meta"
for p in sorted(fm.glob("*")): print("_meta:", p.name, p.stat().st_size)
ff = [l for l in (BASE / "_meta" / "_failed_final.txt").read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()] if (fm/"_failed_final.txt").exists() else []
print("failed_final lines:", len(ff), "sample:", ff[:3])
# experts 里 promptFile 缺失的行, 与 failed 清单交叉
missing_in_csv = set()
for r in rows:
    pf = r.get("promptFile","").replace("/", "\\").lstrip("\\")
    if not (BASE / pf).exists(): missing_in_csv.add(r["id"])
print("rows whose promptFile absent on disk:", len(missing_in_csv))
print("overlap with failed_final:", len(missing_in_csv & {l.strip() for l in ff}))
