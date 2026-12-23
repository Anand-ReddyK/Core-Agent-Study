import { History, Pause, Play, Square } from 'lucide-react'

interface LiveStudyControlsProps {
  status: string
  busy: boolean
  onPause: () => void
  onResume: () => void
  onEnd: () => void
  onOpenHistory: () => void
}

export function LiveStudyControls({
  status,
  busy,
  onPause,
  onResume,
  onEnd,
  onOpenHistory,
}: LiveStudyControlsProps) {
  return (
    <div
      role="group"
      aria-label="Study session controls"
      className="flex flex-wrap items-center gap-1.5"
    >
      {status === 'active' && (
        <button
          type="button"
          disabled={busy}
          onClick={onPause}
          title="Pause study time"
          className="inline-flex items-center gap-1 rounded-md border border-warning-line bg-surface px-2.5 py-1 text-xs font-medium text-warning-text-deep transition hover:bg-warning-soft disabled:opacity-50"
        >
          <Pause className="h-3.5 w-3.5" />
          Pause
        </button>
      )}
      {status === 'paused' && (
        <button
          type="button"
          disabled={busy}
          onClick={onResume}
          title="Resume study"
          className="inline-flex items-center gap-1 rounded-md border border-success-line bg-surface px-2.5 py-1 text-xs font-medium text-success-text-deep transition hover:bg-success-soft disabled:opacity-50"
        >
          <Play className="h-3.5 w-3.5" />
          Resume
        </button>
      )}
      {status !== 'closed' && (
        <button
          type="button"
          disabled={busy}
          onClick={onEnd}
          title="End session and save wrap-up"
          className="inline-flex items-center gap-1 rounded-md border border-danger-line bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-deep transition hover:bg-danger-soft disabled:opacity-50"
        >
          <Square className="h-3.5 w-3.5" />
          End session
        </button>
      )}
      <button
        type="button"
        onClick={onOpenHistory}
        title="Open Sessions history"
        className="inline-flex items-center gap-1 rounded-md border border-line bg-surface px-2.5 py-1 text-xs font-medium text-ink-secondary transition hover:bg-surface-subtle"
      >
        <History className="h-3.5 w-3.5" />
        History
      </button>
    </div>
  )
}
