import type { SubjectDraftDocument, SubjectDraftState } from '../../api/runtimeTypes'

type AnyRecord = Record<string, any>

export const NEUTRAL_DRAFT_LABEL = 'Ready to start'
export const NEUTRAL_DRAFT_CREATE_REASON = 'Start the conversation to ground this Subject'

const DEFAULT_MILESTONES = [
  { id: 'base', label: 'Base', level: 1.5 },
  { id: 'comfortable', label: 'Comfortable', level: 2.5 },
  { id: 'expert', label: 'Expert', level: 3.5 },
]

const DEFAULT_MILESTONE_DESCRIPTIONS = new Set([
  '',
  'Recall and recognise the core vocabulary and mechanics.',
  'Explain and apply the main ideas without prompts.',
  'Reason through edge cases and teach the material clearly.',
])

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : value == null ? '' : String(value).trim()
}

function hasDefaultMilestones(milestones: unknown): boolean {
  if (!Array.isArray(milestones) || milestones.length !== DEFAULT_MILESTONES.length) {
    return false
  }
  return DEFAULT_MILESTONES.every((expected, index) => {
    const item = milestones[index] as AnyRecord | undefined
    if (!item || typeof item !== 'object') return false
    return (
      text(item.id) === expected.id &&
      text(item.label) === expected.label &&
      Number(item.default_level) === expected.level &&
      DEFAULT_MILESTONE_DESCRIPTIONS.has(text(item.description))
    )
  })
}

function isDraftMetadataEmpty(localDoc: SubjectDraftDocument | null | undefined): boolean {
  if (!localDoc) return false
  const subject = (localDoc.subject ?? {}) as AnyRecord
  if (text(subject.id) || text(subject.title) || text(subject.description)) return false

  const goal = (subject.goal ?? {}) as AnyRecord
  if (
    text(goal.why) ||
    text(goal.purpose) ||
    text(goal.coaching_profile) ||
    text(goal.target_date)
  ) {
    return false
  }
  if (
    ['success_looks_like', 'constraints', 'out_of_scope'].some((field) => {
      const value = goal[field]
      return Array.isArray(value)
        ? value.some((item) => Boolean(text(item)))
        : Boolean(text(value))
    })
  ) {
    return false
  }
  if (goal.urgency !== undefined && text(goal.urgency) !== 'medium') return false
  if (goal.target_depth !== undefined && text(goal.target_depth) !== 'practical') return false

  const cadence = (subject.cadence ?? {}) as AnyRecord
  if (cadence.frequency !== undefined && text(cadence.frequency) !== 'weekly') return false
  if (cadence.target_session_minutes != null && Number(cadence.target_session_minutes) !== 30) {
    return false
  }
  if (cadence.days_between_nudges != null && Number(cadence.days_between_nudges) !== 7) {
    return false
  }
  if (cadence.sessions_per_week != null && Number(cadence.sessions_per_week) !== 3) return false
  if (Array.isArray(cadence.preferred_days) && cadence.preferred_days.length > 0) return false

  if (subject.milestones !== undefined && !hasDefaultMilestones(subject.milestones)) return false
  if ((localDoc.topics ?? []).length > 0 || (localDoc.sources ?? []).length > 0) return false
  return true
}

function hasDraftActivity(draft: SubjectDraftState): boolean {
  if (Number(draft.revision ?? 1) > 1) return true
  if (
    (draft.messages ?? []).length > 0 ||
    (draft.proposals ?? []).length > 0 ||
    (draft.pending_proposals ?? []).length > 0
  ) {
    return true
  }
  if (
    (draft.read_sources ?? []).length > 0 ||
    (draft.search_sources ?? []).length > 0 ||
    (draft.search_errors ?? []).length > 0 ||
    draft.grounding_ready ||
    draft.search_primary_ok
  ) {
    return true
  }
  const research = draft.research as AnyRecord | undefined
  if (!research) return false
  if (
    research.search_attempted === true ||
    research.fetched_at ||
    research.query ||
    research.scope_signature ||
    research.search_primary_ok ||
    research.grounding_ready
  ) {
    return true
  }
  return (
    (Array.isArray(research.read_sources) && research.read_sources.length > 0) ||
    (Array.isArray(research.search_sources) && research.search_sources.length > 0) ||
    (Array.isArray(research.search_errors) && research.search_errors.length > 0)
  )
}

export function isUntouchedNewSubjectDraft(
  draft: SubjectDraftState | null | undefined,
  localDoc: SubjectDraftDocument | null | undefined,
): boolean {
  if (!draft || !localDoc) return false
  if (draft.status !== 'draft') return false
  if (draft.mode === 'edit' || draft.edit_id || draft.subject_id) return false
  if (hasDraftActivity(draft)) return false
  return isDraftMetadataEmpty(localDoc)
}
