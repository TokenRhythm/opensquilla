// @vitest-environment happy-dom
import { createApp, nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import ChatExpertPickerDialog from '@/components/chat/ChatExpertPickerDialog.vue'
import type { MarketSearchRow } from '@/types/market'

// Q1 expert picker: data comes only from market.search (expert + team) and
// agents.list; choosing an activated expert emits its agent id, choosing an
// unactivated local expert/team runs the shared install gate first. A refusal
// leaves the dialog open and never emits. No new RPC method is introduced.

const state = vi.hoisted(() => ({
  market: null as any,
  installWithGate: vi.fn(),
  pushToast: vi.fn(),
  rowsByKind: { expert: [] as any[], team: [] as any[] },
}))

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
  return {
    useMarket: () => market,
    localizedListingTitle: (row: MarketSearchRow) => row.name,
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
  return { useI18n: () => ({ t: (key: string) => key, te: () => true, locale: ref('en') }) }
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

async function mountDialog(props: Record<string, unknown> = {}): Promise<HTMLDivElement> {
  host = document.createElement('div')
  document.body.appendChild(host)
  app = createApp(ChatExpertPickerDialog, {
    open: true,
    enabled: true,
    onChoose: (id: string) => chosen.push(id),
    onClose: () => {},
    ...props,
  })
  app.mount(host)
  await settle()
  return host
}

async function settle(): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await new Promise(resolve => setTimeout(resolve, 0))
    await nextTick()
  }
}

function click(el: Element): void {
  el.dispatchEvent(new MouseEvent('click', { bubbles: true }))
}

beforeEach(() => {
  chosen = []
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

  it('keeps the dialog open and emits nothing when activation fails', async () => {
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
})
