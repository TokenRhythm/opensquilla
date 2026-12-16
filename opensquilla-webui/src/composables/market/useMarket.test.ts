// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  listingLocaleKey,
  localizedListingField,
  localizedListingTitle,
  marketFailureMessage,
  riskMarkerTone,
  useMarket,
  MARKET_METHODS,
  MARKET_ACTIVATIONS_STORAGE_KEY,
  loadPersistedActivations,
  savePersistedActivations,
} from '@/composables/market/useMarket'
import { SessionLifecycleError } from '@/modules/sessionLifecycle'
import type { MarketListingPayload, MarketResultData, MarketSearchRow } from '@/types/market'

// Pure-helper contract: locale collapse (ADR 0005), marker tones, and the
// single failure-message extractor every RPC path shares.

// The detail-cache contract below drives useMarket through the fake Adapter
// handed in directly; the pure helpers above are exercised without it.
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

describe('localizedListingTitle (profession-first expert/team title)', () => {
  const expert: MarketListingPayload = {
    id: 'expert.demo.ui-designer',
    kind: 'expert',
    name: 'Pixel Kid',
    summary: 'Designs demo interfaces',
    i18n: {
      en: { name: 'Pixel Kid', profession: 'UI Designer' },
      zh: { name: '像素君', profession: 'UI设计师' },
    },
  }

  it('prefers the localized profession for experts', () => {
    expect(localizedListingTitle(expert, 'zh-Hans')).toBe('UI设计师')
    expect(localizedListingTitle(expert, 'ZH_CN')).toBe('UI设计师')
    expect(localizedListingTitle(expert, 'en')).toBe('UI Designer')
  })

  it('prefers the curated profession for team rows', () => {
    const team: MarketListingPayload = {
      ...expert,
      id: 'team.demo-squad',
      kind: 'team',
      name: 'Believe in Light',
      i18n: {
        en: { name: 'Believe in Light', profession: 'Optical Module Chain Signal Monitoring Team' },
        zh: { name: '相信光么', profession: '光模块产业链信号监控专家团' },
      },
    }
    expect(localizedListingTitle(team, 'zh-Hans')).toBe('光模块产业链信号监控专家团')
    expect(localizedListingTitle(team, 'en')).toBe('Optical Module Chain Signal Monitoring Team')
  })

  it('falls back to the persona name when the profession is missing', () => {
    const noProf: MarketListingPayload = { ...expert, i18n: { zh: { name: '像素君' } } }
    expect(localizedListingTitle(noProf, 'zh-Hans')).toBe('像素君')
    expect(localizedListingTitle(noProf, 'en')).toBe('Pixel Kid')
  })

  it('keeps name titles for skill/plugin kinds', () => {
    const skill: MarketListingPayload = {
      ...expert,
      id: 'skill.demo-tool',
      kind: 'skill',
      name: 'demo-tool',
      i18n: { zh: { profession: '浏览器操作' } },
    }
    expect(localizedListingTitle(skill, 'zh-Hans')).toBe('demo-tool')
    const plugin: MarketListingPayload = {
      ...expert,
      id: 'plugin.demo-tool',
      kind: 'plugin',
      name: 'demo-plugin',
      i18n: { zh: { profession: '插件职能' } },
    }
    expect(localizedListingTitle(plugin, 'zh-Hans')).toBe('demo-plugin')
  })

  it('tolerates a missing payload', () => {
    expect(localizedListingTitle(null, 'zh-Hans')).toBe('')
  })
})

describe('localizedListingField on search rows (ADR 0005)', () => {
  const row: MarketSearchRow = {
    id: 'expert.demo.code-reviewer',
    kind: 'expert',
    name: 'Code Reviewer',
    summary: 'Reviews code against the team conventions',
    tags: ['demo'],
    version: '1.0.0',
    adapter: 'bundled',
    installable: true,
    i18n: { zh: { name: '代码审查员', summary: '按团队约定审查代码' } },
  }

  it('localizes a search row name/summary under zh variants', () => {
    expect(localizedListingField(row, 'name', 'zh-Hans')).toBe('代码审查员')
    expect(localizedListingField(row, 'summary', 'ZH_CN')).toBe('按团队约定审查代码')
  })

  it('falls back to the base fields under en', () => {
    expect(localizedListingField(row, 'name', 'en')).toBe('Code Reviewer')
    expect(localizedListingField(row, 'summary', 'en')).toBe('Reviews code against the team conventions')
  })

  it('keeps the slug name when only the summary is translated (bundled skill)', () => {
    const skill: MarketSearchRow = {
      id: 'skill.browser-use',
      kind: 'skill',
      name: 'browser-use',
      summary: 'Operate and verify webpages in the sidebar.',
      tags: [],
      version: '',
      adapter: 'bundled',
      installable: true,
      i18n: { zh: { summary: '在侧边栏中操作并验证网页。' } },
    }
    expect(localizedListingField(skill, 'summary', 'zh-Hans')).toBe('在侧边栏中操作并验证网页。')
    expect(localizedListingField(skill, 'name', 'zh-Hans')).toBe('browser-use')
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

// market.info detail cache — one round-trip per listing id until a
// mutation invalidates it, in-flight opens merge, failures never cache.
describe('useMarket info cache', () => {
  beforeEach(() => {
    mocks.calls = []
    mocks.methods = [...MARKET_METHODS]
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

// SPEC-008: installed badge over agents.list, activation recording on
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
    mocks.methods = [...MARKET_METHODS]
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
    // Persistence tests share localStorage; isolate every case.
    localStorage.clear()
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

// 缺陷①回归 (m04302): a skill install used to render no badge and no uninstall
// control because the installed predicate gated on kind BEFORE every signal.
// The registry lock snapshot (`market.outdated.installed`) is kind-agnostic and
// is the daemon's own install ledger, so it must badge skill rows too.
describe('useMarket installed snapshot (market.outdated.installed)', () => {
  const SKILL_ROW: MarketSearchRow = {
    ...EXPERT_ROW,
    id: 'demo.alpha',
    kind: 'skill',
    name: 'Demo Alpha',
  }

  function snapshotHandler(installed: unknown, outdated: unknown[] = []) {
    return (method: string) => {
      if (method === 'market.outdated') {
        return { ok: true, data: { success: true, data: outdated, installed } }
      }
      return { ok: true, data: { success: true } }
    }
  }

  beforeEach(() => {
    mocks.calls = []
    mocks.methods = [...MARKET_METHODS]
    mocks.handler = snapshotHandler([])
    agentMocks.agents = []
    agentMocks.listCalls = 0
    sessionMocks.calls = []
    sessionMocks.error = null
    localStorage.clear()
  })

  it('badges a skill row from the lock snapshot alone (no agent roster)', async () => {
    mocks.handler = snapshotHandler([
      { listingId: 'demo.alpha', kind: 'skill', installId: 'inst-1', name: 'Demo Alpha' },
    ])
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    expect(market.isListingInstalled(SKILL_ROW)).toBe(false)

    await market.refreshOutdated()

    expect(market.isListingInstalled(SKILL_ROW)).toBe(true)
    expect(market.installedByListing.value['demo.alpha']?.installId).toBe('inst-1')
  })

  it('retires the badge + installId when the snapshot drops the listing', async () => {
    mocks.handler = snapshotHandler([{ listingId: 'demo.alpha', installId: 'inst-1' }])
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await market.refreshOutdated()
    expect(market.isListingInstalled(SKILL_ROW)).toBe(true)

    // Uninstall (here or in another client) rewrites the registry ledger.
    mocks.handler = snapshotHandler([])
    await market.refreshOutdated()

    expect(market.isListingInstalled(SKILL_ROW)).toBe(false)
    expect(market.installedByListing.value['demo.alpha']).toBeUndefined()
  })

  it('keeps a metadata-only install badged (no files, still locked)', async () => {
    mocks.handler = snapshotHandler([
      { listingId: 'demo.alpha', kind: 'skill', installId: 'inst-1', metadataOnly: true },
    ])
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await market.refreshOutdated()

    expect(market.isListingInstalled(SKILL_ROW)).toBe(true)
    expect(market.installedByListing.value['demo.alpha']?.metadataOnly).toBe(true)
  })

  it('short-circuits a fresh session install even when the snapshot lags', async () => {
    // Install succeeds but the follow-up market.outdated still predates it.
    mocks.handler = snapshotHandler([])
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)

    const result = await market.attemptInstall('demo.alpha', false)

    expect(result?.success).toBe(true)
    expect(market.isListingInstalled(SKILL_ROW)).toBe(true)
  })

  it('forgets the badge after a successful uninstall without a snapshot refresh', async () => {
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await market.attemptInstall('demo.alpha', false)
    expect(market.isListingInstalled(SKILL_ROW)).toBe(true)

    await market.attemptUninstall('demo.alpha', 'inst-1')

    expect(market.isListingInstalled(SKILL_ROW)).toBe(false)
  })

  it('prefers the lock snapshot over a partial expert/team roster', async () => {
    mocks.handler = snapshotHandler([{ listingId: TEAM_ROW.id, kind: 'team' }])
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    // Roster proof is incomplete: only the lead is registered.
    agentMocks.agents = [{ id: 'demo-lead' }]
    await market.refreshAgents()
    expect(market.isListingInstalled(TEAM_ROW)).toBe(false)

    await market.refreshOutdated()

    expect(market.isListingInstalled(TEAM_ROW)).toBe(true)
  })

  it('never invents a badge when the daemon predates the snapshot field', async () => {
    // Legacy envelope: no `installed` key at all -> skill rows stay unbadged,
    // the expert/team roster proof keeps working exactly as before.
    mocks.handler = (method: string) => {
      if (method === 'market.outdated') return { ok: true, data: { success: true, data: [] } }
      return { ok: true, data: { success: true } }
    }
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    agentMocks.agents = [{ id: 'demo-code-reviewer' }]
    await market.refreshAgents()
    await market.refreshOutdated()

    expect(market.isListingInstalled(SKILL_ROW)).toBe(false)
    expect(market.isListingInstalled(EXPERT_ROW)).toBe(true)
    expect(market.installedByListing.value).toEqual({})
  })

  it('keeps the last known ledger when the refresh fails', async () => {
    mocks.handler = snapshotHandler([{ listingId: 'demo.alpha', installId: 'inst-1' }])
    const market = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await market.refreshOutdated()

    mocks.handler = () => {
      throw new Error('gateway down')
    }
    await market.refreshOutdated()

    expect(market.isListingInstalled(SKILL_ROW)).toBe(true)
  })
})

// The team roster/lead must survive a page reload. The slim search row
// carries no extra.members and the info cache is lazy, so the activation map is
// persisted to localStorage and re-hydrated by a fresh composable instance. The
// installed badge still cross-checks the live agents.list, so an uninstall
// elsewhere (or a partial roster) retires the badge even with a persisted map.
const TEAM_ACTIVATION = {
  agentIds: ['demo-dev', 'demo-lead'],
  leadAgentId: 'demo-lead',
  memberAgentIds: ['demo-dev'],
  missingSkills: ['demo.deploy'],
  personaWarnings: [],
}

function installActivationHandler(block: Record<string, unknown>) {
  return (method: string) => {
    if (method === 'market.install') {
      return { ok: true, data: { success: true, activation: block } }
    }
    return { ok: true, data: { success: true } }
  }
}

describe('useMarket activation persistence across reload', () => {
  beforeEach(() => {
    mocks.calls = []
    mocks.methods = [...MARKET_METHODS]
    mocks.handler = installActivationHandler(TEAM_ACTIVATION)
    agentMocks.agents = []
    agentMocks.listCalls = 0
    sessionMocks.calls = []
    sessionMocks.error = null
    localStorage.clear()
  })

  it('keeps the team installed badge + chat lead after a reload (no drawer opened)', async () => {
    // Session A installs the team; the activation map is persisted.
    const a = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await a.attemptInstall(TEAM_ROW.id, false)
    expect(localStorage.getItem(MARKET_ACTIVATIONS_STORAGE_KEY)).toBeTruthy()

    // Session B = a fresh page load: new instance, full roster registered, and
    // crucially NO openInfo — the roster must come from persisted storage.
    agentMocks.agents = [{ id: 'demo-dev' }, { id: 'demo-lead' }]
    const b = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await b.refreshAgents()
    expect(b.isListingInstalled(TEAM_ROW)).toBe(true)
    expect(b.conversationAgentId(TEAM_ROW)).toBe('demo-lead')
    expect(b.missingSkillsFor(TEAM_ROW)).toEqual(['demo.deploy'])
    // The slim row alone (no info cache) still resolves the roster.
    expect(infoCallCount()).toBe(0)
  })

  it('keeps the expert installed badge after a reload (no regression)', async () => {
    mocks.handler = installActivationHandler({
      agentIds: ['demo-code-reviewer'],
      missingSkills: [],
      personaWarnings: [],
    })
    const a = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await a.attemptInstall(EXPERT_ROW.id, false)

    agentMocks.agents = [{ id: 'demo-code-reviewer' }]
    const b = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await b.refreshAgents()
    expect(b.isListingInstalled(EXPERT_ROW)).toBe(true)
    expect(b.conversationAgentId(EXPERT_ROW)).toBe('demo-code-reviewer')
  })

  it('drops the team badge after uninstall + reload (persisted map cleared)', async () => {
    const a = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await a.attemptInstall(TEAM_ROW.id, false)
    agentMocks.agents = []
    await a.attemptUninstall(TEAM_ROW.id)
    // Uninstall removes the persisted entry entirely.
    expect(localStorage.getItem(MARKET_ACTIVATIONS_STORAGE_KEY)).toBeNull()

    // Even with the roster still registered elsewhere, a fresh load has no
    // activation record and no session signal -> no badge.
    agentMocks.agents = [{ id: 'demo-dev' }, { id: 'demo-lead' }]
    const b = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await b.refreshAgents()
    expect(b.isListingInstalled(TEAM_ROW)).toBe(false)
    expect(b.conversationAgentId(TEAM_ROW)).toBe('')
  })

  it('cross-checks the live agents.list: a partial roster retires the badge despite persistence', async () => {
    const a = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await a.attemptInstall(TEAM_ROW.id, false)

    // Uninstall elsewhere removed one member; the persisted map still lists both.
    agentMocks.agents = [{ id: 'demo-lead' }]
    const b = useMarket(marketCatalog, fakeAgentCatalog, fakeSessionLifecycle)
    await b.refreshAgents()
    expect(b.isListingInstalled(TEAM_ROW)).toBe(false)

    // Full roster restored -> badge returns without any new install.
    agentMocks.agents = [{ id: 'demo-dev' }, { id: 'demo-lead' }]
    await b.refreshAgents()
    expect(b.isListingInstalled(TEAM_ROW)).toBe(true)
  })

  it('ignores malformed persisted storage and invalid entries', () => {
    localStorage.setItem(MARKET_ACTIVATIONS_STORAGE_KEY, '{not json')
    expect(loadPersistedActivations()).toEqual({})

    localStorage.setItem(MARKET_ACTIVATIONS_STORAGE_KEY, JSON.stringify([1, 2]))
    expect(loadPersistedActivations()).toEqual({})

    localStorage.setItem(MARKET_ACTIVATIONS_STORAGE_KEY, JSON.stringify({
      'team.bad': { agentIds: [] }, // no agents -> dropped by the §9.1 gate
      'team.ok': TEAM_ACTIVATION,
      'team.null': null,
    }))
    const map = loadPersistedActivations()
    expect(Object.keys(map)).toEqual(['team.ok'])
    expect(map['team.ok'].leadAgentId).toBe('demo-lead')
  })

  it('removes the storage key when the persisted map empties', () => {
    savePersistedActivations({ 'team.demo-squad': TEAM_ACTIVATION })
    expect(localStorage.getItem(MARKET_ACTIVATIONS_STORAGE_KEY)).toBeTruthy()
    savePersistedActivations({})
    expect(localStorage.getItem(MARKET_ACTIVATIONS_STORAGE_KEY)).toBeNull()
  })
})
