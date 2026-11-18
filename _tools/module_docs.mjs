// _tools/module_docs.mjs — print first docstring line of every top-level package
// (and depth-2 subpackage) under src/opensquilla, plus every top-level repo dir.
// Usage: node _tools/module_docs.mjs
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
  // find module docstring: first non-blank, non-comment line should be a string literal
  let i = 0;
  while (i < lines.length && lines[i].trim() === '') i++;
  if (i >= lines.length) return '';
  const m = /^([rR]?"""|'''|"""|''')/.exec(lines[i].trim());
  if (!m) return '';
  const quote = m[1].replace(/^r/, '');
  const sameLine = lines[i].trim().slice(m[1].length);
  if (sameLine && !sameLine.endsWith(quote)) return sameLine.trim();
  // multi-line: next non-empty line
  for (let j = i + 1; j < lines.length; j++) {
    const t = lines[j].trim();
    if (t === '') continue;
    return t.replace(new RegExp(quote + '$'), '').trim();
  }
  return '';
}

function emit(dir, depth, lineOffsetHint) {
  const idx = path.join(dir, '__init__.py');
  if (fs.existsSync(idx)) {
    const d = docFirst(idx);
    console.log(`${'  '.repeat(depth)}${path.basename(dir)}\t${path.relative('', idx).replace(/\\/g, '/')}:${lineOffsetHint ?? 1}\t${d}`);
  }
}

function firstLineOfIndex(file) {
  return docFirst(file);
}

const topDirs = fs
  .readdirSync(ROOT, { withFileTypes: true })
  .filter((e) => e.isDirectory() && !e.name.startsWith('__'))
  .map((e) => e.name)
  .sort();

console.log('=== TOP-LEVEL PACKAGES (src/opensquilla) ===');
for (const t of topDirs) {
  const idx = path.join(ROOT, t, '__init__.py');
  const doc = fs.existsSync(idx) ? firstLineOfIndex(idx) : '(no __init__)';
  console.log(`${t}\t${doc}`);
  const subs = fs
    .readdirSync(path.join(ROOT, t), { withFileTypes: true })
    .filter((e) => e.isDirectory() && !e.name.startsWith('__'))
    .map((e) => e.name)
    .sort();
  for (const s of subs) {
    const sidx = path.join(ROOT, t, s, '__init__.py');
    if (fs.existsSync(sidx)) console.log(`  ${t}/${s}\t${firstLineOfIndex(sidx)}`);
  }
}

console.log('\n=== ROOT .py MODULE FILES (docstring first line) ===');
for (const f of fs.readdirSync(ROOT)) {
  if (f.endsWith('.py') && f !== '__init__.py') {
    console.log(`${f}\t${firstLineOfIndex(path.join(ROOT, f))}`);
  }
}

console.log('\n=== TOP-LEVEL REPO DIRS ===');
for (const e of fs.readdirSync('.', { withFileTypes: true })) {
  if (!e.isDirectory()) continue;
  const files = fs.readdirSync(e.name).slice(0, 12).join(', ');
  console.log(`${e.name}\t${files}`);
}
