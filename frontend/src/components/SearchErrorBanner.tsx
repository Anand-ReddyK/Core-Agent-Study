import { AlertTriangle, Settings } from 'lucide-react'
import type { SearchErrorPayload } from '../api/runtimeTypes'

interface SearchErrorBannerProps {
  errors: SearchErrorPayload[]
  onOpenSearchSettings?: () => void
  className?: string
}

const ERROR_CODE_LABELS: Record<string, string> = {
  auth_error: 'Authentication failed',
  quota_exceeded: 'Quota exceeded',
  network_error: 'Network error',
  missing_key: 'Missing API key',
}

function isFetchError(err: SearchErrorPayload): boolean {
  return err.provider === 'fetch' || err.settings_url === null
}

function isSearchProviderError(err: SearchErrorPayload): boolean {
  return err.settings_url !== null && err.provider !== 'fetch'
}

export function SearchErrorBanner({
  errors,
  onOpenSearchSettings,
  className = '',
}: SearchErrorBannerProps) {
  if (!errors || errors.length === 0) return null

  const hasSearchProviderError = errors.some(isSearchProviderError)
  const hasFetchError = errors.some(isFetchError)
  const heading =
    hasSearchProviderError && hasFetchError
      ? 'Web Search & Fetch Warnings'
      : hasFetchError
        ? 'Page Fetch Warning'
        : 'Web Search Error'

  return (
    <div
      role="alert"
      data-testid="search-error-banner"
      className={`space-y-2 rounded-xl border border-warning-line-strong bg-warning-soft p-3.5 text-sm text-warning-text-darkest ${className}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-start gap-2">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning-text" />
          <div className="space-y-1">
            <p className="text-xs font-semibold tracking-wide text-warning-text-darker uppercase">
              {heading}
            </p>
            <ul className="space-y-1.5 text-xs text-warning-text-darker">
              {errors.map((err, idx) => {
                const fetchErr = isFetchError(err)
                const label = fetchErr
                  ? err.status_code !== null && err.status_code !== undefined
                    ? `Page fetch failed (HTTP ${err.status_code})`
                    : 'Page fetch failed'
                  : (ERROR_CODE_LABELS[err.code] ?? err.code)
                return (
                  <li key={`${err.code}-${err.provider ?? 'search'}-${idx}`} className="space-y-0.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span
                        className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                          fetchErr
                            ? 'bg-surface-strong/80 text-ink-soft'
                            : 'bg-warning-line/70 text-warning-text-darkest'
                        }`}
                      >
                        {err.code}
                      </span>
                      {err.provider && (
                        <span
                          className={`rounded bg-surface px-1.5 py-0.5 text-[10px] font-medium ring-1 ${
                            fetchErr
                              ? 'text-ink-secondary ring-line'
                              : 'text-warning-text-darker ring-warning-line'
                          }`}
                        >
                          {err.provider}
                        </span>
                      )}
                      {err.status_code !== null && err.status_code !== undefined && (
                        <span className="font-mono text-[10px] text-warning-text-deep">
                          HTTP {err.status_code}
                        </span>
                      )}
                      <span className="font-medium">{label}</span>
                    </div>
                    <p className="wrap-anywhere text-warning-text-deep">{err.message}</p>
                  </li>
                )
              })}
            </ul>
          </div>
        </div>

        {onOpenSearchSettings && hasSearchProviderError && (
          <button
            type="button"
            onClick={onOpenSearchSettings}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-warning-line-emphasis bg-surface px-2.5 py-1.5 text-xs font-medium text-warning-text-darker shadow-xs hover:bg-warning-soft-hover"
          >
            <Settings className="h-3.5 w-3.5" />
            Open Search Settings
          </button>
        )}
      </div>
    </div>
  )
}
