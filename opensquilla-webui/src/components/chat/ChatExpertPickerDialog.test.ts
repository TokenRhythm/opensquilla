// @vitest-environment happy-dom
import { createApp, nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import ChatExpertPickerDialog from '@/components/chat/ChatExpertPickerDialog.vue'
import dialogSource from '@/components/chat/ChatExpertPickerDialog.vue?raw'
import {
  MAX_RECENT_SUMMONS,
  RECENT_SUMMONS_STORAGE_KEY,
  type RecentSummon,
} from '@/composables/chat/useExpertRecentSummons'
import type { MarketSearchRow } from '@/types/market'

// Q1/r9 expert picker. Default (empty query) = the caller's recent summons only,
// no marketplace round trip; a fresh profile shows an explicit empty state with
// zero rows. A non-empty query switches to the existing market.search path
// (expert + team boards, debounce or Enter, 8s deadline with a visible retry)
// and clearing the field returns to the recency list. Choosing an activated
// expert emits its agent id and records the summon; choosing an unactivated
// local expert/team runs the shared install gate first. No new RPC method.
//
// Presentation is an anchored popover (product figure 2), not a centered modal.
// r9 merges the search field and the "summon more experts" hand-off into one row,
// drops the redundant cancel button and tightens the row rhythm, so the same
// outer panel shows more rows.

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

const expertRecent: RecentSummon = {
  id: expertRow.id, kind: 'expert', name: expertRow.name, summary: expertRow.summary,
  installable: true, agentId: 'agent-code-reviewer',
}
const teamRecent: RecentSummon = {
  id: teamRow.id, kind: 'team', name: teamRow.name, summary: teamRow.summary,
  installable: true, agentId: 'agent-team-lead',
}

let host: HTMLDivElement | null = null
let app: ReturnType<typeof createApp> | null = null
let chosen: string[] = []
let closed = 0
let browsed = 0

/** Seed the durable recency roster exactly as a previous session would have. */
function seedRecents(entries: RecentSummon[]): void {
  localStorage.setItem(RECENT_SUMMONS_STORAGE_KEY, JSON.stringify(entries))
}

function storedRecents(): RecentSummon[] {
  const raw = localStorage.getItem(RECENT_SUMMONS_STORAGE_KEY)
  return raw ? JSON.parse(raw) as RecentSummon[] : []
}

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

async function unmountDialog(): Promise<void> {
  app?.unmount()
  app = null
  host?.remove()
  host = null
  document.body.innerHTML = ''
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

function pressEnter(input: Element): void {
  input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
}

function searchInput(): Element {
  return document.body.querySelector('.expert-picker__search input')!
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

function entryStates(): string[] {
  return Array.from(document.body.querySelectorAll('.expert-picker__entry-state'))
    .map(node => node.textContent?.trim() ?? '')
}

beforeEach(() => {
  chosen = []
  closed = 0
  browsed = 0
  localStorage.clear()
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

afterEach(async () => {
  await unmountDialog()
  localStorage.clear()
  vi.useRealTimers()
})

describe('ChatExpertPickerDialog default recency view', () => {
  it('opens on the recent summons and never searches the catalog', async () => {
    seedRecents([teamRecent, expertRecent])
    await mountDialog()

    expect(state.market.search).not.toHaveBeenCalled()
    expect(state.market.refreshAgents).toHaveBeenCalled()
    // Recency order wins: experts and teams are interleaved by summon time, and
    // the empty query never reintroduces the full directory.
    expect(entryNames()).toEqual(['Demo Squad', 'Code Reviewer'])
    expect(document.body.querySelector('.expert-picker__group-title')?.textContent)
      .toContain('chat.expertPicker.recentGroup')
  })

  it('shows an explicit empty state with zero rows for a fresh profile', async () => {
    await mountDialog()

    expect(document.body.querySelector('.expert-picker__empty')?.textContent)
      .toContain('chat.expertPicker.empty')
    expect(entryNames()).toEqual([])
    expect(state.market.search).not.toHaveBeenCalled()
  })

  it('degrades a corrupted roster to the empty state instead of crashing', async () => {
    localStorage.setItem(RECENT_SUMMONS_STORAGE_KEY, '{not json')
    await mountDialog()

    expect(document.body.querySelector('.expert-picker')?.textContent).toContain('chat.expertPicker.empty')
    expect(entryNames()).toEqual([])
    expect(state.market.search).not.toHaveBeenCalled()
  })

  it('renders nothing unless it is both open and enabled', async () => {
    await mountDialog({ open: false })
    expect(document.body.querySelector('.expert-picker')).toBeNull()
    await unmountDialog()
    await mountDialog({ open: true, enabled: false })
    expect(document.body.querySelector('.expert-picker')).toBeNull()
  })
})

describe('ChatExpertPickerDialog choose flow from the recency list', () => {
  it('emits the agent id directly for an already-activated expert and records it', async () => {
    seedRecents([teamRecent, expertRecent])
    state.market.isListingInstalled.mockReturnValue(true)
    state.market.conversationAgentId.mockReturnValue('agent-activated')
    await mountDialog()

    click(document.body.querySelectorAll('.expert-picker__entry')[1]!)
    await settle()

    expect(chosen).toEqual(['agent-activated'])
    expect(state.installWithGate).not.toHaveBeenCalled()
    const stored = storedRecents()
    expect(stored[0]?.id).toBe(expertRow.id)
    expect(stored[0]?.agentId).toBe('agent-activated')
    expect(stored).toHaveLength(2)
  })

  it('activates an unactivated local expert through the gate, then emits and records', async () => {
    seedRecents([expertRecent])
    state.market.isListingInstalled.mockReturnValue(false)
    state.installWithGate.mockResolvedValue(true)
    state.market.conversationAgentId.mockReturnValue('agent-new')
    await mountDialog()

    click(document.body.querySelector('.expert-picker__entry')!)
    await settle()

    expect(state.installWithGate).toHaveBeenCalledWith(expertRow.id)
    expect(chosen).toEqual(['agent-new'])
    expect(storedRecents()[0]).toMatchObject({ id: expertRow.id, agentId: 'agent-new' })
  })

  it('keeps the popover open, emits nothing and records nothing when activation fails', async () => {
    seedRecents([expertRecent])
    state.market.isListingInstalled.mockReturnValue(false)
    state.installWithGate.mockResolvedValue(false)
    await mountDialog()
    const before = localStorage.getItem(RECENT_SUMMONS_STORAGE_KEY)

    click(document.body.querySelector('.expert-picker__entry')!)
    await settle()

    expect(chosen).toEqual([])
    expect(document.body.querySelector('.expert-picker')).toBeTruthy()
    expect(localStorage.getItem(RECENT_SUMMONS_STORAGE_KEY)).toBe(before)
  })

  it('does not activate for a guest; surfaces the unavailable note instead', async () => {
    seedRecents([expertRecent])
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
    seedRecents([expertRecent])
    state.market.isLocalOwner.value = false
    state.market.isListingInstalled.mockReturnValue(true)
    state.market.conversationAgentId.mockReturnValue('agent-activated')
    await mountDialog()

    click(document.body.querySelector('.expert-picker__entry')!)
    await settle()

    expect(chosen).toEqual(['agent-activated'])
  })

  it('never offers an activation entry to a read-only guest', async () => {
    seedRecents([teamRecent, expertRecent])
    state.market.isLocalOwner.value = false
    state.market.installSupported.value = false
    await mountDialog()

    expect(entryStates()).toEqual(['chat.expertPicker.unavailable', 'chat.expertPicker.unavailable'])
    expect(document.body.querySelector('.expert-picker__note')?.textContent)
      .toContain('chat.expertPicker.guestNote')
  })

  it('re-opens on a team recency entry through the agent id recorded at summon time', async () => {
    // A team's lead only survives in the market activation record; the recency
    // entry keeps its own copy so the list stays actionable after a reload.
    seedRecents([teamRecent])
    state.market.isListingInstalled.mockReturnValue(true)
    state.market.conversationAgentId.mockReturnValue('')
    await mountDialog()

    click(document.body.querySelector('.expert-picker__entry')!)
    await settle()

    expect(chosen).toEqual(['agent-team-lead'])
  })

  it('reorders the open list and survives a remount (cross-refresh persistence)', async () => {
    seedRecents([expertRecent, teamRecent])
    state.market.isListingInstalled.mockReturnValue(true)
    state.market.conversationAgentId.mockReturnValue('agent-activated')
    await mountDialog()
    expect(entryNames()).toEqual(['Code Reviewer', 'Demo Squad'])

    click(document.body.querySelectorAll('.expert-picker__entry')[1]!)
    await settle()
    expect(entryNames()).toEqual(['Demo Squad', 'Code Reviewer'])

    await unmountDialog()
    await mountDialog()
    expect(entryNames()).toEqual(['Demo Squad', 'Code Reviewer'])
    expect(storedRecents()[0]?.id).toBe(teamRow.id)
  })
})

describe('ChatExpertPickerDialog search path', () => {
  it('debounces a non-empty query into both market.search boards', async () => {
    vi.useFakeTimers()
    seedRecents([expertRecent])
    await mountDialog()

    type(searchInput(), 'squad')
    await settle()
    await vi.advanceTimersByTimeAsync(299)
    await settle()
    expect(state.market.search).not.toHaveBeenCalled()

    await vi.advanceTimersByTimeAsync(1)
    await settle()
    expect(state.market.search).toHaveBeenCalledWith('squad', 'expert')
    expect(state.market.search).toHaveBeenCalledWith('squad', 'team')
    // Server rows are still narrowed locally, so a stale board cannot leak rows.
    expect(entryNames()).toEqual(['Demo Squad'])
  })

  it('searches immediately on Enter without waiting for the debounce', async () => {
    vi.useFakeTimers()
    seedRecents([expertRecent])
    await mountDialog()

    type(searchInput(), 'code')
    pressEnter(searchInput())
    await settle()

    expect(state.market.search).toHaveBeenCalledWith('code', 'expert')
    expect(state.market.search).toHaveBeenCalledWith('code', 'team')
    expect(entryNames()).toEqual(['Code Reviewer'])
  })

  it('returns to the recency list when the query is cleared and drops pending work', async () => {
    vi.useFakeTimers()
    seedRecents([teamRecent, expertRecent])
    await mountDialog()

    type(searchInput(), 'code')
    await settle()
    expect(entryNames()).toEqual([])

    type(searchInput(), '')
    await settle()
    await vi.advanceTimersByTimeAsync(5_000)
    await settle()

    expect(state.market.search).not.toHaveBeenCalled()
    expect(entryNames()).toEqual(['Demo Squad', 'Code Reviewer'])
    expect(document.body.querySelector('.expert-picker__group-title')?.textContent)
      .toContain('chat.expertPicker.recentGroup')
  })

  it('shows the retryable error when the search reports a failure', async () => {
    vi.useFakeTimers()
    seedRecents([expertRecent])
    state.market.search.mockImplementation(async (_q: string, kind: string) => {
      state.market.rows.value = []
      state.market.searchError.value = kind === 'expert' ? 'gateway offline' : null
    })
    await mountDialog()

    type(searchInput(), 'x')
    await settle()
    await vi.advanceTimersByTimeAsync(300)
    await settle()

    expect(document.body.querySelector('.expert-picker__error')?.textContent)
      .toContain('chat.expertPicker.loadError')
    expect(document.body.querySelector('[data-testid="expert-picker-retry"]')?.textContent)
      .toContain('chat.expertPicker.retry')
    expect(document.body.querySelector('.expert-picker__empty')).toBeFalsy()
  })

  it('turns a search that never settles into a visible error after the deadline, then retries', async () => {
    vi.useFakeTimers()
    seedRecents([expertRecent])
    state.market.search.mockImplementation(() => new Promise(() => {}))
    await mountDialog()

    type(searchInput(), 'slow')
    await settle()
    await vi.advanceTimersByTimeAsync(300)
    await settle()
    expect(document.body.querySelector('.expert-picker__body')?.getAttribute('aria-busy')).toBe('true')
    expect(document.body.querySelector('.expert-picker__error')).toBeFalsy()

    await vi.advanceTimersByTimeAsync(8_000)
    await settle()
    expect(document.body.querySelector('.expert-picker__error')?.textContent)
      .toContain('chat.expertPicker.loadError')
    expect(document.body.querySelector('.expert-picker__body')?.getAttribute('aria-busy')).toBe('false')

    // The retried board returns rows that actually match the still-active query.
    state.market.search.mockImplementation(async (_q: string, kind: string) => {
      state.market.rows.value = kind === 'expert'
        ? [{ ...expertRow, name: 'Slow Reviewer', summary: 'slow match' }]
        : []
      state.market.searchError.value = null
    })
    click(document.body.querySelector('[data-testid="expert-picker-retry"]')!)
    await settle()

    expect(document.body.querySelector('.expert-picker__error')).toBeFalsy()
    expect(entryNames()).toEqual(['Slow Reviewer'])
    const expertSearches = state.market.search.mock.calls.filter(
      (call: unknown[]) => call[1] === 'expert',
    )
    expect(expertSearches).toHaveLength(2)
  })
})

// r9 layout: one row carries the search field and the market hand-off, the
// redundant cancel button is gone (Escape/outside click still close), and the
// row rhythm is tighter so the same panel shows more entries.
describe('ChatExpertPickerDialog compact single-row layout', () => {
  it('merges the search field and the "summon more experts" hand-off into one row', async () => {
    seedRecents([expertRecent])
    await mountDialog()

    const row = document.body.querySelector('.expert-picker__searchrow')
    expect(row).toBeTruthy()
    expect(row?.querySelector('input')).toBeTruthy()
    const browse = row?.querySelector('[data-testid="expert-picker-browse-more"]')
    expect(browse?.textContent).toContain('chat.expertPicker.browseMore')
    expect(document.body.querySelector('.expert-picker__footer')).toBeNull()
    expect(dialogSource).not.toContain("t('common.cancel')")
  })

  it('emits browse for the merged hand-off without choosing a row', async () => {
    seedRecents([expertRecent])
    await mountDialog()
    click(document.body.querySelector('[data-testid="expert-picker-browse-more"]')!)
    await settle()
    expect(browsed).toBe(1)
    expect(chosen).toEqual([])
  })

  it('keeps the compact row rhythm in its scoped styles', () => {
    const styleBlock = dialogSource.match(/<style scoped>([\s\S]*?)<\/style>/)?.[1] ?? ''
    const entryRule = styleBlock.match(/\.expert-picker__entry\s*\{[^}]*\}/)?.[0] ?? ''
    expect(entryRule).toContain('padding: 4px var(--sp-2)')
    const searchRowRule = styleBlock.match(/\.expert-picker__searchrow\s*\{[^}]*\}/)?.[0] ?? ''
    expect(searchRowRule).toContain('display: flex')
    expect(styleBlock).not.toContain('.expert-picker__footer')
  })
})

// Anchored-popover contract (product figure 2). The old implementation was a
// centered modal whose overlay relied on `display: grid; place-items: center`;
// the panel now gets an explicit fixed position from the trigger rect, so it can
// never fall back into static document flow.
describe('ChatExpertPickerDialog anchored popover geometry', () => {
  it('positions the fixed panel from the trigger rect and keeps it inside the viewport', async () => {
    seedRecents([expertRecent])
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
    seedRecents([expertRecent])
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
    seedRecents([expertRecent])
    await mountDialog()
    const layer = document.body.querySelector('.expert-picker-layer')
    expect(layer).toBeTruthy()
    expect(document.body.querySelector('.modal-overlay')).toBeNull()
    const el = panel()
    expect(el.parentElement).toBe(layer)
    expect(el.getAttribute('role')).toBe('dialog')
    // Non-modal popover: it is not a modal surface and must not claim to be.
    expect(el.getAttribute('aria-modal')).toBe('false')
    // Figure-2 layout: the single search/hand-off row is the top row of the panel.
    expect(el.firstElementChild?.classList.contains('expert-picker__searchrow')).toBe(true)
  })

  it('closes on an outside click but not on a click inside the panel', async () => {
    seedRecents([expertRecent])
    await mountDialog()
    click(panel())
    await settle()
    expect(closed).toBe(0)
    click(document.body.querySelector('.expert-picker-layer')!)
    await settle()
    expect(closed).toBe(1)
  })
})

describe('ChatExpertPickerDialog localized rendering (ADR 0005)', () => {
  const zhRecent: RecentSummon = {
    ...expertRecent,
    i18n: zhI18n('代码审查员', '按团队规范审查代码'),
  }

  it('renders the curated Chinese name and one-line summary for a recency entry under zh', async () => {
    seedRecents([zhRecent])
    state.locale.value = 'zh-Hans'
    await mountDialog()

    expect(entryNames()).toEqual(['代码审查员'])
    expect(document.body.querySelector('.expert-picker__entry-summary')?.textContent?.trim())
      .toBe('按团队规范审查代码')
  })

  it('falls back to the base name/summary for non-zh locales', async () => {
    seedRecents([zhRecent])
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

  it('keeps the recent-summons cap small enough for the panel to show them all', () => {
    expect(MAX_RECENT_SUMMONS).toBeLessThanOrEqual(6)
    expect(dialogSource).toContain('useExpertRecentSummons')
  })
})
