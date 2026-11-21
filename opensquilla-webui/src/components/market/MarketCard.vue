<template>
  <article class="mk-card" :data-listing-id="row.id">
    <button type="button" class="mk-card__head" :aria-label="displayName" @click="emit('open', row.id)">
      <span class="mk-card__title">{{ displayName }}</span>
      <span class="mk-card__badges">
        <span class="mk-card__kind" :class="`mk-card__kind--${row.kind}`">{{ kindLabel }}</span>
        <span v-if="version" class="mk-card__version">{{ version }}</span>
        <span
          v-if="outdated"
          class="mk-card__outdated"
          :title="outdatedTip"
        >{{ t('market.list.outdated') }}</span>
        <span
          v-if="installed"
          class="mk-card__installed"
          :title="t('market.list.installedTip')"
        >
          <Icon name="check" :size="11" />
          {{ t('market.list.installed') }}
        </span>
        <span
          v-if="(missingSkillCount ?? 0) > 0"
          class="mk-card__missing"
          :title="t('market.list.missingSkillsTip')"
        >{{ t('market.list.missingSkills', { count: missingSkillCount ?? 0 }) }}</span>
      </span>
    </button>
    <p class="mk-card__summary">{{ displaySummary }}</p>
    <ul v-if="row.tags && row.tags.length" class="mk-card__tags">
      <li v-for="tag in row.tags.slice(0, 6)" :key="tag" class="mk-card__tag">{{ tag }}</li>
    </ul>
    <footer class="mk-card__actions">
      <button
        v-if="installed && canChat"
        type="button"
        class="btn btn--primary mk-card__chat"
        :disabled="chatBusy || busy !== null"
        :aria-busy="chatBusy"
        :title="t('market.list.chatTip')"
        @click="emit('chat', row.id)"
      >
        <Icon name="chat-plus" :size="14" />
        <span>{{ chatBusy ? t('market.list.busyChat') : t('market.list.chat') }}</span>
      </button>
      <button
        v-if="row.installable && canInstall"
        type="button"
        class="btn btn--primary mk-card__install"
        :disabled="busy !== null"
        :aria-busy="busy === 'install'"
        @click="emit('install', row.id)"
      >
        <Icon name="download" :size="14" />
        <span>{{ busy === 'install' ? t('market.list.busyInstall') : t('market.list.install') }}</span>
      </button>
      <button
        v-if="canInstall"
        type="button"
        class="btn btn--ghost mk-card__uninstall"
        :disabled="busy !== null"
        :aria-busy="busy === 'uninstall'"
        :title="t('market.list.uninstallTip')"
        @click="emit('uninstall', row.id)"
      >
        <Icon name="trash" :size="14" />
        <span>{{ busy === 'uninstall' ? t('market.list.busyUninstall') : t('market.list.uninstall') }}</span>
      </button>
      <span v-if="!row.installable" class="mk-card__note">{{ t('market.list.notInstallable') }}</span>
      <button type="button" class="btn btn--ghost mk-card__details" @click="emit('open', row.id)">
        <Icon name="info" :size="14" />
        <span>{{ t('market.list.details') }}</span>
      </button>
    </footer>
  </article>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import Icon from '@/components/Icon.vue'
import { localizedListingField, localizedListingTitle } from '@/composables/market/useMarket'
import type { MarketOutdatedRow, MarketSearchRow } from '@/types/market'

const props = defineProps<{
  row: MarketSearchRow
  outdated?: MarketOutdatedRow | null
  busy?: 'install' | 'uninstall' | null
  canInstall?: boolean
  /** SPEC-008: expert/team activation state (agents.list / session install). */
  installed?: boolean
  /** Whether a chat target agent is known (team lead resolved). */
  canChat?: boolean
  chatBusy?: boolean
  missingSkillCount?: number
}>()

const emit = defineEmits<{
  (e: 'open', listingId: string): void
  (e: 'install', listingId: string): void
  (e: 'uninstall', listingId: string): void
  (e: 'chat', listingId: string): void
}>()

const { t, te, locale } = useI18n()

// ADR 0005: localize the card with the same helper as the info drawer so the
// zh name/summary render here, falling back to the base fields otherwise.
// Experts title by profession (direction/role); persona name is the fallback.
const displayName = computed(() => localizedListingTitle(props.row, String(locale.value)))
const displaySummary = computed(() => localizedListingField(props.row, 'summary', String(locale.value)))

const kindLabel = computed(() => {
  const key = `market.kind.${props.row.kind}`
  return te(key) ? t(key) : props.row.kind
})

const version = computed(() => props.row.version || '')

const outdatedTip = computed(() => {
  const row = props.outdated
  if (!row) return ''
  const from = row.installedVersion || row.installedDigest || row.installedRevision || '?'
  const to = row.indexVersion || row.indexDigest || row.indexRevision || '?'
  return t('market.list.outdatedTip', { from, to })
})
</script>

<style scoped>
.mk-card {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  padding: var(--sp-4);
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-card);
}

.mk-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-2);
  padding: 0;
  background: none;
  border: none;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.mk-card__title {
  font-size: var(--fs-md);
  font-weight: 600;
  color: var(--text);
}

.mk-card__head:hover .mk-card__title {
  color: var(--accent);
}

.mk-card__badges {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  flex-shrink: 0;
}

.mk-card__kind,
.mk-card__version,
.mk-card__outdated,
.mk-card__installed,
.mk-card__missing {
  padding: 1px var(--sp-2);
  font-size: var(--fs-xs);
  border-radius: var(--radius-pill);
  border: 1px solid var(--border);
  color: var(--text-muted);
  background: color-mix(in srgb, var(--text) 4%, var(--bg-surface));
}

.mk-card__kind--plugin {
  color: var(--info);
  border-color: color-mix(in srgb, var(--info) 40%, var(--border));
}

.mk-card__kind--skill {
  color: var(--ok);
  border-color: color-mix(in srgb, var(--ok) 40%, var(--border));
}

.mk-card__kind--expert {
  color: var(--accent);
  border-color: color-mix(in srgb, var(--accent) 40%, var(--border));
}

.mk-card__kind--team {
  color: var(--info);
  border-color: color-mix(in srgb, var(--info) 40%, var(--border));
}

.mk-card__installed {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  color: var(--ok);
  border-color: color-mix(in srgb, var(--ok) 45%, var(--border));
}

.mk-card__missing {
  color: var(--warn);
  border-color: color-mix(in srgb, var(--warn) 45%, var(--border));
}

.mk-card__outdated {
  color: var(--warn);
  border-color: color-mix(in srgb, var(--warn) 45%, var(--border));
}

.mk-card__summary {
  margin: 0;
  font-size: var(--fs-sm);
  line-height: 1.5;
  color: var(--text-muted);
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow: hidden;
}

.mk-card__tags {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-1);
  margin: 0;
  padding: 0;
  list-style: none;
}

.mk-card__tag {
  padding: 0 var(--sp-2);
  font-size: var(--fs-xs);
  color: var(--text-dim);
  background: var(--bg-surface-2);
  border-radius: var(--radius-pill);
}

.mk-card__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-2);
  margin-top: var(--sp-1);
}

.mk-card__note {
  font-size: var(--fs-xs);
  color: var(--text-dim);
}

.mk-card__details {
  margin-left: auto;
}
</style>
