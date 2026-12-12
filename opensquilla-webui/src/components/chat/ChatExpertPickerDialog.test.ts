// @vitest-environment happy-dom
import { createApp, nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import ChatExpertPickerDialog from '@/components/chat/ChatExpertPickerDialog.vue'
import dialogSource from '@/components/chat/ChatExpertPickerDialog.vue?raw'
import type { MarketSearchRow } from '@/types/market'

// Q1 expert picker: data comes only from market.search (expert + team) and
// agents.list; choosing an activated expert emits its agent id, choosing an
// unactivated local expert/team runs the shared install gate first. A refusal
// leaves the popover open and never emits. No new RPC method is introduced.
//
// Presentation is an anchored popover (product figure 2), not a centered modal:
// the panel is positioned from the trigger's viewport rect, carries an opaque
// surface and a light shadow, and offers search + one-line summaries plus a
// "summon more experts" hand-off to the market's expert board.

const state = vi.hoisted(() => ({
  market: null as any,
  installWithGate: vi.fn(),
  pushToast: vi.fn(),
  rowsByKind: { expert: [] as any[], team: [] as any[] },
  locale: null as any,
}))

const zhI18n = (name: string, summary: string) => ({ zh: { name, summary } })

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
    search: vi.fn(async (_q: string, kind: string) => {
      market.rows.value = (state.rowsByKind as any)[kind] ?? []
      market.searchError.value = null
    }),
    refreshAgents: vi.fn(async () => {}),
    isListingInstalled: vi.fn(() => false),
    conversationAgentId: vi.fn(() => ''),
    openInfo: vi.fn(),
  }
  state.market = market

  // Mirror the real helpers closely enough to assert locale behaviour: zh
  // variants read i18n.zh, everything else falls back to the base fields.
  const localeTag = (uiLocale: string | undefined) => (uiLocale?.startsWith('zh') ? 'zh' : 'en')
  return {
    useMarket: () => market,
    localizedListingTitle: (row: MarketSearchRow, uiLocale?: string) =>
      row.i18n?.[localeTag(uiLocale)]?.name || row.name || row.id,
    localizedListingField: (row: MarketSearchRow, field: string, uiLocale?: string) =>
      row.i18n?.[localeTag(uiLocale)]?.[field] || (row as unknown as Record<string, string>)[field] || '',
  }
})
vi.mock('@/composables/market/useMarketInstallGate', () => ({
  useMarketInstallGate: () => ({ installWithGate: state.installWithGate }),
}))
vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({ pushToast: state.pushToast }),
}))
vi.mock('@/composables/useDialogA11y', () => ({
  useDialogA11y: () => {},
}))
vi.mock('vue-i18n', async () => {
  const { ref } = await import('vue')
  state.locale = ref('en')
  return { useI18n: () => ({ t: (key: string) => key, te: () => true, locale: state.locale }) }
})

const expertRow: MarketSearchRow = {
  id: 'expert.demo.code-reviewer', kind: 'expert', name: 'Code Reviewer',
  summary: 'demo', tags: [], version: '1.0.0', adapter: 'local', installable: true,
}
const teamRow: MarketSearchRow = {
  id: 'team.demo.squad', kind: 'team', name: 'Demo Squad',
  summary: 'demo', tags: [], version: '1.0.0', adapter: 'local', installable: true,
}

let host: HTMLDivElement | null = null
let app: ReturnType<typeof createApp> | null = null
let chosen: string[] = []
let closed = 0
let browsed = 0

async function mountDialog(props: Record<string, unknown> = {}): Promise<HTMLDivElement> {
  host = document.createElement('div')
  document.body.appendChild(host)
  app = createApp(ChatExpertPickerDialog, {
    open: true,
    enabled: true,
    anchor: null,
    onChoose: (id: string) => chosen.push(id),
    onClose: () => { closed += 1 },
    onBrowse: () => { browsed += 1 },
    ...props,
  })
  app.mount(host)
  await settle()
  return host
}

async function settle(): Promise<void> {
  for (let i = 0; i < 4; i++) {
    // Timeout tests run on fake timers; a real setTimeout(0) would never fire.
    if (vi.isFakeTimers()) await vi.advanceTimersByTimeAsync(0)
    else await new Promise(resolve => setTimeout(resolve, 0))
    await nextTick()
  }
}

function click(el: Element): void {
  el.dispatchEvent(new MouseEvent('click', { bubbles: true }))
}

function type(input: Element, value: string): void {
  (input as HTMLInputElement).value = value
  input.dispatchEvent(new Event('input', { bubbles: true }))
}

/** Fixed-rect stub: happy-dom has no layout, so the anchor rect is injected. */
function stubAnchor(rect: { top: number, left: number, width: number, height: number }): HTMLButtonElement {
  const anchor = document.createElement('button')
  anchor.type = 'button'
  document.body.appendChild(anchor)
  const ctor: DOMRect = {
    x: rect.left, y: rect.top, width: rect.width, height: rect.height,
    top: rect.top, left: rect.left,
    right: rect.left + rect.width, bottom: rect.top + rect.height,
    toJSON: () => ({}),
  } as DOMRect
  anchor.getBoundingClientRect = () => ctor
  return anchor
}

function panel(): HTMLElement {
  return document.body.querySelector('.expert-picker') as HTMLElement
}

function entryNames(): string[] {
  return Array.from(document.body.querySelectorAll('.expert-picker__entry-name'))
    .map(node => node.textContent?.trim() ?? '')
}

beforeEach(() => {
  chosen = []
  closed = 0
  browsed = 0
  state.rowsByKind = { expert: [expertRow], team: [teamRow] }
  state.installWithGate.mockReset()
  state.pushToast.mockReset()
  state.market.search.mockClear()
  state.market.refreshAgents.mockClear()
  state.market.isListingInstalled.mockReset().mockReturnValue(false)
  state.market.conversationAgentId.mockReset().mockReturnValue('')
  state.market.installSupported.value = true
  state.market.isLocalOwner.value = true
  state.market.searchSupported.value = true
  state.locale.value = 'en'
})

afterEach(() => {
  app?.unmount()
  app = null
  host?.remove()
  host = null
  document.body.innerHTML = ''
})

describe('ChatExpertPickerDialog data source', () => {
  it('loads both boards via market.search and refreshes agents.list on open', async () => {
    await mountDialog()
    expect(state.market.search).toHaveBeenCalledWith('', 'expert')
    expect(state.market.search).toHaveBeenCalledWith('', 'team')
    expect(state.market.refreshAgents).toHaveBeenCalled()
    expect(document.body.textContent).toContain('Code Reviewer')
    expect(document.body.textContent).toContain('Demo Squad')
  })

  it('shows the empty state when neither board returns rows', async () => {
    state.rowsByKind = { expert: [], team: [] }
    await mountDialog()
    expect(document.body.querySelector('.expert-picker__empty')?.textContent).toContain('chat.expertPicker.empty')
  })

  it('renders nothing unless it is both open and enabled', async () => {
    await mountDialog({ open: false })
    expect(document.body.querySelector('.expert-picker')).toBeNull()
    app?.unmount()
    app = null
    await mountDialog({ open: true, enabled: false })
    expect(document.body.querySelector('.expert-picker')).toBeNull()
  })
})

describe('ChatExpertPickerDialog choose flow', () => {
  it('emits the agent id directly for an already-activated expert', async () => {
    state.market.isListingInstalled.mockReturnValue(true)
    state.market.conversationAgentId.mockReturnValue('agent-activated')
    await mountDialog()
    click(document.body.querySelector('.expert-picker__entry')!)
    await settle()
    expect(chosen).toEqual(['agent-activated'])
    expect(state.installWithGate).not.toHaveBeenCalled()
  })

  it('activates an unactivated local expert through the gate, then emits', async () => {
    state.market.isListingInstalled.mockReturnValue(false)
    state.installWithGate.mockResolvedValue(true)
    state.market.conversationAgentId.mockReturnValue('agent-new')
    await mountDialog()
    click(document.body.querySelector('.expert-picker__entry')!)
    await settle()
    expect(state.installWithGate).toHaveBeenCalledWith('expert.demo.code-reviewer')
    expect(chosen).toEqual(['agent-new'])
  })

  it('keeps the popover open and emits nothing when activation fails', async () => {
    state.market.isListingInstalled.mockReturnValue(false)
    state.installWithGate.mockResolvedValue(false)
    await mountDialog()
    click(document.body.querySelector('.expert-picker__entry')!)
    await settle()
    expect(chosen).toEqual([])
    expect(document.body.querySelector('.expert-picker')).toBeTruthy()
  })

  it('does not activate for a guest; surfaces the unavailable note instead', async () => {
    state.market.isLocalOwner.value = false
    state.market.isListingInstalled.mockReturnValue(false)
    await mountDialog()
    click(document.body.querySelector('.expert-picker__entry')!)
    await settle()
    expect(state.installWithGate).not.toHaveBeenCalled()
    expect(chosen).toEqual([])
    expect(state.pushToast).toHaveBeenCalledWith('chat.expertPicker.unavailable', { tone: 'info' })
  })

  it('still lets a guest switch to an already-activated expert', async () => {
    state.market.isLocalOwner.value = false
    state.market.isListingInstalled.mockReturnValue(true)
    state.market.conversationAgentId.mockReturnValue('agent-activated')
    await mountDialog()
    click(document.body.querySelector('.expert-picker__entry')!)
    await settle()
    expect(chosen).toEqual(['agent-activated'])
  })

  it('never offers an activation entry to a read-only guest', async () => {
    state.market.isLocalOwner.value = false
    state.market.installSupported.value = false
    await mountDialog()
    const states = Array.from(document.body.querySelectorAll('.expert-picker__entry-state'))
      .map(node => node.textContent?.trim())
    expect(states).toEqual(['chat.expertPicker.unavailable', 'chat.expertPicker.unavailable'])
    expect(document.body.querySelector('.expert-picker__note')?.textContent)
      .toContain('chat.expertPicker.guestNote')
  })
})

// Launch-window regression: market.search queues behind the session-stream ready
// gate (7s) plus the recovery retry (2s). The popover must never sit on an endless
// spinner over an empty list — a load that fails or never settles becomes a
// visible, retryable error.
describe('ChatExpertPickerDialog load failure visibility', () => {
  function loadErrorBanner(): Element | null {
    return document.body.querySelector('.expert-picker__error')
  }

  it('shows the retryable error when the search reports a failure instead of an empty list', async () => {
    state.market.search.mockImplementation(async (_q: string, kind: string) => {
      state.market.rows.value = []
      state.market.searchError.value = kind === 'expert' ? 'gateway offline' : null
    })
    await mountDialog()
    expect(loadErrorBanner()?.textContent).toContain('chat.expertPicker.loadError')
    expect(document.body.querySelector('[data-testid="expert-picker-retry"]')?.textContent)
      .toContain('chat.expertPicker.retry')
    expect(document.body.querySelector('.expert-picker__empty')).toBeFalsy()
  })

  it('turns a load that never settles into a visible error after the deadline', async () => {
    vi.useFakeTimers()
    try {
      state.market.search.mockImplementation(() => new Promise(() => {}))
      state.market.refreshAgents.mockImplementation(() => new Promise(() => {}))
      await mountDialog()
      expect(loadErrorBanner()).toBeFalsy()
      expect(document.body.querySelector('.expert-picker__body')?.getAttribute('aria-busy')).toBe('true')

      await vi.advanceTimersByTimeAsync(8_000)
      await nextTick()

      expect(loadErrorBanner()?.textContent).toContain('chat.expertPicker.loadError')
      expect(document.body.querySelector('[data-testid="expert-picker-retry"]')).toBeTruthy()
      expect(document.body.querySelector('.expert-picker__empty')).toBeFalsy()
      expect(document.body.querySelector('.expert-picker__body')?.getAttribute('aria-busy')).toBe('false')
    } finally {
      vi.useRealTimers()
    }
  })

  it('reloads both boards when retry is clicked after a timed-out load', async () => {
    vi.useFakeTimers()
    try {
      state.market.search.mockImplementation(() => new Promise(() => {}))
      state.market.refreshAgents.mockImplementation(() => new Promise(() => {}))
      await mountDialog()
      await vi.advanceTimersByTimeAsync(8_000)
      await nextTick()
      expect(loadErrorBanner()).toBeTruthy()

      state.market.search.mockImplementation(async (_q: string, kind: string) => {
        state.market.rows.value = (state.rowsByKind as any)[kind] ?? []
        state.market.searchError.value = null
      })
      state.market.refreshAgents.mockImplementation(async () => {})

      click(document.body.querySelector('[data-testid="expert-picker-retry"]')!)
      await settle()

      expect(loadErrorBanner()).toBeFalsy()
      expect(document.body.textContent).toContain('Code Reviewer')
      expect(document.body.textContent).toContain('Demo Squad')
      const expertSearches = state.market.search.mock.calls.filter(
        (call: unknown[]) => call[1] === 'expert',
      )
      expect(expertSearches).toHaveLength(2)
    } finally {
      vi.useRealTimers()
    }
  })
})

// Anchored-popover contract (product figure 2). The old implementation was a
// centered modal whose overlay relied on `display: grid; place-items: center`;
// the panel now gets an explicit fixed position from the trigger rect, so it can
// never fall back into static document flow.
describe('ChatExpertPickerDialog anchored popover geometry', () => {
  it('positions the fixed panel from the trigger rect and keeps it inside the viewport', async () => {
    const viewport = { width: window.innerWidth, height: window.innerHeight }
    const anchor = stubAnchor({ top: Math.round(viewport.height * 0.6), left: 24, width: 120, height: 36 })
    await mountDialog({ anchor })

    const el = panel()
    expect(el.style.position).toBe('fixed')
    const left = Number.parseFloat(el.style.left)
    const top = Number.parseFloat(el.style.top)
    const width = Number.parseFloat(el.style.width)
    const maxHeight = Number.parseFloat(el.style.maxHeight)
    expect(Number.isFinite(left)).toBe(true)
    expect(Number.isFinite(top)).toBe(true)

    // Anchored, not centered: the panel starts at the trigger's left edge (or is
    // clamped to the margin) and is not horizontally centred in the viewport.
    const expectedLeft = Math.min(Math.max(24, 8), Math.max(8, viewport.width - width - 8))
    expect(left).toBe(expectedLeft)
    expect(width).toBeLessThanOrEqual(400)
    expect(left + width).toBeLessThanOrEqual(viewport.width)
    expect(Math.abs(left - (viewport.width - width) / 2)).toBeGreaterThan(1)
    // Vertical clamp: the whole panel (height cap + 8px margin) fits the viewport.
    expect(top).toBeGreaterThanOrEqual(8)
    expect(top + maxHeight).toBeLessThanOrEqual(viewport.height - 8)
  })

  it('flips above the trigger when the space below is too tight', async () => {
    const viewport = { width: window.innerWidth, height: window.innerHeight }
    const anchorTop = Math.round(viewport.height * 0.75)
    const anchor = stubAnchor({ top: anchorTop, left: 40, width: 120, height: 36 })
    await mountDialog({ anchor })

    const el = panel()
    const top = Number.parseFloat(el.style.top)
    const maxHeight = Number.parseFloat(el.style.maxHeight)
    expect(top + maxHeight).toBeLessThanOrEqual(anchorTop)
  })

  it('stays viewport-fixed even without a trigger element', async () => {
    await mountDialog({ anchor: null })
    const el = panel()
    expect(el.style.position).toBe('fixed')
    const top = Number.parseFloat(el.style.top)
    const left = Number.parseFloat(el.style.left)
    expect(Number.isFinite(top)).toBe(true)
    expect(Number.isFinite(left)).toBe(true)
    expect(left).toBeGreaterThanOrEqual(0)
    expect(top).toBeGreaterThanOrEqual(0)
  })

  it('keeps the teleport → layer → panel hierarchy without a modal overlay', async () => {
    expect(dialogSource).toContain('<Teleport to="body">')
    await mountDialog()
    const layer = document.body.querySelector('.expert-picker-layer')
    expect(layer).toBeTruthy()
    expect(document.body.querySelector('.modal-overlay')).toBeNull()
    const el = panel()
    expect(el.parentElement).toBe(layer)
    expect(el.getAttribute('role')).toBe('dialog')
    // Non-modal popover: it is not a modal surface and must not claim to be.
    expect(el.getAttribute('aria-modal')).toBe('false')
    // Figure-2 layout: the search field is the top row of the panel.
    expect(el.firstElementChild?.classList.contains('expert-picker__search')).toBe(true)
  })

  it('closes on an outside click but not on a click inside the panel', async () => {
    await mountDialog()
    click(panel())
    await settle()
    expect(closed).toBe(0)
    click(document.body.querySelector('.expert-picker-layer')!)
    await settle()
    expect(closed).toBe(1)
  })
})

describe('ChatExpertPickerDialog search and footer hand-off', () => {
  it('filters the loaded rows locally by localized title and summary', async () => {
    state.rowsByKind = {
      expert: [{ ...expertRow, i18n: zhI18n('代码审查员', '按团队规范审查代码') }],
      team: [teamRow],
    }
    state.locale.value = 'zh-Hans'
    await mountDialog()
    expect(entryNames()).toEqual(['代码审查员', 'Demo Squad'])

    type(document.body.querySelector('.expert-picker__search input')!, 'squad')
    await settle()
    expect(entryNames()).toEqual(['Demo Squad'])

    type(document.body.querySelector('.expert-picker__search input')!, '代码审查')
    await settle()
    expect(entryNames()).toEqual(['代码审查员'])

    type(document.body.querySelector('.expert-picker__search input')!, 'zzz')
    await settle()
    expect(document.body.querySelector('.expert-picker__empty')?.textContent)
      .toContain('chat.expertPicker.noMatches')
  })

  it('emits browse for the "summon more experts" footer entry', async () => {
    await mountDialog()
    const browse = document.body.querySelector('[data-testid="expert-picker-browse-more"]')
    expect(browse?.textContent).toContain('chat.expertPicker.browseMore')
    click(browse!)
    await settle()
    expect(browsed).toBe(1)
    expect(chosen).toEqual([])
  })
})

describe('ChatExpertPickerDialog localized rendering (ADR 0005)', () => {
  const zhRow: MarketSearchRow = {
    ...expertRow,
    i18n: { zh: { name: '代码审查员', summary: '按团队规范审查代码' } },
  }

  it('renders the curated Chinese name and one-line summary under zh', async () => {
    state.rowsByKind = { expert: [zhRow], team: [] }
    state.locale.value = 'zh-Hans'
    await mountDialog()

    expect(entryNames()).toEqual(['代码审查员'])
    expect(document.body.querySelector('.expert-picker__entry-summary')?.textContent?.trim())
      .toBe('按团队规范审查代码')
  })

  it('falls back to the base name/summary for non-zh locales', async () => {
    state.rowsByKind = { expert: [zhRow], team: [] }
    state.locale.value = 'en'
    await mountDialog()

    expect(entryNames()).toEqual(['Code Reviewer'])
    expect(document.body.querySelector('.expert-picker__entry-summary')?.textContent?.trim())
      .toBe('demo')
  })
})

// Scoped-style regression: the popover layer/panel must carry their own rules.
// The old modal overlay leaned on `display: grid; place-items: center` and the
// shared `.modal` class; both made the picker a static document-flow block when
// the global stylesheet did not supply them.
describe('ChatExpertPickerDialog scoped popover styles', () => {
  function scopedStyleBlock(): string {
    return dialogSource.match(/<style scoped>([\s\S]*?)<\/style>/)?.[1] ?? ''
  }

  it('ships a scoped fixed layer rule that does not centre its child', () => {
    const styleBlock = scopedStyleBlock()
    expect(styleBlock).not.toBe('')
    const layerRule = styleBlock.match(/\.expert-picker-layer\s*\{[^}]*\}/)?.[0] ?? ''
    expect(layerRule).toContain('position: fixed')
    expect(layerRule).toContain('inset: 0')
    expect(layerRule).toContain('z-index: 1100')
    expect(layerRule).not.toContain('display: grid')
    expect(layerRule).not.toContain('place-items: center')
    // Negative control for the original static-flow defect: no centering layout
    // anywhere in this component's own styles.
    expect(styleBlock).not.toContain('place-items: center')
  })

  it('keeps the panel surface self-contained and fixed-positioned', () => {
    const styleBlock = scopedStyleBlock()
    const panelRule = styleBlock.match(/\.expert-picker\s*\{[^}]*\}/)?.[0] ?? ''
    expect(panelRule).toContain('position: fixed')
    expect(panelRule).toContain('background: var(--bg-surface)')
    expect(panelRule).toContain('border: 1px solid var(--border)')
    expect(panelRule).toContain('border-radius: var(--radius-modal)')
    expect(panelRule).toContain('box-shadow: var(--elev-3)')
    expect(panelRule).toContain('padding: var(--sp-4)')
  })

  it('computes its position instead of relying on a layout wrapper', () => {
    // Geometry lives in a pure module and the panel binds the computed style.
    expect(dialogSource).toContain(':style="panelStyle"')
    expect(dialogSource).toContain('computePickerPlacement')
  })

  it('keeps keyboard/accessibility wiring on the real dialog helper', () => {
    // Escape-to-close, Tab trapping and focus restore are delegated to the shared
    // a11y composable (mocked in this suite); the panel must keep using it.
    expect(dialogSource).toContain('useDialogA11y(dialogRef, isOpen')
    // Every row is a real button inside a listbox, so Tab reaches them.
    expect(dialogSource).toContain('role="listbox"')
    expect(dialogSource).toContain('role="option"')
    expect(dialogSource).toContain('data-testid="expert-picker-browse-more"')
  })
})
