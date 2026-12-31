import type { ArtifactPayload } from './artifacts'
import type { PromptAnnotationSnapshot } from './promptAnnotations'
import type { IconName } from '@/utils/icons'
import type { ConversationRoutingSnapshot } from '@/modules/conversationEventContent'

export interface RawSessionTask {
  status?: string
  task_id?: string
  taskId?: string
  turn_id?: string
  turnId?: string
  started_at?: number | string
  startedAt?: number | string
  finished_at?: number | string
  finishedAt?: number | string
  turn_outcome?: Record<string, unknown>
  turnOutcome?: Record<string, unknown>
  document_mutation_outcome?: Record<string, unknown>
  documentMutationOutcome?: Record<string, unknown>
  steer_capability?: ChatSteerCapability
  steerCapability?: ChatSteerCapability
}

export type ProviderActivityPhase =
  | 'requesting'
  | 'reasoning'
  | 'retry_wait'
  | 'retrying'
  | 'fallback'

export type ProviderActivityReason =
  | 'initial'
  | 'rate_limited'
  | 'provider_overloaded'
  | 'transport_transient'
  | 'reasoning_only'
  | 'empty_response'
  | 'stream_incomplete'
  | 'invalid_response'
  | 'context_overflow'
  | 'unknown'

export interface ApprovalStatusPayload {
  found?: boolean
  id?: string
  namespace?: string
  pending?: boolean
  resolved?: boolean
  approved?: boolean
  resolution?: string
  resolutionInProgress?: boolean
  consumed?: boolean
  deadline?: number
}

export type AssistantDelivery = 'visible' | 'suppressed'
export type AssistantSuppressionReason = 'no_reply' | 'heartbeat_ack'

/** A live project file, revalidated against its bound workspace on every use. */
export interface WorkspaceFileReference {
  workspaceId: string
  relativePath: string
  name: string
  mime: string
  size?: number
}

export interface ChatSendAttachmentPayload {
  type: string
  mime: string
  name: string
  data?: string
  file_uuid?: string
  /** Client provenance used by the Gateway to preserve pasted-text semantics. */
  origin?: 'paste'
}

/** Exact editable document head bound to one chat send attempt. */
export interface ChatDocumentContext {
  documentId: string
  headRevisionId: string
}

export interface SessionSteerV2Params {
  key: string
  message: string
  localPathReferences?: string[]
  expected_turn_id: string
  client_request_id: string
  client_message_id: string
  pendingInputId?: string
  requestFingerprint?: string
  expectedRevision?: number
  surface_id?: string
  _source?: { elevated?: string; runMode?: 'safe' | 'full' }
}

export interface Attachment {
  kind: 'inline' | 'staged' | 'workspace' | 'inline_pending' | 'uploading' | 'failed'
  local_id: number
  name: string
  mime: string
  size?: number
  data?: string
  dataUrl?: string
  file_uuid?: string
  expires_at?: number
  ttl_seconds?: number
  error?: string
  file?: File
  workspaceFile?: WorkspaceFileReference
  /** Server-owned bytes restored from the durable pending-input queue. */
  durable_material?: true
  /** User pasted plain text; the Gateway owns the final preview policy. */
  origin?: 'paste'
}

export interface DisplayAttachment {
  workspaceFile?: WorkspaceFileReference
  kind: 'inline' | 'staged' | 'file'
  displayId: string
  renderKey: string
  name: string
  mime: string
  size?: number
  data?: string
  dataUrl?: string
  /** Base64 bytes retained in memory for downloads; never rendered into the DOM. */
  downloadData?: string
  /** Original optimistic upload retained in memory so a sent file stays downloadable. */
  localFile?: File
  download_url?: string
  sha256_ref?: string
  /** Bounded server display diagnostic; it does not revoke a usable read source. */
  missingReason?: string
  /** Exact historical write to recover lazily when its saved material is absent. */
  fileSnapshotRef?: { messageId: string; toolUseId: string }
  /** Session-scoped opaque identity for Workbench preview/import actions. */
  attachmentId?: string
  origin?: 'paste'
}

/**
 * Local delivery state for a same-turn steer that has not yet been proven
 * durable. A pending attempt is deliberately not a transcript message: only
 * an accepted response, typed disposition event, or matching history row may
 * project it into `ChatMessage`.
 */
export type PendingSteerPhase =
  | 'submitting'
  | 'retryable_rejected'
  | 'acceptance_unknown'

export interface PendingSteerAttempt {
  phase: PendingSteerPhase
  /** Immutable idempotent request replayed byte-for-byte on manual retry. */
  request: Readonly<SessionSteerV2Params>
  errorCode?: string
  retryAfterMs?: number
  /** Stop raced admission; the authoritative disposition still decides. */
  stopRequested?: boolean
}

export interface ChatPendingItem {
  turnCommand?: import('./turnCommand').ProjectInitTurnCommand
  /** Stable local identity for keyed rendering and UI actions across peer edits. */
  pendingUiId: string
  text: string
  localPathReferences?: string[]
  /** Annotation batch retained when a follow-up is queued behind an active turn. */
  draftIds?: string[]
  /** Upgrade recovery requires the user to select the page again before sending. */
  retiredAnnotationInput?: boolean
  selectedSkills?: import('./selectedSkills').SelectedSkillRef[]
  pageContext?: import('./pageContext').ChatPageContext
  attachments: Attachment[]
  intent: string | null
  /** Slash-prefixed text that a complete command catalog classified as ordinary input. */
  confirmedPlainText?: boolean
  /** Generic non-v2 queue delivery lease. V2 Steer uses `steerAttempt`. */
  deliveryState?: 'steering' | 'retryable'
  /** Canonical transport identity/state for a not-yet-durable steer. */
  steerAttempt?: PendingSteerAttempt
  /** Session that owned this item when it entered the in-memory queue. */
  ownerSessionKey?: string
  /** chat.send request whose canonical response may carry this item to a child. */
  ownerRequestId?: string
  /** Stable identity shared by IndexedDB WAL and the Gateway staged queue. */
  pendingInputId?: string
  pendingClientRequestId?: string
  pendingClientMessageId?: string
  pendingRequestFingerprint?: string
  pendingServerRevision?: number
  pendingPosition?: number
  pendingWalRevision?: number
  pendingCreatedAt?: number
  /**
   * The stable identity may already exist in a Gateway even when its enqueue
   * acknowledgement was lost.  Keep this provenance across mixed-version or
   * disconnected periods so a local cancel cannot discard the only durable
   * delete intent.
   */
  pendingMayHaveServerCopy?: boolean
  /** Offline drafts may only cross the wire under their original Gateway identity. */
  pendingDeliveryIdentity?: string
  /** A cancelling transport row must become a local editable draft after tombstoning. */
  pendingRetainAfterCancel?: boolean
  /** Browser/server staging lifecycle. Unknown enqueue results remain `saving`. */
  pendingPersistenceState?:
    | 'saving'
    | 'staged'
    | 'local_only'
    | 'retryable'
    | 'cancelling'
}

export interface ChatRouterCell {
  kind: 'real' | 'decoy'
  tier: string
  tiers: string[]
  displayName: string
  model?: string
  provider?: string
  executionKind?: 'single_model' | 'ensemble'
}

export interface ChatRouterTierConfig {
  model: string
  provider?: string
  /** Accepted from legacy snapshots, not used to determine capability. */
  supportsImage?: boolean
  imageOnly: boolean
  ensembleEnabled?: boolean
}

/** UI-only immutable content captured by a successful filesystem operation. */
export interface ToolFileSnapshot {
  kind: 'write' | 'edit'
  path: string
  content: string
  /** Large bodies use session-owned material; content is only a transport preview. */
  sha256_ref?: string
  bytes?: number
  /** Verified display marker; the backend validates original replay only on access. */
  legacy_ref?: { message_id: string; tool_use_id: string; sha256: string; original_chars: number }
  content_unavailable?: true
}

export interface ChatToolCall {
  toolId: string
  name: string
  displayName: string
  groupId?: string
  inputRaw?: string
  inputPreview: string
  isRunning: boolean
  status: '' | 'success' | 'error'
  isError: boolean
  result: string
  resultPreview: string
  /** Persisted history may contain an excerpt instead of the full output. */
  resultTruncated?: boolean
  resultOriginalChars?: number
  executionLogHandle?: string
  fileSnapshot?: ToolFileSnapshot
  sources?: unknown
  isOpen: boolean
  activityOrder?: number
  presentation?: ToolPresentation
}

export type ToolPresentationCategory =
  | 'search'
  | 'file_read'
  | 'network_read'
  | 'command'
  | 'subagent'
  | 'mutation'
  | 'generic'

export interface ToolPresentation {
  category: ToolPresentationCategory
  primaryArguments: string[]
  argumentDisplay: 'primary' | 'all'
  lifecycleDisplay: 'boundary' | 'default'
}

export type ChatToolCallRenderItem = ChatToolCall & {
  renderKey: string
}

// Context travels with an expanded tool payload so the full-result viewer can
// describe the content without trying to reverse-engineer it from its title.
// `inputRaw` is already part of the rendered tool trace; the viewer only uses
// it to extract safe display metadata such as a read_file path.
export interface ToolResultContext {
  toolName?: string
  inputRaw?: string
  section?: 'input' | 'result' | 'error'
  format?: 'diff'
  executionLogHandle?: string
  executionIo?: import('@/utils/chat/executionIo').ExecutionIoSummary
}

export interface ChatToolCallGroup {
  groupId: string
  operationKey: string
  label: string
  iconName: IconName
  calls: ChatToolCallRenderItem[]
  secondary: string
  isRunning: boolean
  isError: boolean
  status: '' | 'success' | 'error'
  activityOrder?: number
}

export type ChatTextPresentation = 'intermediate' | 'answer'

export interface ChatStreamSegment {
  type: 'text' | 'tool-group' | 'interrupt'
  raw?: string
  html?: string
  dirty?: boolean
  presentation?: ChatTextPresentation
  groupId?: string
  operationKey?: string
  approvalId?: string
  activityOrder?: number
}

export type ChatStreamTimelineItem =
  | {
      type: 'text'
      key: string
      html: string
      rawText?: string
      presentation?: ChatTextPresentation
      activityOrder?: number
    }
  | { type: 'tool-group'; key: string; group: ChatToolCallGroup; activityOrder?: number }
  | {
      type: 'interrupt'
      key: string
      approvalId: string
      part: Extract<import('./parts').ChatPart, { type: 'interrupt' }>
      activityOrder?: number
    }

export type ChatRole = 'user' | 'assistant' | 'system' | 'error' | 'router' | string

export type ChatRunStatusState =
  | 'idle'
  | 'queued'
  | 'running'
  | 'approval_pending'
  | 'interrupted'
  | 'failed'
  | 'timeout'
  | 'cancelled'

export type ChatSteerDisposition =
  | 'steering'
  | 'applied'
  | 'promoted'
  | 'cancelled'
  | 'rejected'

export interface ChatSteerCapability {
  mode: 'same_turn' | 'queue_only' | 'disabled'
  expected_turn_id?: string
  input_kinds?: string[]
  reason?: string
}

export type DocumentMutationStatus =
  | 'not_attempted'
  | 'applied'
  | 'not_applied'
  | 'conflict'
  | 'ambiguous'

export type DocumentMutationPhase = 'proposal' | 'commit'

export type DocumentMutationRetryPolicy =
  | 'same_turn'
  | 'new_turn'
  | 'refresh'
  | 'reconcile'
  | 'never'

/**
 * Authoritative document-side effect receipt projected onto one completed turn.
 * Assistant prose and generic task completion never participate in this state.
 */
export interface DocumentMutationOutcome {
  version: number
  status: DocumentMutationStatus
  phase?: DocumentMutationPhase
  code?: string
  retryPolicy?: DocumentMutationRetryPolicy
  attemptId?: string
  changeSetId?: string
  resultRevisionId?: string
  proposalAttempts?: number
  corrected?: boolean
}

export interface ChatRequestDiagnostics {
  phase: 'pre_dispatch' | 'waiting_output' | 'streaming' | 'retry_wait'
  elapsedMs: number
  retries: number
}

export interface ChatTurnOutcome {
  turnId: string
  taskId?: string
  status: string
  /** Client-only provenance: lifecycle/history status outranks a stream receipt. */
  statusSource?: 'task'
  kind?: string
  reason?: string
  cancellationSource?: string
  startedAt?: number | string
  finishedAt?: number | string
  retryable?: boolean
  documentMutationOutcome?: DocumentMutationOutcome
  errorClass?: string
  failureKind?: string
  /** null prevents conflicting/invalid HTTP evidence from being restored by merges. */
  httpStatus?: number | null
  /** null retains invalid/conflicting evidence across notice merges. */
  errorId?: string | null
  /** null keeps conflicting request observations hidden across history refreshes. */
  requestDiagnostics?: ChatRequestDiagnostics | null
  terminalMessage?: string
  retryAfterMs?: number
  statusHistory?: import('./parts').StatusPart[]
  usageCallIndex?: number
  noPriorProviderDispatch?: boolean
  replaySafe?: boolean
  userMessageId?: string
  acceptedRoutingMode?: 'direct' | 'router' | 'ensemble'
  activitySnapshot?: ActivitySnapshotV2
}

export interface ChatRunTask {
  /** Control ownership projected independently from persisted outcome identity. */
  ownershipTaskId?: string
  status?: string
  cancel_requested?: boolean
  cancelRequested?: boolean
  task_id?: string
  taskId?: string
  started_at?: number | string
  startedAt?: number | string
  finished_at?: number | string
  finishedAt?: number | string
  terminal_reason?: string
  terminalReason?: string
  task_group_count?: number
  taskGroupCount?: number
  turn_id?: string
  turnId?: string
  steer_capability?: ChatSteerCapability
  steerCapability?: ChatSteerCapability
  turn_outcome?: Record<string, unknown>
  turnOutcome?: Record<string, unknown>
  document_mutation_outcome?: Record<string, unknown>
  documentMutationOutcome?: Record<string, unknown>
}

export interface ChatRunStatus {
  status: ChatRunStatusState
  label: string
  task: ChatRunTask | null
}

export interface ChatRunStatusSource {
  run_status?: string
  runStatus?: string
  active_task?: ChatRunTask | null
  activeTask?: ChatRunTask | null
  last_task?: ChatRunTask | null
  lastTask?: ChatRunTask | null
}

export interface RawToolCallPayload extends Record<string, unknown> {
  type?: string
  id?: string
  toolId?: string
  tool_use_id?: string
  name?: string
  tool_name?: string
  input?: unknown
  result?: unknown
  file_snapshot?: ToolFileSnapshot
  result_truncated?: boolean
  result_original_chars?: number
  resultTruncated?: boolean
  resultOriginalChars?: number
  user_input_request?: unknown
  content?: unknown
  output?: unknown
  sources?: unknown
  is_error?: boolean
  isError?: boolean
  error?: unknown
  execution_status?: { status?: string }
  groupId?: string
  group_id?: string
  presentation?: ChatTextPresentation
  tool_presentation?: ToolPresentation
}

export interface ChatTimelineSegment extends Record<string, unknown> {
  type?: string
  raw?: string
  text?: string
  presentation?: ChatTextPresentation
  groupId?: string
  group_id?: string
  approvalId?: string
  approval_id?: string
  activityOrder?: number
}

export interface ChatModelCallSegment {
  model_call_id?: string
  modelCallId?: string
  iteration?: number
  start_codepoint?: number
  startCodepoint?: number
  end_codepoint?: number
  endCodepoint?: number
}

export interface ChatExecutionLeg {
  index?: number
  kind?: string
  provider?: string
  model?: string
  plan_id?: string
  execution_id?: string
  call_kind?: string
  reason?: string
}

export interface ChatUsagePayload {
  model?: string
  routed_model?: string
  input_tokens?: number
  inputTokens?: number
  output_tokens?: number
  outputTokens?: number
  cached_tokens?: number
  reasoning_tokens?: number
  cost_usd?: number
  costUsd?: number
  routed_tier?: string
  routing_source?: string
  total_savings_pct?: number
  totalSavingsPct?: number
  total_savings_usd?: number
  totalSavingsUsd?: number
  savings_usd?: number
  savingsUsd?: number
  savings_pct?: number
  savingsPct?: number
  model_usage_breakdown?: ChatEnsembleUsageRow[]
  modelUsageBreakdown?: ChatEnsembleUsageRow[]
  ensemble_trace?: ChatEnsembleTrace
  ensembleTrace?: ChatEnsembleTrace
  route_plan?: Record<string, unknown>
  routePlan?: Record<string, unknown>
  execution_legs?: ChatExecutionLeg[]
  executionLegs?: ChatExecutionLeg[]
  model_call_segments?: ChatModelCallSegment[]
  modelCallSegments?: ChatModelCallSegment[]
  /** Physical provider call whose visible output owns the route card. */
  router_model_call_id?: string
  routerModelCallId?: string
  router_iteration?: number
  routerIteration?: number
  /** Per-turn ledger coverage. Older gateways omit these additive fields. */
  coverage_status?: string
  coverageStatus?: string
  usage_unknown?: boolean
  usageUnknown?: boolean
  unknown_usage_events?: number
  unknownUsageEvents?: number
  /** V017 routing-decision id — presence is what makes a turn rateable. */
  decision_id?: string
  __savings_ui_suppressed?: boolean
  [key: string]: unknown
}

export interface ChatEnsembleUsageRow {
  role?: string
  profile?: string
  label?: string
  provider?: string
  model?: string
  sample_index?: number
  input_tokens?: number
  inputTokens?: number
  output_tokens?: number
  outputTokens?: number
  reasoning_tokens?: number
  reasoningTokens?: number
  cached_tokens?: number
  cachedTokens?: number
  cache_write_tokens?: number
  cacheWriteTokens?: number
  billed_cost?: number
  billedCost?: number
  cost_usd?: number
  costUsd?: number
  cost_source?: string
  costSource?: string
  elapsed_ms?: number
  elapsedMs?: number
  ok?: boolean
  error?: string
  error_code?: string
  errorCode?: string
  [key: string]: unknown
}

export interface ChatEnsembleTrace {
  mode?: string
  profile?: string
  successful_proposers?: number
  total_candidates?: number
  fallback_used?: boolean
  fallback_reason?: string
  final_request_role?: string
  llm_request_count?: number
  candidates?: ChatEnsembleUsageRow[]
  [key: string]: unknown
}

export interface ChatEnsembleMetaModel {
  role: string
  label: string
  provider: string
  model: string
  modelShort: string
  input: number
  output: number
  costUsd: number
  sampleIndex?: number
  // Per-member lifecycle from live progress or a settled ensemble trace.
  status?: 'running' | 'done' | 'failed' | 'skipped'
  elapsedMs?: number
  error?: string
  errorCode?: string
}

export interface ChatEnsembleMeta {
  profile: string
  modelCount: number
  totalCandidates: number
  requestCount: number
  fallbackUsed: boolean
  fallbackReason: string
  costUsd: number
  savedUsd: number
  savedPct: number
  models: ChatEnsembleMetaModel[]
}

/** Per-turn model reasoning captured from thinking deltas / done backfill. */
export interface ChatReasoning {
  text: string
  seconds: number
}

export type ActivitySnapshotEntry = Record<string, unknown> & {
  type: 'phase' | 'reasoning' | 'segment' | 'interrupt' | 'maintenance'
  id: string
  order: number
}

export interface ActivitySnapshotV2 {
  version: 2
  taskId: string
  turnId: string
  complete: boolean
  reasoningUtf16Length?: number
  entries: ActivitySnapshotEntry[]
  checksum?: string
}

/** A non-conversational maintenance event rendered inside transcript chronology. */
export interface ChatMaintenanceEvent {
  providerRecovery?: import('./parts').ProviderRecovery
  httpStatus?: number
  failureKind?: string
  kind: 'context_compaction'
  compactionId: string
  source: string
  state: 'running' | 'completed' | 'skipped' | 'stale' | 'cancelled' | 'failed'
  durability: string
  detail?: string
  reason?: string
  removedCount?: number
  keptCount?: number
  /** This event marks a durable summary/archive boundary in canonical history. */
  historyArchived?: boolean
  /** Whether every original row remains available across that boundary. */
  canonicalComplete?: boolean | null
}

/** Visible range in a durable assistant body shared by split history rows. */
export interface ChatContentSlice {
  startCodepoint: number
  endCodepoint: number
}

export interface ChatMessage {
  role: ChatRole
  text: string
  /** Explicit local selections; presentation only, canonical paths remain in text. */
  localPathReferences?: string[]
  ts: string | number | null
  /** Stable client-only identity for optimistic rows before the backend assigns messageId. */
  clientId?: string
  reasoning?: ChatReasoning
  /** Structured physical-call reasoning retained across live-to-history sync. */
  reasoningBlocks?: import('./turnlog').ReasoningBlock[]
  activitySnapshot?: ActivitySnapshotV2
  activitySnapshotIncomplete?: boolean
  /** Live physical execution model; never overwrites the logical route decision. */
  routerExecutionModel?: string
  routerDecision?: ConversationRoutingSnapshot | null
  /** Routing-only usage projection for a split historical answer segment. */
  routerUsage?: ChatUsagePayload
  routerModelCallId?: string
  routerIteration?: number
  artifacts?: ArtifactPayload[]
  tool_calls?: RawToolCallPayload[]
  planRevisions?: import('./plans').PlanRevisionSnapshot[]
  timeline?: ChatTimelineSegment[]
  attachments?: DisplayAttachment[]
  selectedSkills?: import('./selectedSkills').SelectedSkillRef[]
  promptAnnotations?: PromptAnnotationSnapshot[]
  provenanceKind?: string
  provenanceSourceSessionKey?: string
  provenanceSourceTool?: string
  /** Durable causal turn identity restored from transcript turn_context. */
  turnId?: string
  /** Internal-input provenance used by presentation-only compatibility rules. */
  turnInputMode?: string
  /** Runtime turn kind used by presentation-only compatibility rules. */
  turnRunKind?: string
  /** Same-turn input lifecycle, sourced only from durable context or typed events. */
  inputDisposition?: ChatSteerDisposition
  /** Monotonic server revision for the disposition state machine. */
  inputDispositionRevision?: number
  steerClientRequestId?: string
  steerClientMessageId?: string
  /** Physical model call that durably applied this same-turn adjustment. */
  steerModelCallId?: string
  steerAppliedIteration?: number
  steerRestored?: boolean
  /** Local Stop was requested; the server disposition remains authoritative. */
  steerStopRequested?: boolean
  /** Original turn when this accepted adjustment was promoted into a follow-up. */
  promotedFromTurnId?: string
  turnOutcome?: ChatTurnOutcome
  interrupted?: boolean
  routerState?: string
  routerSettled?: boolean
  /** Display-only replay provenance; the router may still belong to an active turn. */
  routerReplayed?: boolean
  // Live-accumulated ensemble members for the in-flight router strip, grown by
  // `session.event.ensemble_progress` deltas before the final `done` arrives.
  ensemble?: ChatEnsembleMeta
  messageId?: string
  /** Metadata-only pointer for bounded legacy transcript reads. */
  contentRef?: {
    version: 1
    sessionKey: string
    sessionId: string
    messageId: string
    source?: 'active' | 'compacted'
    view?: 'raw' | 'display'
    byteLength?: number
    revision?: string
    sha256?: string
  }
  /** Visible codepoint range when this row was split from a durable body. */
  contentSlice?: ChatContentSlice
  /** Display body completeness, separate from history page completeness. */
  previewComplete?: boolean
  historyPayloadPreview?: import('@/modules/sessionReadLifecycle').SessionReadPayloadPreview
  /** Locally hydrated details, retained only across the same storage revision. */
  detailsCompleteRevision?: string
  contentRevision?: string
  contentAvailability?: 'ready' | 'preparing' | 'unavailable'
  /** Bounded history has no safe contentRef for this row; body remains authoritative in storage. */
  contentUnavailableReason?:
    | 'content_metadata_pending'
    | 'display_projection_too_large'
    | 'content_reference_unavailable'
  usage?: ChatUsagePayload
  turn_usage?: ChatUsagePayload
  model?: string
  input?: number
  input_tokens?: number
  output?: number
  output_tokens?: number
  restoredFromHistory?: boolean
  /** Durable transcript maintenance restored from chat.history metadata. */
  maintenance?: ChatMaintenanceEvent
  statusHistory?: import('./parts').StatusPart[]
  /** Live approval/clarify snapshots referenced by interrupt timeline segments. */
  interrupts?: Extract<import('./parts').ChatPart, { type: 'interrupt' }>[]
  stopNotice?: boolean
  /** Client terminal error retained until history contains a durable error row. */
  terminalNotice?: boolean
  /** Typed terminal error code (e.g. 'sandbox_threshold_exceeded') carried on
   *  role:'error' messages so the renderer can offer a recovery action. */
  errorCode?: string
  modelCapacity?: import('@/modules/providerConfiguration').ModelCapacityFailure
}

export interface ChatMessageMeta {
  model: string
  modelShort: string
  input: number
  output: number
  hasTokens: boolean
  cachedTokens: number
  reasoningTokens: number
  costUsd: number
  billedCostUsd?: number
  estimatedCostUsd?: number
  missingCostEntries?: number
  hasSaved: boolean
  savedLabel: string
  turnSavedPct?: number
  ensemble?: ChatEnsembleMeta
  /** Normalized additive coverage metadata from the per-turn usage receipt. */
  coverageStatus?: string
  usageUnknown?: boolean
  unknownUsageEvents?: number
  /** True when at least one measured token/cost fact contributes to the receipt. */
  hasKnownUsage?: boolean
  /** Routing-decision id from turn usage; thumbs render only when present. */
  decisionId?: string
}

export interface ChatCreatedSessionLink {
  callId: string
  sessionKey: string
  title?: string
}

export interface ChatRenderedMessage {
  /** Ephemeral input drafts, attached by the live owner only; absent in history. */
  toolInputPreviews?: import('./toolInputPreview').LiveToolInputPreview[]
  id?: string
  clientId?: string
  sourceIndex?: number
  skillLoads?: import('./skillLoads').SkillLoadReceipt[]
  role: string
  displayRole: string
  roleLabel: string
  text: string
  localPathReferences?: string[]
  timeStr: string
  /** Raw message timestamp (epoch ms or ISO string) so components can derive a
   *  live relative + absolute label without re-running the renderedMessages map. */
  ts?: string | number | null
  showHeader: boolean
  isStreaming?: boolean
  messageId?: string
  /** Metadata-only pointer for bounded historical transcript content. */
  contentRef?: ChatMessage['contentRef']
  /** Visible codepoint range when this row was split from a durable body. */
  contentSlice?: ChatContentSlice
  /** Display body completeness, separate from history page completeness. */
  previewComplete?: boolean
  historyPayloadPreview?: ChatMessage['historyPayloadPreview']
  contentRevision?: string
  contentAvailability?: ChatMessage['contentAvailability']
  /** Bounded history has no safe contentRef for this row; body remains authoritative in storage. */
  contentUnavailableReason?: ChatMessage['contentUnavailableReason']
  restoredFromHistory?: boolean
  /** Durable server turn identity restored from transcript context once assigned. */
  turnId?: string
  /** Stable identity of the owning user turn for client-only UI continuity. */
  turnKey?: string
  /** Internal-input provenance copied from the source ChatMessage. */
  turnInputMode?: string
  /** Runtime turn kind copied from the source ChatMessage. */
  turnRunKind?: string
  inputDisposition?: ChatSteerDisposition
  maintenance?: ChatMaintenanceEvent
  inputDispositionRevision?: number
  turnOutcome?: ChatTurnOutcome
  hasAttachments?: boolean
  attachments?: DisplayAttachment[]
  selectedSkills?: import('./selectedSkills').SelectedSkillRef[]
  promptAnnotations?: PromptAnnotationSnapshot[]
  /** Explicit placement for successful sessions_spawn cards. An empty array
   *  suppresses the source card after it is rehomed below the parent reply. */
  createdSessionLinks?: ChatCreatedSessionLink[]
  /** Versioned references returned by a structured session_search result. */
  sessionReferences?: import('./references').SessionReferenceV1[]
  toolCalls?: ChatToolCall[]
  planRevisions?: import('./plans').PlanRevisionSnapshot[]
  timelineItems?: ChatStreamTimelineItem[]
  artifacts?: ArtifactPayload[]
  meta?: ChatMessageMeta
  reasoning?: ChatReasoning
  /** Structured physical-call reasoning retained across live-to-history sync. */
  reasoningBlocks?: import('./turnlog').ReasoningBlock[]
  activitySnapshot?: ActivitySnapshotV2
  activitySnapshotIncomplete?: boolean
  interrupted?: boolean
  /** The turn ended with a terminal error after this partial assistant output. */
  terminalFailure?: boolean
  provenanceKind?: string
  provenanceSourceSessionKey?: string
  provenanceSourceTool?: string
  daySeparator?: boolean
  dayLabel?: string
  isRouterStrip?: boolean
  /** Stable per-card render identity; preserved during terminal reconciliation. */
  routerTurnKey?: string
  routerModelCallId?: string
  routerIteration?: number
  routerState?: string
  routerSource?: string
  routerObserve?: boolean
  routerStatic?: boolean
  /** Freeze an already observed route without claiming that its active call completed. */
  routerReplayed?: boolean
  routerSettled?: boolean
  routerPanel?: string
  routerMode?: import('./modelRouting').ModelRoutingMode
  ensemble?: ChatEnsembleMeta
  gridCells?: ChatRouterCell[]
  winnerIdx?: number
  /** Authoritative model from the historical routing decision, independent of UI cells. */
  routerSelectedModel?: string
  /** Current or terminal physical execution model, independent of the route decision. */
  routerExecutionModel?: string
  parts?: import('./parts').ChatPart[]
  sources?: import('./parts').SourcePart[]
  statusHistory?: import('./parts').StatusPart[]
  stopNotice?: boolean
  /** Typed terminal error code, propagated from the raw message so the error
   *  card can render a recovery action (e.g. resume after a sandbox pause). */
  errorCode?: string
  modelCapacity?: import('@/modules/providerConfiguration').ModelCapacityFailure
}
