import fs from 'node:fs';
import path from 'node:path';

const ROOT = process.cwd();
const DOC = path.join(ROOT, 'analysis', '50-skills-memory-scheduler-artifacts.md');
const lines = fs.readFileSync(DOC, 'utf8').split(/\r?\n/);

const fileCache = new Map();
function readLines(p) {
  if (fileCache.has(p)) return fileCache.get(p);
  let abs = null;
  const cands = [
    path.resolve(ROOT, p),
    path.resolve(ROOT, 'src/opensquilla', p),
    path.resolve(ROOT, 'src', p),
  ];
  for (const c of cands) {
    if (fs.existsSync(c) && fs.statSync(c).isFile()) { abs = c; break; }
  }
  if (!abs) { fileCache.set(p, null); return null; }
  const l = fs.readFileSync(abs, 'utf8').split(/\r?\n/);
  fileCache.set(p, { abs, l });
  return fileCache.get(p);
}

// token forms: `path/to/file.py:123`, `path/to/file.py:123-456`, `:123`, `:123-456`
const RE = /`((?:[A-Za-z0-9_./-]+\.(?:py|toml|md|json|txt|yaml|yml))?:(?:\d+)(?:-(?:\d+))?)`/g;

let lastPath = null;
const problems = [];
const checked = [];
for (let i = 0; i < lines.length; i++) {
  const ln = lines[i];
  // remember explicit paths (even without line numbers) for bare `:NNN` refs
  const pathM = [...ln.matchAll(/`([A-Za-z0-9_./-]+\.(?:py|toml|md|json|txt|yaml|yml))(?::\d+(?:-\d+)?)?`/g)];
  if (pathM.length) lastPath = pathM[pathM.length - 1][1];
  for (const m of ln.matchAll(RE)) {
    const tok = m[1];
    const idx = tok.lastIndexOf(':');
    const p = tok.slice(0, idx) || lastPath;
    const range = tok.slice(idx + 1);
    if (!p) { problems.push({ docLine: i + 1, tok, why: 'no path in scope' }); continue; }
    if (range.includes('-')) {
      const [a, b] = range.split('-').map(Number);
      checked.push({ docLine: i + 1, p, a, b });
    } else {
      const a = Number(range);
      checked.push({ docLine: i + 1, p, a, b: a });
    }
  }
}

const seen = new Set();
let missingFiles = 0, outOfRange = 0, okCount = 0;
const missingSet = new Set();
for (const c of checked) {
  const k = `${c.p}|${c.a}|${c.b}`;
  if (seen.has(k)) continue;
  seen.add(k);
  const f = readLines(c.p);
  if (!f) { missingFiles++; missingSet.add(c.p); continue; }
  if (c.b > f.l.length) {
    outOfRange++;
    problems.push({ docLine: c.docLine, tok: `${c.p}:${c.a}-${c.b}`, why: `file has ${f.l.length} lines` });
    continue;
  }
  okCount++;
}
console.log(JSON.stringify({ checked: seen.size, ok: okCount, missingFiles, missingList: [...missingSet], outOfRange }, null, 1));
if (problems.length) {
  fs.writeFileSync(path.join(ROOT, '_tools', 't6_cite_problems.txt'),
    problems.map((p) => `doc:L${p.docLine} ${p.tok} :: ${p.why}`).join('\n'), 'utf8');
  console.log('problems -> _tools/t6_cite_problems.txt', problems.length);
}
