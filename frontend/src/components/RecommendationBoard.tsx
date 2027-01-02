import { useCallback, useEffect, useRef, useState } from 'react'
import {
  ArrowDown,
  ArrowRight,
  ArrowUp,
  Check,
  Clock,
  Coffee,
  Flame,
  MessageSquare,
  Pencil,
  RefreshCw,
  RotateCcw,
  Send,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import { ApiError, api, getErrorMessage } from '../api/client'
import { isProgressSnapshot, type ProgressSnapshot } from '../api/progress'
import {
  isRecommendationBoardUpdate,
  type CoachHistoryMessage,
  type PendingInterrupt,
  type ProviderOut,
  type RecommendationBoard,
  type RecommendationBoardItem,
  type RecommendationBoardUpdatePayload,
  type ToolCallSummary,
} from '../api/runtimeTypes'
import { resumeCoach, streamCoach } from '../api/sse'
import { formatRelativeDate, urgencyBadgeClass } from '../lib/format'
import { navigate } from '../lib/router'
import { AgentWorkTrace } from './AgentWorkTrace'
import { ModelPickerPopover } from './ModelPickerPopover'
import { ProgressList } from './ProgressList'
import { FeedbackBanner } from './ui/FeedbackBanner'

interface RecommendationBoardProps {
  providersVersion?: number
  onOpenSettings?: (tab?: 'providers' | 'search') => void
}

const EMPTY_BOARD: RecommendationBoard = {
  id: 1,
  priority_items: [],
  nudge_items: [],
  coach_note: '',
  updated_at: null,
}

function actionLabel(action: string): string {
  switch (action) {
    case 'learn':
      return 'Learn'
    case 'revise':
      return 'Revise'
    case 'interview':
      return 'Interview'
    case 'flashcards':
      return 'Flashcards'
    case 'research':
      return 'Research Pack'
    default:
      return action
  }
}

function openBoardItem(item: RecommendationBoardItem): void {
  if (item.action === 'flashcards') {
    navigate({ view: 'flashcards' })
    return
  }
  const tab =
    item.action === 'learn' || item.action === 'revise' || item.action === 'interview' || item.action === 'research'
      ? 'sessions'
      : 'curriculum'
  navigate({
    view: 'subject',
    subjectId: item.subject_id,
    tab,
    subtopicId: item.subtopic_id,
  })
}

function BoardDecisionEvent({ msg }: { msg: CoachHistoryMessage }) {
  const isDeclined = msg.event_kind === 'declined' || msg.content.toLowerCase().startsWith('declined')
  return (
    <div
      role="status"
      data-testid="board-decision-event"
      className="flex items-center justify-center gap-2 py-0.5"
    >
      <span className="h-px flex-1 bg-surface-strong/80" aria-hidden="true" />
      <span
        className={`inline-flex shrink-0 items-center gap-1 rounded-full px-3 py-0.5 text-xs font-medium ${
          isDeclined
            ? 'bg-surface-muted text-ink-muted'
            : 'bg-success-soft text-success-text-strong ring-1 ring-inset ring-success-line/80'
        }`}
      >
        {isDeclined ? (
          <X className="h-3 w-3" aria-hidden="true" />
        ) : (
          <Check className="h-3 w-3" aria-hidden="true" />
        )}
        {msg.content}
      </span>
      <span className="h-px flex-1 bg-surface-strong/80" aria-hidden="true" />
    </div>
  )
}

function BoardUpdateReviewCard({
  payload,
  busy,
  onApprove,
  onDismiss,
}: {
  payload: RecommendationBoardUpdatePayload
  busy: boolean
  onApprove: (value: {
    decision: 'approve' | 'edit'
    priority_items: RecommendationBoardItem[]
    nudge_items: RecommendationBoardItem[]
    coach_note: string
  }) => void
  onDismiss: () => void
}) {
  const [priority, setPriority] = useState<RecommendationBoardItem[]>(
    () => payload.proposed_board.priority_items ?? [],
  )
  const [nudge, setNudge] = useState<RecommendationBoardItem[]>(
    () => payload.proposed_board.nudge_items ?? [],
  )
  const [note, setNote] = useState<string>(() => payload.proposed_board.coach_note ?? '')
  const [edited, setEdited] = useState(false)
  const [editingItemId, setEditingItemId] = useState<string | null>(null)
  const [draftTitle, setDraftTitle] = useState('')
  const [draftReason, setDraftReason] = useState('')

  const removeItem = (lane: 'priority' | 'nudge', id: string) => {
    if (lane === 'priority') setPriority((prev) => prev.filter((item) => item.id !== id))
    else setNudge((prev) => prev.filter((item) => item.id !== id))
    setEdited(true)
  }
  const moveToOtherLane = (lane: 'priority' | 'nudge', item: RecommendationBoardItem) => {
    if (lane === 'priority') {
      setPriority((prev) => prev.filter((i) => i.id !== item.id))
      setNudge((prev) => [...prev, item])
    } else {
      setNudge((prev) => prev.filter((i) => i.id !== item.id))
      setPriority((prev) => [...prev, item])
    }
    setEdited(true)
  }
  const beginEditItem = (item: RecommendationBoardItem) => {
    setEditingItemId(item.id)
    setDraftTitle(item.title)
    setDraftReason(item.reason)
  }
  const saveEditItem = (lane: 'priority' | 'nudge', id: string) => {
    const updater = (prev: RecommendationBoardItem[]) =>
      prev.map((item) =>
        item.id === id
          ? { ...item, title: draftTitle.trim() || item.title, reason: draftReason.trim() }
          : item,
      )
    if (lane === 'priority') setPriority(updater)
    else setNudge(updater)
    setEditingItemId(null)
    setEdited(true)
  }

  const renderProposedLane = (
    lane: 'priority' | 'nudge',
    label: string,
    items: RecommendationBoardItem[],
    dotClass: string,
  ) => (
    <div className="space-y-1">
      <div className="flex items-center gap-1.5 text-[11px] font-medium text-ink-muted">
        <span className={`h-1.5 w-1.5 rounded-full ${dotClass}`} aria-hidden="true" />
        <span>{label}</span>
        <span className="text-ink-faint">({items.length})</span>
      </div>
      {items.length === 0 ? (
        <p className="pl-3 text-[11px] text-ink-faint">None</p>
      ) : (
        <ul className="divide-y divide-line-subtle rounded-lg border border-line/80 bg-surface-subtle/50">
          {items.map((item) => (
            <li key={item.id} className="px-2.5 py-1.5 text-xs">
              {editingItemId === item.id ? (
                <div className="space-y-1.5 py-0.5">
                  <input
                    type="text"
                    aria-label="Edit proposed title"
                    value={draftTitle}
                    onChange={(e) => setDraftTitle(e.target.value)}
                    className="w-full rounded border border-line-strong bg-surface px-2 py-1 text-xs text-ink focus:border-primary-line-emphasis focus:outline-none"
                  />
                  <input
                    type="text"
                    aria-label="Edit proposed reason"
                    value={draftReason}
                    onChange={(e) => setDraftReason(e.target.value)}
                    placeholder="Reason"
                    className="w-full rounded border border-line-strong bg-surface px-2 py-1 text-[11px] text-ink-secondary focus:border-primary-line-emphasis focus:outline-none"
                  />
                  <div className="flex justify-end gap-1">
                    <button
                      type="button"
                      onClick={() => setEditingItemId(null)}
                      className="rounded border border-line-strong bg-surface px-1.5 py-0.5 text-[11px] text-ink-muted hover:bg-surface-subtle"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      onClick={() => saveEditItem(lane, item.id)}
                      className="rounded bg-primary-solid px-1.5 py-0.5 text-[11px] text-on-accent hover:bg-primary-solid-hover"
                    >
                      Save
                    </button>
                  </div>
                </div>
              ) : (
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-[13px] font-medium text-ink-soft">{item.title}</p>
                    <p className="truncate text-xs text-ink-subtle">
                      {item.subject_title}
                      {item.estimated_minutes != null ? ` · ${item.estimated_minutes}m` : ''}
                      {item.reason ? ` · ${item.reason}` : ''}
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-0.5">
                    <button
                      type="button"
                      onClick={() => beginEditItem(item)}
                      aria-label={`Edit proposed ${item.title}`}
                      className="rounded p-1 text-ink-faint hover:bg-surface hover:text-ink-secondary"
                    >
                      <Pencil className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      onClick={() => moveToOtherLane(lane, item)}
                      aria-label={
                        lane === 'priority'
                          ? `Move proposed ${item.title} to gentle nudge`
                          : `Move proposed ${item.title} to priority`
                      }
                      className="rounded px-1 py-0.5 text-[10px] font-medium text-primary hover:bg-surface"
                    >
                      {lane === 'priority' ? '→ Nudge' : '← Priority'}
                    </button>
                    <button
                      type="button"
                      onClick={() => removeItem(lane, item.id)}
                      aria-label={`Remove proposed ${item.title}`}
                      className="rounded p-1 text-ink-faint hover:bg-surface hover:text-danger-text"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )

  return (
    <div
      data-testid="board-update-card"
      className="overflow-hidden rounded-xl border border-line bg-surface shadow-xs"
    >
      <div className="border-b border-line-subtle bg-surface-subtle/70 px-3.5 py-2.5">
        <p className="flex items-center gap-1.5 text-sm font-semibold text-ink">
          <Sparkles className="h-4 w-4 text-primary" />
          Proposed Board Update
        </p>
        {payload.reason && (
          <p className="mt-0.5 text-xs leading-snug text-ink-muted">{payload.reason}</p>
        )}
      </div>

      <div className="space-y-2.5 p-3">
        <div>
          <label className="sr-only" htmlFor="proposed-coach-note">
            Coach note
          </label>
          <input
            id="proposed-coach-note"
            type="text"
            value={note}
            placeholder="Coach note…"
            onChange={(e) => {
              setNote(e.target.value)
              setEdited(true)
            }}
            className="w-full rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs text-ink-soft placeholder:text-ink-subtle focus:border-primary-line-emphasis focus:outline-none"
          />
        </div>

        {renderProposedLane('priority', 'Priority / Must-Do', priority, 'bg-danger-bright')}
        {renderProposedLane('nudge', 'Been a While / Gentle Nudge', nudge, 'bg-success')}
      </div>

      <div className="flex items-center justify-end gap-2 border-t border-line-subtle bg-surface-subtle/50 px-3 py-2">
        <button
          type="button"
          disabled={busy}
          onClick={onDismiss}
          className="rounded-md border border-line bg-surface px-2.5 py-1 text-xs font-medium text-ink-muted transition hover:bg-surface-subtle hover:text-ink disabled:opacity-50"
        >
          Dismiss
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() =>
            onApprove({
              decision: edited ? 'edit' : 'approve',
              priority_items: priority,
              nudge_items: nudge,
              coach_note: note,
            })
          }
          className="inline-flex items-center gap-1 rounded-md bg-primary-solid px-2.5 py-1 text-xs font-medium text-on-accent transition hover:bg-primary-solid-hover disabled:opacity-50"
        >
          <Check className="h-3.5 w-3.5" />
          {edited ? 'Apply Edited' : 'Approve Changes'}
        </button>
      </div>
    </div>
  )
}

export function RecommendationBoard({
  providersVersion = 0,
  onOpenSettings,
}: RecommendationBoardProps) {
  const [board, setBoard] = useState<RecommendationBoard>(EMPTY_BOARD)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [resetting, setResetting] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [editingNote, setEditingNote] = useState(false)
  const [noteDraft, setNoteDraft] = useState('')
  const [editingBoardItemId, setEditingBoardItemId] = useState<string | null>(null)
  const [boardItemTitleDraft, setBoardItemTitleDraft] = useState('')
  const [boardItemReasonDraft, setBoardItemReasonDraft] = useState('')

  // Coach chat state (open on the right side by default for comfortable split view)
  const [chatOpen, setChatOpen] = useState(true)
  const [messages, setMessages] = useState<CoachHistoryMessage[]>([])
  const [pendingInterrupt, setPendingInterrupt] = useState<PendingInterrupt | null>(null)
  const [canResume, setCanResume] = useState(false)
  const [progress, setProgress] = useState<ProgressSnapshot | null>(null)
  const [streaming, setStreaming] = useState(false)
  const [liveStartedAt, setLiveStartedAt] = useState<string | null>(null)
  const [liveThinking, setLiveThinking] = useState('')
  const [liveToolCalls, setLiveToolCalls] = useState<ToolCallSummary[]>([])
  const [streamingText, setStreamingText] = useState('')
  const [chatInput, setChatInput] = useState('')
  const [providers, setProviders] = useState<ProviderOut[]>([])
  const [selectedProviderId, setSelectedProviderId] = useState<string | null>(null)
  const [selectedModelId, setSelectedModelId] = useState<string | null>(null)
  const selectedProviderIdRef = useRef<string | null>(null)
  selectedProviderIdRef.current = selectedProviderId
  const abortRef = useRef<AbortController | null>(null)
  const transcriptRef = useRef<HTMLDivElement | null>(null)
  const publishBoard = useCallback((saved: RecommendationBoard) => {
    setBoard((current) => (current.revision ?? 0) > (saved.revision ?? 0) ? current : saved)
  }, [])

  const loadBoard = useCallback(async (signal?: AbortSignal) => {
    setLoading(true)
    try {
      const data = await api.coach.getBoard(signal)
      if (signal?.aborted) return
      publishBoard(data.board)
      setErrorMsg(null)
    } catch (err) {
      if (signal?.aborted) return
      if (err instanceof ApiError && err.status === 404) {
        setBoard(EMPTY_BOARD)
      } else {
        setErrorMsg(getErrorMessage(err))
      }
    } finally {
      if (!signal?.aborted) setLoading(false)
    }
  }, [publishBoard])

  const loadHistoryAndProviders = useCallback(async (signal?: AbortSignal) => {
    const warnings: string[] = []
    const [hist, provList] = await Promise.all([
      api.coach.getHistory(signal).catch((err) => {
        if (!signal?.aborted) warnings.push(`Coach history unavailable: ${getErrorMessage(err)}`)
        return null
      }),
      api.providers.list(signal).catch((err) => {
        if (!signal?.aborted) warnings.push(`Providers unavailable: ${getErrorMessage(err)}`)
        return [] as ProviderOut[]
      }),
    ])
    if (signal?.aborted) return
    if (warnings.length > 0) {
      setErrorMsg((prev) => prev ?? warnings.join(' · '))
    }
    if (hist) {
      setMessages(hist.messages)
      setPendingInterrupt(hist.pending_interrupt)
      setCanResume(Boolean(hist.can_resume_checkpoint))
      if (hist.has_pending_interrupt) setChatOpen(true)
    }
    setProviders(provList)
    const enabled = provList.filter((p) => p.is_enabled)
    if (enabled.length > 0) {
      const current = selectedProviderIdRef.current
      if (!current || !enabled.some((p) => p.id === current)) {
        setSelectedProviderId(enabled[0].id)
        setSelectedModelId(enabled[0].default_model ?? null)
      }
    } else {
      setSelectedProviderId(null)
      setSelectedModelId(null)
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void loadBoard(controller.signal)
    return () => controller.abort()
  }, [loadBoard])

  useEffect(() => {
    const controller = new AbortController()
    void loadHistoryAndProviders(controller.signal)
    return () => {
      controller.abort()
      abortRef.current?.abort()
    }
  }, [loadHistoryAndProviders, providersVersion])

  useEffect(() => {
    if (!chatOpen) return
    const el = transcriptRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [chatOpen, messages.length, streaming, streamingText, pendingInterrupt])

  const persistBoard = async (next: {
    priority_items: RecommendationBoardItem[]
    nudge_items: RecommendationBoardItem[]
    coach_note: string
  }) => {
    setSaving(true)
    setErrorMsg(null)
    try {
      const res = await api.coach.updateBoard({ ...next, expected_revision: board.revision })
      publishBoard(res.board)
      setEditingNote(false)
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) await loadBoard()
      setErrorMsg(getErrorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  const handleRefresh = async () => {
    setRefreshing(true)
    setErrorMsg(null)
    try {
      const res = await api.coach.refresh()
      publishBoard(res.board)
    } catch (err) {
      setErrorMsg(getErrorMessage(err))
    } finally {
      setRefreshing(false)
    }
  }

  const handleResetChat = async () => {
    if (streaming || resetting) return
    setResetting(true)
    setErrorMsg(null)
    try {
      await api.coach.reset()
      setMessages([])
      setPendingInterrupt(null)
      setCanResume(false)
      setProgress(null)
      setLiveThinking('')
      setLiveToolCalls([])
      setStreamingText('')
      setChatInput('')
    } catch (err) {
      setErrorMsg(getErrorMessage(err))
    } finally {
      setResetting(false)
    }
  }

  const handleRemoveItem = (lane: 'priority' | 'nudge', itemId: string) => {
    const priority_items =
      lane === 'priority'
        ? board.priority_items.filter((i) => i.id !== itemId)
        : board.priority_items
    const nudge_items =
      lane === 'nudge' ? board.nudge_items.filter((i) => i.id !== itemId) : board.nudge_items
    void persistBoard({ priority_items, nudge_items, coach_note: board.coach_note })
  }

  const handleMoveItem = (lane: 'priority' | 'nudge', idx: number, dir: -1 | 1) => {
    const source = lane === 'priority' ? [...board.priority_items] : [...board.nudge_items]
    const targetIdx = idx + dir
    if (targetIdx < 0 || targetIdx >= source.length) return
    const [moved] = source.splice(idx, 1)
    source.splice(targetIdx, 0, moved)
    void persistBoard({
      priority_items: lane === 'priority' ? source : board.priority_items,
      nudge_items: lane === 'nudge' ? source : board.nudge_items,
      coach_note: board.coach_note,
    })
  }

  const handleMoveItemLane = (fromLane: 'priority' | 'nudge', item: RecommendationBoardItem) => {
    const priority_items =
      fromLane === 'priority'
        ? board.priority_items.filter((i) => i.id !== item.id)
        : [...board.priority_items, item]
    const nudge_items =
      fromLane === 'nudge'
        ? board.nudge_items.filter((i) => i.id !== item.id)
        : [...board.nudge_items, item]
    void persistBoard({ priority_items, nudge_items, coach_note: board.coach_note })
  }

  const handleSaveBoardItemEdit = (lane: 'priority' | 'nudge', itemId: string) => {
    const updater = (items: RecommendationBoardItem[]) =>
      items.map((item) =>
        item.id === itemId
          ? {
              ...item,
              title: boardItemTitleDraft.trim() || item.title,
              reason: boardItemReasonDraft.trim(),
            }
          : item,
      )
    setEditingBoardItemId(null)
    void persistBoard({
      priority_items: lane === 'priority' ? updater(board.priority_items) : board.priority_items,
      nudge_items: lane === 'nudge' ? updater(board.nudge_items) : board.nudge_items,
      coach_note: board.coach_note,
    })
  }

  const runCoachStream = async (
    kind: 'stream' | 'resume',
    payload: { message?: string; value?: unknown; resume_checkpoint?: boolean },
  ) => {
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    const startedMs = Date.now()
    setStreaming(true)
    if (kind === 'stream') setProgress(null)
    setLiveStartedAt(new Date(startedMs).toISOString())
    setLiveThinking('')
    setLiveToolCalls([])
    setStreamingText('')
    setErrorMsg(null)

    const prevInterrupt = kind === 'resume' ? pendingInterrupt : null
    let accText = ''
    let accThinking = ''
    let accTools: ToolCallSummary[] = []
    let durationMs: number | null = null
    let sawError = false
    let sawInterrupt = false
    let sawFinal = false
    const handlers = {
      onEvent: (event: Parameters<Parameters<typeof streamCoach>[1]['onEvent']>[0]) => {
        if (event.type === 'progress') {
          const snapshot = event.data
          if (isProgressSnapshot(snapshot) && snapshot.owner.kind === 'coach') {
            setProgress((prev) => prev?.owner.run_id === snapshot.owner.run_id &&
              prev.revision >= snapshot.revision ? prev : snapshot)
          }
        } else if (event.type === 'thinking') {
          accThinking += event.data.text
          setLiveThinking(accThinking)
        } else if (event.type === 'tool:start') {
          const entry: ToolCallSummary = {
            call_id: event.data.call_id,
            name: event.data.name,
            input: event.data.input,
            status: 'running',
          }
          accTools = [...accTools.filter((t) => t.call_id !== entry.call_id), entry]
          setLiveToolCalls(accTools)
        } else if (event.type === 'tool:end') {
          if (event.data.name === 'update_recommendation_board') {
            const outcome = event.data.output as {
              committed?: boolean
              automatic?: boolean
              status?: string
              message?: string
              board?: RecommendationBoard
              receipt_id?: string
            } | null
            const saved = outcome?.board
            let label = outcome?.status === 'rejected' ? 'Declined board update' : outcome?.message
            if (saved && outcome?.committed) {
              publishBoard(saved)
              label = outcome.automatic ? 'Recommendation Board saved'
                : `Accepted board update · ${saved.priority_items.length} priority, ${saved.nudge_items.length} nudge`
            }
            if (label) {
              const receipt: CoachHistoryMessage = {
                id: outcome?.receipt_id ?? `coach-board-${event.data.call_id}`,
                role: 'event',
                event_kind: outcome?.committed ? 'accepted' : 'declined',
                content: label,
              }
              setMessages((prev) => prev.some(({ id }) => id === receipt.id) ? prev : [...prev, receipt])
            }
          }
          const idx = accTools.findIndex((t) => t.call_id === event.data.call_id)
          if (idx === -1) {
            accTools = [
              ...accTools,
              {
                call_id: event.data.call_id,
                name: event.data.name,
                output: event.data.output,
                status: event.data.status,
              },
            ]
          } else {
            accTools = accTools.map((t, i) =>
              i === idx ? { ...t, output: event.data.output, status: event.data.status } : t,
            )
          }
          setLiveToolCalls(accTools)
        } else if (event.type === 'token') {
          accText += event.data.text
          setStreamingText(accText)
        } else if (event.type === 'interrupt') {
          sawInterrupt = true
          setPendingInterrupt(event.data)
          setChatOpen(true)
        } else if (event.type === 'final') {
          sawFinal = true
          setCanResume(false)
          publishBoard(event.data.board)
        } else if (event.type === 'done') {
          if (typeof event.data.duration_ms === 'number') {
            durationMs = event.data.duration_ms
          }
        } else if (event.type === 'error') {
          sawError = true
          setErrorMsg(event.data.detail || event.data.message)
        }
      },
    }

    try {
      if (kind === 'stream') {
        await streamCoach(
          {
            message: payload.message ?? '',
            provider_id: selectedProviderId,
            model_id: selectedModelId,
          },
          handlers,
          controller.signal,
        )
      } else {
        setPendingInterrupt(null)
        await resumeCoach(
          {
            value: payload.value,
            interrupt_id: prevInterrupt?.interrupt_id ?? undefined,
            resume_checkpoint: payload.resume_checkpoint,
            provider_id: selectedProviderId,
            model_id: selectedModelId,
          },
          handlers,
          controller.signal,
        )
        if (prevInterrupt && !sawInterrupt && !sawFinal) {
          setPendingInterrupt(prevInterrupt)
        }
      }

      if (!sawError) {
        const finalDurationMs = durationMs ?? Math.max(0, Date.now() - startedMs)
        if (accText.trim()) {
          setMessages((prev) => [...prev, {
            id: `coach-ai-${Date.now()}`,
            role: 'assistant',
            content: accText.trim(),
            thinking: accThinking.trim() || null,
            tool_calls: accTools.length > 0 ? accTools : undefined,
            duration_ms: finalDurationMs,
          }])
        }
      }
      setStreamingText('')
      setLiveThinking('')
      setLiveToolCalls([])
    } catch (err) {
      if (kind === 'resume' && prevInterrupt && !sawInterrupt && !sawFinal) {
        setPendingInterrupt(prevInterrupt)
      }
      if (!controller.signal.aborted) {
        setErrorMsg(getErrorMessage(err))
      }
    } finally {
      if (!sawFinal && !sawInterrupt && !controller.signal.aborted) {
        try {
          const history = await api.coach.getHistory(controller.signal)
          setPendingInterrupt(history.pending_interrupt)
          setCanResume(Boolean(history.can_resume_checkpoint))
        } catch {
          // Keep the original stream error.
        }
      }
      if (abortRef.current === controller) abortRef.current = null
      setStreaming(false)
      setLiveStartedAt(null)
    }
  }

  const handleSendMessage = (e: React.FormEvent) => {
    e.preventDefault()
    const trimmed = chatInput.trim()
    if (!trimmed || streaming || pendingInterrupt || canResume) return
    setMessages((prev) => [...prev, { id: `coach-u-${Date.now()}`, role: 'user', content: trimmed }])
    setChatInput('')
    void runCoachStream('stream', { message: trimmed })
  }

  const renderLaneItems = (
    lane: 'priority' | 'nudge',
    items: RecommendationBoardItem[],
    emptyText: string,
  ) => {
    if (loading) {
      return <p className="py-3 text-xs text-ink-faint">Loading recommendations…</p>
    }
    if (items.length === 0) {
      return (
        <p className="rounded-lg border border-dashed border-line bg-surface/70 px-3 py-3 text-center text-xs text-ink-subtle">
          {emptyText}
        </p>
      )
    }
    return (
      <ul className="space-y-1.5">
        {items.map((item, idx) => (
          <li
            key={item.id}
            className="group rounded-lg border border-line/90 bg-surface px-3 py-2 transition hover:border-line-strong"
          >
            {editingBoardItemId === item.id ? (
              <div className="space-y-1.5">
                <input
                  type="text"
                  aria-label="Edit item title"
                  value={boardItemTitleDraft}
                  onChange={(e) => setBoardItemTitleDraft(e.target.value)}
                  className="w-full rounded border border-line-strong bg-surface px-2 py-1 text-xs text-ink focus:border-primary-line-emphasis focus:outline-none"
                />
                <input
                  type="text"
                  aria-label="Edit item reason"
                  value={boardItemReasonDraft}
                  onChange={(e) => setBoardItemReasonDraft(e.target.value)}
                  placeholder="Reason"
                  className="w-full rounded border border-line-strong bg-surface px-2 py-1 text-[11px] text-ink-secondary focus:border-primary-line-emphasis focus:outline-none"
                />
                <div className="flex justify-end gap-1.5">
                  <button
                    type="button"
                    onClick={() => setEditingBoardItemId(null)}
                    className="rounded border border-line-strong bg-surface px-2 py-0.5 text-[11px] text-ink-muted"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => handleSaveBoardItemEdit(lane, item.id)}
                    className="rounded bg-primary-solid px-2 py-0.5 text-[11px] text-on-accent"
                  >
                    Save
                  </button>
                </div>
              </div>
            ) : (
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="truncate text-[13px] font-medium text-ink">
                      {item.title}
                    </span>
                    <span
                      className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-medium ${
                        lane === 'priority'
                          ? urgencyBadgeClass(item.urgency)
                          : 'bg-success-soft text-success-text-strong ring-1 ring-inset ring-success-line'
                      }`}
                    >
                      {actionLabel(item.action)}
                    </span>
                  </div>
                  <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px] text-ink-subtle">
                    <span className="font-medium text-ink-muted">{item.subject_title}</span>
                    {item.estimated_minutes != null && (
                      <>
                        <span className="text-ink-ghost" aria-hidden="true">·</span>
                        <span className="inline-flex items-center gap-1 tabular-nums">
                          <Clock className="h-2.5 w-2.5" aria-hidden="true" />
                          {item.estimated_minutes}m
                        </span>
                      </>
                    )}
                  </div>
                  {item.reason && (
                    <p className="mt-0.5 truncate text-[11px] text-ink-subtle">{item.reason}</p>
                  )}
                </div>

                <div className="flex shrink-0 items-center gap-0.5">
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => {
                      setEditingBoardItemId(item.id)
                      setBoardItemTitleDraft(item.title)
                      setBoardItemReasonDraft(item.reason)
                    }}
                    aria-label={`Edit ${item.title}`}
                    className="rounded p-1 text-ink-faint hover:bg-surface-muted hover:text-ink-secondary disabled:opacity-30"
                  >
                    <Pencil className="h-3 w-3" />
                  </button>
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => handleMoveItemLane(lane, item)}
                    aria-label={
                      lane === 'priority'
                        ? `Move ${item.title} to gentle nudge`
                        : `Move ${item.title} to priority`
                    }
                    className="rounded px-1 py-0.5 text-[10px] font-medium text-primary hover:bg-primary-soft disabled:opacity-30"
                  >
                    {lane === 'priority' ? '→ Nudge' : '← Priority'}
                  </button>
                  <button
                    type="button"
                    disabled={saving || idx === 0}
                    onClick={() => handleMoveItem(lane, idx, -1)}
                    aria-label={`Move up ${item.title}`}
                    className="rounded p-1 text-ink-faint hover:bg-surface-muted hover:text-ink-secondary disabled:opacity-30"
                  >
                    <ArrowUp className="h-3 w-3" />
                  </button>
                  <button
                    type="button"
                    disabled={saving || idx === items.length - 1}
                    onClick={() => handleMoveItem(lane, idx, 1)}
                    aria-label={`Move down ${item.title}`}
                    className="rounded p-1 text-ink-faint hover:bg-surface-muted hover:text-ink-secondary disabled:opacity-30"
                  >
                    <ArrowDown className="h-3 w-3" />
                  </button>
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => handleRemoveItem(lane, item.id)}
                    aria-label={`Remove ${item.title}`}
                    className="rounded p-1 text-ink-faint hover:bg-danger-soft hover:text-danger-text disabled:opacity-30"
                  >
                    <Trash2 className="h-3 w-3" />
                  </button>
                  <button
                    type="button"
                    onClick={() => openBoardItem(item)}
                    className="ml-0.5 inline-flex items-center gap-0.5 rounded-md bg-surface-muted px-2 py-1 text-[11px] font-medium text-ink-secondary transition hover:bg-primary-soft hover:text-primary-strong"
                  >
                    Open
                    <ArrowRight className="h-3 w-3" />
                  </button>
                </div>
              </div>
            )}
          </li>
        ))}
      </ul>
    )
  }

  return (
    <section
      className={
        chatOpen
          ? 'grid items-stretch gap-3 lg:grid-cols-[minmax(0,1fr)_520px] xl:grid-cols-[minmax(0,1fr)_640px] 2xl:grid-cols-[minmax(0,1fr)_680px]'
          : 'block'
      }
    >
      {/* Left: Compact Two-Lane Recommendation Board */}
      <div className="flex min-w-0 flex-col rounded-xl border border-line bg-surface p-3.5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <h2 className="flex items-center gap-1.5 text-sm font-semibold text-ink">
              <Sparkles className="h-4 w-4 shrink-0 text-primary" />
              Recommendation Board
            </h2>
            <p className="mt-0.5 text-[11px] text-ink-subtle">
              Urgent goals stay separate from gentle nudges
              {board.updated_at ? ` · Updated ${formatRelativeDate(board.updated_at)}` : ''}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              disabled={refreshing}
              onClick={() => void handleRefresh()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition hover:bg-surface-subtle disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} />
              Refresh Board
            </button>

            <button
              type="button"
              onClick={() => setChatOpen((prev) => !prev)}
              className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium transition ${
                chatOpen
                  ? 'border border-line bg-surface-muted text-ink-secondary hover:bg-surface-strong'
                  : 'bg-primary-solid text-on-accent hover:bg-primary-solid-hover'
              }`}
            >
              <MessageSquare className="h-3.5 w-3.5" />
              {chatOpen ? 'Hide Coach' : 'Ask Coach'}
            </button>
          </div>
        </div>

        {errorMsg && (
          <div className="mt-3">
            <FeedbackBanner tone="error" message={errorMsg} onDismiss={() => setErrorMsg(null)} />
          </div>
        )}

        {/* Editable Coach Note */}
        <div className="mt-3 rounded-lg bg-surface-subtle px-3 py-1.5 text-xs text-ink-secondary">
          {editingNote ? (
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <input
                type="text"
                value={noteDraft}
                onChange={(e) => setNoteDraft(e.target.value)}
                placeholder="Write a focus note for today…"
                className="flex-1 rounded-md border border-line-strong bg-surface px-2.5 py-1 text-xs text-ink focus:border-primary-line-emphasis focus:outline-none"
              />
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={saving}
                  onClick={() =>
                    void persistBoard({
                      priority_items: board.priority_items,
                      nudge_items: board.nudge_items,
                      coach_note: noteDraft,
                    })
                  }
                  className="rounded-md bg-primary-solid px-2 py-1 text-[11px] font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
                >
                  Save Note
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setNoteDraft(board.coach_note)
                    setEditingNote(false)
                  }}
                  className="rounded-md border border-line-strong bg-surface px-2 py-1 text-[11px] text-ink-muted hover:bg-surface-muted"
                >
                  Cancel
                </button>
              </div>
            </div>
          ) : (
            <div className="flex items-center justify-between gap-2">
              <p className="min-w-0 flex-1 truncate text-ink-muted">
                {board.coach_note || 'Click Refresh Board or chat with the coach to plan your focus.'}
              </p>
              <button
                type="button"
                onClick={() => {
                  setNoteDraft(board.coach_note)
                  setEditingNote(true)
                }}
                aria-label="Edit coach note"
                className="shrink-0 rounded p-1 text-ink-faint hover:bg-surface-strong hover:text-ink-secondary"
              >
                <Pencil className="h-3 w-3" />
              </button>
            </div>
          )}
        </div>

        {/* Two-Lane Cards (stacked compactly beside chat, 2-column when chat hidden) */}
        <div className={chatOpen ? 'mt-3 flex-1 space-y-2.5' : 'mt-4 grid gap-4 md:grid-cols-2'}>
          <div
            data-testid="lane-priority"
            className="rounded-lg border border-danger-line/70 bg-danger-soft/30 p-2.5"
          >
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <h3 className="flex items-center gap-1.5 text-xs font-semibold text-danger-text-darkest">
                <Flame className="h-3.5 w-3.5 text-danger-text" />
                Priority / Must-Do
              </h3>
              <span className="rounded-full bg-danger-soft-hover px-1.5 py-0.5 text-[10px] font-semibold text-danger-text-deep">
                {board.priority_items.length}
              </span>
            </div>
            {renderLaneItems(
              'priority',
              board.priority_items,
              'No urgent items queued. Refresh Board to scan deadlines and due reviews.',
            )}
          </div>

          <div
            data-testid="lane-nudge"
            className="rounded-lg border border-success-line/70 bg-success-soft/30 p-2.5"
          >
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <h3 className="flex items-center gap-1.5 text-xs font-semibold text-success-text-darkest">
                <Coffee className="h-3.5 w-3.5 text-success-text" />
                Been a While / Gentle Nudge
              </h3>
              <span className="rounded-full bg-success-soft-hover px-1.5 py-0.5 text-[10px] font-semibold text-success-text-deep">
                {board.nudge_items.length}
              </span>
            </div>
            {renderLaneItems(
              'nudge',
              board.nudge_items,
              'All lower-urgency and hobby Subjects are within cadence.',
            )}
          </div>
        </div>
      </div>

      {/* Right: Comfortable Sessions-style Coach Chat Pane */}
      {chatOpen && (
        <aside
          data-testid="coach-chat-pane"
          aria-label="Coach Chat"
          className="flex h-[660px] min-w-0 flex-col overflow-hidden rounded-xl border border-line bg-surface shadow-xs lg:h-[calc(100dvh-10rem)] lg:min-h-[640px] lg:max-h-[780px] lg:sticky lg:top-4"
        >
          {/* Chat Header */}
          <div className="flex items-center justify-between gap-2 border-b border-line bg-surface px-4 py-3">
            <div className="flex min-w-0 items-center gap-2.5">
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary-soft text-primary">
                <Sparkles className="h-4 w-4" />
              </span>
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold text-ink">Coach</p>
                <p className="truncate text-xs text-ink-subtle">Live board planner</p>
              </div>
            </div>

            <div className="flex shrink-0 items-center gap-1.5">
              <button
                type="button"
                disabled={streaming || resetting}
                onClick={() => void handleResetChat()}
                aria-label="New coach chat"
                title="Start a fresh coach conversation"
                className="inline-flex items-center gap-1 rounded-lg border border-line bg-surface px-2.5 py-1 text-xs font-medium text-ink-muted transition hover:bg-surface-subtle hover:text-ink disabled:opacity-40"
              >
                <RotateCcw className={`h-3.5 w-3.5 ${resetting ? 'animate-spin' : ''}`} />
                Fresh
              </button>
              <button
                type="button"
                onClick={() => setChatOpen(false)}
                aria-label="Close coach panel"
                className="rounded-lg p-1.5 text-ink-faint transition hover:bg-surface-muted hover:text-ink-secondary"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          </div>

          {/* Model Picker Subbar */}
          <div className="flex items-center justify-between gap-2 border-b border-line-subtle bg-surface-subtle/70 px-4 py-2">
            <span className="text-xs text-ink-subtle">Model</span>
            <ModelPickerPopover
              providers={providers}
              providersVersion={providersVersion}
              selectedProviderId={selectedProviderId}
              selectedModelId={selectedModelId}
              disabled={streaming}
              onSelect={(pid, mid) => {
                setSelectedProviderId(pid)
                setSelectedModelId(mid)
              }}
              onOpenSettings={onOpenSettings ? () => onOpenSettings('providers') : undefined}
            />
          </div>

          {/* Dotted Transcript Area (matches SessionChatView) */}
          <div
            ref={transcriptRef}
            className="min-h-0 flex-1 space-y-3 overflow-x-hidden overflow-y-auto px-4 py-3.5"
            style={{
              backgroundImage: 'radial-gradient(var(--wb-dot-grid) 1px, transparent 1px)',
              backgroundSize: '18px 18px',
            }}
          >
            {messages.length === 0 && !streaming && !pendingInterrupt && (
              <div className="flex h-full flex-col items-center justify-center px-4 text-center">
                <span className="flex h-10 w-10 items-center justify-center rounded-full bg-surface-muted text-ink-faint">
                  <MessageSquare className="h-5 w-5" />
                </span>
                <p className="mt-3 text-sm font-medium text-ink-secondary">
                  Plan today with your coach
                </p>
                <p className="mt-1 max-w-[300px] text-xs leading-relaxed text-ink-subtle">
                  Share a deadline, energy level, or constraint (e.g., “Interview in 3 days, keep today light”) to reshape your active board.
                </p>
              </div>
            )}

            {messages.map((msg) => {
              if (msg.role === 'event') {
                return <BoardDecisionEvent key={msg.id} msg={msg} />
              }
              if (msg.role === 'user') {
                return (
                  <div key={msg.id} className="flex justify-end">
                    <div className="max-w-[85%] rounded-2xl rounded-tr-sm bg-primary-solid px-4 py-2.5 text-sm leading-relaxed text-on-accent shadow-xs">
                      <p className="whitespace-pre-wrap">{msg.content}</p>
                    </div>
                  </div>
                )
              }
              return (
                <div key={msg.id} className="flex min-w-0 justify-start">
                  <div className="w-full min-w-0 max-w-[94%] space-y-2 overflow-hidden rounded-2xl rounded-tl-sm border border-line/80 bg-surface px-4 py-3 shadow-xs">
                    <AgentWorkTrace
                      active={false}
                      thinking={msg.thinking}
                      toolCalls={msg.tool_calls}
                      durationMs={msg.duration_ms}
                    />
                    <div className="markdown-body text-sm">
                      <ReactMarkdown>{msg.content}</ReactMarkdown>
                    </div>
                  </div>
                </div>
              )
            })}

            {streaming && (
              <div className="flex min-w-0 justify-start">
                <div className="w-full min-w-0 max-w-[94%] space-y-2 overflow-hidden rounded-2xl rounded-tl-sm border border-line/80 bg-surface px-4 py-3 shadow-xs">
                  <AgentWorkTrace
                    active
                    thinking={liveThinking}
                    toolCalls={liveToolCalls}
                    startedAt={liveStartedAt}
                  />
                  {streamingText && (
                    <div className="markdown-body text-sm">
                      <ReactMarkdown>{streamingText}</ReactMarkdown>
                    </div>
                  )}
                </div>
              </div>
            )}

            {progress && <ProgressList snapshot={progress} title="Coach progress" announce />}
            {canResume && !streaming && (
              <button type="button" className="text-sm font-medium text-primary"
                onClick={() => void runCoachStream('resume', { resume_checkpoint: true })}>
                Resume Coach turn
              </button>
            )}
            {pendingInterrupt && isRecommendationBoardUpdate(pendingInterrupt.payload) && (
              <BoardUpdateReviewCard
                payload={pendingInterrupt.payload}
                busy={streaming}
                onApprove={(val) => void runCoachStream('resume', { value: val })}
                onDismiss={() => void runCoachStream('resume', { value: { decision: 'reject' } })}
              />
            )}
          </div>

          {/* Composer Footer */}
          <form
            onSubmit={handleSendMessage}
            className="flex items-center gap-2 border-t border-line bg-surface px-3.5 py-3"
          >
            <input
              type="text"
              value={chatInput}
              disabled={streaming || Boolean(pendingInterrupt) || canResume}
              onChange={(e) => setChatInput(e.target.value)}
              placeholder="Tell the coach about deadlines or energy level…"
              className="min-w-0 flex-1 rounded-lg border border-line bg-surface-subtle px-3.5 py-2.5 text-sm text-ink placeholder:text-ink-subtle focus:border-primary-line-emphasis focus:bg-surface focus:outline-none disabled:bg-surface-muted"
            />
            <button
              type="submit"
              disabled={streaming || Boolean(pendingInterrupt) || canResume || !chatInput.trim()}
              aria-label="Send"
              className="inline-flex shrink-0 items-center justify-center rounded-lg bg-primary-solid p-2.5 text-on-accent transition hover:bg-primary-solid-hover disabled:opacity-40"
            >
              <Send className="h-4 w-4" />
            </button>
          </form>
        </aside>
      )}
    </section>
  )
}
