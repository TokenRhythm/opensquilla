#!/usr/bin/env node
// Fix the REAL citation-path errors reported by verify_cites.mjs.
// Only these are genuine: double-prefixed path, v4_phase3.py wrong dir,
// pricing.py wrong dir, usage_reasons.py wrong dir, artifact_policy.py wrong dir,
// and the `.../` ellipsis forms (expanded to full repo-root-relative paths).
import fs from 'node:fs';
const p = 'analysis/70-cross-module-flows.md';
let s = fs.readFileSync(p, 'utf8');
const RS = 'src/opensquilla/squilla_router/models/v4.2_phase3_inference/runtime_src/src/router';
const V4 = 'src/opensquilla/squilla_router/v4_phase3.py';
const rules = [
  // A. double-prefixed capture.py (my earlier script bug)
  ['src/opensquilla/squilla_router/self_learning/src/opensquilla/squilla_router/self_learning/capture.py', 'src/opensquilla/squilla_router/self_learning/capture.py'],
  // B/C. v4_phase3.py really lives at the squilla_router package root
  [`${RS}/v4_phase3.py`, V4],
  ['.../runtime_src/src/router/v4_phase3.py', V4],
  // D. estimate_cost is engine/pricing.py
  ['src/opensquilla/provider/pricing.py', 'src/opensquilla/engine/pricing.py'],
  ['provider/pricing.py', 'src/opensquilla/engine/pricing.py'],
  // E. usage_reasons is top-level
  ['src/opensquilla/session/usage_reasons.py', 'src/opensquilla/usage_reasons.py'],
  ['`session/usage_reasons.py', '`src/opensquilla/usage_reasons.py'],
  // F. artifact_policy is under engine/routing
  ['src/opensquilla/engine/steps/artifact_policy.py', 'src/opensquilla/engine/routing/artifact_policy.py'],
  ['`engine/steps/artifact_policy.py', '`src/opensquilla/engine/routing/artifact_policy.py'],
  // G/H. expand remaining ellipsis + bare inference/ forms to the real runtime_src paths
  ['.../runtime_src/src/router/inference/', `${RS}/inference/`],
  ['.../runtime_src/src/router/bge_onnx.py', `${RS}/bge_onnx.py`],
  ['`inference/artifacts.py', '`' + `${RS}/inference/artifacts.py`],
  ['`v4_phase3.py:', '`' + `${V4}:`],
];
let applied = 0;
for (const [from, to] of rules) {
  const n = s.split(from).length - 1;
  if (!n) { console.log(`  no-match  ${from}`); continue; }
  s = s.split(from).join(to);
  applied += n;
  console.log(`  ${String(n).padStart(3)}x  ${from}  ->  ${to}`);
}
fs.writeFileSync(p, s);
console.log('total replacements', applied);
