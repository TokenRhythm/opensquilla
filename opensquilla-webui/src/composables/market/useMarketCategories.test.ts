import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { MarketSearchRow } from '@/types/market'
import {
  EXPERT_CATEGORY_ALL,
  EXPERT_CATEGORY_CODES,
  expertCategoryLabelKey,
  resetExpertCategoryCache,
  rowExpertCategory,
  useMarketCategories,
} from './useMarketCategories'

function row(id: string, extra?: Record<string, unknown>): MarketSearchRow {
  return {
    id,
    kind: 'expert',
    name: id,
    summary: '',
    tags: [],
    version: '',
    adapter: 'local',
    installable: true,
    ...(extra ? { extra } : {}),
  }
}

function infoEnvelope(category?: string) {
  return {
    ok: true,
    data: {
      success: true,
      item: { id: 'expert.x', kind: 'expert', ...(category ? { extra: { category } } : {}) },
      data: [],
    },
  }
}

beforeEach(() => {
  resetExpertCategoryCache()
})

describe('expert category helpers', () => {
  it('maps the 14 catalog codes to stable label keys', () => {
    expect(EXPERT_CATEGORY_CODES).toHaveLength(14)
    expect(EXPERT_CATEGORY_CODES[0]).toBe('01-ProductDesign')
    expect(EXPERT_CATEGORY_CODES[13]).toBe('15-BackToSchool')
    expect(expertCategoryLabelKey('04-DataAI')).toBe('market.category.04-DataAI')
    expect(EXPERT_CATEGORY_ALL).toBe('')
  })

  it('reads only inline string categories from search rows', () => {
    expect(rowExpertCategory(row('expert.a', { category: '02-Engineering' }))).toBe('02-Engineering')
    expect(rowExpertCategory(row('expert.a'))).toBe('')
    expect(rowExpertCategory(row('expert.a', { category: 7 }))).toBe('')
    expect(rowExpertCategory(null)).toBe('')
  })
})

describe('useMarketCategories', () => {
  it('resolves missing categories through the existing market.info read and caches them', async () => {
    const request = vi.fn(async (method: string, params?: Record<string, unknown>) => {
      void method
      void params
      return infoEnvelope('06-ContentCreative')
    })
    const categories = useMarketCategories({
      request: request as never,
      supports: method => method === 'market.info',
    })
    const rows = [row('expert.a'), row('expert.b')]

    await categories.resolveCategories(rows)

    expect(request).toHaveBeenCalledTimes(2)
    expect(request.mock.calls.every(call => call[0] === 'market.info')).toBe(true)
    expect(categories.categoryOf(rows[0])).toBe('06-ContentCreative')
    expect(categories.filterByCategory(rows, '06-ContentCreative')).toHaveLength(2)

    // Second pass reuses the cache: no further market.info traffic.
    await categories.resolveCategories(rows)
    expect(request).toHaveBeenCalledTimes(2)
  })

  it('never resolves rows that already inline their category', async () => {
    const request = vi.fn(async () => infoEnvelope('01-ProductDesign'))
    const categories = useMarketCategories({
      request: request as never,
      supports: () => true,
    })
    const inline = row('expert.inline', { category: '05-MarketingGrowth' })

    await categories.resolveCategories([inline])

    expect(request).not.toHaveBeenCalled()
    expect(categories.categoryOf(inline)).toBe('05-MarketingGrowth')
  })

  it('leaves unresolved rows under All and does nothing without market.info', async () => {
    const request = vi.fn(async () => {
      throw new Error('market unavailable')
    })
    const categories = useMarketCategories({
      request: request as never,
      supports: method => method === 'market.info',
    })
    const failed = row('expert.failed')

    await categories.resolveCategories([failed])

    expect(categories.categoryOf(failed)).toBe('')
    expect(categories.filterByCategory([failed], EXPERT_CATEGORY_ALL)).toHaveLength(1)
    expect(categories.filterByCategory([failed], '02-Engineering')).toHaveLength(0)

    const offline = vi.fn(async () => infoEnvelope('02-Engineering'))
    const noInfo = useMarketCategories({ request: offline as never, supports: () => false })
    await noInfo.resolveCategories([row('expert.offline')])
    expect(offline).not.toHaveBeenCalled()
  })

  it('ignores non-expert rows on the category axis', async () => {
    const request = vi.fn(async () => infoEnvelope('01-ProductDesign'))
    const categories = useMarketCategories({
      request: request as never,
      supports: () => true,
    })
    const skill: MarketSearchRow = { ...row('demo.skill'), kind: 'skill' }

    await categories.resolveCategories([skill])

    expect(request).not.toHaveBeenCalled()
    expect(categories.categoryOf(skill)).toBe('')
  })
})