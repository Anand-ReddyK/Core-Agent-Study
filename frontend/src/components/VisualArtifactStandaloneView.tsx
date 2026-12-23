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
        className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
      >
        <ArrowLeft className="h-4 w-4" />
        Back to Home Hub
      </button>

      {loading && (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
          Loading Visual Artifact…
        </div>
      )}

      {error && <FeedbackBanner tone="error" message={error} />}

      {artifact && (
        <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs sm:p-5">
          <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <FileCode2 className="h-4 w-4 shrink-0 text-indigo-600" />
                <h1 className="text-lg font-semibold tracking-tight text-slate-900">
                  {artifact.title}
                </h1>
                <span className="rounded bg-indigo-50 px-1.5 py-0.5 font-mono text-[11px] text-indigo-700 ring-1 ring-indigo-200">
                  {artifact.artifact_id}
                </span>
              </div>
              {artifact.description && (
                <p className="text-sm text-slate-600">{artifact.description}</p>
              )}
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-1.5 font-mono text-[11px] text-slate-500">
              <span className="rounded bg-slate-100 px-1.5 py-0.5">
                {artifact.subject_id}
              </span>
              {artifact.subtopic_id && (
                <span className="rounded bg-slate-100 px-1.5 py-0.5">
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
