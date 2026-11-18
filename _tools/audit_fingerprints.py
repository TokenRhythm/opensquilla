# -*- coding: utf-8 -*-
"""audit_fingerprints.py — 本地专家市场数据的前置核查：
1) 可追踪指纹/特征 ID（id 命名空间、promptFile、内部字段）
2) 联名/企业专属属性（腾讯云等品牌词命中面）
3) 常用度信号（本地无遥测 ⇒ 用 CSV 可见性/分组字段 + prompt 缺失代理指标）
4) 重复度（id 完全重复、prompt 正文完全重复、名称/职业近重复）
输出 UTF-8 JSON 到 _tools/expert_audit.json，人类摘要到 _tools/expert_audit.txt
"""
import csv, hashlib, json, re, sys, unicodedata
from collections import Counter, defaultdict
from pathlib import Path

BASE = Path(r"D:\Harness专用\专家市场")
OUT_JSON = Path(r"D:\Harness专用\DSH\opensquilla构建\_tools\expert_audit.json")
OUT_TXT = Path(r"D:\Harness专用\DSH\opensquilla构建\_tools\expert_audit.txt")

def norm(s):
    if s is None: return ""
    s = unicodedata.normalize("NFKC", str(s)).strip().lower()
    return re.sub(r"\s+", " ", s)

def sha(path: Path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

rep = {"base": str(BASE)}

# ---------- 目录形状 ----------
tops = {}
for d in BASE.iterdir():
    if d.is_dir():
        files = list(d.rglob("*"))
        tops[d.name] = {"files": sum(1 for f in files if f.is_file()),
                        "bytes": sum(f.stat().st_size for f in files if f.is_file())}
    else:
        tops[d.name] = {"file": True, "bytes": d.stat().st_size}
rep["top_level"] = tops

# ---------- CSV 主数据 ----------
rows = list(csv.DictReader((BASE / "experts.csv").open(encoding="utf-8-sig")))
trows = list(csv.DictReader((BASE / "teams.csv").open(encoding="utf-8-sig")))
rep["counts"] = {"experts": len(rows), "teams": len(trows)}

# 1) 指纹/特征 ID
id_patterns = Counter()
for r in rows + trows:
    i = r.get("id", "")
    if re.fullmatch(r"[0-9a-f]{32}", i): id_patterns["hex32"] += 1
    elif re.fullmatch(r"\d+", i): id_patterns["numeric"] += 1
    elif re.fullmatch(r"[0-9a-f-]{36}", i): id_patterns["uuid"] += 1
    else: id_patterns["other:" + re.sub(r"[0-9a-fA-F]", "#", i)[:24]] += 1
rep["id_patterns"] = dict(id_patterns.most_common(20))
rep["id_dupes"] = [i for i, c in Counter(r["id"] for r in rows).items() if c > 1]

# promptFile 特征
pf_ext = Counter(Path(r.get("promptFile", "")).suffix for r in rows)
pf_dirs = Counter(str(Path(r.get("promptFile", "")).parent) for r in rows)
rep["promptFile_ext"] = dict(pf_ext)
rep["promptFile_topdirs"] = dict(pf_dirs.most_common(10))

# 内部 ID 泄漏: prompt 文件里的 frontmatter / 追踪字段
sample_prompts = sorted({r.get("promptFile", "") for r in rows if r.get("promptFile")})
trace_keys = Counter()
TRACE_PAT = re.compile(r"(expertId|agentId|botId|plugin[_-]?id|creatorId|tenantId|workspaceId|traceId|requestId|version|source)", re.I)
prompt_meta = {"n": 0, "with_frontmatter": 0, "frontmatter_keys": Counter(), "missing": []}
fm_key_pat = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:")
for rel in sample_prompts:
    p = BASE / rel
    if not p.exists():
        prompt_meta["missing"].append(rel); continue
    prompt_meta["n"] += 1
    text = p.read_text(encoding="utf-8", errors="replace")
    if text.startswith("---"):
        prompt_meta["with_frontmatter"] += 1
        for line in text.split("---", 2)[1].splitlines():
            m = fm_key_pat.match(line.strip())
            if m: prompt_meta["frontmatter_keys"][m.group(1)] += 1
    for m in TRACE_PAT.finditer(text):
        trace_keys[m.group(1).lower()] += 1
rep["prompt_meta"] = {
    "unique_prompt_files": len(sample_prompts),
    "present": prompt_meta["n"],
    "missing": len(prompt_meta["missing"]),
    "missing_sample": prompt_meta["missing"][:10],
    "with_frontmatter": prompt_meta["with_frontmatter"],
    "frontmatter_keys": dict(prompt_meta["frontmatter_keys"].most_common(30)),
    "trace_token_freq": dict(trace_keys.most_common(15)),
}

# JSON 清单里的字段（追踪性最强的来源）
for jn in ["expert_center.json", "manifest_downloaded.json", "externalExpert.json", "internalExpert.json"]:
    p = BASE / jn
    if p.exists():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            def keys_of(o):
                if isinstance(o, list) and o and isinstance(o[0], dict): return sorted(o[0].keys())
                if isinstance(o, dict): return sorted(o.keys())[:40]
                return [type(o).__name__]
            rep.setdefault("json_fields", {})[jn] = {"shape": type(d).__name__, "sample_keys": keys_of(d)[:40]}
        except Exception as e:
            rep.setdefault("json_fields", {})[jn] = {"error": str(e)[:120]}

# 2) 联名 / 企业专属品牌命中面
BRANDS = ["腾讯", "腾讯云", "tencent", "cloudbase", "cloud base", "企业微信", "wecom", "qq", "微信", "wechat",
          "workbuddy", "元宝", "ima", "腾讯会议", "文档", "ima.copilot", "腾讯元器", "元器", "qcloud",
          "腾讯云开发者", "CODING", "腾讯轻联", "TDSQL", "腾讯混元", "混元", "腾讯位置服务", "人脸", "优图"]
brand_hits = defaultdict(list)
for r in rows + trows:
    blob = norm(" ".join(str(r.get(k, "")) for k in
        ["displayName_zh", "displayName_en", "profession_zh", "profession_en", "category",
         "desc_zh", "desc_en", "author_zh", "author_en", "plugin", "expertType", "source"]))
    for b in BRANDS:
        if norm(b) in blob:
            brand_hits[b].append(r["id"])
rep["brand_hits"] = {b: len(v) for b, v in sorted(brand_hits.items(), key=lambda kv: -len(kv[1]))}
rep["brand_sample_ids"] = {b: v[:6] for b, v in list(rep["brand_hits"].items())[:12]} if False else {b: sorted(brand_hits[b])[:6] for b in list(brand_hits)[:12]}

# prompt 正文内也扫品牌（更保守：只计数）
body_brand = Counter()
for rel in sample_prompts:
    p = BASE / rel
    if p.exists():
        t = norm(p.read_text(encoding="utf-8", errors="replace")[:8000])
        for b in ["腾讯", "tencent", "workbuddy", "企业微信", "微信", "wechat", "cloudbase"]:
            if b in t: body_brand[b] += 1
rep["prompt_body_brand_files"] = dict(body_brand)

# 3) 常用度代理信号（无遥测 ⇒ 只能用可得字段）
rep["signal_fields"] = {
    "visibility": dict(Counter(r.get("visibility", "") for r in rows)),
    "isOPC": dict(Counter(r.get("isOPC", "") for r in rows)),
    "source": dict(Counter(r.get("source", "") for r in rows)),
    "expertType": dict(Counter(r.get("expertType", "") for r in rows)),
    "plugin": dict(Counter(r.get("plugin", "") for r in rows).most_common(15)),
    "category_top20": dict(Counter(r.get("category", "") for r in rows).most_common(20)),
    "createdAt_range": [min((r.get("createdAt", "") for r in rows), default=""), max((r.get("createdAt", "") for r in rows), default="")],
    "updatedAt_range": [min((r.get("updatedAt", "") for r in rows), default=""), max((r.get("updatedAt", "") for r in rows), default="")],
}
# 缺失 prompt = 官方分发已断（弱使用信号）：218 条 CDN 404 的已知事实，交叉验证
rep["prompt_missing_rate"] = {
    "total_rows": len(rows),
    "distinct_promptfiles": len(sample_prompts),
    "missing": len(prompt_meta["missing"]),
}

# 4) 重复度
# 4a 完全重复：同 id / 同 promptFile / 同正文 sha256
body_hash = {}
for rel in sample_prompts:
    p = BASE / rel
    if p.exists(): body_hash.setdefault(sha(p), []).append(rel)
dupe_bodies = {h: v for h, v in body_hash.items() if len(v) > 1}
rep["exact_dupes"] = {
    "same_id_rows": rep["id_dupes"],
    "same_body_files": sum(len(v) - 1 for v in dupe_bodies.values()),
    "same_body_clusters": len(dupe_bodies),
    "sample_clusters": list(dupe_bodies.items())[:5],
}
# 4b 名称/职业重复
name_dupes = Counter(norm(r.get("displayName_zh") or r.get("displayName_en")) for r in rows)
rep["name_dupes"] = {k: c for k, c in name_dupes.items() if c > 1}
prof_dupes = Counter(norm(r.get("profession_zh") or r.get("profession_en")) for r in rows)
rep["profession_top30"] = dict(prof_dupes.most_common(30))

# 4c 功能近重复：正文 simhash-lite（去 frontmatter，取 5-gram 集合指纹后 Jaccard 聚类太重 ⇒ 用规范化前 400 字符 + 标题行做 key）
def body_sig(p: Path):
    t = p.read_text(encoding="utf-8", errors="replace")
    if t.startswith("---"):
        t = t.split("---", 2)[-1]
    lines = [norm(l) for l in t.splitlines() if norm(l)]
    head = "|".join(lines[:2])[:200]
    return hashlib.md5(head.encode("utf-8")).hexdigest()
sigs = {}
for rel in sample_prompts:
    p = BASE / rel
    if p.exists():
        sigs.setdefault(body_sig(p), []).append(rel)
near = {h: v for h, v in sigs.items() if len(v) > 1}
rep["near_dupes_head2"] = {"clusters": len(near), "files_involved": sum(len(v) for v in near.values()),
                           "sample": [v for v in list(near.values())[:8]]}

# team 结构
rep["team_fields"] = sorted(trows[0].keys()) if trows else []
rep["team_membercount"] = sorted(Counter(int(r.get("memberCount") or 0) for r in trows).items())[:15]

# ---------- 写回 ----------
OUT_JSON.write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str), encoding="utf-8")

L = []
L.append(f"experts={len(rows)} teams={len(trows)} distinct_prompt_files={len(sample_prompts)} present={prompt_meta['n']} missing={len(prompt_meta['missing'])}")
L.append(f"id patterns: {dict(id_patterns.most_common(6))}")
L.append(f"id dupes: {rep['id_dupes'] or 'NONE'}")
L.append(f"frontmatter keys top: {dict(prompt_meta['frontmatter_keys'].most_common(12))}")
L.append(f"trace token freq: {dict(list(trace_keys.most_common(8)))}")
L.append(f"brand rows: {dict(list(rep['brand_hits'].items())[:15])}")
L.append(f"body brand files: {rep['prompt_body_brand_files']}")
L.append(f"exact body dupes: clusters={rep['exact_dupes']['same_body_clusters']} extra_files={rep['exact_dupes']['same_body_files']}")
L.append(f"near dupes(head2): clusters={rep['near_dupes_head2']['clusters']} files={rep['near_dupes_head2']['files_involved']}")
L.append(f"name dupes: {len(rep['name_dupes'])} e.g. {dict(list(rep['name_dupes'].items())[:8])}")
L.append(f"visibility: {rep['signal_fields']['visibility']}")
L.append(f"category top10: {dict(list(rep['signal_fields']['category_top20'].items())[:10])}")
L.append(f"createdAt {rep['signal_fields']['createdAt_range']} updatedAt {rep['signal_fields']['updatedAt_range']}")
OUT_TXT.write_text("\n".join(L), encoding="utf-8")
print("WROTE", OUT_JSON.name, OUT_TXT.name)
