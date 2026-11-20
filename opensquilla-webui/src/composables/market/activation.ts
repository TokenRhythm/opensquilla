import type {
  MarketActivation,
  MarketListingPayload,
  MarketResultData,
} from '@/types/market'

/**
 * SPEC-008 activation helpers (t5). Pure, deterministic functions shared by
 * the market composable, the card and the drawer so the "installed" badge,
 * the team roster preview and the chat entry all agree on one agent-id map.
 *
 * No RPC here: the backend owns registration; the GUI only derives the same
 * ids the backend will register so it can match them against `agents.list`.
 */

/**
 * Mirror of `src/opensquilla/agent_ids.py::normalize_agent_id` (SPEC-008 §1).
 * strip → lower → replace each `[^a-z0-9_-]` with a single `-` → drop
 * leading/trailing dashes → cap at 64 chars. Empty / `default` collapse to
 * `main` (the builtin sentinel), matching the backend byte-for-byte.
 */
export function normalizeAgentId(raw: string): string {
  const stripped = (raw ?? '').trim()
  if (!stripped || stripped.toLowerCase() === 'default') return 'main'
  let normalized = stripped.toLowerCase().replace(/[^a-z0-9_-]/g, '-')
  normalized = normalized.replace(/^-+|-+$/g, '')
  normalized = normalized.slice(0, 64)
  if (!normalized || normalized === 'default') return 'main'
  return normalized
}

/** Drop the `expert:` / `team:` kind prefix a listing id may carry (§1). */
export function stripListingPrefix(listingId: string): string {
  return (listingId ?? '').replace(/^(expert|team):/i, '')
}

/** The agent id an expert/team listing registers for its own entry (§1). */
export function agentIdForListing(listingId: string): string {
  return normalizeAgentId(stripListingPrefix(listingId))
}

/** One parsed roster row from the team `members` column (SPEC-008 §3). */
export interface MarketTeamMember {
  /** Source id as written in the roster (pre-normalization). */
  id: string
  /** Normalized runtime agent id the backend registers for this member. */
  agentId: string
  role: 'lead' | 'member'
  nameZh: string
  nameEn: string
  roleZh: string
  promptFile: string
  avatar: string
}

const MEMBER_SEGMENT = /^(\S+)\[(lead|member)\]\s+(.*)$/

/**
 * Parse the team `members` column: ` ;; `-separated segments, each
 * `id[lead|member] name_zh|name_en|role_zh|promptFile|avatar` (§3). The GUI
 * preview is best-effort — malformed segments are skipped rather than thrown,
 * because install-time validation (not the drawer) is the refusal point.
 */
export function parseTeamMembers(column: string | undefined | null): MarketTeamMember[] {
  if (!column || typeof column !== 'string') return []
  const members: MarketTeamMember[] = []
  for (const segment of column.split(' ;; ')) {
    const match = MEMBER_SEGMENT.exec(segment.trim())
    if (!match) continue
    const [, id, role, rest] = match
    const [nameZh = '', nameEn = '', roleZh = '', promptFile = '', avatar = ''] =
      rest.split('|').map(part => part.trim())
    members.push({
      id,
      agentId: normalizeAgentId(id),
      role: role === 'lead' ? 'lead' : 'member',
      nameZh,
      nameEn,
      roleZh,
      promptFile,
      avatar,
    })
  }
  return members
}

/** The lead member of a parsed roster, or null when none is marked (§3). */
export function teamLead(members: MarketTeamMember[]): MarketTeamMember | null {
  return members.find(member => member.role === 'lead') ?? null
}

/**
 * Every agent id a listing activates: an expert registers itself; a team
 * registers its whole roster (lead + members). Used to match `agents.list`
 * for the installed badge. Returns [] for skill/plugin kinds.
 */
export function listingAgentIds(listing: MarketListingPayload | null | undefined): string[] {
  if (!listing) return []
  if (listing.kind === 'expert') return [agentIdForListing(listing.id)]
  if (listing.kind === 'team') {
    return parseTeamMembers(listing.extra?.members).map(member => member.agentId)
  }
  return []
}

/** Index-time missing-skill annotation (§5); never fabricated client-side. */
export function missingSkillsOf(listing: MarketListingPayload | null | undefined): string[] {
  const value = listing?.extra?.missing_skills
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

/** Index-time agent-id collision pre-warning (§8); non-blocking advisory. */
export function idCollisionsOf(listing: MarketListingPayload | null | undefined): string[] {
  const value = listing?.extra?.id_collision_with
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

/**
 * Extract the SPEC-008 §9 activation block from an install/uninstall result.
 * Returns null when the operation carried no agent ids (skill/plugin installs,
 * or a refusal), so callers can branch on "did this activate an agent?".
 */
export function activationOf(data: MarketResultData | null | undefined): MarketActivation | null {
  const agentIds = Array.isArray(data?.agentIds)
    ? data!.agentIds!.filter((item): item is string => typeof item === 'string')
    : []
  if (!agentIds.length) return null
  const strings = (value: unknown): string[] =>
    Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
  return {
    agentIds,
    ...(typeof data?.leadAgentId === 'string' && data.leadAgentId
      ? { leadAgentId: data.leadAgentId }
      : {}),
    ...(Array.isArray(data?.memberAgentIds) ? { memberAgentIds: strings(data?.memberAgentIds) } : {}),
    missingSkills: strings(data?.missingSkills),
    personaWarnings: strings(data?.personaWarnings),
  }
}
