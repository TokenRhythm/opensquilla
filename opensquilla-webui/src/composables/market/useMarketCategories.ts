import type { MarketCategoryFacet } from '@/types/market'

/**
 * Category axis of the market panel.
 *
 * The first cut of this axis held a hard-coded expert code table plus
 * `EXPERT_CATEGORY_CODES.slice(0, 12)` for teams, so the chips could offer
 * codes the index did not have, could never cover skills or plug-ins, and had
 * to be trimmed by hand. The axis is now derived from the `categories` facet
 * that `market.search` reports: the server counts index-time
 * `extra.category` values inside the searched kind, before the category
 * filter and before the page cap. This module only shapes that facet for the
 * chip row and holds no code list of its own.
 */

/** The "no category filter" chip value (also the default). */
export const MARKET_CATEGORY_ALL = ''

/** One chip in the category axis. */
export interface MarketCategoryOption {
  /** `''` for the All chip, else the index-time category code. */
  code: string
  /** i18n key for the chip label. */
  labelKey: string
  /** Rows carrying this code; `null` for All (see `marketCategoryOptions`). */
  count: number | null
}

/**
 * i18n key for a category code. Unknown codes still get a key: the view falls
 * back to the raw code, so a source that ships a new category is usable before
 * the console has a translation for it.
 */
export function marketCategoryLabelKey(code: string): string {
  return `market.category.${code}`
}

/**
 * Build the chip row: All first, then the facet in the order the server
 * reported it (descending count). Duplicate codes collapse to the largest
 * count so a sloppy index cannot render the same chip twice.
 *
 * The All chip carries `count: null` on purpose. The facet counts only rows
 * that carry a category, so `sum(counts)` is a lower bound for the kind total,
 * not the total itself; printing it beside "All" would misstate the result
 * count and duplicate the separate count row.
 */
export function marketCategoryOptions(
  facet: readonly MarketCategoryFacet[],
): MarketCategoryOption[] {
  const counts = new Map<string, number>()
  for (const entry of facet) {
    if (!entry || typeof entry.code !== 'string') continue
    const code = entry.code.trim()
    const count = Number(entry.count)
    if (!code || !Number.isFinite(count) || count <= 0) continue
    counts.set(code, Math.max(counts.get(code) ?? 0, count))
  }
  return [
    { code: MARKET_CATEGORY_ALL, labelKey: 'market.categories.all', count: null },
    ...Array.from(counts, ([code, count]) => ({
      code,
      labelKey: marketCategoryLabelKey(code),
      count,
    })),
  ]
}
