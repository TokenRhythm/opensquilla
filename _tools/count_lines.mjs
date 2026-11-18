// _tools/count_lines.mjs — line counts for suspect paths (verifier cross-check).
import fs from 'node:fs';
const ps = [
  'src/opensquilla/channels/manager.py',
  'src/opensquilla/channels/transports.py',
  'src/opensquilla/channels/delivery_store.py',
  'src/opensquilla/engine/steps/squilla_router.py',
  'src/opensquilla/engine/turn_runner/stream_consumer_stage.py',
  'src/opensquilla/engine/agent.py',
  'src/opensquilla/session/manager.py',
];
for (const p of ps) {
  try {
    const n = fs.readFileSync(p, 'utf8').split(/\r?\n/).length;
    console.log(n + '  ' + p);
  } catch { console.log('MISSING  ' + p); }
}
