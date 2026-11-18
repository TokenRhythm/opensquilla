# -*- coding: utf-8 -*-
"""audit6.py — 常用度分层(非品牌通用专家): updatedAt 新鲜度 × 正文充实度 × 可见性; 交叉品牌/重复剔除"""
import csv, json, re, unicodedata
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

BASE = Path(r"D:\Harness专用\专家市场")
OUT = Path(r"D:\Harness专用\DSH\opensquilla构建\_tools\expert_tiers.json")
rows = list(csv.DictReader((BASE / "experts.csv").open(encoding="utf-8-sig")))

def norm(s):
    s = unicodedata.normalize("NFKC", str(s or "")).strip().lower()
    return re.sub(r"\s+", " ", s)

BR = ["腾讯","tencent","qcloud","cloudbase","企业微信","wecom","微信","wechat","workbuddy","乐享",
      "腾讯会议","tapd","混元","元器","cloudq","andonq","轻联","tdsql","优图","位置服务","wedoc",
      "腾讯健康","health omics","腾讯云开发者","ima","ima.copilot","元宝","pazper","coding"]
def is_brand(r):
    blob = norm(" ".join(str(r.get(k,"")) for k in ["displayName_zh","displayName_en","profession_zh","profession_en"]))
    return any(b in blob for b in BR)

def parse_dt(s):
    for f in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try: return datetime.strptime(s, f)
        except Exception: pass
    return None

def pf_body_len(r):
    rel = (r.get("promptFile") or "").replace("/", "\\").lstrip("\\")
    if not rel: return 0
    p = BASE / rel
    if not p.exists(): return -1  # 断链
    return len(p.read_text(encoding="utf-8", errors="replace"))

seen = set()
tiers = []
for r in rows:
    if r["id"] in seen: continue
    seen.add(r["id"])
    branded = is_brand(r)
    body = pf_body_len(r)
    upd = parse_dt(r.get("updatedAt", ""))
    age = (datetime(2026, 11, 14) - upd).days if upd else None
    vis = r.get("visibility") or ""
    if branded: t = "branded-excluded"
    elif body < 0: t = "broken-prompt"
    elif body < 1200: t = "thin-prompt"
    elif age is None or age > 270: t = "stale"
    elif body >= 3000 and age <= 180: t = "core"
    else: t = "mid"
    tiers.append({"id": r["id"], "tier": t, "body_len": body, "age_days": age,
                  "visibility": vis, "category": r.get("category"), "name": r.get("displayName_zh") or r.get("displayName_en")})

tc = Counter(t["tier"] for t in tiers)
print("tier counts:", dict(tc))
for tname in ("broken-prompt", "thin-prompt", "stale"):
    print(tname, [t["id"] for t in tiers if t["tier"] == tname][:15])
print("core top15 by body_len:")
core = sorted((t for t in tiers if t["tier"] == "core"), key=lambda t: -t["body_len"])[:15]
print([(t["id"], t["body_len"], t["age_days"], t["name"][:12]) for t in core])
OUT.write_text(json.dumps(tiers, ensure_ascii=False), encoding="utf-8")
print("wrote", OUT)
