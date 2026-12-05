import { describe, expect, it } from 'vitest'
import type { MarketCategoryFacet } from '@/types/market'
import {
  MARKET_CATEGORY_ALL,
  marketCategoryLabelKey,
  marketCategoryOptions,
} from './useMarketCategories'

// The axis has no code table of its own: every chip except All must come from
// the server-reported facet, so these tests pin the shaping rules rather than a
// frozen list of codes. Skills use the SkillHub official 13 categories; the
// server deterministically classifies every row (a missing category is resolved
// from name/summary/tags/subCategories), so the only catch-all is 91-Other and
// there is no 90-Uncategorized bucket.

describe('marketCategoryOptions', () => {
  it('renders only the All chip when the facet is empty', () => {
    const options = marketCategoryOptions([])
    expect(options).toEqual([
      { code: MARKET_CATEGORY_ALL, labelKey: 'market.categories.all', count: null },
    ])
  })

  it('maps facet codes to label keys and keeps the server order and counts', () => {
    const facet: MarketCategoryFacet[] = [
      { code: 'pay-skill', count: 4 },
      { code: 'office-efficiency', count: 2 },
      { code: 'content-creation', count: 1 },
    ]
    expect(marketCategoryOptions(facet)).toEqual([
      { code: MARKET_CATEGORY_ALL, labelKey: 'market.categories.all', count: null },
      { code: 'pay-skill', labelKey: 'market.category.pay-skill', count: 4 },
      { code: 'office-efficiency', labelKey: 'market.category.office-efficiency', count: 2 },
      { code: 'content-creation', labelKey: 'market.category.content-creation', count: 1 },
    ])
  })

  it('drops zero/negative/invalid counts and collapses duplicate codes', () => {
    const options = marketCategoryOptions([
      { code: 'dev-programming', count: 3 },
      { code: 'dev-programming', count: 5 },
      { code: 'data-analysis', count: 0 },
      { code: '   ', count: 2 },
      { code: 'business-ops', count: Number.NaN },
    ])
    expect(options.map(option => [option.code, option.count])).toEqual([
      [MARKET_CATEGORY_ALL, null],
      ['dev-programming', 5],
    ])
  })

  it('renders 91-Other as the only catch-all chip; a missing category never reaches the axis', () => {
    // The server folds every catalog row into a canonical category: a missing
    // category is resolved from name/summary/tags/subCategories into one of the
    // official 13, and only a row that stays unclassifiable arrives as 91-Other.
    // There is no 90-Uncategorized bucket, so the axis never renders one.
    const facet: MarketCategoryFacet[] = [
      { code: 'office-efficiency', count: 68 },
      { code: '91-Other', count: 2 },
    ]
    expect(marketCategoryOptions(facet).map(option => [option.code, option.labelKey, option.count])).toEqual([
      [MARKET_CATEGORY_ALL, 'market.categories.all', null],
      ['office-efficiency', 'market.category.office-efficiency', 68],
      ['91-Other', 'market.category.91-Other', 2],
    ])
  })

  it('leaves the All chip uncounted: the kind total is already shown by the count row', () => {
    const options = marketCategoryOptions([{ code: 'data-analysis', count: 2 }])
    expect(options[0].count).toBeNull()
  })
})

describe('marketCategoryLabelKey', () => {
  it('derives the i18n key from an arbitrary code, including unknown ones', () => {
    expect(marketCategoryLabelKey('03-GameSpatial')).toBe('market.category.03-GameSpatial')
    expect(marketCategoryLabelKey('S9-FutureKind')).toBe('market.category.S9-FutureKind')
  })
})