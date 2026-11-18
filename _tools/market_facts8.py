import json
import os
import zipfile

ROOT = r"D:\Harness专用\专家市场"
out = []

# 1) 一个 skill-pack zip 的完整目录 + 首篇 SKILL.md 头
cands = [os.path.join(r, f) for r, dn, fn in os.walk(os.path.join(ROOT, "skills")) for f in fn if f.endswith(".zip")][:1]
if not cands:
    cands = [os.path.join(r, f) for r, dn, fn in os.walk(ROOT) for f in fn if f.endswith(".zip")][:1]
p = cands[0]
zf = zipfile.ZipFile(p)
names = zf.namelist()
out.append(f"[zip] {os.path.basename(p)} entries={len(names)}")
out.append("  top=" + str(sorted(set(n.split('/')[0] for n in names if n))[:8]))
sk = [n for n in names if n.upper().endswith("SKILL.MD")]
out.append(f"  SKILL.md count={len(sk)} sample={sk[:3]}")
if sk:
    head = zf.read(sk[0]).decode("utf-8", "replace")[:600]
    out.append("  head:\n" + head)

# 2) 一个 plugins 子目录的文件清单
for name in ("contract-management", "mos"):
    pd = os.path.join(ROOT, "plugins", name)
    if not os.path.isdir(pd):
        continue
    files = []
    for dp, dn, fn in os.walk(pd):
        for f in fn:
            files.append((os.path.relpath(os.path.join(dp, f), pd).replace("\\", "/"), os.path.getsize(os.path.join(dp, f))))
    out.append(f"\n[plugins/{name}] files={len(files)}")
    for rel, sz in sorted(files)[:12]:
        out.append(f"   {rel} ({sz}B)")
    for rel, sz in files:
        if rel.endswith((".json", ".yaml", ".yml")) and sz < 4000:
            out.append("   --- " + rel + " ---")
            out.append(open(os.path.join(pd, rel), encoding="utf-8", errors="replace").read()[:700])
            break

# 3) _meta/manifest.json 全文 + _meta/README.md 头部
mp = os.path.join(ROOT, "_meta", "manifest.json")
if os.path.exists(mp):
    out.append("\n[_meta/manifest.json] bytes=" + str(os.path.getsize(mp)))
    out.append(open(mp, encoding="utf-8", errors="replace").read()[:1500])
for fn in sorted(os.listdir(os.path.join(ROOT, "_meta"))):
    fp = os.path.join(ROOT, "_meta", fn)
    out.append(f"[_meta/{fn}] bytes={os.path.getsize(fp)}")
    if fn.endswith((".json", ".md")):
        out.append(open(fp, encoding="utf-8", errors="replace").read()[:800])


# 4) 全目录树统计（文件数/总 MB，按顶层）
for d in sorted(os.listdir(ROOT)):
    full = os.path.join(ROOT, d)
    if os.path.isdir(full):
        n, b = 0, 0
        for dp, dn, fn in os.walk(full):
            for f in fn:
                n += 1
                try:
                    b += os.path.getsize(os.path.join(dp, f))
                except OSError:
                    pass
        out.append(f"[dir] {d}: {n} files {b/1048576:.0f}MB")
    else:
        out.append(f"[file] {d}: {os.path.getsize(full)}B")

open(os.path.join(r"D:\Harness专用\DSH\opensquilla构建", "_tools", "market_facts8.txt"), "w", encoding="utf-8").write("\n".join(out))
print("WROTE facts8")
