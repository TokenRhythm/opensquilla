<template>
  <Teleport to="body">
    <div
      v-if="open && enabled"
      class="modal-overlay"
      @click="closeDialog"
    >
      <section
        ref="dialogRef"
        class="modal expert-picker"
        role="dialog"
        aria-modal="true"
        :aria-label="t('chat.expertPicker.title')"
        @click.stop
      >
        <header class="expert-picker__header">
          <h3>{{ t('chat.expertPicker.title') }}</h3>
          <button
            class="btn btn--icon btn--ghost"
            :aria-label="t('common.close')"
            @click="closeDialog"
          >
            <Icon name="x" :size="15" />
          </button>
        </header>

        <div class="expert-picker__search">
          <input
            v-model="query"
            type="text"
            :aria-label="t('chat.expertPicker.searchPlaceholder')"
            :placeholder="t('chat.expertPicker.searchPlaceholder')"
            autocomplete="off"
            @keydown.enter.prevent="loadRows"
          />
          <button
            type="button"
            class="btn btn--ghost"
            :disabled="loading"
            @click="loadRows"
          >
            <Icon name="search" :size="14" />
            {{ t('chat.expertPicker.searchAction') }}
          </button>
        </div>

        <p v-if="!canManage" class="expert-picker__note">{{ t('chat.expertPicker.guestNote') }}</p>
        <p v-if="loadError" class="expert-picker__error" role="alert">
          {{ t('chat.expertPicker.loadError') }}
          <button type="button" class="btn btn--ghost" @click="loadAll">{{ t('chat.expertPicker.retry') }}</button>
        </p>

        <div class="expert-picker__body" :aria-busy="loading">
          <LoadingSpinner v-if="loading" />
          <template v-else>
            <section v-if="expertRows.length" class="expert-picker__group">
              <h4 class="expert-picker__group-title">{{ t('chat.expertPicker.expertsGroup') }}</h4>
              <div role="listbox" :aria-label="t('chat.expertPicker.expertsGroup')">
                <button
                  v-for="row in expertRows"
                  :key="row.id"
                  type="button"
                  role="option"
                  class="expert-picker__entry"
                  :class="{ 'is-busy': busyId === row.id }"
                  :disabled="Boolean(busyId) && busyId !== row.id"
                  :aria-busy="busyId === row.id"
                  @click="chooseRow(row)"
                >
                  <Icon name="sparkles" :size="15" />
                  <span class="expert-picker__entry-name">{{ rowName(row) }}</span>
                  <span class="expert-picker__entry-state" :class="stateClass(row)">{{ stateLabel(row) }}</span>
                </button>
              </div>
            </section>
            <section v-if="teamRows.length" class="expert-picker__group">
              <h4 class="expert-picker__group-title">{{ t('chat.expertPicker.teamsGroup') }}</h4>
              <div role="listbox" :aria-label="t('chat.expertPicker.teamsGroup')">
                <button
                  v-for="row in teamRows"
                  :key="row.id"
                  type="button"
                  role="option"
                  class="expert-picker__entry"
                  :class="{ 'is-busy': busyId === row.id }"
                  :disabled="Boolean(busyId) && busyId !== row.id"
                  :aria-busy="busyId === row.id"
                  @click="chooseRow(row)"
                >
                  <Icon name="sparkles" :size="15" />
                  <span class="expert-picker__entry-name">{{ rowName(row) }}</span>
                  <span class="expert-picker__entry-state" :class="stateClass(row)">{{ stateLabel(row) }}</span>
                </button>
              </div>
            </section>
            <p v-if="!expertRows.length && !teamRows.length" class="expert-picker__empty">
              {{ t('chat.expertPicker.empty') }}
            </p>
          </template>
        </div>

        <footer class="expert-picker__footer">
          <button class="btn btn--ghost" @click="closeDialog">{{ t('common.cancel') }}</button>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Icon from '@/components/Icon.vue'
import LoadingSpinner from '@/components/LoadingSpinner.vue'
import { useDialogA11y } from '@/composables/useDialogA11y'
import { useToasts } from '@/composables/useToasts'
import { localizedListingTitle, useMarket } from '@/composables/market/useMarket'
import { useMarketInstallGate } from '@/composables/market/useMarketInstallGate'
import type { MarketSearchRow } from '@/types/market'

/**
 * Expert picker for the new-task composer (Q1 select-to-activate).
 *
 * Data comes only from the existing `market.search` (expert + team boards) and
 * `agents.list` (the live activated roster) — no new RPC method or HTTP endpoint.
 * Choosing an already-activated expert emits its agent id so the composer switches
 * the draft straight away. Choosing an unactivated local expert/team runs the
 * existing `market.install` activation through the shared risk gate first, then
 * emits the resulting agent id; a refusal/failure surfaces a toast and leaves the
 * dialog (and the composer input) usable. Activation stays on-demand: nothing is
 * pre-registered, and `market.install` is reused unchanged.
 */
const props = withDefaults(defineProps<{
  open: boolean
  enabled?: boolean
}>(), {
  enabled: true,
})

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'choose', agentId: string): void
}>()

const { t, te, locale } = useI18n()
const { pushToast } = useToasts()
const market = useMarket()

const dialogRef = ref<HTMLElement | null>(null)
const query = ref('')
const expertRows = ref<MarketSearchRow[]>([])
const teamRows = ref<MarketSearchRow[]>([])
const loading = ref(false)
const loadError = ref(false)
const busyId = ref('')

const isOpen = computed(() => props.open && props.enabled)
useDialogA11y(dialogRef, isOpen, () => emit('close'))

// Guests may still switch to an already-activated expert; only the local owner
// with install support can activate a new one (same gate as the market view).
const canManage = computed(() => market.installSupported.value && market.isLocalOwner.value)

function rowName(row: MarketSearchRow): string {
  return localizedListingTitle(row, String(locale.value)) || row.name || row.id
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
  const row = [...expertRows.value, ...teamRows.value].find(candidate => candidate.id === listingId)
  return row ? rowName(row) : listingId
}

const { installWithGate } = useMarketInstallGate({
  market,
  nameOf,
  riskLinesOf,
  onSuccess: () => market.refreshAgents(),
})

/**
 * Load both boards. `market.search` overwrites the single `rows` ref per call, so
 * each kind's rows are captured immediately after its own search. agents.list is
 * refreshed alongside so the activated badge reflects the live roster.
 */
async function loadRows(): Promise<void> {
  if (!market.searchSupported.value) return
  loading.value = true
  loadError.value = false
  try {
    const q = query.value.trim()
    await market.search(q, 'expert')
    expertRows.value = market.rows.value.slice()
    const expertError = market.searchError.value
    await market.search(q, 'team')
    teamRows.value = market.rows.value.slice()
    const teamError = market.searchError.value
    loadError.value = Boolean(expertError || teamError)
  } finally {
    loading.value = false
  }
}

async function loadAll(): Promise<void> {
  await Promise.all([market.refreshAgents(), loadRows()])
}

function closeDialog(): void {
  emit('close')
}

async function chooseRow(row: MarketSearchRow): Promise<void> {
  if (busyId.value) return
  if (isActivated(row)) {
    const target = market.conversationAgentId(row)
    if (target) {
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
    const target = market.conversationAgentId(row)
    if (target) emit('choose', target)
    else pushToast(t('market.chat.error.invalid'), { tone: 'danger' })
  } finally {
    busyId.value = ''
  }
}

watch(() => props.open, open => {
  if (open && props.enabled) {
    query.value = ''
    busyId.value = ''
    void loadAll()
  }
}, { immediate: true })
</script>

<style scoped>
.expert-picker {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  width: min(560px, calc(100vw - 2 * var(--sp-4)));
  max-height: min(70vh, 640px);
}

.expert-picker__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-2);
}

.expert-picker__header h3 {
  margin: 0;
  font-size: var(--fs-md);
  font-weight: 600;
  color: var(--text);
}

.expert-picker__search {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}

.expert-picker__search input {
  flex: 1;
  min-width: 0;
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
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.expert-picker__group {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
}

.expert-picker__group-title {
  margin: 0;
  font-size: var(--fs-xs);
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--text-muted);
}

.expert-picker__entry {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  width: 100%;
  padding: var(--sp-2) var(--sp-3);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-surface);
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

.expert-picker__entry > .icon:first-child {
  color: var(--accent);
  flex-shrink: 0;
}

.expert-picker__entry-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-sm);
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

.expert-picker__footer {
  display: flex;
  justify-content: flex-end;
  gap: var(--sp-2);
}
</style>
