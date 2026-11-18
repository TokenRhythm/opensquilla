// Quick repo orientation: per-directory file counts, LOC by extension, 3-level tree.
// Not part of the upstream project; local analysis helper only.
import { execFileSync } from 'node:child_process';
import path from 'node:path';

const root = process.cwd();
const files = execFileSync('git', ['ls-files'], { cwd: root, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 })
  .split('\n')
  .filter(Boolean);

const byTop = new Map();
const byDepth2 = new Map();
const extCount = new Map();
const extLoc = new Map();

function bump(m, k) {
  m.set(k, (m.get(k) || 0) + 1);
}

for (const f of files) {
  const parts = f.split('/');
  const top = parts.length > 1 ? parts[0] : '(root files)';
  bump(byTop, top);
  if (parts.length > 2) bump(byDepth2, `${parts[0]}/${parts[1]}`);
  const base = parts[parts.length - 1];
  const dot = base.lastIndexOf('.');
  const ext = dot > 0 ? base.slice(dot) : '(noext)';
  bump(extCount, ext);
}

// LOC per extension for the biggest source extensions
const srcExt = ['.py', '.ts', '.tsx', '.js', '.jsx', '.mjs', '.vue', '.rs', '.go', '.md', '.toml', '.json', '.yaml', '.yml'];
const locFilesByExt = new Map(srcExt.map((e) => [e, []]));
for (const f of files) {
  const base = f.split('/').pop();
  const dot = base.lastIndexOf('.');
  const ext = dot > 0 ? base.slice(dot).toLowerCase() : '';
  if (locFilesByExt.has(ext)) locFilesByExt.get(ext).push(f);
}

console.log('TOTAL TRACKED FILES:', files.length);
console.log('\n=== TOP-LEVEL (file count) ===');
for (const [k, v] of [...byTop.entries()].sort((a, b) => b[1] - a[1])) console.log(String(v).padStart(6), k);

console.log('\n=== SECOND LEVEL (>=5 files) ===');
for (const [k, v] of [...byDepth2.entries()].sort((a, b) => b[1] - a[1]).slice(0, 80)) {
  if (v >= 5) console.log(String(v).padStart(6), k);
}

console.log('\n=== EXTENSIONS (count) ===');
for (const [k, v] of [...extCount.entries()].sort((a, b) => b[1] - a[1]).slice(0, 25)) console.log(String(v).padStart(6), k);

console.log('\n=== LOC BY EXTENSION (approx, via git ls-files -s + wc) ===');
for (const e of srcExt) {
  const list = locFilesByExt.get(e) || [];
  if (!list.length) continue;
  let total = 0;
  let max = 0,
    maxFile = '';
  // count lines with node fs to avoid shell deps
  const fs = await import('node:fs');
  for (const f of list) {
    try {
      const buf = fs.readFileSync(path.join(root, f));
      if (buf.includes(0)) continue; // binary
      let n = 1;
      for (let i = 0; i < buf.length; i++) if (buf[i] === 10) n++;
      total += n;
      if (n > max) ((max = n), (maxFile = f));
    } catch {}
  }
  console.log(`${e.padEnd(7)} files=${String(list.length).padStart(5)} loc=${String(total).padStart(8)} largest=${maxFile} (${max})`);
}
