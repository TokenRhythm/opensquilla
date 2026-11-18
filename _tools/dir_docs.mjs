// _tools/dir_docs.mjs — for named dirs, print each top-level .py file with its
// module docstring first line (and that line number). Usage:
//   node _tools/dir_docs.mjs dir1 dir2 ...
import fs from 'node:fs';
import path from 'node:path';

function docWithLine(file) {
  const lines = fs.readFileSync(file, 'utf8').split(/\r?\n/);
  let i = 0;
  while (i < lines.length && lines[i].trim() === '') i++;
  if (i >= lines.length) return '';
  const t = lines[i].trim();
  const m = /^(r?"""|''')/.exec(t);
  if (!m) return '';
  const rest = t.slice(m[1].length);
  if (rest && !rest.endsWith(m[1])) return `${i + 1}: ${rest.trim()}`;
  for (let j = i + 1; j < lines.length; j++) {
    const s = lines[j].trim();
    if (s === '') continue;
    return `${i + 1}: ${s.replace(/("""|''')$/, '')}`;
  }
  return '';
}

for (const dir of process.argv.slice(2)) {
  console.log(`## ${dir}`);
  if (!fs.existsSync(dir)) {
    console.log('  (missing)');
    continue;
  }
  const files = fs
    .readdirSync(dir, { withFileTypes: true })
    .filter((e) => e.isFile() && e.name.endsWith('.py'))
    .map((e) => e.name);
  for (const f of files) {
    const d = docWithLine(path.join(dir, f));
    console.log(`  ${f}\t${d}`);
  }
}
