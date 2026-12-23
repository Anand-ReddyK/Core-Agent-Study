import { useEffect, useState } from 'react'
import { ApiError, api } from '../../api/client'
import type { SessionSummaryOut } from '../../api/runtimeTypes'
import type { SessionResponse } from '../../api/types'

function SummaryList({ label, items }: { label: string; items: string[] }) {
  return (
    <div>
      <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-subtle">
        {label}
      </h4>
      {items.length > 0 ? (
        <ul className="mt-1 list-disc space-y-0.5 pl-4 text-sm text-ink-secondary">
          {items.map((item, idx) => (
            <li key={`${label}-${idx}`}>{item}</li>
          ))}
        </ul>
      ) : (
        <p className="mt-1 text-xs text-ink-subtle">Nothing recorded for this session.</p>
      )}
    </div>
  )
}

export function SessionSummaryCard({
  session,
  summary: summaryOverride,
  refreshKey,
}: {
  session: SessionResponse
  summary?: SessionSummaryOut | null
  refreshKey?: string | number
}) {
  const [summary, setSummary] = useState<SessionSummaryOut | null>(
    summaryOverride ?? null,
  )

  useEffect(() => {
    if (summaryOverride) {
      setSummary(summaryOverride)
      return
    }
    if (session.status !== 'closed') {
      setSummary(null)
      return
    }
    const controller = new AbortController()
    api.sessions
      .summary(session.id, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return
        setSummary(result)
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        if (err instanceof ApiError && err.status === 404) {
          setSummary(null)
          return
        }
        // Missing or unavailable summaries are never fabricated.
        setSummary(null)
      })
    return () => controller.abort()
  }, [session.id, session.status, summaryOverride, refreshKey])

  if (!summary) return null

  return (
    <details
      open
      data-testid={`session-summary-${session.id}`}
      className="rounded-lg border border-line bg-surface text-sm shadow-xs"
    >
      <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-2 px-3.5 py-2.5">
        <span className="font-semibold text-ink">Session Summary</span>
        <span className="font-mono text-[10px] text-ink-faint">
          session {session.id}
        </span>
      </summary>
      <div className="grid gap-3 border-t border-line-subtle px-3.5 py-3 sm:grid-cols-2">
        <div className="sm:col-span-2" data-testid="session-summary-recap">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-subtle">
            Recap
          </h4>
          <p className="mt-1 text-sm leading-6 text-ink-secondary">
            {summary.summary_text}
          </p>
        </div>
        <SummaryList label="Covered" items={summary.covered} />
        <SummaryList label="Understood" items={summary.understood} />
        <SummaryList label="Struggled" items={summary.struggled} />
      </div>
    </details>
  )
}
