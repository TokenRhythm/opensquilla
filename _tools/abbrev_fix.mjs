#!/usr/bin/env node
// Expand abbreviated relative module paths inside backticks to repo-root-relative paths.
// A path is rewritten ONLY when it does not exist as written and exactly one prefixed
// candidate exists on disk. Ambiguous ones are reported, never guessed.
import fs from 'node:fs';
const p = 'analysis/70-cross-module-flows.md';
let s = fs.readFileSync(p, 'utf8');

const PREFIXES = [
  'src/opensquilla/',
  'src/opensquilla/gateway/',
  'src/opensquilla/engine/',
  'src/opensquilla/skills/',
  'src/opensquilla/tools/',
  'src/opensquilla/sandbox/',
  'src/opensquilla/squilla_router/',
  'src/opensquilla/session/',
  'src/opensquilla/cli/',
];
const ALREADY = /^(src\/|opensquilla-webui\/|desktop\/|tests\/|scripts\/|docs\/|migrations\/|packages\/|Formula\/)/;
const RE = /(^|[^A-Za-z0-9_./-])((?:[A-Za-z0-9_.-]+\/)+[A-Za-z0-9_.-]+\.(?:py|ts|tsx|toml|yaml|md))(:\d+(?:-\d+)?)?/g;
let changed = 0;
const ambiguous = [];
s = s.replace(RE, (whole, pre, rel, suffix) => {
  if (ALREADY.test(rel)) return whole;
  if (fs.existsSync(rel)) return whole;
  const hits = PREFIXES.map((x) => x + rel).filter((x) => fs.existsSync(x));
  if (hits.length === 1) { changed++; return pre + hits[0] + (suffix || ''); }
  if (hits.length > 1) { ambiguous.push(`${rel} -> ${hits.join(' | ')}`); }
  return whole;
});
// the one broken doubled prefix left from an earlier script
const dbl = 'src/opensquilla/squilla_router/self_learning/src/opensquilla/squilla_router/self_learning/capture.py';
if (s.includes(dbl)) { s = s.split(dbl).join('src/opensquilla/squilla_router/self_learning/capture.py'); changed++; }
fs.writeFileSync(p, s);
console.log('expanded', changed, 'ambiguous', ambiguous.length);
for (const a of ambiguous) console.log('  AMB ' + a);
