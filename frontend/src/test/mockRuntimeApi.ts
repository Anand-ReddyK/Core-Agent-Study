import type {
  ActiveRunInfo,
  ApiErrorDetail,
  ApplicationPolicy,
  DiagnosticsSettings,
  DiscoveryStatus,
  OpeningPromptResponse,
  ProviderKind,
  ProviderModelOut,
  ProviderModelsResponse,
  ProviderOut,
  SearchProvider,
  SearchSettingsOut,
  SessionTurnOut,
  SessionTurnsResponse,
  SessionUsageResponse,
  SideQuestionGroupOut,
} from '../api/runtimeTypes'
import { installMockFetch, type MockState, type RecordedCall } from './mockApi'
import { jsonResponse } from './fixtures'

export interface InternalProvider {
  id: string
  name: string
  kind: ProviderKind
  base_url: string | null
  api_key: string | null
  extra_headers: Record<string, string>
  default_model: string | null
  is_enabled: boolean
  created_at: string
  updated_at: string
}

export interface InternalSearchSettings {
  provider: SearchProvider
  base_url: string | null
  api_key: string | null
  is_enabled: boolean
  fallback_enabled?: boolean
  updated_at: string
}

export interface RuntimeMockState {
  providers: InternalProvider[]
  models: Record<string, ProviderModelOut[]>
  discoveryStatus: Record<string, { status: DiscoveryStatus; error: ApiErrorDetail | null }>
  testResultOverrides: Record<
    string,
    { status: number; body: Record<string, unknown> } | undefined
  >
  searchTestOverride?: { status: number; body: Record<string, unknown> }
  previewModelsOverride?: { status: number; body: Record<string, unknown> }
  searchSettings: InternalSearchSettings
  diagnostics: DiagnosticsSettings
  policy: ApplicationPolicy
  turnsBySession: Record<string, SessionTurnOut[]>
  usageBySession?: Record<string, SessionUsageResponse>
  openingPromptBySession?: Record<string, OpeningPromptResponse>
  pendingInterruptBySession: Record<
    string,
    { interrupt_id: string | null; payload: unknown; thread_id: string } | null
  >
  activeRunBySession?: Record<string, ActiveRunInfo | null>
  stalledAtBySession?: Record<string, string[]>
  sideQuestionGroupsBySession?: Record<string, SideQuestionGroupOut[]>
  sideQuestionTitleSettings?: {
    provider_id: string | null
    model_id: string | null
    configured: boolean
  }
  onRunStream?: (
    sessionId: string,
    signal: AbortSignal | undefined,
    runtime: RuntimeMockController,
  ) => Response | Promise<Response>
  onChatStream?: (
    body: {
      session_id: string
      message: string
      provider_id?: string | null
      model_id?: string | null
      artifact_id?: string | null
      resume_checkpoint?: boolean
      opener?: boolean
      side_question?: {
        group_id?: string | null
        quote?: { text?: string; turn_id?: string | null } | string | null
      } | null
      quote?: { text?: string; turn_id?: string | null } | string | null
    },
    signal: AbortSignal | undefined,
    runtime: RuntimeMockController,
  ) => Response | Promise<Response>
  onChatResume?: (
    body: {
      session_id: string
      value: unknown
      provider_id?: string | null
      model_id?: string | null
    },
    signal: AbortSignal | undefined,
    runtime: RuntimeMockController,
  ) => Response | Promise<Response>
}

export interface RuntimeMockController {
  baseState: MockState
  runtime: RuntimeMockState
  calls: RecordedCall[]
  fetchMock: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
}

export function maskSecret(secret: string | null | undefined): string | null {
  if (!secret) return null
  if (secret.length <= 4) return '••••'
  if (secret.length <= 7) return `••••${secret.slice(-2)}`
  return `••••${secret.slice(-4)}`
}

const SENSITIVE_HEADER_KEYS = new Set([
  'authorization',
  'api-key',
  'x-api-key',
  'token',
  'secret',
  'proxy-authorization',
])

function maskHeaders(headers: Record<string, string>): Record<string, string> {
  const out: Record<string, string> = {}
  for (const [k, v] of Object.entries(headers)) {
    out[k] = SENSITIVE_HEADER_KEYS.has(k.toLowerCase()) ? (maskSecret(v) ?? '') : v
  }
  return out
}

function toProviderOut(p: InternalProvider): ProviderOut {
  return {
    id: p.id,
    name: p.name,
    kind: p.kind,
    base_url: p.base_url,
    has_key: Boolean(p.api_key),
    api_key_masked: maskSecret(p.api_key),
    extra_headers: maskHeaders(p.extra_headers),
    default_model: p.default_model,
    is_enabled: p.is_enabled,
    created_at: p.created_at,
    updated_at: p.updated_at,
  }
}

function toSearchOut(s: InternalSearchSettings): SearchSettingsOut {
  return {
    provider: s.provider,
    base_url: s.base_url,
    has_key: Boolean(s.api_key),
    api_key_masked: maskSecret(s.api_key),
    is_enabled: s.is_enabled,
    fallback_enabled: Boolean(s.fallback_enabled),
    updated_at: s.updated_at,
  }
}

function apiErrorResponse(
  status: number,
  code: string,
  message: string,
  extra: { provider_id?: string; field?: string } = {},
): Response {
  return jsonResponse(
    {
      detail: message,
      error: {
        code,
        message,
        ...extra,
      },
    },
    status,
  )
}

export function createChunkedSseResponse(
  chunks: string[],
  options: { status?: number; onCancel?: () => void } = {},
): Response {
  const encoder = new TextEncoder()
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk))
      }
      controller.close()
    },
    cancel() {
      options.onCancel?.()
    },
  })
  return new Response(stream, {
    status: options.status ?? 200,
    headers: { 'Content-Type': 'text/event-stream; charset=utf-8' },
  })
}

export function createControlledSseResponse(
  signal: AbortSignal | undefined,
  onAbort?: () => void,
) {
  const encoder = new TextEncoder()
  let streamController: ReadableStreamDefaultController<Uint8Array> | null = null
  let closed = false

  const closeSafely = () => {
    if (closed) return
    closed = true
    try {
      streamController?.close()
    } catch {
      // Already closed/errored
    }
  }

  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      streamController = controller
      if (signal) {
        if (signal.aborted) {
          onAbort?.()
          closeSafely()
          return
        }
        signal.addEventListener(
          'abort',
          () => {
            onAbort?.()
            closeSafely()
          },
          { once: true },
        )
      }
    },
    cancel() {
      onAbort?.()
      closed = true
    },
  })

  return {
    response: new Response(stream, {
      status: 200,
      headers: { 'Content-Type': 'text/event-stream; charset=utf-8' },
    }),
    push(text: string) {
      if (closed || !streamController) return
      streamController.enqueue(encoder.encode(text))
    },
    close: closeSafely,
  }
}

export function sseEvent(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

export function createDefaultRuntimeState(): RuntimeMockState {
  const now = '2026-12-21T12:00:00Z'
  return {
    providers: [
      {
        id: 'openai',
        name: 'OpenAI',
        kind: 'openai',
        base_url: null,
        api_key: 'sk-test-openai-9999',
        extra_headers: {},
        default_model: 'gpt-4o-mini',
        is_enabled: true,
        created_at: now,
        updated_at: now,
      },
      {
        id: 'anthropic',
        name: 'Anthropic',
        kind: 'anthropic',
        base_url: null,
        api_key: 'sk-ant-test-4321',
        extra_headers: {},
        default_model: 'claude-sonnet-4-20250514',
        is_enabled: true,
        created_at: now,
        updated_at: now,
      },
    ],
    models: {
      openai: [
        {
          model_id: 'gpt-4o-mini',
          display_name: 'GPT-4o mini',
          source: 'discovered',
          capabilities: {},
          fetched_at: now,
        },
        {
          model_id: 'o3-mini',
          display_name: 'o3-mini',
          source: 'discovered',
          capabilities: {},
          fetched_at: now,
        },
      ],
      anthropic: [
        {
          model_id: 'claude-sonnet-4-20250514',
          display_name: 'Claude Sonnet 4',
          source: 'discovered',
          capabilities: {},
          fetched_at: now,
        },
      ],
    },
    discoveryStatus: {
      openai: { status: 'cached', error: null },
      anthropic: { status: 'cached', error: null },
    },
    testResultOverrides: {},
    searchSettings: {
      provider: 'tavily',
      base_url: null,
      api_key: 'tvly-secret-1234',
      is_enabled: true,
      updated_at: now,
    },
    diagnostics: {
      debug_mode: false,
      prompt_capture_enabled: false,
      updated_at: null,
    },
    policy: {
      response: {
        ordinary_answer: { min_words: 150, max_words: 250 },
        worked_example: { max_words: 350 },
      },
      study_time: { max_credited_interval_seconds: 300 },
      compaction: {
        trigger_input_tokens: 150_000,
        reserved_output_tokens: 2_048,
        keep_recent_turns: 3,
        summary_max_tokens: 1_024,
      },
    },
    turnsBySession: {},
    usageBySession: {},
    openingPromptBySession: {},
    pendingInterruptBySession: {},
    sideQuestionGroupsBySession: {},
    sideQuestionTitleSettings: {
      provider_id: null,
      model_id: null,
      configured: false,
    },
  }
}

export function installRuntimeMockFetch(
  runtimeInitial: RuntimeMockState = createDefaultRuntimeState(),
): RuntimeMockController {
  const base = installMockFetch()
  const runtime: RuntimeMockState = {
    ...structuredClone({
      providers: runtimeInitial.providers,
      models: runtimeInitial.models,
      discoveryStatus: runtimeInitial.discoveryStatus,
      testResultOverrides: runtimeInitial.testResultOverrides,
      searchSettings: runtimeInitial.searchSettings,
      diagnostics: runtimeInitial.diagnostics ?? {
        debug_mode: false,
        prompt_capture_enabled: false,
        updated_at: null,
      },
      policy: runtimeInitial.policy ?? {
        response: {
          ordinary_answer: { min_words: 150, max_words: 250 },
          worked_example: { max_words: 350 },
        },
        study_time: { max_credited_interval_seconds: 300 },
        compaction: {
          trigger_input_tokens: 150_000,
          reserved_output_tokens: 2_048,
          keep_recent_turns: 3,
          summary_max_tokens: 1_024,
        },
      },
      turnsBySession: runtimeInitial.turnsBySession,
      usageBySession: runtimeInitial.usageBySession ?? {},
      openingPromptBySession: runtimeInitial.openingPromptBySession ?? {},
      pendingInterruptBySession: runtimeInitial.pendingInterruptBySession,
      activeRunBySession: runtimeInitial.activeRunBySession ?? {},
      stalledAtBySession: runtimeInitial.stalledAtBySession ?? {},
      sideQuestionGroupsBySession: runtimeInitial.sideQuestionGroupsBySession ?? {},
      sideQuestionTitleSettings: runtimeInitial.sideQuestionTitleSettings ?? {
        provider_id: null,
        model_id: null,
        configured: false,
      },
    }),
    onRunStream: runtimeInitial.onRunStream,
    onChatStream: runtimeInitial.onChatStream,
    onChatResume: runtimeInitial.onChatResume,
  }

  const controller: RuntimeMockController = {
    baseState: base.state,
    runtime,
    calls: base.calls,
    fetchMock: async (input, init) => {
      const urlStr =
        typeof input === 'string'
          ? input
          : input instanceof URL
            ? input.toString()
            : input.url
      const parsedUrl = new URL(urlStr, 'http://localhost')
      const method = (init?.method || 'GET').toUpperCase()
      const path = parsedUrl.pathname
      const fullUrl = `${path}${parsedUrl.search}`
      let body: unknown = undefined
      if (typeof init?.body === 'string' && init.body) {
        body = JSON.parse(init.body) as unknown
      }
      const now = '2026-12-22T06:00:00Z'

      // --- Providers CRUD ---
      if (path === '/api/providers' && method === 'GET') {
        base.calls.push({ method, url: fullUrl, body })
        return jsonResponse(runtime.providers.map(toProviderOut))
      }

      if (path === '/api/providers' && method === 'POST') {
        base.calls.push({ method, url: fullUrl, body })
        const payload = body as {
          id?: string
          name: string
          kind: ProviderKind
          base_url?: string | null
          api_key?: string | null
          extra_headers?: Record<string, string>
          default_model?: string | null
          is_enabled?: boolean
        }
        const id =
          payload.id?.trim() ||
          payload.name
            .toLowerCase()
            .replace(/[^a-z0-9_-]+/g, '-')
            .replace(/^-+|-+$/g, '')
        if (runtime.providers.some((p) => p.id === id)) {
          return apiErrorResponse(409, 'PROVIDER_DUPLICATE', `Provider '${id}' already exists`, {
            provider_id: id,
            field: 'id',
          })
        }
        const isEnabled = payload.is_enabled ?? true
        const trimmedKey = payload.api_key?.trim() || null
        if (
          (payload.kind === 'openai_compatible' || payload.kind === 'anthropic_compatible') &&
          !payload.base_url?.trim()
        ) {
          return apiErrorResponse(
            400,
            'PROVIDER_VALIDATION_ERROR',
            'Base URL is required for compatible endpoints.',
            { field: 'base_url' },
          )
        }
        if (isEnabled && !trimmedKey && payload.kind !== 'openai_compatible') {
          return apiErrorResponse(
            400,
            'MISSING_API_KEY',
            'API key is required to enable this provider.',
            { provider_id: id, field: 'api_key' },
          )
        }
        const created: InternalProvider = {
          id,
          name: payload.name.trim(),
          kind: payload.kind,
          base_url: payload.base_url?.trim() || null,
          api_key: trimmedKey,
          extra_headers: payload.extra_headers ?? {},
          default_model: payload.default_model?.trim() || null,
          is_enabled: isEnabled,
          created_at: now,
          updated_at: now,
        }
        runtime.providers.push(created)
        runtime.models[id] ??= []
        runtime.discoveryStatus[id] ??= { status: 'cached', error: null }
        return jsonResponse(toProviderOut(created), 201)
      }

      if (path === '/api/providers/preview-models' && method === 'POST') {
        base.calls.push({ method, url: fullUrl, body })
        if (runtime.previewModelsOverride) {
          return jsonResponse(
            runtime.previewModelsOverride.body,
            runtime.previewModelsOverride.status,
          )
        }
        const payload = body as {
          provider_id?: string | null
          kind: ProviderKind
          api_key?: string | null
        }
        const existing = payload.provider_id
          ? runtime.providers.find((item) => item.id === payload.provider_id)
          : undefined
        const list = existing ? (runtime.models[existing.id] ?? []) : [
          {
            model_id: payload.kind === 'google' ? 'gemini-2.5-flash' : 'preview-model-1',
            display_name: payload.kind === 'google' ? 'Gemini 2.5 Flash' : 'Preview Model 1',
            source: 'discovered' as const,
            capabilities: {},
            fetched_at: now,
          },
          {
            model_id: payload.kind === 'google' ? 'gemini-2.5-pro' : 'preview-model-2',
            display_name: payload.kind === 'google' ? 'Gemini 2.5 Pro' : 'Preview Model 2',
            source: 'discovered' as const,
            capabilities: {},
            fetched_at: now,
          },
        ]
        return jsonResponse({
          provider_id: existing?.id ?? 'preview',
          models: list,
          discovered_count: list.length,
          manual_count: 0,
          discovery_status: 'ok',
          error: null,
          fetched_at: now,
        })
      }

      const providerTestMatch = path.match(/^\/api\/providers\/([^/]+)\/test$/)
      if (providerTestMatch && method === 'POST') {
        base.calls.push({ method, url: fullUrl, body })
        const providerId = decodeURIComponent(providerTestMatch[1])
        const p = runtime.providers.find((item) => item.id === providerId)
        if (!p) {
          return apiErrorResponse(404, 'PROVIDER_NOT_FOUND', `Provider '${providerId}' not found`, {
            provider_id: providerId,
          })
        }
        const override = runtime.testResultOverrides[providerId]
        if (override) {
          return jsonResponse(override.body, override.status)
        }
        if (!p.is_enabled) {
          return jsonResponse(
            {
              ok: false,
              provider_id: providerId,
              latency_ms: null,
              model_count: null,
              detail: 'Provider is disabled.',
              error: {
                code: 'PROVIDER_DISABLED',
                message: 'Provider is disabled.',
                provider_id: providerId,
              },
            },
            400,
          )
        }
        if (!p.api_key && p.kind !== 'openai_compatible') {
          return jsonResponse(
            {
              ok: false,
              provider_id: providerId,
              latency_ms: null,
              model_count: null,
              detail: 'API key is missing.',
              error: {
                code: 'MISSING_API_KEY',
                message: 'API key is missing.',
                provider_id: providerId,
                field: 'api_key',
              },
            },
            400,
          )
        }
        const modelCount = (runtime.models[providerId] ?? []).length
        return jsonResponse({
          ok: true,
          provider_id: providerId,
          latency_ms: 42,
          model_count: modelCount,
          detail: `Connected (${modelCount} models discovered).`,
          error: null,
        })
      }

      const providerModelsDeleteMatch = path.match(/^\/api\/providers\/([^/]+)\/models\/(.+)$/)
      if (providerModelsDeleteMatch && method === 'DELETE') {
        base.calls.push({ method, url: fullUrl, body })
        const providerId = decodeURIComponent(providerModelsDeleteMatch[1])
        const modelId = decodeURIComponent(providerModelsDeleteMatch[2])
        const list = runtime.models[providerId] ?? []
        const idx = list.findIndex((m) => m.model_id === modelId && m.source === 'manual')
        if (idx === -1) {
          return apiErrorResponse(404, 'MODEL_NOT_FOUND', `Manual model '${modelId}' not found`, {
            provider_id: providerId,
          })
        }
        list.splice(idx, 1)
        return jsonResponse(null, 204)
      }

      const providerModelsMatch = path.match(/^\/api\/providers\/([^/]+)\/models$/)
      if (providerModelsMatch) {
        base.calls.push({ method, url: fullUrl, body })
        const providerId = decodeURIComponent(providerModelsMatch[1])
        if (!runtime.providers.some((p) => p.id === providerId)) {
          return apiErrorResponse(404, 'PROVIDER_NOT_FOUND', `Provider '${providerId}' not found`, {
            provider_id: providerId,
          })
        }
        if (method === 'GET') {
          const list = runtime.models[providerId] ?? []
          const statusInfo = runtime.discoveryStatus[providerId] ?? {
            status: 'cached' as DiscoveryStatus,
            error: null,
          }
          const resp: ProviderModelsResponse = {
            provider_id: providerId,
            models: list,
            discovered_count: list.filter((m) => m.source === 'discovered').length,
            manual_count: list.filter((m) => m.source === 'manual').length,
            discovery_status: statusInfo.status,
            error: statusInfo.error,
            fetched_at: now,
          }
          return jsonResponse(resp)
        }
        if (method === 'POST') {
          const payload = body as { model_id: string; display_name?: string | null }
          const list = (runtime.models[providerId] ??= [])
          const created: ProviderModelOut = {
            model_id: payload.model_id.trim(),
            display_name: payload.display_name?.trim() || payload.model_id.trim(),
            source: 'manual',
            capabilities: {},
            fetched_at: now,
          }
          const existingIdx = list.findIndex(
            (m) => m.model_id === created.model_id && m.source === 'manual',
          )
          if (existingIdx === -1) list.push(created)
          else list[existingIdx] = created
          return jsonResponse(created, 201)
        }
      }

      const providerItemMatch = path.match(/^\/api\/providers\/([^/]+)$/)
      if (providerItemMatch) {
        base.calls.push({ method, url: fullUrl, body })
        const providerId = decodeURIComponent(providerItemMatch[1])
        const idx = runtime.providers.findIndex((p) => p.id === providerId)
        if (idx === -1) {
          return apiErrorResponse(404, 'PROVIDER_NOT_FOUND', `Provider '${providerId}' not found`, {
            provider_id: providerId,
          })
        }
        if (method === 'GET') return jsonResponse(toProviderOut(runtime.providers[idx]))
        if (method === 'PATCH') {
          const patch = body as {
            name?: string
            kind?: ProviderKind
            base_url?: string | null
            api_key?: string | null
            extra_headers?: Record<string, string>
            default_model?: string | null
            is_enabled?: boolean
          }
          const existing = runtime.providers[idx]
          let nextKey = existing.api_key
          if (patch.api_key === '') nextKey = null
          else if (typeof patch.api_key === 'string') nextKey = patch.api_key.trim()

          let nextHeaders = existing.extra_headers
          if (patch.extra_headers !== undefined) {
            nextHeaders = {}
            for (const [k, v] of Object.entries(patch.extra_headers)) {
              const prevVal = existing.extra_headers[k]
              if (
                SENSITIVE_HEADER_KEYS.has(k.toLowerCase()) &&
                prevVal &&
                v === maskSecret(prevVal)
              ) {
                nextHeaders[k] = prevVal
              } else if (v !== '') {
                nextHeaders[k] = v
              }
            }
          }

          const updated: InternalProvider = {
            ...existing,
            name: patch.name !== undefined ? patch.name.trim() : existing.name,
            kind: patch.kind ?? existing.kind,
            base_url: patch.base_url !== undefined ? patch.base_url?.trim() || null : existing.base_url,
            api_key: nextKey,
            extra_headers: nextHeaders,
            default_model:
              patch.default_model !== undefined
                ? patch.default_model?.trim() || null
                : existing.default_model,
            is_enabled: patch.is_enabled ?? existing.is_enabled,
            updated_at: now,
          }
          runtime.providers[idx] = updated
          return jsonResponse(toProviderOut(updated))
        }
        if (method === 'DELETE') {
          runtime.providers.splice(idx, 1)
          return jsonResponse(null, 204)
        }
      }

      // --- Search settings ---
      if (path === '/api/settings/search/test' && method === 'POST') {
        base.calls.push({ method, url: fullUrl, body })
        if (runtime.searchTestOverride) {
          return jsonResponse(
            runtime.searchTestOverride.body,
            runtime.searchTestOverride.status,
          )
        }
        const payload = (body ?? {}) as { provider?: SearchProvider; api_key?: string | null }
        const provider = payload.provider ?? runtime.searchSettings.provider
        const key = payload.api_key?.trim() || runtime.searchSettings.api_key
        if (!key) {
          return jsonResponse(
            {
              ok: false,
              provider,
              latency_ms: null,
              result_count: null,
              detail: `Web search provider '${provider}' requires an API key.`,
              error: {
                code: 'MISSING_API_KEY',
                message: `Web search provider '${provider}' requires an API key.`,
                field: 'api_key',
              },
            },
            400,
          )
        }
        return jsonResponse({
          ok: true,
          provider,
          latency_ms: 58,
          result_count: 1,
          detail: 'Connected (1 sample result).',
          error: null,
        })
      }

      if (path === '/api/settings/search') {
        base.calls.push({ method, url: fullUrl, body })
        if (method === 'GET') return jsonResponse(toSearchOut(runtime.searchSettings))
        if (method === 'PUT') {
          const patch = body as {
            provider?: SearchProvider
            base_url?: string | null
            api_key?: string | null
            is_enabled?: boolean
            fallback_enabled?: boolean
          }
          let nextKey = runtime.searchSettings.api_key
          if (patch.api_key === '') nextKey = null
          else if (typeof patch.api_key === 'string') nextKey = patch.api_key.trim()

          runtime.searchSettings = {
            provider: patch.provider ?? runtime.searchSettings.provider,
            base_url:
              patch.base_url !== undefined
                ? patch.base_url?.trim() || null
                : runtime.searchSettings.base_url,
            api_key: nextKey,
            is_enabled: patch.is_enabled ?? runtime.searchSettings.is_enabled,
            fallback_enabled:
              patch.fallback_enabled !== undefined
                ? patch.fallback_enabled
                : Boolean(runtime.searchSettings.fallback_enabled),
            updated_at: now,
          }
          return jsonResponse(toSearchOut(runtime.searchSettings))
        }
        if (method === 'DELETE') {
          runtime.searchSettings = {
            ...runtime.searchSettings,
            api_key: null,
            updated_at: now,
          }
          return jsonResponse(toSearchOut(runtime.searchSettings))
        }
      }

      // --- Application policy settings ---
      if (path === '/api/settings/policy') {
        base.calls.push({ method, url: fullUrl, body })
        if (method === 'GET') return jsonResponse(runtime.policy)
        if (method === 'PUT' || method === 'PATCH') {
          const patch = (body ?? {}) as {
            response?: {
              ordinary_answer?: Partial<ApplicationPolicy['response']['ordinary_answer']>
              worked_example?: Partial<ApplicationPolicy['response']['worked_example']>
            }
            study_time?: Partial<ApplicationPolicy['study_time']>
            compaction?: Partial<ApplicationPolicy['compaction']>
          }
          runtime.policy = {
            response: {
              ordinary_answer: {
                ...runtime.policy.response.ordinary_answer,
                ...(patch.response?.ordinary_answer ?? {}),
              },
              worked_example: {
                ...runtime.policy.response.worked_example,
                ...(patch.response?.worked_example ?? {}),
              },
            },
            study_time: {
              ...runtime.policy.study_time,
              ...(patch.study_time ?? {}),
            },
            compaction: {
              ...runtime.policy.compaction,
              ...(patch.compaction ?? {}),
            },
          }
          return jsonResponse(runtime.policy)
        }
      }

      // --- Diagnostics settings ---
      if (path === '/api/settings/diagnostics') {
        base.calls.push({ method, url: fullUrl, body })
        if (method === 'GET') return jsonResponse(runtime.diagnostics)
        if (method === 'PUT' || method === 'PATCH') {
          const patch = (body ?? {}) as Partial<DiagnosticsSettings>
          runtime.diagnostics = {
            debug_mode:
              typeof patch.debug_mode === 'boolean'
                ? patch.debug_mode
                : runtime.diagnostics.debug_mode,
            prompt_capture_enabled:
              typeof patch.prompt_capture_enabled === 'boolean'
                ? patch.prompt_capture_enabled
                : runtime.diagnostics.prompt_capture_enabled,
            updated_at: now,
          }
          return jsonResponse(runtime.diagnostics)
        }
      }

      // --- Session PATCH (provider_id / model_id), stop, run stream & turns ---
      const sessionStopMatch = path.match(/^\/api\/sessions\/([^/]+)\/stop$/)
      if (sessionStopMatch && method === 'POST') {
        base.calls.push({ method, url: fullUrl, body })
        const sessionId = decodeURIComponent(sessionStopMatch[1])
        const session = base.state.sessions.find((s) => s.id === sessionId)
        if (!session) {
          return apiErrorResponse(404, 'SESSION_NOT_FOUND', `Session '${sessionId}' not found`)
        }
        const hadActive = Boolean(runtime.activeRunBySession?.[sessionId])
        if (runtime.activeRunBySession) {
          runtime.activeRunBySession[sessionId] = null
        }
        session.is_running = false
        session.active_stage = null
        session.updated_at = now
        return jsonResponse({
          session_id: sessionId,
          stopped: true,
          session_status: session.status,
          run_status: hadActive ? 'stopped' : null,
        })
      }

      const sessionRunStreamMatch = path.match(/^\/api\/sessions\/([^/]+)\/run\/stream$/)
      if (sessionRunStreamMatch && method === 'GET') {
        base.calls.push({ method, url: fullUrl, body })
        const sessionId = decodeURIComponent(sessionRunStreamMatch[1])
        if (runtime.onRunStream) {
          return runtime.onRunStream(sessionId, init?.signal ?? undefined, controller)
        }
        return apiErrorResponse(404, 'NO_ACTIVE_RUN', `No active run for session '${sessionId}'`)
      }

      const sessionTurnsMatch = path.match(/^\/api\/sessions\/([^/]+)\/turns$/)
      if (sessionTurnsMatch && method === 'GET') {
        base.calls.push({ method, url: fullUrl, body })
        const sessionId = decodeURIComponent(sessionTurnsMatch[1])
        const session = base.state.sessions.find((s) => s.id === sessionId)
        if (!session) {
          return apiErrorResponse(404, 'SESSION_NOT_FOUND', `Session '${sessionId}' not found`)
        }
        const pending = runtime.pendingInterruptBySession[sessionId] ?? null
        const activeRun = runtime.activeRunBySession?.[sessionId] ?? null
        const stalledAt = runtime.stalledAtBySession?.[sessionId] ?? []
        const resp: SessionTurnsResponse = {
          session_id: sessionId,
          thread_id: session.thread_id ?? sessionId,
          turns: runtime.turnsBySession[sessionId] ?? [],
          has_pending_interrupt: Boolean(pending),
          pending_interrupt: pending,
          session_status: session.status,
          active_run: activeRun,
          stalled_at: stalledAt,
          side_question_groups: runtime.sideQuestionGroupsBySession?.[sessionId] ?? [],
        }
        return jsonResponse(resp)
      }

      const sessionOpeningPromptMatch = path.match(/^\/api\/sessions\/([^/]+)\/opening-prompt$/)
      if (sessionOpeningPromptMatch && method === 'GET') {
        base.calls.push({ method, url: fullUrl, body })
        const sessionId = decodeURIComponent(sessionOpeningPromptMatch[1])
        const session = base.state.sessions.find((s) => s.id === sessionId)
        if (!session) {
          return apiErrorResponse(404, 'SESSION_NOT_FOUND', `Session '${sessionId}' not found`)
        }
        const override = runtime.openingPromptBySession?.[sessionId]
        return jsonResponse(
          override ?? {
            session_id: sessionId,
            captured: false,
            captured_at: null,
            provider_id: null,
            model_id: null,
            messages: [],
            raw_text: '',
            sections: [],
          },
        )
      }

      const sessionUsageMatch = path.match(/^\/api\/sessions\/([^/]+)\/usage$/)
      if (sessionUsageMatch && method === 'GET') {
        base.calls.push({ method, url: fullUrl, body })
        const sessionId = decodeURIComponent(sessionUsageMatch[1])
        const session = base.state.sessions.find((s) => s.id === sessionId)
        if (!session) {
          return apiErrorResponse(404, 'SESSION_NOT_FOUND', `Session '${sessionId}' not found`)
        }
        const override = runtime.usageBySession?.[sessionId]
        if (override) return jsonResponse(override)
        const empty = {
          call_count: 0,
          input_tokens: null,
          output_tokens: null,
          cached_input_tokens: null,
          total_tokens: null,
          input_complete: false,
          output_complete: false,
          cached_input_complete: false,
          total_complete: false,
          cache_read_percent: null,
        }
        return jsonResponse({
          session_id: sessionId,
          calls: [],
          groups: [],
          totals: empty,
          by_kind: { foreground: empty, background: empty },
        })
      }

      const sessionPatchMatch = path.match(/^\/api\/sessions\/([^/]+)$/)
      if (sessionPatchMatch && method === 'PATCH') {
        base.calls.push({ method, url: fullUrl, body })
        const sessionId = decodeURIComponent(sessionPatchMatch[1])
        const session = base.state.sessions.find((s) => s.id === sessionId)
        if (!session) {
          return apiErrorResponse(404, 'SESSION_NOT_FOUND', `Session '${sessionId}' not found`)
        }
        const patch = body as Record<string, unknown>
        if ('provider_id' in patch) session.provider_id = patch.provider_id as string | null
        if ('model_id' in patch) session.model_id = patch.model_id as string | null
        if ('mode' in patch && typeof patch.mode === 'string') session.mode = patch.mode
        if ('summary' in patch) session.summary = patch.summary as string | null
        session.updated_at = now
        return jsonResponse(session)
      }

      if (path === '/api/settings/side-question-title' && method === 'GET') {
        base.calls.push({ method, url: fullUrl, body })
        const settings = runtime.sideQuestionTitleSettings ?? {
          provider_id: null,
          model_id: null,
          configured: false,
        }
        return jsonResponse(settings)
      }

      if (path === '/api/settings/side-question-title' && method === 'PUT') {
        base.calls.push({ method, url: fullUrl, body })
        const payload = body as { provider_id?: string | null; model_id?: string | null }
        const providerId = payload.provider_id?.trim() || null
        if (!providerId) {
          runtime.sideQuestionTitleSettings = {
            provider_id: null,
            model_id: null,
            configured: false,
          }
          return jsonResponse(runtime.sideQuestionTitleSettings)
        }
        const provider = runtime.providers.find((item) => item.id === providerId)
        if (!provider) {
          return apiErrorResponse(400, 'PROVIDER_NOT_FOUND', `Provider '${providerId}' was not found.`, {
            provider_id: providerId,
          })
        }
        const modelId = payload.model_id?.trim() || provider.default_model?.trim() || null
        if (!modelId) {
          return apiErrorResponse(400, 'MODEL_NOT_SPECIFIED', 'Choose a title model.', {
            provider_id: providerId,
            field: 'model_id',
          })
        }
        runtime.sideQuestionTitleSettings = {
          provider_id: providerId,
          model_id: modelId,
          configured: true,
        }
        return jsonResponse(runtime.sideQuestionTitleSettings)
      }

      // --- Chat SSE stream / resume ---
      if (path === '/api/chat/stream' && method === 'POST') {
        base.calls.push({ method, url: fullUrl, body })
        const payload = body as {
          session_id: string
          message: string
          provider_id?: string | null
          model_id?: string | null
        }
        const session = base.state.sessions.find((s) => s.id === payload.session_id)
        if (session) {
          if (payload.provider_id !== undefined) session.provider_id = payload.provider_id
          if (payload.model_id !== undefined) session.model_id = payload.model_id
        }
        if (runtime.onChatStream) {
          return runtime.onChatStream(payload, init?.signal ?? undefined, controller)
        }
        return apiErrorResponse(500, 'STREAM_ERROR', 'No mock onChatStream handler configured')
      }

      if (path === '/api/chat/resume' && method === 'POST') {
        base.calls.push({ method, url: fullUrl, body })
        const payload = body as {
          session_id: string
          value: unknown
          provider_id?: string | null
          model_id?: string | null
        }
        if (runtime.onChatResume) {
          return runtime.onChatResume(payload, init?.signal ?? undefined, controller)
        }
        return apiErrorResponse(500, 'STREAM_ERROR', 'No mock onChatResume handler configured')
      }

      return base.fetchMock(input, init)
    },
  }

  return controller
}
