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
  Sparkles,
  Trash2,
} from 'lucide-react'
import type {
  OnboardingSubtopicDraft,
  OnboardingTopicDraft,
  SubjectDraftDocument,
  SubjectDraftProposal,
  SubjectDraftState,
  SubjectReadReplacement,
  SubjectUnmetRequirement,
  SubjectValidationError,
  StageEvent,
  ToolCallSummary,
} from '../../api/runtimeTypes'
import { DEFAULT_STUDY_CADENCE } from './subjectCadence'
import { safeHttpUrl, splitCommaList } from '../../lib/format'
import { SearchErrorBanner } from '../../components/SearchErrorBanner'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'
import { GrowingTextarea } from '../live_study/GrowingTextarea'
import { BuilderChat } from './BuilderChat'
import {
  BuilderDraftSplit,
  DraftPaneFooter,
  DraftPaneHeader,
  useBuilderWideViewport,
} from './BuilderDraftLayout'
import { SubjectDraftSidebar } from './SubjectDraftSidebar'
import { missionTextareaValue, splitMissionTextarea } from './subjectMission'
import { SubjectEditDiff } from './SubjectEditDiff'
import {
  NEUTRAL_DRAFT_CREATE_REASON,
  NEUTRAL_DRAFT_LABEL,
  isUntouchedNewSubjectDraft,
} from './subjectDraftGrounding'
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
  onSaveDraftDocument: (next: SubjectDraftDocument) => Promise<void>
  onDraftOpenChange?: (open: boolean) => void
  onEditProposalValue: (proposalId: string, value: unknown) => void
  onSaveProposalValue?: (proposalId: string, value: unknown) => Promise<void>
  onSendMessage: (message: string, options?: { action?: string }) => Promise<void>
  onAcceptProposal: (
    proposal: SubjectDraftProposal,
    value?: unknown,
    hasValue?: boolean,
    sourceIds?: string[],
    hasSourceIds?: boolean,
    feedback?: string,
  ) => Promise<void>
  onDeclineProposal: (proposal: SubjectDraftProposal, feedback?: string, requestChanges?: boolean) => Promise<void>
  onResumeContinuation?: () => Promise<void>
  onRegenerateProposal: () => Promise<void>
  onRetryResearch: () => Promise<void>
  onCreateSubject: () => Promise<boolean>
  onApplyChanges?: () => Promise<boolean>
  onOpenSearchSettings?: (tab?: 'providers' | 'search') => void
  onImportJson?: () => void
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

export {
  conciseValidationMessage,
  validationFieldLabel,
  validationSectionForField,
} from './subjectDraftValidation'
import { InlineFieldErrors } from './subjectDraftValidation'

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
  why: 'Why',
  purpose: 'Purpose',
  success_looks_like: 'Success looks like',
  constraints: 'Constraints',
  out_of_scope: 'Out of scope',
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
    const entries = Object.entries(record).filter(
      ([key, item]) =>
        item !== undefined &&
        !(key === 'purpose' && 'why' in record && item === record.why),
    )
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
    const why = String(goal.why ?? goal.purpose ?? '')
    return (
      <div className="space-y-2.5">
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Goal purpose (Mission Why)</span>
          <GrowingTextarea
            rows={3}
            maxHeightPx={220}
            aria-label="Proposed Goal Purpose"
            value={why}
            onChange={(e) => updateObject({ why: e.target.value, purpose: e.target.value })}
            className="mt-1 w-full resize-none rounded-lg border border-line-strong bg-surface px-2.5 py-2 text-sm leading-relaxed focus:border-primary-focus focus:outline-none"
          />
        </label>
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Success looks like</span>
          <GrowingTextarea
            rows={3}
            maxHeightPx={220}
            aria-label="Proposed Success looks like"
            value={missionTextareaValue(goal.success_looks_like)}
            onChange={(e) =>
              updateObject({ success_looks_like: splitMissionTextarea(e.target.value) })
            }
            className="mt-1 w-full resize-none rounded-lg border border-line-strong bg-surface px-2.5 py-2 text-sm leading-relaxed focus:border-primary-focus focus:outline-none"
          />
        </label>
        <div className="grid gap-2.5 sm:grid-cols-2">
          <label className="block text-xs">
            <span className="font-medium text-ink-secondary">Constraints</span>
            <GrowingTextarea
              rows={2}
              maxHeightPx={180}
              aria-label="Proposed Constraints"
              value={missionTextareaValue(goal.constraints)}
              onChange={(e) =>
                updateObject({ constraints: splitMissionTextarea(e.target.value) })
              }
              className="mt-1 w-full resize-none rounded-lg border border-line-strong bg-surface px-2.5 py-2 text-sm leading-relaxed focus:border-primary-focus focus:outline-none"
            />
          </label>
          <label className="block text-xs">
            <span className="font-medium text-ink-secondary">Out of scope</span>
            <GrowingTextarea
              rows={2}
              maxHeightPx={180}
              aria-label="Proposed Out of scope"
              value={missionTextareaValue(goal.out_of_scope)}
              onChange={(e) =>
                updateObject({ out_of_scope: splitMissionTextarea(e.target.value) })
              }
              className="mt-1 w-full resize-none rounded-lg border border-line-strong bg-surface px-2.5 py-2 text-sm leading-relaxed focus:border-primary-focus focus:outline-none"
            />
          </label>
        </div>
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
  onAccept: (feedback: string) => void
  onDecline: (feedback: string, requestChanges?: boolean) => void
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
  const [feedback, setFeedback] = useState('')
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
            : proposal.status === 'changes_requested'
              ? 'Changes requested'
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

      {pending && !readOnly && !editingProposal && proposal.proposal_revision !== undefined && (
        <div className="space-y-1 px-3 pb-2 text-xs text-ink-muted">
          <label className="block space-y-1">
            <span>Feedback (optional)</span>
            <textarea
              rows={2}
              maxLength={4000}
              value={feedback}
              onChange={(event) => setFeedback(event.target.value)}
              disabled={busy}
              className="w-full rounded-md border border-line bg-surface px-2 py-1 text-sm text-ink"
            />
          </label>
          <p>Accept saves the value shown. Use Request changes to revise it first.</p>
        </div>
      )}
      {pending && !readOnly && !editingProposal && (
        <div className="p2-actions p2-footer">
          <button
            type="button"
            disabled={busy}
            onClick={() => onDecline(feedback.trim())}
            aria-label="Decline proposal"
            className="p2-btn p2-btn-ghost p2-btn-xs"
          >
            Decline
          </button>
          {proposal.proposal_revision !== undefined ? (
            <button
              type="button"
              disabled={busy}
              onClick={() => onDecline(feedback.trim(), true)}
              className="p2-btn p2-btn-outline p2-btn-xs"
            >
              Request changes
            </button>
          ) : (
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
              Regenerate
            </button>
          )}
          <span className="p2-spacer" />
          <button
            type="button"
            disabled={busy}
            onClick={() => onAccept(feedback.trim())}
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

function GroundingBlockedAlert({
  draft,
  localDoc,
  busy,
  showPanelSettings,
  onRetryResearch,
  onOpenSearchSettings,
}: {
  draft: SubjectDraftState
  localDoc: SubjectDraftDocument
  busy: boolean
  showPanelSettings: boolean
  onRetryResearch: () => Promise<void>
  onOpenSearchSettings?: (tab?: 'providers' | 'search') => void
}) {
  const structuredUnmet = Array.isArray(draft.unmet_requirements)
    ? draft.unmet_requirements
    : undefined
  const unmetRead = structuredUnmet?.find((req) => req.requirement === 'read_source')
  const unmetKeyed = structuredUnmet?.find((req) => req.requirement === 'keyed_search')
  const unmetActive = structuredUnmet?.filter((req) => req.requirement === 'active_citation') ?? []
  const sources = localDoc.sources ?? []
  return (
    <div
      role="alert"
      data-testid="subject-draft-grounding-blocked"
      className="space-y-2 rounded-lg border border-warning-line-strong bg-warning-soft px-3.5 py-2.5 text-xs text-warning-text-darkest"
    >
      <div className="flex items-start gap-2">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning-text" />
        <div className="space-y-1 min-w-0">
          <p className="font-semibold">Create Subject blocked: source grounding required</p>
          {structuredUnmet ? (
            <div className="space-y-2 text-warning-text-deep">
              <ul data-testid="subject-draft-unmet-requirements" className="space-y-1.5">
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
                            Your draft is preserved; rerun research after fixing keyed search
                            availability.
                          </span>
                        )}
                      {req.requirement === 'active_citation' && (
                        <div
                          data-testid="subject-draft-active-citation-blocker"
                          className="mt-1 space-y-1 text-[11px]"
                        >
                          <span className="font-mono">{req.source_id}</span>
                          {(() => {
                            const source = sources.find((src) => src.id === req.source_id)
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
                                  (item) => `${item.title || item.source_id} (${item.source_id})`,
                                )
                                .join(', ')}
                              . Retry research to read this source, or edit the draft citation or
                              content explicitly.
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
                  Your draft is preserved. Read relevant source material for the current scope and
                  rerun research; approved local material can satisfy this requirement but not keyed
                  search.
                </p>
              )}
            </div>
          ) : (
            <p className="text-warning-text-deep">
              AI creation requires a working keyed search provider and successfully read relevant
              source material. Approved local material can ground research and factual edits, but
              live search must succeed for the latest scope before creating the Subject. Your draft
              is preserved; fix search settings and retry research before creating the Subject.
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
  onSaveDraftDocument,
  onDraftOpenChange,
  onEditProposalValue,
  onSaveProposalValue,
  onSendMessage,
  onAcceptProposal,
  onDeclineProposal,
  onResumeContinuation,
  onRegenerateProposal,
  onRetryResearch,
  onCreateSubject,
  onApplyChanges,
  onOpenSearchSettings,
  onImportJson,
}: SubjectDraftWorkspaceProps) {
  const isWide = useBuilderWideViewport()
  const [message, setMessage] = useState('')
  const [proposalEdits, setProposalEdits] = useState<Record<string, unknown>>({})
  const [replacementChoices, setReplacementChoices] = useState<
    Record<string, Record<string, string>>
  >({})
  const [showFullForm, setShowFullForm] = useState(true)
  const isEdit = mode === 'edit' || draft.mode === 'edit' || Boolean(draft.edit_id)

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

  const activeProposals = (draft.proposals ?? []).filter(
    (p) => p.status === 'pending' || p.status === 'stale',
  )
  const readOnly = isEdit && draft.status !== 'editing' && draft.status !== 'draft'
  const mutationsDisabled =
    isEdit && activeProposals.some((p) => p.status === 'pending') && !readOnly

  const messages = draft.messages ?? []
  const structuredUnmet = Array.isArray(draft.unmet_requirements)
    ? draft.unmet_requirements
    : undefined
  const unmetKeyed = structuredUnmet?.find((req) => req.requirement === 'keyed_search')
  const unmetRead = structuredUnmet?.find((req) => req.requirement === 'read_source')
  const unmetActive =
    structuredUnmet?.filter((req) => req.requirement === 'active_citation') ?? []
  const creationReady = isEdit
    ? Boolean(draft.grounding_ready && draft.search_primary_ok)
    : structuredUnmet
      ? structuredUnmet.length === 0
      : Boolean(draft.grounding_ready && draft.search_primary_ok)
  const neutralStart = !isEdit && !creationReady && isUntouchedNewSubjectDraft(draft, localDoc)
  const hasGroundingBlock =
    !creationReady && draft.status === 'draft' && !isEdit && !neutralStart
  const readinessLabel = creationReady
    ? 'Grounded'
    : neutralStart
      ? NEUTRAL_DRAFT_LABEL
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

  const submitMessage = async () => {
    const trimmed = message.trim()
    if (!trimmed || busy) return
    setMessage('')
    await onSendMessage(trimmed)
  }

  const saveProposalForCard = async (proposalId: string, next: unknown) => {
    if (!onSaveProposalValue) throw new Error('Proposal editing is unavailable.')
    await onSaveProposalValue(proposalId, next)
    setProposalEdits((prev) => ({ ...prev, [proposalId]: next }))
  }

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

  const handleAcceptProposal = (proposal: SubjectDraftProposal, feedback: string) => {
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
      feedback,
    )
  }

  const focusPendingProposal = () => {
    if (typeof document === 'undefined') return
    const card = document.querySelector(
      '[data-testid="subject-draft-proposal-card"][data-proposal-status="pending"]',
    )
    if (card instanceof HTMLElement) {
      card.scrollIntoView?.({ block: 'center' })
      card.querySelector<HTMLElement>('button')?.focus?.()
    }
  }

  const groundingNotice = (
    <>
      {!neutralStart && (
        <SearchErrorBanner
          errors={draft.search_errors ?? []}
          onOpenSearchSettings={
            onOpenSearchSettings && allowSearchSettings
              ? () => onOpenSearchSettings('search')
              : undefined
          }
        />
      )}
      {hasGroundingBlock && (
        <GroundingBlockedAlert
          draft={draft}
          localDoc={localDoc}
          busy={busy}
          showPanelSettings={showPanelSettings}
          onRetryResearch={onRetryResearch}
          onOpenSearchSettings={onOpenSearchSettings}
        />
      )}
    </>
  )

  const hasConversationContent =
    messages.length > 0 ||
    (draft.proposals ?? []).length > 0 ||
    Boolean(pendingUserMessage) ||
    busy ||
    Boolean(streamingText)

  const chatPane = (
    <BuilderChat
      progress={draft.progress}
      messages={messages}
      proposals={draft.proposals ?? []}
      renderProposal={(proposal) => (
        <ProposalCard
          key={proposal.id}
          proposal={proposal}
          draft={draft}
          busy={busy}
          readOnly={readOnly}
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
            onSaveProposalValue ? (next) => saveProposalForCard(proposal.id, next) : undefined
          }
          onAccept={(feedback) => handleAcceptProposal(proposal, feedback)}
          onDecline={(feedback, requestChanges) => {
            setReplacementChoices((prev) => {
              const next = { ...prev }
              delete next[proposal.id]
              return next
            })
            void onDeclineProposal(proposal, feedback, requestChanges)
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
      placeholder={
        !isEdit && !hasConversationContent
          ? 'Describe the Subject you want to learn…'
          : 'Message Subject Builder…'
      }
      composerNote={
        isEdit
          ? 'One proposal is active at a time. Nothing becomes a live Subject until you approve Apply changes.'
          : !hasConversationContent
            ? 'Nothing becomes a live Subject until you approve Create Subject.'
            : 'One proposal is active at a time. Nothing becomes a live Subject until Create Subject.'
      }
      notice={groundingNotice}
      emptyState={
        fullPage && !isEdit ? undefined : (
          <p className="mx-auto max-w-md text-center text-sm leading-relaxed text-ink-subtle">
            Describe the change you want for this Subject. The Builder proposes one change at a
            time for review; nothing touches the live Subject until you confirm Apply changes.
          </p>
        )
      }
      hero={
        fullPage && !isEdit ? (
          <div
            className={`flex flex-col px-2 pt-3 pb-[26px] ${
              compactChrome ? 'items-start text-left' : 'items-center text-center'
            }`}
          >
            <div
              aria-hidden="true"
              className="mb-4 flex h-[46px] w-[46px] items-center justify-center rounded-[14px] bg-primary-soft text-primary-strong shadow-xs"
            >
              <Sparkles className="h-[22px] w-[22px]" />
            </div>
            <h2
              className={`font-semibold tracking-[-0.025em] text-ink ${
                compactChrome
                  ? 'text-[23px] leading-[29px]'
                  : 'text-[27px] leading-[34px]'
              }`}
            >
              What do you want to learn?
            </h2>
            <p className="mt-2 max-w-[56ch] text-sm leading-[1.6] text-ink-subtle">
              Describe a Subject and the Builder will shape it with you — one decision at a
              time, grounded in sources you can review before anything goes live.
            </p>
            <div
              role="group"
              aria-label="Example prompts"
              className={`mt-5 flex flex-wrap gap-2 ${
                compactChrome ? 'justify-start' : 'justify-center'
              }`}
            >
              {[
                {
                  label: 'Distributed systems for interviews',
                  prompt:
                    'I want to learn distributed systems for backend interviews — consensus, replication, partitioning, and real system-design tradeoffs.',
                },
                {
                  label: 'Rust systems programming',
                  prompt:
                    'I want to learn Rust systems programming — ownership, async, and building reliable CLI tools.',
                },
                {
                  label: 'Linear algebra for ML',
                  prompt:
                    'I want to learn linear algebra well enough to understand machine learning papers.',
                },
              ].map((suggestion) => (
                <button
                  key={suggestion.label}
                  type="button"
                  onClick={() => {
                    setMessage(suggestion.prompt)
                    window.setTimeout(() => {
                      document
                        .querySelector<HTMLTextAreaElement>(
                          'textarea[aria-label="Message Subject Builder"]',
                        )
                        ?.focus()
                    }, 0)
                  }}
                  className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-[13px] py-[7px] text-xs leading-[18px] text-ink-secondary transition hover:border-line-strong hover:bg-surface-subtle hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus"
                >
                  {suggestion.label}
                </button>
              ))}
            </div>
            <p className="mt-[18px] text-xs text-ink-subtle">
              Already have a curriculum bundle?{' '}
              <button
                type="button"
                onClick={() => onImportJson?.()}
                className="text-primary-strong underline underline-offset-2 transition hover:text-primary-darker focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus"
              >
                Import JSON instead
              </button>
            </p>
          </div>
        ) : undefined
      }
      compactChrome={compactChrome}
      paneTestId={fullPage ? 'subject-builder-chat-pane' : 'subject-draft-chat-pane'}
      transcriptTestId="subject-draft-conversation"
      composerTestId="subject-draft-composer"
      className={fullPage ? 'h-full' : 'max-h-[64vh] min-h-[360px]'}
    />
  )

  const sidebarNode = (
    <SubjectDraftSidebar
      draft={draft}
      localDoc={localDoc}
      mode={isEdit ? 'edit' : 'create'}
      busy={busy}
      readOnly={readOnly}
      mutationsDisabled={mutationsDisabled}
      fieldErrors={validationErrors}
      proposalValues={proposalEdits}
      onSaveDraft={onSaveDraftDocument}
      onSaveProposal={onSaveProposalValue ? saveProposalForCard : undefined}
      onOpenProposal={focusPendingProposal}
    />
  )

  const draftPaneContent = (
    <>
      <DraftPaneHeader
        draftId={draft.draft_id}
        revision={draft.revision}
        statusLabel={readinessLabel}
        statusTone={creationReady ? 'success' : neutralStart ? 'neutral' : 'warning'}
        onClose={fullPage ? () => onDraftOpenChange?.(false) : () => setShowFullForm(false)}
      />
      <div className="draft-scroll">{sidebarNode}</div>
      <DraftPaneFooter
        editing={isEdit}
        onRefresh={neutralStart ? undefined : () => void onRetryResearch()}
        refreshDisabled={neutralStart || busy || readOnly || mutationsDisabled}
        busy={busy}
      />
    </>
  )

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
              ) : errorCode === 'GROUNDING_REQUIRED' && showPanelSettings ? (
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
          <FeedbackBanner tone="info" message={statusNote} onDismiss={onDismissStatus} />
        )}
        {draft.continuation && !busy && onResumeContinuation && (
          <FeedbackBanner
            tone="info"
            message="Your decision is saved."
            action={
              <button type="button" className="p2-btn p2-btn-outline p2-btn-xs"
                onClick={() => void onResumeContinuation()}>
                Resume Builder
              </button>
            }
          />
        )}

        {!fullPage && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line bg-surface-subtle/60 px-3 py-2 text-xs text-ink-muted">
            <span className="inline-flex items-center gap-1.5">
              <MessageSquare className="h-3.5 w-3.5 text-primary" />
              {isEdit ? (
                <>
                  Subject Edit <span className="font-mono">{draft.edit_id || draft.draft_id}</span>{' '}
                  for <span className="font-mono">{String(draft.subject_id || subjectId(draft, localDoc) || '')}</span> ·
                  revision {draft.revision} • {draft.status}
                </>
              ) : (
                <>
                  Subject Draft <span className="font-mono">{draft.draft_id}</span> · revision{' '}
                  {draft.revision} · {draft.status}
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
                      : neutralStart
                        ? 'rounded bg-surface-muted px-1.5 py-0.5 text-[10px] font-semibold text-ink-muted'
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
              {isEdit ? (
                <button
                  type="button"
                  disabled={busy || Boolean(draft.continuation) || !draft.has_changes || draft.status !== 'editing'}
                  onClick={() => void onApplyChanges?.()}
                  className="inline-flex items-center gap-1 rounded-md bg-primary-solid px-2.5 py-1 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
                >
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  Apply changes
                </button>
              ) : (
                <>
                  {!creationReady && (
                    <span
                      className={
                        neutralStart
                          ? 'text-[11px] text-ink-subtle'
                          : 'text-[11px] text-warning-text-darker'
                      }
                    >
                      {neutralStart
                        ? NEUTRAL_DRAFT_CREATE_REASON
                        : unmetActive.length > 0
                          ? 'Resolve active citations before creation'
                          : unmetRead && !unmetKeyed
                            ? 'Read relevant source material before creation'
                            : 'Keyed search grounding required before creation'}
                    </span>
                  )}
                  <button
                    type="button"
                    disabled={busy || Boolean(draft.continuation) || !creationReady || draft.status !== 'draft'}
                    onClick={() => void onCreateSubject()}
                    className="inline-flex items-center gap-1 rounded-md bg-primary-solid px-2.5 py-1 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    Create Subject
                  </button>
                </>
              )}
            </div>
          </div>
        )}

        {!fullPage && isEdit && draft.diff && (
          <SubjectEditDiff diff={draft.diff} mode="draft" />
        )}

        {fullPage ? (
          <BuilderDraftSplit
            open={showDraft}
            isWide={isWide}
            chat={chatPane}
            draft={draftPaneContent}
            testId="subject-builder-workspace"
            draftPaneTestId="subject-builder-draft-pane"
            draftAriaLabel="Subject Draft"
          />
        ) : (
          <div
            className={`grid gap-4 ${
              showFullForm ? 'lg:grid-cols-[minmax(0,0.95fr)_minmax(0,1.05fr)]' : 'grid-cols-1'
            }`}
          >
            {showFullForm && (
              <aside
                aria-label="Subject Draft"
                data-testid="subject-draft-full-form"
                className="flex max-h-[64vh] min-h-0 flex-col overflow-hidden rounded-xl border border-line bg-surface"
              >
                {draftPaneContent}
              </aside>
            )}
            {chatPane}
          </div>
        )}
      </div>
    </InPlaceEditProvider>
  )
}

function subjectId(draft: SubjectDraftState, localDoc: SubjectDraftDocument): string {
  const subject = (localDoc.subject ?? {}) as AnyRecord
  return String(subject.id || draft.subject_id || '')
}
