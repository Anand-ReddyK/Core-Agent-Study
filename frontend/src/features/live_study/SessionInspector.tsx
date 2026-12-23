import { useEffect, useMemo, useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import {
  Activity,
  BarChart3,
  Bug,
  RefreshCw,
  ShieldCheck,
  X,
} from 'lucide-react'
import { api, getErrorMessage } from '../../api/client'
import type {
  OpeningPromptResponse,
  SessionTurnOut,
  SessionUsageResponse,
  UsageAggregate,
  UsageGroupOut,
} from '../../api/runtimeTypes'
import type { SessionResponse } from '../../api/types'
import { formatDateTime } from '../../lib/format'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'
import { readVerification } from './LiveTranscript'

interface SessionInspectorProps {
  open: boolean
  onClose: () => void
  session: SessionResponse
  turns: SessionTurnOut[]
  promptCaptureEnabled: boolean
  onPromptCaptureChange?: (enabled: boolean) => Promise<unknown> | void
}

type InspectorTab = 'prompt' | 'usage' | 'verifier'
type PromptView = 'rendered' | 'raw'
type BarTone = 'foreground' | 'background'
type AggregateTokenField =
  | 'input_tokens'
  | 'output_tokens'
  | 'cached_input_tokens'
  | 'total_tokens'

interface ChartRow {
  key: string
  label: string
  aggregate: UsageAggregate
  tone: BarTone
}

const MISSING_AGGREGATE: UsageAggregate = {
  call_count: 0,
  input_tokens: null,
  output_tokens: null,
  cached_input_tokens: null,
  total_tokens: null,
  input_complete: false,
  output_complete: false,
  cached_input_complete: false,
  total_complete: false,
  cache_read_percent: null,
}

const TOKEN_COMPLETE_KEYS: Record<AggregateTokenField, keyof UsageAggregate> = {
  input_tokens: 'input_complete',
  output_tokens: 'output_complete',
  cached_input_tokens: 'cached_input_complete',
  total_tokens: 'total_complete',
}

function formatCount(value: number | null, complete = true): string {
  if (value === null || !complete) return '—'
  return value.toLocaleString('en-US')
}

function formatTokenMetric(
  aggregate: UsageAggregate,
  field: AggregateTokenField,
): string {
  const complete = aggregate[TOKEN_COMPLETE_KEYS[field]]
  const value = aggregate[field]
  return formatCount(typeof value === 'number' ? value : null, Boolean(complete))
}

function formatCachePercent(aggregate: UsageAggregate): string {
  if (
    aggregate.cache_read_percent === null ||
    !aggregate.input_complete ||
    !aggregate.cached_input_complete
  ) {
    return '—'
  }
  const percent = aggregate.cache_read_percent
  const text = Number.isInteger(percent) ? percent.toFixed(0) : percent.toFixed(1)
  return `${text}%`
}

function isMetricMissing(
  aggregate: UsageAggregate,
  field: AggregateTokenField,
): boolean {
  const complete = aggregate[TOKEN_COMPLETE_KEYS[field]]
  return aggregate[field] === null || !complete
}

function tokenChartValue(aggregate: UsageAggregate): number | null {
  if (
    aggregate.input_complete &&
    aggregate.output_complete &&
    aggregate.input_tokens !== null &&
    aggregate.output_tokens !== null
  ) {
    return aggregate.input_tokens + aggregate.output_tokens
  }
  if (aggregate.total_complete && aggregate.total_tokens !== null) {
    return aggregate.total_tokens
  }
  return null
}

function combineAggregates(records: UsageAggregate[]): UsageAggregate {
  const combineField = (
    field: AggregateTokenField,
  ): { value: number | null; complete: boolean } => {
    if (records.length === 0) return { value: null, complete: false }
    const completeKey = TOKEN_COMPLETE_KEYS[field]
    const complete = records.every((record) => Boolean(record[completeKey]))
    const rawValues = records.map((record) => record[field])
    if (!complete || rawValues.some((value) => value === null)) {
      return { value: null, complete: false }
    }
    const numericValues = rawValues as number[]
    return {
      value: numericValues.reduce((sum, value) => sum + value, 0),
      complete: true,
    }
  }
  const input = combineField('input_tokens')
  const output = combineField('output_tokens')
  const cached = combineField('cached_input_tokens')
  const total = combineField('total_tokens')
  const cachePercent =
    input.complete &&
    cached.complete &&
    input.value !== null &&
    input.value > 0 &&
    cached.value !== null
      ? Math.round((cached.value / input.value) * 1000) / 10
      : null
  return {
    call_count: records.reduce((sum, record) => sum + record.call_count, 0),
    input_tokens: input.value,
    output_tokens: output.value,
    cached_input_tokens: cached.value,
    total_tokens: total.value,
    input_complete: input.complete,
    output_complete: output.complete,
    cached_input_complete: cached.complete,
    total_complete: total.complete,
    cache_read_percent: cachePercent,
  }
}

function titleCaseIdentifier(value: string): string {
  return value
    .split(/[_-]+/)
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ')
}

function formatRoleLabel(role: string): string {
  return titleCaseIdentifier(role || 'unknown')
}

function formatKindLabel(kind: string): string {
  if (kind === 'foreground') return 'Foreground'
  if (kind === 'background') return 'Background'
  return titleCaseIdentifier(kind || 'unknown')
}

function rowsFromGroups(
  groups: UsageGroupOut[],
  keySelector: (group: UsageGroupOut) => string,
  labelSelector: (group: UsageGroupOut) => string,
): ChartRow[] {
  const buckets = new Map<
    string,
    { label: string; records: UsageAggregate[]; kinds: Set<string> }
  >()
  for (const group of groups) {
    const key = keySelector(group)
    const existing = buckets.get(key) ?? {
      label: labelSelector(group),
      records: [],
      kinds: new Set<string>(),
    }
    existing.records.push(group)
    existing.kinds.add(group.kind)
    buckets.set(key, existing)
  }
  return [...buckets.entries()].map(([key, bucket]) => ({
    key,
    label: bucket.label,
    aggregate: combineAggregates(bucket.records),
    tone:
      bucket.kinds.size > 0 && [...bucket.kinds].every((kind) => kind === 'background')
        ? 'background'
        : 'foreground',
  }))
}

function MetricCard({
  label,
  value,
  missing,
  testId,
}: {
  label: string
  value: string
  missing?: boolean
  testId?: string
}) {
  return (
    <div
      data-testid={testId}
      data-missing={missing ? 'true' : 'false'}
      className="rounded-lg border border-line-subtle bg-surface-subtle px-3 py-2"
    >
      <p className="text-[10px] font-semibold uppercase tracking-wide text-ink-faint">
        {label}
      </p>
      <p
        className={`mt-0.5 font-mono text-sm font-semibold tabular-nums ${
          missing ? 'text-ink-faint' : 'text-ink'
        }`}
        title={missing ? 'Not reported by provider' : undefined}
      >
        {value}
      </p>
    </div>
  )
}

function UsageBarChart({
  chartId,
  title,
  subtitle,
  rows,
  emptyMessage,
}: {
  chartId: string
  title: string
  subtitle: string
  rows: ChartRow[]
  emptyMessage: string
}) {
  const maxTokens = rows.reduce((max, row) => {
    const value = tokenChartValue(row.aggregate)
    return value !== null && value > max ? value : max
  }, 0)
  return (
    <section
      data-testid={chartId}
      aria-label={title}
      className="space-y-3 rounded-xl border border-line bg-surface p-3.5"
    >
      <div>
        <h3 className="text-xs font-semibold text-ink">{title}</h3>
        <p className="mt-0.5 text-[11px] text-ink-subtle">{subtitle}</p>
      </div>
      {rows.length === 0 ? (
        <p className="text-xs text-ink-faint">{emptyMessage}</p>
      ) : (
        <div className="space-y-3">
          {rows.map((row) => {
            const tokens = tokenChartValue(row.aggregate)
            const width =
              tokens !== null && maxTokens > 0
                ? Math.max(tokens > 0 ? 2 : 0, (tokens / maxTokens) * 100)
                : 0
            const barClass =
              row.tone === 'background' ? 'bg-secondary' : 'bg-primary-solid'
            return (
              <div
                key={row.key}
                data-testid="usage-chart-row"
                data-missing={tokens === null ? 'true' : 'false'}
                data-zero={tokens === 0 ? 'true' : 'false'}
                className="rounded-lg border border-line-subtle bg-surface-subtle/60 px-3 py-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="min-w-0 truncate text-xs font-medium text-ink-secondary">
                    {row.label}
                  </span>
                  <span className="shrink-0 font-mono text-[11px] text-ink-subtle">
                    {row.aggregate.call_count} call
                    {row.aggregate.call_count === 1 ? '' : 's'}
                  </span>
                </div>
                <div
                  role="img"
                  aria-label={
                    tokens === null
                      ? `${row.label}: usage not reported`
                      : `${row.label}: ${tokens.toLocaleString('en-US')} tokens`
                  }
                  className="mt-1.5 h-2 w-full overflow-hidden rounded-full bg-surface-muted"
                >
                  {tokens === null ? (
                    <div
                      data-testid="usage-bar-missing"
                      className="h-full w-full"
                      style={{
                        backgroundImage:
                          'repeating-linear-gradient(135deg, var(--color-line-strong) 0 2px, transparent 2px 7px)',
                      }}
                    />
                  ) : width > 0 ? (
                    <div
                      data-testid="usage-bar-fill"
                      className={`h-full rounded-full ${barClass}`}
                      style={{ width: `${width}%` }}
                    />
                  ) : null}
                </div>
                <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11px] text-ink-muted">
                  <span>
                    In{' '}
                    <strong className="tabular-nums">
                      {formatTokenMetric(row.aggregate, 'input_tokens')}
                    </strong>
                  </span>
                  <span>
                    Out{' '}
                    <strong className="tabular-nums">
                      {formatTokenMetric(row.aggregate, 'output_tokens')}
                    </strong>
                  </span>
                  <span>
                    Cached{' '}
                    <strong className="tabular-nums">
                      {formatTokenMetric(row.aggregate, 'cached_input_tokens')}
                    </strong>
                  </span>
                  <span>
                    Cache hit{' '}
                    <strong className="tabular-nums">
                      {formatCachePercent(row.aggregate)}
                    </strong>
                  </span>
                  {tokens === null ? (
                    <span
                      data-testid="usage-missing-label"
                      className="rounded bg-surface-strong px-1.5 py-0.5 text-[10px] font-medium text-ink-muted"
                    >
                      Not reported
                    </span>
                  ) : tokens === 0 ? (
                    <span
                      data-testid="usage-zero-label"
                      className="rounded bg-surface-muted px-1.5 py-0.5 text-[10px] font-medium text-ink-subtle"
                    >
                      Reported zero
                    </span>
                  ) : null}
                </div>
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}

function verificationBadgeClass(status: string): string {
  switch (status) {
    case 'verified':
      return 'bg-success-soft text-success-text-deep ring-1 ring-inset ring-success-line'
    case 'caution':
      return 'bg-warning-soft text-warning-text-deep ring-1 ring-inset ring-warning-line'
    case 'correction_needed':
      return 'bg-danger-soft text-danger-text-deep ring-1 ring-inset ring-danger-line'
    case 'running':
      return 'bg-primary-soft text-primary-deep ring-1 ring-inset ring-primary-line'
    default:
      return 'bg-surface-muted text-ink-muted ring-1 ring-inset ring-line'
  }
}

function verificationStatusLabel(status: string): string {
  switch (status) {
    case 'verified':
      return 'Verified'
    case 'caution':
      return 'Caution'
    case 'correction_needed':
      return 'Correction needed'
    case 'unavailable':
      return 'Unavailable'
    case 'running':
      return 'Running'
    default:
      return titleCaseIdentifier(status)
  }
}

export function SessionInspector({
  open,
  onClose,
  session,
  turns,
  promptCaptureEnabled,
  onPromptCaptureChange,
}: SessionInspectorProps) {
  const [activeTab, setActiveTab] = useState<InspectorTab>('prompt')
  const [promptView, setPromptView] = useState<PromptView>('rendered')
  const [promptData, setPromptData] = useState<OpeningPromptResponse | null>(null)
  const [usageData, setUsageData] = useState<SessionUsageResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [reloadToken, setReloadToken] = useState(0)
  const [captureChecked, setCaptureChecked] = useState(promptCaptureEnabled)
  const [captureSaving, setCaptureSaving] = useState(false)
  const [captureError, setCaptureError] = useState<string | null>(null)

  useEffect(() => {
    setCaptureChecked(promptCaptureEnabled)
  }, [promptCaptureEnabled])

  useEffect(() => {
    if (!open) return
    setLoading(true)
    setLoadError(null)
    const controller = new AbortController()
    Promise.all([
      api.sessions.openingPrompt(session.id, controller.signal),
      api.sessions.usage(session.id, controller.signal),
    ])
      .then(([prompt, usage]) => {
        if (controller.signal.aborted) return
        setPromptData(prompt)
        setUsageData(usage)
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        setLoadError(getErrorMessage(err))
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [open, session.id, reloadToken, turns.length])

  useEffect(() => {
    if (!open) return
    setCaptureError(null)
  }, [open, session.id])

  const handleCaptureToggle = async (next: boolean) => {
    const previous = captureChecked
    setCaptureChecked(next)
    setCaptureSaving(true)
    setCaptureError(null)
    try {
      await onPromptCaptureChange?.(next)
    } catch (err) {
      setCaptureChecked(previous)
      setCaptureError(getErrorMessage(err))
    } finally {
      setCaptureSaving(false)
    }
  }

  const usage = usageData
  const totals = usage?.totals ?? MISSING_AGGREGATE
  const workSplitRows = useMemo<ChartRow[]>(() => {
    if (!usage) return []
    const foreground = usage.by_kind?.foreground ?? MISSING_AGGREGATE
    const background = usage.by_kind?.background ?? MISSING_AGGREGATE
    return [
      {
        key: 'foreground',
        label: 'Tutor · Foreground',
        aggregate: foreground,
        tone: 'foreground',
      },
      {
        key: 'background',
        label: 'Background work',
        aggregate: background,
        tone: 'background',
      },
    ]
  }, [usage])

  const providerRows = useMemo(
    () =>
      rowsFromGroups(
        usage?.groups ?? [],
        (group) => group.provider_id ?? 'unknown-provider',
        (group) => group.provider_id ?? 'Unknown provider',
      ),
    [usage],
  )
  const modelRows = useMemo(
    () =>
      rowsFromGroups(
        usage?.groups ?? [],
        (group) => group.model_id ?? 'unknown-model',
        (group) => group.model_id ?? 'Unknown model',
      ),
    [usage],
  )
  const roleRows = useMemo(
    () =>
      rowsFromGroups(
        usage?.groups ?? [],
        (group) => `${group.role}-${group.kind}`,
        (group) =>
          `${formatRoleLabel(group.role)} · ${formatKindLabel(group.kind)}`,
      ),
    [usage],
  )

  const verifierItems = useMemo(
    () =>
      turns
        .map((turn) => ({ turn, verification: readVerification(turn.metadata ?? {}) }))
        .filter(
          (
            item,
          ): item is {
            turn: SessionTurnOut
            verification: NonNullable<ReturnType<typeof readVerification>>
          } => Boolean(item.verification),
        )
        .reverse(),
    [turns],
  )

  const prompt = promptData
  const notCaptured = !loading && prompt ? !prompt.captured : false
  const rawPromptValue =
    prompt && typeof prompt.raw_text === 'string' ? prompt.raw_text : ''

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
            data-testid="session-inspector"
            className="flex h-full w-full max-w-3xl flex-col border-l border-line bg-surface shadow-2xl outline-none"
          >
            <div className="flex shrink-0 items-start justify-between gap-3 border-b border-line px-5 py-4 sm:px-6">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <Bug className="h-4 w-4 shrink-0 text-warning-text-strong" />
                  <Dialog.Title className="text-base font-semibold text-ink">
                    Session Inspector
                  </Dialog.Title>
                </div>
                <Dialog.Description className="mt-0.5 truncate font-mono text-xs text-ink-subtle">
                  {session.mode} · {session.id}
                  {session.targets.length > 0 ? ` · ${session.targets.join(', ')}` : ''}
                </Dialog.Description>
              </div>
              <div className="flex shrink-0 items-center gap-1">
                <button
                  type="button"
                  onClick={() => setReloadToken((value) => value + 1)}
                  aria-label="Refresh inspector data"
                  title="Refresh inspector data"
                  className="rounded-md p-1.5 text-ink-faint transition hover:bg-surface-muted hover:text-ink-secondary"
                >
                  <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
                </button>
                <Dialog.Close
                  aria-label="Close session inspector"
                  className="rounded-md p-1.5 text-ink-faint transition hover:bg-surface-muted hover:text-ink-secondary"
                >
                  <X className="h-4 w-4" />
                </Dialog.Close>
              </div>
            </div>

            <div
              role="tablist"
              aria-label="Session inspector sections"
              className="flex shrink-0 gap-1 border-b border-line bg-surface-subtle px-4 sm:px-6"
            >
              {(
                [
                  { id: 'prompt' as const, label: 'Opening Prompt', icon: Bug },
                  { id: 'usage' as const, label: 'Usage', icon: BarChart3 },
                  {
                    id: 'verifier' as const,
                    label: `Verifier${verifierItems.length > 0 ? ` (${verifierItems.length})` : ''}`,
                    icon: ShieldCheck,
                  },
                ]
              ).map((tab) => {
                const Icon = tab.icon
                const selected = activeTab === tab.id
                return (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    id={`inspector-tab-${tab.id}`}
                    aria-selected={selected}
                    aria-controls={`inspector-panel-${tab.id}`}
                    onClick={() => setActiveTab(tab.id)}
                    className={`inline-flex items-center gap-1.5 border-b-2 px-3 py-2.5 text-xs font-medium transition ${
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
              id={`inspector-panel-${activeTab}`}
              role="tabpanel"
              aria-labelledby={`inspector-tab-${activeTab}`}
              className="min-h-0 flex-1 overflow-y-auto px-5 py-4 sm:px-6"
            >
              {loadError && (
                <div className="mb-4">
                  <FeedbackBanner
                    tone="error"
                    message={loadError}
                    onDismiss={() => setLoadError(null)}
                  />
                </div>
              )}

              {activeTab === 'prompt' && (
                <div className="space-y-4">
                  <section className="rounded-xl border border-warning-line bg-warning-soft/40 p-3.5">
                    <label
                      htmlFor="inspector-prompt-capture"
                      className="flex cursor-pointer items-start gap-2.5"
                    >
                      <input
                        id="inspector-prompt-capture"
                        type="checkbox"
                        aria-label="Capture opening Learn prompt"
                        checked={captureChecked}
                        disabled={captureSaving}
                        onChange={(event) => void handleCaptureToggle(event.target.checked)}
                        className="mt-0.5 h-4 w-4 rounded border-line-strong"
                      />
                      <span className="min-w-0 space-y-0.5">
                        <span className="block text-xs font-semibold text-ink">
                          Capture opening Learn prompt
                        </span>
                        <span className="block text-[11px] text-ink-muted">
                          Opt-in snapshot of the exact first Learn request sent to the model.
                          Applies to future opening calls only; existing snapshots persist when
                          capture is turned off.
                        </span>
                      </span>
                    </label>
                    {captureError && (
                      <p role="alert" className="mt-2 text-[11px] text-danger-text-deep">
                        {captureError}
                      </p>
                    )}
                  </section>

                  {loading && !prompt ? (
                    <p className="py-8 text-center text-xs text-ink-subtle">
                      Loading opening prompt…
                    </p>
                  ) : prompt?.captured ? (
                    <div className="space-y-3">
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-xl border border-line bg-surface-subtle px-3.5 py-2.5 text-[11px] text-ink-muted">
                        <span>
                          Provider:{' '}
                          <strong className="font-mono text-ink-secondary">
                            {prompt.provider_id || '—'}
                          </strong>
                        </span>
                        <span>
                          Model:{' '}
                          <strong className="font-mono text-ink-secondary">
                            {prompt.model_id || '—'}
                          </strong>
                        </span>
                        <span>
                          Captured:{' '}
                          <strong className="text-ink-secondary">
                            {formatDateTime(prompt.captured_at)}
                          </strong>
                        </span>
                        <span>
                          {prompt.messages.length} message
                          {prompt.messages.length === 1 ? '' : 's'}
                        </span>
                      </div>

                      <div
                        role="group"
                        aria-label="Opening prompt view"
                        className="inline-flex rounded-lg border border-line bg-surface-subtle p-0.5"
                      >
                        {(
                          [
                            { id: 'rendered' as const, label: 'Rendered sections' },
                            { id: 'raw' as const, label: 'Raw request' },
                          ]
                        ).map((view) => (
                          <button
                            key={view.id}
                            type="button"
                            aria-pressed={promptView === view.id}
                            onClick={() => setPromptView(view.id)}
                            className={`rounded-md px-3 py-1 text-[11px] font-medium transition ${
                              promptView === view.id
                                ? 'bg-surface text-ink shadow-xs ring-1 ring-line'
                                : 'text-ink-subtle hover:text-ink-secondary'
                            }`}
                          >
                            {view.label}
                          </button>
                        ))}
                      </div>

                      {promptView === 'raw' ? (
                        <pre
                          data-testid="opening-prompt-raw-view"
                          className="max-h-[55vh] overflow-auto whitespace-pre-wrap break-words rounded-xl border border-line bg-surface-subtle p-4 font-mono text-[11px] leading-relaxed text-ink-secondary"
                        >
                          {rawPromptValue}
                        </pre>
                      ) : (
                        <div
                          data-testid="opening-prompt-rendered-view"
                          className="space-y-2.5"
                        >
                          {prompt.sections.length === 0 ? (
                            <p className="text-xs text-ink-faint">
                              No readable sections were found in the captured prompt.
                            </p>
                          ) : (
                            prompt.sections.map((section) => (
                              <details
                                key={section.id}
                                open
                                data-testid={`opening-prompt-section-${section.id}`}
                                className="group rounded-xl border border-line bg-surface"
                              >
                                <summary className="flex cursor-pointer list-none items-center justify-between gap-2 rounded-xl px-3.5 py-2.5 text-xs font-semibold text-ink-secondary transition hover:bg-surface-subtle [&::-webkit-details-marker]:hidden">
                                  <span className="min-w-0 truncate">{section.title}</span>
                                  <span className="shrink-0 font-mono text-[10px] font-normal text-ink-faint">
                                    {section.content.length.toLocaleString('en-US')} chars
                                  </span>
                                </summary>
                                <pre
                                  data-testid={`opening-prompt-section-content-${section.id}`}
                                  className="max-h-[38vh] overflow-auto whitespace-pre-wrap break-words border-t border-line-subtle bg-surface-subtle px-3.5 py-3 font-mono text-[11px] leading-relaxed text-ink-secondary"
                                >
                                  {section.content}
                                </pre>
                              </details>
                            ))
                          )}
                        </div>
                      )}
                    </div>
                  ) : notCaptured ? (
                    <div
                      data-testid="opening-prompt-empty"
                      className="space-y-2 rounded-xl border border-dashed border-line-strong bg-surface-subtle/70 p-5"
                    >
                      <p className="text-sm font-medium text-ink-secondary">
                        No opening prompt snapshot captured
                      </p>
                      <p className="text-xs leading-relaxed text-ink-subtle">
                        Turn on <strong>Capture opening Learn prompt</strong> before starting a new
                        Learn session. The snapshot is taken at the model-call seam from the exact
                        opening request sent and is never reconstructed from later database state.
                      </p>
                      {session.mode !== 'learn' && (
                        <p className="text-xs text-ink-faint">
                          This {session.mode} session is not eligible — only Learn sessions capture
                          an opening prompt.
                        </p>
                      )}
                    </div>
                  ) : null}
                </div>
              )}

              {activeTab === 'usage' && (
                <div className="space-y-5">
                  {loading && !usage ? (
                    <p className="py-8 text-center text-xs text-ink-subtle">
                      Loading session usage…
                    </p>
                  ) : (
                    <>
                      <section
                        data-testid="usage-summary"
                        aria-label="Session usage totals"
                        className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6"
                      >
                        <MetricCard
                          label="Calls"
                          value={formatCount(totals.call_count)}
                          testId="usage-metric-calls"
                        />
                        <MetricCard
                          label="Input"
                          value={formatTokenMetric(totals, 'input_tokens')}
                          missing={isMetricMissing(totals, 'input_tokens')}
                          testId="usage-metric-input"
                        />
                        <MetricCard
                          label="Output"
                          value={formatTokenMetric(totals, 'output_tokens')}
                          missing={isMetricMissing(totals, 'output_tokens')}
                          testId="usage-metric-output"
                        />
                        <MetricCard
                          label="Cached"
                          value={formatTokenMetric(totals, 'cached_input_tokens')}
                          missing={isMetricMissing(totals, 'cached_input_tokens')}
                          testId="usage-metric-cached"
                        />
                        <MetricCard
                          label="Total"
                          value={formatTokenMetric(totals, 'total_tokens')}
                          missing={isMetricMissing(totals, 'total_tokens')}
                          testId="usage-metric-total"
                        />
                        <MetricCard
                          label="Cache hit"
                          value={formatCachePercent(totals)}
                          missing={totals.cache_read_percent === null}
                          testId="usage-metric-cache-percent"
                        />
                      </section>

                      <div className="rounded-lg border border-info-line bg-info-soft/50 px-3.5 py-2.5 text-[11px] leading-relaxed text-info-text-deep">
                        <strong>—</strong> means the provider did not report that metric
                        (missing usage). <strong>0</strong> or <strong>0%</strong> means a real
                        reported zero. Foreground bars are tutor work; background bars are
                        verifier and helper work.
                      </div>

                      <div className="flex items-start gap-2 rounded-lg border border-line-subtle bg-surface-subtle px-3.5 py-2.5 text-[11px] text-ink-subtle">
                        <Activity className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" />
                        <span>
                          Usage is stored separately from opening prompt capture and stays
                          available even when prompt capture is off.
                        </span>
                      </div>

                      <UsageBarChart
                        chartId="usage-chart-work-split"
                        title="Foreground vs background work"
                        subtitle="Tutor foreground replies are separated from background verifier and helper calls."
                        rows={workSplitRows}
                        emptyMessage="No usage records yet."
                      />
                      <UsageBarChart
                        chartId="usage-chart-providers"
                        title="By provider"
                        subtitle="Token usage grouped by the provider that served each call."
                        rows={providerRows}
                        emptyMessage="No provider usage recorded yet."
                      />
                      <UsageBarChart
                        chartId="usage-chart-models"
                        title="By model"
                        subtitle="Token usage grouped by model, including models that differ from the current picker."
                        rows={modelRows}
                        emptyMessage="No model usage recorded yet."
                      />
                      <UsageBarChart
                        chartId="usage-chart-roles"
                        title="By agent role"
                        subtitle="Tutor, verifier, summary, visualize, title, and compaction calls stay distinct."
                        rows={roleRows}
                        emptyMessage="No role usage recorded yet."
                      />

                      <details
                        data-testid="usage-call-log"
                        className="rounded-xl border border-line bg-surface"
                      >
                        <summary className="cursor-pointer list-none px-3.5 py-2.5 text-xs font-semibold text-ink-secondary hover:bg-surface-subtle">
                          Call log ({usage?.calls.length ?? 0})
                        </summary>
                        {usage && usage.calls.length > 0 ? (
                          <div className="overflow-x-auto border-t border-line-subtle">
                            <table className="w-full min-w-[620px] text-left text-[11px]">
                              <thead className="bg-surface-subtle text-ink-faint">
                                <tr>
                                  <th className="px-3 py-2 font-medium">When</th>
                                  <th className="px-3 py-2 font-medium">Provider / model</th>
                                  <th className="px-3 py-2 font-medium">Role / kind</th>
                                  <th className="px-3 py-2 font-medium text-right">Input</th>
                                  <th className="px-3 py-2 font-medium text-right">Output</th>
                                  <th className="px-3 py-2 font-medium text-right">Cached</th>
                                </tr>
                              </thead>
                              <tbody className="divide-y divide-line-subtle">
                                {usage.calls.map((call, index) => (
                                  <tr key={call.id ?? index} className="text-ink-secondary">
                                    <td className="whitespace-nowrap px-3 py-2 text-ink-subtle">
                                      {formatDateTime(call.created_at)}
                                    </td>
                                    <td className="px-3 py-2 font-mono text-[10px]">
                                      <div>{call.provider_id || '—'}</div>
                                      <div className="text-ink-faint">{call.model_id || '—'}</div>
                                    </td>
                                    <td className="px-3 py-2">
                                      {formatRoleLabel(call.role)} · {formatKindLabel(call.kind)}
                                    </td>
                                    <td className="px-3 py-2 text-right tabular-nums">
                                      {formatTokenMetric(call, 'input_tokens')}
                                    </td>
                                    <td className="px-3 py-2 text-right tabular-nums">
                                      {formatTokenMetric(call, 'output_tokens')}
                                    </td>
                                    <td className="px-3 py-2 text-right tabular-nums">
                                      {formatTokenMetric(call, 'cached_input_tokens')}
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        ) : (
                          <p className="border-t border-line-subtle px-3.5 py-3 text-xs text-ink-faint">
                            No model calls recorded yet.
                          </p>
                        )}
                      </details>
                    </>
                  )}
                </div>
              )}

              {activeTab === 'verifier' && (
                <div className="space-y-3">
                  <div className="rounded-lg border border-line-subtle bg-surface-subtle px-3.5 py-2.5 text-[11px] text-ink-subtle">
                    Verifier diagnostics are saved on turns independently of the opening prompt
                    capture setting.
                  </div>
                  {verifierItems.length === 0 ? (
                    <div
                      data-testid="verifier-diagnostics-empty"
                      className="rounded-xl border border-dashed border-line-strong bg-surface-subtle/70 p-5 text-xs text-ink-faint"
                    >
                      No verifier diagnostics recorded for this session.
                    </div>
                  ) : (
                    <div className="space-y-2.5">
                      {verifierItems.map(({ turn, verification }) => (
                        <article
                          key={turn.id}
                          data-testid="verifier-diagnostic"
                          className="rounded-xl border border-line bg-surface p-3.5"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span
                              className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${verificationBadgeClass(
                                verification.status,
                              )}`}
                            >
                              {verificationStatusLabel(verification.status)}
                            </span>
                            <span className="font-mono text-[10px] text-ink-faint">
                              {formatDateTime(turn.created_at)} · {turn.id}
                            </span>
                          </div>
                          <p className="mt-2 whitespace-pre-wrap text-xs text-ink-secondary">
                            {verification.note || 'No diagnostic note recorded.'}
                          </p>
                          {verification.pointer && (
                            <p className="mt-1.5 text-[11px] text-ink-muted">
                              Pointer: {verification.pointer}
                            </p>
                          )}
                          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-ink-faint">
                            {verification.claim_id && (
                              <span>
                                Claim:{' '}
                                <span className="font-mono text-ink-muted">
                                  {verification.claim_id}
                                </span>
                              </span>
                            )}
                            {verification.source_ids && verification.source_ids.length > 0 && (
                              <span>
                                Sources:{' '}
                                <span className="font-mono text-ink-muted">
                                  {verification.source_ids.join(', ')}
                                </span>
                              </span>
                            )}
                            {verification.error_code && (
                              <span className="font-mono">{verification.error_code}</span>
                            )}
                          </div>
                        </article>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          </Dialog.Popup>
        </Dialog.Viewport>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
