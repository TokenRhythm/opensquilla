// Only the locked asar crawler and rimraf use glob 7's callback API. Keep
// their adapter local so modern consumers get glob's unmodified exports.
const { posix } = require('node:path')
const { callbackify } = require('node:util')
const { glob, globSync, hasMagic } = require('glob')
const { braceExpand } = require('minimatch')

function settings(options) {
  return { ...options, windowsPathsNoEscape: (options.platform ?? process.platform) === 'win32' }
}

function patterns(pattern, options) {
  if (options.windowsPathsNoEscape) pattern = pattern.replaceAll('\\', '/')
  // glob 14 deduplicates brace alternatives. Only these legacy flags need
  // individual rows. Retain the same expansion bound as glob 14.
  return options.nonull || options.nounique
    ? braceExpand(pattern, { braceExpandMax: 10_000, ...options })
    : [pattern]
}

function results(pattern, files, options) {
  if (!files.length && options.nonull) return [pattern]
  if (options.windowsPathsNoEscape) files = files.map(file => file.replaceAll('\\', '/'))
  // Preserve a literal relative parent prefix when glob collapses it.
  const parent = pattern.lastIndexOf('../')
  if (parent >= 0 && !options.absolute && !options.realpath && !posix.isAbsolute(pattern)
    && !/^[a-z]:/i.test(pattern) && (parent === 0 || pattern[parent - 1] === '/')) {
    const prefix = pattern.slice(0, parent + 3)
    if (!hasMagic(prefix, { ...options, magicalBraces: true })) {
      return files.map(file => prefix + posix.relative(prefix, file))
    }
  }
  return files
}

function ordered(files, options) {
  const matches = options.nounique ? files : [...new Set(files)]
  // asar needs parent directories before their children.
  return options.nosort ? matches : matches.sort()
}

const legacyGlob = callbackify(async (pattern, options = {}) => {
  const opts = settings(options)
  const files = []
  for (const row of patterns(pattern, opts)) {
    const matches = await glob(row, opts)
    for (const file of results(row, matches, opts)) files.push(file)
  }
  return ordered(files, opts)
})
legacyGlob.glob = legacyGlob
legacyGlob.sync = (pattern, options = {}) => {
  const opts = settings(options)
  const files = patterns(pattern, opts).flatMap(row => results(row, globSync(row, opts), opts))
  return ordered(files, opts)
}
legacyGlob.hasMagic = (pattern, options = {}) =>
  hasMagic(pattern, { ...settings(options), magicalBraces: true })

module.exports = legacyGlob
