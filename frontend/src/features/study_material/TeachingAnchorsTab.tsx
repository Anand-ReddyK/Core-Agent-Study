import { useEffect, useMemo, useState } from 'react'
import { Anchor, Search } from 'lucide-react'
import { api, getErrorMessage } from '../../api/client'
import type { TeachingAnchorOut } from '../../api/runtimeTypes'
import type { CurriculumTreeResponse, SubjectResponse } from '../../api/types'
import { formatDateTime } from '../../lib/format'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'

export function TeachingAnchorsTab({
  subject,
  curriculum,
  initialSubtopicId,
}: {
  subject: SubjectResponse
  curriculum: CurriculumTreeResponse | null
  initialSubtopicId?: string
}) {
  const [anchors, setAnchors] = useState<TeachingAnchorOut[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [filter, setFilter] = useState('')
  const [subtopicFilter, setSubtopicFilter] = useState(initialSubtopicId ?? '')
  const [selection, setSelection] = useState<string | null>(null)

  useEffect(() => {
    setSubtopicFilter(initialSubtopicId ?? '')
  }, [initialSubtopicId])

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setError(null)
    api.teachingAnchors
      .list(subject.id, undefined, controller.signal)
      .then((items) => {
        if (controller.signal.aborted) return
        setAnchors(items)
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        setAnchors([])
        setError(getErrorMessage(err))
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [subject.id, attempt])

  const subtopics = useMemo(
    () => (curriculum?.topics ?? []).flatMap((topic) => topic.subtopics),
    [curriculum],
  )
  const subtopicTitles = useMemo(
    () => new Map(subtopics.map((subtopic) => [subtopic.id, subtopic.title])),
    [subtopics],
  )

  const visibleAnchors = useMemo(() => {
    const query = filter.trim().toLocaleLowerCase()
    return anchors.filter((anchor) => {
      if (subtopicFilter && anchor.subtopic_id !== subtopicFilter) return false
      if (!query) return true
      return [
        anchor.title,
        anchor.scenario,
        anchor.explanation_hook,
        anchor.mental_model,
        anchor.subtopic_id,
        subtopicTitles.get(anchor.subtopic_id) ?? '',
      ].some((value) => value.toLocaleLowerCase().includes(query))
    })
  }, [anchors, filter, subtopicFilter, subtopicTitles])

  const selectedAnchor =
    visibleAnchors.find((anchor) => anchor.id === selection) ??
    visibleAnchors[0] ??
    null

  if (loading) {
    return (
      <div className="rounded-xl border border-line bg-surface p-8 text-center text-sm text-ink-subtle">
        Loading Teaching Anchors…
      </div>
    )
  }

  if (error) {
    return (
      <FeedbackBanner
        tone="error"
        message={`Could not load Teaching Anchors: ${error}`}
        action={
          <button
            type="button"
            onClick={() => setAttempt((value) => value + 1)}
            className="rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-deep hover:bg-danger-soft-hover"
          >
            Try again
          </button>
        }
      />
    )
  }

  if (anchors.length === 0) {
    return (
      <div
        data-testid="teaching-anchors-empty"
        className="rounded-xl border border-dashed border-line-strong bg-surface px-6 py-10 text-center"
      >
        <Anchor className="mx-auto h-6 w-6 text-ink-faint" />
        <h2 className="mt-3 text-base font-semibold text-ink">
          No Teaching Anchors yet
        </h2>
        <p className="mx-auto mt-1.5 max-w-md text-sm leading-6 text-ink-subtle">
          Reusable examples and mental models saved during {subject.title} study
          sessions will appear here.
        </p>
      </div>
    )
  }

  return (
    <div
      data-testid="teaching-anchors-tab"
      className="grid gap-4 lg:grid-cols-[280px_minmax(0,1fr)]"
    >
      <aside
        aria-label="Saved Teaching Anchors"
        className="self-start overflow-hidden rounded-xl border border-line bg-surface shadow-xs"
      >
        <div className="border-b border-line-subtle bg-surface-subtle px-3.5 py-2.5">
          <div className="text-sm font-semibold text-ink-soft">
            Teaching Anchors{' '}
            <span className="text-ink-subtle">({anchors.length})</span>
          </div>
          <p className="mt-0.5 text-xs text-ink-subtle">Reusable for {subject.title}</p>
        </div>
        <div className="space-y-2 border-b border-line-subtle p-3">
          <label className="relative block">
            <span className="sr-only">Filter Teaching Anchors</span>
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-ink-faint" />
            <input
              type="search"
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              placeholder="Filter anchors"
              className="w-full rounded-md border border-line bg-surface py-1.5 pl-8 pr-2.5 text-sm text-ink-soft placeholder:text-ink-subtle focus:border-primary-line-emphasis focus:outline-none focus:ring-2 focus:ring-primary-line-subtle"
            />
          </label>
          <label className="block">
            <span className="sr-only">Filter by subtopic</span>
            <select
              aria-label="Filter by subtopic"
              value={subtopicFilter}
              onChange={(event) => setSubtopicFilter(event.target.value)}
              className="w-full rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs text-ink-soft focus:border-primary-line-emphasis focus:outline-none"
            >
              <option value="">All subtopics</option>
              {subtopics.map((subtopic) => (
                <option key={subtopic.id} value={subtopic.id}>
                  {subtopic.title}
                </option>
              ))}
              {subtopicFilter && !subtopics.some((s) => s.id === subtopicFilter) && (
                <option value={subtopicFilter}>{subtopicFilter}</option>
              )}
            </select>
          </label>
        </div>
        {visibleAnchors.length > 0 ? (
          <ul className="max-h-[28rem] divide-y divide-line-subtle overflow-y-auto lg:max-h-[70vh]">
            {visibleAnchors.map((anchor) => {
              const active = selectedAnchor?.id === anchor.id
              return (
                <li key={anchor.id}>
                  <button
                    type="button"
                    data-testid={`teaching-anchor-row-${anchor.id}`}
                    aria-current={active ? 'page' : undefined}
                    onClick={() => setSelection(anchor.id)}
                    className={`w-full px-3.5 py-3 text-left transition ${
                      active
                        ? 'bg-primary-soft text-primary-darkest'
                        : 'text-ink-secondary hover:bg-surface-subtle'
                    }`}
                  >
                    <span className="flex items-center justify-between gap-2">
                      <span className="truncate text-sm font-medium">{anchor.title}</span>
                      <Anchor
                        className={`h-3.5 w-3.5 shrink-0 ${
                          active ? 'text-primary' : 'text-ink-faint'
                        }`}
                      />
                    </span>
                    <span className="mt-1 block truncate text-[11px] text-ink-subtle">
                      {subtopicTitles.get(anchor.subtopic_id) || anchor.subtopic_id}
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        ) : (
          <div className="p-5 text-center text-sm text-ink-subtle">
            <p>No anchors match those filters.</p>
            <button
              type="button"
              onClick={() => {
                setFilter('')
                setSubtopicFilter('')
              }}
              className="mt-2 font-medium text-primary-strong hover:text-primary-darker"
            >
              Clear filters
            </button>
          </div>
        )}
      </aside>

      <section className="min-w-0" aria-live="polite">
        {selectedAnchor ? (
          <article
            data-testid={`teaching-anchor-${selectedAnchor.id}`}
            className="overflow-hidden rounded-xl border border-line bg-surface shadow-xs"
          >
            <header className="space-y-2 border-b border-line bg-surface-subtle/70 px-4 py-3.5 sm:px-5">
              <div className="flex flex-wrap items-center gap-2">
                <Anchor className="h-4 w-4 shrink-0 text-primary" />
                <h2 className="text-base font-semibold tracking-tight text-ink">
                  {selectedAnchor.title}
                </h2>
                <span className="rounded bg-primary-soft px-1.5 py-0.5 font-mono text-[11px] text-primary-strong ring-1 ring-inset ring-primary-line">
                  {selectedAnchor.id}
                </span>
              </div>
              <p className="text-xs text-ink-subtle">
                Subtopic{' '}
                <span className="font-medium text-ink-muted">
                  {subtopicTitles.get(selectedAnchor.subtopic_id) || selectedAnchor.subtopic_id}
                </span>
                <span aria-hidden="true"> · </span>
                Updated {formatDateTime(selectedAnchor.updated_at)}
              </p>
            </header>
            <div className="grid gap-3 p-4 sm:grid-cols-2 sm:p-5">
              {[
                ['Scenario', selectedAnchor.scenario],
                ['Explanation hook', selectedAnchor.explanation_hook],
                ['Mental model', selectedAnchor.mental_model],
              ].map(([label, value]) => (
                <div
                  key={label}
                  className={label === 'Mental model' ? 'sm:col-span-2' : undefined}
                >
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-subtle">
                    {label}
                  </h3>
                  <p className="mt-1 text-sm leading-6 text-ink-secondary">
                    {value || 'Not provided yet.'}
                  </p>
                </div>
              ))}
            </div>
          </article>
        ) : (
          <div className="rounded-xl border border-dashed border-line-strong bg-surface p-8 text-center text-sm text-ink-subtle">
            Select an anchor to review it.
          </div>
        )}
      </section>
    </div>
  )
}
