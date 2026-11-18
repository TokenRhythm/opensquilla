#!/usr/bin/env node
// AUTHORITATIVE citation verifier for analysis/*.md — read-only.
// Every `path.ext:line[-line]` token in the doc is checked for:
//   1. file existence (repo-root relative)
//   2. line number <= actual file line count
//   3. bare/ambiguous name (same basename exists in >1 place, or name has no directory)
// Print only problems.
import fs from 'node:fs';
import path from 'node:path';

const DOC = process.argv[2] || 'analysis/70-cross-module-flows.md';
const ROOTS = ['src', 'opensquilla-webui', 'desktop', 'tests', 'scripts', 'migrations', 'docs', 'packages'];

// index every file under roots by path and basename
const byBase = new Map();
function walk(d) {
  let ents;
  try { ents = fs.readdirSync(d, { withFileTypes: true }); } catch { return; }
  for (const e of ents) {
    const p = path.join(d, e.name);
    if (e.isDirectory()) walk(p);
    else if (/\.(py|ts|tsx|js|mjs|toml|md|yaml|yml|json|rb|sh)$/.test(e.name)) {
      const base = path.basename(p);
      if (!byBase.has(base)) byBase.set(base, []);
      byBase.get(base).push(p.split(path.sep).join('/'));
    }
  }
}
for (const r of ROOTS) walk(r);
for (const f of ['pyproject.toml', 'hatch_build.py', 'compose.yaml', 'Dockerfile', '.gitignore']) {
  if (fs.existsSync(f)) byBase.set(f, [f]);
}

const linesCount = new Map();
function countLines(p) {
  if (linesCount.has(p)) return linesCount.get(p);
  let n = 0;
  try {
    const buf = fs.readFileSync(p);
    n = 1;
    for (const b of buf) if (b === 0x0a) n++;
  } catch { n = -1; }
  linesCount.set(p, n);
  return n;
}

const text = fs.readFileSync(DOC, 'utf8');
const lines = text.split('\n');
// match  some/path.ext:123  or :123-456 ; allow leading ./ or .../ (flagged separately)
const RE = /(?:^|[^A-Za-z0-9_./-])(\.{0,3}\/)?((?:[A-Za-z0-9_.\-\u4e00-\u9fff]+\/)+[A-Za-z0-9_.\-\u4e00-\u9fff]+\.(?:py|ts|tsx|js|mjs|toml|yaml|yml|json|md|rb|sh))(?::(\d+)(?:-(\d+))?)/g;
const RE_BARE = /(?:^|[^A-Za-z0-9_./-])([A-Za-z0-9_\-\u4e00-\u9fff]+\.(?:py|ts|toml|yaml|md)):(\d+)/g;

const problems = [];
const seen = new Set();
for (let i = 0; i < lines.length; i++) {
  const ln = i + 1;
  let m;
  RE.lastIndex = 0;
  while ((m = RE.exec(lines[i]))) {
    const ell = m[1] || '';
    const rel = m[2];
    const a = Number(m[3]), b = m[4] ? Number(m[4]) : a;
    const key = `${ln}|${rel}|${a}`;
    if (seen.has(key)) continue; seen.add(key);
    const full = ell ? null : rel;
    if (ell) { problems.push(`L${ln} ELLIPSIS  ${ell}${rel}`); continue; }
    if (!fs.existsSync(full)) {
      const cand = byBase.get(path.posix.basename(rel)) || [];
      problems.push(`L${ln} MISSING    ${rel}  (candidates: ${cand.slice(0, 3).join(' | ') || 'none'})`);
      continue;
    }
    const n = countLines(full);
    if (n > 0 && (a > n || b > n)) problems.push(`L${ln} OVER RANGE ${rel}:${a}${b !== a ? '-' + b : ''}  (file has ${n} lines)`);
    if (n === 0) problems.push(`L${ln} EMPTY FILE ${rel}`);
  }
  RE_BARE.lastIndex = 0;
  while ((m = RE_BARE.exec(lines[i]))) {
    const base = m[1], a = Number(m[2]);
    const key = `${ln}|bare|${base}|${a}`;
    if (seen.has(key)) continue; seen.add(key);
    const cands = byBase.get(base) || [];
    if (cands.length === 0) problems.push(`L${ln} BARE-NONE   ${base}:${a}`);
    else if (cands.length > 1) problems.push(`L${ln} BARE-AMBIG  ${base}:${a}  (${cands.length} candidates: ${cands.slice(0, 4).join(' | ')})`);
    else {
      const n = countLines(cands[0]);
      if (n > 0 && a > n) problems.push(`L${ln} BARE-RANGE  ${base}:${a} > ${cands[0]} (${n} lines)`);
    }
  }
}
console.log(`doc=${DOC} lines=${lines.length} problems=${problems.length}`);
for (const p of problems) console.log('  ' + p);
