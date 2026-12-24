import { useEffect, useState } from 'react'
import { CheckCircle2, ClipboardCheck, SkipForward } from 'lucide-react'
import type {
  AssessmentConfirmPayload,
  AssessmentEvidenceContext,
  AssessmentFollowUp,
  AssessmentIndependence,
  AssessmentKind,
} from '../api/runtimeTypes'

export type { AssessmentConfirmPayload }

const CONTEXT_OPTIONS: Array<{ value: AssessmentEvidenceContext; label: string }> = [
  { value: 'diagnostic', label: 'diagnostic (non-scoring)' },
  { value: 'formative', label: 'formative' },
  { value: 'immediate_correction', label: 'immediate_correction' },
  { value: 'interview', label: 'interview' },
  { value: 'retention', label: 'retention' },
]

const KIND_OPTIONS: AssessmentKind[] = ['recall', 'application', 'retention']
const INDEPENDENCE_OPTIONS: AssessmentIndependence[] = ['independent', 'hinted', 'assisted']
const FOLLOW_UP_OPTIONS: AssessmentFollowUp[] = ['handled', 'partial', 'missed', 'not_assessed']

export function isAssessmentConfirmation(payload: unknown): payload is AssessmentConfirmPayload {
  return Boolean(
    payload &&
      typeof payload === 'object' &&
      (payload as { type?: unknown }).type === 'assessment_confirmation' &&
      typeof (payload as { subtopic_id?: unknown }).subtopic_id === 'string' &&
      (payload as { proposed?: unknown }).proposed &&
      typeof (payload as { proposed?: unknown }).proposed === 'object',
  )
}

interface AssessmentConfirmCardProps {
  payload: AssessmentConfirmPayload
  busy?: boolean
  onResume: (value: unknown) => void
}

function normalizeIndependence(
  hints: number,
  independence: AssessmentIndependence,
): AssessmentIndependence {
  return hints > 0 && independence === 'independent' ? 'hinted' : independence
}

export function AssessmentConfirmCard({
  payload,
  busy = false,
  onResume,
}: AssessmentConfirmCardProps) {
  const proposed = payload.proposed
  const initialHints = Math.max(0, Number(proposed.hints ?? 0))
  const [score, setScore] = useState<number>(() => Math.max(0, Math.min(4, Number(proposed.score ?? 0))))
  const [context, setContext] = useState<AssessmentEvidenceContext>(
    proposed.context ?? 'interview',
  )
  const [kind, setKind] = useState<AssessmentKind>(proposed.kind ?? 'application')
  const [independence, setIndependence] = useState<AssessmentIndependence>(() =>
    normalizeIndependence(initialHints, proposed.independence ?? 'independent'),
  )
  const [hints, setHints] = useState<number>(initialHints)
  const [followUp, setFollowUp] = useState<AssessmentFollowUp>(proposed.follow_up ?? 'handled')
  const [unseenScenario, setUnseenScenario] = useState<boolean>(
    proposed.unseen_scenario !== false,
  )
  const [answerSummary, setAnswerSummary] = useState<string>(proposed.answer_summary ?? '')

  useEffect(() => {
    const nextHints = Math.max(0, Number(payload.proposed.hints ?? 0))
    setScore(Math.max(0, Math.min(4, Number(payload.proposed.score ?? 0))))
    setContext(payload.proposed.context ?? 'interview')
    setKind(payload.proposed.kind ?? 'application')
    setIndependence(normalizeIndependence(nextHints, payload.proposed.independence ?? 'independent'))
    setHints(nextHints)
    setFollowUp(payload.proposed.follow_up ?? 'handled')
    setUnseenScenario(payload.proposed.unseen_scenario !== false)
    setAnswerSummary(payload.proposed.answer_summary ?? '')
  }, [payload])

  const handleHintsChange = (raw: string) => {
    const parsed = Math.max(0, Number.parseInt(raw || '0', 10) || 0)
    setHints(parsed)
    if (parsed > 0 && independence === 'independent') {
      setIndependence('hinted')
    }
  }

  const handleConfirm = () => {
    onResume({
      action: 'confirm',
      score,
      context,
      kind,
      independence: normalizeIndependence(hints, independence),
      hints,
      follow_up: followUp,
      unseen_scenario: unseenScenario,
      concept: proposed.concept,
      answer_summary: answerSummary,
    })
  }

  const isDiagnostic = context === 'diagnostic'
  const hasInvalidIndependence = hints > 0 && independence === 'independent'

  return (
    <div
      data-testid="assessment-confirm-card"
      className="space-y-3 rounded-xl border border-primary-line-strong bg-surface p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-line pb-2.5">
        <div className="flex items-start gap-2">
          <ClipboardCheck className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
          <div>
            <h4 className="text-sm font-semibold text-ink">
              Confirm Assessment Evidence
            </h4>
            <p className="text-xs text-ink-muted">
              <span>{payload.subtopic_title || payload.subtopic_id}</span>{' '}
              <span className="font-mono text-[11px] text-ink-faint">({payload.subtopic_id})</span>
            </p>
          </div>
        </div>
        {isDiagnostic ? (
          <span className="rounded-full bg-surface-muted px-2.5 py-0.5 text-[11px] font-medium text-ink-secondary ring-1 ring-line-strong">
            Non-scoring diagnostic
          </span>
        ) : (
          <span className="rounded-full bg-primary-soft px-2.5 py-0.5 text-[11px] font-medium text-primary-strong ring-1 ring-primary-line">
            Review &amp; Override
          </span>
        )}
      </div>

      {proposed.rationale && (
        <p className="rounded-lg bg-surface-subtle px-3 py-2 text-xs text-ink-secondary">
          {proposed.rationale}
        </p>
      )}

      {isDiagnostic && (
        <p className="rounded-lg border border-line bg-surface-subtle px-3 py-2 text-xs text-ink-secondary">
          Non-scoring: diagnostic evidence is logged for baseline tracking and does not affect
          mastery, confidence, or review schedule.
        </p>
      )}

      <div className="space-y-1">
        <span className="block text-xs font-medium text-ink-secondary">Score (0–4)</span>
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Assessment score">
          {[0, 1, 2, 3, 4].map((val) => {
            const active = Math.round(score) === val
            return (
              <button
                key={val}
                type="button"
                aria-label={`Score ${val}`}
                aria-pressed={active}
                disabled={busy}
                onClick={() => setScore(val)}
                className={`min-w-[2.5rem] rounded-lg border px-3 py-1.5 text-xs font-semibold transition ${
                  active
                    ? 'border-primary bg-primary-solid text-on-accent'
                    : 'border-line-strong bg-surface text-ink-secondary hover:bg-surface-subtle'
                }`}
              >
                {val}
              </button>
            )
          })}
        </div>
      </div>

      <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Evidence context</span>
          <select
            aria-label="Evidence context"
            value={context}
            disabled={busy}
            onChange={(e) => setContext(e.target.value as AssessmentEvidenceContext)}
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-xs focus:border-primary-focus focus:outline-none"
          >
            {CONTEXT_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </label>

        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Kind</span>
          <select
            aria-label="Kind"
            value={kind}
            disabled={busy}
            onChange={(e) => setKind(e.target.value as AssessmentKind)}
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-xs focus:border-primary-focus focus:outline-none"
          >
            {KIND_OPTIONS.map((opt) => (
              <option key={opt} value={opt}>
                {opt}
              </option>
            ))}
          </select>
        </label>

        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Independence</span>
          <select
            aria-label="Independence"
            value={independence}
            disabled={busy}
            onChange={(e) => setIndependence(e.target.value as AssessmentIndependence)}
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-xs focus:border-primary-focus focus:outline-none"
          >
            {INDEPENDENCE_OPTIONS.map((opt) => (
              <option
                key={opt}
                value={opt}
                disabled={opt === 'independent' && hints > 0}
              >
                {opt}
              </option>
            ))}
          </select>
          {hints > 0 && (
            <span className="mt-0.5 block text-[10px] text-warning-text-strong">
              Hints &gt; 0 require hinted or assisted independence.
            </span>
          )}
        </label>

        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Hints used</span>
          <input
            type="number"
            min={0}
            aria-label="Hints used"
            value={hints}
            disabled={busy}
            onChange={(e) => handleHintsChange(e.target.value)}
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-xs focus:border-primary-focus focus:outline-none"
          />
        </label>

        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Follow-up</span>
          <select
            aria-label="Follow-up"
            value={followUp}
            disabled={busy}
            onChange={(e) => setFollowUp(e.target.value as AssessmentFollowUp)}
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-xs focus:border-primary-focus focus:outline-none"
          >
            {FOLLOW_UP_OPTIONS.map((opt) => (
              <option key={opt} value={opt}>
                {opt}
              </option>
            ))}
          </select>
        </label>

        <label className="flex items-center gap-2 self-end pb-1.5 text-xs font-medium text-ink-secondary">
          <input
            type="checkbox"
            aria-label="Unseen scenario"
            checked={unseenScenario}
            disabled={busy}
            onChange={(e) => setUnseenScenario(e.target.checked)}
            className="h-3.5 w-3.5 rounded border-line-strong text-primary focus:ring-primary-focus"
          />
          <span>Unseen scenario</span>
        </label>
      </div>

      <label className="block text-xs">
        <span className="font-medium text-ink-secondary">Answer summary</span>
        <textarea
          aria-label="Answer summary"
          rows={2}
          value={answerSummary}
          disabled={busy}
          onChange={(e) => setAnswerSummary(e.target.value)}
          className="mt-1 w-full resize-none rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-xs focus:border-primary-focus focus:outline-none"
        />
      </label>

      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line pt-2.5">
        <button
          type="button"
          disabled={busy}
          onClick={() => onResume({ action: 'skip' })}
          className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-subtle disabled:opacity-50"
        >
          <SkipForward className="h-3.5 w-3.5" />
          Skip
        </button>
        <button
          type="button"
          disabled={busy || hasInvalidIndependence}
          onClick={handleConfirm}
          className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-3.5 py-1.5 text-xs font-medium text-on-accent shadow-xs hover:bg-primary-solid-hover disabled:opacity-50"
        >
          <CheckCircle2 className="h-3.5 w-3.5" />
          Confirm &amp; Record
        </button>
      </div>
    </div>
  )
}
