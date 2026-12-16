<template>
  <aside class="mk-drawer" role="dialog" aria-modal="false" :aria-label="t('market.drawer.title')">
    <header class="mk-drawer__head">
      <h2 class="mk-drawer__title">{{ displayName }}</h2>
      <span v-if="installed" class="mk-drawer__installed">
        <Icon name="check" :size="12" />
        <span>{{ t('market.list.installed') }}</span>
      </span>
      <button
        type="button"
        class="btn btn--ghost mk-drawer__close"
        :aria-label="t('market.drawer.close')"
        @click="emit('close')"
      >
        <Icon name="x" :size="16" />
      </button>
    </header>

    <div
      v-if="outdated"
      class="mk-drawer__outdated"
      role="status"
      data-testid="drawer-outdated"
    >
      <Icon name="refresh" :size="14" />
      <span>{{ t('market.list.outdated') }} — {{ outdatedTip }}</span>
    </div>

    <div v-if="loading" class="mk-drawer__loading">
      <LoadingSpinner />
    </div>
    <ErrorState v-else-if="error" :message="error" :on-retry="() => listingId && emit('retry', listingId)" />

    <template v-else-if="listing">
      <section class="mk-drawer__section">
        <p class="mk-drawer__summary">{{ displaySummary }}</p>
        <dl class="mk-drawer__meta">
          <div v-if="listing.kind">
            <dt>{{ t('market.list.kind') }}</dt>
            <dd>{{ kindLabel }}</dd>
          </div>
          <div v-if="listing.version">
            <dt>{{ t('market.drawer.version') }}</dt>
            <dd>{{ listing.version }}</dd>
          </div>
          <div>
            <dt>{{ t('market.drawer.license') }}</dt>
            <dd data-testid="drawer-license">{{ licenseDisplay }}</dd>
          </div>
        </dl>
        <ul v-if="listing.tags && listing.tags.length" class="mk-drawer__tags">
          <li v-for="tag in listing.tags" :key="tag" class="mk-drawer__tag">{{ tag }}</li>
        </ul>
      </section>

      <section
        v-if="teamMembers.length"
        class="mk-drawer__section"
        aria-labelledby="mk-team-title"
        data-testid="drawer-team-members"
      >
        <h3 id="mk-team-title" class="mk-drawer__section-title">
          <Icon name="agents" :size="14" />
          <span>{{ t('market.drawer.teamTitle', { count: teamMembers.length }) }}</span>
        </h3>
        <ul class="mk-drawer__members">
          <li v-for="member in teamMembers" :key="member.ref" class="mk-drawer__member">
            <span class="mk-drawer__member-name">{{ memberName(member) }}</span>
            <span v-if="member.role === 'lead'" class="mk-drawer__member-lead">{{ t('market.drawer.lead') }}</span>
            <span v-if="memberRole(member)" class="mk-drawer__member-role">{{ memberRole(member) }}</span>
          </li>
        </ul>
      </section>

      <section
        v-if="missingSkills.length"
        class="mk-drawer__section"
        aria-labelledby="mk-missing-title"
        data-testid="drawer-missing-skills"
      >
        <h3 id="mk-missing-title" class="mk-drawer__section-title mk-drawer__section-title--warn">
          <Icon name="info" :size="14" />
          <span>{{ t('market.drawer.missingSkillsTitle') }}</span>
        </h3>
        <p class="mk-drawer__missing-note">{{ t('market.drawer.missingSkillsNote') }}</p>
        <ul class="mk-drawer__missing">
          <li v-for="skill in missingSkills" :key="skill" class="mk-drawer__missing-item">{{ skill }}</li>
        </ul>
      </section>

      <p v-if="idCollisions.length" class="mk-drawer__collision" role="note" data-testid="drawer-id-collision">
        <Icon name="info" :size="12" />
        <span>{{ t('market.drawer.idCollision', { ids: idCollisions.join(', ') }) }}</span>
      </p>

      <section class="mk-drawer__section" aria-labelledby="mk-risk-title">
        <h3 id="mk-risk-title" class="mk-drawer__section-title">
          <Icon name="shield" :size="14" />
          <span>{{ t('market.drawer.riskTitle') }}</span>
        </h3>
        <ul v-if="markers.length" class="mk-drawer__risks">
          <li
            v-for="marker in markers"
            :key="marker"
            class="mk-drawer__risk"
            :class="`mk-drawer__risk--${riskMarkerTone(marker)}`"
            :title="t(`market.risk.${marker}`)"
          >
            <Icon :name="riskMarkerTone(marker) === 'danger' ? 'lock' : 'info'" :size="12" />
            <span>{{ t(`market.risk.${marker}`, marker) }}</span>
          </li>
        </ul>
        <p v-else class="mk-drawer__risk-none">{{ t('market.drawer.riskNone') }}</p>
      </section>

      <section v-if="resolution || listing.source" class="mk-drawer__section" aria-labelledby="mk-source-title">
        <h3 id="mk-source-title" class="mk-drawer__section-title">
          <Icon name="cloud" :size="14" />
          <span>{{ t('market.drawer.sourceTitle') }}</span>
        </h3>
        <dl class="mk-drawer__meta">
          <div v-if="adapter">
            <dt>{{ t('market.drawer.adapter') }}</dt>
            <dd>{{ adapter }}</dd>
          </div>
          <div v-if="identifier">
            <dt>{{ t('market.drawer.identifier') }}</dt>
            <dd class="mk-drawer__mono">{{ identifier }}</dd>
          </div>
          <div v-if="resolution?.revision">
            <dt>{{ t('market.drawer.revision') }}</dt>
            <dd class="mk-drawer__mono">{{ resolution.revision }}</dd>
          </div>
          <div v-if="resolution?.digest">
            <dt>{{ t('market.drawer.digest') }}</dt>
            <dd class="mk-drawer__mono">{{ resolution.digest }}</dd>
          </div>
        </dl>
        <a
          v-if="homepage"
          class="mk-drawer__homepage"
          :href="homepage"
          target="_blank"
          rel="noopener noreferrer"
        >
          <Icon name="externalLink" :size="12" />
          <span>{{ t('market.drawer.homepage') }}</span>
        </a>
      </section>

      <footer v-if="canInstall" class="mk-drawer__actions">
        <button
          v-if="installed && canChat"
          type="button"
          class="btn btn--primary mk-drawer__chat"
          :disabled="chatBusy || Boolean(busy)"
          :aria-busy="chatBusy"
          :title="t('market.list.chatTip')"
          @click="emit('chat', listing.id)"
        >
          <Icon name="chat-plus" :size="14" />
          <span>{{ chatBusy ? t('market.list.busyChat') : t('market.list.chat') }}</span>
        </button>
        <!-- Same action state machine as the card: uninstalled installs,
             installed only uninstalls ("update" replaces install while its pin
             moved upstream), a bundled skill is already present. -->
        <button
          v-if="showInstall"
          type="button"
          class="btn btn--primary mk-drawer__install"
          :disabled="Boolean(busy)"
          :aria-busy="busy === 'install'"
          @click="emit('install', listing.id)"
        >
          <Icon :name="outdated ? 'refresh' : 'download'" :size="14" />
          <span>{{ installLabel }}</span>
        </button>
        <button
          v-if="showUninstall"
          type="button"
          class="btn btn--ghost mk-drawer__uninstall"
          :disabled="Boolean(busy)"
          :aria-busy="busy === 'uninstall'"
          @click="emit('uninstall', listing.id)"
        >
          <Icon name="trash" :size="14" />
          <span>{{ busy === 'uninstall' ? t('market.list.busyUninstall') : t('market.list.uninstall') }}</span>
        </button>
        <span
          v-if="showBuiltinNote"
          class="mk-drawer__note"
          data-testid="drawer-builtin"
        >{{ t('market.list.builtinNote') }}</span>
        <span v-else-if="showInstallNote" class="mk-drawer__note">{{ t('market.list.notInstallable') }}</span>
      </footer>
    </template>
  </aside>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import Icon from '@/components/Icon.vue'
import ErrorState from '@/components/ErrorState.vue'
import LoadingSpinner from '@/components/LoadingSpinner.vue'
import { localizedListingField, localizedListingTitle, riskMarkerTone } from '@/composables/market/useMarket'
import {
  idCollisionsOf,
  missingSkillsOf,
  parseTeamMembers,
  type MarketTeamMember,
} from '@/composables/market/activation'
import type { MarketInfoMeta, MarketListingPayload, MarketOutdatedRow } from '@/types/market'

const props = defineProps<{
  listingId: string
  listing: MarketListingPayload | null
  meta: MarketInfoMeta | null
  loading: boolean
  error: string | null
  busy?: 'install' | 'uninstall' | null
  canInstall?: boolean
  /** This listing's market.outdated row when its pin moved upstream (ADR 0006). */
  outdated?: MarketOutdatedRow | null
  /** SPEC-008: expert/team activation state + chat entry. */
  installed?: boolean
  canChat?: boolean
  chatBusy?: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'retry', listingId: string): void
  (e: 'install', listingId: string): void
  (e: 'uninstall', listingId: string): void
  (e: 'chat', listingId: string): void
}>()

const { t, te, locale } = useI18n()

// Listing i18n map renders directly (ADR 0005): current UI locale first,
// base fields as the fallback.
const displayName = computed(() =>
  localizedListingTitle(props.listing, String(locale.value)) || props.listing?.id || '')
const displaySummary = computed(() =>
  localizedListingField(props.listing, 'summary', String(locale.value)))

// License display (t5): a real upstream license is shown verbatim; a missing,
// blank or explicitly "unknown" license shows the source-site/package-LICENSE
// disclaimer instead. The SkillHub read surface sends the literal "unknown"
// sentinel when the public API publishes no license (backend skillhub.py:
// `license_text or "unknown"`), so it maps to the disclaimer — the drawer never
// implies an upstream license or a commercial-use endorsement.
const licenseDisplay = computed(() => {
  const raw = String(props.listing?.license ?? '').trim()
  if (!raw || raw === 'unknown') return t('market.drawer.licenseUnknown')
  return raw
})

const kindLabel = computed(() => {
  const kind = String(props.listing?.kind ?? '')
  const key = `market.kind.${kind}`
  return kind ? (te(key) ? t(key) : kind) : ''
})

const markers = computed(() =>
  Array.isArray(props.meta?.riskMarkers) ? props.meta.riskMarkers : [])

const installable = computed(() =>
  props.meta ? props.meta.installable : Boolean(props.listing?.installable))

// The bundled source is in-repo ("bundled"): a bundled skill is already loaded
// by the skill loader, so the drawer never offers install/uninstall for it.
const isBundledSkill = computed(
  () => props.listing?.kind === 'skill' && adapter.value === 'bundled',
)
const showInstall = computed(() => (
  !isBundledSkill.value
  && Boolean(props.canInstall)
  && installable.value
  && (!props.installed || Boolean(props.outdated))
))
const showUninstall = computed(() => (
  !isBundledSkill.value && Boolean(props.canInstall) && Boolean(props.installed)
))
const showBuiltinNote = computed(() => isBundledSkill.value)
const showInstallNote = computed(
  () => !isBundledSkill.value && !installable.value,
)
const installLabel = computed(() => {
  if (props.busy === 'install') return t('market.list.busyInstall')
  return props.outdated ? t('market.list.update') : t('market.list.install')
})

const resolution = computed(() => props.meta?.sourceResolution ?? null)
const adapter = computed(() =>
  resolution.value?.source || String(props.listing?.source?.adapter ?? ''))
const identifier = computed(() =>
  resolution.value?.identifier || String(props.listing?.source?.identifier ?? ''))
const homepage = computed(() => {
  const value = String(props.listing?.source?.homepage ?? '')
  return value.startsWith('http://') || value.startsWith('https://') ? value : ''
})

// Same from→to wording the list card uses for its badge tooltip.
const outdatedTip = computed(() => {
  const row = props.outdated
  if (!row) return ''
  const from = row.installedVersion || row.installedDigest || row.installedRevision || '?'
  const to = row.indexVersion || row.indexDigest || row.indexRevision || '?'
  return t('market.list.outdatedTip', { from, to })
})

// SPEC-008 §3/§5/§8: roster preview, missing-skill marks and id-collision
// advisory all come from the info payload's `extra` — never fabricated.
const teamMembers = computed(() =>
  props.listing?.kind === 'team' ? parseTeamMembers(props.listing.extra?.members) : [])

const missingSkills = computed(() => missingSkillsOf(props.listing))
const idCollisions = computed(() => idCollisionsOf(props.listing))

function memberName(member: MarketTeamMember): string {
  // The wire carries a single display name (§3.1); fall back to the ref.
  return member.name || member.ref
}

function memberRole(member: MarketTeamMember): string {
  // Mirror the backend roster display (profession || role); labels are
  // source data shown verbatim, never invented translations.
  return member.profession || member.role
}
</script>

<style scoped>
.mk-drawer {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  padding: var(--sp-4);
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-panel);
  overflow-y: auto;
}

.mk-drawer__outdated {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-2) var(--sp-3);
  font-size: var(--fs-sm);
  color: var(--warn);
  background: color-mix(in srgb, var(--warn) 8%, var(--bg-surface));
  border: 1px solid color-mix(in srgb, var(--warn) 25%, var(--border));
  border-radius: var(--radius-card);
}

.mk-drawer__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--sp-2);
}

.mk-drawer__title {
  margin: 0;
  font-size: var(--fs-lg);
  font-weight: 600;
  color: var(--text);
}

.mk-drawer__loading {
  display: flex;
  justify-content: center;
  padding: var(--sp-6);
}

.mk-drawer__section {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.mk-drawer__section-title {
  display: flex;
  align-items: center;
  gap: var(--sp-1);
  margin: 0;
  font-size: var(--fs-sm);
  font-weight: 600;
  color: var(--text-muted);
  text-transform: uppercase;
  letter-spacing: 0.04em;
}

.mk-drawer__summary {
  margin: 0;
  font-size: var(--fs-sm);
  line-height: 1.6;
  color: var(--text);
}

.mk-drawer__meta {
  display: grid;
  gap: var(--sp-1);
  margin: 0;
}

.mk-drawer__meta > div {
  display: flex;
  gap: var(--sp-2);
  font-size: var(--fs-xs);
}

.mk-drawer__meta dt {
  min-width: 72px;
  color: var(--text-dim);
}

.mk-drawer__meta dd {
  margin: 0;
  color: var(--text-muted);
}

.mk-drawer__mono {
  font-family: var(--font-mono);
  word-break: break-all;
}

.mk-drawer__tags {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-1);
  margin: 0;
  padding: 0;
  list-style: none;
}

.mk-drawer__tag {
  padding: 0 var(--sp-2);
  font-size: var(--fs-xs);
  color: var(--text-dim);
  background: var(--bg-surface-2);
  border-radius: var(--radius-pill);
}

.mk-drawer__risks {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  margin: 0;
  padding: 0;
  list-style: none;
}

.mk-drawer__risk {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  padding: var(--sp-1) var(--sp-2);
  font-size: var(--fs-xs);
  border-radius: var(--radius-sm);
  border: 1px solid;
}

.mk-drawer__risk--warn {
  color: var(--warn);
  border-color: color-mix(in srgb, var(--warn) 45%, var(--border));
  background: color-mix(in srgb, var(--warn) 8%, var(--bg-surface));
}

.mk-drawer__risk--danger {
  color: var(--danger);
  border-color: color-mix(in srgb, var(--danger) 45%, var(--border));
  background: color-mix(in srgb, var(--danger) 8%, var(--bg-surface));
}

.mk-drawer__risk-none {
  margin: 0;
  font-size: var(--fs-xs);
  color: var(--ok);
}

.mk-drawer__homepage {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  font-size: var(--fs-xs);
  color: var(--accent);
  text-decoration: none;
  transition: color var(--transition);
}

.mk-drawer__homepage:hover {
  color: var(--accent-hover);
  text-decoration: underline;
}

.mk-drawer__actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-2);
  padding-top: var(--sp-2);
  border-top: 1px solid var(--hairline);
}

.mk-drawer__note {
  font-size: var(--fs-xs);
  color: var(--text-dim);
}

.mk-drawer__installed {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 1px var(--sp-2);
  font-size: var(--fs-xs);
  color: var(--ok);
  border: 1px solid color-mix(in srgb, var(--ok) 45%, var(--border));
  border-radius: var(--radius-pill);
  white-space: nowrap;
}

.mk-drawer__members {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  margin: 0;
  padding: 0;
  list-style: none;
}

.mk-drawer__member {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  font-size: var(--fs-sm);
}

.mk-drawer__member-name {
  color: var(--text);
}

.mk-drawer__member-lead {
  padding: 0 var(--sp-2);
  font-size: var(--fs-xs);
  color: var(--accent);
  border: 1px solid color-mix(in srgb, var(--accent) 40%, var(--border));
  border-radius: var(--radius-pill);
}

.mk-drawer__member-role {
  font-size: var(--fs-xs);
  color: var(--text-dim);
}

.mk-drawer__section-title--warn {
  color: var(--warn);
}

.mk-drawer__missing-note {
  margin: 0;
  font-size: var(--fs-xs);
  color: var(--text-muted);
}

.mk-drawer__missing {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-1);
  margin: 0;
  padding: 0;
  list-style: none;
}

.mk-drawer__missing-item {
  padding: 0 var(--sp-2);
  font-size: var(--fs-xs);
  font-family: var(--font-mono, monospace);
  color: var(--warn);
  background: color-mix(in srgb, var(--warn) 8%, var(--bg-surface));
  border: 1px solid color-mix(in srgb, var(--warn) 30%, var(--border));
  border-radius: var(--radius-pill);
}

.mk-drawer__collision {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  margin: 0;
  padding: var(--sp-2) var(--sp-3);
  font-size: var(--fs-xs);
  color: var(--warn);
  background: color-mix(in srgb, var(--warn) 8%, var(--bg-surface));
  border: 1px solid color-mix(in srgb, var(--warn) 25%, var(--border));
  border-radius: var(--radius-card);
}
</style>
