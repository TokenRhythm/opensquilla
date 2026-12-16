// @vitest-environment happy-dom
import { describe, expect, it, vi } from 'vitest'

import {
  MAX_RECENT_SUMMONS,
  RECENT_SUMMONS_STORAGE_KEY,
  readRecentSummons,
  useExpertRecentSummons,
  type RecentSummonsStorage,
} from '@/composables/chat/useExpertRecentSummons'

// r9 recency roster: the picker's default list is the last six summoned experts
// and teams, deduplicated by listing id with the newest first, persisted across
// reloads and robust against a corrupted/restricted localStorage.

function memoryStorage(initial: Record<string, string> = {}): RecentSummonsStorage & { data: Map<string, string> } {
  const data = new Map(Object.entries(initial))
  return {
    data,
    getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => { data.set(key, value) },
    removeItem: (key: string) => { data.delete(key) },
  }
}

function entry(id: string, overrides: Record<string, unknown> = {}) {
  return {
    id,
    kind: 'expert' as const,
    name: `Name ${id}`,
    summary: `Summary ${id}`,
    installable: true,
    agentId: `agent-${id}`,
    ...overrides,
  }
}

function seeded(entries: unknown[]): RecentSummonsStorage {
  return memoryStorage({ [RECENT_SUMMONS_STORAGE_KEY]: JSON.stringify(entries) })
}

describe('readRecentSummons', () => {
  it('returns an empty roster when no storage or no record exists', () => {
    expect(readRecentSummons(null)).toEqual([])
    expect(readRecentSummons(memoryStorage())).toEqual([])
  })

  it('returns an empty roster for corrupted JSON and for a non-array payload', () => {
    expect(readRecentSummons(memoryStorage({ [RECENT_SUMMONS_STORAGE_KEY]: '{not json' }))).toEqual([])
    expect(readRecentSummons(memoryStorage({ [RECENT_SUMMONS_STORAGE_KEY]: '{"id":"x"}' }))).toEqual([])
  })

  it('drops malformed entries but keeps the valid ones in stored order', () => {
    const roster = readRecentSummons(seeded([
      null,
      'nonsense',
      { ...entry('expert.a'), kind: 'skill' },
      { ...entry('expert.b'), name: '   ' },
      { ...entry('expert.c'), id: 'has space' },
      entry('expert.d'),
    ]))
    expect(roster.map(item => item.id)).toEqual(['expert.d'])
  })

  it('deduplicates by listing id and caps the roster', () => {
    const stored = [
      entry('expert.a'),
      entry('expert.a', { name: 'Duplicate A' }),
      ...Array.from({ length: MAX_RECENT_SUMMONS + 2 }, (_, index) => entry(`expert.${index}`)),
    ]
    const roster = readRecentSummons(seeded(stored))
    expect(roster).toHaveLength(MAX_RECENT_SUMMONS)
    expect(new Set(roster.map(item => item.id)).size).toBe(MAX_RECENT_SUMMONS)
    // The first occurrence wins: a duplicate never rewrites position or copy.
    expect(roster[0]?.id).toBe('expert.a')
  })

  it('keeps a valid localized name map and drops a malformed one', () => {
    const roster = readRecentSummons(seeded([
      entry('expert.zh', { i18n: { zh: { name: '代码审查员', summary: '摘要' } } }),
      entry('expert.bad', { i18n: { zh: 'not a map' } }),
    ]))
    expect(roster[0]?.i18n?.zh?.name).toBe('代码审查员')
    expect(roster[1]?.i18n).toBeUndefined()
  })

  it('does not throw when reading the storage itself fails', () => {
    const storage: RecentSummonsStorage = {
      getItem: () => { throw new Error('blocked') },
      setItem: () => { throw new Error('blocked') },
      removeItem: () => { throw new Error('blocked') },
    }
    expect(readRecentSummons(storage)).toEqual([])
  })
})

describe('useExpertRecentSummons', () => {
  it('records newest first, deduplicates by id and caps at six', () => {
    const storage = memoryStorage()
    const { recents, recordSummon } = useExpertRecentSummons({ storage })

    recordSummon(entry('expert.a'))
    recordSummon(entry('team.b'))
    expect(recents.value.map(item => item.id)).toEqual(['team.b', 'expert.a'])

    // Re-summoning moves the listing to the front instead of duplicating it.
    recordSummon({ id: 'expert.a', kind: 'expert', name: 'Renamed A', summary: 's', installable: true })
    expect(recents.value.map(item => item.id)).toEqual(['expert.a', 'team.b'])
    expect(recents.value[0]?.name).toBe('Renamed A')

    for (let index = 0; index < MAX_RECENT_SUMMONS + 2; index++) recordSummon(entry(`expert.${index}`))
    expect(recents.value).toHaveLength(MAX_RECENT_SUMMONS)
    expect(recents.value[0]?.id).toBe(`expert.${MAX_RECENT_SUMMONS + 1}`)
  })

  it('persists across a fresh instance (cross-refresh survival)', () => {
    const storage = memoryStorage()
    const first = useExpertRecentSummons({ storage })
    first.recordSummon(entry('expert.a'), 'agent-summoned')

    const second = useExpertRecentSummons({ storage })
    expect(second.recents.value).toEqual([
      {
        id: 'expert.a', kind: 'expert', name: 'Name expert.a', summary: 'Summary expert.a',
        installable: true, agentId: 'agent-summoned',
      },
    ])
  })

  it('drops a summon that cannot be normalized instead of persisting junk', () => {
    const storage = memoryStorage()
    const { recents, recordSummon } = useExpertRecentSummons({ storage })

    recordSummon({ id: '   ', kind: 'expert', name: 'Blank id' })
    recordSummon({ id: 'expert.a', kind: 'plugin', name: 'Wrong kind' })
    recordSummon({ id: 'expert.b', kind: 'expert', name: '' })

    expect(recents.value).toEqual([])
    expect(storage.data.has(RECENT_SUMMONS_STORAGE_KEY)).toBe(false)
  })

  it('keeps working in memory when the storage refuses writes', () => {
    const storage: RecentSummonsStorage = {
      getItem: () => null,
      setItem: () => { throw new Error('quota') },
      removeItem: () => { throw new Error('quota') },
    }
    const { recents, recordSummon, clear } = useExpertRecentSummons({ storage })

    recordSummon(entry('expert.a'))
    expect(recents.value.map(item => item.id)).toEqual(['expert.a'])
    clear()
    expect(recents.value).toEqual([])
  })

  it('clears both the ref and the stored record', () => {
    const storage = memoryStorage()
    const { recents, recordSummon, clear } = useExpertRecentSummons({ storage })
    recordSummon(entry('expert.a'))
    expect(storage.data.has(RECENT_SUMMONS_STORAGE_KEY)).toBe(true)

    clear()
    expect(recents.value).toEqual([])
    expect(storage.data.has(RECENT_SUMMONS_STORAGE_KEY)).toBe(false)
  })

  it('starts empty for a restricted context rather than throwing', () => {
    const getItem = vi.fn(() => { throw new Error('SecurityError') })
    const { recents } = useExpertRecentSummons({
      storage: { getItem, setItem: () => {}, removeItem: () => {} },
    })
    expect(recents.value).toEqual([])
    expect(getItem).toHaveBeenCalledWith(RECENT_SUMMONS_STORAGE_KEY)
  })
})
