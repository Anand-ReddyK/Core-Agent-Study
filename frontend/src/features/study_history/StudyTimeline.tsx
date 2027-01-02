import { useEffect, useState } from 'react'
import { Anchor, BookOpen, CheckCircle2, FileCode2, XCircle } from 'lucide-react'
import { api, getErrorMessage } from '../../api/client'
import type { StudyTimelineEvent } from '../../api/runtimeTypes'
import { navigate } from '../../lib/router'
import { AssessmentReceipt } from './AssessmentReceipt'

function formatScore(score: number | null): string {
  if (score === null) return '—'
  return Number.isInteger(score) ? `${score}/4` : `${score.toFixed(2)}/4`
}

function statusBadgeClass(status: string): string {
  switch (status) {
    case 'pending':
      return 'bg-warning-soft-hover text-warning-text-deep'
    case 'approved':
      return 'bg-success-soft-hover text-success-text-deep'
    case 'adjusted':
      return 'bg-info-soft-hover text-info-text-strong'
    case 'skipped':
      return 'bg-surface-strong text-ink-secondary'
    case 'generated':
      return 'bg-primary-soft text-primary-strong'
    default:
      return 'bg-surface-muted text-ink-muted'
  }
}

function AssessmentEvent({ event }: { event: StudyTimelineEvent }) {
  const proposed = event.payload.proposed
  const recorded = event.payload.recorded
  const proposedFields =
    proposed && typeof proposed === 'object' ? (proposed as Record<string, unknown>) : {}
  const recordedFields =
    recorded && typeof recorded === 'object' ? (recorded as Record<string, unknown>) : null

  return (
    <li
      data-testid={`timeline-event-${event.id}`}
      data-kind={event.kind}
      data-status={event.status}
      className="rounded-lg border border-line bg-surface p-3 text-xs shadow-xs"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 items-start gap-2">
          <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning-text-strong" />
          <div className="min-w-0">
            <p className="font-semibold text-ink">
              Assessment · {event.subtopic_title || event.subtopic_id || event.title}
            </p>
            <p className="mt-0.5 text-ink-subtle">
              Proposed score {formatScore(event.proposed_score)}
            </p>
          </div>
        </div>
        <span
          className={`rounded-full px-2 py-0.5 text-[10px] font-medium capitalize ${statusBadgeClass(
            event.status,
          )}`}
        >
          {event.status}
        </span>
      </div>

      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-ink-secondary">
        {event.recorded_score !== null && (
          <span>Recorded score: {formatScore(event.recorded_score)}</span>
        )}
        {event.mastery !== null && (
          <span>Calculated mastery: {formatScore(event.mastery)}</span>
        )}
      </div>
      {event.rationale && (
        <p className="mt-1.5 text-ink-secondary">
          <span className="font-medium text-ink-soft">Rationale:</span> {event.rationale}
        </p>
      )}

      <details className="mt-2">
        <summary className="cursor-pointer text-[11px] font-medium text-primary-strong">
          Assessment details
        </summary>
        <dl className="mt-1.5 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-[11px] text-ink-subtle">
          {Object.entries({ ...proposedFields, ...(recordedFields ?? {}) }).map(
            ([key, value]) => (
              <div key={key} className="contents">
                <dt className="font-medium text-ink-muted">{key}</dt>
                <dd className="min-w-0 break-words font-mono text-ink-secondary">
                  {typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean'
                    ? String(value)
                    : JSON.stringify(value)}
                </dd>
              </div>
            ),
          )}
        </dl>
      </details>
    </li>
  )
}

function VisualArtifactEvent({ event }: { event: StudyTimelineEvent }) {
  const description =
    typeof event.payload.description === 'string' ? event.payload.description : ''
  const artifactId = event.artifact_id || ''
  return (
    <li
      data-testid={`timeline-event-${event.id}`}
      data-kind={event.kind}
      className="rounded-lg border border-primary-line bg-primary-soft/30 p-3 text-xs shadow-xs"
    >
      <div className="flex min-w-0 items-start gap-2">
        <FileCode2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" />
        <div className="min-w-0 flex-1">
          <p className="font-semibold text-ink">
            Visual Artifact · {event.title || artifactId}
          </p>
          <p className="font-mono text-[10px] text-ink-subtle">{artifactId}</p>
          {description && <p className="mt-1 text-ink-secondary">{description}</p>}
          {artifactId && (
            <a
              href={`#/artifacts/${encodeURIComponent(artifactId)}`}
              data-testid={`timeline-artifact-link-${artifactId}`}
              onClick={(ev) => {
                ev.preventDefault()
                navigate({ view: 'artifact', artifactId })
              }}
              className="mt-1.5 inline-flex font-medium text-primary-strong hover:text-primary-darker"
            >
              Open Visual Artifact
            </a>
          )}
        </div>
      </div>
    </li>
  )
}

function LessonPageEvent({ event }: { event: StudyTimelineEvent }) {
  const subtopicId =
    event.subtopic_id ||
    (typeof event.payload.lesson_page_subtopic_id === 'string'
      ? event.payload.lesson_page_subtopic_id
      : null)
  const hasGeneratedPage =
    event.kind === 'lesson_page' &&
    Boolean(subtopicId) &&
    event.payload.has_lesson_page !== false
  const reason =
    typeof event.payload.generated_reason === 'string'
      ? event.payload.generated_reason
      : event.status

  return (
    <li
      data-testid={`timeline-event-${event.id}`}
      data-kind={event.kind}
      className="rounded-lg border border-info-line bg-info-soft/30 p-3 text-xs shadow-xs"
    >
      <div className="flex min-w-0 items-start gap-2">
        <BookOpen className="mt-0.5 h-3.5 w-3.5 shrink-0 text-info-text" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="font-semibold text-ink">
              Lesson Page · {event.subtopic_title || subtopicId || event.title}
            </p>
            {reason && (
              <span className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${statusBadgeClass(event.status)}`}>
                {reason}
              </span>
            )}
          </div>
          {hasGeneratedPage && subtopicId ? (
            <a
              href={`#/subjects/${encodeURIComponent(event.subject_id)}/lessons?subtopic=${encodeURIComponent(subtopicId)}`}
              data-testid={`timeline-lesson-page-link-${subtopicId}`}
              onClick={(ev) => {
                ev.preventDefault()
                navigate({
                  view: 'subject',
                  subjectId: event.subject_id,
                  tab: 'lessons',
                  subtopicId,
                })
              }}
              className="mt-1.5 inline-flex font-medium text-info-text-strong hover:text-info-text"
            >
              Open Lesson Page
            </a>
          ) : (
            <p className="mt-1 flex items-center gap-1 text-ink-subtle">
              <XCircle className="h-3 w-3" /> No Lesson Page was generated.
            </p>
          )}
        </div>
      </div>
    </li>
  )
}

export function StudyTimeline({
  sessionId,
  refreshKey,
}: {
  sessionId: string
  refreshKey?: string | number
}) {
  const [events, setEvents] = useState<StudyTimelineEvent[]>([])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    setError(null)
    api.sessions
      .timeline(sessionId, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return
        const byId = new Map<string, StudyTimelineEvent>()
        for (const event of res.events) {
          byId.set(event.id, event)
        }
        setEvents(
          Array.from(byId.values()).sort(
            (a, b) => a.position - b.position || a.created_at.localeCompare(b.created_at),
          ),
        )
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        // Older sessions or unavailable history render without a fabricated timeline.
        setEvents([])
        if (!(err instanceof Error && 'status' in err && (err as { status?: number }).status === 404)) {
          setError(getErrorMessage(err))
        }
      })
    return () => controller.abort()
  }, [sessionId, refreshKey])

  if (events.length === 0 && !error) return null

  return (
    <section
      data-testid={`study-timeline-${sessionId}`}
      aria-label="Study timeline"
      className="rounded-lg border border-line bg-surface p-3 shadow-xs"
    >
      <div className="mb-2 flex items-center justify-between gap-2">
        <h3 className="flex items-center gap-1.5 text-sm font-semibold text-ink">
          <Anchor className="h-3.5 w-3.5 text-primary" />
          Study Timeline
        </h3>
        <span className="text-[10px] text-ink-faint">
          {events.length} event{events.length === 1 ? '' : 's'}
        </span>
      </div>
      {error && (
        <p className="text-xs text-danger-text-deep">Timeline unavailable: {error}</p>
      )}
      {events.length > 0 && (
        <ol className="space-y-2">
          {events.map((event) => {
            if (event.kind === 'assessment') {
              if (typeof event.payload.revision === 'number') {
                return <li key={event.id}><AssessmentReceipt initialEvent={event} /></li>
              }
              return <AssessmentEvent key={event.id} event={event} />
            }
            if (event.kind === 'visual_artifact') {
              return <VisualArtifactEvent key={event.id} event={event} />
            }
            if (event.kind === 'lesson_page') {
              return <LessonPageEvent key={event.id} event={event} />
            }
            return (
              <li
                key={event.id}
                data-testid={`timeline-event-${event.id}`}
                className="rounded-lg border border-line bg-surface p-3 text-xs"
              >
                {event.title || event.kind}
              </li>
            )
          })}
        </ol>
      )}
    </section>
  )
}
