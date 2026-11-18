// Verifies, for analysis/70-cross-module-flows.md requirement E, that the router
// model assets in THIS checkout are Git-LFS pointer files rather than real weights.
// Prints size + first bytes for every file under the v4.2 Phase-3 model dir.
import fs from 'node:fs';
import path from 'node:path';

const roots = process.argv.slice(2);
const POINTER_PREFIX = 'version https://git-lfs.github.com/spec/v1';

function walk(dir, out) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p, out);
    else out.push(p);
  }
  return out;
}

let pointers = 0;
let real = 0;
for (const root of roots) {
  if (!fs.existsSync(root)) {
    console.log(`MISSING_ROOT ${root}`);
    continue;
  }
  if (!fs.statSync(root).isDirectory()) {
    console.log(`NOT_A_DIR ${root}`);
    continue;
  }
  for (const f of walk(root, [])) {
    const st = fs.statSync(f);
    const head = fs.readFileSync(f).subarray(0, 60).toString('utf8');
    const isPointer = head.startsWith(POINTER_PREFIX);
    if (isPointer) pointers += 1;
    else real += 1;
    console.log(
      `${isPointer ? 'LFSPOINTER' : 'REAL      '} bytes=${String(st.size).padStart(9)} ${f.replaceAll('\\', '/')}`
    );
  }
}
console.log(`SUMMARY pointers=${pointers} nonPointerFiles=${real}`);
