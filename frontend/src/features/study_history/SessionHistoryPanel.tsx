import type { SessionSummaryOut } from '../../api/runtimeTypes'
import type { SessionResponse } from '../../api/types'
import { SessionSummaryCard } from './SessionSummaryCard'
import { StudyTimeline } from './StudyTimeline'

export function SessionHistoryPanel({
  session,
  summary,
  refreshKey,
}: {
  session: SessionResponse
  summary?: SessionSummaryOut | null
  refreshKey?: string | number
}) {
  return (
    <div
      data-testid={`session-history-panel-${session.id}`}
      className="shrink-0 space-y-3 border-b border-line bg-surface-subtle/50 p-3"
    >
      <SessionSummaryCard
        session={session}
        summary={summary}
        refreshKey={refreshKey}
      />
      <StudyTimeline
        sessionId={session.id}
        refreshKey={refreshKey}
      />
    </div>
  )
}
