import { useEffect, useState } from 'react'
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  ChevronRight,
  MessageSquare,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  Settings,
  Trash2,
} from 'lucide-react'
import type {
  CandidateSource,
  OnboardingSubtopicDraft,
  OnboardingTopicDraft,
  ReadSourcePayload,
  SubjectDraftDocument,
  SubjectDraftProposal,
  SubjectDraftState,
  SubjectReadReplacement,
  SubjectUnmetRequirement,
  SubjectValidationError,
  StageEvent,
  ToolCallSummary,
} from '../../api/runtimeTypes'
import {
  DEFAULT_STUDY_CADENCE,
  defaultStudyCadence,
  normalizeStudyCadence,
} from './subjectCadence'
import { safeHttpUrl, splitCommaList } from '../../lib/format'
import { SearchErrorBanner } from '../../components/SearchErrorBanner'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'
import { GrowingTextarea } from '../live_study/GrowingTextarea'
import { BuilderChat } from './BuilderChat'
import { SubjectEditDiff } from './SubjectEditDiff'
import {
  InPlaceEditProvider,
  useInPlaceEdit,
  useOptionalInPlaceEdit,
} from './InPlaceEditController'
import { P2ProposalBody, isP2Proposal } from './P2ProposalReceipt'

type AnyRecord = Record<string, any>

interface SubjectDraftWorkspaceProps {
  draft: SubjectDraftState
  localDoc: SubjectDraftDocument
  busy: boolean
  fullPage?: boolean
  showDraft?: boolean
  compactChrome?: boolean
  mode?: 'create' | 'edit'
  error: string | null
  errorCode?: string | null
  validationErrors?: SubjectValidationError[]
  statusNote: string | null
  stages: StageEvent[]
  currentStage: StageEvent | null
  startedAt: string | null
  streamingText: string
  thinking?: string
  toolCalls?: ToolCallSummary[]
  pendingUserMessage: string | null
  onDismissError?: () => void
  onDismissStatus?: () => void
  onUpdateDraft: (next: SubjectDraftDocument) => void
  onFlushEdits: () => void
  onEditProposalValue: (proposalId: string, value: unknown) => void
  onSaveProposalValue?: (proposalId: string, value: unknown) => Promise<void>
  onSendMessage: (message: string, options?: { action?: string }) => Promise<void>
  onAcceptProposal: (
    proposal: SubjectDraftProposal,
    value?: unknown,
    hasValue?: boolean,
    sourceIds?: string[],
    hasSourceIds?: boolean,
  ) => Promise<void>
  onDeclineProposal: (proposal: SubjectDraftProposal) => Promise<void>
  onRegenerateProposal: () => Promise<void>
  onRetryResearch: () => Promise<void>
  onCreateSubject: () => Promise<boolean>
  onApplyChanges?: () => Promise<boolean>
  onOpenSearchSettings?: (tab?: 'providers' | 'search') => void
}

function cloneDoc(doc: SubjectDraftDocument): SubjectDraftDocument {
  return JSON.parse(JSON.stringify(doc)) as SubjectDraftDocument
}

function applyCitationReplacementsToValue(
  value: unknown,
  replacements: Record<string, string>,
): { value: unknown; changed: boolean } {
  let changed = false
  const cloned = JSON.parse(JSON.stringify(value ?? null)) as unknown
  const visit = (node: unknown): unknown => {
    if (Array.isArray(node)) return node.map(visit)
    if (!node || typeof node !== 'object') return node
    const record = node as AnyRecord
    for (const key of Object.keys(record)) {
      if (key === 'source_ids' && Array.isArray(record[key])) {
        const next: string[] = []
        for (const raw of record[key]) {
          if (typeof raw !== 'string') continue
          const sid = raw.trim()
          if (!sid) continue
          const mapped = replacements[sid] ?? sid
          if (mapped !== sid) changed = true
          if (!next.includes(mapped)) next.push(mapped)
        }
        record[key] = next
      } else {
        record[key] = visit(record[key])
      }
    }
    return record
  }
  return { value: visit(cloned), changed }
}

function applyCitationReplacementsToIds(
  ids: string[],
  replacements: Record<string, string>,
): { ids: string[]; changed: boolean } {
  let changed = false
  const next: string[] = []
  for (const raw of ids) {
    const sid = typeof raw === 'string' ? raw.trim() : ''
    if (!sid) continue
    const mapped = replacements[sid] ?? sid
    if (mapped !== sid) changed = true
    if (!next.includes(mapped)) next.push(mapped)
  }
  return { ids: next, changed }
}

function isCitationError(error: SubjectValidationError): boolean {
  return (
    error.code === 'UNREAD_CITATION' ||
    error.code === 'UNREVIEWED_CITATION_REMOVAL'
  )
}

function sectionTitle(section: string): string {
  const labels: Record<string, string> = {
    goal: 'Subject Goal',
    milestones: 'Mastery Milestones',
    cadence: 'Study Cadence',
    subject: 'Subject Metadata',
    sources: 'Sources',
    topic: 'Topic',
    subtopic: 'Subtopic',
    outcomes: 'Intended Outcomes',
    outcome: 'Intended Outcome',
    intended_outcomes: 'Intended Outcomes',
    subtopic_outcomes: 'Intended Outcomes',
  }
  return labels[section.toLowerCase()] ?? section
}

function isEditMode(draft: SubjectDraftState): boolean {
  return (
    draft.mode === 'edit' ||
    Boolean(draft.edit_id) ||
    draft.status === 'editing' ||
    draft.status === 'applied'
  )
}

function formatProposalPreview(section: string, value: unknown): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  if (section === 'goal' && typeof value === 'object') {
    const goal = value as AnyRecord
    return [
      goal.purpose ? `purpose: ${goal.purpose}` : null,
      goal.urgency ? `urgency: ${goal.urgency}` : null,
      goal.target_depth ? `depth: ${goal.target_depth}` : null,
    ]
      .filter(Boolean)
      .join(' • ')
  }
  if (section === 'milestones' && Array.isArray(value)) {
    return value
      .map((m) => (m && typeof m === 'object' ? (m as AnyRecord).label : String(m)))
      .filter(Boolean)
      .join(', ')
  }
  if (section === 'cadence' && typeof value === 'object') {
    const cadence = value as AnyRecord
    return [
      cadence.frequency ? `${cadence.frequency}` : null,
      cadence.target_session_minutes ? `${cadence.target_session_minutes} min` : null,
      cadence.sessions_per_week ? `${cadence.sessions_per_week}x/week` : null,
      cadence.days_between_nudges ? `nudge every ${cadence.days_between_nudges}d` : null,
    ]
      .filter(Boolean)
      .join(' • ')
  }
  if (
    (section === 'outcomes' ||
      section === 'outcome' ||
      section === 'intended_outcomes' ||
      section === 'subtopic_outcomes') &&
    value &&
    typeof value === 'object' &&
    !Array.isArray(value)
  ) {
    return Object.values(value as Record<string, unknown>)
      .map((v) => String(v ?? '').trim())
      .filter(Boolean)
      .join(' • ')
  }
  if ((section === 'topic' || section === 'subtopic') && typeof value === 'object') {
    const item = value as AnyRecord
    const outcomes =
      item.outcomes && typeof item.outcomes === 'object' && !Array.isArray(item.outcomes)
        ? Object.values(item.outcomes as Record<string, unknown>)
            .map((v) => String(v ?? '').trim())
            .filter(Boolean)
            .join(' • ')
        : ''
    return [item.title, item.id, outcomes].filter(Boolean).join(' — ')
  }
  if (section === 'subject' && typeof value === 'object') {
    const subject = value as AnyRecord
    return Object.entries(subject)
      .filter(([, v]) => v !== undefined && v !== null && v !== '')
      .map(([k, v]) => `${k}: ${String(v)}`)
      .join(' • ')
  }
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  if (Array.isArray(value)) {
    return value
      .map((item) =>
        item && typeof item === 'object'
          ? Object.values(item as AnyRecord)
              .filter((v) => v !== undefined && v !== null && v !== '')
              .join(' • ')
          : String(item ?? ''),
      )
      .filter(Boolean)
      .join(', ')
  }
  if (typeof value === 'object') {
    const record = value as AnyRecord
    return Object.entries(record)
      .filter(([, v]) => v !== undefined && v !== null && v !== '')
      .map(([k, v]) => `${k}: ${typeof v === 'object' ? JSON.stringify(v) : String(v)}`)
      .join(' • ')
  }
  return String(value)
}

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

function InlineFieldErrors({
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

export function PendingNotice({
  paths,
  text,
  fieldId,
}: {
  paths: string[]
  text: string
  fieldId?: string
}) {
  if (!text) return null
  return (
    <span
      id={fieldId}
      data-pending-change={paths.join(',')}
      className="mt-1.5 flex min-w-0 items-start gap-1.5 rounded-md border border-warning-line-strong bg-warning-soft px-2.5 py-1.5 text-[11px] font-medium text-warning-text-darkest"
    >
      <span className="shrink-0 rounded bg-warning-line px-1 py-0.5 text-[10px] uppercase">
        Pending change
      </span>
      <span className="min-w-0 whitespace-pre-wrap break-words [overflow-wrap:anywhere]">
        {text}
      </span>
    </span>
  )
}

function outcomeEntriesFromRecord(outcomes: unknown): Array<{ key: string; value: string }> {
  if (!outcomes || typeof outcomes !== 'object' || Array.isArray(outcomes)) return []
  return Object.entries(outcomes as Record<string, unknown>).map(([key, value]) => ({
    key,
    value: typeof value === 'string' ? value : String(value ?? ''),
  }))
}

function nextOutcomeKey(entries: Array<{ key: string }>): string {
  const used = new Set(entries.map((entry) => entry.key))
  let index = 1
  while (used.has(`o${index}`)) index += 1
  return `o${index}`
}

export function OutcomesEditor({
  outcomes,
  onChange,
  labelPrefix = 'Intended Outcome',
  addLabel = 'Add Intended Outcome',
  readOnly = false,
  disabled = false,
  idPrefix,
}: {
  outcomes: unknown
  onChange: (next: Record<string, string>) => void
  labelPrefix?: string
  addLabel?: string
  readOnly?: boolean
  disabled?: boolean
  idPrefix?: string
}) {
  const locked = readOnly || disabled
  const entries = outcomeEntriesFromRecord(outcomes)
  const emitEntries = (next: Array<{ key: string; value: string }>) => {
    if (locked) return
    const record: Record<string, string> = {}
    for (const entry of next) record[entry.key] = entry.value
    onChange(record)
  }
  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p className="text-[11px] leading-relaxed text-ink-subtle">
          Concrete, observable performances this subtopic should let the learner demonstrate.
        </p>
        {!readOnly && (
          <button
            type="button"
            disabled={locked}
            title={disabled ? 'Resolve the pending proposal before editing Intended Outcomes.' : undefined}
            onClick={() => emitEntries([...entries, { key: nextOutcomeKey(entries), value: '' }])}
            className="inline-flex items-center gap-1 rounded-md border border-line-strong bg-surface px-2.5 py-1 text-[11px] font-medium text-ink-secondary transition hover:border-primary-line-strong hover:text-primary-strong disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Plus className="h-3 w-3" />
            {addLabel}
          </button>
        )}
      </div>
      {entries.length === 0 ? (
        <p className="text-xs text-ink-subtle">
          No intended outcomes yet. Add one to describe what this subtopic should let you do.
        </p>
      ) : (
        <div className="space-y-2.5">
          {entries.map((entry, index) => {
            const fieldId = idPrefix ? `${idPrefix}-outcome-${entry.key}` : undefined
            return (
              <div key={entry.key} className="space-y-1">
                <div className="flex items-center justify-between gap-2">
                  <label
                    htmlFor={fieldId}
                    className="text-xs font-medium text-ink-secondary"
                  >
                    {labelPrefix} {index + 1}
                  </label>
                  <div className="flex items-center gap-1.5">
                    <span
                      className="font-mono text-[10px] text-ink-faint"
                      title="Stored outcome identifier"
                    >
                      {entry.key}
                    </span>
                    {!readOnly && (
                      <button
                        type="button"
                        disabled={locked}
                        onClick={() => emitEntries(entries.filter((_, itemIndex) => itemIndex !== index))}
                        aria-label={`Remove ${labelPrefix.toLowerCase()} ${index + 1}`}
                        className="rounded p-1 text-ink-faint transition hover:bg-danger-soft hover:text-danger-text disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                </div>
                <GrowingTextarea
                  id={fieldId}
                  rows={3}
                  maxHeightPx={240}
                  aria-label={`${labelPrefix} ${index + 1}`}
                  value={entry.value}
                  readOnly={locked}
                  disabled={locked}
                  onChange={(e) => {
                    const value = e.target.value
                    emitEntries(
                      entries.map((item, itemIndex) =>
                        itemIndex === index ? { ...item, value } : item,
                      ),
                    )
                  }}
                  placeholder="e.g., Explain how a protocol recovers from packet loss"
                  className="block w-full resize-none rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm leading-relaxed text-ink placeholder:text-ink-subtle focus:border-primary-focus focus:ring-2 focus:ring-primary-line-subtle focus:outline-none disabled:bg-surface-subtle disabled:text-ink-muted"
                />
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

const READ_ONLY_FIELD_LABELS: Record<string, string> = {
  purpose: 'Purpose',
  urgency: 'Urgency',
  target_depth: 'Target depth',
  target_date: 'Target date',
  coaching_profile: 'Coaching profile',
  frequency: 'Frequency',
  target_session_minutes: 'Session minutes',
  sessions_per_week: 'Sessions per week',
  days_between_nudges: 'Nudge after (days)',
  preferred_days: 'Preferred days',
  id: 'ID',
  title: 'Title',
  description: 'Description',
  outcomes: 'Intended Outcomes',
  prerequisites: 'Prerequisites',
  source_ids: 'Source IDs',
  label: 'Label',
  default_level: 'Default level',
  tier: 'Tier',
  url: 'URL',
  authority_type: 'Authority type',
  evidence_quality: 'Evidence quality',
  read: 'Read',
  topic_id: 'Topic ID',
}

function readableFieldLabel(key: string): string {
  return (
    READ_ONLY_FIELD_LABELS[key] ??
    key
      .replace(/_/g, ' ')
      .replace(/\b\w/g, (char) => char.toUpperCase())
  )
}

export function ProposalReadOnlyValue({ value }: { value: unknown }) {
  if (value === null || value === undefined || value === '') {
    return <span className="text-ink-faint">—</span>
  }
  if (typeof value === 'string') {
    return (
      <p className="whitespace-pre-wrap break-words text-sm leading-relaxed text-ink [overflow-wrap:anywhere]">
        {value}
      </p>
    )
  }
  if (typeof value === 'number' || typeof value === 'boolean') {
    return <span className="text-sm text-ink">{String(value)}</span>
  }
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="text-ink-faint">—</span>
    return (
      <ul className="space-y-1.5">
        {value.map((item, index) => (
          <li
            key={index}
            className="whitespace-pre-wrap break-words text-sm leading-relaxed text-ink [overflow-wrap:anywhere]"
          >
            {typeof item === 'object' && item !== null ? (
              <ProposalReadOnlyValue value={item} />
            ) : (
              String(item ?? '')
            )}
          </li>
        ))}
      </ul>
    )
  }
  if (typeof value === 'object') {
    const record = value as Record<string, unknown>
    const entries = Object.entries(record).filter(([, item]) => item !== undefined)
    if (entries.length === 0) return <span className="text-ink-faint">—</span>
    return (
      <div className="space-y-2">
        {entries.map(([key, item]) => {
          if (
            (key === 'outcomes' || key === 'intended_outcomes') &&
            item &&
            typeof item === 'object' &&
            !Array.isArray(item)
          ) {
            const outcomeEntries = Object.entries(item as Record<string, unknown>)
            return (
              <div key={key} className="space-y-1.5">
                <p className="text-[11px] font-medium text-ink-muted">Intended Outcomes</p>
                {outcomeEntries.length === 0 ? (
                  <span className="text-sm text-ink-faint">—</span>
                ) : (
                  <div className="space-y-1.5">
                    {outcomeEntries.map(([outcomeId, outcomeValue]) => (
                      <div key={outcomeId} className="space-y-0.5">
                        <span className="block font-mono text-[10px] text-ink-faint">
                          {outcomeId}
                        </span>
                        <ProposalReadOnlyValue value={outcomeValue} />
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )
          }
          const isIdField = key === 'id' || key.endsWith('_id') || key === 'source_ids'
          return (
            <div
              key={key}
              className="grid gap-0.5 sm:grid-cols-[9.5rem_minmax(0,1fr)] sm:gap-2"
            >
              <span className="text-[11px] font-medium text-ink-muted">
                {readableFieldLabel(key)}
              </span>
              <div className="min-w-0">
                {isIdField && typeof item === 'string' ? (
                  <span className="break-all font-mono text-xs text-ink-secondary [overflow-wrap:anywhere]">
                    {item}
                  </span>
                ) : isIdField && Array.isArray(item) ? (
                  <span className="break-all font-mono text-xs text-ink-secondary [overflow-wrap:anywhere]">
                    {item.map((entry) => String(entry)).join(', ') || '—'}
                  </span>
                ) : (
                  <ProposalReadOnlyValue value={item} />
                )}
              </div>
            </div>
          )
        })}
      </div>
    )
  }
  return <span className="text-sm text-ink">{String(value)}</span>
}

function ProposalValueEditor({
  proposal,
  value,
  onChange,
  lockSubjectId = false,
}: {
  proposal: SubjectDraftProposal
  value: unknown
  onChange: (next: unknown) => void
  lockSubjectId?: boolean
}) {
  const section = proposal.section.toLowerCase()

  const updateObject = (patch: AnyRecord) => {
    const base = value && typeof value === 'object' && !Array.isArray(value) ? (value as AnyRecord) : {}
    onChange({ ...base, ...patch })
  }

  if (
    section === 'outcomes' ||
    section === 'outcome' ||
    section === 'intended_outcomes' ||
    section === 'subtopic_outcomes'
  ) {
    return (
      <OutcomesEditor
        outcomes={value}
        onChange={(next) => onChange(next)}
        labelPrefix="Proposed Intended Outcome"
        addLabel="Add proposed intended outcome"
      />
    )
  }

  if (section === 'goal') {
    const goal = (value && typeof value === 'object' ? (value as AnyRecord) : {}) as AnyRecord
    return (
      <div className="space-y-2.5">
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Goal purpose</span>
          <GrowingTextarea
            rows={3}
            maxHeightPx={220}
            aria-label="Proposed Goal Purpose"
            value={String(goal.purpose ?? '')}
            onChange={(e) => updateObject({ purpose: e.target.value })}
            className="mt-1 w-full resize-none rounded-lg border border-line-strong bg-surface px-2.5 py-2 text-sm leading-relaxed focus:border-primary-focus focus:outline-none"
          />
        </label>
        <div className="grid gap-2.5 sm:grid-cols-2">
          <label className="block text-xs">
            <span className="font-medium text-ink-secondary">Urgency</span>
            <select
              aria-label="Proposed Goal Urgency"
              value={String(goal.urgency ?? 'medium')}
              onChange={(e) => updateObject({ urgency: e.target.value })}
              className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
            >
              <option value="low">low</option>
              <option value="medium">medium</option>
              <option value="high">high</option>
            </select>
          </label>
          <label className="block text-xs">
            <span className="font-medium text-ink-secondary">Target depth</span>
            <select
              aria-label="Proposed Goal Target Depth"
              value={String(goal.target_depth ?? 'practical')}
              onChange={(e) => updateObject({ target_depth: e.target.value })}
              className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
            >
              <option value="practical">practical</option>
              <option value="deep">deep</option>
              <option value="hobby">hobby</option>
            </select>
          </label>
        </div>
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Target date</span>
          <input
            type="date"
            aria-label="Proposed Goal Target Date"
            value={String(goal.target_date ?? '')}
            onChange={(e) => updateObject({ target_date: e.target.value || null })}
            className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
          />
        </label>
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Coaching profile</span>
          <GrowingTextarea
            rows={2}
            maxHeightPx={180}
            aria-label="Proposed Goal Coaching Profile"
            value={String(goal.coaching_profile ?? '')}
            onChange={(e) => updateObject({ coaching_profile: e.target.value })}
            className="mt-1 w-full resize-none rounded-lg border border-line-strong bg-surface px-2.5 py-2 text-sm leading-relaxed focus:border-primary-focus focus:outline-none"
          />
        </label>
      </div>
    )
  }

  if (section === 'cadence') {
    const cadence = (value && typeof value === 'object' ? (value as AnyRecord) : {}) as AnyRecord
    return (
      <div className="grid gap-2.5 sm:grid-cols-2">
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Frequency</span>
          <input
            type="text"
            aria-label="Proposed Study Cadence Frequency"
            value={String(cadence.frequency ?? '')}
            onChange={(e) => updateObject({ frequency: e.target.value })}
            className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
          />
        </label>
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Session minutes</span>
          <input
            type="number"
            aria-label="Proposed Session Minutes"
            value={Number(cadence.target_session_minutes ?? DEFAULT_STUDY_CADENCE.target_session_minutes)}
            onChange={(e) => updateObject({ target_session_minutes: Number(e.target.value) })}
            className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
          />
        </label>
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Sessions per week</span>
          <input
            type="number"
            min={1}
            max={28}
            aria-label="Proposed Sessions Per Week"
            value={Number(cadence.sessions_per_week ?? DEFAULT_STUDY_CADENCE.sessions_per_week)}
            onChange={(e) => updateObject({ sessions_per_week: Number(e.target.value) })}
            className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
          />
        </label>
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Nudge after (days)</span>
          <input
            type="number"
            aria-label="Proposed Nudge After (days)"
            value={Number(cadence.days_between_nudges ?? DEFAULT_STUDY_CADENCE.days_between_nudges)}
            onChange={(e) => updateObject({ days_between_nudges: Number(e.target.value) })}
            className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
          />
        </label>
      </div>
    )
  }

  if (section === 'subject') {
    const subject = (value && typeof value === 'object' ? (value as AnyRecord) : {}) as AnyRecord
    return (
      <div className="space-y-2.5">
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Subject title</span>
          <GrowingTextarea
            rows={1}
            maxHeightPx={120}
            aria-label="Proposed Subject Title"
            value={String(subject.title ?? '')}
            onChange={(e) => updateObject({ title: e.target.value })}
            className="mt-1 w-full resize-none rounded-lg border border-line-strong bg-surface px-2.5 py-2 text-sm leading-relaxed focus:border-primary-focus focus:outline-none"
          />
        </label>
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Subject ID</span>
          <input
            type="text"
            aria-label="Proposed Subject ID"
            value={String(subject.id ?? '')}
            disabled={lockSubjectId}
            title={
              lockSubjectId
                ? 'Subject ID cannot change while editing an existing Subject.'
                : undefined
            }
            onChange={(e) => updateObject({ id: e.target.value })}
            className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-sm disabled:bg-surface-subtle disabled:text-ink-muted"
          />
        </label>
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Description</span>
          <GrowingTextarea
            rows={3}
            maxHeightPx={240}
            aria-label="Proposed Subject Description"
            value={String(subject.description ?? '')}
            onChange={(e) => updateObject({ description: e.target.value })}
            className="mt-1 w-full resize-none rounded-lg border border-line-strong bg-surface px-2.5 py-2 text-sm leading-relaxed focus:border-primary-focus focus:outline-none"
          />
        </label>
      </div>
    )
  }

  if (section === 'milestones' && Array.isArray(value)) {
    const milestones = value as AnyRecord[]
    return (
      <div className="space-y-2.5">
        {milestones.map((m, idx) => (
          <div
            key={`${proposal.id}-ms-${idx}`}
            className="space-y-2 border-t border-line-subtle pt-2.5 first:border-t-0 first:pt-0"
          >
            <div className="flex items-start justify-between gap-2">
              <label className="block min-w-0 flex-1 text-xs">
                <span className="font-medium text-ink-secondary">Milestone label</span>
                <GrowingTextarea
                  rows={1}
                  maxHeightPx={100}
                  aria-label={`Proposed Milestone Label ${idx + 1}`}
                  value={String(m.label ?? '')}
                  onChange={(e) => {
                    const next = milestones.map((item, i) =>
                      i === idx ? { ...item, label: e.target.value } : item,
                    )
                    onChange(next)
                  }}
                  className="mt-1 w-full resize-none rounded-lg border border-line-strong bg-surface px-2 py-1.5 text-sm focus:border-primary-focus focus:outline-none"
                />
              </label>
              <button
                type="button"
                aria-label={`Remove proposed milestone ${idx + 1}`}
                onClick={() => onChange(milestones.filter((_, i) => i !== idx))}
                className="mt-5 rounded p-1.5 text-ink-faint transition hover:bg-danger-soft hover:text-danger-text"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
            <label className="block text-xs">
              <span className="font-medium text-ink-secondary">Milestone description</span>
              <GrowingTextarea
                rows={2}
                maxHeightPx={180}
                aria-label={`Proposed Milestone Description ${idx + 1}`}
                value={String(m.description ?? '')}
                onChange={(e) => {
                  const next = milestones.map((item, i) =>
                    i === idx ? { ...item, description: e.target.value } : item,
                  )
                  onChange(next)
                }}
                className="mt-1 w-full resize-none rounded-lg border border-line-strong bg-surface px-2 py-2 text-sm leading-relaxed focus:border-primary-focus focus:outline-none"
              />
            </label>
          </div>
        ))}
        <button
          type="button"
          onClick={() =>
            onChange([
              ...milestones,
              {
                id: `milestone-${milestones.length + 1}`,
                label: '',
                description: '',
                default_level: 2.0,
              },
            ])
          }
          className="inline-flex items-center gap-1 rounded-md border border-dashed border-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-ink-secondary hover:border-primary-line-strong hover:text-primary-strong"
        >
          <Plus className="h-3.5 w-3.5" />
          Add proposed milestone
        </button>
      </div>
    )
  }

  if (section === 'topic' || section === 'subtopic') {
    const items = (Array.isArray(value) ? value : [value]) as AnyRecord[]
    return (
      <div className="space-y-3">
        {items.map((item, idx) => {
          if (!item || typeof item !== 'object') return null
          const setItem = (patch: AnyRecord) => {
            if (Array.isArray(value)) {
              onChange(items.map((entry, i) => (i === idx ? { ...entry, ...patch } : entry)))
            } else {
              onChange({ ...(item as AnyRecord), ...patch })
            }
          }
          return (
            <div
              key={`${proposal.id}-item-${idx}`}
              className="space-y-2.5 border-t border-line-subtle pt-3 first:border-t-0 first:pt-0"
            >
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">
                  {section === 'topic' ? 'Topic title' : 'Subtopic title'}
                </span>
                <GrowingTextarea
                  rows={1}
                  maxHeightPx={120}
                  aria-label={section === 'topic' ? 'Proposed Topic Title' : 'Proposed Subtopic Title'}
                  value={String(item.title ?? '')}
                  onChange={(e) => setItem({ title: e.target.value })}
                  className="mt-1 w-full resize-none rounded-lg border border-line-strong bg-surface px-2.5 py-2 text-sm leading-relaxed focus:border-primary-focus focus:outline-none"
                />
              </label>
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">ID</span>
                <input
                  type="text"
                  aria-label={section === 'topic' ? 'Proposed Topic ID' : 'Proposed Subtopic ID'}
                  value={String(item.id ?? '')}
                  onChange={(e) => setItem({ id: e.target.value })}
                  className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-sm focus:border-primary-focus focus:outline-none"
                />
              </label>
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Description</span>
                <GrowingTextarea
                  rows={3}
                  maxHeightPx={240}
                  aria-label={
                    section === 'topic'
                      ? 'Proposed Topic Description'
                      : 'Proposed Subtopic Description'
                  }
                  value={String(item.description ?? '')}
                  onChange={(e) => setItem({ description: e.target.value })}
                  className="mt-1 w-full resize-none rounded-lg border border-line-strong bg-surface px-2.5 py-2 text-sm leading-relaxed focus:border-primary-focus focus:outline-none"
                />
              </label>
              {section === 'subtopic' && (
                <div className="space-y-2 rounded-lg border border-line bg-surface-subtle/50 p-3">
                  <p className="text-xs font-medium text-ink-secondary">Intended Outcomes</p>
                  <OutcomesEditor
                    outcomes={item.outcomes}
                    onChange={(next) => setItem({ outcomes: next })}
                    labelPrefix="Proposed Intended Outcome"
                    addLabel="Add proposed intended outcome"
                  />
                </div>
              )}
            </div>
          )
        })}
      </div>
    )
  }

  return (
    <div className="space-y-2">
      <ProposalReadOnlyValue value={value} />
      <p className="text-[11px] leading-relaxed text-ink-subtle">
        Review this value in the full draft form to edit it before accepting, or regenerate the
        proposal for editable fields here.
      </p>
    </div>
  )
}

type ProposalCardProps = {
  proposal: SubjectDraftProposal
  draft: SubjectDraftState
  busy: boolean
  editedValue: unknown
  readOnly?: boolean
  fieldErrors?: SubjectValidationError[]
  replacementChoices?: Record<string, string>
  onEditValue: (next: unknown) => void
  onSaveValue?: (next: unknown) => Promise<void>
  onChooseReplacement?: (sourceId: string, replacementId: string) => void
  onAccept: () => void
  onDecline: () => void
  onRegenerate: () => void
}

export function ProposalCard(props: ProposalCardProps) {
  const context = useOptionalInPlaceEdit()
  if (context) return <ProposalCardBody {...props} />
  return (
    <InPlaceEditProvider>
      <ProposalCardBody {...props} />
    </InPlaceEditProvider>
  )
}

function ProposalCardBody({
  proposal,
  draft,
  busy,
  editedValue,
  readOnly = false,
  fieldErrors = [],
  replacementChoices = {},
  onEditValue,
  onSaveValue,
  onChooseReplacement,
  onAccept,
  onDecline,
  onRegenerate,
}: ProposalCardProps) {
  const { activeEdit } = useInPlaceEdit()
  const pending = proposal.status === 'pending'
  const stale = proposal.status === 'stale'
  const accepted = proposal.status === 'accepted'
  const declined = proposal.status === 'declined'
  const superseded = proposal.status === 'superseded'
  const interactive = !readOnly && (pending || stale)
  const resolved = !interactive
  const p2 = isP2Proposal(proposal)
  const p2Kind = proposal.section.toLowerCase() === 'subtopic' ? 'subtopic' : 'topic'
  const editMode = isEditMode(draft)
  const hasPendingProposal =
    (draft.pending_proposals ?? []).some((item) => item.status === 'pending') ||
    (draft.proposals ?? []).some((item) => item.status === 'pending')
  const pendingBlocksRegenerate = hasPendingProposal && editMode
  const readSources = draft.read_sources ?? []
  const citationErrors = fieldErrors.filter(isCitationError)
  const effectiveCitationIds = Array.isArray(proposal.effective_source_ids)
    ? proposal.effective_source_ids
    : proposal.source_ids ?? []
  const sourceProvenance = effectiveCitationIds
    .map((sid) => {
      const source = (draft.sources ?? []).find((s) => s.id === sid)
      const read = readSources.find((r) => (r.source_id || r.id) === sid)
      return { sid, source, read }
    })
    .filter((item) => item.source || item.read)
  const readSourceCount = sourceProvenance.filter((item) => Boolean(item.read)).length

  const statusLabel =
    proposal.status === 'pending'
      ? 'Pending approval'
      : proposal.status === 'stale'
        ? 'Stale — needs review'
        : proposal.status === 'accepted'
          ? 'Accepted'
          : proposal.status === 'declined'
            ? 'Declined'
            : proposal.status === 'superseded'
              ? 'Superseded'
              : proposal.status

  const headerPillText =
    pending && busy
      ? 'Regenerating…'
      : pending && p2
        ? p2Kind === 'topic'
          ? '1 new topic · Awaiting approval'
          : '1 addition · Awaiting approval'
        : statusLabel

  const badgeClass = stale
    ? 'bg-danger-soft text-danger-text-strong ring-danger-line'
    : pending
      ? 'bg-warning-soft-hover text-warning-text-darker ring-warning-line'
      : accepted
        ? 'bg-success-soft text-success-text-strong ring-success-line'
        : 'bg-surface-muted text-ink-muted ring-line'

  const stateAttr = pending
    ? 'pending'
    : accepted
      ? 'accepted'
      : declined || superseded
        ? 'declined'
        : stale
          ? 'pending'
          : 'declined'

  const finalValue = accepted
    ? proposal.accepted_value ?? proposal.value
    : proposal.user_value !== null && proposal.user_value !== undefined
      ? proposal.user_value
      : proposal.value

  const displayValue = interactive ? editedValue : finalValue
  const editingProposal = activeEdit?.target.proposalId === proposal.id
  const editable = pending && !readOnly && !busy
  const effectiveSaveValue: (next: unknown) => Promise<void> =
    onSaveValue ??
    ((next) => {
      onEditValue(next)
      return Promise.resolve()
    })

  const inlineFieldErrors =
    fieldErrors.length > 0 ? (
      <InlineFieldErrors
        errors={fieldErrors}
        testId="proposal-validation-errors"
        marker="proposal"
      />
    ) : null

  const citationReview =
    citationErrors.length > 0 ? (
      <div
        data-testid="subject-draft-citation-review"
        className="space-y-2 rounded-lg border border-warning-line-strong bg-warning-soft/50 p-2.5 text-xs text-warning-text-darkest"
      >
        <p className="font-semibold">
          Review a specific read replacement before accepting
        </p>
        {citationErrors.map((error, errorIndex) => {
          const sourceId = String(error.source_id ?? '').trim()
          const replacements = Array.isArray(error.read_replacements)
            ? error.read_replacements
            : []
          const selected = sourceId ? replacementChoices[sourceId] : undefined
          return (
            <fieldset
              key={`${sourceId || 'citation'}-${errorIndex}`}
              data-testid={`subject-draft-citation-replacements-${sourceId || errorIndex}`}
              className="space-y-1.5 rounded-md border border-warning-line bg-surface p-2"
            >
              <legend className="px-1 text-[11px] font-semibold text-warning-text-darker">
                Replacement for {sourceId || 'active citation'}
              </legend>
              <p className="whitespace-pre-wrap break-words text-[11px] leading-relaxed text-warning-text-deep [overflow-wrap:anywhere]">
                {error.message}
              </p>
              {replacements.length > 0 ? (
                <div className="space-y-1.5">
                  {replacements.map((replacement: SubjectReadReplacement) => {
                    const href = safeHttpUrl(replacement.url)
                    const rid = String(replacement.source_id || '').trim()
                    const checked = selected === rid
                    return (
                      <label
                        key={rid}
                        className={`block cursor-pointer rounded-md border px-2 py-1.5 transition ${
                          checked
                            ? 'border-primary-line-strong bg-primary-soft/50'
                            : 'border-line bg-surface hover:border-primary-line'
                        }`}
                      >
                        <span className="flex flex-wrap items-center gap-1.5">
                          <input
                            type="radio"
                            name={`citation-replacement-${proposal.id}-${sourceId}`}
                            value={rid}
                            checked={checked}
                            disabled={busy || !rid}
                            aria-label={`Use ${replacement.title || rid} (${rid}) as replacement for ${sourceId}`}
                            onChange={() => {
                              if (rid) onChooseReplacement?.(sourceId, rid)
                            }}
                          />
                          <span className="font-medium text-ink-secondary">
                            {replacement.title || rid}
                          </span>
                          <span className="font-mono text-[10px] text-ink-faint">
                            {rid}
                          </span>
                          {checked && (
                            <span className="rounded bg-primary-solid px-1.5 py-0.5 text-[10px] font-semibold text-on-accent">
                              Selected
                            </span>
                          )}
                        </span>
                        {href && (
                          <a
                            href={href}
                            target="_blank"
                            rel="noreferrer"
                            onClick={(event) => event.stopPropagation()}
                            className="mt-0.5 block break-all font-mono text-[10px] text-primary [overflow-wrap:anywhere] hover:underline"
                          >
                            {href}
                          </a>
                        )}
                        {replacement.excerpt && (
                          <span className="mt-1 block whitespace-pre-wrap break-words text-[10px] leading-relaxed text-ink-muted [overflow-wrap:anywhere]">
                            {String(replacement.excerpt)}
                          </span>
                        )}
                      </label>
                    )
                  })}
                  {!selected && (
                    <p className="text-[11px] text-warning-text-deep">
                      Choose one of the read sources above to apply on acceptance.
                      Selecting a source does not change the draft until you accept.
                    </p>
                  )}
                  {selected && (
                    <p className="text-[11px] text-ink-secondary">
                      Selected replacement: <span className="font-mono">{selected}</span>.
                      It will be applied only when you accept this proposal.
                    </p>
                  )}
                </div>
              ) : (
                <p className="text-[11px] text-warning-text-deep">
                  No relevant supporting read replacement is available. Read this source
                  or edit the proposed content so it no longer depends on the citation.
                </p>
              )}
            </fieldset>
          )
        })}
      </div>
    ) : null

  const staleAlert = stale && !readOnly ? (
    <div
      role="alert"
      className="rounded-lg border border-danger-line bg-surface px-3 py-2.5 text-xs text-danger-text-deep"
    >
      <div className="flex items-start gap-2">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
        <div className="min-w-0 space-y-1.5">
          <p className="font-semibold">This proposal is stale because the draft changed.</p>
          <p className="whitespace-pre-wrap break-words [overflow-wrap:anywhere]">
            {proposal.stale_reason || 'Review the latest draft or regenerate this proposal.'}
          </p>
          <button
            type="button"
            disabled={busy || pendingBlocksRegenerate}
            title={
              pendingBlocksRegenerate
                ? 'Resolve the pending proposal before regenerating.'
                : undefined
            }
            onClick={onRegenerate}
            className="inline-flex items-center gap-1 rounded-md bg-primary-solid px-2.5 py-1 text-xs font-medium text-on-accent transition hover:bg-primary-solid-hover disabled:cursor-not-allowed disabled:opacity-50"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Regenerate proposal
          </button>
        </div>
      </div>
    </div>
  ) : null

  const resolvedFooter =
    accepted || declined || superseded ? (
      <div className="p2-actions p2-footer">
        <div className="p2-resolved-note">
          {accepted ? (
            <>
              <span className="p2-pill p2-pill-success">✓ Accepted</span>
              <span>Decision recorded · read-only in history</span>
            </>
          ) : (
            <>
              <span className="p2-pill p2-pill-soft">Declined</span>
              <span>Decision recorded · draft unchanged</span>
            </>
          )}
        </div>
      </div>
    ) : null

  const regenerateDisabled =
    busy || (pending && editMode) || pendingBlocksRegenerate
  const acceptLabel = p2Kind === 'topic' ? 'Accept topic' : 'Accept addition'
  const acceptText = p2Kind === 'topic' ? '✓ Accept topic' : '✓ Accept addition'

  return (
    <section
      data-testid="subject-draft-proposal-card"
      data-proposal-card
      data-proposal-status={proposal.status}
      data-proposal-id={proposal.id}
      data-proposal-kind={p2 ? p2Kind : proposal.section.toLowerCase()}
      data-state={stateAttr}
      data-busy={busy && pending ? 'true' : undefined}
      aria-busy={busy && pending ? true : undefined}
      tabIndex={-1}
      aria-label={`${statusLabel} proposal for ${sectionTitle(proposal.section)}`}
      aria-live={pending || stale ? 'polite' : undefined}
      className={`p2-receipt${editingProposal ? ' editing-in-place' : ''}`}
    >
      <h4 className="sr-only">Proposed {sectionTitle(proposal.section)}</h4>
      <div className="p2-head">
        <div className="p2-head-l">
          <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Proposed change to Subject Draft</span>
        </div>
        <span
          data-testid="proposal-status-pill"
          className={`shrink-0 rounded-full px-2 py-0.5 text-[10.5px] font-semibold ring-1 sm:text-[11px] ${
            busy && pending
              ? 'bg-surface-muted text-ink-muted ring-line'
              : badgeClass
          }`}
        >
          {headerPillText}
        </span>
      </div>

      {p2 && staleAlert && <div className="p2-stale">{staleAlert}</div>}

      {p2 ? (
        <>
          <P2ProposalBody
            proposal={proposal}
            value={displayValue}
            draft={draft}
            busy={busy && pending}
            editable={editable}
            onSaveValue={effectiveSaveValue}
          />
          {pending && !readOnly && (inlineFieldErrors || citationReview) && (
            <div className="p2-legacy-body !pt-0">
              {inlineFieldErrors}
              {citationReview}
            </div>
          )}
          {resolved && (
            <div className="sr-only" data-testid="subject-draft-proposal-final">
              <span>Final wording</span>
              <ProposalReadOnlyValue value={finalValue} />
            </div>
          )}
        </>
      ) : (
        <div className="p2-legacy-body">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0 flex-1">
              <h4 className="text-sm font-semibold text-ink">
                Proposed {sectionTitle(proposal.section)}
              </h4>
              <p className="mt-0.5 whitespace-pre-wrap break-words text-xs leading-relaxed text-ink-muted [overflow-wrap:anywhere]">
                {proposal.summary}
              </p>
              {proposal.rationale && (
                <p className="mt-1.5 whitespace-pre-wrap break-words text-xs leading-relaxed text-ink-secondary [overflow-wrap:anywhere]">
                  <span className="font-semibold">Reason given:</span> {proposal.rationale}
                </p>
              )}
            </div>
          </div>

          {staleAlert}

          {pending && !readOnly && (
            <div className="space-y-2.5 border-t border-warning-line/80 pt-3">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-ink-subtle">
                Edit proposed value before approval
              </p>
              <ProposalValueEditor
                proposal={proposal}
                value={editedValue}
                onChange={onEditValue}
                lockSubjectId={editMode}
              />
              {inlineFieldErrors}
              {citationReview}
            </div>
          )}

          {resolved && (
            <div className="space-y-2 border-t border-line pt-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-ink-subtle">
                  {accepted ? 'Final wording' : 'Proposed wording'}
                </p>
                <span className="text-[11px] font-medium text-ink-muted">
                  Decision: {statusLabel}
                </span>
              </div>
              <div
                data-testid="subject-draft-proposal-final"
                className="rounded-lg border border-line bg-surface px-3 py-2.5"
              >
                <ProposalReadOnlyValue value={finalValue} />
              </div>
              {proposal.needs_review && proposal.review_reason && (
                <p className="rounded-md border border-warning-line-strong bg-warning-soft px-2.5 py-1.5 text-[11px] text-warning-text-darkest">
                  Needs re-review: {proposal.review_reason}
                </p>
              )}
            </div>
          )}
        </div>
      )}

      {sourceProvenance.length > 0 && (
        <div className="p2-src" data-testid="subject-draft-proposal-sources">
          <details className="p2-source-details">
            <summary>
              <span className="inline-flex items-center gap-1.5">
                <span className="text-success-text-strong" aria-hidden="true">
                  ✓
                </span>
                Grounded in {readSourceCount} read source
                {readSourceCount === 1 ? '' : 's'}
              </span>
              <span className="p2-src-link">
                Details
                <ChevronRight className="p2-chev h-3.5 w-3.5" aria-hidden="true" />
              </span>
            </summary>
            <div className="p2-source-list">
              {sourceProvenance.map(({ sid, source, read }) => {
                const href = safeHttpUrl(source?.url ?? read?.url)
                const excerpt = read?.excerpt
                return (
                  <div key={sid} className="p2-source-chip">
                    <div className="p2-source-row">
                      <span
                        className="p2-source-read"
                        data-read={read ? 'true' : 'false'}
                      >
                        {read ? 'Read' : 'Offered link'}
                      </span>
                      <span className="p2-source-title">
                        {source?.title || read?.title || sid}
                      </span>
                      <span className="font-mono text-[10px] text-ink-faint">{sid}</span>
                    </div>
                    {href && (
                      <a
                        href={href}
                        target="_blank"
                        rel="noreferrer"
                        className="p2-source-url"
                      >
                        {href}
                      </a>
                    )}
                    {excerpt && (
                      <p className="p2-source-excerpt">{String(excerpt)}</p>
                    )}
                  </div>
                )
              })}
            </div>
          </details>
        </div>
      )}

      {pending && !readOnly && !editingProposal && (
        <div className="p2-actions p2-footer">
          <button
            type="button"
            disabled={busy}
            onClick={onDecline}
            aria-label="Decline proposal"
            className="p2-btn p2-btn-ghost p2-btn-xs"
          >
            Decline
          </button>
          <button
            type="button"
            disabled={regenerateDisabled}
            title={
              pending && editMode
                ? 'Accept, edit the value, or decline this proposal before regenerating.'
                : pendingBlocksRegenerate
                  ? 'Accept, edit the value, or decline this proposal before regenerating.'
                  : undefined
            }
            onClick={onRegenerate}
            aria-label="Regenerate proposal"
            className="p2-btn p2-btn-outline p2-btn-xs"
          >
            <RotateCcw className="h-3 w-3" aria-hidden="true" />
            Regenerate
          </button>
          <span className="p2-spacer" />
          <button
            type="button"
            disabled={busy}
            onClick={onAccept}
            aria-label={p2 ? acceptLabel : 'Approve and accept proposal'}
            className="p2-btn p2-btn-primary p2-btn-xs"
          >
            {p2 ? acceptText : '✓ Accept'}
          </button>
        </div>
      )}

      {resolvedFooter}
    </section>
  )
}

export function TopicEditor({
  topics,
  onChange,
  readOnly = false,
  disabled = false,
}: {
  topics: OnboardingTopicDraft[]
  onChange: (topics: OnboardingTopicDraft[]) => void
  readOnly?: boolean
  disabled?: boolean
}) {
  const locked = readOnly || disabled
  const updateTopic = (idx: number, patch: Partial<OnboardingTopicDraft>) => {
    if (locked) return
    onChange(topics.map((t, i) => (i === idx ? { ...t, ...patch } : t)))
  }
  const moveTopic = (idx: number, direction: -1 | 1) => {
    if (locked) return
    const target = idx + direction
    if (target < 0 || target >= topics.length) return
    const next = [...topics]
    const [item] = next.splice(idx, 1)
    next.splice(target, 0, item)
    onChange(next)
  }
  const updateSub = (
    topicIdx: number,
    subIdx: number,
    patch: Partial<OnboardingSubtopicDraft>,
  ) => {
    if (locked) return
    onChange(
      topics.map((t, ti) =>
        ti === topicIdx
          ? {
              ...t,
              subtopics: (t.subtopics ?? []).map((s, si) =>
                si === subIdx ? { ...s, ...patch } : s,
              ),
            }
          : t,
      ),
    )
  }
  const moveSub = (topicIdx: number, subIdx: number, direction: -1 | 1) => {
    if (locked) return
    const topic = topics[topicIdx]
    const subtopics = topic.subtopics ?? []
    const target = subIdx + direction
    if (target < 0 || target >= subtopics.length) return
    const next = [...subtopics]
    const [item] = next.splice(subIdx, 1)
    next.splice(target, 0, item)
    updateTopic(topicIdx, { subtopics: next })
  }
  const fieldClass =
    'mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-2 text-sm focus:border-primary-focus focus:outline-none disabled:bg-surface-subtle disabled:text-ink-muted'
  const compactFieldClass =
    'mt-1 w-full rounded-lg border border-line-strong bg-surface px-2 py-1.5 font-mono text-xs focus:border-primary-focus focus:outline-none disabled:bg-surface-subtle disabled:text-ink-muted'
  return (
    <div className="space-y-3">
      {topics.map((topic, tIdx) => (
        <div
          key={`${topic.id || 'topic'}-${tIdx}`}
          className="space-y-3 rounded-lg border border-line bg-surface-subtle/40 p-3"
        >
          <div className="flex items-start gap-2">
            <div className="grid min-w-0 flex-1 gap-2.5 sm:grid-cols-2">
              <label className="block min-w-0 text-xs">
                <span className="font-medium text-ink-secondary">Topic ID</span>
                <input
                  type="text"
                  aria-label={`Topic ID ${tIdx + 1}`}
                  value={topic.id ?? ''}
                  disabled={locked}
                  onChange={(e) => updateTopic(tIdx, { id: e.target.value })}
                  className={compactFieldClass}
                />
              </label>
              <label className="block min-w-0 text-xs">
                <span className="font-medium text-ink-secondary">Topic title</span>
                <GrowingTextarea
                  rows={1}
                  maxHeightPx={100}
                  aria-label={`Topic title for ${topic.id}`}
                  value={topic.title ?? ''}
                  disabled={locked}
                  onChange={(e) => updateTopic(tIdx, { title: e.target.value })}
                  className={`${fieldClass} resize-none leading-relaxed`}
                />
              </label>
              <label className="block min-w-0 text-xs sm:col-span-2">
                <span className="font-medium text-ink-secondary">Topic description</span>
                <GrowingTextarea
                  rows={2}
                  maxHeightPx={200}
                  aria-label={`Topic description for ${topic.id}`}
                  value={topic.description ?? ''}
                  disabled={locked}
                  onChange={(e) => updateTopic(tIdx, { description: e.target.value })}
                  className={`${fieldClass} resize-none leading-relaxed`}
                />
              </label>
            </div>
            {!readOnly && (
              <div className="mt-4 flex shrink-0 items-center gap-0.5">
                <button
                  type="button"
                  aria-label={`Move topic ${topic.id || tIdx + 1} up`}
                  disabled={locked || tIdx === 0}
                  onClick={() => moveTopic(tIdx, -1)}
                  className="rounded p-1 text-ink-faint transition hover:bg-surface hover:text-ink-secondary disabled:opacity-30"
                >
                  <ArrowUp className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  aria-label={`Move topic ${topic.id || tIdx + 1} down`}
                  disabled={locked || tIdx === topics.length - 1}
                  onClick={() => moveTopic(tIdx, 1)}
                  className="rounded p-1 text-ink-faint transition hover:bg-surface hover:text-ink-secondary disabled:opacity-30"
                >
                  <ArrowDown className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  aria-label={`Remove topic ${topic.id || tIdx + 1}`}
                  disabled={locked}
                  onClick={() => onChange(topics.filter((_, i) => i !== tIdx))}
                  className="rounded p-1 text-ink-faint transition hover:bg-danger-soft hover:text-danger-text disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            )}
          </div>
          <div className="space-y-2.5 border-t border-line-subtle pt-3">
            {(topic.subtopics ?? []).map((sub, sIdx) => (
              <div
                key={`${sub.id || 'sub'}-${sIdx}`}
                className="space-y-2 rounded-lg border border-line bg-surface p-3"
              >
                <div className="flex items-start gap-2">
                  <div className="grid min-w-0 flex-1 gap-2.5 sm:grid-cols-2">
                    <label className="block min-w-0 text-xs">
                      <span className="font-medium text-ink-muted">Subtopic ID</span>
                      <input
                        type="text"
                        aria-label={`Subtopic ID ${tIdx + 1}-${sIdx + 1}`}
                        value={sub.id ?? ''}
                        disabled={locked}
                        onChange={(e) => updateSub(tIdx, sIdx, { id: e.target.value })}
                        className={compactFieldClass}
                      />
                    </label>
                    <label className="block min-w-0 text-xs">
                      <span className="font-medium text-ink-muted">Subtopic title</span>
                      <GrowingTextarea
                        rows={1}
                        maxHeightPx={100}
                        aria-label={`Subtopic title for ${sub.id}`}
                        value={sub.title ?? ''}
                        disabled={locked}
                        onChange={(e) => updateSub(tIdx, sIdx, { title: e.target.value })}
                        className={`${fieldClass} resize-none leading-relaxed`}
                      />
                    </label>
                    <label className="block min-w-0 text-xs sm:col-span-2">
                      <span className="font-medium text-ink-muted">Subtopic description</span>
                      <GrowingTextarea
                        rows={2}
                        maxHeightPx={200}
                        aria-label={`Subtopic description for ${sub.id}`}
                        value={sub.description ?? ''}
                        disabled={locked}
                        onChange={(e) => updateSub(tIdx, sIdx, { description: e.target.value })}
                        className={`${fieldClass} resize-none leading-relaxed`}
                      />
                    </label>
                    <label className="block min-w-0 text-xs">
                      <span className="font-medium text-ink-muted">Prerequisites</span>
                      <input
                        type="text"
                        aria-label={`Prerequisites for ${sub.id}`}
                        value={(sub.prerequisites ?? []).join(', ')}
                        disabled={locked}
                        onChange={(e) =>
                          updateSub(tIdx, sIdx, { prerequisites: splitCommaList(e.target.value) })
                        }
                        className={compactFieldClass}
                      />
                    </label>
                    <label className="block min-w-0 text-xs">
                      <span className="font-medium text-ink-muted">Source IDs</span>
                      <input
                        type="text"
                        aria-label={`Source IDs for ${sub.id}`}
                        value={(sub.source_ids ?? []).join(', ')}
                        disabled={locked}
                        onChange={(e) =>
                          updateSub(tIdx, sIdx, { source_ids: splitCommaList(e.target.value) })
                        }
                        className={compactFieldClass}
                      />
                    </label>
                  </div>
                  {!readOnly && (
                    <div className="mt-4 flex shrink-0 items-center gap-0.5">
                      <button
                        type="button"
                        aria-label={`Move subtopic ${sub.id || sIdx + 1} up`}
                        disabled={locked || sIdx === 0}
                        onClick={() => moveSub(tIdx, sIdx, -1)}
                        className="rounded p-1 text-ink-faint transition hover:bg-surface-subtle hover:text-ink-secondary disabled:opacity-30"
                      >
                        <ArrowUp className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        aria-label={`Move subtopic ${sub.id || sIdx + 1} down`}
                        disabled={locked || sIdx === (topic.subtopics?.length ?? 0) - 1}
                        onClick={() => moveSub(tIdx, sIdx, 1)}
                        className="rounded p-1 text-ink-faint transition hover:bg-surface-subtle hover:text-ink-secondary disabled:opacity-30"
                      >
                        <ArrowDown className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        aria-label={`Remove subtopic ${sub.id || sIdx + 1}`}
                        disabled={locked}
                        onClick={() =>
                          updateTopic(tIdx, {
                            subtopics: (topic.subtopics ?? []).filter((_, i) => i !== sIdx),
                          })
                        }
                        className="rounded p-1 text-ink-faint transition hover:bg-danger-soft hover:text-danger-text disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  )}
                </div>
              </div>
            ))}
            {!readOnly && (
              <button
                type="button"
                disabled={locked}
                title={disabled ? 'Resolve the pending proposal before adding a Subtopic.' : undefined}
                onClick={() =>
                  updateTopic(tIdx, {
                    subtopics: [
                      ...(topic.subtopics ?? []),
                      {
                        id: `${topic.id || 'topic'}.sub-${(topic.subtopics?.length ?? 0) + 1}`,
                        title: '',
                        description: '',
                        order_index: topic.subtopics?.length ?? 0,
                        tier: 'core',
                        outcomes: {},
                        prerequisites: [],
                        source_ids: [],
                      },
                    ],
                  })
                }
                className="inline-flex items-center gap-1 rounded-md border border-line-strong bg-surface px-2.5 py-1 text-[11px] font-medium text-ink-secondary transition hover:border-primary-line-strong hover:text-primary-strong disabled:cursor-not-allowed disabled:opacity-50"
              >
                <Plus className="h-3 w-3" />
                Add subtopic
              </button>
            )}
          </div>
        </div>
      ))}
      {!readOnly && (
        <button
          type="button"
          disabled={locked}
          title={disabled ? 'Resolve the pending proposal before adding a Topic.' : undefined}
          onClick={() =>
            onChange([
              ...topics,
              {
                id: `topic-${topics.length + 1}`,
                title: '',
                description: '',
                order_index: topics.length,
                subtopics: [],
              },
            ])
          }
          className="inline-flex items-center gap-1 rounded-md border border-dashed border-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition hover:border-primary-line-strong hover:text-primary-strong disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Plus className="h-3.5 w-3.5" />
          Add topic
        </button>
      )}
    </div>
  )
}

export function SubjectDraftWorkspace({
  draft,
  localDoc,
  busy,
  fullPage = false,
  showDraft = true,
  compactChrome = false,
  mode = 'create',
  error,
  errorCode,
  validationErrors = [],
  statusNote,
  stages,
  currentStage,
  startedAt,
  streamingText,
  thinking = '',
  toolCalls = [],
  pendingUserMessage,
  onDismissError,
  onDismissStatus,
  onUpdateDraft,
  onFlushEdits,
  onEditProposalValue,
  onSaveProposalValue,
  onSendMessage,
  onAcceptProposal,
  onDeclineProposal,
  onRegenerateProposal,
  onRetryResearch,
  onCreateSubject,
  onApplyChanges,
  onOpenSearchSettings,
}: SubjectDraftWorkspaceProps) {
  const [message, setMessage] = useState('')
  const [proposalEdits, setProposalEdits] = useState<Record<string, unknown>>({})
  const [replacementChoices, setReplacementChoices] = useState<
    Record<string, Record<string, string>>
  >({})
  const [showFullForm, setShowFullForm] = useState(true)
  const isEdit = mode === 'edit' || draft.mode === 'edit' || Boolean(draft.edit_id)

  const subject = (localDoc.subject ?? {}) as AnyRecord
  const goal = (subject.goal ?? {}) as AnyRecord
  const cadence = (subject.cadence ?? {}) as AnyRecord
  const milestones = Array.isArray(subject.milestones) ? (subject.milestones as AnyRecord[]) : []
  const topics = localDoc.topics ?? []
  const sources = localDoc.sources ?? []
  const activeProposals = (draft.proposals ?? []).filter(
    (p) => p.status === 'pending' || p.status === 'stale',
  )
  const acceptedNeedingReview = (draft.proposals ?? []).filter(
    (p) => p.status === 'accepted' && p.needs_review,
  )

  useEffect(() => {
    setProposalEdits((prev) => {
      const next: Record<string, unknown> = {}
      for (const p of draft.proposals ?? []) {
        if (p.id in prev) next[p.id] = prev[p.id]
      }
      return next
    })
    setReplacementChoices((prev) => {
      const pendingIds = new Set(
        (draft.proposals ?? []).filter((p) => p.status === 'pending').map((p) => p.id),
      )
      let changed = false
      const next: Record<string, Record<string, string>> = {}
      for (const [proposalId, choices] of Object.entries(prev)) {
        if (pendingIds.has(proposalId)) next[proposalId] = choices
        else changed = true
      }
      return changed ? next : prev
    })
  }, [draft.proposals])

  const proposalValue = (proposal: SubjectDraftProposal): unknown => {
    if (proposal.id in proposalEdits) return proposalEdits[proposal.id]
    if (proposal.user_value !== null && proposal.user_value !== undefined) return proposal.user_value
    return proposal.value
  }

  const pendingGoal = activeProposals.find((p) => p.section === 'goal')
  const pendingCadence = activeProposals.find((p) => p.section === 'cadence')
  const pendingMilestones = activeProposals.find((p) => p.section === 'milestones')
  const pendingSubject = activeProposals.find((p) => p.section === 'subject')
  const pendingSubjectFields = (pendingSubject?.value ?? {}) as AnyRecord
  const pendingTopic = activeProposals.find((p) => p.section === 'topic')
  const pendingSubtopic = activeProposals.find((p) => p.section === 'subtopic')
  const pendingSources = activeProposals.find((p) => p.section === 'sources')

  const goalPreview = pendingGoal
    ? formatProposalPreview('goal', proposalValue(pendingGoal))
    : ''
  const cadencePreview = pendingCadence
    ? formatProposalPreview('cadence', proposalValue(pendingCadence))
    : ''
  const milestonesPreview = pendingMilestones
    ? formatProposalPreview('milestones', proposalValue(pendingMilestones))
    : ''

  const updateSubjectField = (patch: AnyRecord) => {
    const next = cloneDoc(localDoc)
    next.subject = { ...(next.subject as AnyRecord), ...patch } as any
    onUpdateDraft(next)
  }

  const updateGoal = (patch: AnyRecord) => {
    const next = cloneDoc(localDoc)
    const currentSubject = (next.subject ?? {}) as AnyRecord
    const currentGoal = (currentSubject.goal ?? {}) as AnyRecord
    next.subject = { ...currentSubject, goal: { ...currentGoal, ...patch } } as any
    onUpdateDraft(next)
  }

  const updateCadence = (patch: AnyRecord) => {
    const next = cloneDoc(localDoc)
    const currentSubject = (next.subject ?? {}) as AnyRecord
    const currentCadence = { ...defaultStudyCadence(), ...((currentSubject.cadence ?? {}) as AnyRecord), ...patch }
    next.subject = {
      ...currentSubject,
      cadence: normalizeStudyCadence(currentCadence as any),
    } as any
    onUpdateDraft(next)
  }

  const updateMilestone = (idx: number, patch: AnyRecord) => {
    const next = cloneDoc(localDoc)
    const currentSubject = (next.subject ?? {}) as AnyRecord
    const current = Array.isArray(currentSubject.milestones)
      ? (currentSubject.milestones as AnyRecord[])
      : []
    next.subject = {
      ...currentSubject,
      milestones: current.map((m, i) => (i === idx ? { ...m, ...patch } : m)),
    } as any
    onUpdateDraft(next)
  }

  const removeMilestone = (idx: number) => {
    const next = cloneDoc(localDoc)
    const currentSubject = (next.subject ?? {}) as AnyRecord
    const current = Array.isArray(currentSubject.milestones)
      ? (currentSubject.milestones as AnyRecord[])
      : []
    next.subject = {
      ...currentSubject,
      milestones: current.filter((_, i) => i !== idx),
    } as any
    onUpdateDraft(next)
  }

  const updateTopics = (nextTopics: OnboardingTopicDraft[]) => {
    const next = cloneDoc(localDoc)
    next.topics = nextTopics
    onUpdateDraft(next)
  }

  const updateSources = (nextSources: CandidateSource[]) => {
    const next = cloneDoc(localDoc)
    next.sources = nextSources
    onUpdateDraft(next)
  }

  const submitMessage = async () => {
    const trimmed = message.trim()
    if (!trimmed || busy) return
    setMessage('')
    await onSendMessage(trimmed)
  }

  const messages = draft.messages ?? []
  const structuredUnmet = Array.isArray(draft.unmet_requirements)
    ? draft.unmet_requirements
    : undefined
  const unmetKeyed = structuredUnmet?.find((req) => req.requirement === 'keyed_search')
  const unmetRead = structuredUnmet?.find((req) => req.requirement === 'read_source')
  const unmetActive =
    structuredUnmet?.filter((req) => req.requirement === 'active_citation') ?? []
  const searchProviderErrors = (draft.search_errors ?? []).some(
    (err) => err.settings_url !== null && err.provider !== 'fetch',
  )
  const creationReady = isEdit
    ? Boolean(draft.grounding_ready && draft.search_primary_ok)
    : structuredUnmet
      ? structuredUnmet.length === 0
      : Boolean(draft.grounding_ready && draft.search_primary_ok)
  const hasGroundingBlock = !creationReady && draft.status === 'draft' && !isEdit
  const readinessLabel = creationReady
    ? 'Grounded'
    : unmetActive.length > 0
      ? 'Needs citation review'
      : unmetKeyed
        ? 'Needs keyed search'
        : structuredUnmet
          ? 'Needs relevant read'
          : draft.grounding_ready
            ? 'Needs keyed search'
            : 'Needs sourced research'
  const allowSearchSettings = !structuredUnmet || Boolean(unmetKeyed)
  const showPanelSettings =
    Boolean(onOpenSearchSettings) &&
    allowSearchSettings &&
    (structuredUnmet === undefined
      ? (draft.search_errors ?? []).length === 0
      : Boolean(unmetKeyed) &&
        (unmetKeyed?.reasons ?? []).includes('keyed_search_not_succeeded'))
  const showErrorBannerSettings =
    Boolean(onOpenSearchSettings) &&
    allowSearchSettings &&
    (structuredUnmet === undefined
      ? true
      : Boolean(unmetKeyed) &&
        ((unmetKeyed?.reasons ?? []).includes('keyed_search_not_succeeded') ||
          searchProviderErrors))

  const fieldErrorsForProposal = (proposal: SubjectDraftProposal) => {
    return validationErrors.filter((err) => {
      if (err.field && !err.field.startsWith('proposal')) return false
      const proposalOrigins = (err.origins ?? []).filter((origin) =>
        origin.startsWith('proposal:'),
      )
      if (proposalOrigins.length > 0) {
        return proposalOrigins.includes(`proposal:${proposal.id}`)
      }
      const pending = (draft.proposals ?? []).filter((p) => p.status === 'pending')
      return pending.length === 1 && pending[0].id === proposal.id
    })
  }

  const handleAcceptProposal = (proposal: SubjectDraftProposal) => {
    const errors = fieldErrorsForProposal(proposal)
    const citationErrors = errors.filter(isCitationError)
    const choices = replacementChoices[proposal.id] ?? {}
    const erroredIds = new Set(
      citationErrors
        .map((err) => String(err.source_id ?? '').trim())
        .filter(Boolean),
    )
    const relevantChoices: Record<string, string> = {}
    for (const [oldId, replacementId] of Object.entries(choices)) {
      if (erroredIds.has(oldId) && replacementId) {
        relevantChoices[oldId] = replacementId
      }
    }
    const baseValue = proposalValue(proposal)
    const edited =
      proposal.id in proposalEdits ||
      (proposal.user_value !== null && proposal.user_value !== undefined)
    let nextValue: unknown = baseValue
    let hasValue = edited
    let nextSourceIds: string[] | undefined
    let hasSourceIds = false
    if (Object.keys(relevantChoices).length > 0) {
      const replacedValue = applyCitationReplacementsToValue(baseValue, relevantChoices)
      if (replacedValue.changed) {
        nextValue = replacedValue.value
        hasValue = true
      }
      const replacedTop = applyCitationReplacementsToIds(
        proposal.source_ids ?? [],
        relevantChoices,
      )
      const proposalOriginReplaced = citationErrors.some((err) => {
        const sid = String(err.source_id ?? '').trim()
        return (
          Boolean(sid) &&
          Boolean(relevantChoices[sid]) &&
          (err.origins ?? []).includes(`proposal:${proposal.id}`)
        )
      })
      if (replacedTop.changed) {
        nextSourceIds = replacedTop.ids
        hasSourceIds = true
      } else if (proposalOriginReplaced) {
        const topIds = [...(proposal.source_ids ?? [])]
        for (const [oldId, replacementId] of Object.entries(relevantChoices)) {
          if (!topIds.includes(oldId) && !topIds.includes(replacementId)) {
            topIds.push(replacementId)
          }
        }
        nextSourceIds = topIds
        hasSourceIds = true
      }
    }
    void onAcceptProposal(
      proposal,
      nextValue,
      hasValue,
      nextSourceIds,
      hasSourceIds,
    )
  }

  return (
    <InPlaceEditProvider>
      <div
        className={
          fullPage
            ? 'flex h-full min-h-0 min-w-0 flex-1 flex-col gap-3 overflow-hidden'
            : 'space-y-4'
        }
        data-testid="subject-draft-workspace"
      >
      {error && (
        <FeedbackBanner
          tone="error"
          message={error}
          onDismiss={onDismissError}
          action={
            onOpenSearchSettings &&
            errorCode &&
            new Set([
              'MODEL_NOT_SPECIFIED',
              'PROVIDER_NOT_FOUND',
              'PROVIDER_DISABLED',
              'MISSING_API_KEY',
              'INVALID_API_KEY',
            ]).has(errorCode) ? (
              <button
                type="button"
                onClick={() => onOpenSearchSettings('providers')}
                className="inline-flex items-center gap-1 rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft"
              >
                <Settings className="h-3.5 w-3.5" />
                Open Settings
              </button>
            ) : errorCode === 'GROUNDING_REQUIRED' && showErrorBannerSettings ? (
              <button
                type="button"
                onClick={() => onOpenSearchSettings?.('search')}
                className="inline-flex items-center gap-1 rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft"
              >
                <Settings className="h-3.5 w-3.5" />
                Open Search Settings
              </button>
            ) : undefined
          }
        />
      )}
      {statusNote && (
        <FeedbackBanner
          tone="info"
          message={statusNote}
          onDismiss={onDismissStatus}
        />
      )}

      {!fullPage && (
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line bg-surface-subtle/60 px-3 py-2 text-xs text-ink-muted">
        <span className="inline-flex items-center gap-1.5">
          <MessageSquare className="h-3.5 w-3.5 text-primary" />
          {isEdit ? (
            <>
              Subject Edit <span className="font-mono">{draft.edit_id || draft.draft_id}</span> for{' '}
              <span className="font-mono">{String(draft.subject_id || subject.id || '')}</span> •
              revision {draft.revision} • {draft.status}
            </>
          ) : (
            <>
              Subject Draft <span className="font-mono">{draft.draft_id}</span> • revision{' '}
              {draft.revision} • {draft.status}
            </>
          )}
        </span>
        <div className="flex items-center gap-2">
          {isEdit ? (
            <span
              className={
                draft.has_changes
                  ? 'rounded bg-warning-soft px-1.5 py-0.5 text-[10px] font-semibold text-warning-text-darkest'
                  : 'rounded bg-surface-muted px-1.5 py-0.5 text-[10px] font-semibold text-ink-muted'
              }
            >
              {draft.has_changes ? 'Staged changes' : 'No staged changes'}
            </span>
          ) : (
            <span
              className={
                creationReady
                  ? 'rounded bg-success-soft px-1.5 py-0.5 text-[10px] font-semibold text-success-text-strong'
                  : 'rounded bg-warning-soft px-1.5 py-0.5 text-[10px] font-semibold text-warning-text-darker'
              }
            >
              {readinessLabel}
            </span>
          )}
          <button
            type="button"
            onClick={() => setShowFullForm((v) => !v)}
            aria-expanded={showFullForm}
            className="rounded-md border border-line-strong bg-surface px-2 py-1 text-[11px] font-medium text-ink-secondary hover:bg-surface-subtle"
          >
            {showFullForm ? 'Hide full draft panel' : 'Show full draft panel'}
          </button>
        </div>
      </div>
      )}

      {isEdit && draft.diff && <SubjectEditDiff diff={draft.diff} mode="draft" />}

      <div
        className={`${
          fullPage
            ? showDraft
              ? 'grid min-h-0 flex-1 gap-3 overflow-hidden lg:grid-cols-[minmax(0,1.35fr)_minmax(380px,1fr)]'
              : 'grid min-h-0 flex-1 grid-cols-1 gap-3 overflow-hidden'
            : `grid gap-4 ${
                showFullForm ? 'lg:grid-cols-[minmax(0,0.95fr)_minmax(0,1.05fr)]' : 'grid-cols-1'
              }`
        }`}
      >
        {(fullPage ? showDraft : showFullForm) && (
          <section
            aria-label="Full draft panel"
            data-testid="subject-draft-full-form"
            className={
              fullPage
                ? 'order-2 flex h-full min-h-0 min-w-0 flex-col space-y-4 overflow-y-auto rounded-xl border border-line bg-surface p-4 pr-3'
                : 'max-h-[64vh] space-y-4 overflow-y-auto rounded-xl border border-line bg-surface p-4 pr-3'
            }
          >
            <div className="flex items-center justify-between gap-2">
              <div>
                <h4 className="text-sm font-semibold text-ink">Full Subject Draft</h4>
                <p className="text-xs text-ink-subtle">
                  Edit any value here. Pending proposals stay highlighted until you approve them.
                </p>
              </div>
            </div>

            <div className="grid gap-2.5 sm:grid-cols-2">
              <label className="block text-xs sm:col-span-2">
                <span className="font-medium text-ink-secondary">Subject Title</span>
                <input
                  type="text"
                  aria-label="Draft Subject Title"
                  value={String(subject.title ?? '')}
                  aria-describedby={pendingSubjectFields.title ? 'pending-subject-title' : undefined}
                  onChange={(e) => updateSubjectField({ title: e.target.value })}
                  onBlur={onFlushEdits}
                  className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                />
                <PendingNotice
                  fieldId="pending-subject-title"
                  paths={['subject.title']}
                  text={pendingSubjectFields.title ? `title: ${String(pendingSubjectFields.title)}` : ''}
                />
              </label>
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Subject ID</span>
                <input
                  type="text"
                  aria-label="Draft Subject ID"
                  value={String(subject.id ?? '')}
                  disabled={isEdit}
                  title={isEdit ? 'Subject ID cannot change while editing an existing Subject.' : undefined}
                  onChange={(e) => updateSubjectField({ id: e.target.value })}
                  onBlur={onFlushEdits}
                  className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-sm disabled:opacity-60"
                />
                <PendingNotice
                  paths={['subject.id']}
                  text={pendingSubjectFields.id ? `id: ${String(pendingSubjectFields.id)}` : ''}
                />
              </label>
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Description</span>
                <input
                  type="text"
                  aria-label="Draft Subject Description"
                  value={String(subject.description ?? '')}
                  onChange={(e) => updateSubjectField({ description: e.target.value })}
                  onBlur={onFlushEdits}
                  className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                />
                <PendingNotice
                  paths={['subject.description']}
                  text={
                    pendingSubjectFields.description
                      ? `description: ${String(pendingSubjectFields.description)}`
                      : ''
                  }
                />
              </label>
            </div>

            <fieldset className="space-y-2.5 rounded-lg border border-line bg-surface-subtle/50 p-3">
              <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
                Subject Goal
              </legend>
              <div className="grid gap-2.5 sm:grid-cols-2">
                <label className="block text-xs sm:col-span-2">
                  <span className="font-medium text-ink-secondary">Goal purpose</span>
                  <input
                    type="text"
                    aria-label="Draft Subject Goal Purpose"
                    value={String(goal.purpose ?? '')}
                    aria-describedby={goalPreview ? 'pending-goal' : undefined}
                    onChange={(e) => updateGoal({ purpose: e.target.value })}
                    onBlur={onFlushEdits}
                    className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                  />
                  <PendingNotice paths={['subject.goal']} text={goalPreview} fieldId="pending-goal" />
                </label>
                <label className="block text-xs">
                  <span className="font-medium text-ink-secondary">Urgency</span>
                  <select
                    aria-label="Draft Subject Goal Urgency"
                    value={String(goal.urgency ?? 'medium')}
                    onChange={(e) => updateGoal({ urgency: e.target.value })}
                    onBlur={onFlushEdits}
                    className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                  >
                    <option value="low">low</option>
                    <option value="medium">medium</option>
                    <option value="high">high</option>
                  </select>
                </label>
                <label className="block text-xs">
                  <span className="font-medium text-ink-secondary">Target depth</span>
                  <select
                    aria-label="Draft Subject Goal Target Depth"
                    value={String(goal.target_depth ?? 'practical')}
                    onChange={(e) => updateGoal({ target_depth: e.target.value })}
                    onBlur={onFlushEdits}
                    className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                  >
                    <option value="practical">practical</option>
                    <option value="deep">deep</option>
                    <option value="hobby">hobby</option>
                  </select>
                </label>
                <label className="block text-xs">
                  <span className="font-medium text-ink-secondary">Target date</span>
                  <input
                    type="date"
                    aria-label="Draft Subject Goal Target Date"
                    value={String(goal.target_date ?? '')}
                    onChange={(e) =>
                      updateGoal({ target_date: e.target.value ? e.target.value : null })
                    }
                    onBlur={onFlushEdits}
                    className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                  />
                </label>
                <label className="block text-xs">
                  <span className="font-medium text-ink-secondary">Coaching profile</span>
                  <input
                    type="text"
                    aria-label="Draft Subject Coaching Profile"
                    value={String(goal.coaching_profile ?? '')}
                    onChange={(e) => updateGoal({ coaching_profile: e.target.value })}
                    onBlur={onFlushEdits}
                    className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                  />
                </label>
              </div>
            </fieldset>

            <fieldset className="space-y-2.5 rounded-lg border border-line bg-surface-subtle/50 p-3">
              <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
                Study Cadence
              </legend>
              <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                <label className="block text-xs">
                  <span className="font-medium text-ink-secondary">Frequency</span>
                  <input
                    type="text"
                    aria-label="Draft Study Cadence Frequency"
                    value={String(cadence.frequency ?? DEFAULT_STUDY_CADENCE.frequency)}
                    onChange={(e) => updateCadence({ frequency: e.target.value })}
                    onBlur={onFlushEdits}
                    className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                  />
                </label>
                <label className="block text-xs">
                  <span className="font-medium text-ink-secondary">Session minutes</span>
                  <input
                    type="number"
                    min={5}
                    max={240}
                    aria-label="Draft Session Minutes"
                    value={Number(
                      cadence.target_session_minutes ?? DEFAULT_STUDY_CADENCE.target_session_minutes,
                    )}
                    onChange={(e) =>
                      updateCadence({
                        target_session_minutes:
                          Number(e.target.value) || DEFAULT_STUDY_CADENCE.target_session_minutes,
                      })
                    }
                    onBlur={onFlushEdits}
                    className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                  />
                </label>
                <label className="block text-xs">
                  <span className="font-medium text-ink-secondary">Sessions per week</span>
                  <input
                    type="number"
                    min={1}
                    max={28}
                    aria-label="Draft Sessions Per Week"
                    value={Number(
                      cadence.sessions_per_week ?? DEFAULT_STUDY_CADENCE.sessions_per_week,
                    )}
                    onChange={(e) =>
                      updateCadence({
                        sessions_per_week:
                          Number(e.target.value) || DEFAULT_STUDY_CADENCE.sessions_per_week,
                      })
                    }
                    onBlur={onFlushEdits}
                    className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                  />
                </label>
                <label className="block text-xs">
                  <span className="font-medium text-ink-secondary">Nudge after (days)</span>
                  <input
                    type="number"
                    min={1}
                    max={90}
                    aria-label="Draft Nudge After (days)"
                    value={Number(
                      cadence.days_between_nudges ?? DEFAULT_STUDY_CADENCE.days_between_nudges,
                    )}
                    onChange={(e) =>
                      updateCadence({
                        days_between_nudges:
                          Number(e.target.value) || DEFAULT_STUDY_CADENCE.days_between_nudges,
                      })
                    }
                    onBlur={onFlushEdits}
                    className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                  />
                </label>
              </div>
              <PendingNotice paths={['subject.cadence']} text={cadencePreview} />
            </fieldset>

            <fieldset className="space-y-2.5 rounded-lg border border-line bg-surface-subtle/50 p-3">
              <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
                Mastery Milestones
              </legend>
              {milestones.map((m, idx) => (
                <div key={`${m.id ?? 'ms'}-${idx}`} className="space-y-2 rounded-lg border border-line bg-surface p-2.5">
                  <div className="grid gap-2 sm:grid-cols-[1fr_1fr_auto]">
                    <label className="block text-xs">
                      <span className="font-medium text-ink-muted">Label</span>
                      <input
                        type="text"
                        aria-label={`Milestone label ${idx + 1}`}
                        value={String(m.label ?? '')}
                        onChange={(e) => updateMilestone(idx, { label: e.target.value })}
                        onBlur={onFlushEdits}
                        className="mt-1 w-full rounded border border-line-strong px-2 py-1 text-xs"
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="font-medium text-ink-muted">Description</span>
                      <input
                        type="text"
                        aria-label={`Milestone description ${idx + 1}`}
                        value={String(m.description ?? '')}
                        onChange={(e) => updateMilestone(idx, { description: e.target.value })}
                        onBlur={onFlushEdits}
                        className="mt-1 w-full rounded border border-line-strong px-2 py-1 text-xs"
                      />
                    </label>
                    <button
                      type="button"
                      aria-label={`Remove milestone ${idx + 1}`}
                      onClick={() => removeMilestone(idx)}
                      className="self-end rounded p-1.5 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              ))}
              <PendingNotice paths={['subject.milestones']} text={milestonesPreview} />
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    const next = cloneDoc(localDoc)
                    const currentSubject = (next.subject ?? {}) as AnyRecord
                    const current = Array.isArray(currentSubject.milestones)
                      ? (currentSubject.milestones as AnyRecord[])
                      : []
                    next.subject = {
                      ...currentSubject,
                      milestones: [
                        ...current,
                        {
                          id: `milestone-${current.length + 1}`,
                          label: '',
                          description: '',
                          default_level: 2.0,
                        },
                      ],
                    } as any
                    onUpdateDraft(next)
                  }}
                  className="inline-flex items-center gap-1 rounded-md border border-dashed border-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-ink-secondary"
                >
                  <Plus className="h-3.5 w-3.5" />
                  Add Milestone
                </button>
              </div>
            </fieldset>

            <fieldset className="space-y-2.5 rounded-lg border border-line bg-surface-subtle/50 p-3">
              <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
                Topics &amp; Subtopics
              </legend>
              <PendingNotice
                paths={[
                  ...(pendingTopic ? ['topics'] : []),
                  ...(pendingSubtopic ? ['subtopics'] : []),
                ]}
                text={
                  pendingTopic
                    ? formatProposalPreview('topic', proposalValue(pendingTopic))
                    : pendingSubtopic
                      ? formatProposalPreview('subtopic', proposalValue(pendingSubtopic))
                      : ''
                }
              />
              <TopicEditor topics={topics} onChange={updateTopics} />
            </fieldset>

            <fieldset className="space-y-2 rounded-lg border border-line bg-surface-subtle/50 p-3">
              <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
                Sources ({sources.length})
              </legend>
              <SearchErrorBanner
                errors={draft.search_errors ?? []}
                onOpenSearchSettings={
                  onOpenSearchSettings && allowSearchSettings
                    ? () => onOpenSearchSettings('search')
                    : undefined
                }
              />
              {sources.length === 0 ? (
                <p className="text-xs text-ink-subtle">No sources attached yet.</p>
              ) : (
                <ul className="space-y-1.5">
                  {sources.map((src, idx) => (
                    <li key={`${src.id}-${idx}`} className="space-y-1.5 rounded border border-line bg-surface p-2 text-xs">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                            src.read
                              ? 'bg-success-soft text-success-text-strong'
                              : 'bg-surface-muted text-ink-muted'
                          }`}
                        >
                          {src.read ? 'Read' : 'Offered link'}
                        </span>
                        <input
                          type="text"
                          aria-label={`Source ID ${idx + 1}`}
                          value={src.id ?? ''}
                          onChange={(e) =>
                            updateSources(
                              sources.map((s, i) => (i === idx ? { ...s, id: e.target.value } : s)),
                            )
                          }
                          onBlur={onFlushEdits}
                          className="w-36 rounded border border-line-strong px-2 py-1 font-mono text-[11px]"
                        />
                        <input
                          type="text"
                          aria-label={`Source title ${idx + 1}`}
                          value={src.title ?? ''}
                          onChange={(e) =>
                            updateSources(
                              sources.map((s, i) =>
                                i === idx ? { ...s, title: e.target.value } : s,
                              ),
                            )
                          }
                          onBlur={onFlushEdits}
                          className="min-w-0 flex-1 rounded border border-line-strong px-2 py-1 text-xs"
                        />
                        <button
                          type="button"
                          aria-label={`Remove source ${src.id}`}
                          onClick={() => updateSources(sources.filter((_, i) => i !== idx))}
                          className="rounded p-1 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
                        >
                          <Trash2 className="h-3 w-3" />
                        </button>
                      </div>
                      <input
                        type="text"
                        aria-label={`Source URL ${idx + 1}`}
                        value={src.url ?? ''}
                        onChange={(e) =>
                          updateSources(
                            sources.map((s, i) => (i === idx ? { ...s, url: e.target.value } : s)),
                          )
                        }
                        onBlur={onFlushEdits}
                        className="w-full rounded border border-line-strong px-2 py-1 font-mono text-[11px]"
                      />
                    </li>
                  ))}
                </ul>
              )}
              <PendingNotice paths={['sources']} text={pendingSources ? formatProposalPreview('sources', proposalValue(pendingSources)) : ''} />
            </fieldset>

            {(draft.read_sources ?? []).length > 0 && (
              <section
                data-testid="subject-draft-read-sources"
                className="space-y-2 rounded-lg border border-success-line bg-success-soft/30 p-3"
              >
                <h5 className="text-xs font-semibold text-ink-soft">
                  Read Source Material ({(draft.read_sources ?? []).length})
                </h5>
                <ul className="space-y-1.5">
                  {(draft.read_sources ?? []).map((readSource: ReadSourcePayload, idx: number) => {
                    const href = safeHttpUrl(readSource.url)
                    return (
                      <li key={`${readSource.source_id ?? readSource.id ?? idx}`} className="rounded border border-line bg-surface px-2 py-1.5 text-xs">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="rounded bg-success-soft px-1.5 py-0.5 text-[10px] font-semibold text-success-text-strong">
                            Read
                          </span>
                          <span className="font-medium text-ink-secondary">
                            {readSource.title || readSource.source_id || readSource.id}
                          </span>
                        </div>
                        {href && (
                          <a
                            href={href}
                            target="_blank"
                            rel="noreferrer"
                            className="block truncate font-mono text-[11px] text-primary hover:underline"
                          >
                            {href}
                          </a>
                        )}
                        <p className="mt-0.5 whitespace-pre-wrap text-[11px] text-ink-muted">
                          {String(readSource.excerpt ?? '').slice(0, 320)}
                        </p>
                      </li>
                    )
                  })}
                </ul>
              </section>
            )}

            {acceptedNeedingReview.length > 0 && (
              <div
                role="status"
                data-testid="subject-draft-rereview"
                className="space-y-1 rounded-lg border border-warning-line-strong bg-warning-soft px-3 py-2 text-xs text-warning-text-darkest"
              >
                <p className="font-semibold">Accepted choices marked for re-review</p>
                <ul className="list-disc space-y-0.5 pl-4">
                  {acceptedNeedingReview.map((p) => (
                    <li key={p.id}>
                      {sectionTitle(p.section)}: {p.review_reason || 'Goal/scope changed.'}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {hasGroundingBlock && (
              <div
                role="alert"
                data-testid="subject-draft-grounding-blocked"
                className="space-y-2 rounded-lg border border-warning-line-strong bg-warning-soft px-3.5 py-2.5 text-xs text-warning-text-darkest"
              >
                <div className="flex items-start gap-2">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning-text" />
                  <div className="space-y-1">
                    <p className="font-semibold">Create Subject blocked: source grounding required</p>
                    {structuredUnmet ? (
                      <div className="space-y-2 text-warning-text-deep">
                        <ul
                          data-testid="subject-draft-unmet-requirements"
                          className="space-y-1.5"
                        >
                          {structuredUnmet.map((req: SubjectUnmetRequirement, idx: number) => {
                            const label =
                              req.requirement === 'keyed_search'
                                ? 'Fresh keyed search required'
                                : req.requirement === 'read_source'
                                  ? 'Relevant Read Source required'
                                  : req.requirement === 'active_citation'
                                    ? 'Active citation review required'
                                    : req.code
                            return (
                              <li
                                key={`${req.code}-${req.source_id ?? req.field ?? idx}`}
                                data-requirement={req.requirement}
                                className="rounded-md border border-warning-line bg-surface/70 px-2 py-1.5"
                              >
                                <span className="font-semibold">{label}.</span>{' '}
                                {req.message ||
                                  (req.requirement === 'keyed_search'
                                    ? 'Rerun research with keyed web search for the current Subject scope.'
                                    : req.requirement === 'read_source'
                                      ? 'Successfully read relevant source material for the current scope.'
                                      : 'Correct the active citation by reading it or changing the content it supports.')}
                                {req.requirement === 'keyed_search' &&
                                  !(req.reasons ?? []).includes('stale_scope') && (
                                    <span>
                                      {' '}
                                      Your draft is preserved; rerun research after fixing keyed
                                      search availability.
                                    </span>
                                  )}
                                {req.requirement === 'active_citation' && (
                                  <div
                                    data-testid="subject-draft-active-citation-blocker"
                                    className="mt-1 space-y-1 text-[11px]"
                                  >
                                    <span className="font-mono">{req.source_id}</span>
                                    {(() => {
                                      const source = sources.find(
                                        (src) => src.id === req.source_id,
                                      )
                                      const href = safeHttpUrl(source?.url)
                                      return href ? (
                                        <a
                                          href={href}
                                          target="_blank"
                                          rel="noreferrer"
                                          className="block break-all font-mono text-primary [overflow-wrap:anywhere] hover:underline"
                                        >
                                          {href}
                                        </a>
                                      ) : null
                                    })()}
                                    {(req.read_replacements ?? []).length > 0 && (
                                      <p>
                                        Read replacements available for explicit review:{' '}
                                        {(req.read_replacements ?? [])
                                          .map(
                                            (item) =>
                                              `${item.title || item.source_id} (${item.source_id})`,
                                          )
                                          .join(', ')}
                                        . Retry research to read this source, or edit the draft
                                        citation or content explicitly.
                                      </p>
                                    )}
                                  </div>
                                )}
                              </li>
                            )
                          })}
                        </ul>
                        {unmetRead && !unmetKeyed && !unmetActive.length && (
                          <p>
                            Your draft is preserved. Read relevant source material for the current
                            scope and rerun research; approved local material can satisfy this
                            requirement but not keyed search.
                          </p>
                        )}
                      </div>
                    ) : (
                      <p className="text-warning-text-deep">
                        AI creation requires a working keyed search provider and successfully read
                        relevant source material. Approved local material can ground research and
                        factual edits, but live search must succeed for the latest scope before
                        creating the Subject. Your draft is preserved; fix search settings and retry
                        research before creating the Subject.
                      </p>
                    )}
                    <div className="flex flex-wrap gap-2 pt-1">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void onRetryResearch()}
                        className="inline-flex items-center gap-1 rounded-md bg-primary-solid px-2.5 py-1 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
                      >
                        <RefreshCw className="h-3.5 w-3.5" />
                        Retry research
                      </button>
                      {showPanelSettings && (
                        <button
                          type="button"
                          onClick={() => onOpenSearchSettings?.('search')}
                          className="inline-flex items-center gap-1 rounded-md border border-warning-line-emphasis bg-surface px-2.5 py-1 text-xs font-medium text-warning-text-darker hover:bg-warning-soft-hover"
                        >
                          <Settings className="h-3.5 w-3.5" />
                          Open Search Settings
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            )}

            <div className="sticky bottom-0 flex flex-wrap items-center justify-between gap-2 border-t border-line bg-surface/95 pt-3 backdrop-blur">
              <button
                type="button"
                disabled={busy}
                onClick={() => void onRetryResearch()}
                className="inline-flex items-center gap-1 rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-subtle disabled:opacity-50"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                Refresh research
              </button>
              {!fullPage && (
              <div className="flex items-center gap-2">
                {isEdit ? (
                  <>
                    {!draft.has_changes && (
                      <span className="text-[11px] text-ink-subtle">No staged changes</span>
                    )}
                    <button
                      type="button"
                      disabled={busy || !draft.has_changes || draft.status !== 'editing'}
                      onClick={() => void onApplyChanges?.()}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-4 py-2 text-sm font-medium text-on-accent shadow-xs hover:bg-primary-solid-hover disabled:opacity-50"
                    >
                      <CheckCircle2 className="h-4 w-4" />
                      Apply changes
                    </button>
                  </>
                ) : (
                  <>
                    {!creationReady && (
                      <span className="text-[11px] text-warning-text-darker">
                        {unmetActive.length > 0
                          ? 'Resolve active citations before creation'
                          : unmetRead && !unmetKeyed
                            ? 'Read relevant source material before creation'
                            : 'Keyed search grounding required before creation'}
                      </span>
                    )}
                    <button
                      type="button"
                      disabled={busy || !creationReady || draft.status !== 'draft'}
                      onClick={() => void onCreateSubject()}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-4 py-2 text-sm font-medium text-on-accent shadow-xs hover:bg-primary-solid-hover disabled:opacity-50"
                    >
                      <CheckCircle2 className="h-4 w-4" />
                      Create Subject
                    </button>
                  </>
                )}
              </div>
              )}
            </div>
          </section>
        )}

        <BuilderChat
          messages={messages}
          proposals={draft.proposals ?? []}
          renderProposal={(proposal) => (
            <ProposalCard
              key={proposal.id}
              proposal={proposal}
              draft={draft}
              busy={busy}
              readOnly={isEdit && draft.status !== 'editing' && draft.status !== 'draft'}
              editedValue={proposalValue(proposal)}
              fieldErrors={fieldErrorsForProposal(proposal)}
              replacementChoices={replacementChoices[proposal.id] ?? {}}
              onChooseReplacement={(sourceId, replacementId) => {
                setReplacementChoices((prev) => ({
                  ...prev,
                  [proposal.id]: {
                    ...(prev[proposal.id] ?? {}),
                    [sourceId]: replacementId,
                  },
                }))
              }}
              onEditValue={(next) => {
                setProposalEdits((prev) => ({ ...prev, [proposal.id]: next }))
                onEditProposalValue(proposal.id, next)
              }}
              onSaveValue={
                onSaveProposalValue
                  ? async (next) => {
                      await onSaveProposalValue(proposal.id, next)
                      setProposalEdits((prev) => ({ ...prev, [proposal.id]: next }))
                    }
                  : undefined
              }
              onAccept={() => handleAcceptProposal(proposal)}
              onDecline={() => {
                setReplacementChoices((prev) => {
                  const next = { ...prev }
                  delete next[proposal.id]
                  return next
                })
                void onDeclineProposal(proposal)
              }}
              onRegenerate={() => void onRegenerateProposal()}
            />
          )}
          pendingUserMessage={pendingUserMessage}
          streamingText={streamingText}
          busy={busy}
          stages={stages}
          currentStage={currentStage}
          startedAt={startedAt}
          thinking={thinking}
          toolCalls={toolCalls}
          message={message}
          onMessageChange={setMessage}
          onSubmit={() => void submitMessage()}
          title="Subject Builder"
          subtitle="One decision at a time — ask freely or approve a proposed section."
          emptyState={
            <p className="text-xs text-ink-subtle">
              Describe what you want to learn to start shaping the Subject Draft.
            </p>
          }
          hero={
            fullPage ? (
              <div className="flex flex-col items-center px-2 pb-6 pt-3 text-center">
                <h2 className="text-2xl font-semibold tracking-tight text-ink">
                  What do you want to learn?
                </h2>
                <p className="mt-2 max-w-[56ch] text-sm leading-relaxed text-ink-subtle">
                  Describe a Subject and the Builder will shape it with you — one decision at a
                  time, grounded in sources you can review before anything goes live.
                </p>
              </div>
            ) : undefined
          }
          compactChrome={compactChrome}
          paneTestId={fullPage ? 'subject-builder-chat-pane' : 'subject-draft-chat-pane'}
          transcriptTestId="subject-draft-conversation"
          composerTestId="subject-draft-composer"
          className={fullPage ? 'order-1 h-full' : 'max-h-[64vh] min-h-[360px]'}
        />
      </div>
      </div>
    </InPlaceEditProvider>
  )
}

interface SubjectEditDraftFormProps {
  draft: SubjectDraftState
  localDoc: SubjectDraftDocument
  proposalValues?: Record<string, unknown>
  readOnly?: boolean
  mutationsDisabled?: boolean
  fieldErrors?: SubjectValidationError[]
  busy?: boolean
  onUpdateDraft: (next: SubjectDraftDocument) => void
  onFlushEdits: () => void
  onRetryResearch: () => Promise<void>
  onOpenSearchSettings?: (tab?: 'providers' | 'search') => void
}

export function SubjectEditDraftForm({
  draft,
  localDoc,
  proposalValues = {},
  readOnly = false,
  mutationsDisabled = false,
  fieldErrors = [],
  busy = false,
  onUpdateDraft,
  onFlushEdits,
  onRetryResearch,
  onOpenSearchSettings,
}: SubjectEditDraftFormProps) {
  const subject = (localDoc.subject ?? {}) as AnyRecord
  const goal = (subject.goal ?? {}) as AnyRecord
  const cadence = (subject.cadence ?? {}) as AnyRecord
  const milestones = Array.isArray(subject.milestones) ? (subject.milestones as AnyRecord[]) : []
  const topics = localDoc.topics ?? []
  const sources = localDoc.sources ?? []
  const activeProposals = (draft.proposals ?? []).filter(
    (p) => p.status === 'pending' || p.status === 'stale',
  )
  const acceptedNeedingReview = (draft.proposals ?? []).filter(
    (p) => p.status === 'accepted' && p.needs_review,
  )
  const locked = readOnly || mutationsDisabled
  const formErrors = fieldErrors.filter((error) => !String(error.field || '').startsWith('proposal'))
  const unmatchedErrors = formErrors.filter((error) => !validationSectionForField(error.field))
  const sectionErrors = (section: string) =>
    formErrors.filter((error) => validationSectionForField(error.field) === section)
  const flushOnBlur = () => {
    if (!locked) onFlushEdits()
  }

  const valueFor = (proposal?: SubjectDraftProposal): unknown => {
    if (!proposal) return undefined
    if (proposal.id in proposalValues) return proposalValues[proposal.id]
    if (proposal.user_value !== null && proposal.user_value !== undefined) return proposal.user_value
    return proposal.value
  }

  const pendingSubject = activeProposals.find((p) => p.section === 'subject')
  const pendingGoal = activeProposals.find((p) => p.section === 'goal')
  const pendingCadence = activeProposals.find((p) => p.section === 'cadence')
  const pendingMilestones = activeProposals.find((p) => p.section === 'milestones')
  const pendingTopic = activeProposals.find((p) => p.section === 'topic')
  const pendingSubtopic = activeProposals.find((p) => p.section === 'subtopic')
  const pendingSources = activeProposals.find((p) => p.section === 'sources')
  const pendingOutcomeProposals = activeProposals.filter(
    (p) =>
      ['outcomes', 'outcome', 'intended_outcomes', 'subtopic_outcomes'].includes(
        p.section.toLowerCase(),
      ) ||
      (p.section === 'subtopic' &&
        p.value &&
        typeof p.value === 'object' &&
        !Array.isArray(p.value) &&
        'outcomes' in (p.value as AnyRecord)),
  )
  const pendingSubjectFields = (valueFor(pendingSubject) ?? {}) as AnyRecord
  const pendingOutcomePreview = pendingOutcomeProposals
    .map((p) => {
      const value = valueFor(p)
      if (p.section === 'subtopic' && value && typeof value === 'object') {
        const record = value as AnyRecord
        return formatProposalPreview('outcomes', record.outcomes) || String(record.title ?? '')
      }
      return formatProposalPreview(p.section, value)
    })
    .filter(Boolean)
    .join(' • ')

  const updateSubjectField = (patch: AnyRecord) => {
    if (locked) return
    const next = cloneDoc(localDoc)
    next.subject = { ...(next.subject as AnyRecord), ...patch } as any
    onUpdateDraft(next)
  }

  const updateGoal = (patch: AnyRecord) => {
    if (locked) return
    const next = cloneDoc(localDoc)
    const currentSubject = (next.subject ?? {}) as AnyRecord
    const currentGoal = (currentSubject.goal ?? {}) as AnyRecord
    next.subject = { ...currentSubject, goal: { ...currentGoal, ...patch } } as any
    onUpdateDraft(next)
  }

  const updateCadence = (patch: AnyRecord) => {
    if (locked) return
    const next = cloneDoc(localDoc)
    const currentSubject = (next.subject ?? {}) as AnyRecord
    const currentCadence = {
      ...defaultStudyCadence(),
      ...((currentSubject.cadence ?? {}) as AnyRecord),
      ...patch,
    }
    next.subject = {
      ...currentSubject,
      cadence: normalizeStudyCadence(currentCadence as any),
    } as any
    onUpdateDraft(next)
  }

  const updateMilestone = (idx: number, patch: AnyRecord) => {
    if (locked) return
    const next = cloneDoc(localDoc)
    const currentSubject = (next.subject ?? {}) as AnyRecord
    const current = Array.isArray(currentSubject.milestones)
      ? (currentSubject.milestones as AnyRecord[])
      : []
    next.subject = {
      ...currentSubject,
      milestones: current.map((m, i) => (i === idx ? { ...m, ...patch } : m)),
    } as any
    onUpdateDraft(next)
  }

  const moveMilestone = (idx: number, direction: -1 | 1) => {
    if (locked) return
    const target = idx + direction
    if (target < 0 || target >= milestones.length) return
    const next = cloneDoc(localDoc)
    const currentSubject = (next.subject ?? {}) as AnyRecord
    const current = Array.isArray(currentSubject.milestones)
      ? (currentSubject.milestones as AnyRecord[])
      : []
    if (target < 0 || target >= current.length) return
    const reordered = [...current]
    const [item] = reordered.splice(idx, 1)
    reordered.splice(target, 0, item)
    next.subject = { ...currentSubject, milestones: reordered } as any
    onUpdateDraft(next)
  }

  const removeMilestone = (idx: number) => {
    if (locked) return
    const next = cloneDoc(localDoc)
    const currentSubject = (next.subject ?? {}) as AnyRecord
    const current = Array.isArray(currentSubject.milestones)
      ? (currentSubject.milestones as AnyRecord[])
      : []
    next.subject = {
      ...currentSubject,
      milestones: current.filter((_, i) => i !== idx),
    } as any
    onUpdateDraft(next)
  }

  const addMilestone = () => {
    if (locked) return
    const next = cloneDoc(localDoc)
    const currentSubject = (next.subject ?? {}) as AnyRecord
    const current = Array.isArray(currentSubject.milestones)
      ? (currentSubject.milestones as AnyRecord[])
      : []
    const used = new Set(current.map((m) => String(m.id ?? '')))
    let counter = current.length + 1
    while (used.has(`milestone-${counter}`)) counter += 1
    next.subject = {
      ...currentSubject,
      milestones: [
        ...current,
        {
          id: `milestone-${counter}`,
          label: '',
          description: '',
          default_level: 2.0,
        },
      ],
    } as any
    onUpdateDraft(next)
  }

  const updateSubtopicOutcomes = (
    topicIdx: number,
    subIdx: number,
    outcomeRecord: Record<string, string>,
  ) => {
    if (locked) return
    const next = cloneDoc(localDoc)
    next.topics = next.topics.map((topic, tIdx) =>
      tIdx === topicIdx
        ? {
            ...topic,
            subtopics: (topic.subtopics ?? []).map((sub, sIdx) =>
              sIdx === subIdx ? { ...sub, outcomes: outcomeRecord } : sub,
            ),
          }
        : topic,
    )
    onUpdateDraft(next)
  }

  const updateTopics = (nextTopics: OnboardingTopicDraft[]) => {
    if (locked) return
    const next = cloneDoc(localDoc)
    next.topics = nextTopics
    onUpdateDraft(next)
  }

  const updateSources = (nextSources: CandidateSource[]) => {
    if (locked) return
    const next = cloneDoc(localDoc)
    next.sources = nextSources
    onUpdateDraft(next)
  }

  const updateSource = (idx: number, patch: Partial<CandidateSource>) => {
    updateSources(sources.map((source, i) => (i === idx ? { ...source, ...patch } : source)))
  }

  const addSource = () => {
    if (locked) return
    const used = new Set(sources.map((source) => String(source.id ?? '')))
    let counter = sources.length + 1
    while (used.has(`SRC-${counter}`)) counter += 1
    updateSources([
      ...sources,
      {
        id: `SRC-${counter}`,
        title: '',
        url: '',
        read: false,
      },
    ])
  }

  const inputClass =
    'mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm text-ink focus:border-primary-focus focus:outline-none disabled:bg-surface-subtle disabled:text-ink-muted'
  const proseClass = `${inputClass} resize-none leading-relaxed`
  const sectionClass =
    'min-w-0 space-y-3 border-t border-line-subtle pt-5 first:border-t-0 first:pt-0'
  const legendClass = 'px-0 text-xs font-semibold uppercase tracking-wide text-ink-subtle'

  return (
    <div data-testid="subject-edit-draft-form" className="min-w-0 space-y-6">
      {mutationsDisabled && !readOnly && (
        <div
          role="status"
          data-testid="subject-edit-pending-lock"
          className="space-y-1 rounded-lg border border-warning-line-strong bg-warning-soft px-3 py-2.5 text-xs leading-relaxed text-warning-text-darkest"
        >
          <p className="font-semibold">Draft editing is paused while a proposal is pending.</p>
          <p>
            Resolve the pending proposal in Chat first: edit its value, accept or decline it, or
            keep discussing it. Field edits, add/remove controls, and research refresh resume
            afterward.
          </p>
        </div>
      )}
      {unmatchedErrors.length > 0 && (
        <InlineFieldErrors
          errors={unmatchedErrors}
          testId="draft-error-general"
          marker="draft"
        />
      )}
      {acceptedNeedingReview.length > 0 && (
        <div
          role="status"
          data-testid="subject-edit-rereview"
          className="space-y-1 rounded-lg border border-warning-line-strong bg-warning-soft px-3 py-2.5 text-xs text-warning-text-darkest"
        >
          <p className="font-semibold">Accepted choices marked for re-review</p>
          <ul className="list-disc space-y-0.5 pl-4">
            {acceptedNeedingReview.map((p) => (
              <li key={p.id} className="break-words [overflow-wrap:anywhere]">
                {sectionTitle(p.section)}: {p.review_reason || 'Goal/scope changed.'}
              </li>
            ))}
          </ul>
        </div>
      )}

      <fieldset className={sectionClass}>
        <legend className={legendClass}>Subject Metadata</legend>
        <div className="grid gap-2.5 sm:grid-cols-2">
          <label className="block min-w-0 text-xs sm:col-span-2">
            <span className="font-medium text-ink-secondary">Subject Title</span>
            <GrowingTextarea
              rows={1}
              maxHeightPx={140}
              aria-label="Draft Subject Title"
              value={String(subject.title ?? '')}
              disabled={locked}
              aria-describedby={pendingSubjectFields.title ? 'pending-subject-title' : undefined}
              onChange={(e) => updateSubjectField({ title: e.target.value })}
              onBlur={flushOnBlur}
              className={proseClass}
            />
            <PendingNotice
              fieldId="pending-subject-title"
              paths={['subject.title']}
              text={pendingSubjectFields.title ? `title: ${String(pendingSubjectFields.title)}` : ''}
            />
            <InlineFieldErrors errors={sectionErrors('title')} testId="draft-error-title" />
          </label>
          <label className="block min-w-0 text-xs">
            <span className="font-medium text-ink-secondary">Subject ID</span>
            <input
              type="text"
              aria-label="Draft Subject ID"
              value={String(subject.id ?? draft.subject_id ?? '')}
              disabled
              readOnly
              title="Subject ID cannot change while editing an existing Subject."
              className={`${inputClass} font-mono disabled:opacity-70`}
            />
            <PendingNotice
              paths={['subject.id']}
              text={pendingSubjectFields.id ? `id: ${String(pendingSubjectFields.id)}` : ''}
            />
          </label>
          <label className="block min-w-0 text-xs sm:col-span-2">
            <span className="font-medium text-ink-secondary">Description</span>
            <GrowingTextarea
              rows={3}
              maxHeightPx={240}
              aria-label="Draft Subject Description"
              value={String(subject.description ?? '')}
              disabled={locked}
              onChange={(e) => updateSubjectField({ description: e.target.value })}
              onBlur={flushOnBlur}
              className={proseClass}
            />
            <PendingNotice
              paths={['subject.description']}
              text={
                pendingSubjectFields.description
                  ? `description: ${String(pendingSubjectFields.description)}`
                  : ''
              }
            />
            <InlineFieldErrors errors={sectionErrors('description')} testId="draft-error-description" />
          </label>
        </div>
      </fieldset>

      <fieldset className={sectionClass}>
        <legend className={legendClass}>Subject Goal</legend>
        <div className="space-y-2.5">
          <label className="block min-w-0 text-xs">
            <span className="font-medium text-ink-secondary">Goal purpose</span>
            <GrowingTextarea
              rows={3}
              maxHeightPx={240}
              aria-label="Draft Subject Goal Purpose"
              value={String(goal.purpose ?? '')}
              disabled={locked}
              aria-describedby={pendingGoal ? 'pending-goal' : undefined}
              onChange={(e) => updateGoal({ purpose: e.target.value })}
              onBlur={flushOnBlur}
              className={proseClass}
            />
          </label>
          <div className="grid gap-2.5 sm:grid-cols-2">
            <label className="block min-w-0 text-xs">
              <span className="font-medium text-ink-secondary">Urgency</span>
              <select
                aria-label="Draft Subject Goal Urgency"
                value={String(goal.urgency ?? 'medium')}
                disabled={locked}
                onChange={(e) => updateGoal({ urgency: e.target.value })}
                onBlur={flushOnBlur}
                className={inputClass}
              >
                <option value="low">low</option>
                <option value="medium">medium</option>
                <option value="high">high</option>
              </select>
            </label>
            <label className="block min-w-0 text-xs">
              <span className="font-medium text-ink-secondary">Target depth</span>
              <select
                aria-label="Draft Subject Goal Target Depth"
                value={String(goal.target_depth ?? 'practical')}
                disabled={locked}
                onChange={(e) => updateGoal({ target_depth: e.target.value })}
                onBlur={flushOnBlur}
                className={inputClass}
              >
                <option value="practical">practical</option>
                <option value="deep">deep</option>
                <option value="hobby">hobby</option>
              </select>
            </label>
          </div>
          <div className="grid gap-2.5 sm:grid-cols-2">
            <label className="block min-w-0 text-xs">
              <span className="font-medium text-ink-secondary">Target date</span>
              <input
                type="date"
                aria-label="Draft Subject Goal Target Date"
                value={String(goal.target_date ?? '')}
                disabled={locked}
                onChange={(e) =>
                  updateGoal({ target_date: e.target.value ? e.target.value : null })
                }
                onBlur={flushOnBlur}
                className={inputClass}
              />
            </label>
            <label className="block min-w-0 text-xs">
              <span className="font-medium text-ink-secondary">Coaching profile</span>
              <GrowingTextarea
                rows={2}
                maxHeightPx={180}
                aria-label="Draft Subject Coaching Profile"
                value={String(goal.coaching_profile ?? '')}
                disabled={locked}
                onChange={(e) => updateGoal({ coaching_profile: e.target.value })}
                onBlur={flushOnBlur}
                className={proseClass}
              />
            </label>
          </div>
          <PendingNotice
            paths={['subject.goal']}
            text={pendingGoal ? formatProposalPreview('goal', valueFor(pendingGoal)) : ''}
            fieldId="pending-goal"
          />
          <InlineFieldErrors errors={sectionErrors('goal')} testId="draft-error-goal" />
        </div>
      </fieldset>

      <fieldset className={sectionClass}>
        <legend className={legendClass}>Intended Outcomes</legend>
        <PendingNotice paths={['subtopics.outcomes']} text={pendingOutcomePreview} />
        <InlineFieldErrors errors={sectionErrors('outcomes')} testId="draft-error-outcomes" />
        {topics.every((topic) => (topic.subtopics ?? []).length === 0) ? (
          <p className="text-xs leading-relaxed text-ink-subtle">
            Add a Subtopic under Topics &amp; Subtopics, then define the concrete, observable
            outcomes it should teach here.
          </p>
        ) : (
          <div className="space-y-4">
            {topics.flatMap((topic, topicIdx) =>
              (topic.subtopics ?? []).map((sub, subIdx) => {
                const outcomeProposal = pendingOutcomeProposals.find(
                  (p) =>
                    p.section === 'subtopic' &&
                    p.value &&
                    typeof p.value === 'object' &&
                    (p.value as AnyRecord).id === sub.id,
                )
                return (
                  <div
                    key={`${sub.id || 'sub'}-${topicIdx}-${subIdx}`}
                    data-testid={`edit-subtopic-outcomes-${sub.id}`}
                    className="space-y-2.5 border-t border-line-subtle pt-3 first:border-t-0 first:pt-0"
                  >
                    <div className="flex flex-wrap items-baseline gap-2">
                      <span className="text-sm font-medium text-ink">
                        {sub.title || sub.id || 'Untitled Subtopic'}
                      </span>
                      <span className="break-all font-mono text-[10px] text-ink-faint [overflow-wrap:anywhere]">
                        {sub.id}
                      </span>
                    </div>
                    {outcomeProposal && (
                      <PendingNotice
                        paths={[`subtopics.${sub.id}.outcomes`]}
                        text={formatProposalPreview('outcomes', (valueFor(outcomeProposal) as AnyRecord)?.outcomes)}
                      />
                    )}
                    <OutcomesEditor
                      outcomes={sub.outcomes}
                      onChange={(nextOutcomes) =>
                        updateSubtopicOutcomes(topicIdx, subIdx, nextOutcomes)
                      }
                      labelPrefix="Intended Outcome"
                      addLabel="Add Intended Outcome"
                      readOnly={readOnly}
                      disabled={mutationsDisabled}
                      idPrefix={`sub-${sub.id || `${topicIdx}-${subIdx}`}`}
                    />
                  </div>
                )
              }),
            )}
          </div>
        )}
      </fieldset>

      <fieldset className={sectionClass}>
        <legend className={legendClass}>Mastery Milestones</legend>
        <div className="space-y-2.5">
          {milestones.length === 0 && (
            <p className="text-xs leading-relaxed text-ink-subtle">
              No mastery milestones yet. Add measurable bars that describe progress across
              Subtopics.
            </p>
          )}
          {milestones.map((milestone, idx) => (
            <div
              key={`${milestone.id ?? 'ms'}-${idx}`}
              className="space-y-2 rounded-lg border border-line bg-surface-subtle/40 p-3"
            >
              <div className="flex items-start gap-2">
                <div className="grid min-w-0 flex-1 gap-2.5 sm:grid-cols-2">
                  <label className="block min-w-0 text-xs">
                    <span className="font-medium text-ink-muted">Label</span>
                    <GrowingTextarea
                      rows={1}
                      maxHeightPx={100}
                      aria-label={`Milestone label ${idx + 1}`}
                      value={String(milestone.label ?? '')}
                      disabled={locked}
                      onChange={(e) => updateMilestone(idx, { label: e.target.value })}
                      onBlur={flushOnBlur}
                      className={proseClass}
                    />
                  </label>
                  <label className="block min-w-0 text-xs">
                    <span className="font-medium text-ink-muted">Default level</span>
                    <input
                      type="number"
                      step="0.5"
                      aria-label={`Milestone default level ${idx + 1}`}
                      value={Number(milestone.default_level ?? 2)}
                      disabled={locked}
                      onChange={(e) =>
                        updateMilestone(idx, { default_level: Number(e.target.value) || 0 })
                      }
                      onBlur={flushOnBlur}
                      className={inputClass}
                    />
                  </label>
                  <label className="block min-w-0 text-xs sm:col-span-2">
                    <span className="font-medium text-ink-muted">Description</span>
                    <GrowingTextarea
                      rows={2}
                      maxHeightPx={180}
                      aria-label={`Milestone description ${idx + 1}`}
                      value={String(milestone.description ?? '')}
                      disabled={locked}
                      onChange={(e) => updateMilestone(idx, { description: e.target.value })}
                      onBlur={flushOnBlur}
                      className={proseClass}
                    />
                  </label>
                </div>
                {!readOnly && (
                  <div className="mt-4 flex shrink-0 items-center gap-0.5">
                    <button
                      type="button"
                      aria-label={`Move milestone ${idx + 1} up`}
                      disabled={locked || idx === 0}
                      onClick={() => moveMilestone(idx, -1)}
                      className="rounded p-1 text-ink-faint transition hover:bg-surface hover:text-ink-secondary disabled:opacity-30"
                    >
                      <ArrowUp className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      aria-label={`Move milestone ${idx + 1} down`}
                      disabled={locked || idx === milestones.length - 1}
                      onClick={() => moveMilestone(idx, 1)}
                      className="rounded p-1 text-ink-faint transition hover:bg-surface hover:text-ink-secondary disabled:opacity-30"
                    >
                      <ArrowDown className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      aria-label={`Remove milestone ${idx + 1}`}
                      disabled={locked}
                      onClick={() => removeMilestone(idx)}
                      className="rounded p-1 text-ink-faint transition hover:bg-danger-soft hover:text-danger-text"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                )}
              </div>
            </div>
          ))}
          <PendingNotice
            paths={['subject.milestones']}
            text={pendingMilestones ? formatProposalPreview('milestones', valueFor(pendingMilestones)) : ''}
          />
          <InlineFieldErrors errors={sectionErrors('milestones')} testId="draft-error-milestones" />
          {!readOnly && (
            <button
              type="button"
              disabled={locked}
              title={mutationsDisabled ? 'Resolve the pending proposal before adding a Milestone.' : undefined}
              onClick={addMilestone}
              className="inline-flex items-center gap-1 rounded-md border border-dashed border-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition hover:border-primary-line-strong hover:text-primary-strong disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Plus className="h-3.5 w-3.5" />
              Add Milestone
            </button>
          )}
        </div>
      </fieldset>

      <fieldset className={sectionClass}>
        <legend className={legendClass}>Study Cadence</legend>
        <div className="grid gap-2.5 sm:grid-cols-2">
          <label className="block min-w-0 text-xs">
            <span className="font-medium text-ink-secondary">Frequency</span>
            <input
              type="text"
              aria-label="Draft Study Cadence Frequency"
              value={String(cadence.frequency ?? DEFAULT_STUDY_CADENCE.frequency)}
              disabled={locked}
              onChange={(e) => updateCadence({ frequency: e.target.value })}
              onBlur={flushOnBlur}
              className={inputClass}
            />
          </label>
          <label className="block min-w-0 text-xs">
            <span className="font-medium text-ink-secondary">Session minutes</span>
            <input
              type="number"
              min={5}
              max={240}
              aria-label="Draft Session Minutes"
              value={Number(
                cadence.target_session_minutes ?? DEFAULT_STUDY_CADENCE.target_session_minutes,
              )}
              disabled={locked}
              onChange={(e) =>
                updateCadence({
                  target_session_minutes:
                    Number(e.target.value) || DEFAULT_STUDY_CADENCE.target_session_minutes,
                })
              }
              onBlur={flushOnBlur}
              className={inputClass}
            />
          </label>
          <label className="block min-w-0 text-xs">
            <span className="font-medium text-ink-secondary">Sessions per week</span>
            <input
              type="number"
              min={1}
              max={28}
              aria-label="Draft Sessions Per Week"
              value={Number(cadence.sessions_per_week ?? DEFAULT_STUDY_CADENCE.sessions_per_week)}
              disabled={locked}
              onChange={(e) =>
                updateCadence({
                  sessions_per_week:
                    Number(e.target.value) || DEFAULT_STUDY_CADENCE.sessions_per_week,
                })
              }
              onBlur={flushOnBlur}
              className={inputClass}
            />
          </label>
          <label className="block min-w-0 text-xs">
            <span className="font-medium text-ink-secondary">Nudge after (days)</span>
            <input
              type="number"
              min={1}
              max={90}
              aria-label="Draft Nudge After (days)"
              value={Number(
                cadence.days_between_nudges ?? DEFAULT_STUDY_CADENCE.days_between_nudges,
              )}
              disabled={locked}
              onChange={(e) =>
                updateCadence({
                  days_between_nudges:
                    Number(e.target.value) || DEFAULT_STUDY_CADENCE.days_between_nudges,
                })
              }
              onBlur={flushOnBlur}
              className={inputClass}
            />
          </label>
        </div>
        <PendingNotice
          paths={['subject.cadence']}
          text={pendingCadence ? formatProposalPreview('cadence', valueFor(pendingCadence)) : ''}
        />
        <InlineFieldErrors errors={sectionErrors('cadence')} testId="draft-error-cadence" />
      </fieldset>

      <fieldset className={sectionClass}>
        <legend className={legendClass}>Topics &amp; Subtopics</legend>
        <PendingNotice
          paths={[
            ...(pendingTopic ? ['topics'] : []),
            ...(pendingSubtopic ? ['subtopics'] : []),
          ]}
          text={
            pendingTopic
              ? formatProposalPreview('topic', valueFor(pendingTopic))
              : pendingSubtopic
                ? formatProposalPreview('subtopic', valueFor(pendingSubtopic))
                : ''
          }
        />
        <InlineFieldErrors errors={sectionErrors('topics')} testId="draft-error-topics" />
        <TopicEditor topics={topics} onChange={updateTopics} readOnly={readOnly} disabled={mutationsDisabled} />
      </fieldset>

      <fieldset className={sectionClass}>
        <legend className={legendClass}>Sources ({sources.length})</legend>
        <SearchErrorBanner
          errors={draft.search_errors ?? []}
          onOpenSearchSettings={
            onOpenSearchSettings ? () => onOpenSearchSettings('search') : undefined
          }
        />
        {sources.length === 0 ? (
          <p className="text-xs leading-relaxed text-ink-subtle">
            No sources attached yet. Add a source or ask the Builder to ground the edit with
            research.
          </p>
        ) : (
          <ul className="space-y-2.5">
            {sources.map((src, idx) => (
              <li
                key={`${src.id}-${idx}`}
                className="space-y-2.5 rounded-lg border border-line bg-surface-subtle/40 p-3 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                      src.read
                        ? 'bg-success-soft text-success-text-strong'
                        : 'bg-surface-muted text-ink-muted'
                    }`}
                  >
                    {src.read ? 'Read' : 'Offered link'}
                  </span>
                  {!readOnly && (
                    <button
                      type="button"
                      aria-label={`Remove source ${src.id}`}
                      disabled={locked}
                      onClick={() => updateSources(sources.filter((_, i) => i !== idx))}
                      className="rounded p-1 text-ink-faint transition hover:bg-danger-soft hover:text-danger-text"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
                <div className="grid gap-2.5 sm:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)]">
                  <label className="block min-w-0 text-xs">
                    <span className="font-medium text-ink-muted">Source ID</span>
                    <input
                      type="text"
                      aria-label={`Source ID ${idx + 1}`}
                      value={src.id ?? ''}
                      disabled={locked}
                      onChange={(e) => updateSource(idx, { id: e.target.value })}
                      onBlur={flushOnBlur}
                      className={`${inputClass} font-mono text-xs`}
                    />
                  </label>
                  <label className="block min-w-0 text-xs">
                    <span className="font-medium text-ink-muted">Title</span>
                    <GrowingTextarea
                      rows={1}
                      maxHeightPx={120}
                      aria-label={`Source title ${idx + 1}`}
                      value={src.title ?? ''}
                      disabled={locked}
                      onChange={(e) => updateSource(idx, { title: e.target.value })}
                      onBlur={flushOnBlur}
                      className={proseClass}
                    />
                  </label>
                </div>
                <label className="block min-w-0 text-xs">
                  <span className="font-medium text-ink-muted">URL</span>
                  <GrowingTextarea
                    rows={1}
                    maxHeightPx={100}
                    aria-label={`Source URL ${idx + 1}`}
                    value={src.url ?? ''}
                    disabled={locked}
                    onChange={(e) => updateSource(idx, { url: e.target.value })}
                    onBlur={flushOnBlur}
                    className={`${proseClass} break-all font-mono text-xs [overflow-wrap:anywhere]`}
                  />
                </label>
                {src.url && safeHttpUrl(src.url) && (
                  <a
                    href={safeHttpUrl(src.url)!}
                    target="_blank"
                    rel="noreferrer"
                    className="block break-all font-mono text-[11px] text-primary [overflow-wrap:anywhere] hover:underline"
                  >
                    {src.url}
                  </a>
                )}
              </li>
            ))}
          </ul>
        )}
        <PendingNotice
          paths={['sources']}
          text={pendingSources ? formatProposalPreview('sources', valueFor(pendingSources)) : ''}
        />
        <InlineFieldErrors errors={sectionErrors('sources')} testId="draft-error-sources" />
        {!readOnly && (
          <button
            type="button"
            disabled={locked}
            title={mutationsDisabled ? 'Resolve the pending proposal before adding a Source.' : undefined}
            onClick={addSource}
            className="inline-flex items-center gap-1 rounded-md border border-dashed border-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition hover:border-primary-line-strong hover:text-primary-strong disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5" />
            Add source
          </button>
        )}
      </fieldset>

      {(draft.read_sources ?? []).length > 0 && (
        <section
          data-testid="subject-edit-read-sources"
          className="space-y-2.5 border-t border-line-subtle pt-5"
        >
          <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-subtle">
            Read Source Material ({(draft.read_sources ?? []).length})
          </h3>
          <ul className="space-y-2">
            {(draft.read_sources ?? []).map((readSource: ReadSourcePayload, idx: number) => {
              const href = safeHttpUrl(readSource.url)
              return (
                <li
                  key={`${readSource.source_id ?? readSource.id ?? idx}`}
                  className="min-w-0 rounded-lg border border-line bg-surface-subtle/40 px-3 py-2.5 text-xs"
                >
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="rounded bg-success-soft px-1.5 py-0.5 text-[10px] font-semibold text-success-text-strong">
                      Read
                    </span>
                    <span className="min-w-0 break-words font-medium text-ink-secondary [overflow-wrap:anywhere]">
                      {readSource.title || readSource.source_id || readSource.id}
                    </span>
                  </div>
                  {href && (
                    <a
                      href={href}
                      target="_blank"
                      rel="noreferrer"
                      className="mt-1 block break-all font-mono text-[11px] text-primary [overflow-wrap:anywhere] hover:underline"
                    >
                      {href}
                    </a>
                  )}
                  {readSource.excerpt && (
                    <p className="mt-1.5 whitespace-pre-wrap break-words text-[11px] leading-relaxed text-ink-muted [overflow-wrap:anywhere]">
                      {String(readSource.excerpt)}
                    </p>
                  )}
                </li>
              )
            })}
          </ul>
        </section>
      )}

      {!readOnly && (
        <div className="flex justify-end border-t border-line-subtle pt-4">
          <button
            type="button"
            disabled={busy || locked}
            title={mutationsDisabled ? 'Resolve the pending proposal before refreshing research.' : undefined}
            onClick={() => void onRetryResearch()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink-secondary transition hover:bg-surface-subtle disabled:opacity-50"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh research
          </button>
        </div>
      )}
    </div>
  )
}
