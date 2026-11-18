import hashlib
import json
import os
import subprocess
import sys

ROOT = r"D:\Harness专用\DSH\opensquilla构建"
REPO = ROOT  # git 仓库根
print("HEAD:", subprocess.run(["git", "-C", REPO, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip())
print("tracked:", int(subprocess.run(["git", "-C", REPO, "ls-files"], capture_output=True, text=True).stdout.count("\n")))

# 1) 30 文件 sha256 集合指纹（SPEC-001 §5 口径 PoC）
files = subprocess.run(["git", "-C", REPO, "ls-files"], capture_output=True, text=True).stdout.splitlines()
sample = files[:200] + files[-200:]
t0 = __import__("time").perf_counter()
h = hashlib.sha256()
for rel in sorted(sample):
    p = os.path.join(REPO, rel.replace("/", os.sep))
    try:
        d = hashlib.sha256(open(p, "rb").read()).hexdigest()
    except OSError:
        d = "unreadable"
    h.update(f"{rel}\t{d}\n".encode())
print(f"fp(400 files)={h.hexdigest()[:16]} elapsed={(__import__('time').perf_counter()-t0)*1000:.1f}ms")

# 2) zip 内部结构（SPEC-004 cite 解析需要知道 hub 能否吃这些包）
zips = sorted(glob_zips := [os.path.join(r, f) for r, dn, fn in os.walk(r"D:\Harness专用\专家市场") for f in fn if f.endswith(".zip")])
import zipfile
for p in zips[:3]:
    zf = zipfile.ZipFile(p)
    names = zf.namelist()
    print("\n", os.path.basename(p), "entries=", len(names))
    print("   top:", sorted(set(n.split("/")[0] for n in names))[:6])
    md = [n for n in names if n.lower().endswith("skill.md") or "manifest" in n.lower()][:3]
    print("   meta:", md)

# 3) plugins/ 目录内一个真实插件的清单
pd = r"D:\Harness专用\专家市场\plugins\contract-management"
for r, dn, fn in os.walk(pd):
    for f in fn[:6]:
        print(" ", os.path.relpath(os.path.join(r, f), pd), os.path.getsize(os.path.join(r, f)))
    break
