// _tools/pkg_docs.mjs — print first docstring line for every package under
// src/opensquilla (recursive, packages only = dirs with __init__.py), plus the
// first docstring line of the largest .py file in each package.
import fs from 'node:fs';
import path from 'node:path';

const ROOT = 'src/opensquilla';

function docFirst(file) {
  let src;
  try {
    src = fs.readFileSync(file, 'utf8');
  } catch {
    return '';
  }
  const lines = src.split(/\r?\n/);
  let i = 0;
  while (i < lines.length && lines[i].trim() === '') i++;
  if (i >= lines.length) return '';
  const t = lines[i].trim();
  const m = /^(r?"""|''')/.exec(t);
  if (!m) return '';
  const quote = m[1];
  const rest = t.slice(quote.length);
  if (rest && !rest.endsWith(quote)) return rest.trim();
  for (let j = i + 1; j < lines.length; j++) {
    const s = lines[j].trim();
    if (s === '') continue;
    return s.replace(new RegExp(`${quote}$`), '');
  }
  return '';
}

function walk(dir, rel) {
  const entries = fs.readdirSync(dir, { withFileTypes: true });
  const isPkg = entries.some((e) => e.isFile() && e.name === '__init__.py');
  const subDirs = entries.filter((e) => e.isDirectory() && !e.name.startsWith('__')).map((e) => e.name);
  const pyFiles = entries.filter((e) => e.isFile() && e.name.endsWith('.py') && e.name !== '__init__.py');
  if (isPkg) {
    const d = docFirst(path.join(dir, '__init__.py'));
    console.log(`${rel || '.'}\tINIT\t${d}`);
    if (pyFiles.length) {
      // largest file doc
      let best = null;
      for (const f of pyFiles) {
        const loc = fs.readFileSync(path.join(dir, f.name), 'utf8').split('\n').length;
        if (!best || loc > best.loc) best = { name: f.name, loc };
      }
      const bd = docFirst(path.join(dir, best.name));
      console.log(`${rel || '.'}\tBIG:${best.name}:${best.loc}\t${bd}`);
    }
  }
  for (const s of subDirs) walk(path.join(dir, s), rel ? `${rel}/${s}` : s);
}

walk(ROOT, '');
