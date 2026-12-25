import type { SubjectValidationError } from '../../api/runtimeTypes'

export function validationFieldLabel(field?: string): string {
  const normalized = String(field || '').replace(/^proposal\.value\.?/, '').replace(/^draft\./, '')
  const lower = normalized.toLowerCase()
  if (!normalized) return 'Draft'
  if (lower === 'proposal') return 'Proposal'
  if (lower === 'subject.title' || lower === 'title') return 'Subject Title'
  if (lower === 'subject.description' || lower === 'description') return 'Description'
  if (lower === 'subject.id' || lower === 'id') return 'Subject ID'
  if (lower.startsWith('subject.goal') || lower === 'goal') return 'Subject Goal'
  if (lower.startsWith('subject.cadence') || lower === 'cadence') return 'Study Cadence'
  if (lower.startsWith('subject.milestones') || lower === 'milestones') return 'Mastery Milestones'
  if (lower.includes('outcomes')) return 'Intended Outcomes'
  if (lower.startsWith('sources') || lower.includes('source')) return 'Sources'
  if (lower.startsWith('topics') || lower.startsWith('subtopics')) return 'Topics & Subtopics'
  return normalized.replace(/\[(\d+)\]/g, ' #$1').replace(/\./g, ' ')
}

export function conciseValidationMessage(error: SubjectValidationError): string {
  const raw = String(error.message || '').trim()
  const compact = raw.replace(/`/g, '').replace(/\s+/g, ' ')
  switch (error.code) {
    case 'OUTCOMES_REQUIRED':
      if (/existing Intended Outcomes/i.test(compact)) {
        return 'Keep or update at least one concrete Intended Outcome for this Subtopic.'
      }
      return 'Add at least one concrete, observable Intended Outcome for this Subtopic.'
    case 'INVALID_OUTCOMES':
      return 'Intended Outcomes must be nonempty descriptive text.'
    case 'SUBJECT_TITLE_REQUIRED':
      return 'Subject title cannot be empty.'
    case 'SUBJECT_TITLE_TOO_LONG':
      return 'Subject title must be 160 characters or fewer.'
    case 'PENDING_PROPOSAL_DECISION_REQUIRED':
      return 'Resolve the pending proposal before changing the draft or refreshing research.'
    case 'SUBJECT_ID_LOCKED':
      return 'Subject ID cannot change while editing an existing Subject.'
    case 'UNKNOWN_SOURCE':
      return 'A referenced Source is not linked to this Subject. Add or link the source first.'
    case 'GROUNDING_REQUIRED':
      return 'Material factual edits need successfully read source material. Refresh research or open Search Settings.'
    case 'INVALID_TOPIC_SUBTOPICS':
      return 'Topic subtopics must be complete Subtopic objects, not IDs or malformed entries.'
    default:
      return compact || 'This value needs attention.'
  }
}

export function validationSectionForField(field?: string): string | null {
  const lower = String(field || '').toLowerCase()
  if (!lower || lower.startsWith('proposal')) return null
  if (lower.includes('subject.title')) return 'title'
  if (lower.includes('subject.description')) return 'description'
  if (lower.includes('subject.goal')) return 'goal'
  if (lower.includes('subject.cadence')) return 'cadence'
  if (lower.includes('subject.milestones')) return 'milestones'
  if (lower.includes('outcomes')) return 'outcomes'
  if (lower.includes('topics') || lower.includes('subtopics')) return 'topics'
  if (lower.includes('sources')) return 'sources'
  return null
}

export function InlineFieldErrors({
  errors,
  testId,
  marker,
}: {
  errors: SubjectValidationError[]
  testId?: string
  marker?: string
}) {
  if (errors.length === 0) return null
  return (
    <div
      role="alert"
      tabIndex={-1}
      data-testid={testId}
      data-inline-field-error={marker ?? errors[0]?.field ?? 'draft'}
      className="mt-1.5 space-y-1 rounded-md border border-danger-line bg-danger-soft px-2.5 py-2 text-[11px] leading-relaxed text-danger-text-deep outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
    >
      <ul className="space-y-0.5">
        {errors.map((error, index) => (
          <li
            key={`${error.code}-${error.field ?? index}-${index}`}
            className="break-words [overflow-wrap:anywhere]"
          >
            <span className="font-semibold">{validationFieldLabel(error.field)}:</span>{' '}
            {conciseValidationMessage(error)}
          </li>
        ))}
      </ul>
    </div>
  )
}
