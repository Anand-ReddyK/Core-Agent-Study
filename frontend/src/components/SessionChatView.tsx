import { Fragment, useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  AlertTriangle,
  Bug,
  MessageSquare,
  Send,
  Settings,
  Square,
  X,
} from 'lucide-react'
import { ApiError, api, getErrorMessage } from '../api/client'
import {
  RESEARCH_ACTIVATION_DECISIONS,
  RESUMABLE_RECOVERY_DETAILS,
  SEARCH_ERROR_CODES,
  type ArtifactItem,
  type ChatRunEnvelope,
  type ChatStreamEvent,
  type DiagnosticsSettings,
  type DiagnosticsSettingsUpdate,
  type LearnProviderFallback,
  type LearnProviderFallbackInterrupt,
  type PendingInterrupt,
  type ProviderOut,
  type ResearchBatchContext,
  type ResearchActivationConflict,
  type RunRecovery,
  type SessionTurnOut,
  type SessionTurnsResponse,
  type SideQuestionGroupOut,
  type StageEvent,
  type StudyTimelineEvent,
  type ToolCallSummary,
  type VerificationItem,
} from '../api/runtimeTypes'
import { resumeChat, streamChat, StreamSnapshotRequired, tailSessionRun, type SseStreamResult } from '../api/sse'
import { isProgressRevision, isProgressSnapshot, ownsResearchProgress, type ProgressSnapshot } from '../api/progress'
import { interactionRef, isInteraction, type Interaction, type InteractionAnswer } from '../api/interactions'
import type { SessionResponse, VisualArtifactResponse } from '../api/types'
import { statusBadgeClass } from '../lib/format'
import { SessionActiveTime } from './SessionActiveTime'
import {
  AssistantMessageBody,
  VERIFICATION_RUNNING_NOTE,
  formatValue,
  latestArtifactIdFromTurns,
  readArtifacts,
  readDurationMs,
  readRunEnvelope,
  readStages,
  readToolCalls,
  readVerification,
} from '../features/live_study/LiveTranscript'
import { UsageFooter, latestAssistantUsage } from './UsageFooter'
import { AssessmentConfirmCard, isAssessmentConfirmation } from './AssessmentConfirmCard'
import { upsertStageEvent } from './LiveProgressCard'
import { ModelPickerPopover } from './ModelPickerPopover'
import { ProgressList } from './ProgressList'
import { FeedbackBanner } from './ui/FeedbackBanner'
import { VisualArtifactSelect } from './VisualArtifactSelect'
import { useVisualArtifacts } from '../hooks/useVisualArtifacts'
import { QuoteableMessage } from '../features/side_questions/QuoteableMessage'
import { SideQuestionsSidebar } from '../features/side_questions/SideQuestionsSidebar'
import {
  buildSideQuestionGroups,
  deriveSideQuestionTitle,
  quoteForTurn,
  sideGroupIdForTurn,
  turnsForSideGroup,
  type SideQuestionGroup,
  type SideQuestionQuote,
} from '../features/side_questions/sideQuestions'
import { SessionInspector } from '../features/live_study/SessionInspector'
import { ContinuePrompt } from '../features/live_study/ContinuePrompt'
import { GrowingTextarea } from '../features/live_study/GrowingTextarea'
import { hasPendingContinuation } from '../features/live_study/chatMarkdown'
import { InteractionCard, interactionSecondaryButton, QuestionAnswerForm, type QuestionIssue } from '../features/live_study/InteractionCard'
import { AssessmentReceipt, readAssessmentReceipt } from '../features/study_history/AssessmentReceipt'

interface SessionChatViewProps {
  session: SessionResponse
  providersVersion?: number
  diagnostics?: DiagnosticsSettings
  onDiagnosticsUpdate?: (
    patch: DiagnosticsSettingsUpdate,
  ) => Promise<DiagnosticsSettings> | void
  initialResearchContext?: ResearchBatchContext | null
  visualLabArtifactId?: string | null
  fullHeight?: boolean
  autoStartLearn?: boolean
  readOnly?: boolean
  headerTitle?: string
  headerLeading?: ReactNode
  headerActions?: ReactNode
  onOpenSettings?: (tab?: 'providers' | 'search') => void
  onSessionUpdated?: (session: SessionResponse) => void
  onRefreshSessions?: () => Promise<void> | void
  onResearchSaved?: () => Promise<void> | void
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
  runEnvelope?: ChatRunEnvelope | null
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
  'PROVIDER_PERMISSION_DENIED',
  'MODEL_UNAVAILABLE',
  'PROVIDER_REQUEST_REJECTED',
  'PROVIDER_FALLBACK_UNAVAILABLE',
])

const SEARCH_ERROR_CODE_SET = new Set<string>(SEARCH_ERROR_CODES)

function isLearnProviderFallback(payload: unknown): payload is LearnProviderFallbackInterrupt {
  if (!payload || typeof payload !== 'object') return false
  const pause = payload as Partial<LearnProviderFallbackInterrupt>
  return (
    pause.type === 'provider_fallback' &&
    pause.code === 'PROVIDER_FALLBACK_UNAVAILABLE' &&
    typeof pause.message === 'string' &&
    Array.isArray(pause.actions)
  )
}

function isRetiredResearchReview(payload: unknown): boolean {
  return Boolean(
    payload &&
      typeof payload === 'object' &&
      (payload as { kind?: unknown }).kind === 'research_pack_review',
  )
}

function isResearchActivationConflict(payload: unknown): payload is ResearchActivationConflict {
  return Boolean(payload && typeof payload === 'object' &&
    (payload as Partial<ResearchActivationConflict>).kind === 'research_activation_conflict')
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
  const detail = verification.note || verification.error_code || undefined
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

export function SessionChatView({
  session,
  providersVersion = 0,
  diagnostics,
  onDiagnosticsUpdate,
  initialResearchContext = null,
  visualLabArtifactId = null,
  fullHeight = false,
  autoStartLearn = false,
  readOnly = false,
  headerTitle,
  headerLeading,
  headerActions,
  onOpenSettings,
  onSessionUpdated,
  onRefreshSessions,
  onResearchSaved,
}: SessionChatViewProps) {
  const [inspectorOpen, setInspectorOpen] = useState(false)
  const [providers, setProviders] = useState<ProviderOut[]>([])
  const [turns, setTurns] = useState<SessionTurnOut[]>([])
  const [researchProgress, setResearchProgress] = useState<ProgressSnapshot[]>([])
  const [interviewProgress, setInterviewProgress] = useState<ProgressSnapshot | null>(null)
  const researchProgressRef = useRef(researchProgress)
  const [loadingTurns, setLoadingTurns] = useState(false)
  const [turnsLoadedForSessionId, setTurnsLoadedForSessionId] = useState<string | null>(null)
  const [interrupt, setPendingInterrupt] = useState<PendingInterrupt | null>(null)
  const decision = isInteraction(interrupt?.interaction) ? interrupt.interaction : null
  const pendingInterrupt = interrupt
  const [interactions, setInteractions] = useState<Interaction[]>([])
  const [answering, setAnswering] = useState(false)
  const [questionIssue, setQuestionIssue] = useState<QuestionIssue | null>(null)
  const [answerFocus, setAnswerFocus] = useState(0)
  const composerFormRef = useRef<HTMLFormElement>(null)
  const detourDescriptionId = useId()
  const questionDescriptionId = useId()
  const restoreChatFocus = useRef(false)
  const fallbackPause = session.mode === 'learn' && isLearnProviderFallback(pendingInterrupt?.payload)
    ? pendingInterrupt.payload
    : null
  const [interruptReply, setInterruptReply] = useState('')
  const [draft, setDraft] = useState('')
  const [mainPendingQuote, setMainPendingQuote] = useState<SideQuestionQuote | null>(null)
  const [streaming, setStreaming] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [runStartedAt, setRunStartedAt] = useState<string | null>(null)
  const [stalledAt, setStalledAt] = useState<string[]>([])
  const [runRecovery, setRunRecovery] = useState<RunRecovery | null>(null)
  const [sessionStatus, setSessionStatus] = useState<string>(session.status)
  const [live, setLive] = useState<LiveAssistantState | null>(null)
  const [error, setError] = useState<ChatErrorState | null>(null)
  const [selectedProviderId, setSelectedProviderId] = useState<string | null>(
    session.provider_id,
  )
  const [selectedModelId, setSelectedModelId] = useState<string | null>(session.model_id)
  const [serverSideGroups, setServerSideGroups] = useState<SideQuestionGroupOut[]>([])
  const [locallyFrozenGroupIds, setLocallyFrozenGroupIds] = useState<Set<string>>(new Set())
  const [sidePanelOpen, setSidePanelOpen] = useState(false)
  const [activeSideGroupId, setActiveSideGroupId] = useState<string | null>(null)
  const [sideDraft, setSideDraft] = useState('')
  const [sidePendingQuote, setSidePendingQuote] = useState<SideQuestionQuote | null>(null)
  const [sideStreamGroupId, setSideStreamGroupId] = useState<string | null>(null)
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
  const autoOpenerTriggeredRef = useRef<string | null>(null)
  const visualTargetTouchedRef = useRef(false)
  const activeSideMetaRef = useRef<{ group_id: string; quote?: SideQuestionQuote | null } | null>(null)
  const activeSideGroupIdRef = useRef<string | null>(null)
  const sideGroupsRef = useRef<SideQuestionGroup[]>([])

  const effectiveStatus = sessionStatus ?? session.status
  const effectiveReadOnly = readOnly || effectiveStatus === 'closed'
  const belongsToSession = useCallback((item: Interaction) =>
    (!item.session_id || item.session_id === session.id) &&
    (!item.subject_id || item.subject_id === session.subject_id) &&
    (item.kind !== 'question' || (
      item.session_id === session.id && item.subject_id === session.subject_id && Boolean(item.run_id)
    )),
  [session.id, session.subject_id])
  const sessionInteractions = interactions.filter(belongsToSession)
  const pendingQuestion = effectiveReadOnly ? undefined : sessionInteractions.find(
    (item) => item.kind === 'question' && item.status === 'pending',
  )
  const canSendDetour = session.mode === 'learn' && !pendingQuestion?.assessment_subtopic_id
  const [savedAssessments, setSavedAssessments] = useState<StudyTimelineEvent[]>([])
  const displayedAssessmentIds = new Set(
    [...turns.flatMap((turn) => readToolCalls(turn.tool_calls)), ...(live?.toolCalls ?? [])]
      .map((tool) => readAssessmentReceipt(tool)?.id),
  )
  useEffect(() => {
    if (answering || streaming || !restoreChatFocus.current) return
    restoreChatFocus.current = false
    if (!pendingQuestion && !pendingInterrupt) composerFormRef.current?.querySelector('textarea')?.focus()
  }, [answering, streaming, pendingQuestion, pendingInterrupt])

  const restoreStudyState = useCallback((response: SessionTurnsResponse) => {
    setSavedAssessments(response.assessment_receipts ?? [])
    if (Array.isArray(response.interactions)) {
      setInteractions(response.interactions.filter(isInteraction).filter(belongsToSession))
    }
  }, [belongsToSession])
  const debugMode = diagnostics?.debug_mode ?? false
  const updateResearchProgress = useCallback((snapshots: ProgressSnapshot[]) => {
    researchProgressRef.current = snapshots
    setResearchProgress(snapshots)
  }, [])

  const { id: sessionId, mode: sessionMode, subject_id: subjectId } = session
  const isSessionProgress = useCallback(
    (snapshot: ProgressSnapshot) => ownsResearchProgress(snapshot, { id: sessionId, mode: sessionMode, subject_id: subjectId }),
    [sessionId, sessionMode, subjectId],
  )
  const [latestProgress, ...earlierProgress] = researchProgress.filter(isSessionProgress)
  const restoreResearchProgress = useCallback((response: SessionTurnsResponse) => {
    const snapshots = [response.progress, ...(Array.isArray(response.progress_history) ? response.progress_history : [])]
      .filter(isProgressSnapshot)
      .filter(isSessionProgress)
    if (snapshots.length === 0) return
    const byRun = new Map(snapshots.map((snapshot) => [snapshot.owner.run_id, snapshot]))
    const newer: ProgressSnapshot[] = []
    const older: ProgressSnapshot[] = []
    let reachedListedRun = false
    for (const snapshot of researchProgressRef.current) {
      const saved = byRun.get(snapshot.owner.run_id)
      // A delayed read can predate the Run already showing live.
      if (!saved) {
        (reachedListedRun ? older : newer).push(snapshot)
        continue
      }
      reachedListedRun = true
      if (saved.revision <= snapshot.revision) byRun.set(snapshot.owner.run_id, snapshot)
    }
    updateResearchProgress([...newer, ...byRun.values(), ...older])
  }, [isSessionProgress, updateResearchProgress])

  const acceptResearchProgress = useCallback((snapshot: unknown, runId?: string) => {
    if (sessionMode !== 'research') return
    if (!isProgressSnapshot(snapshot)) throw new StreamSnapshotRequired()
    if (!isSessionProgress(snapshot) || (runId !== undefined && runId !== snapshot.owner.run_id)) return
    const previous = researchProgressRef.current
    const index = previous.findIndex(({ owner }) => owner.run_id === snapshot.owner.run_id)
    const revision = previous[index]?.revision ?? 0
    if (index > 0 || snapshot.revision <= revision) return
    if (snapshot.revision > revision + 1) throw new StreamSnapshotRequired()
    updateResearchProgress([snapshot, ...(index === 0 ? previous.slice(1) : previous)])
    if (snapshot.tasks.some((task) => task.id === 'activate' && task.status === 'completed') &&
        !previous[index]?.tasks.some((task) => task.id === 'activate' && task.status === 'completed')) {
      void onResearchSaved?.()
    }
  }, [isSessionProgress, onResearchSaved, sessionMode, updateResearchProgress])

  const sideGroups = useMemo(
    () => buildSideQuestionGroups(turns, serverSideGroups, locallyFrozenGroupIds),
    [turns, serverSideGroups, locallyFrozenGroupIds],
  )
  sideGroupsRef.current = sideGroups
  activeSideGroupIdRef.current = activeSideGroupId
  const activeSideGroup = activeSideGroupId
    ? sideGroups.find((group) => group.id === activeSideGroupId) ?? null
    : null
  const activeSideTurns = turnsForSideGroup(turns, activeSideGroupId)
  const sidebarGroup: SideQuestionGroup | null =
    activeSideGroup ??
    (activeSideGroupId && sidePanelOpen
      ? {
          id: activeSideGroupId,
          title: sideDraft.trim()
            ? deriveSideQuestionTitle(sideDraft, sidePendingQuote?.text)
            : 'New side question',
          status: 'open',
          frozen: false,
          quote: sidePendingQuote
            ? { text: sidePendingQuote.text, turn_id: sidePendingQuote.turn_id ?? null }
            : null,
          firstPosition: Number.POSITIVE_INFINITY,
          turnIds: [],
        }
      : null)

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
    if (!debugMode) setInspectorOpen(false)
  }, [debugMode])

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

  const appendTempUserTurn = useCallback(
    (
      content: string,
      metadata: Record<string, unknown>,
      suffix: string,
    ): string => {
      const tempId = `user-${Date.now()}-${suffix}`
      setTurns((prev) => [
        ...prev,
        {
          id: tempId,
          session_id: session.id,
          role: 'user',
          content,
          thinking: null,
          tool_calls: [],
          provider_id: effectiveProviderId,
          model_id: effectiveModelId,
          metadata,
          position: prev.reduce((max, t) => Math.max(max, t.position), -1) + 1,
          created_at: new Date().toISOString(),
        },
      ])
      return tempId
    },
    [effectiveModelId, effectiveProviderId, session.id],
  )

  const handleModelSelect = async (providerId: string, modelId: string) => {
    if (fallbackPause || pendingQuestion) return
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
      if (event.type === 'model:replace') {
        updateLive((prev) =>
          prev?.turnId === event.data.turn_id
            ? { ...prev, content: event.data.content, thinking: event.data.thinking }
            : prev,
        )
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
          interaction: event.data.interaction,
        })
        return
      }
      if (event.type === 'interaction') {
        const next = event.data
        if (!isInteraction(next) || !belongsToSession(next)) return
        setInteractions((previous) => {
          const current = previous.find((item) => item.id === next.id)
          if (current && (current.revision > next.revision ||
            (current.revision === next.revision && current.status !== 'pending'))) return previous
          return [...previous.filter((item) => item.id !== next.id), next]
        })
        if (next.kind === 'review' && 'turn_id' in next && typeof next.turn_id === 'string') {
          setTurns((previous) => previous.map((turn) => turn.id !== next.turn_id ? turn : {
            ...turn,
            metadata: {
              ...turn.metadata,
              interactions: [
                ...(Array.isArray(turn.metadata?.interactions) ? turn.metadata.interactions : [])
                  .filter((item) => !isInteraction(item) || item.id !== next.id),
                next,
              ],
            },
          }))
        }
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
        if (event.data.run_envelope && !mergedMetadata?.run_envelope) {
          mergedMetadata = { ...mergedMetadata, run_envelope: event.data.run_envelope }
        }
        if (liveStages.length > 0 && !Array.isArray(mergedMetadata?.stages)) {
          mergedMetadata = { ...mergedMetadata, stages: liveStages }
        }
        if (liveVerification && !mergedMetadata?.verification) {
          mergedMetadata = { ...mergedMetadata, verification: liveVerification }
        }
        const currentSideMeta = activeSideMetaRef.current
        if (currentSideMeta) {
          if (!mergedMetadata?.side_question_group_id) {
            mergedMetadata = {
              ...mergedMetadata,
              side_question_group_id: currentSideMeta.group_id,
            }
          }
          if (currentSideMeta.quote && !mergedMetadata?.quote) {
            mergedMetadata = { ...mergedMetadata, quote: currentSideMeta.quote }
          }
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
        if (event.data.run_envelope) {
          const doneEnvelope = event.data.run_envelope
          const rawTurnId = event.data.turn_id
          const targetTurnId =
            typeof rawTurnId === 'string' && rawTurnId.trim()
              ? rawTurnId.trim()
              : undefined
          if (targetTurnId) {
            setTurns((prev) => {
              const targetIndex = prev.findIndex((turn) => turn.id === targetTurnId)
              if (targetIndex < 0) return prev
              if (prev[targetIndex].metadata?.run_envelope) return prev
              return prev.map((turn, turnIndex) =>
                turnIndex === targetIndex
                  ? { ...turn, metadata: { ...turn.metadata, run_envelope: doneEnvelope } }
                  : turn,
              )
            })
            updateLive((prev) => {
              if (!prev) return prev
              if (prev.turnId && prev.turnId !== targetTurnId) return prev
              return {
                ...prev,
                turnId: prev.turnId || targetTurnId,
                runEnvelope: doneEnvelope,
              }
            })
          } else if (liveRef.current) {
            updateLive((prev) =>
              prev ? { ...prev, runEnvelope: doneEnvelope } : prev,
            )
          } else if (
            !event.data.aborted &&
            doneEnvelope.status !== 'failed' &&
            doneEnvelope.status !== 'cancelled'
          ) {
            // Legacy servers omit turn_id on done: keep attaching to the latest
            // persisted assistant turn that does not already carry an envelope.
            setTurns((prev) => {
              const index = [...prev]
                .reverse()
                .findIndex((turn) => turn.role === 'assistant')
              if (index < 0) return prev
              const targetIndex = prev.length - 1 - index
              if (prev[targetIndex].metadata?.run_envelope) return prev
              return prev.map((turn, turnIndex) =>
                turnIndex === targetIndex
                  ? { ...turn, metadata: { ...turn.metadata, run_envelope: doneEnvelope } }
                  : turn,
              )
            })
          }
        }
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
    [belongsToSession, session.mode, session.subject_id, updateLive],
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
        !curr.verification &&
        !curr.runEnvelope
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
            ...(activeSideMetaRef.current
              ? {
                  side_question_group_id: activeSideMetaRef.current.group_id,
                  ...(activeSideMetaRef.current.quote
                    ? { quote: activeSideMetaRef.current.quote }
                    : {}),
                }
              : {}),
            ...(aborted ? { aborted: true } : {}),
            ...(errorCode ? { error_code: errorCode } : {}),
            ...(curr.runEnvelope ? { run_envelope: curr.runEnvelope } : {}),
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
      options: {
        sawNewInterrupt?: boolean
        fallbackStatus?: string
        replaceTurnsIfNonEmpty?: boolean
        signal: AbortSignal
        authoritative?: boolean
      },
    ) => {
      let running = false
      let snapshot: SessionTurnsResponse | null = null
      try {
        const refreshed = await api.sessions.turns(session.id, options.signal)
        if (options.signal.aborted || stopRequestedRef.current) return null
        snapshot = refreshed
        restoreResearchProgress(refreshed)
        restoreStudyState(refreshed)
        running = options.authoritative
          ? Boolean(refreshed.active_run)
          : refreshed.active_run?.status === 'running'
        if (refreshed.session_status) {
          setSessionStatus(refreshed.session_status)
        } else if (options.fallbackStatus) {
          setSessionStatus(options.fallbackStatus)
        }
        if (Array.isArray(refreshed.side_question_groups)) {
          setServerSideGroups(refreshed.side_question_groups)
        }
        setStalledAt(refreshed.stalled_at ?? [])
        setRunRecovery(refreshed.run_recovery ?? null)
        if (options.authoritative || (options.replaceTurnsIfNonEmpty !== false && refreshed.turns.length > 0)) {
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
          is_running: running,
          active_stage: refreshed.active_run?.current_stage?.stage ?? null,
        })
      } catch (err) {
        if (options.signal.aborted || stopRequestedRef.current) return null
        if (options.authoritative) throw err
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
      if (!options.authoritative || !running) await onRefreshSessions?.()
      return snapshot
    },
    [onRefreshSessions, onSessionUpdated, restoreStudyState, restoreResearchProgress, session],
  )

  const reconcileQuestion = useCallback(async (
    question: Interaction,
    signal: AbortSignal,
    snapshot?: SessionTurnsResponse | null,
  ) => {
    let refreshed: SessionTurnsResponse | null | undefined = snapshot
    if (refreshed === undefined) {
      try {
        refreshed = await syncSessionAfterRun({ signal, authoritative: true })
      } catch {
        // Keep the displayed question locked until we can read its status.
      }
    }
    if (signal.aborted || stopRequestedRef.current) return
    if (!Array.isArray(refreshed?.interactions) || refreshed.active_run) {
      setQuestionIssue({ message: 'Could not confirm the answer. Refresh the question before trying again.', refresh: true })
      return
    }
    const current = refreshed.interactions.find(({ id }) => id === question.id)
    if (current?.status === 'pending') {
      setError(null)
      setQuestionIssue({
        message: current.revision === question.revision
          ? 'Your answer was not recorded. You can try again.'
          : 'The question changed. Review the updated question before answering.',
      })
    }
  }, [syncSessionAfterRun])

  const runStream = useCallback(
    async (
      start: (
        handlers: { onEvent: (ev: ChatStreamEvent) => void },
        signal: AbortSignal,
      ) => Promise<SseStreamResult>,
      options: {
        turnProvider: string | null
        turnModel: string | null
        startedAt?: string
        preserveInitialLive?: boolean
        ignoreNotFoundActiveRun?: boolean
        sideMeta?: { group_id: string; quote?: SideQuestionQuote | null } | null
        submittedMessage?: string
        submittedInterrupt?: PendingInterrupt
        submittedQuestion?: Interaction
        onPreStreamError?: () => void
        onIncomplete?: (sawNewInterrupt: boolean) => void
        onCompleted?: (
          selection: { providerId: string | null; modelId: string | null },
          sawNewInterrupt: boolean,
        ) => void
      },
    ) => {
      const controller = new AbortController()
      abortRef.current?.abort()
      abortRef.current = controller
      stopRequestedRef.current = false
      hasActiveRunRef.current = true
      activeSideMetaRef.current = options.sideMeta ?? null
      setSideStreamGroupId(options.sideMeta?.group_id ?? null)
      setStreaming(true)
      if (options.submittedQuestion) setAnswering(true)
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
      let sawDone = false
      let sawAbortedDone = false
      let streamErrorCode: string | undefined
      let recoverableFallbackNotice = false
      let sawNewInterrupt = false
      let sawFallbackInterrupt = false
      let settledFallbackResume = false
      const resumingFallback = session.mode === 'learn' && isLearnProviderFallback(options.submittedInterrupt?.payload)
      let finalProviderId = options.turnProvider
      let finalModelId = options.turnModel

      try {
        const result = await start(
          {
            onEvent: (ev) => {
              if (controller.signal.aborted || stopRequestedRef.current || abortRef.current !== controller) {
                return
              }
              sawAnyEvent = true
              if (ev.type === 'progress') {
                const snapshot = ev.data
                if (session.mode === 'interview' && isProgressSnapshot(snapshot) &&
                    snapshot.owner.kind === 'interview' && snapshot.owner.session_id === session.id &&
                    snapshot.owner.subject_id === session.subject_id) {
                  setInterviewProgress((prev) => prev?.owner.run_id === snapshot.owner.run_id &&
                    prev.revision >= snapshot.revision ? prev : snapshot)
                } else {
                  acceptResearchProgress(snapshot, ev.runId)
                }
                return
              }
              if (ev.type === 'error') {
                streamErrorCode = ev.data.code
                recoverableFallbackNotice = ev.data.code === 'PROVIDER_FALLBACK_UNAVAILABLE' &&
                  ev.data.recoverable === true
              }
              if (ev.type === 'interrupt') {
                sawNewInterrupt = true
                sawFallbackInterrupt = session.mode === 'learn' && isLearnProviderFallback(ev.data.payload)
              }
              if (ev.type === 'done') {
                sawDone = true
                if (ev.data.aborted) sawAbortedDone = true
                settledFallbackResume = resumingFallback && !ev.data.interrupted
                // The legacy error frame is guidance once the server confirms the pause.
                if (
                  recoverableFallbackNotice &&
                  sawFallbackInterrupt &&
                  ev.data.interrupted &&
                  !ev.data.aborted &&
                  ev.data.run_envelope?.status === 'waiting'
                ) {
                  streamErrorCode = undefined
                  setError(null)
                }
              }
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
        if (result.snapshotRequired) {
          updateLive(() => null)
          setError(null)
          setStreaming(true)
          const restoreUnconfirmedSubmission = () => {
            options.onPreStreamError?.()
            options.onIncomplete?.(false)
            setError({ message: 'Could not confirm your submission. Check the transcript before trying again.' })
          }
          const checkSubmission = result.submissionUnconfirmed && !sawAnyEvent &&
            (options.submittedMessage !== undefined || options.submittedInterrupt !== undefined)
          let sawActiveRun = false
          while (!stopRequestedRef.current && !controller.signal.aborted) {
            let snapshot: SessionTurnsResponse | null = null
            try {
              snapshot = await syncSessionAfterRun({ signal: controller.signal, authoritative: true })
            } catch (err) {
              if (options.submittedQuestion) {
                await reconcileQuestion(options.submittedQuestion, controller.signal, null)
                break
              }
              if (!(err instanceof TypeError)) throw err
              if (checkSubmission && !sawActiveRun) {
                restoreUnconfirmedSubmission()
                break
              }
            }
            if (controller.signal.aborted || stopRequestedRef.current) break
            if (snapshot && !snapshot.active_run) {
              if (options.submittedQuestion) {
                await reconcileQuestion(options.submittedQuestion, controller.signal, snapshot)
              }
              if (checkSubmission) {
                const previousTurnIds = new Set(turns.map((turn) => turn.id))
                const missingMessage = options.submittedMessage !== undefined && !snapshot.turns.some(
                  (turn) => turn.role === 'user' &&
                    turn.content === options.submittedMessage &&
                    sideGroupIdForTurn(turn) === (options.sideMeta?.group_id ?? null) &&
                    !previousTurnIds.has(turn.id),
                )
                const unansweredInterrupt = options.submittedInterrupt &&
                  snapshot.pending_interrupt?.interrupt_id === options.submittedInterrupt.interrupt_id &&
                  snapshot.pending_interrupt.thread_id === options.submittedInterrupt.thread_id
                if (missingMessage || unansweredInterrupt) restoreUnconfirmedSubmission()
              }
              break
            }
            if (snapshot?.active_run) sawActiveRun = true
            await new Promise((resolve) => window.setTimeout(resolve, 1000))
          }
          return
        }
        const isIncomplete = result.aborted || sawAbortedDone || Boolean(streamErrorCode) ||
          Boolean(options.submittedQuestion && !sawDone)
        commitLiveTurnIfNeeded(isIncomplete, streamErrorCode)
        if (options.submittedQuestion && isIncomplete && !result.aborted) {
          await reconcileQuestion(options.submittedQuestion, controller.signal)
          return
        }
        if (isIncomplete) {
          if (!settledFallbackResume) options.onIncomplete?.(sawNewInterrupt)
          if (!result.aborted) {
            await syncSessionAfterRun({
              signal: controller.signal,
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
          await syncSessionAfterRun({
            signal: controller.signal,
            sawNewInterrupt,
            fallbackStatus: sawNewInterrupt ? 'paused' : undefined,
          })
        }
      } catch (err) {
        if (stopRequestedRef.current || abortRef.current !== controller) {
          return
        }
        if (options.submittedQuestion) {
          if (err instanceof ApiError && err.status === 422) {
            setQuestionIssue({ message: err.detail, invalid: err.field === 'value.kind' ? 'format' : 'answer' })
          } else {
            await reconcileQuestion(options.submittedQuestion, controller.signal)
          }
          return
        }
        if (options.submittedInterrupt && err instanceof ApiError &&
          (err.code === 'STALE_PROGRESS' || err.code === 'STALE_INTERACTION')) {
          const refreshed = await syncSessionAfterRun({ signal: controller.signal })
          if (!controller.signal.aborted) {
            if (err.code === 'STALE_INTERACTION') {
              setError({ message: refreshed?.has_pending_interrupt
                ? 'The decision changed. Review it again before submitting.'
                : 'This decision is no longer pending. Reload the conversation if needed.' })
              return
            }
            let message = 'Research progress changed. Reload the conversation to see the current review.'
            if (refreshed) {
              message = refreshed.has_pending_interrupt
                ? 'Research progress changed. Review the updated draft before submitting again.'
                : 'Research progress changed. This review is no longer pending.'
            }
            if (isResearchActivationConflict(options.submittedInterrupt.payload)) {
              message = 'Research progress changed. Check the current decision before submitting again.'
            }
            setError({ message })
          }
          return
        }
        if (
          options.ignoreNotFoundActiveRun &&
          err instanceof ApiError &&
          err.status === 404
        ) {
          await syncSessionAfterRun({ signal: controller.signal })
          return
        }
        if (!sawAnyEvent) {
          options.onPreStreamError?.()
        } else {
          commitLiveTurnIfNeeded(true, streamErrorCode)
        }
        if (!settledFallbackResume) options.onIncomplete?.(sawNewInterrupt)
        if (err instanceof ApiError) {
          setError({ code: err.code, message: err.detail })
        } else {
          setError({ message: getErrorMessage(err) })
        }
        await syncSessionAfterRun({
          signal: controller.signal,
          sawNewInterrupt,
          fallbackStatus: 'paused',
          replaceTurnsIfNonEmpty: false,
        })
      } finally {
        if (abortRef.current === controller) {
          abortRef.current = null
          hasActiveRunRef.current = false
          activeSideMetaRef.current = null
          setSideStreamGroupId(null)
          if (!stopRequestedRef.current) {
            setStreaming(false)
            setRunStartedAt(null)
            if (options.submittedQuestion) {
              setAnswering(false)
              setAnswerFocus((previous) => previous + 1)
            }
          }
        }
      }
    },
    [
      acceptResearchProgress,
      commitLiveTurnIfNeeded,
      handleStreamEvent,
      onSessionUpdated,
      reconcileQuestion,
      session,
      sessionStatus,
      syncSessionAfterRun,
      turns,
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
    setRunRecovery(null)
    updateLive(() => null)
    setError(null)
    setDraft('')
    setMainPendingQuote(null)
    setInterruptReply('')
    setTurns([])
    setSavedAssessments([])
    updateResearchProgress([])
    setTurnsLoadedForSessionId(null)
    setPendingInterrupt(null)
    setInteractions([])
    setAnswering(false)
    setQuestionIssue(null)
    restoreChatFocus.current = false
    setServerSideGroups([])
    setLocallyFrozenGroupIds(new Set())
    setSidePanelOpen(false)
    setActiveSideGroupId(null)
    setSideDraft('')
    setSidePendingQuote(null)
    setSideStreamGroupId(null)
    activeSideMetaRef.current = null
    setInspectorOpen(false)

    const controller = new AbortController()
    setLoadingTurns(true)
    api.sessions
      .turns(session.id, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return
        setTurns(res.turns)
        restoreResearchProgress(res)
        restoreStudyState(res)
        if (Array.isArray(res.side_question_groups)) {
          setServerSideGroups(res.side_question_groups)
        }
        setPendingInterrupt(res.has_pending_interrupt ? res.pending_interrupt : null)
        setStalledAt(res.stalled_at ?? [])
        setRunRecovery(res.run_recovery ?? null)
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
          const sortedTurns = [...res.turns].sort((a, b) => a.position - b.position)
          const latestTurn = sortedTurns[sortedTurns.length - 1]
          const activeSideGroupId =
            latestTurn?.role === 'user' ? sideGroupIdForTurn(latestTurn) : null
          let activeSideMeta: { group_id: string; quote?: SideQuestionQuote | null } | null = null
          if (activeSideGroupId && latestTurn) {
            activeSideMeta = {
              group_id: activeSideGroupId,
              quote: quoteForTurn(latestTurn),
            }
            setActiveSideGroupId(activeSideGroupId)
            setSidePanelOpen(true)
          }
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
            (handlers, signal) => tailSessionRun(session.id, handlers, signal, activeRun.stream_cursor),
            {
              turnProvider: seededProvider,
              turnModel: seededModel,
              startedAt: activeRun.started_at,
              preserveInitialLive: true,
              ignoreNotFoundActiveRun: true,
              sideMeta: activeSideMeta,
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
    async (text: string, options: { preserveDraft?: boolean } = {}) => {
      const trimmed = text.trim()
      if (!trimmed || streaming || answering || effectiveReadOnly || pendingInterrupt ||
        (pendingQuestion && (!canSendDetour || hasActiveRunRef.current))) return

      const quote = options.preserveDraft ? null : mainPendingQuote
      const quotePayload = quote
        ? { text: quote.text, turn_id: quote.turn_id ?? null }
        : null
      setError(null)
      if (session.mode === 'interview') setInterviewProgress(null)
      if (!options.preserveDraft) {
        setDraft('')
        if (quote) setMainPendingQuote(null)
      }

      const tempId = appendTempUserTurn(
        trimmed,
        quotePayload ? { quote: quotePayload } : {},
        'main',
      )

      await runStream(
        (handlers, signal) =>
          streamChat(
            {
              session_id: session.id,
              message: trimmed,
              provider_id: effectiveProviderId,
              model_id: effectiveModelId,
              ...(quotePayload ? { quote: quotePayload } : {}),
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
          submittedMessage: trimmed,
          onPreStreamError: () => {
            setTurns((prev) => prev.filter((t) => t.id !== tempId))
            if (!options.preserveDraft) {
              setDraft(trimmed)
              if (quote) setMainPendingQuote(quote)
            }
          },
          onCompleted: ({ providerId, modelId }) => {
            if (pendingQuestion) return
            if (providerId !== session.provider_id || modelId !== session.model_id) {
              onSessionUpdated?.({
                ...session,
                provider_id: providerId,
                model_id: modelId,
              })
            }
            const currentGroups = sideGroupsRef.current
            const currentIds = new Set(currentGroups.map((group) => group.id))
            if (currentGroups.length > 0) {
              setLocallyFrozenGroupIds((prev) => {
                const next = new Set(prev)
                for (const group of currentGroups) {
                  if (group.status !== 'frozen') next.add(group.id)
                }
                return next
              })
            }
            setSideDraft('')
            setSidePendingQuote(null)
            const activeId = activeSideGroupIdRef.current
            if (activeId && !currentIds.has(activeId)) {
              setSidePanelOpen(false)
              setActiveSideGroupId(null)
            }
          },
        },
      )
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [
      effectiveReadOnly,
      answering,
      streaming,
      session,
      pendingInterrupt,
      pendingQuestion,
      canSendDetour,
      mainPendingQuote,
      appendTempUserTurn,
      runStream,
      effectiveProviderId,
      effectiveModelId,
      initialResearchContext,
      onSessionUpdated,
      visualArtifactTarget,
    ],
  )

  const canResumeCheckpoint = stalledAt.length > 0 && (
    !runRecovery || (runRecovery.status === 'paused' && RESUMABLE_RECOVERY_DETAILS.has(runRecovery.detail))
  )

  const submitQuestion = async (value: InteractionAnswer) => {
    if (!pendingQuestion || pendingInterrupt || streaming || answering || hasActiveRunRef.current ||
      effectiveReadOnly || questionIssue?.refresh) return
    setError(null)
    setQuestionIssue(null)
    restoreChatFocus.current = true
    await runStream(
      (handlers, signal) => resumeChat({
        session_id: session.id,
        interaction: interactionRef(pendingQuestion),
        value,
      }, handlers, signal),
      {
        turnProvider: session.provider_id,
        turnModel: session.model_id,
        submittedQuestion: pendingQuestion,
      },
    )
  }

  const refreshQuestion = async () => {
    if (!pendingQuestion || pendingInterrupt || streaming || answering || hasActiveRunRef.current || effectiveReadOnly) return
    const controller = new AbortController()
    abortRef.current?.abort()
    abortRef.current = controller
    setAnswering(true)
    setQuestionIssue(null)
    restoreChatFocus.current = true
    try {
      await reconcileQuestion(pendingQuestion, controller.signal)
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null
        setAnswering(false)
        setAnswerFocus((previous) => previous + 1)
      }
    }
  }

  const handleResumeCheckpoint = useCallback(async () => {
    if (streaming || effectiveReadOnly || pendingInterrupt || pendingQuestion || !canResumeCheckpoint) {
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
    canResumeCheckpoint,
    effectiveModelId,
    effectiveProviderId,
    effectiveReadOnly,
    pendingInterrupt,
    pendingQuestion,
    runStream,
    session.id,
    stalledAt,
    streaming,
  ])

  const resumeWithValue = async (
    value: unknown,
    options: {
      fallbackReply?: string
      fallbackGrant?: Omit<LearnProviderFallback, 'provider_updated_at'>
    } = {},
  ) => {
    if (!pendingInterrupt || streaming || answering || effectiveReadOnly) return
    const prevInterrupt = pendingInterrupt
    if (decision && !belongsToSession(decision)) return
    const expectedProgress = session.mode === 'research' && isResearchActivationConflict(prevInterrupt.payload)
      ? prevInterrupt.payload.expected_progress
      : undefined
    if (expectedProgress !== undefined && !isProgressRevision(expectedProgress)) {
      setError({ message: 'Reload the conversation to submit the current Research review.' })
      return
    }
    setError(null)
    setPendingInterrupt(null)
    setInterruptReply('')
    const pendingTurn = pendingInterrupt.turn_id
      ? turns.find((turn) => turn.id === pendingInterrupt.turn_id) ?? null
      : null
    const pendingSideGroupId = sideGroupIdForTurn(pendingTurn)
    const resumeSideMeta = pendingSideGroupId
      ? { group_id: pendingSideGroupId, quote: quoteForTurn(pendingTurn) }
      : null

    await runStream(
      async (handlers, signal) => {
        const grant = options.fallbackGrant
        const provider = grant && await api.providers.get(grant.provider_id, signal)
        if (grant && provider && (!provider.is_enabled || !!provider.base_url)) {
          throw new Error('Enable the native fallback provider in Settings before authorizing it.')
        }
        return resumeChat(
          {
            session_id: session.id,
            value,
            ...(decision && { interaction: interactionRef(decision) }),
            ...(expectedProgress && { expected_progress: expectedProgress }),
            ...(grant && provider && {
              provider_fallback: { ...grant, provider_updated_at: provider.updated_at },
            }),
            ...(!fallbackPause && { provider_id: effectiveProviderId, model_id: effectiveModelId }),
          },
          handlers,
          signal,
        )
      },
      {
        turnProvider: effectiveProviderId,
        turnModel: effectiveModelId,
        sideMeta: resumeSideMeta,
        submittedInterrupt: prevInterrupt,
        onIncomplete: (sawNewInterrupt) => {
          if (!sawNewInterrupt) {
            setPendingInterrupt(prevInterrupt)
            if (options.fallbackReply !== undefined) {
              setInterruptReply(options.fallbackReply)
            }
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

  useEffect(() => {
    if (
      session.mode !== 'research' ||
      !initialResearchContext ||
      effectiveStatus === 'closed' ||
      loadingTurns ||
      turnsLoadedForSessionId !== session.id ||
      turns.length > 0 ||
      pendingInterrupt ||
      pendingQuestion ||
      streaming ||
      hasActiveRunRef.current ||
      stalledAt.length > 0 ||
      runRecovery ||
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
    pendingQuestion,
    streaming,
    stalledAt.length,
    runRecovery,
    providers.length,
    effectiveProviderId,
    effectiveModelId,
    runSend,
  ])

  useEffect(() => {
    if (
      !autoStartLearn ||
      session.mode !== 'learn' ||
      effectiveStatus !== 'active' ||
      loadingTurns ||
      turnsLoadedForSessionId !== session.id ||
      turns.length > 0 ||
      pendingInterrupt ||
      pendingQuestion ||
      streaming ||
      hasActiveRunRef.current ||
      stalledAt.length > 0 ||
      runRecovery ||
      providers.length === 0 ||
      !effectiveProviderId ||
      !effectiveModelId
    ) {
      return
    }
    if (autoOpenerTriggeredRef.current === session.id) return
    autoOpenerTriggeredRef.current = session.id
    void runStream(
      (handlers, signal) =>
        streamChat(
          {
            session_id: session.id,
            message: '',
            opener: true,
            provider_id: effectiveProviderId,
            model_id: effectiveModelId,
          },
          handlers,
          signal,
        ),
      {
        turnProvider: effectiveProviderId,
        turnModel: effectiveModelId,
      },
    )
  }, [
    autoStartLearn,
    session.id,
    session.mode,
    effectiveStatus,
    loadingTurns,
    turnsLoadedForSessionId,
    turns.length,
    pendingInterrupt,
    pendingQuestion,
    streaming,
    stalledAt.length,
    runRecovery,
    providers.length,
    effectiveProviderId,
    effectiveModelId,
    runStream,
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
    activeSideMetaRef.current = null
    setSideStreamGroupId(null)

    let syncedFromBackend = false
    try {
      const refreshed = await api.sessions.turns(session.id)
      restoreResearchProgress(refreshed)
      restoreStudyState(refreshed)
      if (refreshed.session_status) {
        setSessionStatus(refreshed.session_status)
        stopStatus = refreshed.session_status
      } else if (stopStatus) {
        setSessionStatus(stopStatus)
      }
      setStalledAt(refreshed.stalled_at ?? [])
      setRunRecovery(refreshed.run_recovery ?? null)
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
    setAnswering(false)
    stopRequestedRef.current = false
    onSessionUpdated?.({
      ...session,
      status: nextStatus,
      is_running: false,
      active_stage: null,
    })
    await onRefreshSessions?.()
  }

  const openSideGroup = useCallback((groupId: string) => {
    setActiveSideGroupId(groupId)
    setSidePanelOpen(true)
    setSideDraft('')
    setSidePendingQuote(null)
  }, [])

  const quoteMainReply = useCallback(
    (quote: SideQuestionQuote) => {
      if (effectiveReadOnly) return
      setMainPendingQuote(quote)
    },
    [effectiveReadOnly],
  )

  const quoteInSideQuestion = useCallback(
    (quote: SideQuestionQuote) => {
      if (effectiveReadOnly || pendingQuestion) return
      const groupId = `sq-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`
      setActiveSideGroupId(groupId)
      setSidePendingQuote(quote)
      setSideDraft('')
      setSidePanelOpen(true)
    },
    [effectiveReadOnly, pendingQuestion],
  )

  const closeSidePanel = useCallback(() => {
    setSidePanelOpen(false)
    setActiveSideGroupId(null)
    setSideDraft('')
    setSidePendingQuote(null)
  }, [])

  const sendSideQuestion = useCallback(async () => {
    const trimmed = sideDraft.trim()
    const groupId = activeSideGroupId
    if (
      !trimmed ||
      !groupId ||
      streaming ||
      answering ||
      effectiveReadOnly ||
      pendingInterrupt ||
      pendingQuestion
    ) {
      return
    }
    const currentGroup = sideGroups.find((group) => group.id === groupId)
    if (currentGroup && (currentGroup.status === 'frozen' || currentGroup.frozen)) return
    const quote = sidePendingQuote
    const sideMeta = { group_id: groupId, quote }
    setError(null)
    setSideDraft('')
    setSidePendingQuote(null)
    const tempId = appendTempUserTurn(
      trimmed,
      {
        side_question_group_id: groupId,
        ...(quote
          ? {
              quote: {
                text: quote.text,
                turn_id: quote.turn_id ?? null,
              },
            }
          : {}),
      },
      'side',
    )

    await runStream(
      (handlers, signal) =>
        streamChat(
          {
            session_id: session.id,
            message: trimmed,
            provider_id: effectiveProviderId,
            model_id: effectiveModelId,
            side_question: {
              group_id: groupId,
              ...(quote
                ? {
                    quote: {
                      text: quote.text,
                      turn_id: quote.turn_id ?? null,
                    },
                  }
                : {}),
            },
          },
          handlers,
          signal,
        ),
      {
        turnProvider: effectiveProviderId,
        turnModel: effectiveModelId,
        sideMeta,
        submittedMessage: trimmed,
        onPreStreamError: () => {
          setTurns((prev) => prev.filter((turn) => turn.id !== tempId))
          setSideDraft(trimmed)
          setSidePendingQuote(quote)
        },
      },
    )
  }, [
    activeSideGroupId,
    answering,
    appendTempUserTurn,
    effectiveModelId,
    effectiveProviderId,
    effectiveReadOnly,
    pendingInterrupt,
    pendingQuestion,
    runStream,
    session.id,
    sideDraft,
    sideGroups,
    sidePendingQuote,
    streaming,
  ])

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

  const latestUsage = latestAssistantUsage(turns)
  const lastTurn = turns.length > 0 ? turns[turns.length - 1] : null
  const pendingContinuation =
    (session.mode === 'learn' || session.mode === 'revise') &&
    !streaming &&
    !stopping &&
    !pendingInterrupt &&
    !pendingQuestion &&
    effectiveStatus !== 'closed' &&
    Boolean(
      lastTurn &&
        lastTurn.role === 'assistant' &&
        !lastTurn.metadata?.aborted &&
        !lastTurn.metadata?.error_code &&
        hasPendingContinuation(lastTurn.content),
    )

  const mainTurns = turns.filter((turn) => !sideGroupIdForTurn(turn))
  const interactionTurnIds = new Map<string, string>()
  for (const turn of mainTurns) {
    const snapshots = turn.metadata?.interactions
    if (turn.role !== 'assistant' || !Array.isArray(snapshots)) continue
    for (const snapshot of snapshots) {
      if (isInteraction(snapshot) && !interactionTurnIds.has(snapshot.id)) {
        interactionTurnIds.set(snapshot.id, turn.id)
      }
    }
  }
  const inactiveInteractions = sessionInteractions.filter((item) => item.id !== pendingQuestion?.id)
  if (decision && belongsToSession(decision) && effectiveReadOnly &&
    !inactiveInteractions.some(({ id }) => id === decision.id)) {
    inactiveInteractions.push(decision)
  }
  const reviewedTurns = new Set(inactiveInteractions.flatMap((item) =>
    item.kind === 'review' ? [interactionTurnIds.get(item.id)] : [],
  ))
  const markersByTurnId = new Map<string, SideQuestionGroup[]>()
  const leadingMarkers: SideQuestionGroup[] = []
  for (const group of sideGroups) {
    if (group.turnIds.length === 0 || !Number.isFinite(group.firstPosition)) continue
    let anchorTurnId: string | null = null
    for (const turn of mainTurns) {
      if (turn.position < group.firstPosition) anchorTurnId = turn.id
      else break
    }
    if (anchorTurnId) {
      markersByTurnId.set(anchorTurnId, [
        ...(markersByTurnId.get(anchorTurnId) ?? []),
        group,
      ])
    } else {
      leadingMarkers.push(group)
    }
  }
  const renderSideMarker = (group: SideQuestionGroup) => (
    <div key={`side-marker-${group.id}`} className="flex justify-start">
      <button
        type="button"
        data-testid={`side-question-marker-${group.id}`}
        aria-label={`Side question: ${group.title}`}
        onClick={() => openSideGroup(group.id)}
        className={`group inline-flex max-w-full items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium transition ${
          activeSideGroupId === group.id && sidePanelOpen
            ? 'border-primary-line-strong bg-primary-soft text-primary-darker'
            : 'border-line bg-surface/90 text-ink-muted hover:border-primary-line hover:bg-primary-soft hover:text-primary-strong'
        }`}
      >
        <MessageSquare className="h-3 w-3 shrink-0" />
        <span className="truncate">Side question · {group.title}</span>
        {(group.status === 'frozen' || group.frozen) && (
          <span className="shrink-0 rounded-full bg-surface-muted px-1.5 py-0.5 text-[10px] text-ink-subtle">
            read-only
          </span>
        )}
      </button>
    </div>
  )

  const liveTurnPersisted = live?.turnId && turns.some((turn) => turn.id === live.turnId)
  const sideLiveVisible = Boolean(
    !liveTurnPersisted &&
      sideStreamGroupId &&
      sideStreamGroupId === activeSideGroupId &&
      (streaming || live),
  )
  const sideLiveElement = sideLiveVisible ? (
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
      onOpenSearchSettings={onOpenSettings ? () => onOpenSettings('search') : undefined}
    />
  ) : null
  const mainLiveVisible =
    !liveTurnPersisted &&
    !sideStreamGroupId &&
    (streaming ||
      Boolean(
        live &&
          (live.content ||
            live.thinking ||
            live.toolCalls.length > 0 ||
            live.artifacts.length > 0 ||
            live.verification ||
            live.stages.length > 0),
      ))

  const transcriptRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const el = transcriptRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [turns.length, live?.content, live?.thinking, live?.stages.length, pendingInterrupt, pendingQuestion?.id, streaming])

  const fallbackGrant = fallbackPause?.fallback_grant
  const canChooseFallbackAction = (action: 'authorize_provider_fallback' | 'retry_selected_model') =>
    fallbackPause?.actions.includes(action) && (!decision || decision.allowed_answers.includes(action))
  const decisionActions = fallbackPause && (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {onOpenSettings && (
          <button
            type="button"
            onClick={() => onOpenSettings('providers')}
            className={interactionSecondaryButton}
          >
            Open Provider Settings
          </button>
        )}
        {canChooseFallbackAction('retry_selected_model') && (
          <button
            type="button"
            disabled={streaming || answering || effectiveReadOnly}
            onClick={() => void resumeWithValue({ action: 'retry_selected_model' })}
            className="rounded-lg bg-warning-strong px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-warning-hover focus-visible:outline-2 focus-visible:outline-primary-focus disabled:opacity-50"
          >
            Retry selected model
          </button>
        )}
      </div>
      {canChooseFallbackAction('authorize_provider_fallback') && fallbackGrant &&
        typeof fallbackGrant.provider_id === 'string' && fallbackGrant.provider_id !== '' &&
        typeof fallbackGrant.model_id === 'string' &&
        fallbackGrant.data_scope === 'learn_session_context' &&
        Number.isFinite(fallbackGrant.max_estimated_cost_usd) && (
        <form
          key={`${pendingInterrupt?.interrupt_id}:${decision?.revision}`}
          onSubmit={(event) => {
            event.preventDefault()
            const form = new FormData(event.currentTarget)
            const model = String(form.get('model_id') ?? '').trim()
            const cost = Number(form.get('cost'))
            if (!model || !(cost > 0) || !Number.isFinite(cost)) {
              setError({ message: 'Enter a fallback model ID and a positive cost limit.' })
              return
            }
            void resumeWithValue({ action: 'authorize_provider_fallback' }, {
              fallbackGrant: {
                provider_id: fallbackGrant.provider_id, model_id: model,
                subject_id: session.subject_id, data_scope: 'learn_session_context',
                capabilities: ['tool_calling', 'structured_output'], max_estimated_cost_usd: cost,
              },
            })
          }}
        >
          <fieldset disabled={streaming || answering || effectiveReadOnly} className="space-y-2">
            <legend className="text-xs text-ink-secondary">
              Allow {fallbackGrant.provider_id} to receive this Learn session’s context and transcript
              for one attempt with tool calling and structured output.
            </legend>
            <div className="flex flex-wrap gap-2">
              <label className="grid gap-1 text-xs">
                Fallback model ID
                <input name="model_id" required maxLength={256} defaultValue={fallbackGrant.model_id}
                  className="rounded-md border border-line-strong bg-surface px-2 py-1" />
              </label>
              <label className="grid gap-1 text-xs">
                Maximum estimated cost (USD)
                <input name="cost" type="number" required step="any" min="0"
                  defaultValue={fallbackGrant.max_estimated_cost_usd}
                  className="rounded-md border border-line-strong bg-surface px-2 py-1" />
              </label>
            </div>
            <button type="submit" className={interactionSecondaryButton}>Authorize one fallback attempt</button>
          </fieldset>
        </form>
      )}
    </div>
  )

  return (
    <div
      className={
        fullHeight
          ? 'flex h-full min-h-0 min-w-0 flex-col gap-2 overflow-hidden lg:flex-row'
          : 'flex min-w-0 max-w-full flex-col gap-2 lg:flex-row'
      }
    >
    <section
      aria-label={`Session chat for ${session.id}`}
      className={
        fullHeight
          ? 'flex h-full min-h-0 min-w-0 max-w-full flex-1 flex-col bg-chat-surface'
          : 'flex min-w-0 max-w-full flex-1 flex-col overflow-hidden rounded-xl border border-line bg-chat-surface shadow-xs'
      }
    >
      <div className="flex min-w-0 shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-surface px-4 py-2.5">
        <div className="flex min-w-0 flex-1 items-start gap-2.5">
          {headerLeading}
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-semibold capitalize text-ink">
                {headerTitle ??
                  (session.mode === 'visualize' ? 'Visual Lab' : `${session.mode} Chat`)}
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
        {(debugMode || headerActions) && (
          <div className="flex shrink-0 items-center gap-1.5">
            {debugMode && (
              <button
                type="button"
                onClick={() => setInspectorOpen(true)}
                aria-label={`Open session inspector for ${session.id}`}
                title="Open Session Inspector"
                className="inline-flex items-center gap-1.5 rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition hover:border-line-strong hover:bg-surface-subtle hover:text-ink"
              >
                <Bug className="h-3.5 w-3.5" />
                <span>Inspector</span>
              </button>
            )}
            {headerActions}
          </div>
        )}
      </div>

      {/* Transcript */}
      <div
        ref={transcriptRef}
        data-testid="session-transcript"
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
          <>
            {leadingMarkers.map((group) => renderSideMarker(group))}
            {mainTurns.map((turn) => (
              <Fragment key={turn.id}>
                {turn.role === 'user' ? (
                  <div className="flex justify-end">
                    <div className="max-w-[82%] space-y-1.5 rounded-2xl rounded-tr-sm bg-primary-solid px-4 py-2.5 text-sm text-on-accent shadow-xs">
                      {quoteForTurn(turn) && (
                        <blockquote
                          data-testid="main-turn-quote"
                          className="whitespace-pre-wrap border-l-2 border-on-accent/40 pl-2 text-[11px] italic text-on-accent/85"
                        >
                          Quoted: {quoteForTurn(turn)!.text}
                        </blockquote>
                      )}
                      <p className="whitespace-pre-wrap">{turn.content}</p>
                    </div>
                  </div>
                ) : (
                  <QuoteableMessage
                    content={turn.content}
                    turnId={turn.id}
                    onQuote={quoteMainReply}
                    onSideQuote={pendingQuestion ? undefined : quoteInSideQuestion}
                    disabled={effectiveReadOnly}
                  >
                    <AssistantMessageBody
                      subjectId={session.subject_id}
                      sessionId={session.id}
                      turnId={turn.id}
                      content={turn.content}
                      thinking={turn.thinking}
                      toolCalls={readToolCalls(turn.tool_calls)}
                      artifacts={readArtifacts(turn.metadata)}
                      verification={reviewedTurns.has(turn.id) ? null : readVerification(turn.metadata)}
                      stages={readStages(turn.metadata)}
                      runEnvelope={readRunEnvelope(turn.metadata)}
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
                      onOpenSearchSettings={onOpenSettings ? () => onOpenSettings('search') : undefined}
                    />
                  </QuoteableMessage>
                )}
                {inactiveInteractions.filter(({ id }) => interactionTurnIds.get(id) === turn.id).map((item) => (
                  <InteractionCard key={item.id} interaction={item} />
                ))}
                {(markersByTurnId.get(turn.id) ?? []).map((group) =>
                  renderSideMarker(group),
                )}
              </Fragment>
            ))}
          </>
        )}
        {inactiveInteractions.filter(({ id }) => !interactionTurnIds.has(id)).map((item) => (
          <InteractionCard key={item.id} interaction={item} />
        ))}

        {mainLiveVisible && (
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
            active={streaming && !sideStreamGroupId}
            providerId={live?.providerId ?? selectedProviderId}
            modelId={live?.modelId ?? selectedModelId}
            aborted={Boolean(live?.aborted)}
            onOpenSearchSettings={onOpenSettings ? () => onOpenSettings('search') : undefined}
          />
        )}

        {savedAssessments.filter((event) => !displayedAssessmentIds.has(event.id)).map((event) => (
          <AssessmentReceipt key={event.id} initialEvent={event} />
        ))}

        {earlierProgress.length > 0 && (
          <details className="rounded-xl border border-line bg-surface px-3.5 py-2 text-sm text-ink-secondary">
            <summary className="cursor-pointer rounded-sm font-medium focus-visible:outline-2 focus-visible:outline-primary-focus">
              Earlier Research runs ({earlierProgress.length})
            </summary>
            <div className="mt-2 space-y-2">
              {earlierProgress.map((snapshot) => (
                <ProgressList key={snapshot.owner.run_id} snapshot={snapshot} />
              ))}
            </div>
          </details>
        )}
        {interviewProgress?.owner.session_id === session.id && (
          <ProgressList snapshot={interviewProgress} title="Interview progress" announce={!effectiveReadOnly} />
        )}
        {latestProgress && (
          <ProgressList
            key={latestProgress.owner.run_id}
            snapshot={latestProgress}
            title="Research progress"
            announce={!effectiveReadOnly}
          />
        )}

        {!streaming &&
          !pendingInterrupt &&
          !pendingQuestion &&
          !readOnly &&
          (runRecovery || stalledAt.length > 0) &&
          effectiveStatus !== 'closed' && (
            <div
              data-testid="stalled-recovery-banner"
              className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-warning-line-strong bg-warning-soft p-3.5 text-xs text-warning-text-darkest"
            >
              <div className="flex items-start gap-2">
                <AlertTriangle aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-warning-text" />
                <div role="status">
                  {runRecovery ? (
                    <p>{runRecovery.message}</p>
                  ) : (
                    <>
                      <p className="font-semibold">
                        Run paused mid-way at {stalledAt.join(', ')}.
                      </p>
                      <p className="text-warning-text-deep">
                        Resume from the saved checkpoint without restarting completed steps.
                      </p>
                    </>
                  )}
                </div>
              </div>
              {canResumeCheckpoint && (
                <button
                  type="button"
                  onClick={() => void handleResumeCheckpoint()}
                  className="shrink-0 rounded-lg bg-warning-strong px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-warning-hover"
                >
                  Resume from Checkpoint
                </button>
              )}
            </div>
          )}

        {pendingInterrupt &&
          !effectiveReadOnly &&
          (!decision || belongsToSession(decision)) &&
          (fallbackPause ? (
            decision ? (
              <InteractionCard interaction={decision}>
                <p role="status" className="wrap-anywhere text-warning-text-deep">{fallbackPause.message}</p>
                {decisionActions}
              </InteractionCard>
            ) : (
              <div className="space-y-2.5 rounded-xl border border-warning-line-strong bg-warning-soft p-4 text-xs text-warning-text-darker">
                <div className="flex items-start gap-2" role="status">
                  <AlertTriangle aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-warning-text" />
                  <div className="min-w-0 space-y-1">
                    <p className="font-semibold">Run paused: fallback unavailable</p>
                    <p className="wrap-break-word text-warning-text-deep">{fallbackPause.message}</p>
                  </div>
                </div>
                {decisionActions}
              </div>
            )
          ) : isResearchActivationConflict(pendingInterrupt.payload) ? (
            <section aria-label="Research batch decision" className="space-y-2 rounded-xl border border-warning-line-strong bg-warning-soft p-4 text-sm text-ink-secondary">
              <h4 className="font-semibold text-ink">Saved Knowledge Packs need a decision</h4>
              {pendingInterrupt.payload.scope_changed ? (
                <p>Research scope changed. Keep the saved packs and start Research again with the current scope.</p>
              ) : (
                <>
                  <p>Saving the verified batch will replace the current revisions below. You can restore previous revisions from the pack drawer.</p>
                  <ul className="list-disc pl-5 text-xs">
                    {pendingInterrupt.payload.conflicts.map((conflict) => (
                      <li key={conflict.subtopic_id} className="wrap-anywhere">
                        {conflict.subtopic_id} · {conflict.revision === null ? 'no active revision' : `revision ${conflict.revision}`} ·{' '}
                        {conflict.reason === 'protected_edit' ? 'protected edit' : 'changed since Research began'}
                      </li>
                    ))}
                  </ul>
                </>
              )}
              <div className="flex flex-wrap gap-2">
                <button type="button" className={interactionSecondaryButton} disabled={streaming || answering}
                  onClick={() => void resumeWithValue(RESEARCH_ACTIVATION_DECISIONS.keep)}>
                  Keep saved Knowledge Packs
                </button>
                {!pendingInterrupt.payload.scope_changed && (
                  <button type="button" className={interactionSecondaryButton} disabled={streaming || answering}
                    onClick={() => void resumeWithValue(RESEARCH_ACTIVATION_DECISIONS.replace)}>
                    Replace with verified batch
                  </button>
                )}
              </div>
            </section>
          ) : isRetiredResearchReview(pendingInterrupt.payload) ? (
            <section
              aria-label="Paused legacy Research review"
              data-testid="retired-research-review"
              className="space-y-1 rounded-xl border border-warning-line-strong bg-warning-soft p-4 text-sm text-warning-text-darker"
            >
              <h4 className="font-semibold text-ink">Research review paused</h4>
              <p role="status">This Research checkpoint predates verified activation. Start a new Research turn.</p>
            </section>
          ) : isAssessmentConfirmation(pendingInterrupt.payload) ? (
            <AssessmentConfirmCard
              payload={pendingInterrupt.payload}
              busy={streaming || answering}
              onResume={(val) => void resumeWithValue(val)}
            />
          ) : decision?.kind === 'confirmation' &&
            typeof pendingInterrupt.payload === 'object' &&
            pendingInterrupt.payload !== null &&
            'type' in pendingInterrupt.payload &&
            pendingInterrupt.payload.type === 'teaching_anchor_confirmation' ? (
            <InteractionCard interaction={decision}>
              <p className="whitespace-pre-wrap wrap-anywhere text-ink-secondary">{interruptPromptText}</p>
              <div className="flex flex-wrap gap-2">
                {decision.allowed_answers.filter((action) => action === 'approve' || action === 'skip').map((action) => (
                  <button
                    key={action}
                    type="button"
                    disabled={streaming || answering}
                    onClick={() => void resumeWithValue(action)}
                    className={interactionSecondaryButton}
                  >
                    {action === 'approve' ? 'Approve edits' : 'Keep saved anchors'}
                  </button>
                ))}
              </div>
            </InteractionCard>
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

        {pendingQuestion && (
          <InteractionCard key={pendingQuestion.id} interaction={pendingQuestion} descriptionId={questionDescriptionId}>
            <QuestionAnswerForm
              question={pendingQuestion}
              descriptionId={questionDescriptionId}
              busy={streaming || answering || Boolean(pendingInterrupt)}
              issue={questionIssue}
              focusRequested={answerFocus}
              onAnswer={(value) => void submitQuestion(value)}
              onRefresh={() => void refreshQuestion()}
            />
          </InteractionCard>
        )}
      </div>

      {pendingContinuation && !readOnly && (
        <ContinuePrompt
          onContinue={() => void runSend('Continue', { preserveDraft: true })}
          disabled={streaming || effectiveStatus === 'closed' || Boolean(pendingInterrupt)}
        />
      )}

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
      {readOnly ? (
        <div
          data-testid="session-read-only-history"
          className="shrink-0 border-t border-line bg-surface-subtle px-4 py-2.5 text-xs text-ink-muted"
        >
          This history view is read-only. Open the live workspace to continue this session.
        </div>
      ) : (
      <form
        ref={composerFormRef}
        onSubmit={(e) => {
          e.preventDefault()
          void runSend(draft)
        }}
        className="shrink-0 space-y-2 border-t border-line bg-surface p-3"
      >
        {pendingQuestion && (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p id={detourDescriptionId} className="text-xs text-ink-secondary">
              {canSendDetour
                ? 'Messages here are detours. The study question stays open.'
                : 'Answer the study question above to continue.'}
            </p>
            <button
              type="button"
              className={interactionSecondaryButton}
              disabled={streaming || answering || Boolean(pendingInterrupt)}
              onClick={() => setAnswerFocus((previous) => previous + 1)}
            >
              Return to question
            </button>
          </div>
        )}
        {mainPendingQuote && (
          <div
            data-testid="main-chat-pending-quote"
            className="flex items-start justify-between gap-2 rounded-lg border border-line-strong bg-surface-subtle px-2.5 py-2 text-[11px] text-ink-secondary"
          >
            <div className="min-w-0">
              <p className="font-semibold text-ink-muted">Quoted</p>
              <p className="mt-0.5 whitespace-pre-wrap break-words">{mainPendingQuote.text}</p>
            </div>
            <button
              type="button"
              aria-label="Remove main quote"
              onClick={() => setMainPendingQuote(null)}
              className="shrink-0 rounded p-1 text-ink-faint transition hover:bg-surface hover:text-ink-secondary"
            >
              <X className="h-3 w-3" />
            </button>
          </div>
        )}
        <GrowingTextarea
          aria-label="Chat message"
          aria-describedby={pendingQuestion ? detourDescriptionId : undefined}
          rows={2}
          disabled={effectiveStatus === 'closed' || streaming || answering || Boolean(pendingInterrupt || (pendingQuestion && !canSendDetour))}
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
                : pendingQuestion
                  ? (canSendDetour ? 'Ask a detour question…' : 'Answer the study question above.')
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
            disabled={effectiveStatus === 'closed' || streaming || Boolean(fallbackPause || pendingQuestion)}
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
              {stopping ? 'Stopping…' : 'Stop reply'}
            </button>
          ) : (
            <button
              type="submit"
              disabled={effectiveStatus === 'closed' || answering || Boolean(pendingInterrupt || (pendingQuestion && !canSendDetour)) || !draft.trim()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-3.5 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
            >
              <Send className="h-3.5 w-3.5" />
              {pendingQuestion && canSendDetour ? 'Send detour' : 'Send'}
            </button>
          )}
        </div>
      </form>
      )}

      <UsageFooter usage={latestUsage} ariaLabel="Latest tutor reply usage" />

      {debugMode && (
        <SessionInspector
          open={inspectorOpen}
          onClose={() => setInspectorOpen(false)}
          session={session}
          turns={turns}
          promptCaptureEnabled={diagnostics?.prompt_capture_enabled ?? false}
          onPromptCaptureChange={
            onDiagnosticsUpdate
              ? (enabled) => onDiagnosticsUpdate({ prompt_capture_enabled: enabled })
              : undefined
          }
        />
      )}
    </section>
    {sidePanelOpen && activeSideGroupId && sidebarGroup && (
      <SideQuestionsSidebar
        subjectId={session.subject_id}
        sessionId={session.id}
        sessionStatus={readOnly ? 'closed' : effectiveStatus}
        group={sidebarGroup}
        isDraft={!activeSideGroup}
        turns={activeSideTurns}
        liveElement={sideLiveElement}
        streaming={streaming && sideStreamGroupId === activeSideGroupId}
        pendingInterrupt={Boolean(pendingInterrupt || pendingQuestion)}
        draft={sideDraft}
        onDraftChange={setSideDraft}
        pendingQuote={sidePendingQuote}
        onClearPendingQuote={() => setSidePendingQuote(null)}
        onSend={() => void sendSideQuestion()}
        onQuoteSideTurn={(quote) => setSidePendingQuote(quote)}
        onClose={closeSidePanel}
      />
    )}
    </div>
  )
}
