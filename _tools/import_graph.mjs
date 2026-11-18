// Static import scanner for src/opensquilla (read-only).
// Usage: node _tools/import_graph.mjs [--root <repoRoot>] [--json out.json]
// Emits: per-top-level-module LOC/file counts, top-level import edge matrix
// (with sample path:line evidence), and 2nd-level (module.sub) edge list.
import fs from "node:fs";
import path from "node:path";

const argv = process.argv.slice(2);
function flag(name, dflt) {
  const i = argv.indexOf("--" + name);
  return i >= 0 && i + 1 < argv.length ? argv[i + 1] : dflt;
}
const ROOT = path.resolve(flag("root", process.cwd()));
const PKG = path.join(ROOT, "src", "opensquilla");
const JSON_OUT = flag("json", null);

// --- walk -----------------------------------------------------------------
const files = [];
(function walk(dir) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    if (e.name === "__pycache__" || e.name === ".git") continue;
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p);
    else if (e.isFile() && e.name.endsWith(".py")) files.push(p);
  }
})(PKG);
files.sort();

function rel(p) {
  return path.relative(ROOT, p).split(path.sep).join("/");
}
function pkgOf(file) {
  // opensquilla-relative dotted package of the *containing* dir
  const r = path.relative(PKG, file).split(path.sep);
  r.pop(); // drop filename
  return r; // [] for src/opensquilla/x.py
}

const IGNORE_INLINE = /# noqa: import-scan/;

function parseImports(file, text) {
  const pkg = pkgOf(file); // containing package parts, opensquilla-relative
  const out = []; // {absTop, absSub, raw, line}
  const lines = text.split(/\r?\n/);
  for (let i = 0; i < lines.length; i++) {
    let m = lines[i].match(/^[ \t]*(?:from|import)[ \t]+([.\w]+)[ \t]+import[ \t]+(.*)$/);
    let modPart = null;
    let namesPart = null;
    let raw = null;
    if (m) {
      modPart = m[1];
      namesPart = m[2];
      raw = lines[i].trim();
    } else {
      m = lines[i].match(/^[ \t]*import[ \t]+([.\w]+)([ \t]+as[ \t]+\w+)?[ \t]*(?:,|$)/);
      if (!m) continue;
      modPart = m[1];
      raw = lines[i].trim();
    }
    if (IGNORE_INLINE.test(raw)) continue;

    let parts;
    if (modPart.startsWith(".")) {
      const dots = modPart.match(/^\.+/)[0].length;
      const tail = modPart.slice(dots);
      const base = pkg.slice(0, pkg.length - (dots - 1)); // level-1 => current pkg
      if (dots - 1 > pkg.length) continue; // above opensquilla root
      const tailParts = tail ? tail.split(".") : [];
      if (tail.length === 0) {
        // "from . import a, b" -> each name may be a submodule
        const names = (namesPart || "")
          .split(",")
          .map((s) => s.trim().split(/\s+as\s+/)[0].trim())
          .filter((s) => /^[A-Za-z_][\w]*$/.test(s));
        for (const n of names) {
          const abs = [...base, n];
          out.push({
            absTop: abs.length ? abs[0] : null,
            absSub: abs.join("."),
            raw,
            line: i + 1,
          });
        }
        continue;
      }
      parts = [...base, ...tailParts];
    } else {
      if (modPart === "opensquilla") {
        // "from opensquilla import a, b"
        const names = (namesPart || "")
          .split(",")
          .map((s) => s.trim().split(/\s+as\s+/)[0].trim())
          .filter((s) => /^[A-Za-z_][\w]*$/.test(s));
        for (const n of names) {
          out.push({ absTop: n, absSub: n, raw, line: i + 1 });
        }
        continue;
      }
      if (!modPart.startsWith("opensquilla.")) continue; // external dep
      parts = modPart.slice("opensquilla.".length).split(".");
    }
    if (!parts.length) continue;
    out.push({
      absTop: parts[0],
      absSub: parts.join("."),
      raw,
      line: i + 1,
    });
  }
  return out;
}

// --- collect --------------------------------------------------------------
const modStats = new Map(); // top -> {files, loc, subLoc: Map(sub2 -> loc)}
const edges = new Map(); // "from|to" (top-level) -> {n, samples: []}
const edges2 = new Map(); // "from|to" at depth-2 -> {n, samples: []}
const ext = new Map(); // external top module -> n
const self = new Map(); // top -> n (intra top-level imports)

function key(a, b) {
  return a + "|" + b;
}

for (const f of files) {
  const pkg = pkgOf(f);
  const fromTop = pkg.length ? pkg[0] : "_root";
  const text = fs.readFileSync(f, "utf8");
  const loc = text.split(/\r?\n/).length;
  if (!modStats.has(fromTop))
    modStats.set(fromTop, { files: 0, loc: 0, sub: new Map(), extTargets: new Map() });
  const st = modStats.get(fromTop);
  st.files++;
  st.loc += loc;
  const sub2 = pkg.length >= 2 ? `${pkg[0]}.${pkg[1]}` : pkg.length === 1 ? pkg[0] : "_root";
  st.sub.set(sub2, (st.sub.get(sub2) || 0) + loc);

  let imports;
  try {
    imports = parseImports(f, text);
  } catch (e) {
    console.error("PARSE FAIL", rel(f), e.message);
    continue;
  }
  for (const im of imports) {
    if (!im.absTop) continue;
    if (im.absTop === fromTop) {
      self.set(fromTop, (self.get(fromTop) || 0) + 1);
    }
    if (im.absTop === fromTop && im.absSub.split(".").length <= 1) continue; // pure intra
    const k = key(fromTop, im.absTop);
    if (!edges.has(k)) edges.set(k, { n: 0, samples: [] });
    const e = edges.get(k);
    e.n++;
    if (e.samples.length < 400) e.samples.push(`${rel(f)}:${im.line}  ${im.raw}`);

    const toSub = im.absSub.split(".").slice(0, 2).join(".");
    const fromSub = pkg.length >= 2 ? `${pkg[0]}.${pkg[1]}` : pkg[0] === "_root" ? "_root" : pkg[0];
    if (fromSub !== toSub) {
      const k2 = key(fromSub, toSub);
      if (!edges2.has(k2)) edges2.set(k2, { n: 0, samples: [] });
      const e2 = edges2.get(k2);
      e2.n++;
      if (e2.samples.length < 60) e2.samples.push(`${rel(f)}:${im.line}  ${im.raw}`);
    }
  }
}

// --- report ---------------------------------------------------------------
const mods = [...modStats.entries()].sort((a, b) => b[1].loc - a[1].loc);
console.log("=== MODULE STATS (top-level dirs/files under src/opensquilla) ===");
for (const [m, s] of mods) {
  console.log(`${m}\tfiles=${s.files}\tloc=${s.loc}\tintra=${self.get(m) || 0}`);
}
const edgeList = [...edges.entries()].sort((a, b) => b[1].n - a[1].n);
console.log("\n=== TOP-LEVEL IMPORT EDGES (from | to | count) ===");
for (const [k, v] of edgeList) {
  const [a, b] = k.split("|");
  console.log(`${a} -> ${b}\t${v.n}`);
}
const edge2List = [...edges2.entries()].sort((a, b) => b[1].n - a[1].n);
console.log("\n=== DEPTH-2 IMPORT EDGES (top 120) ===");
for (const [k, v] of edge2List.slice(0, 120)) {
  const [a, b] = k.split("|");
  console.log(`${a} -> ${b}\t${v.n}`);
}

if (JSON_OUT) {
  fs.writeFileSync(
    path.resolve(ROOT, JSON_OUT),
    JSON.stringify(
      {
        generatedFrom: "src/opensquilla/**/*.py",
        files: files.length,
        modules: Object.fromEntries(mods.map(([m, s]) => [m, { files: s.files, loc: s.loc, sub: Object.fromEntries(s.sub) }])),
        edges: Object.fromEntries(edgeList.map(([k, v]) => [k, { n: v.n, samples: v.samples }])),
        edges2: Object.fromEntries(edge2List.map(([k, v]) => [k, { n: v.n, samples: v.samples }])),
      },
      null,
      1,
    ),
  );
  console.log("\nwrote", JSON_OUT);
}
