// @vitest-environment happy-dom
import { createApp, nextTick } from 'vue'
import { AGENT_CATALOG_KEY } from '@/modules/agentCatalog'
import { MARKET_CATALOG_KEY } from '@/modules/marketCatalog'
import { SESSION_LIFECYCLE_KEY, SessionLifecycleError, type SessionLifecycle } from '@/modules/sessionLifecycle'
import { createI18n } from 'vue-i18n'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import MarketView from '@/views/market/MarketView.vue'
import { MARKET_METHODS } from '@/composables/market/useMarket'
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
  adapter: 'bundled',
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
    item: { ...alpha, source: { adapter: 'bundled', identifier: 'demo.alpha' } },
    data: [{
      riskMarkers: ['T3:download-install'],
      installable: true,
      sourceResolution: { source: 'bundled', identifier: 'demo.alpha' },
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

  it('renders five kind tabs with "All kinds" active by default', async () => {
    const root = mountView()
    await settle()

    const tabs = [...root.querySelectorAll('.mk-kind-tabs__tab')]
    expect(tabs.map(el => el.textContent?.trim()))
      .toEqual(['All kinds', 'Skill', 'Plugin', 'Expert', 'Team'])
    expect(root.querySelector('.mk-kind-tabs')?.getAttribute('role')).toBe('tablist')
    expect(tabs.every(el => el.getAttribute('role') === 'tab')).toBe(true)
    expect(tabs[0].classList.contains('is-active')).toBe(true)
    expect(tabs[0].getAttribute('aria-selected')).toBe('true')
    expect(tabs.slice(1).every(el => el.getAttribute('aria-selected') === 'false')).toBe(true)
  })

  it('moves the active highlight to the clicked kind tab', async () => {
    const root = mountView()
    await settle()

    click([...root.querySelectorAll('.mk-kind-tabs__tab')]
      .find(el => el.textContent?.trim() === 'Expert'))
    await settle()

    const after = [...root.querySelectorAll('.mk-kind-tabs__tab')]
    const expert = after.find(el => el.textContent?.trim() === 'Expert')
    expect(expert?.classList.contains('is-active')).toBe(true)
    expect(expert?.getAttribute('aria-selected')).toBe('true')
    expect(after[0].classList.contains('is-active')).toBe(false)
    expect(after.filter(el => el.classList.contains('is-active'))).toHaveLength(1)
  })

  it('renders localized kind tab labels under zh-Hans', async () => {
    const root = mountView('zh-Hans')
    await settle()

    const tabs = [...root.querySelectorAll('.mk-kind-tabs__tab')]
    expect(tabs.map(el => el.textContent?.trim()))
      .toEqual(['全部类型', '技能', '插件', '专家', '团队'])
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
    expect(tabs).toHaveLength(5)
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
    expect(call?.params).toMatchObject({ listingId: 'demo.alpha' })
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
    click(root.querySelector('.mk-stage__actions .btn--ghost'))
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

  it('keeps the skill uninstall confirmation free of the agent note', async () => {
    const root = mountView()
    await settle()

    click(root.querySelector('.mk-card__uninstall'))
    await settle()

    const options = mocks.confirm.mock.calls[0][0] as { body: string }
    expect(options.body).not.toContain('activated agent')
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

describe('MarketView expert category filter', () => {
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

  function categoryChips(root: HTMLElement): HTMLButtonElement[] {
    return [...root.querySelectorAll<HTMLButtonElement>('.mk-categories__chip')]
  }

  function chip(root: HTMLElement, code: string): HTMLButtonElement | null {
    return root.querySelector<HTMLButtonElement>(`.mk-categories__chip[data-category="${code}"]`)
  }

  function cardTitles(root: HTMLElement): Array<string | null | undefined> {
    return [...root.querySelectorAll('.mk-card__title')].map(el => el.textContent)
  }

  it('renders All + the 14 catalog categories on the expert tab only', async () => {
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([expertRow])
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()

    // Every other tab keeps the plain search + count layout.
    expect(root.querySelector('[data-testid="market-categories"]')).toBeNull()

    const expertTab = [...root.querySelectorAll('.mk-kind-tabs__tab')]
      .find(el => el.textContent?.trim() === 'Expert')
    click(expertTab)
    await settle()

    const chips = categoryChips(root)
    expect(chips).toHaveLength(15)
    expect(chips[0].textContent?.trim()).toBe('All')
    expect(chips[0].getAttribute('data-category')).toBe('')
    expect(chips[0].getAttribute('aria-pressed')).toBe('true')
    expect(chips.slice(1).map(el => el.getAttribute('data-category'))).toEqual([
      '01-ProductDesign',
      '02-Engineering',
      '03-GameSpatial',
      '04-DataAI',
      '05-MarketingGrowth',
      '06-ContentCreative',
      '07-SalesCommerce',
      '08-FinanceInvestment',
      '09-OperationsHR',
      '10-ProjectQuality',
      '11-SecurityCompliance',
      '12-IndustryConsultant',
      '14-GlobalDevelopment',
      '15-BackToSchool',
    ])
  })

  it('filters the grid and the count, and restores the full list from All', async () => {
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([designExpert, codeExpert])
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()
    const expertTab = [...root.querySelectorAll('.mk-kind-tabs__tab')]
      .find(el => el.textContent?.trim() === 'Expert')
    click(expertTab)
    await settle()
    expect(cardTitles(root)).toEqual(['UI Designer', 'Code Engineer'])
    expect(root.querySelector('[data-testid="market-count"]')?.textContent).toContain('2 listing(s)')

    click(chip(root, '01-ProductDesign'))
    await settle()

    expect(cardTitles(root)).toEqual(['UI Designer'])
    expect(root.querySelector('[data-testid="market-count"]')?.textContent).toContain('1 listing(s)')
    expect(chip(root, '01-ProductDesign')?.getAttribute('aria-pressed')).toBe('true')
    expect(chip(root, '02-Engineering')?.getAttribute('aria-pressed')).toBe('false')

    click(chip(root, ''))
    await settle()

    expect(cardTitles(root)).toEqual(['UI Designer', 'Code Engineer'])
    expect(root.querySelector('[data-testid="market-count"]')?.textContent).toContain('2 listing(s)')
  })

  it('resolves rows the gateway ships without an inline category via market.info', async () => {
    const bareExpert: MarketSearchRow = { ...expertRow, id: 'expert.bare', name: 'Bare Expert' }
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([bareExpert])
      if (method === 'market.info') {
        return {
          ok: true,
          data: {
            success: true,
            item: { ...bareExpert, extra: { category: '02-Engineering' } },
            data: [],
          },
        }
      }
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()
    const expertTab = [...root.querySelectorAll('.mk-kind-tabs__tab')]
      .find(el => el.textContent?.trim() === 'Expert')
    click(expertTab)
    await settle()

    expect(mocks.calls.some(entry => entry.method === 'market.info')).toBe(true)
    click(chip(root, '02-Engineering'))
    await settle()
    expect(cardTitles(root)).toEqual(['Bare Expert'])

    click(chip(root, '01-ProductDesign'))
    await settle()
    expect(cardTitles(root)).toEqual([])
    expect(root.querySelector('.mk-empty')).not.toBeNull()
  })

  it('drops the active category when the kind tab changes', async () => {
    mocks.handler = (method, params) => {
      if (method === 'market.search') return rowsEnvelope([designExpert, codeExpert])
      return defaultHandler(method, params)
    }
    const root = mountView()
    await settle()
    const tab = (label: string) => [...root.querySelectorAll('.mk-kind-tabs__tab')]
      .find(el => el.textContent?.trim() === label)
    click(tab('Expert'))
    await settle()
    click(chip(root, '01-ProductDesign'))
    await settle()
    expect(cardTitles(root)).toEqual(['UI Designer'])

    click(tab('All kinds'))
    await settle()
    click(tab('Expert'))
    await settle()
    expect(chip(root, '')?.getAttribute('aria-pressed')).toBe('true')
    expect(cardTitles(root)).toEqual(['UI Designer', 'Code Engineer'])
  })
})
