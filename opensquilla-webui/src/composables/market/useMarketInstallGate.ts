import { useI18n } from 'vue-i18n'
import { useConfirm } from '@/composables/useConfirm'
import { useToasts } from '@/composables/useToasts'
import type { MarketController } from '@/composables/market/useMarket'

/**
 * Shared risk-gated install flow (SPEC-006 §2 exit-3 semantics).
 *
 * The market view's install action and the chat composer's expert picker both
 * activate a listing through the existing `market.install` RPC. This composable
 * holds the one confirmation/toast sequence so the two entry points cannot drift:
 * attempt → (exit-3 risk gate → user confirm → retry with confirmRisk) → success
 * toasts + activation gaps + caller refresh, or a danger toast on refusal.
 *
 * It introduces no RPC method, transport, transaction or lock of its own; it only
 * orchestrates the existing `MarketController.attemptInstall` / `openInfo` and the
 * shared confirm/toast singletons. `nameOf` / `riskLinesOf` are supplied by the
 * caller so each surface localizes with its own detail cache and locale.
 */
export interface MarketInstallGateOptions {
  market: MarketController
  /** Display name for toasts/confirm, resolved against the caller's detail cache. */
  nameOf: (listingId: string) => string
  /** Localized risk-marker lines for the exit-3 confirmation body. */
  riskLinesOf: (listingId: string) => string[]
  /** Post-success refresh (e.g. sources/outdated sidebar); awaited before return. */
  onSuccess?: () => void | Promise<void>
}

export function useMarketInstallGate(options: MarketInstallGateOptions) {
  const { t } = useI18n()
  const { confirm } = useConfirm()
  const { pushToast } = useToasts()

  /**
   * Run the gated install. Resolves `true` only when the listing ended installed
   * (or was already installed); `false` on refusal, cancellation or transport
   * failure. Never throws — failures surface as a danger toast.
   */
  async function installWithGate(listingId: string): Promise<boolean> {
    const { market, nameOf, riskLinesOf, onSuccess } = options
    const name = nameOf(listingId)
    let result = await market.attemptInstall(listingId, false)
    if (!result) return false

    if (result.needsConfirmation) {
      if (market.infoListing.value?.id !== listingId) await market.openInfo(listingId)
      const markers = riskLinesOf(listingId)
      const bodyLines = markers.length
        ? markers.map(line => `• ${line}`).join('\n')
        : `• ${t('market.confirm.riskUnspecified')}`
      const accepted = await confirm({
        title: t('market.confirm.riskTitle', { name }),
        body: `${t('market.confirm.riskIntro')}\n${bodyLines}`,
        primaryLabel: t('market.confirm.riskAccept'),
        primaryClass: 'btn--primary',
      })
      if (!accepted) {
        pushToast(t('market.toast.installCancelled'), { tone: 'info' })
        return false
      }
      result = await market.attemptInstall(listingId, true)
      if (!result) return false
    }

    if (result.success) {
      pushToast(
        result.unchanged
          ? t('market.toast.installUnchanged', { name })
          : t('market.toast.installOk', { name }),
        { tone: 'ok' },
      )
      const missing = (result.activation?.missingSkills ?? []).filter(
        skill => typeof skill === 'string',
      )
      if (missing.length) {
        pushToast(t('market.toast.missingSkills', { name, skills: missing.join(', ') }), { tone: 'warn' })
      }
      const warnings = (result.activation?.personaWarnings ?? []).filter(
        warning => typeof warning === 'string',
      )
      if (warnings.length) {
        pushToast(t('market.toast.personaWarnings', { name, warnings: warnings.join('; ') }), { tone: 'info' })
      }
      await onSuccess?.()
      return true
    }

    pushToast(result.message || t('market.toast.installFailed', { name }), { tone: 'danger' })
    return false
  }

  return { installWithGate }
}
