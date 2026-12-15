// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick, ref } from 'vue'
import type { AgentCatalog } from '@/modules/agentCatalog'
import type { MarketCatalog } from '@/modules/marketCatalog'
import { MARKET_ACTIVATIONS_STORAGE_KEY } from '@/composables/market/useMarketActivation'
import { RECENT_SUMMONS_STORAGE_KEY } from '@/composables/chat/useExpertRecentSummons'
import { useMountedExpert } from './useMountedExpert'

function catalogOf(agents: Array<Record<string, unknown>>): {
  catalog: AgentCatalog
  list: ReturnType<typeof vi.fn>
} {
  const list = vi.fn(async () => agents)
  return { catalog: { list } as unknown as AgentCatalog, list }
}

function marketOf(item: unknown): {
  market: MarketCatalog
  request: ReturnType<typeof vi.fn>
} {
  const request = vi.fn(async () => ({ ok: true, data: { success: true, item } }))
  return {
    market: {
      request,
      supports: (method: string) => method === 'market.info',
      isLocalOwner: () => true,
    } as unknown as MarketCatalog,
    request,
  }
}

function seedActivations(activations: Record<string, unknown>): void {
  localStorage.setItem(MARKET_ACTIVATIONS_STORAGE_KEY, JSON.stringify(activations))
}

function seedRecents(entries: unknown[]): void {
  localStorage.setItem(RECENT_SUMMONS_STORAGE_KEY, JSON.stringify(entries))
}

async function settle(): Promise<void> {
  for (let pass = 0; pass < 4; pass += 1) {
    await new Promise(resolve => setTimeout(resolve, 0))
    await nextTick()
  }
}

describe('useMountedExpert', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('labels an installed expert with the profession title stored in agents.list', async () => {
    // Market installs register experts under their profession
    // (agent_install.role_display_name), so `name` IS the profession title.
    const { catalog } = catalogOf([
      { id: 'main', name: 'Main Agent' },
      { id: 'expert-uidesigner', name: 'Product Designer' },
    ])
    const agentId = ref('expert-uidesigner')
    const expert = useMountedExpert(agentId, { catalog })

    await expert.load()

    expect(expert.label.value).toBe('Product Designer')
    expect(expert.visible.value).toBe(true)
  })

  it('prefers an explicit profession (localized) and falls back to name', async () => {
    const { catalog } = catalogOf([
      { id: 'expert-a', name: 'Fallback Name', profession: 'Data Scientist' },
      {
        id: 'expert-b',
        name: 'Base Name',
        i18n: { zh: { profession: '产品设计师' }, en: { profession: 'Product Designer' } },
      },
    ])
    const agentId = ref('expert-a')
    const locale = ref('zh-Hans')
    const expert = useMountedExpert(agentId, { catalog, locale })
    await expert.load()

    expect(expert.label.value).toBe('Data Scientist')

    agentId.value = 'expert-b'
    expect(expert.label.value).toBe('产品设计师')

    locale.value = 'en'
    expect(expert.label.value).toBe('Product Designer')
  })

  it('prefers the r10 registry i18n over the legacy English profession field', async () => {
    // agent_install used to write the English role_display_name into
    // `profession`; the r10 registry i18n map must win for the active locale.
    const { catalog } = catalogOf([
      {
        id: 'expert-a',
        name: '代码审查员',
        profession: 'Code Reviewer',
        i18n: {
          zh: { profession: '代码审查员', name: '代码审查员' },
          en: { profession: 'Code Reviewer', name: 'Code Reviewer' },
        },
      },
    ])
    const locale = ref('zh-Hans')
    const expert = useMountedExpert(ref('expert-a'), { catalog, locale })
    await expert.load()

    expect(expert.label.value).toBe('代码审查员')
    locale.value = 'en'
    expect(expert.label.value).toBe('Code Reviewer')
  })

  it('labels with the localized registry name when the entry has no profession', async () => {
    const { catalog } = catalogOf([
      { id: 'expert-a', name: 'Code Reviewer', i18n: { zh: { name: '代码审查员' } } },
    ])
    const expert = useMountedExpert(ref('expert-a'), { catalog, locale: ref('zh-Hans') })
    await expert.load()

    expect(expert.label.value).toBe('代码审查员')
  })

  it('localizes a pre-r10 entry through its persisted activation and recent summon', async () => {
    // No i18n on the registry entry (installed before r10, cannot be
    // reinstalled because the agent id is taken) and no market.info support:
    // the activation block still maps the agent back to its listing, whose
    // recency record carries the localized labels.
    seedActivations({
      'expert.demo.code-reviewer': { agentIds: ['demo-code-reviewer'] },
    })
    seedRecents([{
      id: 'expert.demo.code-reviewer',
      kind: 'expert',
      name: 'Code Reviewer',
      summary: 'Reviews code',
      installable: true,
      agentId: 'demo-code-reviewer',
      i18n: { zh: { profession: '代码审查员', name: '代码审查员' } },
    }])
    const { catalog } = catalogOf([{ id: 'demo-code-reviewer', name: 'Code Reviewer' }])
    const expert = useMountedExpert(ref('demo-code-reviewer'), {
      catalog,
      locale: ref('zh-Hans'),
    })
    await expert.load()
    await settle()

    expect(expert.label.value).toBe('代码审查员')
    expect(expert.visible.value).toBe(true)
  })

  it('falls back to market.info for a pre-r10 entry without a recency record', async () => {
    seedActivations({
      'team.demo-squad': { agentIds: ['demo-squad-lead', 'demo-squad-dev'], leadAgentId: 'demo-squad-lead' },
    })
    const { market, request } = marketOf({
      id: 'team.demo-squad',
      kind: 'team',
      name: 'Demo Squad',
      summary: 'A two-member team',
      i18n: { zh: { profession: '演示小队', name: '演示小队' } },
    })
    const { catalog } = catalogOf([{ id: 'demo-squad-lead', name: 'Demo Lead' }])
    const expert = useMountedExpert(ref('demo-squad-lead'), {
      catalog,
      locale: ref('zh-Hans'),
      market,
    })
    await expert.load()
    await settle()

    expect(request).toHaveBeenCalledWith('market.info', { listingId: 'team.demo-squad' })
    expect(expert.label.value).toBe('演示小队')
  })

  it('keeps a pre-r10 entry visible with its base English label when no listing i18n is reachable', async () => {
    seedActivations({
      'expert.demo.legacy': { agentIds: ['demo-legacy'] },
    })
    const { catalog } = catalogOf([{ id: 'demo-legacy', name: 'Legacy Expert', profession: 'Legacy Pro' }])
    const expert = useMountedExpert(ref('demo-legacy'), { catalog, locale: ref('zh-Hans') })
    await expert.load()
    await settle()

    expect(expert.label.value).toBe('Legacy Pro')
    expect(expert.visible.value).toBe(true)
  })

  it('hides for the implicit main agent and for agents missing from the roster', async () => {
    const { catalog } = catalogOf([{ id: 'main', name: 'Main Agent' }])
    const agentId = ref('main')
    const expert = useMountedExpert(agentId, { catalog })
    await expert.load()

    expect(expert.visible.value).toBe(false)
    expect(expert.label.value).toBe('')

    agentId.value = ''
    expect(expert.visible.value).toBe(false)

    agentId.value = 'expert-not-installed'
    expect(expert.visible.value).toBe(false)
  })

  it('tracks mounting, switching and unmounting through the agent id', async () => {
    const { catalog } = catalogOf([
      { id: 'expert-a', name: 'Engineer' },
      { id: 'expert-b', name: 'Marketer' },
    ])
    const agentId = ref('expert-a')
    const expert = useMountedExpert(agentId, { catalog })
    await expert.load()
    expect(expert.label.value).toBe('Engineer')

    agentId.value = 'expert-b'
    expect(expert.label.value).toBe('Marketer')

    agentId.value = 'main'
    expect(expert.visible.value).toBe(false)
  })

  it('loads the roster once across repeated calls', async () => {
    const { catalog, list } = catalogOf([{ id: 'expert-a', name: 'Engineer' }])
    const expert = useMountedExpert(ref('expert-a'), { catalog })

    await Promise.all([expert.load(), expert.load()])
    await expert.load()

    expect(list).toHaveBeenCalledTimes(1)
    expect(expert.loadError.value).toBe(false)
  })

  it('keeps the chip hidden when the roster read fails', async () => {
    const catalog = {
      list: vi.fn(async () => {
        throw new Error('agents.list unavailable')
      }),
    } as unknown as AgentCatalog
    const expert = useMountedExpert(ref('expert-a'), { catalog })

    await expert.load()

    expect(expert.loadError.value).toBe(true)
    expect(expert.visible.value).toBe(false)
  })
})
