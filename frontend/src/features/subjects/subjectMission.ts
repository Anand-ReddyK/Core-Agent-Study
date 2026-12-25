import type { SubjectGoal } from '../../api/types'

export const MISSION_LIST_FIELDS = [
  'success_looks_like',
  'constraints',
  'out_of_scope',
] as const

type UnknownRecord = Record<string, unknown>

function cleanText(value: unknown): string {
  if (value === null || value === undefined) return ''
  return String(value).trim()
}

function cleanNullableText(value: unknown): string | null {
  if (value === null || value === undefined) return null
  const text = String(value).trim()
  return text || null
}

function cleanList(value: unknown): string[] {
  if (typeof value === 'string') {
    return value
      .split(/\r?\n/)
      .map((item) => item.trim())
      .filter(Boolean)
  }
  if (!Array.isArray(value)) return []
  return value
    .map((item) => (typeof item === 'string' ? item.trim() : ''))
    .filter(Boolean)
}

export function missionTextareaValue(value: unknown): string {
  if (!Array.isArray(value)) return ''
  return value.map((item) => (typeof item === 'string' ? item : '')).join('\n')
}

export function splitMissionTextarea(value: string): string[] {
  return value.split('\n')
}

export function parseMissionLines(value: string): string[] {
  return splitMissionTextarea(value)
    .map((line) => line.trim())
    .filter(Boolean)
}

export function normalizeMissionGoal(
  goal: Partial<SubjectGoal> | string | null | undefined,
): SubjectGoal {
  const raw: UnknownRecord =
    typeof goal === 'string'
      ? { purpose: goal }
      : goal && typeof goal === 'object'
        ? (goal as UnknownRecord)
        : {}
  const hasWhy = 'why' in raw
  const hasPurpose = 'purpose' in raw
  const summaryText = cleanText(raw.summary)
  const source: UnknownRecord = { ...raw }
  delete source.summary

  const effectiveWhy =
    cleanText(source.why) ||
    cleanText(source.purpose) ||
    (!hasWhy && !hasPurpose ? summaryText : '')

  return {
    ...(source as unknown as SubjectGoal),
    why: effectiveWhy,
    purpose: effectiveWhy,
    success_looks_like: cleanList(source.success_looks_like),
    constraints: cleanList(source.constraints),
    out_of_scope: cleanList(source.out_of_scope),
    urgency: cleanText(source.urgency) || 'medium',
    target_depth: cleanText(source.target_depth) || 'practical',
    target_date: cleanNullableText(source.target_date),
    coaching_profile: cleanText(source.coaching_profile),
    legacy_default_target: cleanNullableText(source.legacy_default_target),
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
