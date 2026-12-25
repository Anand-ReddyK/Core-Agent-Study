import type { SubjectGoal } from '../../api/types'

export const MISSION_LIST_FIELDS = [
  'success_looks_like',
  'constraints',
  'out_of_scope',
] as const

export function missionLines(value: unknown): string {
  if (!Array.isArray(value)) return ''
  return value
    .map((item) => (typeof item === 'string' ? item.trim() : ''))
    .filter(Boolean)
    .join('\n')
}

export function missionInputValue(value: unknown): string {
  if (!Array.isArray(value)) return ''
  return value.map((item) => (typeof item === 'string' ? item : '')).join('\n')
}

export function parseMissionInput(value: string): string[] {
  return value.split('\n')
}

export function parseMissionLines(value: string): string[] {
  return value
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
}

export function normalizeMissionGoal(goal: Partial<SubjectGoal> | null | undefined): SubjectGoal {
  const source = goal ?? {}
  const why = String(source.why ?? '').trim()
  const purpose = String(source.purpose ?? '').trim()
  const effectiveWhy = why || purpose
  return {
    ...source,
    why: effectiveWhy,
    purpose: effectiveWhy,
    success_looks_like: Array.isArray(source.success_looks_like)
      ? source.success_looks_like
          .map((item) => (typeof item === 'string' ? item.trim() : ''))
          .filter(Boolean)
      : [],
    constraints: Array.isArray(source.constraints)
      ? source.constraints
          .map((item) => (typeof item === 'string' ? item.trim() : ''))
          .filter(Boolean)
      : [],
    out_of_scope: Array.isArray(source.out_of_scope)
      ? source.out_of_scope
          .map((item) => (typeof item === 'string' ? item.trim() : ''))
          .filter(Boolean)
      : [],
    urgency: String(source.urgency || 'medium'),
    target_depth: String(source.target_depth || 'practical'),
    target_date: source.target_date ?? null,
    coaching_profile: String(source.coaching_profile ?? ''),
  }
}

export function cleanMissionGoal(goal: SubjectGoal): SubjectGoal {
  const normalized = normalizeMissionGoal(goal)
  const why = normalized.why.trim()
  return {
    ...normalized,
    why,
    purpose: why,
    target_depth: normalized.target_depth.trim() || 'practical',
    coaching_profile: normalized.coaching_profile.trim(),
  }
}

export function missionChanged(existing: unknown, proposed: unknown): boolean {
  const before = normalizeMissionGoal(existing as Partial<SubjectGoal>)
  const after = normalizeMissionGoal(proposed as Partial<SubjectGoal>)
  return (
    before.why !== after.why ||
    JSON.stringify(before.success_looks_like) !== JSON.stringify(after.success_looks_like) ||
    JSON.stringify(before.constraints) !== JSON.stringify(after.constraints) ||
    JSON.stringify(before.out_of_scope) !== JSON.stringify(after.out_of_scope)
  )
}

export function renderMissionMarkdown(goal: Partial<SubjectGoal> | null | undefined): string {
  const normalized = normalizeMissionGoal(goal)
  const bullets = (items: string[], empty: string) =>
    items.length > 0 ? items.map((item) => `- ${item}`) : [empty]
  return [
    '# Mission',
    '',
    '## Why',
    normalized.why || 'Not yet recorded.',
    '',
    '## Success looks like',
    ...bullets(normalized.success_looks_like, '- Not yet recorded.'),
    '',
    '## Constraints',
    ...bullets(normalized.constraints, '- None recorded.'),
    '',
    '## Out of scope',
    ...bullets(normalized.out_of_scope, '- None recorded.'),
  ].join('\n')
}
