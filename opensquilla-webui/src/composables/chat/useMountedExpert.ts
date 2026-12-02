import { computed, inject, ref, type Ref } from 'vue'
import { AGENT_CATALOG_KEY, type AgentCatalog } from '@/modules/agentCatalog'
import { normalizeAgentId } from '@/utils/chat/sessionKeys'

/**
 * Mounted-expert identity for the chat composer.
 *
 * Experts installed from the market are registered with their profession as
 * the agent title (`agent_install.role_display_name` → registry `_entry_summary`
 * copies `entry.name`), so the existing `agents.list` read already carries the
 * mounted expert's profession; no extra RPC is introduced. The composable only
 * resolves the current agent id against that roster and hides itself for the
 * implicit `main` agent, so mounting/switching/unmounting a persona is
 * reflected on the next roster refresh.
 */

/** Roster entry with the optional profession fields the registry may grow. */
interface RosterEntry {
  id?: string
  name?: string
  description?: string
  profession?: string
  i18n?: Record<string, Record<string, string>>
}

/** Locale key of the listing i18n table (ADR 0005 projection). */
function localeKey(uiLocale: string): string {
  const base = (uiLocale || '').replace('_', '-').split('-')[0].toLowerCase()
  return base === 'zh' ? 'zh' : 'en'
}

/**
 * Profession-first title with the base name as fallback, mirroring
 * `localizedListingTitle` for expert listings.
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

/** Ids that never represent a mounted expert persona. */
const IMPLICIT_AGENTS = new Set(['', 'main'])

export function useMountedExpert(
  agentId: Ref<string>,
  options: { catalog?: AgentCatalog | null, locale?: Ref<string> } = {},
) {
  const injected = options.catalog ?? (inject(AGENT_CATALOG_KEY, null) as AgentCatalog | null)
  const uiLocale = options.locale ?? ref('en')

  const roster = ref<RosterEntry[]>([])
  const loadError = ref(false)
  let loaded = false
  let loadPromise: Promise<void> | null = null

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
   */
  function refresh(): Promise<void> {
    loaded = false
    return load()
  }

  const currentAgentId = computed(() => normalizeAgentId(agentId.value ?? ''))
  const entry = computed<RosterEntry | null>(() => {
    const id = currentAgentId.value
    if (IMPLICIT_AGENTS.has(id)) return null
    return roster.value.find(candidate => normalizeAgentId(candidate.id ?? '') === id) ?? null
  })

  const label = computed(() => {
    const found = entry.value
    if (!found) return ''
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