<template>
  <div class="mk-stage control-stage">
    <!-- Header is a scoped vertical stack: title row, search row (input
         stretched, refresh on the right), kind tabs on their own left-aligned
         row, category axis, count. It keeps the shared control-stage header
         classes for their page-top clearance but overrides the shared flex row
         and space-between, which pushed the tab bar into the top-right corner.
         No shared stylesheet is touched, so the other control views that use
         control-stage__actions keep their layout. -->
    <header class="mk-stage__header control-stage__header mk-header">
      <div class="mk-stage__title-block control-stage__title-block mk-header__title-row">
        <h1 class="mk-stage__title control-stage__title">{{ t('market.view.title') }}</h1>
        <p class="mk-stage__subtitle control-stage__subtitle">{{ t('market.view.subtitle') }}</p>
      </div>
      <div class="mk-header__search-row">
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
        <button
          type="button"
          class="btn btn--ghost mk-header__refresh"
          :disabled="market.searchBusy.value || !market.searchSupported.value"
          :aria-busy="market.searchBusy.value"
          @click="runSearch"
        >
          <Icon name="refresh" :size="16" />
          <span>{{ t('market.view.search') }}</span>
        </button>
      </div>
      <div class="mk-header__kind-row">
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
        <!-- The board is the primary axis, so the query's scope is stated in
             words next to it: searching never silently spans the other kinds. -->
        <span class="mk-scope-hint" data-testid="market-search-scope">
          {{ t('market.view.searchScopeHint', { scope: activeKindLabel }) }}
        </span>
      </div>
      <div
        v-if="showCategories"
        class="mk-categories mk-header__category-row"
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
          <span class="mk-categories__label">{{ categoryLabel(option) }}</span>
          <span
            v-if="option.count !== null"
            class="mk-categories__count"
            data-testid="market-category-count"
          >{{ option.count }}</span>
        </button>
      </div>
      <p v-if="showCount" class="mk-count" data-testid="market-count">
        {{ t('market.view.resultCount', { count: countValue }) }}
        <span v-if="market.searchPartial.value" class="mk-count__partial">{{ t('market.view.partial') }}</span>
      </p>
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
          <div v-if="displayedRows.length" class="mk-grid">
            <MarketCard
              v-for="row in displayedRows"
              :key="row.id"
              :row="row"
              :outdated="market.outdatedByListing.value[row.id] ?? null"
              :busy="market.busyByListing.value[row.id] ?? null"
              :can-install="canManage"
              :installed="isRowInstalled(row)"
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
            <!-- A plug-in tab with nothing to show is a registration gap, not a
                 search miss: say where plug-ins come from instead of implying
                 the query was wrong. -->
            <p
              v-if="kind === 'plugin'"
              class="mk-empty__hint mk-empty__hint--source"
              data-testid="market-plugin-empty-hint"
            >{{ t('market.view.pluginEmptyHint') }}</p>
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
        :installed="selectedRow ? isRowInstalled(selectedRow) : false"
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
  MARKET_CATEGORY_ALL,
  marketCategoryOptions,
  type MarketCategoryOption,
} from '@/composables/market/useMarketCategories'
import { useConfirm } from '@/composables/useConfirm'
import { useToasts } from '@/composables/useToasts'
import type { MarketListingKind } from '@/types/market'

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
// Board-first information architecture: the market has exactly four boards,
// one per kind, and a workspace always starts on the expert board. There is no
// mixed "all kinds" page — that page is what made skills and experts look like
// the same catalogue.
const kind = ref<MarketListingKind>('expert')
const selectedId = ref('')

// The four kind boards, in product order (专家 / 专家团 / 技能 / 插件). Each
// value is also the `kind` parameter of market.search, so a board is a real
// server-side scope, never a client-side re-slice of another page.
const kindOptions = [
  { value: 'expert', labelKey: 'market.kind.expert' },
  { value: 'team', labelKey: 'market.kind.team' },
  { value: 'skill', labelKey: 'market.kind.skill' },
  { value: 'plugin', labelKey: 'market.kind.plugin' },
] as const satisfies ReadonlyArray<{ value: MarketListingKind, labelKey: string }>

/** Localized board name for the search-scope hint and screen readers. */
const activeKindLabel = computed(() => {
  const key = `market.kind.${kind.value}`
  return te(key) ? t(key) : kind.value
})

// Category axis: driven entirely by the `categories` facet of the search
// response, i.e. the index-time `extra.category` counts the server computed
// inside the searched kind before the category filter and the page cap. There
// is no client-side code table and no slice, so every kind that carries
// categories gets an axis and a kind whose catalog has none (plug-ins, and any
// skill index built before categories existed) simply has no axis.
const activeCategory = ref(MARKET_CATEGORY_ALL)
const showCategories = computed(() => (
  !market.searchBusy.value
  && !market.searchError.value
  && market.searchCategories.value.length > 0
))
const categoryOptions = computed(() => marketCategoryOptions(market.searchCategories.value))

/**
 * Chip text: the localized `market.category.<code>` label when this build has
 * one, else the raw code. A new index category must stay usable before the
 * console is translated for it, so the fallback is the code itself — never an
 * empty chip and never a raw i18n key.
 */
function categoryLabel(option: MarketCategoryOption): string {
  if (!option.code) return t(option.labelKey)
  return te(option.labelKey) ? t(option.labelKey) : option.code
}
// The server already filtered and capped this page; filtering it again here is
// what left a category empty whenever its members sorted past the cut.
const displayedRows = computed(() => market.rows.value)
// The count row closes the header stack. Same rules as before: nothing while a
// search is in flight or failed, and nothing for an empty result set.
const showCount = computed(() => (
  !market.searchBusy.value
  && !market.searchError.value
  && displayedRows.value.length > 0
))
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
 * Select a board and re-run the search inside it. Only fires when the board
 * actually changes (no redundant search on re-clicking the active tab). A
 * category from the previous board never leaks into the new result set; the
 * typed query is deliberately kept, because the scope hint now says which
 * board it will be applied to.
 */
function selectKind(value: MarketListingKind): void {
  if (kind.value === value) return
  kind.value = value
  activeCategory.value = MARKET_CATEGORY_ALL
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

/** Installed state of a card/drawer row.

Expert/team activations are proven by the live roster; a row listed by
market.outdated is installed by definition (that is what "outdated" means),
even when its kind registers no agent (skill/plugin). An uninstalled row never
shows uninstall — the state machine the panel offers is derived here.
*/
function isRowInstalled(row: { id: string, kind: string }): boolean {
  if (market.isListingInstalled(row)) return true
  return Boolean(market.outdatedByListing.value[row.id])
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

/* Header stack: the shared control-stage header is a flex row with
   space-between, which parked everything after the title in the top-right
   corner. This view needs its own rows at full content width, so override the
   row on the scoped class only. The shared stylesheet stays untouched: every
   other control view keeps the row layout it was designed around. */
.mk-header {
  align-items: stretch;
  flex-direction: column;
  gap: var(--sp-3);
  justify-content: flex-start;
}

.mk-header__title-row {
  width: 100%;
}

.mk-header__search-row {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  width: 100%;
}

.mk-header__kind-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-2);
  justify-content: flex-start;
  min-width: 0;
  width: 100%;
}

/* Scope line for the search: names the board the query runs in. It sits beside
   the board tabs (not inside the search row) so the tab row stays a pure
   control cluster, and wraps under them at narrow widths. */
.mk-scope-hint {
  margin-left: auto;
  font-size: var(--fs-xs);
  color: var(--text-dim);
  white-space: nowrap;
}

@media (max-width: 640px) {
  .mk-scope-hint {
    margin-left: 0;
  }
}

.mk-search-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
}

.mk-header__search-row .mk-search-wrap {
  flex: 1 1 auto;
  min-width: 0;
}

.mk-header__refresh {
  flex: 0 0 auto;
}

.mk-search-icon {
  position: absolute;
  left: var(--sp-2);
  display: inline-flex;
  color: var(--text-dim);
  pointer-events: none;
}

.mk-search-input {
  width: 100%;
  min-width: 0;
  padding: var(--sp-2) var(--sp-3) var(--sp-2) var(--sp-6);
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
   It sits in its own left-aligned header row (mk-header__kind-row) so the tabs
   never drift into a right-hand cluster at wide widths. */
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

/* Category axis: the chip row is part of the header stack. Chips wrap onto
   extra lines instead of scrolling, so every category stays reachable at the
   1024px layout width and the count row that follows is never covered (it is a
   sibling line, not an overlay). */
.mk-categories {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
  width: 100%;
}

.mk-categories__chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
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

/* Facet count: the row count the server reported for this category, so the chip
   shows what selecting it will actually return. */
.mk-categories__count {
  color: var(--text-dim);
  font-variant-numeric: tabular-nums;
  font-weight: 500;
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

.mk-empty__hint--source {
  max-width: 42ch;
  text-align: center;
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
