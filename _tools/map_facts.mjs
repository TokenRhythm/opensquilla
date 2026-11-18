// _tools/map_facts.mjs — per-package facts for analysis/00-repo-map.md
// Writes _tools/map_facts.txt: one line per top-level package under src/opensquilla
//   name	files=N	loc=N	BIG=<largest .py relative path>:<lines>	BACKING=<2nd largest>:<lines>	INITDOC=<rel path>:<line>	<docstring first line>
// then a section of repo-wide directory counts.
import fs from 'node:fs';
import path from 'node:path';

const R = 'src/opensquilla';
const out = [];

function loc(f) {
  return fs.readFileSync(f, 'utf8').split(/\r?\n/).length;
}

function docOf(rel) {
  const abs = path.join(R, rel);
  const lines = fs.readFileSync(abs, 'utf8').split(/\r?\n/);
  const OPEN = /^(?:[rbufRBUF]{0,3})("""|''')/;
  for (let i = 0; i < lines.length; i++) {
    const t = lines[i].trim();
    if (!t) continue;
    const m = OPEN.exec(t);
    if (!m) return `${R}/${rel}:${i + 1}\t[nodoc] ${t.slice(0, 70)}`;
    const q = m[1];
    let rest = t.slice(q.length);
    if (rest.trim()) {
      rest = rest.replace(/("""|''').*$/, '').trim();
      return `${R}/${rel}:${i + 1}\t${rest.slice(0, 130)}`;
    }
    for (let j = i + 1; j < lines.length; j++) {
      const s = lines[j].trim();
      if (s) return `${R}/${rel}:${i + 1}\t${s.replace(/("""|''').*$/, '').trim().slice(0, 130)}`;
    }
    return `${R}/${rel}:${i + 1}\t[empty docstring]`;
  }
  return `${R}/${rel}:?\t[empty file]`;
}

function walkPy(dir, rel, acc) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const abs = path.join(dir, e.name);
    const r = rel ? `${rel}/${e.name}` : e.name;
    if (e.isDirectory()) walkPy(abs, r, acc);
    else if (e.name.endsWith('.py')) acc.push({ f: r, l: loc(abs) });
  }
  return acc;
}

const dirs = fs
  .readdirSync(R, { withFileTypes: true })
  .filter((e) => e.isDirectory() && !e.name.startsWith('__'))
  .map((e) => e.name);

for (const d of dirs) {
  const files = walkPy(path.join(R, d), '', []);
  const total = files.reduce((a, b) => a + b.l, 0);
  files.sort((a, b) => b.l - a.l);
  const big = files[0] || { f: '-', l: 0 };
  const second = files[1] || { f: '-', l: 0 };
  const initRel = `${d}/__init__.py`;
  const init = fs.existsSync(path.join(R, initRel)) ? docOf(initRel) : '[no __init__.py]';
  out.push(
    `${d}\tfiles=${files.length}\tloc=${total}\tBIG=${big.f}:${big.l}\tBACKING=${second.f}:${second.l}\tINITDOC=${init}`,
  );
}

// repo-wide counts (text files only; skips node_modules/.git/dist)
function countDir(dir, exts) {
  let n = 0;
  let l = 0;
  const skip = new Set(['node_modules', '.git', 'dist', '__pycache__', '.venv']);
  (function w(x) {
    if (!fs.existsSync(x)) return;
    for (const e of fs.readdirSync(x, { withFileTypes: true })) {
      if (skip.has(e.name)) continue;
      const abs = path.join(x, e.name);
      if (e.isDirectory()) w(abs);
      else if (exts.some((g) => e.name.endsWith(g))) {
        n++;
        l += fs.readFileSync(abs, 'utf8').split(/\r?\n/).length;
      }
    }
  })(dir);
  return `files=${n} loc=${l}`;
}

out.push('--- NON-PYTHON SURFACE ---');
for (const [d, exts] of [
  ['opensquilla-webui/src', ['.ts', '.vue', '.tsx', '.js', '.css']],
  ['desktop/electron/src', ['.ts']],
  ['tests', ['.py']],
  ['migrations', ['.py']],
  ['docs', ['.md']],
  ['scripts', ['.py', '.mjs', '.sh', '.ps1']],
  ['src/opensquilla/gateway/static', ['.html', '.js', '.css']],
  ['packages', ['.py', '.toml', '.ts']],
]) {
  out.push(`${d}\t${countDir(d, exts)}`);
}

fs.writeFileSync('_tools/map_facts.txt', out.join('\n') + '\n');
console.log('wrote _tools/map_facts.txt lines=' + out.length);
