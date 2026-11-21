import type { MarketResultData } from '@/types/market'

/**
 * Shared helpers for the `market.*` result envelope (SPEC-006 §2).
 * Kept in their own module so the search/info/install composables can share
 * them without importing the facade (which would create an import cycle).
 */

/** Capability probe for one `market.*` method (false when no Adapter). */
export type MarketSupports = (method: string) => boolean

/** Typed RPC call through the market Adapter; throws when none is provided. */
export type MarketRequest = <T = unknown>(
  method: string,
  params?: Record<string, unknown>,
) => Promise<T>

/** First human-readable failure line for a result envelope. */
export function marketFailureMessage(data: MarketResultData | undefined): string {
  const diagnostics = data?.diagnostics ?? []
  const blocking = diagnostics.find(item => item.blocking) ?? diagnostics[0]
  if (blocking?.message) return blocking.message
  return typeof data?.message === 'string' && data.message.trim()
    ? data.message
    : 'The market request failed.'
}

/** Row-array projection: non-array payloads degrade to an empty list. */
export function asRows<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : []
}
