// _tools/linecheck.mjs — print the exact source line(s) for "path:a[-b]" args.
import fs from 'node:fs';
for (const arg of process.argv.slice(2)) {
  const i = arg.lastIndexOf(':');
  const p = arg.slice(0, i), r = arg.slice(i + 1);
  let out;
  if (!fs.existsSync(p)) {
    out = `${arg} => FILE MISSING`;
  } else {
    const lines = fs.readFileSync(p, 'utf8').split(/\r?\n/);
    const [a, b] = r.split('-').map((x) => parseInt(x, 10));
    const end = b || a;
    const body = lines.slice(a - 1, end).map((l, k) => `${a + k}: ${l.trim()}`).join(' | ');
    out = `${arg} => total=${lines.length} :: ${body.slice(0, 600)}`;
  }
  console.log(out);
}
