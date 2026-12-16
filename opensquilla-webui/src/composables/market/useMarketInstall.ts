import { ref } from 'vue'
import type { MarketEnvelope, MarketResultData } from '@/types/market'
import type { MarketRequest } from './marketResult'

/**
 * Mutation transport (SPEC-006 §2): install/uninstall RPC calls and the
 * per-listing busy flags. Success side effects on the installed-state
 * signals are delegated to `effects` (useMarketActivation) so the three
 * "installed" signals stay in one module; detail-cache invalidation is
 * delegated to the info cache handle (useMarketInfo).
 */

/**
 * After-success effects applied by the installed-state machine. The caller
 * invalidates the detail cache first, then invokes these; ordering inside
 * each effect is part of the SPEC-008 §9 contract (see useMarketActivation).
 */
export interface MarketMutationEffects {
  onInstalled(listingId: string, result: MarketResultData): void
  onUninstalled(listingId: string): void
}

export function useMarketInstall(deps: {
  request: MarketRequest
  invalidateInfo: (listingId: string) => void
  effects: MarketMutationEffects
}) {
  const { request, invalidateInfo, effects } = deps

  const busyByListing = ref<Record<string, 'install' | 'uninstall' | null>>({})

  function setBusy(listingId: string, op: 'install' | 'uninstall' | null): void {
    if (op) busyByListing.value = { ...busyByListing.value, [listingId]: op }
    else {
      const next = { ...busyByListing.value }
      delete next[listingId]
      busyByListing.value = next
    }
  }

  /**
   * One install attempt. `confirmRisk` mirrors CLI `--confirm-risk`; when the
   * gate fires the result carries `needsConfirmation: true` (exit-3 semantics)
   * and the caller must confirm with the user before retrying.
   */
  async function attemptInstall(
    listingId: string,
    confirmRisk: boolean,
  ): Promise<MarketResultData | null> {
    setBusy(listingId, 'install')
    try {
      const envelope = await request<MarketEnvelope>('market.install', {
        listingId,
        confirmRisk,
      })
      const result = envelope?.data ?? null
      if (result?.success) {
        // A successful install rewrites server-side state: drop the cached
        // detail, then record the session mark, activation roster and fresh
        // agents.list through the installed-state machine (SPEC-008 §9).
        invalidateInfo(listingId)
        effects.onInstalled(listingId, result)
      }
      return result
    } catch (error) {
      return {
        success: false,
        operation: 'install',
        message: error instanceof Error ? error.message : String(error),
      }
    } finally {
      setBusy(listingId, null)
    }
  }

  async function attemptUninstall(
    listingId: string,
    installId = '',
  ): Promise<MarketResultData | null> {
    setBusy(listingId, 'uninstall')
    try {
      const envelope = await request<MarketEnvelope>('market.uninstall', {
        listingId,
        ...(installId ? { installId } : {}),
      })
      const result = envelope?.data ?? null
      if (result?.success) {
        // Mirror of the install path: stale detail must not outlive removal,
        // and the installed-state machine forgets the session mark and the
        // activation record (SPEC-008 §7: uninstall deletes the agents).
        invalidateInfo(listingId)
        effects.onUninstalled(listingId)
      }
      return result
    } catch (error) {
      return {
        success: false,
        operation: 'uninstall',
        message: error instanceof Error ? error.message : String(error),
      }
    } finally {
      setBusy(listingId, null)
    }
  }

  return {
    busyByListing,
    attemptInstall,
    attemptUninstall,
  }
}
