#!/usr/bin/env node
// line-scoped qualification of the remaining ambiguous bare citations
import fs from 'node:fs';
const p = 'analysis/70-cross-module-flows.md';
const L = fs.readFileSync(p, 'utf8').split('\n');
const G = (s) => 'src/opensquilla/gateway/' + s;
const S = (s) => 'src/opensquilla/session/' + s;
const C = (s) => 'src/opensquilla/channels/' + s;
const P = (s) => 'src/opensquilla/provider/' + s;
const SLF = 'src/opensquilla/squilla_router/self_learning/';
const RPT = 'src/opensquilla/runtime_packs/';
const FIX = [
  [89, 'registry.py:365-373', G('rpc/registry.py') + ':365-373'],
  [124, 'websocket.py:585-611', G('websocket.py') + ':585-611'],
  [129, 'manager.py:', S('manager.py') + ':'],
  [163, '`registry.py:330`', '`' + G('rpc/registry.py') + ':330`'],
  [165, '`registry.py:395`', '`' + G('rpc/registry.py') + ':395`'],
  [227, 'manager.py:', S('manager.py') + ':'],
  [228, 'manager.py:', S('manager.py') + ':'],
  [231, 'manager.py:', S('manager.py') + ':'],
  [251, 'manager.py:', S('manager.py') + ':'],
  [302, '`websocket.py:32`', '`' + C('websocket.py') + ':32`'],
  [308, 'manager.py:', C('manager.py') + ':'],
  [333, 'manager.py:', C('manager.py') + ':'],
  [334, 'manager.py:', C('manager.py') + ':'],
  [341, 'manager.py:', C('manager.py') + ':'],
  [411, '`config.py:2340`', '`' + G('config.py') + ':2340`'],
  [462, '`engine.py:76`', '`src/opensquilla/scheduler/engine.py:76`'],
  [570, '`config.py:267`', '`' + G('config.py') + ':267`'],
  [612, '`manager.py:1619 start_install`', '`' + RPT + 'manager.py:1619 start_install`'],
  [612, '`runtime_packs/catalog.py:20', '`' + RPT + 'catalog.py:20'],
  [666, '`errors.py:6 ', '`src/opensquilla/artifact_session/errors.py:6 '],
  [697, '`errors.py:22`', '`src/opensquilla/artifact_session/errors.py:22`'],
  [747, '`artifacts.py:113`', '`src/opensquilla/squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/inference/artifacts.py:113`'],
  [747, '`inference/ensemble.py:1-31`', '`src/opensquilla/squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/inference/ensemble.py:1-31`'],
  [747, '（`v4_phase3.py:116-130`）', '（`src/opensquilla/squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/v4_phase3.py:116-130`）'],
  [749, '`config.py:1274`', '`' + G('config.py') + ':1274`'],
  [750, '`config.py:1271`', '`' + G('config.py') + ':1271`'],
  [767, '`config.py:1304`', '`' + G('config.py') + ':1304`'],
  [775, 'capture.py:21-29', SLF + 'capture.py:21-29'],
  [775, '`schema.py:24-42`', '`' + SLF + 'schema.py:24-42`'],
  [775, '`store.py:5-11`', '`' + SLF + 'store.py:5-11`'],
  [775, '`store.py:31`', '`' + SLF + 'store.py:31`'],
  [775, '`gates.py:64-116`', '`' + SLF + 'gates.py:64-116`'],
  [775, '`train.py:73-83`', '`' + SLF + 'train.py:73-83`'],
  [775, '`train.py:163-190`', '`' + SLF + 'train.py:163-190`'],
  [775, '`steps/squilla_router.py:2275-2280`', '`src/opensquilla/engine/steps/squilla_router.py:2275-2280`'],
  [783, '`config.py:1278`', '`' + G('config.py') + ':1278`'],
  [785, '`config.py:1271`', '`' + G('config.py') + ':1271`'],
  [826, '`protocol.py:344 LLMProvider`', '`' + P('protocol.py') + ':344 LLMProvider`'],
  [826, '`protocol.py:386-435 ProviderPlugin`', '`' + P('protocol.py') + ':386-435 ProviderPlugin`'],
  [826, '`provider/failures.py:438 ', '`' + P('failures.py') + ':438 '],
  [829, '`channels/types.py:149 ', '`' + C('types.py') + ':149 '],
  [829, '`channels/contract.py:301 ', '`' + C('contract.py') + ':301 '],
  [829, '（`registry.py:165`）', '（`' + C('registry.py') + ':165`）'],
  [850, '`tools/builtin/shell.py:1787-1807`', '`src/opensquilla/tools/builtin/shell.py:1787-1807`'],
  [850, '`application/approval_rpc.py:110-113`', '`src/opensquilla/application/approval_rpc.py:110-113`'],
  [850, '`channels/registry.py:165 ', '`' + C('registry.py') + ':165 '],
  [878, '`protocol.py:26 PROTOCOL_VERSION=4`', '`' + G('protocol.py') + ':26 PROTOCOL_VERSION=4`'],
  [878, '`websocket.py:1352`', '`' + G('websocket.py') + ':1352`'],
  [878, '`cli/gateway_client.py`', '`src/opensquilla/cli/gateway_client.py`'],
  [915, '`manager.py:761`', '`src/opensquilla/channels/manager.py:761`'],
  [921, '`manager.py:59`', '`' + RPT + 'manager.py:59`'],
  [926, '`registry.py:165 CHANNEL_REGISTRATION`', '`' + C('registry.py') + ':165 CHANNEL_REGISTRATION`'],
];
let applied = 0, missed = [];
for (const [no, from, to] of FIX) {
  const i = no - 1;
  if (L[i] === undefined || !L[i].includes(from)) { missed.push(`L${no}: ${from}`); continue; }
  L[i] = L[i].split(from).join(to);
  applied++;
}
fs.writeFileSync(p, L.join('\n'));
console.log('applied', applied, 'missed', missed.length);
for (const m of missed) console.log('  MISS ' + m);
