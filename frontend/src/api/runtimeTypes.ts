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
  updated_at: string
}

export interface SearchSettingsUpdate {
  provider?: SearchProvider
  base_url?: string | null
  api_key?: string | null
  is_enabled?: boolean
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
}

export interface ArtifactItem {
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

export interface SessionTurnsResponse {
  session_id: string
  thread_id: string | null
  turns: SessionTurnOut[]
  has_pending_interrupt: boolean
  pending_interrupt: PendingInterrupt | null
}

export interface ChatStreamRequest {
  session_id: string
  message: string
  provider_id?: string | null
  model_id?: string | null
}

export interface ChatResumeRequest {
  session_id: string
  value: unknown
  provider_id?: string | null
  model_id?: string | null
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

export interface ChatArtifactEventData {
  artifact_id: string
  title: string | null
  kind: string
  content: string
  turn_id: string
}

export interface ChatInterruptEventData {
  interrupt_id: string | null
  payload: unknown
  thread_id: string
  turn_id: string
}

export interface ChatFinalEventData {
  turn: SessionTurnOut
  provider_id: string
  model_id: string
  thread_id: string
}

export interface ChatDoneEventData {
  session_id: string
  thread_id: string
  interrupted: boolean
  aborted: boolean
}

export interface ChatErrorEventData {
  code: string
  message: string
  detail: string
}

export type ChatStreamEvent =
  | { type: 'token'; data: ChatTokenEventData }
  | { type: 'thinking'; data: ChatThinkingEventData }
  | { type: 'tool:start'; data: ChatToolStartEventData }
  | { type: 'tool:end'; data: ChatToolEndEventData }
  | { type: 'artifact'; data: ChatArtifactEventData }
  | { type: 'interrupt'; data: ChatInterruptEventData }
  | { type: 'final'; data: ChatFinalEventData }
  | { type: 'done'; data: ChatDoneEventData }
  | { type: 'error'; data: ChatErrorEventData }
