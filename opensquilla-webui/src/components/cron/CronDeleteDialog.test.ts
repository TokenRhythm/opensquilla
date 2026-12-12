// @vitest-environment happy-dom

import { createApp, h, nextTick, ref } from 'vue'
import { createI18n } from 'vue-i18n'
import { afterEach, describe, expect, it, vi } from 'vitest'
import CronDeleteDialog from './CronDeleteDialog.vue'
import dialogSource from './CronDeleteDialog.vue?raw'
import type { CronJob } from '@/types/cron'

// D7 overlay regression: the delete confirmation teleports to <body>, so it must
// carry its own scoped .modal-overlay rule (fixed, inset 0, z-index 1100, scrim,
// centered) plus the minimal .modal panel styles. CronView's unscoped .modal*
// rules only exist while that view's chunk is loaded; without a self-contained
// style block the overlay stayed position:static below the viewport — the dialog
// existed in the DOM but was never visible ("click does nothing").

const apps: ReturnType<typeof createApp>[] = []

afterEach(() => {
  while (apps.length) apps.pop()?.unmount()
  document.body.innerHTML = ''
})

function mountDialog(initialOpen = true) {
  const open = ref(initialOpen)
  const job = ref<CronJob | null>({ id: 'job-1', name: 'Nightly backup' })
  const cancel = vi.fn()
  const confirm = vi.fn()
  const host = document.createElement('div')
  document.body.appendChild(host)
  const app = createApp({
    setup: () => () => h(CronDeleteDialog, {
      open: open.value,
      job: job.value,
      onCancel: cancel,
      onConfirm: confirm,
    }),
  })
  app.use(createI18n({
    legacy: false,
    locale: 'en',
    missingWarn: false,
    fallbackWarn: false,
    messages: { en: {} },
  }))
  app.mount(host)
  apps.push(app)
  return { open, job, cancel, confirm }
}

function click(el: Element): void {
  el.dispatchEvent(new MouseEvent('click', { bubbles: true }))
}

describe('CronDeleteDialog scoped overlay regression', () => {
  function scopedStyleBlock(): string {
    return dialogSource.match(/<style scoped>([\s\S]*?)<\/style>/)?.[1] ?? ''
  }

  it('ships a scoped .modal-overlay rule fixed to the viewport with the shared scrim', () => {
    const styleBlock = scopedStyleBlock()
    expect(styleBlock).not.toBe('')
    const overlayRule = styleBlock.match(/\.modal-overlay\s*\{[^}]*\}/)?.[0] ?? ''
    expect(overlayRule).toContain('position: fixed')
    expect(overlayRule).toContain('inset: 0')
    expect(overlayRule).toContain('z-index: 1100')
    expect(overlayRule).toContain('display: grid')
    expect(overlayRule).toContain('place-items: center')
    expect(overlayRule).toContain('background: var(--scrim)')
  })

  it('ships the minimal .modal panel styles without depending on CronView globals', () => {
    const styleBlock = scopedStyleBlock()
    const panelRule = styleBlock.match(/\.modal\s*\{[^}]*\}/)?.[0] ?? ''
    expect(panelRule).toContain('background: var(--bg-surface)')
    expect(panelRule).toContain('border: 1px solid var(--border)')
    expect(panelRule).toContain('padding: var(--sp-5)')
    expect(styleBlock).toContain('.modal__title')
    expect(styleBlock).toContain('.modal__body')
    expect(styleBlock).toContain('.modal__footer')
  })

  it('keeps the teleport → overlay → panel hierarchy class names unchanged', () => {
    expect(dialogSource).toContain('<Teleport to="body">')
    expect(dialogSource).toContain('class="modal-overlay"')
    expect(dialogSource).toContain('class="modal"')
    expect(dialogSource).toContain('modal__title')
    expect(dialogSource).toContain('modal__body')
    expect(dialogSource).toContain('modal__footer')
  })
})

describe('CronDeleteDialog behavior', () => {
  it('teleports the overlay and panel into body when open', async () => {
    mountDialog()
    await nextTick()
    const overlay = document.body.querySelector('.modal-overlay')
    expect(overlay).toBeTruthy()
    const panel = overlay!.querySelector('.modal')
    expect(panel).toBeTruthy()
    expect(panel!.parentElement).toBe(overlay)
    expect(panel!.querySelector('.modal__title')?.textContent).toContain('cronSkills.deleteDialog.title')
    expect(panel!.querySelector('.modal__body')).toBeTruthy()
    expect(panel!.querySelector('.modal__footer')).toBeTruthy()
  })

  it('renders nothing while closed', async () => {
    mountDialog(false)
    await nextTick()
    expect(document.body.querySelector('.modal-overlay')).toBeFalsy()
  })

  it('removes the overlay when open flips to false', async () => {
    const { open } = mountDialog()
    await nextTick()
    expect(document.body.querySelector('.modal-overlay')).toBeTruthy()
    open.value = false
    // The modal Transition keeps the node through its leave phase; happy-dom
    // drives requestAnimationFrame on real timers, so poll instead of ticking.
    await vi.waitFor(() => {
      expect(document.body.querySelector('.modal-overlay')).toBeFalsy()
    })
  })

  it('emits cancel on overlay click but not on panel click', async () => {
    const { cancel } = mountDialog()
    await nextTick()
    const overlay = document.body.querySelector('.modal-overlay')!
    const panel = overlay.querySelector('.modal')!
    click(panel)
    expect(cancel).not.toHaveBeenCalled()
    click(overlay)
    expect(cancel).toHaveBeenCalledTimes(1)
  })

  it('emits confirm from the danger button and cancel from the ghost button', async () => {
    const { cancel, confirm } = mountDialog()
    await nextTick()
    const footer = document.body.querySelector('.modal__footer')!
    click(footer.querySelector('.btn--danger')!)
    expect(confirm).toHaveBeenCalledTimes(1)
    expect(cancel).not.toHaveBeenCalled()
    click(footer.querySelector('.btn--ghost')!)
    expect(cancel).toHaveBeenCalledTimes(1)
    expect(confirm).toHaveBeenCalledTimes(1)
  })
})