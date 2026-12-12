<template>
  <Teleport to="body">
    <Transition name="modal">
      <div v-if="open" class="modal-overlay" @click="emit('cancel')">
        <div class="modal" @click.stop>
          <h3 class="modal__title">{{ t('cronSkills.deleteDialog.title') }}</h3>
          <div class="modal__body">
            <i18n-t keypath="cronSkills.deleteDialog.body" tag="p">
              <template #name><strong>{{ job?.name || job?.id }}</strong></template>
            </i18n-t>
          </div>
          <div class="modal__footer">
            <button class="btn btn--danger" @click="emit('confirm')">{{ t('cronSkills.deleteDialog.confirm') }}</button>
            <button class="btn btn--ghost" @click="emit('cancel')">{{ t('common.cancel') }}</button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import type { CronJob } from '@/types/cron'

const { t } = useI18n()

defineProps<{
  open: boolean
  job: CronJob | null
}>()

const emit = defineEmits<{
  cancel: []
  confirm: []
}>()
</script>

<style scoped>
/* Self-contained overlay + panel: CronView's unscoped .modal* rules only exist
   while that view's chunk is loaded, and the teleported dialog must not depend
   on them. Values mirror CronView's modal so the rendering stays identical. */
.modal-overlay {
  position: fixed;
  inset: 0;
  z-index: 1100;
  display: grid;
  place-items: center;
  padding: var(--sp-4);
  overflow-y: auto;
  background: var(--scrim);
}

.modal {
  width: 90%;
  max-width: 420px;
  padding: var(--sp-5);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--bg-surface);
}

.modal__title {
  margin: 0 0 var(--sp-3);
  font-size: var(--fs-md);
  font-weight: 600;
}

.modal__body {
  margin-bottom: var(--sp-4);
  color: var(--text-muted);
  font-size: var(--fs-sm);
  line-height: 1.5;
}

.modal__footer {
  display: flex;
  justify-content: flex-end;
  gap: var(--sp-3);
}

.modal-enter-active,
.modal-leave-active {
  transition: opacity var(--dur-base);
}

.modal-enter-from,
.modal-leave-to {
  opacity: 0;
}
</style>
