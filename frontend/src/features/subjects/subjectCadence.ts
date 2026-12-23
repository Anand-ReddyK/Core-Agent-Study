import type { StudyCadence } from '../../api/types'

export const DEFAULT_STUDY_CADENCE: StudyCadence & { sessions_per_week: number } = {
  frequency: 'weekly',
  target_session_minutes: 30,
  days_between_nudges: 7,
  sessions_per_week: 3,
  preferred_days: [],
}

export function defaultStudyCadence(): StudyCadence {
  return { ...DEFAULT_STUDY_CADENCE, preferred_days: [] }
}

export function normalizeStudyCadence(cadence: StudyCadence): StudyCadence {
  return {
    ...cadence,
    frequency: cadence.frequency.trim() || DEFAULT_STUDY_CADENCE.frequency,
    target_session_minutes:
      Number(cadence.target_session_minutes) || DEFAULT_STUDY_CADENCE.target_session_minutes,
    days_between_nudges:
      Number(cadence.days_between_nudges) || DEFAULT_STUDY_CADENCE.days_between_nudges,
    sessions_per_week:
      Number(cadence.sessions_per_week) || DEFAULT_STUDY_CADENCE.sessions_per_week,
    preferred_days: cadence.preferred_days ?? DEFAULT_STUDY_CADENCE.preferred_days,
  }
}
