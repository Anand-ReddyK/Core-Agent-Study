import type {
  SubjectDraftMessage,
  TurnUsageCallOut,
  TurnUsageOut,
} from '../api/runtimeTypes'

function optionalString(value: unknown): string | undefined {
  return typeof value === 'string' ? value : undefined
}

function readNullableNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

export function readUsage(metadata: Record<string, unknown>): TurnUsageOut | null {
  const raw = metadata.usage
  if (!raw || typeof raw !== 'object') return null
  const item = raw as Record<string, unknown>
  const calls: TurnUsageCallOut[] | undefined = Array.isArray(item.calls)
    ? item.calls
        .filter((call): call is Record<string, unknown> => Boolean(call && typeof call === 'object'))
        .map((call) => ({
          provider_id: optionalString(call.provider_id) ?? null,
          model_id: optionalString(call.model_id) ?? null,
          role: optionalString(call.role),
          kind: optionalString(call.kind),
          input_tokens: readNullableNumber(call.input_tokens),
          output_tokens: readNullableNumber(call.output_tokens),
          cached_input_tokens: readNullableNumber(call.cached_input_tokens),
          total_tokens: readNullableNumber(call.total_tokens),
          cache_read_percent: readNullableNumber(call.cache_read_percent),
        }))
    : undefined
  const inputTokens = readNullableNumber(item.input_tokens)
  const outputTokens = readNullableNumber(item.output_tokens)
  const cachedInputTokens = readNullableNumber(item.cached_input_tokens)
  return {
    input_tokens: inputTokens,
    output_tokens: outputTokens,
    cached_input_tokens: cachedInputTokens,
    total_tokens: readNullableNumber(item.total_tokens),
    cache_read_percent: readNullableNumber(item.cache_read_percent),
    input_complete:
      typeof item.input_complete === 'boolean' ? item.input_complete : inputTokens !== null,
    output_complete:
      typeof item.output_complete === 'boolean'
        ? item.output_complete
        : outputTokens !== null,
    cached_input_complete:
      typeof item.cached_input_complete === 'boolean'
        ? item.cached_input_complete
        : cachedInputTokens !== null,
    total_complete:
      typeof item.total_complete === 'boolean'
        ? item.total_complete
        : readNullableNumber(item.total_tokens) !== null,
    call_count:
      typeof item.call_count === 'number' && Number.isFinite(item.call_count)
        ? item.call_count
        : calls?.length,
    calls,
  }
}

export function latestAssistantUsage(
  messages: Array<{ role?: string; metadata?: Record<string, unknown> }>,
): TurnUsageOut | null {
  for (let idx = messages.length - 1; idx >= 0; idx -= 1) {
    const message = messages[idx]
    if (message.role !== 'assistant') continue
    return readUsage(message.metadata ?? {})
  }
  return null
}

export function latestDraftAssistantUsage(messages: SubjectDraftMessage[]): TurnUsageOut | null {
  const ordered = [...messages].sort((a, b) => (a.position ?? 0) - (b.position ?? 0))
  return latestAssistantUsage(ordered)
}

export function formatUsageTokens(value: number | null, complete?: boolean): string {
  if (value === null || complete === false) return '—'
  return value.toLocaleString('en-US')
}

export function formatUsageCache(percent: number | null, complete?: boolean): string {
  if (percent === null || complete === false) return '—'
  const text = Number.isInteger(percent) ? percent.toFixed(0) : percent.toFixed(1)
  return `${text}%`
}

export interface UsageFooterProps {
  usage: TurnUsageOut | null
  ariaLabel?: string
}

export function UsageFooter({
  usage,
  ariaLabel = 'Latest reply usage',
}: UsageFooterProps) {
  if (!usage) return null
  return (
    <div
      data-testid="usage-footer"
      aria-label={ariaLabel}
      className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-t border-line bg-surface-subtle px-3 py-1.5 text-[11px] text-ink-muted"
    >
      <span>
        Input:{' '}
        <span className="font-medium tabular-nums text-ink-secondary">
          {formatUsageTokens(usage.input_tokens, usage.input_complete)}
        </span>
      </span>
      <span aria-hidden="true" className="text-ink-ghost">
        ·
      </span>
      <span>
        Output:{' '}
        <span className="font-medium tabular-nums text-ink-secondary">
          {formatUsageTokens(usage.output_tokens, usage.output_complete)}
        </span>
      </span>
      <span aria-hidden="true" className="text-ink-ghost">
        ·
      </span>
      <span>
        Cached:{' '}
        <span className="font-medium tabular-nums text-ink-secondary">
          {formatUsageCache(
            usage.cache_read_percent,
            Boolean(usage.input_complete) && Boolean(usage.cached_input_complete),
          )}
        </span>
      </span>
    </div>
  )
}
