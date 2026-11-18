// Summarise _tools/vc2-all.txt: per-doc header lines + problem-kind histogram.
import fs from 'node:fs';
const t = fs.readFileSync('_tools/vc2-all.txt', 'utf8').split(/\r?\n/);
const hist = {};
for (const l of t) {
  const m = l.match(/^\s*L\d+\s+([A-Z-]+)\s/);
  if (m) hist[m[1]] = (hist[m[1]] || 0) + 1;
}
console.log(t.filter((l) => l.includes('::') || l.startsWith('TOTAL')).join('\n'));
console.log('--- problem kinds ---');
for (const [k, v] of Object.entries(hist).sort((a, b) => b[1] - a[1])) console.log(`${v}\t${k}`);
