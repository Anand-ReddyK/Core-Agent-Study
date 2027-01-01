export interface InteractionRef {
  version: 1
  id: string
  revision: number
}

export type AnswerKind = 'text' | 'choice' | 'code' | 'hint' | 'unknown'

export type InteractionAnswer =
  | { kind: 'text' | 'choice' | 'code'; value: string }
  | { kind: 'hint' | 'unknown' }

export interface InteractionResolution {
  action: string
  revision: number
  answer: { kind: AnswerKind; value: string | null } | null
}

export interface Interaction extends InteractionRef {
  kind: 'clarification' | 'question' | 'proposal' | 'confirmation' | 'review' | 'escalation'
  status: 'pending' | 'resolved' | 'cancelled'
  subject_id: string | null
  session_id: string | null
  run_id: string | null
  objective: string
  prompt: string
  blocking: boolean
  question_type: 'understanding_check' | 'diagnostic_probe' | 'formal_assessment' | null
  instructions: string | null
  allowed_answers: string[]
  choices: { id: string; label: string }[]
  feedback: string | null
  history: InteractionResolution[]
  resolution: InteractionResolution | null
}

export function interactionRef({ version, id, revision }: Interaction): InteractionRef {
  return { version, id, revision }
}

function isResolution(value: unknown): value is InteractionResolution {
  if (!value || typeof value !== 'object') return false
  const { action, revision, answer } = value as Partial<InteractionResolution>
  return typeof action === 'string' && Number.isSafeInteger(revision) && (answer === null || (
    typeof answer === 'object' &&
    ['text', 'choice', 'code', 'hint', 'unknown'].includes(answer.kind) &&
    (answer.value === null || typeof answer.value === 'string')
  ))
}

export function isInteraction(value: unknown): value is Interaction {
  if (!value || typeof value !== 'object') return false
  const item = value as Partial<Interaction>
  return item.version === 1 && typeof item.id === 'string' && item.id.length > 0 &&
    Number.isSafeInteger(item.revision) && (item.revision ?? 0) > 0 &&
    ['clarification', 'question', 'proposal', 'confirmation', 'review', 'escalation'].includes(item.kind ?? '') &&
    ['pending', 'resolved', 'cancelled'].includes(item.status ?? '') &&
    typeof item.prompt === 'string' && typeof item.blocking === 'boolean' &&
    (item.instructions === null || typeof item.instructions === 'string') &&
    (item.feedback === null || typeof item.feedback === 'string') &&
    Array.isArray(item.allowed_answers) && item.allowed_answers.every((answer) => typeof answer === 'string') &&
    Array.isArray(item.choices) && item.choices.every((choice) =>
      choice && typeof choice.id === 'string' && typeof choice.label === 'string',
    ) &&
    Array.isArray(item.history) && item.history.every(isResolution) &&
    (item.resolution === null || isResolution(item.resolution))
}
