import { AlertTriangle, Sparkles } from 'lucide-react'
import type { ReadinessResult, ResearchBatchContext } from '../api/runtimeTypes'
import { neutralizeSourceMaterialWording } from '../lib/sourceMaterialWording'

interface PackMissingBannerProps {
  readiness: ReadinessResult
  title?: string
  message?: string
  testId?: string
  onLaunchResearch?: (ctx: ResearchBatchContext) => void
  onDismiss: () => void
}

export function PackMissingBanner({
  readiness,
  title = 'Source material required before learning',
  message,
  testId = 'pack-missing-prompt',
  onLaunchResearch,
  onDismiss,
}: PackMissingBannerProps) {
  const missingNames = Array.from(
    new Set([
      ...readiness.missing_subtopics.map((s) => s.title),
      ...readiness.sibling_unpacked.map((s) => s.title),
    ]),
  )
  const missingIds = Array.from(
    new Set([
      ...readiness.missing_subtopics.map((s) => s.id),
      ...readiness.sibling_unpacked.map((s) => s.id),
    ]),
  )

  return (
    <div
      role="alert"
      data-testid={testId}
      className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-warning-line-strong bg-warning-soft p-4 text-xs text-warning-text-darkest"
    >
      <div className="flex items-start gap-2.5">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning-text" />
        <div className="space-y-1">
          <p className="font-semibold text-warning-text-darkest">{title}</p>
          {message && (
            <p className="text-warning-text-darker">
              {neutralizeSourceMaterialWording(message).replace(/\*\*/g, '')}
            </p>
          )}
          <p className="text-warning-text-darker">
            Topic <strong>{readiness.topic_title || readiness.topic_id}</strong> is missing
            current source material for:{' '}
            {missingNames.join(', ') || readiness.subtopic_id}.
          </p>
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        {onLaunchResearch && readiness.topic_id && (
          <button
            type="button"
            onClick={() => {
              onLaunchResearch({
                topicId: readiness.topic_id ?? undefined,
                topicTitle: readiness.topic_title ?? undefined,
                subtopicIds: missingIds.length > 0 ? missingIds : undefined,
              })
              onDismiss()
            }}
            className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent shadow-xs hover:bg-primary-solid-hover"
          >
            <Sparkles className="h-3.5 w-3.5" />
            Research Topic Batch
          </button>
        )}
        <button
          type="button"
          onClick={onDismiss}
          className="rounded-md border border-warning-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-warning-text-darker hover:bg-warning-soft-hover"
        >
          Dismiss
        </button>
      </div>
    </div>
  )
}
