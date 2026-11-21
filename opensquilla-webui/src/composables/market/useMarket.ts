import { computed, getCurrentInstance, inject, ref } from 'vue'
import { MARKET_CATALOG_KEY, type MarketCatalog } from '@/modules/marketCatalog'
import { AGENT_CATALOG_KEY, type AgentCatalog } from '@/modules/agentCatalog'
import {
  SESSION_LIFECYCLE_KEY,
  SessionLifecycleError,
  type SessionLifecycle,
  type SessionLifecycleErrorCode,
} from '@/modules/sessionLifecycle'
import type {
  MarketActivation,
  MarketEnvelope,
  MarketIndexStamp,
  MarketInfoMeta,
  MarketListingPayload,
  MarketOutdatedRow,
  MarketResultData,
  MarketSearchRow,
  MarketSourceRow,
} from '@/types/market'
import {
  activationOf,
  agentIdForListing,
  listingAgentIds,
  missingSkillsOf,
  parseTeamMembers,
  teamLead,
} from './activation'

/**
 * Market panel state over the gateway `market.*` RPC surface (SPEC-006 §2).
 * No new HTTP endpoints: everything rides the existing WebSocket RPC client.
 */

export const MARKET_METHODS = [
  'market.search',
  'market.info',
  'market.sources',
  'market.outdated',
  'market.index.build',
  'market.install',
  'market.uninstall',
] as const

/** UI locales outside the listing i18n table collapse to the base fields. */
export function listingLocaleKey(uiLocale: string): string {
  const base = (uiLocale || '').replace('_', '-').split('-')[0].toLowerCase()
  return base === 'zh' ? 'zh' : 'en'
}

/**
 * Render priority `i18n[locale][field] -> base field` (ADR 0005), mirroring
 * `Listing.localized()` server-side so cards and the drawer agree.
 */
export function localizedListingField(
  listing: MarketListingPayload | MarketSearchRow | null | undefined,
  field: 'name' | 'summary' | 'profession',
  uiLocale: string,
): string {
  if (!listing) return ''
  const table = listing.i18n?.[listingLocaleKey(uiLocale)]
  const translated = table?.[field]
  if (typeof translated === 'string' && translated.trim()) return translated
  const base = (listing as Record<string, unknown>)[field]
  return typeof base === 'string' ? base : ''
}

/**
 * Expert titles render the profession (direction/role) when present, falling
 * back to the persona name; every other kind keeps the localized name.
 */
export function localizedListingTitle(
  listing: MarketListingPayload | MarketSearchRow | null | undefined,
  uiLocale: string,
): string {
  if (!listing) return ''
  if (listing.kind === 'expert') {
    return (
      localizedListingField(listing, 'profession', uiLocale) ||
      localizedListingField(listing, 'name', uiLocale)
    )
  }
  return localizedListingField(listing, 'name', uiLocale)
}

export type RiskMarkerTone = 'warn' | 'danger'

/**
 * T1 markers are catalogue-attested advisories; T3 markers mean the install
 * performs network/file actions — the stronger visual tone (SPEC-004 §3).
 */
export function riskMarkerTone(marker: string): RiskMarkerTone {
  return marker.trim().toUpperCase().startsWith('T3') ? 'danger' : 'warn'
}

/** First human-readable failure line for a result envelope. */
export function marketFailureMessage(data: MarketResultData | undefined): string {
  const diagnostics = data?.diagnostics ?? []
  const blocking = diagnostics.find(item => item.blocking) ?? diagnostics[0]
  if (blocking?.message) return blocking.message
  return typeof data?.message === 'string' && data.message.trim()
    ? data.message
    : 'The market request failed.'
}

function asRows<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : []
}

/** Outcome of a "start chat" attempt: a session key, or a semantic failure. */
export type MarketChatResult =
  | { ok: true; key: string }
  | { ok: false; code: SessionLifecycleErrorCode; message: string }

/** Minimal listing reference the activation helpers need (row or info payload). */
export type MarketRowRef = Pick<MarketSearchRow, 'id' | 'kind'>

/**
 * F9 (t14): the team roster/lead only exists in the install activation block or
 * the lazy info cache — the slim search row carries no `extra.members`. A page
 * reload loses both, so the installed badge/chat entry vanished for teams
 * (experts survive because their agent id derives from the listing id). Persist
 * the activation map across reloads; the badge still cross-checks the live
 * `agents.list`, so an uninstall elsewhere retires it correctly.
 */
export const MARKET_ACTIVATIONS_STORAGE_KEY = 'opensquilla.market.activations.v1'

/**
 * Read the persisted activation map. Each entry is re-validated through
 * `activationOf` (the same §9.1 shape gate as a live install result), so
 * malformed or stale storage never injects a bad roster. Absent/blocked storage
 * (private mode, SSR, quota) degrades to an empty map — the badge is best-effort.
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

export function useMarket(
  catalogOverride?: MarketCatalog | null,
  agentCatalogOverride?: AgentCatalog | null,
  sessionLifecycleOverride?: Pick<SessionLifecycle, 'create'> | null,
) {
  // The panel never touches the RPC store (v0.5.8 architecture gate): the
  // composition root provides the Gateway-backed market Adapter, and tests
  // hand in their own fake through `catalogOverride`.
  const injected = getCurrentInstance() ? inject(MARKET_CATALOG_KEY, null) : null
  const catalog = catalogOverride ?? injected

  // SPEC-008 §9: the installed badge matches `agents.list`, and the chat entry
  // rides the existing `sessions.create` seam. Both are optional injections so
  // the read-only panel still works when a host omits them (and tests can hand
  // in fakes without a component instance).
  const injectedAgents = getCurrentInstance() ? inject(AGENT_CATALOG_KEY, null) : null
  const agentCatalog = agentCatalogOverride ?? injectedAgents
  const injectedLifecycle = getCurrentInstance() ? inject(SESSION_LIFECYCLE_KEY, null) : null
  const sessionLifecycle = sessionLifecycleOverride ?? injectedLifecycle

  const supports = (method: string): boolean => catalog?.supports(method) ?? false
  const request = async <T = unknown>(
    method: string,
    params?: Record<string, unknown>,
  ): Promise<T> => {
    if (!catalog) throw new Error('The market Adapter is not available.')
    return await catalog.request<T>(method, params)
  }

  const searchSupported = computed(() => supports('market.search'))
  const installSupported = computed(() => supports('market.install'))
  /** U3: guests never see install/uninstall affordances. */
  const isLocalOwner = computed(() => catalog?.isLocalOwner() ?? false)

  // -- search ---------------------------------------------------------------
  const rows = ref<MarketSearchRow[]>([])
  const searchBusy = ref(false)
  const searchError = ref<string | null>(null)
  const searchPartial = ref(false)
  const searchTotal = ref(0)
  const searched = ref(false)

  async function search(query: string, kind = ''): Promise<void> {
    if (!searchSupported.value) return
    searchBusy.value = true
    searchError.value = null
    try {
      const envelope = await request<MarketEnvelope>('market.search', {
        query,
        ...(kind ? { kind } : {}),
      })
      const data = envelope?.data ?? {}
      if (envelope?.ok && data.success !== false) {
        rows.value = asRows<MarketSearchRow>(data.data)
        // SPEC-005 T7: the server caps the rows it returns and reports the true
        // match count separately, so the header must not equal rows.length.
        const total = Number(data.total)
        searchTotal.value = Number.isFinite(total) && total > 0 ? total : rows.value.length
        searchPartial.value = Boolean(data.partial)
      } else {
        rows.value = []
        searchTotal.value = 0
        searchError.value = marketFailureMessage(data) || null
      }
    } catch (error) {
      rows.value = []
      searchTotal.value = 0
      searchError.value = error instanceof Error ? error.message : String(error)
    } finally {
      searchBusy.value = false
      searched.value = true
    }
  }

  // -- outdated badges -------------------------------------------------------
  const outdatedByListing = ref<Record<string, MarketOutdatedRow>>({})

  async function refreshOutdated(): Promise<void> {
    if (!supports('market.outdated')) return
    try {
      const envelope = await request<MarketEnvelope>('market.outdated')
      const list = envelope?.ok ? asRows<MarketOutdatedRow>(envelope.data?.data) : []
      const next: Record<string, MarketOutdatedRow> = {}
      for (const row of list) {
        if (row && row.listingId) next[row.listingId] = row
      }
      outdatedByListing.value = next
    } catch {
      // Badges are decorative; a failed refresh must not block browsing.
    }
  }

  // -- info drawer -----------------------------------------------------------
  const infoLoading = ref(false)
  const infoError = ref<string | null>(null)
  const infoListing = ref<MarketListingPayload | null>(null)
  const infoMeta = ref<MarketInfoMeta | null>(null)

  /**
   * t12-①: a listing's detail payload is stable until install/uninstall
   * rewrites it, so loaded results are served from `infoCache` and repeated
   * opens issue no second `market.info`. Concurrent opens of the same id
   * merge onto one in-flight promise (`infoInflight`).
   */
  interface MarketInfoEntry {
    listing: MarketListingPayload | null
    meta: MarketInfoMeta | null
  }
  const infoCache = new Map<string, MarketInfoEntry>()
  const infoInflight = new Map<string, Promise<MarketInfoEntry>>()
  /**
   * Reactive tick for the non-reactive `infoCache`: installed-state and lead
   * resolution for team rows read cached rosters, so template callers must
   * re-evaluate when a cache entry lands or is invalidated (SPEC-008 §9).
   */
  const infoCacheVersion = ref(0)
  let activeInfoId = ''

  /** One fetch per listing id; failures are never cached, so retry re-fetches. */
  function ensureInfo(listingId: string): Promise<MarketInfoEntry> {
    const inflight = infoInflight.get(listingId)
    if (inflight) return inflight
    const promise = (async (): Promise<MarketInfoEntry> => {
      const envelope = await request<MarketEnvelope>('market.info', { listingId })
      const data = envelope?.data ?? {}
      if (envelope?.ok && data.success !== false) {
        return {
          listing: (data.item ?? null) as MarketListingPayload | null,
          meta: asRows<MarketInfoMeta>(data.data)[0] ?? null,
        }
      }
      throw new Error(marketFailureMessage(data))
    })()
    infoInflight.set(listingId, promise)
    void promise
      .catch(() => undefined)
      .finally(() => {
        if (infoInflight.get(listingId) === promise) infoInflight.delete(listingId)
      })
    return promise
  }

  /** Drop the cached detail for one listing (mutations change it server-side). */
  function invalidateInfo(listingId: string): void {
    infoCache.delete(listingId)
    infoCacheVersion.value += 1
  }

  async function openInfo(listingId: string): Promise<void> {
    if (!supports('market.info')) return
    activeInfoId = listingId
    const cached = infoCache.get(listingId)
    if (cached) {
      // Cache hit: render straight away with no second round-trip.
      infoError.value = null
      infoLoading.value = false
      infoListing.value = cached.listing
      infoMeta.value = cached.meta
      return
    }
    infoLoading.value = true
    infoError.value = null
    infoListing.value = null
    infoMeta.value = null
    try {
      const entry = await ensureInfo(listingId)
      infoCache.set(listingId, entry)
      infoCacheVersion.value += 1
      if (activeInfoId !== listingId) return
      infoListing.value = entry.listing
      infoMeta.value = entry.meta
    } catch (error) {
      if (activeInfoId !== listingId) return
      infoError.value = error instanceof Error ? error.message : String(error)
    } finally {
      if (activeInfoId === listingId) infoLoading.value = false
    }
  }

  function closeInfo(): void {
    activeInfoId = ''
    infoListing.value = null
    infoMeta.value = null
    infoError.value = null
  }

  // -- sources sidebar -------------------------------------------------------
  const sourceRows = ref<MarketSourceRow[]>([])
  const indexStamp = ref<MarketIndexStamp | null>(null)
  const sourcesError = ref<string | null>(null)
  const sourcesBusy = ref(false)

  async function refreshSources(): Promise<void> {
    if (!supports('market.sources')) return
    sourcesBusy.value = true
    try {
      const envelope = await request<MarketEnvelope>('market.sources')
      const data = envelope?.data ?? {}
      sourceRows.value = asRows<MarketSourceRow>(data.data)
      indexStamp.value = (data.item ?? null) as MarketIndexStamp | null
      const warning = (data.diagnostics ?? []).find(
        item => item.code === 'MARKET_INDEX_UNAVAILABLE',
      )
      sourcesError.value = envelope?.ok ? (warning?.message ?? null) : marketFailureMessage(data)
    } catch (error) {
      sourceRows.value = []
      sourcesError.value = error instanceof Error ? error.message : String(error)
    } finally {
      sourcesBusy.value = false
    }
  }

  // -- install / uninstall ---------------------------------------------------
  const busyByListing = ref<Record<string, 'install' | 'uninstall' | null>>({})

  /**
   * t12-②: ids installed successfully during this page session. The market.*
   * read surface carries no installed flag on search rows or info meta, so
   * this is the only "we installed something" signal the frontend owns; the
   * view uses it to offer the up-to-date empty state.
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

  function setBusy(listingId: string, op: 'install' | 'uninstall' | null): void {
    if (op) busyByListing.value = { ...busyByListing.value, [listingId]: op }
    else {
      const next = { ...busyByListing.value }
      delete next[listingId]
      busyByListing.value = next
    }
  }

  /**
   * One install attempt. `confirmRisk` mirrors CLI `--confirm-risk`; when the
   * gate fires the result carries `needsConfirmation: true` (exit-3 semantics)
   * and the caller must confirm with the user before retrying.
   */
  async function attemptInstall(
    listingId: string,
    confirmRisk: boolean,
  ): Promise<MarketResultData | null> {
    setBusy(listingId, 'install')
    try {
      const envelope = await request<MarketEnvelope>('market.install', {
        listingId,
        confirmRisk,
      })
      const result = envelope?.data ?? null
      if (result?.success) {
        // t12: a successful install rewrites server-side state — drop any
        // cached detail and record the install for the empty-state hint.
        invalidateInfo(listingId)
        markInstalled(listingId)
        // SPEC-008 §9: remember the activation block (roster/lead/missing
        // skills) and re-read agents.list — hot-mount makes the new agents
        // visible without a restart.
        const activation = activationOf(result)
        if (activation) {
          activations.value = { ...activations.value, [listingId]: activation }
          // F9: persist so the team roster/lead survive a reload.
          savePersistedActivations(activations.value)
        }
        void refreshAgents()
      }
      return result
    } catch (error) {
      return {
        success: false,
        operation: 'install',
        message: error instanceof Error ? error.message : String(error),
      }
    } finally {
      setBusy(listingId, null)
    }
  }

  async function attemptUninstall(
    listingId: string,
    installId = '',
  ): Promise<MarketResultData | null> {
    setBusy(listingId, 'uninstall')
    try {
      const envelope = await request<MarketEnvelope>('market.uninstall', {
        listingId,
        ...(installId ? { installId } : {}),
      })
      const result = envelope?.data ?? null
      if (result?.success) {
        // Mirror of the install path: stale detail must not outlive removal,
        // and the session install set no longer contains this listing.
        invalidateInfo(listingId)
        markUninstalled(listingId)
        // SPEC-008 §7: uninstall deletes the agents; forget the activation
        // record (memory + persisted) and re-read agents.list so the badge/entry
        // retire at once.
        const next = { ...activations.value }
        delete next[listingId]
        activations.value = next
        savePersistedActivations(next)
        void refreshAgents()
      }
      return result
    } catch (error) {
      return {
        success: false,
        operation: 'uninstall',
        message: error instanceof Error ? error.message : String(error),
      }
    } finally {
      setBusy(listingId, null)
    }
  }

  // -- SPEC-008 installed state + chat entry ---------------------------------
  /**
   * Agent ids currently registered in the gateway (`agents.list`). Market
   * activations hot-mount without a restart (spike ①), so a fresh listing is
   * visible here as soon as the install resolves. Decorative: a failed refresh
   * keeps the previous set rather than blocking the panel.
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

  /**
   * Activation blocks from successful expert/team installs (§9), hydrated from
   * localStorage so the team roster + lead survive a page reload (F9). They
   * supply the roster when the slim search row and the (possibly unopened) info
   * cache cannot. The installed badge still cross-checks the live `agents.list`.
   */
  const activations = ref<Record<string, MarketActivation>>(loadPersistedActivations())

  /** Agent ids a listing is expected to register, from the best source available. */
  function expectedAgentIds(row: MarketRowRef): string[] {
    // Reactive dependency: cached rosters land outside Vue's reactivity.
    void infoCacheVersion.value
    if (row.kind === 'expert') return [agentIdForListing(row.id)]
    if (row.kind === 'team') {
      const activation = activations.value[row.id]
      if (activation?.agentIds?.length) return activation.agentIds
      const cached = infoCache.get(row.id)?.listing
      if (cached) return listingAgentIds(cached)
      return []
    }
    return []
  }

  /**
   * Installed badge for expert/team cards. True when this session installed the
   * listing, or when every agent id it should register is present in
   * `agents.list`. Skill/plugin rows keep the legacy session-only signal and do
   * not surface the agent badge.
   */
  function isListingInstalled(row: MarketRowRef): boolean {
    if (row.kind !== 'expert' && row.kind !== 'team') return false
    if (sessionInstalls.value[row.id]) return true
    const expected = expectedAgentIds(row)
    if (!expected.length) return false
    return expected.every(id => installedAgentIds.value.has(id))
  }

  /** The agent a "start chat" entry opens: the expert itself, or the team lead. */
  function conversationAgentId(row: MarketRowRef): string {
    void infoCacheVersion.value
    if (row.kind === 'expert') return agentIdForListing(row.id)
    if (row.kind === 'team') {
      const activation = activations.value[row.id]
      if (activation?.leadAgentId) return activation.leadAgentId
      const cached = infoCache.get(row.id)?.listing
      const lead = teamLead(parseTeamMembers(cached?.extra?.members))
      return lead?.agentId ?? ''
    }
    return ''
  }

  /**
   * Missing-skill marks for a listing (§5): the install activation block when
   * present, else the index-time `extra.missing_skills` from the info payload.
   * Never fabricated — an unknown listing reports an empty list.
   */
  function missingSkillsFor(row: MarketRowRef): string[] {
    void infoCacheVersion.value
    const activation = activations.value[row.id]
    if (activation?.missingSkills?.length) return activation.missingSkills
    return missingSkillsOf(infoCache.get(row.id)?.listing)
  }

  const chatBusyByListing = ref<Record<string, boolean>>({})

  /**
   * Open a new webchat session bound to the listing's agent (§9:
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

  return {
    searchSupported,
    installSupported,
    isLocalOwner,
    // search
    rows,
    searchBusy,
    searchError,
    searchPartial,
    searchTotal,
    searched,
    search,
    // outdated
    outdatedByListing,
    refreshOutdated,
    // info
    infoLoading,
    infoError,
    infoListing,
    infoMeta,
    openInfo,
    closeInfo,
    ensureInfo,
    invalidateInfo,
    // sources
    sourceRows,
    indexStamp,
    sourcesError,
    sourcesBusy,
    refreshSources,
    // mutations
    busyByListing,
    attemptInstall,
    attemptUninstall,
    sessionInstalls,
    hasSessionInstalls,
    // SPEC-008 activation: installed badge + chat entry
    installedAgentIds,
    agentsBusy,
    refreshAgents,
    activations,
    isListingInstalled,
    conversationAgentId,
    missingSkillsFor,
    chatBusyByListing,
    startConversation,
  }
}

export type MarketController = ReturnType<typeof useMarket>
