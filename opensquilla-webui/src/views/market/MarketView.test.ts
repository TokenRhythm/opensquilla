// @vitest-environment happy-dom
import { createApp, nextTick } from 'vue'
import { createI18n } from 'vue-i18n'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import MarketView from '@/views/market/MarketView.vue'
import en from '@/locales/en.json'
import type { MarketSearchRow } from '@/types/market'

// t4 view contract: the market panel drives browse/search/detail/install/
// uninstall over the existing `market.*` RPC methods only (mocked transport,
// no new HTTP surface), including the CLI exit-3 risk gate and the uninstall
// double-confirmation.

const ALL_METHODS = [
  'market.search',
  'market.info',
  'market.sources',
  'market.outdated',
  'market.index.build',
  'market.install',
  'market.uninstall',
]

const mocks = vi.hoisted(() => ({
  calls: [] as Array<{ method: string; params?: unknown }>,
  methods: [] as string[],
  handler: (_method: string, _params?: unknown): unknown => ({ ok: true, data: {} }),
  confirm: vi.fn(async (_options: unknown) => true),
  pushToast: vi.fn(),
  owner: { value: true },
}))

vi.mock('@/stores/rpc', () => ({
  useRpcStore: () => ({
    supportsMethod: (name: string) => mocks.methods.includes(name),
    // The real pinia store exposes isLocalOwner as an unwrapped boolean.
    get isLocalOwner() {
      return mocks.owner.value
    },
    call: async (method: string, params?: unknown) => {
      mocks.calls.push({ method, params })
      return mocks.handler(method, params)
    },
  }),
}))

vi.mock('@/composables/useConfirm', () => ({
  useConfirm: () => ({ confirm: mocks.confirm }),
}))

vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({ pushToast: mocks.pushToast }),
}))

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

function mountView(): HTMLDivElement {
  const i18n = createI18n({ legacy: false, locale: 'en', messages: { en } })
  host = document.createElement('div')
  document.body.appendChild(host)
  app = createApp(MarketView)
  app.use(i18n)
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
  mocks.methods = [...ALL_METHODS]
  mocks.handler = defaultHandler
  mocks.owner.value = true
  mocks.confirm.mockReset()
  mocks.confirm.mockImplementation(async () => true)
  mocks.pushToast.mockReset()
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

  it('filters through the kind selector via market.search params', async () => {
    const root = mountView()
    await settle()
    mocks.calls = []

    const select = root.querySelector('.mk-kind-filter__select') as HTMLSelectElement
    select.value = 'plugin'
    select.dispatchEvent(new Event('change'))
    await settle()

    const search = mocks.calls.find(entry => entry.method === 'market.search')
    expect(search?.params).toMatchObject({ query: '', kind: 'plugin' })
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
    // t16/F10: the banner must sit in the main column itself — not nested in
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

    // The ErrorState replaces the card list, but the t12 banners stay visible.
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

    // U5 (captain ruling): market.index.build stays CLI-only — the GUI never
    // calls it and offers no trigger.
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
