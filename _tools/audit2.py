# -*- coding: utf-8 -*-
"""audit2.py — 修 promptFile 相对基准；追加: source/author 列语义、team 重复根因、id 重复样例、品牌分类"""
import csv, hashlib, json, re, unicodedata
from collections import Counter, defaultdict
from pathlib import Path

BASE = Path(r"D:\Harness专用\专家市场")
rows = list(csv.DictReader((BASE / "experts.csv").open(encoding="utf-8-sig")))
trows = list(csv.DictReader((BASE / "teams.csv").open(encoding="utf-8-sig")))

print("=== promptFile samples (raw) ===")
for r in rows[:5]: print(repr(r.get("promptFile")))
print("=== source column values ===")
print(dict(Counter(r.get("source") for r in rows).most_common()))
print("=== author_zh top ===")
print(dict(Counter(r.get("author_zh") for r in rows).most_common(12)))
print("=== plugin column top ===")
print(dict(Counter(r.get("plugin") for r in rows).most_common(12)))

# promptFile 解析: 试多种基准
def candidates(rel):
    if not rel: return None
    rel = rel.replace("\\", "/").lstrip("/")
    for base in [BASE, BASE / "plugins", BASE / "data", BASE / "prompts"]:
        p = base / rel
        if p.exists(): return p
    # 按名字全局找
    name = Path(rel).name
    hits = list(BASE.rglob(name))
    return hits[0] if hits else None

resolved, missed = {}, []
rels = sorted({r.get("promptFile", "") for r in rows if r.get("promptFile")})
for rel in rels:
    p = candidates(rel)
    if p: resolved[rel] = p
    else: missed.append(rel)
print(f"=== prompt resolve: total={len(rels)} resolved={len(resolved)} missed={len(missed)} ===")
print("missed sample:", missed[:6])

def norm(s):
    s = unicodedata.normalize("NFKC", str(s or "")).strip().lower()
    return re.sub(r"\s+", " ", s)

# 正文指纹（只统计，不落敏感正文）
fm_keys = Counter(); body_hash = {}; head_sig = {}; brand_body = Counter(); fw_hit = 0
BR = ["腾讯", "tencent", "workbuddy", "企业微信", "微信", "wechat", "ima", "cloudbase", "qcloud", "CODING", "混元", "元器", "乐享", "腾讯会议", "文档", "轻联", "TDSQL", "人脸", "优图", "位置服务", "cloudq", "tapd", "pazper", "wedoc"]
for rel, p in resolved.items():
    t = p.read_text(encoding="utf-8", errors="replace")
    tn = norm(t)
    if any(b in tn for b in BR): fw_hit += 1
    if t.startswith("---"):
        fm_keys.update(m.group(1) for m in re.finditer(r"^([A-Za-z_][\w.-]*)\s*:", t.split("---",2)[1], re.M))
    body_hash.setdefault(hashlib.sha256(tn.encode()).hexdigest(), []).append(rel)
    body = t.split("---",2)[-1] if t.startswith("---") else t
    lines = [norm(l) for l in body.splitlines() if norm(l)]
    head_sig.setdefault("|".join(lines[:2])[:160], []).append(rel)
print("=== frontmatter keys ===", dict(fm_keys.most_common(25)))
exact = {h: v for h, v in body_hash.items() if len(v) > 1}
near = {h: v for h, v in head_sig.items() if len(v) > 1}
print(f"=== exact body dupes: clusters={len(exact)} extra={sum(len(v)-1 for v in exact.values())} ===")
for h, v in list(exact.items())[:6]: print("  ", v)
print(f"=== near dupes(first2 lines): clusters={len(near)} files={sum(len(v) for v in near.values())} ===")
for h, v in list(near.items())[:8]: print("  ", len(v), v[:4])
print("=== brand-in-body files ===", fw_hit, "/", len(resolved))

# 品牌行的分类: displayName 含品牌 vs 仅 desc 提及
def row_blob(r, keys): return norm(" ".join(str(r.get(k, "")) for k in keys))
NAME_KEYS = ["displayName_zh","displayName_en","profession_zh","profession_en"]
DESC_KEYS = ["desc_zh","desc_en","category","author_zh","author_en","plugin","expertType","source"]
strong = [r["id"] for r in rows if any(b in row_blob(r, NAME_KEYS) for b in BR)]
weak = [r["id"] for r in rows if r["id"] not in strong and any(b in row_blob(r, DESC_KEYS) for b in BR)]
print(f"=== brand rows: name-level={len(strong)} desc-only={len(weak)} ===")
print("name-level sample ids:", strong[:12])

# 13-TencentZone 是什么
tz = [r for r in rows if r.get("category") == "13-TencentZone"]
print("=== 13-TencentZone: count =", len(tz), "samples:", [(r["id"], r.get("displayName_zh")) for r in tz[:8]])

# 重复 id 的根因
byid = defaultdict(list)
for r in rows: byid[r["id"]].append(r)
dupids = {k: v for k, v in byid.items() if len(v) > 1}
print(f"=== dup ids: {len(dupids)} ===")
for k, v in list(dupids.items())[:6]:
    print("  ", k, "|", "|".join(norm(x.get("source")) for x in v), "|", "|".join(x.get("expertType","") for x in v), "|", "|".join(norm(x.get("promptFile")) for x in v)[:80], "|samebody=", len({x.get("promptFile") for x in v})==1)

# team 重复: GameDesigner 等是否同 id 双行（internal+external）
tbid = defaultdict(list)
for r in trows: tbid[r["id"]].append(r)
tdup = {k: v for k, v in tbid.items() if len(v) > 1}
print(f"=== teams dup ids: {list(tdup)[:10]} ===")

# members 列引用完整性（团员 MD 断链率）
mm = 0; mtot = 0; mmiss = []
for r in trows:
    try: members = json.loads(r.get("members") or "[]")
    except Exception: members = []
    for m in members:
        mtot += 1
        ref = m.get("promptFile") if isinstance(m, dict) else None
        if ref:
            if candidates(ref): pass
            else: mmiss.append(ref); mm += 1
print(f"=== team member promptFile refs: total={mtot} missing={mm} sample={mmiss[:5]} ===")
