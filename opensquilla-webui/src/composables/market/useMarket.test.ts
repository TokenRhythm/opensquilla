// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  listingLocaleKey,
  localizedListingField,
  marketFailureMessage,
  riskMarkerTone,
  useMarket,
} from '@/composables/market/useMarket'
import { SessionLifecycleError } from '@/modules/sessionLifecycle'
import type { MarketListingPayload, MarketResultData, MarketSearchRow } from '@/types/market'

// t4 pure-helper contract: locale collapse (ADR 0005), marker tones, and the
// single failure-message extractor every RPC path shares.

// t12-①: the detail-cache contract below drives useMarket through a mocked
// rpc store — vi.mock is file-scoped and does not affect the pure helpers.
const mocks = vi.hoisted(() => ({
  calls: [] as Array<{ method: string; params?: unknown }>,
  methods: [] as string[],
  handler: (_method: string, _params?: unknown): unknown => ({ ok: true, data: { success: true } }),
}))

// The composable takes its Adapter through `inject` in production; tests hand
// in this fake directly (v0.5.8 keeps the RPC store out of views/composables).
const marketCatalog = {
  supports: (name: string) => mocks.methods.includes(name),
  request: async <T,>(method: string, params?: Record<string, unknown>): Promise<T> => {
    mocks.calls.push({ method, params })
    return mocks.handler(method, params) as T
  },
  isLocalOwner: () => true,
}

const MARKET_METHODS_ALL = [
  'market.search',
  'market.info',
  'market.sources',
  'market.outdated',
  'market.install',
  'market.uninstall',
]

function infoEnvelope(id: string) {
  return {
    ok: true,
    data: {
      success: true,
      item: { id, kind: 'skill', name: `Detail ${id}`, summary: 'body' },
      data: [{ riskMarkers: [], installable: true }],
    },
  }
}

function infoCallCount(): number {
  return mocks.calls.filter(entry => entry.method === 'market.info').length
}

describe('listingLocaleKey', () => {
  it('collapses zh variants to the listing table key', () => {
    expect(listingLocaleKey('zh')).toBe('zh')
    expect(listingLocaleKey('zh-Hans')).toBe('zh')
    expect(listingLocaleKey('ZH_CN')).toBe('zh')
  })

  it('falls back to en for every other locale', () => {
    expect(listingLocaleKey('en')).toBe('en')
    expect(listingLocaleKey('fr-CA')).toBe('en')
    expect(listingLocaleKey('')).toBe('en')
  })
})

describe('localizedListingField', () => {
  const listing: MarketListingPayload = {
    id: 'demo.skill',
    kind: 'skill',
    name: 'Demo Skill',
    summary: 'English summary',
    i18n: { zh: { name: '演示技能' } },
  }

  it('prefers the i18n table for the current locale', () => {
    expect(localizedListingField(listing, 'name', 'zh-Hans')).toBe('演示技能')
  })

  it('falls back to the base field when a locale value is missing', () => {
    expect(localizedListingField(listing, 'summary', 'zh-Hans')).toBe('English summary')
    expect(localizedListingField(listing, 'name', 'de')).toBe('Demo Skill')
  })

  it('tolerates a missing payload', () => {
    expect(localizedListingField(null, 'name', 'en')).toBe('')
  })
})

describe('riskMarkerTone', () => {
  it('flags T3 install-time actions as danger and the rest as warn', () => {
    expect(riskMarkerTone('T3:download-install')).toBe('danger')
    expect(riskMarkerTone('t3:requires-download')).toBe('danger')
    expect(riskMarkerTone('T1:visibility')).toBe('warn')
    expect(riskMarkerTone('unknown-marker')).toBe('warn')
  })
})

describe('marketFailureMessage', () => {
  it('uses the first blocking diagnostic', () => {
    const data: MarketResultData = {
      success: false,
      message: 'generic',
      diagnostics: [
        { code: 'A', severity: 'warning', blocking: false, message: 'soft note' },
        { code: 'B', severity: 'error', blocking: true, message: 'hard failure' },
      ],
    }
    expect(marketFailureMessage(data)).toBe('hard failure')
  })

  it('falls back to any diagnostic, then the message, then a constant', () => {
    expect(
      marketFailureMessage({
        diagnostics: [{ code: 'A', severity: 'error', blocking: false, message: 'only note' }],
      }),
    ).toBe('only note')
    expect(marketFailureMessage({ message: 'plain refusal' })).toBe('plain refusal')
    expect(marketFailureMessage({})).toBe('The market request failed.')
    expect(marketFailureMessage(undefined)).toBe('The market request failed.')
  })
})

// t12-①: market.info detail cache — one round-trip per listing id until a
// mutation invalidates it, in-flight opens merge, failures never cache.
describe('useMarket info cache', () => {
  beforeEach(() => {
    mocks.calls = []
    mocks.methods = [...MARKET_METHODS_ALL]
    mocks.handler = (method: string, params?: unknown) => {
      if (method === 'market.info') {
        const listingId = (params as { listingId?: string } | undefined)?.listingId ?? ''
        return infoEnvelope(listingId)
      }
      return { ok: true, data: { success: true } }
    }
  })

  it('serves a repeated open of the same listing from cache with one request', async () => {
    const market = useMarket(marketCatalog)
    await market.openInfo('demo.alpha')
    await market.openInfo('demo.alpha')

    expect(infoCallCount()).toBe(1)
    expect(market.infoListing.value?.id).toBe('demo.alpha')
    expect(market.infoError.value).toBeNull()
  })

  it('fills the drawer synchronously on a cache hit', async () => {
    const market = useMarket(marketCatalog)
    await market.openInfo('demo.alpha')
    market.closeInfo()
    expect(market.infoListing.value).toBeNull()

    // Cache branch runs before the first await, so no microtask is needed.
    const pending = market.openInfo('demo.alpha')
    expect(market.infoListing.value?.id).toBe('demo.alpha')
    expect(market.infoLoading.value).toBe(false)
    await pending
    expect(infoCallCount()).toBe(1)
  })

  it('merges concurrent opens of the same id onto one in-flight request', async () => {
    const market = useMarket(marketCatalog)
    await Promise.all([market.openInfo('demo.alpha'), market.openInfo('demo.alpha')])

    expect(infoCallCount()).toBe(1)
    expect(market.infoListing.value?.id).toBe('demo.alpha')
  })

  it('keeps separate cache entries per listing id', async () => {
    const market = useMarket(marketCatalog)
    await market.openInfo('demo.alpha')
    await market.openInfo('demo.beta')
    expect(market.infoListing.value?.id).toBe('demo.beta')

    await market.openInfo('demo.alpha')
    expect(market.infoListing.value?.id).toBe('demo.alpha')
    expect(infoCallCount()).toBe(2)
  })

  it('does not cache failures, so a retry re-fetches', async () => {
    let attempts = 0
    mocks.handler = (method: string, params?: unknown) => {
      if (method === 'market.info') {
        attempts += 1
        if (attempts === 1) {
          return { ok: true, data: { success: false, message: 'catalog busy' } }
        }
        const listingId = (params as { listingId?: string } | undefined)?.listingId ?? ''
        return infoEnvelope(listingId)
      }
      return { ok: true, data: { success: true } }
    }
    const market = useMarket(marketCatalog)

    await market.openInfo('demo.alpha')
    expect(market.infoError.value).toBe('catalog busy')
    expect(market.infoListing.value).toBeNull()

    await market.openInfo('demo.alpha')
    expect(market.infoError.value).toBeNull()
    expect(market.infoListing.value?.id).toBe('demo.alpha')
    expect(infoCallCount()).toBe(2)
  })

  it('drops the cache entry after a successful install and tracks the session install', async () => {
    const market = useMarket(marketCatalog)
    await market.openInfo('demo.alpha')
    expect(infoCallCount()).toBe(1)
    expect(market.hasSessionInstalls.value).toBe(false)

    const result: MarketResultData | null = await market.attemptInstall('demo.alpha', true)
    expect(result?.success).toBe(true)
    expect(market.hasSessionInstalls.value).toBe(true)

    await market.openInfo('demo.alpha')
    expect(infoCallCount()).toBe(2)
  })

  it('drops the cache entry and the session mark after a successful uninstall', async () => {
    const market = useMarket(marketCatalog)
    await market.openInfo('demo.alpha')
    await market.attemptInstall('demo.alpha', true)
    await market.openInfo('demo.alpha')
    expect(infoCallCount()).toBe(2)

    const result = await market.attemptUninstall('demo.alpha')
    expect(result?.success).toBe(true)
    expect(market.hasSessionInstalls.value).toBe(false)

    await market.openInfo('demo.alpha')
    expect(infoCallCount()).toBe(3)
  })
})

// SPEC-008 (t5): installed badge over agents.list, activation recording on
// install/uninstall, and the sessions.create chat entry.
const agentMocks = vi.hoisted(() => ({
  agents: [] as Array<{ id: string }>,
  listCalls: 0,
}))

const fakeAgentCatalog = {
  list: async () => {
    agentMocks.listCalls += 1
    return agentMocks.agents
  },
}

const sessionMocks = vi.hoisted(() => ({
  calls: [] as Array<Record<string, unknown>>,
  error: null as Error | null,
  result: { key: 'agent:demo-code-reviewer:webchat:abcd1234', sessionId: 'sess-1' },
}))

const fakeSessionLifecycle = {
  create: async (request?: Record<string, unknown>) => {
    sessionMocks.calls.push(request ?? {})
    if (sessionMocks.error) throw sessionMocks.error
    return sessionMocks.result
  },
}

const EXPERT_ROW: MarketSearchRow = {
  id: 'expert.demo.code-reviewer',
  kind: 'expert',
  name: 'Code Reviewer',
  summary: 'Reviews code',
  tags: [],
  version: '1.0.0',
  adapter: 'demo',
  installable: true,
}

// SPEC-008 §3.1 canonical wire: extra.members is the PARSED array emitted by
// the source adapter (_members_of), never the raw column string.
const TEAM_MEMBERS = [
  { ref: 'demo-lead', role: 'lead', name: 'Demo Lead', profession: 'Delivery',
    prompt_file: '/agents/demo-lead.md' },
  { ref: 'demo-dev', role: 'worker', name: 'Demo Dev', profession: 'Developer',
    prompt_file: '/agents/demo-dev.md' },
]

const TEAM_ROW: MarketSearchRow = {
  id: 'team.demo-squad',
  kind: 'team',
  name: 'Demo Squad',
  summary: 'A demo team',
  tags: [],
  version: '1.0.0',
  adapter: 'demo',
  installable: true,
}

function teamInfoEnvelope() {
  return {
    ok: true,
    data: {
      success: true,
      item: {
        id: TEAM_ROW.id,
        kind: 'team',
        name: TEAM_ROW.name,
        summary: TEAM_ROW.summary,
        extra: { members: TEAM_MEMBERS, member_count: 2, missing_skills: ['demo.deploy'] },
      },
      data: [{ riskMarkers: [], installable: true }],
    },
  }
}

describe('useMarket SPEC-008 activation surface', () => {
  beforeEach(() => {
    mocks.calls = []
    mocks.methods = [...MARKET_METHODS_ALL]
    mocks.handler = (method: string, params?: unknown) => {
      if (method === 'market.info') {
        const listingId = (params as { listingId?: string } | undefined)?.listingId ?? ''
        if (listingId === TEAM_ROW.id) return teamInfoEnvelope()
        return infoEnvelope(listingId)
      }
      return { ok: true, data: { success: true } }
    }
    agentMocks.agents = []
    agentMocks.listCalls = 0
    sessionMocks.calls = []
    sessionMocks.error = null
  })

  it('marks an expert installed only when its normalized id is in agents.list', async () => {
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    expect(market.isListingInstalled(EXPERT_ROW)).toBe(false)

    agentMocks.agents = [{ id: 'demo-code-reviewer' }]
    await market.refreshAgents()
    expect(market.isListingInstalled(EXPERT_ROW)).toBe(true)

    agentMocks.agents = [{ id: 'someone-else' }]
    await market.refreshAgents()
    expect(market.isListingInstalled(EXPERT_ROW)).toBe(false)
  })

  it('never badges skill/plugin rows through the agent surface', async () => {
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    agentMocks.agents = [{ id: 'demo-alpha' }]
    await market.refreshAgents()
    const skillRow: MarketSearchRow = { ...EXPERT_ROW, id: 'demo.alpha', kind: 'skill' }
    expect(market.isListingInstalled(skillRow)).toBe(false)
  })

  it('requires the whole team roster for the installed badge', async () => {
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await market.openInfo(TEAM_ROW.id)

    agentMocks.agents = [{ id: 'demo-lead' }]
    await market.refreshAgents()
    expect(market.isListingInstalled(TEAM_ROW)).toBe(false)

    agentMocks.agents = [{ id: 'demo-lead' }, { id: 'demo-dev' }]
    await market.refreshAgents()
    expect(market.isListingInstalled(TEAM_ROW)).toBe(true)
  })

  it('records the activation block on install and refreshes agents.list', async () => {
    mocks.handler = (method: string) => {
      if (method === 'market.install') {
        return {
          ok: true,
          data: {
            success: true,
            // §9.1: nested block, members-first/lead-last order.
            activation: {
              agentIds: ['demo-dev', 'demo-lead'],
              leadAgentId: 'demo-lead',
              memberAgentIds: ['demo-dev'],
              missingSkills: ['demo.deploy'],
              personaWarnings: [],
            },
          },
        }
      }
      return { ok: true, data: { success: true } }
    }
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    const result = await market.attemptInstall(TEAM_ROW.id, false)
    expect(result?.success).toBe(true)

    expect(market.activations.value[TEAM_ROW.id]).toMatchObject({
      agentIds: ['demo-dev', 'demo-lead'],
      leadAgentId: 'demo-lead',
    })
    expect(market.missingSkillsFor(TEAM_ROW)).toEqual(['demo.deploy'])
    // The install path re-reads agents.list (hot-mount visibility).
    await vi.waitFor(() => expect(agentMocks.listCalls).toBeGreaterThan(0))
    // Session signal alone badges the listing even before agents.list answers.
    expect(market.isListingInstalled(TEAM_ROW)).toBe(true)
  })

  it('clears the activation record on uninstall', async () => {
    mocks.handler = (method: string) => {
      if (method === 'market.install') {
        return {
          ok: true,
          data: {
            success: true,
            activation: { agentIds: ['demo-code-reviewer'], missingSkills: [], personaWarnings: [] },
          },
        }
      }
      return { ok: true, data: { success: true } }
    }
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await market.attemptInstall(EXPERT_ROW.id, false)
    expect(market.activations.value[EXPERT_ROW.id]).toBeDefined()

    // The backend deleted the agent; agents.list no longer reports it.
    agentMocks.agents = []
    await market.attemptUninstall(EXPERT_ROW.id)
    await market.refreshAgents()
    expect(market.activations.value[EXPERT_ROW.id]).toBeUndefined()
    expect(market.isListingInstalled(EXPERT_ROW)).toBe(false)
  })

  it('reads missing skills from the info payload when no activation exists', async () => {
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    expect(market.missingSkillsFor(TEAM_ROW)).toEqual([])
    await market.openInfo(TEAM_ROW.id)
    expect(market.missingSkillsFor(TEAM_ROW)).toEqual(['demo.deploy'])
  })

  it('starts a webchat session with the expert agent and returns the key', async () => {
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    const result = await market.startConversation(EXPERT_ROW, 'Code Reviewer')
    expect(result).toEqual({ ok: true, key: sessionMocks.result.key })
    expect(sessionMocks.calls).toEqual([
      { agentId: 'demo-code-reviewer', kind: 'webchat', title: 'Code Reviewer' },
    ])
  })

  it('starts the chat with the team lead from the cached roster', async () => {
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await market.openInfo(TEAM_ROW.id)
    const result = await market.startConversation(TEAM_ROW)
    expect(result.ok).toBe(true)
    expect(sessionMocks.calls[0]).toMatchObject({ agentId: 'demo-lead', kind: 'webchat' })
  })

  it('prefers the activation lead over the cached roster', async () => {
    mocks.handler = (method: string) => {
      if (method === 'market.install') {
        return {
          ok: true,
          data: {
            success: true,
            activation: {
              agentIds: ['demo-dev', 'demo-lead'],
              leadAgentId: 'demo-lead',
              memberAgentIds: ['demo-dev'],
              missingSkills: [],
              personaWarnings: [],
            },
          },
        }
      }
      return { ok: true, data: { success: true } }
    }
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await market.attemptInstall(TEAM_ROW.id, false)
    expect(market.conversationAgentId(TEAM_ROW)).toBe('demo-lead')
  })

  it('maps lifecycle errors to semantic codes', async () => {
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    sessionMocks.error = new SessionLifecycleError('not-found', 'Agent not found')
    const result = await market.startConversation(EXPERT_ROW)
    expect(result).toMatchObject({ ok: false, code: 'not-found' })

    sessionMocks.error = new Error('workspace unavailable')
    const generic = await market.startConversation(EXPERT_ROW)
    expect(generic).toMatchObject({ ok: false, code: 'unavailable' })
    expect(market.chatBusyByListing.value[EXPERT_ROW.id]).toBeUndefined()
  })

  it('refuses chat without a lifecycle seam or a resolved team lead', async () => {
    const noLifecycle = useMarket(marketCatalog, fakeAgentCatalog, null)
    expect(await noLifecycle.startConversation(EXPERT_ROW)).toMatchObject({
      ok: false,
      code: 'unsupported',
    })

    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    // Team lead unknown: no info cached, no activation recorded.
    expect(await market.startConversation(TEAM_ROW)).toMatchObject({ ok: false, code: 'invalid' })
    expect(sessionMocks.calls).toHaveLength(0)
  })
})
