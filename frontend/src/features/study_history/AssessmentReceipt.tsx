import { useEffect, useState, type FormEvent } from 'react'
import { CheckCircle2 } from 'lucide-react'
import { api, getErrorMessage } from '../../api/client'
import type { StudyTimelineEvent, ToolCallSummary } from '../../api/runtimeTypes'

function object(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' ? value as Record<string, unknown> : {}
}

export function readAssessmentReceipt(tool: ToolCallSummary): StudyTimelineEvent | null {
  if (tool.name !== 'record_formal_assessment' || tool.status !== 'ok') return null
  try {
    const output = typeof tool.output === 'string' ? JSON.parse(tool.output) : tool.output
    const event = object(object(output).assessment)
    return typeof event.id === 'string' && typeof event.session_id === 'string' &&
      event.kind === 'assessment' && typeof object(event.payload).revision === 'number'
      ? event as unknown as StudyTimelineEvent
      : null
  } catch {
    return null
  }
}

function score(value: number) {
  return `${Number(value.toFixed(2))}/4`
}

export function AssessmentReceipt({ initialEvent, reload = false }: {
  initialEvent: StudyTimelineEvent
  reload?: boolean
}) {
  const [updated, setUpdated] = useState<StudyTimelineEvent | null>(null)
  const [challenging, setChallenging] = useState(false)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const event = updated && Number(updated.payload.revision) >= Number(initialEvent.payload.revision) ? updated : initialEvent
  const { id, session_id: sessionId, payload } = event
  const original = object(payload.original)
  const recorded = object(payload.recorded)
  const task = object(payload.task)
  const progress = object(payload.progress)
  const challenges = Array.isArray(payload.challenges) ? payload.challenges.map(object) : []
  const target = event.subtopic_title || event.subtopic_id || 'study task'

  useEffect(() => {
    if (!reload) return
    const controller = new AbortController()
    api.sessions.assessment(sessionId, id, controller.signal).then((current) => {
      if (controller.signal.aborted) return
      setUpdated((previous) => Number(previous?.payload.revision) > Number(current.payload.revision) ? previous : current)
    }).catch(() => {
      // The saved receipt still renders when the latest revision cannot be fetched.
    })
    return () => controller.abort()
  }, [id, sessionId, reload])

  async function submitChallenge(submission: FormEvent<HTMLFormElement>) {
    submission.preventDefault()
    if (!reason.trim() || busy) return
    setBusy(true)
    setError(null)
    try {
      const current = await api.sessions.challengeAssessment(sessionId, id, Number(payload.revision), reason.trim())
      setUpdated(current)
      setChallenging(false)
      setReason('')
    } catch (failure) {
      setError(getErrorMessage(failure))
      try {
        const current = await api.sessions.assessment(sessionId, id)
        setUpdated(current)
      } catch {
        // Keep the existing receipt and the learner's challenge text.
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <section aria-label={`Assessment for ${target}`} className="space-y-2 rounded-xl border border-line bg-surface-subtle px-3 py-2.5 text-xs">
      <div className="flex items-start gap-2">
        <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-success-text-deep" aria-hidden />
        <div className="min-w-0">
          <p className="font-semibold text-ink" aria-live="polite">
            {event.status === 'adjudicated' ? 'Assessment reviewed' : 'Assessment recorded'}
          </p>
          <p className="break-words text-ink-secondary">{target}</p>
        </div>
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-ink-secondary">
        {event.recorded_score !== null && <span className="font-semibold tabular-nums text-ink">Score {score(event.recorded_score)}</span>}
        {event.mastery !== null && <span>Mastery {score(event.mastery)}</span>}
        {typeof progress.confidence === 'number' && <span>Confidence {Math.round(progress.confidence * 100)}%</span>}
      </div>
      <p className="break-words text-ink-secondary">{event.rationale}</p>
      <details>
        <summary className="cursor-pointer rounded-sm font-medium text-primary-strong focus-visible:outline-2 focus-visible:outline-primary-focus">
          Assessment evidence and history
        </summary>
        <div className="mt-2 space-y-2 break-words text-ink-secondary">
          {typeof task.prompt === 'string' && <p>{task.prompt}</p>}
          {typeof recorded.answer_summary === 'string' && <p className="whitespace-pre-wrap">{recorded.answer_summary}</p>}
          <p className="capitalize">{String(recorded.independence ?? '')} · {String(recorded.hints ?? 0)} hints</p>
          {typeof original.score === 'number' && challenges.length > 0 && (
            <div>
              <p className="font-semibold">Original score {score(original.score)}</p>
              <p>{String(original.rationale ?? '')}</p>
            </div>
          )}
          {challenges.length > 0 && (
            <ol className="space-y-2">
              {challenges.map((challenge) => (
                <li key={String(challenge.revision)}>
                  <p className="font-semibold">Review {String(challenge.revision)} · {score(Number(challenge.score))}</p>
                  <p>Challenge: {String(challenge.reason)}</p>
                  <p>{String(challenge.rationale)}</p>
                </li>
              ))}
            </ol>
          )}
        </div>
      </details>
      {challenging ? (
        <form className="space-y-2" onSubmit={submitChallenge}>
          <label className="block font-medium text-ink">
            Why should this score be reviewed?
            <textarea
              required maxLength={20000} rows={2} value={reason}
              onChange={(e) => setReason(e.target.value)} disabled={busy}
              className="mt-1 block w-full rounded-lg border border-line-strong bg-surface px-2 py-1.5 focus-visible:outline-2 focus-visible:outline-primary-focus"
            />
          </label>
          {error && <p role="alert" className="text-danger-text-deep">{error}</p>}
          <div className="flex flex-wrap gap-3">
            <button type="submit" disabled={busy || !reason.trim()} className="rounded-lg bg-primary px-3 py-1.5 font-medium text-on-accent hover:bg-primary-hover focus-visible:outline-2 focus-visible:outline-primary-focus disabled:opacity-50">
              {busy ? 'Reviewing…' : 'Submit challenge'}
            </button>
            <button type="button" disabled={busy} onClick={() => { setChallenging(false); setError(null) }} className="rounded-sm font-medium text-ink-secondary focus-visible:outline-2 focus-visible:outline-primary-focus">
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <button type="button" onClick={() => setChallenging(true)} className="rounded-sm font-medium text-primary-strong hover:underline focus-visible:outline-2 focus-visible:outline-primary-focus">
          Challenge assessment
        </button>
      )}
    </section>
  )
}
