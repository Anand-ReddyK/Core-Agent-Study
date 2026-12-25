import type { ReactNode } from 'react'
import { Activity } from 'lucide-react'
import type {
  UsageAggregate,
  UsageCallOut,
  UsageGroupOut,
} from '../api/runtimeTypes'
import { formatDateTime } from '../lib/format'

export type BarTone = 'foreground' | 'background'
type AggregateTokenField =
  | 'input_tokens'
  | 'output_tokens'
  | 'cached_input_tokens'
  | 'total_tokens'

export interface ChartRow {
  key: string
  label: string
  aggregate: UsageAggregate
  tone: BarTone
}

export type InspectorUsageCall = UsageCallOut & {
  builder_run_id?: string | null
  builder_record_id?: string | null
  builder_mode?: string | null
  builder_attempt?: number | null
}

export interface InspectorUsageReport {
  calls: InspectorUsageCall[]
  groups: UsageGroupOut[]
  totals: UsageAggregate
  by_kind?: {
    foreground?: UsageAggregate
    background?: UsageAggregate
    [kind: string]: UsageAggregate | undefined
  }
}

export const MISSING_AGGREGATE: UsageAggregate = {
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

export function formatCount(value: number | null, complete = true): string {
  if (value === null || !complete) return '—'
  return value.toLocaleString('en-US')
}

export function formatTokenMetric(
  aggregate: UsageAggregate,
  field: AggregateTokenField,
): string {
  const complete = aggregate[TOKEN_COMPLETE_KEYS[field]]
  const value = aggregate[field]
  return formatCount(typeof value === 'number' ? value : null, Boolean(complete))
}

export function formatCachePercent(aggregate: UsageAggregate): string {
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

export function isMetricMissing(
  aggregate: UsageAggregate,
  field: AggregateTokenField,
): boolean {
  const complete = aggregate[TOKEN_COMPLETE_KEYS[field]]
  return aggregate[field] === null || !complete
}

export function tokenChartValue(aggregate: UsageAggregate): number | null {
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

export function combineAggregates(records: UsageAggregate[]): UsageAggregate {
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

export function titleCaseIdentifier(value: string): string {
  return value
    .split(/[_-]+/)
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ')
}

export function formatRoleLabel(role: string): string {
  return titleCaseIdentifier(role || 'unknown')
}

export function formatKindLabel(kind: string): string {
  if (kind === 'foreground') return 'Foreground'
  if (kind === 'background') return 'Background'
  return titleCaseIdentifier(kind || 'unknown')
}

export function rowsFromGroups(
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

export function kindRowsFromGroups(
  groups: UsageGroupOut[],
  labels: { foreground: string; background: string },
): ChartRow[] {
  const foreground = combineAggregates(
    groups.filter((group) => group.kind === 'foreground'),
  )
  const background = combineAggregates(
    groups.filter((group) => group.kind === 'background'),
  )
  return [
    {
      key: 'foreground',
      label: labels.foreground,
      aggregate: foreground,
      tone: 'foreground',
    },
    {
      key: 'background',
      label: labels.background,
      aggregate: background,
      tone: 'background',
    },
  ]
}

export function workSplitRowsFromKind(
  byKind: InspectorUsageReport['by_kind'],
  labels: { foreground: string; background: string },
): ChartRow[] {
  const foreground = byKind?.foreground ?? MISSING_AGGREGATE
  const background = byKind?.background ?? MISSING_AGGREGATE
  return [
    {
      key: 'foreground',
      label: labels.foreground,
      aggregate: foreground,
      tone: 'foreground',
    },
    {
      key: 'background',
      label: labels.background,
      aggregate: background,
      tone: 'background',
    },
  ]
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

export interface UsageInspectorPanelProps {
  usage: InspectorUsageReport | null
  loading: boolean
  loadingLabel: string
  workSplitRows: ChartRow[]
  workSplitSubtitle?: string
  legendNote: ReactNode
  scopeNote: ReactNode
  providerSubtitle?: string
  modelSubtitle?: string
  roleSubtitle?: string
  emptyCallsMessage?: string
  callContext?: (call: InspectorUsageCall) => ReactNode
  summaryAriaLabel?: string
}

export function UsageInspectorPanel({
  usage,
  loading,
  loadingLabel,
  workSplitRows,
  workSplitSubtitle = 'Tutor foreground replies are separated from background verifier and helper calls.',
  legendNote,
  scopeNote,
  providerSubtitle = 'Token usage grouped by the provider that served each call.',
  modelSubtitle = 'Token usage grouped by model, including models that differ from the current picker.',
  roleSubtitle = 'Tutor, verifier, summary, visualize, title, and compaction calls stay distinct.',
  emptyCallsMessage = 'No model calls recorded yet.',
  callContext,
  summaryAriaLabel = 'Session usage totals',
}: UsageInspectorPanelProps) {
  const totals = usage?.totals ?? MISSING_AGGREGATE
  const providerRows = rowsFromGroups(
    usage?.groups ?? [],
    (group) => group.provider_id ?? 'unknown-provider',
    (group) => group.provider_id ?? 'Unknown provider',
  )
  const modelRows = rowsFromGroups(
    usage?.groups ?? [],
    (group) => group.model_id ?? 'unknown-model',
    (group) => group.model_id ?? 'Unknown model',
  )
  const roleRows = rowsFromGroups(
    usage?.groups ?? [],
    (group) => `${group.role}-${group.kind}`,
    (group) =>
      `${formatRoleLabel(group.role)} · ${formatKindLabel(group.kind)}`,
  )

  return (
    <div className="space-y-5">
      {loading && !usage ? (
        <p className="py-8 text-center text-xs text-ink-subtle">{loadingLabel}</p>
      ) : (
        <>
          <section
            data-testid="usage-summary"
            aria-label={summaryAriaLabel}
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
            {legendNote}
          </div>

          <div className="flex items-start gap-2 rounded-lg border border-line-subtle bg-surface-subtle px-3.5 py-2.5 text-[11px] text-ink-subtle">
            <Activity className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" />
            <span>{scopeNote}</span>
          </div>

          <UsageBarChart
            chartId="usage-chart-work-split"
            title="Foreground vs background work"
            subtitle={workSplitSubtitle}
            rows={workSplitRows}
            emptyMessage="No usage records yet."
          />
          <UsageBarChart
            chartId="usage-chart-providers"
            title="By provider"
            subtitle={providerSubtitle}
            rows={providerRows}
            emptyMessage="No provider usage recorded yet."
          />
          <UsageBarChart
            chartId="usage-chart-models"
            title="By model"
            subtitle={modelSubtitle}
            rows={modelRows}
            emptyMessage="No model usage recorded yet."
          />
          <UsageBarChart
            chartId="usage-chart-roles"
            title="By agent role"
            subtitle={roleSubtitle}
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
                          {callContext && (
                            <div
                              data-testid="usage-call-context"
                              className="mt-0.5 break-all font-mono text-[10px] text-ink-faint [overflow-wrap:anywhere]"
                            >
                              {callContext(call)}
                            </div>
                          )}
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
                {emptyCallsMessage}
              </p>
            )}
          </details>
        </>
      )}
    </div>
  )
}
