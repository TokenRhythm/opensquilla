import { ref } from 'vue'
import type {
  MarketCategoryFacet,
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
 * Coerce the wire facet into `{ code, count }` entries. Anything without a
 * non-empty code or a positive finite count is dropped: a zero-count chip would
 * claim a category the index does not actually have.
 */
function asCategoryFacet(value: unknown): MarketCategoryFacet[] {
  if (!Array.isArray(value)) return []
  const facet: MarketCategoryFacet[] = []
  for (const entry of value) {
    if (!entry || typeof entry !== 'object') continue
    const record = entry as Record<string, unknown>
    const code = typeof record.code === 'string' ? record.code.trim() : ''
    const count = Number(record.count)
    if (!code || !Number.isFinite(count) || count <= 0) continue
    facet.push({ code, count })
  }
  return facet
}

/**
 * One installed marketplace item as reported by the additive `installed`
 * snapshot on `market.outdated` (SPEC-006 §3 follow-up). Only `listingId` is
 * mandatory: the snapshot is the registry's own install ledger, so an older
 * daemon that reports nothing but ids still yields usable lock truth, and
 * unknown extra fields are ignored instead of failing the whole refresh.
 */
export type MarketInstalledRow = {
  listingId: string
  kind?: string
  installId?: string
  name?: string
  version?: string
  digest?: string
  metadataOnly?: boolean
}

/**
 * Junk-tolerant parse of the installed snapshot. Rows without a usable
 * `listingId` are dropped (they cannot be keyed), and every optional field is
 * only kept when its wire type matches — a wrong-typed field must not poison
 * the uninstall path with a non-string installId.
 */
function asInstalledRows(value: unknown): MarketInstalledRow[] {
  if (!Array.isArray(value)) return []
  const rows: MarketInstalledRow[] = []
  for (const entry of value) {
    if (!entry || typeof entry !== 'object') continue
    const record = entry as Record<string, unknown>
    const listingId = typeof record.listingId === 'string' ? record.listingId.trim() : ''
    if (!listingId) continue
    const row: MarketInstalledRow = { listingId }
    if (typeof record.kind === 'string') row.kind = record.kind
    if (typeof record.installId === 'string' && record.installId.trim()) {
      row.installId = record.installId
    }
    if (typeof record.name === 'string') row.name = record.name
    if (typeof record.version === 'string') row.version = record.version
    if (typeof record.digest === 'string') row.digest = record.digest
    if (typeof record.metadataOnly === 'boolean') row.metadataOnly = record.metadataOnly
    rows.push(row)
  }
  return rows
}

/**
 * Read-only market queries (SPEC-006 §2): search rows, outdated badges, the
 * installed snapshot and the sources sidebar. No mutation state lives here —
 * install/uninstall side effects belong to useMarketInstall/useMarketActivation.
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
  // Category facet of the latest search: kind-scoped counts reported by the
  // server. Skill indexes carry the SkillHub official 13 categories (+91-Other,
  // no 90-Uncategorized bucket); expert/team keep the 01-15 axis. Empty means
  // "this kind has no categorized rows" (e.g. plug-ins), and the view then
  // renders no category axis at all instead of inventing a code table.
  const searchCategories = ref<MarketCategoryFacet[]>([])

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
        searchCategories.value = asCategoryFacet(data.categories)
      } else {
        rows.value = []
        searchTotal.value = 0
        searchCategories.value = []
        searchError.value = marketFailureMessage(data) || null
      }
    } catch (error) {
      rows.value = []
      searchTotal.value = 0
      searchCategories.value = []
      searchError.value = error instanceof Error ? error.message : String(error)
    } finally {
      searchBusy.value = false
      searched.value = true
    }
  }

  // -- outdated badges + installed snapshot ----------------------------------
  // Both maps come from the same `market.outdated` envelope: `data.data` keeps
  // the outdated rows (what the badge/update button shows) and `data.installed`
  // is the additive lock snapshot (what the registry actually tracks). Keeping
  // them in one round-trip is what lets the card, the badge and the uninstall
  // action agree after a single refresh.
  const outdatedByListing = ref<Record<string, MarketOutdatedRow>>({})
  const installedByListing = ref<Record<string, MarketInstalledRow>>({})

  async function refreshOutdated(): Promise<void> {
    if (!supports('market.outdated')) return
    try {
      const envelope = await request<MarketEnvelope>('market.outdated')
      const data = envelope?.ok ? envelope.data : null
      const list = data ? asRows<MarketOutdatedRow>(data.data) : []
      const next: Record<string, MarketOutdatedRow> = {}
      for (const row of list) {
        if (row && row.listingId) next[row.listingId] = row
      }
      outdatedByListing.value = next
      // Only replace the snapshot when the server actually sent one: a daemon
      // that predates the additive field must not make every installed card
      // look absent, and a failed call must keep the last known ledger.
      // Additive field unknown to MarketResultData: read it structurally so the
      // shared wire type stays untouched until the daemon contract lands.
      const installedRaw = (data as Record<string, unknown> | null)?.installed
      if (Array.isArray(installedRaw)) {
        const installed: Record<string, MarketInstalledRow> = {}
        for (const row of asInstalledRows(installedRaw)) {
          installed[row.listingId] = row
        }
        installedByListing.value = installed
      }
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
    searchCategories,
    search,
    outdatedByListing,
    installedByListing,
    refreshOutdated,
    sourceRows,
    indexStamp,
    sourcesError,
    sourcesBusy,
    refreshSources,
  }
}
