<template>
  <aside class="mk-sources" :aria-label="t('market.sources.title')">
    <header class="mk-sources__head">
      <h2 class="mk-sources__title">
        <Icon name="cloud" :size="14" />
        <span>{{ t('market.sources.title') }}</span>
      </h2>
      <button
        type="button"
        class="btn btn--ghost mk-sources__icon-btn"
        :disabled="busy"
        :aria-label="t('market.toolbar.refresh')"
        @click="emit('refresh')"
      >
        <Icon name="refresh" :size="14" />
      </button>
    </header>

    <p v-if="error" class="mk-sources__warning" role="status">{{ error }}</p>

    <ul v-if="sourceRows.length" class="mk-sources__list">
      <li v-for="row in sourceRows" :key="`${row.adapter}:${row.id}`" class="mk-sources__row">
        <span class="mk-sources__adapter">{{ adapterLabel(row.adapter) }}</span>
        <span class="mk-sources__id" :title="row.detail || row.id">{{ row.detail || row.id }}</span>
        <span
          class="mk-sources__state"
          :class="{
            'mk-sources__state--registered': row.registered,
            'mk-sources__state--available': !row.registered && row.available,
          }"
        >
          {{ stateLabel(row) }}
        </span>
      </li>
    </ul>
    <p v-else class="mk-sources__empty">{{ t('market.sources.empty') }}</p>

    <dl v-if="stamp" class="mk-sources__stamp">
      <div v-if="stamp.lastBuild">
        <dt>{{ t('market.sources.lastBuild') }}</dt>
        <dd>{{ stamp.lastBuild }}</dd>
      </div>
      <div v-if="typeof stamp.listings === 'number'">
        <dt>{{ t('market.sources.listings') }}</dt>
        <dd>{{ stamp.listings }}</dd>
      </div>
      <div v-if="stamp.catalogId">
        <dt>{{ t('market.sources.catalog') }}</dt>
        <dd class="mk-sources__mono">{{ stamp.catalogId }}</dd>
      </div>
    </dl>

    <section v-if="excludedEntries.length" aria-live="polite">
      <h3 class="mk-sources__build-title">{{ t('market.sources.excludedTitle') }}</h3>
      <ul class="mk-sources__excluded">
        <li v-for="entry in excludedEntries" :key="entry.reason" class="mk-sources__excluded-row">
          <span>{{ entry.reason }}</span>
          <span class="mk-sources__excluded-count">{{ entry.count }}</span>
        </li>
      </ul>
    </section>
    <p v-if="stamp?.failedSources?.length" class="mk-sources__failed">
      {{ t('market.toolbar.failedSources') }}: {{ stamp.failedSources.join(', ') }}
    </p>
  </aside>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import Icon from '@/components/Icon.vue'
import type { MarketIndexStamp, MarketSourceRow } from '@/types/market'

// Read-only sources sidebar: registration state and the last index build
// stamp. `market.index.build` deliberately stays CLI-only — the GUI never
// triggers a build.

const props = defineProps<{
  sourceRows: MarketSourceRow[]
  stamp: MarketIndexStamp | null
  error: string | null
  busy?: boolean
}>()

const emit = defineEmits<{
  (e: 'refresh'): void
}>()

const { t, te } = useI18n()

const excludedEntries = computed(() => {
  const table = props.stamp?.excluded ?? {}
  return Object.entries(table)
    .map(([reason, count]) => ({ reason, count: Number(count) || 0 }))
    .sort((a, b) => b.count - a.count || a.reason.localeCompare(b.reason))
})

function adapterLabel(adapter: string): string {
  const key = `market.adapter.${adapter}`
  return adapterLabelKnown(key, adapter)
}

// Same existence-check shape as MarketCard's kindLabel: te() probes the key,
// t() renders it; unknown adapters fall back to the raw name.
function adapterLabelKnown(key: string, fallback: string): string {
  return te(key) ? t(key) : fallback
}

function stateLabel(row: MarketSourceRow): string {
  if (row.registered) return t('market.sources.registered')
  if (row.available) return t('market.sources.available')
  return t('market.sources.unregistered')
}
</script>

<style scoped>
.mk-sources {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  width: 280px;
  padding: var(--sp-4);
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
}

.mk-sources__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-2);
}

.mk-sources__title {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  margin: 0;
  font-size: var(--fs-sm);
  font-weight: 600;
  color: var(--text);
}

.mk-sources__icon-btn {
  padding: var(--sp-1);
}

.mk-sources__warning {
  margin: 0;
  font-size: var(--fs-xs);
  color: var(--warn);
}

.mk-sources__list {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  margin: 0;
  padding: 0;
  list-style: none;
}

.mk-sources__row {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: var(--sp-2);
  font-size: var(--fs-xs);
}

.mk-sources__adapter {
  padding: 2px var(--sp-2);
  color: var(--text-muted);
  background: var(--bg-surface-2);
  border-radius: var(--radius-pill);
}

.mk-sources__id {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text);
}

.mk-sources__state {
  color: var(--text-dim);
}

.mk-sources__state--registered {
  color: var(--ok);
}

.mk-sources__state--available {
  color: var(--info);
}

.mk-sources__empty {
  margin: 0;
  font-size: var(--fs-xs);
  color: var(--text-dim);
}

.mk-sources__stamp {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  margin: 0;
  padding-top: var(--sp-2);
  border-top: 1px solid var(--hairline);
}

.mk-sources__stamp div {
  display: flex;
  justify-content: space-between;
  gap: var(--sp-2);
}

.mk-sources__stamp dt {
  font-size: var(--fs-xs);
  color: var(--text-dim);
}

.mk-sources__stamp dd {
  margin: 0;
  font-size: var(--fs-xs);
  color: var(--text-muted);
  text-align: right;
  overflow-wrap: anywhere;
}

.mk-sources__mono {
  font-family: var(--font-mono);
}

.mk-sources__build-title {
  margin: 0;
  font-size: var(--fs-xs);
  font-weight: 600;
  color: var(--text-muted);
}

.mk-sources__excluded {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
  font-size: var(--fs-xs);
  color: var(--text-muted);
}

.mk-sources__excluded-row {
  display: flex;
  justify-content: space-between;
  gap: var(--sp-2);
}

.mk-sources__excluded-count {
  color: var(--text);
}

.mk-sources__failed {
  margin: 0;
  font-size: var(--fs-xs);
  color: var(--danger);
}
</style>
