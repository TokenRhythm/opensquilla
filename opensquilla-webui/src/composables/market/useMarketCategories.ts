import { ref } from 'vue'
import type { MarketEnvelope, MarketListingPayload, MarketSearchRow } from '@/types/market'
import type { MarketRequest, MarketSupports } from './marketResult'

/**
 * Expert-tab category filter (market browse surface).
 *
 * The 14 category codes are index-time data written by the expert-center
 * catalog builder into `extra.category`; the GUI never invents them, so this
 * module only maps a row to its code and localizes the chip labels.
 *
 * `market.search` returns the compact row projection, which some gateway
 * builds narrow to `{id, kind, name, summary, tags, version, adapter,
 * installable, i18n}` — `extra` is then absent. The only existing read that
 * carries `extra` is `market.info` (one listing per call), so rows without an
 * inline category are resolved lazily and cached per listing id. No new RPC
 * method and no new transport is introduced; a failed lookup simply leaves the
 * row under "All", which keeps the filter honest instead of guessing.
 */

/** Sentinel for the unfiltered chip; never a catalog value. */
export const EXPERT_CATEGORY_ALL = ''

/**
 * Category codes in expert-center order (source: listing rows created by the
 * catalog builder). Keep in sync with the index, not with the UI.
 */
export const EXPERT_CATEGORY_CODES = [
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
] as const

export type ExpertCategoryCode = (typeof EXPERT_CATEGORY_CODES)[number]

/** i18n key of one chip label (`market.category.<code>`). */
export function expertCategoryLabelKey(code: string): string {
  return `market.category.${code}`
}

/** Inline category of a search row; `''` when the row does not carry one. */
export function rowExpertCategory(row: MarketSearchRow | null | undefined): string {
  const category = row?.extra?.category
  return typeof category === 'string' ? category : ''
}

/** Category resolution cache: listing id → code ('' = index has none). */
const resolvedCategories = new Map<string, string>()
/** Ids already attempted, so a catalog without categories is not re-polled. */
const attemptedIds = new Set<string>()

/** Test seam: forget every resolved/attempted id. */
export function resetExpertCategoryCache(): void {
  resolvedCategories.clear()
  attemptedIds.clear()
}

/** Expert rows are the only ones the category axis applies to. */
function isExpertRow(row: MarketSearchRow): boolean {
  return row.kind === 'expert'
}

export function useMarketCategories(deps: {
  request: MarketRequest
  supports: MarketSupports
}) {
  const { request, supports } = deps

  /** Reactive mirror of the resolution cache (per consumer instance). */
  const categories = ref<Record<string, string>>({})

  /** Category of a row: resolved value, cached value, then the inline value. */
  function categoryOf(row: MarketSearchRow | null | undefined): string {
    if (!row || !isExpertRow(row)) return ''
    const resolved = categories.value[row.id]
    if (resolved !== undefined) return resolved
    const cached = resolvedCategories.get(row.id)
    return cached ?? rowExpertCategory(row)
  }

  async function resolveOne(row: MarketSearchRow): Promise<void> {
    attemptedIds.add(row.id)
    try {
      const envelope = await request<MarketEnvelope>('market.info', { listingId: row.id })
      const data = envelope?.data
      const payload = (data?.item ?? null) as MarketListingPayload | null
      if (!envelope?.ok || data?.success === false) return
      const category = rowExpertCategory(payload as MarketSearchRow | null)
      resolvedCategories.set(row.id, category)
      categories.value = { ...categories.value, [row.id]: category }
    } catch {
      // Unresolvable rows stay under "All"; the inline value (if any) wins.
    }
  }

  /**
   * Resolve the categories of the current expert rows, bounded and cached.
   * Safe to call after every search: rows that already inline their category
   * and ids already attempted cost nothing (no `market.info` amplification).
   */
  async function resolveCategories(rows: readonly MarketSearchRow[]): Promise<void> {
    if (!supports('market.info')) return
    const pending = rows.filter(row => (
      isExpertRow(row) && !attemptedIds.has(row.id) && !rowExpertCategory(row)
    ))
    if (!pending.length) return
    const concurrency = Math.min(3, pending.length)
    let cursor = 0
    const worker = async (): Promise<void> => {
      while (cursor < pending.length) {
        const row = pending[cursor]
        cursor += 1
        await resolveOne(row)
      }
    }
    await Promise.all(Array.from({ length: concurrency }, worker))
  }

  /** Filter one page of rows by the active category (`''` = no filter). */
  function filterByCategory(
    rows: readonly MarketSearchRow[],
    activeCategory: string,
  ): MarketSearchRow[] {
    if (!activeCategory) return [...rows]
    return rows.filter(row => categoryOf(row) === activeCategory)
  }

  return { categories, categoryOf, resolveCategories, filterByCategory }
}