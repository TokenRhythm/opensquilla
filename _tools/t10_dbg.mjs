// _tools/t10_dbg.mjs — why does a bare `pyproject.toml:NNN` resolve to the tui-host copy?
import fs from 'node:fs';
import path from 'node:path';
const ROOTS = ['src', 'opensquilla-webui', 'desktop', 'tests', 'scripts', 'migrations', 'docs', 'packages', '.github', '_tools', 'Formula', 'analysis', 'service-units'];
const EXT = 'tsx|jsx|mjs|cjs|json|jsonl|plist|service|gradle|nsi|toml|yaml|yml|html|ps1|bat|txt|css|vue|py|ts|js|md|rb|sh';
const byBase = new Map();
function walk(d) {
  let ents; try { ents = fs.readdirSync(d, { withFileTypes: true }); } catch { return; }
  for (const e of ents) {
    if (e.name === '.git' || e.name === 'node_modules' || e.name === '__pycache__') continue;
    const p = path.join(d, e.name);
    if (e.isDirectory()) walk(p);
    else if (new RegExp(`\\.(${EXT})$`).test(e.name)) {
      const rel = p.split(path.sep).join('/');
      if (!byBase.has(e.name)) byBase.set(e.name, []);
      byBase.get(e.name).push(rel);
    }
  }
}
for (const r of ROOTS) walk(r);
if (fs.existsSync('pyproject.toml')) byBase.get('pyproject.toml')?.push('pyproject.toml') ?? byBase.set('pyproject.toml', ['pyproject.toml']);
console.log('candidates:', byBase.get('pyproject.toml'));
for (const c of byBase.get('pyproject.toml') || []) {
  const buf = fs.readFileSync(c);
  let n = 1; for (const b of buf) if (b === 0x0a) n++;
  console.log(c, 'lines=', n, 'bytes=', buf.length);
}
console.log('--- doc line 00-repo-map.md:22');
console.log(fs.readFileSync('analysis/00-repo-map.md', 'utf8').split(/\r?\n/)[21]);