import { useCallback, useEffect, useRef, useState } from 'react'
import { Collapsible } from '@base-ui/react/collapsible'
import {
  AlertTriangle,
  Brain,
  ChevronRight,
  FileCode2,
  Send,
  Settings,
  Square,
  Wrench,
} from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import { ApiError, api, getErrorMessage } from '../api/client'
import {
  SEARCH_ERROR_CODES,
  type ArtifactItem,
  type CandidateSource,
  type ChatStreamEvent,
  type CurriculumOnboardingReviewPayload,
  type KnowledgePackDraft,
  type OnboardingSubjectDraft,
  type OnboardingTopicDraft,
  type PendingInterrupt,
  type ProviderOut,
  type ResearchBatchContext,
  type ResearchPackReviewPayload,
  type SessionTurnOut,
  type ToolCallSummary,
} from '../api/runtimeTypes'
import { resumeChat, streamChat } from '../api/sse'
import type { SessionResponse } from '../api/types'
import { CurriculumOnboardingReviewCard } from './CurriculumOnboardingReviewCard'
import { ModelPickerPopover } from './ModelPickerPopover'
import { ResearchPackReviewCard } from './ResearchPackReviewCard'
import { FeedbackBanner } from './ui/FeedbackBanner'

interface SessionChatViewProps {
  session: SessionResponse
  providersVersion?: number
  initialResearchContext?: ResearchBatchContext | null
  onOpenSettings?: (tab?: 'providers' | 'search') => void
  onSessionUpdated?: (session: SessionResponse) => void
  onResearchApproved?: () => Promise<void> | void
}

interface LiveAssistantState {
  turnId: string
  content: string
  thinking: string
  toolCalls: ToolCallSummary[]
  artifacts: ArtifactItem[]
  providerId: string | null
  modelId: string | null
  aborted: boolean
}

interface ChatErrorState {
  code?: string
  message: string
}

const SETTINGS_ERROR_CODES = new Set([
  'MISSING_API_KEY',
  'INVALID_API_KEY',
  'PROVIDER_NOT_FOUND',
  'PROVIDER_DISABLED',
  'ENDPOINT_UNREACHABLE',
  'MODEL_NOT_SPECIFIED',
])

const SEARCH_ERROR_CODE_SET = new Set<string>(SEARCH_ERROR_CODES)

function isResearchPackReview(payload: unknown): payload is ResearchPackReviewPayload {
  return Boolean(
    payload &&
      typeof payload === 'object' &&
      (payload as { kind?: unknown }).kind === 'research_pack_review',
  )
}

function isOnboardingReview(payload: unknown): payload is CurriculumOnboardingReviewPayload {
  return Boolean(
    payload &&
      typeof payload === 'object' &&
      (payload as { kind?: unknown }).kind === 'curriculum_onboarding_review',
  )
}

function formatValue(val: unknown): string {
  if (val === undefined || val === null) return ''
  if (typeof val === 'string') return val
  try {
    return JSON.stringify(val, null, 2)
  } catch {
    return String(val)
  }
}

function readToolCalls(raw: Array<Record<string, unknown>>): ToolCallSummary[] {
  return raw.map((item, idx) => ({
    call_id: typeof item.call_id === 'string' ? item.call_id : `tool-${idx}`,
    name: typeof item.name === 'string' ? item.name : 'tool',
    input: item.input,
    output: item.output,
    status:
      item.status === 'error'
        ? 'error'
        : item.status === 'running'
          ? 'running'
          : item.status === 'aborted'
            ? 'aborted'
            : 'ok',
  }))
}

function readArtifacts(metadata: Record<string, unknown>): ArtifactItem[] {
  const raw = metadata.artifacts
  if (!Array.isArray(raw)) return []
  return raw
    .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object'))
    .map((item, idx) => ({
      artifact_id: typeof item.artifact_id === 'string' ? item.artifact_id : `art-${idx}`,
      title: typeof item.title === 'string' ? item.title : null,
      kind: typeof item.kind === 'string' ? item.kind : 'markdown',
      content: typeof item.content === 'string' ? item.content : '',
    }))
}

function ThinkingBlock({ text }: { text: string }) {
  return (
    <Collapsible.Root className="rounded-lg border border-slate-200 bg-slate-50/80">
      <Collapsible.Trigger className="group flex w-full items-center gap-1.5 px-3 py-1.5 text-left text-xs font-medium text-slate-600 hover:text-slate-900">
        <ChevronRight className="h-3.5 w-3.5 transition-transform group-data-[panel-open]:rotate-90" />
        <Brain className="h-3.5 w-3.5 text-indigo-500" />
        <span>Thinking</span>
      </Collapsible.Trigger>
      <Collapsible.Panel className="border-t border-slate-200 px-3 py-2 text-xs leading-relaxed whitespace-pre-wrap text-slate-600">
        {text}
      </Collapsible.Panel>
    </Collapsible.Root>
  )
}

function ToolCallCard({ tool }: { tool: ToolCallSummary }) {
  const statusClass =
    tool.status === 'error'
      ? 'bg-rose-100 text-rose-800'
      : tool.status === 'running'
        ? 'bg-amber-100 text-amber-800'
        : tool.status === 'aborted'
          ? 'bg-slate-200 text-slate-700'
          : 'bg-emerald-100 text-emerald-800'

  return (
    <Collapsible.Root className="rounded-lg border border-slate-200 bg-slate-50/60">
      <Collapsible.Trigger className="group flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-xs">
        <span className="flex min-w-0 items-center gap-1.5 font-medium text-slate-700">
          <ChevronRight className="h-3.5 w-3.5 shrink-0 transition-transform group-data-[panel-open]:rotate-90" />
          <Wrench className="h-3.5 w-3.5 shrink-0 text-slate-500" />
          <span className="truncate font-mono">{tool.name}</span>
        </span>
        <span className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-medium ${statusClass}`}>
          {tool.status}
        </span>
      </Collapsible.Trigger>
      <Collapsible.Panel className="space-y-2 border-t border-slate-200 px-3 py-2 text-[11px]">
        {tool.input !== undefined && (
          <div>
            <p className="font-semibold text-slate-500">Input</p>
            <pre className="mt-0.5 overflow-x-auto rounded bg-white p-2 font-mono text-slate-700 ring-1 ring-slate-200">
              {formatValue(tool.input)}
            </pre>
          </div>
        )}
        {tool.output !== undefined && (
          <div>
            <p className="font-semibold text-slate-500">Output</p>
            <pre className="mt-0.5 overflow-x-auto rounded bg-white p-2 font-mono text-slate-700 ring-1 ring-slate-200">
              {formatValue(tool.output)}
            </pre>
          </div>
        )}
      </Collapsible.Panel>
    </Collapsible.Root>
  )
}

function ArtifactCard({ artifact }: { artifact: ArtifactItem }) {
  return (
    <div className="rounded-lg border border-indigo-200 bg-indigo-50/40 p-3">
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-indigo-900">
          <FileCode2 className="h-3.5 w-3.5 text-indigo-600" />
          {artifact.title || 'Artifact'}
        </span>
        <span className="rounded bg-white px-1.5 py-0.5 font-mono text-[10px] text-indigo-700 ring-1 ring-indigo-200">
          {artifact.kind}
        </span>
      </div>
      <div className="markdown-body rounded bg-white p-2.5 text-xs ring-1 ring-indigo-100">
        {artifact.kind === 'markdown' ? (
          <ReactMarkdown>{artifact.content}</ReactMarkdown>
        ) : (
          <pre className="overflow-x-auto font-mono text-slate-800">{artifact.content}</pre>
        )}
      </div>
    </div>
  )
}

function AssistantMessageBody({
  content,
  thinking,
  toolCalls,
  artifacts,
  providerId,
  modelId,
  aborted,
  errorCode,
}: {
  content: string
  thinking: string | null
  toolCalls: ToolCallSummary[]
  artifacts: ArtifactItem[]
  providerId: string | null
  modelId: string | null
  aborted: boolean
  errorCode?: string | null
}) {
  const modelBadge =
    providerId && modelId
      ? `${providerId} · ${modelId}`
      : modelId || providerId || null

  return (
    <div className="space-y-2 rounded-xl border border-slate-200 bg-white p-3.5 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
        <span className="font-semibold text-slate-700">Assistant</span>
        <div className="flex items-center gap-1.5">
          {aborted && (
            <span className="rounded-full bg-amber-100 px-2 py-0.5 font-medium text-amber-800">
              Stopped
            </span>
          )}
          {errorCode && (
            <span className="rounded-full bg-rose-100 px-2 py-0.5 font-mono text-[10px] font-medium text-rose-800">
              {errorCode}
            </span>
          )}
          {modelBadge && (
            <span className="rounded-full bg-slate-100 px-2 py-0.5 font-mono text-[10px] text-slate-600">
              {modelBadge}
            </span>
          )}
        </div>
      </div>

      {thinking && <ThinkingBlock text={thinking} />}

      {toolCalls.length > 0 && (
        <div className="space-y-1.5">
          {toolCalls.map((tool) => (
            <ToolCallCard key={tool.call_id} tool={tool} />
          ))}
        </div>
      )}

      {content && (
        <div className="markdown-body text-sm">
          <ReactMarkdown>{content}</ReactMarkdown>
        </div>
      )}

      {artifacts.length > 0 && (
        <div className="space-y-2">
          {artifacts.map((art) => (
            <ArtifactCard key={art.artifact_id} artifact={art} />
          ))}
        </div>
      )}
    </div>
  )
}

export function SessionChatView({
  session,
  providersVersion = 0,
  initialResearchContext = null,
  onOpenSettings,
  onSessionUpdated,
  onResearchApproved,
}: SessionChatViewProps) {
  const [providers, setProviders] = useState<ProviderOut[]>([])
  const [turns, setTurns] = useState<SessionTurnOut[]>([])
  const [loadingTurns, setLoadingTurns] = useState(false)
  const [pendingInterrupt, setPendingInterrupt] = useState<PendingInterrupt | null>(null)
  const [interruptReply, setInterruptReply] = useState('')
  const [draft, setDraft] = useState('')
  const [streaming, setStreaming] = useState(false)
  const [live, setLive] = useState<LiveAssistantState | null>(null)
  const [error, setError] = useState<ChatErrorState | null>(null)
  const [selectedProviderId, setSelectedProviderId] = useState<string | null>(
    session.provider_id,
  )
  const [selectedModelId, setSelectedModelId] = useState<string | null>(session.model_id)
  const abortRef = useRef<AbortController | null>(null)
  const liveRef = useRef<LiveAssistantState | null>(null)
  const autoResearchTriggeredRef = useRef<string | null>(null)

  const updateLive = useCallback(
    (updater: (prev: LiveAssistantState | null) => LiveAssistantState | null) => {
      const next = updater(liveRef.current)
      liveRef.current = next
      setLive(next)
    },
    [],
  )

  useEffect(() => {
    setSelectedProviderId(session.provider_id)
    setSelectedModelId(session.model_id)
  }, [session.id, session.provider_id, session.model_id])

  useEffect(() => {
    const controller = new AbortController()
    api.providers
      .list(controller.signal)
      .then((list) => {
        setProviders(list)
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        setError({ message: getErrorMessage(err) })
      })
    return () => controller.abort()
  }, [providersVersion])

  useEffect(() => {
    // Cancel any active stream and clear transient UI state when switching sessions.
    abortRef.current?.abort()
    abortRef.current = null
    setStreaming(false)
    updateLive(() => null)
    setError(null)
    setDraft('')
    setInterruptReply('')
    setTurns([])
    setPendingInterrupt(null)

    const controller = new AbortController()
    setLoadingTurns(true)
    api.sessions
      .turns(session.id, controller.signal)
      .then((res) => {
        setTurns(res.turns)
        setPendingInterrupt(res.has_pending_interrupt ? res.pending_interrupt : null)
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        setError({ message: getErrorMessage(err) })
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingTurns(false)
      })

    return () => {
      controller.abort()
      abortRef.current?.abort()
    }
  }, [session.id])

  const effectiveProviderId =
    selectedProviderId ?? providers.find((p) => p.is_enabled)?.id ?? null
  const effectiveModelId =
    selectedModelId ??
    providers.find((p) => p.id === effectiveProviderId)?.default_model ??
    null

  const handleModelSelect = async (providerId: string, modelId: string) => {
    const prevProviderId = selectedProviderId
    const prevModelId = selectedModelId
    setSelectedProviderId(providerId)
    setSelectedModelId(modelId)
    setError(null)
    try {
      const updated = await api.sessions.update(session.id, {
        provider_id: providerId,
        model_id: modelId,
      })
      onSessionUpdated?.(updated)
    } catch (err) {
      setSelectedProviderId(prevProviderId)
      setSelectedModelId(prevModelId)
      if (err instanceof ApiError) {
        setError({ code: err.code, message: err.detail })
      } else {
        setError({ message: getErrorMessage(err) })
      }
    }
  }

  const handleStreamEvent = useCallback(
    (event: ChatStreamEvent, turnProvider: string | null, turnModel: string | null) => {
      if (event.type === 'token') {
        updateLive((prev) => ({
          turnId: event.data.turn_id,
          content: (prev?.content ?? '') + event.data.text,
          thinking: prev?.thinking ?? '',
          toolCalls: prev?.toolCalls ?? [],
          artifacts: prev?.artifacts ?? [],
          providerId: prev?.providerId ?? turnProvider,
          modelId: prev?.modelId ?? turnModel,
          aborted: false,
        }))
        return
      }
      if (event.type === 'thinking') {
        updateLive((prev) => ({
          turnId: event.data.turn_id,
          content: prev?.content ?? '',
          thinking: (prev?.thinking ?? '') + event.data.text,
          toolCalls: prev?.toolCalls ?? [],
          artifacts: prev?.artifacts ?? [],
          providerId: prev?.providerId ?? turnProvider,
          modelId: prev?.modelId ?? turnModel,
          aborted: false,
        }))
        return
      }
      if (event.type === 'tool:start') {
        updateLive((prev) => {
          const base: LiveAssistantState = prev ?? {
            turnId: event.data.turn_id,
            content: '',
            thinking: '',
            toolCalls: [],
            artifacts: [],
            providerId: turnProvider,
            modelId: turnModel,
            aborted: false,
          }
          return {
            ...base,
            toolCalls: [
              ...base.toolCalls.filter((t) => t.call_id !== event.data.call_id),
              {
                call_id: event.data.call_id,
                name: event.data.name,
                input: event.data.input,
                status: 'running',
              },
            ],
          }
        })
        return
      }
      if (event.type === 'tool:end') {
        updateLive((prev) => {
          const base: LiveAssistantState = prev ?? {
            turnId: event.data.turn_id,
            content: '',
            thinking: '',
            toolCalls: [],
            artifacts: [],
            providerId: turnProvider,
            modelId: turnModel,
            aborted: false,
          }
          const exists = base.toolCalls.some((t) => t.call_id === event.data.call_id)
          const nextTools = exists
            ? base.toolCalls.map((t) =>
                t.call_id === event.data.call_id
                  ? { ...t, output: event.data.output, status: event.data.status }
                  : t,
              )
            : [
                ...base.toolCalls,
                {
                  call_id: event.data.call_id,
                  name: event.data.name,
                  output: event.data.output,
                  status: event.data.status,
                },
              ]
          return { ...base, toolCalls: nextTools }
        })
        return
      }
      if (event.type === 'artifact') {
        updateLive((prev) => {
          const base: LiveAssistantState = prev ?? {
            turnId: event.data.turn_id,
            content: '',
            thinking: '',
            toolCalls: [],
            artifacts: [],
            providerId: turnProvider,
            modelId: turnModel,
            aborted: false,
          }
          return {
            ...base,
            artifacts: [...base.artifacts, event.data],
          }
        })
        return
      }
      if (event.type === 'interrupt') {
        setPendingInterrupt({
          interrupt_id: event.data.interrupt_id,
          payload: event.data.payload,
          thread_id: event.data.thread_id,
          turn_id: event.data.turn_id,
        })
        return
      }
      if (event.type === 'final') {
        const finalTurn = event.data.turn
        setTurns((prev) => [...prev.filter((t) => t.id !== finalTurn.id), finalTurn])
        updateLive(() => null)
        return
      }
      if (event.type === 'error') {
        setError({
          code: event.data.code,
          message: event.data.detail || event.data.message,
        })
      }
    },
    [updateLive],
  )

  const commitLiveTurnIfNeeded = (aborted: boolean, errorCode?: string) => {
    const curr = liveRef.current
    updateLive(() => null)
    if (!curr) return
    if (
      !curr.content &&
      !curr.thinking &&
      curr.toolCalls.length === 0 &&
      curr.artifacts.length === 0
    ) {
      return
    }
    const committedTools = curr.toolCalls.map((t) => ({
      ...t,
      status: aborted && t.status === 'running' ? 'aborted' : t.status,
    }))
    setTurns((prev) => {
      const id = curr.turnId || `local-${Date.now()}`
      if (prev.some((t) => t.id === id)) return prev
      const nextPos = prev.reduce((max, t) => Math.max(max, t.position), -1) + 1
      const synthesized: SessionTurnOut = {
        id,
        session_id: session.id,
        role: 'assistant',
        content: curr.content,
        thinking: curr.thinking || null,
        tool_calls: committedTools,
        provider_id: curr.providerId,
        model_id: curr.modelId,
        metadata: {
          ...(aborted ? { aborted: true } : {}),
          ...(errorCode ? { error_code: errorCode } : {}),
          ...(curr.artifacts.length > 0 ? { artifacts: curr.artifacts } : {}),
        },
        position: nextPos,
        created_at: new Date().toISOString(),
      }
      return [...prev, synthesized]
    })
  }

  const runStream = async (
    start: (
      handlers: { onEvent: (ev: ChatStreamEvent) => void },
      signal: AbortSignal,
    ) => Promise<{ aborted: boolean }>,
    options: {
      turnProvider: string | null
      turnModel: string | null
      onPreStreamError?: () => void
      onIncomplete?: (sawNewInterrupt: boolean) => void
      onCompleted?: (selection: { providerId: string | null; modelId: string | null }) => void
    },
  ) => {
    const controller = new AbortController()
    abortRef.current = controller
    setStreaming(true)
    updateLive(() => null)

    let sawAnyEvent = false
    let streamErrorCode: string | undefined
    let sawNewInterrupt = false
    let finalProviderId = options.turnProvider
    let finalModelId = options.turnModel

    try {
      const result = await start(
        {
          onEvent: (ev) => {
            sawAnyEvent = true
            if (ev.type === 'error') streamErrorCode = ev.data.code
            if (ev.type === 'interrupt') sawNewInterrupt = true
            if (ev.type === 'final') {
              finalProviderId = ev.data.provider_id
              finalModelId = ev.data.model_id
            }
            handleStreamEvent(ev, options.turnProvider, options.turnModel)
          },
        },
        controller.signal,
      )
      const isIncomplete = result.aborted || Boolean(streamErrorCode)
      commitLiveTurnIfNeeded(isIncomplete, streamErrorCode)
      if (isIncomplete) {
        options.onIncomplete?.(sawNewInterrupt)
      } else {
        options.onCompleted?.({ providerId: finalProviderId, modelId: finalModelId })
      }
    } catch (err) {
      if (!sawAnyEvent) {
        options.onPreStreamError?.()
      } else {
        commitLiveTurnIfNeeded(true, streamErrorCode)
      }
      options.onIncomplete?.(sawNewInterrupt)
      if (err instanceof ApiError) {
        setError({ code: err.code, message: err.detail })
      } else {
        setError({ message: getErrorMessage(err) })
      }
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null
      }
      setStreaming(false)
    }
  }

  const runSend = async (text: string) => {
    const trimmed = text.trim()
    if (!trimmed || streaming || session.status === 'closed' || pendingInterrupt) return

    setError(null)
    setDraft('')

    const tempId = `user-${Date.now()}`
    setTurns((prev) => [
      ...prev,
      {
        id: tempId,
        session_id: session.id,
        role: 'user',
        content: trimmed,
        thinking: null,
        tool_calls: [],
        provider_id: effectiveProviderId,
        model_id: effectiveModelId,
        metadata: {},
        position: prev.reduce((max, t) => Math.max(max, t.position), -1) + 1,
        created_at: new Date().toISOString(),
      },
    ])

    await runStream(
      (handlers, signal) =>
        streamChat(
          {
            session_id: session.id,
            message: trimmed,
            provider_id: effectiveProviderId,
            model_id: effectiveModelId,
            ...(session.mode === 'research' && initialResearchContext
              ? {
                  topic_id: initialResearchContext.topicId ?? null,
                  subtopic_ids: initialResearchContext.subtopicIds ?? null,
                  local_paths: initialResearchContext.localPaths ?? null,
                }
              : {}),
          },
          handlers,
          signal,
        ),
      {
        turnProvider: effectiveProviderId,
        turnModel: effectiveModelId,
        onPreStreamError: () => {
          setTurns((prev) => prev.filter((t) => t.id !== tempId))
          setDraft(trimmed)
        },
        onCompleted: ({ providerId, modelId }) => {
          if (
            providerId !== session.provider_id ||
            modelId !== session.model_id
          ) {
            onSessionUpdated?.({
              ...session,
              provider_id: providerId,
              model_id: modelId,
            })
          }
        },
      },
    )
  }

  const resumeWithValue = async (
    value: unknown,
    options: { fallbackReply?: string; isResearchApprove?: boolean } = {},
  ) => {
    if (!pendingInterrupt || streaming) return
    const prevInterrupt = pendingInterrupt
    setError(null)
    setPendingInterrupt(null)
    setInterruptReply('')

    await runStream(
      (handlers, signal) =>
        resumeChat(
          {
            session_id: session.id,
            value,
            provider_id: effectiveProviderId,
            model_id: effectiveModelId,
          },
          handlers,
          signal,
        ),
      {
        turnProvider: effectiveProviderId,
        turnModel: effectiveModelId,
        onIncomplete: (sawNewInterrupt) => {
          if (!sawNewInterrupt) {
            setPendingInterrupt(prevInterrupt)
            if (options.fallbackReply !== undefined) {
              setInterruptReply(options.fallbackReply)
            }
          }
        },
        onCompleted: () => {
          if (options.isResearchApprove) {
            void onResearchApproved?.()
          }
        },
      },
    )
  }

  const handleResumeInterrupt = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!pendingInterrupt || streaming) return
    const value = interruptReply.trim()
    if (!value) return
    await resumeWithValue(value, { fallbackReply: value })
  }

  const handleApproveResearchPacks = (
    packs: KnowledgePackDraft[],
    sources: CandidateSource[],
  ) => {
    void resumeWithValue(
      { decision: 'approve', packs, sources },
      { isResearchApprove: true },
    )
  }

  const handleRejectResearchPacks = () => {
    void resumeWithValue({ decision: 'reject' })
  }

  const handleApproveOnboarding = (
    subject: OnboardingSubjectDraft,
    topics: OnboardingTopicDraft[],
    sources: CandidateSource[],
  ) => {
    void resumeWithValue({ decision: 'approve', subject, topics, sources })
  }

  const handleCancelOnboarding = () => {
    void resumeWithValue({ decision: 'reject' })
  }

  useEffect(() => {
    if (
      session.mode !== 'research' ||
      !initialResearchContext ||
      session.status === 'closed' ||
      loadingTurns ||
      turns.length > 0 ||
      pendingInterrupt ||
      streaming ||
      providers.length === 0 ||
      !effectiveProviderId
    ) {
      return
    }
    if (autoResearchTriggeredRef.current === session.id) return
    autoResearchTriggeredRef.current = session.id
    const targetLabel =
      initialResearchContext.topicTitle ||
      initialResearchContext.topicId ||
      (initialResearchContext.subtopicIds?.join(', ') ?? 'target subtopics')
    void runSend(`Research and draft Knowledge Packs for ${targetLabel}.`)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    session.id,
    session.mode,
    session.status,
    initialResearchContext,
    loadingTurns,
    turns.length,
    pendingInterrupt,
    streaming,
    providers.length,
    effectiveProviderId,
  ])

  const handleStop = () => {
    abortRef.current?.abort()
  }

  const interruptPromptText =
    pendingInterrupt?.payload &&
    typeof pendingInterrupt.payload === 'object' &&
    'question' in pendingInterrupt.payload &&
    typeof (pendingInterrupt.payload as { question?: unknown }).question === 'string'
      ? (pendingInterrupt.payload as { question: string }).question
      : formatValue(pendingInterrupt?.payload)

  const isSearchError = Boolean(error?.code && SEARCH_ERROR_CODE_SET.has(error.code))
  const canOpenSettingsFromError =
    Boolean(onOpenSettings) &&
    Boolean(error?.code && (SETTINGS_ERROR_CODES.has(error.code) || isSearchError))

  return (
    <section
      aria-label={`Session chat for ${session.id}`}
      className="flex flex-col overflow-hidden rounded-xl border border-slate-200 bg-slate-50 shadow-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-white px-4 py-2.5">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold capitalize text-slate-900">
            {session.mode} Chat
          </h3>
          <p className="font-mono text-[11px] text-slate-400">{session.id}</p>
        </div>
        {session.status === 'closed' && (
          <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-600">
            Session closed (read-only)
          </span>
        )}
      </div>

      {/* Transcript */}
      <div className="max-h-[480px] min-h-[220px] space-y-3 overflow-y-auto p-4">
        {loadingTurns ? (
          <p className="py-6 text-center text-xs text-slate-500">Loading conversation…</p>
        ) : turns.length === 0 && !live ? (
          <p className="py-8 text-center text-xs text-slate-400">
            No turns yet. Select a model below and send a message to start.
          </p>
        ) : (
          turns.map((turn) =>
            turn.role === 'user' ? (
              <div key={turn.id} className="flex justify-end">
                <div className="max-w-[85%] rounded-2xl rounded-br-sm bg-indigo-600 px-4 py-2.5 text-sm text-white shadow-xs">
                  <p className="whitespace-pre-wrap">{turn.content}</p>
                </div>
              </div>
            ) : (
              <AssistantMessageBody
                key={turn.id}
                content={turn.content}
                thinking={turn.thinking}
                toolCalls={readToolCalls(turn.tool_calls)}
                artifacts={readArtifacts(turn.metadata)}
                providerId={turn.provider_id}
                modelId={turn.model_id}
                aborted={Boolean(turn.metadata?.aborted)}
                errorCode={
                  typeof turn.metadata?.error_code === 'string'
                    ? turn.metadata.error_code
                    : null
                }
              />
            ),
          )
        )}

        {live && (
          <AssistantMessageBody
            content={live.content}
            thinking={live.thinking || null}
            toolCalls={live.toolCalls}
            artifacts={live.artifacts}
            providerId={live.providerId}
            modelId={live.modelId}
            aborted={live.aborted}
          />
        )}

        {pendingInterrupt &&
          (isResearchPackReview(pendingInterrupt.payload) ? (
            <ResearchPackReviewCard
              payload={pendingInterrupt.payload}
              busy={streaming}
              onApprove={handleApproveResearchPacks}
              onReject={handleRejectResearchPacks}
              onOpenSearchSettings={
                onOpenSettings ? () => onOpenSettings('search') : undefined
              }
            />
          ) : isOnboardingReview(pendingInterrupt.payload) ? (
            <CurriculumOnboardingReviewCard
              payload={pendingInterrupt.payload}
              busy={streaming}
              onApprove={handleApproveOnboarding}
              onCancel={handleCancelOnboarding}
              onOpenSearchSettings={
                onOpenSettings ? () => onOpenSettings('search') : undefined
              }
            />
          ) : (
            <form
              onSubmit={(e) => void handleResumeInterrupt(e)}
              className="space-y-2.5 rounded-xl border border-amber-300 bg-amber-50 p-4"
            >
              <div className="flex items-start gap-2 text-amber-900">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                <div className="space-y-1 text-xs">
                  <p className="font-semibold">Action required to continue</p>
                  <p className="whitespace-pre-wrap text-amber-800">{interruptPromptText}</p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  aria-label="Interrupt response"
                  value={interruptReply}
                  onChange={(e) => setInterruptReply(e.target.value)}
                  placeholder="Type response to resume…"
                  className="min-w-0 flex-1 rounded-lg border border-amber-300 bg-white px-3 py-1.5 text-sm focus:border-amber-500 focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={streaming || !interruptReply.trim()}
                  className="rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-700 disabled:opacity-50"
                >
                  Resume Turn
                </button>
              </div>
            </form>
          ))}
      </div>

      {/* Inline error banner */}
      {error && (
        <div className="px-4 pb-2">
          <FeedbackBanner
            tone="error"
            message={error.code ? `${error.code}: ${error.message}` : error.message}
            onDismiss={() => setError(null)}
            action={
              canOpenSettingsFromError && onOpenSettings ? (
                <button
                  type="button"
                  onClick={() => onOpenSettings(isSearchError ? 'search' : 'providers')}
                  className="inline-flex items-center gap-1 rounded-md border border-rose-300 bg-white px-2.5 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50"
                >
                  <Settings className="h-3.5 w-3.5" />
                  {isSearchError ? 'Open Search Settings' : 'Open Settings'}
                </button>
              ) : undefined
            }
          />
        </div>
      )}

      {/* Composer */}
      <form
        onSubmit={(e) => {
          e.preventDefault()
          void runSend(draft)
        }}
        className="space-y-2 border-t border-slate-200 bg-white p-3"
      >
        <textarea
          aria-label="Chat message"
          rows={2}
          disabled={session.status === 'closed' || streaming || Boolean(pendingInterrupt)}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              void runSend(draft)
            }
          }}
          placeholder={
            session.status === 'closed'
              ? 'This session is closed.'
              : pendingInterrupt
                ? 'Resolve the pending interrupt above before sending a new message.'
                : 'Ask a study question… (Enter to send, Shift+Enter for newline)'
          }
          className="w-full resize-none rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none disabled:bg-slate-50"
        />

        <div className="flex flex-wrap items-center justify-between gap-2">
          <ModelPickerPopover
            providers={providers}
            providersVersion={providersVersion}
            selectedProviderId={effectiveProviderId}
            selectedModelId={effectiveModelId}
            disabled={session.status === 'closed' || streaming}
            onSelect={(providerId, modelId) => void handleModelSelect(providerId, modelId)}
            onOpenSettings={onOpenSettings ? () => onOpenSettings('providers') : undefined}
          />

          {streaming ? (
            <button
              type="button"
              onClick={handleStop}
              className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-rose-700"
            >
              <Square className="h-3.5 w-3.5 fill-current" />
              Stop
            </button>
          ) : (
            <button
              type="submit"
              disabled={session.status === 'closed' || Boolean(pendingInterrupt) || !draft.trim()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
            >
              <Send className="h-3.5 w-3.5" />
              Send
            </button>
          )}
        </div>
      </form>
    </section>
  )
}
