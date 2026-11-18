"""hub 全量 API 面取证 #4：所有 hub 模块的顶层符号清单 + 关键模块头 40 行 + git 本地身份"""
from __future__ import annotations

import ast
import subprocess
from pathlib import Path

ROOT = Path(r"D:\Harness专用\DSH\opensquilla构建")
SRC = ROOT / "src" / "opensquilla"
OUT = ROOT / "_tools" / "market_facts4.txt"

lines: list[str] = []


def emit(s: str = "") -> None:
    lines.append(s)


emit("== git local identity ==")
for a in ("config user.name", "config user.email", "config --global user.name"):
    r = subprocess.run(["git", *a.split()], cwd=ROOT, capture_output=True, text=True)
    emit(f"{a!r:34} rc={r.returncode} out={r.stdout.strip()!r} err={r.stderr.strip()[:120]!r}")

emit()
emit("== skills/hub symbol inventory ==")
hub = SRC / "skills" / "hub"
for p in sorted(hub.glob("*.py")):
    tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
    emit(f"--- {p.name} ({p.stat().st_size}B) ---")
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            bases = ", ".join(ast.unparse(b) for b in node.bases)
            emit(f"  class {node.name}({bases})")
        elif isinstance(node, ast.FunctionDef):
            sig = ast.unparse(node.args)[:160]
            ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
            emit(f"  def {node.name}({sig}){ret}")
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            emit(f"  import {ast.unparse(node)[:140]}")
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id.isupper():
                    emit(f"  {t.id} = {ast.unparse(node.value)[:100]}")

for f in ("skills/hub/__init__.py", "skills/hub/source.py", "skills/hub/defaults.py",
          "skills/hub/management.py", "skills/hub/installer.py", "skills/hub/router.py",
          "skills/hub/transaction.py", "skills/hub/lockfile.py", "skills/hub/taps.py",
          "skills/hub/github.py", "plugins/__init__.py", "runtime_packs/catalog.py"):
    p = SRC / f
    emit()
    emit(f"== HEAD {f} ==")
    if not p.is_file():
        emit("[missing]")
        continue
    txt = p.read_text(encoding="utf-8", errors="replace").splitlines()
    emit(f"(total {len(txt)} lines)")
    emit("\n".join(txt[:36]))

OUT.write_text("\n".join(lines), encoding="utf-8")
print("wrote", OUT, OUT.stat().st_size, "bytes", len(lines), "lines")
