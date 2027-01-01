import { useEffect, useState } from 'react'
import {
  Brain,
  CheckCircle2,
  ChevronRight,
  Loader2,
  Wrench,
  XCircle,
} from 'lucide-react'
import type { StageEvent, StageStatus, ToolCallSummary } from '../api/runtimeTypes'
import { StageDetails } from './StageDetails'

const WORKING_KEYWORDS = ['Tinkering', 'Reasoning', 'Planning', 'Working'] as const

function formatValue(val: unknown): string {
  if (val === undefined || val === null) return ''
  if (typeof val === 'string') return val
  try {
    return JSON.stringify(val, null, 2)
  } catch {
    return String(val)
  }
}

export function formatWorkDuration(durationMs: number | null | undefined): string | null {
  if (durationMs === null || durationMs === undefined || !Number.isFinite(durationMs)) {
    return null
  }
  const totalSeconds = Math.max(1, Math.round(durationMs / 1000))
  if (totalSeconds < 60) return `${totalSeconds}s`
  const mins = Math.floor(totalSeconds / 60)
  const secs = totalSeconds % 60
  return secs > 0 ? `${mins}m ${secs}s` : `${mins}m`
}

function formatElapsedTimer(startedAtMs: number | null, nowMs: number): string {
  if (startedAtMs === null || Number.isNaN(startedAtMs)) return '0:00'
  const totalSeconds = Math.max(0, Math.floor((nowMs - startedAtMs) / 1000))
  const mins = Math.floor(totalSeconds / 60)
  const secs = totalSeconds % 60
  return `${mins}:${secs.toString().padStart(2, '0')}`
}

function isRunningStatus(status: StageStatus): boolean {
  return status === 'running' || status === 'validating' || status === 'committing'
}

function StageIcon({ status }: { status: StageStatus }) {
  if (status === 'done') {
    return <CheckCircle2 className="h-3 w-3 shrink-0 text-success-text" aria-label="done" />
  }
  if (status === 'error') {
    return <XCircle className="h-3 w-3 shrink-0 text-danger-text" aria-label="error" />
  }
  return (
    <Loader2
      className="h-3 w-3 shrink-0 animate-spin text-primary"
      aria-label={status}
    />
  )
}

export function ThinkingLine({
  text,
  active = false,
}: {
  text: string
  active?: boolean
}) {
  return (
    <details
      data-testid="thinking-line"
      className="group rounded-md border border-line/80 bg-surface-subtle/70 text-xs"
    >
      <summary className="flex cursor-pointer list-none items-center gap-1.5 px-2.5 py-1 text-ink-muted transition hover:text-ink">
        <ChevronRight className="h-3 w-3 shrink-0 text-ink-faint transition-transform group-open:rotate-90" />
        <Brain className={`h-3 w-3 shrink-0 ${active ? 'text-primary-bright' : 'text-ink-faint'}`} />
        <span className="font-medium">{active ? 'Reasoning…' : 'Thinking'}</span>
      </summary>
      <div className="border-t border-line/80 px-2.5 py-2 text-[11px] leading-relaxed whitespace-pre-wrap text-ink-muted">
        {text}
      </div>
    </details>
  )
}

export function CompactToolCallRow({ tool }: { tool: ToolCallSummary }) {
  const statusDot =
    tool.status === 'error'
      ? 'bg-danger-bright'
      : tool.status === 'running'
        ? 'bg-warning-bright animate-pulse'
        : tool.status === 'aborted'
          ? 'bg-ink-faint'
          : 'bg-success'

  const statusTextClass =
    tool.status === 'error'
      ? 'text-danger-text-strong'
      : tool.status === 'running'
        ? 'text-warning-text-strong'
        : tool.status === 'aborted'
          ? 'text-ink-subtle'
          : 'text-success-text-strong'

  return (
    <details
      data-testid={`tool-line-${tool.name}`}
      className="group rounded-md border border-line/80 bg-surface-subtle/70 text-xs"
    >
      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-2.5 py-1 transition hover:bg-surface-muted/70">
        <span className="flex min-w-0 items-center gap-1.5 text-ink-secondary">
          <ChevronRight className="h-3 w-3 shrink-0 text-ink-faint transition-transform group-open:rotate-90" />
          <Wrench className="h-3 w-3 shrink-0 text-ink-faint" />
          <span className="truncate font-mono text-[11px]">{tool.name}</span>
        </span>
        <span className={`flex shrink-0 items-center gap-1 text-[10px] font-medium ${statusTextClass}`}>
          <span className={`h-1.5 w-1.5 rounded-full ${statusDot}`} aria-hidden="true" />
          {tool.status}
        </span>
      </summary>
      <div className="space-y-1.5 border-t border-line/80 px-2.5 py-2 text-[11px]">
        {tool.input !== undefined && tool.input !== null && (
          <div>
            <p className="text-[10px] font-medium text-ink-subtle">Input</p>
            <pre className="mt-0.5 max-h-40 overflow-auto rounded bg-surface p-1.5 font-mono text-[10px] text-ink-secondary ring-1 ring-line/80">
              {formatValue(tool.input)}
            </pre>
          </div>
        )}
        {tool.output !== undefined && tool.output !== null && (
          <div>
            <p className="text-[10px] font-medium text-ink-subtle">Output</p>
            <pre className="mt-0.5 max-h-48 overflow-auto rounded bg-surface p-1.5 font-mono text-[10px] text-ink-secondary ring-1 ring-line/80">
              {formatValue(tool.output)}
            </pre>
          </div>
        )}
      </div>
    </details>
  )
}

function StageList({
  stages,
  onOpenSearchSettings,
}: {
  stages: StageEvent[]
  onOpenSearchSettings?: () => void
}) {
  return (
    <ol className="space-y-1 px-1 py-0.5 text-[11px]">
      {stages.map((stage) => (
        <li key={stage.stage} className="flex items-start gap-1.5 text-ink-muted">
          <span className="mt-0.5">
            <StageIcon status={stage.status} />
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className={stage.status === 'done' ? 'text-ink-muted' : 'font-medium text-ink-soft'}>
                {stage.label}
              </span>
              {stage.status !== 'done' && (
                <span className="font-mono text-[10px] text-ink-faint">{stage.status}</span>
              )}
            </div>
            {stage.detail && (
              <p className="mt-0.5 text-[10px] text-ink-subtle">{stage.detail}</p>
            )}
            {stage.details && (
              <StageDetails
                details={stage.details}
                onOpenSearchSettings={onOpenSearchSettings}
              />
            )}
          </div>
        </li>
      ))}
    </ol>
  )
}

export interface AgentWorkTraceProps {
  active: boolean
  thinking?: string | null
  toolCalls?: ToolCallSummary[]
  stages?: StageEvent[]
  currentStage?: StageEvent | null
  startedAt?: string | null
  durationMs?: number | null
  className?: string
  onOpenSearchSettings?: () => void
}

export function AgentWorkTrace({
  active,
  thinking = null,
  toolCalls = [],
  stages = [],
  currentStage = null,
  startedAt = null,
  durationMs = null,
  className = '',
  onOpenSearchSettings,
}: AgentWorkTraceProps) {
  const [nowMs, setNowMs] = useState(() => Date.now())
  const [keywordIdx, setKeywordIdx] = useState(0)

  useEffect(() => {
    if (!active) return
    setNowMs(Date.now())
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000)
    const cycle = window.setInterval(
      () => setKeywordIdx((prev) => (prev + 1) % WORKING_KEYWORDS.length),
      2200,
    )
    return () => {
      window.clearInterval(timer)
      window.clearInterval(cycle)
    }
  }, [active, startedAt])

  const hasThinking = Boolean(thinking && thinking.trim())
  const hasTools = toolCalls.length > 0
  const hasStages = stages.length > 0

  if (!active) {
    if (!hasThinking && !hasTools && !hasStages) return null
    const formattedDuration = formatWorkDuration(durationMs)
    const isThinkOnly = hasThinking && !hasTools && !hasStages
    const verb = isThinkOnly ? 'Thought' : 'Worked'
    const summaryLabel = formattedDuration ? `${verb} for ${formattedDuration}` : verb
    const metaParts: string[] = []
    if (hasTools) metaParts.push(`${toolCalls.length} tool${toolCalls.length === 1 ? '' : 's'}`)
    if (hasStages) metaParts.push(`${stages.length} step${stages.length === 1 ? '' : 's'}`)
    if (hasThinking && !isThinkOnly) metaParts.push('reasoning')

    return (
      <details
        data-testid="agent-steps-history"
        className={`group rounded-lg text-xs ${className}`}
      >
        <summary className="inline-flex cursor-pointer list-none items-center gap-1.5 rounded-md px-1.5 py-0.5 text-ink-subtle transition hover:bg-surface-muted hover:text-ink-soft">
          <ChevronRight className="h-3.5 w-3.5 shrink-0 text-ink-faint transition-transform group-open:rotate-90" />
          <span className="font-medium tabular-nums">{summaryLabel}</span>
          {metaParts.length > 0 && (
            <span className="text-[11px] text-ink-faint">· {metaParts.join(' · ')}</span>
          )}
        </summary>
        <div className="mt-1.5 space-y-1.5 pl-4">
          {hasStages && <StageList stages={stages} onOpenSearchSettings={onOpenSearchSettings} />}
          {hasThinking && <ThinkingLine text={thinking!} />}
          {toolCalls.map((tool) => (
            <CompactToolCallRow key={tool.call_id} tool={tool} />
          ))}
        </div>
      </details>
    )
  }

  const startedAtMs = startedAt ? Date.parse(startedAt) : null
  const activeStage =
    currentStage ??
    [...stages].reverse().find((s) => isRunningStatus(s.status)) ??
    stages[stages.length - 1] ??
    null
  const activeTool = [...toolCalls].reverse().find((t) => t.status === 'running') ?? null
  const rotatingKeyword = WORKING_KEYWORDS[keywordIdx]
  const headline = activeStage?.label
    ? activeStage.label
    : activeTool
      ? `Running ${activeTool.name}…`
      : hasThinking
        ? 'Reasoning…'
        : `${rotatingKeyword}…`

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="live-progress-card"
      className={`space-y-1.5 rounded-lg border border-line/80 bg-surface-subtle/80 px-3 py-2 text-xs text-ink-secondary ${className}`}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <Loader2
            className="h-3.5 w-3.5 shrink-0 animate-spin text-primary"
            aria-hidden="true"
          />
          <span className="truncate font-medium text-ink-soft">{headline}</span>
        </div>
        <span
          data-testid="live-progress-elapsed"
          className="shrink-0 font-mono text-[11px] text-ink-subtle tabular-nums"
        >
          {formatElapsedTimer(startedAtMs, nowMs)}
        </span>
      </div>

      {hasStages && <StageList stages={stages} onOpenSearchSettings={onOpenSearchSettings} />}
      {hasThinking && <ThinkingLine text={thinking!} active />}
      {toolCalls.map((tool) => (
        <CompactToolCallRow key={tool.call_id} tool={tool} />
      ))}
    </div>
  )
}
