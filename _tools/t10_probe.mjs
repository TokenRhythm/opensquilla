// _tools/t10_probe.mjs — t10 target resolution probe (read-only)
import fs from 'node:fs';
import path from 'node:path';

const root = fs.readdirSync('.').filter((n) => fs.statSync(n).isFile()).sort();
console.log('ROOT FILES:', root.join(' '));

for (const f of ['CHANGELOG.md', 'CONTRIBUTORS.md', 'MIGRATION.md', 'docs/MIGRATION.md', 'README.release.md', 'skills-lock.json',
  'src/opensquilla/engine/steps/meta_command_launch.py', 'scripts/install.ps1', 'scripts/install_source.ps1',
  'src/opensquilla/skills/bundled/video-merger/install.sh', 'service-units/README.md']) {
  console.log((fs.existsSync(f) ? 'OK   ' : 'MISS ') + f + (fs.existsSync(f) ? ' (' + fs.readFileSync(f, 'utf8').split(/\r?\n/).length + 'L)' : ''));
}

console.log('--- engine/steps meta*:', fs.readdirSync('src/opensquilla/engine/steps').filter((n) => n.startsWith('meta')).join(' '));

for (const [doc, needles] of [
  ['analysis/80-customization-and-borrowing.md', ['steps/y.py', 'meta_command_launch', 'tool_tiers.py']],
  ['analysis/60-platform-ops.md', ['video-merger', 'install.ps1', 'webui-artifact-manifest']],
]) {
  const lines = fs.readFileSync(doc, 'utf8').split(/\r?\n/);
  for (const n of needles) {
    lines.forEach((l, i) => { if (l.includes(n)) console.log(`${doc}:${i + 1} [${n}] ${l.trim().slice(0, 300)}`); });
  }
}