import { computed, ref } from 'vue'
import { useRpcStore } from '@/stores/rpc'
import type {
  MarketEnvelope,
  MarketIndexStamp,
  MarketInfoMeta,
  MarketListingPayload,
  MarketOutdatedRow,
  MarketResultData,
  MarketSearchRow,
  MarketSourceRow,
} from '@/types/market'

/**
 * Market panel state over the gateway `market.*` RPC surface (SPEC-006 §2).
 * No new HTTP endpoints: everything rides the existing WebSocket RPC client.
 */

export const MARKET_METHODS = [
  'market.search',
  'market.info',
  'market.sources',
  'market.outdated',
  'market.index.build',
  'market.install',
  'market.uninstall',
] as const

/** UI locales outside the listing i18n table collapse to the base fields. */
export function listingLocaleKey(uiLocale: string): string {
  const base = (uiLocale || '').replace('_', '-').split('-')[0].toLowerCase()
  return base === 'zh' ? 'zh' : 'en'
}

/**
 * Render priority `i18n[locale][field] -> base field` (ADR 0005), mirroring
 * `Listing.localized()` server-side so cards and the drawer agree.
 */
export function localizedListingField(
  listing: MarketListingPayload | null | undefined,
  field: 'name' | 'summary',
  uiLocale: string,
): string {
  if (!listing) return ''
  const table = listing.i18n?.[listingLocaleKey(uiLocale)]
  const translated = table?.[field]
  if (typeof translated === 'string' && translated.trim()) return translated
  const base = (listing as Record<string, unknown>)[field]
  return typeof base === 'string' ? base : ''
}

export type RiskMarkerTone = 'warn' | 'danger'

/**
 * T1 markers are catalogue-attested advisories; T3 markers mean the install
 * performs network/file actions — the stronger visual tone (SPEC-004 §3).
 */
export function riskMarkerTone(marker: string): RiskMarkerTone {
  return marker.trim().toUpperCase().startsWith('T3') ? 'danger' : 'warn'
}

/** First human-readable failure line for a result envelope. */
export function marketFailureMessage(data: MarketResultData | undefined): string {
  const diagnostics = data?.diagnostics ?? []
  const blocking = diagnostics.find(item => item.blocking) ?? diagnostics[0]
  if (blocking?.message) return blocking.message
  return typeof data?.message === 'string' && data.message.trim()
    ? data.message
    : 'The market request failed.'
}

function asRows<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : []
}

export function useMarket() {
  const rpc = useRpcStore()

  const searchSupported = computed(() => rpc.supportsMethod('market.search'))
  const installSupported = computed(() => rpc.supportsMethod('market.install'))

  // -- search ---------------------------------------------------------------
  const rows = ref<MarketSearchRow[]>([])
  const searchBusy = ref(false)
  const searchError = ref<string | null>(null)
  const searchPartial = ref(false)
  const searched = ref(false)

  async function search(query: string, kind = ''): Promise<void> {
    if (!searchSupported.value) return
    searchBusy.value = true
    searchError.value = null
    try {
      const envelope = await rpc.call<MarketEnvelope>('market.search', {
        query,
        ...(kind ? { kind } : {}),
      })
      const data = envelope?.data ?? {}
      if (envelope?.ok && data.success !== false) {
        rows.value = asRows<MarketSearchRow>(data.data)
        searchPartial.value = Boolean(data.partial)
      } else {
        rows.value = []
        searchError.value = marketFailureMessage(data) || null
      }
    } catch (error) {
      rows.value = []
      searchError.value = error instanceof Error ? error.message : String(error)
    } finally {
      searchBusy.value = false
      searched.value = true
    }
  }

  // -- outdated badges -------------------------------------------------------
  const outdatedByListing = ref<Record<string, MarketOutdatedRow>>({})

  async function refreshOutdated(): Promise<void> {
    if (!rpc.supportsMethod('market.outdated')) return
    try {
      const envelope = await rpc.call<MarketEnvelope>('market.outdated')
      const list = envelope?.ok ? asRows<MarketOutdatedRow>(envelope.data?.data) : []
      const next: Record<string, MarketOutdatedRow> = {}
      for (const row of list) {
        if (row && row.listingId) next[row.listingId] = row
      }
      outdatedByListing.value = next
    } catch {
      // Badges are decorative; a failed refresh must not block browsing.
    }
  }

  // -- info drawer -----------------------------------------------------------
  const infoLoading = ref(false)
  const infoError = ref<string | null>(null)
  const infoListing = ref<MarketListingPayload | null>(null)
  const infoMeta = ref<MarketInfoMeta | null>(null)

  /**
   * t12-①: a listing's detail payload is stable until install/uninstall
   * rewrites it, so loaded results are served from `infoCache` and repeated
   * opens issue no second `market.info`. Concurrent opens of the same id
   * merge onto one in-flight promise (`infoInflight`).
   */
  interface MarketInfoEntry {
    listing: MarketListingPayload | null
    meta: MarketInfoMeta | null
  }
  const infoCache = new Map<string, MarketInfoEntry>()
  const infoInflight = new Map<string, Promise<MarketInfoEntry>>()
  let activeInfoId = ''

  /** One fetch per listing id; failures are never cached, so retry re-fetches. */
  function ensureInfo(listingId: string): Promise<MarketInfoEntry> {
    const inflight = infoInflight.get(listingId)
    if (inflight) return inflight
    const promise = (async (): Promise<MarketInfoEntry> => {
      const envelope = await rpc.call<MarketEnvelope>('market.info', { listingId })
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
  }

  async function openInfo(listingId: string): Promise<void> {
    if (!rpc.supportsMethod('market.info')) return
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

  // -- sources sidebar -------------------------------------------------------
  const sourceRows = ref<MarketSourceRow[]>([])
  const indexStamp = ref<MarketIndexStamp | null>(null)
  const sourcesError = ref<string | null>(null)
  const sourcesBusy = ref(false)

  async function refreshSources(): Promise<void> {
    if (!rpc.supportsMethod('market.sources')) return
    sourcesBusy.value = true
    try {
      const envelope = await rpc.call<MarketEnvelope>('market.sources')
      const data = envelope?.data ?? {}
      sourceRows.value = asRows<MarketSourceRow>(data.data)
      indexStamp.value = (data.item ?? null) as MarketIndexStamp | null
      const warning = (data.diagnostics ?? []).find(
        item => item.code === 'MARKET_INDEX_UNAVAILABLE',
      )
      sourcesError.value = envelope?.ok ? (warning?.message ?? null) : marketFailureMessage(data)
    } catch (error) {
      sourceRows.value = []
      sourcesError.value = error instanceof Error ? error.message : String(error)
    } finally {
      sourcesBusy.value = false
    }
  }

  // -- install / uninstall ---------------------------------------------------
  const busyByListing = ref<Record<string, 'install' | 'uninstall' | null>>({})

  /**
   * t12-②: ids installed successfully during this page session. The market.*
   * read surface carries no installed flag on search rows or info meta, so
   * this is the only "we installed something" signal the frontend owns; the
   * view uses it to offer the up-to-date empty state.
   */
  const sessionInstalls = ref<Record<string, boolean>>({})
  const hasSessionInstalls = computed(() => Object.keys(sessionInstalls.value).length > 0)

  function markInstalled(listingId: string): void {
    sessionInstalls.value = { ...sessionInstalls.value, [listingId]: true }
  }

  function markUninstalled(listingId: string): void {
    if (!(listingId in sessionInstalls.value)) return
    const next = { ...sessionInstalls.value }
    delete next[listingId]
    sessionInstalls.value = next
  }

  function setBusy(listingId: string, op: 'install' | 'uninstall' | null): void {
    if (op) busyByListing.value = { ...busyByListing.value, [listingId]: op }
    else {
      const next = { ...busyByListing.value }
      delete next[listingId]
      busyByListing.value = next
    }
  }

  /**
   * One install attempt. `confirmRisk` mirrors CLI `--confirm-risk`; when the
   * gate fires the result carries `needsConfirmation: true` (exit-3 semantics)
   * and the caller must confirm with the user before retrying.
   */
  async function attemptInstall(
    listingId: string,
    confirmRisk: boolean,
  ): Promise<MarketResultData | null> {
    setBusy(listingId, 'install')
    try {
      const envelope = await rpc.call<MarketEnvelope>('market.install', {
        listingId,
        confirmRisk,
      })
      const result = envelope?.data ?? null
      if (result?.success) {
        // t12: a successful install rewrites server-side state — drop any
        // cached detail and record the install for the empty-state hint.
        invalidateInfo(listingId)
        markInstalled(listingId)
      }
      return result
    } catch (error) {
      return {
        success: false,
        operation: 'install',
        message: error instanceof Error ? error.message : String(error),
      }
    } finally {
      setBusy(listingId, null)
    }
  }

  async function attemptUninstall(
    listingId: string,
    installId = '',
  ): Promise<MarketResultData | null> {
    setBusy(listingId, 'uninstall')
    try {
      const envelope = await rpc.call<MarketEnvelope>('market.uninstall', {
        listingId,
        ...(installId ? { installId } : {}),
      })
      const result = envelope?.data ?? null
      if (result?.success) {
        // Mirror of the install path: stale detail must not outlive removal,
        // and the session install set no longer contains this listing.
        invalidateInfo(listingId)
        markUninstalled(listingId)
      }
      return result
    } catch (error) {
      return {
        success: false,
        operation: 'uninstall',
        message: error instanceof Error ? error.message : String(error),
      }
    } finally {
      setBusy(listingId, null)
    }
  }

  return {
    searchSupported,
    installSupported,
    // search
    rows,
    searchBusy,
    searchError,
    searchPartial,
    searched,
    search,
    // outdated
    outdatedByListing,
    refreshOutdated,
    // info
    infoLoading,
    infoError,
    infoListing,
    infoMeta,
    openInfo,
    closeInfo,
    ensureInfo,
    invalidateInfo,
    // sources
    sourceRows,
    indexStamp,
    sourcesError,
    sourcesBusy,
    refreshSources,
    // mutations
    busyByListing,
    attemptInstall,
    attemptUninstall,
    sessionInstalls,
    hasSessionInstalls,
  }
}

export type MarketController = ReturnType<typeof useMarket>
