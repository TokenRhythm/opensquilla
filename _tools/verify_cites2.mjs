#!/usr/bin/env node
// verify_cites2.mjs — t10 authoritative citation verifier (read-only, superset of verify_cites.mjs).
// Adds: (a) suffix resolution for prefix-relative paths (engine/x.py:12 => src/opensquilla/engine/x.py:12)
//       (b) WRONG-PREFIX detection (basename exists but no path ends with the cited dir)
//       (c) prose path mentions WITHOUT a line number
//       (d) line-list forms  :12,34  and  :12-34
// Usage: node _tools\verify_cites2.mjs <doc.md> [more docs...]
// Output: per-doc summary line + problem lines; also writes _tools/vc2-<name>.txt
import fs from 'node:fs';
import path from 'node:path';

const ROOTS = ['src', 'opensquilla-webui', 'desktop', 'tests', 'scripts', 'migrations', 'docs', 'packages', '.github'];
const ROOTFILES = ['pyproject.toml', 'hatch_build.py', 'compose.yaml', 'Dockerfile', '.gitignore', 'README.md', 'uv.lock'];
const EXT = 'py|ts|tsx|js|mjs|cjs|toml|yaml|yml|json|md|rb|sh|ps1|nsi|gradle|bat|txt|html|css|vue';

const byBase = new Map();      // basename -> [paths]
const allPaths = new Set();    // every indexed path
function walk(d) {
  let ents;
  try { ents = fs.readdirSync(d, { withFileTypes: true }); } catch { return; }
  for (const e of ents) {
    if (e.name === 'node_modules' || e.name === '.git' || e.name === 'dist' && d.includes('gateway')) { /* still index dist below */ }
    const p = path.join(d, e.name);
    if (e.isDirectory()) walk(p);
    else if (new RegExp(`\\.(${EXT})$`).test(e.name)) {
      const rel = p.split(path.sep).join('/');
      allPaths.add(rel);
      if (!byBase.has(e.name)) byBase.set(e.name, []);
      byBase.get(e.name).push(rel);
    }
  }
}
for (const r of ROOTS) walk(r);
for (const f of ROOTFILES) if (fs.existsSync(f)) { allPaths.add(f); if (!byBase.has(f)) byBase.set(f, [f]); }

// index the gateway static dist too (built WebUI output may be absent)
try { fs.readdirSync('src/opensquilla/gateway/static/dist', { recursive: true }).forEach((x) => {
  const rel = path.join('src/opensquilla/gateway/static/dist', String(x)).split(path.sep).join('/');
  if (fs.statSync(rel).isFile()) { allPaths.add(rel); const b = path.posix.basename(rel); if (!byBase.has(b)) byBase.set(b, []); byBase.get(b).push(rel); }
}); } catch {}

const counts = new Map();
function countLines(p) {
  if (counts.has(p)) return counts.get(p);
  let n = -1;
  try { const buf = fs.readFileSync(p); n = 1; for (const b of buf) if (b === 0x0a) n++; } catch { n = -1; }
  counts.set(p, n);
  return n;
}
function suffixResolve(rel) {
  const needle = '/' + rel;
  const hits = [...allPaths].filter((p) => p.endsWith(needle));
  return hits;
}

const RE_CITE = new RegExp(`(?:^|[^A-Za-z0-9_./\\\\-])((?:\\.\\.{0,2}/)?(?:[A-Za-z0-9_.\\-\\u4e00-\\u9fff]+/)+[A-Za-z0-9_.\\-\\u4e00-\\u9fff]+\\.(?:${EXT}))(?::(\\d+[\\d,\\- ]*))?`, 'g');
const RE_BARE = new RegExp(`(?:^|[^A-Za-z0-9_./\\\\-])([A-Za-z0-9_.\\-]+\\.(?:${EXT}))(?::(\\d+[\\d,\\- ]*))?`, 'g');

function parseLines(spec) {
  if (!spec) return [];
  const out = [];
  for (const part of spec.split(/[,\s]+/).filter(Boolean)) {
    if (part.includes('-')) { const [a, b] = part.split('-'); out.push(Number(a), Number(b)); }
    else out.push(Number(part));
  }
  return out.filter((n) => Number.isFinite(n));
}

function checkDoc(DOC) {
  const problems = [];
  const stats = { docs: DOC, cites: 0, distinct: new Set(), files: new Set(), suffix: 0, prose: 0 };
  const lines = fs.readFileSync(DOC, 'utf8').split('\n');
  const seen = new Set();
  const handle = (ln, rawRel, lineSpec, bare) => {
    let rel = rawRel.replace(/^\.\.?\//, '');
    const ell = /^(\.{1,3}\/)+/.test(rawRel) || rawRel.startsWith('.../');
    const nums = parseLines(lineSpec);
    stats.cites += 1;
    stats.distinct.add(`${rel}:${lineSpec || '?'}`);
    let target = null;
    if (bare) {
      const cands = byBase.get(rel) || [];
      if (cands.length === 0) { problems.push(`L${ln} BARE-NONE     ${rel}${lineSpec ? ':' + lineSpec : ''}`); return; }
      if (cands.length > 1) {
        // a bare name with a line number is only verifiable if exactly one candidate fits the range
        const fits = nums.length ? cands.filter((c) => { const n = countLines(c); return n > 0 && nums.every((x) => x <= n); }) : cands;
        if (fits.length !== 1) { problems.push(`L${ln} BARE-AMBIG    ${rel}${lineSpec ? ':' + lineSpec : ''}  (${cands.length} cands: ${cands.slice(0, 4).join(' | ')})`); return; }
        target = fits[0];
      } else target = cands[0];
    } else if (ell) {
      problems.push(`L${ln} ELLIPSIS      ${rawRel}`); return;
    } else if (allPaths.has(rel)) target = rel;
    else {
      const hits = suffixResolve(rel);
      if (hits.length === 1) { target = hits[0]; stats.suffix += 1; }
      else if (hits.length > 1) { problems.push(`L${ln} SUFFIX-AMBIG  ${rel}  (${hits.join(' | ')})`); return; }
      else {
        const cands = byBase.get(path.posix.basename(rel)) || [];
        if (cands.length) problems.push(`L${ln} WRONG-PREFIX  ${rel}  (basename lives at: ${cands.slice(0, 3).join(' | ')})`);
        else problems.push(`L${ln} NO-SUCH-FILE  ${rel}  (basename not found anywhere)`);
        return;
      }
    }
    stats.files.add(target);
    const n = countLines(target);
    if (n === 0) problems.push(`L${ln} EMPTY-FILE    ${target}`);
    else if (n > 0 && nums.some((x) => x > n)) problems.push(`L${ln} OVER-RANGE    ${target}:${lineSpec}  (file has ${n} lines)`);
  };

  for (let i = 0; i < lines.length; i++) {
    const ln = i + 1;
    const consumed = [];
    let m;
    RE_CITE.lastIndex = 0;
    while ((m = RE_CITE.exec(lines[i]))) {
      const key = `${ln}|${m[1]}|${m[2] || ''}`;
      if (seen.has(key)) continue; seen.add(key);
      consumed.push([m.index, m[0].length]);
      handle(ln, m[1], m[2], false);
    }
    RE_BARE.lastIndex = 0;
    while ((m = RE_BARE.exec(lines[i]))) {
      if (consumed.some(([s, l]) => m.index >= s && m.index < s + l)) continue; // part of a path cite
      const key = `${ln}|b|${m[1]}|${m[2] || ''}`;
      if (seen.has(key)) continue; seen.add(key);
      if (!m[2] && (byBase.get(m[1]) || []).length > 1) {
        const cands = byBase.get(m[1]);
        problems.push(`L${ln} PROSE-AMBIG   ${m[1]}  (${cands.length} cands: ${cands.slice(0, 4).join(' | ')})`);
        stats.prose += 1; continue;
      }
      if (!m[2] && (byBase.get(m[1]) || []).length === 1) { stats.prose += 1; continue; }  // prose mention, unique -> ok
      handle(ln, m[1], m[2], true);
    }
  }
  const head = `${stats.docs} :: cites=${stats.cites} distinct=${stats.distinct.size} files=${stats.files.size} suffix-form=${stats.suffix} prose-only-mentions=${stats.prose} docLines=${lines.length} problems=${problems.length}`;
  return { head, problems };
}

const docs = process.argv.slice(2);
if (docs.length === 0) docs.push('analysis/70-cross-module-flows.md');
let totalProblems = 0;
const out = [];
for (const d of docs) {
  const { head, problems } = checkDoc(d);
  totalProblems += problems.length;
  out.push(head);
  out.push(...problems.map((p) => '   ' + p));
}
out.push(`TOTAL problems=${totalProblems}`);
fs.writeFileSync('_tools/vc2-all.txt', out.join('\n'));
console.log(out.filter((l) => l.includes('::') || l.startsWith('TOTAL')).join('\n'));
