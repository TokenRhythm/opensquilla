// @vitest-environment happy-dom
import { createApp, nextTick } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'

import ConfirmModal from './ConfirmModal.vue'
import confirmSource from './ConfirmModal.vue?raw'
import ChatExpertPickerDialog from './chat/ChatExpertPickerDialog.vue'
import pickerSource from './chat/ChatExpertPickerDialog.vue?raw'
import { useConfirm } from '@/composables/useConfirm'

// t2-f1 regression: the expert picker stays open while installWithGate's risk
// confirm is pending. Both teleport to <body>; the picker's anchor can land
// AFTER the confirm's, so an equal z-index (both were 1100) let the picker
// paint over the confirm and the user saw "click does nothing". The confirm
// overlay must therefore own a layer strictly above modals/drawers/menus.

vi.mock('@/composables/market/useMarket', async () => {
  const { ref } = await import('vue')
  const market = {
    searchSupported: ref(true),
    installSupported: ref(true),
    isLocalOwner: ref(true),
    rows: ref<any[]>([]),
    searchError: ref<string | null>(null),
    infoMeta: ref(null),
    infoListing: ref(null),
    busyByListing: ref({}),
    search: vi.fn(async () => {}),
    refreshAgents: vi.fn(async () => {}),
    isListingInstalled: vi.fn(() => false),
    conversationAgentId: vi.fn(() => ''),
    openInfo: vi.fn(),
  }
  return {
    useMarket: () => market,
    localizedListingTitle: (row: { name: string }) => row.name,
    localizedListingField: (row: Record<string, unknown>, field: string) =>
      typeof row[field] === 'string' ? (row[field] as string) : '',
  }
})
vi.mock('@/composables/market/useMarketInstallGate', () => ({
  useMarketInstallGate: () => ({ installWithGate: vi.fn() }),
}))
vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({ pushToast: vi.fn() }),
}))
vi.mock('@/composables/useDialogA11y', () => ({
  useDialogA11y: () => {},
}))
vi.mock('vue-i18n', async (importOriginal) => {
  // useConfirm imports @/i18n which calls createI18n — keep the real exports
  // and only stub useI18n so both dialogs render keys as-is.
  const actual = await importOriginal<typeof import('vue-i18n')>()
  const { ref } = await import('vue')
  return {
    ...actual,
    useI18n: () => ({ t: (key: string) => key, te: () => true, locale: ref('en') }),
  }
})

// Fixed-layer ladder measured across src (grep z-index): modal overlays 1100
// (ChatExpertPickerDialog, CronDeleteDialog, ProjectWorkspacePickerDialog, …),
// drawers 1200 (SkillsAddDrawer.vue:960, SandboxSetupDialog.vue:130), fixed
// dropdown menus 1300 (ControlSelect.vue:280 .control-select__menu).
const MODAL_LAYER = 1100
const DRAWER_LAYER = 1200
const DROPDOWN_MENU_LAYER = 1300

function ruleFor(source: string, selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const match = source.match(new RegExp(`${escaped}\\s*\\{[^}]*\\}`))
  expect(match, `scoped ${selector} rule must exist`).not.toBeNull()
  return match![0]
}

function overlayRule(source: string): string {
  return ruleFor(source, '.modal-overlay')
}

function pickerLayerRule(source: string): string {
  return ruleFor(source, '.expert-picker-layer')
}

function zIndex(rule: string): number {
  const match = rule.match(/z-index:\s*(\d+)/)
  expect(match, 'the layer rule must declare an explicit numeric z-index').not.toBeNull()
  return Number(match![1])
}

let confirmApp: ReturnType<typeof createApp> | null = null
let pickerApp: ReturnType<typeof createApp> | null = null

async function settle(): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await new Promise(resolve => setTimeout(resolve, 0))
    await nextTick()
  }
}

// Mount ConfirmModal FIRST and the picker SECOND so the picker's teleport
// anchor lands later in <body> — the adverse tree order from t2-f1 where an
// equal z-index would let the picker paint over the risk confirm.
async function mountConfirmThenPicker(): Promise<void> {
  const confirmHost = document.createElement('div')
  document.body.appendChild(confirmHost)
  confirmApp = createApp(ConfirmModal)
  confirmApp.mount(confirmHost)

  const pickerHost = document.createElement('div')
  document.body.appendChild(pickerHost)
  pickerApp = createApp(ChatExpertPickerDialog, {
    open: true,
    enabled: true,
    onChoose: () => {},
    onClose: () => {},
  })
  pickerApp.mount(pickerHost)
  await settle()
}

function bodyOverlays(): HTMLElement[] {
  return Array.from(document.body.children).filter(
    (el): el is HTMLElement =>
      el.classList.contains('modal-overlay') || el.classList.contains('expert-picker-layer'),
  )
}

afterEach(() => {
  useConfirm().resolveConfirm(false)
  pickerApp?.unmount()
  confirmApp?.unmount()
  pickerApp = null
  confirmApp = null
  document.body.innerHTML = ''
})

describe('ConfirmModal layer above the expert picker (t2-f1)', () => {
  it('lifts the confirm overlay above modal, drawer and dropdown-menu layers', () => {
    const confirmRule = overlayRule(confirmSource)
    expect(confirmRule).toMatch(/position:\s*fixed/)
    const confirmZ = zIndex(confirmRule)
    // The picker popover keeps the mandated modal layer as its teleported host.
    const pickerLayer = pickerLayerRule(pickerSource)
    expect(pickerLayer).toMatch(/position:\s*fixed/)
    expect(zIndex(pickerLayer)).toBe(MODAL_LAYER)
    expect(confirmZ).toBeGreaterThan(MODAL_LAYER)
    expect(confirmZ).toBeGreaterThan(DRAWER_LAYER)
    expect(confirmZ).toBeGreaterThan(DROPDOWN_MENU_LAYER)
  })

  it('keeps the risk confirm on top while the picker stays open (adverse teleport order)', async () => {
    await mountConfirmThenPicker()
    const pending = useConfirm().confirm({
      title: 'Install this expert?',
      body: 'The listing runs local code.',
      primaryLabel: 'Install anyway',
    })
    await settle()

    const overlays = bodyOverlays()
    expect(overlays).toHaveLength(2)
    const confirmOverlay = overlays.find(el => el.querySelector('#confirm-modal-title'))
    const pickerOverlay = overlays.find(el => el.querySelector('.expert-picker'))
    expect(confirmOverlay).toBeDefined()
    expect(pickerOverlay).toBeDefined()
    // Adverse tree order: the picker anchor is later in <body>, so z-index
    // alone must decide the stacking — and it favours the confirm.
    expect(overlays.indexOf(confirmOverlay!)).toBeLessThan(overlays.indexOf(pickerOverlay!))
    expect(zIndex(overlayRule(confirmSource))).toBeGreaterThan(zIndex(pickerLayerRule(pickerSource)))
    expect(confirmOverlay!.querySelector('#confirm-modal-title')?.textContent).toBe('Install this expert?')

    // The confirm action is reachable while the picker is still open.
    confirmOverlay!.querySelector<HTMLButtonElement>('.modal__primary')?.click()
    await expect(pending).resolves.toBe(true)
    await settle()
    // Resolving the confirm must not collaterally close the picker.
    expect(bodyOverlays().some(el => el.querySelector('.expert-picker'))).toBe(true)
  })

  it('cancelling the confirm via its overlay leaves the picker open', async () => {
    await mountConfirmThenPicker()
    const pending = useConfirm().confirm({
      title: 'Install this expert?',
      body: 'The listing runs local code.',
      primaryLabel: 'Install anyway',
    })
    await settle()

    const confirmOverlay = bodyOverlays().find(el => el.querySelector('#confirm-modal-title'))
    expect(confirmOverlay).toBeDefined()
    confirmOverlay!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await expect(pending).resolves.toBe(false)
    await settle()
    expect(bodyOverlays().some(el => el.querySelector('.expert-picker'))).toBe(true)
    expect(bodyOverlays().some(el => el.querySelector('#confirm-modal-title'))).toBe(false)
  })
})
