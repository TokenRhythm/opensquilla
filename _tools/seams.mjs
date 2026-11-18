// Seam inventory: Protocol / ABC / Port classes + compatibility re-export shells,
// with repo-wide reference counts so dead protocol surfaces can be tagged.
// Read-only: walks src/opensquilla/**/*.py, prints a table. Node 20+, no deps.
import fs from 'node:fs';
import path from 'node:path';

const ROOT = process.argv[2] || 'src/opensquilla';
const files = [];
(function walk(dir) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) {
      if (e.name === '__pycache__' || e.name === 'node_modules') continue;
      walk(p);
    } else if (e.name.endsWith('.py')) files.push(p);
  }
})(ROOT);

const DECL = /^class\s+([A-Za-z_]\w*)\s*\(([^)]*(?:Protocol|ABC|metaclass\s*=\s*abc\.ABCMeta)[^)]*)\)\s*:/;
const seps = [];
const decls = [];
for (const f of files) {
  const text = fs.readFileSync(f, 'utf8');
  const lines = text.split('\n');
  const posix = f.split(path.sep).join('/');
  for (let i = 0; i < lines.length; i++) {
    const m = DECL.exec(lines[i]);
    if (m) {
      const kind = /Protocol/.test(m[2]) ? 'Protocol' : /ABCMeta|ABC/.test(m[2]) ? 'ABC' : '?';
      decls.push({ file: posix, line: i + 1, name: m[1], kind, bases: m[2].trim() });
    }
  }
  const first = lines[0] || '';
  const doc = /^(from|import)\s/.test(first) ? '' : first;
  if (/compat|shim|re-export|reexport|thin wrapper|forward(ing)? (layer|module)/i.test(doc + ' ' + (lines[1] || ''))) {
    seps.push({ file: posix, line: 1, head: (lines[0] || '').slice(0, 110) });
  }
}

// reference counts across the whole tree (import/usage), excluding the decl line itself
const blob = new Map();
for (const f of files) blob.set(f.split(path.sep).join('/'), fs.readFileSync(f, 'utf8'));
const rows = [];
for (const d of decls) {
  let refs = 0;
  const refFiles = new Set();
  const re = new RegExp('\\b' + d.name + '\\b', 'g');
  for (const [f, text] of blob) {
    const ms = text.match(re);
    if (!ms) continue;
    let n = ms.length;
    if (f === d.file) n -= 1; // its own declaration
    if (n > 0) {
      refs += n;
      refFiles.add(f);
    }
  }
  rows.push({ ...d, refs, fanin: refFiles.size });
}
rows.sort((a, b) => a.refs - b.refs || b.fanin - a.fanin);

const byMod = (f) => {
  const rel = f.replace(/^src\/opensquilla\//, '');
  return rel.includes('/') ? rel.split('/').slice(0, 1).join('/') + '/' + rel.split('/')[1] : rel;
};

console.log('# PROTOCOL / ABC DECLARATIONS sorted by refs ASC (dead-ish first)');
console.log('refs\tfanin\tkind\tname\tfile:line\tbases');
for (const r of rows) {
  console.log(`${r.refs}\t${r.fanin}\t${r.kind}\t${r.name}\t${r.file}:${r.line}\t${r.bases.slice(0, 60)}`);
}
console.log('\n# SUMMARY by module');
const agg = new Map();
for (const r of rows) {
  const k = byMod(r.file);
  const a = agg.get(k) || { n: 0, dead: 0 };
  a.n++;
  if (r.refs <= 2) a.dead++;
  agg.set(k, a);
}
for (const [k, a] of [...agg].sort((x, y) => y[1].n - x[1].n)) {
  console.log(`${k}\tdeclarations=${a.n}\trefs<=2=${a.dead}`);
}
console.log('\n# COMPAT / RE-EXPORT SHELL CANDIDATES (docstring first lines)');
for (const s of seps) console.log(`${s.file}:${s.line}\t${s.head}`);
