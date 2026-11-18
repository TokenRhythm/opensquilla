// Qualify every bare `X.py:NNN` citation in the t6 doc to a repo-relative path,
// resolving collisions by the doc section the citation sits in.
// Usage: node _tools/t6_qualify.mjs [--write]
import fs from 'node:fs';
import path from 'node:path';

const ROOT = process.cwd();
const DOC = path.join(ROOT, 'analysis', '50-skills-memory-scheduler-artifacts.md');
const WRITE = process.argv.includes('--write');

const index = new Map();
(function walk(dir) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) { if (e.name !== '__pycache__' && e.name !== 'node_modules') walk(p); }
    else if (e.name.endsWith('.py')) { if (!index.has(e.name)) index.set(e.name, []); index.get(e.name).push(p); }
  }
})(path.join(ROOT, 'src', 'opensquilla'));
const rel = (p) => path.relative(ROOT, p).split(path.sep).join('/');

// section → preferred directory fragment for colliding basenames
const SECTION_DIR = {
  0: { 'config.py': 'gateway/config.py', 'artifacts.py': 'opensquilla/artifacts.py', 'types.py': 'scheduler/types.py',
       'paths.py': 'skills/paths.py', 'manager.py': 'runtime_packs/manager.py' },
  5: { 'config.py': 'gateway/config.py', 'types.py': 'scheduler/types.py' },
  6: { 'config.py': 'gateway/config.py', 'paths.py': 'skills/paths.py', 'manager.py': 'runtime_packs/manager.py',
       'artifacts.py': 'opensquilla/artifacts.py' },
  7: { 'config.py': 'gateway/config.py', 'types.py': 'scheduler/types.py', 'artifacts.py': 'opensquilla/artifacts.py' },
  1: { 'config.py': 'gateway/config.py', 'transaction.py': 'skills/hub/transaction.py', 'source.py': 'skills/hub/source.py',
       'types.py': 'skills/types.py', 'parser.py': 'skills/meta/parser.py', 'archive.py': 'skills/hub/archive.py',
       'manager.py': 'skills/', 'orchestrator.py': 'skills/meta/orchestrator.py', 'scheduler.py': 'skills/meta/scheduler.py',
       'engine.py': 'engine/', 'paths.py': 'skills/paths.py', 'store.py': 'memory/store.py' },
  2: { 'types.py': 'memory/types.py', 'manager.py': 'memory/manager.py', 'archive.py': 'memory/archive.py',
       'store.py': 'memory/store.py', 'retrieval.py': 'memory/retrieval.py', 'runner.py': 'memory/dream/runner.py',
       'candidates.py': 'memory/dream/candidates.py', 'ranking.py': 'memory/dream/ranking.py', 'engine.py': 'engine/' },
  3: { 'types.py': 'scheduler/types.py', 'parser.py': 'scheduler/parser.py', 'jobs.py': 'scheduler/jobs.py',
       'engine.py': 'scheduler/engine.py', 'timer.py': 'scheduler/timer.py', 'heartbeat.py': 'scheduler/heartbeat.py',
       'persistence.py': 'scheduler/persistence.py', 'delivery.py': 'scheduler/delivery.py', 'manager.py': 'gateway/config.py',
       'store.py': 'memory/store.py', 'handlers.py': 'scheduler/handlers.py', 'reaper.py': 'scheduler/reaper.py',
       'stagger.py': 'scheduler/stagger.py' },
  4: { 'manager.py': 'runtime_packs/manager.py', 'store.py': 'src/opensquilla/artifacts.py', 'types.py': 'artifact_session/models.py',
       'models.py': 'artifact_session/models.py', 'schema.py': 'artifact_session/schema.py', 'repository.py': 'artifact_session/repository.py',
       'service.py': 'artifact_session/service.py', 'lifecycle.py': 'artifact_session/lifecycle.py',
       'mutation_attempts.py': 'artifact_session/mutation_attempts.py', 'artifacts.py': 'src/opensquilla/artifacts.py' },
};

let text = fs.readFileSync(DOC, 'utf8');
const lines = text.split('\n');
let section = 0;
const log = [];
const RE = /`([a-z0-9_\-]+\.(?:py|toml))(?::(\d+)(?:-\d+)?)?/g;

for (let i = 0; i < lines.length; i++) {
  const h = lines[i].match(/^## (\d+)\./);
  if (h) section = Number(h[1]);
  if (section === 0 || section > 4) {
    const h2 = lines[i].match(/^### (\d+)\./);
    if (h2) section = Number(h2[1]);
  }
  lines[i] = lines[i].replace(RE, (whole, base, num) => {
    if (base === 'pyproject.toml') return whole;
    const cands = index.get(base);
    if (!cands) return whole;                       // already-qualified or non-python: leave
    const prefer = (SECTION_DIR[section] || {})[base];
    let pick;
    if (cands.length === 1) pick = cands[0];
    else if (prefer) {
      const hits = cands.filter((c) => rel(c).endsWith(prefer));
      pick = hits.length === 1 ? hits[0] : null;
    }
    if (!pick) { log.push(`UNRESOLVED L${i + 1} sec=${section} ${base}:${num || ''} -> ${cands.map(rel).join(' | ')}`); return whole; }
    const full = rel(pick);
    log.push(`ok L${i + 1} sec=${section} ${base} -> ${full}`);
    return '`' + full + (num ? ':' + num : '');
  });
}

const uniq = [...new Set(log.filter((l) => l.startsWith('UNRESOLVED')))];
console.log(`rewritten=${log.filter((l) => l.startsWith('ok')).length} unresolved=${uniq.length}`);
uniq.forEach((u) => console.log(u));
if (WRITE) fs.writeFileSync(DOC, lines.join('\n'), 'utf8');
