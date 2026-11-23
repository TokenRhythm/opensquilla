import { ref } from 'vue'
import type {
  MarketEnvelope,
  MarketIndexStamp,
  MarketOutdatedRow,
  MarketSearchRow,
  MarketSourceRow,
} from '@/types/market'
import {
  asRows,
  marketFailureMessage,
  type MarketRequest,
  type MarketSupports,
} from './marketResult'

/**
 * Read-only market queries (SPEC-006 §2): search rows, outdated badges and
 * the sources sidebar. No mutation state lives here — install/uninstall
 * side effects belong to useMarketInstall/useMarketActivation.
 */
export function useMarketSearch(deps: {
  request: MarketRequest
  supports: MarketSupports
}) {
  const { request, supports } = deps

  // -- search ---------------------------------------------------------------
  const rows = ref<MarketSearchRow[]>([])
  const searchBusy = ref(false)
  const searchError = ref<string | null>(null)
  const searchPartial = ref(false)
  const searchTotal = ref(0)
  const searched = ref(false)

  /**
   * Run one search. `category` is the additive server-side filter (SPEC-006 §1
   * addendum): it is applied before the server caps the page, so the returned
   * `total` and rows describe the whole category instead of one unfiltered
   * page. Empty keeps the existing behaviour.
   */
  async function search(query: string, kind = '', category = ''): Promise<void> {
    if (!supports('market.search')) return
    searchBusy.value = true
    searchError.value = null
    try {
      const envelope = await request<MarketEnvelope>('market.search', {
        query,
        ...(kind ? { kind } : {}),
        ...(category ? { category } : {}),
      })
      const data = envelope?.data ?? {}
      if (envelope?.ok && data.success !== false) {
        rows.value = asRows<MarketSearchRow>(data.data)
        // SPEC-005: the server caps the rows it returns and reports the true
        // match count separately, so the header must not equal rows.length.
        const total = Number(data.total)
        searchTotal.value = Number.isFinite(total) && total > 0 ? total : rows.value.length
        searchPartial.value = Boolean(data.partial)
      } else {
        rows.value = []
        searchTotal.value = 0
        searchError.value = marketFailureMessage(data) || null
      }
    } catch (error) {
      rows.value = []
      searchTotal.value = 0
      searchError.value = error instanceof Error ? error.message : String(error)
    } finally {
      searchBusy.value = false
      searched.value = true
    }
  }

  // -- outdated badges -------------------------------------------------------
  const outdatedByListing = ref<Record<string, MarketOutdatedRow>>({})

  async function refreshOutdated(): Promise<void> {
    if (!supports('market.outdated')) return
    try {
      const envelope = await request<MarketEnvelope>('market.outdated')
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

  // -- sources sidebar -------------------------------------------------------
  const sourceRows = ref<MarketSourceRow[]>([])
  const indexStamp = ref<MarketIndexStamp | null>(null)
  const sourcesError = ref<string | null>(null)
  const sourcesBusy = ref(false)

  async function refreshSources(): Promise<void> {
    if (!supports('market.sources')) return
    sourcesBusy.value = true
    try {
      const envelope = await request<MarketEnvelope>('market.sources')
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

  return {
    rows,
    searchBusy,
    searchError,
    searchPartial,
    searchTotal,
    searched,
    search,
    outdatedByListing,
    refreshOutdated,
    sourceRows,
    indexStamp,
    sourcesError,
    sourcesBusy,
    refreshSources,
  }
}
