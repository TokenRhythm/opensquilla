import { computed, getCurrentInstance, inject } from 'vue'
import { MARKET_CATALOG_KEY, type MarketCatalog } from '@/modules/marketCatalog'
import { AGENT_CATALOG_KEY, type AgentCatalog } from '@/modules/agentCatalog'
import { SESSION_LIFECYCLE_KEY, type SessionLifecycle } from '@/modules/sessionLifecycle'
import type { MarketListingPayload, MarketSearchRow } from '@/types/market'
import { useMarketSearch } from './useMarketSearch'
import { useMarketInfo } from './useMarketInfo'
import { useMarketActivation } from './useMarketActivation'
import { useMarketInstall } from './useMarketInstall'

/**
 * Market panel facade over the gateway `market.*` RPC surface (SPEC-006 §2).
 * No new HTTP endpoints: everything rides the existing WebSocket RPC client.
 *
 * Responsibility map — state lives in the sub-composables; this file only
 * resolves the injected seams, wires them together and re-exports the public
 * surface (components keep importing everything from here):
 *
 *   useMarketSearch      read-only queries: search rows + totals, outdated
 *                        badges, sources sidebar
 *                        (market.search / market.outdated / market.sources)
 *   useMarketInfo        info drawer + per-listing detail cache, exposed to
 *                        the state machine as a narrow read handle
 *                        (market.info)
 *   useMarketInstall     mutation transport: busy flags + install/uninstall
 *                        RPC + result normalization
 *                        (market.install / market.uninstall)
 *   useMarketActivation  installed-state machine: the four signals below,
 *                        badge/chat/missing-skill derivation, activation
 *                        persistence, agents.list refresh
 *                        (agents.list / sessions.create seams)
 *
 * Dependency direction (acyclic): search/info depend only on the RPC seam;
 * activation reads the info cache handle; install receives the cache
 * invalidator plus activation's after-success effects. The facade owns no
 * business state.
 *
 * Four "installed" signals (SPEC-008 §9) — one badge, four sources:
 *
 *   signal             lifetime           writer                     reader
 *   sessionInstalls    this page session  install/uninstall success  badge short-circuit
 *                      (memory only)      (useMarketActivation)      (any kind);
 *                                                                   hasSessionInstalls
 *                                                                   empty-state hint
 *   installedByListing across a refresh  market.outdated refresh     badge/inline
 *                      of market.outdated  (useMarketSearch)          controls (any kind);
 *                                                                   uninstall installId
 *   activations        across reloads     install success records    team expected roster
 *                      (localStorage)     activationOf(result);      + lead + missing
 *                                         uninstall forgets          skills
 *   installedAgentIds  live snapshot      refreshAgents() =          badge cross-check
 *                      (agents.list)      agents.list seam
 *
 *   install success ─► invalidate detail cache ─► mark session install
 *                    ─► record + persist activation ─► refreshAgents()
 *                    ─► refreshSidebar() re-reads market.outdated (lock snapshot)
 *   uninstall success► invalidate detail cache ─► unmark session install
 *                    ─► forget + persist activation ─► refreshAgents()
 *                    ─► refreshSidebar() drops the listing from the snapshot
 *   page reload      ─► sessionInstalls = {} (gone)
 *                    ─► activations hydrated from localStorage (re-validated)
 *                    ─► installedByListing re-read on mount (authoritative)
 *                    ─► installedAgentIds = {} until refreshAgents() resolves
 *
 * Badge truth table — isListingInstalled(row), in order:
 *   sessionInstalls[row.id] → true (just installed here; agents.list may lag)
 *   installedByListing[row.id] present → true (the registry's own lock ledger;
 *                           the only truth a skill/plugin row can have)
 *   kind ∉ {expert, team} → false (no agents to match)
 *   expected = activations[row.id].agentIds ?? info-cache roster ?? []
 *   expected ≠ [] ∧ expected ⊆ installedAgentIds → true
 *   otherwise → false (an unknown roster never claims "installed")
 * The kind gate sits after the kind-agnostic signals: gating on kind first is
 * what left freshly installed skill cards unbadged and un-uninstallable.
 *
 * The info cache is a plain Map outside Vue's reactivity; its `version` tick
 * is the reactive dependency the badge/lead/missing-skill readers register,
 * so templates re-evaluate when a roster lands or is invalidated.
 */

export { marketFailureMessage } from './marketResult'
export {
  MARKET_ACTIVATIONS_STORAGE_KEY,
  loadPersistedActivations,
  savePersistedActivations,
  type MarketChatResult,
  type MarketRowRef,
} from './useMarketActivation'

/**
 * The full `market.*` RPC surface, kept as the single source of method names
 * (tests import this list instead of copying it). `market.index.build` is
 * surface inventory only: index builds are a CLI operation and the GUI never
 * calls it.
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
 * Expert and team titles render the curated profession (职能标题: direction /
 * role / team function) when present, falling back to the persona name; other
 * kinds keep the localized name. The team profession is the market-side
 * curation override (SPEC-002) rather than a persona, so the board reads
 * "光模块产业链信号监控专家团" instead of the lead's display name.
 */
export function localizedListingTitle(
  listing: MarketListingPayload | MarketSearchRow | null | undefined,
  uiLocale: string,
): string {
  if (!listing) return ''
  if (listing.kind === 'expert' || listing.kind === 'team') {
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
  /** Guests never see install/uninstall affordances. */
  const isLocalOwner = computed(() => catalog?.isLocalOwner() ?? false)

  const search = useMarketSearch({ request, supports })
  const info = useMarketInfo({ request, supports })
  const activation = useMarketActivation({
    agentCatalog,
    sessionLifecycle,
    info: info.cache,
    // Same `market.outdated` round-trip as the badges: the lock snapshot is
    // what makes a skill/plugin install visible without a session mark.
    installed: search.installedByListing,
  })
  const install = useMarketInstall({
    request,
    invalidateInfo: info.cache.invalidate,
    effects: activation.mutationEffects,
  })

  return {
    searchSupported,
    installSupported,
    isLocalOwner,
    // search + outdated + sources (useMarketSearch)
    rows: search.rows,
    searchBusy: search.searchBusy,
    searchError: search.searchError,
    searchPartial: search.searchPartial,
    searchTotal: search.searchTotal,
    searched: search.searched,
    searchCategories: search.searchCategories,
    search: search.search,
    outdatedByListing: search.outdatedByListing,
    installedByListing: search.installedByListing,
    refreshOutdated: search.refreshOutdated,
    sourceRows: search.sourceRows,
    indexStamp: search.indexStamp,
    sourcesError: search.sourcesError,
    sourcesBusy: search.sourcesBusy,
    refreshSources: search.refreshSources,
    // info drawer (useMarketInfo)
    infoLoading: info.infoLoading,
    infoError: info.infoError,
    infoListing: info.infoListing,
    infoMeta: info.infoMeta,
    openInfo: info.openInfo,
    closeInfo: info.closeInfo,
    // mutations (useMarketInstall)
    busyByListing: install.busyByListing,
    attemptInstall: install.attemptInstall,
    attemptUninstall: install.attemptUninstall,
    // installed-state machine (useMarketActivation)
    sessionInstalls: activation.sessionInstalls,
    hasSessionInstalls: activation.hasSessionInstalls,
    installedAgentIds: activation.installedAgentIds,
    agentsBusy: activation.agentsBusy,
    refreshAgents: activation.refreshAgents,
    activations: activation.activations,
    isListingInstalled: activation.isListingInstalled,
    conversationAgentId: activation.conversationAgentId,
    missingSkillsFor: activation.missingSkillsFor,
    chatBusyByListing: activation.chatBusyByListing,
    startConversation: activation.startConversation,
  }
}

export type MarketController = ReturnType<typeof useMarket>
