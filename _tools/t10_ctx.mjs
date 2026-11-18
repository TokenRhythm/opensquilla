// _tools/t10_ctx.mjs — print verifier problem lines with their owning doc header.
import fs from 'node:fs';
const rows = fs.readFileSync('_tools/vc3-report.txt', 'utf8').split(/\r?\n/);
let doc = '?';
const needle = process.argv[2] || 'pyproject.toml';
const cls = process.argv[3] || '';
for (const r of rows) {
  if (r.includes('::')) { doc = r.split(' ::')[0]; continue; }
  if (!r.trim()) continue;
  if (!r.includes(needle)) continue;
  if (cls && !r.includes(cls)) continue;
  console.log(doc + ' |' + r);
}