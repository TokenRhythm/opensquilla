// _tools/top_files_docs.mjs — for each top-level module under src/opensquilla,
// list the N largest .py files (path, LOC) with their module-docstring first line.
// Usage: node _tools/top_files_docs.mjs [N]
import fs from 'node:fs';
import path from 'node:path';

const N = Number(process.argv[2] ?? 5);
const ROOT = 'src/opensquilla';

function docFirst(lines) {
  let i = 0;
  while (i < lines.length && lines[i].trim() === '') i++;
  if (i >= lines.length) return '';
  const t = lines[i].trim();
  const m = /^(r?"""|''')/.exec(t);
  if (!m) return '';
  const rest = t.slice(m[1].length);
  if (rest && !rest.endsWith(m[1])) return rest.trim();
  for (let j = i + 1; j < lines.length; j++) {
    const s = lines[j].trim();
    if (s === '') continue;
    return s.replace(/("""|''')$/, '');
  }
  return '';
}

function walk(dir, out) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const f = path.join(dir, e.name);
    if (e.isDirectory()) walk(f, out);
    else if (e.name.endsWith('.py')) out.push(f);
  }
  return out;
}

const mods = fs
  .readdirSync(ROOT, { withFileTypes: true })
  .filter((e) => e.isDirectory() && !e.name.startsWith('__'))
  .map((e) => e.name);

for (const m of mods) {
  const files = walk(path.join(ROOT, m), []);
  const rows = files
    .map((f) => {
      const src = fs.readFileSync(f, 'utf8').split(/\r?\n/);
      return { f: f.replace(/\\/g, '/'), loc: src.length, doc: docFirst(src) };
    })
    .sort((a, b) => b.loc - a.loc)
    .slice(0, N);
  console.log(`## ${m}`);
  for (const r of rows) console.log(`  ${r.f}\t${r.loc}\t${r.doc}`);
}
