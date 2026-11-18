#!/usr/bin/env node
// One-shot citation qualifier for analysis/80-customization-and-borrowing.md.
// Maps every ambiguous short form reported by verify_cites.mjs to its full
// repo-root-relative path. Exact-token replacement only; reports misses.
import fs from 'node:fs';

const DOC = 'analysis/80-customization-and-borrowing.md';
const T = 'src/opensquilla/';
const MAP = [
  // tools/registry.py
  ['`registry.py:592', '`' + T + 'tools/registry.py:592'],
  ['`registry.py:120', '`' + T + 'tools/registry.py:120'],
  ['`registry.py:377', '`' + T + 'tools/registry.py:377'],
  ['`registry.py:192', '`' + T + 'tools/registry.py:192'],
  ['`registry.py:407-414', '`' + T + 'tools/registry.py:407-414'],
  ['`registry.py:647-648', '`' + T + 'tools/registry.py:647-648'],
  ['`registry.py:635', '`' + T + 'tools/registry.py:635'],
  // channels + rpc registries
  ['`registry.py:165', '`' + T + 'channels/registry.py:165'],
  ['`registry.py:375', '`' + T + 'gateway/rpc/registry.py:375'],
  // types
  ['`types.py:434', '`' + T + 'tools/types.py:434'],
  ['`store.py:1 ', '`' + T + 'memory/store.py:1 '],
  ['`store.py:905', '`' + T + 'memory/store.py:905'],
  // gateway config / engine runtime / websocket / protocol
  ['`config.py:1284', '`' + T + 'gateway/config.py:1284'],
  ['`config.py:1305', '`' + T + 'gateway/config.py:1305'],
  ['`config.py:1336', '`' + T + 'gateway/config.py:1336'],
  ['`runtime.py:11433', '`' + T + 'engine/runtime.py:11433'],
  ['`runtime.py:365', '`' + T + 'engine/runtime.py:365'],
  ['`websocket.py:585', '`' + T + 'gateway/websocket.py:585'],
  ['`websocket.py:70', '`' + T + 'gateway/websocket.py:70'],
  ['`protocol.py:253', '`' + T + 'gateway/protocol.py:253'],
  // scheduler / runtime_packs / engine agent / self_learning
  ['`manager.py:59', '`' + T + 'runtime_packs/manager.py:59'],
  ['`manager.py:333', '`' + T + 'runtime_packs/manager.py:333'],
  ['`engine.py:104', '`' + T + 'scheduler/engine.py:104'],
  ['`engine.py:91', '`' + T + 'scheduler/engine.py:91'],
  ['`jobs.py:202', '`' + T + 'scheduler/jobs.py:202'],
  ['`agent.py:5119', '`' + T + 'engine/agent.py:5119'],
  ['`orchestrator.py:582', '`' + T + 'squilla_router/self_learning/orchestrator.py:582'],
  // directory-less short paths
  ['`sandbox/config.py', '`' + T + 'sandbox/config.py'],
  ['`gateway/config.py', '`' + T + 'gateway/config.py'],
  ['`application/approval_queue.py', '`' + T + 'application/approval_queue.py'],
  ['`memory/types.py', '`' + T + 'memory/types.py'],
  ['`steps/squilla_router.py', '`' + T + 'engine/steps/squilla_router.py'],
  ['`hub/github.py', '`' + T + 'skills/hub/github.py'],
  ['`hub/clawhub.py', '`' + T + 'skills/hub/clawhub.py'],
  ['`hub/installer.py', '`' + T + 'skills/hub/installer.py'],
  ['`meta/orchestrator.py', '`' + T + 'skills/meta/orchestrator.py'],
  ['`src/composables/useChatRpcSubscriptions.ts', '`opensquilla-webui/src/composables/chat/useChatRpcSubscriptions.ts'],
  // LFS-pointer ellipsis forms
  ['`.../inference/features.py', '`' + T + 'squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/inference/features.py'],
  ['`.../inference/artifacts.py', '`' + T + 'squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/inference/artifacts.py'],
  ['`.../inference/ensemble.py', '`' + T + 'squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/inference/ensemble.py'],
  ['`src/opensquilla/squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/inference/{features,ensemble,artifacts}.py',
   '`src/opensquilla/squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/inference/（features.py / ensemble.py / artifacts.py）'],
];

let text = fs.readFileSync(DOC, 'utf8');
const report = [];
for (const [from, to] of MAP) {
  const n = text.split(from).length - 1;
  report.push(`${n}\t${from}`);
  if (n > 0) text = text.split(from).join(to);
}
fs.writeFileSync(DOC, text);
console.log(report.join('\n'));
console.log('zero-hit tokens:');
for (const r of report) if (r.startsWith('0\t')) console.log('  ' + r.slice(2));
