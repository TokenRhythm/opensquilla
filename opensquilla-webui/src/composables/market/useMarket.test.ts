// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  listingLocaleKey,
  localizedListingField,
  marketFailureMessage,
  riskMarkerTone,
  useMarket,
} from '@/composables/market/useMarket'
import type { MarketListingPayload, MarketResultData } from '@/types/market'

// t4 pure-helper contract: locale collapse (ADR 0005), marker tones, and the
// single failure-message extractor every RPC path shares.

// t12-①: the detail-cache contract below drives useMarket through a mocked
// rpc store — vi.mock is file-scoped and does not affect the pure helpers.
const mocks = vi.hoisted(() => ({
  calls: [] as Array<{ method: string; params?: unknown }>,
  methods: [] as string[],
  handler: (_method: string, _params?: unknown): unknown => ({ ok: true, data: { success: true } }),
}))

vi.mock('@/stores/rpc', () => ({
  useRpcStore: () => ({
    supportsMethod: (name: string) => mocks.methods.includes(name),
    call: async (method: string, params?: unknown) => {
      mocks.calls.push({ method, params })
      return mocks.handler(method, params)
    },
  }),
}))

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
    const market = useMarket()
    await market.openInfo('demo.alpha')
    await market.openInfo('demo.alpha')

    expect(infoCallCount()).toBe(1)
    expect(market.infoListing.value?.id).toBe('demo.alpha')
    expect(market.infoError.value).toBeNull()
  })

  it('fills the drawer synchronously on a cache hit', async () => {
    const market = useMarket()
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
    const market = useMarket()
    await Promise.all([market.openInfo('demo.alpha'), market.openInfo('demo.alpha')])

    expect(infoCallCount()).toBe(1)
    expect(market.infoListing.value?.id).toBe('demo.alpha')
  })

  it('keeps separate cache entries per listing id', async () => {
    const market = useMarket()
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
    const market = useMarket()

    await market.openInfo('demo.alpha')
    expect(market.infoError.value).toBe('catalog busy')
    expect(market.infoListing.value).toBeNull()

    await market.openInfo('demo.alpha')
    expect(market.infoError.value).toBeNull()
    expect(market.infoListing.value?.id).toBe('demo.alpha')
    expect(infoCallCount()).toBe(2)
  })

  it('drops the cache entry after a successful install and tracks the session install', async () => {
    const market = useMarket()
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
    const market = useMarket()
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
