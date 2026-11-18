// List unresolved/bare citations still present in the doc (those the qualifier could not map).
import fs from 'node:fs';
import path from 'node:path';
const ROOT = process.cwd();
const DOC = path.join(ROOT, 'analysis', '50-skills-memory-scheduler-artifacts.md');
const lines = fs.readFileSync(DOC, 'utf8').split('\n');
const RE = /`([a-z0-9_\-]+\.(?:py|toml))(?::(\d+))?/g;
const seen = new Map();
lines.forEach((l, i) => {
  let m; RE.lastIndex = 0;
  while ((m = RE.exec(l)) !== null) {
    if (m[1] === 'pyproject.toml') continue;
    const k = m[1] + (m[2] ? ':' + m[2] : '');
    if (!seen.has(k)) seen.set(k, []);
    seen.get(k).push(i + 1);
  }
});
for (const [k, v] of [...seen.entries()].sort()) console.log(`${k}\tL${v.join(',')}`);
