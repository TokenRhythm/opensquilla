import type {
  MarketActivation,
  MarketListingPayload,
  MarketResultData,
  MarketTeamMemberWire,
} from '@/types/market'

/**
 * SPEC-008 activation helpers; wire shapes follow the canonical roster and
 * activation-block contract (SPEC-008 §3.1, §9.1).
 * Pure, deterministic functions shared by the market composable, the card
 * and the drawer so the "installed" badge, the team roster preview and the
 * chat entry all agree on one agent-id map.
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

/**
 * Drop the `expert.` / `team.` kind prefix a listing id carries (§1). The
 * canonical id form uses dots (`ID_RE` forbids `:`); the legacy colon form
 * from the spec wording is tolerated too, mirroring `persona_agent_id`
 * (src/opensquilla/market/agent_install.py), which strips all four prefixes.
 */
export function stripListingPrefix(listingId: string): string {
  return (listingId ?? '').replace(/^(expert|team)[.:]/i, '')
}

/** The agent id an expert/team listing registers for its own entry (§1). */
export function agentIdForListing(listingId: string): string {
  return normalizeAgentId(stripListingPrefix(listingId))
}

/**
 * One roster row projected from the canonical `extra.members` wire array
 * (SPEC-008 §3.1). The source adapter already parsed the members column at
 * mapping time; the GUI never reads `member_json` or the raw column.
 */
export interface MarketTeamMember {
  /** Roster source id as written (pre-normalization). */
  ref: string
  /** Normalized runtime agent id the backend registers for this member. */
  agentId: string
  /** Marker text verbatim (`lead` / `member` / `worker` / …); '' when unmarked. */
  role: string
  /** Display name from the wire; '' when the source left it empty. */
  name: string
  /** Profession label from the wire; '' when absent. */
  profession: string
  promptFile: string
  avatar: string
}

/** Trimmed string field of a wire entry; non-strings degrade to ''. */
function wireField(entry: MarketTeamMemberWire, key: string): string {
  const value = entry[key]
  return typeof value === 'string' ? value.trim() : ''
}

/**
 * Consume the canonical parsed roster array (§3.1). Entries without a `ref`
 * (malformed `{ raw }` fallbacks, placeholders) are skipped — install-time
 * validation, not the drawer, is the refusal point. `role` passes through
 * verbatim because the backend accepts any marker text and only compares
 * `role.strip() == "lead"` when picking the lead.
 */
export function parseTeamMembers(members: unknown): MarketTeamMember[] {
  if (!Array.isArray(members)) return []
  const parsed: MarketTeamMember[] = []
  for (const entry of members) {
    if (!entry || typeof entry !== 'object' || Array.isArray(entry)) continue
    const wire = entry as MarketTeamMemberWire
    const ref = wireField(wire, 'ref')
    if (!ref) continue
    parsed.push({
      ref,
      agentId: normalizeAgentId(ref),
      role: wireField(wire, 'role'),
      name: wireField(wire, 'name'),
      profession: wireField(wire, 'profession'),
      promptFile: wireField(wire, 'prompt_file'),
      avatar: wireField(wire, 'avatar'),
    })
  }
  return parsed
}

/**
 * The lead member of a parsed roster, or null when none is marked (§3).
 * Mirrors the backend comparison `str(entry.get("role") or "").strip() ==
 * "lead"` — roles are already trimmed by parseTeamMembers.
 */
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

/** Index-time missing-skill annotation (§5.1); never fabricated client-side. */
export function missingSkillsOf(listing: MarketListingPayload | null | undefined): string[] {
  const value = listing?.extra?.missing_skills
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

/** Index-time agent-id collision pre-warning (§8.1); non-blocking advisory. */
export function idCollisionsOf(listing: MarketListingPayload | null | undefined): string[] {
  const value = listing?.extra?.id_collision_with
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

/**
 * Extract the SPEC-008 §9.1 activation block from an install/uninstall
 * result. The block rides NESTED at `data.activation`; skill/plugin results
 * carry no block at all (empty backend dict ⇒ key absent). Returns null when
 * absent or when no agent ids were registered, so callers can branch on
 * "did this activate an agent?".
 */
export function activationOf(data: MarketResultData | null | undefined): MarketActivation | null {
  const block = data?.activation
  if (!block || typeof block !== 'object') return null
  const strings = (value: unknown): string[] =>
    Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
  const agentIds = strings(block.agentIds)
  if (!agentIds.length) return null
  return {
    agentIds,
    ...(typeof block.leadAgentId === 'string' && block.leadAgentId
      ? { leadAgentId: block.leadAgentId }
      : {}),
    ...(Array.isArray(block.memberAgentIds) ? { memberAgentIds: strings(block.memberAgentIds) } : {}),
    missingSkills: strings(block.missingSkills),
    personaWarnings: strings(block.personaWarnings),
  }
}
