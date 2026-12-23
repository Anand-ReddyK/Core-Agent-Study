import { useEffect, useState } from 'react'
import {
  AlertTriangle,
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
  DiagnosticsSettings,
  DiagnosticsSettingsUpdate,
  KnowledgePackStatusItem,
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
import { SessionHistoryPanel } from '../features/study_history/SessionHistoryPanel'
import { PackMissingBanner } from './PackMissingBanner'
import { SessionActiveTime } from './SessionActiveTime'
import { SessionChatView } from './SessionChatView'
import { VisualArtifactSelect } from './VisualArtifactSelect'
import { FeedbackBanner } from './ui/FeedbackBanner'

function ModeAvatar({ mode }: { mode: string }) {
  const m = mode.toLowerCase()
  if (m === 'research') {
    return (
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-secondary-soft-hover text-secondary-text">
        <FlaskConical className="h-4 w-4" />
      </span>
    )
  }
  if (m === 'learn') {
    return (
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-primary-soft-hover text-primary-strong">
        <BookOpen className="h-4 w-4" />
      </span>
    )
  }
  if (m === 'revise') {
    return (
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-warning-soft-hover text-warning-text-strong">
        <RefreshCw className="h-4 w-4" />
      </span>
    )
  }
  if (m === 'visualize') {
    return (
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-info-soft-hover text-info-text">
        <FileCode2 className="h-4 w-4" />
      </span>
    )
  }
  return (
    <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-success-soft-hover text-success-text-strong">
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
  diagnostics?: DiagnosticsSettings
  onDiagnosticsUpdate?: (
    patch: DiagnosticsSettingsUpdate,
  ) => Promise<DiagnosticsSettings> | void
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
  diagnostics,
  onDiagnosticsUpdate,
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
  const [knowledgePackStatuses, setKnowledgePackStatuses] = useState<
    Record<string, KnowledgePackStatusItem>
  >({})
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

  const needsPackStatuses = mode === 'revise' || selectedSession?.mode === 'revise'
  useEffect(() => {
    if (!needsPackStatuses) return
    let cancelled = false
    api.knowledgePacks
      .list(subject.id)
      .then((res) => {
        if (cancelled) return
        setKnowledgePackStatuses(
          Object.fromEntries(res.items.map((item) => [item.subtopic_id, item])),
        )
      })
      .catch(() => {
        // Status hints are best-effort; revise remains available if the lookup fails.
      })
    return () => {
      cancelled = true
    }
  }, [subject.id, needsPackStatuses])

  const reviseTargets =
    selectedSession?.mode === 'revise'
      ? selectedSession.targets
      : mode === 'revise'
        ? splitCommaList(targetsText)
        : []
  const staleReviseTargets = reviseTargets
    .map((subtopicId) => knowledgePackStatuses[subtopicId])
    .filter((item): item is KnowledgePackStatusItem => item?.status === 'stale')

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
      if (created.mode === 'learn' || created.mode === 'revise') {
        setTargetsText('')
        await onRefresh()
        navigate({ view: 'live', subjectId: subject.id, sessionId: created.id })
        return
      }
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
              className="rounded-md border border-info-line bg-surface px-2.5 py-1 text-xs font-medium text-info-text-strong hover:bg-info-soft"
            >
              View Lesson Page
            </button>
          }
          onDismiss={() => setClosedLessonPages([])}
        />
      )}

      {staleReviseTargets.length > 0 && (
        <div
          role="status"
          data-testid="stale-pack-revise-banner"
          className="flex items-start gap-2 rounded-xl border border-warning-line-strong bg-warning-soft p-3.5 text-xs text-warning-text-darkest"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning-text" />
          <div className="space-y-1">
            <p className="font-semibold">Stale Knowledge Pack status in Revise</p>
            <p className="text-warning-text-deep">
              {staleReviseTargets
                .map((item) => item.subtopic_title || item.subtopic_id)
                .join(', ')}{' '}
              {staleReviseTargets.length === 1 ? 'has a stale pack' : 'have stale packs'} whose
              validity expired
              {staleReviseTargets[0].valid_until ? ` on ${staleReviseTargets[0].valid_until}` : ''}.
              Revise uses this material cautiously and recommend Research to refresh it before
              relying on stale claims.
            </p>
          </div>
        </div>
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
      <div className="flex w-full min-w-0 flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-sm md:h-[calc(100dvh-16rem)] md:min-h-[460px] md:max-h-[760px] md:flex-row">
        {/* Left Sidebar */}
        {sidebarOpen && (
          <aside
            aria-label="Study sessions list"
            className="flex max-h-[260px] w-full shrink-0 flex-col border-b border-line bg-surface md:max-h-none md:w-[270px] md:border-r md:border-b-0 lg:w-[310px]"
          >
            {/* Sidebar Header */}
            <div className="flex shrink-0 items-center justify-between gap-2 border-b border-line bg-surface-subtle/90 px-3 py-2.5">
              <div className="min-w-0">
                <h2 className="truncate text-sm font-semibold text-ink">Study Sessions</h2>
                <p className="truncate text-[11px] text-ink-subtle">
                  {nonEmptySessions.length} session{nonEmptySessions.length === 1 ? '' : 's'} · {subject.title}
                </p>
              </div>
              <button
                type="button"
                aria-label="Hide sessions sidebar"
                title="Hide sessions sidebar"
                onClick={() => setSidebarOpen(false)}
                className="shrink-0 rounded-md p-1 text-ink-subtle transition hover:bg-surface-strong/70 hover:text-ink-soft"
              >
                <PanelLeftClose className="h-4 w-4" />
              </button>
            </div>

            {/* Compact New Session Form */}
            <form
              onSubmit={(e) => void handleStart(e)}
              className="shrink-0 space-y-1.5 border-b border-line bg-surface p-2.5"
            >
              <div className="flex items-center gap-1.5">
                <select
                  aria-label="Session mode"
                  value={mode}
                  onChange={(e) => setMode(e.target.value)}
                  className="rounded-lg border border-line-strong bg-surface-subtle px-2 py-1 text-xs font-medium text-ink-soft focus:border-primary-focus focus:bg-surface focus:outline-none"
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
                  className="inline-flex flex-1 items-center justify-center gap-1 rounded-lg bg-primary-solid px-2.5 py-1 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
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
                className="w-full rounded-lg border border-line bg-surface-subtle px-2.5 py-1 text-xs text-ink-soft placeholder:text-ink-subtle focus:border-primary-focus focus:bg-surface focus:outline-none"
              />
              {mode === 'visualize' && (
                <div className="space-y-1 rounded-lg border border-info-line bg-info-soft/60 p-2">
                  <label
                    htmlFor="visual-lab-artifact-select"
                    className="block text-[10px] font-semibold uppercase tracking-wide text-info-text-strong"
                  >
                    Visual Lab
                  </label>
                  <input
                    type="search"
                    aria-label="Search visual artifacts"
                    placeholder="Search title or description"
                    value={visualArtifactQuery}
                    onChange={(e) => setVisualArtifactQuery(e.target.value)}
                    className="w-full rounded-md border border-info-line-strong bg-surface px-2 py-1 text-[11px] text-ink-soft placeholder:text-ink-subtle focus:border-info-focus focus:outline-none"
                  />
                  <VisualArtifactSelect
                    id="visual-lab-artifact-select"
                    ariaLabel="Visual Lab artifact to update"
                    artifactId={visualArtifactId}
                    artifacts={visualArtifacts}
                    onChange={setVisualArtifactId}
                    className="w-full rounded-md border border-info-line-strong bg-surface px-2 py-1 text-[11px] text-ink-soft focus:border-info-focus focus:outline-none"
                  />
                  <p className="text-[10px] text-info-text-deep/80">
                    Generate a new interactive Visual Artifact or iterate on an existing one.
                  </p>
                </div>
              )}
            </form>

            {/* Scrollable Session Chats List */}
            <div className="min-h-0 flex-1 divide-y divide-line-subtle overflow-y-auto">
              {visibleSessions.length === 0 ? (
                <div className="px-4 py-8 text-center text-xs text-ink-subtle">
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
                          ? 'border-l-primary bg-primary-soft/60'
                          : 'border-l-transparent bg-surface hover:bg-surface-subtle'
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
                            <span className="truncate text-sm font-semibold capitalize text-ink">
                              {session.mode}
                            </span>
                            <span
                              title={formatDateTime(session.started_at)}
                              className="shrink-0 text-[10px] text-ink-faint"
                            >
                              {formatShortTime(session.started_at)}
                            </span>
                          </div>
                          <p
                            title={targetsSummary}
                            className="truncate font-mono text-[11px] text-ink-subtle"
                          >
                            {targetsSummary}
                          </p>
                          <div className="flex items-center justify-between gap-1.5 pt-0.5">
                            <div className="flex min-w-0 items-center gap-1.5">
                              {session.is_running ? (
                                <span
                                  data-testid={`session-status-${session.id}`}
                                  className="inline-flex max-w-full items-center gap-1 truncate rounded-full bg-primary-soft-hover px-2 py-0.5 text-[10px] font-medium text-primary-deep"
                                >
                                  <span className="h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-primary-solid" />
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
                                className="rounded-full bg-surface-muted px-1.5 py-0.5 text-[10px] font-medium text-ink-muted"
                              />
                            </div>
                            <span className="min-w-0 truncate font-mono text-[10px] text-ink-faint">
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
                              className="inline-flex items-center gap-1 rounded-md border border-warning-line bg-surface px-2 py-0.5 text-[11px] font-medium text-warning-text-deep hover:bg-warning-soft disabled:opacity-50"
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
                              className="inline-flex items-center gap-1 rounded-md border border-success-line bg-surface px-2 py-0.5 text-[11px] font-medium text-success-text-deep hover:bg-success-soft disabled:opacity-50"
                            >
                              <Play className="h-3 w-3" />
                              Resume
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void handleAction(session.id, 'close')}
                            className="inline-flex items-center gap-1 rounded-md border border-danger-line bg-surface px-2 py-0.5 text-[11px] font-medium text-danger-text-deep hover:bg-danger-soft disabled:opacity-50"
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
        <main className="flex min-h-0 min-w-0 max-w-full flex-1 flex-col overflow-y-auto bg-chat-surface">
          {selectedSession ? (
            <>
              <SessionHistoryPanel
                session={selectedSession}
                summary={
                  closedSummary?.session_id === selectedSession.id
                    ? closedSummary
                    : undefined
                }
                refreshKey={`${selectedSession.updated_at}-${selectedSession.status}`}
              />
              <div className="flex min-h-[420px] flex-1 flex-col">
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
                        className="inline-flex shrink-0 items-center gap-1 rounded-md border border-line bg-surface px-2 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-subtle"
                      >
                        <PanelLeftOpen className="h-3.5 w-3.5" />
                        <span className="hidden sm:inline">Sessions</span>
                      </button>
                    ) : undefined
                  }
                  providersVersion={providersVersion}
                  diagnostics={diagnostics}
                  onDiagnosticsUpdate={onDiagnosticsUpdate}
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
              </div>
            </>
          ) : (
            <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
              {!sidebarOpen && (
                <button
                  type="button"
                  onClick={() => setSidebarOpen(true)}
                  className="mb-4 inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink-secondary shadow-xs hover:bg-surface-subtle"
                >
                  <PanelLeftOpen className="h-4 w-4" />
                  Show Sessions
                </button>
              )}
              <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-full bg-surface text-ink-faint shadow-xs ring-1 ring-line">
                <MessageSquare className="h-5 w-5" />
              </div>
              <p className="text-sm font-medium text-ink-secondary">No session selected</p>
              <p className="mt-1 max-w-xs text-xs text-ink-subtle">
                Choose a study session on the left or start a new one to open the chat here.
              </p>
            </div>
          )}
        </main>
      </div>
    </div>
  )
}
