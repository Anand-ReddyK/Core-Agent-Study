import type { SessionResponse } from '../../api/types'

function normalizedTargets(targets: string[] | undefined): string[] {
  return Array.from(new Set((targets ?? []).map((value) => value.trim()).filter(Boolean))).sort()
}

export function sameStudyTargets(a: string[] | undefined, b: string[] | undefined): boolean {
  const left = normalizedTargets(a)
  const right = normalizedTargets(b)
  return left.length === right.length && left.every((value, index) => value === right[index])
}

export function isLiveWorkspaceSession(session: SessionResponse): boolean {
  return (
    (session.mode === 'learn' || session.mode === 'revise') &&
    (session.status === 'active' || session.status === 'paused')
  )
}

export function findResumableLearnSession(
  sessions: SessionResponse[],
  subjectId: string,
  targets: string[],
): SessionResponse | null {
  return (
    sessions.find(
      (session) =>
        session.subject_id === subjectId &&
        session.mode === 'learn' &&
        (session.status === 'active' || session.status === 'paused') &&
        sameStudyTargets(session.targets, targets),
    ) ?? null
  )
}

export function findLiveSession(
  sessions: SessionResponse[],
  subjectId: string,
): SessionResponse | null {
  const subjectSessions = sessions.filter(
    (session) =>
      session.subject_id === subjectId &&
      (session.status === 'active' || session.status === 'paused'),
  )
  return (
    subjectSessions.find((session) => session.mode === 'learn') ??
    subjectSessions.find((session) => session.mode === 'revise') ??
    subjectSessions[0] ??
    null
  )
}
