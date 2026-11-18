"""t4 交付前自检：抽取 analysis/30-tools-sandbox-safety.md 里所有 `路径:行号` 引用，
校验 (1) 文件存在 (2) 行号不超过该文件实际行数 (3) 该文件确实被 git 跟踪。
只读校验，不改动任何仓库文件。"""
import os
import re
import subprocess
import sys

DOC = os.path.join("analysis", "30-tools-sandbox-safety.md")
PATTERN = re.compile(r"((?:src|docs|analysis|tests)/[A-Za-z0-9_./\-]+\.(?:py|md|json|toml|yaml|yml)):(\d+)")

if not os.path.exists(DOC):
    print("DOC MISSING", DOC)
    sys.exit(1)

with open(DOC, encoding="utf-8") as handle:
    text = handle.read()

doc_lines = text.count("\n") + 1
refs = PATTERN.findall(text)
tracked = set()
proc = subprocess.run(["git", "ls-files"], capture_output=True, text=True, encoding="utf-8")
for line in proc.stdout.splitlines():
    tracked.add(line.strip().replace("\\", "/"))

line_cache = {}


def count_lines(path):
    if path not in line_cache:
        with open(path, encoding="utf-8", errors="replace") as fh:
            line_cache[path] = sum(1 for _ in fh)
    return line_cache[path]


missing_files = {}
bad_line = {}
untracked = {}
for path, num in refs:
    n = int(num)
    if not os.path.exists(path):
        missing_files[path] = missing_files.get(path, 0) + 1
        continue
    if path not in tracked:
        untracked[path] = untracked.get(path, 0) + 1
    try:
        total = count_lines(path)
    except OSError as exc:  # pragma: no cover
        bad_line[path + " (read error)"] = str(exc)
        continue
    if n > total:
        bad_line[path] = max(bad_line.get(path, 0), n)

print("doc_lines", doc_lines)
print("doc_chars", len(text))
print("refs_total", len(refs), "unique_paths", len({p for p, _ in refs}))
print("missing_files", len(missing_files))
for path, hits in sorted(missing_files.items()):
    print("  MISSING", path, "x", hits)
print("line_out_of_range", len(bad_line))
for path, worst in sorted(bad_line.items()):
    try:
        total = count_lines(path)
    except OSError:
        total = -1
    print("  BADLINE", path, "worst=", worst, "actual=", total)
print("untracked_but_cited", len(untracked))
for path, hits in sorted(untracked.items()):
    print("  UNTRACKED", path, "x", hits)

headings = re.findall(r"^##+ (.+)$", text, flags=re.M)
print("headings", len(headings))
for h in headings:
    print("  H", h)
