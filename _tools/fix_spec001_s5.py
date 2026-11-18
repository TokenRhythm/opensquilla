"""重写 SPEC-001 §5 为最终口径（行级替换，保留文件其余部分）"""
from pathlib import Path

P = Path(r"D:\Harness专用\DSH\opensquilla构建\specs\SPEC-001-catalog-format.md")
lines = P.read_text(encoding="utf-8").splitlines()
start = next(i for i, l in enumerate(lines) if l.startswith("## 5. "))
end = next(i for i, l in enumerate(lines) if i > start and l.startswith("## 6. "))
new_block = """## 5. 指纹与哈希（三条，各司其职，禁止混用）

- **S-A 条目内容指纹（安全边界）**：SHA-256 hex 64，小写。制品 = bundle（目录）→ `compute_tree_sha256(root)`（`src/opensquilla/skills/tree.py:52-88`；口径以源码为准：`rglob("*")` 按 POSIX 相对路径排序；目录条目不入哈希；普通文件喂 `path\\0 "file\\0" size(8B big-endian) 文件字节流`（`_stream_file_into_digest`, `follow_symlinks=False`）；符号链接喂 `path\\0 "symlink\\0" len(8B) 目标字节`；其它喂 `path\\0 "special:<S_IFMT:o>"\\0`；不含 POSIX mode 位——`:55-57` 注释明示 Windows 无此要求，故同一逻辑树跨平台同摘要）。制品 = 下载原文件（未解包）→ `artifact_sha256`。listing 的 `artifact.sha256` 必须等于「解包归一后目录」的 `compute_tree_sha256`；不一致 → 拒绝安装并写审计（TC2）。
- **S-B 变更探针（非安全、廉价）**：`compute_tree_state`（`tree.py:24-49`，`__all__` 导出）。只读 stat（相对路径 + `S_IFMT(mode)` + `st_size` + `st_mtime_ns`），**不读内容**；docstring 明说用途 = catalog change probe，state 变了才触发全量 S-A。市场增量构建沿用同一分工：检测变更用 S-B，落进目录作为条目摘要的只能是 S-A。
- **S-C 目录结构快照（缓存失效信号，非安全）**：CRC-32，8 位十六进制零填充 `format(zlib.crc32(...), "08x")`。算法 = listing id（或顶层包名）`sorted()` 以 `\\n` 连接 → utf-8 → `zlib.crc32`。已实测：35 个顶层包 → `3fb4c651`，扫描+原子写全链 4.0–4.1 ms。**只回答"目录自上次构建以来是否变化"，绝不参与信任判定**（crc32 可碰撞，抗碰撞靠 S-A）。

实证边界（本条经三次回源定稿，前两次初稿均含错引，记录以免复犯）：lockfile v2 条目字段清单在 `src/opensquilla/skills/hub/lockfile.py:32-57`（`_STRING_ENTRY_FIELDS`），**同时**含 `artifact_sha256` 与 `tree_sha256` 两个摘要字段（另有旧字段 `sha256` 兼容）；初稿写的 `content_hash`/`contentHash`/`bundle_sha256` **都不是 lockfile 条目字段**（`contentHash` 只出现在 `clawhub.py:561` 注册表 JSON 与 `source.py:217` 的 `resolver_content_hash`，属 ClawHub 上游解析器口径）。安装期比对证据：`management.py:1551` `candidate.tree_digest != expected_tree`、`:2115` `installed_tree = compute_tree_sha256(candi…s 参数——垃圾目录（`__pycache__` 等）的剔除发生在解包归一层（`archive.py`），不在哈希函数里。

增量重建：新目录只替换 `generated_at/builder/shards/catalog_id`；旧目录整份保留可回滚（I1）。

"""
lines[start:end] = new_block.splitlines()
P.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"REPLACED lines {start+1}..{end} -> {len(new_block.splitlines())} lines")
