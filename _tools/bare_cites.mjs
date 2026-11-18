#!/usr/bin/env node
// find bare-filename citations in the doc whose basename is AMBIGUOUS in the repo
import fs from 'node:fs';
import path from 'node:path';
const docPath = process.argv[2] || 'analysis/70-cross-module-flows.md';
const roots = ['src', 'opensquilla-webui', 'desktop', 'tests', 'scripts', 'migrations', 'docs'];
const byBase = new Map();
function walk(d) {
  let ents; try { ents = fs.readdirSync(d, { withFileTypes: true }); } catch { return; }
  for (const e of ents) {
    const p = path.join(d, e.name);
    if (e.isDirectory()) { if (!/node_modules|\.git|__pycache__|dist|opentui/.test(p)) walk(p); }
    else if (/\.(py|ts|tsx|vue|mjs|json|toml|yaml|yml|rb)$/.test(e.name)) {
      byBase.set(e.name, [...(byBase.get(e.name) || []), p.replace(/\\/g, '/')]);
    }
  }
}
for (const r of roots) walk(r);
const s = fs.readFileSync(docPath, 'utf8').split(/\r?\n/);
// citation = token:line where token has no slash and ends with a file ext
const re = /(?:^|[^A-Za-z0-9_./-])([A-Za-z0-9_-]+\.(?:py|ts|tsx|vue|mjs|toml|md|yaml|rb)):(\d+)/g;
const hits = new Map(); // base -> Set(lines)
s.forEach((line, i) => {
  let m; re.lastIndex = 0;
  while ((m = re.exec(line))) {
    const base = m[1];
    const list = byBase.get(base) || [];
    if (list.length > 1) {
      if (!hits.has(base)) hits.set(base, { lines: [], cands: list });
      hits.get(base).lines.push(i + 1);
    } else if (list.length === 0) {
      if (!hits.has(base)) hits.set(base, { lines: [], cands: ['<NOT FOUND>'] });
      hits.get(base).lines.push(i + 1);
    }
  }
});
const rows = [...hits.entries()].sort((a, b) => b[1].lines.length - a[1].lines.length);
console.log('AMBIGUOUS / UNRESOLVED bare citations:', rows.length);
for (const [base, v] of rows) {
  console.log(`\n${base}  (${v.cands.length === 1 && v.cands[0] === '<NOT FOUND>' ? 'NOT FOUND' : v.cands.length + ' candidates'})  doc lines: ${v.lines.slice(0, 40).join(',')}${v.lines.length > 40 ? '…+' + (v.lines.length - 40) : ''}`);
  for (const c of v.cands.slice(0, 6)) console.log('    ' + c);
}
