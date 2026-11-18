// Verify every `path:line` citation in the t6 deliverable resolves to a real file/line.
// Resolution: index the whole repo by basename; for a citation, pick the candidate that
// (a) matches the cited directory suffix when given, else (b) whose length covers the line.
// Usage: node _tools/t6_verify_cites2.mjs
import fs from 'node:fs';
import path from 'node:path';

const ROOT = process.cwd();
const DOC = path.join(ROOT, 'analysis', '50-skills-memory-scheduler-artifacts.md');
const OUT = path.join(ROOT, '_tools', 't6_cites_report2.txt');
const SCAN_DIRS = ['src', 'tests', 'docs', 'scripts'];

const index = new Map();
function walk(dir) {
  let entries;
  try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return; }
  for (const e of entries) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) { if (e.name !== '__pycache__' && e.name !== 'node_modules') walk(p); }
    else if (/\.(py|toml|md)$/.test(e.name)) {
      if (!index.has(e.name)) index.set(e.name, []);
      index.get(e.name).push(p);
    }
  }
}
for (const d of SCAN_DIRS) walk(path.join(ROOT, d));

const lineCache = new Map();
function linesOf(abs) {
  if (!lineCache.has(abs)) lineCache.set(abs, fs.readFileSync(abs, 'utf8').split(/\r?\n/));
  return lineCache.get(abs);
}

const text = fs.readFileSync(DOC, 'utf8');
const lines = text.split('\n');
const RE = /([A-Za-z0-9_\-./]+\.(?:py|toml|md))(?::(\d+)(?:-(\d+))?)/g;

const results = [];
let ok = 0, missingFile = 0, unresolvable = 0, ambiguous = 0;
for (let i = 0; i < lines.length; i++) {
  let m;
  RE.lastIndex = 0;
  while ((m = RE.exec(lines[i])) !== null) {
    const [, rel, aStr, bStr] = m;
    const base = path.basename(rel);
    const a = Number(aStr);
    const b = bStr ? Number(bStr) : a;
    let cands = index.get(base) || [];
    if (!cands.length) {
      const asGiven = path.join(ROOT, rel);
      cands = fs.existsSync(asGiven) ? [asGiven] : [];
    }
    if (!cands.length) { missingFile++; results.push(`MISSING-FILE  doc:L${i + 1}  ${rel}:${a}`); continue; }
    if (rel.includes('/')) {
      const suffix = rel.split('/').slice(-2).join(path.sep);
      const narrowed = cands.filter((c) => c.endsWith(suffix));
      if (narrowed.length) cands = narrowed;
    }
    const fits = cands.filter((c) => linesOf(c).length >= b);
    if (!fits.length) {
      unresolvable++;
      results.push(`UNRESOLVABLE  doc:L${i + 1}  ${rel}:${a}-${b}  candidates=${cands.map((c) => path.relative(ROOT, c) + '(' + linesOf(c).length + ')').join(', ')}`);
      continue;
    }
    if (fits.length > 1) ambiguous++;
    const abs = fits[0];
    ok++;
    const L = linesOf(abs);
    const snippet = L.slice(a - 1, b).join(' / ').replace(/\s+/g, ' ').slice(0, 130);
    results.push(`ok${fits.length > 1 ? '[amb' + fits.length + ']' : ''}  doc:L${i + 1}  ${path.relative(ROOT, abs)}:${a}${bStr ? '-' + b : ''}  ⇒  ${snippet}`);
  }
}

fs.writeFileSync(OUT, [
  `resolved=${ok} missing_file=${missingFile} unresolvable=${unresolvable} multi_candidate=${ambiguous}`,
  ``,
  ...results,
].join('\n'), 'utf8');
console.log(`resolved=${ok} missing=${missingFile} unresolvable=${unresolvable} multi=${ambiguous}`);
