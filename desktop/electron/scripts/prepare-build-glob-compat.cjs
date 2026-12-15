// Keep the locked packaging APIs with current glob, minimatch and tar.
// Remove each adapter when its consumer supports the current API directly.
const { createHash } = require('node:crypto')
const { readFile, writeFile } = require('node:fs/promises')
const { join } = require('node:path')

const sha256 = (value) => createHash('sha256').update(value).digest('hex')
const importReplacement = [
  'const minimatch_1 = __importDefault(require("minimatch"));',
  `const minimatch_1 = __importDefault(require("minimatch").minimatch.defaults({
    windowsPathsNoEscape: process.platform === 'win32', optimizationLevel: 0
}));`,
]
const PATCHES = [
  {
    packageName: '@electron/asar', version: '3.4.1', file: 'lib/asar.js',
    originalSha256: '91e89e96324626b140f3e897dffaca6e3cbb1135c4192ce6ceaa0e84af4ba152',
    patchedSha256: '172c169848bfcc33eac2abf93494f8f0eedc894a8fd4309d88d38aab842c8801', replacements: [importReplacement],
  },
  {
    packageName: 'dir-compare', version: '4.2.0',
    file: 'build/src/FilterHandler/defaultFilterHandler.js',
    originalSha256: '6b753f018576fc270dc93e2be35d98a50431bd7f1e373b98acbec5e7acf381d2',
    patchedSha256: '914fd5bc8c1e4fbd9e8e87bc4b73575d01f7104fb6b7fa21e275892b29d59b72', replacements: [importReplacement],
  },
  {
    packageName: '@electron/asar', version: '3.4.1', file: 'lib/crawlfs.js',
    originalSha256: 'd12dc17a359baebd2f35a7057e1af4dbc15779a478aa6a767afee77027f2aa5e',
    patchedSha256: 'dc82a750cc5e225f182e980e3685a15e682d4c396e25434ce4c73e879a83d842', replacements: [
      ['const glob_1 = require("glob");', 'const glob_1 = require("../../../../scripts/build-glob-compat.cjs");'],
    ],
  },
  {
    packageName: 'rimraf', version: '2.6.3', file: 'rimraf.js',
    originalSha256: '4a30896f41d473914b98aeb99d2d7a2c6c3722ac0e87e2532adca188628bef84',
    patchedSha256: '855a0ebade764f649dfa9a4351a336e049b9d4d4eda796b4a9a848a0d8699d10', replacements: [
      ['var glob = require("glob")', 'var glob = require("../../scripts/build-glob-compat.cjs")'],
    ],
  },
  {
    packageName: 'node-gyp', version: '12.4.0', file: 'lib/install.js',
    originalSha256: 'f0a0017fec48692a8eb8922b6eaff8d12f4a4eb1af4e42f23efa3e8797dff2c3',
    patchedSha256: 'bb269714efd45e899fbe57a91bfabbaf90d86052ad40ea4a916cdd0b971a67f9', replacements: [
      // Backport node-gyp 13.2.0's tar 8 handling (MIT). The resulting
      // install.js is byte-identical to that upstream release.
      ["const { Transform, promises: { pipeline } } = require('stream')",
        "const { Transform, promises: { finished, pipeline } } = require('stream')"],
      [`              tar.extract({
                strip: 1,
                cwd: tarExtractDir,
                filter: isValid,
                onwarn
              })`,
        `              async (source) => {
                await tar.extract({
                  // tar stops reading at the end of the archive, which must not close the download
                  input: source.iterator({ destroyOnReturn: false }),
                  strip: 1,
                  cwd: tarExtractDir,
                  filter: isValid,
                  onwarn
                })
                // read what is left, the checksum covers the whole download
                await finished(source.resume())
              }`],
    ],
  },
  {
    packageName: 'filelist', version: '1.0.6', file: 'index.js',
    originalSha256: 'cae1deb98621f487d8da5fd2f77c4cdd2f0312ecd3ee9c7ff2021defec89c9af',
    patchedSha256: 'dd982843f688786fcfa75a191f254a54dea5f344918310addc39a7e20343a172', replacements: [
      // FileList normalizes candidate filenames to slash paths above this call.
      ['pat = path.normalize(pat);', "pat = path.normalize(pat).split(path.sep).join('/');"],
    ],
  },
]

function patchedSource(original, patch) {
  if (sha256(original) !== patch.originalSha256) {
    throw new Error(`Unexpected upstream ${patch.packageName}/${patch.file}; review the glob compatibility adapter.`)
  }
  let source = original.toString('utf8')
  for (const [before, after] of patch.replacements) {
    if (source.split(before).length !== 2) {
      throw new Error(`Expected one glob compatibility patch point: ${before}`)
    }
    source = source.replace(before, after)
  }
  return Buffer.from(source)
}

async function prepareInstalledGlobs(root = join(__dirname, '..')) {
  const writes = []
  // Validate every input before changing any file. Never silently patch a new
  // upstream release or overwrite local edits, including stale adapters.
  for (const patch of PATCHES) {
    const packageRoot = join(root, 'node_modules', patch.packageName)
    const manifest = JSON.parse(await readFile(join(packageRoot, 'package.json'), 'utf8'))
    if (manifest.version !== patch.version) {
      throw new Error(`Glob compatibility adapter requires ${patch.packageName} ${patch.version}, got ${manifest.version}.`)
    }
    const target = join(packageRoot, patch.file)
    const current = await readFile(target)
    if (sha256(current) === patch.patchedSha256) continue
    const patched = patchedSource(current, patch)
    if (sha256(patched) !== patch.patchedSha256) {
      throw new Error(`Glob compatibility adapter digest mismatch for ${patch.packageName}/${patch.file}.`)
    }
    writes.push({ target, patched })
  }
  for (const { target, patched } of writes) await writeFile(target, patched)
  return { changed: writes.length }
}

module.exports = { PATCHES, patchedSource, prepareInstalledGlobs }
if (require.main === module) {
  prepareInstalledGlobs().catch((error) => { console.error(error); process.exitCode = 1 })
}
