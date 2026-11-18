// _tools/edge_evidence.mjs — print up to N sample import sites for every
// cross-module edge in _tools/import_graph.json (src != dst).
// Usage: node _tools/edge_evidence.mjs [minCount] [samplesPerEdge]
import fs from 'node:fs';

const minCount = Number(process.argv[2] ?? 12);
const perEdge = Number(process.argv[3] ?? 3);
const j = JSON.parse(fs.readFileSync('_tools/import_graph.json', 'utf8'));
const edges = j.edges ?? {};
const rows = Object.entries(edges)
  .filter(([k]) => {
    const [a, b] = k.split('|');
    return a !== b;
  })
  .filter(([, v]) => v.n >= minCount)
  .sort((x, y) => y[1].n - x[1].n);

for (const [k, v] of rows) {
  console.log(`${k}\tn=${v.n}`);
  for (const s of (v.samples ?? []).slice(0, perEdge)) console.log(`    ${s}`);
}
console.log(`# total cross-module edges with n>=${minCount}: ${rows.length}`);
