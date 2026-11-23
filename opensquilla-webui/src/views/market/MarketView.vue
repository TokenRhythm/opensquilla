<template>
  <div class="mk-stage control-stage">
    <header class="mk-stage__header control-stage__header">
      <div class="mk-stage__title-block control-stage__title-block">
        <h1 class="mk-stage__title control-stage__title">{{ t('market.view.title') }}</h1>
        <p class="mk-stage__subtitle control-stage__subtitle">{{ t('market.view.subtitle') }}</p>
      </div>
      <div class="mk-stage__actions control-stage__actions">
        <div class="mk-search-wrap">
          <span class="mk-search-icon"><Icon name="search" :size="16" /></span>
          <input
            v-model="query"
            class="mk-search-input"
            type="search"
            :placeholder="t('market.view.searchPlaceholder')"
            autocomplete="off"
            :disabled="!market.searchSupported.value"
            @keydown.enter.prevent="runSearch"
          >
        </div>
        <div
          class="mk-kind-tabs"
          role="tablist"
          :aria-label="t('market.view.kindLabel')"
        >
          <button
            v-for="opt in kindOptions"
            :key="opt.value"
            type="button"
            role="tab"
            class="mk-kind-tabs__tab"
            :class="{ 'is-active': kind === opt.value }"
            :aria-selected="kind === opt.value"
            :disabled="!market.searchSupported.value"
            @click="selectKind(opt.value)"
          >
            {{ t(opt.labelKey) }}
          </button>
        </div>
        <button
          type="button"
          class="btn btn--ghost"
          :disabled="market.searchBusy.value || !market.searchSupported.value"
          :aria-busy="market.searchBusy.value"
          @click="runSearch"
        >
          <Icon name="refresh" :size="16" />
          <span>{{ t('market.view.search') }}</span>
        </button>
      </div>
    </header>

    <div v-if="!market.searchSupported.value" class="mk-notice" role="status">
      {{ t('market.view.unsupported') }}
    </div>

    <div v-else class="mk-body">
      <main class="mk-main">
        <!-- Banners live directly under .mk-main (full column width, outside
             the search-state v-if chain) so a re-render between the install
             confirm and the sidebar refresh cannot unmount them. -->
        <div
          v-if="outdatedCount > 0"
          class="mk-banner mk-banner--warn"
          role="status"
          data-testid="market-outdated-notice"
        >
          <Icon name="refresh" :size="14" />
          <span>{{ t('market.view.outdatedNotice', { count: outdatedCount }) }}</span>
        </div>
        <div
          v-else-if="market.hasSessionInstalls.value"
          class="mk-banner mk-banner--ok"
          role="status"
          data-testid="market-up-to-date"
        >
          <Icon name="check" :size="14" />
          <span>{{ t('market.view.outdatedUpToDate') }}</span>
        </div>
        <ErrorState
          v-if="market.searchError.value"
          :message="market.searchError.value"
          :on-retry="runSearch"
        />
        <div v-else-if="market.searchBusy.value" class="mk-loading" data-testid="market-loading">
          <LoadingSpinner />
        </div>
        <template v-else>
          <!-- Expert/team category axis, between the search row and the count
               row. Wraps instead of scrolling so 1024px keeps every chip
               reachable without covering the count line. -->
          <div
            v-if="showCategories"
            class="mk-categories"
            role="group"
            :aria-label="t('market.categories.label')"
            data-testid="market-categories"
          >
            <button
              v-for="option in categoryOptions"
              :key="option.code || 'all'"
              type="button"
              class="mk-categories__chip"
              :class="{ 'is-active': activeCategory === option.code }"
              :aria-pressed="activeCategory === option.code"
              :data-category="option.code"
              :disabled="!market.searchSupported.value"
              @click="selectCategory(option.code)"
            >
              {{ t(option.labelKey) }}
            </button>
          </div>
          <p v-if="displayedRows.length" class="mk-count" data-testid="market-count">
            {{ t('market.view.resultCount', { count: countValue }) }}
            <span v-if="market.searchPartial.value" class="mk-count__partial">{{ t('market.view.partial') }}</span>
          </p>
          <div v-if="displayedRows.length" class="mk-grid">
            <MarketCard
              v-for="row in displayedRows"
              :key="row.id"
              :row="row"
              :outdated="market.outdatedByListing.value[row.id] ?? null"
              :busy="market.busyByListing.value[row.id] ?? null"
              :can-install="canManage"
              :installed="market.isListingInstalled(row)"
              :can-chat="canManage && market.conversationAgentId(row) !== ''"
              :chat-busy="market.chatBusyByListing.value[row.id] ?? false"
              :missing-skill-count="market.missingSkillsFor(row).length"
              @open="openDetails"
              @install="installListing"
              @uninstall="uninstallListing"
              @chat="chatListing"
            />
          </div>
          <div v-else-if="market.searched.value" class="mk-empty">
            <Icon name="store" :size="28" />
            <p>{{ t('market.view.empty') }}</p>
            <p class="mk-empty__hint">{{ t('market.view.emptyHint') }}</p>
          </div>
        </template>
      </main>

      <MarketInfoDrawer
        v-if="selectedId"
        class="mk-detail"
        :listing-id="selectedId"
        :listing="market.infoListing.value"
        :meta="market.infoMeta.value"
        :outdated="market.outdatedByListing.value[selectedId] ?? null"
        :loading="market.infoLoading.value"
        :error="market.infoError.value"
        :busy="market.busyByListing.value[selectedId] ?? null"
        :can-install="canManage"
        :installed="selectedRow ? market.isListingInstalled(selectedRow) : false"
        :can-chat="canManage && (selectedRow ? market.conversationAgentId(selectedRow) !== '' : false)"
        :chat-busy="market.chatBusyByListing.value[selectedId] ?? false"
        @close="selectedId = ''"
        @retry="openDetails"
        @install="installListing"
        @uninstall="uninstallListing"
        @chat="chatListing"
      />

      <MarketSourcesPanel
        class="mk-sources-slot"
        :source-rows="market.sourceRows.value"
        :stamp="market.indexStamp.value"
        :error="market.sourcesError.value"
        :busy="market.sourcesBusy.value"
        @refresh="refreshSidebar"
      />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import Icon from '@/components/Icon.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadingSpinner from '@/components/LoadingSpinner.vue'
import MarketCard from '@/components/market/MarketCard.vue'
import MarketInfoDrawer from '@/components/market/MarketInfoDrawer.vue'
import MarketSourcesPanel from '@/components/market/MarketSourcesPanel.vue'
import { localizedListingTitle, useMarket, type MarketRowRef } from '@/composables/market/useMarket'
import {
  EXPERT_CATEGORY_ALL,
  EXPERT_CATEGORY_CODES,
  expertCategoryLabelKey,
  TEAM_CATEGORY_CODES,
} from '@/composables/market/useMarketCategories'
import { useConfirm } from '@/composables/useConfirm'
import { useToasts } from '@/composables/useToasts'

// Market panel: browse / search / detail / install / risk-confirm over the
// existing gateway `market.*` RPC surface — no new HTTP endpoints.
// SPEC-008: expert/team activation adds the installed badge, member preview,
// missing-skill marks and a "start chat" entry riding sessions.create.

const { t, te, locale } = useI18n()
const market = useMarket()
const { confirm } = useConfirm()
const { pushToast } = useToasts()
const router = useRouter()

const query = ref('')
const kind = ref('')
const selectedId = ref('')

// Segmented kind filter: mirrors the route-hub tab visuals but stays an
// in-view filter bound to the same `kind` ref — no route switching. "All" ('')
// remains the default so converting the old <select> loses no option.
const kindOptions = [
  { value: '', labelKey: 'market.view.kindAll' },
  { value: 'skill', labelKey: 'market.kind.skill' },
  { value: 'plugin', labelKey: 'market.kind.plugin' },
  { value: 'expert', labelKey: 'market.kind.expert' },
  { value: 'team', labelKey: 'market.kind.team' },
] as const

// Category filter: an expert/team-only axis served by the search itself. The
// codes are the index-time `extra.category` values, so the chip list is fixed
// while the counts stay server-reported (no fabricated categories).
const activeCategory = ref(EXPERT_CATEGORY_ALL)
const categoryCodes = computed<readonly string[]>(() => {
  if (kind.value === 'expert') return EXPERT_CATEGORY_CODES
  if (kind.value === 'team') return TEAM_CATEGORY_CODES
  return []
})
const showCategories = computed(() => categoryCodes.value.length > 0)
const categoryOptions = computed(() => [
  { code: EXPERT_CATEGORY_ALL, labelKey: 'market.categories.all' },
  ...categoryCodes.value.map(code => ({ code, labelKey: expertCategoryLabelKey(code) })),
])
// The server already filtered and capped this page; filtering it again here is
// what left a category empty whenever its members sorted past the cut.
const displayedRows = computed(() => market.rows.value)
const countValue = computed(() => (
  activeCategory.value
    ? market.searchTotal.value
    : market.searchTotal.value || displayedRows.value.length
))

function selectCategory(code: string): void {
  if (activeCategory.value === code) return
  activeCategory.value = code
  // Re-run through the server so the category is filtered before the page cap
  // and the count is the category's real total.
  void runSearch()
}

/**
 * Minimal {id, kind} reference for the open drawer: the search row when
 * present, else the info payload (the drawer can outlive a search change).
 */
const selectedRow = computed<MarketRowRef | null>(() => {
  const id = selectedId.value
  if (!id) return null
  const row = market.rows.value.find(candidate => candidate.id === id)
  if (row) return row
  const listing = market.infoListing.value
  return listing?.id === id ? { id, kind: listing.kind } : null
})

// Number of installed listings whose pinned artifact moved upstream (ADR 0006).
// market.outdated only inspects lockfile entries, so a non-zero count means
// updates exist for installs this gateway already registered.
const outdatedCount = computed(() => Object.keys(market.outdatedByListing.value).length)

// Guests never see install/uninstall affordances; the server-side UNAUTHORIZED
// refusal stays as the fallback message path.
const canManage = computed(
  () => market.installSupported.value && market.isLocalOwner.value,
)

async function runSearch(): Promise<void> {
  // The category rides the search so the server filters before it caps the
  // page; only the expert/team tabs ever set it.
  await market.search(query.value.trim(), kind.value, activeCategory.value)
}

/**
 * Select a kind tab and re-run the search. Faithful to the old <select>'s
 * @change: only fires when the value actually changes (no redundant search on
 * re-clicking the active tab). A category from the previous tab never leaks
 * into the new result set.
 */
function selectKind(value: string): void {
  if (kind.value === value) return
  kind.value = value
  activeCategory.value = EXPERT_CATEGORY_ALL
  void runSearch()
}

async function refreshSidebar(): Promise<void> {
  await Promise.all([market.refreshSources(), market.refreshOutdated()])
}

onMounted(async () => {
  // The installed-badge cross-check reads the live agents.list roster, which
  // is a general gateway capability independent of the market.* surface. Refresh
  // it on every mount even when market capabilities negotiate late (the guard
  // below would otherwise skip it on a fresh navigation, leaving the persisted
  // activations without a live roster to verify against). refreshAgents awaits
  // rpc readiness internally, so calling it before the guard is safe.
  void market.refreshAgents()
  if (!market.searchSupported.value) return
  await Promise.all([runSearch(), refreshSidebar()])
})

function openDetails(listingId: string): void {
  selectedId.value = listingId
  void market.openInfo(listingId)
}

/** Human-readable risk summary lines for the confirm dialog. */
function riskLines(listingId: string): string[] {
  const meta = market.infoMeta.value
  const listing = market.infoListing.value
  if (!listing || listing.id !== listingId || !meta?.riskMarkers?.length) return []
  return meta.riskMarkers.map(marker => {
    const key = `market.risk.${marker}`
    return te(key) ? t(key) : marker
  })
}

function displayName(listingId: string, fallback: string): string {
  const uiLocale = String(locale.value)
  const listing = market.infoListing.value
  // Prefer the open drawer payload only when it is this listing (avoid
  // cross-listing name bleed); search rows now carry i18n too (ADR 0005).
  if (listing?.id === listingId) {
    const localized = localizedListingTitle(listing, uiLocale)
    if (localized) return localized
  }
  const row = market.rows.value.find(candidate => candidate.id === listingId)
  const rowLocalized = localizedListingTitle(row, uiLocale)
  return rowLocalized || fallback
}

async function installListing(listingId: string): Promise<void> {
  const name = displayName(listingId, listingId)
  let result = await market.attemptInstall(listingId, false)
  if (!result) return
  if (result.needsConfirmation) {
    // CLI exit-3 semantics: the gate returns a result, not an error. Surface
    // the markers, then retry with confirmRisk only after an explicit OK.
    if (market.infoListing.value?.id !== listingId) await market.openInfo(listingId)
    const markers = riskLines(listingId)
    const bodyLines = markers.length
      ? markers.map(line => `• ${line}`).join('\n')
      : `• ${t('market.confirm.riskUnspecified')}`
    const accepted = await confirm({
      title: t('market.confirm.riskTitle', { name }),
      body: `${t('market.confirm.riskIntro')}\n${bodyLines}`,
      primaryLabel: t('market.confirm.riskAccept'),
      primaryClass: 'btn--primary',
    })
    if (!accepted) {
      pushToast(t('market.toast.installCancelled'), { tone: 'info' })
      return
    }
    result = await market.attemptInstall(listingId, true)
    if (!result) return
  }
  if (result.success) {
    pushToast(
      result.unchanged
        ? t('market.toast.installUnchanged', { name })
        : t('market.toast.installOk', { name }),
      { tone: 'ok' },
    )
    // SPEC-008 §5/§2: surface the activation's missing-skill marks and persona
    // warnings as their own toasts — the install itself still succeeded.
    const missing = (result.activation?.missingSkills ?? []).filter(skill => typeof skill === 'string')
    if (missing.length) {
      pushToast(t('market.toast.missingSkills', { name, skills: missing.join(', ') }), { tone: 'warn' })
    }
    const warnings = (result.activation?.personaWarnings ?? []).filter(warning => typeof warning === 'string')
    if (warnings.length) {
      pushToast(t('market.toast.personaWarnings', { name, warnings: warnings.join('; ') }), { tone: 'info' })
    }
    await refreshSidebar()
  } else {
    pushToast(result.message || t('market.toast.installFailed', { name }), { tone: 'danger' })
  }
}

/** Kind of a listing from the search rows, falling back to the open info payload. */
function listingKind(listingId: string): MarketRowRef['kind'] | null {
  const row = market.rows.value.find(candidate => candidate.id === listingId)
  if (row) return row.kind
  const listing = market.infoListing.value
  return listing?.id === listingId ? listing.kind : null
}

async function uninstallListing(listingId: string): Promise<void> {
  const name = displayName(listingId, listingId)
  // Uninstall is destructive: always double-confirm (hub removal + registry
  // unmount happen server-side). For expert/team listings SPEC-008 §7 makes
  // the agent deletion explicit — this is delete_agent, not a disable toggle.
  const kind = listingKind(listingId)
  const agentNote = kind === 'expert' || kind === 'team'
    ? `\n${t('market.confirm.uninstallAgentNote')}`
    : ''
  const accepted = await confirm({
    title: t('market.confirm.uninstallTitle'),
    body: `${t('market.confirm.uninstallBody', { name })}${agentNote}`,
    primaryLabel: t('market.confirm.uninstallAccept'),
  })
  if (!accepted) return
  const installId = market.outdatedByListing.value[listingId]?.installId ?? ''
  const result = await market.attemptUninstall(listingId, installId)
  if (!result) return
  if (result.success) {
    pushToast(t('market.toast.uninstallOk', { name }), { tone: 'ok' })
    await refreshSidebar()
  } else {
    pushToast(result.message || t('market.toast.uninstallFailed', { name }), { tone: 'danger' })
  }
}

/**
 * SPEC-008 §9 "start chat": create a fresh webchat session bound to the
 * listing's agent (the expert itself, or the team lead) and route to it.
 * Failures map the lifecycle's semantic code to a localized toast — e.g.
 * agent.not_found after an uninstall, or INTERNAL_ERROR "unavailable" when
 * the persona directory is missing.
 */
async function chatListing(listingId: string): Promise<void> {
  const kind = listingKind(listingId)
  if (!kind) return
  const row = market.rows.value.find(candidate => candidate.id === listingId)
  const name = displayName(listingId, row?.name ?? listingId)
  const result = await market.startConversation({ id: listingId, kind }, name)
  if (result.ok) {
    await router.push({ path: '/chat', query: { session: result.key } })
    return
  }
  pushToast(t(`market.chat.error.${result.code}`), { tone: 'danger' })
}
</script>

<style scoped>
.mk-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: start;
  gap: var(--sp-4);
}

.mk-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.mk-search-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
}

.mk-search-icon {
  position: absolute;
  left: var(--sp-2);
  display: inline-flex;
  color: var(--text-dim);
  pointer-events: none;
}

.mk-search-input {
  padding: var(--sp-2) var(--sp-3) var(--sp-2) var(--sp-6);
  min-width: 220px;
  font-size: var(--fs-sm);
  color: var(--text);
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-control);
  transition: border-color var(--transition);
}

.mk-search-input:focus {
  outline: none;
  border-color: var(--border-focus);
}

/* Segmented kind filter: visual mirror of RouteHubShell's tab bar
   (bg-surface-2 track + raised active pill), but an in-view filter, not routes.
   The parent .control-stage__actions wraps, so the bar drops to its own line
   when the search input + refresh button leave no room. */
.mk-kind-tabs {
  display: flex;
  gap: 2px;
  flex: 0 1 auto;
  min-width: 0;
  max-width: 100%;
  padding: 3px;
  background: var(--bg-surface-2);
  border-radius: var(--radius-control);
  overflow-x: auto;
  scrollbar-width: none;
}

.mk-kind-tabs::-webkit-scrollbar {
  display: none;
}

.mk-kind-tabs__tab {
  align-items: center;
  background: none;
  border: none;
  border-radius: var(--radius-sm);
  color: var(--text-muted);
  cursor: pointer;
  display: inline-flex;
  flex: 0 0 auto;
  font-size: var(--fs-sm);
  font-weight: 600;
  gap: 7px;
  padding: 6px 14px;
  white-space: nowrap;
}

.mk-kind-tabs__tab:hover:not(:disabled) {
  color: var(--text);
}

.mk-kind-tabs__tab.is-active {
  background: var(--bg-surface);
  box-shadow: var(--elev-1);
  color: var(--text);
}

.mk-kind-tabs__tab:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: -2px;
}

.mk-kind-tabs__tab:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

/* Narrow screens: equal-width tabs (mirrors route-hub--mobile-equal). */
@media (max-width: 768px) {
  .mk-kind-tabs {
    width: 100%;
  }

  .mk-kind-tabs__tab {
    flex: 1 1 0;
    justify-content: center;
    min-width: 0;
    min-height: 44px;
  }
}

.mk-notice {
  padding: var(--sp-4);
  font-size: var(--fs-sm);
  color: var(--text-muted);
  background: color-mix(in srgb, var(--warn) 8%, var(--bg-surface));
  border: 1px solid color-mix(in srgb, var(--warn) 25%, var(--border));
  border-radius: var(--radius-card);
}

.mk-loading {
  display: flex;
  justify-content: center;
  padding: var(--sp-6);
}

.mk-banner {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-2) var(--sp-3);
  font-size: var(--fs-sm);
  border: 1px solid var(--border);
  border-radius: var(--radius-card);
}

.mk-banner--warn {
  color: var(--warn);
  background: color-mix(in srgb, var(--warn) 8%, var(--bg-surface));
  border-color: color-mix(in srgb, var(--warn) 25%, var(--border));
}

.mk-banner--ok {
  color: var(--ok);
  background: color-mix(in srgb, var(--ok) 8%, var(--bg-surface));
  border-color: color-mix(in srgb, var(--ok) 25%, var(--border));
}

.mk-count {
  margin: 0;
  font-size: var(--fs-xs);
  color: var(--text-dim);
}

.mk-count__partial {
  margin-left: var(--sp-2);
  color: var(--warn);
}

/* Expert/team category axis: chips wrap onto extra lines instead of scrolling,
   so the count row below is never covered and every category stays reachable
   at the 1024px layout width. */
.mk-categories {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
  margin: 0 0 var(--sp-3);
}

.mk-categories__chip {
  background: var(--bg-surface-2);
  border: 1px solid var(--border);
  border-radius: var(--radius-pill);
  color: var(--text-muted);
  cursor: pointer;
  font-size: var(--fs-xs);
  font-weight: 600;
  line-height: 1.4;
  padding: 4px 12px;
  white-space: nowrap;
}

.mk-categories__chip:hover:not(:disabled) {
  color: var(--text);
}

.mk-categories__chip.is-active {
  background: color-mix(in srgb, var(--accent) 14%, var(--bg-surface));
  border-color: color-mix(in srgb, var(--accent) 45%, var(--border));
  color: var(--text);
}

.mk-categories__chip:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

.mk-categories__chip:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.mk-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: var(--sp-3);
}

.mk-detail {
  width: 360px;
  max-width: 100%;
  max-height: calc(100vh - 220px);
  position: sticky;
  top: var(--sp-4);
}

.mk-sources-slot {
  width: 280px;
  max-width: 100%;
}

.mk-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-8) var(--sp-4);
  color: var(--text-dim);
  text-align: center;
}

.mk-empty p {
  margin: 0;
  font-size: var(--fs-sm);
}

.mk-empty__hint {
  font-size: var(--fs-xs);
  color: var(--text-dim);
}

@media (max-width: 1100px) {
  .mk-body {
    grid-template-columns: minmax(0, 1fr);
  }

  .mk-detail,
  .mk-sources-slot {
    width: 100%;
    position: static;
    max-height: none;
  }
}
</style>
