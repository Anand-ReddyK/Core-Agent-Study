import { useEffect, useMemo, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import { Download, FileCode2, RefreshCw } from 'lucide-react'
import { api, getErrorMessage } from '../api/client'
import type {
  LessonPageResponse,
  VisualArtifactResponse,
} from '../api/types'
import { formatDateTime } from '../lib/format'
import { FeedbackBanner } from './ui/FeedbackBanner'
import { VisualArtifactFrame } from './VisualArtifactFrame'

interface LessonPageViewerProps {
  page: LessonPageResponse
  onRefresh: () => void | Promise<void>
  onExport?: () => void | Promise<void>
  refreshing?: boolean
  exporting?: boolean
}

function reasonLabel(reason: string): string {
  switch (reason) {
    case 'low_score_auto':
      return 'Auto-generated after low score'
    case 'manual_refresh':
      return 'Manually refreshed'
    case 'on_demand':
      return 'Generated on demand'
    default:
      return reason || 'Lesson Page'
  }
}

export function LessonPageViewer({
  page,
  onRefresh,
  onExport,
  refreshing = false,
  exporting = false,
}: LessonPageViewerProps) {
  const [fetchedArtifacts, setFetchedArtifacts] = useState<
    Record<string, VisualArtifactResponse>
  >({})
  const [artifactError, setArtifactError] = useState<string | null>(null)

  const resolvedIds = useMemo(
    () => page.embedded_artifact_ids ?? [],
    [page.embedded_artifact_ids],
  )
  const presentIds = useMemo(
    () => new Set((page.embedded_artifacts ?? []).map((a) => a.artifact_id)),
    [page.embedded_artifacts],
  )
  const missingIds = useMemo(
    () =>
      resolvedIds.filter(
        (id) => !presentIds.has(id) && !(id in fetchedArtifacts),
      ),
    [resolvedIds, presentIds, fetchedArtifacts],
  )
  const missingKey = missingIds.join('|')

  useEffect(() => {
    if (!missingKey) return
    const controller = new AbortController()
    const ids = missingKey.split('|')
    setArtifactError(null)
    Promise.all(
      ids.map(async (id) => {
        try {
          const artifact = await api.visualArtifacts.get(id, controller.signal)
          return artifact
        } catch (err) {
          if (!controller.signal.aborted) {
            setArtifactError(getErrorMessage(err))
          }
          return null
        }
      }),
    ).then((items) => {
      if (controller.signal.aborted) return
      const next: Record<string, VisualArtifactResponse> = {}
      for (const item of items) {
        if (item) next[item.artifact_id] = item
      }
      if (Object.keys(next).length > 0) {
        setFetchedArtifacts((prev) => ({ ...prev, ...next }))
      }
    })
    return () => controller.abort()
  }, [missingKey])

  useEffect(() => {
    setFetchedArtifacts({})
    setArtifactError(null)
  }, [page.subtopic_id])

  const artifacts = useMemo(() => {
    const byId = new Map<string, VisualArtifactResponse>()
    for (const artifact of page.embedded_artifacts ?? []) {
      byId.set(artifact.artifact_id, artifact)
    }
    for (const artifact of Object.values(fetchedArtifacts)) {
      byId.set(artifact.artifact_id, artifact)
    }
    if (resolvedIds.length === 0) {
      return page.embedded_artifacts ?? []
    }
    return resolvedIds
      .map((id) => byId.get(id))
      .filter((artifact): artifact is VisualArtifactResponse => Boolean(artifact))
  }, [page.embedded_artifacts, resolvedIds, fetchedArtifacts])

  return (
    <div
      data-testid="lesson-page-viewer"
      className="flex flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs"
    >
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 bg-slate-50/70 px-4 py-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="truncate text-base font-semibold tracking-tight text-slate-900">
              {page.subtopic_title || page.subtopic_id}
            </h1>
            <span
              data-testid="lesson-generated-reason"
              title={reasonLabel(page.generated_reason)}
              className="rounded-full bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700 ring-1 ring-inset ring-indigo-200"
            >
              {page.generated_reason || 'lesson_page'}
            </span>
          </div>
          <p className="text-[11px] text-slate-500">
            Updated {formatDateTime(page.updated_at)} ·{' '}
            <span className="font-mono">{page.subtopic_id}</span>
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-testid="lesson-page-refresh"
            disabled={refreshing}
            onClick={() => void onRefresh()}
            className="inline-flex items-center gap-1.5 rounded-md bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`}
            />
            Generate / Refresh Lesson Page
          </button>
          {onExport && (
            <button
              type="button"
              data-testid="lesson-page-export"
              disabled={exporting}
              onClick={() => void onExport()}
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              <Download className="h-3.5 w-3.5" />
              Export HTML
            </button>
          )}
        </div>
      </header>

      {artifactError && (
        <div className="px-4 pt-3">
          <FeedbackBanner
            tone="error"
            message={artifactError}
            onDismiss={() => setArtifactError(null)}
          />
        </div>
      )}

      <div className="space-y-5 p-4 sm:p-5">
        {page.summary_markdown.trim() && (
          <section
            data-testid="lesson-summary"
            className="markdown-body rounded-lg bg-slate-50/50 p-4 text-sm ring-1 ring-slate-100"
          >
            <ReactMarkdown>{page.summary_markdown}</ReactMarkdown>
          </section>
        )}

        {(page.anchors ?? []).length > 0 && (
          <section className="space-y-2.5">
            <h2 className="text-sm font-semibold tracking-tight text-slate-900">
              Teaching Anchors
            </h2>
            <div className="grid gap-2.5">
              {page.anchors.map((anchor) => (
                <article
                  key={anchor.id}
                  data-testid={`lesson-anchor-${anchor.id}`}
                  className="rounded-lg border border-slate-200 bg-white p-3.5"
                >
                  <h3 className="text-sm font-semibold text-slate-900">
                    {anchor.title}
                  </h3>
                  <div className="mt-1.5 space-y-1 text-xs text-slate-600">
                    {anchor.scenario && (
                      <p>
                        <span className="font-medium text-slate-700">
                          Scenario:
                        </span>{' '}
                        {anchor.scenario}
                      </p>
                    )}
                    {anchor.explanation_hook && (
                      <p>
                        <span className="font-medium text-slate-700">
                          Hook:
                        </span>{' '}
                        {anchor.explanation_hook}
                      </p>
                    )}
                    {anchor.mental_model && (
                      <p>
                        <span className="font-medium text-slate-700">
                          Mental model:
                        </span>{' '}
                        {anchor.mental_model}
                      </p>
                    )}
                  </div>
                </article>
              ))}
            </div>
          </section>
        )}

        {artifacts.length > 0 && (
          <section className="space-y-2.5">
            <h2 className="text-sm font-semibold tracking-tight text-slate-900">
              Visual Artifacts
            </h2>
            <div className="grid gap-3">
              {artifacts.map((artifact) => (
                <article
                  key={artifact.artifact_id}
                  data-testid={`lesson-artifact-${artifact.artifact_id}`}
                  className="rounded-lg border border-slate-200 bg-white p-3.5"
                >
                  <div className="mb-2 flex flex-wrap items-center gap-2">
                    <FileCode2 className="h-4 w-4 shrink-0 text-indigo-600" />
                    <h3 className="text-sm font-semibold text-slate-900">
                      {artifact.title}
                    </h3>
                    <span className="rounded bg-indigo-50 px-1.5 py-0.5 font-mono text-[11px] text-indigo-700 ring-1 ring-indigo-200">
                      {artifact.artifact_id}
                    </span>
                  </div>
                  {artifact.description && (
                    <p className="mb-2 text-xs text-slate-600">
                      {artifact.description}
                    </p>
                  )}
                  <VisualArtifactFrame artifact={artifact} />
                </article>
              ))}
            </div>
          </section>
        )}
      </div>
    </div>
  )
}
