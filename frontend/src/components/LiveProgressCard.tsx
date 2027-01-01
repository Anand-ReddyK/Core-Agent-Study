import { useEffect, useState } from 'react'
import { CheckCircle2, ChevronRight, Loader2, XCircle } from 'lucide-react'
import type { StageEvent, StageStatus } from '../api/runtimeTypes'
import { StageDetails } from './StageDetails'

interface LiveProgressCardProps {
  active: boolean
  stages: StageEvent[]
  currentStage?: StageEvent | null
  startedAt?: string | null
  className?: string
  onOpenSearchSettings?: () => void
}

export function upsertStageEvent(stages: StageEvent[], next: StageEvent): StageEvent[] {
  const idx = stages.findIndex((s) => s.stage === next.stage)
  if (idx === -1) return [...stages, next]
  return stages.map((s, i) => (i === idx ? next : s))
}

function isRunningStatus(status: StageStatus): boolean {
  return status === 'running' || status === 'validating' || status === 'committing'
}

function formatElapsed(startedAtMs: number | null, nowMs: number): string {
  if (startedAtMs === null || Number.isNaN(startedAtMs)) return '0:00'
  const totalSeconds = Math.max(0, Math.floor((nowMs - startedAtMs) / 1000))
  const mins = Math.floor(totalSeconds / 60)
  const secs = totalSeconds % 60
  return `${mins}:${secs.toString().padStart(2, '0')}`
}

function StageStatusIcon({ status }: { status: StageStatus }) {
  if (status === 'done') {
    return <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-success-text" aria-label="done" />
  }
  if (status === 'error') {
    return <XCircle className="h-3.5 w-3.5 shrink-0 text-danger-text" aria-label="error" />
  }
  return (
    <Loader2
      className="h-3.5 w-3.5 shrink-0 animate-spin text-primary"
      aria-label={status}
    />
  )
}

export function LiveProgressCard({
  active,
  stages,
  currentStage = null,
  startedAt = null,
  className = '',
  onOpenSearchSettings,
}: LiveProgressCardProps) {
  const [nowMs, setNowMs] = useState(() => Date.now())

  useEffect(() => {
    if (!active) return
    setNowMs(Date.now())
    const timer = window.setInterval(() => {
      setNowMs(Date.now())
    }, 1000)
    return () => window.clearInterval(timer)
  }, [active, startedAt])

  if (!active) {
    if (stages.length === 0) return null
    return (
      <details
        data-testid="agent-steps-history"
        className={`group rounded-lg border border-line bg-surface-subtle/70 text-xs ${className}`}
      >
        <summary className="flex cursor-pointer list-none items-center gap-1.5 px-3 py-1.5 font-medium text-ink-muted hover:text-ink">
          <ChevronRight className="h-3.5 w-3.5 shrink-0 transition-transform group-open:rotate-90" />
          <span>Agent steps ({stages.length})</span>
        </summary>
        <ol className="space-y-1.5 border-t border-line px-3 py-2">
          {stages.map((stage) => (
            <li key={stage.stage} className="flex items-start gap-2 text-ink-secondary">
              <span className="mt-0.5">
                {stage.status === 'done' ? (
                  <CheckCircle2 className="h-3.5 w-3.5 text-success-text" />
                ) : stage.status === 'error' ? (
                  <XCircle className="h-3.5 w-3.5 text-danger-text" />
                ) : (
                  <span className="inline-block h-2.5 w-2.5 rounded-full bg-warning-bright" />
                )}
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-medium">{stage.label}</span>
                  {stage.status !== 'done' && (
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] font-medium capitalize ${
                        stage.status === 'error'
                          ? 'bg-danger-soft-hover text-danger-text-strong'
                          : 'bg-warning-soft-hover text-warning-text-deep'
                      }`}
                    >
                      {stage.status}
                    </span>
                  )}
                </div>
                {stage.detail && (
                  <p className="mt-0.5 text-[11px] text-ink-subtle">{stage.detail}</p>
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
      </details>
    )
  }

  const startedAtMs = startedAt ? Date.parse(startedAt) : null
  const activeStage =
    currentStage ??
    [...stages].reverse().find((s) => isRunningStatus(s.status)) ??
    stages[stages.length - 1] ??
    null
  const headline = activeStage?.label || 'Starting agent…'

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid="live-progress-card"
      className={`space-y-2 rounded-xl border border-primary-line bg-primary-soft/60 p-3 text-xs text-ink-soft ${className}`}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <Loader2
            className="h-4 w-4 shrink-0 animate-spin text-primary"
            aria-hidden="true"
          />
          <span className="truncate font-semibold text-primary-darkest">{headline}</span>
        </div>
        <span
          data-testid="live-progress-elapsed"
          className="shrink-0 rounded-full bg-surface px-2 py-0.5 font-mono text-[11px] font-medium text-primary-strong ring-1 ring-primary-line"
        >
          {formatElapsed(startedAtMs, nowMs)}
        </span>
      </div>

      {activeStage?.detail && stages.length === 0 && (
        <p className="pl-6 text-[11px] text-primary-darker/80">{activeStage.detail}</p>
      )}

      {stages.length > 0 && (
        <ol className="space-y-1.5 border-t border-primary-line-subtle pt-2">
          {stages.map((stage) => (
            <li key={stage.stage} className="flex items-start gap-2">
              <span className="mt-0.5">
                <StageStatusIcon status={stage.status} />
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span
                    className={`font-medium ${
                      stage.status === 'done'
                        ? 'text-ink-muted'
                        : stage.status === 'error'
                          ? 'text-danger-text-deep'
                          : 'text-primary-darkest'
                    }`}
                  >
                    {stage.label}
                  </span>
                  {stage.status !== 'done' && (
                    <span className="font-mono text-[10px] text-ink-subtle">
                      {stage.status}
                    </span>
                  )}
                </div>
                {stage.detail && (
                  <p className="mt-0.5 text-[11px] text-ink-muted">{stage.detail}</p>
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
      )}
    </div>
  )
}
