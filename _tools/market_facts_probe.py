"""SPEC 前置取证（只读；不改动外部仓库；输出 market_facts.json）"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(r"D:\Harness专用\DSH\opensquilla构建")
SRC = ROOT / "src" / "opensquilla"
MARKET = Path(r"D:\Harness专用\专家市场")
OUT = ROOT / "_tools" / "market_facts.json"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git(*args: str) -> str:
    p = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return p.stdout.strip()


def rg(pattern: str, path: Path | None = None, glob: str | None = None,
       files_with_matches: bool = False) -> list[str]:
    """纯 Python 回退（本机无 rg）：子串匹配，返回 路径:行号:文本 或 仅路径。"""
    root = path if path is not None else SRC
    needles = [s.lower() for s in pattern.split("|")]
    out: list[str] = []
    if root.is_file():
        targets = [root]
    else:
        targets = [p for p in root.rglob(glob or "*") if p.is_file()]
    for p in targets:
        if any(part in {".git", "__pycache__", "node_modules", ".venv"} for part in p.parts):
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        hit = False
        for i, line in enumerate(text.splitlines(), 1):
            ll = line.lower()
            if any(n in ll for n in needles):
                hit = True
                if not files_with_matches:
                    out.append(f"{p.relative_to(ROOT)}:{i}:{line.strip()[:200]}")
                if len(out) > 4000:
                    return out
        if hit and files_with_matches:
            out.append(str(p.relative_to(ROOT)))
    return out


def head_lines(path: Path, n: int = 6) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            return "".join(next(f, "") for _ in range(n))
    except Exception as exc:  # noqa: BLE001
        return f"[read-error] {exc}"


def inventory(target: Path) -> dict:
    if not target.exists():
        return {"error": f"missing: {target}"}
    by_ext: dict[str, dict] = {}
    top_dirs: dict[str, dict] = {}
    csvs: list[Path] = []
    files = 0
    total = 0
    for p in target.rglob("*"):
        if not p.is_file():
            continue
        files += 1
        try:
            size = p.stat().st_size
        except OSError:
            size = 0
        total += size
        ext = (p.suffix.lower() or "<none>")
        e = by_ext.setdefault(ext, {"count": 0, "bytes": 0})
        e["count"] += 1
        e["bytes"] += size
        if p.suffix.lower() == ".csv":
            csvs.append(p)
        rel = p.relative_to(target)
        if len(rel.parts) >= 2:
            d = top_dirs.setdefault(rel.parts[0], {"files": 0, "bytes": 0})
            d["files"] += 1
            d["bytes"] += size
    csv_rows = []
    for p in csvs[:10]:
        n_lines = sum(1 for _ in p.open("rb"))
        csv_rows.append({
            "path": str(p.relative_to(target)), "bytes": p.stat().st_size,
            "lines": n_lines, "sha256": sha256_file(p),
            "head": head_lines(p, 4),
        })
    return {"root": str(target), "exists": True, "files": files,
            "total_bytes": total, "by_ext": by_ext,
            "top_level_dirs": top_dirs, "csv_manifests": csv_rows,
            "csv_count": len(csvs)}


facts: dict = {}
facts["repo"] = {
    "head": git("rev-parse", "--short", "HEAD"),
    "tracked_files": len(git("ls-files").splitlines()),
    "status_porcelain": git("status", "--porcelain"),
    "pyproject_sha256": sha256_file(ROOT / "pyproject.toml"),
}
facts["market_local"] = inventory(MARKET)

# OpenSquilla 扩展面：先取事实，不猜 API
facts["extension_surface"] = {
    "top_level_dirs": sorted(d.name for d in SRC.iterdir() if d.is_dir()),
    "skills_files": sorted(str(p.relative_to(SRC))
                           for p in (SRC / "skills").rglob("*.py"))[:80],
    "plugins_files": sorted(str(p.relative_to(SRC))
                            for p in (SRC / "plugins").rglob("*"))[:80],
    "cli_market_like": rg("market|plugin|skill", path=SRC / "cli",
                          files_with_matches=True),
    "gateway_market_like": rg("market|plugin", path=SRC / "gateway",
                              files_with_matches=True),
    "config_plugin_keys": rg(r"plugin|market|skill", path=SRC / "gateway" / "config.py")[:80],
    "pyproject_extras": [l for l in (ROOT / "pyproject.toml").read_text(
        encoding="utf-8", errors="replace").splitlines()
        if "optional-dependencies" in l or "entry-points" in l
        or "console-scripts" in l][:20],
    "docs_features": sorted(p.name for p in (ROOT / "docs" / "features").glob("*.md")),
}

OUT.write_text(json.dumps(facts, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"wrote {OUT} {OUT.stat().st_size}B")
m = facts["market_local"]
print("local files/bytes:", m.get("files"), m.get("total_bytes"))
print("top_dirs:", {k: v["files"] for k, v in list(m.get("top_level_dirs", {}).items())[:12]})
print("by_ext top:", sorted(m.get("by_ext", {}).items(), key=lambda kv: -kv[1]["count"])[:10])
print("csv_count:", m.get("csv_count"))
