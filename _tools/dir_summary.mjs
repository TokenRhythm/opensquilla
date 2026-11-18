// Deeper orientation: per-directory file count + LOC for a given root, 3 levels.
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const root = process.cwd();
const targets = process.argv.slice(2);
const files = execFileSync('git', ['ls-files'], { cwd: root, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 }).split('\n').filter(Boolean);

function locOf(rel) {
  try {
    const buf = fs.readFileSync(path.join(root, rel));
    if (buf.includes(0)) return 0;
    let n = 1;
    for (let i = 0; i < buf.length; i++) if (buf[i] === 10) n++;
    return n;
  } catch {
    return 0;
  }
}

for (const t of targets) {
  console.log(`\n########## ${t} ##########`);
  const agg = new Map(); // dir at depth<=3 under target
  for (const f of files) {
    if (!f.startsWith(t + '/')) continue;
    const rel = f.slice(t.length + 1);
    const parts = rel.split('/');
    let key;
    if (parts.length <= 1) key = '.';
    else if (parts.length === 2) key = parts[0];
    else key = parts.slice(0, 3).join('/');
    const e = key.split('/').length;
    // collapse deeper than 3 into the 3rd level
    const k = parts.length > 3 ? parts.slice(0, 3).join('/') : key;
    const cur = agg.get(k) || { files: 0, loc: 0 };
    cur.files++;
    cur.loc += locOf(f);
    agg.set(k, cur);
  }
  for (const [k, v] of [...agg.entries()].sort((a, b) => b[1].loc - a[1].loc).slice(0, 60)) {
    console.log(`${String(v.files).padStart(5)} files ${String(v.loc).padStart(8)} loc  ${k}`);
  }
}
