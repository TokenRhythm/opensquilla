// @vitest-environment happy-dom
import { createApp, nextTick, reactive } from 'vue'
import { AGENT_CATALOG_KEY } from '@/modules/agentCatalog'
import { GATEWAY_ACCESS_KEY, type GatewayAccess, type GatewayAvailability } from '@/modules/gatewayAccess'
import { MARKET_CATALOG_KEY } from '@/modules/marketCatalog'
import { SESSION_LIFECYCLE_KEY, type SessionLifecycle } from '@/modules/sessionLifecycle'
import { createI18n } from 'vue-i18n'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import MarketView from '@/views/market/MarketView.vue'
import { MARKET_METHODS } from '@/composables/market/useMarket'
import en from '@/locales/en.json'
import type { MarketSearchRow } from '@/types/market'

// Deep-link / capability-handshake contract.
//
// A direct navigation (or a reload) on /market mounts this view before the
// Gateway hello lands. `supports('market.search')` is false during that window
// for exactly the same reason it is false on a Gateway that has no market
// surface at all, so the view must tell the two apart: spinner while the
// handshake is in flight, the unsupported notice only after a connected
// Gateway answered, and one search as soon as the capability shows up. The old
// mount-only guard rendered an empty board forever on the deep-link path.

const mocks = vi.hoisted(() => ({
  calls: [] as Array<{ method: string; params?: unknown }>,
  handler: (_method: string, _params?: unknown): unknown => ({ ok: true, data: {} }),
  confirm: vi.fn(async (_options: unknown) => true),
  pushToast: vi.fn(),
  routerPush: vi.fn(async (_location: unknown) => undefined),
  agents: { value: [] as Array<{ id: string }> },
  sessionCreate: vi.fn(async (_request: unknown) => ({
    key: 'agent:demo.expert:webchat:cafe1234',
    sessionId: 'sess-demo',
  })),
}))

// `supports()` reads this reactive record, so a test can model the hello frame
// landing after the view has already rendered (the deep-link race).
const capabilities = reactive({ methods: [] as string[] })

// The app-level projection is the readiness authority: `preparing` while the
// hello is in flight, `available` once the Gateway answered authoritatively.
const gatewayState = reactive({ availability: 'preparing' as GatewayAvailability })
const gatewayAccess = {
  get availability() {
    return gatewayState.availability
  },
} as unknown as GatewayAccess

const marketCatalog = {
  supports: (name: string) => capabilities.methods.includes(name),
  isLocalOwner: () => true,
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

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: mocks.routerPush }),
  // The view reads `?kind=` for board deep links (the chat picker's hand-off).
  useRoute: () => ({ query: {} }),
}))

const agentCatalog = { list: async () => mocks.agents.value }
const sessionLifecycle = {
  create: (request: unknown) => mocks.sessionCreate(request),
} as unknown as SessionLifecycle

const expertRow: MarketSearchRow = {
  id: 'demo.expert',
  kind: 'expert',
  name: 'Demo Expert',
  summary: 'A first listing',
  tags: ['demo'],
  version: '1.0.0',
  adapter: 'tap',
  installable: true,
}

const SOURCES_ENVELOPE = {
  ok: true,
  data: {
    success: true,
    data: [{ adapter: 'bundled', id: 'builtin', detail: '', registered: true, available: true }],
    item: { lastBuild: '2026-11-01T00:00:00Z', listings: 1 },
  },
}

function defaultHandler(method: string, params?: unknown): unknown {
  switch (method) {
    case 'market.search':
      return { ok: true, data: { success: true, data: [expertRow], total: 1, categories: [] } }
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

function mountView(): HTMLDivElement {
  const i18n = createI18n({ legacy: false, locale: 'en', messages: { en } })
  host = document.createElement('div')
  document.body.appendChild(host)
  app = createApp(MarketView)
  app.use(i18n)
  app.provide(MARKET_CATALOG_KEY, marketCatalog)
  app.provide(AGENT_CATALOG_KEY, agentCatalog)
  app.provide(SESSION_LIFECYCLE_KEY, sessionLifecycle)
  app.provide(GATEWAY_ACCESS_KEY, gatewayAccess)
  app.mount(host)
  return host
}

function flushPromises(): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, 0))
}

async function settle(): Promise<void> {
  for (let pass = 0; pass < 6; pass += 1) {
    await flushPromises()
    await nextTick()
  }
}

function callsOf(method: string): Array<{ method: string; params?: unknown }> {
  return mocks.calls.filter(entry => entry.method === method)
}

function card(root: HTMLDivElement, listingId: string): Element | null {
  return root.querySelector(`article.mk-card[data-listing-id="${listingId}"]`)
}

beforeEach(() => {
  mocks.calls = []
  mocks.handler = defaultHandler
  mocks.confirm.mockReset()
  mocks.confirm.mockImplementation(async () => true)
  mocks.pushToast.mockReset()
  mocks.routerPush.mockReset()
  mocks.routerPush.mockImplementation(async () => undefined)
  mocks.agents.value = []
  mocks.sessionCreate.mockReset()
  mocks.sessionCreate.mockImplementation(async () => ({
    key: 'agent:demo.expert:webchat:cafe1234',
    sessionId: 'sess-demo',
  }))
  capabilities.methods = []
  gatewayState.availability = 'preparing'
  localStorage.clear()
})

afterEach(() => {
  app?.unmount()
  app = null
  host?.remove()
  host = null
  document.body.innerHTML = ''
})

describe('MarketView capability handshake', () => {
  it('spins instead of claiming unsupported while the hello is in flight', async () => {
    const root = mountView()
    await settle()

    expect(root.querySelector('[data-testid="market-negotiating"]')).not.toBeNull()
    expect(root.querySelector('.mk-body')).toBeNull()
    expect(root.textContent).not.toContain(en.market.view.unsupported)
    // Nothing may be asked of a surface that has not been negotiated yet.
    expect(mocks.calls).toEqual([])
  })

  it('loads the board once the deep-linked mount negotiates market.search', async () => {
    const root = mountView()
    await settle()
    expect(root.querySelector('[data-testid="market-negotiating"]')).not.toBeNull()

    // The hello frame lands: capabilities and transport availability flip
    // together, exactly as the Gateway adapter reports them.
    capabilities.methods = [...MARKET_METHODS]
    gatewayState.availability = 'available'
    await settle()

    expect(root.querySelector('[data-testid="market-negotiating"]')).toBeNull()
    expect(card(root, 'demo.expert')).not.toBeNull()
    expect(root.querySelector('[data-testid="market-count"]')?.textContent).toContain('1 listing')
    // The sidebar stamp rides the same bootstrap, so its counters are filled.
    expect(callsOf('market.search')).toHaveLength(1)
    expect(callsOf('market.sources')).toHaveLength(1)
    expect(callsOf('market.outdated')).toHaveLength(1)
  })

  it('never double-fetches when support and availability land in one flush', async () => {
    const root = mountView()
    await settle()

    capabilities.methods = [...MARKET_METHODS]
    gatewayState.availability = 'available'
    await settle()
    await settle()

    expect(callsOf('market.search')).toHaveLength(1)
    expect(callsOf('market.outdated')).toHaveLength(1)
    expect(callsOf('market.sources')).toHaveLength(1)
    expect(card(root, 'demo.expert')).not.toBeNull()
  })

  it('keeps the unsupported notice when a connected Gateway lacks market.search', async () => {
    gatewayState.availability = 'available'
    const root = mountView()
    await settle()

    expect(root.querySelector('[data-testid="market-negotiating"]')).toBeNull()
    expect(root.querySelector('.mk-body')).toBeNull()
    expect(root.textContent).toContain(en.market.view.unsupported)
    // A missing capability is not probed: no market.* request is ever sent.
    expect(mocks.calls).toEqual([])
  })

  it('renders the same board on the already-negotiated SPA path', async () => {
    capabilities.methods = [...MARKET_METHODS]
    gatewayState.availability = 'available'
    const root = mountView()
    await settle()

    expect(root.querySelector('[data-testid="market-negotiating"]')).toBeNull()
    expect(card(root, 'demo.expert')).not.toBeNull()
    expect(callsOf('market.search')).toHaveLength(1)
  })

  // t4 low F3: the bootstrap latch was set before the request, so a first load
  // that failed left the board empty until the user found the manual retry.
  it('retries the first load once when the market index is briefly unavailable', async () => {
    let searches = 0
    mocks.handler = (method, params) => {
      if (method === 'market.search') {
        searches += 1
        if (searches === 1) throw new Error('market index warming up')
      }
      return defaultHandler(method, params)
    }

    const root = mountView()
    await settle()
    capabilities.methods = [...MARKET_METHODS]
    gatewayState.availability = 'available'
    await settle()

    expect(searches).toBe(2)
    expect(card(root, 'demo.expert')).not.toBeNull()
  })

  it('releases the bootstrap latch for a later capability signal after two failures', async () => {
    let searches = 0
    mocks.handler = (method, params) => {
      if (method === 'market.search') {
        searches += 1
        if (searches <= 2) throw new Error('market index offline')
      }
      return defaultHandler(method, params)
    }

    capabilities.methods = [...MARKET_METHODS]
    gatewayState.availability = 'available'
    const root = mountView()
    await settle()
    expect(searches).toBe(2)

    // A reconnect hello re-announces the same capability; a latched bootstrap
    // would ignore it and leave the board empty forever.
    gatewayState.availability = 'preparing'
    await settle()
    gatewayState.availability = 'available'
    await settle()

    expect(searches).toBe(3)
    expect(card(root, 'demo.expert')).not.toBeNull()
  })

  it('keeps the manual retry usable after a failed first load', async () => {
    let searches = 0
    mocks.handler = (method, params) => {
      if (method === 'market.search') {
        searches += 1
        if (searches <= 2) throw new Error('market index offline')
      }
      return defaultHandler(method, params)
    }

    capabilities.methods = [...MARKET_METHODS]
    gatewayState.availability = 'available'
    const root = mountView()
    await settle()

    const retry = root.querySelector<HTMLButtonElement>('.error-state__retry')
    expect(retry).not.toBeNull()
    retry!.click()
    await settle()

    expect(searches).toBe(3)
    expect(card(root, 'demo.expert')).not.toBeNull()
  })

  it('recovers a settled-unsupported board when the capability turns up later', async () => {
    gatewayState.availability = 'available'
    const root = mountView()
    await settle()
    expect(root.textContent).toContain(en.market.view.unsupported)

    // e.g. a reconnect that lands on an upgraded Gateway.
    capabilities.methods = [...MARKET_METHODS]
    await settle()

    expect(root.querySelector('.mk-body')).not.toBeNull()
    expect(card(root, 'demo.expert')).not.toBeNull()
    expect(callsOf('market.search')).toHaveLength(1)
  })
})
