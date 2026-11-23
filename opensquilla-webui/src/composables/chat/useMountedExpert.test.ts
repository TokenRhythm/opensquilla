import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import type { AgentCatalog } from '@/modules/agentCatalog'
import { useMountedExpert } from './useMountedExpert'

function catalogOf(agents: Array<Record<string, unknown>>): {
  catalog: AgentCatalog
  list: ReturnType<typeof vi.fn>
} {
  const list = vi.fn(async () => agents)
  return { catalog: { list } as unknown as AgentCatalog, list }
}

describe('useMountedExpert', () => {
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