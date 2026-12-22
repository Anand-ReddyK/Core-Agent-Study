import type { ReactNode } from 'react'
import { Menu } from '@base-ui/react/menu'
import {
  BookOpen,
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
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex h-14 max-w-[1440px] items-center justify-between gap-3 px-4 sm:px-6">
          {/* Left: Brand / Home / Subject Switcher */}
          <div className="flex min-w-0 flex-1 items-center gap-2 sm:gap-3">
            <button
              type="button"
              onClick={() => navigate({ view: 'home' })}
              className="inline-flex shrink-0 items-center gap-2 rounded-lg px-2 py-1.5 text-sm font-semibold text-slate-900 transition hover:bg-slate-100"
            >
              <span className="flex h-7 w-7 items-center justify-center rounded-md bg-indigo-600 text-white">
                <BookOpen className="h-4 w-4" />
              </span>
              <span className="hidden sm:inline">Study Workbench</span>
            </button>

            <span className="h-5 w-px bg-slate-200" aria-hidden="true" />

            <button
              type="button"
              onClick={() => navigate({ view: 'home' })}
              className={`inline-flex shrink-0 items-center gap-1.5 rounded-md px-2.5 py-1.5 text-sm font-medium transition ${
                route.view === 'home'
                  ? 'bg-slate-100 text-slate-900'
                  : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
              }`}
            >
              <Home className="h-4 w-4" />
              <span className="hidden md:inline">Home Hub</span>
            </button>

            <Menu.Root>
              <Menu.Trigger
                aria-label="Switch subject"
                className="inline-flex min-w-0 max-w-[160px] items-center gap-1.5 rounded-md border border-slate-200 bg-white px-2 py-1.5 text-sm font-medium text-slate-800 shadow-xs transition hover:border-slate-300 hover:bg-slate-50 sm:max-w-[200px] sm:px-2.5"
              >
                <span className="truncate">
                  {activeSubject ? activeSubject.title : 'Switch Subject'}
                </span>
                <ChevronDown className="h-3.5 w-3.5 shrink-0 text-slate-400" />
              </Menu.Trigger>
              <Menu.Portal>
                <Menu.Positioner sideOffset={6} align="start" className="z-50">
                  <Menu.Popup className="min-w-[220px] rounded-lg border border-slate-200 bg-white p-1 shadow-lg outline-none">
                    <Menu.Item
                      onClick={() => navigate({ view: 'home' })}
                      className="flex cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-sm text-slate-700 outline-none data-[highlighted]:bg-slate-100"
                    >
                      <Home className="h-3.5 w-3.5 text-slate-400" />
                      All Subjects (Home Hub)
                    </Menu.Item>
                    {subjects.length > 0 && (
                      <div className="my-1 border-t border-slate-100" />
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
                        className={`flex cursor-pointer items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-sm outline-none data-[highlighted]:bg-indigo-50 data-[highlighted]:text-indigo-900 ${
                          activeSubject?.id === subject.id
                            ? 'bg-slate-100 font-medium text-slate-900'
                            : 'text-slate-700'
                        }`}
                      >
                        <span className="truncate">{subject.title}</span>
                        {subject.stats.due_flashcard_count > 0 && (
                          <span className="rounded-full bg-amber-100 px-1.5 py-0.5 text-[11px] font-medium text-amber-800">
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
            {activeSubject && (
              <div className="hidden items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 lg:flex">
                {activeSession ? (
                  <>
                    <span
                      className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs font-medium ${
                        activeSession.status === 'active'
                          ? 'bg-emerald-100 text-emerald-800'
                          : 'bg-amber-100 text-amber-800'
                      }`}
                    >
                      <Circle className="h-2 w-2 fill-current" />
                      {activeSession.mode} ({activeSession.status})
                    </span>
                    <SessionActiveTime
                      session={activeSession}
                      className="rounded px-1 text-[11px] font-medium text-slate-600"
                    />
                    {activeSession.status === 'active' ? (
                      <button
                        type="button"
                        disabled={sessionBusy}
                        onClick={() => onPauseSession(activeSession.id)}
                        title="Pause session"
                        aria-label="Pause active session"
                        className="rounded p-1 text-slate-600 transition hover:bg-white hover:text-slate-900 disabled:opacity-50"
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
                        className="rounded p-1 text-slate-600 transition hover:bg-white hover:text-slate-900 disabled:opacity-50"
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
                      className="rounded p-1 text-rose-600 transition hover:bg-rose-50 disabled:opacity-50"
                    >
                      <Square className="h-3.5 w-3.5" />
                    </button>
                  </>
                ) : (
                  <button
                    type="button"
                    disabled={sessionBusy}
                    onClick={onStartQuickSession}
                    className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs font-medium text-indigo-700 transition hover:bg-indigo-50 disabled:opacity-50"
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
                  ? 'border-indigo-300 bg-indigo-50 text-indigo-800'
                  : 'border-slate-200 bg-white text-slate-700 hover:border-slate-300 hover:bg-slate-50'
              }`}
            >
              <Layers className="h-4 w-4 text-indigo-600" />
              <span className="hidden sm:inline">Due</span>
              <span
                className={`rounded-full px-1.5 py-0.5 text-xs font-semibold ${
                  totalDueFlashcards > 0
                    ? 'bg-amber-100 text-amber-800'
                    : 'bg-slate-100 text-slate-600'
                }`}
              >
                {totalDueFlashcards}
              </span>
            </button>

            <div
              title={healthTitle}
              aria-label={isHealthy ? 'Backend healthy' : 'Backend degraded or unreachable'}
              className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-600"
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  healthError
                    ? 'bg-rose-500'
                    : isHealthy
                      ? 'bg-emerald-500'
                      : 'bg-amber-400'
                }`}
              />
              <span className="hidden sm:inline">
                {healthError ? 'Offline' : isHealthy ? 'Ready' : 'Checking'}
              </span>
            </div>

            <button
              type="button"
              onClick={onOpenSettings}
              aria-label="Settings"
              title="Settings"
              className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-600 transition hover:border-slate-300 hover:bg-slate-50 hover:text-slate-900"
            >
              <Settings className="h-4 w-4" />
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[1440px] px-4 py-6 sm:px-6">{children}</main>
    </div>
  )
}
