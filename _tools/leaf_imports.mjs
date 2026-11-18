// leaf_imports.mjs — count incoming imports per fully-qualified submodule (depth 2 and 3),
// i.e. which FILES are the global coupling hubs. Read-only scan of src/opensquilla.
// Usage: node _tools\leaf_imports.mjs > _tools\leaf_imports.txt 2>&1
import fs from 'node:fs';
import path from 'node:path';

const ROOT = 'src/opensquilla';
const files = [];
(function walk(d) {
  for (const e of fs.readdirSync(d, { withFileTypes: true })) {
    const p = path.join(d, e.name);
    if (e.isDirectory()) walk(p);
    else if (e.name.endsWith('.py')) files.push(p.replace(/\\/g, '/'));
  }
})(ROOT);

// module name of a file: opensquilla.a.b  (package __init__ -> opensquilla.a)
function modName(f) {
  let rel = f.replace(/^src\//, '').replace(/\.py$/, '');
  if (rel.endsWith('/__init__')) rel = rel.replace(/\/__init__$/, '');
  return rel.split('/').join('.'); // rel already starts with "opensquilla"
}
const selfMod = new Map(files.map((f) => [f, modName(f)]));

// build a set of real modules so we can map `from opensquilla.a.b import C` to module a.b
// (C may be a symbol; if a.b is not a module, fall back to a)
const modules = new Set(selfMod.values());

const incoming = new Map(); // target module -> {count, fromModules:Set}
function addHit(target, srcMod) {
  if (!target.startsWith('opensquilla.')) return;
  if (!modules.has(target)) {
    const parts = target.split('.');
    let fallback = parts.slice(0, -1).join('.');
    while (fallback && !modules.has(fallback)) fallback = fallback.split('.').slice(0, -1).join('.');
    if (!fallback) return;
    target = fallback;
  }
  if (target === srcMod) return; // intra-file/package self import
  let e = incoming.get(target);
  if (!e) incoming.set(target, (e = { count: 0, from: new Set() }));
  e.count += 1;
  e.from.add(srcMod);
}

const RE_ABS = /^\s*(?:from|import)\s+(opensquilla(?:\.[A-Za-z0-9_]+)*)/;
const RE_REL = /^\s*from\s+(\.+)([A-Za-z0-9_.]*)\s+import\b/;

for (const f of files) {
  const srcMod = selfMod.get(f);
  const srcPkgParts = srcMod.split('.');
  const lines = fs.readFileSync(f, 'utf8').split(/\r?\n/);
  for (const line of lines) {
    let m = RE_ABS.exec(line);
    if (m) {
      addHit(m[1], srcMod);
      // also credit the depth-2 hub (opensquilla.a.b) for `from opensquilla.a.b.c import x`
      continue;
    }
    m = RE_REL.exec(line);
    if (m) {
      const dots = m[1].length;
      const tail = m[2];
      // dots==1 -> current package; dots==2 -> parent package ...
      let base = srcPkgParts.slice(0, srcPkgParts.length - dots);
      let target = [...base, ...(tail ? tail.split('.') : [])].join('.');
      addHit(target, srcMod);
    }
  }
}

const rows = [...incoming.entries()]
  .map(([mod, e]) => ({ mod, count: e.count, fanin: e.from.size, from: [...e.from] }))
  .sort((a, b) => b.count - a.count);

console.log('LEAF MODULE INCOMING-IMPORT HUBS (count = number of import statements targeting it; fanin = distinct importing modules)');
for (const r of rows.slice(0, 60)) {
  const top = [...r.from]
    .map((x) => x.replace('opensquilla.', '').split('.')[0])
    .reduce((acc, x) => ((acc[x] = (acc[x] || 0) + 1), acc), {});
  const byTop = Object.entries(top).sort((a, b) => b[1] - a[1]).slice(0, 8).map(([k, v]) => `${k}:${v}`).join(' ');
  console.log(`${String(r.count).padStart(5)}  fanin=${String(r.fanin).padStart(4)}  ${r.mod}   [${byTop}]`);
}
