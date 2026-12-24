import { useEffect, useState } from 'react'
import { BookOpen } from 'lucide-react'
import { api, getErrorMessage } from '../../api/client'
import type {
  DiagnosticsSettings,
  DiagnosticsSettingsUpdate,
  SessionSummaryOut,
} from '../../api/runtimeTypes'
import type {
  LessonPageResponse,
  SessionResponse,
  SubjectResponse,
} from '../../api/types'
import { navigate } from '../../lib/router'
import { SessionChatView } from '../../components/SessionChatView'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'
import { LiveStudyControls } from './LiveStudyControls'

interface LiveStudyWorkspaceProps {
  subject: SubjectResponse
  session: SessionResponse
  providersVersion?: number
  diagnostics?: DiagnosticsSettings
  onDiagnosticsUpdate?: (
    patch: DiagnosticsSettingsUpdate,
  ) => Promise<DiagnosticsSettings> | void
  onOpenSettings?: (tab?: 'providers' | 'search') => void
  onSessionUpdated?: (session: SessionResponse) => void
  onRefreshWorkspace: () => Promise<void>
}

export function LiveStudyWorkspace({
  subject,
  session,
  providersVersion,
  diagnostics,
  onDiagnosticsUpdate,
  onOpenSettings,
  onSessionUpdated,
  onRefreshWorkspace,
}: LiveStudyWorkspaceProps) {
  const [current, setCurrent] = useState<SessionResponse>(session)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [closedSummary, setClosedSummary] = useState<SessionSummaryOut | null>(null)
  const [closedLessonPages, setClosedLessonPages] = useState<LessonPageResponse[]>([])

  useEffect(() => {
    setCurrent(session)
  }, [session])

  useEffect(() => {
    setClosedSummary(null)
    setClosedLessonPages([])
    setError(null)
  }, [session.id])

  const applyUpdated = (updated: SessionResponse) => {
    setCurrent(updated)
    onSessionUpdated?.(updated)
  }

  const handleAction = async (action: 'pause' | 'resume' | 'end') => {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      if (action === 'pause') {
        const updated = await api.sessions.pause(current.id)
        applyUpdated(updated)
      } else if (action === 'resume') {
        const updated = await api.sessions.resume(current.id)
        applyUpdated(updated)
      } else {
        const closed = await api.sessions.close(current.id)
        applyUpdated(closed)
        if (closed.session_summary) setClosedSummary(closed.session_summary)
        if (closed.lesson_pages && closed.lesson_pages.length > 0) {
          setClosedLessonPages(closed.lesson_pages)
        }
      }
      await onRefreshWorkspace()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section
      data-testid="live-study-workspace"
      aria-label="Live study workspace"
      className="flex h-full min-h-0 min-w-0 flex-col gap-2 overflow-hidden"
    >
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
              className="inline-flex items-center gap-1 rounded-md border border-info-line bg-surface px-2.5 py-1 text-xs font-medium text-info-text-strong hover:bg-info-soft"
            >
              <BookOpen className="h-3.5 w-3.5" />
              View Lesson Page
            </button>
          }
          onDismiss={() => setClosedLessonPages([])}
        />
      )}

      <div className="min-h-0 min-w-0 flex-1 overflow-hidden">
        <SessionChatView
          key={current.id}
          session={current}
          fullHeight
          autoStartLearn
          headerTitle={`${current.mode === 'learn' ? 'Learn' : current.mode === 'revise' ? 'Revise' : current.mode} workspace`}
          headerLeading={
            <button
              type="button"
              onClick={() =>
                navigate({ view: 'subject', subjectId: subject.id, tab: 'curriculum' })
              }
              className="inline-flex shrink-0 items-center gap-1 rounded-md border border-line bg-surface px-2 py-1 text-xs font-medium text-ink-secondary transition hover:bg-surface-subtle"
            >
              <BookOpen className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Curriculum</span>
            </button>
          }
          headerActions={
            <LiveStudyControls
              status={current.status}
              busy={busy}
              onPause={() => void handleAction('pause')}
              onResume={() => void handleAction('resume')}
              onEnd={() => void handleAction('end')}
              onOpenHistory={() =>
                navigate({ view: 'subject', subjectId: subject.id, tab: 'sessions' })
              }
            />
          }
          providersVersion={providersVersion}
          diagnostics={diagnostics}
          onDiagnosticsUpdate={onDiagnosticsUpdate}
          onOpenSettings={onOpenSettings}
          onSessionUpdated={applyUpdated}
          onRefreshSessions={onRefreshWorkspace}
          onResearchApproved={onRefreshWorkspace}
        />
      </div>
    </section>
  )
}
