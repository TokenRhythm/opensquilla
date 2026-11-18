// _tools/show_readme_hard.mjs — print README's HARD/SOFT lines from the last verify_cites3 report.
import fs from 'node:fs';
const FILE = process.argv[2] || '_tools/vc3-all2.txt';
const out = [];
let on = false;
for (const l of fs.readFileSync(FILE, 'utf8').split(/\r?\n/)) {
  const m = /^analysis\/([0-9A-Za-z._-]+\.md) ::/.exec(l);
  if (m) { on = m[1] === 'README.md'; continue; }
  if (on && /\s(H|S)\s/.test(l)) out.push(l.trim().slice(0, 200));
}
console.log(out.join('\n'));
console.log('count=' + out.length);