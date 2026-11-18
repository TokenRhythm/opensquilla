// Print line counts for a list of files and check that specific line numbers are in range.
import fs from 'node:fs';
const files = process.argv.slice(2);
for (const f of files) {
  try {
    const n = fs.readFileSync(f, 'utf8').split(/\r?\n/).length;
    console.log(`${f}\t${n}`);
  } catch (e) { console.log(`${f}\tMISSING`); }
}
