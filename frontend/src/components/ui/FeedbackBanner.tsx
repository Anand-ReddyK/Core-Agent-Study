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
      ? 'border-rose-200 bg-rose-50 text-rose-800'
      : tone === 'success'
        ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
        : 'border-sky-200 bg-sky-50 text-sky-800'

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
