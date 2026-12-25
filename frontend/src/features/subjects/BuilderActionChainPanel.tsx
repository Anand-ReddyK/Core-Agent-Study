import type { ComponentType, ReactNode } from 'react'
import {
  Activity,
  AlertTriangle,
  ClipboardCheck,
  ChevronRight,
  GitBranch,
  MessageSquare,
  Save,
  ShieldCheck,
  Sparkles,
  Wrench,
} from 'lucide-react'
import type {
  BuilderDebugEvent,
  BuilderDebugRunSummary,
  BuilderDebugTruncation,
} from '../../api/runtimeTypes'
import { formatDateTime } from '../../lib/format'
import { buildActionChainTree, type ActionChainNode } from './builderActionChain'

interface BuilderActionChainPanelProps {
  mode: 'create' | 'edit'
  recordId: string | null
  run: BuilderDebugRunSummary | null
  events: BuilderDebugEvent[]
}

const KIND_META: Record<
  string,
  { label: string; icon: ComponentType<{ className?: string }> }
> = {
  user_message: { label: 'User message', icon: MessageSquare },
  graph_node: { label: 'LangGraph node', icon: GitBranch },
  llm_attempt: { label: 'LLM attempt', icon: Sparkles },
  llm_reply: { label: 'LLM reply', icon: Sparkles },
  tool: { label: 'Tool', icon: Wrench },
  validation: { label: 'Validation', icon: ShieldCheck },
  proposal_saved: { label: 'Proposal saved', icon: Save },
  error: { label: 'Error', icon: AlertTriangle },
  run_end: { label: 'Run end', icon: ClipboardCheck },
}

const DEFAULT_KIND_META = { label: 'Event', icon: Activity }

function kindMeta(kind: string) {
  return KIND_META[kind] ?? DEFAULT_KIND_META
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

function asText(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value : null
}

function statusBadgeClass(status: string): string {
  if (status === 'ok' || status === 'completed') {
    return 'bg-success-soft text-success-text-deep ring-success-line'
  }
  if (status === 'error' || status === 'failed') {
    return 'bg-danger-soft text-danger-text-deep ring-danger-line'
  }
  if (status === 'aborted') {
    return 'bg-warning-soft text-warning-text-deep ring-warning-line'
  }
  if (status === 'running') {
    return 'bg-info-soft text-info-text-strong ring-info-line'
  }
  return 'bg-surface-muted text-ink-muted ring-line'
}

function runStatusText(run: BuilderDebugRunSummary | null, events: BuilderDebugEvent[]): string {
  if (run?.status) return run.status
  const end = [...events].reverse().find((event) => event.kind === 'run_end')
  if (!end) return 'running'
  const metadata = asRecord(end.metadata) ?? {}
  const action = asRecord(end.action) ?? {}
  const output = asRecord(end.output) ?? {}
  return (
    asText(metadata.status) ??
    asText(action.status) ??
    asText(output.status) ??
    (end.status === 'aborted' ? 'aborted' : end.status === 'error' ? 'failed' : 'completed')
  )
}

function eventContainsRedaction(event: BuilderDebugEvent): boolean {
  try {
    return JSON.stringify({
      input: event.input,
      action: event.action,
      output: event.output,
      metadata: event.metadata,
    }).includes('[REDACTED]')
  } catch {
    return false
  }
}

function truncationSummary(event: BuilderDebugEvent): string | null {
  const entries = Object.entries(event.truncation ?? {}) as Array<
    [string, BuilderDebugTruncation]
  >
  if (entries.length > 0) {
    const parts = entries.map(([field, info]) => {
      if (info && typeof info.original_chars === 'number') {
        return `${field}: ${info.stored_chars}/${info.original_chars} chars stored (${info.stored_bytes}/${info.original_bytes} bytes)`
      }
      return field
    })
    return `Truncated payload fields — ${parts.join('; ')}. Stored payloads include explicit truncation markers.`
  }
  if (event.truncated || (event.truncated_fields?.length ?? 0) > 0) {
    const fields = event.truncated_fields?.length
      ? event.truncated_fields.join(', ')
      : 'payload'
    return `Truncated payload fields: ${fields}.`
  }
  return null
}

function hasSectionValue(value: unknown): boolean {
  return value !== null && value !== undefined
}

function isMessageList(value: unknown[]): value is Array<Record<string, unknown>> {
  return (
    value.length > 0 &&
    value.every((item) => {
      const record = asRecord(item)
      return Boolean(record && ('role' in record || 'content' in record))
    })
  )
}

function isErrorList(value: unknown[]): value is Array<Record<string, unknown>> {
  return (
    value.length > 0 &&
    value.every((item) => {
      const record = asRecord(item)
      return Boolean(record && typeof record.code === 'string' && typeof record.message === 'string')
    })
  )
}

function StringValue({ value }: { value: string }) {
  if (value.length > 160 || value.includes('\n')) {
    return (
      <pre className="max-h-[30vh] overflow-auto whitespace-pre-wrap break-words rounded-md border border-line-subtle bg-surface-subtle/60 px-2.5 py-2 font-mono text-[10px] leading-relaxed text-ink-secondary [overflow-wrap:anywhere]">
        {value}
      </pre>
    )
  }
  return (
    <span className="whitespace-pre-wrap break-words text-[11px] leading-relaxed text-ink-secondary [overflow-wrap:anywhere]">
      {value}
    </span>
  )
}

function PayloadValue({ value }: { value: unknown }): ReactNode {
  if (value === null || value === undefined) {
    return <span className="text-[11px] text-ink-faint">—</span>
  }
  if (typeof value === 'string') return <StringValue value={value} />
  if (typeof value === 'number' || typeof value === 'boolean') {
    return <span className="font-mono text-[11px] text-ink-secondary">{String(value)}</span>
  }
  if (Array.isArray(value)) {
    if (value.length === 0) {
      return <span className="font-mono text-[11px] text-ink-faint">[]</span>
    }
    if (isMessageList(value)) {
      return (
        <ul className="space-y-1.5">
          {value.map((message, index) => {
            const role = asText(message.role) ?? 'message'
            const content = message.content
            return (
              <li
                key={`${role}-${index}`}
                className="rounded-md border border-line-subtle bg-surface px-2.5 py-2"
              >
                <span className="inline-block rounded bg-surface-muted px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wide text-ink-muted">
                  {role}
                </span>
                <div className="mt-1 min-w-0 text-[11px] leading-relaxed text-ink-secondary">
                  {typeof content === 'string' ? (
                    <StringValue value={content} />
                  ) : (
                    <pre className="max-h-[30vh] overflow-auto whitespace-pre-wrap break-words font-mono text-[10px] leading-relaxed text-ink-secondary [overflow-wrap:anywhere]">
                      {JSON.stringify(content, null, 2)}
                    </pre>
                  )}
                </div>
              </li>
            )
          })}
        </ul>
      )
    }
    if (isErrorList(value)) {
      return (
        <ul className="space-y-1.5">
          {value.map((error, index) => (
            <li
              key={`${String(error.code)}-${index}`}
              className="rounded-md border border-danger-line bg-danger-soft/40 px-2.5 py-1.5 text-[11px] leading-relaxed text-danger-text-deep"
            >
              <div className="flex flex-wrap items-center gap-x-2">
                <span className="break-all font-mono font-semibold [overflow-wrap:anywhere]">
                  {String(error.code)}
                </span>
                {typeof error.field === 'string' && error.field && (
                  <span className="break-all font-mono text-ink-muted [overflow-wrap:anywhere]">
                    {error.field}
                  </span>
                )}
              </div>
              <p className="mt-0.5 break-words [overflow-wrap:anywhere]">
                {String(error.message)}
              </p>
            </li>
          ))}
        </ul>
      )
    }
    const primitiveOnly = value.every(
      (item) =>
        item === null ||
        typeof item === 'string' ||
        typeof item === 'number' ||
        typeof item === 'boolean',
    )
    if (primitiveOnly) {
      return (
        <div className="flex flex-wrap gap-1">
          {value.map((item, index) => (
            <span
              key={`${String(item)}-${index}`}
              className="break-all rounded bg-surface-muted px-1.5 py-0.5 font-mono text-[10px] text-ink-secondary [overflow-wrap:anywhere]"
            >
              {item === null ? 'null' : String(item)}
            </span>
          ))}
        </div>
      )
    }
    return (
      <pre className="max-h-[30vh] overflow-auto whitespace-pre-wrap break-words rounded-md border border-line-subtle bg-surface-subtle/60 px-2.5 py-2 font-mono text-[10px] leading-relaxed text-ink-secondary [overflow-wrap:anywhere]">
        {JSON.stringify(value, null, 2)}
      </pre>
    )
  }
  const record = asRecord(value)
  if (!record) {
    return <StringValue value={String(value)} />
  }
  const entries = Object.entries(record)
  if (entries.length === 0) {
    return <span className="font-mono text-[11px] text-ink-faint">{'{}'}</span>
  }
  return (
    <dl className="space-y-1.5">
      {entries.map(([key, item]) => (
        <div key={key} className="grid min-w-0 gap-0.5">
          <dt className="break-all font-mono text-[10px] font-semibold text-ink-faint [overflow-wrap:anywhere]">
            {key}
          </dt>
          <dd className="min-w-0">
            <PayloadValue value={item} />
          </dd>
        </div>
      ))}
    </dl>
  )
}

function EventSection({
  label,
  field,
  value,
}: {
  label: string
  field: 'input' | 'action' | 'output' | 'metadata'
  value: unknown
}) {
  return (
    <section
      data-testid={`builder-action-event-${field}`}
      className="space-y-1.5 rounded-lg border border-line-subtle bg-surface-subtle/40 px-3 py-2.5"
    >
      <h4 className="text-[10px] font-semibold uppercase tracking-wide text-ink-faint">
        {label}
      </h4>
      <PayloadValue value={value} />
    </section>
  )
}

function errorSummary(event: BuilderDebugEvent): string | null {
  if (event.kind !== 'error' && event.status !== 'error') return null
  const output = asRecord(event.output) ?? {}
  const action = asRecord(event.action) ?? {}
  const metadata = asRecord(event.metadata) ?? {}
  const parts: string[] = []
  const code =
    asText(output.code) ??
    asText(action.code) ??
    asText(metadata.error_code) ??
    (event.kind === 'error' ? asText(event.name) : null)
  if (code) parts.push(code)
  const message =
    asText(output.message) ??
    asText(output.error) ??
    asText(action.message) ??
    asText(metadata.error_message)
  if (message) parts.push(message)
  const detail = asText(output.detail) ?? asText(action.detail)
  if (detail && detail !== message) parts.push(detail)
  return parts.length > 0 ? parts.join(' · ') : null
}

function EventCard({ node }: { node: ActionChainNode }) {
  const { event } = node
  const meta = kindMeta(event.kind)
  const Icon = meta.icon
  const notCaptured = !event.payload_captured
  const unavailableReason =
    asText(asRecord(event.metadata)?.payload_unavailable_reason) ??
    'payload not captured — Debug Mode was off'
  const truncation = notCaptured ? null : truncationSummary(event)
  const redacted = notCaptured ? false : eventContainsRedaction(event)
  const error = errorSummary(event)
  const sections: Array<{
    field: 'input' | 'action' | 'output'
    label: string
    value: unknown
  }> = (
    [
      { field: 'input', label: 'Input', value: event.input },
      { field: 'action', label: 'Action', value: event.action },
      { field: 'output', label: 'Output', value: event.output },
    ] as const
  ).filter((section) => hasSectionValue(section.value))
  const hasMetadata =
    event.metadata && Object.keys(event.metadata).length > 0 && !notCaptured
  const durationLabel =
    typeof event.duration_ms === 'number'
      ? `${event.duration_ms} ms`
      : event.status === 'running'
        ? 'running'
        : '— ms'

  return (
    <details
      data-testid="builder-action-event"
      data-id={event.id}
      data-kind={event.kind}
      data-name={event.name}
      data-status={event.status}
      data-seq={event.seq}
      data-parent-id={event.parent_id ?? ''}
      data-depth={node.depth}
      className="group rounded-xl border border-line bg-surface shadow-xs open:shadow-sm"
    >
      <summary
        data-testid="builder-action-event-summary"
        className="flex cursor-pointer list-none items-start gap-2 rounded-xl px-3 py-2.5 transition hover:bg-surface-subtle focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus [&::-webkit-details-marker]:hidden"
      >
        <ChevronRight className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-faint transition-transform group-open:rotate-90" />
        <Icon className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-subtle" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
            <span className="text-[10px] font-semibold uppercase tracking-wide text-ink-faint">
              {meta.label}
            </span>
            <span className="min-w-0 break-words text-xs font-semibold text-ink [overflow-wrap:anywhere]">
              {event.name}
            </span>
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-[10px] text-ink-faint">
            <span>#{event.seq}</span>
            <span>{formatDateTime(event.ts)}</span>
            <span>{durationLabel}</span>
            {notCaptured && <span>payload not captured</span>}
            {truncation && <span>truncated</span>}
            {redacted && <span>redacted</span>}
          </div>
        </div>
        <span
          data-testid="builder-action-event-status"
          className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ring-1 ring-inset ${statusBadgeClass(event.status)}`}
        >
          {event.status}
        </span>
      </summary>

      <div className="space-y-2 border-t border-line-subtle px-3 py-2.5">
        {notCaptured ? (
          <p
            data-testid="builder-action-event-not-captured"
            className="rounded-lg border border-dashed border-line-strong bg-surface-subtle/70 px-3 py-2 text-[11px] leading-relaxed text-ink-muted"
          >
            {unavailableReason}
          </p>
        ) : (
          <>
            {truncation && (
              <p
                data-testid="builder-action-event-truncated"
                className="rounded-lg border border-warning-line bg-warning-soft/50 px-3 py-2 text-[11px] leading-relaxed text-warning-text-deep"
              >
                {truncation}
              </p>
            )}
            {redacted && (
              <p
                data-testid="builder-action-event-redacted"
                className="rounded-lg border border-info-line bg-info-soft/50 px-3 py-2 text-[11px] leading-relaxed text-info-text-strong"
              >
                Sensitive values redacted before capture.
              </p>
            )}
            {error && (
              <p
                data-testid="builder-action-event-error"
                className="break-words rounded-lg border border-danger-line bg-danger-soft/50 px-3 py-2 text-[11px] leading-relaxed text-danger-text-deep [overflow-wrap:anywhere]"
              >
                {error}
              </p>
            )}
          </>
        )}

        {notCaptured ? (
          <EventSection label="Skeleton metadata" field="metadata" value={event.metadata} />
        ) : (
          <>
            {sections.map((section) => (
              <EventSection
                key={section.field}
                label={section.label}
                field={section.field}
                value={section.value}
              />
            ))}
            {sections.length === 0 && (
              <p className="text-[11px] text-ink-faint">
                No input, action, or output payload was recorded for this event.
              </p>
            )}
            {hasMetadata && (
              <EventSection label="Metadata" field="metadata" value={event.metadata} />
            )}
          </>
        )}
      </div>
    </details>
  )
}

function TimelineNode({ node }: { node: ActionChainNode }) {
  return (
    <li data-testid="builder-action-tree-item" className="relative min-w-0">
      <EventCard node={node} />
      {node.children.length > 0 && (
        <ol
          data-testid="builder-action-event-children"
          className="mt-2 space-y-2 border-l border-line-strong pl-3 sm:ml-4 sm:pl-4"
        >
          {node.children.map((child) => (
            <TimelineNode key={child.event.id} node={child} />
          ))}
        </ol>
      )}
    </li>
  )
}

export function BuilderActionChainPanel({
  mode,
  recordId,
  run,
  events,
}: BuilderActionChainPanelProps) {
  const status = runStatusText(run, events)
  const endEvent = [...events].reverse().find((event) => event.kind === 'run_end') ?? null
  const endMetadata = asRecord(endEvent?.metadata) ?? {}
  const endAction = asRecord(endEvent?.action) ?? {}
  const endOutput = asRecord(endEvent?.output) ?? {}
  const errorMessage =
    run?.error_message ??
    asText(endMetadata.error_message) ??
    asText(endAction.error_message) ??
    asText(endOutput.error_message)
  const errorCode =
    run?.error_code ??
    asText(endMetadata.error_code) ??
    asText(endAction.error_code) ??
    asText(endOutput.error_code)
  const aborted = Boolean(run?.aborted ?? endMetadata.aborted ?? endAction.aborted)
  const interrupted = Boolean(
    run?.interrupted ?? endMetadata.interrupted ?? endAction.interrupted,
  )
  const roots = buildActionChainTree(events)
  const runId = run?.run_id ?? events[0]?.run_id ?? null

  return (
    <div data-testid="builder-action-chain" className="space-y-4">
      <section
        data-testid="builder-action-run-summary"
        className="space-y-2 rounded-xl border border-line bg-surface-subtle/60 px-3.5 py-3"
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <h3 className="text-xs font-semibold text-ink">Action chain</h3>
            <p className="mt-0.5 break-all font-mono text-[10px] text-ink-faint [overflow-wrap:anywhere]">
              {mode} · {recordId ?? '—'} · run {runId ?? '—'} · {events.length}{' '}
              {events.length === 1 ? 'event' : 'events'}
              {typeof run?.duration_ms === 'number' ? ` · ${run.duration_ms} ms` : ''}
            </p>
          </div>
          <span
            data-testid="builder-action-run-status"
            className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ring-1 ring-inset ${statusBadgeClass(status)}`}
          >
            {status}
          </span>
        </div>
        <p
          data-testid="builder-action-run-closing"
          className="text-[11px] leading-relaxed text-ink-subtle"
        >
          {endEvent
            ? `Closed by run_end as ${status}.`
            : status === 'running'
              ? 'Run in progress — events append live in execution order.'
              : `Run status: ${status}.`}
        </p>
        {(aborted || interrupted) && (
          <p
            data-testid="builder-action-run-flags"
            className="rounded-lg border border-warning-line bg-warning-soft/50 px-3 py-2 text-[11px] leading-relaxed text-warning-text-deep"
          >
            {[
              aborted ? 'aborted' : null,
              interrupted ? 'interrupted' : null,
            ]
              .filter(Boolean)
              .join(' · ')}
          </p>
        )}
        {(errorCode || errorMessage) && (
          <p
            data-testid="builder-action-run-error"
            className="break-words rounded-lg border border-danger-line bg-danger-soft/50 px-3 py-2 text-[11px] leading-relaxed text-danger-text-deep [overflow-wrap:anywhere]"
          >
            {[errorCode, errorMessage].filter(Boolean).join(' · ')}
          </p>
        )}
        <p className="text-[11px] leading-relaxed text-ink-subtle">
          Ordered from first event to last. Each row is collapsed by default; expand it for
          structured Input, Action, Output, metadata, and errors. Graph-node children are
          nested underneath their node.
        </p>
      </section>

      {roots.length === 0 ? (
        <div
          data-testid="builder-action-empty"
          className="rounded-xl border border-dashed border-line-strong bg-surface-subtle/70 p-5 text-xs leading-relaxed text-ink-faint"
        >
          No action-chain events recorded for this run.
        </div>
      ) : (
        <ol
          data-testid="builder-action-timeline"
          className="relative ml-1 space-y-2 border-l border-line-strong pl-3 sm:ml-2 sm:pl-4"
        >
          {roots.map((node) => (
            <TimelineNode key={node.event.id} node={node} />
          ))}
        </ol>
      )}
    </div>
  )
}
