<template>
  <Teleport to="body">
    <div
      v-if="open && enabled"
      class="expert-picker-layer"
      data-testid="expert-picker-layer"
      @click.self="closeDialog"
    >
      <section
        ref="dialogRef"
        class="expert-picker"
        role="dialog"
        aria-modal="false"
        :aria-label="t('chat.expertPicker.title')"
        :style="panelStyle"
        @click.stop
      >
        <div class="expert-picker__searchrow">
          <div class="expert-picker__search">
            <Icon class="expert-picker__search-icon" name="search" :size="14" aria-hidden="true" />
            <input
              ref="searchInputRef"
              v-model="query"
              type="text"
              :aria-label="t('chat.expertPicker.searchPlaceholder')"
              :placeholder="t('chat.expertPicker.searchPlaceholder')"
              autocomplete="off"
              @keydown.enter.prevent="searchNow"
            />
          </div>
          <button
            type="button"
            class="btn btn--ghost expert-picker__browse"
            data-testid="expert-picker-browse-more"
            @click="browseMore"
          >
            <Icon name="store" :size="14" aria-hidden="true" />
            {{ t('chat.expertPicker.browseMore') }}
          </button>
        </div>

        <p v-if="!canManage" class="expert-picker__note">{{ t('chat.expertPicker.guestNote') }}</p>
        <p v-if="loadError" class="expert-picker__error" role="alert">
          {{ t('chat.expertPicker.loadError') }}
          <button
            type="button"
            class="btn btn--ghost"
            data-testid="expert-picker-retry"
            @click="searchNow"
          >
            {{ t('chat.expertPicker.retry') }}
          </button>
        </p>

        <div class="expert-picker__body" :aria-busy="loading">
          <LoadingSpinner v-if="loading" />
          <template v-else>
            <section
              v-for="group in visibleGroups"
              :key="group.key"
              class="expert-picker__group"
            >
              <h4 class="expert-picker__group-title">{{ t(group.labelKey) }}</h4>
              <div role="listbox" :aria-label="t(group.labelKey)">
                <button
                  v-for="row in group.rows"
                  :key="row.id"
                  type="button"
                  role="option"
                  class="expert-picker__entry"
                  :class="{ 'is-busy': busyId === row.id }"
                  :disabled="Boolean(busyId) && busyId !== row.id"
                  :aria-busy="busyId === row.id"
                  @click="chooseRow(row)"
                >
                  <span class="expert-picker__entry-icon">
                    <Icon :name="group.icon" :size="16" aria-hidden="true" />
                  </span>
                  <span class="expert-picker__entry-main">
                    <span class="expert-picker__entry-name">{{ rowName(row) }}</span>
                    <span v-if="rowSummary(row)" class="expert-picker__entry-summary">
                      {{ rowSummary(row) }}
                    </span>
                  </span>
                  <span class="expert-picker__entry-state" :class="stateClass(row)">{{ stateLabel(row) }}</span>
                </button>
              </div>
            </section>
            <p
              v-if="noResults"
              class="expert-picker__empty"
              data-testid="expert-picker-empty"
            >
              {{ t(emptyMessageKey) }}
            </p>
          </template>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Icon from '@/components/Icon.vue'
import LoadingSpinner from '@/components/LoadingSpinner.vue'
import { useDialogA11y } from '@/composables/useDialogA11y'
import { useToasts } from '@/composables/useToasts'
import { useExpertRecentSummons } from '@/composables/chat/useExpertRecentSummons'
import {
  localizedListingField,
  localizedListingTitle,
  useMarket,
} from '@/composables/market/useMarket'
import { useMarketInstallGate } from '@/composables/market/useMarketInstallGate'
import type { MarketSearchRow } from '@/types/market'
import {
  computePickerPlacement,
  pickerPanelStyle,
  type AnchorRect,
  type PickerPlacement,
  type ViewportSize,
} from './expertPickerPosition'

/**
 * Expert picker for the new-task composer (Q1 select-to-activate).
 *
 * Presentation: an anchored, viewport-fixed popover attached to the composer's
 * "choose expert" affordance (product reference figure 2). It is not a centered
 * modal: the panel is positioned from the trigger's rect, stays inside the
 * viewport, flips above the composer when the space below is too tight, and
 * keeps its own scoped surface (opaque `--bg-surface` + a light elevation
 * shadow) so it can never fall back to static document flow. The r9 pass packs
 * the search field and the "summon more experts" hand-off onto one row and drops
 * the redundant cancel button (Escape/outside click still close), so the same
 * outer panel height shows noticeably more rows.
 *
 * Data: with an empty query the popover shows only the caller's recent summons
 * (up to six, newest first, experts and teams interleaved) and issues no
 * marketplace search at all. A fresh profile gets an explicit empty state with
 * zero rows instead of the whole catalog. Typing switches back to the existing
 * `market.search` path (expert + team boards, debounce or Enter, 8s hard
 * deadline with a visible retry); clearing the field returns to the recency
 * list. `agents.list` (the live activated roster) is still refreshed on open —
 * that is not catalog data — so activation badges stay truthful.
 *
 * Choosing an already-activated expert emits its agent id so the composer
 * switches the draft straight away and records the summon. Choosing an
 * unactivated local expert/team runs the existing `market.install` activation
 * through the shared risk gate first (the ConfirmModal layer stays above this
 * popover), then emits the resulting agent id and records the summon. A
 * refusal/failure surfaces a toast and leaves the popover usable. Guests/read-only
 * principals never get an activation entry: they only see already-activated
 * experts plus the note.
 */
const props = withDefaults(defineProps<{
  open: boolean
  enabled?: boolean
  /** Trigger element the popover is anchored to (the composer chooser). */
  anchor?: HTMLElement | null
}>(), {
  enabled: true,
  anchor: null,
})

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'choose', agentId: string): void
  (e: 'browse'): void
}>()

const { t, te, locale } = useI18n()
const { pushToast } = useToasts()
const market = useMarket()
const { recents, recordSummon } = useExpertRecentSummons()

const dialogRef = ref<HTMLElement | null>(null)
const searchInputRef = ref<HTMLInputElement | null>(null)
const query = ref('')
const expertRows = ref<MarketSearchRow[]>([])
const teamRows = ref<MarketSearchRow[]>([])
const loading = ref(false)
const loadError = ref(false)
const busyId = ref('')

function currentViewport(): ViewportSize {
  return {
    width: window.innerWidth || document.documentElement.clientWidth || 1,
    height: window.innerHeight || document.documentElement.clientHeight || 1,
  }
}

function anchorRect(): AnchorRect | null {
  const anchor = props.anchor
  if (!anchor || !anchor.isConnected) return null
  const rect = anchor.getBoundingClientRect()
  return {
    top: rect.top,
    left: rect.left,
    right: rect.right,
    bottom: rect.bottom,
    width: rect.width,
    height: rect.height,
  }
}

/**
 * Recompute the fixed panel position from the live trigger + viewport. Called on
 * open, after content settles (rows change the panel height), on anchor changes,
 * and on window/visual-viewport resize or any captured scroll.
 */
function positionPanel(): void {
  const measured = dialogRef.value?.getBoundingClientRect().height ?? 0
  placement.value = computePickerPlacement(anchorRect(), currentViewport(), measured)
}

const placement = ref<PickerPlacement>(computePickerPlacement(null, currentViewport()))
const panelStyle = computed(() => pickerPanelStyle(placement.value))

const isOpen = computed(() => props.open && props.enabled)
useDialogA11y(dialogRef, isOpen, () => emit('close'), { initialFocus: searchInputRef })

let listeningForLayout = false
function addLayoutListeners(): void {
  if (listeningForLayout) return
  listeningForLayout = true
  window.addEventListener('resize', positionPanel)
  window.addEventListener('scroll', positionPanel, true)
  window.visualViewport?.addEventListener('resize', positionPanel)
  window.visualViewport?.addEventListener('scroll', positionPanel)
}
function removeLayoutListeners(): void {
  if (!listeningForLayout) return
  listeningForLayout = false
  window.removeEventListener('resize', positionPanel)
  window.removeEventListener('scroll', positionPanel, true)
  window.visualViewport?.removeEventListener('resize', positionPanel)
  window.visualViewport?.removeEventListener('scroll', positionPanel)
}

// Guests may still switch to an already-activated expert; only the local owner
// with install support can activate a new one (same gate as the market view).
const canManage = computed(() => market.installSupported.value && market.isLocalOwner.value)

function rowName(row: MarketSearchRow): string {
  return localizedListingTitle(row, String(locale.value)) || row.name || row.id
}

/** One-line localized summary (ADR 0005: `i18n[locale]` then the base field). */
function rowSummary(row: MarketSearchRow): string {
  return localizedListingField(row, 'summary', String(locale.value)).trim()
}

function isActivated(row: MarketSearchRow): boolean {
  return market.isListingInstalled(row)
}

function canActivate(row: MarketSearchRow): boolean {
  return canManage.value && Boolean(row.installable)
}

function stateLabel(row: MarketSearchRow): string {
  if (busyId.value === row.id) return t('chat.expertPicker.busyActivate')
  if (isActivated(row)) return t('chat.expertPicker.chatAction')
  if (canActivate(row)) return t('chat.expertPicker.activateAction')
  return t('chat.expertPicker.unavailable')
}

function stateClass(row: MarketSearchRow): string {
  if (isActivated(row)) return 'is-activated'
  if (canActivate(row)) return 'is-activatable'
  return 'is-unavailable'
}

/** Live client-side narrowing of the already-loaded search rows. */
function matchesQuery(row: MarketSearchRow): boolean {
  const needle = query.value.trim().toLocaleLowerCase()
  if (!needle) return true
  const haystack = [rowName(row), rowSummary(row), row.id, ...(row.tags ?? [])]
    .join(' ')
    .toLocaleLowerCase()
  return haystack.includes(needle)
}

/** Durable recency roster, projected onto the row shape the entry renders. */
const recentRows = computed<MarketSearchRow[]>(() => recents.value.map(entry => ({
  id: entry.id,
  kind: entry.kind,
  name: entry.name,
  summary: entry.summary,
  tags: [],
  version: '',
  adapter: '',
  installable: entry.installable,
  ...(entry.i18n ? { i18n: entry.i18n } : {}),
})))

/**
 * Conversation agents recorded at summon time. A team's lead otherwise only
 * survives in the market activation record, so this keeps the recency list
 * actionable after the activation record is gone.
 */
const recentAgentIds = computed<Record<string, string>>(() => Object.fromEntries(
  recents.value.map(entry => [entry.id, entry.agentId]),
))

const searching = computed(() => query.value.trim().length > 0)
const visibleExperts = computed(() => expertRows.value.filter(matchesQuery))
const visibleTeams = computed(() => teamRows.value.filter(matchesQuery))

const visibleGroups = computed<Array<{ key: string; labelKey: string; icon: 'clock' | 'sparkles' | 'user'; rows: MarketSearchRow[] }>>(() => {
  if (!searching.value) {
    return recentRows.value.length
      ? [{ key: 'recent', labelKey: 'chat.expertPicker.recentGroup', icon: 'clock' as const, rows: recentRows.value }]
      : []
  }
  return [
    { key: 'experts', labelKey: 'chat.expertPicker.expertsGroup', icon: 'sparkles' as const, rows: visibleExperts.value },
    { key: 'teams', labelKey: 'chat.expertPicker.teamsGroup', icon: 'user' as const, rows: visibleTeams.value },
  ].filter(group => group.rows.length > 0)
})

const noResults = computed(() => !loadError.value && visibleGroups.value.length === 0)
const emptyMessageKey = computed(
  () => (searching.value ? 'chat.expertPicker.noMatches' : 'chat.expertPicker.empty'),
)

/** Localized risk-marker lines for the exit-3 confirmation (mirrors MarketView). */
function riskLinesOf(listingId: string): string[] {
  const meta = market.infoMeta.value
  const listing = market.infoListing.value
  if (!listing || listing.id !== listingId || !meta?.riskMarkers?.length) return []
  return meta.riskMarkers.map(marker => {
    const key = `market.risk.${marker}`
    return te(key) ? t(key) : marker
  })
}

function nameOf(listingId: string): string {
  const listing = market.infoListing.value
  if (listing?.id === listingId) {
    const localized = localizedListingTitle(listing, String(locale.value))
    if (localized) return localized
  }
  const row = [...expertRows.value, ...teamRows.value, ...recentRows.value]
    .find(candidate => candidate.id === listingId)
  return row ? rowName(row) : listingId
}

const { installWithGate } = useMarketInstallGate({
  market,
  nameOf,
  riskLinesOf,
  onSuccess: () => market.refreshAgents(),
})

/**
 * Load both boards for the current non-empty query. `market.search` overwrites
 * the single `rows` ref per call, so each kind's rows are captured immediately
 * after its own search.
 *
 * One search may queue behind the session-stream ready gate (about 7s at launch
 * plus the 2s recovery retry) before `market.search` is even dispatched. A search
 * that never settles must become a visible, retryable error instead of an endless
 * spinner over an empty list, so every load gets a hard deadline.
 */
const LOAD_TIMEOUT_MS = 8_000
const SEARCH_DEBOUNCE_MS = 300

// A timed-out attempt cannot be cancelled here (the RPC client exposes no
// per-call abort); bumping the generation makes the abandoned attempt discard
// whatever it eventually returns so it cannot clobber a newer retry.
let loadGeneration = 0
let searchTimer: ReturnType<typeof setTimeout> | null = null

function cancelPendingSearch(): void {
  if (searchTimer === null) return
  clearTimeout(searchTimer)
  searchTimer = null
}

function withTimeout<T>(work: Promise<T>, ms: number): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('expert picker load timed out')), ms)
    work.then(
      value => {
        clearTimeout(timer)
        resolve(value)
      },
      error => {
        clearTimeout(timer)
        reject(error)
      },
    )
  })
}

async function fetchBoards(generation: number): Promise<void> {
  if (!market.searchSupported.value) throw new Error('market.search is unavailable')
  const q = query.value.trim()
  await market.search(q, 'expert')
  if (generation !== loadGeneration) return
  expertRows.value = market.rows.value.slice()
  const expertError = market.searchError.value
  await market.search(q, 'team')
  if (generation !== loadGeneration) return
  teamRows.value = market.rows.value.slice()
  if (expertError || market.searchError.value) throw new Error('market.search failed')
}

async function runLoad(work: (generation: number) => Promise<unknown>): Promise<void> {
  const generation = ++loadGeneration
  loading.value = true
  loadError.value = false
  try {
    await withTimeout(work(generation), LOAD_TIMEOUT_MS)
  } catch {
    if (generation === loadGeneration) loadError.value = true
  } finally {
    if (generation === loadGeneration) {
      loading.value = false
      // The row list changes the panel height, so an above-placement must
      // re-measure before it can sit flush against the trigger.
      void nextTick(() => positionPanel())
    }
  }
}

async function loadRows(): Promise<void> {
  await runLoad(generation => fetchBoards(generation))
}

/** Enter / retry: skip the debounce and search the current query now. */
async function searchNow(): Promise<void> {
  if (!query.value.trim()) return
  cancelPendingSearch()
  await loadRows()
}

function resetSearchState(): void {
  cancelPendingSearch()
  // Discard any in-flight search so its rows cannot repopulate the recency view.
  loadGeneration += 1
  loading.value = false
  loadError.value = false
  expertRows.value = []
  teamRows.value = []
}

function closeDialog(): void {
  emit('close')
}

/** The merged row's trailing entry: hand off to the market's expert board. */
function browseMore(): void {
  emit('browse')
}

function resolvedAgentId(row: MarketSearchRow): string {
  return market.conversationAgentId(row) || recentAgentIds.value[row.id] || ''
}

async function chooseRow(row: MarketSearchRow): Promise<void> {
  if (busyId.value) return
  if (isActivated(row)) {
    const target = resolvedAgentId(row)
    if (target) {
      recordSummon(row, target)
      emit('choose', target)
      return
    }
    pushToast(t('market.chat.error.invalid'), { tone: 'danger' })
    return
  }
  if (!canActivate(row)) {
    pushToast(t('chat.expertPicker.unavailable'), { tone: 'info' })
    return
  }
  busyId.value = row.id
  try {
    const activated = await installWithGate(row.id)
    if (!activated) return // gate already surfaced the refusal/failure toast
    const target = resolvedAgentId(row)
    if (target) {
      recordSummon(row, target)
      emit('choose', target)
    } else {
      pushToast(t('market.chat.error.invalid'), { tone: 'danger' })
    }
  } finally {
    busyId.value = ''
  }
}

// Empty query = recency list only (no catalog round trip); a non-empty query
// debounces into the existing search path, and clearing it returns to recents.
watch(query, value => {
  if (!isOpen.value) return
  if (!value.trim()) {
    resetSearchState()
    void nextTick(() => positionPanel())
    return
  }
  cancelPendingSearch()
  searchTimer = setTimeout(() => {
    searchTimer = null
    void loadRows()
  }, SEARCH_DEBOUNCE_MS)
})

watch(isOpen, open => {
  if (open) {
    query.value = ''
    busyId.value = ''
    resetSearchState()
    // agents.list is the live activated roster (not catalog data): refresh it so
    // the recency rows show truthful "chat" vs "activate" states.
    void market.refreshAgents()
    positionPanel()
    addLayoutListeners()
    void nextTick(() => positionPanel())
    return
  }
  cancelPendingSearch()
  removeLayoutListeners()
}, { immediate: true })

// The composer can swap the trigger element (landing chooser ↔ mounted chip)
// while the popover is open; follow the new anchor instead of keeping a stale
// position.
watch(() => props.anchor, () => {
  if (isOpen.value) positionPanel()
})

watch(() => props.enabled, enabled => {
  if (!enabled) removeLayoutListeners()
})

onUnmounted(() => {
  cancelPendingSearch()
  removeLayoutListeners()
})
</script>

<style scoped>
/* Non-modal, viewport-fixed popover layer. It only exists to catch outside
   clicks (itself transparent) and to keep the fixed panel inside the modal
   z-index band — below drawers (1200), the dropdown layer (1300) and the
   ConfirmModal risk gate (1400), which must paint above it. No grid/flex
   centering: the panel is positioned from the trigger rect, so this component
   cannot regress to static document flow even if a global stylesheet changes. */
.expert-picker-layer {
  position: fixed;
  inset: 0;
  z-index: 1100;
  background: transparent;
}

.expert-picker {
  position: fixed;
  z-index: 1200;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  max-width: calc(100vw - 2 * var(--sp-2));
  padding: var(--sp-4);
  border: 1px solid var(--border);
  border-radius: var(--radius-modal);
  background: var(--bg-surface);
  box-shadow: var(--elev-3);
  color: var(--text);
  overflow: hidden;
}

/* One row: search field + the market hand-off. Merging these reclaims the
   footer strip for the row list without growing the panel. */
.expert-picker__searchrow {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}

.expert-picker__search {
  display: flex;
  flex: 1;
  min-width: 0;
  align-items: center;
  gap: var(--sp-2);
  padding: 0 var(--sp-2);
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  background: var(--bg-inset, var(--bg-surface));
}

.expert-picker__search-icon {
  color: var(--text-muted);
  flex-shrink: 0;
}

.expert-picker__search input {
  flex: 1;
  min-width: 0;
  height: 32px;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  outline: none;
}

.expert-picker__browse {
  flex-shrink: 0;
  height: 32px;
  padding: 0 var(--sp-2);
  color: var(--accent);
  white-space: nowrap;
}

.expert-picker__note {
  margin: 0;
  font-size: var(--fs-xs);
  color: var(--text-dim);
}

.expert-picker__error {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  margin: 0;
  font-size: var(--fs-sm);
  color: var(--danger);
}

.expert-picker__body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.expert-picker__group {
  display: flex;
  flex-direction: column;
  gap: 0;
}

.expert-picker__group-title {
  margin: 0;
  font-size: var(--fs-xs);
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--text-muted);
}

/* Compact rows: 4px vertical padding + a 24px avatar fit ~6 recent summons in
   the same panel height the catalog list used to spend on two or three. */
.expert-picker__entry {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  width: 100%;
  padding: 4px var(--sp-2);
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  background: transparent;
  color: var(--text);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: background var(--dur-fast), border-color var(--dur-fast);
}

.expert-picker__entry:hover:not(:disabled),
.expert-picker__entry:focus-visible {
  background: color-mix(in srgb, var(--accent) 7%, var(--bg-surface));
  border-color: color-mix(in srgb, var(--accent) 40%, var(--border));
}

.expert-picker__entry:disabled {
  opacity: 0.6;
  cursor: default;
}

.expert-picker__entry-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  flex-shrink: 0;
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--accent) 12%, var(--bg-surface));
  color: var(--accent);
}

.expert-picker__entry-main {
  display: flex;
  flex: 1;
  min-width: 0;
  flex-direction: column;
  gap: 0;
}

.expert-picker__entry-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-sm);
  font-weight: 500;
  line-height: 1.3;
}

.expert-picker__entry-summary {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-xs);
  line-height: 1.25;
  color: var(--text-muted);
}

.expert-picker__entry-state {
  flex-shrink: 0;
  font-size: var(--fs-xs);
  color: var(--text-muted);
}

.expert-picker__entry-state.is-activated {
  color: var(--ok);
}

.expert-picker__entry-state.is-activatable {
  color: var(--accent);
}

.expert-picker__entry-state.is-unavailable {
  color: var(--text-dim);
}

.expert-picker__empty {
  margin: 0;
  padding: var(--sp-4) 0;
  text-align: center;
  font-size: var(--fs-sm);
  color: var(--text-dim);
}
</style>
