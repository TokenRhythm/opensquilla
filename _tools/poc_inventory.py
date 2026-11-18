"""PoC: 模块清单指纹 + 原子写 + 阈值判定（供 inventory spec 引用）"""
import json
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "opensquilla"
OUT = ROOT / "_poc"


def scan():
    """返回 (指纹, 条目列表)。指纹 = sorted(顶层包名) 以 \\n 连接 → utf-8 → crc32 → 8 位 hex。"""
    pkgs = sorted(d.name for d in SRC.iterdir()
                  if d.is_dir() and (d / "__init__.py").exists())
    fp = format(zlib.crc32("\n".join(pkgs).encode("utf-8")), "08x")
    entries = [{"module": p, "size": (SRC / p / "__init__.py").stat().st_size}
               for p in pkgs]
    return fp, entries


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)  # 同目录 replace 在 Windows 上是原子的


def main(threshold_s: float = 0.5):
    OUT.mkdir(exist_ok=True)
    t0 = time.perf_counter()
    fp, entries = scan()
    doc = {"schema_version": 1, "fingerprint": fp,
           "count": len(entries), "entries": entries}
    write_atomic(OUT / "inventory.json",
                 json.dumps(doc, ensure_ascii=False, indent=2))
    dt = time.perf_counter() - t0
    verdict = "SLOW" if dt > threshold_s else "OK"
    print(f"fp={fp} modules={len(entries)} elapsed={dt*1000:.1f}ms "
          f"threshold={threshold_s}s → {verdict}")
    return dt, verdict


if __name__ == "__main__":
    for thr in (0.02, 0.5):  # 先严后松, 观察判据
        main(thr)
