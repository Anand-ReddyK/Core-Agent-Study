import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import type { Interaction, InteractionAnswer } from '../../api/interactions'
import { VerificationNotice } from '../../components/VerificationNotice'

const kindLabels: Record<Interaction['kind'], string> = {
  clarification: 'Clarification',
  question: 'Study question',
  proposal: 'Proposal',
  confirmation: 'Confirmation',
  review: 'Review',
  escalation: 'Escalation',
}

const questionLabels: Record<NonNullable<Interaction['question_type']>, string> = {
  understanding_check: 'Understanding check',
  diagnostic_probe: 'Diagnostic probe',
  formal_assessment: 'Formal assessment',
}

export const interactionSecondaryButton = 'rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-muted focus-visible:outline-2 focus-visible:outline-primary-focus disabled:opacity-50'

const responseFormats = { text: 'Text', choice: 'Choice', code: 'Code' }
type ResponseFormat = keyof typeof responseFormats

export function InteractionCard({ interaction, descriptionId, children }: {
  interaction: Interaction
  descriptionId?: string
  children?: ReactNode
}) {
  const headingId = useId()
  const { kind, question_type: type, status, resolution, choices, history } = interaction
  const title = (type && questionLabels[type]) || kindLabels[kind]
  const answer = resolution?.answer
  const usedHint = history.some(({ action }) => action === 'hint')
  const hasFeedback = usedHint || Boolean(interaction.feedback)
  const reviewFinding = kind === 'review' &&
    (resolution?.action === 'caution' || resolution?.action === 'correction_needed')
    ? resolution.action : null
  const statusLabel = kind === 'review' && !interaction.blocking ? 'No response required' : {
    pending: children ? 'Awaiting response' : 'Pending',
    resolved: kind === 'question' ? 'Answered' : 'Resolved',
    cancelled: 'Cancelled',
  }[status]

  return (
    <section
      aria-labelledby={headingId}
      className={`min-w-0 space-y-3 rounded-xl border p-4 text-sm ${
        status === 'pending' && children ? 'border-primary-line-strong bg-surface' : 'border-line bg-surface'
      }`}
    >
      <header className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h4 id={headingId} className="font-semibold text-ink">{title}</h4>
        <span className="text-xs font-medium text-ink-secondary">{statusLabel}</span>
      </header>
      <div id={descriptionId} className="max-w-[70ch] space-y-1.5">
        {status === 'pending' && interaction.assessment_subtopic_id && (
          <p className="text-xs font-medium text-ink-secondary">Your answer will be scored and the result saved automatically.</p>
        )}
        {reviewFinding ? <VerificationNotice verification={{ status: reviewFinding, note: interaction.prompt }} /> :
          <p className="whitespace-pre-wrap wrap-anywhere text-ink">{interaction.prompt}</p>}
        {interaction.instructions && (
          <p className="whitespace-pre-wrap wrap-anywhere text-ink-secondary">{interaction.instructions}</p>
        )}
      </div>
      {(hasFeedback || children) && (
        <div
          role={children ? 'status' : undefined}
          className={hasFeedback ? 'rounded-lg bg-surface-muted px-3 py-2 text-ink-secondary' : 'sr-only'}
        >
          {hasFeedback && (
            <>
              <p className="text-xs font-semibold text-ink">{usedHint ? 'Hint used' : 'Feedback'}</p>
              {interaction.feedback && <p className="whitespace-pre-wrap wrap-anywhere">{interaction.feedback}</p>}
            </>
          )}
        </div>
      )}
      {answer && (
        <div className="space-y-1 text-ink-secondary">
          <p className="text-xs font-semibold text-ink">Your answer</p>
          {answer.kind === 'code' ? (
            <pre className="overflow-x-auto rounded-lg bg-surface-muted p-3"><code>{answer.value}</code></pre>
          ) : (
            <p className="whitespace-pre-wrap wrap-anywhere">
              {answer.kind === 'unknown' ? 'I don’t know' :
                (answer.kind === 'choice' ? choices.find(({ id }) => id === answer.value)?.label : null) ?? answer.value}
            </p>
          )}
        </div>
      )}
      {children}
    </section>
  )
}

export interface QuestionIssue {
  message: string
  invalid?: 'format' | 'answer'
  refresh?: boolean
}

export function QuestionAnswerForm({ question, descriptionId, busy, issue, focusRequested, onAnswer, onRefresh }: {
  question: Interaction
  descriptionId: string
  busy: boolean
  issue: QuestionIssue | null
  focusRequested: number
  onAnswer: (answer: InteractionAnswer) => void
  onRefresh: () => void
}) {
  const formRef = useRef<HTMLFormElement>(null)
  const focusedRequest = useRef<number | undefined>(undefined)
  const fieldId = useId()
  const issueId = useId()
  const formats = (Object.keys(responseFormats) as ResponseFormat[]).filter(
    (kind) => question.allowed_answers.includes(kind),
  )
  const [selectedFormat, setSelectedFormat] = useState<ResponseFormat>()
  const format = selectedFormat && formats.includes(selectedFormat) ? selectedFormat : formats[0]
  const [drafts, setDrafts] = useState({ text: '', code: '', choice: '' })
  const value = format ? drafts[format] : ''
  const disabled = busy || Boolean(issue?.refresh)
  const invalidAnswer = issue?.invalid === 'answer'
  const invalidFormat = issue?.invalid === 'format'
  const answerDescription = invalidAnswer ? `${issueId} ${descriptionId}` : descriptionId

  useEffect(() => {
    if (busy || focusedRequest.current === focusRequested) return
    focusedRequest.current = focusRequested
    const form = formRef.current
    const control = form?.querySelector<HTMLElement>('[aria-invalid="true"]') ??
      form?.querySelector<HTMLElement>('select:not(:disabled), textarea:not(:disabled), input:not(:disabled), button:not(:disabled)')
    control?.focus()
  }, [busy, focusRequested])

  return (
    <form
      ref={formRef}
      className="space-y-2"
      aria-busy={busy}
      onSubmit={(event) => {
        event.preventDefault()
        if (!disabled && format && value.trim()) onAnswer({ kind: format, value })
      }}
    >
      {formats.length > 1 && (
        <label className="flex flex-wrap items-center gap-2 text-xs font-medium text-ink">
          Answer format
          <select
            className="rounded-lg border border-line-strong bg-surface px-2 py-1.5 focus-visible:outline-2 focus-visible:outline-primary-focus disabled:opacity-60"
            disabled={disabled}
            aria-invalid={invalidFormat || undefined}
            aria-describedby={invalidFormat ? `${issueId} ${descriptionId}` : descriptionId}
            value={format}
            onChange={(event) => setSelectedFormat(event.target.value as ResponseFormat)}
          >
            {formats.map((kind) => <option key={kind} value={kind}>{responseFormats[kind]}</option>)}
          </select>
        </label>
      )}
      {format === 'choice' && (
        <fieldset disabled={disabled} className="space-y-1.5 disabled:opacity-60">
          <legend className="text-xs font-medium text-ink">Choose an answer</legend>
          {question.choices.map((choice) => (
            <label key={choice.id} className="flex items-baseline gap-2 rounded-lg border border-line bg-surface px-3 py-2 text-ink">
              <input
                className="shrink-0 accent-primary focus-visible:outline-2 focus-visible:outline-primary-focus"
                type="radio"
                name={fieldId}
                aria-invalid={invalidAnswer || undefined}
                aria-describedby={answerDescription}
                checked={value === choice.id}
                onChange={() => setDrafts((previous) => ({ ...previous, choice: choice.id }))}
              />
              <span className="min-w-0 wrap-anywhere">{choice.label}</span>
            </label>
          ))}
        </fieldset>
      )}
      {(format === 'text' || format === 'code') && (
        <div className="space-y-1">
          <label htmlFor={fieldId} className="block text-xs font-medium text-ink">
            {format === 'code' ? 'Your code' : 'Your answer'}
          </label>
          <textarea
            id={fieldId}
            rows={format === 'code' ? 5 : 3}
            maxLength={20_000}
            spellCheck={format === 'code' ? false : undefined}
            disabled={disabled}
            aria-invalid={invalidAnswer || undefined}
            aria-describedby={answerDescription}
            value={value}
            onChange={(event) => {
              const next = event.target.value
              setDrafts((previous) => ({ ...previous, [format]: next }))
            }}
            className={`block max-h-60 w-full resize-y rounded-lg border border-line-strong bg-surface px-3 py-2 focus-visible:outline-2 focus-visible:outline-primary-focus disabled:opacity-60 ${format === 'code' ? 'font-mono' : ''}`}
          />
        </div>
      )}
      {issue && (
        <p id={issueId} role="alert" className="rounded-lg bg-danger-soft px-3 py-2 text-sm text-danger-text-strong">
          {issue.message}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {format && (
          <button
            type="submit"
            disabled={disabled || !value.trim()}
            className="rounded-lg bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover focus-visible:outline-2 focus-visible:outline-primary-focus disabled:opacity-50"
          >
            Submit answer
          </button>
        )}
        {question.allowed_answers.includes('hint') && (
          <button
            type="button"
            disabled={disabled}
            aria-describedby={descriptionId}
            onClick={() => onAnswer({ kind: 'hint' })}
            className={interactionSecondaryButton}
          >
            Ask for a hint
          </button>
        )}
        {question.allowed_answers.includes('unknown') && (
          <button
            type="button"
            disabled={disabled}
            aria-describedby={descriptionId}
            onClick={() => onAnswer({ kind: 'unknown' })}
            className={interactionSecondaryButton}
          >
            I don’t know
          </button>
        )}
        {issue?.refresh && (
          <button type="button" disabled={busy} onClick={onRefresh} className={interactionSecondaryButton}>
            Refresh question
          </button>
        )}
      </div>
    </form>
  )
}
