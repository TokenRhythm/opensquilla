import { computed, ref, type Ref } from 'vue'
import type { AgentCatalog } from '@/modules/agentCatalog'
import {
  SessionLifecycleError,
  type SessionLifecycle,
  type SessionLifecycleErrorCode,
} from '@/modules/sessionLifecycle'
import type { MarketActivation, MarketResultData, MarketSearchRow } from '@/types/market'
import { normalizeAgentId } from '@/utils/chat/sessionKeys'
import {
  activationOf,
  agentIdForListing,
  listingAgentIds,
  missingSkillsOf,
  parseTeamMembers,
  teamLead,
} from './activation'
import type { MarketInstalledRow } from './useMarketSearch'
import type { MarketInfoCache } from './useMarketInfo'

/**
 * Installed-state machine (SPEC-008 §9): owns the "installed" signals and
 * everything derived from them — the installed badge, the chat entry and the
 * missing-skill marks. The state diagram combining the signals lives in the
 * facade header (useMarket.ts). Mutation transport lives in useMarketInstall;
 * this module only applies the after-success effects it is handed, so every
 * write to the signals stays in one file.
 *
 * The signals, in the order `isListingInstalled` consults them:
 *   1. session install marks — this page installed the listing (any kind);
 *   2. registry lock snapshot — `market.outdated.installed`, the daemon's own
 *      install ledger; authoritative across reloads and for every kind;
 *   3. live agent roster — `agents.list` proves expert/team registration;
 *   4. persisted activation blocks — supply the expected team roster when the
 *      slim search row and the info cache cannot.
 */

/** Outcome of a "start chat" attempt: a session key, or a semantic failure. */
export type MarketChatResult =
  | { ok: true; key: string }
  | { ok: false; code: SessionLifecycleErrorCode; message: string }

/** Minimal listing reference the activation helpers need (row or info payload). */
export type MarketRowRef = Pick<MarketSearchRow, 'id' | 'kind'>

/**
 * The team roster/lead only exists in the install activation block or the
 * lazy info cache — the slim search row carries no `extra.members`. A page
 * reload loses both, so the installed badge/chat entry would vanish for
 * teams (experts survive because their agent id derives from the listing
 * id). Persist the activation map across reloads; the badge still
 * cross-checks the live `agents.list`, so an uninstall elsewhere retires it
 * correctly.
 */
export const MARKET_ACTIVATIONS_STORAGE_KEY = 'opensquilla.market.activations.v1'

/**
 * Read the persisted activation map. Each entry is re-validated through
 * `activationOf` (the same SPEC-008 §9.1 shape gate as a live install result),
 * so malformed or stale storage never injects a bad roster. Absent/blocked
 * storage (private mode, SSR, quota) degrades to an empty map — the badge is
 * best-effort.
 */
export function loadPersistedActivations(): Record<string, MarketActivation> {
  try {
    if (typeof localStorage === 'undefined') return {}
    const raw = localStorage.getItem(MARKET_ACTIVATIONS_STORAGE_KEY)
    if (!raw) return {}
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {}
    const out: Record<string, MarketActivation> = {}
    for (const [listingId, value] of Object.entries(parsed as Record<string, unknown>)) {
      const activation = activationOf({ activation: value } as MarketResultData)
      if (activation) out[listingId] = activation
    }
    return out
  } catch {
    return {}
  }
}

/**
 * Reverse the persisted agent → listing mapping.
 *
 * An activation block records every agent id an install registered: the
 * expert singleton, the team lead and the team members. A registry entry
 * installed before r10 carries no `i18n` map of its own (and cannot be
 * reinstalled because the agent id is taken), so the chat chip uses this
 * lookup to recover its listing id and read the localized labels from the
 * market listing instead.
 */
export function listingIdForAgent(
  agentId: string,
  activations: Record<string, MarketActivation> = loadPersistedActivations(),
): string {
  const target = normalizeAgentId(agentId)
  if (!target) return ''
  for (const [listingId, activation] of Object.entries(activations)) {
    const roster = [
      activation.leadAgentId ?? '',
      ...(activation.agentIds ?? []),
      ...(activation.memberAgentIds ?? []),
    ]
    if (roster.some(id => normalizeAgentId(id) === target)) return listingId
  }
  return ''
}

/** Persist the activation map; storage failures are non-fatal. */
export function savePersistedActivations(map: Record<string, MarketActivation>): void {
  try {
    if (typeof localStorage === 'undefined') return
    const entries = Object.entries(map)
    if (!entries.length) localStorage.removeItem(MARKET_ACTIVATIONS_STORAGE_KEY)
    else localStorage.setItem(MARKET_ACTIVATIONS_STORAGE_KEY, JSON.stringify(map))
  } catch {
    // Quota / private-mode failures must not break the panel.
  }
}

export function useMarketActivation(deps: {
  agentCatalog: AgentCatalog | null
  sessionLifecycle: Pick<SessionLifecycle, 'create'> | null
  info: MarketInfoCache
  /**
   * Registry lock snapshot keyed by listing id (`market.outdated.installed`).
   * Optional so the composable keeps working without a market daemon that
   * reports it; when absent the predicate degrades to the legacy agent-roster
   * proof.
   */
  installed?: Ref<Record<string, MarketInstalledRow>>
}) {
  const { agentCatalog, sessionLifecycle, info, installed } = deps

  // -- signal 1: session install marks ---------------------------------------
  /**
   * Ids installed successfully during this page session. The market.* read
   * surface carries no installed flag on search rows or info meta, so this
   * is the only "we installed something" signal the frontend owns; the view
   * uses it to offer the up-to-date empty state.
   */
  const sessionInstalls = ref<Record<string, boolean>>({})
  const hasSessionInstalls = computed(() => Object.keys(sessionInstalls.value).length > 0)

  function markInstalled(listingId: string): void {
    sessionInstalls.value = { ...sessionInstalls.value, [listingId]: true }
  }

  function markUninstalled(listingId: string): void {
    if (!(listingId in sessionInstalls.value)) return
    const next = { ...sessionInstalls.value }
    delete next[listingId]
    sessionInstalls.value = next
  }

  // -- signal 2: live agent roster (agents.list) ------------------------------
  /**
   * Agent ids currently registered in the gateway (`agents.list`). Market
   * activations hot-mount without a restart, so a fresh listing is visible
   * here as soon as the install resolves. Decorative: a failed refresh keeps
   * the previous set rather than blocking the panel.
   */
  const installedAgentIds = ref<ReadonlySet<string>>(new Set())
  const agentsBusy = ref(false)

  async function refreshAgents(): Promise<void> {
    if (!agentCatalog) return
    agentsBusy.value = true
    try {
      const agents = await agentCatalog.list()
      installedAgentIds.value = new Set(
        agents
          .map(agent => agent.id)
          .filter((id): id is string => typeof id === 'string' && id.length > 0),
      )
    } catch {
      // Keep the previous snapshot; the badge is best-effort.
    } finally {
      agentsBusy.value = false
    }
  }

  // -- signal 3: persisted activation blocks ----------------------------------
  /**
   * Activation blocks from successful expert/team installs (SPEC-008 §9),
   * hydrated from localStorage so the team roster + lead survive a page
   * reload. They supply the roster when the slim search row and the
   * (possibly unopened) info cache cannot. The installed badge still
   * cross-checks the live `agents.list`.
   */
  const activations = ref<Record<string, MarketActivation>>(loadPersistedActivations())

  /** Agent ids a listing is expected to register, from the best source available. */
  function expectedAgentIds(row: MarketRowRef): string[] {
    // Reactive dependency: cached rosters land outside Vue's reactivity.
    void info.version.value
    if (row.kind === 'expert') return [agentIdForListing(row.id)]
    if (row.kind === 'team') {
      const activation = activations.value[row.id]
      if (activation?.agentIds?.length) return activation.agentIds
      const cached = info.listingOf(row.id)
      if (cached) return listingAgentIds(cached)
      return []
    }
    return []
  }

  /** Registry lock snapshot membership: the daemon tracks this listing id. */
  function isLockedInstall(row: MarketRowRef): boolean {
    const snapshot = installed?.value
    return snapshot ? Boolean(snapshot[row.id]) : false
  }

  /**
   * Installed badge for every card kind, in signal order:
   *   1. the session install mark (any kind — a skill install is an install);
   *   2. the registry lock snapshot (any kind — survives reloads and is the
   *      only truth a skill/plugin row can ever have, since those register no
   *      agents and therefore can never satisfy the roster proof);
   *   3. expert/team roster proof: every agent id the listing should register
   *      is present in the live `agents.list`, which covers installs made by
   *      another client that the local snapshot has not seen yet.
   * The kind gate sits *after* the kind-agnostic signals on purpose: gating
   * first is what left freshly installed skill cards unbadged.
   */
  function isListingInstalled(row: MarketRowRef): boolean {
    if (sessionInstalls.value[row.id]) return true
    if (isLockedInstall(row)) return true
    if (row.kind !== 'expert' && row.kind !== 'team') return false
    const expected = expectedAgentIds(row)
    if (!expected.length) return false
    return expected.every(id => installedAgentIds.value.has(id))
  }

  /** The agent a "start chat" entry opens: the expert itself, or the team lead. */
  function conversationAgentId(row: MarketRowRef): string {
    void info.version.value
    if (row.kind === 'expert') return agentIdForListing(row.id)
    if (row.kind === 'team') {
      const activation = activations.value[row.id]
      if (activation?.leadAgentId) return activation.leadAgentId
      const cached = info.listingOf(row.id)
      const lead = teamLead(parseTeamMembers(cached?.extra?.members))
      return lead?.agentId ?? ''
    }
    return ''
  }

  /**
   * Missing-skill marks for a listing (SPEC-008 §5): the install activation
   * block when present, else the index-time `extra.missing_skills` from the
   * info payload. Never fabricated — an unknown listing reports an empty list.
   */
  function missingSkillsFor(row: MarketRowRef): string[] {
    void info.version.value
    const activation = activations.value[row.id]
    if (activation?.missingSkills?.length) return activation.missingSkills
    return missingSkillsOf(info.listingOf(row.id))
  }

  // -- chat entry --------------------------------------------------------------
  const chatBusyByListing = ref<Record<string, boolean>>({})

  /**
   * Open a new webchat session bound to the listing's agent (SPEC-008 §9:
   * `sessions.create{agentId, kind:"webchat"}`), returning the session key the
   * view routes to. Errors surface as the lifecycle's semantic code so the view
   * can pick a localized message (agent.not_found → not-found, etc.).
   */
  async function startConversation(
    row: MarketRowRef,
    title?: string,
  ): Promise<MarketChatResult> {
    const agentId = conversationAgentId(row)
    if (!agentId) {
      return { ok: false, code: 'invalid', message: 'No agent is available for this listing.' }
    }
    if (!sessionLifecycle) {
      return { ok: false, code: 'unsupported', message: 'Session lifecycle is not available.' }
    }
    chatBusyByListing.value = { ...chatBusyByListing.value, [row.id]: true }
    try {
      const created = await sessionLifecycle.create({
        agentId,
        kind: 'webchat',
        ...(title ? { title } : {}),
      })
      return { ok: true, key: created.key }
    } catch (error) {
      const code = error instanceof SessionLifecycleError ? error.code : 'unavailable'
      const message = error instanceof Error ? error.message : String(error)
      return { ok: false, code, message }
    } finally {
      const next = { ...chatBusyByListing.value }
      delete next[row.id]
      chatBusyByListing.value = next
    }
  }

  // -- after-success effects for useMarketInstall ------------------------------
  /**
   * The install path invalidates the detail cache first (in useMarketInstall),
   * then records the session mark, persists the activation roster and re-reads
   * agents.list so hot-mounted agents surface without a restart (SPEC-008 §9).
   * Uninstall mirrors it and forgets the record (§7: uninstall deletes the
   * agents). Keeping both writes here means the three signals never drift
   * apart across modules.
   */
  function onInstalled(listingId: string, result: MarketResultData): void {
    markInstalled(listingId)
    const activation = activationOf(result)
    if (activation) {
      activations.value = { ...activations.value, [listingId]: activation }
      // Persist so the team roster/lead survive a reload.
      savePersistedActivations(activations.value)
    }
    void refreshAgents()
  }

  function onUninstalled(listingId: string): void {
    markUninstalled(listingId)
    const next = { ...activations.value }
    delete next[listingId]
    activations.value = next
    savePersistedActivations(next)
    void refreshAgents()
  }

  return {
    sessionInstalls,
    hasSessionInstalls,
    installedAgentIds,
    agentsBusy,
    refreshAgents,
    activations,
    isListingInstalled,
    conversationAgentId,
    missingSkillsFor,
    chatBusyByListing,
    startConversation,
    mutationEffects: { onInstalled, onUninstalled },
  }
}
