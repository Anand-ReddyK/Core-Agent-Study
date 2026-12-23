import { useEffect, useState } from 'react'
import { Clock } from 'lucide-react'
import type { SessionResponse } from '../api/types'
import { formatSessionDuration, isEmptySession } from '../lib/format'

interface SessionActiveTimeProps {
  session: Pick<
    SessionResponse,
    | 'id'
    | 'status'
    | 'active_seconds'
    | 'turn_count'
    | 'summary'
    | 'is_running'
    | 'active_interval_started_at'
    | 'active_interval_remaining_seconds'
  >
  effectiveStatus?: string
  testId?: string
  className?: string
  hideIcon?: boolean
}

export function SessionActiveTime({
  session,
  effectiveStatus,
  testId,
  className = '',
  hideIcon = false,
}: SessionActiveTimeProps) {
  const status = effectiveStatus ?? session.status
  const empty = isEmptySession(session)
  const baseSeconds = Math.max(0, session.active_seconds ?? 0)
  const hasServerInterval = session.active_interval_started_at !== undefined
  const isTicking =
    status === 'active' &&
    !empty &&
    (hasServerInterval ? Boolean(session.active_interval_started_at) : true)
  const remainingAllowance =
    session.active_interval_remaining_seconds ?? (status === 'active' ? 300 : 0)

  const [snapshot, setSnapshot] = useState(() => ({
    key: `${session.id}:${status}:${baseSeconds}:${session.active_interval_started_at ?? ''}:${remainingAllowance}`,
    capturedAt: Date.now(),
    nowMs: Date.now(),
  }))

  useEffect(() => {
    const now = Date.now()
    setSnapshot({
      key: `${session.id}:${status}:${baseSeconds}:${session.active_interval_started_at ?? ''}:${remainingAllowance}`,
      capturedAt: now,
      nowMs: now,
    })
    if (!isTicking) return
    const timer = window.setInterval(() => {
      setSnapshot((prev) => ({ ...prev, nowMs: Date.now() }))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [
    session.id,
    status,
    baseSeconds,
    isTicking,
    session.active_interval_started_at,
    remainingAllowance,
  ])

  if (empty) return null

  const currentKey = `${session.id}:${status}:${baseSeconds}:${session.active_interval_started_at ?? ''}:${remainingAllowance}`
  const extraSeconds =
    isTicking && snapshot.key === currentKey
      ? Math.min(
          Math.max(0, (snapshot.nowMs - snapshot.capturedAt) / 1000),
          Math.max(0, remainingAllowance),
        )
      : 0
  const label = formatSessionDuration(baseSeconds + extraSeconds)

  return (
    <span
      data-testid={testId}
      title="Active study time"
      className={`inline-flex shrink-0 items-center gap-1 tabular-nums ${className}`}
    >
      {!hideIcon && <Clock className="h-3 w-3 shrink-0" aria-hidden="true" />}
      {label}
    </span>
  )
}
