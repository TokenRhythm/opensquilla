import { ref, type Ref } from 'vue'
import type { MarketSearchRow } from '@/types/market'

/**
 * Recently summoned experts/teams for the chat expert picker (r9).
 *
 * The picker's default view is a recency list instead of the full catalog, so
 * the roster has to survive a reload. This module owns the one durable record:
 * `localStorage` under `opensquilla.chat.recent-expert-summons.v1`, newest
 * summon first, deduplicated by listing id and capped at six entries.
 *
 * Each entry stores the listing fields the picker needs to re-render a row
 * without a marketplace round trip (localized name/summary map included, so a
 * language switch still renders correctly), plus the conversation agent id
 * resolved at summon time. The agent id is the team-lead fallback: a team's lead
 * otherwise only survives in the market activation record, and the picker must
 * stay usable even when that record is gone.
 *
 * Storage is untrusted input: malformed JSON, wrong shapes, duplicate ids and
 * oversized entries are dropped instead of crashing the picker. Storage access
 * itself is best effort — private/restricted contexts degrade to an in-memory
 * list for this mount.
 */

export const RECENT_SUMMONS_STORAGE_KEY = 'opensquilla.chat.recent-expert-summons.v1'
export const MAX_RECENT_SUMMONS = 6
const MAX_ID_CHARS = 512
const MAX_NAME_CHARS = 512
const MAX_SUMMARY_CHARS = 2_048
const MAX_LOCALES = 32
const MAX_LOCALIZED_FIELDS = 32

export type RecentSummonKind = 'expert' | 'team'

export interface RecentSummon {
  id: string
  kind: RecentSummonKind
  name: string
  summary: string
  installable: boolean
  /** Conversation agent resolved when the summon happened (`` '' `` if unknown). */
  agentId: string
  i18n?: Record<string, Record<string, string>>
}

export type RecentSummonsStorage = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function boundedString(value: unknown, max: number): string | null {
  if (typeof value !== 'string') return null
  const trimmed = value.trim()
  if (!trimmed || trimmed.length > max) return null
  return trimmed
}

function normalizeLocalizedMap(value: unknown): Record<string, Record<string, string>> | undefined {
  if (!isPlainObject(value)) return undefined
  const locales = Object.keys(value)
  if (!locales.length || locales.length > MAX_LOCALES) return undefined
  const normalized: Record<string, Record<string, string>> = {}
  for (const locale of locales) {
    if (!locale || locale.length > 32) return undefined
    const fields = value[locale]
    if (!isPlainObject(fields)) return undefined
    const keys = Object.keys(fields)
    if (keys.length > MAX_LOCALIZED_FIELDS) return undefined
    const kept: Record<string, string> = {}
    for (const key of keys) {
      const field = fields[key]
      if (typeof field !== 'string' || field.length > MAX_SUMMARY_CHARS) return undefined
      kept[key] = field
    }
    normalized[locale] = kept
  }
  return normalized
}

/** One stored entry, or null when it cannot be trusted enough to render. */
function normalizeSummon(value: unknown): RecentSummon | null {
  if (!isPlainObject(value)) return null
  const id = boundedString(value.id, MAX_ID_CHARS)
  const name = boundedString(value.name, MAX_NAME_CHARS)
  const kind = value.kind === 'expert' || value.kind === 'team' ? value.kind : null
  if (!id || !name || !kind) return null
  if (id !== id.trim() || /\s/.test(id)) return null
  const summary = typeof value.summary === 'string' ? value.summary.slice(0, MAX_SUMMARY_CHARS) : ''
  const installable = typeof value.installable === 'boolean' ? value.installable : false
  const agentId = typeof value.agentId === 'string' && value.agentId.length <= MAX_ID_CHARS
    ? value.agentId
    : ''
  const i18n = normalizeLocalizedMap(value.i18n)
  return { id, kind, name, summary, installable, agentId, ...(i18n ? { i18n } : {}) }
}

/** Read the durable roster; never throws and never trusts the stored order blindly. */
export function readRecentSummons(storage: RecentSummonsStorage | null | undefined): RecentSummon[] {
  if (!storage) return []
  let raw: string | null = null
  try {
    raw = storage.getItem(RECENT_SUMMONS_STORAGE_KEY)
  } catch {
    return []
  }
  if (!raw) return []
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    return []
  }
  if (!Array.isArray(parsed)) return []
  const seen = new Set<string>()
  const entries: RecentSummon[] = []
  for (const candidate of parsed) {
    const entry = normalizeSummon(candidate)
    if (!entry || seen.has(entry.id)) continue
    seen.add(entry.id)
    entries.push(entry)
    if (entries.length >= MAX_RECENT_SUMMONS) break
  }
  return entries
}

export interface UseExpertRecentSummonsOptions {
  /** Undefined uses durable browser storage; null keeps the roster in memory only. */
  storage?: RecentSummonsStorage | null
}

export interface UseExpertRecentSummons {
  recents: Ref<RecentSummon[]>
  recordSummon: (row: RecentSummonSource, agentId?: string) => void
  clear: () => void
}

/** The market row fields a summon needs; a recent entry satisfies it too. */
export type RecentSummonSource = Pick<MarketSearchRow, 'id' | 'kind'> & {
  name?: string
  summary?: string
  installable?: boolean
  i18n?: Record<string, Record<string, string>>
}

/**
 * Recency roster for the picker. `recordSummon` moves the listing to the front
 * (deduplicated, capped) and persists; the ref is the single source the dialog
 * renders, so a successful summon reorders the open list immediately.
 */
export function useExpertRecentSummons(options: UseExpertRecentSummonsOptions = {}) {
  const storage = (): RecentSummonsStorage | null =>
    options.storage === undefined ? localStorage : options.storage

  const recents = ref<RecentSummon[]>(readRecentSummons(storage()))

  function persist(next: RecentSummon[]): void {
    const target = storage()
    if (!target) return
    try {
      target.setItem(RECENT_SUMMONS_STORAGE_KEY, JSON.stringify(next))
    } catch {
      // Quota/private-mode failures must not break the summon itself.
    }
  }

  function recordSummon(row: RecentSummonSource, agentId = ''): void {
    const entry = normalizeSummon({
      id: row.id,
      kind: row.kind,
      name: row.name,
      summary: row.summary,
      installable: row.installable,
      agentId,
      i18n: row.i18n,
    })
    if (!entry) return
    const next = [entry, ...recents.value.filter(existing => existing.id !== entry.id)]
      .slice(0, MAX_RECENT_SUMMONS)
    recents.value = next
    persist(next)
  }

  function clear(): void {
    recents.value = []
    const target = storage()
    if (!target) return
    try {
      target.removeItem(RECENT_SUMMONS_STORAGE_KEY)
    } catch {
      // Best effort: an unreadable store may still refuse the removal.
    }
  }

  return { recents, recordSummon, clear }
}
