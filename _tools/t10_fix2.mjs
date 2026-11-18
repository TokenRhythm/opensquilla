// _tools/t10_fix2.mjs — second pass: qualify the four suffix-ambiguous cites + fix one typo.
// Usage: node _tools\t10_fix2.mjs [--apply]
import fs from 'node:fs';
const APPLY = process.argv.includes('--apply');
const RULES = {
  'analysis/10-engine-session-context.md': [
    ['`turn_runner/__init__.py', '`src/opensquilla/engine/turn_runner/__init__.py'],
  ],
  'analysis/30-tools-sandbox-safety.md': [
    ['`backend/__init__.py', '`src/opensquilla/sandbox/backend/__init__.py'],
  ],
  'analysis/60-platform-ops.md': [
    ['`plugins/__init__.py', '`src/opensquilla/plugins/__init__.py'],
    ['runtime_pack-catalog.json', 'runtime-pack-catalog.json'],
  ],
};
let total = 0;
for (const [doc, rules] of Object.entries(RULES)) {
  let text = fs.readFileSync(doc, 'utf8');
  for (const [from, to] of rules) {
    let n = 0;
    while (text.includes(from)) {
      // do not re-prefix an already-qualified occurrence
      const at = text.indexOf(from);
      const before = text.slice(Math.max(0, at - 40), at);
      if (to.includes('/') && before.endsWith('src/opensquilla/')) { break; }
      text = text.slice(0, at) + to + text.slice(at + from.length);
      n += 1;
      if (n > 50) break;
    }
    if (n) { console.log(`${doc}: ${n}x ${from} -> ${to}`); total += n; }
  }
  if (APPLY) fs.writeFileSync(doc, text);
}
console.log(`TOTAL=${total} applied=${APPLY}`);