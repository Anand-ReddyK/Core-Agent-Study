import type { ReactNode } from 'react'
import { Menu } from '@base-ui/react/menu'
import {
  BookOpen,
  Bug,
  ChevronDown,
  Circle,
  Home,
  Layers,
  Pause,
  Play,
  Settings,
  Square,
} from 'lucide-react'
import type { HealthResponse, SessionResponse, SubjectResponse } from '../api/types'
import type { AppRoute } from '../lib/router'
import { navigate } from '../lib/router'
import { SessionActiveTime } from './SessionActiveTime'

interface AppShellProps {
  route: AppRoute
  subjects: SubjectResponse[]
  activeSubject: SubjectResponse | null
  activeSession: SessionResponse | null
  totalDueFlashcards: number
  health: HealthResponse | null
  healthError: string | null
  sessionBusy: boolean
  debugMode?: boolean
  onDebugModeChange?: (enabled: boolean) => void
  onStartQuickSession: () => void
  onPauseSession: (sessionId: string) => void
  onResumeSession: (sessionId: string) => void
  onCloseSession: (sessionId: string) => void
  onOpenSettings: () => void
  children: ReactNode
}

export function AppShell({
  route,
  subjects,
  activeSubject,
  activeSession,
  totalDueFlashcards,
  health,
  healthError,
  sessionBusy,
  debugMode = false,
  onDebugModeChange,
  onStartQuickSession,
  onPauseSession,
  onResumeSession,
  onCloseSession,
  onOpenSettings,
  children,
}: AppShellProps) {
  const isHealthy = health?.status === 'ok'
  const healthTitle = healthError
    ? `Backend unreachable: ${healthError}`
    : health
      ? `API ${health.status} · SQLite schema v${health.db.schema_version} · Checkpointer ${health.checkpointer.ready ? 'ready' : 'unavailable'}`
      : 'Checking backend health…'

  return (
    <div className="min-h-screen bg-surface-subtle text-ink">
      <header className="sticky top-0 z-30 border-b border-line bg-surface/95 backdrop-blur">
        <div className="mx-auto flex h-14 max-w-[1440px] items-center justify-between gap-3 px-4 sm:px-6">
          {/* Left: Brand / Home / Subject Switcher */}
          <div className="flex min-w-0 flex-1 items-center gap-2 sm:gap-3">
            <button
              type="button"
              onClick={() => navigate({ view: 'home' })}
              className="inline-flex shrink-0 items-center gap-2 rounded-lg px-2 py-1.5 text-sm font-semibold text-ink transition hover:bg-surface-muted"
            >
              <span className="flex h-7 w-7 items-center justify-center rounded-md bg-primary-solid text-on-accent">
                <BookOpen className="h-4 w-4" />
              </span>
              <span className="hidden sm:inline">Study Workbench</span>
            </button>

            <span className="h-5 w-px bg-surface-strong" aria-hidden="true" />

            <button
              type="button"
              onClick={() => navigate({ view: 'home' })}
              className={`inline-flex shrink-0 items-center gap-1.5 rounded-md px-2.5 py-1.5 text-sm font-medium transition ${
                route.view === 'home'
                  ? 'bg-surface-muted text-ink'
                  : 'text-ink-muted hover:bg-surface-muted hover:text-ink'
              }`}
            >
              <Home className="h-4 w-4" />
              <span className="hidden md:inline">Home Hub</span>
            </button>

            <Menu.Root>
              <Menu.Trigger
                aria-label="Switch subject"
                className="inline-flex min-w-0 max-w-[160px] items-center gap-1.5 rounded-md border border-line bg-surface px-2 py-1.5 text-sm font-medium text-ink-soft shadow-xs transition hover:border-line-strong hover:bg-surface-subtle sm:max-w-[200px] sm:px-2.5"
              >
                <span className="truncate">
                  {activeSubject ? activeSubject.title : 'Switch Subject'}
                </span>
                <ChevronDown className="h-3.5 w-3.5 shrink-0 text-ink-faint" />
              </Menu.Trigger>
              <Menu.Portal>
                <Menu.Positioner sideOffset={6} align="start" className="z-50">
                  <Menu.Popup className="min-w-[220px] rounded-lg border border-line bg-surface p-1 shadow-lg outline-none">
                    <Menu.Item
                      onClick={() => navigate({ view: 'home' })}
                      className="flex cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-sm text-ink-secondary outline-none data-[highlighted]:bg-surface-muted"
                    >
                      <Home className="h-3.5 w-3.5 text-ink-faint" />
                      All Subjects (Home Hub)
                    </Menu.Item>
                    {subjects.length > 0 && (
                      <div className="my-1 border-t border-line-subtle" />
                    )}
                    {subjects.map((subject) => (
                      <Menu.Item
                        key={subject.id}
                        onClick={() =>
                          navigate({
                            view: 'subject',
                            subjectId: subject.id,
                            tab: route.view === 'subject' ? route.tab : 'curriculum',
                          })
                        }
                        className={`flex cursor-pointer items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-sm outline-none data-[highlighted]:bg-primary-soft data-[highlighted]:text-primary-darker ${
                          activeSubject?.id === subject.id
                            ? 'bg-surface-muted font-medium text-ink'
                            : 'text-ink-secondary'
                        }`}
                      >
                        <span className="truncate">{subject.title}</span>
                        {subject.stats.due_flashcard_count > 0 && (
                          <span className="rounded-full bg-warning-soft-hover px-1.5 py-0.5 text-[11px] font-medium text-warning-text-deep">
                            {subject.stats.due_flashcard_count}
                          </span>
                        )}
                      </Menu.Item>
                    ))}
                  </Menu.Popup>
                </Menu.Positioner>
              </Menu.Portal>
            </Menu.Root>
          </div>

          {/* Right: Active Session Control, Due Flashcards, Health */}
          <div className="flex shrink-0 items-center gap-2">
            {activeSubject && route.view !== 'live' && (
              <div className="hidden items-center gap-1.5 rounded-lg border border-line bg-surface-subtle px-2 py-1 lg:flex">
                {activeSession ? (
                  <>
                    <span
                      className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs font-medium ${
                        activeSession.status === 'active'
                          ? 'bg-success-soft-hover text-success-text-deep'
                          : 'bg-warning-soft-hover text-warning-text-deep'
                      }`}
                    >
                      <Circle className="h-2 w-2 fill-current" />
                      {activeSession.mode} ({activeSession.status})
                    </span>
                    <SessionActiveTime
                      session={activeSession}
                      className="rounded px-1 text-[11px] font-medium text-ink-muted"
                    />
                    {activeSession.status === 'active' ? (
                      <button
                        type="button"
                        disabled={sessionBusy}
                        onClick={() => onPauseSession(activeSession.id)}
                        title="Pause session"
                        aria-label="Pause active session"
                        className="rounded p-1 text-ink-muted transition hover:bg-surface hover:text-ink disabled:opacity-50"
                      >
                        <Pause className="h-3.5 w-3.5" />
                      </button>
                    ) : (
                      <button
                        type="button"
                        disabled={sessionBusy}
                        onClick={() => onResumeSession(activeSession.id)}
                        title="Resume session"
                        aria-label="Resume active session"
                        className="rounded p-1 text-ink-muted transition hover:bg-surface hover:text-ink disabled:opacity-50"
                      >
                        <Play className="h-3.5 w-3.5" />
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={sessionBusy}
                      onClick={() => onCloseSession(activeSession.id)}
                      title="Close session"
                      aria-label="Close active session"
                      className="rounded p-1 text-danger-text transition hover:bg-danger-soft disabled:opacity-50"
                    >
                      <Square className="h-3.5 w-3.5" />
                    </button>
                  </>
                ) : (
                  <button
                    type="button"
                    disabled={sessionBusy}
                    onClick={onStartQuickSession}
                    className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs font-medium text-primary-strong transition hover:bg-primary-soft disabled:opacity-50"
                  >
                    <Play className="h-3 w-3" />
                    Start Session
                  </button>
                )}
              </div>
            )}

            <button
              type="button"
              onClick={() => navigate({ view: 'flashcards' })}
              className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-sm font-medium transition ${
                route.view === 'flashcards'
                  ? 'border-primary-line-strong bg-primary-soft text-primary-deep'
                  : 'border-line bg-surface text-ink-secondary hover:border-line-strong hover:bg-surface-subtle'
              }`}
            >
              <Layers className="h-4 w-4 text-primary" />
              <span className="hidden sm:inline">Due</span>
              <span
                className={`rounded-full px-1.5 py-0.5 text-xs font-semibold ${
                  totalDueFlashcards > 0
                    ? 'bg-warning-soft-hover text-warning-text-deep'
                    : 'bg-surface-muted text-ink-muted'
                }`}
              >
                {totalDueFlashcards}
              </span>
            </button>

            <div
              title={healthTitle}
              aria-label={isHealthy ? 'Backend healthy' : 'Backend degraded or unreachable'}
              className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-2.5 py-1 text-xs font-medium text-ink-muted"
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  healthError
                    ? 'bg-danger-bright'
                    : isHealthy
                      ? 'bg-success'
                      : 'bg-warning-bright'
                }`}
              />
              <span className="hidden sm:inline">
                {healthError ? 'Offline' : isHealthy ? 'Ready' : 'Checking'}
              </span>
            </div>

            <button
              type="button"
              aria-label="Debug Mode"
              aria-pressed={debugMode}
              title={
                debugMode
                  ? 'Debug Mode is on — open the Session Inspector in a chat'
                  : 'Turn on Debug Mode to inspect opening prompts and usage'
              }
              onClick={() => onDebugModeChange?.(!debugMode)}
              className={`inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-xs font-medium transition ${
                debugMode
                  ? 'border-warning-line-emphasis bg-warning-soft text-warning-text-darkest hover:bg-warning-soft-hover'
                  : 'border-line bg-surface text-ink-muted hover:border-line-strong hover:bg-surface-subtle hover:text-ink'
              }`}
            >
              <Bug className="h-3.5 w-3.5" />
              <span className="hidden md:inline">Debug</span>
            </button>

            <button
              type="button"
              onClick={onOpenSettings}
              aria-label="Settings"
              title="Settings"
              className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-line bg-surface text-ink-muted transition hover:border-line-strong hover:bg-surface-subtle hover:text-ink"
            >
              <Settings className="h-4 w-4" />
            </button>
          </div>
        </div>
      </header>

      <main
        className={
          route.view === 'edit' || route.view === 'builder'
            ? 'flex h-[calc(100dvh-3.5rem)] min-h-0 min-w-0 max-w-none flex-col overflow-hidden bg-surface'
            : route.view === 'live'
              ? 'mx-auto flex h-[calc(100dvh-3.5rem)] min-h-0 min-w-0 max-w-none flex-col overflow-hidden px-2 py-2 sm:px-4'
              : 'mx-auto max-w-[1440px] px-4 py-6 sm:px-6'
        }
      >
        {children}
      </main>
    </div>
  )
}
