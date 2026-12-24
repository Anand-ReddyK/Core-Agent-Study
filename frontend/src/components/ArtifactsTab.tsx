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
      <div className="rounded-xl border border-line bg-surface p-8 text-center text-sm text-ink-subtle">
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
            className="rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-deep hover:bg-danger-soft-hover"
          >
            Try again
          </button>
        }
      />
    )
  }

  if (artifacts.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-line-strong bg-surface px-6 py-10 text-center">
        <FileCode2 className="mx-auto h-6 w-6 text-ink-faint" />
        <h2 className="mt-3 text-base font-semibold text-ink">
          No Visual Artifacts yet
        </h2>
        <p className="mx-auto mt-1.5 max-w-md text-sm leading-6 text-ink-subtle">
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
        className="self-start overflow-hidden rounded-xl border border-line bg-surface shadow-xs"
      >
        <div className="border-b border-line-subtle bg-surface-subtle px-3.5 py-2.5">
          <div className="text-sm font-semibold text-ink-soft">
            Visual Artifacts{' '}
            <span className="text-ink-subtle">({artifacts.length})</span>
          </div>
          <p className="mt-0.5 text-xs text-ink-subtle">Saved for {subject.title}</p>
        </div>
        <div className="border-b border-line-subtle p-3">
          <label className="relative block">
            <span className="sr-only">Filter Visual Artifacts</span>
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-ink-faint" />
            <input
              type="search"
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              placeholder="Filter artifacts"
              className="w-full rounded-md border border-line bg-surface py-1.5 pl-8 pr-2.5 text-sm text-ink-soft placeholder:text-ink-subtle focus:border-primary-line-emphasis focus:outline-none focus:ring-2 focus:ring-primary-line-subtle"
            />
          </label>
        </div>
        {visibleArtifacts.length > 0 ? (
          <ul className="max-h-[28rem] divide-y divide-line-subtle overflow-y-auto lg:max-h-[70vh]">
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
                        ? 'bg-primary-soft text-primary-darkest'
                        : 'text-ink-secondary hover:bg-surface-subtle'
                    }`}
                  >
                    <span className="flex items-center justify-between gap-2">
                      <span className="truncate text-sm font-medium">
                        {artifact.title}
                      </span>
                      <FileCode2
                        className={`h-3.5 w-3.5 shrink-0 ${
                          active ? 'text-primary' : 'text-ink-faint'
                        }`}
                      />
                    </span>
                    {artifact.subtopic_id && (
                      <span className="mt-1 block truncate font-mono text-[11px] text-ink-subtle">
                        {artifact.subtopic_id}
                      </span>
                    )}
                  </button>
                </li>
              )
            })}
          </ul>
        ) : (
          <div className="p-5 text-center text-sm text-ink-subtle">
            <p>No artifacts match “{filter.trim()}”.</p>
            <button
              type="button"
              onClick={() => setFilter('')}
              className="mt-2 font-medium text-primary-strong hover:text-primary-darker"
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
            className="overflow-hidden rounded-xl border border-line bg-surface shadow-xs"
          >
            <header className="flex flex-col gap-3 border-b border-line bg-surface-subtle/70 px-4 py-3.5 sm:px-5">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <FileCode2 className="h-4 w-4 shrink-0 text-primary" />
                <h2 className="text-base font-semibold tracking-tight text-ink">
                  {selectedArtifact.title}
                </h2>
                <span className="rounded bg-primary-soft px-1.5 py-0.5 font-mono text-[11px] text-primary-strong ring-1 ring-inset ring-primary-line">
                  {selectedArtifact.artifact_id}
                </span>
              </div>
              {selectedArtifact.description && (
                <p className="max-w-prose text-sm leading-6 text-ink-muted">
                  {selectedArtifact.description}
                </p>
              )}
              <p className="text-xs text-ink-subtle">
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
          <div className="rounded-xl border border-dashed border-line-strong bg-surface p-8 text-center text-sm text-ink-subtle">
            Select an artifact to preview it.
          </div>
        )}
      </section>
    </div>
  )
}
