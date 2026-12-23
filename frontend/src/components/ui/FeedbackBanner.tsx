import type { ReactNode } from 'react'
import { AlertCircle, CheckCircle2, X } from 'lucide-react'

interface FeedbackBannerProps {
  tone: 'error' | 'success' | 'info'
  message: string
  action?: ReactNode
  onDismiss?: () => void
}

export function FeedbackBanner({ tone, message, action, onDismiss }: FeedbackBannerProps) {
  const styles =
    tone === 'error'
      ? 'border-danger-line bg-danger-soft text-danger-text-deep'
      : tone === 'success'
        ? 'border-success-line bg-success-soft text-success-text-deep'
        : 'border-info-line bg-info-soft text-info-text-strong'

  const Icon = tone === 'error' ? AlertCircle : CheckCircle2

  return (
    <div
      role={tone === 'error' ? 'alert' : 'status'}
      className={`flex items-start gap-2.5 rounded-lg border px-3.5 py-2.5 text-sm ${styles}`}
    >
      <Icon className="mt-0.5 h-4 w-4 shrink-0" />
      <span className="flex-1 break-words">{message}</span>
      {action && <div className="shrink-0">{action}</div>}
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss message"
          className="rounded p-0.5 opacity-70 hover:opacity-100"
        >
          <X className="h-4 w-4" />
        </button>
      )}
    </div>
  )
}
