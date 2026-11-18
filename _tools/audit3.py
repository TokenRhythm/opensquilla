# -*- coding: utf-8 -*-
"""audit3.py — 常用度代理（updatedAt 新鲜度/品牌属性）、联名精确清单、功能近重复（描述级）"""
import csv, json, re, unicodedata
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

BASE = Path(r"D:\Harness专用\专家市场")
rows = list(csv.DictReader((BASE / "experts.csv").open(encoding="utf-8-sig")))
trows = list(csv.DictReader((BASE / "teams.csv").open(encoding="utf-8-sig")))

def norm(s):
    s = unicodedata.normalize("NFKC", str(s or "")).strip().lower()
    return re.sub(r"\s+", " ", s)

BR_NAME = ["腾讯","tencent","腾讯云","qcloud","cloudbase","企业微信","wecom","微信","wechat","workbuddy",
           "ima","乐享","腾讯会议","tapd","coding","混元","元器","cloudq","andonq","轻联","tdsql","优图",
           "位置服务","wedoc","腾讯健康","health omics","patrick","pazper","doc"]
def name_brand(r):
    blob = norm(" ".join(str(r.get(k,"")) for k in ["displayName_zh","displayName_en","profession_zh","profession_en","category"]))
    return [b for b in BR_NAME if norm(b) and norm(b) in blob]

# 精确联名/专属行（显示名或职业含品牌）
branded = [r for r in rows if name_brand(r)]
print(f"branded rows (name/profession/category level) = {len(branded)} / {len(rows)}")
bc = Counter()
for r in branded:
    for b in name_brand(r): bc[b]+=1
print("brand freq:", dict(bc.most_common(20)))
bycat = Counter(r.get("category") for r in branded)
print("branded by category:", dict(bycat.most_common(15)))
Path(r"_tools\branded_ids.txt").write_text("\n".join(
    f"{r['id']}\t{norm(r.get('displayName_zh'))[:24]}\t{','.join(name_brand(r))[:40]}" for r in branded), encoding="utf-8")

# 通用 = 非品牌行（按用户口径：去掉联名/专属/腾讯固有业务，保留通用专家）
generic = [r for r in rows if not name_brand(r)]
print(f"generic rows = {len(generic)}")

# 新鲜度分层: updatedAt
def parse_dt(s):
    for f in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try: return datetime.strptime(s, f)
        except Exception: pass
    return None
fresh = Counter(); stale_list = []
for r in generic:
    d = parse_dt(r.get("updatedAt",""))
    if not d: fresh["unparseable"] += 1; continue
    age = (datetime(2026,11,14) - d).days
    fresh["<90d" if age<90 else "90-180d" if age<180 else "180-365d" if age<365 else ">365d"] += 1
print("generic updatedAt age buckets:", dict(fresh))

# 功能近重复（描述级）：同 profession 或 desc 前 30 字相同
prof = defaultdict(list); dpre = defaultdict(list)
for r in generic:
    p = norm(r.get("profession_zh") or r.get("profession_en"))
    if p: prof[p].append(r["id"])
    d = norm(r.get("desc_zh") or r.get("desc_en"))[:30]
    if d: dpre[d].append(r["id"])
dupprof = {k:v for k,v in prof.items() if len(v)>1}
dupdesc = {k:v for k,v in dpre.items() if len(v)>1}
print(f"function near-dupes by profession: {len(dupprof)} groups / {sum(len(v) for v in dupprof.values())} rows; top: {sorted(dupprof.items(), key=lambda kv:-len(kv[1]))[:10]}")
print(f"function near-dupes by desc30: {len(dupdesc)} groups / {sum(len(v) for v in dupdesc.values())} rows; top: {sorted(dupdesc.items(), key=lambda kv:-len(kv[1]))[:10]}")

# plugin 目录侧的同源重复（migraq/tencent-cloud 已证）：plugins/ 下同名包多份
plugdirs = [d for d in (BASE/"plugins").iterdir() if d.is_dir()]
byname = defaultdict(list)
for d in plugdirs:
    stem = re.sub(r"-(expert|assistant|agent|prod|team|v\d+)$", "", d.name.lower().replace("_","-"))
    byname[stem].append(d.name)
collide = {k: v for k, v in byname.items() if len(v) > 1 and len({norm(x) for x in v}) < len(v)}
print(f"plugin dirs total={len(plugdirs)}; stem collisions (likely same agent shipped twice): {len(collapse) if (collapse:={k:v for k,v in byname.items() if len(v)>1})==None else len(collapse)}")
print("sample stem collisions:", dict(list(collapse.items())[:12]))

# 无 promptFile 的行（28 条永久缺失 + 断链）
no_pf = [r for r in rows if not (r.get("promptFile") or "").strip()]
print("rows with empty promptFile:", len(no_pf), [r["id"] for r in no_pf[:8]])
