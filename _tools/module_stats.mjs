// Per-directory .py file count + LOC for src/opensquilla (read-only scan).
// node _tools/module_stats.mjs > _tools/module_stats.md
import fs from "node:fs";
import path from "node:path";

const ROOT = path.resolve(process.cwd());
const PKG = path.join(ROOT, "src", "opensquilla");
const files = [];
(function walk(d) {
  for (const e of fs.readdirSync(d, { withFileTypes: true })) {
    if (e.name === "__pycache__") continue;
    const p = path.join(d, e.name);
    if (e.isDirectory()) walk(p);
    else if (e.name.endsWith(".py")) files.push(p);
  }
})(PKG);

const groups = new Map(); // key -> {files, loc, self}
for (const f of files) {
  const relp = path.relative(PKG, f).split(path.sep);
  const top = relp.length > 1 ? relp[0] : "_root";
  const sub =
    relp.length > 2 ? `${relp[0]}/${relp[1]}` : relp.length > 1 ? `${relp[0]}/` : "_root";
  const loc = fs.readFileSync(f, "utf8").split(/\r?\n/).length;
  for (const k of [sub, top + " *ALL*"]) {
    if (!groups.has(k)) groups.set(k, { files: 0, loc: 0 });
    groups.get(k).files++;
    groups.get(k).loc += loc;
  }
}
const rows = [...groups.entries()]
  .filter(([k]) => !k.endsWith("*ALL*"))
  .sort((a, b) => {
    const ta = a[0].split("/")[0];
    const tb = b[0].split("/")[0];
    if (ta !== tb) return ta < tb ? -1 : 1;
    return b[1].loc - a[1].loc;
  });
const all = [...groups.entries()]
  .filter(([k]) => k.endsWith("*ALL*"))
  .sort((a, b) => b[1].loc - a[1].loc);
console.log("| top module | files | LOC |");
console.log("|---|---|---|");
for (const [k, v] of all) console.log(`| \`${k.replace(" *ALL*", "")}\` | ${v.files} | ${v.loc} |`);
console.log("\n| dir | files | LOC |");
console.log("|---|---|---|");
for (const [k, v] of rows) console.log(`| \`${k}\` | ${v.files} | ${v.loc} |`);
let tf = 0,
  tl = 0;
for (const [, v] of all) {
  tf += v.files;
  tl += v.loc;
}
console.log(`\nTOTAL src/opensquilla: ${files.length} .py files, ${tl} lines (incl. trailing-newline counts).`);
