#!/usr/bin/env node
// verify_cites3.mjs — t10 authoritative citation verifier (read-only).
// Fixes over verify_cites2.mjs:
//   (a) extension alternation is longest-first (so `x.json:13` is not read as `x.js`)
//   (b) indexes _tools/, Formula/, analysis/ and more repo-root files
//   (c) separates HARD problems (unverifiable) from SOFT warnings (ambiguous prose mentions)
//   (d) reports per-doc: cites / distinct / files / hard / soft
// Usage: node _tools\verify_cites3.mjs analysis/00-repo-map.md [more docs...]
// Writes the full report to _tools/vc3-report.txt and prints the summary lines.
import fs from 'node:fs';
import path from 'node:path';

const ROOTS = ['src', 'opensquilla-webui', 'desktop', 'tests', 'scripts', 'migrations', 'docs', 'packages', '.github', '_tools', 'Formula', 'analysis', 'service-units'];
const ROOTFILES = ['pyproject.toml', 'hatch_build.py', 'compose.yaml', 'Dockerfile', '.gitignore', 'README.md', 'uv.lock',
  'opensquilla.toml.example', '.env.example', 'install.sh', 'AGENTS.md', 'LICENSE'];
const EXT = 'tsx|jsx|mjs|cjs|json|jsonl|plist|service|gradle|nsi|toml|yaml|yml|html|ps1|bat|txt|css|vue|py|ts|js|md|rb|sh';

const byBase = new Map();
const allPaths = new Set();
function walk(d) {
  let ents;
  try { ents = fs.readdirSync(d, { withFileTypes: true }); } catch { return; }
  for (const e of ents) {
    if (e.name === '.git' || e.name === 'node_modules' || e.name === '__pycache__') continue;
    const p = path.join(d, e.name);
    if (e.isDirectory()) walk(p);
    else if (new RegExp(`\\.(${EXT})$`).test(e.name)) {
      const rel = p.split(path.sep).join('/');
      allPaths.add(rel);
      if (!byBase.has(e.name)) byBase.set(e.name, []);
      byBase.get(e.name).push(rel);
    }
  }
}
for (const r of ROOTS) walk(r);
// BUGFIX (t10): a root-level file whose basename also exists deeper (e.g. pyproject.toml vs
// packages/opensquilla-tui-host/pyproject.toml) must still be registered as a candidate, and as
// the FIRST candidate, so line-fit resolution prefers the root-most path.
const rootFiles = fs.readdirSync('.').filter((n) => { try { return fs.statSync(n).isFile(); } catch { return false; } });
for (const f of [...ROOTFILES, ...rootFiles]) {
  if (!fs.existsSync(f)) continue;
  allPaths.add(f);
  const list = byBase.get(f) || [];
  if (!list.includes(f)) list.unshift(f);
  byBase.set(f, list);
}

const counts = new Map();
function countLines(p) {
  if (counts.has(p)) return counts.get(p);
  let n = -1;
  try {
    const buf = fs.readFileSync(p);
    n = 1;
    for (const b of buf) if (b === 0x0a) n++;
  } catch { n = -1; }
  counts.set(p, n);
  return n;
}
function suffixResolve(rel) {
  const needle = '/' + rel;
  return [...allPaths].filter((p) => p.endsWith(needle));
}

const RE_CITE = new RegExp(`(?:^|[^A-Za-z0-9_./\\\\-])((?:\\.\\.{0,2}/)?(?:[A-Za-z0-9_.\\-\\u4e00-\\u9fff]+/)+[A-Za-z0-9_.\\-\\u4e00-\\u9fff]+\\.(?:${EXT}))(?::(\\d+[\\d,\\- ]*))?`, 'g');
const RE_BARE = new RegExp(`(?:^|[^A-Za-z0-9_./\\\\-])([A-Za-z0-9_.\\-]+\\.(?:${EXT}))(?::(\\d+[\\d,\\- ]*))?`, 'g');

function parseLines(spec) {
  if (!spec) return [];
  const out = [];
  for (const part of spec.split(/[,\s]+/).filter(Boolean)) {
    if (part.includes('-')) { const [a, b] = part.split('-'); out.push(Number(a), Number(b)); }
    else out.push(Number(part));
  }
  return out.filter((n) => Number.isFinite(n));
}

// Paths that are NOT repository files on purpose: runtime state under <state>/<logs>, date or
// agent placeholders, prose slash-enumerations, wheel-internal paths, and the two documented
// dangling references (service-units/README.md, runtime_packs/sources.py). They are reported as
// EXEMPT so the summary can state「硬问题 0 / 豁免 N」instead of silently dropping them.
const EXEMPT = [
  /YYYY/,
  /<[a-z_]+>/,
  /^(Node\.js|asyncio\.sh|owner\.sh|_stage\.py|_repro\.py|qualify_cites\.mjs|steps\/y\.py)$/,
  /^(decisions|safety|turn-calls|turn_calls|traces|npm-debug)-/,
  /^-/,
  /^\./,
  /^(manifest|toolchains|stable|update_check|update_check_rc|auth|openclaw|clawdbot|moltbot|logging-config|layout-receipt|report|summary|desktop-credential|profile-replace|desktop-recovery-v1|desktop-migration-pending|migration-pending|skills-lock|webui-artifact-manifest|router_calibration|report-outside-system-temp|MIGRATION|CHANGELOG|CONTRIBUTORS)\.(json|md)$/,
  /(^|\/)(logs|state|media)\//,
  /^service-units\/README\.md$/,
  /^opensquilla\/runtime_packs\/runtime-pack-catalog\.json$/,
  /^src\/opensquilla\/gateway\/static\/dist\//,
  /^bundled\/SKILL\.md$/,
  /^(catalog|models|resolver)\/[A-Za-z_]+\.py$/,
  /^[A-Z]+(\/[A-Z]+)+\.md$/,
  /^desktop-layout-v2\//,
  /^\.opensquilla-layout-v2\//,
  /^(safety_log|workspace-state|opensquilla|MIGRATION_NOTES|runtime-pack-catalog|webui-artifact-manifest)\.(json|toml|md)$/,
  /^dist\//,
  /^_DIST_DIR\//,
  /^sources\.py$/,
  /^catalog\/manager\/models\/resolver\/__init__\.py$/,
  /^pyproject\/hatch_build\//,
];
const isExempt = (rel) => EXEMPT.some((re) => re.test(rel));

function checkDoc(DOC) {
  const hard = [];
  const soft = [];
  const stats = { cites: 0, distinct: new Set(), files: new Set(), suffix: 0, prose: 0, self: 0, exempt: 0, context: 0 };
  const lines = fs.readFileSync(DOC, 'utf8').split('\n');
  const seen = new Set();

  // doc-local disambiguation: a bare basename is resolved to the single full path of that basename
  // that this same document cites elsewhere. This encodes the documents' own「同节重复可省目录」约定,
  // so a bare `registry.py:377` in a tools doc resolves to src/opensquilla/tools/registry.py when that
  // full path already appears in the doc, and still fails when the doc never disambiguates it.
  const docPaths = new Map();
  for (const line of lines) {
    let m;
    RE_CITE.lastIndex = 0;
    while ((m = RE_CITE.exec(line))) {
      const rel = m[1].replace(/^\.\.?\//, '');
      const abs = allPaths.has(rel) ? rel : (suffixResolve(rel).length === 1 ? suffixResolve(rel)[0] : null);
      if (!abs) continue;
      const b = path.posix.basename(abs);
      if (!docPaths.has(b)) docPaths.set(b, new Set());
      docPaths.get(b).add(abs);
    }
  }

  const handle = (ln, rawRel, lineSpec, bare) => {
    const rel = rawRel.replace(/^\.\.?\//, '');
    const ell = /(^|\/)\.{3}\//.test(rel) || /^(\.{1,3}\/)+/.test(rawRel) && !rawRel.startsWith('../');
    const nums = parseLines(lineSpec);
    stats.cites += 1;
    stats.distinct.add(`${rel}:${lineSpec || '?'}`);
    if (rel.startsWith('analysis/')) { stats.self += 1; return; }
    if (isExempt(rel)) { stats.exempt += 1; return; }
    let target = null;
    if (ell) { hard.push(`L${ln} ELLIPSIS      ${rawRel}`); return; }
    if (bare) {
      const cands = byBase.get(rel) || [];
      if (cands.length === 0) { hard.push(`L${ln} BARE-NONE     ${rel}${lineSpec ? ':' + lineSpec : ''}`); return; }
      if (cands.length > 1) {
        const fits = nums.length ? cands.filter((c) => { const n = countLines(c); return n > 0 && nums.every((x) => x <= n); }) : cands;
        if (fits.length !== 1) {
          const ctx = docPaths.get(rel);
          if (ctx && ctx.size === 1 && (!nums.length || nums.every((x) => countLines([...ctx][0]) >= x))) {
            target = [...ctx][0];
            stats.context += 1;
          } else {
            const msg = `L${ln} BARE-AMBIG    ${rel}${lineSpec ? ':' + lineSpec : ''}  (${cands.length} cands: ${cands.slice(0, 4).join(' | ')})`;
            if (lineSpec) hard.push(msg); else soft.push(msg);
            return;
          }
        } else target = fits[0];
      } else target = cands[0];
    } else if (allPaths.has(rel)) target = rel;
    else {
      const hits = suffixResolve(rel);
      if (hits.length === 1) { target = hits[0]; stats.suffix += 1; }
      else if (hits.length > 1) { hard.push(`L${ln} SUFFIX-AMBIG  ${rel}  (${hits.slice(0, 4).join(' | ')})`); return; }
      else {
        const cands = byBase.get(path.posix.basename(rel)) || [];
        if (cands.length) hard.push(`L${ln} WRONG-PREFIX  ${rel}  (basename lives at: ${cands.slice(0, 3).join(' | ')})`);
        else hard.push(`L${ln} NO-SUCH-FILE  ${rel}  (basename not found anywhere)`);
        return;
      }
    }
    stats.files.add(target);
    const n = countLines(target);
    if (n === 0) hard.push(`L${ln} EMPTY-FILE    ${target}`);
    else if (n > 0 && nums.some((x) => x > n)) hard.push(`L${ln} OVER-RANGE    ${target}:${lineSpec}  (file has ${n} lines)`);
  };

  for (let i = 0; i < lines.length; i++) {
    const ln = i + 1;
    const consumed = [];
    let m;
    RE_CITE.lastIndex = 0;
    while ((m = RE_CITE.exec(lines[i]))) {
      const key = `${ln}|${m[1]}|${m[2] || ''}`;
      if (seen.has(key)) continue;
      seen.add(key);
      consumed.push([m.index, m[0].length]);
      handle(ln, m[1], m[2], false);
    }
    RE_BARE.lastIndex = 0;
    while ((m = RE_BARE.exec(lines[i]))) {
      if (consumed.some(([s, l]) => m.index >= s && m.index < s + l)) continue;
      const key = `${ln}|b|${m[1]}|${m[2] || ''}`;
      if (seen.has(key)) continue;
      seen.add(key);
      if (!m[2] && (byBase.get(m[1]) || []).length > 1) {
        soft.push(`L${ln} PROSE-AMBIG   ${m[1]}  (${byBase.get(m[1]).length} cands)`);
        stats.prose += 1;
        continue;
      }
      if (!m[2] && (byBase.get(m[1]) || []).length === 1) { stats.prose += 1; continue; }
      handle(ln, m[1], m[2], true);
    }
  }
  const head = `${DOC} :: lines=${lines.length} cites=${stats.cites} distinct=${stats.distinct.size} files=${stats.files.size} suffix=${stats.suffix} prose=${stats.prose} selfref=${stats.self} exempt=${stats.exempt} HARD=${hard.length} SOFT=${soft.length}`;
  return { head, hard, soft };
}

const docs = process.argv.slice(2);
if (docs.length === 0) docs.push('analysis/70-cross-module-flows.md');
const out = [];
let h = 0, s = 0;
const rows = [];
for (const d of docs) {
  const r = checkDoc(d);
  h += r.hard.length;
  s += r.soft.length;
  out.push(r.head);
  out.push(...r.hard.map((p) => ' H ' + p));
  out.push(...r.soft.map((p) => ' S ' + p));
  rows.push(r.head);
}
out.push(`TOTAL hard=${h} soft=${s}`);
fs.writeFileSync('_tools/vc3-report.txt', out.join('\n'));
console.log(rows.join('\n'));
console.log(`TOTAL hard=${h} soft=${s}`);