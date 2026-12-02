import { ref } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useMarketInstallGate } from '@/composables/market/useMarketInstallGate'
import type { MarketController } from '@/composables/market/useMarket'

// The shared risk-gated install flow (SPEC-006 §2 exit-3) reused by the market
// view and the chat expert picker. These tests pin the one confirmation/toast
// sequence so the two entry points cannot drift. No RPC is introduced.

const mocks = vi.hoisted(() => ({
  confirm: vi.fn(),
  pushToast: vi.fn(),
}))

vi.mock('vue-i18n', () => ({
  useI18n: () => ({ t: (key: string) => key }),
}))
vi.mock('@/composables/useConfirm', () => ({
  useConfirm: () => ({ confirm: mocks.confirm }),
}))
vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({ pushToast: mocks.pushToast }),
}))

function makeMarket(overrides: Partial<Record<string, unknown>> = {}) {
  return {
    attemptInstall: vi.fn(),
    openInfo: vi.fn(),
    infoListing: ref<{ id: string } | null>(null),
    ...overrides,
  } as unknown as MarketController & {
    attemptInstall: ReturnType<typeof vi.fn>
    openInfo: ReturnType<typeof vi.fn>
    infoListing: ReturnType<typeof ref<{ id: string } | null>>
  }
}

function makeGate(market: MarketController, onSuccess = vi.fn()) {
  const gate = useMarketInstallGate({
    market,
    nameOf: () => 'Demo Expert',
    riskLinesOf: () => ['T3:download-install'],
    onSuccess,
  })
  return { gate, onSuccess }
}

beforeEach(() => {
  mocks.confirm.mockReset()
  mocks.pushToast.mockReset()
})

describe('useMarketInstallGate', () => {
  it('installs straight through on success and refreshes', async () => {
    const market = makeMarket()
    market.attemptInstall.mockResolvedValue({ success: true })
    const { gate, onSuccess } = makeGate(market)
    await expect(gate.installWithGate('expert.demo')).resolves.toBe(true)
    expect(market.attemptInstall).toHaveBeenCalledTimes(1)
    expect(market.attemptInstall).toHaveBeenCalledWith('expert.demo', false)
    expect(mocks.pushToast).toHaveBeenCalledWith('market.toast.installOk', { tone: 'ok' })
    expect(onSuccess).toHaveBeenCalledTimes(1)
  })

  it('reports an unchanged install distinctly', async () => {
    const market = makeMarket()
    market.attemptInstall.mockResolvedValue({ success: true, unchanged: true })
    const { gate } = makeGate(market)
    await expect(gate.installWithGate('expert.demo')).resolves.toBe(true)
    expect(mocks.pushToast).toHaveBeenCalledWith('market.toast.installUnchanged', { tone: 'ok' })
  })

  it('runs the exit-3 risk gate then retries with confirmRisk on accept', async () => {
    const market = makeMarket()
    market.attemptInstall
      .mockResolvedValueOnce({ needsConfirmation: true })
      .mockResolvedValueOnce({ success: true })
    mocks.confirm.mockResolvedValue(true)
    const { gate } = makeGate(market)
    await expect(gate.installWithGate('expert.demo')).resolves.toBe(true)
    expect(market.openInfo).toHaveBeenCalledWith('expert.demo')
    expect(mocks.confirm).toHaveBeenCalledTimes(1)
    expect(market.attemptInstall).toHaveBeenNthCalledWith(2, 'expert.demo', true)
  })

  it('skips openInfo when the detail cache already matches', async () => {
    const market = makeMarket()
    market.infoListing.value = { id: 'expert.demo', kind: 'expert', name: 'Demo Expert', summary: 'demo' }
    market.attemptInstall
      .mockResolvedValueOnce({ needsConfirmation: true })
      .mockResolvedValueOnce({ success: true })
    mocks.confirm.mockResolvedValue(true)
    const { gate } = makeGate(market)
    await gate.installWithGate('expert.demo')
    expect(market.openInfo).not.toHaveBeenCalled()
  })

  it('cancels with an info toast and no retry when the risk is declined', async () => {
    const market = makeMarket()
    market.attemptInstall.mockResolvedValueOnce({ needsConfirmation: true })
    mocks.confirm.mockResolvedValue(false)
    const { gate, onSuccess } = makeGate(market)
    await expect(gate.installWithGate('expert.demo')).resolves.toBe(false)
    expect(market.attemptInstall).toHaveBeenCalledTimes(1)
    expect(mocks.pushToast).toHaveBeenCalledWith('market.toast.installCancelled', { tone: 'info' })
    expect(onSuccess).not.toHaveBeenCalled()
  })

  it('surfaces a danger toast and returns false on a failed install', async () => {
    const market = makeMarket()
    market.attemptInstall.mockResolvedValue({ success: false, message: 'boom' })
    const { gate, onSuccess } = makeGate(market)
    await expect(gate.installWithGate('expert.demo')).resolves.toBe(false)
    expect(mocks.pushToast).toHaveBeenCalledWith('boom', { tone: 'danger' })
    expect(onSuccess).not.toHaveBeenCalled()
  })

  it('falls back to the generic failure toast when no message is present', async () => {
    const market = makeMarket()
    market.attemptInstall.mockResolvedValue({ success: false })
    const { gate } = makeGate(market)
    await expect(gate.installWithGate('expert.demo')).resolves.toBe(false)
    expect(mocks.pushToast).toHaveBeenCalledWith('market.toast.installFailed', { tone: 'danger' })
  })

  it('returns false without a toast when the transport yields no result', async () => {
    const market = makeMarket()
    market.attemptInstall.mockResolvedValue(null)
    const { gate } = makeGate(market)
    await expect(gate.installWithGate('expert.demo')).resolves.toBe(false)
    expect(mocks.pushToast).not.toHaveBeenCalled()
  })

  it('surfaces missing-skill and persona warnings after a successful install', async () => {
    const market = makeMarket()
    market.attemptInstall.mockResolvedValue({
      success: true,
      activation: { missingSkills: ['skill.a'], personaWarnings: ['warn-b'] },
    })
    const { gate } = makeGate(market)
    await expect(gate.installWithGate('expert.demo')).resolves.toBe(true)
    expect(mocks.pushToast).toHaveBeenCalledWith('market.toast.missingSkills', { tone: 'warn' })
    expect(mocks.pushToast).toHaveBeenCalledWith('market.toast.personaWarnings', { tone: 'info' })
  })
})
