import { computed, getCurrentInstance, inject, ref, watch, type Ref } from 'vue'
import { AGENT_CATALOG_KEY, type AgentCatalog } from '@/modules/agentCatalog'
import { MARKET_CATALOG_KEY, type MarketCatalog } from '@/modules/marketCatalog'
import {
  readRecentSummons,
  type RecentSummonsStorage,
} from '@/composables/chat/useExpertRecentSummons'
import { listingIdForAgent, loadPersistedActivations } from '@/composables/market/useMarketActivation'
import type {
  MarketActivation,
  MarketEnvelope,
  MarketListingPayload,
  MarketResultData,
} from '@/types/market'
import { normalizeAgentId } from '@/utils/chat/sessionKeys'

/**
 * Mounted-expert identity for the chat composer.
 *
 * r10 moved the localized labels onto the registry entry (`AgentEntryConfig.
 * i18n` written by `agent_install` and projected by `agents.list`), so the chip
 * prefers `entry.i18n[locale].profession | .name`. Entries installed before
 * r10 carry no i18n map and cannot be reinstalled (the agent id is already
 * taken), so the composable falls back to the market listing: the persisted
 * activation blocks map the mounted agent back to its listing id, and the
 * listing's i18n table (recent-summons cache or an existing read-scope
 * `market.info` request) supplies the localized label.
 */

/** Roster entry with the optional profession fields the registry may grow. */
interface RosterEntry {
  id?: string
  name?: string
  description?: string
  profession?: string
  i18n?: LocalizedTable
}

/** One locale → field → translated value table (ADR 0005 projection). */
type LocalizedTable = Record<string, Record<string, string>>

/** Locale key of the listing i18n table (ADR 0005 projection). */
function localeKey(uiLocale: string): string {
  const base = (uiLocale || '').replace('_', '-').split('-')[0].toLowerCase()
  return base === 'zh' ? 'zh' : 'en'
}

/** Keep only well-formed locale/field/string rows out of untrusted storage. */
function normalizeTable(value: unknown): LocalizedTable | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const table: LocalizedTable = {}
  for (const [locale, fields] of Object.entries(value as Record<string, unknown>)) {
    if (!fields || typeof fields !== 'object' || Array.isArray(fields)) continue
    const row: Record<string, string> = {}
    for (const [field, text] of Object.entries(fields as Record<string, unknown>)) {
      if (typeof text === 'string') row[field] = text
    }
    if (Object.keys(row).length) table[locale] = row
  }
  return Object.keys(table).length ? table : null
}

/**
 * The entry's own localization wins: `i18n[locale].profession`, then
 * `i18n[locale].name` (the r10 registry contract). A missing locale falls
 * through to the legacy fallbacks instead of leaking another language.
 */
function localizedLabel(table: LocalizedTable | undefined, uiLocale: string): string {
  if (!table) return ''
  const row = table[localeKey(uiLocale)]
  if (!row) return ''
  const profession = typeof row.profession === 'string' ? row.profession.trim() : ''
  if (profession) return profession
  const name = typeof row.name === 'string' ? row.name.trim() : ''
  return name
}

/**
 * Pre-r10 title: the direct `profession` field (written English-first by
 * `agent_install.role_display_name`) then the i18n table's English row.
 */
function professionOf(entry: RosterEntry, uiLocale: string): string {
  const direct = typeof entry.profession === 'string' ? entry.profession.trim() : ''
  if (direct) return direct
  const table = entry.i18n
  if (table) {
    const localized = table[localeKey(uiLocale)]?.profession ?? table.en?.profession
    if (typeof localized === 'string' && localized.trim()) return localized.trim()
  }
  return ''
}

/**
 * Module-level listing i18n cache: one `market.info` per legacy listing, shared
 * by every chip mount and never repeated after a successful read. Failures are
 * not cached so a transient gateway error can retry on the next mount.
 */
const listingI18nCache = new Map<string, LocalizedTable | null>()
const listingI18nInflight = new Map<string, Promise<LocalizedTable | null>>()

/** Ids that never represent a mounted expert persona. */
const IMPLICIT_AGENTS = new Set(['', 'main'])

/** Durable knowledge the legacy fallback needs, read once per mount/refresh. */
interface LegacyKnowledge {
  activations: Record<string, MarketActivation>
  /** Normalized conversation agent id → listing id, from the recents roster. */
  recentsByAgent: Record<string, string>
  /** Listing id → i18n table, from the recents roster. */
  listingI18n: Record<string, LocalizedTable>
}

function readLegacyKnowledge(): LegacyKnowledge {
  const storage: RecentSummonsStorage | null =
    typeof localStorage === 'undefined' ? null : localStorage
  const recents = readRecentSummons(storage)
  const recentsByAgent: Record<string, string> = {}
  const listingI18n: Record<string, LocalizedTable> = {}
  for (const item of recents) {
    if (item.agentId) recentsByAgent[normalizeAgentId(item.agentId)] = item.id
    const table = normalizeTable(item.i18n)
    if (table) listingI18n[item.id] = table
  }
  return { activations: loadPersistedActivations(), recentsByAgent, listingI18n }
}

export function useMountedExpert(
  agentId: Ref<string>,
  options: {
    catalog?: AgentCatalog | null
    locale?: Ref<string>
    market?: MarketCatalog | null
  } = {},
) {
  const instance = getCurrentInstance()
  const injected = options.catalog ?? (instance ? inject(AGENT_CATALOG_KEY, null) : null)
  const injectedMarket = options.market !== undefined
    ? options.market
    : instance ? inject(MARKET_CATALOG_KEY, null) : null
  const uiLocale = options.locale ?? ref('en')

  const roster = ref<RosterEntry[]>([])
  const loadError = ref(false)
  let loaded = false
  let loadPromise: Promise<void> | null = null

  const knowledge = ref<LegacyKnowledge>(readLegacyKnowledge())

  /** Fetch the roster once; concurrent callers share the in-flight request. */
  function load(): Promise<void> {
    if (!injected || loaded) return Promise.resolve()
    if (loadPromise) return loadPromise
    loadPromise = (async () => {
      loadError.value = false
      try {
        roster.value = (await injected.list()) as RosterEntry[]
        loaded = true
      } catch {
        loadError.value = true
      } finally {
        loadPromise = null
      }
    })()
    return loadPromise
  }

  /**
   * Re-fetch the roster after an activation so a newly mounted expert's
   * profession shows without waiting for the next natural refresh. Clears the
   * one-shot guard and reuses `load()`; concurrent callers still share a request.
   * The persisted activation/recents snapshots are re-read too: an install or a
   * summon performed by this page is exactly when the legacy lookup gains a row.
   */
  function refresh(): Promise<void> {
    knowledge.value = readLegacyKnowledge()
    loaded = false
    return load()
  }

  const currentAgentId = computed(() => normalizeAgentId(agentId.value ?? ''))
  const entry = computed<RosterEntry | null>(() => {
    const id = currentAgentId.value
    if (IMPLICIT_AGENTS.has(id)) return null
    return roster.value.find(candidate => normalizeAgentId(candidate.id ?? '') === id) ?? null
  })

  /** Listing behind a pre-r10 entry, reverse-mapped from persisted activations. */
  const legacyListingId = computed(() => {
    const found = entry.value
    if (!found) return ''
    if (localizedLabel(found.i18n, uiLocale.value)) return ''
    const id = currentAgentId.value
    return listingIdForAgent(id, knowledge.value.activations)
      || knowledge.value.recentsByAgent[id]
      || ''
  })

  const legacyTable = ref<LocalizedTable | null>(null)
  const legacyTableListingId = ref('')

  /** Best-effort `market.info` read for a legacy listing's i18n table. */
  async function fetchListingI18n(listingId: string): Promise<void> {
    const market = injectedMarket
    if (!market?.supports('market.info')) return
    let pending = listingI18nInflight.get(listingId)
    if (!pending) {
      pending = (async (): Promise<LocalizedTable | null> => {
        try {
          const envelope = await market.request<MarketEnvelope>('market.info', { listingId })
          const data: MarketResultData = envelope?.data ?? {}
          if (!envelope?.ok || data.success === false) return null
          const listing = (data.item ?? null) as MarketListingPayload | null
          const table = normalizeTable(listing?.i18n)
          listingI18nCache.set(listingId, table)
          return table
        } catch {
          return null
        } finally {
          listingI18nInflight.delete(listingId)
        }
      })()
      listingI18nInflight.set(listingId, pending)
    }
    const table = await pending
    if (table && legacyListingId.value === listingId) {
      legacyTable.value = table
      legacyTableListingId.value = listingId
    }
  }

  watch([legacyListingId, uiLocale], () => {
    const listingId = legacyListingId.value
    if (!listingId) {
      legacyTable.value = null
      legacyTableListingId.value = ''
      return
    }
    const known = knowledge.value.listingI18n[listingId]
      ?? listingI18nCache.get(listingId)
      ?? null
    if (known) {
      legacyTable.value = known
      legacyTableListingId.value = listingId
      return
    }
    legacyTable.value = null
    legacyTableListingId.value = ''
    void fetchListingI18n(listingId)
  }, { immediate: true })

  const label = computed(() => {
    const found = entry.value
    if (!found) return ''
    const localized = localizedLabel(found.i18n, uiLocale.value)
    if (localized) return localized
    const legacy = legacyTable.value && legacyTableListingId.value === legacyListingId.value
      ? localizedLabel(legacyTable.value, uiLocale.value)
      : ''
    if (legacy) return legacy
    return professionOf(found, uiLocale.value)
      || (typeof found.name === 'string' ? found.name.trim() : '')
      || (typeof found.description === 'string' ? found.description.trim() : '')
  })

  return {
    roster,
    loadError,
    load,
    refresh,
    agentId: currentAgentId,
    entry,
    label,
    visible: computed(() => label.value !== ''),
  }
}
