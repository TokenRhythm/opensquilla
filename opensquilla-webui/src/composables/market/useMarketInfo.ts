import { ref, type Ref } from 'vue'
import type { MarketEnvelope, MarketInfoMeta, MarketListingPayload } from '@/types/market'
import {
  asRows,
  marketFailureMessage,
  type MarketRequest,
  type MarketSupports,
} from './marketResult'

/**
 * Info drawer state + per-listing detail cache (SPEC-006 §2, SPEC-001 I3).
 * A listing's detail payload is stable until install/uninstall rewrites it,
 * so loaded results are served from the cache and repeated opens issue no
 * second `market.info`. Concurrent opens of the same id merge onto one
 * in-flight promise; failures are never cached, so a retry re-fetches.
 */

/** Cached `market.info` result for one listing. */
interface MarketInfoEntry {
  listing: MarketListingPayload | null
  meta: MarketInfoMeta | null
}

/**
 * Narrow read handle over the detail cache for the installed-state machine
 * (useMarketActivation): team roster/lead resolution reads cached payloads.
 * The cache is a plain Map outside Vue's reactivity; `version` is the tick
 * consumers depend on so template callers re-evaluate when an entry lands
 * or is invalidated (SPEC-008 §9).
 */
export interface MarketInfoCache {
  readonly version: Ref<number>
  /** Cached detail payload, or null when never loaded / invalidated. */
  listingOf(listingId: string): MarketListingPayload | null
  /** Drop the cached detail (mutations rewrite it server-side). */
  invalidate(listingId: string): void
}

export function useMarketInfo(deps: {
  request: MarketRequest
  supports: MarketSupports
}) {
  const { request, supports } = deps

  const infoLoading = ref(false)
  const infoError = ref<string | null>(null)
  const infoListing = ref<MarketListingPayload | null>(null)
  const infoMeta = ref<MarketInfoMeta | null>(null)

  const infoCache = new Map<string, MarketInfoEntry>()
  const infoInflight = new Map<string, Promise<MarketInfoEntry>>()
  const infoCacheVersion = ref(0)
  let activeInfoId = ''

  /** One fetch per listing id; failures are never cached, so retry re-fetches. */
  function ensureInfo(listingId: string): Promise<MarketInfoEntry> {
    const inflight = infoInflight.get(listingId)
    if (inflight) return inflight
    const promise = (async (): Promise<MarketInfoEntry> => {
      const envelope = await request<MarketEnvelope>('market.info', { listingId })
      const data = envelope?.data ?? {}
      if (envelope?.ok && data.success !== false) {
        return {
          listing: (data.item ?? null) as MarketListingPayload | null,
          meta: asRows<MarketInfoMeta>(data.data)[0] ?? null,
        }
      }
      throw new Error(marketFailureMessage(data))
    })()
    infoInflight.set(listingId, promise)
    void promise
      .catch(() => undefined)
      .finally(() => {
        if (infoInflight.get(listingId) === promise) infoInflight.delete(listingId)
      })
    return promise
  }

  /** Drop the cached detail for one listing (mutations change it server-side). */
  function invalidateInfo(listingId: string): void {
    infoCache.delete(listingId)
    infoCacheVersion.value += 1
  }

  async function openInfo(listingId: string): Promise<void> {
    if (!supports('market.info')) return
    activeInfoId = listingId
    const cached = infoCache.get(listingId)
    if (cached) {
      // Cache hit: render straight away with no second round-trip.
      infoError.value = null
      infoLoading.value = false
      infoListing.value = cached.listing
      infoMeta.value = cached.meta
      return
    }
    infoLoading.value = true
    infoError.value = null
    infoListing.value = null
    infoMeta.value = null
    try {
      const entry = await ensureInfo(listingId)
      infoCache.set(listingId, entry)
      infoCacheVersion.value += 1
      if (activeInfoId !== listingId) return
      infoListing.value = entry.listing
      infoMeta.value = entry.meta
    } catch (error) {
      if (activeInfoId !== listingId) return
      infoError.value = error instanceof Error ? error.message : String(error)
    } finally {
      if (activeInfoId === listingId) infoLoading.value = false
    }
  }

  function closeInfo(): void {
    activeInfoId = ''
    infoListing.value = null
    infoMeta.value = null
    infoError.value = null
  }

  const cache: MarketInfoCache = {
    version: infoCacheVersion,
    listingOf: listingId => infoCache.get(listingId)?.listing ?? null,
    invalidate: invalidateInfo,
  }

  return {
    infoLoading,
    infoError,
    infoListing,
    infoMeta,
    openInfo,
    closeInfo,
    cache,
  }
}
