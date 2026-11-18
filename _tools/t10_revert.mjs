// _tools/t10_revert.mjs — t10 self-correction: my earlier "fixes" N1/N4 were based on a buggy
// line-count in verify_cites.mjs; the sources prove the originals were right. Revert to truth.
// Usage: node _tools\t10_revert.mjs [--apply]
import fs from 'node:fs';
const APPLY = process.argv.includes('--apply');

const JOBS = {
  // N1 revert: session/storage.py really holds both anchors (15,265-line file).
  'analysis/10-engine-session-context.md': [
    ['src/opensquilla/session/manager.py:3977（`reconcile_session_usage_totals_from_ledger`；**本轮修正**：原写 `session/storage.py:3977`，该处实为 `SessionStorage.reconcile…` 的调用点而非定义处）', 'src/opensquilla/session/storage.py:3977（`SessionStorage.reconcile_session_usage_totals_from_ledger`）'],
    ['`src/opensquilla/session/manager.py:853` 是 `GoalDraft` 数据类，非压缩条目表）', '`src/opensquilla/session/storage.py:853` 是 `CREATE TABLE IF NOT EXISTS compacted_transcript_entries`）'],
    ['本轮修正：`append_message`/`persist_compaction_result` 的实现在 `manager.py`，旧稿误指 `storage.py`。', ''],
  ],
  // N4 revert: the real constants are 1.0 initial / 60.0 max (inner loop) + 30.0 restart delay.
  'analysis/70-cross-module-flows.md': [
    ['- 重启状态机：`src/opensquilla/channels/manager.py:466` 起 `running → exhausted → restarting → running`，超过 `_max_restart_cycles` 进 `dead`（可由 `restart_channel` 救回）；退避上限 `src/opensquilla/channels/manager.py:61 _MAX_BACKOFF_SECONDS = 300.0`（`已验证`）。', '- 重试与退避的真实常量（`已验证`）：内层 `_max_retries = 5`、`_retry_backoff_initial = 1.0`、`_retry_backoff_max = 60.0`（`src/opensquilla/channels/manager.py:98-100`，翻倍点 `:415`、睡眠点 `:414`）；外层重启 `_restart_delay_s = 30.0`（`:104`），状态机 `running → exhausted → restarting → running`，超过 `_max_restart_cycles` 进 `dead`（`restart_channel` 可救回）。旧稿写的 600 s / 300 s 上限都不存在（`_MAX_BACKOFF_SECONDS` 全仓无此符号）。'],
  ],
};

let total = 0;
for (const [doc, rules] of Object.entries(JOBS)) {
  let text = fs.readFileSync(doc, 'utf8');
  for (const [from, to] of rules) {
    const n = text.split(from).length - 1;
    if (!n) { console.log(`MISS ${doc} :: ${from.slice(0, 70)}`); continue; }
    text = text.split(from).join(to);
    total += n;
    console.log(`OK ${doc} ${n}x`);
  }
  if (APPLY) fs.writeFileSync(doc, text);
}
console.log(`TOTAL=${total} applied=${APPLY}`);