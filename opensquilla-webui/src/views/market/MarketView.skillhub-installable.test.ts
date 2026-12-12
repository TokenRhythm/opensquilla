// @vitest-environment happy-dom
import { createApp, nextTick } from 'vue'
import { createI18n } from 'vue-i18n'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AGENT_CATALOG_KEY } from '@/modules/agentCatalog'
import { MARKET_CATALOG_KEY } from '@/modules/marketCatalog'
import { SESSION_LIFECYCLE_KEY, type SessionLifecycle } from '@/modules/sessionLifecycle'
import { MARKET_METHODS } from '@/composables/market/useMarket'
import MarketView from '@/views/market/MarketView.vue'
import en from '@/locales/en.json'
import zhHans from '@/locales/zh-Hans.json'
import type { MarketSearchRow } from '@/types/market'

// SkillHub installable-boundary regression (team
// opensquilla-skillhub-installable-fix-r1, task t4 — rewritten for the v0.5.8
// composition-root RPC architecture; the t2 version of this file targeted the
// old monolithic useMarket()/useRpcStore() surface and cannot run here).
//
// Root cause being fixed: SkillHub catalog rows are metadata-only
// (source.metadataOnly=true + artifact=None), so contracts.is_installable was
// always false and the UI hid every install button. The backend read surface
// now marks SkillHub metadata-only rows installable=true (the CLI already has
// the install-skillhub lazy-download path), while Linkee and other
// metadata-only citations keep installable=false.
//
// Wire contract mirrored below (verified against src/opensquilla/market):
//   * sources/skillhub.py emits source={adapter:'cite',
//     identifier:'skillhub:<slug>', metadataOnly:true} with NO artifact;
//     sources/linkee.py emits adapter:'cite', identifier:'linkee:<uuid>'.
//   * read_surface._ordering_adapter remaps the *search row* adapter to
//     'skillhub' when the identifier carries the skillhub: prefix; Linkee rows
//     keep adapter 'cite'.
//   * read_surface info meta.installable = contracts.is_operationally_installable
//     (true for SkillHub metadata-only skills, false for Linkee), and
//     meta.riskMarkers includes 'T3:download-install' for SkillHub rows
//     (contracts.risk_triggers) — installing downloads and unpacks the package.
//   * info `item` is listing.to_payload() verbatim, so item.source.adapter
//     stays 'cite' while meta.sourceResolution.source is 'skillhub'.
//
// The frontend gates install affordances purely on the `installable` flag —
// MarketCard.vue showInstall (row.installable && canInstall, minus bundled /
// activate / installed cases) and MarketInfoDrawer.vue showInstall
// (meta.installable && canInstall) — and never infers installability from the
// adapter string or metadataOnly. Both surfaces route through the SAME
// MarketView.installListing → useMarketInstallGate, so the exit-3 risk
// confirmation (confirmRisk:false probe → confirm → confirmRisk:true) is
// unchanged for SkillHub. These tests pin that contract over the injected
// market catalog so a future frontend change cannot silently re-hide SkillHub
// installs nor leak an install affordance onto other metadata-only sources.

const mocks = vi.hoisted(() => ({
  calls: [] as Array<{ method: string; params?: unknown }>,
  methods: [] as string[],
  handler: (_method: string, _params?: unknown): unknown => ({ ok: true, data: {} }),
  confirm: vi.fn(async (_options: unknown) => true),
  pushToast: vi.fn(),
  owner: { value: true },
  routerPush: vi.fn(async (_location: unknown) => undefined),
  agents: { value: [] as Array<{ id: string }> },
  agentListCalls: { value: 0 },
  sessionCreate: vi.fn(async (_request: unknown) => ({
    key: 'agent:demo:webchat:cafe1234',
    sessionId: 'sess-demo',
  })),
}))

const marketCatalog = {
  supports: (name: string) => mocks.methods.includes(name),
  isLocalOwner: () => mocks.owner.value,
  request: async <T>(method: string, params?: Record<string, unknown>): Promise<T> => {
    mocks.calls.push({ method, params })
    return mocks.handler(method, params) as T
  },
}

vi.mock('@/composables/useConfirm', () => ({
  useConfirm: () => ({ confirm: mocks.confirm }),
}))
vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({ pushToast: mocks.pushToast }),
}))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: mocks.routerPush }),
  // The view reads `?kind=` for board deep links (the chat picker's hand-off).
  useRoute: () => ({ query: {} }),
}))

const agentCatalog = {
  list: async () => {
    mocks.agentListCalls.value += 1
    return mocks.agents.value
  },
}
const sessionLifecycle = {
  create: (request: unknown) => mocks.sessionCreate(request),
} as unknown as SessionLifecycle

// --- fixtures -------------------------------------------------------------

// Search rows as read_surface._row() emits them: the SkillHub row carries the
// remapped adapter 'skillhub' AND installable=true; the Linkee row keeps
// adapter 'cite' AND installable=false.
const SKILLHUB_ROW: MarketSearchRow = {
  id: 'skill.skillhub-demo-skill',
  kind: 'skill',
  name: 'SkillHub Demo Skill',
  summary: 'A community skill published on SkillHub.',
  tags: ['skillhub'],
  version: '1.0.0',
  adapter: 'skillhub',
  installable: true,
  i18n: {},
}

const LINKEE_ROW: MarketSearchRow = {
  id: 'skill.linkee-demo-listing',
  kind: 'skill',
  name: 'Linkee Demo Listing',
  summary: 'A metadata-only Linkee citation.',
  tags: ['linkee'],
  version: '',
  adapter: 'cite',
  installable: false,
  i18n: {},
}

// Defensive boundary: the frontend must gate on the installable flag, not on
// the adapter string. A row that still says adapter 'skillhub' but whose flag
// is false (e.g. a future read-surface change withholding operability) must
// NOT grow an install button.
const UNPUBLISHED_SKILLHUB_ROW: MarketSearchRow = {
  ...SKILLHUB_ROW,
  id: 'skill.skillhub-unpublished',
  name: 'SkillHub Unpublished Skill',
  installable: false,
}

const SKILLHUB_ITEM = {
  id: SKILLHUB_ROW.id,
  kind: 'skill',
  name: SKILLHUB_ROW.name,
  summary: SKILLHUB_ROW.summary,
  version: '1.0.0',
  // SkillHub publishes no license field: the payload says 'unknown' and the
  // drawer must render the disclaimer, never an implied license.
  license: 'unknown',
  tags: ['skillhub'],
  source: {
    adapter: 'cite',
    identifier: 'skillhub:demo-skill',
    homepage: 'https://skillhub.cn/skills/demo-skill',
    metadataOnly: true,
  },
  extra: { category: 'productivity', skillhub: { slug: 'demo-skill' } },
}

const LINKEE_ITEM = {
  id: LINKEE_ROW.id,
  kind: 'skill',
  name: LINKEE_ROW.name,
  summary: LINKEE_ROW.summary,
  version: '',
  license: 'unknown',
  tags: ['linkee'],
  source: {
    adapter: 'cite',
    identifier: 'linkee:0f8fad5b-d9cb-469f-a165-70867728950e',
    homepage: 'https://linkee.example/listings/demo',
    metadataOnly: true,
  },
}

// info meta as read_surface emits it: sourceResolution shares
// contracts.select_source with the write path (SkillHub → hub 'skillhub'
// source with the bare slug; a Linkee citation previews the 'github' cite
// fallback and keeps the raw identifier).
const SKILLHUB_INFO = {
  ok: true,
  data: {
    success: true,
    item: SKILLHUB_ITEM,
    data: [
      {
        riskMarkers: ['T3:download-install'],
        sourceResolution: {
          source: 'skillhub',
          identifier: 'demo-skill',
          revision: '1.0.0',
          digest: '',
          digestMode: 'artifact',
        },
        installable: true,
      },
    ],
  },
}

const LINKEE_INFO = {
  ok: true,
  data: {
    success: true,
    item: LINKEE_ITEM,
    data: [
      {
        riskMarkers: [],
        sourceResolution: {
          source: 'github',
          identifier: 'linkee:0f8fad5b-d9cb-469f-a165-70867728950e',
          revision: '',
          digest: '',
          digestMode: 'artifact',
        },
        installable: false,
      },
    ],
  },
}

const UNPUBLISHED_INFO = {
  ok: true,
  data: {
    success: true,
    item: { ...SKILLHUB_ITEM, id: UNPUBLISHED_SKILLHUB_ROW.id, name: UNPUBLISHED_SKILLHUB_ROW.name },
    data: [
      {
        riskMarkers: ['T3:download-install'],
        sourceResolution: {
          source: 'skillhub',
          identifier: 'unpublished',
          revision: '1.0.0',
          digest: '',
          digestMode: 'artifact',
        },
        installable: false,
      },
    ],
  },
}

const SEARCH_ROWS = [SKILLHUB_ROW, LINKEE_ROW, UNPUBLISHED_SKILLHUB_ROW]

function infoFor(listingId: string | undefined): unknown {
  if (listingId === SKILLHUB_ROW.id) return SKILLHUB_INFO
  if (listingId === LINKEE_ROW.id) return LINKEE_INFO
  if (listingId === UNPUBLISHED_SKILLHUB_ROW.id) return UNPUBLISHED_INFO
  return { ok: true, data: { success: false, message: 'unknown listing' } }
}

function defaultHandler(method: string, params?: unknown): unknown {
  if (method === 'market.search') {
    return { ok: true, data: { success: true, data: SEARCH_ROWS, total: SEARCH_ROWS.length } }
  }
  if (method === 'market.info') {
    return infoFor((params as { listingId?: string } | undefined)?.listingId)
  }
  if (method === 'market.sources') {
    return {
      ok: true,
      data: {
        success: true,
        data: [{ adapter: 'bundled', id: 'builtin', detail: '', registered: true, available: true }],
        item: { lastBuild: '2026-11-01T00:00:00Z', listings: SEARCH_ROWS.length },
      },
    }
  }
  if (method === 'market.outdated') {
    return { ok: true, data: { success: true, data: [] } }
  }
  return { ok: true, data: { success: true } }
}

const NEEDS_CONFIRMATION = {
  ok: true,
  data: { success: false, needsConfirmation: true, operation: 'install' },
}
const INSTALL_OK = { ok: true, data: { success: true, operation: 'install' } }

// --- harness --------------------------------------------------------------

let app: ReturnType<typeof createApp> | null = null
let host: HTMLDivElement | null = null

function mountView(locale = 'en'): HTMLDivElement {
  const i18n = createI18n({ legacy: false, locale, messages: { en, 'zh-Hans': zhHans } })
  const root = document.createElement('div')
  document.body.appendChild(root)
  const instance = createApp(MarketView)
  instance.use(i18n)
  instance.provide(MARKET_CATALOG_KEY, marketCatalog)
  instance.provide(AGENT_CATALOG_KEY, agentCatalog)
  instance.provide(SESSION_LIFECYCLE_KEY, sessionLifecycle)
  instance.mount(root)
  app = instance
  host = root
  return root
}

const flushPromises = () => new Promise((resolve) => setTimeout(resolve, 0))
async function settle(): Promise<void> {
  for (let pass = 0; pass < 4; pass += 1) {
    await flushPromises()
    await nextTick()
  }
}

function click(target: Element | null | undefined): void {
  if (!(target instanceof HTMLElement)) throw new Error('target element missing')
  target.dispatchEvent(new MouseEvent('click', { bubbles: true }))
}

function card(listingId: string): HTMLElement | null {
  return document.querySelector<HTMLElement>(`[data-listing-id="${listingId}"]`)
}
function cardInstall(listingId: string): Element | null {
  return card(listingId)?.querySelector('.mk-card__install') ?? null
}
function cardNote(listingId: string): Element | null {
  return card(listingId)?.querySelector('.mk-card__note') ?? null
}
function drawerInstall(): Element | null {
  return document.querySelector('.mk-drawer__install')
}
function drawerNote(): Element | null {
  return document.querySelector('.mk-drawer__note')
}

async function openDetails(listingId: string): Promise<void> {
  click(card(listingId)?.querySelector('.mk-card__head'))
  await settle()
}

function installCalls(): Array<{ method: string; params?: unknown }> {
  return mocks.calls.filter((entry) => entry.method === 'market.install')
}

beforeEach(() => {
  mocks.calls = []
  mocks.methods = [...MARKET_METHODS]
  mocks.handler = defaultHandler
  mocks.owner.value = true
  mocks.confirm.mockReset()
  mocks.confirm.mockImplementation(async () => true)
  mocks.pushToast.mockReset()
  mocks.routerPush.mockReset()
  mocks.routerPush.mockImplementation(async () => undefined)
  mocks.agents.value = []
  mocks.agentListCalls.value = 0
  mocks.sessionCreate.mockReset()
  mocks.sessionCreate.mockImplementation(async () => ({
    key: 'agent:demo:webchat:cafe1234',
    sessionId: 'sess-demo',
  }))
  localStorage.clear()
})

afterEach(() => {
  app?.unmount()
  app = null
  host?.remove()
  host = null
  document.body.innerHTML = ''
})

describe('MarketView — SkillHub installable boundary (058 injected catalog)', () => {
  it('shows the install action on a SkillHub metadata-only card, without the not-installable note', async () => {
    const root = mountView()
    await settle()

    expect(card(SKILLHUB_ROW.id)).not.toBeNull()
    expect(cardInstall(SKILLHUB_ROW.id)).not.toBeNull()
    expect(cardNote(SKILLHUB_ROW.id)).toBeNull()
    // The card never saw an install RPC yet: rendering the affordance is a
    // pure read-surface decision.
    expect(installCalls()).toHaveLength(0)
    expect(root.querySelectorAll('.mk-card')).toHaveLength(SEARCH_ROWS.length)
  })

  it('keeps the Linkee metadata-only card non-installable with the note', async () => {
    mountView()
    await settle()

    expect(card(LINKEE_ROW.id)).not.toBeNull()
    expect(cardInstall(LINKEE_ROW.id)).toBeNull()
    expect(cardNote(LINKEE_ROW.id)?.textContent).toContain('Not installable')
  })

  it('gates on the installable flag, not the adapter string (skillhub row with installable=false)', async () => {
    mountView()
    await settle()

    expect(card(UNPUBLISHED_SKILLHUB_ROW.id)).not.toBeNull()
    expect(cardInstall(UNPUBLISHED_SKILLHUB_ROW.id)).toBeNull()
    expect(cardNote(UNPUBLISHED_SKILLHUB_ROW.id)?.textContent).toContain('Not installable')
  })

  it('shows the primary install action in the SkillHub detail drawer', async () => {
    mountView()
    await settle()
    await openDetails(SKILLHUB_ROW.id)

    expect(drawerInstall()).not.toBeNull()
    expect(drawerNote()).toBeNull()
    // The drawer resolved the hub source preview, not the raw cite adapter.
    expect(document.querySelector('.mk-drawer')?.textContent).toContain('skillhub')
    expect(installCalls()).toHaveLength(0)
  })

  it('keeps the Linkee detail drawer non-installable with the note', async () => {
    mountView()
    await settle()
    await openDetails(LINKEE_ROW.id)

    expect(drawerInstall()).toBeNull()
    expect(drawerNote()?.textContent).toContain('Not installable')
  })

  it('routes a SkillHub card install through the unchanged exit-3 risk gate', async () => {
    let attempts = 0
    mocks.handler = (method, params) => {
      if (method === 'market.install') {
        attempts += 1
        return attempts === 1 ? NEEDS_CONFIRMATION : INSTALL_OK
      }
      return defaultHandler(method, params)
    }
    mountView()
    await settle()

    click(cardInstall(SKILLHUB_ROW.id))
    await settle()

    expect(mocks.confirm).toHaveBeenCalledTimes(1)
    const options = mocks.confirm.mock.calls[0]?.[0] as { title?: string; body?: string }
    expect(options.title).toContain(SKILLHUB_ROW.name)
    expect(options.body).toContain('Install downloads and mounts code (T3)')

    const calls = installCalls()
    expect(calls).toHaveLength(2)
    expect(calls[0]?.params).toEqual({ listingId: SKILLHUB_ROW.id, confirmRisk: false })
    expect(calls[1]?.params).toEqual({ listingId: SKILLHUB_ROW.id, confirmRisk: true })
    expect(mocks.pushToast.mock.calls.some(([message]) => String(message).includes('Installed'))).toBe(true)
  })

  it('stops at a single unconfirmed attempt when the SkillHub risk prompt is declined', async () => {
    mocks.confirm.mockImplementation(async () => false)
    mocks.handler = (method, params) => {
      if (method === 'market.install') return NEEDS_CONFIRMATION
      return defaultHandler(method, params)
    }
    mountView()
    await settle()

    click(cardInstall(SKILLHUB_ROW.id))
    await settle()

    expect(mocks.confirm).toHaveBeenCalledTimes(1)
    const calls = installCalls()
    expect(calls).toHaveLength(1)
    expect(calls[0]?.params).toEqual({ listingId: SKILLHUB_ROW.id, confirmRisk: false })
    expect(mocks.pushToast.mock.calls.some(([message]) => String(message).includes('cancelled'))).toBe(true)
  })

  it('routes the detail-drawer install through the same risk gate as the card', async () => {
    let attempts = 0
    mocks.handler = (method, params) => {
      if (method === 'market.install') {
        attempts += 1
        return attempts === 1 ? NEEDS_CONFIRMATION : INSTALL_OK
      }
      return defaultHandler(method, params)
    }
    mountView()
    await settle()
    await openDetails(SKILLHUB_ROW.id)

    click(drawerInstall())
    await settle()

    expect(mocks.confirm).toHaveBeenCalledTimes(1)
    const options = mocks.confirm.mock.calls[0]?.[0] as { body?: string }
    expect(options.body).toContain('Install downloads and mounts code (T3)')

    const calls = installCalls()
    expect(calls).toHaveLength(2)
    expect(calls[0]?.params).toEqual({ listingId: SKILLHUB_ROW.id, confirmRisk: false })
    expect(calls[1]?.params).toEqual({ listingId: SKILLHUB_ROW.id, confirmRisk: true })
    expect(mocks.pushToast.mock.calls.some(([message]) => String(message).includes('Installed'))).toBe(true)
  })
})
