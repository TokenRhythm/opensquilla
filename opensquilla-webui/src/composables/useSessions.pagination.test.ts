import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { useRpcStore } from '@/stores/rpc'
import type {
  SessionListEntry,
  SessionsListResult,
} from '@/contracts/generated/v4/sessionsList'
import { createV4SessionDirectory } from '@/adapters/gateway/sessionDirectoryV4'
import { createPrivateGatewayTransports } from '@/adapters/gateway/privateTransports'
import { sessionMatches, useSessions } from './useSessions'

interface SessionPageFixture {
  sessions: SessionListEntry[]
  keys?: SessionListEntry[]
  hasMore?: boolean
  has_more?: boolean
  nextCursor?: string | null
  next_cursor?: string | null
}

function sessionsListResult(fixture: SessionPageFixture): SessionsListResult {
  return {
    count: fixture.sessions.length,
    ts: 1,
    ...fixture,
  }
}

function rows(start: number, end: number) {
  return Array.from({ length: end - start }, (_, offset) => ({
    key: `agent:main:webchat:session-${start + offset}`,
    title: `Task ${start + offset}`,
    updatedAt: 10_000 - start - offset,
  }))
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(done => { resolve = done })
  return { promise, resolve }
}

describe('useSessions pagination', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  function setup(responses: Array<SessionPageFixture | Promise<SessionPageFixture>>) {
    const rpc = useRpcStore()
    vi.spyOn(rpc, 'ready').mockResolvedValue()
    const call = vi.spyOn(rpc, 'call').mockImplementation(async () => {
      const response = responses.shift()
      if (!response) throw new Error('unexpected sessions.list call')
      return sessionsListResult(await response)
    })
    const transports = createPrivateGatewayTransports(rpc)
    return {
      rpc,
      call,
      sessions: useSessions(createV4SessionDirectory(transports.rpc)),
    }
  }

  it('loads all 401 sessions across three pages and de-duplicates page boundaries', async () => {
    const { call, sessions } = setup([
      { sessions: rows(0, 200), has_more: true, next_cursor: 'cursor-1' },
      { sessions: rows(199, 399), hasMore: true, nextCursor: 'cursor-2' },
      { sessions: rows(398, 401), hasMore: false, nextCursor: null },
    ])

    await sessions.loadSessions()
    expect(sessions.sessionsList.value).toHaveLength(200)
    expect(sessions.hasMore.value).toBe(true)

    await sessions.loadMoreSessions()
    await sessions.loadMoreSessions()

    expect(sessions.sessionsList.value).toHaveLength(401)
    expect(new Set(
      sessions.sessionsList.value.map(row => row.key),
    ).size).toBe(401)
    expect(sessions.hasMore.value).toBe(false)
    expect(call).toHaveBeenNthCalledWith(2, 'sessions.list', {
      limit: 200,
      view: 'session-list-v1',
      includeTasks: false,
      cursor: 'cursor-1',
    }, expect.objectContaining({ signal: expect.any(AbortSignal) }))
    expect(call).toHaveBeenNthCalledWith(3, 'sessions.list', {
      limit: 200,
      view: 'session-list-v1',
      includeTasks: false,
      cursor: 'cursor-2',
    }, expect.objectContaining({ signal: expect.any(AbortSignal) }))
    expect(sessionMatches(
      sessions.allSessions.value[sessions.allSessions.value.length - 1]!,
      'task 400',
    )).toBe(true)
  })

  it('replays the loaded page depth when an authoritative refresh resets cursors', async () => {
    const { call, sessions } = setup([
      { sessions: rows(0, 200), has_more: true, next_cursor: 'old-cursor-1' },
      { sessions: rows(200, 400), has_more: true, next_cursor: 'old-cursor-2' },
      { sessions: rows(400, 401), has_more: false, next_cursor: null },
      { sessions: rows(0, 200), has_more: true, next_cursor: 'new-cursor-1' },
      { sessions: rows(200, 400), has_more: true, next_cursor: 'new-cursor-2' },
      { sessions: rows(400, 401), has_more: false, next_cursor: null },
    ])

    await sessions.loadSessions()
    await sessions.loadMoreSessions()
    await sessions.loadMoreSessions()
    expect(sessions.sessionsList.value).toHaveLength(401)

    await sessions.loadSessions()

    expect(sessions.sessionsList.value).toHaveLength(401)
    expect(sessions.hasMore.value).toBe(false)
    expect(call).toHaveBeenNthCalledWith(5, 'sessions.list', {
      limit: 200,
      view: 'session-list-v1',
      includeTasks: false,
      cursor: 'new-cursor-1',
    }, expect.objectContaining({ signal: expect.any(AbortSignal) }))
    expect(call).toHaveBeenNthCalledWith(6, 'sessions.list', {
      limit: 200,
      view: 'session-list-v1',
      includeTasks: false,
      cursor: 'new-cursor-2',
    }, expect.objectContaining({ signal: expect.any(AbortSignal) }))
  })

  it('keeps the last complete multi-page snapshot when a refresh page fails', async () => {
    const errorLog = vi.spyOn(console, 'error').mockImplementation(() => {})
    const { sessions } = setup([
      { sessions: rows(0, 200), has_more: true, next_cursor: 'old-cursor-1' },
      { sessions: rows(200, 400), has_more: true, next_cursor: 'old-cursor-2' },
      { sessions: rows(400, 401), has_more: false, next_cursor: null },
      { sessions: rows(0, 200), has_more: true, next_cursor: 'new-cursor-1' },
      Promise.reject(new Error('connection changed during refresh')),
    ])

    await sessions.loadSessions()
    await sessions.loadMoreSessions()
    await sessions.loadMoreSessions()
    expect(await sessions.loadSessions()).toBe('failed')

    expect(sessions.sessionsList.value).toHaveLength(401)
    expect(sessions.sessionListError.value).toBe(true)
    expect(sessions.hasMore.value).toBe(false)
    errorLog.mockRestore()
  })

  it('retains the complete directory when a refresh returns a malformed result', async () => {
    const errorLog = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      const { call, sessions } = setup([
        { sessions: rows(0, 2), has_more: true, next_cursor: 'page-2' },
        { sessions: rows(2, 4), has_more: false },
      ])
      await sessions.loadSessions()
      await sessions.loadMoreSessions()
      const complete = sessions.sessionsList.value

      call.mockResolvedValueOnce(sessionsListResult({
        sessions: rows(100, 102), has_more: true, next_cursor: 'replacement-2',
      })).mockResolvedValueOnce({ sessions: [] })
      await sessions.loadSessions()

      expect(sessions.sessionsList.value).toBe(complete)
      expect(sessions.sessionsList.value.map(item => item.key)).toEqual(rows(0, 4).map(item => item.key))
      expect(sessions.sessionListError.value).toBe(true)
      expect(sessions.isLoading.value).toBe(false)
      expect(sessions.hasMore.value).toBe(false)
      expect(errorLog).toHaveBeenCalledWith(
        '[useSessions] session directory error:', 'sessions.list returned an invalid response',
      )
    } finally {
      errorLog.mockRestore()
    }
  })

  it('keeps the page and cursor retryable when an appended result is malformed', async () => {
    const errorLog = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      const { call, sessions } = setup([
        { sessions: rows(0, 2), has_more: true, next_cursor: 'page-2' },
      ])
      await sessions.loadSessions()
      const firstPage = sessions.sessionsList.value
      call.mockResolvedValueOnce({ sessions: [] })
      await sessions.loadMoreSessions()

      expect(sessions.sessionsList.value).toBe(firstPage)
      expect(sessions.hasMore.value).toBe(true)
      expect(sessions.loadMoreError.value).toBe(true)
      expect(sessions.isLoadingMore.value).toBe(false)

      call.mockResolvedValueOnce(sessionsListResult({ sessions: rows(2, 4), has_more: false }))
      await sessions.loadMoreSessions()
      expect(call).toHaveBeenLastCalledWith('sessions.list', {
        limit: 200, view: 'session-list-v1', includeTasks: false, cursor: 'page-2',
      }, expect.objectContaining({ signal: expect.any(AbortSignal) }))
      expect(sessions.sessionsList.value).toHaveLength(4)
      expect(sessions.hasMore.value).toBe(false)
      expect(sessions.loadMoreError.value).toBe(false)
    } finally {
      errorLog.mockRestore()
    }
  })

  it('discards an append from an old traversal when a concurrent refresh wins', async () => {
    const stalePage = deferred<SessionPageFixture>()
    const { call, sessions } = setup([
      { sessions: rows(0, 200), has_more: true, next_cursor: 'old-cursor-1' },
      { sessions: rows(200, 400), has_more: true, next_cursor: 'old-cursor-2' },
      stalePage.promise,
      { sessions: rows(0, 200), has_more: true, next_cursor: 'new-cursor-1' },
      { sessions: rows(200, 400), has_more: true, next_cursor: 'new-cursor-2' },
    ])

    await sessions.loadSessions()
    await sessions.loadMoreSessions()
    const append = sessions.loadMoreSessions()
    await vi.waitFor(() => expect(call).toHaveBeenCalledTimes(3))

    await sessions.loadSessions()
    stalePage.resolve({
      sessions: [{ key: 'agent:stale:webchat:session-400', title: 'Synthetic stale row' }],
      has_more: false,
      next_cursor: null,
    })
    await append

    expect(sessions.sessionsList.value).toHaveLength(400)
    expect(sessions.sessionsList.value.some(
      item => item.key.includes('stale'),
    )).toBe(false)
    expect(sessions.hasMore.value).toBe(true)
  })

  it('does not dispatch a refresh that became stale while waiting for connection', async () => {
    const connection = deferred<void>()
    const { rpc, call, sessions } = setup([
      { sessions: [{ key: 'agent:main:webchat:current', title: 'Current' }] },
    ])
    vi.mocked(rpc.ready)
      .mockReset()
      .mockReturnValueOnce(connection.promise)
      .mockResolvedValue(undefined)

    const staleRefresh = sessions.loadSessions()
    const currentRefresh = sessions.loadSessions()
    expect(await currentRefresh).toBe('applied')
    connection.resolve()
    expect(await staleRefresh).toBe('superseded')

    expect(call).toHaveBeenCalledTimes(1)
    expect(sessions.sessionsList.value.map(({ key, title }) => ({ key, title }))).toEqual([
      { key: 'agent:main:webchat:current', title: 'Current' },
    ])
  })

  it('never lets an older terminal snapshot clear a newer running task', async () => {
    const oldRead = deferred<SessionPageFixture>()
    const { call, sessions } = setup([
      oldRead.promise,
      { sessions: [{ key: 'agent:main:webchat:one', title: 'Successor task', runStatus: 'running' }] },
    ])
    const previous = sessions.loadSessions()
    await vi.waitFor(() => expect(call).toHaveBeenCalledOnce())
    expect(await sessions.loadSessions()).toBe('applied')
    oldRead.resolve({
      sessions: [{ key: 'agent:main:webchat:one', title: 'Completed predecessor', runStatus: 'done' }],
    })
    expect(await previous).toBe('superseded')
    expect(sessions.sessionsList.value[0]).toMatchObject({ title: 'Successor task', runStatus: 'running' })
    expect(sessions.sessionListError.value).toBe(false)
  })

  it('does not dispatch load-more after a refresh wins during connection wait', async () => {
    const connection = deferred<void>()
    const { rpc, call, sessions } = setup([
      { sessions: rows(0, 200), has_more: true, next_cursor: 'old-cursor' },
      { sessions: [{ key: 'agent:main:webchat:current', title: 'Current' }] },
    ])
    await sessions.loadSessions()
    vi.mocked(rpc.ready)
      .mockReset()
      .mockReturnValueOnce(connection.promise)
      .mockResolvedValue(undefined)

    const staleAppend = sessions.loadMoreSessions()
    const currentRefresh = sessions.loadSessions()
    await currentRefresh
    connection.resolve()
    await staleAppend

    expect(call).toHaveBeenCalledTimes(2)
    expect(sessions.sessionsList.value.map(({ key, title }) => ({ key, title }))).toEqual([
      { key: 'agent:main:webchat:current', title: 'Current' },
    ])
  })

  it('treats a response without page metadata as terminal', async () => {
    const legacyKeys = rows(0, 200).map(row => row.key)
    const { call, sessions } = setup([{ sessions: legacyKeys }])

    await sessions.loadSessions()
    await sessions.loadMoreSessions()

    expect(sessions.sessionsList.value.map(item => item.key)).toEqual(legacyKeys)
    expect(sessions.hasMore.value).toBe(false)
    expect(call).toHaveBeenCalledTimes(1)
  })

  it('stops when a server repeats the requested cursor', async () => {
    const { sessions } = setup([
      { sessions: rows(0, 200), has_more: true, next_cursor: 'cursor-1' },
      { sessions: rows(200, 201), has_more: true, next_cursor: 'cursor-1' },
    ])

    await sessions.loadSessions()
    await sessions.loadMoreSessions()

    expect(sessions.sessionsList.value).toHaveLength(201)
    expect(sessions.hasMore.value).toBe(false)
  })

  it('stops when a server cycles back to any cursor from the traversal', async () => {
    const { sessions } = setup([
      { sessions: rows(0, 200), has_more: true, next_cursor: 'cursor-1' },
      { sessions: rows(200, 400), has_more: true, next_cursor: 'cursor-2' },
      { sessions: rows(400, 401), has_more: true, next_cursor: 'cursor-1' },
    ])

    await sessions.loadSessions()
    await sessions.loadMoreSessions()
    await sessions.loadMoreSessions()

    expect(sessions.sessionsList.value).toHaveLength(401)
    expect(sessions.hasMore.value).toBe(false)
  })

  it('stops when a page advances its cursor without adding a unique session', async () => {
    const firstPage = rows(0, 200)
    const { call, sessions } = setup([
      { sessions: firstPage, has_more: true, next_cursor: 'cursor-1' },
      { sessions: firstPage, has_more: true, next_cursor: 'cursor-2' },
    ])

    await sessions.loadSessions()
    await sessions.loadMoreSessions()
    await sessions.loadMoreSessions()

    expect(sessions.sessionsList.value).toHaveLength(200)
    expect(sessions.hasMore.value).toBe(false)
    expect(call).toHaveBeenCalledTimes(2)
  })

  it('keeps the cursor available for an explicit retry after a page error', async () => {
    const errorLog = vi.spyOn(console, 'error').mockImplementation(() => {})
    const { sessions } = setup([
      { sessions: rows(0, 200), has_more: true, next_cursor: 'cursor-1' },
      Promise.reject(new Error('temporary failure')),
      { sessions: rows(200, 201), has_more: false, next_cursor: null },
    ])
    await sessions.loadSessions()

    await sessions.loadMoreSessions()
    expect(sessions.loadMoreError.value).toBe(true)
    expect(sessions.hasMore.value).toBe(true)

    await sessions.loadMoreSessions()
    expect(sessions.loadMoreError.value).toBe(false)
    expect(sessions.sessionsList.value).toHaveLength(201)
    errorLog.mockRestore()
  })

  it('keeps existing rows and the same retry cursor while logging redacted storage-busy details', async () => {
    const errorLog = vi.spyOn(console, 'error').mockImplementation(() => {})
    const error = Object.assign(new Error('private message must not be logged'), {
      code: 'STORAGE_BUSY', retry_after_ms: 100,
      details: {
        operation: 'session_titles', stage: 'permit',
        resource: 'session_storage_recovery_read_pool', waited_ms: 2000,
        session_id: 'private-session', params: { message: 'private message' },
      },
    })
    const { call, sessions } = setup([
      { sessions: rows(0, 2), has_more: true, next_cursor: 'same-cursor' },
      Promise.reject(error),
      { sessions: rows(2, 3), has_more: false, next_cursor: null },
    ])
    await sessions.loadSessions()
    const previous = sessions.sessionsList.value
    await sessions.loadMoreSessions()
    expect(sessions.sessionsList.value).toBe(previous)
    expect(sessions.loadMoreError.value).toBe(true)
    expect(sessions.hasMore.value).toBe(true)
    expect(call).toHaveBeenCalledTimes(2)
    expect(errorLog).toHaveBeenCalledExactlyOnceWith('[useSessions] session directory next-page error:', {
      code: 'STORAGE_BUSY', operation: 'session_titles', stage: 'permit',
      resource: 'session_storage_recovery_read_pool', waited_ms: 2000, retry_after_ms: 100,
    })
    await sessions.loadMoreSessions()
    expect(sessions.sessionsList.value).toHaveLength(3)
    expect(sessions.loadMoreError.value).toBe(false)
    expect(call).toHaveBeenCalledTimes(3)
    expect(call.mock.calls.slice(1).map(([, params]) => params?.cursor))
      .toEqual(['same-cursor', 'same-cursor'])
    errorLog.mockRestore()
  })

  it('discards a late append after refresh resets the traversal', async () => {
    const latePage = deferred<SessionPageFixture>()
    const { call, sessions } = setup([
      { sessions: rows(0, 200), has_more: true, next_cursor: 'cursor-1' },
      latePage.promise,
      { sessions: [{ key: 'agent:main:webchat:refreshed', title: 'Refreshed' }] },
    ])
    await sessions.loadSessions()

    const append = sessions.loadMoreSessions()
    await vi.waitFor(() => expect(call).toHaveBeenCalledTimes(2))
    await sessions.loadSessions()
    latePage.resolve({ sessions: rows(200, 201), has_more: false })
    await append

    expect(sessions.sessionsList.value.map(({ key, title }) => ({ key, title }))).toEqual([
      { key: 'agent:main:webchat:refreshed', title: 'Refreshed' },
    ])
  })
})
