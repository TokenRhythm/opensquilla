import type { TransportCallOptions as RpcCallOptions } from './transportTypes'
import type { MarketCatalog } from '@/modules/marketCatalog'

/**
 * Gateway-backed market domain Adapter (SPEC-006 §2).
 *
 * Mirrors the `skillCatalogV4` pattern: the transport arrives as a narrow
 * `RpcTransport` face (never the store), and every call goes through
 * `request`/`supports` so the RPC architecture gate sees no raw transport
 * member outside its sanctioned implementations.
 */
interface RpcTransport {
  request<T = unknown>(
    method: string,
    params?: Record<string, unknown>,
    options?: RpcCallOptions,
  ): Promise<T>
  ready(options?: { signal?: AbortSignal }): Promise<void>
  supports(method: string): boolean
  markUnsupported(method: string): void
}

const callOptions = (): RpcCallOptions => ({
  timeoutMs: 30_000,
  timeoutAction: 'reject',
  abortAction: 'reject',
})

export interface MarketCatalogOptions {
  /**
   * Read through to the store so the owner flag follows connection/auth state
   * instead of freezing the value that existed at composition time.
   */
  isLocalOwner?: () => boolean
}

export function createV4MarketCatalog(
  rpc: RpcTransport,
  options: MarketCatalogOptions = {},
): MarketCatalog {
  return {
    async request<T = unknown>(method: string, params?: Record<string, unknown>) {
      await rpc.ready()
      if (!rpc.supports(method)) {
        throw new Error(`${method} requires an updated Gateway.`)
      }
      return await rpc.request<T>(method, params, callOptions())
    },
    supports(method: string) {
      return rpc.supports(method)
    },
    isLocalOwner() {
      return options.isLocalOwner?.() ?? false
    },
  }
}
