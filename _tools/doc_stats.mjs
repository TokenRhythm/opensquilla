#!/usr/bin/env node
// stats for analysis/70-cross-module-flows.md: total lines, citation count (path:line refs), unique files cited
import fs from 'node:fs';
const p = process.argv[2] || 'analysis/70-cross-module-flows.md';
const s = fs.readFileSync(p, 'utf8');
const lines = s.split(/\r?\n/);
const citeRe = /`?([A-Za-z0-9_.\/\-\u4e00-\u9fff]+\.(?:py|ts|tsx|vue|mjs|json|toml|md|yaml|yml|rb|go))`?\s*[:：]\s*(\d+)/g;
let m; const cites = []; const files = new Set();
while ((m = citeRe.exec(s))) { cites.push(m[1] + ':' + m[2]); files.add(m[1]); }
const uniq = new Set(cites);
const mermaid = (s.match(/```mermaid/g) || []).length;
console.log('lines', lines.length);
console.log('citation mentions', cites.length);
console.log('distinct path:line', uniq.size);
console.log('distinct files cited', files.size);
console.log('mermaid blocks', mermaid);
const byExt = {};
for (const f of files) { const e = f.split('.').pop(); byExt[e] = (byExt[e] || 0) + 1; }
console.log('files by ext', JSON.stringify(byExt));
// lines with no citation in a bullet? count bullets
console.log('bullets', (s.match(/^\s*[-*] /gm) || []).length);
console.log('table rows', (s.match(/^\|/gm) || []).length);
// suspicious: references to source files that do not exist on disk
const missing = [];
for (const f of files) {
  if (f.startsWith('analysis/')) continue;
  const cand = ['src/opensquilla/' + f.replace(/^opensquilla\//, ''), f, 'src/' + f, 'opensquilla-webui/' + f, 'desktop/electron/' + f, 'desktop/' + f, f.replace(/^webui\//, 'opensquilla-webui/')];
  if (!cand.some((c) => fs.existsSync(c))) missing.push(f);
}
console.log('possibly-missing files (' + missing.length + '):');
for (const f of missing) console.log('  ' + f);
