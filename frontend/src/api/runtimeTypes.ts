import type { SubjectResponse } from './types'
import type { ProgressRevision, ProgressSnapshot } from './progress'
import type { Interaction, InteractionRef } from './interactions'

export interface ApiErrorDetail {
  code: string
  message: string
  provider_id?: string | null
  field?: string | null
}

export interface ApiErrorBody {
  detail: string
  error?: ApiErrorDetail
}

export type ProviderKind =
  | 'google'
  | 'openai'
  | 'anthropic'
  | 'openai_compatible'
  | 'anthropic_compatible'

export type SearchProvider = 'tavily' | 'brave' | 'serper' | 'exa'

export const SEARCH_ERROR_CODES = [
  'auth_error',
  'quota_exceeded',
  'network_error',
  'missing_key',
] as const

export type SearchErrorCode = (typeof SEARCH_ERROR_CODES)[number]

export interface SearchErrorPayload {
  code: SearchErrorCode | string
  provider?: string | null
  status_code?: number | null
  message: string
  settings_url?: string | null
}

export interface EvidenceCoverage {
  stop_reason?: string
  missing_target_ids?: string[]
  passages_by_target?: Record<string, string[]>
}

export interface EvidenceDefect {
  subtopic_id?: string
  claim_id?: string | null
  code: string
  message: string
}

export interface StageDetails {
  search_errors?: SearchErrorPayload[]
  evidence_coverage?: EvidenceCoverage
  defects?: EvidenceDefect[]
  repair_attempts?: number
  stop_reason?: string | null
}

export type StageStatus = 'running' | 'done' | 'validating' | 'committing' | 'error'

export interface StageEvent {
  stage: string
  label: string
  status: StageStatus
  detail?: string
  details?: StageDetails
  timestamp: string
  turn_id?: string
  thread_id?: string
}

export interface ActiveRunInfo {
  run_id: string
  stream_cursor?: string | null
  status: 'running' | string
  current_stage: StageEvent | null
  stages: StageEvent[]
  started_at: string
  provider_id?: string | null
  model_id?: string | null
}

export interface SessionStopResponse {
  session_id: string
  stopped: boolean
  session_status: string
  run_status: string | null
}

export interface ReadinessSubtopicRef {
  id: string
  title: string
  topic_id?: string
  topic_title?: string
}

export interface ReadinessResult {
  ready: boolean
  code: string | null
  subject_id: string
  subtopic_id?: string | null
  topic_id?: string | null
  topic_title?: string | null
  missing_subtopics: ReadinessSubtopicRef[]
  sibling_unpacked: Array<{ id: string; title: string }>
}

export interface KnowledgePackStatusItem {
  subtopic_id: string
  topic_id: string
  topic_title: string
  subtopic_title: string
  has_active_pack: boolean
  status: string
  pack_id: string | null
  active_revision: number | null
  latest_revision: number
  updated_at: string | null
  claim_count: number
  valid_until: string | null
}

export interface KnowledgePackListResponse {
  subject_id: string
  total_subtopics: number
  packed_count: number
  missing_count: number
  items: KnowledgePackStatusItem[]
}

export interface KnowledgePackLocator {
  source_id?: string
  section?: string
  url?: string
  quote?: string
  [key: string]: unknown
}

export interface KnowledgePackClaim {
  claim_id: string
  statement: string
  claim_type: string
  scope?: Record<string, unknown>
  source_ids: string[]
  locators: Array<KnowledgePackLocator | string>
  outcome?: string
  [key: string]: unknown
}

export interface KnowledgePackMisconception {
  misconception_id?: string
  misconception: string
  correction: string
  claim_ids?: string[]
  source_ids?: string[]
  [key: string]: unknown
}

export interface KnowledgePackRevisionSummary {
  revision: number
  revision_id: string
  content_digest: string
  status: string
  author: string | null
  valid_until: string | null
  created_at: string
  reviewed_at: string | null
  published_at: string | null
  superseded_at: string | null
  restored_from_revision?: number | null
  restorable?: boolean
}

export interface KnowledgePackDraft {
  pack_id?: string
  subtopic_id: string
  title: string
  version_scope?: string
  valid_until?: string | null
  outcomes?: Record<string, string> | string[]
  sources?: Array<string | CandidateSource>
  claims: KnowledgePackClaim[]
  misconceptions?: KnowledgePackMisconception[]
  [key: string]: unknown
}

export interface KnowledgePackDetailResponse {
  pack_id: string
  subject_id: string
  subtopic_id: string
  status: string
  active_revision: number | null
  latest_revision: number
  revision: number
  revision_id: string
  content_digest: string
  author: string | null
  valid_until: string | null
  created_at: string
  updated_at: string
  pack: KnowledgePackDraft
  claims: KnowledgePackClaim[]
  dependencies: Array<Record<string, unknown>>
  revisions: KnowledgePackRevisionSummary[]
  stale_reason?: string | null
  verification?: { actor: string; verified_at: string } | null
  approval?: { actor: string; kind: string; reviewed_at: string | null } | null
  evidence_summary?: {
    claim_ids: string[]
    repair_attempts: number
    sources: ReadSourcePayload[]
  } | null
  restored_from_revision?: number | null
}

export interface CandidateSource {
  id: string
  title?: string
  url?: string | null
  local_path?: string | null
  snippet?: string
  authority_type?: string
  evidence_quality?: string
  status?: string
  read?: boolean
  [key: string]: unknown
}

export interface ReadSourcePayload {
  id?: string
  source_id?: string
  title?: string
  url?: string | null
  local_path?: string | null
  kind?: string
  excerpt: string
  [key: string]: unknown
}

export interface ResearchActivationConflict {
  kind: 'research_activation_conflict'
  subject_id: string
  scope_changed: boolean
  conflicts: Array<{
    subtopic_id: string
    revision: number | null
    reason: 'protected_edit' | 'revision_changed'
  }>
  expected_progress: ProgressRevision
}

export type ResearchActivationDecision = 'keep' | 'replace'

export const RESEARCH_ACTIVATION_DECISIONS = {
  keep: 'keep',
  replace: 'replace',
} as const satisfies Record<string, ResearchActivationDecision>

export interface OnboardingSubtopicDraft {
  id: string
  title: string
  description?: string
  order_index?: number
  tier?: string
  outcomes?: Record<string, string>
  prerequisites?: string[]
  source_ids?: string[]
}

export interface OnboardingTopicDraft {
  id: string
  title: string
  description?: string
  order_index?: number
  subtopics: OnboardingSubtopicDraft[]
}

export interface OnboardingSubjectDraft {
  id?: string
  title?: string
  description?: string
  goal?: {
    why?: string
    purpose?: string
    success_looks_like?: string[]
    constraints?: string[]
    out_of_scope?: string[]
    urgency?: string
    target_depth?: string
    target_date?: string | null
    coaching_profile?: string
  }
  cadence?: {
    frequency?: string
    target_session_minutes?: number
    days_between_nudges?: number
    sessions_per_week?: number | null
    preferred_days?: string[]
  }
  milestones?: Array<{
    id?: string
    label?: string
    description?: string
    default_level?: number
  }>
  [key: string]: unknown
}

// --- Conversational Subject Drafts (#45) ---

export type SubjectDraftProposalStatus =
  | 'pending'
  | 'accepted'
  | 'declined'
  | 'changes_requested'
  | 'stale'
  | 'superseded'

export interface SubjectDraftProposal {
  id: string
  draft_id: string
  base_revision: number
  proposal_revision?: number
  section: string
  field_key: string
  topic_id?: string | null
  value: unknown
  summary: string
  rationale: string
  source_ids: string[]
  reviewed_source_ids?: string[] | null
  effective_source_ids?: string[]
  status: SubjectDraftProposalStatus
  stale_reason: string | null
  needs_review: boolean
  review_reason: string | null
  user_value?: unknown
  accepted_value?: unknown
  created_at: string
  resolved_at: string | null
}

export interface SubjectDraftMessage {
  id: string
  draft_id?: string
  role: 'user' | 'assistant' | string
  content: string
  metadata?: Record<string, unknown>
  position?: number
  created_at?: string
}

export interface SubjectDraftDocument {
  subject: OnboardingSubjectDraft
  topics: OnboardingTopicDraft[]
  sources: CandidateSource[]
}

export interface SubjectDraftResearchState {
  grounding_ready?: boolean
  read_sources?: ReadSourcePayload[]
  search_sources?: CandidateSource[]
  search_errors?: SearchErrorPayload[]
  search_primary_ok?: boolean
  local_paths?: string[]
  use_web_search?: boolean
  query?: string | null
  scope_signature?: string | null
  [key: string]: unknown
}

export interface SubjectReadReplacement {
  source_id: string
  title: string
  url?: string | null
  excerpt?: string | null
  [key: string]: unknown
}

export interface SubjectUnmetRequirement {
  code: string
  requirement: string
  message?: string
  reasons?: string[]
  field?: string
  source_id?: string
  origins?: string[]
  read_replacements?: SubjectReadReplacement[]
  [key: string]: unknown
}

export interface SubjectValidationError {
  code: string
  field?: string
  message: string
  attempt?: number
  timestamp?: string
  stage?: string
  severity?: string
  source_id?: string
  origins?: string[]
  read_replacements?: SubjectReadReplacement[]
  replacement_review_required?: boolean
  [key: string]: unknown
}

export interface SubjectDraftRepairAttempt {
  attempt?: number
  stage?: string
  timestamp?: string
  errors?: SubjectValidationError[]
  [key: string]: unknown
}

export interface SubjectDraftRepairState {
  attempts?: number
  max_attempts?: number
  exhausted?: boolean
  errors?: SubjectValidationError[]
  history?: SubjectDraftRepairAttempt[]
  updated_at?: string
  [key: string]: unknown
}

export interface SubjectDraftState {
  progress?: ProgressSnapshot | null
  conclusion?: string | null
  continuation?: { proposal_id: string } | null
  id: string
  draft_id: string
  thread_id: string
  status: string
  revision: number
  mode?: 'create' | 'edit'
  edit_id?: string | null
  subject_id?: string | null
  base_draft?: SubjectDraftDocument | null
  base_fingerprint?: string | null
  review_fingerprint?: string | null
  diff?: SubjectEditDiff | null
  has_changes?: boolean
  can_apply?: boolean
  draft: SubjectDraftDocument
  subject: OnboardingSubjectDraft
  topics: OnboardingTopicDraft[]
  sources: CandidateSource[]
  proposals: SubjectDraftProposal[]
  pending_proposals: SubjectDraftProposal[]
  latest_proposal: SubjectDraftProposal | null
  messages: SubjectDraftMessage[]
  conversation: SubjectDraftMessage[]
  research?: SubjectDraftResearchState
  grounding_ready: boolean
  search_primary_ok?: boolean
  read_sources: ReadSourcePayload[]
  search_sources?: CandidateSource[]
  search_errors: SearchErrorPayload[]
  unmet_requirements?: SubjectUnmetRequirement[]
  validation_errors?: SubjectValidationError[]
  repair_errors?: SubjectValidationError[]
  repair_trace?: SubjectDraftRepairAttempt[]
  provider_id?: string | null
  model_id?: string | null
  created_subject_id?: string | null
  handoff?: Record<string, unknown> | null
  created_at?: string
  updated_at?: string
}

export type BuilderProposalDecision = 'accept' | 'decline' | 'request_changes'

export interface BuilderDecisionRequest {
  decision: BuilderProposalDecision
  revision: number
  proposal_revision: number
  feedback: string
  value?: unknown
  source_ids?: string[]
}

export interface BuilderProposalDecisionChoice {
  decision: BuilderProposalDecision
  feedback?: string
  value?: unknown
  source_ids?: string[]
}

export interface SubjectDraftCreateRequest {
  prompt?: string | null
  message?: string | null
  title?: string | null
  description?: string | null
  goal?: unknown
  milestones?: unknown
  cadence?: unknown
  use_web_search?: boolean | null
  local_paths?: string[] | null
  provider_id?: string | null
  model_id?: string | null
}

export interface SubjectDraftUpdateRequest {
  revision?: number
  expected_revision?: number
  draft?: SubjectDraftDocument
  subject?: Record<string, unknown>
  topics?: OnboardingTopicDraft[]
  sources?: CandidateSource[]
  section?: string
  value?: unknown
}

export interface SubjectDraftMessageRequest {
  draft_id?: string | null
  message?: string | null
  content?: string | null
  prompt?: string | null
  revision?: number | null
  action?: string | null
  use_web_search?: boolean | null
  local_paths?: string[] | null
  provider_id?: string | null
  model_id?: string | null
}

export interface SubjectEditStreamRequest extends SubjectDraftMessageRequest {
  subject_id?: string | null
  edit_id?: string | null
}

export interface SubjectDraftProposalResolveRequest {
  revision?: number
  expected_revision?: number
  proposal_revision?: number
  value?: unknown
  edited_value?: unknown
  proposed_value?: unknown
  source_ids?: string[] | null
  decision?: string
}

export interface SubjectDraftResearchRequest {
  revision?: number
  expected_revision?: number
  use_web_search?: boolean | null
  local_paths?: string[] | null
}

export interface SubjectDraftCreateSubjectRequest {
  revision?: number
  expected_revision?: number
}

export interface SubjectDraftFinalEventData extends Partial<SubjectDraftState> {
  thread_id: string
  draft_id: string
  draft: SubjectDraftDocument
  assistant_message?: string | null
  proposal?: SubjectDraftProposal | null
  usage?: TurnUsageOut | null
  created_subject_id?: string | null
  cancelled?: boolean
  summary?: string | null
  validation_errors?: SubjectValidationError[]
}

export type SubjectDraftStreamEvent =
  | { type: 'progress'; data: ProgressSnapshot }
  | { type: 'stage'; data: StageEvent }
  | { type: 'token'; data: { text: string; thread_id?: string; draft_id?: string } }
  | { type: 'thinking'; data: { text: string; thread_id?: string; draft_id?: string } }
  | { type: 'tool:start'; data: { call_id: string; name: string; input: unknown; thread_id?: string } }
  | { type: 'tool:end'; data: { call_id: string; name: string; output: unknown; status: 'ok' | 'error'; thread_id?: string } }
  | {
      type: 'interrupt'
      data: {
        interrupt_id?: string | null
        payload: unknown
        thread_id?: string
        draft_id?: string
      }
    }
  | { type: 'final'; data: SubjectDraftFinalEventData }
  | { type: 'debug'; data: BuilderDebugEvent }
  | {
      type: 'done'
      data: {
        thread_id?: string
        draft_id?: string
        interrupted?: boolean
        aborted?: boolean
        created_subject_id?: string | null
        duration_ms?: number
      }
    }
  | { type: 'error'; data: ChatErrorEventData }

export interface SubjectDraftCreateSubjectResponse extends Partial<SubjectResponse> {
  created_subject_id: string
  subject: SubjectResponse
  subject_id?: string
  idempotent: boolean
  draft: SubjectDraftState
  handoff: Record<string, unknown> | null
  handoff_error?: string | null
}

// --- AI-assisted Subject editing (#46) ---

export interface SubjectEditDiffChange {
  kind: 'subject' | 'topic' | 'subtopic' | 'source' | string
  action: 'added' | 'updated' | 'removed' | string
  path?: string
  label?: string
  id?: string
  topic_id?: string | null
  title?: string
  before?: unknown
  after?: unknown
  archived_on_apply?: boolean | null
}

export interface SubjectEditDiff {
  changes: SubjectEditDiffChange[]
  has_changes: boolean
  counts?: Record<string, number>
}

export interface SubjectEditState extends SubjectDraftState {
  mode: 'edit'
  edit_id: string
  subject_id: string
  diff: SubjectEditDiff
  has_changes: boolean
  can_apply: boolean
}

export interface SubjectEditCreateRequest {
  message?: string | null
  prompt?: string | null
  use_web_search?: boolean | null
  local_paths?: string[] | null
  provider_id?: string | null
  model_id?: string | null
}

export interface SubjectEditApplyRequest {
  revision?: number
  expected_revision?: number
  review_fingerprint?: string
}

export interface SubjectEditApplyResponse extends Partial<SubjectResponse> {
  subject_id: string
  subject: SubjectResponse
  edit_id: string
  idempotent: boolean
  applied: boolean
  diff: SubjectEditDiff | null
  draft: SubjectEditState
  edit: SubjectEditState
  handoff: Record<string, unknown> | null
  handoff_error?: string | null
}

export interface SubjectEditApplyActionResult {
  ok: boolean
  code?: string | null
  error?: string | null
  field?: string | null
  validationErrors?: SubjectValidationError[]
}

export interface ResearchBatchContext {
  topicId?: string
  topicTitle?: string
  subtopicIds?: string[]
  localPaths?: string[]
}

export interface ProviderOut {
  id: string
  name: string
  kind: ProviderKind
  base_url: string | null
  has_key: boolean
  api_key_masked: string | null
  extra_headers: Record<string, string>
  default_model: string | null
  is_enabled: boolean
  created_at: string
  updated_at: string
}

export interface ProviderCreate {
  id?: string
  name: string
  kind: ProviderKind
  base_url?: string | null
  api_key?: string | null
  extra_headers?: Record<string, string>
  default_model?: string | null
  is_enabled?: boolean
}

export interface ProviderUpdate {
  name?: string
  kind?: ProviderKind
  base_url?: string | null
  api_key?: string | null
  extra_headers?: Record<string, string>
  default_model?: string | null
  is_enabled?: boolean
}

export interface ProviderTestResult {
  ok: boolean
  provider_id: string
  latency_ms: number | null
  model_count: number | null
  detail: string
  error: ApiErrorDetail | null
}

export interface SearchSettingsOut {
  provider: SearchProvider
  base_url: string | null
  has_key: boolean
  api_key_masked: string | null
  is_enabled: boolean
  fallback_enabled: boolean
  updated_at: string
}

export interface SearchSettingsUpdate {
  provider?: SearchProvider
  base_url?: string | null
  api_key?: string | null
  is_enabled?: boolean
  fallback_enabled?: boolean
}

export interface SearchTestRequest {
  provider?: SearchProvider
  base_url?: string | null
  api_key?: string | null
}

export interface SearchTestResult {
  ok: boolean
  provider: SearchProvider | string
  latency_ms: number | null
  result_count: number | null
  detail: string
  error: ApiErrorDetail | null
}

export interface ProviderModelsPreviewRequest {
  provider_id?: string | null
  kind: ProviderKind
  base_url?: string | null
  api_key?: string | null
  extra_headers?: Record<string, string>
}

export type ProviderModelSource = 'discovered' | 'manual'
export type DiscoveryStatus = 'ok' | 'cached' | 'unsupported' | 'error'

export interface ProviderModelOut {
  model_id: string
  display_name: string | null
  source: ProviderModelSource
  capabilities: Record<string, unknown>
  fetched_at: string
}

export interface ProviderModelsResponse {
  provider_id: string
  models: ProviderModelOut[]
  discovered_count: number
  manual_count: number
  discovery_status: DiscoveryStatus
  error: ApiErrorDetail | null
  fetched_at: string | null
}

export interface ManualModelCreate {
  model_id: string
  display_name?: string | null
}

export interface ToolCallSummary {
  call_id: string
  name: string
  input?: unknown
  output?: unknown
  status: 'running' | 'ok' | 'error' | 'aborted'
  undone?: boolean
  undone_message?: string | null
}

export interface VisualArtifactPayloadFields {
  description?: string
  html_content?: string
  css_content?: string
  js_content?: string
  shared_css_tokens_enabled?: boolean
  subject_id?: string
  subtopic_id?: string | null
}

export interface ArtifactItem extends VisualArtifactPayloadFields {
  artifact_id: string
  title: string | null
  kind: string
  content: string
  turn_id?: string
}

export interface PendingInterrupt {
  interrupt_id: string | null
  payload: unknown
  thread_id: string
  turn_id?: string
  interaction?: Interaction | null
}

export interface SessionTurnOut {
  id: string
  session_id: string
  role: 'user' | 'assistant' | 'system' | 'tool' | string
  content: string
  thinking: string | null
  tool_calls: Array<Record<string, unknown>>
  provider_id: string | null
  model_id: string | null
  metadata: Record<string, unknown>
  position: number
  created_at: string
}

export interface SideQuestionQuoteOut {
  text: string
  turn_id: string | null
}

export interface SideQuestionGroupOut {
  id: string
  title: string
  status?: 'open' | 'frozen' | string
  frozen?: boolean
  frozen_at?: string | null
  frozen_by_turn_id?: string | null
  title_source?: 'derived' | 'model' | string
  quote?: SideQuestionQuoteOut | null
  anchor_turn_id?: string | null
  created_at?: string
}

export interface SideQuestionInput {
  group_id?: string | null
  quote?: SideQuestionQuoteOut | string | null
}

export interface SideQuestionTitleSettings {
  provider_id: string | null
  model_id: string | null
  configured: boolean
}

export interface SideQuestionTitleSettingsUpdate {
  provider_id?: string | null
  model_id?: string | null
}

export interface RunRecovery {
  status: string
  detail: string
  message: string
}

export const RESUMABLE_RECOVERY_DETAILS: ReadonlySet<string> = new Set([
  'anchor_receipt_available',
  'anchor_commit_not_found',
  'research_receipt_available',
  'assessment_receipt_available',
  'assessment_commit_not_found',
  'research_commit_not_found',
])

export interface SessionTurnsResponse {
  session_id: string
  thread_id: string | null
  turns: SessionTurnOut[]
  has_pending_interrupt: boolean
  pending_interrupt: PendingInterrupt | null
  session_status?: 'active' | 'paused' | 'closed' | string
  active_run?: ActiveRunInfo | null
  stalled_at?: string[]
  run_recovery?: RunRecovery | null
  side_question_groups?: SideQuestionGroupOut[]
  progress?: ProgressSnapshot | null
  progress_history?: ProgressSnapshot[]
  interactions?: Interaction[]
  assessment_receipts?: StudyTimelineEvent[]
}

export interface LearnProviderFallback {
  provider_id: string
  provider_updated_at: string
  model_id: string
  subject_id: string
  data_scope: 'learn_session_context'
  capabilities: ('tool_calling' | 'structured_output')[]
  max_estimated_cost_usd: number
}

export interface ChatStreamRequest {
  session_id: string
  message?: string
  provider_id?: string | null
  model_id?: string | null
  topic_id?: string | null
  subtopic_ids?: string[] | null
  local_paths?: string[] | null
  artifact_id?: string | null
  resume_checkpoint?: boolean
  opener?: boolean
  side_question?: SideQuestionInput | null
  quote?: SideQuestionQuoteOut | string | null
  /** Explicit authorization for a new Learn Run. */
  provider_fallback?: LearnProviderFallback | null
}

export interface ChatResumeRequest {
  session_id: string
  value: unknown
  provider_id?: string | null
  model_id?: string | null
  /** A fresh grant for an explicit authorize_provider_fallback resume. */
  provider_fallback?: LearnProviderFallback | null
  expected_progress?: ProgressRevision
  interaction?: InteractionRef
}

export type LearnProviderFallbackAction = 'authorize_provider_fallback' | 'retry_selected_model'

export interface LearnProviderFallbackInterrupt {
  type: 'provider_fallback'
  code: 'PROVIDER_FALLBACK_UNAVAILABLE'
  message: string
  constraint: string
  primary_error_code: string | null
  actions: LearnProviderFallbackAction[]
  fallback_grant?: LearnProviderFallback | null
}

export interface ChatTokenEventData {
  text: string
  turn_id: string
}

export interface ChatThinkingEventData {
  text: string
  turn_id: string
}

export interface ChatToolStartEventData {
  call_id: string
  name: string
  input: unknown
  turn_id: string
}

export interface ChatToolEndEventData {
  call_id: string
  name: string
  output: unknown
  status: 'ok' | 'error'
  turn_id: string
}

export type VerificationStatus =
  | 'running'
  | 'verified'
  | 'caution'
  | 'correction_needed'
  | 'unavailable'

export interface VerificationItem {
  status: VerificationStatus
  note: string
  pointer?: string | null
  claim_id?: string | null
  source_ids?: string[]
  locator?: unknown
  error_code?: string | null
}

export interface ChatArtifactEventData extends VisualArtifactPayloadFields {
  artifact_id: string
  title: string | null
  kind: string
  content: string
  turn_id: string
}

export interface ChatVerificationEventData extends VerificationItem {
  turn_id: string
}

export interface ChatInterruptEventData {
  interrupt_id: string | null
  payload: unknown
  thread_id: string
  turn_id: string
  interaction?: Interaction | null
}

export interface TurnUsageCallOut {
  provider_id?: string | null
  model_id?: string | null
  role?: string
  kind?: string
  input_tokens?: number | null
  output_tokens?: number | null
  cached_input_tokens?: number | null
  total_tokens?: number | null
  cache_read_percent?: number | null
}

export interface TurnUsageOut {
  input_tokens: number | null
  output_tokens: number | null
  cached_input_tokens: number | null
  total_tokens?: number | null
  cache_read_percent: number | null
  input_complete?: boolean
  output_complete?: boolean
  cached_input_complete?: boolean
  total_complete?: boolean
  call_count?: number
  calls?: TurnUsageCallOut[]
}

export interface UsageAggregate {
  call_count: number
  input_tokens: number | null
  output_tokens: number | null
  cached_input_tokens: number | null
  total_tokens: number | null
  input_complete: boolean
  output_complete: boolean
  cached_input_complete: boolean
  total_complete: boolean
  cache_read_percent: number | null
}

export interface UsageCallOut extends UsageAggregate {
  id: number | null
  session_id: string | null
  turn_id: string | null
  provider_id: string | null
  model_id: string | null
  role: string
  kind: string
  created_at: string | null
}

export interface UsageGroupOut extends UsageAggregate {
  provider_id: string | null
  model_id: string | null
  role: string
  kind: string
}

export interface SessionUsageResponse {
  session_id: string
  calls: UsageCallOut[]
  groups: UsageGroupOut[]
  totals: UsageAggregate
  by_kind: {
    foreground: UsageAggregate
    background: UsageAggregate
    [kind: string]: UsageAggregate
  }
}

// --- Subject Builder debug read API (#67/#69) ---

export interface BuilderDebugRunSummary {
  run_id: string
  record_id?: string | null
  mode: string
  subject_id?: string | null
  action?: string | null
  status: string
  started_at: string
  finished_at?: string | null
  duration_ms?: number | null
  provider_id?: string | null
  model_id?: string | null
  debug_captured: boolean
  event_count: number
  aborted?: boolean
  interrupted?: boolean
  error_code?: string | null
  error_message?: string | null
  metadata?: Record<string, unknown>
}

export interface BuilderDebugTruncation {
  truncated: boolean
  original_chars: number
  stored_chars: number
  original_bytes: number
  stored_bytes: number
}

export interface BuilderDebugEvent {
  id: string
  run_id: string
  seq: number
  ts: string
  kind: string
  name: string
  parent_id: string | null
  status: string
  duration_ms: number | null
  payload_captured: boolean
  input: unknown
  action: unknown
  output: unknown
  metadata: Record<string, unknown>
  truncation?: Record<string, BuilderDebugTruncation>
  truncated?: boolean
  truncated_fields?: string[]
}

export interface BuilderDebugPromptMessage {
  role: string
  content: unknown
  name?: string
  [key: string]: unknown
}

export interface BuilderDebugPrompt {
  event_id: string | null
  seq: number | null
  status: string | null
  duration_ms: number | null
  attempt: number | null
  provider_id: string | null
  model_id: string | null
  messages: BuilderDebugPromptMessage[] | null
  payload_captured: boolean
  payload_unavailable_reason?: string | null
  truncated: boolean
  truncated_fields: string[]
  raw_text?: string | null
  reasoning?: string | null
  retry_decision?: string | null
  validation_errors?: unknown
  usage?: unknown
}

export interface BuilderDebugUsageCall extends UsageAggregate {
  id: number | null
  session_id: string | null
  turn_id: string | null
  provider_id: string | null
  model_id: string | null
  role: string
  kind: string
  created_at: string | null
  builder_run_id?: string | null
  builder_record_id?: string | null
  builder_mode?: string | null
  builder_attempt?: number | null
}

export interface BuilderDebugUsageScopeSummary extends UsageAggregate {
  calls?: BuilderDebugUsageCall[]
  run_ids?: string[]
  record_ids?: string[]
  attempts?: number[]
  provider_id?: string | null
  model_id?: string | null
  mode?: string | null
}

export interface BuilderDebugUsageReport {
  calls: BuilderDebugUsageCall[]
  groups: UsageGroupOut[]
  totals: UsageAggregate
  by_run?: Record<string, BuilderDebugUsageScopeSummary>
  by_record?: Record<string, BuilderDebugUsageScopeSummary>
  by_attempt?: Record<string, BuilderDebugUsageScopeSummary>
}

export interface BuilderDebugRunDetail {
  run: BuilderDebugRunSummary
  events: BuilderDebugEvent[]
  usage: BuilderDebugUsageReport
  prompts: BuilderDebugPrompt[]
  validation: BuilderDebugEvent[]
}

export interface BuilderDebugRunsResponse {
  runs: BuilderDebugRunSummary[]
  latest_run_id: string | null
}

export interface DiagnosticsSettings {
  debug_mode: boolean
  prompt_capture_enabled: boolean
  updated_at: string | null
}

export interface DiagnosticsSettingsUpdate {
  debug_mode?: boolean
  prompt_capture_enabled?: boolean
}

export interface OrdinaryAnswerPolicy {
  min_words: number
  max_words: number
}

export interface WorkedExamplePolicy {
  max_words: number
}

export interface ResponsePolicy {
  ordinary_answer: OrdinaryAnswerPolicy
  worked_example: WorkedExamplePolicy
}

export interface StudyTimePolicy {
  max_credited_interval_seconds: number
}

export interface CompactionPolicy {
  trigger_input_tokens: number
  reserved_output_tokens: number
  keep_recent_turns: number
  summary_max_tokens: number
}

export interface ApplicationPolicy {
  response: ResponsePolicy
  study_time: StudyTimePolicy
  compaction: CompactionPolicy
}

export interface ApplicationPolicyUpdate {
  response?: {
    ordinary_answer?: Partial<OrdinaryAnswerPolicy>
    worked_example?: Partial<WorkedExamplePolicy>
  }
  study_time?: Partial<StudyTimePolicy>
  compaction?: Partial<CompactionPolicy>
}

export interface OpeningPromptMessage {
  role: string
  content: unknown
  name?: string
}

export interface OpeningPromptSection {
  id: string
  title: string
  content: string
}

export interface OpeningPromptSnapshot {
  captured: boolean
  captured_at: string | null
  provider_id: string | null
  model_id: string | null
  messages: OpeningPromptMessage[]
  raw_text: string
  sections: OpeningPromptSection[]
}

export interface OpeningPromptResponse extends OpeningPromptSnapshot {
  session_id: string
  latest?: OpeningPromptSnapshot
}

export type RunEnvelopeStatus =
  | 'running'
  | 'waiting'
  | 'completed'
  | 'partial'
  | 'exhausted'
  | 'blocked'
  | 'failed'
  | 'cancelled'

export interface RunRemainingRequirement {
  code?: string
  field?: string | null
  message?: string
  allowed_actions?: string[]
}

export interface ChatRunEnvelope {
  version: number
  run_id: string
  workflow?: { name?: string; version?: number }
  objective?: string
  subject_id?: string
  target_subtopic_ids?: string[]
  provider_selection?: { provider_id?: string; model_id?: string }
  remaining_allowances?: Record<string, number>
  allowance_limits?: Record<string, number>
  last_verified_milestone?: Record<string, unknown> | null
  status: RunEnvelopeStatus | string
  status_detail?: string | null
  started_at?: string
  updated_at?: string
  finished_at?: string | null
  active_elapsed_seconds?: number
  active_since?: string | null
  progress?: Record<string, unknown>
  usage_accounting?: Record<string, unknown>
  remaining_requirements?: RunRemainingRequirement[]
}

export interface ChatFinalEventData {
  turn: SessionTurnOut
  provider_id: string
  model_id: string
  thread_id: string
  usage?: TurnUsageOut | null
  run_envelope?: ChatRunEnvelope | null
}

export interface ChatDoneEventData {
  session_id: string
  thread_id: string
  interrupted: boolean
  aborted: boolean
  duration_ms?: number
  turn_id?: string
  run_envelope?: ChatRunEnvelope | null
}

export interface ChatErrorEventData {
  code: string
  message: string
  detail?: string
  recoverable?: boolean
}

export type ChatStreamEvent =
  | { type: 'stage'; data: StageEvent }
  | { type: 'progress'; data: unknown; runId?: string }
  | { type: 'token'; data: ChatTokenEventData }
  | { type: 'thinking'; data: ChatThinkingEventData }
  | { type: 'model:replace'; data: { turn_id: string; attempt_id: string; reason: string; content: string; thinking: string } }
  | { type: 'tool:start'; data: ChatToolStartEventData }
  | { type: 'tool:end'; data: ChatToolEndEventData }
  | { type: 'artifact'; data: ChatArtifactEventData }
  | { type: 'verification'; data: ChatVerificationEventData }
  | { type: 'interrupt'; data: ChatInterruptEventData }
  | { type: 'interaction'; data: unknown }
  | { type: 'final'; data: ChatFinalEventData }
  | { type: 'done'; data: ChatDoneEventData }
  | { type: 'error'; data: ChatErrorEventData }

export type AssessmentEvidenceContext =
  | 'diagnostic'
  | 'formative'
  | 'immediate_correction'
  | 'interview'
  | 'retention'

export type AssessmentKind = 'recall' | 'application' | 'retention'
export type AssessmentIndependence = 'independent' | 'hinted' | 'assisted'
export type AssessmentFollowUp = 'handled' | 'partial' | 'missed' | 'not_assessed'

export interface AssessmentProposedFields {
  score: number
  context: AssessmentEvidenceContext
  kind: AssessmentKind
  independence: AssessmentIndependence
  unseen_scenario: boolean | null
  follow_up: AssessmentFollowUp
  hints: number
  concept?: string
  answer_summary?: string
  rationale?: string
}

export interface AssessmentConfirmPayload {
  type: 'assessment_confirmation'
  subject_id: string
  subtopic_id: string
  subtopic_title: string
  session_id: string
  proposed: AssessmentProposedFields
}

export interface AssessmentEvidenceRecord {
  evidence_id: string
  subject_id: string
  subtopic_id: string
  position: number
  session_id: string | null
  timestamp: string
  score: number
  kind: AssessmentKind | string
  context: AssessmentEvidenceContext | string
  concept: string | null
  concepts: string[]
  independence: AssessmentIndependence | string | null
  unseen_scenario: boolean | null
  follow_up: AssessmentFollowUp | string | null
  hints: number
  answer_summary: string
  delayed: boolean
  retention_credit: boolean
  prepared_eligible: boolean
}

export interface SubjectMilestoneProgress {
  id: string
  label: string
  description: string
  position: number
  default_level: number
  requires_prepared_evidence: number | null
  met: number
  total: number
  passed: boolean
}

export type BoardItemAction = 'learn' | 'revise' | 'interview' | 'flashcards' | 'research'

export interface RecommendationBoardItem {
  id: string
  subject_id: string
  subject_title: string
  subtopic_id?: string
  subtopic_title?: string
  action: BoardItemAction | string
  title: string
  reason: string
  urgency: string
  estimated_minutes?: number
}

export interface RecommendationBoard {
  id: number
  revision?: number
  priority_items: RecommendationBoardItem[]
  nudge_items: RecommendationBoardItem[]
  coach_note: string
  updated_at: string | null
}

export interface CoachSignalsSummary {
  generated_at: string
  subjects: Array<Record<string, unknown>>
  priority_candidates: Array<Record<string, unknown>>
  nudge_candidates: Array<Record<string, unknown>>
  totals: {
    subject_count: number
    priority_subject_count: number
    nudge_subject_count: number
    total_overdue_flashcards: number
  }
}

export interface CoachBoardResponse {
  board: RecommendationBoard
  signals: CoachSignalsSummary
}

export interface CoachBoardUpdateRequest {
  expected_revision?: number
  priority_items: RecommendationBoardItem[]
  nudge_items: RecommendationBoardItem[]
  coach_note: string
}

export interface CoachHistoryMessage {
  id: string
  role: 'user' | 'assistant' | 'event'
  content: string
  thinking?: string | null
  tool_calls?: ToolCallSummary[]
  duration_ms?: number | null
  event_kind?: 'accepted' | 'declined' | 'info'
}

export interface CoachHistoryResponse {
  can_resume_checkpoint?: boolean
  thread_id: string
  messages: CoachHistoryMessage[]
  has_pending_interrupt: boolean
  pending_interrupt: PendingInterrupt | null
}

export interface RecommendationBoardUpdatePayload {
  kind: 'recommendation_board_update'
  proposed_board: Omit<RecommendationBoard, 'updated_at'> & { updated_at?: string | null }
  current_board?: RecommendationBoard
  reason?: string
}

export function isRecommendationBoardUpdate(
  payload: unknown,
): payload is RecommendationBoardUpdatePayload {
  if (!payload || typeof payload !== 'object') return false
  const rec = payload as Record<string, unknown>
  return (
    rec.kind === 'recommendation_board_update' &&
    Boolean(rec.proposed_board && typeof rec.proposed_board === 'object')
  )
}

export interface SessionSummaryOut {
  id: string
  session_id: string
  subject_id: string
  subtopic_id: string | null
  covered: string[]
  understood: string[]
  struggled: string[]
  summary_text: string
  created_at: string
}

export type StudyTimelineEventKind = 'assessment' | 'visual_artifact' | 'lesson_page'

export interface StudyTimelineEvent {
  id: string
  session_id: string
  subject_id: string
  position: number
  kind: StudyTimelineEventKind | string
  status: string
  subtopic_id: string | null
  subtopic_title: string
  artifact_id: string | null
  title: string
  proposed_score: number | null
  recorded_score: number | null
  mastery: number | null
  rationale: string
  payload: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface StudyTimelineResponse {
  session_id: string
  events: StudyTimelineEvent[]
}

export interface CoachStreamRequest {
  message: string
  provider_id?: string | null
  model_id?: string | null
}

export interface CoachResumeRequest {
  value?: unknown
  interrupt_id?: string
  resume_checkpoint?: boolean
  provider_id?: string | null
  model_id?: string | null
}

export interface CoachFinalEventData {
  thread_id: string
  board: RecommendationBoard
  signals: CoachSignalsSummary
  provider_id: string
  model_id: string
}

export type CoachStreamEvent =
  | { type: 'stage'; data: StageEvent }
  | { type: 'progress'; data: ProgressSnapshot }
  | { type: 'token'; data: { text: string; thread_id: string } }
  | { type: 'thinking'; data: { text: string; thread_id: string } }
  | { type: 'tool:start'; data: { call_id: string; name: string; input: unknown; thread_id: string } }
  | { type: 'tool:end'; data: { call_id: string; name: string; output: unknown; status: 'ok' | 'error'; thread_id: string } }
  | { type: 'interrupt'; data: PendingInterrupt }
  | { type: 'final'; data: CoachFinalEventData }
  | {
      type: 'done'
      data: {
        thread_id: string
        interrupted: boolean
        aborted: boolean
        duration_ms?: number
      }
    }
  | { type: 'error'; data: ChatErrorEventData }

export interface TeachingAnchorCreate {
  subtopic_id: string
  session_id?: string | null
  title: string
  scenario?: string
  explanation_hook?: string
  mental_model?: string
}

export interface TeachingAnchorOut {
  id: string
  subject_id: string
  subtopic_id: string
  session_id: string | null
  title: string
  scenario: string
  explanation_hook: string
  mental_model: string
  created_at: string
  updated_at: string
}

export interface TeachingAnchorUpdate {
  title?: string
  scenario?: string
  explanation_hook?: string
  mental_model?: string
}

export type StudyToolEntityType =
  | 'teaching_anchor'
  | 'note'
  | 'flashcard'
  | 'glossary_term'

export interface StudyToolResult {
  entity_type: StudyToolEntityType
  entity_id: string | number
  action: 'created' | 'updated'
  subject_id: string
  subtopic_id: string | null
  previous_state: Record<string, unknown> | null
  current_state: Record<string, unknown>
}
