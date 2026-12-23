import { useEffect, useMemo, useState } from 'react'
import { FileCode2, Search } from 'lucide-react'
import { api, getErrorMessage } from '../api/client'
import type { SubjectResponse, VisualArtifactResponse } from '../api/types'
import { formatDateTime } from '../lib/format'
import { VisualArtifactFrame } from './VisualArtifactFrame'
import { FeedbackBanner } from './ui/FeedbackBanner'

export function ArtifactsTab({ subject }: { subject: SubjectResponse }) {
  const [artifacts, setArtifacts] = useState<VisualArtifactResponse[]>([])
  const [selection, setSelection] = useState<string | null>(null)
  const [filter, setFilter] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setError(null)
    api.visualArtifacts
      .list(subject.id, {}, controller.signal)
      .then((items) => {
        if (controller.signal.aborted) return
        setArtifacts(items)
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        setArtifacts([])
        setError(getErrorMessage(err))
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [subject.id, attempt])

  const visibleArtifacts = useMemo(() => {
    const query = filter.trim().toLocaleLowerCase()
    if (!query) return artifacts
    return artifacts.filter((artifact) =>
      [
        artifact.title,
        artifact.description,
        artifact.artifact_id,
        artifact.subtopic_id ?? '',
      ].some((value) => value.toLocaleLowerCase().includes(query)),
    )
  }, [artifacts, filter])

  const selectedArtifact =
    visibleArtifacts.find((artifact) => artifact.artifact_id === selection) ??
    visibleArtifacts[0] ??
    null

  if (loading) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
        Loading saved Visual Artifacts…
      </div>
    )
  }

  if (error) {
    return (
      <FeedbackBanner
        tone="error"
        message={`Could not load Visual Artifacts: ${error}`}
        action={
          <button
            type="button"
            onClick={() => setAttempt((value) => value + 1)}
            className="rounded-md border border-rose-300 bg-white px-2.5 py-1 text-xs font-medium text-rose-800 hover:bg-rose-100"
          >
            Try again
          </button>
        }
      />
    )
  }

  if (artifacts.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-slate-300 bg-white px-6 py-10 text-center">
        <FileCode2 className="mx-auto h-6 w-6 text-slate-400" />
        <h2 className="mt-3 text-base font-semibold text-slate-900">
          No Visual Artifacts yet
        </h2>
        <p className="mx-auto mt-1.5 max-w-md text-sm leading-6 text-slate-500">
          Interactive visuals saved for {subject.title} in Visual Lab or study
          sessions will appear here.
        </p>
      </div>
    )
  }

  return (
    <div className="grid gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
      <aside
        aria-label="Saved Visual Artifacts"
        className="self-start overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs"
      >
        <div className="border-b border-slate-100 bg-slate-50 px-3.5 py-2.5">
          <div className="text-sm font-semibold text-slate-800">
            Visual Artifacts{' '}
            <span className="text-slate-500">({artifacts.length})</span>
          </div>
          <p className="mt-0.5 text-xs text-slate-500">Saved for {subject.title}</p>
        </div>
        <div className="border-b border-slate-100 p-3">
          <label className="relative block">
            <span className="sr-only">Filter Visual Artifacts</span>
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-400" />
            <input
              type="search"
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              placeholder="Filter artifacts"
              className="w-full rounded-md border border-slate-200 bg-white py-1.5 pl-8 pr-2.5 text-sm text-slate-800 placeholder:text-slate-400 focus:border-indigo-400 focus:outline-none focus:ring-2 focus:ring-indigo-100"
            />
          </label>
        </div>
        {visibleArtifacts.length > 0 ? (
          <ul className="max-h-[28rem] divide-y divide-slate-100 overflow-y-auto lg:max-h-[70vh]">
            {visibleArtifacts.map((artifact) => {
              const active =
                selectedArtifact?.artifact_id === artifact.artifact_id
              return (
                <li key={artifact.artifact_id}>
                  <button
                    type="button"
                    data-testid={`subject-artifact-${artifact.artifact_id}`}
                    aria-current={active ? 'page' : undefined}
                    onClick={() => setSelection(artifact.artifact_id)}
                    className={`w-full px-3.5 py-3 text-left transition ${
                      active
                        ? 'bg-indigo-50 text-indigo-950'
                        : 'text-slate-700 hover:bg-slate-50'
                    }`}
                  >
                    <span className="flex items-center justify-between gap-2">
                      <span className="truncate text-sm font-medium">
                        {artifact.title}
                      </span>
                      <FileCode2
                        className={`h-3.5 w-3.5 shrink-0 ${
                          active ? 'text-indigo-600' : 'text-slate-400'
                        }`}
                      />
                    </span>
                    {artifact.subtopic_id && (
                      <span className="mt-1 block truncate font-mono text-[11px] text-slate-500">
                        {artifact.subtopic_id}
                      </span>
                    )}
                  </button>
                </li>
              )
            })}
          </ul>
        ) : (
          <div className="p-5 text-center text-sm text-slate-500">
            <p>No artifacts match “{filter.trim()}”.</p>
            <button
              type="button"
              onClick={() => setFilter('')}
              className="mt-2 font-medium text-indigo-700 hover:text-indigo-900"
            >
              Clear filter
            </button>
          </div>
        )}
      </aside>

      <section className="min-w-0" aria-live="polite">
        {selectedArtifact ? (
          <article
            data-testid="subject-artifact-detail"
            className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs"
          >
            <header className="flex flex-col gap-3 border-b border-slate-200 bg-slate-50/70 px-4 py-3.5 sm:px-5">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <FileCode2 className="h-4 w-4 shrink-0 text-indigo-600" />
                <h2 className="text-base font-semibold tracking-tight text-slate-900">
                  {selectedArtifact.title}
                </h2>
                <span className="rounded bg-indigo-50 px-1.5 py-0.5 font-mono text-[11px] text-indigo-700 ring-1 ring-inset ring-indigo-200">
                  {selectedArtifact.artifact_id}
                </span>
              </div>
              {selectedArtifact.description && (
                <p className="max-w-prose text-sm leading-6 text-slate-600">
                  {selectedArtifact.description}
                </p>
              )}
              <p className="text-xs text-slate-500">
                {selectedArtifact.subtopic_id ? (
                  <>
                    Subtopic <span className="font-mono">{selectedArtifact.subtopic_id}</span>
                    <span aria-hidden="true"> · </span>
                  </>
                ) : null}
                Updated {formatDateTime(selectedArtifact.updated_at)}
              </p>
            </header>
            <div className="p-3 sm:p-4">
              <VisualArtifactFrame artifact={selectedArtifact} />
            </div>
          </article>
        ) : (
          <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">
            Select an artifact to preview it.
          </div>
        )}
      </section>
    </div>
  )
}
