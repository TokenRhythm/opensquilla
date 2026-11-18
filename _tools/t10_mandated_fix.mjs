// _tools/t10_mandated_fix.mjs — apply the four corrections mandated by the captain (t10 item 3).
// Line-number based so the surrounding prose is untouched. Usage: node _tools\t10_mandated_fix.mjs [--apply]
import fs from 'node:fs';
const APPLY = process.argv.includes('--apply');

const JOBS = [
  {
    doc: 'analysis/40-gateway-and-surfaces.md',
    line: 198,
    mustInclude: 'require_router_runtime',
    text: '| D | `require_router_runtime` 默认值（**已按三层语义修正**） | 不适用 | 配置层默认 `True`（`src/opensquilla/gateway/config.py:1284`、样例 `opensquilla.toml.example:424`）；`getattr(..., False)` 只在属性缺失时兜底（`src/opensquilla/gateway/boot.py:2837`、`src/opensquilla/engine/steps/squilla_router.py:633`）；适配器构造默认 `False`（`src/opensquilla/squilla_router/v4_phase3.py:72`）⇒ 上面 B 的降级**不会**让 turn 失败，也不会阻断启动（预载异常被 `src/opensquilla/gateway/boot.py:2840` 自己的 `except` 吞掉）；每轮 `_get_strategy` 会「响亮失败」后回退 heuristic（`src/opensquilla/engine/steps/squilla_router.py:612-675`） | 想在开发期就暴露权重缺失：`require_router_runtime=true` 只影响每轮日志与策略选择，不影响进程启动 | 见左列三处 |',
  },
  {
    doc: 'analysis/40-gateway-and-surfaces.md',
    line: 631,
    mustInclude: 'R10',
    text: '| R10 | **`squilla_router` 权重是 git-lfs pointer**（本 clone 未 `git lfs pull`，`src/opensquilla/squilla_router/models/v4.2_phase3_inference/` 下 9 个二进制全是 132–133 字节的 pointer），加载失败**默认不阻断启动**（配置层 `require_router_runtime=True`，但预载异常被 `src/opensquilla/gateway/boot.py:2840` 吞掉，只记 `gateway.squilla_router_preload_failed`）且每轮回退 heuristic | `src/opensquilla/engine/steps/squilla_router.py:586-592`、`:612-675`、`:633`；`src/opensquilla/gateway/boot.py:2825-2848` | 任何「路由质量」结论都必须先确认 LFS 已拉取，否则测的是启发式回退路径（与 t3 §2.8-B、t8 §9 一致） |',
  },
  {
    doc: 'analysis/10-engine-session-context.md',
    line: 251,
    mustInclude: 'upgrade_to_c3_compaction_enabled',
    text: '`_maybe_compact_on_t3_upgrade`（`src/opensquilla/engine/runtime.py:10769-11168`）的**前置门**：`router_cfg.squilla_router.upgrade_to_c3_compaction_enabled`（兼容旧名 `upgrade_to_t3_compaction_enabled`，见 `src/opensquilla/gateway/config.py:1336-1339`），**配置层默认 `True`**（`src/opensquilla/gateway/config.py:1305`、样例 `opensquilla.toml.example:426`；只有 `getattr(..., False)` 在属性缺失的测试里才表现为关）⇒ **升档压缩默认武装，是长会话的一次真实 flush+compact 开销项，不是可选实验特性**；关掉才返回 `_T3_NOT_APPLICABLE`。',
  },
];
const STRING_JOBS = [
  { doc: 'analysis/00-repo-map.md', from: '见 `:283`', to: '见 `:277-278`' },
  { doc: 'analysis/00-repo-map.md', from: 'control_ui.py:283`', to: 'control_ui.py:277-278`' },
];

let changed = 0;
for (const j of JOBS) {
  const buf = fs.readFileSync(j.doc, 'utf8').split('\n');
  const idx = j.line - 1;
  const cur = buf[idx];
  if (!cur) { console.log(`SKIP ${j.doc}:${j.line} (no such line)`); continue; }
  if (!cur.includes(j.mustInclude)) { console.log(`SKIP ${j.doc}:${j.line} (line does not contain ${j.mustInclude}): ${cur.slice(0, 120)}`); continue; }
  buf[idx] = j.text;
  if (APPLY) fs.writeFileSync(j.doc, buf.join('\n'));
  changed += 1;
  console.log(`REWROTE ${j.doc}:${j.line}`);
}
for (const s of STRING_JOBS) {
  let text = fs.readFileSync(s.doc, 'utf8');
  if (!text.includes(s.from)) { console.log(`SKIP ${s.doc} (no ${s.from})`); continue; }
  const n = text.split(s.from).length - 1;
  text = text.split(s.from).join(s.to);
  if (APPLY) fs.writeFileSync(s.doc, text);
  changed += n;
  console.log(`REPLACED ${s.doc} ${n}x ${s.from} -> ${s.to}`);
}
console.log(`TOTAL=${changed} applied=${APPLY}`);