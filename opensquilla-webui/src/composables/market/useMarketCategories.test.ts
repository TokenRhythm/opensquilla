import { describe, expect, it } from 'vitest'
import {
  EXPERT_CATEGORY_ALL,
  EXPERT_CATEGORY_CODES,
  expertCategoryLabelKey,
  TEAM_CATEGORY_CODES,
} from './useMarketCategories'

// The axis is a fixed catalog of index-time `extra.category` codes; filtering
// itself rides `market.search`'s additive `category` argument, so there is no
// row resolution (and no `market.info` amplification) left to test here.

describe('market category axis', () => {
  it('maps the 14 expert catalog codes to stable label keys', () => {
    expect(EXPERT_CATEGORY_CODES).toHaveLength(14)
    expect(EXPERT_CATEGORY_CODES[0]).toBe('01-ProductDesign')
    expect(EXPERT_CATEGORY_CODES[13]).toBe('15-BackToSchool')
    expect(expertCategoryLabelKey('04-DataAI')).toBe('market.category.04-DataAI')
  })

  it('offers the 12 team codes as the leading slice of the same namespace', () => {
    expect(TEAM_CATEGORY_CODES).toHaveLength(12)
    expect(TEAM_CATEGORY_CODES[0]).toBe('01-ProductDesign')
    expect(TEAM_CATEGORY_CODES[11]).toBe('12-IndustryConsultant')
    expect(TEAM_CATEGORY_CODES).toEqual(EXPERT_CATEGORY_CODES.slice(0, 12))
    expect(TEAM_CATEGORY_CODES).not.toContain('14-GlobalDevelopment')
    expect(TEAM_CATEGORY_CODES).not.toContain('15-BackToSchool')
  })

  it('keeps the empty sentinel outside the catalog', () => {
    expect(EXPERT_CATEGORY_ALL).toBe('')
    expect(EXPERT_CATEGORY_CODES as readonly string[]).not.toContain(EXPERT_CATEGORY_ALL)
    expect(TEAM_CATEGORY_CODES).not.toContain(EXPERT_CATEGORY_ALL)
  })
})
