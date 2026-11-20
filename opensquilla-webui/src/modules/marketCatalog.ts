import type { InjectionKey } from 'vue'

/**
 * Market panel domain Adapter (SPEC-006 §2).
 *
 * The v0.5.8 RPC architecture keeps the generic transport out of production
 * views: `src/adapters/gateway/marketCatalogV4.ts` owns the `market.*` wire
 * method names and the timeout policy, the composition root provides this
 * interface, and the panel only sees these three capabilities. No new HTTP
 * endpoint exists — everything rides the existing Gateway RPC socket.
 */
export interface MarketCatalog {
  /**
   * One `market.*` request; resolves to the result envelope
   * (`{ok, data:{success, data, item, partial, diagnostics}}`).
   */
  request<T = unknown>(method: string, params?: Record<string, unknown>): Promise<T>
  /** Whether the connected Gateway advertises a `market.*` method. */
  supports(method: string): boolean
  /**
   * U3 (captain ruling): guests never see install/uninstall affordances; the
   * server-side UNAUTHORIZED refusal stays the fallback message path.
   */
  isLocalOwner(): boolean
}

export const MARKET_CATALOG_KEY: InjectionKey<MarketCatalog> = Symbol('MarketCatalog')
