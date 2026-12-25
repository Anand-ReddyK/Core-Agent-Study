import {
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { Activity, BarChart3, Bug, RefreshCw, ShieldCheck, X } from 'lucide-react'
import { api, getErrorMessage } from '../../api/client'
import type {
  BuilderDebugEvent,
  BuilderDebugPrompt,
  BuilderDebugPromptMessage,
  BuilderDebugRunDetail,
  BuilderDebugRunSummary,
  BuilderDebugUsageReport,
  SubjectDraftState,
  SubjectValidationError,
} from '../../api/runtimeTypes'
import { formatDateTime } from '../../lib/format'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'
import {
  PromptRawView,
  PromptSections,
  PromptViewToggle,
  type PromptSection,
  type PromptView,
} from '../../components/InspectorPrompt'
import {
  UsageInspectorPanel,
  kindRowsFromGroups,
  type InspectorUsageReport,
} from '../../components/InspectorUsage'
import {
  buildLocalValidationEntries,
  buildRunValidationEntries,
  type ApplyGateDiagnostic,
  type ValidationLogEntry,
} from './builderDebugValidation'
import { BuilderActionChainPanel } from './BuilderActionChainPanel'
import {
  mergeBuilderDebugEvents,
  mergeBuilderDebugRuns,
} from './builderActionChain'

const NO_LIVE_DEBUG_EVENTS: BuilderDebugEvent[] = []

export interface BuilderValidationContext {
  draft?: SubjectDraftState | null
  isEditable: boolean
  clientValidationErrors?: SubjectValidationError[]
  error?: string | null
  errorCode?: string | null
  errorField?: string | null
  errorAt?: string | null
  applyGate?: ApplyGateDiagnostic | null
}

export interface BuilderDebugInspectorProps {
  open: boolean
  onClose: () => void
  mode: 'create' | 'edit'
  recordId?: string | null
  validation?: BuilderValidationContext
  liveDebugEvents?: BuilderDebugEvent[]
  refreshKey?: string | number
}

type InspectorTabId = string

function asPlainRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

function messageContentToText(content: unknown): string {
  if (typeof content === 'string') return content
  if (content === null || content === undefined) return ''
  try {
    return JSON.stringify(content, null, 2) ?? ''
  } catch {
    return String(content)
  }
}

function builderPromptRawText(
  messages: BuilderDebugPromptMessage[] | null | undefined,
): string {
  if (!messages) return ''
  return JSON.stringify(messages, null, 2)
}

function builderPromptSections(
  messages: BuilderDebugPromptMessage[] | null | undefined,
): PromptSection[] {
  if (!messages) return []
  const sections: PromptSection[] = []
  const counts = new Map<string, number>()
  const push = (idBase: string, title: string, content: string) => {
    if (!content) return
    const count = counts.get(idBase) ?? 0
    counts.set(idBase, count + 1)
    const id = count === 0 ? idBase : `${idBase}-${count + 1}`
    sections.push({ id, title, content })
  }
  const pretty = (value: unknown) => JSON.stringify(value, null, 2) ?? String(value)

  messages.forEach((message, index) => {
    const role = String(message.role || 'user').toLowerCase()
    const text = messageContentToText(message.content)
    if (role === 'system') {
      push('system-rules', 'System rules', text)
      return
    }
    if (role === 'assistant') {
      push('previous-response', 'Previous model response', text)
      return
    }
    if (role !== 'user') {
      push(`message-${index + 1}`, `${role} message`, text)
      return
    }

    let parsed: unknown = null
    try {
      parsed = JSON.parse(text)
    } catch {
      parsed = null
    }
    const record = asPlainRecord(parsed)
    if (!record) {
      push(
        index === 1 ? 'learner-message' : 'retry-feedback',
        index === 1 ? 'Learner message & action' : 'Validation & retry feedback',
        text,
      )
      return
    }

    if (
      ('validation_feedback' in record || 'tool_result' in record || 'instruction' in record) &&
      !('draft' in record) &&
      !('current_values' in record) &&
      !('learner_message' in record)
    ) {
      push('validation-feedback', 'Validation & retry feedback', pretty(record))
      return
    }

    const consumed = new Set<string>()
    const draftBundle: Record<string, unknown> = {}
    for (const key of [
      'mode',
      'draft_id',
      'revision',
      'draft',
      'current_values',
      'proposals',
    ]) {
      if (key in record) {
        draftBundle[key] = record[key]
        consumed.add(key)
      }
    }
    if (Object.keys(draftBundle).length > 0) {
      push('draft-current-values', 'Draft & current values', pretty(draftBundle))
    }
    const learnerBundle: Record<string, unknown> = {}
    for (const key of ['learner_message', 'action']) {
      if (key in record) {
        learnerBundle[key] = record[key]
        consumed.add(key)
      }
    }
    if (Object.keys(learnerBundle).length > 0) {
      push('learner-message', 'Learner message & action', pretty(learnerBundle))
    }
    if ('conversation' in record) {
      push('conversation-history', 'Conversation history', pretty(record.conversation))
      consumed.add('conversation')
    }
    const groundingBundle: Record<string, unknown> = {}
    for (const key of ['grounding', 'research']) {
      if (key in record) {
        groundingBundle[key] = record[key]
        consumed.add(key)
      }
    }
    if (Object.keys(groundingBundle).length > 0) {
      push('research-grounding', 'Research & grounding context', pretty(groundingBundle))
    }
    if ('existing_subject' in record) {
      push('existing-subject', 'Existing Subject context', pretty(record.existing_subject))
      consumed.add('existing_subject')
    }
    if ('handoff' in record) {
      push('edit-handoff', 'Edit handoff context', pretty(record.handoff))
      consumed.add('handoff')
    }
    if ('validation_feedback' in record) {
      push(
        'validation-feedback',
        'Validation & retry feedback',
        pretty(record.validation_feedback),
      )
      consumed.add('validation_feedback')
    }
    const remaining: Record<string, unknown> = {}
    for (const [key, value] of Object.entries(record)) {
      if (!consumed.has(key)) remaining[key] = value
    }
    if (Object.keys(remaining).length > 0) {
      const isFeedback =
        'tool_result' in remaining || 'instruction' in remaining
      push(
        isFeedback ? 'validation-feedback' : 'other-captured-payload',
        isFeedback ? 'Validation & retry feedback' : 'Other captured payload',
        pretty(remaining),
      )
    }
  })
  return sections
}

function severityBadgeClass(severity: string): string {
  if (severity === 'passed' || severity === 'ok') {
    return 'bg-success-soft text-success-text-deep ring-success-line'
  }
  if (severity === 'error' || severity === 'failed' || severity === 'blocked') {
    return 'bg-danger-soft text-danger-text-deep ring-danger-line'
  }
  if (severity === 'warning') {
    return 'bg-warning-soft text-warning-text-deep ring-warning-line'
  }
  return 'bg-info-soft text-info-text-strong ring-info-line'
}

function severityLabel(severity: string): string {
  if (severity === 'passed') return 'Passed'
  if (severity === 'error') return 'Error'
  if (severity === 'warning') return 'Warning'
  if (severity === 'blocked') return 'Blocked'
  return 'Info'
}

function runLabel(run: BuilderDebugRunSummary): string {
  return [
    run.action || 'message',
    run.status,
    formatDateTime(run.started_at),
    run.run_id,
    run.debug_captured ? null : 'payload not captured',
  ]
    .filter(Boolean)
    .join(' · ')
}

function RunValidationCardView({
  card,
}: {
  card: ReturnType<typeof buildRunValidationEntries>[number]
}) {
  return (
    <article
      data-testid="builder-validation-card"
      data-name={card.name}
      data-kind={card.kind}
      data-status={card.status}
      data-severity={card.severity}
      className="rounded-xl border border-line bg-surface p-3.5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <span
            className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ring-1 ring-inset ${severityBadgeClass(card.severity)}`}
          >
            {severityLabel(card.severity)}
          </span>
          <h4 className="text-xs font-semibold text-ink">{card.name}</h4>
          {card.attempt !== null && (
            <span className="rounded bg-surface-muted px-1.5 py-0.5 font-mono text-[10px] text-ink-muted">
              Attempt {String(card.attempt)}
            </span>
          )}
          {card.check && (
            <span className="rounded bg-surface-subtle px-1.5 py-0.5 font-mono text-[10px] text-ink-subtle">
              {card.check}
            </span>
          )}
        </div>
        <span className="font-mono text-[10px] text-ink-faint">
          {formatDateTime(card.timestamp)}
        </span>
      </div>

      {(card.outcome || card.retryDecision || card.durationMs !== null) && (
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-ink-muted">
          {card.outcome && (
            <span>
              Outcome:{' '}
              <strong className="font-medium text-ink-secondary">{card.outcome}</strong>
            </span>
          )}
          {card.retryDecision && (
            <span>
              Retry:{' '}
              <strong className="font-medium text-ink-secondary">
                {card.retryDecision}
              </strong>
            </span>
          )}
          {card.durationMs !== null && <span>Duration: {card.durationMs} ms</span>}
        </div>
      )}

      {card.payloadUnavailableReason && (
        <p
          data-testid="builder-validation-not-captured"
          className="mt-2 rounded-lg border border-dashed border-line-strong bg-surface-subtle/70 px-3 py-2 text-[11px] text-ink-muted"
        >
          {card.payloadUnavailableReason}
        </p>
      )}

      {card.grounding && (
        <div
          data-testid="builder-validation-grounding"
          className="mt-2 space-y-1 rounded-lg border border-line-subtle bg-surface-subtle/60 px-3 py-2 text-[11px] text-ink-secondary"
        >
          <p className="font-semibold text-ink">Grounding check</p>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            {card.grounding.decision && (
              <span>
                Decision:{' '}
                <strong className="font-medium text-ink-secondary">
                  {card.grounding.decision}
                </strong>
              </span>
            )}
            {card.grounding.researchReady !== null && (
              <span>
                Research ready: {card.grounding.researchReady ? 'yes' : 'no'}
              </span>
            )}
            {card.grounding.ready !== null && (
              <span>Grounding ready: {card.grounding.ready ? 'yes' : 'no'}</span>
            )}
            {card.grounding.keyedSearchOk !== null && (
              <span>
                Keyed search: {card.grounding.keyedSearchOk ? 'ok' : 'failed'}
              </span>
            )}
            {card.grounding.readSourceCount !== null && (
              <span>Read sources: {card.grounding.readSourceCount}</span>
            )}
          </div>
          {card.grounding.message && (
            <p className="text-ink-muted">{card.grounding.message}</p>
          )}
          {Array.isArray(card.grounding.searchErrors) &&
            card.grounding.searchErrors.length > 0 && (
              <p className="text-danger-text-deep">
                Search errors: {card.grounding.searchErrors.length}
              </p>
            )}
        </div>
      )}

      {card.errors.length > 0 && (
        <ul className="mt-2 space-y-1.5">
          {card.errors.map((error, index) => (
            <li
              key={`${error.code}-${error.field ?? index}-${index}`}
              data-testid="builder-validation-error"
              className="rounded-lg border border-danger-line bg-danger-soft/50 px-3 py-2 text-[11px] leading-relaxed text-danger-text-deep"
            >
              <div className="flex flex-wrap items-center gap-x-2">
                <span className="font-mono font-semibold">{error.code}</span>
                {error.field && (
                  <span className="break-all font-mono text-ink-muted [overflow-wrap:anywhere]">
                    {error.field}
                  </span>
                )}
              </div>
              <p className="mt-0.5 break-words [overflow-wrap:anywhere]">
                {error.message}
              </p>
            </li>
          ))}
        </ul>
      )}
      {card.errors.length === 0 && card.errorCodes.length > 0 && (
        <p className="mt-2 text-[11px] text-ink-muted">
          Error codes:{' '}
          <span className="break-all font-mono [overflow-wrap:anywhere]">
            {card.errorCodes.join(', ')}
          </span>
        </p>
      )}

      {card.repairHistory.length > 0 && (
        <div
          data-testid="builder-validation-repair-history"
          className="mt-2 space-y-1.5 rounded-lg border border-line-subtle bg-surface-subtle/60 px-3 py-2 text-[11px]"
        >
          <p className="font-semibold text-ink">Repair history</p>
          {card.repairHistory.map((attempt, index) => (
            <div
              key={`${attempt.attempt ?? index}-${attempt.stage ?? 'attempt'}`}
              className="rounded border border-line-subtle bg-surface px-2.5 py-1.5"
            >
              <p className="text-ink-secondary">
                Attempt {attempt.attempt ?? index + 1}
                {attempt.stage ? ` · ${attempt.stage}` : ''}
              </p>
              {attempt.errors.length === 0 ? (
                <p className="text-ink-faint">No validation errors.</p>
              ) : (
                <ul className="mt-1 space-y-1">
                  {attempt.errors.map((error, errorIndex) => (
                    <li key={`${error.code}-${errorIndex}`} className="text-danger-text-deep">
                      <span className="font-mono">{error.code}</span>
                      {error.field ? ` · ${error.field}` : ''}: {error.message}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ))}
        </div>
      )}

      {card.truncated && (
        <p
          data-testid="builder-validation-truncated"
          className="mt-2 text-[11px] text-warning-text-deep"
        >
          Truncated fields: {card.truncatedFields.join(', ') || 'payload'}
        </p>
      )}

      {card.payloadCaptured &&
        (card.input !== null ||
          card.action !== null ||
          card.output !== null) && (
          <details className="mt-2 rounded-lg border border-line-subtle bg-surface-subtle/50">
            <summary className="cursor-pointer px-3 py-2 text-[11px] font-medium text-ink-secondary">
              Captured event payload
            </summary>
            <pre className="max-h-[30vh] overflow-auto whitespace-pre-wrap break-words border-t border-line-subtle px-3 py-2 font-mono text-[10px] leading-relaxed text-ink-secondary">
              {JSON.stringify(
                {
                  input: card.input,
                  action: card.action,
                  output: card.output,
                  metadata: card.metadata,
                },
                null,
                2,
              )}
            </pre>
          </details>
        )}
    </article>
  )
}

function LocalValidationEntryView({ entry }: { entry: ValidationLogEntry }) {
  return (
    <article
      data-testid="builder-validation-local-entry"
      data-stage={entry.stage}
      data-severity={entry.severity}
      className="grid min-w-0 gap-1 rounded-md border border-line bg-surface p-2 text-[11px] leading-relaxed sm:grid-cols-2"
    >
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
        <span className="break-all font-mono text-ink-muted [overflow-wrap:anywhere]">
          {entry.timestamp || '—'}
        </span>
        <span className="font-semibold text-ink">{entry.stage}</span>
        <span className="rounded bg-surface-muted px-1 font-semibold uppercase text-ink-secondary">
          {entry.severity}
        </span>
      </div>
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
        <span className="break-all font-mono text-ink-secondary [overflow-wrap:anywhere]">
          {entry.code}
        </span>
        <span className="break-all font-mono text-ink-muted [overflow-wrap:anywhere]">
          {entry.field || 'no field path'}
        </span>
      </div>
      <p className="min-w-0 break-words [overflow-wrap:anywhere] sm:col-span-2">
        {entry.message}
        {entry.outcome ? ` — ${entry.outcome}` : ''}
      </p>
      {entry.details && entry.details.length > 0 && (
        <ul className="list-disc space-y-0.5 pl-4 text-ink-muted sm:col-span-2">
          {entry.details.map((detail, index) => (
            <li key={`${detail}-${index}`}>{detail}</li>
          ))}
        </ul>
      )}
    </article>
  )
}

export function BuilderDebugInspector({
  open,
  onClose,
  mode,
  recordId,
  validation,
  liveDebugEvents = NO_LIVE_DEBUG_EVENTS,
  refreshKey,
}: BuilderDebugInspectorProps) {
  const [activeTab, setActiveTab] = useState<InspectorTabId>('prompt')
  const [runs, setRuns] = useState<BuilderDebugRunSummary[]>([])
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null)
  const [detail, setDetail] = useState<BuilderDebugRunDetail | null>(null)
  const [recordUsage, setRecordUsage] = useState<BuilderDebugUsageReport | null>(null)
  const [listLoading, setListLoading] = useState(false)
  const [listLoaded, setListLoaded] = useState(false)
  const [detailLoading, setDetailLoading] = useState(false)
  const [recordUsageLoading, setRecordUsageLoading] = useState(false)
  const [listError, setListError] = useState<string | null>(null)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [recordUsageError, setRecordUsageError] = useState<string | null>(null)
  const [reloadToken, setReloadToken] = useState(0)
  const [usageScope, setUsageScope] = useState<'run' | 'record'>('run')
  const [promptView, setPromptView] = useState<PromptView>('rendered')
  const [promptIndex, setPromptIndex] = useState(-1)
  const lastRefreshKeyRef = useRef<string | number | undefined>(undefined)
  const manualSelectionRef = useRef(false)
  const seenRunEndIdsRef = useRef<Set<string>>(new Set())
  const liveDebugEventsRef = useRef<BuilderDebugEvent[]>(liveDebugEvents)
  liveDebugEventsRef.current = liveDebugEvents

  const combinedRuns = useMemo(
    () =>
      mergeBuilderDebugRuns(runs, liveDebugEvents, {
        mode,
        recordId: recordId ?? null,
      }),
    [runs, liveDebugEvents, mode, recordId],
  )
  const selectedRun = combinedRuns.find((run) => run.run_id === selectedRunId) ?? null
  const liveEventsForSelected = useMemo(
    () => liveDebugEvents.filter((event) => event.run_id === selectedRunId),
    [liveDebugEvents, selectedRunId],
  )
  const selectedDetail =
    detail && detail.run.run_id === selectedRunId ? detail : null
  const selectedTimelineEvents = useMemo(
    () => mergeBuilderDebugEvents(selectedDetail?.events ?? [], liveEventsForSelected),
    [selectedDetail, liveEventsForSelected],
  )

  const reload = () => setReloadToken((value) => value + 1)

  useEffect(() => {
    setRecordUsage(null)
    setRecordUsageError(null)
    setRecordUsageLoading(false)
    setUsageScope('run')
  }, [open, mode, recordId])

  useEffect(() => {
    seenRunEndIdsRef.current = new Set()
  }, [mode, recordId])

  useEffect(() => {
    if (!open || !recordId) {
      manualSelectionRef.current = false
      setRuns([])
      setSelectedRunId(null)
      setListError(null)
      setListLoading(false)
      setListLoaded(false)
      return
    }
    let cancelled = false
    const controller = new AbortController()
    setListLoading(true)
    setListLoaded(false)
    setListError(null)
    const load =
      mode === 'edit'
        ? api.subjectEdits.debug(recordId, controller.signal)
        : api.subjectDrafts.debug(recordId, controller.signal)
    load
      .then((payload) => {
        if (cancelled) return
        setRuns(payload.runs)
      })
      .catch((err) => {
        if (cancelled || controller.signal.aborted) return
        setListError(getErrorMessage(err))
        setRuns([])
        setDetail(null)
      })
      .finally(() => {
        if (!cancelled && !controller.signal.aborted) {
          setListLoading(false)
          setListLoaded(true)
        }
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [open, mode, recordId, reloadToken])

  useEffect(() => {
    const newestRunId =
      combinedRuns.length > 0 ? combinedRuns[combinedRuns.length - 1].run_id : null
    setSelectedRunId((current) => {
      if (!newestRunId) {
        manualSelectionRef.current = false
        return null
      }
      if (current && combinedRuns.some((run) => run.run_id === current)) {
        return manualSelectionRef.current ? current : newestRunId
      }
      manualSelectionRef.current = false
      return newestRunId
    })
  }, [combinedRuns])

  useEffect(() => {
    if (refreshKey === undefined) return
    if (lastRefreshKeyRef.current === undefined) {
      lastRefreshKeyRef.current = refreshKey
      return
    }
    if (lastRefreshKeyRef.current === refreshKey) return
    lastRefreshKeyRef.current = refreshKey
    if (open) setReloadToken((value) => value + 1)
  }, [refreshKey, open])

  useEffect(() => {
    let newlyEnded = false
    for (const event of liveDebugEvents) {
      if (event.kind !== 'run_end') continue
      if (seenRunEndIdsRef.current.has(event.id)) continue
      seenRunEndIdsRef.current.add(event.id)
      newlyEnded = true
    }
    if (newlyEnded && open && recordId) {
      setReloadToken((value) => value + 1)
    }
  }, [liveDebugEvents, open, recordId])

  useEffect(() => {
    setPromptIndex(-1)
    setPromptView('rendered')
  }, [selectedRunId])

  useEffect(() => {
    if (!open || !recordId || usageScope !== 'record') return
    let cancelled = false
    const controller = new AbortController()
    setRecordUsageLoading(true)
    setRecordUsageError(null)
    const load =
      mode === 'edit'
        ? api.subjectEdits.debugUsage(recordId, controller.signal)
        : api.subjectDrafts.debugUsage(recordId, controller.signal)
    load
      .then((payload) => {
        if (cancelled) return
        setRecordUsage(payload)
      })
      .catch((err) => {
        if (cancelled || controller.signal.aborted) return
        setRecordUsage(null)
        setRecordUsageError(getErrorMessage(err))
      })
      .finally(() => {
        if (!cancelled && !controller.signal.aborted) setRecordUsageLoading(false)
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [open, mode, recordId, usageScope, reloadToken])

  useEffect(() => {
    if (!open || !recordId || !selectedRunId) {
      setDetail(null)
      setDetailLoading(false)
      setDetailError(null)
      return
    }
    let cancelled = false
    const controller = new AbortController()
    setDetailLoading(true)
    setDetailError(null)
    setDetail(null)
    const load =
      mode === 'edit'
        ? api.subjectEdits.debugRun(recordId, selectedRunId, controller.signal)
        : api.subjectDrafts.debugRun(recordId, selectedRunId, controller.signal)
    load
      .then((payload) => {
        if (cancelled) return
        setDetail(payload)
      })
      .catch((err) => {
        if (cancelled || controller.signal.aborted) return
        setDetail(null)
        if (
          liveDebugEventsRef.current.some(
            (event) => event.run_id === selectedRunId,
          )
        ) {
          return
        }
        setDetailError(getErrorMessage(err))
      })
      .finally(() => {
        if (!cancelled && !controller.signal.aborted) setDetailLoading(false)
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [open, mode, recordId, selectedRunId, reloadToken])

  useEffect(() => {
    if (!open) setActiveTab('prompt')
  }, [open])

  const prompts = detail?.prompts ?? []
  const activePromptIndex =
    promptIndex >= 0 && promptIndex < prompts.length
      ? promptIndex
      : Math.max(0, prompts.length - 1)
  const activePrompt: BuilderDebugPrompt | null = prompts[activePromptIndex] ?? null
  const promptSections = useMemo(
    () => builderPromptSections(activePrompt?.messages),
    [activePrompt],
  )
  const rawPromptText = useMemo(
    () => builderPromptRawText(activePrompt?.messages),
    [activePrompt],
  )
  const workSplitRows = useMemo(
    () =>
      kindRowsFromGroups(
        (usageScope === 'record' ? recordUsage?.groups : detail?.usage?.groups) ?? [],
        {
          foreground: 'Builder · Foreground',
          background: 'Background work',
        },
      ),
    [usageScope, recordUsage, detail],
  )
  const runValidationCards = useMemo(
    () => buildRunValidationEntries(detail?.validation ?? []),
    [detail],
  )
  const localValidationEntries = useMemo(
    () =>
      buildLocalValidationEntries({
        draft: validation?.draft ?? null,
        isEditable: validation?.isEditable ?? false,
        clientValidationErrors: validation?.clientValidationErrors ?? [],
        error: validation?.error ?? null,
        errorCode: validation?.errorCode ?? null,
        errorField: validation?.errorField ?? null,
        errorAt: validation?.errorAt ?? null,
        applyGate: validation?.applyGate ?? null,
      }),
    [
      validation?.draft,
      validation?.isEditable,
      validation?.clientValidationErrors,
      validation?.error,
      validation?.errorCode,
      validation?.errorField,
      validation?.errorAt,
      validation?.applyGate,
    ],
  )

  const tabs = [
    { id: 'prompt', label: 'Prompt', icon: Bug },
    { id: 'usage', label: 'Usage', icon: BarChart3 },
    { id: 'validation', label: 'Validation', icon: ShieldCheck },
    { id: 'action_chain', label: 'Action chain', icon: Activity },
  ]
  const showRunEmpty =
    !recordId ||
    (listLoaded && !listLoading && !listError && combinedRuns.length === 0)
  const showContentEmpty = showRunEmpty && activeTab !== 'validation'
  const showRunLoading =
    Boolean(recordId) &&
    combinedRuns.length === 0 &&
    !listError &&
    (!listLoaded || listLoading)
  const showDetailLoading =
    Boolean(selectedRunId) &&
    !selectedDetail &&
    !detailError &&
    !showRunLoading &&
    !showRunEmpty &&
    liveEventsForSelected.length === 0

  return (
    <Dialog.Root
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onClose()
      }}
    >
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-40 bg-overlay backdrop-blur-[1px]" />
        <Dialog.Viewport className="fixed inset-0 z-50 flex justify-end">
          <Dialog.Popup
            data-testid="builder-debug-inspector"
            className="flex h-full w-full max-w-3xl flex-col border-l border-line bg-surface shadow-2xl outline-none"
          >
            <div className="flex shrink-0 items-start justify-between gap-3 border-b border-line px-5 py-4 sm:px-6">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <Bug className="h-4 w-4 shrink-0 text-warning-text-strong" />
                  <Dialog.Title className="text-base font-semibold text-ink">
                    Builder Inspector
                  </Dialog.Title>
                </div>
                <Dialog.Description className="mt-0.5 truncate font-mono text-xs text-ink-subtle">
                  {mode} · {recordId ?? '—'}
                </Dialog.Description>
              </div>
              <div className="flex shrink-0 items-center gap-1">
                <button
                  type="button"
                  onClick={reload}
                  aria-label="Refresh inspector data"
                  title="Refresh inspector data"
                  className="rounded-md p-1.5 text-ink-faint transition hover:bg-surface-muted hover:text-ink-secondary"
                >
                  <RefreshCw
                    className={`h-4 w-4 ${listLoading || detailLoading ? 'animate-spin' : ''}`}
                  />
                </button>
                <Dialog.Close
                  aria-label="Close builder debug inspector"
                  className="rounded-md p-1.5 text-ink-faint transition hover:bg-surface-muted hover:text-ink-secondary"
                >
                  <X className="h-4 w-4" />
                </Dialog.Close>
              </div>
            </div>

            <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-line bg-surface px-4 py-2 sm:px-6">
              <label className="flex min-w-0 flex-1 items-center gap-2 text-[11px] font-medium text-ink-muted">
                <span>Run</span>
                <select
                  aria-label="Select builder run"
                  data-testid="builder-run-select"
                  value={selectedRunId ?? ''}
                  disabled={combinedRuns.length === 0}
                  onChange={(event) => {
                    manualSelectionRef.current = true
                    setSelectedRunId(event.target.value || null)
                  }}
                  className="min-w-0 flex-1 rounded-md border border-line-strong bg-surface px-2 py-1 font-mono text-[11px] text-ink focus:border-primary-focus focus:outline-none disabled:opacity-50"
                >
                  {combinedRuns.length === 0 ? (
                    <option value="">No runs recorded</option>
                  ) : (
                    combinedRuns.map((run) => (
                      <option key={run.run_id} value={run.run_id}>
                        {runLabel(run)}
                      </option>
                    ))
                  )}
                </select>
              </label>
              {selectedRun && (
                <span
                  data-testid="builder-run-status"
                  className="shrink-0 rounded-full bg-surface-muted px-2 py-0.5 text-[10px] font-semibold text-ink-secondary ring-1 ring-line"
                >
                  {selectedRun.status}
                </span>
              )}
            </div>

            <div
              role="tablist"
              aria-label="Builder inspector sections"
              className="flex shrink-0 gap-1 overflow-x-auto border-b border-line bg-surface-subtle px-4 sm:px-6"
            >
              {tabs.map((tab) => {
                const Icon = tab.icon
                const selected = activeTab === tab.id
                return (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    id={`builder-inspector-tab-${tab.id}`}
                    aria-selected={selected}
                    aria-controls={`builder-inspector-panel-${tab.id}`}
                    onClick={() => setActiveTab(tab.id)}
                    className={`inline-flex shrink-0 items-center gap-1.5 border-b-2 px-3 py-2.5 text-xs font-medium transition ${
                      selected
                        ? 'border-primary text-primary-strong'
                        : 'border-transparent text-ink-subtle hover:text-ink-soft'
                    }`}
                  >
                    <Icon className="h-3.5 w-3.5" />
                    {tab.label}
                  </button>
                )
              })}
            </div>

            <div
              id={`builder-inspector-panel-${activeTab}`}
              role="tabpanel"
              aria-labelledby={`builder-inspector-tab-${activeTab}`}
              className="min-h-0 flex-1 overflow-y-auto px-5 py-4 sm:px-6"
            >
              {listError && (
                <div className="mb-4">
                  <FeedbackBanner
                    tone="error"
                    message={listError}
                    onDismiss={() => setListError(null)}
                  />
                </div>
              )}
              {detailError && (
                <div className="mb-4">
                  <FeedbackBanner
                    tone="error"
                    message={detailError}
                    onDismiss={() => setDetailError(null)}
                  />
                </div>
              )}
              {recordUsageError && (
                <div className="mb-4">
                  <FeedbackBanner
                    tone="error"
                    message={recordUsageError}
                    onDismiss={() => setRecordUsageError(null)}
                  />
                </div>
              )}

              {showRunLoading ? (
                <p
                  data-testid="builder-debug-loading"
                  className="py-8 text-center text-xs text-ink-subtle"
                >
                  Loading builder runs…
                </p>
              ) : showContentEmpty ? (
                <div
                  data-testid="builder-debug-empty"
                  className="rounded-xl border border-dashed border-line-strong bg-surface-subtle/70 p-5 text-xs leading-relaxed text-ink-faint"
                >
                  {recordId
                    ? 'No builder runs recorded yet. Run a Builder turn with Debug Mode on to capture diagnostics.'
                    : 'Load a Subject Draft or edit to inspect builder runs.'}
                </div>
              ) : showDetailLoading ? (
                <p
                  data-testid="builder-debug-detail-loading"
                  className="py-8 text-center text-xs text-ink-subtle"
                >
                  Loading run detail…
                </p>
              ) : activeTab === 'prompt' ? (
                <div className="space-y-4">
                  {!detail ? null : prompts.length === 0 ? (
                    <div
                      data-testid="builder-prompt-empty"
                      className="rounded-xl border border-dashed border-line-strong bg-surface-subtle/70 p-5 text-xs leading-relaxed text-ink-faint"
                    >
                      No model attempts were captured for this run.
                    </div>
                  ) : (
                    <div className="space-y-3">
                      <label className="flex flex-wrap items-center gap-2 text-[11px] font-medium text-ink-muted">
                        <span>Attempt</span>
                        <select
                          aria-label="Select prompt attempt"
                          data-testid="builder-prompt-attempt-select"
                          value={activePromptIndex}
                          onChange={(event) =>
                            setPromptIndex(Number(event.target.value))
                          }
                          className="rounded-md border border-line-strong bg-surface px-2 py-1 font-mono text-[11px] text-ink focus:border-primary-focus focus:outline-none"
                        >
                          {prompts.map((prompt, index) => (
                            <option key={prompt.event_id ?? index} value={index}>
                              Attempt {prompt.attempt ?? index + 1}
                              {prompt.status ? ` · ${prompt.status}` : ''}
                            </option>
                          ))}
                        </select>
                      </label>

                      <div
                        data-testid="builder-prompt-meta"
                        className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-xl border border-line bg-surface-subtle px-3.5 py-2.5 text-[11px] text-ink-muted"
                      >
                        <span>
                          Provider:{' '}
                          <strong className="font-mono text-ink-secondary">
                            {activePrompt?.provider_id || '—'}
                          </strong>
                        </span>
                        <span>
                          Model:{' '}
                          <strong className="font-mono text-ink-secondary">
                            {activePrompt?.model_id || '—'}
                          </strong>
                        </span>
                        <span>
                          Attempt:{' '}
                          <strong className="text-ink-secondary">
                            {activePrompt?.attempt ?? activePromptIndex + 1}
                          </strong>
                        </span>
                        {activePrompt?.status && (
                          <span>
                            Status:{' '}
                            <strong className="text-ink-secondary">
                              {activePrompt.status}
                            </strong>
                          </span>
                        )}
                        <span>
                          Payload:{' '}
                          <strong className="text-ink-secondary">
                            {activePrompt?.payload_captured ? 'Captured' : 'Not captured'}
                          </strong>
                        </span>
                      </div>

                      {activePrompt?.payload_captured ? (
                        <div className="space-y-3">
                          {activePrompt.truncated && (
                            <p
                              data-testid="builder-prompt-truncated"
                              className="rounded-lg border border-warning-line bg-warning-soft/50 px-3 py-2 text-[11px] text-warning-text-deep"
                            >
                              Truncated fields:{' '}
                              {activePrompt.truncated_fields.join(', ') || 'payload'}
                            </p>
                          )}
                          <PromptViewToggle
                            view={promptView}
                            viewLabel="Builder prompt view"
                            onChange={setPromptView}
                          />
                          {promptView === 'raw' ? (
                            <PromptRawView
                              rawText={rawPromptText}
                              testIdPrefix="builder-prompt"
                            />
                          ) : (
                            <PromptSections
                              sections={promptSections}
                              testIdPrefix="builder-prompt"
                              emptyMessage="No readable sections were found in the captured builder prompt."
                            />
                          )}
                        </div>
                      ) : (
                        <div
                          data-testid="builder-prompt-not-captured"
                          className="space-y-2 rounded-xl border border-dashed border-line-strong bg-surface-subtle/70 p-5"
                        >
                          <p className="text-sm font-medium text-ink-secondary">
                            Prompt payload not captured
                          </p>
                          <p className="text-xs leading-relaxed text-ink-subtle">
                            {activePrompt?.payload_unavailable_reason ||
                              'payload not captured — Debug Mode was off'}
                          </p>
                          <p className="text-[11px] text-ink-faint">
                            Turn on Debug Mode before the Builder turn to capture exact model
                            inputs. Payloads are never reconstructed from later draft state.
                          </p>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              ) : activeTab === 'usage' ? (
                <div className="space-y-4">
                  <div
                    role="group"
                    aria-label="Builder usage scope"
                    data-testid="builder-usage-scope-toggle"
                    className="inline-flex items-center gap-0.5 rounded-lg border border-line bg-surface-subtle p-0.5"
                  >
                    <button
                      type="button"
                      aria-pressed={usageScope === 'run'}
                      onClick={() => setUsageScope('run')}
                      className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                        usageScope === 'run'
                          ? 'bg-surface text-ink shadow-xs'
                          : 'text-ink-muted hover:text-ink'
                      }`}
                    >
                      Selected run
                    </button>
                    <button
                      type="button"
                      aria-pressed={usageScope === 'record'}
                      onClick={() => setUsageScope('record')}
                      className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                        usageScope === 'record'
                          ? 'bg-surface text-ink shadow-xs'
                          : 'text-ink-muted hover:text-ink'
                      }`}
                    >
                      All runs
                    </button>
                  </div>
                  <UsageInspectorPanel
                    usage={
                      (usageScope === 'record'
                        ? recordUsage
                        : detail?.usage ?? null) as InspectorUsageReport | null
                    }
                    loading={
                      usageScope === 'record'
                        ? recordUsageLoading && !recordUsage
                        : detailLoading && !detail
                    }
                    loadingLabel={
                      usageScope === 'record'
                        ? 'Loading all-runs builder usage…'
                        : 'Loading builder usage…'
                    }
                    workSplitRows={workSplitRows}
                    workSplitSubtitle="Builder foreground calls are separated from background helper work."
                    legendNote={
                      <>
                        <strong>—</strong> means the provider did not report that metric (missing
                        usage). <strong>0</strong> or <strong>0%</strong> means a real reported zero.
                        Foreground bars are Builder model calls; background bars are helper work.
                      </>
                    }
                    scopeNote={
                      <span data-testid="builder-usage-scope">
                        {usageScope === 'record' ? (
                          <>
                            Scoped to {mode === 'edit' ? 'edit' : 'draft'} {recordId ?? '—'} · all
                            runs
                            {recordUsage &&
                            Object.keys(recordUsage.by_run ?? {}).length > 0
                              ? ` (${Object.keys(recordUsage.by_run ?? {}).length} runs)`
                              : ''}
                            . Aggregates every Builder run recorded for this{' '}
                            {mode === 'edit' ? 'edit' : 'draft'} and stays available even when
                            prompt capture is off.
                          </>
                        ) : (
                          <>
                            Scoped to {mode === 'edit' ? 'edit' : 'draft'} {recordId ?? '—'} · run{' '}
                            {selectedRunId ?? '—'}. Usage is attributed to this Builder run and
                            stays available even when prompt capture is off.
                          </>
                        )}
                      </span>
                    }
                    providerSubtitle="Token usage grouped by the provider that served each Builder call."
                    modelSubtitle="Token usage grouped by model, including models that differ from the current picker."
                    roleSubtitle="Builder, verifier, summary, visualize, title, and compaction calls stay distinct."
                    callContext={(call) => {
                      const parts: string[] = []
                      if (call.builder_run_id) parts.push(`Run ${call.builder_run_id}`)
                      if (
                        call.builder_attempt !== null &&
                        call.builder_attempt !== undefined
                      ) {
                        parts.push(`Attempt ${call.builder_attempt}`)
                      }
                      if (call.builder_record_id) {
                        parts.push(
                          `${mode === 'edit' ? 'Edit' : 'Draft'} ${call.builder_record_id}`,
                        )
                      }
                      return parts.length > 0 ? parts.join(' · ') : null
                    }}
                    summaryAriaLabel="Builder usage totals"
                  />
                </div>
              ) : activeTab === 'validation' ? (
                <div className="space-y-5">
                  <section className="space-y-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-xs font-semibold text-ink">Run validation</h3>
                      <span className="rounded-full bg-surface-muted px-1.5 py-0.5 text-[10px] font-semibold text-ink-muted">
                        {runValidationCards.length}
                      </span>
                    </div>
                    <p className="text-[11px] leading-relaxed text-ink-subtle">
                      Per-attempt validation, retry/repair, and grounding decisions captured for
                      this run when Debug Mode was on. Payloads are not reconstructed for runs
                      recorded with Debug Mode off.
                    </p>
                    {runValidationCards.length === 0 ? (
                      <div
                        data-testid="builder-validation-empty"
                        className="rounded-xl border border-dashed border-line-strong bg-surface-subtle/70 p-4 text-xs text-ink-faint"
                      >
                        No validation events recorded for this run.
                      </div>
                    ) : (
                      <div className="space-y-2.5">
                        {runValidationCards.map((card) => (
                          <RunValidationCardView key={card.id} card={card} />
                        ))}
                      </div>
                    )}
                  </section>

                  <section className="space-y-2.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-xs font-semibold text-ink">
                        Repair, validation &amp; gate diagnostics
                      </h3>
                      <span className="rounded-full bg-surface-muted px-1.5 py-0.5 text-[10px] font-semibold text-ink-muted">
                        {localValidationEntries.length}
                      </span>
                    </div>
                    <p className="text-[11px] leading-relaxed text-ink-subtle">
                      Draft validation and repair traces plus the{' '}
                      {mode === 'edit' ? 'Apply changes' : 'Create Subject'} gate diagnostic for
                      the current {mode === 'edit' ? 'edit' : 'draft'}.
                    </p>
                    {localValidationEntries.length === 0 ? (
                      <div
                        data-testid="builder-validation-local-empty"
                        className="rounded-xl border border-dashed border-line-strong bg-surface-subtle/70 p-4 text-xs text-ink-faint"
                      >
                        No draft validation or gate diagnostics recorded.
                      </div>
                    ) : (
                      <div className="space-y-1.5">
                        {localValidationEntries.map((entry, index) => (
                          <LocalValidationEntryView
                            key={`${entry.id}-${index}`}
                            entry={entry}
                          />
                        ))}
                      </div>
                    )}
                  </section>
                </div>
              ) : activeTab === 'action_chain' ? (
                <BuilderActionChainPanel
                  mode={mode}
                  recordId={recordId ?? null}
                  run={selectedRun}
                  events={selectedTimelineEvents}
                />
              ) : detail ? (
                <div className="rounded-xl border border-dashed border-line-strong bg-surface-subtle/70 p-5 text-xs text-ink-faint">
                  No inspector content available for this tab.
                </div>
              ) : null}
            </div>
          </Dialog.Popup>
        </Dialog.Viewport>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
