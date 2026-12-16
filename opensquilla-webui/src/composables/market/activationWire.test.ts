// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import {
  activationOf,
  listingAgentIds,
  parseTeamMembers,
  teamLead,
} from '@/composables/market/activation'
import type { MarketEnvelope, MarketListingPayload } from '@/types/market'

// SPEC-008 cross-shape integration: these fixtures are the BACKEND's real
// wire output — the exact JSON examples from §9.1/§3.1 and the shapes pinned
// by tests/market/test_spec_008_activation.py. The GUI helpers must consume
// them verbatim and derive exactly the agent ids the backend registers;
// neither side may assert a shape of its own invention.

describe('§9.1 activation wire — exact spec JSON examples', () => {
  // Expert install: three always-present keys, empty arrays kept.
  const expertInstall = {
    ok: true,
    data: {
      success: true,
      operation: 'install',
      listingId: 'expert:demo.code-reviewer',
      kind: 'expert',
      activation: {
        agentIds: ['demo-code-reviewer'],
        missingSkills: [],
        personaWarnings: [],
      },
    },
  } as unknown as MarketEnvelope

  // Team install: members-first/lead-last order, team-only keys present.
  const teamInstall = {
    ok: true,
    data: {
      success: true,
      operation: 'install',
      listingId: 'team:demo-squad',
      kind: 'team',
      activation: {
        agentIds: ['demo-squad-dev', 'demo-squad-qa', 'demo-squad-lead'],
        leadAgentId: 'demo-squad-lead',
        memberAgentIds: ['demo-squad-dev', 'demo-squad-qa'],
        missingSkills: ['demo-lint-pack'],
        personaWarnings: ['persona_body_exceeds_injection_budget'],
      },
    },
  } as unknown as MarketEnvelope

  // Skill install: empty backend activation dict ⇒ the key is ABSENT.
  const skillInstall = {
    ok: true,
    data: { success: true, operation: 'install', listingId: 'skill:demo-pack', kind: 'skill' },
  } as unknown as MarketEnvelope

  it('expert install block passes through with empty arrays intact', () => {
    expect(activationOf(expertInstall.data)).toEqual({
      agentIds: ['demo-code-reviewer'],
      missingSkills: [],
      personaWarnings: [],
    })
  })

  it('team install block keeps lead/member split and warnings', () => {
    expect(activationOf(teamInstall.data)).toEqual({
      agentIds: ['demo-squad-dev', 'demo-squad-qa', 'demo-squad-lead'],
      leadAgentId: 'demo-squad-lead',
      memberAgentIds: ['demo-squad-dev', 'demo-squad-qa'],
      missingSkills: ['demo-lint-pack'],
      personaWarnings: ['persona_body_exceeds_injection_budget'],
    })
  })

  it('skill install carries no activation key ⇒ null (zero regression)', () => {
    expect('activation' in skillInstall.data).toBe(false)
    expect(activationOf(skillInstall.data)).toBeNull()
  })

  it('uninstall blocks keep the same keys (personaWarnings always [])', () => {
    const uninstall = {
      success: true,
      operation: 'uninstall',
      listingId: 'team:demo-squad',
      kind: 'team',
      activation: {
        agentIds: ['demo-squad-dev', 'demo-squad-qa', 'demo-squad-lead'],
        leadAgentId: 'demo-squad-lead',
        memberAgentIds: ['demo-squad-dev', 'demo-squad-qa'],
        missingSkills: [],
        personaWarnings: [],
      },
    }
    expect(activationOf(uninstall)).toEqual(uninstall.activation)
  })
})

describe('§3.1 members wire — exact spec JSON example', () => {
  // Verbatim extra block from SPEC-008 §3.1 (source adapter _members_of output).
  const specExtra = {
    members: [
      {
        ref: 'demo-lead', role: 'lead', name: 'Demo Lead', profession: 'Delivery',
        prompt_file: '/plugins/demo-squad/agents/demo-lead.md',
        avatar: '/plugins/demo-squad/avatars/lead.png',
      },
      {
        ref: 'demo-dev', role: 'member', name: 'Demo Dev', profession: 'Engineer',
        prompt_file: '/plugins/demo-squad/agents/demo-dev.md',
      },
      {
        ref: 'demo-qa', role: 'member', name: 'Demo QA',
        prompt_file: '/plugins/demo-squad/agents/demo-qa.md',
      },
    ],
    member_count: 3,
  }

  it('the GUI roster preview consumes the parsed array verbatim', () => {
    const members = parseTeamMembers(specExtra.members)
    expect(members.map(member => member.ref)).toEqual(['demo-lead', 'demo-dev', 'demo-qa'])
    expect(members.map(member => member.name)).toEqual(['Demo Lead', 'Demo Dev', 'Demo QA'])
    expect(members[0].avatar).toBe('/plugins/demo-squad/avatars/lead.png')
    expect(members[1].avatar).toBe('')
    expect(teamLead(members)?.ref).toBe('demo-lead')
  })

  it('listingAgentIds matches the ids the backend registers for this roster', () => {
    const listing: MarketListingPayload = {
      id: 'team.demo-squad', kind: 'team', name: 'Demo Squad', summary: '',
      extra: specExtra,
    }
    expect(listingAgentIds(listing)).toEqual(['demo-lead', 'demo-dev', 'demo-qa'])
  })
})

describe('backend wire fixtures — same contract as test_spec_008_activation.py', () => {
  // Mirrors expert_listing()/team_listing() in tests/market/test_spec_008_activation.py:
  // dot-prefix ids, role "worker" for non-leads, dotted/mixed-case ref "Demo.Dev",
  // member_count as the STRING "3".
  const ROSTER_MAP: Record<string, string> = {
    'demo-lead': 'demo-lead',
    'Demo.Dev': 'demo-dev',
    'demo-qa': 'demo-qa',
  }
  const backendTeamListing: MarketListingPayload = {
    id: 'team.demo-squad',
    kind: 'team',
    name: 'Demo Squad',
    summary: 'A demo software squad.',
    extra: {
      members: [
        { ref: 'demo-lead', role: 'lead', name: 'Demo Lead', profession: 'Lead Organizer',
          prompt_file: '/agents/demo-lead.md' },
        { ref: 'Demo.Dev', role: 'worker', name: 'Demo Dev', profession: 'Developer',
          prompt_file: '/agents/demo-dev.md' },
        { ref: 'demo-qa', role: 'worker', name: 'Demo QA', profession: 'QA Engineer',
          prompt_file: '/agents/demo-qa.md' },
      ],
      member_count: '3',
    },
  }

  it('derives exactly the registered ids (ROSTER_MAP values), not the raw refs', () => {
    expect(listingAgentIds(backendTeamListing)).toEqual(Object.values(ROSTER_MAP))
  })

  it('picks the lead by role marker despite worker roles around it', () => {
    const lead = teamLead(parseTeamMembers(backendTeamListing.extra?.members))
    expect(lead?.ref).toBe('demo-lead')
    expect(lead?.agentId).toBe('demo-lead')
  })

  it('expert dot-prefix id normalizes to the registered agent id', () => {
    const backendExpertListing: MarketListingPayload = {
      id: 'expert.demo.code-reviewer', kind: 'expert', name: 'Demo Code Reviewer',
      summary: 'Reviews demo code.',
    }
    expect(listingAgentIds(backendExpertListing)).toEqual(['demo-code-reviewer'])
  })

  it('consumes the backend RPC envelope activation block (agentIds + missingSkills)', () => {
    // Same assertion contract as the backend RPC test: envelope.data.activation.*.
    const envelope = {
      ok: true,
      data: {
        success: true,
        operation: 'install',
        listingId: 'expert.demo.code-reviewer',
        kind: 'expert',
        activation: {
          agentIds: ['demo-code-reviewer'],
          missingSkills: ['absent-skill'],
          personaWarnings: [],
        },
      },
    } as unknown as MarketEnvelope
    const block = activationOf(envelope.data)
    expect(block?.agentIds).toEqual(['demo-code-reviewer'])
    expect(block?.missingSkills).toEqual(['absent-skill'])
    expect(block?.personaWarnings).toEqual([])
  })

  it('malformed {raw} roster entries never reach the installed-id set', () => {
    const listing: MarketListingPayload = {
      id: 'team.demo-squad', kind: 'team', name: 'Demo Squad', summary: '',
      extra: {
        members: [
          { ref: 'demo-lead', role: 'lead', name: 'Demo Lead' },
          { raw: '[worker] unparseable segment' },
        ],
        member_count: '2',
      },
    }
    expect(listingAgentIds(listing)).toEqual(['demo-lead'])
  })
})
