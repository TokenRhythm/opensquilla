// _tools/t10_truth.mjs — print exact line counts + target lines for the paths under dispute.
import fs from 'node:fs';
const PS = [
  'src/opensquilla/channels/manager.py',
  'src/opensquilla/channels/transports.py',
  'src/opensquilla/channels/delivery_store.py',
  'src/opensquilla/engine/steps/squilla_router.py',
  'src/opensquilla/engine/steps/meta_command.py',
  'src/opensquilla/sandbox/denial_attribution.py',
  'src/opensquilla/sandbox/types.py',
  'src/opensquilla/session/storage.py',
  'src/opensquilla/session/manager.py',
  'src/opensquilla/engine/agent.py',
];
for (const p of PS) {
  if (!fs.existsSync(p)) { console.log(`MISSING ${p}`); continue; }
  const L = fs.readFileSync(p, 'utf8').split(/\r?\n/);
  console.log(`${L.length}  ${p}`);
}
const SHOW = [
  ['src/opensquilla/channels/manager.py', 44, 48],
  ['src/opensquilla/channels/manager.py', 350, 353],
  ['src/opensquilla/channels/manager.py', 759, 763],
  ['src/opensquilla/channels/manager.py', 848, 852],
  ['src/opensquilla/channels/transports.py', 186, 190],
  ['src/opensquilla/engine/steps/squilla_router.py', 1795, 1799],
  ['src/opensquilla/sandbox/denial_attribution.py', 1, 12],
  ['src/opensquilla/sandbox/types.py', 293, 297],
  ['src/opensquilla/sandbox/types.py', 365, 369],
];
for (const [p, a, b] of SHOW) {
  const L = fs.readFileSync(p, 'utf8').split(/\r?\n/);
  console.log(`--- ${p}:${a}-${b}`);
  for (let i = a; i <= Math.min(b, L.length); i++) console.log(`${i}| ${L[i - 1]}`);
}
