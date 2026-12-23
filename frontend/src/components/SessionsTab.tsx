import { useEffect, useState } from 'react'
import {
  BookOpen,
  FileCode2,
  FlaskConical,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Square,
} from 'lucide-react'
import { ApiError, api, getErrorMessage } from '../api/client'
import type {
  ReadinessResult,
  ResearchBatchContext,
  SessionSummaryOut,
} from '../api/runtimeTypes'
import type {
  LessonPageResponse,
  SessionResponse,
  SubjectResponse,
} from '../api/types'
import { formatDateTime, isEmptySession, splitCommaList, statusBadgeClass } from '../lib/format'
import { navigate } from '../lib/router'
import { useVisualArtifacts } from '../hooks/useVisualArtifacts'
import { PackMissingBanner } from './PackMissingBanner'
import { SessionActiveTime } from './SessionActiveTime'
import { SessionChatView } from './SessionChatView'
import { VisualArtifactSelect } from './VisualArtifactSelect'
import { FeedbackBanner } from './ui/FeedbackBanner'

function ModeAvatar({ mode }: { mode: string }) {
  const m = mode.toLowerCase()
  if (m === 'research') {
    return (
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-violet-100 text-violet-700">
        <FlaskConical className="h-4 w-4" />
      </span>
    )
  }
  if (m === 'learn') {
    return (
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-indigo-100 text-indigo-700">
        <BookOpen className="h-4 w-4" />
      </span>
    )
  }
  if (m === 'revise') {
    return (
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-amber-100 text-amber-700">
        <RefreshCw className="h-4 w-4" />
      </span>
    )
  }
  if (m === 'visualize') {
    return (
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-sky-100 text-sky-700">
        <FileCode2 className="h-4 w-4" />
      </span>
    )
  }
  return (
    <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-emerald-100 text-emerald-700">
      <MessageSquare className="h-4 w-4" />
    </span>
  )
}

function formatShortTime(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const now = new Date()
  const sameDay =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate()
  return sameDay
    ? d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
    : d.toLocaleDateString([], { month: 'short', day: 'numeric' })
}

interface SessionsTabProps {
  subject: SubjectResponse
  sessions: SessionResponse[]
  providersVersion?: number
  focusSessionId?: string | null
  researchContextBySession?: Record<string, ResearchBatchContext>
  onOpenSettings?: (tab?: 'providers' | 'search') => void
  onSessionUpdated?: (session: SessionResponse) => void
  onRefreshSessions?: () => Promise<void> | void
  onLaunchResearchBatch?: (ctx: ResearchBatchContext) => Promise<void> | void
  onRefresh: () => Promise<void>
}

export function SessionsTab({
  subject,
  sessions,
  providersVersion,
  focusSessionId = null,
  researchContextBySession = {},
  onOpenSettings,
  onSessionUpdated,
  onRefreshSessions,
  onLaunchResearchBatch,
  onRefresh,
}: SessionsTabProps) {
  const [mode, setMode] = useState('learn')
  const [targetsText, setTargetsText] = useState('')
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(focusSessionId)
  const [sidebarOpen, setSidebarOpen] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [closedSummary, setClosedSummary] = useState<SessionSummaryOut | null>(null)
  const [closedLessonPages, setClosedLessonPages] = useState<LessonPageResponse[]>([])
  const [blockedReadiness, setBlockedReadiness] = useState<ReadinessResult | null>(null)
  const [visualArtifactQuery, setVisualArtifactQuery] = useState('')
  const [visualArtifactId, setVisualArtifactId] = useState('')
  const [visualArtifactBySession, setVisualArtifactBySession] = useState<
    Record<string, string | null>
  >({})
  const { artifacts: visualArtifacts } = useVisualArtifacts(
    subject.id,
    mode === 'visualize',
    visualArtifactQuery,
    (err) => setError(getErrorMessage(err)),
  )

  useEffect(() => {
    if (focusSessionId) {
      setSelectedSessionId(focusSessionId)
    }
  }, [focusSessionId])

  const nonEmptySessions = sessions.filter((s) => !isEmptySession(s))
  const visibleSessions = sessions.filter(
    (s) => !isEmptySession(s) || s.id === selectedSessionId,
  )

  const selectedSession =
    visibleSessions.find((s) => s.id === selectedSessionId) ??
    visibleSessions.find((s) => s.is_running || s.status === 'active' || s.status === 'paused') ??
    visibleSessions[0] ??
    null

  const handleStart = async (e: React.FormEvent) => {
    e.preventDefault()
    const targets = splitCommaList(targetsText)
    if (mode === 'visualize' && targets.length === 0) {
      setError('Select at least one target subtopic before starting Visual Lab.')
      return
    }
    setBusy(true)
    setError(null)
    setBlockedReadiness(null)
    try {
      const created = await api.sessions.create({
        subject_id: subject.id,
        mode: mode.trim() || 'study',
        targets,
      })
      setVisualArtifactBySession((prev) => ({
        ...prev,
        [created.id]: mode === 'visualize' && visualArtifactId ? visualArtifactId : null,
      }))
      setTargetsText('')
      setSelectedSessionId(created.id)
      await onRefresh()
    } catch (err) {
      if (err instanceof ApiError && err.code === 'pack_missing' && err.readiness) {
        setBlockedReadiness(err.readiness)
      } else {
        setError(getErrorMessage(err))
      }
    } finally {
      setBusy(false)
    }
  }

  const handleAction = async (
    sessionId: string,
    action: 'pause' | 'resume' | 'close',
  ) => {
    setBusy(true)
    setError(null)
    setClosedSummary(null)
    setClosedLessonPages([])
    try {
      if (action === 'pause') await api.sessions.pause(sessionId)
      else if (action === 'resume') await api.sessions.resume(sessionId)
      else {
        const closed = await api.sessions.close(sessionId)
        if (closed.session_summary) {
          setClosedSummary(closed.session_summary)
        }
        if (closed.lesson_pages && closed.lesson_pages.length > 0) {
          setClosedLessonPages(closed.lesson_pages)
        }
      }
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-3">
      {error && (
        <FeedbackBanner tone="error" message={error} onDismiss={() => setError(null)} />
      )}

      {closedSummary && (
        <FeedbackBanner
          tone="success"
          message={`Session closed — ${closedSummary.summary_text}`}
          onDismiss={() => setClosedSummary(null)}
        />
      )}

      {closedLessonPages.length > 0 && (
        <FeedbackBanner
          tone="info"
          message={`Lesson Page generated for ${
            closedLessonPages[0].subtopic_title || closedLessonPages[0].subtopic_id
          }.`}
          action={
            <button
              type="button"
              onClick={() =>
                navigate({
                  view: 'subject',
                  subjectId: subject.id,
                  tab: 'lessons',
                  subtopicId: closedLessonPages[0].subtopic_id,
                })
              }
              className="rounded-md border border-sky-200 bg-white px-2.5 py-1 text-xs font-medium text-sky-800 hover:bg-sky-50"
            >
              View Lesson Page
            </button>
          }
          onDismiss={() => setClosedLessonPages([])}
        />
      )}

      {blockedReadiness && (
        <PackMissingBanner
          readiness={blockedReadiness}
          title="Cannot start learn session: Knowledge Pack missing"
          testId="session-pack-missing-prompt"
          onLaunchResearch={
            onLaunchResearchBatch ? (ctx) => void onLaunchResearchBatch(ctx) : undefined
          }
          onDismiss={() => setBlockedReadiness(null)}
        />
      )}

      {/* WhatsApp-style split layout: session list sidebar on left, chat pane on right */}
      <div className="flex w-full min-w-0 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm md:h-[calc(100dvh-16rem)] md:min-h-[460px] md:max-h-[760px] md:flex-row">
        {/* Left Sidebar */}
        {sidebarOpen && (
          <aside
            aria-label="Study sessions list"
            className="flex max-h-[260px] w-full shrink-0 flex-col border-b border-slate-200 bg-white md:max-h-none md:w-[270px] md:border-r md:border-b-0 lg:w-[310px]"
          >
            {/* Sidebar Header */}
            <div className="flex shrink-0 items-center justify-between gap-2 border-b border-slate-200 bg-slate-50/90 px-3 py-2.5">
              <div className="min-w-0">
                <h2 className="truncate text-sm font-semibold text-slate-900">Study Sessions</h2>
                <p className="truncate text-[11px] text-slate-500">
                  {nonEmptySessions.length} session{nonEmptySessions.length === 1 ? '' : 's'} · {subject.title}
                </p>
              </div>
              <button
                type="button"
                aria-label="Hide sessions sidebar"
                title="Hide sessions sidebar"
                onClick={() => setSidebarOpen(false)}
                className="shrink-0 rounded-md p-1 text-slate-500 transition hover:bg-slate-200/70 hover:text-slate-800"
              >
                <PanelLeftClose className="h-4 w-4" />
              </button>
            </div>

            {/* Compact New Session Form */}
            <form
              onSubmit={(e) => void handleStart(e)}
              className="shrink-0 space-y-1.5 border-b border-slate-200 bg-white p-2.5"
            >
              <div className="flex items-center gap-1.5">
                <select
                  aria-label="Session mode"
                  value={mode}
                  onChange={(e) => setMode(e.target.value)}
                  className="rounded-lg border border-slate-300 bg-slate-50 px-2 py-1 text-xs font-medium text-slate-800 focus:border-indigo-500 focus:bg-white focus:outline-none"
                >
                  <option value="learn">learn</option>
                  <option value="research">research</option>
                  <option value="revise">revise</option>
                  <option value="interview">interview</option>
                  <option value="study">study</option>
                  <option value="visualize">visualize (Visual Lab)</option>
                </select>
                <button
                  type="submit"
                  disabled={
                    busy ||
                    (mode === 'visualize' && splitCommaList(targetsText).length === 0)
                  }
                  className="inline-flex flex-1 items-center justify-center gap-1 rounded-lg bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
                >
                  <Plus className="h-3.5 w-3.5" />
                  Start Session
                </button>
              </div>
              <input
                type="text"
                value={targetsText}
                onChange={(e) => setTargetsText(e.target.value)}
                placeholder={
                  mode === 'visualize'
                    ? 'Targets (comma-separated, required)'
                    : 'Targets (comma-separated)'
                }
                className="w-full rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs text-slate-800 placeholder:text-slate-400 focus:border-indigo-500 focus:bg-white focus:outline-none"
              />
              {mode === 'visualize' && (
                <div className="space-y-1 rounded-lg border border-sky-200 bg-sky-50/60 p-2">
                  <label
                    htmlFor="visual-lab-artifact-select"
                    className="block text-[10px] font-semibold uppercase tracking-wide text-sky-800"
                  >
                    Visual Lab
                  </label>
                  <input
                    type="search"
                    aria-label="Search visual artifacts"
                    placeholder="Search title or description"
                    value={visualArtifactQuery}
                    onChange={(e) => setVisualArtifactQuery(e.target.value)}
                    className="w-full rounded-md border border-sky-300 bg-white px-2 py-1 text-[11px] text-slate-800 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none"
                  />
                  <VisualArtifactSelect
                    id="visual-lab-artifact-select"
                    ariaLabel="Visual Lab artifact to update"
                    artifactId={visualArtifactId}
                    artifacts={visualArtifacts}
                    onChange={setVisualArtifactId}
                    className="w-full rounded-md border border-sky-300 bg-white px-2 py-1 text-[11px] text-slate-800 focus:border-sky-500 focus:outline-none"
                  />
                  <p className="text-[10px] text-sky-900/80">
                    Generate a new interactive Visual Artifact or iterate on an existing one.
                  </p>
                </div>
              )}
            </form>

            {/* Scrollable Session Chats List */}
            <div className="min-h-0 flex-1 divide-y divide-slate-100 overflow-y-auto">
              {visibleSessions.length === 0 ? (
                <div className="px-4 py-8 text-center text-xs text-slate-500">
                  No sessions recorded for this Subject yet. Start one above to begin chatting.
                </div>
              ) : (
                visibleSessions.map((session) => {
                  const isSelected = selectedSession?.id === session.id
                  const targetsSummary =
                    session.targets.length > 0 ? session.targets.join(', ') : session.id
                  return (
                    <div
                      key={session.id}
                      data-testid={`session-row-${session.id}`}
                      className={`border-l-[3px] px-3 py-2.5 transition-colors ${
                        isSelected
                          ? 'border-l-indigo-600 bg-indigo-50/60'
                          : 'border-l-transparent bg-white hover:bg-slate-50'
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => setSelectedSessionId(session.id)}
                        className="flex w-full min-w-0 items-start gap-2.5 text-left"
                      >
                        <ModeAvatar mode={session.mode} />
                        <div className="min-w-0 flex-1 space-y-0.5">
                          <div className="flex items-center justify-between gap-2">
                            <span className="truncate text-sm font-semibold capitalize text-slate-900">
                              {session.mode}
                            </span>
                            <span
                              title={formatDateTime(session.started_at)}
                              className="shrink-0 text-[10px] text-slate-400"
                            >
                              {formatShortTime(session.started_at)}
                            </span>
                          </div>
                          <p
                            title={targetsSummary}
                            className="truncate font-mono text-[11px] text-slate-500"
                          >
                            {targetsSummary}
                          </p>
                          <div className="flex items-center justify-between gap-1.5 pt-0.5">
                            <div className="flex min-w-0 items-center gap-1.5">
                              {session.is_running ? (
                                <span
                                  data-testid={`session-status-${session.id}`}
                                  className="inline-flex max-w-full items-center gap-1 truncate rounded-full bg-indigo-100 px-2 py-0.5 text-[10px] font-medium text-indigo-800"
                                >
                                  <span className="h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-indigo-600" />
                                  <span className="truncate">
                                    {session.active_stage
                                      ? `Running · ${session.active_stage}`
                                      : 'Running'}
                                  </span>
                                </span>
                              ) : (
                                <span
                                  data-testid={`session-status-${session.id}`}
                                  className={`inline-flex shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium capitalize ${statusBadgeClass(
                                    session.status,
                                  )}`}
                                >
                                  {session.status}
                                </span>
                              )}
                              <SessionActiveTime
                                session={session}
                                testId={`session-duration-${session.id}`}
                                className="rounded-full bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600"
                              />
                            </div>
                            <span className="min-w-0 truncate font-mono text-[10px] text-slate-400">
                              {session.id}
                            </span>
                          </div>
                        </div>
                      </button>

                      {/* Compact Session Controls */}
                      {session.status !== 'closed' && (
                        <div className="mt-1.5 flex items-center justify-end gap-1.5 pl-[48px]">
                          {session.status === 'active' && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void handleAction(session.id, 'pause')}
                              className="inline-flex items-center gap-1 rounded-md border border-amber-200 bg-white px-2 py-0.5 text-[11px] font-medium text-amber-800 hover:bg-amber-50 disabled:opacity-50"
                            >
                              <Pause className="h-3 w-3" />
                              Pause
                            </button>
                          )}
                          {session.status === 'paused' && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void handleAction(session.id, 'resume')}
                              className="inline-flex items-center gap-1 rounded-md border border-emerald-200 bg-white px-2 py-0.5 text-[11px] font-medium text-emerald-800 hover:bg-emerald-50 disabled:opacity-50"
                            >
                              <Play className="h-3 w-3" />
                              Resume
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void handleAction(session.id, 'close')}
                            className="inline-flex items-center gap-1 rounded-md border border-rose-200 bg-white px-2 py-0.5 text-[11px] font-medium text-rose-800 hover:bg-rose-50 disabled:opacity-50"
                          >
                            <Square className="h-3 w-3" />
                            Close
                          </button>
                        </div>
                      )}
                    </div>
                  )
                })
              )}
            </div>
          </aside>
        )}

        {/* Right Chat Pane */}
        <main className="flex min-h-0 min-w-0 max-w-full flex-1 flex-col overflow-hidden bg-[#eef2f6]">
          {selectedSession ? (
            <SessionChatView
              key={selectedSession.id}
              session={selectedSession}
              fullHeight
              headerLeading={
                !sidebarOpen ? (
                  <button
                    type="button"
                    aria-label="Show sessions sidebar"
                    title="Show sessions sidebar"
                    onClick={() => setSidebarOpen(true)}
                    className="inline-flex shrink-0 items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                  >
                    <PanelLeftOpen className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">Sessions</span>
                  </button>
                ) : undefined
              }
              providersVersion={providersVersion}
              initialResearchContext={researchContextBySession[selectedSession.id] ?? null}
              visualLabArtifactId={
                selectedSession.mode === 'visualize'
                  ? visualArtifactBySession[selectedSession.id] ?? null
                  : null
              }
              onOpenSettings={onOpenSettings}
              onSessionUpdated={onSessionUpdated}
              onRefreshSessions={onRefreshSessions ?? onRefresh}
              onResearchApproved={onRefresh}
            />
          ) : (
            <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
              {!sidebarOpen && (
                <button
                  type="button"
                  onClick={() => setSidebarOpen(true)}
                  className="mb-4 inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 shadow-xs hover:bg-slate-50"
                >
                  <PanelLeftOpen className="h-4 w-4" />
                  Show Sessions
                </button>
              )}
              <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-full bg-white text-slate-400 shadow-xs ring-1 ring-slate-200">
                <MessageSquare className="h-5 w-5" />
              </div>
              <p className="text-sm font-medium text-slate-700">No session selected</p>
              <p className="mt-1 max-w-xs text-xs text-slate-500">
                Choose a study session on the left or start a new one to open the chat here.
              </p>
            </div>
          )}
        </main>
      </div>
    </div>
  )
}
