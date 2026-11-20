/**
 * OpenSquilla Web UI — market panel types.
 *
 * Mirrors the gateway `market.*` RPC surface (SPEC-006 §2): every method
 * answers with a `{ ok, data }` envelope where `data` is either a read
 * result (search / info / sources / index.build) or a
 * `MarketOperationResult` (install / uninstall / outdated). Refusals are
 * results, never RPC errors; the CLI "exit 3" risk gate maps to
 * `needsConfirmation: true`.
 */

export type MarketListingKind = 'skill' | 'plugin' | 'expert' | 'team'

export interface MarketDiagnostic {
  code: string
  severity: string
  message: string
  blocking: boolean
  phase?: string
  path?: string | null
  field_name?: string | null
  hint?: string | null
  details?: Record<string, unknown>
}

/** One `market.search` row (compact catalog entry). */
export interface MarketSearchRow {
  id: string
  kind: string
  name: string
  summary: string
  tags: string[]
  version: string
  adapter: string
  installable: boolean
}

/**
 * Index-build annotations carried on the raw listing payload (SPEC-008
 * §3/§5/§8). `members` is the team roster column verbatim; `missing_skills`
 * and `id_collision_with` are computed at index time, never fabricated.
 */
export interface MarketListingExtra {
  /** Team roster column: ` ;; `-separated `id[lead|member] zh|en|role|file|avatar` segments. */
  members?: string
  memberCount?: number
  /** Skills referenced by the persona but absent from the local skill registry. */
  missing_skills?: string[]
  /** Other listing ids whose normalized agent id collides with this one. */
  id_collision_with?: string[]
  [key: string]: unknown
}

/** Raw listing payload echoed verbatim by `market.info` (SPEC-001 I3). */
export interface MarketListingPayload {
  id: string
  kind: string
  name: string
  summary: string
  version?: string
  license?: string
  tags?: string[]
  /** i18n map: locale code ("zh" / "en") → field → translated value. */
  i18n?: Record<string, Record<string, string>>
  source?: { adapter?: string; identifier?: string; homepage?: string }
  extra?: MarketListingExtra
  [key: string]: unknown
}

/** `market.info` per-row meta beside the raw payload. */
export interface MarketInfoMeta {
  riskMarkers: string[]
  sourceResolution: {
    source?: string
    identifier?: string
    revision?: string
    digest?: string
    digestMode?: string
  }
  installable: boolean
}

/** `market.sources` row: one registered adapter entry. */
export interface MarketSourceRow {
  adapter: string
  id: string
  detail: string
  registered: boolean
  available: boolean
}

/** `market.sources` stamp item: last successful build metadata. */
export interface MarketIndexStamp {
  lastBuild?: string
  builder?: string
  catalogId?: string
  listings?: number
  /** Exclusion counts keyed by exclusion reason, from the last build. */
  excluded?: Record<string, number>
  /** Source ids that failed during the last build. */
  failedSources?: string[]
}

/** `market.outdated` row: pinned artifact moved upstream (ADR 0006). */
export interface MarketOutdatedRow {
  listingId: string
  kind: string
  name: string
  installId: string
  reason: string
  installedVersion?: string
  indexVersion?: string
  installedDigest?: string
  indexDigest?: string
  installedRevision?: string
  indexRevision?: string
}

/**
 * SPEC-008 §9 activation block: expert/team installs answer with the agent
 * ids they registered (team: lead + members), plus the index-time skill gap
 * and persona warnings. Fields ride flat on the operation result `data`.
 */
export interface MarketActivation {
  agentIds: string[]
  leadAgentId?: string
  memberAgentIds?: string[]
  missingSkills: string[]
  personaWarnings: string[]
}

/** Shared `data` shape for read results and operation results. */
export interface MarketResultData {
  success?: boolean
  operation?: string
  message?: string
  data?: unknown[]
  item?: unknown
  total?: number
  partial?: boolean
  diagnostics?: MarketDiagnostic[]
  // MarketOperationResult fields:
  listingId?: string
  kind?: string
  name?: string
  installId?: string
  path?: string
  unchanged?: boolean
  needsConfirmation?: boolean
  confirmationToken?: string
  resolution?: Record<string, unknown>
  audit?: Record<string, unknown>
  // SPEC-008 §9 activation fields (expert/team install/uninstall only):
  agentIds?: string[]
  leadAgentId?: string
  memberAgentIds?: string[]
  missingSkills?: string[]
  personaWarnings?: string[]
}

/** Envelope every `market.*` method resolves to through the RPC client. */
export interface MarketEnvelope {
  ok: boolean
  data: MarketResultData
}
