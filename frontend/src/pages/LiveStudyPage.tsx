import { BookOpen, History } from 'lucide-react'
import type {
  DiagnosticsSettings,
  DiagnosticsSettingsUpdate,
} from '../api/runtimeTypes'
import type {
  SessionResponse,
  SubjectResponse,
} from '../api/types'
import { LiveStudyWorkspace } from '../features/live_study/LiveStudyWorkspace'
import { findLiveSession } from '../features/live_study/sessionSelection'
import { navigate } from '../lib/router'

interface LiveStudyPageProps {
  subject: SubjectResponse
  sessionId?: string
  sessions: SessionResponse[]
  loading: boolean
  providersVersion?: number
  diagnostics?: DiagnosticsSettings
  onDiagnosticsUpdate?: (
    patch: DiagnosticsSettingsUpdate,
  ) => Promise<DiagnosticsSettings> | void
  onOpenSettings?: (tab?: 'providers' | 'search') => void
  onSessionUpdated?: (session: SessionResponse) => void
  onRefreshWorkspace: () => Promise<void>
}

export function LiveStudyPage({
  subject,
  sessionId,
  sessions,
  loading,
  providersVersion,
  diagnostics,
  onDiagnosticsUpdate,
  onOpenSettings,
  onSessionUpdated,
  onRefreshWorkspace,
}: LiveStudyPageProps) {
  const selected = sessionId
    ? sessions.find((session) => session.id === sessionId && session.subject_id === subject.id) ??
      null
    : findLiveSession(sessions, subject.id)

  if (!selected) {
    return (
      <section
        data-testid="live-study-empty"
        className="flex h-full min-h-0 flex-col items-center justify-center rounded-xl border border-dashed border-line-strong bg-surface p-8 text-center"
      >
        <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-full bg-primary-soft text-primary-strong">
          <BookOpen className="h-5 w-5" />
        </div>
        <p className="text-sm font-medium text-ink-secondary">
          {loading
            ? 'Loading live study session…'
            : sessionId
              ? `Session “${sessionId}” was not found for this Subject.`
              : 'No live Learn or Revise session is open.'}
        </p>
        <p className="mt-1 max-w-sm text-xs text-ink-subtle">
          Pick a Subtopic and press Learn from the curriculum, or revisit completed work in Sessions history.
        </p>
        <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
          <button
            type="button"
            onClick={() =>
              navigate({ view: 'subject', subjectId: subject.id, tab: 'curriculum' })
            }
            className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover"
          >
            <BookOpen className="h-3.5 w-3.5" />
            Open Curriculum
          </button>
          <button
            type="button"
            onClick={() =>
              navigate({ view: 'subject', subjectId: subject.id, tab: 'sessions' })
            }
            className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-subtle"
          >
            <History className="h-3.5 w-3.5" />
            Sessions history
          </button>
        </div>
      </section>
    )
  }

  return (
    <LiveStudyWorkspace
      key={selected.id}
      subject={subject}
      session={selected}
      providersVersion={providersVersion}
      diagnostics={diagnostics}
      onDiagnosticsUpdate={onDiagnosticsUpdate}
      onOpenSettings={onOpenSettings}
      onSessionUpdated={onSessionUpdated}
      onRefreshWorkspace={onRefreshWorkspace}
    />
  )
}
