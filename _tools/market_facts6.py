import collections
import json
import os

root = r"D:\Harness专用\专家市场"
d = json.load(open(os.path.join(r"D:\Harness专用\DSH\opensquilla构建", "_tools", "market_facts.json"), encoding="utf-8"))
ml = d["market_local"]
print("keys:", list(ml.keys()))
for m in ml.get("csv_manifests", []):
    print({k: (v[:14] if isinstance(v, str) else v) for k, v in m.items()})

c = collections.Counter()
b = collections.Counter()
for dp, dn, fn in os.walk(root):
    rel = os.path.relpath(dp, root)
    for f in fn:
        c[rel] += 1
        try:
            b[rel] += os.path.getsize(os.path.join(dp, f))
        except OSError:
            pass
print("\n# dir | files | MB")
for k, v in sorted(c.items(), key=lambda x: -x[1])[:24]:
    print(f"{k} | {v} | {b[k]/1048576:.1f}")
