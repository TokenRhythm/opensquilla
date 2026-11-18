"""hub / contracts / cli 命令面取证 #3：输出文件清单 + 每个关键文件头 60 行"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(r"D:\Harness专用\DSH\opensquilla构建")
SRC = ROOT / "src" / "opensquilla"
OUT = ROOT / "_tools" / "market_facts3.txt"

lines: list[str] = []


def emit(title: str) -> None:
    lines.append("\n" + "=" * 18 + " " + title + " " + "=" * 18)


def listing(rel: str) -> None:
    d = SRC / rel
    emit(f"DIR {rel}")
    if not d.is_dir():
        lines.append(f"[missing] {d}")
        return
    for p in sorted(d.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            lines.append(f"{p.relative_to(SRC)} ({p.stat().st_size}B)")


def head(rel: str, n: int = 60) -> None:
    p = SRC / rel
    emit(f"HEAD {rel}")
    if not p.is_file():
        lines.append(f"[missing] {p}")
        return
    text = p.read_text(encoding="utf-8", errors="replace").splitlines()
    lines.append(f"total {len(text)} lines")
    lines.extend(text[:n])


for d in ("skills/hub", "contracts", "cli", "runtime_packs"):
    listing(d)
for f in ("skills/hub/contracts.py", "skills/hub/clawhub.py",
          "skills/eligibility.py", "skills/file_hash.py",
          "contracts/skill_manifest.py", "cli/skills_market_cmd.py"):
    head(f)

OUT.write_text("\n".join(lines), encoding="utf-8")
print("wrote", OUT, OUT.stat().st_size, "bytes", len(lines), "lines")
