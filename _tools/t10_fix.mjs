// _tools/t10_fix.mjs — apply t10 in-place citation corrections across analysis/*.md
// Usage: node _tools\t10_fix.mjs [--apply]
import fs from 'node:fs';

const APPLY = process.argv.includes('--apply');
const DOCS = ['analysis/00-repo-map.md', 'analysis/10-engine-session-context.md', 'analysis/20-router-provider-cost.md',
  'analysis/30-tools-sandbox-safety.md', 'analysis/40-gateway-and-surfaces.md', 'analysis/50-skills-memory-scheduler-artifacts.md',
  'analysis/60-platform-ops.md', 'analysis/70-cross-module-flows.md', 'analysis/80-customization-and-borrowing.md'];

// ordered: earlier rules must not create text that a later rule rewrites
const RULES = [
  ['packages/opensquilla-tui-host/pyproject.toml:', 'pyproject.toml:'],
  ['src/opensquilla/sandbox/tool_tiers.py', 'src/opensquilla/safety/tool_tiers.py'],
  ['`sandbox/tool_tiers.py`', '`src/opensquilla/safety/tool_tiers.py`'],
  ['src/opensquilla/session/session_lock.py', 'src/opensquilla/engine/session_lock.py'],
  ['`provider/presets/preset_registry.py', '`src/opensquilla/provider/preset_registry.py'],
  ['`provider/pricing.py', '`src/opensquilla/engine/pricing.py'],
  ['`provider/registry.py', '`src/opensquilla/provider/registry.py'],
  ['`session/usage_ledger.py', '`src/opensquilla/session/usage_ledger.py'],
  ['tests/test_dispatch_properties.py', 'tests/test_tools/test_dispatch_properties.py'],
  ['src/opensquilla/engine/steps/meta_command_launch.py', 'src/opensquilla/engine/steps/meta_command.py'],
  ['`scripts/install.ps1`', '`install.ps1`'],
  ['src/opensquilla/skills/bundled/video-merger/install.sh:137', 'install.sh:137'],
  ['`dist/webui-artifact-manifest.json`', '`src/opensquilla/gateway/static/dist/webui-artifact-manifest.json`（构建产物，本 commit 未生成）'],
];

let grand = 0;
for (const doc of DOCS) {
  if (!fs.existsSync(doc)) continue;
  let text = fs.readFileSync(doc, 'utf8');
  const hits = [];
  for (const [from, to] of RULES) {
    let n = 0;
    while (text.includes(from)) {
      const idx = text.indexOf(from);
      // avoid rewriting an already-correct target that ends with the same suffix
      text = text.slice(0, idx) + to + text.slice(idx + from.length);
      n += 1;
      if (n > 500) break;
    }
    if (n) hits.push(`${n}x  ${from}  ->  ${to}`);
  }
  const total = hits.length;
  grand += hits.reduce((a, h) => a + parseInt(h, 10), 0);
  console.log(`${doc}: ${total ? total + ' rule(s)' : 'no change'}`);
  hits.forEach((h) => console.log('   ' + h));
  if (APPLY && total) fs.writeFileSync(doc, text);
}
console.log(`TOTAL replacements=${grand}  applied=${APPLY}`);