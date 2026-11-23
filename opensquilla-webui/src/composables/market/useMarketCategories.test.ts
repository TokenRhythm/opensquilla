import { describe, expect, it } from 'vitest'
import type { MarketCategoryFacet } from '@/types/market'
import {
  MARKET_CATEGORY_ALL,
  marketCategoryLabelKey,
  marketCategoryOptions,
} from './useMarketCategories'

// The axis has no code table of its own: every chip except All must come from
// the server-reported facet, so these tests pin the shaping rules rather than a
// frozen list of expert/team codes.

describe('marketCategoryOptions', () => {
  it('renders only the All chip when the facet is empty', () => {
    const options = marketCategoryOptions([])
    expect(options).toEqual([
      { code: MARKET_CATEGORY_ALL, labelKey: 'market.categories.all', count: null },
    ])
  })

  it('maps facet codes to label keys and keeps the server order and counts', () => {
    const facet: MarketCategoryFacet[] = [
      { code: 'S1-OfficeDocs', count: 4 },
      { code: 'S2-DevCoding', count: 2 },
      { code: 'S5-AgentOps', count: 1 },
    ]
    expect(marketCategoryOptions(facet)).toEqual([
      { code: MARKET_CATEGORY_ALL, labelKey: 'market.categories.all', count: null },
      { code: 'S1-OfficeDocs', labelKey: 'market.category.S1-OfficeDocs', count: 4 },
      { code: 'S2-DevCoding', labelKey: 'market.category.S2-DevCoding', count: 2 },
      { code: 'S5-AgentOps', labelKey: 'market.category.S5-AgentOps', count: 1 },
    ])
  })

  it('drops zero/negative/invalid counts and collapses duplicate codes', () => {
    const options = marketCategoryOptions([
      { code: '02-Engineering', count: 3 },
      { code: '02-Engineering', count: 5 },
      { code: '04-DataAI', count: 0 },
      { code: '   ', count: 2 },
      { code: '05-MarketingGrowth', count: Number.NaN },
    ])
    expect(options.map(option => [option.code, option.count])).toEqual([
      [MARKET_CATEGORY_ALL, null],
      ['02-Engineering', 5],
    ])
  })

  it('leaves the All chip uncounted: the facet sums only categorized rows', () => {
    const options = marketCategoryOptions([{ code: 'S3-ResearchAnalysis', count: 2 }])
    expect(options[0].count).toBeNull()
  })
})

describe('marketCategoryLabelKey', () => {
  it('derives the i18n key from an arbitrary code, including unknown ones', () => {
    expect(marketCategoryLabelKey('03-GameSpatial')).toBe('market.category.03-GameSpatial')
    expect(marketCategoryLabelKey('S9-FutureKind')).toBe('market.category.S9-FutureKind')
  })
})
