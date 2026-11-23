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

/**
 * One entry of the `categories` facet on a `market.search` result: an
 * index-time `extra.category` code plus the number of rows of the searched
 * kind that carry it. The server counts before the category filter and before
 * the page cap, so the counts describe the whole kind scope, not the page.
 */
export interface MarketCategoryFacet {
  code: string
  count: number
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
  /** Localized name/summary map (ADR 0005); base fields stay the fallback. */
  i18n?: Record<string, Record<string, string>>
  /**
   * Index-time detail fields. `market.search` narrows rows to the compact
   * projection in some gateway builds, so consumers must treat this as
   * optional and fall back to `market.info` for `extra.category`.
   */
  extra?: MarketListingExtra
}

/**
 * One entry of the canonical team roster wire shape (SPEC-008 §3.1): the
 * source adapter parses the members column at mapping time (`_members_of`),
 * so `market.info` carries ready-made objects. Keys are optional exactly as
 * the backend may omit them; a malformed segment degrades to `{ raw }`.
 * Legacy mirrors (`member_json`, the raw column) are NOT consumed by the GUI.
 */
export interface MarketTeamMemberWire {
  /** Roster source id (pre-normalization); absent only on malformed entries. */
  ref?: string
  /** Marker text verbatim (`lead`, `member`, `worker`, …); absent when unmarked. */
  role?: string
  /** Display name: tail after the marker, else the first pipe field. */
  name?: string
  /** Second pipe field (profession); omitted when absent. */
  profession?: string
  /** First `/`-prefixed pipe field after the name/profession pair. */
  prompt_file?: string
  /** First `.png`/`.jpg` pipe field. */
  avatar?: string
  /** Malformed-segment fallback: the original segment text. */
  raw?: string
  [key: string]: unknown
}

/**
 * Index-build annotations carried on the raw listing payload (SPEC-008
 * §3.1/§5.1/§8.1). `members` is the parsed roster array; `missing_skills`
 * and `id_collision_with` are computed at index time, never fabricated.
 */
export interface MarketListingExtra {
  /** Canonical parsed team roster (SPEC-008 §3.1). */
  members?: MarketTeamMemberWire[]
  /** Roster size as written by the source adapter (may arrive as a string). */
  member_count?: number | string
  /** Skills referenced by the persona but absent from the local skill registry. */
  missing_skills?: string[]
  /** Other listing ids whose normalized agent id collides with this one. */
  id_collision_with?: string[]
  /** Expert-center category code (`01-ProductDesign` …), written at index time. */
  category?: string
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
 * SPEC-008 §9.1 activation block: expert/team installs answer with the agent
 * ids they registered (team: lead + members), plus the skill gap and persona
 * warnings. Rides NESTED at `data.activation`; `agentIds`/`missingSkills`/
 * `personaWarnings` are always present (possibly empty), `leadAgentId`/
 * `memberAgentIds` only for teams. Skill/plugin results carry no block at all.
 */
export interface MarketActivation {
  agentIds: string[]
  leadAgentId?: string
  memberAgentIds?: string[]
  missingSkills: string[]
  personaWarnings: string[]
}

/**
 * Shared `data` payload of every `market.*` envelope: a flat union of the
 * read results and `MarketOperationResult`, exactly as the backend
 * serializes it (omitted fields are absent on the wire).
 *
 * Why not a discriminated union: read payloads carry no method tag (no
 * `operation`/`method` field), so a payload-side discriminant would invent a
 * wire field. Discrimination happens at the call site instead — each
 * `request<MarketEnvelope>(method)` caller knows its method and reads only
 * that method's fields. Field semantics per method:
 *
 *   success / message / diagnostics — every method. `success: false` marks
 *     a refused result (reads included); diagnostics carry blocking refusals
 *     and advisory warnings (e.g. MARKET_INDEX_UNAVAILABLE on sources).
 *   data — row array; element type per method:
 *     search: MarketSearchRow[] · info: MarketInfoMeta[] (first entry used)
 *     sources: MarketSourceRow[] · outdated: MarketOutdatedRow[]
 *   item — singular payload: info: MarketListingPayload (raw listing) ·
 *     sources: MarketIndexStamp (last-build stamp).
 *   total / partial — search only: true match count and truncation flag
 *     (SPEC-005); the header count must not equal data.length.
 *   operation — install / uninstall / outdated: which operation ran.
 *   listingId / kind / name / installId / path / unchanged /
 *   needsConfirmation / confirmationToken / resolution / audit —
 *     MarketOperationResult (install / uninstall): target identity, install
 *     location, no-op flag, the CLI exit-3 risk gate (needsConfirmation +
 *     confirmationToken), resolved source and audit trail.
 *   activation — expert/team install/uninstall only (SPEC-008 §9.1): the
 *     registered roster/lead plus skill gap; absent for skill/plugin.
 */
export interface MarketResultData {
  /** Refusal/success flag; reads may carry `false`, operations report it. */
  success?: boolean
  /** Which operation ran (install / uninstall / outdated). */
  operation?: string
  /** Human-readable refusal or failure line. */
  message?: string
  /** Row array; element type depends on the method (see table above). */
  data?: unknown[]
  /** Singular payload: info listing / sources index stamp. */
  item?: unknown
  /** Search only: true match count behind the capped rows. */
  total?: number
  /** Search only: the server truncated the row list. */
  partial?: boolean
  /** Search only: per-category counts for the searched kind (facet). */
  categories?: MarketCategoryFacet[]
  /** Blocking refusals and advisory warnings, any method. */
  diagnostics?: MarketDiagnostic[]
  // MarketOperationResult fields (install / uninstall):
  listingId?: string
  kind?: string
  name?: string
  installId?: string
  path?: string
  unchanged?: boolean
  /** CLI exit-3 risk gate: retry with confirmRisk after user confirmation. */
  needsConfirmation?: boolean
  confirmationToken?: string
  resolution?: Record<string, unknown>
  audit?: Record<string, unknown>
  // SPEC-008 §9.1 activation block (expert/team install/uninstall only):
  activation?: MarketActivation
}

/** Envelope every `market.*` method resolves to through the RPC client. */
export interface MarketEnvelope {
  ok: boolean
  data: MarketResultData
}
