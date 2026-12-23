import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Collapsible } from '@base-ui/react/collapsible'
import {
  AlertTriangle,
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
  type KnowledgePackDraft,
  type PendingInterrupt,
  type ProviderOut,
  type ResearchBatchContext,
  type ResearchPackReviewPayload,
  type SessionTurnOut,
  type StageEvent,
  type ToolCallSummary,
  type TurnUsageCallOut,
  type TurnUsageOut,
  type VerificationItem,
  type VerificationStatus,
} from '../api/runtimeTypes'
import { resumeChat, streamChat, tailSessionRun } from '../api/sse'
import type { SessionResponse, VisualArtifactResponse } from '../api/types'
import { statusBadgeClass } from '../lib/format'
import { SessionActiveTime } from './SessionActiveTime'
import { AssessmentConfirmCard, isAssessmentConfirmation } from './AssessmentConfirmCard'
import { AgentWorkTrace } from './AgentWorkTrace'
import { upsertStageEvent } from './LiveProgressCard'
import { ModelPickerPopover } from './ModelPickerPopover'
import { ResearchPackReviewCard } from './ResearchPackReviewCard'
import { StudyToolCard, parseStudyToolResult } from './StudyToolCard'
import { VisualArtifactFrame } from './VisualArtifactFrame'
import { FeedbackBanner } from './ui/FeedbackBanner'
import { VerificationNotice } from './VerificationNotice'
import { VisualArtifactSelect } from './VisualArtifactSelect'
import { useVisualArtifacts } from '../hooks/useVisualArtifacts'

interface SessionChatViewProps {
  session: SessionResponse
  providersVersion?: number
  initialResearchContext?: ResearchBatchContext | null
  visualLabArtifactId?: string | null
  fullHeight?: boolean
  headerLeading?: ReactNode
  onOpenSettings?: (tab?: 'providers' | 'search') => void
  onSessionUpdated?: (session: SessionResponse) => void
  onRefreshSessions?: () => Promise<void> | void
  onResearchApproved?: () => Promise<void> | void
}

interface LiveAssistantState {
  turnId: string
  content: string
  thinking: string
  toolCalls: ToolCallSummary[]
  artifacts: ArtifactItem[]
  verification?: VerificationItem | null
  stages: StageEvent[]
  currentStage: StageEvent | null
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
    undone: typeof item.undone === 'boolean' ? item.undone : undefined,
    undone_message: typeof item.undone_message === 'string' ? item.undone_message : undefined,
  }))
}

function optionalString(value: unknown): string | undefined {
  return typeof value === 'string' ? value : undefined
}

function readArtifacts(metadata: Record<string, unknown>): ArtifactItem[] {
  const raw = metadata.artifacts
  if (!Array.isArray(raw)) return []
  const byId = new Map<string, ArtifactItem>()
  raw
    .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object'))
    .forEach((item, idx) => {
      const artifactId = typeof item.artifact_id === 'string' ? item.artifact_id : `art-${idx}`
      byId.delete(artifactId)
      byId.set(artifactId, {
        artifact_id: artifactId,
        title: typeof item.title === 'string' ? item.title : null,
        kind: typeof item.kind === 'string' ? item.kind : 'markdown',
        content: typeof item.content === 'string' ? item.content : '',
        description: optionalString(item.description),
        html_content: optionalString(item.html_content),
        css_content: optionalString(item.css_content),
        js_content: optionalString(item.js_content),
        shared_css_tokens_enabled:
          typeof item.shared_css_tokens_enabled === 'boolean'
            ? item.shared_css_tokens_enabled
            : undefined,
        subject_id: optionalString(item.subject_id),
        subtopic_id:
          typeof item.subtopic_id === 'string' || item.subtopic_id === null
            ? item.subtopic_id
            : undefined,
      })
    })
  return Array.from(byId.values())
}

function latestArtifactIdFromTurns(turns: SessionTurnOut[]): string | null {
  for (let turnIdx = turns.length - 1; turnIdx >= 0; turnIdx -= 1) {
    const artifacts = readArtifacts(turns[turnIdx].metadata)
    for (let artIdx = artifacts.length - 1; artIdx >= 0; artIdx -= 1) {
      if (artifacts[artIdx].artifact_id) return artifacts[artIdx].artifact_id
    }
  }
  return null
}

function readStages(metadata: Record<string, unknown>): StageEvent[] {
  const raw = metadata.stages
  if (!Array.isArray(raw)) return []
  return raw
    .filter(
      (item): item is Record<string, unknown> =>
        Boolean(item && typeof item === 'object' && typeof (item as { stage?: unknown }).stage === 'string'),
    )
    .map((item) => ({
      stage: String(item.stage),
      label: typeof item.label === 'string' ? item.label : String(item.stage),
      status:
        item.status === 'done' ||
        item.status === 'running' ||
        item.status === 'validating' ||
        item.status === 'committing' ||
        item.status === 'error'
          ? item.status
          : 'done',
      detail: typeof item.detail === 'string' ? item.detail : undefined,
      timestamp: typeof item.timestamp === 'string' ? item.timestamp : '',
      turn_id: typeof item.turn_id === 'string' ? item.turn_id : undefined,
      thread_id: typeof item.thread_id === 'string' ? item.thread_id : undefined,
    }))
}

const VERIFICATION_RUNNING_NOTE = 'Verifying this reply against the active Knowledge Pack…'

function isVerificationStatus(value: unknown): value is VerificationStatus {
  return (
    value === 'running' ||
    value === 'verified' ||
    value === 'caution' ||
    value === 'correction_needed' ||
    value === 'unavailable'
  )
}

function markVerificationStage(
  stages: StageEvent[],
  verification: VerificationItem,
): StageEvent[] {
  const status =
    verification.status === 'running'
      ? 'running'
      : verification.status === 'unavailable'
        ? 'error'
        : 'done'
  const detail =
    verification.note || verification.error_code || undefined
  return stages.map((stage) =>
    stage.stage === 'verification'
      ? { ...stage, status, detail: detail ?? stage.detail }
      : stage,
  )
}

function runningVerificationFromStages(stages: StageEvent[]): VerificationItem | null {
  const running = [...stages]
    .reverse()
    .find((stage) => stage.stage === 'verification' && stage.status === 'running')
  if (!running) return null
  return {
    status: 'running',
    note: running.detail || VERIFICATION_RUNNING_NOTE,
    error_code: null,
  }
}

function readVerification(metadata: Record<string, unknown>): VerificationItem | null {
  const raw = metadata.verification
  if (!raw || typeof raw !== 'object') return null
  const item = raw as Record<string, unknown>
  const status = item.status
  if (!isVerificationStatus(status)) {
    return null
  }
  const sourceIds = Array.isArray(item.source_ids)
    ? item.source_ids
        .filter((value): value is string => typeof value === 'string')
        .map((value) => value)
    : undefined
  return {
    status,
    note:
      typeof item.note === 'string'
        ? item.note
        : typeof item.message === 'string'
          ? item.message
          : status === 'running'
            ? VERIFICATION_RUNNING_NOTE
            : '',
    pointer: typeof item.pointer === 'string' && item.pointer ? item.pointer : null,
    claim_id: typeof item.claim_id === 'string' ? item.claim_id : null,
    source_ids: sourceIds,
    locator: item.locator ?? null,
    error_code: typeof item.error_code === 'string' ? item.error_code : null,
  }
}

function readNullableNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function readUsage(metadata: Record<string, unknown>): TurnUsageOut | null {
  const raw = metadata.usage
  if (!raw || typeof raw !== 'object') return null
  const item = raw as Record<string, unknown>
  const calls: TurnUsageCallOut[] | undefined = Array.isArray(item.calls)
    ? item.calls
        .filter((call): call is Record<string, unknown> => Boolean(call && typeof call === 'object'))
        .map((call) => ({
          provider_id: optionalString(call.provider_id) ?? null,
          model_id: optionalString(call.model_id) ?? null,
          role: optionalString(call.role),
          kind: optionalString(call.kind),
          input_tokens: readNullableNumber(call.input_tokens),
          output_tokens: readNullableNumber(call.output_tokens),
          cached_input_tokens: readNullableNumber(call.cached_input_tokens),
          total_tokens: readNullableNumber(call.total_tokens),
          cache_read_percent: readNullableNumber(call.cache_read_percent),
        }))
    : undefined
  const inputTokens = readNullableNumber(item.input_tokens)
  const outputTokens = readNullableNumber(item.output_tokens)
  const cachedInputTokens = readNullableNumber(item.cached_input_tokens)
  return {
    input_tokens: inputTokens,
    output_tokens: outputTokens,
    cached_input_tokens: cachedInputTokens,
    total_tokens: readNullableNumber(item.total_tokens),
    cache_read_percent: readNullableNumber(item.cache_read_percent),
    input_complete:
      typeof item.input_complete === 'boolean' ? item.input_complete : inputTokens !== null,
    output_complete:
      typeof item.output_complete === 'boolean'
        ? item.output_complete
        : outputTokens !== null,
    cached_input_complete:
      typeof item.cached_input_complete === 'boolean'
        ? item.cached_input_complete
        : cachedInputTokens !== null,
    total_complete:
      typeof item.total_complete === 'boolean'
        ? item.total_complete
        : readNullableNumber(item.total_tokens) !== null,
    call_count:
      typeof item.call_count === 'number' && Number.isFinite(item.call_count)
        ? item.call_count
        : calls?.length,
    calls,
  }
}

function latestTutorUsage(turns: SessionTurnOut[]): TurnUsageOut | null {
  for (let idx = turns.length - 1; idx >= 0; idx -= 1) {
    const turn = turns[idx]
    if (turn.role !== 'assistant') continue
    const usage = readUsage(turn.metadata ?? {})
    if (usage) return usage
  }
  return null
}

function formatUsageTokens(value: number | null, complete?: boolean): string {
  if (value === null || complete === false) return '—'
  return value.toLocaleString('en-US')
}

function formatUsageCache(percent: number | null, complete?: boolean): string {
  if (percent === null || complete === false) return '—'
  const text = Number.isInteger(percent) ? percent.toFixed(0) : percent.toFixed(1)
  return `${text}%`
}

function ToolCallCard({
  tool,
  subjectId,
  sessionId,
  turnId,
}: {
  tool: ToolCallSummary
  subjectId?: string
  sessionId?: string
  turnId?: string
}) {
  const studyResult = parseStudyToolResult(tool)
  if (studyResult) {
    return (
      <StudyToolCard
        tool={tool}
        result={studyResult}
        fallbackSubjectId={subjectId}
        sessionId={sessionId}
        turnId={turnId}
      />
    )
  }

  const statusClass =
    tool.status === 'error'
      ? 'bg-danger-soft-hover text-danger-text-deep'
      : tool.status === 'running'
        ? 'bg-warning-soft-hover text-warning-text-deep'
        : tool.status === 'aborted'
          ? 'bg-surface-strong text-ink-secondary'
          : 'bg-success-soft-hover text-success-text-deep'

  return (
    <Collapsible.Root className="rounded-lg border border-line bg-surface-subtle/60">
      <Collapsible.Trigger className="group flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-xs">
        <span className="flex min-w-0 items-center gap-1.5 font-medium text-ink-secondary">
          <ChevronRight className="h-3.5 w-3.5 shrink-0 transition-transform group-data-[panel-open]:rotate-90" />
          <Wrench className="h-3.5 w-3.5 shrink-0 text-ink-subtle" />
          <span className="truncate font-mono">{tool.name}</span>
        </span>
        <span className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-medium ${statusClass}`}>
          {tool.status}
        </span>
      </Collapsible.Trigger>
      <Collapsible.Panel className="space-y-2 border-t border-line px-3 py-2 text-[11px]">
        {tool.input !== undefined && (
          <div>
            <p className="font-semibold text-ink-subtle">Input</p>
            <pre className="mt-0.5 overflow-x-auto rounded bg-surface p-2 font-mono text-ink-secondary ring-1 ring-line">
              {formatValue(tool.input)}
            </pre>
          </div>
        )}
        {tool.output !== undefined && (
          <div>
            <p className="font-semibold text-ink-subtle">Output</p>
            <pre className="mt-0.5 overflow-x-auto rounded bg-surface p-2 font-mono text-ink-secondary ring-1 ring-line">
              {formatValue(tool.output)}
            </pre>
          </div>
        )}
      </Collapsible.Panel>
    </Collapsible.Root>
  )
}

function ArtifactCard({ artifact }: { artifact: ArtifactItem }) {
  const isVisual =
    artifact.kind === 'visual_artifact' || typeof artifact.html_content === 'string'
  return (
    <div className="rounded-lg border border-primary-line bg-primary-soft/40 p-3">
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-primary-darker">
          <FileCode2 className="h-3.5 w-3.5 text-primary" />
          {artifact.title || 'Artifact'}
        </span>
        <span className="rounded bg-surface px-1.5 py-0.5 font-mono text-[10px] text-primary-strong ring-1 ring-primary-line">
          {artifact.kind}
        </span>
      </div>
      {artifact.description && (
        <p className="mb-2 text-[11px] text-primary-darker/70">{artifact.description}</p>
      )}
      {isVisual ? (
        <VisualArtifactFrame
          artifact={{
            artifact_id: artifact.artifact_id,
            title: artifact.title,
            description: artifact.description,
            html_content: artifact.html_content ?? artifact.content ?? '',
            css_content: artifact.css_content,
            js_content: artifact.js_content,
            shared_css_tokens_enabled: artifact.shared_css_tokens_enabled,
          }}
        />
      ) : (
        <div className="markdown-body rounded bg-surface p-2.5 text-xs ring-1 ring-primary-line-subtle">
          {artifact.kind === 'markdown' ? (
            <ReactMarkdown>{artifact.content}</ReactMarkdown>
          ) : (
            <pre className="overflow-x-auto font-mono text-ink-soft">{artifact.content}</pre>
          )}
        </div>
      )}
    </div>
  )
}

function readDurationMs(metadata: Record<string, unknown>): number | null {
  return typeof metadata.duration_ms === 'number' && Number.isFinite(metadata.duration_ms)
    ? metadata.duration_ms
    : null
}

function AssistantMessageBody({
  subjectId,
  sessionId,
  turnId,
  content,
  thinking,
  toolCalls,
  artifacts,
  verification = null,
  stages = [],
  durationMs = null,
  active = false,
  currentStage = null,
  startedAt = null,
  providerId,
  modelId,
  aborted,
  errorCode,
  stoppedAtStage,
}: {
  subjectId?: string
  sessionId?: string
  turnId?: string
  content: string
  thinking: string | null
  toolCalls: ToolCallSummary[]
  artifacts: ArtifactItem[]
  verification?: VerificationItem | null
  stages?: StageEvent[]
  durationMs?: number | null
  active?: boolean
  currentStage?: StageEvent | null
  startedAt?: string | null
  providerId: string | null
  modelId: string | null
  aborted: boolean
  errorCode?: string | null
  stoppedAtStage?: string | null
}) {
  const modelBadge =
    providerId && modelId
      ? `${providerId} · ${modelId}`
      : modelId || providerId || null

  const studyToolCalls = toolCalls.filter((t) => parseStudyToolResult(t) !== null)
  const traceToolCalls = toolCalls.filter((t) => parseStudyToolResult(t) === null)

  return (
    <div className="flex min-w-0 justify-start">
      <div className="w-full min-w-0 max-w-[92%] space-y-2 overflow-hidden rounded-2xl rounded-tl-sm border border-line/80 bg-surface p-3.5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-ink-subtle">
          <span className="font-semibold text-ink-secondary">Assistant</span>
          <div className="flex items-center gap-1.5">
            {aborted && (
              <span className="rounded-full bg-warning-soft-hover px-2 py-0.5 font-medium text-warning-text-deep">
                {stoppedAtStage ? `Stopped · ${stoppedAtStage}` : 'Stopped'}
              </span>
            )}
            {errorCode && (
              <span className="rounded-full bg-danger-soft-hover px-2 py-0.5 font-mono text-[10px] font-medium text-danger-text-deep">
                {errorCode}
              </span>
            )}
            {modelBadge && (
              <span className="rounded-full bg-surface-muted px-2 py-0.5 font-mono text-[10px] text-ink-muted">
                {modelBadge}
              </span>
            )}
          </div>
        </div>

        <AgentWorkTrace
          active={active}
          thinking={thinking}
          toolCalls={traceToolCalls}
          stages={stages}
          currentStage={currentStage}
          startedAt={startedAt}
          durationMs={durationMs}
        />

        {studyToolCalls.length > 0 && (
          <div className="space-y-1.5">
            {studyToolCalls.map((tool) => (
              <ToolCallCard
                key={tool.call_id}
                tool={tool}
                subjectId={subjectId}
                sessionId={sessionId}
                turnId={turnId}
              />
            ))}
          </div>
        )}

        {content && (
          <div className="markdown-body min-w-0 max-w-full overflow-x-auto text-sm">
            <ReactMarkdown>{content}</ReactMarkdown>
          </div>
        )}

        {verification && <VerificationNotice verification={verification} />}

        {artifacts.length > 0 && (
          <div className="space-y-2">
            {artifacts.map((art) => (
              <ArtifactCard key={art.artifact_id} artifact={art} />
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

export function SessionChatView({
  session,
  providersVersion = 0,
  initialResearchContext = null,
  visualLabArtifactId = null,
  fullHeight = false,
  headerLeading,
  onOpenSettings,
  onSessionUpdated,
  onRefreshSessions,
  onResearchApproved,
}: SessionChatViewProps) {
  const [providers, setProviders] = useState<ProviderOut[]>([])
  const [turns, setTurns] = useState<SessionTurnOut[]>([])
  const [loadingTurns, setLoadingTurns] = useState(false)
  const [turnsLoadedForSessionId, setTurnsLoadedForSessionId] = useState<string | null>(null)
  const [pendingInterrupt, setPendingInterrupt] = useState<PendingInterrupt | null>(null)
  const [interruptReply, setInterruptReply] = useState('')
  const [draft, setDraft] = useState('')
  const [streaming, setStreaming] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [runStartedAt, setRunStartedAt] = useState<string | null>(null)
  const [stalledAt, setStalledAt] = useState<string[]>([])
  const [sessionStatus, setSessionStatus] = useState<string>(session.status)
  const [live, setLive] = useState<LiveAssistantState | null>(null)
  const [error, setError] = useState<ChatErrorState | null>(null)
  const [selectedProviderId, setSelectedProviderId] = useState<string | null>(
    session.provider_id,
  )
  const [selectedModelId, setSelectedModelId] = useState<string | null>(session.model_id)
  const [visualArtifactTarget, setVisualArtifactTarget] = useState<string>(
    visualLabArtifactId ?? '',
  )
  const { artifacts: visualArtifacts, setArtifacts: setVisualArtifacts } =
    useVisualArtifacts(session.subject_id, session.mode === 'visualize')
  const abortRef = useRef<AbortController | null>(null)
  const liveRef = useRef<LiveAssistantState | null>(null)
  const stopRequestedRef = useRef(false)
  const hasActiveRunRef = useRef(false)
  const autoResearchTriggeredRef = useRef<string | null>(null)
  const visualTargetTouchedRef = useRef(false)

  const effectiveStatus = sessionStatus ?? session.status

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
    setSessionStatus(session.status)
  }, [session.id, session.status])

  useEffect(() => {
    setVisualArtifactTarget(visualLabArtifactId ?? '')
    visualTargetTouchedRef.current = Boolean(visualLabArtifactId)
  }, [session.id, visualLabArtifactId])

  useEffect(() => {
    if (session.mode !== 'visualize' || visualTargetTouchedRef.current) return
    const latestArtifactId = latestArtifactIdFromTurns(turns)
    if (latestArtifactId) {
      setVisualArtifactTarget(latestArtifactId)
    }
  }, [turns, session.mode, session.id])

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
      if (event.type === 'stage') {
        updateLive((prev) => {
          const base: LiveAssistantState = prev ?? {
            turnId: event.data.turn_id ?? '',
            content: '',
            thinking: '',
            toolCalls: [],
            artifacts: [],
            verification: null,
            stages: [],
            currentStage: null,
            providerId: turnProvider,
            modelId: turnModel,
            aborted: false,
          }
          return {
            ...base,
            turnId: base.turnId || event.data.turn_id || '',
            stages: upsertStageEvent(base.stages, event.data),
            currentStage: event.data,
            verification:
              event.data.stage === 'verification' &&
              event.data.status === 'running' &&
              !base.verification
                ? {
                    status: 'running',
                    note: event.data.detail || VERIFICATION_RUNNING_NOTE,
                  }
                : base.verification,
          }
        })
        return
      }
      if (event.type === 'token') {
        updateLive((prev) => ({
          turnId: event.data.turn_id,
          content: (prev?.content ?? '') + event.data.text,
          thinking: prev?.thinking ?? '',
          toolCalls: prev?.toolCalls ?? [],
          artifacts: prev?.artifacts ?? [],
          verification: prev?.verification ?? null,
          stages: prev?.stages ?? [],
          currentStage: prev?.currentStage ?? null,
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
          verification: prev?.verification ?? null,
          stages: prev?.stages ?? [],
          currentStage: prev?.currentStage ?? null,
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
            verification: null,
            stages: [],
            currentStage: null,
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
            verification: null,
            stages: [],
            currentStage: null,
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
            verification: null,
            stages: [],
            currentStage: null,
            providerId: turnProvider,
            modelId: turnModel,
            aborted: false,
          }
          return {
            ...base,
            artifacts: [
              ...base.artifacts.filter((a) => a.artifact_id !== event.data.artifact_id),
              event.data,
            ],
          }
        })
        if (session.mode === 'visualize' && event.data.artifact_id) {
          const artifactId = event.data.artifact_id
          setVisualArtifactTarget(artifactId)
          setVisualArtifacts((prev) => {
            const existing = prev.find((item) => item.artifact_id === artifactId)
            const nextArtifact: VisualArtifactResponse = {
              artifact_id: artifactId,
              subject_id:
                event.data.subject_id ?? existing?.subject_id ?? session.subject_id,
              subtopic_id:
                event.data.subtopic_id ?? existing?.subtopic_id ?? null,
              title:
                event.data.title ?? existing?.title ?? 'Visual Artifact',
              description:
                event.data.description ?? existing?.description ?? '',
              html_content:
                event.data.html_content ??
                event.data.content ??
                existing?.html_content ??
                '',
              css_content: event.data.css_content ?? existing?.css_content ?? '',
              js_content: event.data.js_content ?? existing?.js_content ?? '',
              shared_css_tokens_enabled:
                event.data.shared_css_tokens_enabled ??
                existing?.shared_css_tokens_enabled ??
                true,
              created_at: existing?.created_at ?? '',
              updated_at: existing?.updated_at ?? '',
            }
            if (!existing) return [...prev, nextArtifact]
            return prev.map((item) =>
              item.artifact_id === artifactId ? nextArtifact : item,
            )
          })
        }
        return
      }
      if (event.type === 'verification') {
        const verificationPayload: VerificationItem = {
          status: event.data.status,
          note: event.data.note,
          pointer: event.data.pointer ?? null,
          claim_id: event.data.claim_id ?? null,
          source_ids: event.data.source_ids,
          locator: event.data.locator,
          error_code: event.data.error_code ?? null,
        }
        const targetTurnId = event.data.turn_id
        updateLive((prev) => {
          if (!prev) return prev
          if (prev.turnId && targetTurnId && prev.turnId !== targetTurnId) return prev
          return {
            ...prev,
            turnId: prev.turnId || targetTurnId || '',
            verification: verificationPayload,
            stages: markVerificationStage(prev.stages, verificationPayload),
          }
        })
        if (targetTurnId) {
          setTurns((prev) =>
            prev.map((turn) =>
              turn.id === targetTurnId
                ? {
                    ...turn,
                    metadata: {
                      ...turn.metadata,
                      verification: verificationPayload,
                      ...(readStages(turn.metadata).length > 0
                        ? {
                            stages: markVerificationStage(
                              readStages(turn.metadata),
                              verificationPayload,
                            ),
                          }
                        : {}),
                    },
                  }
                : turn,
            ),
          )
        }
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
        const liveState = liveRef.current
        const liveVerification = liveState?.verification
        const liveStages = liveState?.stages ?? []
        const finalUsage = finalTurn.metadata?.usage ?? event.data.usage
        let mergedMetadata = finalTurn.metadata
        if (finalUsage && !mergedMetadata?.usage) {
          mergedMetadata = { ...mergedMetadata, usage: finalUsage }
        }
        if (liveStages.length > 0 && !Array.isArray(mergedMetadata?.stages)) {
          mergedMetadata = { ...mergedMetadata, stages: liveStages }
        }
        if (liveVerification && !mergedMetadata?.verification) {
          mergedMetadata = { ...mergedMetadata, verification: liveVerification }
        }
        const mergedTurn =
          mergedMetadata !== finalTurn.metadata
            ? { ...finalTurn, metadata: mergedMetadata }
            : finalTurn
        setTurns((prev) => [
          ...prev.filter((t) => t.id !== mergedTurn.id),
          mergedTurn,
        ])
        updateLive(() => null)
        setStreaming(false)
        setRunStartedAt(null)
        return
      }
      if (event.type === 'done') {
        setStreaming(false)
        setRunStartedAt(null)
        setStopping(false)
        hasActiveRunRef.current = false
        return
      }
      if (event.type === 'error') {
        setError({
          code: event.data.code,
          message: event.data.detail || event.data.message,
        })
      }
    },
    [session.mode, session.subject_id, updateLive],
  )

  const commitLiveTurnIfNeeded = useCallback(
    (aborted: boolean, errorCode?: string) => {
      const curr = liveRef.current
      updateLive(() => null)
      if (!curr) return
      if (
        !curr.content &&
        !curr.thinking &&
        curr.toolCalls.length === 0 &&
        curr.artifacts.length === 0 &&
        !curr.verification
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
            ...(curr.verification ? { verification: curr.verification } : {}),
            ...(curr.stages.length > 0 ? { stages: curr.stages } : {}),
          },
          position: nextPos,
          created_at: new Date().toISOString(),
        }
        return [...prev, synthesized]
      })
    },
    [session.id, updateLive],
  )

  const syncSessionAfterRun = useCallback(
    async (
      options: { sawNewInterrupt?: boolean; fallbackStatus?: string; replaceTurnsIfNonEmpty?: boolean } = {},
    ) => {
      try {
        const refreshed = await api.sessions.turns(session.id)
        if (refreshed.session_status) {
          setSessionStatus(refreshed.session_status)
        } else if (options.fallbackStatus) {
          setSessionStatus(options.fallbackStatus)
        }
        setStalledAt(refreshed.stalled_at ?? [])
        if (options.replaceTurnsIfNonEmpty !== false && refreshed.turns.length > 0) {
          setTurns(refreshed.turns)
        }
        if (!options.sawNewInterrupt) {
          if (refreshed.has_pending_interrupt && refreshed.pending_interrupt) {
            setPendingInterrupt(refreshed.pending_interrupt)
          } else {
            setPendingInterrupt(null)
          }
        }
        const nextStatus = refreshed.session_status ?? options.fallbackStatus ?? session.status
        onSessionUpdated?.({
          ...session,
          status: nextStatus,
          is_running: refreshed.active_run?.status === 'running',
          active_stage: refreshed.active_run?.current_stage?.stage ?? null,
        })
      } catch {
        if (options.fallbackStatus) {
          setSessionStatus(options.fallbackStatus)
          onSessionUpdated?.({
            ...session,
            status: options.fallbackStatus,
            is_running: false,
            active_stage: null,
          })
        }
      }
      await onRefreshSessions?.()
    },
    [onRefreshSessions, onSessionUpdated, session],
  )

  const runStream = useCallback(
    async (
      start: (
        handlers: { onEvent: (ev: ChatStreamEvent) => void },
        signal: AbortSignal,
      ) => Promise<{ aborted: boolean }>,
      options: {
        turnProvider: string | null
        turnModel: string | null
        startedAt?: string
        preserveInitialLive?: boolean
        ignoreNotFoundActiveRun?: boolean
        onPreStreamError?: () => void
        onIncomplete?: (sawNewInterrupt: boolean) => void
        onCompleted?: (
          selection: { providerId: string | null; modelId: string | null },
          sawNewInterrupt: boolean,
        ) => void
      },
    ) => {
      const controller = new AbortController()
      abortRef.current = controller
      stopRequestedRef.current = false
      hasActiveRunRef.current = true
      setStreaming(true)
      setStalledAt([])
      setRunStartedAt(options.startedAt ?? new Date().toISOString())
      if (!options.preserveInitialLive) {
        updateLive(() => null)
      }
      onSessionUpdated?.({
        ...session,
        status: sessionStatus,
        is_running: true,
        active_stage: liveRef.current?.currentStage?.stage ?? null,
      })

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
        if (stopRequestedRef.current || abortRef.current !== controller) {
          return
        }
        const isIncomplete = result.aborted || Boolean(streamErrorCode)
        commitLiveTurnIfNeeded(isIncomplete, streamErrorCode)
        if (isIncomplete) {
          options.onIncomplete?.(sawNewInterrupt)
          if (!result.aborted) {
            void syncSessionAfterRun({
              sawNewInterrupt,
              fallbackStatus: 'paused',
              replaceTurnsIfNonEmpty: false,
            })
          }
        } else {
          options.onCompleted?.(
            { providerId: finalProviderId, modelId: finalModelId },
            sawNewInterrupt,
          )
          void syncSessionAfterRun({
            sawNewInterrupt,
            fallbackStatus: sawNewInterrupt ? 'paused' : undefined,
          })
        }
      } catch (err) {
        if (stopRequestedRef.current || abortRef.current !== controller) {
          return
        }
        if (
          options.ignoreNotFoundActiveRun &&
          err instanceof ApiError &&
          err.status === 404
        ) {
          void syncSessionAfterRun({ replaceTurnsIfNonEmpty: true })
          return
        }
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
        void syncSessionAfterRun({
          sawNewInterrupt,
          fallbackStatus: 'paused',
          replaceTurnsIfNonEmpty: false,
        })
      } finally {
        if (abortRef.current === controller) {
          abortRef.current = null
          hasActiveRunRef.current = false
          if (!stopRequestedRef.current) {
            setStreaming(false)
            setRunStartedAt(null)
          }
        }
      }
    },
    [
      commitLiveTurnIfNeeded,
      handleStreamEvent,
      onSessionUpdated,
      session,
      sessionStatus,
      syncSessionAfterRun,
      updateLive,
    ],
  )

  useEffect(() => {
    // Detach any local SSE reader and clear transient UI state when switching sessions.
    // NEVER call api.sessions.stop() here — switching tabs/unmounting must not kill the backend run.
    abortRef.current?.abort()
    abortRef.current = null
    stopRequestedRef.current = false
    hasActiveRunRef.current = false
    setStreaming(false)
    setStopping(false)
    setRunStartedAt(null)
    setStalledAt([])
    updateLive(() => null)
    setError(null)
    setDraft('')
    setInterruptReply('')
    setTurns([])
    setTurnsLoadedForSessionId(null)
    setPendingInterrupt(null)

    const controller = new AbortController()
    setLoadingTurns(true)
    api.sessions
      .turns(session.id, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return
        setTurns(res.turns)
        setPendingInterrupt(res.has_pending_interrupt ? res.pending_interrupt : null)
        setStalledAt(res.stalled_at ?? [])
        if (res.session_status) {
          setSessionStatus(res.session_status)
        }
        setTurnsLoadedForSessionId(session.id)

        if (res.active_run && res.active_run.status === 'running') {
          hasActiveRunRef.current = true
          const activeRun = res.active_run
          const seededProvider = activeRun.provider_id ?? session.provider_id
          const seededModel = activeRun.model_id ?? session.model_id
          const activeStages = activeRun.stages ?? []
          updateLive(() => ({
            turnId: '',
            content: '',
            thinking: '',
            toolCalls: [],
            artifacts: [],
            verification: runningVerificationFromStages(activeStages),
            stages: activeStages,
            currentStage: activeRun.current_stage ?? null,
            providerId: seededProvider,
            modelId: seededModel,
            aborted: false,
          }))
          void runStream(
            (handlers, signal) => tailSessionRun(session.id, handlers, signal),
            {
              turnProvider: seededProvider,
              turnModel: seededModel,
              startedAt: activeRun.started_at,
              preserveInitialLive: true,
              ignoreNotFoundActiveRun: true,
            },
          )
        }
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
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session.id])

  const runSend = useCallback(
    async (text: string) => {
      const trimmed = text.trim()
      if (!trimmed || streaming || effectiveStatus === 'closed' || pendingInterrupt) return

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
              ...(session.mode === 'visualize'
                ? { artifact_id: visualArtifactTarget || null }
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
            if (providerId !== session.provider_id || modelId !== session.model_id) {
              onSessionUpdated?.({
                ...session,
                provider_id: providerId,
                model_id: modelId,
              })
            }
          },
        },
      )
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [
      effectiveStatus,
      streaming,
      session,
      pendingInterrupt,
      effectiveProviderId,
      effectiveModelId,
      initialResearchContext,
      onSessionUpdated,
      visualArtifactTarget,
    ],
  )

  const handleResumeCheckpoint = useCallback(async () => {
    if (streaming || effectiveStatus === 'closed' || pendingInterrupt || stalledAt.length === 0) {
      return
    }
    const prevStalled = stalledAt
    setError(null)
    setStalledAt([])
    await runStream(
      (handlers, signal) =>
        streamChat(
          {
            session_id: session.id,
            message: 'Resume from checkpoint',
            provider_id: effectiveProviderId,
            model_id: effectiveModelId,
            resume_checkpoint: true,
          },
          handlers,
          signal,
        ),
      {
        turnProvider: effectiveProviderId,
        turnModel: effectiveModelId,
        onPreStreamError: () => {
          setStalledAt(prevStalled)
        },
      },
    )
  }, [
    effectiveModelId,
    effectiveProviderId,
    effectiveStatus,
    pendingInterrupt,
    runStream,
    session.id,
    stalledAt,
    streaming,
  ])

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
        onCompleted: (_selection, sawNewInterrupt) => {
          if (options.isResearchApprove && !sawNewInterrupt) {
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

  useEffect(() => {
    if (
      session.mode !== 'research' ||
      !initialResearchContext ||
      effectiveStatus === 'closed' ||
      loadingTurns ||
      turnsLoadedForSessionId !== session.id ||
      turns.length > 0 ||
      pendingInterrupt ||
      streaming ||
      hasActiveRunRef.current ||
      stalledAt.length > 0 ||
      providers.length === 0 ||
      !effectiveProviderId ||
      !effectiveModelId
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
  }, [
    session.id,
    session.mode,
    effectiveStatus,
    initialResearchContext,
    loadingTurns,
    turnsLoadedForSessionId,
    turns.length,
    pendingInterrupt,
    streaming,
    stalledAt.length,
    providers.length,
    effectiveProviderId,
    effectiveModelId,
    runSend,
  ])

  const handleStop = async () => {
    if (stopping) return
    stopRequestedRef.current = true
    setStopping(true)
    setError(null)
    let stopStatus: string | undefined
    try {
      const stopRes = await api.sessions.stop(session.id)
      stopStatus = stopRes.session_status
    } catch (err) {
      setError({ message: getErrorMessage(err) })
    }
    abortRef.current?.abort()
    abortRef.current = null
    hasActiveRunRef.current = false

    let syncedFromBackend = false
    try {
      const refreshed = await api.sessions.turns(session.id)
      if (refreshed.session_status) {
        setSessionStatus(refreshed.session_status)
        stopStatus = refreshed.session_status
      } else if (stopStatus) {
        setSessionStatus(stopStatus)
      }
      setStalledAt(refreshed.stalled_at ?? [])
      setPendingInterrupt(refreshed.has_pending_interrupt ? refreshed.pending_interrupt : null)
      if (refreshed.turns.length > 0) {
        setTurns(refreshed.turns)
        updateLive(() => null)
        syncedFromBackend = true
      }
    } catch {
      if (stopStatus) setSessionStatus(stopStatus)
    }

    if (!syncedFromBackend) {
      commitLiveTurnIfNeeded(true)
    }
    const nextStatus = stopStatus ?? 'paused'
    setSessionStatus(nextStatus)
    setStreaming(false)
    setRunStartedAt(null)
    setStopping(false)
    stopRequestedRef.current = false
    onSessionUpdated?.({
      ...session,
      status: nextStatus,
      is_running: false,
      active_stage: null,
    })
    await onRefreshSessions?.()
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

  const latestUsage = latestTutorUsage(turns)

  const transcriptRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const el = transcriptRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [turns.length, live?.content, live?.thinking, live?.stages.length, pendingInterrupt, streaming])

  return (
    <section
      aria-label={`Session chat for ${session.id}`}
      className={
        fullHeight
          ? 'flex h-full min-h-0 min-w-0 max-w-full flex-col bg-chat-surface'
          : 'flex min-w-0 max-w-full flex-col overflow-hidden rounded-xl border border-line bg-chat-surface shadow-xs'
      }
    >
      <div className="flex min-w-0 shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-surface px-4 py-2.5">
        <div className="flex min-w-0 flex-1 items-start gap-2.5">
          {headerLeading}
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-semibold capitalize text-ink">
                {session.mode === 'visualize' ? 'Visual Lab' : `${session.mode} Chat`}
              </h3>
              {streaming ? (
                <span className="inline-flex items-center gap-1.5 rounded-full bg-primary-soft-hover px-2 py-0.5 text-[11px] font-medium text-primary-deep">
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-primary-solid" />
                  {live?.currentStage?.label ?? 'Running'}
                </span>
              ) : (
                <span
                  className={`rounded-full px-2 py-0.5 text-[11px] font-medium capitalize ${statusBadgeClass(
                    effectiveStatus,
                  )}`}
                >
                  {effectiveStatus === 'closed' ? 'Closed (read-only)' : effectiveStatus}
                </span>
              )}
              <SessionActiveTime
                session={{
                  ...session,
                  turn_count: Math.max(turns.length, session.turn_count ?? 0),
                }}
                effectiveStatus={effectiveStatus}
                testId="session-active-duration"
                className="rounded-full bg-surface-muted px-2 py-0.5 text-[11px] font-medium text-ink-muted"
              />
            </div>
            <div className="mt-0.5 flex flex-wrap items-center gap-1">
              <p className="font-mono text-[11px] text-ink-faint">{session.id}</p>
              {session.targets.length > 0 && (
                <span className="text-[11px] text-ink-ghost">·</span>
              )}
              {session.targets.map((t) => (
                <span
                  key={t}
                  className="max-w-full truncate rounded bg-surface-muted px-1.5 py-0.5 font-mono text-[10px] text-ink-muted"
                >
                  {t}
                </span>
              ))}
              {session.mode === 'visualize' && (
                <VisualArtifactSelect
                  ariaLabel="Visual Lab active artifact"
                  artifactId={visualArtifactTarget}
                  artifacts={visualArtifacts}
                  onChange={(artifactId) => {
                    visualTargetTouchedRef.current = true
                    setVisualArtifactTarget(artifactId)
                  }}
                  className="max-w-full rounded bg-info-soft px-1.5 py-0.5 text-[10px] text-info-text-deep ring-1 ring-info-line focus:border-info-focus focus:outline-none"
                />
              )}
            </div>
          </div>
        </div>
      </div>

      {/* Transcript */}
      <div
        ref={transcriptRef}
        className={
          fullHeight
            ? 'max-h-[440px] min-h-[240px] min-w-0 flex-1 space-y-3 overflow-x-hidden overflow-y-auto px-4 py-3 md:max-h-none md:min-h-0'
            : 'max-h-[480px] min-h-[220px] min-w-0 space-y-3 overflow-x-hidden overflow-y-auto p-4'
        }
        style={{
          backgroundImage: 'radial-gradient(var(--wb-dot-grid) 1px, transparent 1px)',
          backgroundSize: '18px 18px',
        }}
      >
        {loadingTurns ? (
          <p className="py-6 text-center text-xs text-ink-subtle">Loading conversation…</p>
        ) : turns.length === 0 && !live && !streaming ? (
          <p className="py-8 text-center text-xs text-ink-faint">
            No turns yet. Select a model below and send a message to start.
          </p>
        ) : (
          turns.map((turn) =>
            turn.role === 'user' ? (
              <div key={turn.id} className="flex justify-end">
                <div className="max-w-[82%] rounded-2xl rounded-tr-sm bg-primary-solid px-4 py-2.5 text-sm text-on-accent shadow-xs">
                  <p className="whitespace-pre-wrap">{turn.content}</p>
                </div>
              </div>
            ) : (
              <AssistantMessageBody
                key={turn.id}
                subjectId={session.subject_id}
                sessionId={session.id}
                turnId={turn.id}
                content={turn.content}
                thinking={turn.thinking}
                toolCalls={readToolCalls(turn.tool_calls)}
                artifacts={readArtifacts(turn.metadata)}
                verification={readVerification(turn.metadata)}
                stages={readStages(turn.metadata)}
                durationMs={readDurationMs(turn.metadata)}
                providerId={turn.provider_id}
                modelId={turn.model_id}
                aborted={Boolean(turn.metadata?.aborted)}
                stoppedAtStage={
                  typeof turn.metadata?.stopped_at_stage === 'string'
                    ? turn.metadata.stopped_at_stage
                    : null
                }
                errorCode={
                  typeof turn.metadata?.error_code === 'string'
                    ? turn.metadata.error_code
                    : null
                }
              />
            ),
          )
        )}

        {(streaming ||
          (live &&
            (live.content ||
              live.thinking ||
              live.toolCalls.length > 0 ||
              live.artifacts.length > 0 ||
              Boolean(live.verification) ||
              live.stages.length > 0))) && (
          <AssistantMessageBody
            subjectId={session.subject_id}
            content={live?.content ?? ''}
            thinking={live?.thinking || null}
            toolCalls={live?.toolCalls ?? []}
            artifacts={live?.artifacts ?? []}
            verification={live?.verification ?? null}
            stages={live?.stages ?? []}
            currentStage={live?.currentStage ?? null}
            startedAt={runStartedAt}
            active={streaming}
            providerId={live?.providerId ?? selectedProviderId}
            modelId={live?.modelId ?? selectedModelId}
            aborted={Boolean(live?.aborted)}
          />
        )}

        {!streaming &&
          !pendingInterrupt &&
          stalledAt.length > 0 &&
          effectiveStatus !== 'closed' && (
            <div
              data-testid="stalled-recovery-banner"
              className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-warning-line-strong bg-warning-soft p-3.5 text-xs text-warning-text-darkest"
            >
              <div className="flex items-start gap-2">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning-text" />
                <div>
                  <p className="font-semibold">
                    Run paused mid-way at {stalledAt.join(', ')}.
                  </p>
                  <p className="text-warning-text-deep">
                    Resume from the saved checkpoint without restarting completed steps.
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => void handleResumeCheckpoint()}
                className="shrink-0 rounded-lg bg-warning-strong px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-warning-hover"
              >
                Resume from Checkpoint
              </button>
            </div>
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
          ) : isAssessmentConfirmation(pendingInterrupt.payload) ? (
            <AssessmentConfirmCard
              payload={pendingInterrupt.payload}
              busy={streaming}
              onResume={(val) => void resumeWithValue(val)}
            />
          ) : (
            <form
              onSubmit={(e) => void handleResumeInterrupt(e)}
              className="space-y-2.5 rounded-xl border border-warning-line-strong bg-warning-soft p-4"
            >
              <div className="flex items-start gap-2 text-warning-text-darker">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning-text" />
                <div className="space-y-1 text-xs">
                  <p className="font-semibold">Action required to continue</p>
                  <p className="whitespace-pre-wrap text-warning-text-deep">{interruptPromptText}</p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  aria-label="Interrupt response"
                  value={interruptReply}
                  onChange={(e) => setInterruptReply(e.target.value)}
                  placeholder="Type response to resume…"
                  className="min-w-0 flex-1 rounded-lg border border-warning-line-strong bg-surface px-3 py-1.5 text-sm focus:border-warning focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={streaming || !interruptReply.trim()}
                  className="rounded-lg bg-warning-strong px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-warning-hover disabled:opacity-50"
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
                  className="inline-flex items-center gap-1 rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft"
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
        className="shrink-0 space-y-2 border-t border-line bg-surface p-3"
      >
        <textarea
          aria-label="Chat message"
          rows={2}
          disabled={effectiveStatus === 'closed' || streaming || Boolean(pendingInterrupt)}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              void runSend(draft)
            }
          }}
          placeholder={
            effectiveStatus === 'closed'
              ? 'This session is closed.'
              : pendingInterrupt
                ? 'Resolve the pending interrupt above before sending a new message.'
                : 'Ask a study question… (Enter to send, Shift+Enter for newline)'
          }
          className="w-full resize-none rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm focus:border-primary-focus focus:outline-none disabled:bg-surface-subtle"
        />

        <div className="flex flex-wrap items-center justify-between gap-2">
          <ModelPickerPopover
            providers={providers}
            providersVersion={providersVersion}
            selectedProviderId={effectiveProviderId}
            selectedModelId={effectiveModelId}
            disabled={effectiveStatus === 'closed' || streaming}
            onSelect={(providerId, modelId) => void handleModelSelect(providerId, modelId)}
            onOpenSettings={onOpenSettings ? () => onOpenSettings('providers') : undefined}
          />

          {streaming ? (
            <button
              type="button"
              disabled={stopping}
              onClick={() => void handleStop()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-danger px-3.5 py-1.5 text-xs font-medium text-on-accent hover:bg-danger-hover disabled:opacity-60"
            >
              <Square className="h-3.5 w-3.5 fill-current" />
              {stopping ? 'Stopping…' : 'Stop'}
            </button>
          ) : (
            <button
              type="submit"
              disabled={effectiveStatus === 'closed' || Boolean(pendingInterrupt) || !draft.trim()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-3.5 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
            >
              <Send className="h-3.5 w-3.5" />
              Send
            </button>
          )}
        </div>
      </form>

      {latestUsage && (
        <div
          data-testid="usage-footer"
          aria-label="Latest tutor reply usage"
          className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-t border-line bg-surface-subtle px-3 py-1.5 text-[11px] text-ink-muted"
        >
          <span>
            Input:{' '}
            <span className="font-medium tabular-nums text-ink-secondary">
              {formatUsageTokens(latestUsage.input_tokens, latestUsage.input_complete)}
            </span>
          </span>
          <span aria-hidden="true" className="text-ink-ghost">
            ·
          </span>
          <span>
            Output:{' '}
            <span className="font-medium tabular-nums text-ink-secondary">
              {formatUsageTokens(latestUsage.output_tokens, latestUsage.output_complete)}
            </span>
          </span>
          <span aria-hidden="true" className="text-ink-ghost">
            ·
          </span>
          <span>
            Cached:{' '}
            <span className="font-medium tabular-nums text-ink-secondary">
              {formatUsageCache(
                latestUsage.cache_read_percent,
                Boolean(latestUsage.input_complete) && Boolean(latestUsage.cached_input_complete),
              )}
            </span>
          </span>
        </div>
      )}
    </section>
  )
}
