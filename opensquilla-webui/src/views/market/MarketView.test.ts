// @vitest-environment happy-dom
import { createApp, nextTick } from 'vue'
import { AGENT_CATALOG_KEY } from '@/modules/agentCatalog'
import { MARKET_CATALOG_KEY } from '@/modules/marketCatalog'
import { SESSION_LIFECYCLE_KEY, SessionLifecycleError, type SessionLifecycle } from '@/modules/sessionLifecycle'
import { createI18n } from 'vue-i18n'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import MarketView from '@/views/market/MarketView.vue'
import viewSource from '@/views/market/MarketView.vue?raw'
import { MARKET_METHODS } from '@/composables/market/useMarket'
import { RECENT_SUMMONS_STORAGE_KEY } from '@/composables/chat/useExpertRecentSummons'
import en from '@/locales/en.json'
import zhHans from '@/locales/zh-Hans.json'
import type { MarketSearchRow } from '@/types/market'

// View contract: the market panel drives browse/search/detail/install/
// uninstall over the existing `market.*` RPC methods only (mocked transport,
// no new HTTP surface), including the CLI exit-3 risk gate and the uninstall
// double-confirmation.

// Single source of method names: the facade's MARKET_METHODS.

const mocks = vi.hoisted(() => ({
  calls: [] as Array<{ method: string; params?: unknown }>,
  methods: [] as string[],
  handler: (_method: string, _params?: unknown): unknown => ({ ok: true, data: {} }),
  confirm: vi.fn(async (_options: unknown) => true),
  pushToast: vi.fn(),
  owner: { value: true },
  routerPush: vi.fn(async (_location: unknown) => undefined),
  // Board deep links (`/market?kind=…`) are read through `useRoute`; tests set
  // this object to simulate a hand-off from the chat expert picker.
  routeQuery: {} as Record<string, string>,
  agents: { value: [] as Array<{ id: string }> },
  agentListCalls: { value: 0 },
  sessionCreate: vi.fn(async (_request: unknown) => ({
    key: 'agent:demo-code-reviewer:webchat:cafe1234',
    sessionId: 'sess-demo',
  })),
}))

// v0.5.8 RPC architecture: the view (and its composable) only see the Market
// Adapter; the composition root provides it, so the test provides a fake.
const marketCatalog = {
  supports: (name: string) => mocks.methods.includes(name),
  isLocalOwner: () => mocks.owner.value,
  request: async <T,>(method: string, params?: Record<string, unknown>): Promise<T> => {
    mocks.calls.push({ method, params })
    return mocks.handler(method, params) as T
  },
}

vi.mock('@/composables/useConfirm', () => ({
  useConfirm: () => ({ confirm: mocks.confirm }),
}))

vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({ pushToast: mocks.pushToast }),
}))

// SPEC-008 §9 chat entry navigates via useRouter; the view is mounted without a
// real router, so the composition seam is mocked (same pattern as ChannelsView).
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: mocks.routerPush }),
  useRoute: () => ({ query: mocks.routeQuery }),
}))

const agentCatalog = {
  list: async () => {
    mocks.agentListCalls.value += 1
    return mocks.agents.value
  },
}

const sessionLifecycle = {
  create: (request: unknown) => mocks.sessionCreate(request),
} as unknown as SessionLifecycle

const alpha: MarketSearchRow = {
  id: 'demo.alpha',
  kind: 'skill',
  name: 'Alpha Helper',
  summary: 'A first listing',
  tags: ['demo'],
  version: '1.0.0',
  adapter: 'tap',
  installable: true,
}

const beta: MarketSearchRow = {
  id: 'demo.beta',
  kind: 'plugin',
  name: 'Beta Plugin',
  summary: 'A second listing',
  tags: [],
  version: '',
  adapter: 'tap',
  installable: true,
}

function envelopeRows() {
  return { ok: true, data: { success: true, data: [alpha, beta], total: 2 } }
}

const INFO_ENVELOPE = {
  ok: true,
  data: {
    success: true,
    item: { ...alpha, source: { adapter: 'tap', identifier: 'demo.alpha' } },
    data: [{
      riskMarkers: ['T3:download-install'],
      installable: true,
      sourceResolution: { source: 'tap', identifier: 'demo.alpha' },
    }],
  },
}

const SOURCES_ENVELOPE = {
  ok: true,
  data: {
    success: true,
    data: [{ adapter: 'bundled', id: 'builtin', detail: '', registered: true, available: true }],
    item: { lastBuild: '2026-11-01T00:00:00Z', listings: 2 },
  },
}

function defaultHandler(method: string, params?: unknown): unknown {
  switch (method) {
    case 'market.search':
      return envelopeRows()
    case 'market.info':
      return INFO_ENVELOPE
    case 'market.sources':
      return SOURCES_ENVELOPE
    case 'market.outdated':
      return { ok: true, data: { success: true, data: [] } }
    default:
      void params
      return { ok: true, data: { success: true } }
  }
}

let host: HTMLDivElement | null = null
let app: ReturnType<typeof createApp> | null = null

function mountView(locale = 'en'): HTMLDivElement {
  const i18n = createI18n({ legacy: false, locale, messages: { en, 'zh-Hans': zhHans } })
  host = document.createElement('div')
  document.body.appendChild(host)
  app = createApp(MarketView)
  app.use(i18n)
  app.provide(MARKET_CATALOG_KEY, marketCatalog)
  app.provide(AGENT_CATALOG_KEY, agentCatalog)
  app.provide(SESSION_LIFECYCLE_KEY, sessionLifecycle)
  app.mount(host)
  return host
}

function flushPromises(): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, 0))
}

async function settle(): Promise<void> {
  for (let pass = 0; pass < 4; pass += 1) {
    await flushPromises()
    await nextTick()
  }
}

function click(el: Element | null | undefined): void {
  if (!(el instanceof HTMLElement)) throw new Error('target element missing')
  el.dispatchEvent(new MouseEvent('click', { bubbles: true }))
}

function installCalls(): Array<{ method: string; params?: unknown }> {
  return mocks.calls.filter(entry => entry.method === 'market.install')
}

function infoCalls(): Array<{ method: string; params?: unknown }> {
  return mocks.calls.filter(entry => entry.method === 'market.info')
}

function storedSummons(): Array<Record<string, unknown>> {
  const raw = localStorage.getItem(RECENT_SUMMONS_STORAGE_KEY)
  if (!raw) return []
  const parsed: unknown = JSON.parse(raw)
  return Array.isArray(parsed) ? parsed as Array<Record<string, unknown>> : []
}

beforeEach(() => {
  mocks.calls = []
  mocks.methods = [...MARKET_METHODS]
  mocks.handler = defaultHandler
  mocks.owner.value = true
  mocks.confirm.mockReset()
  mocks.confirm.mockImplementation(async () => true)
  mocks.pushToast.mockReset()
  mocks.routerPush.mockReset()
  mocks.routerPush.mockImplementation(async () => undefined)
  mocks.routeQuery = {}
  mocks.agents.value = []
  mocks.agentListCalls.value = 0
  mocks.sessionCreate.mockReset()
  mocks.sessionCreate.mockImplementation(async () => ({
    key: 'agent:demo-code-reviewer:webchat:cafe1234',
    sessionId: 'sess-demo',
  }))
  // Activations persist to localStorage; isolate every mounted view.
  localStorage.clear()
})

afterEach(() => {
  app?.unmount()
  app = null
  host?.remove()
  host = null
  document.body.innerHTML = ''
})

describe('MarketView', () => {
  it('searches on mount and renders listing cards', async () => {
    const root = mountView()
    await settle()

    expect(mocks.calls.some(entry => entry.method === 'market.search')).toBe(true)
    expect(mocks.calls.some(entry => entry.method === 'market.sources')).toBe(true)
    const titles = [...root.querySelectorAll('.mk-card__title')].map(el => el.textContent)
    expect(titles).toEqual(['Alpha Helper', 'Beta Plugin'])
    expect(root.querySelector('[data-testid="market-count"]')?.textContent)
      .toContain('2 listing(s)')
  })

  it('filters through the kind tab bar via market.search params', async () => {
    const root = mountView()
    await settle()
    mocks.calls = []

    const pluginTab = [...root.querySelectorAll('.mk-kind-tabs__tab')]
      .find(el => el.textContent?.trim() === 'Plugin')
    click(pluginTab)
    await settle()

    const search = mocks.calls.find(entry => entry.method === 'market.search')
    expect(search?.params).toMatchObject({ query: '', kind: 'plugin' })
  })

  it('renders four kind boards with Expert active by default and no mixed tab', async () => {
    const root = mountView()
    await settle()

    const tabs = [...root.querySelectorAll('.mk-kind-tabs__tab')]
    // Information architecture: market is four boards (expert/team/skill/plugin).
    // A mixed "all kinds" page is gone because it made skills and experts
    // indistinguishable in one list.
    expect(tabs.map(el => el.textContent?.trim())).toEqual(['Expert', 'Team', 'Skill', 'Plugin'])
    expect(root.textContent).not.toContain('All kinds')
    expect(root.querySelector('.mk-kind-tabs')?.getAttribute('role')).toBe('tablist')
    expect(tabs.every(el => el.getAttribute('role') === 'tab')).toBe(true)
    expect(tabs[0].classList.contains('is-active')).toBe(true)
    expect(tabs[0].getAttribute('aria-selected')).toBe('true')
    expect(tabs.slice(1).every(el => el.getAttribute('aria-selected') === 'false')).toBe(true)
    // The default board is what the initial search asks the gateway for.
    const first = mocks.calls.find(entry => entry.method === 'market.search')
    expect(first?.params).toMatchObject({ query: '', kind: 'expert' })
  })

  it('names the current board next to the tabs as the search scope', async () => {
    const root = mountView()
    await settle()

    expect(root.querySelector('[data-testid="market-search-scope"]')?.textContent)
      .toContain('Searching in Expert')

    click([...root.querySelectorAll('.mk-kind-tabs__tab')]
      .find(el => el.textContent?.trim() === 'Skill'))
    await settle()
    expect(root.querySelector('[data-testid="market-search-scope"]')?.textContent)
      .toContain('Searching in Skill')
  })

  it('keeps the query when switching boards and re-searches inside the new one', async () => {
    const root = mountView()
    await settle()
    const input = root.querySelector('.mk-search-input') as HTMLInputElement
    input.value = 'light'
    input.dispatchEvent(new Event('input'))
    await settle()
    click(root.querySelector('.mk-header__refresh') ?? root.querySelector('.mk-search-submit'))
    await settle()
    mocks.calls = []

    click([...root.querySelectorAll('.mk-kind-tabs__tab')]
      .find(el => el.textContent?.trim() === 'Team'))
    await settle()

    expect((root.querySelector('.mk-search-input') as HTMLInputElement).value).toBe('light')
    const search = mocks.calls.find(entry => entry.method === 'market.search')
    expect(search?.params).toMatchObject({ query: 'light', kind: 'team' })
  })

  it('moves the active highlight to the clicked kind tab', async () => {
    const root = mountView()
    await settle()

    click([...root.querySelectorAll('.mk-kind-tabs__tab')]
      .find(el => el.textContent?.trim() === 'Team'))
    await settle()

    const after = [...root.querySelectorAll('.mk-kind-tabs__tab')]
    const team = after.find(el => el.textContent?.trim() === 'Team')
    expect(team?.classList.contains('is-active')).toBe(true)
    expect(team?.getAttribute('aria-selected')).toBe('true')
    expect(after[0].classList.contains('is-active')).toBe(false)
    expect(after.filter(el => el.classList.contains('is-active'))).toHaveLength(1)
  })

  it('renders localized kind tab labels under zh-Hans', async () => {
    const root = mountView('zh-Hans')
    await settle()

    const tabs = [...root.querySelectorAll('.mk-kind-tabs__tab')]
    expect(tabs.map(el => el.textContent?.trim())).toEqual(['专家', '专家团', '技能', '插件'])
  })

  it('does not re-search when the active kind tab is clicked again', async () => {
    const root = mountView()
    await settle()
    mocks.calls = []

    click([...root.querySelectorAll('.mk-kind-tabs__tab')][0])
    await settle()

    expect(mocks.calls.some(entry => entry.method === 'market.search')).toBe(false)
  })

  it('disables the kind tabs when the gateway lacks market.search', async () => {
    mocks.methods = [...MARKET_METHODS].filter(method => method !== 'market.search')
    const root = mountView()
    await settle()

    const tabs = [...root.querySelectorAll('.mk-kind-tabs__tab')]
    expect(tabs).toHaveLength(4)
    expect(tabs.every(el => (el as HTMLButtonElement).disabled)).toBe(true)
  })

  it('runs the risk gate: needsConfirmation retries with confirmRisk after an explicit OK', async () => {
    let installAttempts = 0
    mocks.handler = (method: string, params?: unknown) => {
      if (method === 'market.install') {
        installAttempts += 1
        if (installAttempts === 1) {
          return { ok: true, data: { success: false, needsConfirmation: true, operation: 'install' } }
        }
        return { ok: true, data: { success: true, operation: 'install' } }
      }
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    click(root.querySelector('.mk-card__install'))
    await settle()

    expect(mocks.confirm).toHaveBeenCalledTimes(1)
    const confirmArg = mocks.confirm.mock.calls[0]?.[0] as { body: string } | undefined
    expect(confirmArg?.body).toContain('Install downloads and mounts code (T3)')
    const calls = installCalls()
    expect(calls).toHaveLength(2)
    expect(calls[0]?.params).toEqual({ listingId: 'demo.alpha', confirmRisk: false })
    expect(calls[1]?.params).toEqual({ listingId: 'demo.alpha', confirmRisk: true })
    expect(mocks.pushToast.mock.calls.some(entry => String(entry[0]).includes('Installed')))
      .toBe(true)
  })

  it('cancels the install when the risk confirmation is declined', async () => {
    mocks.confirm.mockImplementation(async () => false)
    mocks.handler = (method: string, params?: unknown) => {
      if (method === 'market.install') {
        return { ok: true, data: { success: false, needsConfirmation: true, operation: 'install' } }
      }
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    click(root.querySelector('.mk-card__install'))
    await settle()

    expect(installCalls()).toHaveLength(1)
    expect(mocks.pushToast.mock.calls.some(entry => String(entry[0]).includes('cancelled')))
      .toBe(true)
  })

  it('double-confirms uninstall and skips the RPC when declined', async () => {
    mocks.confirm.mockImplementation(async () => false)
    mocks.agents.value = [{ id: 'demo-code-reviewer' }]
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([expertRow])
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    click(root.querySelector('.mk-card__uninstall'))
    await settle()

    expect(mocks.confirm).toHaveBeenCalledTimes(1)
    expect(mocks.calls.some(entry => entry.method === 'market.uninstall')).toBe(false)

    mocks.confirm.mockImplementation(async () => true)
    click(root.querySelector('.mk-card__uninstall'))
    await settle()

    const call = mocks.calls.find(entry => entry.method === 'market.uninstall')
    expect(call?.params).toMatchObject({ listingId: 'expert.demo.code-reviewer' })
  })

  it('shows the blocking failure message when the search is refused', async () => {
    mocks.handler = (method: string, params?: unknown) => {
      if (method === 'market.search') {
        return {
          ok: true,
          data: {
            success: false,
            diagnostics: [{
              code: 'CATALOG_MISSING',
              severity: 'error',
              blocking: true,
              message: 'No catalog is available yet.',
            }],
          },
        }
      }
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    expect(root.querySelector('.error-state__message')?.textContent)
      .toBe('No catalog is available yet.')
  })

  it('surfaces the outdated badge from market.outdated rows', async () => {
    mocks.handler = (method: string, params?: unknown) => {
      if (method === 'market.outdated') {
        return {
          ok: true,
          data: {
            success: true,
            data: [{
              listingId: 'demo.beta',
              kind: 'plugin',
              name: 'Beta Plugin',
              installId: 'inst-1',
              reason: 'digest-changed',
              installedVersion: '0.9.0',
              indexVersion: '1.2.0',
            }],
          },
        }
      }
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    const badge = root.querySelectorAll('.mk-card')[1]?.querySelector('.mk-card__outdated')
    expect(badge?.textContent).toContain('Update available')
    expect(badge?.getAttribute('title')).toContain('0.9.0')
  })

  it('serves repeated detail opens with a single market.info request', async () => {
    const root = mountView()
    await settle()
    expect(infoCalls()).toHaveLength(0)

    click(root.querySelector('.mk-card .mk-card__head'))
    await settle()
    expect(infoCalls()).toHaveLength(1)

    click(root.querySelector('.mk-drawer__close'))
    await settle()
    click(root.querySelector('.mk-card .mk-card__head'))
    await settle()

    expect(infoCalls()).toHaveLength(1)
    expect(root.querySelector('.mk-drawer__title')?.textContent).toContain('Alpha Helper')
  })

  it('banners the outdated count and marks the opened drawer', async () => {
    mocks.handler = (method: string, params?: unknown) => {
      if (method === 'market.outdated') {
        return {
          ok: true,
          data: {
            success: true,
            data: [{
              listingId: 'demo.beta',
              kind: 'plugin',
              name: 'Beta Plugin',
              installId: 'inst-1',
              reason: 'digest-changed',
              installedVersion: '0.9.0',
              indexVersion: '1.2.0',
            }],
          },
        }
      }
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    const notice = root.querySelector('[data-testid="market-outdated-notice"]')
    expect(notice?.textContent).toContain('1 installed listing(s)')
    expect(root.querySelector('[data-testid="market-up-to-date"]')).toBeNull()

    click(root.querySelectorAll('.mk-card')[1]?.querySelector('.mk-card__head'))
    await settle()
    const strip = root.querySelector('[data-testid="drawer-outdated"]')
    expect(strip?.textContent).toContain('Update available')
    expect(strip?.textContent).toContain('0.9.0')
  })

  it('offers the up-to-date strip after a session install with nothing outdated', async () => {
    const root = mountView()
    await settle()
    expect(root.querySelector('[data-testid="market-outdated-notice"]')).toBeNull()
    expect(root.querySelector('[data-testid="market-up-to-date"]')).toBeNull()

    click(root.querySelector('.mk-card__install'))
    await settle()

    expect(root.querySelector('[data-testid="market-up-to-date"]')?.textContent)
      .toContain('up to date')
  })

  it('mounts the session banners directly under .mk-main', async () => {
    const root = mountView()
    await settle()

    click(root.querySelector('.mk-card__install'))
    await settle()

    const banner = root.querySelector('[data-testid="market-up-to-date"]')
    expect(banner).not.toBeNull()
    // The banner must sit in the main column itself — not nested in
    // the search-state chain — and exist exactly once per testid.
    expect(banner?.parentElement?.classList.contains('mk-main')).toBe(true)
    expect(root.querySelectorAll('[data-testid="market-up-to-date"]')).toHaveLength(1)
    expect(root.querySelectorAll('[data-testid="market-outdated-notice"]')).toHaveLength(0)
  })

  it('keeps the up-to-date banner mounted while a re-search fails', async () => {
    const root = mountView()
    await settle()
    click(root.querySelector('.mk-card__install'))
    await settle()
    expect(root.querySelector('[data-testid="market-up-to-date"]')).not.toBeNull()

    mocks.handler = (method: string, params?: unknown) => {
      if (method === 'market.search') {
        return {
          ok: true,
          data: {
            success: false,
            diagnostics: [{
              code: 'CATALOG_MISSING',
              severity: 'error',
              blocking: true,
              message: 'No catalog is available yet.',
            }],
          },
        }
      }
      return defaultHandler(method, params)
    }
    click(root.querySelector('.mk-header__search-row .btn--ghost'))
    await settle()

    // The ErrorState replaces the card list, but the session banners stay visible.
    expect(root.querySelector('.error-state__message')?.textContent)
      .toBe('No catalog is available yet.')
    expect(root.querySelectorAll('[data-testid="market-up-to-date"]')).toHaveLength(1)
  })

  it('marks the session install when the risk modal path succeeds', async () => {
    // Mirrors the real gateway sequence: first attempt hits the risk gate,
    // the confirmed retry succeeds. The up-to-date banner must follow.
    let installAttempts = 0
    mocks.handler = (method: string, params?: unknown) => {
      if (method === 'market.install') {
        installAttempts += 1
        if (installAttempts === 1) {
          return { ok: true, data: { success: false, needsConfirmation: true, operation: 'install' } }
        }
        return { ok: true, data: { success: true, operation: 'install' } }
      }
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    click(root.querySelector('.mk-card__install'))
    await settle()

    expect(installCalls()).toHaveLength(2)
    const banner = root.querySelector('[data-testid="market-up-to-date"]')
    expect(banner).not.toBeNull()
    expect(banner?.parentElement?.classList.contains('mk-main')).toBe(true)
  })

  it('keeps the sources panel read-only and surfaces last-build exclusions', async () => {
    mocks.handler = (method: string, params?: unknown) => {
      if (method === 'market.sources') {
        return {
          ok: true,
          data: {
            success: true,
            data: [{ adapter: 'bundled', id: 'builtin', detail: '', registered: true, available: true }],
            item: {
              lastBuild: '2026-11-01T00:00:00Z',
              listings: 2,
              excluded: { 'bad-license': 2 },
              failedSources: ['tap-x'],
            },
          },
        }
      }
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    // market.index.build stays CLI-only — the GUI never calls it and offers
    // no trigger.
    expect(root.querySelector('.mk-sources__build-btn')).toBeNull()
    expect(mocks.calls.some(entry => entry.method === 'market.index.build')).toBe(false)
    expect(root.querySelector('.mk-sources__excluded-count')?.textContent).toBe('2')
    expect(root.querySelector('.mk-sources__failed')?.textContent).toContain('tap-x')
  })

  it('hides install and uninstall affordances for non-owner sessions', async () => {
    mocks.owner.value = false
    const root = mountView()
    await settle()

    expect(root.querySelector('.mk-card__install')).toBeNull()
    expect(root.querySelector('.mk-card__uninstall')).toBeNull()
  })

  it('degrades to a notice when the gateway lacks the market surface', async () => {
    mocks.methods = []
    const root = mountView()
    await settle()

    expect(root.querySelector('.mk-notice')?.textContent)
      .toContain('market.*')
    expect(mocks.calls).toHaveLength(0)
  })
})

// SPEC-008 v1.1 §9.1/§3.1 surfaces: expert/team activation badges, team member
// preview, missing-skills marking and the sessions.create chat entry. Fixtures
// use the BACKEND wire shapes (dot-prefix ids, parsed members array, nested
// data.activation). Neutral fixtures only (demo.*).
const expertRow: MarketSearchRow = {
  id: 'expert.demo.code-reviewer',
  kind: 'expert',
  name: 'Code Reviewer',
  summary: 'Reviews code against the team conventions',
  tags: ['demo'],
  version: '1.0.0',
  adapter: 'bundled',
  installable: true,
}

const teamRow: MarketSearchRow = {
  id: 'team.demo-squad',
  kind: 'team',
  name: 'Demo Squad',
  summary: 'A two-member demo team',
  tags: ['demo'],
  version: '1.0.0',
  adapter: 'bundled',
  installable: true,
}

// §3.1 canonical wire: the source adapter emits the PARSED roster array.
const TEAM_MEMBERS_WIRE = [
  { ref: 'demo-lead', role: 'lead', name: 'Demo Lead', profession: 'Delivery',
    prompt_file: '/agents/demo-lead.md', avatar: '/avatars/lead.png' },
  { ref: 'demo-dev', role: 'worker', name: 'Demo Dev', profession: 'Developer',
    prompt_file: '/agents/demo-dev.md' },
]

function rowsEnvelope(rows: MarketSearchRow[]) {
  return { ok: true, data: { success: true, data: rows, total: rows.length } }
}

function teamInfoEnvelope() {
  return {
    ok: true,
    data: {
      success: true,
      item: {
        ...teamRow,
        extra: {
          members: TEAM_MEMBERS_WIRE,
          member_count: 2,
          missing_skills: ['demo.deploy'],
          id_collision_with: ['expert.demo-squad'],
        },
        source: { adapter: 'bundled', identifier: 'demo/teams.csv' },
      },
      data: [{
        riskMarkers: [],
        installable: true,
        sourceResolution: { source: 'bundled', identifier: 'demo/teams.csv' },
      }],
    },
  }
}

function expertTeamHandler(method: string, params?: unknown): unknown {
  if (method === 'market.search') return rowsEnvelope([expertRow, teamRow])
  if (method === 'market.info') {
    const listingId = (params as { listingId?: string } | undefined)?.listingId ?? ''
    if (listingId === teamRow.id) return teamInfoEnvelope()
    return {
      ok: true,
      data: {
        success: true,
        item: { ...expertRow, source: { adapter: 'bundled', identifier: expertRow.id } },
        data: [{
          riskMarkers: [],
          installable: true,
          sourceResolution: { source: 'bundled', identifier: expertRow.id },
        }],
      },
    }
  }
  return defaultHandler(method, params)
}

describe('MarketView SPEC-008 expert/team activation surface', () => {
  it('badges the installed expert, marks missing skills and offers chat after install', async () => {
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([expertRow])
      if (method === 'market.install') {
        return {
          ok: true,
          data: {
            success: true,
            operation: 'install',
            // §9.1: the activation block rides NESTED on data.
            activation: {
              agentIds: ['demo-code-reviewer'],
              missingSkills: ['demo.lint'],
              personaWarnings: [],
            },
          },
        }
      }
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()
    expect(root.querySelector('.mk-card__installed')).toBeNull()
    expect(root.querySelector('.mk-card__chat')).toBeNull()

    click(root.querySelector('.mk-card__install'))
    await settle()

    expect(installCalls()).toHaveLength(1)
    expect(root.querySelector('.mk-card__installed')?.textContent).toContain('Installed')
    expect(root.querySelector('.mk-card__missing')?.textContent).toContain('Missing skills: 1')
    expect(root.querySelector('.mk-card__chat')?.textContent).toContain('Start chat')
    // SPEC-008 §5: the install result is one of the three missing-skill marks.
    expect(mocks.pushToast.mock.calls.some(entry => String(entry[0]).includes('demo.lint'))).toBe(true)
  })

  it('opens a webchat session with the expert agent and navigates to it', async () => {
    mocks.agents.value = [{ id: 'demo-code-reviewer' }]
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([expertRow])
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    // Installed state derives from agents.list membership (SPEC-008 §9).
    expect(root.querySelector('.mk-card__installed')?.textContent).toContain('Installed')
    click(root.querySelector('.mk-card__chat'))
    await settle()

    expect(mocks.sessionCreate).toHaveBeenCalledTimes(1)
    expect(mocks.sessionCreate.mock.calls[0][0]).toEqual({
      agentId: 'demo-code-reviewer',
      kind: 'webchat',
      title: 'Code Reviewer',
    })
    expect(mocks.routerPush).toHaveBeenCalledWith({
      path: '/chat',
      query: { session: 'agent:demo-code-reviewer:webchat:cafe1234' },
    })
    // r10: a successful market summon lands in the picker's recent roster.
    expect(storedSummons()).toHaveLength(1)
    expect(storedSummons()[0]).toMatchObject({
      id: 'expert.demo.code-reviewer',
      kind: 'expert',
      name: 'Code Reviewer',
      summary: 'Reviews code against the team conventions',
      installable: true,
      agentId: 'demo-code-reviewer',
    })
  })

  it('toasts the semantic error and stays put when session creation fails', async () => {
    mocks.agents.value = [{ id: 'demo-code-reviewer' }]
    mocks.sessionCreate.mockRejectedValue(new SessionLifecycleError('not-found', 'Agent not found'))
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([expertRow])
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    click(root.querySelector('.mk-card__chat'))
    await settle()

    expect(mocks.routerPush).not.toHaveBeenCalled()
    expect(mocks.pushToast.mock.calls.some(entry => String(entry[0]).includes('Agent not found'))).toBe(true)
    // A failed summon must not pollute the recent roster.
    expect(storedSummons()).toHaveLength(0)
  })

  it('previews team members, missing skills and id collisions in the drawer', async () => {
    mocks.handler = expertTeamHandler
    const root = mountView()
    await settle()

    click(root.querySelectorAll('.mk-card')[1]?.querySelector('.mk-card__head'))
    await settle()

    const members = root.querySelector('[data-testid="drawer-team-members"]')
    expect(members?.textContent).toContain('Team members (2)')
    // Wire display names + professions render verbatim (§3.1).
    expect(members?.textContent).toContain('Demo Lead')
    expect(members?.textContent).toContain('Demo Dev')
    expect(members?.textContent).toContain('Delivery')
    expect(members?.textContent).toContain('Developer')
    expect(members?.textContent).toContain('Lead')
    const missing = root.querySelector('[data-testid="drawer-missing-skills"]')
    expect(missing?.textContent).toContain('demo.deploy')
    const collision = root.querySelector('[data-testid="drawer-id-collision"]')
    expect(collision?.textContent).toContain('expert.demo-squad')
  })

  it('badges the team card and chats with the lead once the full roster is registered', async () => {
    mocks.agents.value = [{ id: 'demo-lead' }, { id: 'demo-dev' }]
    mocks.handler = expertTeamHandler
    const root = mountView()
    await settle()

    click(root.querySelectorAll('.mk-card')[1]?.querySelector('.mk-card__head'))
    await settle()

    expect(root.querySelectorAll('.mk-card')[1]?.querySelector('.mk-card__installed')?.textContent)
      .toContain('Installed')
    const chatBtn = root.querySelector('.mk-drawer__chat')
    expect(chatBtn).not.toBeNull()
    click(chatBtn)
    await settle()

    expect(mocks.sessionCreate.mock.calls[0][0]).toMatchObject({ agentId: 'demo-lead', kind: 'webchat' })
    expect(mocks.routerPush).toHaveBeenCalledTimes(1)
    // The drawer chat entry records the team against its conversation agent.
    expect(storedSummons()).toHaveLength(1)
    expect(storedSummons()[0]).toMatchObject({
      id: 'team.demo-squad',
      kind: 'team',
      name: 'Demo Squad',
      summary: 'A two-member demo team',
      installable: true,
      agentId: 'demo-lead',
    })
  })

  it('does not badge the team or offer chat when only part of the roster is registered', async () => {
    mocks.agents.value = [{ id: 'demo-lead' }]
    mocks.handler = expertTeamHandler
    const root = mountView()
    await settle()

    click(root.querySelectorAll('.mk-card')[1]?.querySelector('.mk-card__head'))
    await settle()

    expect(root.querySelectorAll('.mk-card')[1]?.querySelector('.mk-card__installed')).toBeNull()
    expect(root.querySelector('.mk-drawer__chat')).toBeNull()
  })

  it('adds the agent-removal note to the expert uninstall confirmation', async () => {
    mocks.agents.value = [{ id: 'demo-code-reviewer' }]
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([expertRow])
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    click(root.querySelector('.mk-card__uninstall'))
    await settle()

    const options = mocks.confirm.mock.calls[0][0] as { body: string }
    expect(options.body).toContain('This also removes the activated agent(s)')
    const uninstall = mocks.calls.find(entry => entry.method === 'market.uninstall')
    expect(uninstall?.params).toMatchObject({ listingId: 'expert.demo.code-reviewer' })
  })

  it('never offers uninstall for a skill that was not installed in this session', async () => {
    // Regression guard for the round-5 complaint: uninstall used to be gated
    // only by ownership, so a never-installed skill showed a remove button.
    const root = mountView()
    await settle()

    expect(root.querySelector('.mk-card__install')).not.toBeNull()
    expect(root.querySelector('.mk-card__uninstall')).toBeNull()
    expect(mocks.calls.some(entry => entry.method === 'market.uninstall')).toBe(false)
  })

  // 缺陷①回归 (m04302): after a skill install the card kept showing "Install"
  // and no badge/uninstall control — the installed predicate gated on kind
  // before the session signal, and uninstall took its installId only from
  // market.outdated (which never lists an up-to-date install).
  it('surfaces the installed badge and uninstall control right after a skill install', async () => {
    const root = mountView()
    await settle()
    expect(root.querySelector('.mk-card__installed')).toBeNull()
    expect(root.querySelector('.mk-card__uninstall')).toBeNull()

    click(root.querySelector('.mk-card__install'))
    await settle()

    // Scope to the alpha card: the beta plugin row keeps its own Install
    // button, so a document-wide query would match the wrong card.
    const alphaCard = root.querySelectorAll('.mk-card')[0]
    expect(alphaCard?.querySelector('.mk-card__installed')?.textContent).toContain('Installed')
    expect(alphaCard?.querySelector('.mk-card__uninstall')).not.toBeNull()
    expect(alphaCard?.querySelector('.mk-card__install')).toBeNull()
  })

  it('uninstalls an up-to-date skill with the installId from the lock snapshot', async () => {
    let installed: Array<Record<string, unknown>> = [
      { listingId: 'demo.alpha', kind: 'skill', installId: 'inst-alpha' },
    ]
    mocks.handler = (method, params) => {
      if (method === 'market.outdated') {
        return { ok: true, data: { success: true, data: [], installed } }
      }
      if (method === 'market.uninstall') installed = []
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    const alphaCard = root.querySelectorAll('.mk-card')[0]
    expect(alphaCard?.querySelector('.mk-card__installed')).not.toBeNull()
    expect(alphaCard?.querySelector('.mk-card__install')).toBeNull()

    click(alphaCard?.querySelector('.mk-card__uninstall'))
    await settle()

    const call = mocks.calls.find(entry => entry.method === 'market.uninstall')
    expect(call?.params).toMatchObject({ listingId: 'demo.alpha', installId: 'inst-alpha' })
    // The post-uninstall refresh drops the listing from the snapshot, so the
    // card returns to the installable state in the same tick.
    const afterUninstall = root.querySelectorAll('.mk-card')[0]
    expect(afterUninstall?.querySelector('.mk-card__installed')).toBeNull()
    expect(afterUninstall?.querySelector('.mk-card__uninstall')).toBeNull()
    expect(afterUninstall?.querySelector('.mk-card__install')).not.toBeNull()
  })

  it('badges a metadata-only install reported only by the lock snapshot', async () => {
    mocks.handler = (method, params) => {
      if (method === 'market.outdated') {
        return {
          ok: true,
          data: {
            success: true,
            data: [],
            installed: [{
              listingId: 'demo.alpha',
              kind: 'skill',
              installId: 'inst-meta',
              metadataOnly: true,
            }],
          },
        }
      }
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    const alphaCard = root.querySelectorAll('.mk-card')[0]
    expect(alphaCard?.querySelector('.mk-card__installed')?.textContent).toContain('Installed')
    expect(alphaCard?.querySelector('.mk-card__uninstall')).not.toBeNull()
    expect(alphaCard?.querySelector('.mk-card__install')).toBeNull()
  })

  it('falls back to the outdated-row installId when the daemon has no snapshot', async () => {
    mocks.agents.value = [{ id: 'demo-code-reviewer' }]
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([expertRow])
      if (method === 'market.outdated') {
        return {
          ok: true,
          data: {
            success: true,
            data: [{
              listingId: 'expert.demo.code-reviewer',
              kind: 'expert',
              name: 'Code Reviewer',
              installId: 'inst-legacy',
              reason: 'pin-moved',
            }],
          },
        }
      }
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    click(root.querySelector('.mk-card__uninstall'))
    await settle()

    const call = mocks.calls.find(entry => entry.method === 'market.uninstall')
    expect(call?.params).toMatchObject({
      listingId: 'expert.demo.code-reviewer',
      installId: 'inst-legacy',
    })
  })

  it('renders a bundled skill as built in, with details as its only action', async () => {
    const bundledSkill: MarketSearchRow = {
      id: 'skill.browser-use',
      kind: 'skill',
      name: 'browser-use',
      summary: 'Operate and verify webpages in the sidebar.',
      tags: [],
      version: '',
      adapter: 'bundled',
      installable: true,
    }
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([bundledSkill])
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    expect(root.querySelector('.mk-card__install')).toBeNull()
    expect(root.querySelector('.mk-card__uninstall')).toBeNull()
    expect(root.querySelector('[data-testid="market-card-builtin"]')?.textContent)
      .toContain('Built in')
    expect(root.querySelectorAll('.mk-card__actions button')).toHaveLength(1)
  })

  it('turns the installed card primary action into update when the pin moved', async () => {
    mocks.agents.value = [{ id: 'demo-code-reviewer' }]
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([expertRow])
      if (method === 'market.outdated') {
        return {
          ok: true,
          data: {
            success: true,
            data: [{
              listingId: 'expert.demo.code-reviewer',
              kind: 'expert',
              name: 'Code Reviewer',
              installId: 'inst-expert',
              reason: 'pin-moved',
              installedVersion: '1.0.0',
              indexVersion: '1.1.0',
            }],
          },
        }
      }
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    const install = root.querySelector('.mk-card__install')
    expect(install?.textContent).toContain('Update')
    expect(install?.textContent).not.toContain('Install')
    expect(root.querySelector('.mk-card__uninstall')).not.toBeNull()
  })

  it('hides install, uninstall and chat for non-owner sessions but keeps the installed badge', async () => {
    mocks.owner.value = false
    mocks.agents.value = [{ id: 'demo-code-reviewer' }]
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([expertRow])
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    expect(root.querySelector('.mk-card__installed')?.textContent).toContain('Installed')
    expect(root.querySelector('.mk-card__install')).toBeNull()
    expect(root.querySelector('.mk-card__uninstall')).toBeNull()
    expect(root.querySelector('.mk-card__chat')).toBeNull()
    expect(mocks.sessionCreate).not.toHaveBeenCalled()
  })
})

describe('MarketView GUI localization (ADR 0005)', () => {
  const zhExpert: MarketSearchRow = {
    ...expertRow,
    i18n: { zh: { name: '代码审查员', summary: '按团队约定审查代码' } },
  }
  const zhTeam: MarketSearchRow = {
    ...teamRow,
    i18n: { zh: { name: '演示小队', summary: '两名成员的演示团队' } },
  }

  it('renders zh name and summary on expert/team cards under zh-Hans', async () => {
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([zhExpert, zhTeam])
      return defaultHandler(method, params)
    }
    const root = mountView('zh-Hans')
    await settle()
    const titles = [...root.querySelectorAll('.mk-card__title')].map(el => el.textContent)
    expect(titles).toEqual(['代码审查员', '演示小队'])
    const summaries = [...root.querySelectorAll('.mk-card__summary')].map(el => el.textContent)
    expect(summaries).toEqual(['按团队约定审查代码', '两名成员的演示团队'])
  })

  it('falls back to the base name/summary under en even when zh i18n exists', async () => {
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([zhExpert])
      return defaultHandler(method, params)
    }
    const root = mountView('en')
    await settle()
    expect(root.querySelector('.mk-card__title')?.textContent).toBe('Code Reviewer')
    expect(root.querySelector('.mk-card__summary')?.textContent)
      .toBe('Reviews code against the team conventions')
  })

  it('localizes a bundled skill summary under zh-Hans while the name stays the slug', async () => {
    const skillRow: MarketSearchRow = {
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
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([skillRow])
      return defaultHandler(method, params)
    }
    const root = mountView('zh-Hans')
    await settle()
    expect(root.querySelector('.mk-card__title')?.textContent).toBe('browser-use')
    expect(root.querySelector('.mk-card__summary')?.textContent).toBe('在侧边栏中操作并验证网页。')
  })

  it('names the webchat session with the localized row name under zh-Hans', async () => {
    mocks.agents.value = [{ id: 'demo-code-reviewer' }]
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([zhExpert])
      return defaultHandler(method, params)
    }
    const root = mountView('zh-Hans')
    await settle()
    click(root.querySelector('.mk-card__chat'))
    await settle()
    expect(mocks.sessionCreate).toHaveBeenCalledTimes(1)
    expect(mocks.sessionCreate.mock.calls[0][0]).toMatchObject({
      agentId: 'demo-code-reviewer',
      kind: 'webchat',
      title: '代码审查员',
    })
  })
})

// Category axis: the chips are a fixed catalog of index-time `extra.category`
// codes, and selecting one re-runs `market.search` with the additive `category`
// argument. These fixtures answer like the fixed read surface — filter by kind
// and category, then report the filtered total beside the page — instead of
// letting the client re-filter a capped page (the empty-category bug).
const enCategoryLabels = en.market.category as Record<string, string>

describe('MarketView category axis (server-side facet)', () => {
  const designExpert: MarketSearchRow = {
    ...expertRow,
    id: 'expert.uidesigner',
    name: 'UI Designer',
    extra: { category: '01-ProductDesign' },
  }
  const codeExpert: MarketSearchRow = {
    ...expertRow,
    id: 'expert.codeengineer',
    name: 'Code Engineer',
    extra: { category: '02-Engineering' },
  }
  const gameExpert: MarketSearchRow = {
    ...expertRow,
    id: 'expert.gamespatial',
    name: 'Game Spatial Expert',
    extra: { category: '03-GameSpatial' },
  }
  const designTeam: MarketSearchRow = {
    ...teamRow,
    id: 'team.designteam',
    name: 'Design Team',
    extra: { category: '01-ProductDesign' },
  }
  const marketingTeam: MarketSearchRow = {
    ...teamRow,
    id: 'team.marketing',
    name: 'Marketing Team',
    extra: { category: '05-MarketingGrowth' },
  }

  function searchCalls(): Array<{ method: string, params?: unknown }> {
    return mocks.calls.filter(entry => entry.method === 'market.search')
  }

  function kindTab(root: HTMLElement, label: string): Element | undefined {
    return [...root.querySelectorAll('.mk-kind-tabs__tab')]
      .find(el => el.textContent?.trim() === label)
  }

  function categoryChips(root: HTMLElement): HTMLButtonElement[] {
    return [...root.querySelectorAll<HTMLButtonElement>('.mk-categories__chip')]
  }

  function chip(root: HTMLElement, code: string): HTMLButtonElement | null {
    return root.querySelector<HTMLButtonElement>(`.mk-categories__chip[data-category="${code}"]`)
  }

  function cardTitles(root: HTMLElement): Array<string | null | undefined> {
    return [...root.querySelectorAll('.mk-card__title')].map(el => el.textContent)
  }

  interface ChipRow {
    code: string | null
    label: string
    count: string | null
    pressed: string | null
  }

  function chipRows(root: HTMLElement): ChipRow[] {
    return categoryChips(root).map(el => ({
      code: el.getAttribute('data-category'),
      label: el.querySelector('.mk-categories__label')?.textContent?.trim() ?? '',
      count: el.querySelector('[data-testid="market-category-count"]')?.textContent?.trim() ?? null,
      pressed: el.getAttribute('aria-pressed'),
    }))
  }

  /**
   * Facet the way the server computes it: per-kind `extra.category` counts,
   * taken BEFORE the category filter and BEFORE the page cap.
   */
  function facetOf(rows: MarketSearchRow[]): Array<{ code: string, count: number }> {
    const counts = new Map<string, number>()
    for (const row of rows) {
      const code = row.extra?.category
      if (typeof code !== 'string' || !code) continue
      counts.set(code, (counts.get(code) ?? 0) + 1)
    }
    return [...counts.entries()]
      .map(([code, count]) => ({ code, count }))
      .sort((a, b) => (b.count - a.count) || a.code.localeCompare(b.code))
  }

  /** Server-shaped search: kind filter → facet → category filter → page. */
  function facetHandler(
    catalog: MarketSearchRow[],
    options: { page?: number, total?: (rows: MarketSearchRow[]) => number } = {},
  ) {
    return (method: string, params?: unknown): unknown => {
      if (method !== 'market.search') return defaultHandler(method, params)
      const { kind = '', category = '' } = (params ?? {}) as { kind?: string, category?: string }
      let scoped = catalog
      if (kind) scoped = scoped.filter(row => row.kind === kind)
      const categories = facetOf(scoped)
      const matched = category
        ? scoped.filter(row => row.extra?.category === category)
        : scoped
      const total = options.total ? options.total(matched) : matched.length
      const rows = options.page ? matched.slice(0, options.page) : matched
      return { ok: true, data: { success: true, data: rows, total, categories } }
    }
  }

  it('renders the facet, never a static expert/team code table', async () => {
    mocks.handler = facetHandler([designExpert, codeExpert, designTeam, alpha])
    const root = mountView()
    await settle()

    // Default board is Expert: two categorized experts, so the axis is the
    // expert facet only — the team and the uncategorized skill are out of scope.
    expect(chipRows(root)).toEqual([
      { code: '', label: 'All', count: null, pressed: 'true' },
      { code: '01-ProductDesign', label: enCategoryLabels['01-ProductDesign'], count: '1', pressed: 'false' },
      { code: '02-Engineering', label: enCategoryLabels['02-Engineering'], count: '1', pressed: 'false' },
    ])

    click(kindTab(root, 'Expert'))
    await settle()
    expect(chipRows(root).map(row => row.code)).toEqual(['', '01-ProductDesign', '02-Engineering'])
    expect(chipRows(root).slice(1).map(row => row.count)).toEqual(['1', '1'])

    click(kindTab(root, 'Team'))
    await settle()
    expect(chipRows(root)).toEqual([
      { code: '', label: 'All', count: null, pressed: 'true' },
      { code: '01-ProductDesign', label: enCategoryLabels['01-ProductDesign'], count: '1', pressed: 'false' },
    ])

    // Skills carry no category in this index: no facet, so no axis at all.
    click(kindTab(root, 'Skill'))
    await settle()
    expect(categoryChips(root)).toHaveLength(0)
    expect(root.querySelector('[data-testid="market-categories"]')).toBeNull()
  })

  it('shows the server count on every facet chip and leaves All uncounted', async () => {
    const games = Array.from({ length: 3 }, (_, index): MarketSearchRow => ({
      ...gameExpert,
      id: `expert.game${index}`,
      name: `Game ${index}`,
    }))
    mocks.handler = facetHandler([...games, designExpert, codeExpert])
    const root = mountView()
    await settle()
    click(kindTab(root, 'Expert'))
    await settle()

    expect(chipRows(root)).toEqual([
      { code: '', label: 'All', count: null, pressed: 'true' },
      { code: '03-GameSpatial', label: enCategoryLabels['03-GameSpatial'], count: '3', pressed: 'false' },
      { code: '01-ProductDesign', label: enCategoryLabels['01-ProductDesign'], count: '1', pressed: 'false' },
      { code: '02-Engineering', label: enCategoryLabels['02-Engineering'], count: '1', pressed: 'false' },
    ])
    // All deliberately carries no count: the facet sums only categorized rows.
    expect(chip(root, '')?.querySelector('[data-testid="market-category-count"]')).toBeNull()
  })

  it('falls back to the raw code for a category this build cannot translate', async () => {
    const future: MarketSearchRow = { ...expertRow, extra: { category: 'S9-FutureKind' } }
    mocks.handler = facetHandler([future])
    const root = mountView()
    await settle()
    click(kindTab(root, 'Expert'))
    await settle()

    const row = chipRows(root)[1]
    expect(row.code).toBe('S9-FutureKind')
    expect(row.label).toBe('S9-FutureKind')
    expect(row.count).toBe('1')
  })

  it('re-queries market.search with the category and reports the server total', async () => {
    mocks.handler = facetHandler([designExpert, codeExpert])
    const root = mountView()
    await settle()
    click(kindTab(root, 'Expert'))
    await settle()
    mocks.calls = []

    click(chip(root, '01-ProductDesign'))
    await settle()

    expect(searchCalls().slice(-1)[0]?.params)
      .toEqual({ query: '', kind: 'expert', category: '01-ProductDesign' })
    expect(cardTitles(root)).toEqual(['UI Designer'])
    expect(root.querySelector('[data-testid="market-count"]')?.textContent).toContain('1 listing(s)')
    expect(chip(root, '01-ProductDesign')?.getAttribute('aria-pressed')).toBe('true')
    expect(chip(root, '02-Engineering')?.getAttribute('aria-pressed')).toBe('false')

    click(chip(root, ''))
    await settle()

    const restored = searchCalls().slice(-1)[0]?.params as Record<string, unknown>
    expect(restored).toMatchObject({ query: '', kind: 'expert' })
    expect(restored).not.toHaveProperty('category')
    expect(cardTitles(root)).toEqual(['UI Designer', 'Code Engineer'])
    expect(root.querySelector('[data-testid="market-count"]')?.textContent).toContain('2 listing(s)')
    // The axis never reads row details: no market.info amplification.
    expect(infoCalls()).toHaveLength(0)
  })

  it('keeps the full facet and the server total behind a capped page', async () => {
    const filler = Array.from({ length: 50 }, (_, index): MarketSearchRow => ({
      ...designExpert,
      id: `expert.filler${index}`,
      name: `Filler ${index}`,
    }))
    const game = Array.from({ length: 24 }, (_, index): MarketSearchRow => ({
      ...gameExpert,
      id: `expert.game${index}`,
      name: `Game ${index}`,
    }))
    const catalog = [...filler, ...game]
    mocks.handler = facetHandler(catalog, {
      page: 50,
      // 321-row unfiltered catalog; a category filter reports its own total.
      total: matched => (matched.length === 74 ? 321 : matched.length),
    })
    const root = mountView()
    await settle()

    // The header reports the server total, never rows.length.
    expect(root.querySelector('[data-testid="market-count"]')?.textContent).toContain('321 listing(s)')
    click(kindTab(root, 'Expert'))
    await settle()
    expect(cardTitles(root)).toHaveLength(50)
    // Counts come from the pre-cap facet, so a category hidden below the cut
    // still advertises its real size.
    expect(chipRows(root)).toEqual([
      { code: '', label: 'All', count: null, pressed: 'true' },
      { code: '01-ProductDesign', label: enCategoryLabels['01-ProductDesign'], count: '50', pressed: 'false' },
      { code: '03-GameSpatial', label: enCategoryLabels['03-GameSpatial'], count: '24', pressed: 'false' },
    ])

    mocks.calls = []
    click(chip(root, '03-GameSpatial'))
    await settle()

    expect(searchCalls().slice(-1)[0]?.params)
      .toEqual({ query: '', kind: 'expert', category: '03-GameSpatial' })
    expect(cardTitles(root)).toHaveLength(24)
    expect(root.querySelector('[data-testid="market-count"]')?.textContent).toContain('24 listing(s)')
    expect(root.querySelector('.mk-empty')).toBeNull()
  })

  it('runs the team axis through the same server parameter', async () => {
    mocks.handler = facetHandler([designTeam, marketingTeam, designExpert])
    const root = mountView()
    await settle()
    click(kindTab(root, 'Team'))
    await settle()
    expect(cardTitles(root)).toEqual(['Design Team', 'Marketing Team'])

    mocks.calls = []
    click(chip(root, '05-MarketingGrowth'))
    await settle()

    expect(searchCalls().slice(-1)[0]?.params)
      .toEqual({ query: '', kind: 'team', category: '05-MarketingGrowth' })
    expect(cardTitles(root)).toEqual(['Marketing Team'])
    expect(root.querySelector('[data-testid="market-count"]')?.textContent).toContain('1 listing(s)')
  })

  it('rescopes the facet and drops the active category when the kind tab changes', async () => {
    mocks.handler = facetHandler([designExpert, codeExpert, designTeam])
    const root = mountView()
    await settle()
    click(kindTab(root, 'Expert'))
    await settle()
    expect(chipRows(root).map(row => row.code)).toEqual(['', '01-ProductDesign', '02-Engineering'])
    click(chip(root, '01-ProductDesign'))
    await settle()
    expect(cardTitles(root)).toEqual(['UI Designer'])

    click(kindTab(root, 'Team'))
    await settle()

    expect(chip(root, '')?.getAttribute('aria-pressed')).toBe('true')
    expect(searchCalls().slice(-1)[0]?.params).toEqual({ query: '', kind: 'team' })
    expect(cardTitles(root)).toEqual(['Design Team'])
    // Team facet has a single code with a single row: counts follow the kind.
    expect(chipRows(root)).toEqual([
      { code: '', label: 'All', count: null, pressed: 'true' },
      { code: '01-ProductDesign', label: enCategoryLabels['01-ProductDesign'], count: '1', pressed: 'false' },
    ])

    click(kindTab(root, 'Expert'))
    await settle()
    expect(chip(root, '')?.getAttribute('aria-pressed')).toBe('true')
    expect(cardTitles(root)).toEqual(['UI Designer', 'Code Engineer'])
  })

  it('renders the page the server returned instead of re-filtering it here', async () => {
    // A stale/gateway page may still carry rows of other categories; the axis
    // is server-side now, so the page is rendered verbatim (the old client
    // filter would have hidden Code Engineer and shown an empty count).
    mocks.handler = (method: string, params?: unknown): unknown => {
      if (method !== 'market.search') return defaultHandler(method, params)
      const { kind = '', category = '' } = (params ?? {}) as { kind?: string, category?: string }
      void category
      return {
        ok: true,
        data: {
          success: true,
          data: [designExpert, codeExpert],
          total: 2,
          categories: kind ? facetOf([designExpert, codeExpert]) : [],
        },
      }
    }
    const root = mountView()
    await settle()
    click(kindTab(root, 'Expert'))
    await settle()
    click(chip(root, '01-ProductDesign'))
    await settle()

    expect(cardTitles(root)).toEqual(['UI Designer', 'Code Engineer'])
    expect(root.querySelector('[data-testid="market-count"]')?.textContent).toContain('2 listing(s)')
  })
})

describe('MarketView header layout (scoped vertical stack)', () => {
  const designExpert: MarketSearchRow = {
    ...expertRow,
    extra: { category: '01-ProductDesign' },
  }

  function rowName(el: Element): string {
    if (el.classList.contains('mk-header__title-row')) return 'title'
    if (el.classList.contains('mk-header__search-row')) return 'search'
    if (el.classList.contains('mk-header__kind-row')) return 'kind'
    if (el.classList.contains('mk-header__category-row')) return 'categories'
    if (el.classList.contains('mk-count')) return 'count'
    return `other:${el.className}`
  }

  function layoutHandler() {
    return (method: string, params?: unknown): unknown => {
      if (method !== 'market.search') return defaultHandler(method, params)
      const { kind = '' } = (params ?? {}) as { kind?: string }
      const rows = kind === 'expert' ? [designExpert] : [alpha, beta]
      const categories = kind === 'expert'
        ? [{ code: '01-ProductDesign', count: 1 }]
        : []
      return { ok: true, data: { success: true, data: rows, total: rows.length, categories } }
    }
  }

  it('stacks title, search, kind tabs, category axis and count inside the header', async () => {
    mocks.handler = layoutHandler()
    const root = mountView()
    await settle()
    click([...root.querySelectorAll('.mk-kind-tabs__tab')].find(el => el.textContent?.trim() === 'Expert'))
    await settle()

    const header = root.querySelector('.mk-header')
    expect(header).not.toBeNull()
    expect([...(header?.children ?? [])].map(rowName))
      .toEqual(['title', 'search', 'kind', 'categories', 'count'])
    // The count row is a header row, not part of the scrolling result column.
    expect(root.querySelector('[data-testid="market-count"]')?.closest('.mk-header')).toBe(header)
  })

  it('takes the search bar, tabs and refresh out of the shared action cluster', () => {
    // Comments may name the old cluster; only real class bindings count.
    const template = viewSource
      .slice(0, viewSource.indexOf('<script'))
      .replace(/<!--[\s\S]*?-->/g, '')
    // The complaint this round fixes: everything after the title used to sit in
    // control-stage__actions, i.e. one wrapping flex row pushed to the right.
    expect(template).not.toContain('mk-stage__actions')
    expect(template).not.toContain('control-stage__actions')
    expect(template).not.toContain('EXPERT_CATEGORY_CODES')
    expect(template).not.toContain('TEAM_CATEGORY_CODES')
  })

  it('stretches the input in the search row and keeps the refresh button on its right', async () => {
    mocks.handler = layoutHandler()
    const root = mountView()
    await settle()

    const searchRow = root.querySelector('.mk-header__search-row')
    expect(searchRow).not.toBeNull()
    const children = [...(searchRow?.children ?? [])]
    expect(children.map(el => el.className)).toEqual([
      'mk-search-wrap',
      'btn btn--ghost mk-header__refresh',
    ])
    expect(searchRow?.querySelector('.mk-search-input')).not.toBeNull()
  })

  it('puts the kind tabs on their own left-aligned row', async () => {
    mocks.handler = layoutHandler()
    const root = mountView()
    await settle()

    const kindRow = root.querySelector('.mk-header__kind-row')
    expect(kindRow).not.toBeNull()
    expect(kindRow?.querySelectorAll('.mk-kind-tabs__tab')).toHaveLength(4)
    // The board row also carries the search-scope caption on its right; the
    // tabs themselves stay left-aligned in their own row, away from the input.
    expect(kindRow?.querySelector('.mk-scope-hint')?.textContent).toContain('Searching in')
    expect(kindRow?.querySelector('.mk-search-input')).toBeNull()
    expect(kindRow?.querySelector('.btn')).toBeNull()
  })

  it('keeps the wrapping chip row a sibling line above the count', () => {
    // Layout intent that a DOM-free assertion can still pin: the header is a
    // column stack, the chip row wraps instead of scrolling, and the input
    // shrinks inside its row (so 1024px cannot clip the tabs off-screen).
    expect(viewSource).toMatch(/\.mk-header \{[^}]*flex-direction: column/)
    expect(viewSource).toMatch(/\.mk-header \{[^}]*align-items: stretch/)
    expect(viewSource).toMatch(/\.mk-categories \{[^}]*flex-wrap: wrap/)
    expect(viewSource).toMatch(/\.mk-categories \{[^}]*width: 100%/)
    expect(viewSource).toMatch(/\.mk-header__search-row \.mk-search-wrap \{[^}]*flex: 1 1 auto/)
    expect(viewSource).toMatch(/\.mk-header__search-row \.mk-search-wrap \{[^}]*min-width: 0/)
    expect(viewSource).toMatch(/\.mk-header__kind-row \{[^}]*justify-content: flex-start/)
    expect(viewSource).toMatch(/\.mk-header__kind-row \{[^}]*width: 100%/)
  })

})

describe('MarketView plug-in empty state', () => {
  function emptyHandler(rows: MarketSearchRow[]) {
    return (method: string, params?: unknown): unknown => {
      if (method !== 'market.search') return defaultHandler(method, params)
      return { ok: true, data: { success: true, data: rows, total: rows.length, categories: [] } }
    }
  }

  function kindTab(root: HTMLElement, label: string): Element | undefined {
    return [...root.querySelectorAll('.mk-kind-tabs__tab')]
      .find(el => el.textContent?.trim() === label)
  }

  it('explains a plugin tab with no rows as a registration gap', async () => {
    mocks.handler = (method: string, params?: unknown): unknown => {
      if (method !== 'market.search') return defaultHandler(method, params)
      // The All-kinds page has a skill row; the plugin tab has nothing at all.
      const { kind = '' } = (params ?? {}) as { kind?: string }
      const rows = kind === 'plugin' ? [] : [alpha]
      return { ok: true, data: { success: true, data: rows, total: rows.length, categories: [] } }
    }
    const root = mountView()
    await settle()
    click(kindTab(root, 'Plugin'))
    await settle()

    expect(root.querySelector('.mk-empty')).not.toBeNull()
    const hint = root.querySelector('[data-testid="market-plugin-empty-hint"]')
    expect(hint?.textContent).toContain('Register a plug-in source')
    expect(hint?.textContent).toContain('rebuild the index')
    // The generic hint stays: the plugin hint adds the source path, it does not
    // replace the search advice.
    expect(root.querySelectorAll('.mk-empty__hint')).toHaveLength(2)
  })

  it('leaves the empty state of the other kinds unchanged', async () => {
    mocks.handler = emptyHandler([])
    const root = mountView()
    await settle()

    expect(root.querySelector('.mk-empty')).not.toBeNull()
    expect(root.querySelector('[data-testid="market-plugin-empty-hint"]')).toBeNull()
    expect(root.querySelectorAll('.mk-empty__hint')).toHaveLength(1)

    click(kindTab(root, 'Skill'))
    await settle()
    expect(root.querySelector('[data-testid="market-plugin-empty-hint"]')).toBeNull()

    click(kindTab(root, 'Expert'))
    await settle()
    expect(root.querySelector('[data-testid="market-plugin-empty-hint"]')).toBeNull()
  })

  it('localizes the plugin hint', async () => {
    mocks.handler = emptyHandler([])
    const root = mountView('zh-Hans')
    await settle()
    click(kindTab(root, '插件'))
    await settle()

    expect(root.querySelector('[data-testid="market-plugin-empty-hint"]')?.textContent)
      .toContain('插件来源')
  })
})

describe('MarketView local expert select-to-activate (Q1)', () => {
  const localExpert: MarketSearchRow = {
    id: 'expert.demo.code-reviewer',
    kind: 'expert',
    name: 'Code Reviewer',
    summary: 'Reviews code against the team conventions',
    tags: ['demo'],
    version: '1.0.0',
    adapter: 'local',
    installable: true,
  }

  function localSearchEnvelope() {
    return { ok: true, data: { success: true, data: [localExpert], total: 1 } }
  }

  it('offers activate (not bare install) and installs then opens a chat', async () => {
    mocks.handler = (method: string, params?: unknown) => {
      if (method === 'market.search') return localSearchEnvelope()
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    const activate = root.querySelector('.mk-card__activate')
    expect(activate).toBeTruthy()
    expect(root.querySelector('.mk-card__install')).toBeNull()

    click(activate)
    await settle()

    expect(installCalls().length).toBeGreaterThanOrEqual(1)
    expect(mocks.sessionCreate).toHaveBeenCalled()
    expect(mocks.routerPush).toHaveBeenCalledWith({
      path: '/chat',
      query: { session: 'agent:demo-code-reviewer:webchat:cafe1234' },
    })
  })

  it('does not open a chat when activation fails', async () => {
    mocks.handler = (method: string, params?: unknown) => {
      if (method === 'market.search') return localSearchEnvelope()
      if (method === 'market.install') return { ok: true, data: { success: false, message: 'nope' } }
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    click(root.querySelector('.mk-card__activate'))
    await settle()

    expect(mocks.sessionCreate).not.toHaveBeenCalled()
    expect(mocks.routerPush).not.toHaveBeenCalled()
  })
})

// The chat expert picker's "summon more experts" footer entry routes here with
// `?kind=expert`; the board must be preselected from the query instead of always
// opening on the default board.
describe('MarketView board deep link (?kind=)', () => {
  const kindLabels = en.market.kind as Record<string, string>

  function activeTab(root: HTMLElement): string {
    const selected = Array.from(root.querySelectorAll('.mk-kind-tabs__tab[aria-selected="true"]'))
    expect(selected).toHaveLength(1)
    return selected[0]?.textContent?.trim() ?? ''
  }

  it('opens the board named by ?kind= and scopes the first search to it', async () => {
    mocks.routeQuery = { kind: 'team' }
    const root = mountView()
    await settle()

    expect(activeTab(root)).toBe(kindLabels.team)
    const first = mocks.calls.find(entry => entry.method === 'market.search')
    expect(first?.params).toMatchObject({ query: '', kind: 'team' })
  })

  it('ignores an unknown ?kind= and keeps the default expert board', async () => {
    mocks.routeQuery = { kind: 'bogus' }
    const root = mountView()
    await settle()

    expect(activeTab(root)).toBe(kindLabels.expert)
    const first = mocks.calls.find(entry => entry.method === 'market.search')
    expect(first?.params).toMatchObject({ query: '', kind: 'expert' })
  })
})
