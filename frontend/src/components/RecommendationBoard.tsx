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
  Send,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import { ApiError, api, getErrorMessage } from '../api/client'
import {
  isRecommendationBoardUpdate,
  type CoachHistoryMessage,
  type PendingInterrupt,
  type ProviderOut,
  type RecommendationBoard,
  type RecommendationBoardItem,
  type RecommendationBoardUpdatePayload,
} from '../api/runtimeTypes'
import { resumeCoach, streamCoach } from '../api/sse'
import { formatRelativeDate, urgencyBadgeClass } from '../lib/format'
import { navigate } from '../lib/router'
import { ModelPickerPopover } from './ModelPickerPopover'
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

  const removePriority = (id: string) => {
    setPriority((prev) => prev.filter((item) => item.id !== id))
    setEdited(true)
  }
  const removeNudge = (id: string) => {
    setNudge((prev) => prev.filter((item) => item.id !== id))
    setEdited(true)
  }

  return (
    <div
      data-testid="board-update-card"
      className="rounded-xl border border-indigo-200 bg-indigo-50/60 p-4 shadow-xs"
    >
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="flex items-center gap-1.5 text-sm font-semibold text-indigo-950">
            <Sparkles className="h-4 w-4 text-indigo-600" />
            Proposed Recommendation Board Update
          </p>
          {payload.reason && (
            <p className="mt-1 text-xs text-indigo-900/80">{payload.reason}</p>
          )}
        </div>
      </div>

      <div className="mt-3 space-y-3">
        <div>
          <label className="block text-xs font-medium text-slate-700" htmlFor="proposed-coach-note">
            Coach note
          </label>
          <input
            id="proposed-coach-note"
            type="text"
            value={note}
            onChange={(e) => {
              setNote(e.target.value)
              setEdited(true)
            }}
            className="mt-1 w-full rounded-lg border border-indigo-200 bg-white px-2.5 py-1.5 text-sm text-slate-900 focus:border-indigo-400 focus:outline-none"
          />
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div className="rounded-lg border border-rose-200 bg-white p-2.5">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-rose-700">
              Priority / Must-Do ({priority.length})
            </p>
            {priority.length === 0 ? (
              <p className="mt-1.5 text-xs text-slate-400">No priority items</p>
            ) : (
              <ul className="mt-1.5 space-y-1.5">
                {priority.map((item) => (
                  <li
                    key={item.id}
                    className="flex items-start justify-between gap-2 rounded-md bg-rose-50/50 px-2 py-1.5 text-xs"
                  >
                    <div className="min-w-0">
                      <p className="font-medium text-slate-900">{item.title}</p>
                      <p className="text-[11px] text-slate-500">{item.subject_title}</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => removePriority(item.id)}
                      aria-label={`Remove proposed ${item.title}`}
                      className="shrink-0 rounded p-0.5 text-slate-400 hover:bg-white hover:text-rose-600"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="rounded-lg border border-emerald-200 bg-white p-2.5">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-emerald-700">
              Been a While / Gentle Nudge ({nudge.length})
            </p>
            {nudge.length === 0 ? (
              <p className="mt-1.5 text-xs text-slate-400">No nudge items</p>
            ) : (
              <ul className="mt-1.5 space-y-1.5">
                {nudge.map((item) => (
                  <li
                    key={item.id}
                    className="flex items-start justify-between gap-2 rounded-md bg-emerald-50/50 px-2 py-1.5 text-xs"
                  >
                    <div className="min-w-0">
                      <p className="font-medium text-slate-900">{item.title}</p>
                      <p className="text-[11px] text-slate-500">{item.subject_title}</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => removeNudge(item.id)}
                      aria-label={`Remove proposed ${item.title}`}
                      className="shrink-0 rounded p-0.5 text-slate-400 hover:bg-white hover:text-rose-600"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
          <button
            type="button"
            disabled={busy}
            onClick={onDismiss}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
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
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-50"
          >
            <Check className="h-3.5 w-3.5" />
            {edited ? 'Apply Edited' : 'Approve Changes'}
          </button>
        </div>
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
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [editingNote, setEditingNote] = useState(false)
  const [noteDraft, setNoteDraft] = useState('')

  // Coach chat state
  const [chatOpen, setChatOpen] = useState(false)
  const [messages, setMessages] = useState<CoachHistoryMessage[]>([])
  const [pendingInterrupt, setPendingInterrupt] = useState<PendingInterrupt | null>(null)
  const [streamingText, setStreamingText] = useState('')
  const [activeToolName, setActiveToolName] = useState<string | null>(null)
  const [streaming, setStreaming] = useState(false)
  const [chatInput, setChatInput] = useState('')
  const [providers, setProviders] = useState<ProviderOut[]>([])
  const [selectedProviderId, setSelectedProviderId] = useState<string | null>(null)
  const [selectedModelId, setSelectedModelId] = useState<string | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  const loadBoard = useCallback(async (signal?: AbortSignal) => {
    setLoading(true)
    try {
      const data = await api.coach.getBoard(signal)
      if (signal?.aborted) return
      setBoard(data.board)
      setNoteDraft(data.board.coach_note)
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
  }, [])

  const loadHistoryAndProviders = useCallback(async (signal?: AbortSignal) => {
    try {
      const [hist, provList] = await Promise.all([
        api.coach.getHistory(signal).catch(() => null),
        api.providers.list(signal).catch(() => [] as ProviderOut[]),
      ])
      if (signal?.aborted) return
      if (hist) {
        setMessages(hist.messages)
        setPendingInterrupt(hist.pending_interrupt)
        if (hist.has_pending_interrupt) setChatOpen(true)
      }
      setProviders(provList)
      const enabled = provList.filter((p) => p.is_enabled)
      if (enabled.length > 0) {
        setSelectedProviderId((prev) => prev ?? enabled[0].id)
        setSelectedModelId((prev) => prev ?? enabled[0].default_model ?? null)
      }
    } catch {
      // Keep UI calm when coach history/providers are unavailable.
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

  const persistBoard = async (next: {
    priority_items: RecommendationBoardItem[]
    nudge_items: RecommendationBoardItem[]
    coach_note: string
  }) => {
    setSaving(true)
    setErrorMsg(null)
    try {
      const res = await api.coach.updateBoard(next)
      setBoard(res.board)
      setNoteDraft(res.board.coach_note)
      setEditingNote(false)
    } catch (err) {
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
      setBoard(res.board)
      setNoteDraft(res.board.coach_note)
    } catch (err) {
      setErrorMsg(getErrorMessage(err))
    } finally {
      setRefreshing(false)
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

  const runCoachStream = async (
    kind: 'stream' | 'resume',
    payload: { message?: string; value?: unknown },
  ) => {
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    setStreaming(true)
    setStreamingText('')
    setActiveToolName(null)
    setErrorMsg(null)

    let accText = ''
    const handlers = {
      onEvent: (event: Parameters<Parameters<typeof streamCoach>[1]['onEvent']>[0]) => {
        if (event.type === 'tool:start') {
          setActiveToolName(event.data.name)
        } else if (event.type === 'tool:end') {
          setActiveToolName(null)
        } else if (event.type === 'token') {
          accText += event.data.text
          setStreamingText(accText)
        } else if (event.type === 'interrupt') {
          setPendingInterrupt(event.data)
          setChatOpen(true)
        } else if (event.type === 'final') {
          setBoard(event.data.board)
          setNoteDraft(event.data.board.coach_note)
        } else if (event.type === 'error') {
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
            provider_id: selectedProviderId,
            model_id: selectedModelId,
          },
          handlers,
          controller.signal,
        )
      }
      if (accText.trim()) {
        setMessages((prev) => [
          ...prev,
          { id: `coach-ai-${Date.now()}`, role: 'assistant', content: accText.trim() },
        ])
      }
      setStreamingText('')
    } catch (err) {
      if (!controller.signal.aborted) {
        setErrorMsg(getErrorMessage(err))
      }
    } finally {
      if (abortRef.current === controller) abortRef.current = null
      setStreaming(false)
      setActiveToolName(null)
    }
  }

  const handleSendMessage = (e: React.FormEvent) => {
    e.preventDefault()
    const trimmed = chatInput.trim()
    if (!trimmed || streaming || pendingInterrupt) return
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
      return <p className="py-4 text-xs text-slate-400">Loading recommendations…</p>
    }
    if (items.length === 0) {
      return (
        <p className="rounded-lg border border-dashed border-slate-200 bg-white/60 px-3 py-4 text-center text-xs text-slate-500">
          {emptyText}
        </p>
      )
    }
    return (
      <ul className="space-y-2.5">
        {items.map((item, idx) => (
          <li
            key={item.id}
            className="rounded-lg border border-slate-200 bg-white p-3 shadow-xs transition hover:border-slate-300"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-700">
                    {item.subject_title}
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                      lane === 'priority'
                        ? urgencyBadgeClass(item.urgency)
                        : 'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-200'
                    }`}
                  >
                    {actionLabel(item.action)}
                  </span>
                  {item.estimated_minutes != null && (
                    <span className="inline-flex items-center gap-0.5 text-[11px] text-slate-500">
                      <Clock className="h-3 w-3" />
                      {item.estimated_minutes}m
                    </span>
                  )}
                </div>
                <p className="mt-1.5 text-sm font-medium text-slate-900">{item.title}</p>
                {item.reason && <p className="mt-0.5 text-xs text-slate-500">{item.reason}</p>}
              </div>

              <div className="flex shrink-0 items-center gap-0.5">
                <button
                  type="button"
                  disabled={saving || idx === 0}
                  onClick={() => handleMoveItem(lane, idx, -1)}
                  aria-label={`Move up ${item.title}`}
                  className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-30"
                >
                  <ArrowUp className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  disabled={saving || idx === items.length - 1}
                  onClick={() => handleMoveItem(lane, idx, 1)}
                  aria-label={`Move down ${item.title}`}
                  className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-30"
                >
                  <ArrowDown className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => handleRemoveItem(lane, item.id)}
                  aria-label={`Remove ${item.title}`}
                  className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600 disabled:opacity-30"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            <div className="mt-2.5 flex justify-end border-t border-slate-100 pt-2">
              <button
                type="button"
                onClick={() => openBoardItem(item)}
                className="inline-flex items-center gap-1 text-xs font-medium text-indigo-600 hover:text-indigo-800"
              >
                Open
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            </div>
          </li>
        ))}
      </ul>
    )
  }

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
      {/* Header */}
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <h2 className="flex items-center gap-2 text-base font-semibold text-slate-900">
            <Sparkles className="h-4 w-4 text-indigo-600" />
            Recommendation Board
          </h2>
          <p className="mt-0.5 text-xs text-slate-500">
            Urgent goals stay separate from gentle nudges
            {board.updated_at ? ` · Updated ${formatRelativeDate(board.updated_at)}` : ''}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={refreshing}
            onClick={() => void handleRefresh()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} />
            Refresh Board
          </button>

          <button
            type="button"
            onClick={() => setChatOpen((prev) => !prev)}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
              chatOpen
                ? 'bg-indigo-100 text-indigo-800'
                : 'bg-indigo-600 text-white hover:bg-indigo-700'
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
      <div className="mt-3 rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-700">
        {editingNote ? (
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
            <input
              type="text"
              value={noteDraft}
              onChange={(e) => setNoteDraft(e.target.value)}
              placeholder="Write a focus note for today…"
              className="flex-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 focus:border-indigo-400 focus:outline-none"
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
                className="rounded-md bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                Save Note
              </button>
              <button
                type="button"
                onClick={() => {
                  setNoteDraft(board.coach_note)
                  setEditingNote(false)
                }}
                className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs text-slate-600 hover:bg-slate-100"
              >
                Cancel
              </button>
            </div>
          </div>
        ) : (
          <div className="flex items-center justify-between gap-2">
            <p className="min-w-0 flex-1 text-slate-600">
              {board.coach_note || 'Click Refresh Board or Ask Coach to plan your next study focus.'}
            </p>
            <button
              type="button"
              onClick={() => {
                setNoteDraft(board.coach_note)
                setEditingNote(true)
              }}
              aria-label="Edit coach note"
              className="shrink-0 rounded p-1 text-slate-400 hover:bg-slate-200 hover:text-slate-700"
            >
              <Pencil className="h-3.5 w-3.5" />
            </button>
          </div>
        )}
      </div>

      {/* Two-Lane Grid */}
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <div
          data-testid="lane-priority"
          className="rounded-xl border border-rose-200/80 bg-rose-50/40 p-3.5"
        >
          <div className="mb-3 flex items-center justify-between gap-2">
            <h3 className="flex items-center gap-1.5 text-sm font-semibold text-rose-900">
              <Flame className="h-4 w-4 text-rose-600" />
              Priority / Must-Do
            </h3>
            <span className="rounded-full bg-rose-100 px-2 py-0.5 text-xs font-semibold text-rose-800">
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
          className="rounded-xl border border-emerald-200/80 bg-emerald-50/40 p-3.5"
        >
          <div className="mb-3 flex items-center justify-between gap-2">
            <h3 className="flex items-center gap-1.5 text-sm font-semibold text-emerald-900">
              <Coffee className="h-4 w-4 text-emerald-600" />
              Been a While / Gentle Nudge
            </h3>
            <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-xs font-semibold text-emerald-800">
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

      {/* Conversational Coach Panel */}
      {chatOpen && (
        <div className="mt-4 rounded-xl border border-slate-200 bg-slate-50/70 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2.5">
            <p className="text-sm font-semibold text-slate-800">Coach Chat</p>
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

          <div className="mt-3 max-h-72 space-y-2.5 overflow-y-auto pr-1">
            {messages.length === 0 && !streaming && !pendingInterrupt && (
              <p className="text-xs text-slate-500">
                Share a deadline, energy level, or constraint (e.g., “Interview in 3 days, keep today light”) and the coach will propose an in-place update.
              </p>
            )}
            {messages.map((msg) => (
              <div
                key={msg.id}
                className={`rounded-lg px-3 py-2 text-sm ${
                  msg.role === 'user'
                    ? 'ml-auto max-w-[85%] bg-indigo-600 text-white'
                    : 'mr-auto max-w-[90%] border border-slate-200 bg-white text-slate-800'
                }`}
              >
                {msg.role === 'assistant' ? (
                  <div className="prose prose-sm max-w-none">
                    <ReactMarkdown>{msg.content}</ReactMarkdown>
                  </div>
                ) : (
                  msg.content
                )}
              </div>
            ))}
            {activeToolName && (
              <p className="text-xs italic text-slate-500">Checking study signals…</p>
            )}
            {streamingText && (
              <div className="mr-auto max-w-[90%] rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-800">
                {streamingText}
              </div>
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

          <form onSubmit={handleSendMessage} className="mt-3 flex items-center gap-2">
            <input
              type="text"
              value={chatInput}
              disabled={streaming || Boolean(pendingInterrupt)}
              onChange={(e) => setChatInput(e.target.value)}
              placeholder="Tell the coach about deadlines or energy level…"
              className="flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-400 focus:outline-none disabled:bg-slate-100"
            />
            <button
              type="submit"
              disabled={streaming || Boolean(pendingInterrupt) || !chatInput.trim()}
              aria-label="Send"
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-sm font-medium text-white transition hover:bg-indigo-700 disabled:opacity-50"
            >
              <Send className="h-4 w-4" />
              Send
            </button>
          </form>
        </div>
      )}
    </section>
  )
}
