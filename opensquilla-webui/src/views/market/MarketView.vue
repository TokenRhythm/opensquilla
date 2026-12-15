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

    <!-- Three states, not two: a deep link mounts this view before the Gateway
         hello lands, and `supports()` answers false for both "not negotiated
         yet" and "no market surface". The spinner holds the first case; the
         notice is reserved for a connected Gateway that really lacks it. -->
    <div v-if="searchUnsupported" class="mk-notice" role="status">
      {{ t('market.view.unsupported') }}
    </div>

    <div
      v-else-if="searchNegotiating"
      class="mk-loading"
      role="status"
      aria-live="polite"
      data-testid="market-negotiating"
    >
      <LoadingSpinner />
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
              @activate="activateListing"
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
import { computed, inject, nextTick, onActivated, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import Icon from '@/components/Icon.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadingSpinner from '@/components/LoadingSpinner.vue'
import MarketCard from '@/components/market/MarketCard.vue'
import MarketInfoDrawer from '@/components/market/MarketInfoDrawer.vue'
import MarketSourcesPanel from '@/components/market/MarketSourcesPanel.vue'
import { localizedListingTitle, useMarket, type MarketRowRef } from '@/composables/market/useMarket'
import { useExpertRecentSummons } from '@/composables/chat/useExpertRecentSummons'
import { useMarketInstallGate } from '@/composables/market/useMarketInstallGate'
import {
  MARKET_CATEGORY_ALL,
  marketCategoryOptions,
  type MarketCategoryOption,
} from '@/composables/market/useMarketCategories'
import { useConfirm } from '@/composables/useConfirm'
import { useToasts } from '@/composables/useToasts'
import { GATEWAY_ACCESS_KEY } from '@/modules/gatewayAccess'
import type { MarketListingKind } from '@/types/market'

// Market panel: browse / search / detail / install / risk-confirm over the
// existing gateway `market.*` RPC surface — no new HTTP endpoints.
// SPEC-008: expert/team activation adds the installed badge, member preview,
// missing-skill marks and a "start chat" entry riding sessions.create.

const { t, te, locale } = useI18n()
const market = useMarket()
// The picker's recency view is the same durable roster the chat composer writes
// on summon: a market card/detail summon must land there too, otherwise the
// picker's "recently summoned" default list stays empty after a market summon.
const { recordSummon } = useExpertRecentSummons()
const { confirm } = useConfirm()
const { pushToast } = useToasts()
const router = useRouter()
const route = useRoute()

// The Gateway hello is what decides whether `market.search` exists. A deep link
// (direct navigation / reload on /market) renders this view before that
// handshake finishes, so `searchSupported` starts false for two very different
// reasons: "not negotiated yet — wait" and "this Gateway has no market.* surface
// — say so". The market Adapter seam carries no readiness flag of its own, so
// the app-level Gateway projection is the readiness authority: only a connected
// transport can answer `supports()` definitively. A host that does not provide
// the projection (tests, embedded surfaces) is treated as already settled, so
// `supports()` stays the single answer there.
const gatewayAccess = inject(GATEWAY_ACCESS_KEY, null)
const capabilitiesSettled = ref(
  gatewayAccess === null || gatewayAccess.availability === 'available',
)

/** Connected, still no `market.search`: the only case that may claim "unsupported". */
const searchUnsupported = computed(
  () => capabilitiesSettled.value && !market.searchSupported.value && !market.searched.value,
)

/** Handshake in flight: a spinner, never the misleading unsupported notice. */
const searchNegotiating = computed(
  () => !capabilitiesSettled.value && !market.searchSupported.value,
)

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

const boardKinds = new Set<MarketListingKind>(kindOptions.map(option => option.value))

/**
 * Board deep link: `/market?kind=team` preselects a board. The chat expert
 * picker's "summon more experts" footer entry routes to `/market?kind=expert`,
 * so the full catalogue opens on the right board instead of always on the
 * default one. Unknown/absent values keep the default board.
 */
function routeBoardKind(): MarketListingKind | null {
  const raw = route.query.kind
  const value = Array.isArray(raw) ? raw[0] : raw
  if (!value || !boardKinds.has(value as MarketListingKind)) return null
  return value as MarketListingKind
}

const requestedBoard = routeBoardKind()
if (requestedBoard) kind.value = requestedBoard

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
  // page. Skill tabs filter by the SkillHub official 13 categories (+91-Other,
  // no 90-Uncategorized bucket); expert/team tabs keep the 01-15 axis.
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

// One idempotent first load. Both entry points — the mount fast path and the
// capability watcher below — funnel here, so a handshake that flips
// `searchSupported` and Gateway availability in the same flush still searches
// exactly once instead of double-fetching or (the old bug) never fetching.
//
// The latch records a *successful* load. It used to be set before the request,
// so a first load that failed left the board empty until the user found the
// manual retry (a dead end on the deep-link path, where nothing re-fires). One
// transient failure now retries itself once, and a failure that survives both
// attempts releases the latch, so the error state's retry — or the next
// capability signal — can search again.
const searchBootstrapped = ref(false)
async function bootstrapSearch(): Promise<void> {
  if (searchBootstrapped.value || !market.searchSupported.value) return
  searchBootstrapped.value = true
  for (let attempt = 0; attempt < 2; attempt += 1) {
    await Promise.all([runSearch(), refreshSidebar()])
    if (!market.searchError.value) return
  }
  searchBootstrapped.value = false
}

watch(
  () => [market.searchSupported.value, gatewayAccess?.availability] as const,
  async ([supported, availability]) => {
    if (supported) {
      capabilitiesSettled.value = true
      await bootstrapSearch()
      return
    }
    // Still connecting: the handshake has not answered yet, keep the spinner.
    if (gatewayAccess !== null && availability !== 'available') return
    // Capabilities land with the same hello that flips availability to
    // `available`; give that batch one tick before declaring the method absent
    // for good, so a supported Gateway never flashes the unsupported notice.
    await nextTick()
    if (!market.searchSupported.value) capabilitiesSettled.value = true
  },
  { immediate: true, flush: 'post' },
)

onMounted(async () => {
  // The installed-badge cross-check reads the live agents.list roster, which
  // is a general gateway capability independent of the market.* surface. Refresh
  // it on every mount even when market capabilities negotiate late (the guard
  // below would otherwise skip it on a fresh navigation, leaving the persisted
  // activations without a live roster to verify against). refreshAgents awaits
  // rpc readiness internally, so calling it before the guard is safe.
  void market.refreshAgents()
  if (!market.searchSupported.value) return
  await bootstrapSearch()
})

/**
 * Apply a board deep link to an already-mounted view. `/market` is keep-alive,
 * so navigating back to it with a different `?kind=` must retarget the board
 * rather than keep whatever the user left selected. Before the first successful
 * load the board is adopted without a search (the pending bootstrap will run it
 * once); afterwards `selectKind` re-runs the search in the new scope and stays a
 * no-op when the board already matches, so activation never double-fetches.
 */
function applyRouteBoard(): void {
  const requested = routeBoardKind()
  if (!requested || requested === kind.value) return
  if (!searchBootstrapped.value) {
    kind.value = requested
    activeCategory.value = MARKET_CATEGORY_ALL
    return
  }
  selectKind(requested)
}

watch(() => route.query.kind, applyRouteBoard)
onActivated(applyRouteBoard)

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

/**
 * Installed state of a card/drawer row. The activation machine already owns
 * every kind-agnostic signal (session mark + registry lock snapshot) plus the
 * expert/team roster proof; this wrapper only keeps the legacy fallback for a
 * daemon that reports `market.outdated` rows without the `installed` snapshot
 * — an outdated row is installed by definition (that is what "outdated"
 * means). Uninstall availability derives from this single predicate, so a
 * snapshot-backed skill/plugin install is un-installable too.
 */
function isRowInstalled(row: { id: string, kind: string }): boolean {
  if (market.isListingInstalled(row)) return true
  return Boolean(market.installedByListing.value[row.id] ?? market.outdatedByListing.value[row.id])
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

// One risk-gated install flow shared with the chat composer's expert picker
// (useMarketInstallGate); the view supplies its own name/risk localization and
// post-success sidebar refresh. No second transport/transaction is introduced.
const { installWithGate } = useMarketInstallGate({
  market,
  nameOf: listingId => displayName(listingId, listingId),
  riskLinesOf: riskLines,
  onSuccess: refreshSidebar,
})

async function installListing(listingId: string): Promise<boolean> {
  return installWithGate(listingId)
}

/**
 * Q1 select-to-activate: a local expert/team card's primary action activates the
 * listing through the existing market.install flow, then opens a conversation
 * with the resulting agent. Activation failure leaves the card actionable and
 * surfaces the gate's danger toast; it never blocks the market surface.
 */
async function activateListing(listingId: string): Promise<void> {
  const activated = await installListing(listingId)
  if (activated) await chatListing(listingId)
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
  // The registry key is an installId, not the listing id: an up-to-date install
  // is absent from market.outdated, so the lock snapshot is the only place its
  // installId can come from. Only an outdated row still carries one as a
  // fallback for daemons that predate the snapshot.
  const installId = market.installedByListing.value[listingId]?.installId
    ?? market.outdatedByListing.value[listingId]?.installId
    ?? ''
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
  const listing = market.infoListing.value?.id === listingId ? market.infoListing.value : null
  const name = displayName(listingId, row?.name ?? listing?.name ?? listingId)
  const result = await market.startConversation({ id: listingId, kind }, name)
  if (result.ok) {
    // Same roster/key as the picker (`useExpertRecentSummons`), so a summon from
    // the market is visible under "recently summoned" on the next picker open.
    // Keep the base listing fields (not the localized title) in the record: the
    // picker re-localizes from `i18n`, and the chip's legacy fallback reads it.
    if (kind === 'expert' || kind === 'team') {
      // `market.info`'s raw payload is `unknown`-indexed; keep only a real boolean.
      const installable = row?.installable ?? listing?.installable
      recordSummon({
        id: listingId,
        kind,
        name: row?.name ?? listing?.name ?? name,
        summary: row?.summary ?? listing?.summary ?? '',
        installable: typeof installable === 'boolean' ? installable : true,
        ...(row?.i18n ?? listing?.i18n ? { i18n: row?.i18n ?? listing?.i18n } : {}),
      }, market.conversationAgentId({ id: listingId, kind }))
    }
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
