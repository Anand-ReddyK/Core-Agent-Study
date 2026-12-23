import { useEffect, useState } from 'react'
import { ArrowLeft, FileCode2 } from 'lucide-react'
import { api, getErrorMessage } from '../api/client'
import type { VisualArtifactResponse } from '../api/types'
import { navigate } from '../lib/router'
import { VisualArtifactFrame } from './VisualArtifactFrame'
import { FeedbackBanner } from './ui/FeedbackBanner'

export function VisualArtifactStandaloneView({ artifactId }: { artifactId: string }) {
  const [artifact, setArtifact] = useState<VisualArtifactResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setArtifact(null)
    setError(null)
    api.visualArtifacts
      .get(artifactId, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return
        setArtifact(data)
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        setError(getErrorMessage(err))
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [artifactId])

  return (
    <div className="space-y-4">
      <button
        type="button"
        onClick={() => navigate({ view: 'home' })}
        className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm font-medium text-ink-secondary hover:bg-surface-subtle"
      >
        <ArrowLeft className="h-4 w-4" />
        Back to Home Hub
      </button>

      {loading && (
        <div className="rounded-xl border border-line bg-surface p-8 text-center text-sm text-ink-subtle">
          Loading Visual Artifact…
        </div>
      )}

      {error && <FeedbackBanner tone="error" message={error} />}

      {artifact && (
        <section className="rounded-xl border border-line bg-surface p-4 shadow-xs sm:p-5">
          <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <FileCode2 className="h-4 w-4 shrink-0 text-primary" />
                <h1 className="text-lg font-semibold tracking-tight text-ink">
                  {artifact.title}
                </h1>
                <span className="rounded bg-primary-soft px-1.5 py-0.5 font-mono text-[11px] text-primary-strong ring-1 ring-primary-line">
                  {artifact.artifact_id}
                </span>
              </div>
              {artifact.description && (
                <p className="text-sm text-ink-muted">{artifact.description}</p>
              )}
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-1.5 font-mono text-[11px] text-ink-subtle">
              <span className="rounded bg-surface-muted px-1.5 py-0.5">
                {artifact.subject_id}
              </span>
              {artifact.subtopic_id && (
                <span className="rounded bg-surface-muted px-1.5 py-0.5">
                  {artifact.subtopic_id}
                </span>
              )}
            </div>
          </div>
          <VisualArtifactFrame artifact={artifact} />
        </section>
      )}
    </div>
  )
}
