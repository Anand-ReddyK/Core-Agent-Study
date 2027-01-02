const progressStatuses = ['not_started', 'in_progress', 'completed', 'skipped', 'blocked'] as const
const ownerKinds = ['research', 'builder', 'learn', 'revise', 'coach', 'interview'] as const

export type ProgressStatus = (typeof progressStatuses)[number]

export interface ProgressRevision {
  run_id: string
  revision: number
}

export interface ProgressTask {
  id: string
  label: string
  order: number
  status: ProgressStatus
  required: boolean
  depends_on: string[]
  reason: string | null
}

export interface ProgressSnapshot {
  schema_version: 1
  owner: {
    kind: (typeof ownerKinds)[number]
    run_id: string
    subject_id: string | null
    session_id: string | null
    turn_id: string | null
    draft_id?: string
  }
  objective: string
  revision: number
  tasks: ProgressTask[]
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function isId(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0
}

export function isProgressRevision(value: unknown): value is ProgressRevision {
  return isRecord(value) && isId(value.run_id) &&
    typeof value.revision === 'number' && Number.isSafeInteger(value.revision) && value.revision > 0
}

function isTask(value: unknown): value is ProgressTask {
  return isRecord(value) && isId(value.id) && isId(value.label) &&
    typeof value.order === 'number' && Number.isSafeInteger(value.order) && value.order >= 0 &&
    progressStatuses.some((status) => status === value.status) &&
    typeof value.required === 'boolean' && Array.isArray(value.depends_on) &&
    value.depends_on.every(isId) && (value.reason === null || typeof value.reason === 'string')
}

export function isProgressSnapshot(value: unknown): value is ProgressSnapshot {
  if (!isRecord(value) || value.schema_version !== 1) return false
  const { owner } = value
  if (!isRecord(owner) || !ownerKinds.some((kind) => kind === owner.kind) ||
      (owner.kind === 'builder' && !isId(owner.draft_id)) ||
      !isProgressRevision({ run_id: owner.run_id, revision: value.revision }) ||
      ![owner.subject_id, owner.session_id, owner.turn_id].every((id) => id === null || isId(id)) ||
      !isId(value.objective) || !Array.isArray(value.tasks) || !value.tasks.every(isTask)) {
    return false
  }
  const tasks = value.tasks
  const ids = new Set(tasks.map((task) => task.id))
  return ids.size === tasks.length &&
    new Set(tasks.map((task) => task.order)).size === tasks.length &&
    tasks.every((task) => task.order < tasks.length && task.depends_on.every((id) => ids.has(id) && id !== task.id))
}

export function ownsResearchProgress(
  { owner }: ProgressSnapshot, session: { id: string; subject_id: string; mode: string },
): boolean {
  return session.mode === 'research' && owner.kind === 'research' && owner.session_id === session.id &&
    owner.subject_id === session.subject_id && owner.turn_id !== null
}
