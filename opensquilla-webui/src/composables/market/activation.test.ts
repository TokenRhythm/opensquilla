// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import {
  activationOf,
  agentIdForListing,
  idCollisionsOf,
  listingAgentIds,
  missingSkillsOf,
  normalizeAgentId,
  parseTeamMembers,
  stripListingPrefix,
  teamLead,
} from '@/composables/market/activation'
import type { MarketListingPayload, MarketResultData } from '@/types/market'

// SPEC-008 (t5) pure-helper contract: the GUI must derive exactly the agent
// ids the backend registers (§1), parse the team roster column (§3), and read
// the index-time annotations (§5/§8) plus the install activation block (§9).

describe('normalizeAgentId (mirror of agent_ids.py)', () => {
  it('lowercases and replaces each disallowed char with one dash', () => {
    expect(normalizeAgentId('demo.code-reviewer')).toBe('demo-code-reviewer')
    expect(normalizeAgentId('MyCoolAgent')).toBe('mycoolagent')
    expect(normalizeAgentId('  Hello World  ')).toBe('hello-world')
    // Per-character replacement: consecutive dots become consecutive dashes.
    expect(normalizeAgentId('a..b')).toBe('a--b')
  })

  it('keeps underscores and trims edge dashes', () => {
    expect(normalizeAgentId('my_agent')).toBe('my_agent')
    expect(normalizeAgentId('-lead-')).toBe('lead')
    expect(normalizeAgentId('--a--')).toBe('a')
  })

  it('caps at 64 characters', () => {
    expect(normalizeAgentId('a'.repeat(100))).toBe('a'.repeat(64))
  })

  it('collapses empty and default to the main sentinel', () => {
    expect(normalizeAgentId('')).toBe('main')
    expect(normalizeAgentId('   ')).toBe('main')
    expect(normalizeAgentId('default')).toBe('main')
    expect(normalizeAgentId('DEFAULT')).toBe('main')
    expect(normalizeAgentId('!!!')).toBe('main')
  })
})

describe('stripListingPrefix / agentIdForListing', () => {
  it('strips expert: and team: prefixes case-insensitively', () => {
    expect(stripListingPrefix('expert:demo.code-reviewer')).toBe('demo.code-reviewer')
    expect(stripListingPrefix('team:demo-squad')).toBe('demo-squad')
    expect(stripListingPrefix('Expert:Foo')).toBe('Foo')
  })

  it('leaves other prefixes untouched', () => {
    expect(stripListingPrefix('skill:demo.alpha')).toBe('skill:demo.alpha')
    expect(stripListingPrefix('demo.alpha')).toBe('demo.alpha')
  })

  it('normalizes the stripped id', () => {
    expect(agentIdForListing('expert:demo.code-reviewer')).toBe('demo-code-reviewer')
    expect(agentIdForListing('team:Demo.Squad')).toBe('demo-squad')
  })
})

describe('parseTeamMembers (SPEC-008 §3 members column)', () => {
  const column =
    'demo-lead[lead] 队长|Lead|统筹|lead.md|lead.png ;; ' +
    'demo-dev[member] 开发|Developer|编码|dev.md| ;; ' +
    'demo-qa[member] 测试|QA|验证|qa.md|qa.png'

  it('parses every ;; segment into the five pipe fields', () => {
    const members = parseTeamMembers(column)
    expect(members).toHaveLength(3)
    expect(members[0]).toMatchObject({
      id: 'demo-lead',
      agentId: 'demo-lead',
      role: 'lead',
      nameZh: '队长',
      nameEn: 'Lead',
      roleZh: '统筹',
      promptFile: 'lead.md',
      avatar: 'lead.png',
    })
    // Missing trailing fields default to empty strings, not undefined.
    expect(members[1].avatar).toBe('')
    expect(members[2].nameEn).toBe('QA')
  })

  it('normalizes member ids for runtime matching', () => {
    const members = parseTeamMembers('Demo.Lead[lead] 队长|Lead')
    expect(members[0].id).toBe('Demo.Lead')
    expect(members[0].agentId).toBe('demo-lead')
  })

  it('skips malformed segments instead of throwing', () => {
    const members = parseTeamMembers('garbage ;; demo-dev[member] 开发|Dev ;; [lead] x')
    expect(members).toHaveLength(1)
    expect(members[0].id).toBe('demo-dev')
  })

  it('returns [] for empty or non-string input', () => {
    expect(parseTeamMembers('')).toEqual([])
    expect(parseTeamMembers(undefined)).toEqual([])
    expect(parseTeamMembers(null)).toEqual([])
  })
})

describe('teamLead', () => {
  it('finds the marked lead', () => {
    const members = parseTeamMembers('demo-dev[member] 开发|Dev ;; demo-lead[lead] 队长|Lead')
    expect(teamLead(members)?.id).toBe('demo-lead')
  })

  it('returns null when no lead is marked', () => {
    expect(teamLead(parseTeamMembers('demo-dev[member] 开发|Dev'))).toBeNull()
    expect(teamLead([])).toBeNull()
  })
})

describe('listingAgentIds', () => {
  it('an expert registers itself', () => {
    const listing: MarketListingPayload = {
      id: 'expert:demo.code-reviewer', kind: 'expert', name: 'Code Reviewer', summary: '',
    }
    expect(listingAgentIds(listing)).toEqual(['demo-code-reviewer'])
  })

  it('a team registers its whole roster', () => {
    const listing: MarketListingPayload = {
      id: 'team:demo-squad', kind: 'team', name: 'Demo Squad', summary: '',
      extra: { members: 'demo-lead[lead] 队长|Lead ;; demo-dev[member] 开发|Dev' },
    }
    expect(listingAgentIds(listing)).toEqual(['demo-lead', 'demo-dev'])
  })

  it('skill/plugin listings and missing payloads register nothing', () => {
    expect(listingAgentIds({ id: 'demo.alpha', kind: 'skill', name: '', summary: '' })).toEqual([])
    expect(listingAgentIds(null)).toEqual([])
    expect(listingAgentIds(undefined)).toEqual([])
  })
})

describe('missingSkillsOf / idCollisionsOf (index-time annotations)', () => {
  const listing: MarketListingPayload = {
    id: 'expert:demo.code-reviewer', kind: 'expert', name: '', summary: '',
    extra: {
      missing_skills: ['demo.lint', 'demo.test', 42] as unknown as string[],
      id_collision_with: ['demo-code-reviewer'],
    },
  }

  it('reads string entries and filters non-strings', () => {
    expect(missingSkillsOf(listing)).toEqual(['demo.lint', 'demo.test'])
    expect(idCollisionsOf(listing)).toEqual(['demo-code-reviewer'])
  })

  it('returns [] when the annotation is absent', () => {
    expect(missingSkillsOf({ id: 'x', kind: 'expert', name: '', summary: '' })).toEqual([])
    expect(idCollisionsOf(null)).toEqual([])
  })
})

describe('activationOf (SPEC-008 §9 result block)', () => {
  it('extracts the full activation block', () => {
    const data: MarketResultData = {
      success: true,
      agentIds: ['demo-lead', 'demo-dev', 'demo-qa'],
      leadAgentId: 'demo-lead',
      memberAgentIds: ['demo-dev', 'demo-qa'],
      missingSkills: ['demo.deploy'],
      personaWarnings: ['persona_body_exceeds_injection_budget'],
    }
    expect(activationOf(data)).toEqual({
      agentIds: ['demo-lead', 'demo-dev', 'demo-qa'],
      leadAgentId: 'demo-lead',
      memberAgentIds: ['demo-dev', 'demo-qa'],
      missingSkills: ['demo.deploy'],
      personaWarnings: ['persona_body_exceeds_injection_budget'],
    })
  })

  it('defaults optional fields and filters non-strings', () => {
    const data = { success: true, agentIds: ['demo-code-reviewer', 7] } as unknown as MarketResultData
    expect(activationOf(data)).toEqual({
      agentIds: ['demo-code-reviewer'],
      missingSkills: [],
      personaWarnings: [],
    })
  })

  it('returns null when no agent ids were activated', () => {
    expect(activationOf({ success: true })).toBeNull()
    expect(activationOf({ success: true, agentIds: [] })).toBeNull()
    expect(activationOf({ success: false, message: 'refused' })).toBeNull()
    expect(activationOf(null)).toBeNull()
    expect(activationOf(undefined)).toBeNull()
  })
})
