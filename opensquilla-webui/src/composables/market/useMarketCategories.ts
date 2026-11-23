/**
 * Market category axis: the fixed chip lists for the expert and team tabs.
 *
 * Filtering is server-side — `market.search` takes an additive `category`
 * argument and filters before it caps the page (SPEC-006 §1 addendum) — so
 * this module owns no row state and never reads `market.info`. The codes are
 * the index-time `extra.category` values written by the expert-center catalog
 * builder; the GUI never invents them, it only localizes the chip labels.
 *
 * Team listings reuse a subset of the same code namespace (measured on the
 * desktop catalog: 01…12, none of the two expert-only tail codes), so both
 * tabs draw their labels from the existing `market.category.*` keys.
 */

/** Sentinel for the unfiltered chip; never a catalog value. */
export const EXPERT_CATEGORY_ALL = ''

/**
 * Expert category codes in expert-center order (source: listing rows created
 * by the catalog builder). Keep in sync with the index, not with the UI.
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

/**
 * Team tab codes: the team listings in the desktop catalog carry 01…12 only
 * (no 14/15), so the axis is the leading slice of the same namespace.
 */
export const TEAM_CATEGORY_CODES: readonly string[] = EXPERT_CATEGORY_CODES.slice(0, 12)

/** i18n key of one chip label (`market.category.<code>`). */
export function expertCategoryLabelKey(code: string): string {
  return `market.category.${code}`
}
