# -*- coding: utf-8 -*-
"""audit4.py — 修正品牌词表(doc 误伤)；migraq/ai-shifu 双份关系；desc30 近重复簇(排除同id对)"""
import csv, json, re, unicodedata
from collections import Counter, defaultdict
from pathlib import Path

BASE = Path(r"D:\Harness专用\专家市场")
rows = list(csv.DictReader((BASE / "experts.csv").open(encoding="utf-8-sig")))

def norm(s):
    s = unicodedata.normalize("NFKC", str(s or "")).strip().lower()
    return re.sub(r"\s+", " ", s)

BR = ["腾讯","tencent","qcloud","cloudbase","企业微信","wecom","微信","wechat","workbuddy","乐享",
      "腾讯会议","tapd","混元","元器","cloudq","andonq","轻联","tdsql","优图","位置服务","wedoc",
      "腾讯健康","health omics","腾讯云开发者","ima","ima.copilot","元宝","pazper","coding"]
def name_brand(r):
    blob = norm(" ".join(str(r.get(k,"")) for k in ["displayName_zh","displayName_en","profession_zh","profession_en"]))
    return [b for b in BR if norm(b) in blob]
def cat_brand(r):
    return norm(r.get("category","")) == "13-tencentzone"

strong = [r for r in rows if name_brand(r)]
catonly = [r for r in rows if cat_brand(r) and r not in strong]
print(f"name-level branded={len(strong)}  (13-TencentZone but generic name={len(catonly)}: {[r['id'] for r in catonly][:12]})")
print("top branded names:", [(r['id'], (r.get('displayName_zh') or r.get('displayName_en'))[:20], name_brand(r)[:3]) for r in strong[:18]])
bc = Counter()
for r in strong:
    for b in name_brand(r): bc[b] += 1
print("brand freq:", dict(bc.most_common(15)))

# migraq / ai-shifu 双份: 是同一 prompt 还是不同版本
def read(rel):
    p = BASE / rel.lstrip("/").replace("/", "\\")
    return p.read_text(encoding="utf-8", errors="replace") if p.exists() else None
pairs = [
    ("/plugins/migraq/agents/migraq.md", "/plugins/migraq-expert/agents/migraq.md"),
    ("/plugins/ai-shifu/agents/ai-shifu.md", "/plugins/ai-shifu-expert/agents/ai-shifu-expert.md"),
]
for a, b in pairs:
    ta, tb = read(a), read(b)
    print(a.split("/")[2], "vs", b.split("/")[2], "same=", ta is not None and ta == tb,
          "lens=", (len(ta or ""), len(tb or "")))

# desc30 近重复簇（去掉同 id 的源重复对；排除品牌行）
gen = [r for r in rows if not name_brand(r)]
dpre = defaultdict(list)
for r in gen:
    d = norm(r.get("desc_zh") or r.get("desc_en"))[:30]
    if d: dpre[d].append(r["id"])
clusters = {k: v for k, v in dpre.items() if len(v) > 1}
# 其中同 id 重复（如 Nuwa|Nuwa）是源账本重复，分开计
selfdup = {k: v for k, v in clusters.items() if len(set(v)) < len(v)}
crossdup = {k: v for k, v in clusters.items() if len(set(v)) == len(v)}
print(f"desc30 clusters: total={len(clusters)} same-id-source-dupes={len(selfdup)} cross-id functional dupes={len(crossdup)}")
print("cross-id functional dupes:", {v: k[:18] for k, v in list(crossdup.items())[:15]})

# 团队 members 列实际形状
trows = list(csv.DictReader((BASE / "teams.csv").open(encoding="utf-8-sig")))
sample = trows[0].get("members", "")
print("members sample:", sample[:180])
