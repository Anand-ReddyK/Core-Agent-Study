import {
  ArrowRight,
  BookMarked,
  Clock,
  FileText,
  Layers,
  Plus,
  Radio,
  Target,
} from 'lucide-react'
import type { SubjectResponse } from '../api/types'
import {
  formatMasteryPercent,
  formatRelativeDate,
  masteryBarClass,
  urgencyBadgeClass,
} from '../lib/format'
import { navigate } from '../lib/router'
import { RecommendationBoard } from './RecommendationBoard'

interface HomeHubProps {
  subjects: SubjectResponse[]
  loading: boolean
  totalDueFlashcards: number
  providersVersion?: number
  onOpenSettings?: (tab?: 'providers' | 'search') => void
  onOpenCreator: () => void
}

export function HomeHub({
  subjects,
  loading,
  totalDueFlashcards,
  providersVersion = 0,
  onOpenSettings,
  onOpenCreator,
}: HomeHubProps) {
  const activeSessionCount = subjects.filter((s) => s.stats.has_active_session).length

  return (
    <div className="space-y-6">
      {/* Header & Summary */}
      <section className="flex flex-col justify-between gap-4 border-b border-slate-200 pb-5 sm:flex-row sm:items-end">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
            Home Hub
          </h1>
          <p className="mt-1 text-sm text-slate-500">
            Isolated workspaces driven by each Subject’s own goal, cadence, and milestones.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={() => navigate({ view: 'flashcards' })}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-800 shadow-xs transition hover:bg-slate-50"
          >
            <Layers className="h-4 w-4 text-indigo-600" />
            Review All Due Flashcards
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

          <button
            type="button"
            onClick={onOpenCreator}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-sm font-medium text-white shadow-xs transition hover:bg-indigo-700"
          >
            <Plus className="h-4 w-4" />
            New Subject
          </button>
        </div>
      </section>

      {/* Summary metrics strip */}
      <section className="grid gap-3 sm:grid-cols-3">
        <div className="rounded-xl border border-slate-200 bg-white px-4 py-3.5 shadow-xs">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Total Subjects
          </p>
          <p className="mt-1 text-2xl font-semibold text-slate-900">{subjects.length}</p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white px-4 py-3.5 shadow-xs">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Due Flashcards
          </p>
          <p className="mt-1 text-2xl font-semibold text-slate-900">
            {totalDueFlashcards}
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white px-4 py-3.5 shadow-xs">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Active Sessions
          </p>
          <p className="mt-1 text-2xl font-semibold text-slate-900">
            {activeSessionCount}
          </p>
        </div>
      </section>

      {/* Two-Lane Recommendation Board & Coach Chat */}
      <RecommendationBoard
        providersVersion={providersVersion}
        onOpenSettings={onOpenSettings}
      />

      {/* Subject Cards Grid */}
      {loading && subjects.length === 0 ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
          Loading subjects…
        </div>
      ) : subjects.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-white p-10 text-center">
          <BookMarked className="mx-auto h-8 w-8 text-slate-400" />
          <h2 className="mt-3 text-base font-semibold text-slate-900">
            No Subjects yet
          </h2>
          <p className="mt-1 text-sm text-slate-500">
            Create your first isolated Subject or import a JSON curriculum bundle.
          </p>
          <button
            type="button"
            onClick={onOpenCreator}
            className="mt-4 inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700"
          >
            <Plus className="h-4 w-4" />
            New Subject
          </button>
        </div>
      ) : (
        <section className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {subjects.map((subject) => {
            const pct = formatMasteryPercent(subject.stats.average_mastery)
            return (
              <article
                key={subject.id}
                className="group flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-5 shadow-xs transition hover:border-indigo-300 hover:shadow-sm"
              >
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <h2 className="truncate text-base font-semibold text-slate-900">
                        {subject.title}
                      </h2>
                      <p className="mt-0.5 font-mono text-xs text-slate-400">
                        {subject.id}
                      </p>
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-1">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-medium capitalize ${urgencyBadgeClass(
                          subject.goal.urgency,
                        )}`}
                      >
                        {subject.goal.urgency}
                      </span>
                      {subject.stats.has_active_session && (
                        <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-inset ring-emerald-200">
                          <Radio className="h-3 w-3" />
                          Active
                        </span>
                      )}
                    </div>
                  </div>

                  {subject.description && (
                    <p className="mt-2.5 line-clamp-2 text-sm text-slate-600">
                      {subject.description}
                    </p>
                  )}

                  {/* Subject Goal */}
                  <div className="mt-3.5 space-y-1.5 rounded-lg bg-slate-50 px-3 py-2.5 text-xs text-slate-600">
                    <div className="flex items-start gap-1.5">
                      <Target className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-400" />
                      <span className="line-clamp-2">
                        {subject.goal.purpose || 'No goal specified yet'}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5 text-slate-500">
                      <Clock className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                      <span>
                        {subject.cadence.frequency} · {subject.cadence.target_session_minutes} min
                      </span>
                    </div>
                  </div>

                  {/* Mastery Bar */}
                  <div className="mt-4">
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-medium text-slate-600">Average mastery</span>
                      <span className="font-mono text-slate-800">
                        {subject.stats.average_mastery.toFixed(2)} / 4.0
                      </span>
                    </div>
                    <div className="mt-1.5 h-2 w-full overflow-hidden rounded-full bg-slate-100">
                      <div
                        className={`h-full rounded-full transition-all ${masteryBarClass(
                          subject.stats.average_mastery,
                        )}`}
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                  </div>

                  {/* Counts */}
                  <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
                    <span className="inline-flex items-center gap-1">
                      <BookMarked className="h-3.5 w-3.5 text-slate-400" />
                      {subject.stats.subtopic_count} subtopics
                    </span>
                    <span className="inline-flex items-center gap-1">
                      <FileText className="h-3.5 w-3.5 text-slate-400" />
                      Agent Notes: {subject.stats.notes_count}
                    </span>
                    <span
                      className={`inline-flex items-center gap-1 ${
                        subject.stats.due_flashcard_count > 0
                          ? 'font-medium text-amber-700'
                          : ''
                      }`}
                    >
                      <Layers className="h-3.5 w-3.5" />
                      {subject.stats.due_flashcard_count} due
                    </span>
                  </div>
                </div>

                <div className="mt-4 flex items-center justify-between border-t border-slate-100 pt-3">
                  <span className="text-xs text-slate-400">
                    {formatRelativeDate(subject.stats.latest_activity_at)}
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      navigate({
                        view: 'subject',
                        subjectId: subject.id,
                        tab: 'curriculum',
                      })
                    }
                    className="inline-flex items-center gap-1 text-sm font-medium text-indigo-600 transition hover:text-indigo-800"
                  >
                    Open Workspace
                    <ArrowRight className="h-4 w-4" />
                  </button>
                </div>
              </article>
            )
          })}
        </section>
      )}
    </div>
  )
}
