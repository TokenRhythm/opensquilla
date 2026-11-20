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

// SPEC-008 v1.1 (t10) pure-helper contract: the GUI must derive exactly the
// agent ids the backend registers (§1, dot-prefix ids), consume the canonical
// parsed roster array (§3.1), read the index-time annotations (§5.1/§8.1) and
// the NESTED install activation block (§9.1).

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

describe('stripListingPrefix / agentIdForListing (F5: dot-prefix canonical)', () => {
  it('strips the canonical expert./team. dot prefixes', () => {
    expect(stripListingPrefix('expert.demo.code-reviewer')).toBe('demo.code-reviewer')
    expect(stripListingPrefix('team.demo-squad')).toBe('demo-squad')
    expect(stripListingPrefix('Expert.Foo')).toBe('Foo')
  })

  it('still tolerates the legacy colon form from the spec wording', () => {
    expect(stripListingPrefix('expert:demo.code-reviewer')).toBe('demo.code-reviewer')
    expect(stripListingPrefix('team:demo-squad')).toBe('demo-squad')
  })

  it('leaves other prefixes untouched', () => {
    expect(stripListingPrefix('skill:demo.alpha')).toBe('skill:demo.alpha')
    expect(stripListingPrefix('skill.demo.alpha')).toBe('skill.demo.alpha')
    expect(stripListingPrefix('demo.alpha')).toBe('demo.alpha')
  })

  it('normalizes the stripped id', () => {
    expect(agentIdForListing('expert.demo.code-reviewer')).toBe('demo-code-reviewer')
    expect(agentIdForListing('team.Demo.Squad')).toBe('demo-squad')
  })
})

describe('parseTeamMembers (SPEC-008 §3.1 canonical parsed array)', () => {
  const roster = [
    {
      ref: 'demo-lead', role: 'lead', name: 'Demo Lead', profession: 'Delivery',
      prompt_file: '/plugins/demo-squad/agents/demo-lead.md',
      avatar: '/plugins/demo-squad/avatars/lead.png',
    },
    { ref: 'demo-dev', role: 'member', name: 'Demo Dev', profession: 'Engineer',
      prompt_file: '/plugins/demo-squad/agents/demo-dev.md' },
    { ref: 'demo-qa', role: 'member', name: 'Demo QA',
      prompt_file: '/plugins/demo-squad/agents/demo-qa.md' },
  ]

  it('projects every wire entry onto the GUI roster shape', () => {
    const members = parseTeamMembers(roster)
    expect(members).toHaveLength(3)
    expect(members[0]).toEqual({
      ref: 'demo-lead',
      agentId: 'demo-lead',
      role: 'lead',
      name: 'Demo Lead',
      profession: 'Delivery',
      promptFile: '/plugins/demo-squad/agents/demo-lead.md',
      avatar: '/plugins/demo-squad/avatars/lead.png',
    })
    // Keys the backend may omit degrade to '' (never undefined).
    expect(members[1].avatar).toBe('')
    expect(members[2].profession).toBe('')
  })

  it('passes role through verbatim — the backend accepts any marker text', () => {
    const members = parseTeamMembers([
      { ref: 'demo-lead', role: 'lead' },
      { ref: 'demo-dev', role: 'worker' },
      { ref: 'demo-qa' },
    ])
    expect(members.map(member => member.role)).toEqual(['lead', 'worker', ''])
  })

  it('normalizes refs for runtime matching (dots/case → dashes/lower)', () => {
    const members = parseTeamMembers([{ ref: 'Demo.Dev', role: 'worker' }])
    expect(members[0].ref).toBe('Demo.Dev')
    expect(members[0].agentId).toBe('demo-dev')
  })

  it('trims whitespace on every string field', () => {
    const members = parseTeamMembers([
      { ref: ' demo-lead ', role: ' lead ', name: ' Demo Lead ', profession: ' Delivery ' },
    ])
    expect(members[0]).toMatchObject({
      ref: 'demo-lead', role: 'lead', name: 'Demo Lead', profession: 'Delivery',
    })
  })

  it('skips malformed {raw} fallbacks and non-object entries', () => {
    const members = parseTeamMembers([
      { raw: '[lead] broken segment' },
      { ref: 'demo-dev', role: 'member', name: 'Demo Dev' },
      null,
      'demo-qa[member] raw column text',
      42,
      [],
    ])
    expect(members).toHaveLength(1)
    expect(members[0].ref).toBe('demo-dev')
  })

  it('returns [] for non-array input (raw column strings are NOT consumed)', () => {
    expect(parseTeamMembers(undefined)).toEqual([])
    expect(parseTeamMembers(null)).toEqual([])
    expect(parseTeamMembers('demo-lead[lead] 队长|Lead')).toEqual([])
    expect(parseTeamMembers([])).toEqual([])
  })
})

describe('teamLead', () => {
  it('finds the marked lead regardless of position', () => {
    const members = parseTeamMembers([
      { ref: 'demo-dev', role: 'worker' },
      { ref: 'demo-lead', role: 'lead' },
    ])
    expect(teamLead(members)?.ref).toBe('demo-lead')
  })

  it('returns null when no lead is marked', () => {
    expect(teamLead(parseTeamMembers([{ ref: 'demo-dev', role: 'worker' }]))).toBeNull()
    expect(teamLead([])).toBeNull()
  })
})

describe('listingAgentIds', () => {
  it('an expert registers itself (dot-prefix id)', () => {
    const listing: MarketListingPayload = {
      id: 'expert.demo.code-reviewer', kind: 'expert', name: 'Code Reviewer', summary: '',
    }
    expect(listingAgentIds(listing)).toEqual(['demo-code-reviewer'])
  })

  it('a team registers its whole roster from the parsed array', () => {
    const listing: MarketListingPayload = {
      id: 'team.demo-squad', kind: 'team', name: 'Demo Squad', summary: '',
      extra: {
        members: [
          { ref: 'demo-lead', role: 'lead', name: 'Demo Lead' },
          { ref: 'demo-dev', role: 'worker', name: 'Demo Dev' },
        ],
      },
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
    id: 'expert.demo.code-reviewer', kind: 'expert', name: '', summary: '',
    extra: {
      missing_skills: ['demo.lint', 'demo.test', 42] as unknown as string[],
      id_collision_with: ['expert.demo-code-reviewer'],
    },
  }

  it('reads string entries and filters non-strings', () => {
    expect(missingSkillsOf(listing)).toEqual(['demo.lint', 'demo.test'])
    expect(idCollisionsOf(listing)).toEqual(['expert.demo-code-reviewer'])
  })

  it('returns [] when the annotation is absent', () => {
    expect(missingSkillsOf({ id: 'x', kind: 'expert', name: '', summary: '' })).toEqual([])
    expect(idCollisionsOf(null)).toEqual([])
  })
})

describe('activationOf (SPEC-008 §9.1 NESTED data.activation)', () => {
  it('extracts the full team activation block', () => {
    const data: MarketResultData = {
      success: true,
      operation: 'install',
      activation: {
        agentIds: ['demo-squad-dev', 'demo-squad-qa', 'demo-squad-lead'],
        leadAgentId: 'demo-squad-lead',
        memberAgentIds: ['demo-squad-dev', 'demo-squad-qa'],
        missingSkills: ['demo-lint-pack'],
        personaWarnings: ['persona_body_exceeds_injection_budget'],
      },
    }
    expect(activationOf(data)).toEqual({
      agentIds: ['demo-squad-dev', 'demo-squad-qa', 'demo-squad-lead'],
      leadAgentId: 'demo-squad-lead',
      memberAgentIds: ['demo-squad-dev', 'demo-squad-qa'],
      missingSkills: ['demo-lint-pack'],
      personaWarnings: ['persona_body_exceeds_injection_budget'],
    })
  })

  it('keeps the always-present expert keys even when empty', () => {
    const data: MarketResultData = {
      success: true,
      activation: { agentIds: ['demo-code-reviewer'], missingSkills: [], personaWarnings: [] },
    }
    expect(activationOf(data)).toEqual({
      agentIds: ['demo-code-reviewer'],
      missingSkills: [],
      personaWarnings: [],
    })
  })

  it('defaults optional fields and filters non-strings defensively', () => {
    const data = {
      success: true,
      activation: { agentIds: ['demo-code-reviewer', 7] },
    } as unknown as MarketResultData
    expect(activationOf(data)).toEqual({
      agentIds: ['demo-code-reviewer'],
      missingSkills: [],
      personaWarnings: [],
    })
  })

  it('returns null for skill/plugin results (no activation key at all)', () => {
    expect(activationOf({ success: true, operation: 'install' })).toBeNull()
    expect(activationOf({ success: true, activation: { agentIds: [], missingSkills: [], personaWarnings: [] } })).toBeNull()
    expect(activationOf({ success: false, message: 'refused' })).toBeNull()
    expect(activationOf(null)).toBeNull()
    expect(activationOf(undefined)).toBeNull()
  })
})
