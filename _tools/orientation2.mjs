// Deep orientation pass 2
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const root = process.cwd();
const all = execFileSync('git', ['ls-files'], { cwd: root, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 }).split('\n').filter(Boolean);

console.log('=== src/opensquilla root modules (dirs) ===');
const dirs = new Map();
const rootFiles = [];
for (const f of all) {
  if (!f.startsWith('src/opensquilla/')) continue;
  const rel = f.slice('src/opensquilla/'.length);
  const p = rel.split('/');
  if (p.length === 1) rootFiles.push(rel);
  else {
    const cur = dirs.get(p[0]) || new Set();
    cur.add(p.length > 2 ? p[1] : path.basename(p[1]));
    dirs.set(p[0], cur);
  }
}
for (const [d, subs] of [...dirs.entries()].sort((a, b) => b[1].size - a[1].size)) {
  console.log(`${d.padEnd(22)} subdirs/files(${String(subs.size).padStart(3)}): ${[...subs].slice(0, 25).join(', ')}`);
}
console.log('\n=== src/opensquilla top-level .py files ===');
console.log(rootFiles.filter((f) => f.endsWith('.py')).join('\n'));
const nonPy = rootFiles.filter((f) => !f.endsWith('.py'));
console.log('\n=== src/opensquilla non-py files ===');
console.log(nonPy.slice(0, 40).join('\n'));

console.log('\n=== contracts / packages / service-units / Formula / assets tracked files ===');
for (const f of all.filter((x) => /^(contracts|packages|service-units|Formula|assets)\//.test(x))) console.log(f);

console.log('\n=== docs list ===');
for (const f of all.filter((x) => x.startsWith('docs/'))) console.log(f);

console.log('\n=== pyproject: scripts/deps ===');
const py = fs.readFileSync(path.join(root, 'pyproject.toml'), 'utf8');
console.log(py);
