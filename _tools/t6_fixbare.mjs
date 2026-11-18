import fs from 'node:fs';
const p = 'analysis/50-skills-memory-scheduler-artifacts.md';
let t = fs.readFileSync(p, 'utf8');
const fix = {
  '`config.py:1041': '`gateway/config.py:1041',
  '`config.py:1029': '`gateway/config.py:1029',
  '`config.py:879': '`gateway/config.py:879',
  '`config.py:890': '`gateway/config.py:890',
  '`config.py:940': '`gateway/config.py:940',
  '`config.py:974': '`gateway/config.py:974',
  '`config.py:1034': '`gateway/config.py:1034',
  '`config.py:897': '`gateway/config.py:897',
  '`redaction.py:8': '`memory/redaction.py:8',
  '`test_skills_provenance_contract.py:10': '`tests/test_skills_provenance_contract.py:10',
  '`test_meta_router_accuracy.py:37': '`tests/test_skills/test_meta_router_accuracy.py:37',
};
for (const [a, b] of Object.entries(fix)) t = t.split(a).join(b);
fs.writeFileSync(p, t, 'utf8');
const re = /`([a-z0-9_\-]+\.py):(\d+)/g;
const bad = [...t.matchAll(re)].map((m) => m[0]);
console.log(bad.length ? 'STILL BARE: ' + bad.join(' ') : 'CLEAN');
