import { useEffect, useState } from 'react'
import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  MessageSquare,
  Plus,
  RefreshCw,
  RotateCcw,
  Send,
  Settings,
  Trash2,
  XCircle,
} from 'lucide-react'
import type {
  CandidateSource,
  OnboardingSubtopicDraft,
  OnboardingTopicDraft,
  ReadSourcePayload,
  SubjectDraftDocument,
  SubjectDraftMessage,
  SubjectDraftProposal,
  SubjectDraftState,
  SubjectEditDiff,
  SubjectEditDiffChange,
  StageEvent,
} from '../../api/runtimeTypes'
import {
  DEFAULT_STUDY_CADENCE,
  defaultStudyCadence,
  normalizeStudyCadence,
} from './subjectCadence'
import { safeHttpUrl, splitCommaList } from '../../lib/format'
import { AgentWorkTrace } from '../../components/AgentWorkTrace'
import { SearchErrorBanner } from '../../components/SearchErrorBanner'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'

type AnyRecord = Record<string, any>

interface SubjectDraftWorkspaceProps {
  draft: SubjectDraftState
  localDoc: SubjectDraftDocument
  busy: boolean
  mode?: 'create' | 'edit'
  error: string | null
  errorCode?: string | null
  statusNote: string | null
  stages: StageEvent[]
  currentStage: StageEvent | null
  startedAt: string | null
  streamingText: string
  pendingUserMessage: string | null
  onDismissError?: () => void
  onDismissStatus?: () => void
  onUpdateDraft: (next: SubjectDraftDocument) => void
  onFlushEdits: () => void
  onEditProposalValue: (proposalId: string, value: unknown) => void
  onSendMessage: (message: string, options?: { action?: string }) => Promise<void>
  onAcceptProposal: (
    proposal: SubjectDraftProposal,
    value?: unknown,
    hasValue?: boolean,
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

function sectionTitle(section: string): string {
  const labels: Record<string, string> = {
    goal: 'Subject Goal',
    milestones: 'Mastery Milestones',
    cadence: 'Study Cadence',
    subject: 'Subject Metadata',
    sources: 'Sources',
    topic: 'Topic',
    subtopic: 'Subtopic',
  }
  return labels[section.toLowerCase()] ?? section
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
  if ((section === 'topic' || section === 'subtopic') && typeof value === 'object') {
    const item = value as AnyRecord
    return [item.title, item.id].filter(Boolean).join(' — ')
  }
  if (section === 'subject' && typeof value === 'object') {
    const subject = value as AnyRecord
    return Object.entries(subject)
      .filter(([, v]) => v !== undefined && v !== null && v !== '')
      .map(([k, v]) => `${k}: ${String(v)}`)
      .join(' • ')
  }
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

function PendingNotice({ paths, text, fieldId }: { paths: string[]; text: string; fieldId?: string }) {
  if (!text) return null
  return (
    <span
      id={fieldId}
      data-pending-change={paths.join(',')}
      className="mt-1 flex items-start gap-1 rounded-md border border-warning-line-strong bg-warning-soft px-2 py-1 text-[11px] font-medium text-warning-text-darkest"
    >
      <span className="shrink-0 rounded bg-warning-line px-1 py-0.5 text-[10px] uppercase">
        Pending change
      </span>
      <span className="min-w-0 break-words">{text}</span>
    </span>
  )
}

function ProposalValueEditor({
  proposal,
  value,
  onChange,
}: {
  proposal: SubjectDraftProposal
  value: unknown
  onChange: (next: unknown) => void
}) {
  const section = proposal.section.toLowerCase()
  const [jsonText, setJsonText] = useState(() => JSON.stringify(value ?? null, null, 2))
  const [jsonError, setJsonError] = useState<string | null>(null)

  useEffect(() => {
    setJsonText(JSON.stringify(value ?? null, null, 2))
    setJsonError(null)
  }, [proposal.id, value])

  const updateObject = (patch: AnyRecord) => {
    const base = value && typeof value === 'object' && !Array.isArray(value) ? (value as AnyRecord) : {}
    onChange({ ...base, ...patch })
  }

  if (section === 'goal') {
    const goal = (value && typeof value === 'object' ? (value as AnyRecord) : {}) as AnyRecord
    return (
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="block text-xs sm:col-span-2">
          <span className="font-medium text-ink-secondary">Goal purpose</span>
          <input
            type="text"
            aria-label="Proposed Goal Purpose"
            value={String(goal.purpose ?? '')}
            onChange={(e) => updateObject({ purpose: e.target.value })}
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
          />
        </label>
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Urgency</span>
          <select
            aria-label="Proposed Goal Urgency"
            value={String(goal.urgency ?? 'medium')}
            onChange={(e) => updateObject({ urgency: e.target.value })}
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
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
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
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
            aria-label="Proposed Goal Target Date"
            value={String(goal.target_date ?? '')}
            onChange={(e) => updateObject({ target_date: e.target.value || null })}
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
          />
        </label>
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Coaching profile</span>
          <input
            type="text"
            aria-label="Proposed Goal Coaching Profile"
            value={String(goal.coaching_profile ?? '')}
            onChange={(e) => updateObject({ coaching_profile: e.target.value })}
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
          />
        </label>
      </div>
    )
  }

  if (section === 'cadence') {
    const cadence = (value && typeof value === 'object' ? (value as AnyRecord) : {}) as AnyRecord
    return (
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Frequency</span>
          <input
            type="text"
            aria-label="Proposed Study Cadence Frequency"
            value={String(cadence.frequency ?? '')}
            onChange={(e) => updateObject({ frequency: e.target.value })}
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
          />
        </label>
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Session minutes</span>
          <input
            type="number"
            aria-label="Proposed Session Minutes"
            value={Number(cadence.target_session_minutes ?? DEFAULT_STUDY_CADENCE.target_session_minutes)}
            onChange={(e) => updateObject({ target_session_minutes: Number(e.target.value) })}
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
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
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
          />
        </label>
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Nudge after (days)</span>
          <input
            type="number"
            aria-label="Proposed Nudge After (days)"
            value={Number(cadence.days_between_nudges ?? DEFAULT_STUDY_CADENCE.days_between_nudges)}
            onChange={(e) => updateObject({ days_between_nudges: Number(e.target.value) })}
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
          />
        </label>
      </div>
    )
  }

  if (section === 'subject') {
    const subject = (value && typeof value === 'object' ? (value as AnyRecord) : {}) as AnyRecord
    return (
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Subject title</span>
          <input
            type="text"
            aria-label="Proposed Subject Title"
            value={String(subject.title ?? '')}
            onChange={(e) => updateObject({ title: e.target.value })}
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
          />
        </label>
        <label className="block text-xs">
          <span className="font-medium text-ink-secondary">Subject ID</span>
          <input
            type="text"
            aria-label="Proposed Subject ID"
            value={String(subject.id ?? '')}
            onChange={(e) => updateObject({ id: e.target.value })}
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-sm"
          />
        </label>
        <label className="block text-xs sm:col-span-2">
          <span className="font-medium text-ink-secondary">Description</span>
          <input
            type="text"
            aria-label="Proposed Subject Description"
            value={String(subject.description ?? '')}
            onChange={(e) => updateObject({ description: e.target.value })}
            className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
          />
        </label>
      </div>
    )
  }

  if (section === 'milestones' && Array.isArray(value)) {
    const milestones = value as AnyRecord[]
    return (
      <div className="space-y-2">
        {milestones.map((m, idx) => (
          <div key={`${proposal.id}-ms-${idx}`} className="flex flex-wrap items-end gap-2 rounded-md border border-line bg-surface p-2">
            <label className="block min-w-[140px] flex-1 text-xs">
              <span className="font-medium text-ink-secondary">Milestone label</span>
              <input
                type="text"
                aria-label={`Proposed Milestone Label ${idx + 1}`}
                value={String(m.label ?? '')}
                onChange={(e) => {
                  const next = milestones.map((item, i) =>
                    i === idx ? { ...item, label: e.target.value } : item,
                  )
                  onChange(next)
                }}
                className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2 py-1 text-sm"
              />
            </label>
            <label className="block min-w-[140px] flex-1 text-xs">
              <span className="font-medium text-ink-secondary">Milestone description</span>
              <input
                type="text"
                aria-label={`Proposed Milestone Description ${idx + 1}`}
                value={String(m.description ?? '')}
                onChange={(e) => {
                  const next = milestones.map((item, i) =>
                    i === idx ? { ...item, description: e.target.value } : item,
                  )
                  onChange(next)
                }}
                className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2 py-1 text-sm"
              />
            </label>
            <button
              type="button"
              aria-label={`Remove proposed milestone ${idx + 1}`}
              onClick={() => onChange(milestones.filter((_, i) => i !== idx))}
              className="rounded p-1.5 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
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
          className="inline-flex items-center gap-1 rounded-md border border-dashed border-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-ink-secondary"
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
      <div className="space-y-2">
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
            <div key={`${proposal.id}-item-${idx}`} className="grid gap-2 sm:grid-cols-2">
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">
                  {section === 'topic' ? 'Topic title' : 'Subtopic title'}
                </span>
                <input
                  type="text"
                  aria-label={section === 'topic' ? 'Proposed Topic Title' : 'Proposed Subtopic Title'}
                  value={String(item.title ?? '')}
                  onChange={(e) => setItem({ title: e.target.value })}
                  className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                />
              </label>
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">ID</span>
                <input
                  type="text"
                  aria-label={section === 'topic' ? 'Proposed Topic ID' : 'Proposed Subtopic ID'}
                  value={String(item.id ?? '')}
                  onChange={(e) => setItem({ id: e.target.value })}
                  className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-sm"
                />
              </label>
              <label className="block text-xs sm:col-span-2">
                <span className="font-medium text-ink-secondary">Description</span>
                <input
                  type="text"
                  aria-label={section === 'topic' ? 'Proposed Topic Description' : 'Proposed Subtopic Description'}
                  value={String(item.description ?? '')}
                  onChange={(e) => setItem({ description: e.target.value })}
                  className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                />
              </label>
            </div>
          )
        })}
      </div>
    )
  }

  return (
    <div className="space-y-1">
      <textarea
        aria-label={`Proposed ${sectionTitle(section)} JSON`}
        rows={6}
        value={jsonText}
        onChange={(e) => {
          setJsonText(e.target.value)
          try {
            onChange(JSON.parse(e.target.value))
            setJsonError(null)
          } catch {
            setJsonError('Enter valid JSON to accept the edited proposal.')
          }
        }}
        className="w-full rounded-md border border-line-strong bg-surface-subtle p-2.5 font-mono text-xs"
      />
      {jsonError && <p className="text-xs text-danger-text-strong">{jsonError}</p>}
    </div>
  )
}

function ProposalCard({
  proposal,
  draft,
  busy,
  editedValue,
  onEditValue,
  onAccept,
  onDecline,
  onRegenerate,
}: {
  proposal: SubjectDraftProposal
  draft: SubjectDraftState
  busy: boolean
  editedValue: unknown
  onEditValue: (next: unknown) => void
  onAccept: () => void
  onDecline: () => void
  onRegenerate: () => void
}) {
  const stale = proposal.status === 'stale'
  const pending = proposal.status === 'pending'
  const readSources = draft.read_sources ?? []
  const sourceProvenance = (proposal.source_ids ?? [])
    .map((sid) => {
      const source = (draft.sources ?? []).find((s) => s.id === sid)
      const read = readSources.find((r) => (r.source_id || r.id) === sid)
      return { sid, source, read }
    })
    .filter((item) => item.source || item.read)

  return (
    <section
      data-testid="subject-draft-proposal-card"
      data-proposal-status={proposal.status}
      aria-label={`${stale ? 'Stale' : pending ? 'Pending' : proposal.status} proposal for ${sectionTitle(proposal.section)}`}
      aria-live="polite"
      className={`space-y-3 rounded-xl border p-3.5 shadow-xs ${
        stale
          ? 'border-danger-line-strong bg-danger-soft/50'
          : 'border-warning-line-strong bg-warning-soft/35'
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h4 className="text-sm font-semibold text-ink">
            Proposed {sectionTitle(proposal.section)}
          </h4>
          <p className="mt-0.5 text-xs text-ink-muted">{proposal.summary}</p>
          {proposal.rationale && (
            <p className="mt-1 text-xs text-ink-secondary">
              <span className="font-semibold">Reason given:</span> {proposal.rationale}
            </p>
          )}
        </div>
        <span
          className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ${
            stale
              ? 'bg-danger-soft text-danger-text-strong ring-danger-line'
              : 'bg-warning-soft-hover text-warning-text-darker ring-warning-line'
          }`}
        >
          {stale ? 'Stale — needs review' : 'Pending approval'}
        </span>
      </div>

      {stale && (
        <div
          role="alert"
          className="rounded-lg border border-danger-line bg-surface px-3 py-2 text-xs text-danger-text-deep"
        >
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <div className="space-y-1">
              <p className="font-semibold">This proposal is stale because the draft changed.</p>
              <p>{proposal.stale_reason || 'Review the latest draft or regenerate this proposal.'}</p>
              <button
                type="button"
                disabled={busy}
                onClick={onRegenerate}
                className="inline-flex items-center gap-1 rounded-md bg-primary-solid px-2.5 py-1 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Regenerate proposal
              </button>
            </div>
          </div>
        </div>
      )}

      {pending && (
        <div className="rounded-lg border border-line bg-surface/70 p-3">
          <p className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-ink-subtle">
            Edit proposed value before approval
          </p>
          <ProposalValueEditor
            proposal={proposal}
            value={editedValue}
            onChange={onEditValue}
          />
        </div>
      )}

      {!pending && !stale && (
        <div className="rounded-lg border border-line bg-surface/70 p-2.5 text-xs text-ink-secondary">
          {formatProposalPreview(proposal.section, proposal.accepted_value ?? proposal.value)}
        </div>
      )}

      {sourceProvenance.length > 0 && (
        <div data-testid="subject-draft-proposal-sources" className="space-y-1.5">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-ink-subtle">
            Sources behind this proposal
          </p>
          <ul className="space-y-1.5">
            {sourceProvenance.map(({ sid, source, read }) => {
              const href = safeHttpUrl(source?.url ?? read?.url)
              const excerpt = read?.excerpt
              return (
                <li
                  key={sid}
                  className="rounded-md border border-line bg-surface px-2.5 py-2 text-xs"
                >
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                        read
                          ? 'bg-success-soft text-success-text-strong'
                          : 'bg-surface-muted text-ink-muted'
                      }`}
                    >
                      {read ? 'Read' : 'Offered link'}
                    </span>
                    <span className="font-medium text-ink-secondary">
                      {source?.title || read?.title || sid}
                    </span>
                    <span className="font-mono text-[10px] text-ink-faint">{sid}</span>
                  </div>
                  {href && (
                    <a
                      href={href}
                      target="_blank"
                      rel="noreferrer"
                      className="mt-0.5 block truncate font-mono text-[11px] text-primary hover:underline"
                    >
                      {href}
                    </a>
                  )}
                  {excerpt && (
                    <p className="mt-1 whitespace-pre-wrap text-[11px] text-ink-muted">
                      {String(excerpt).slice(0, 280)}
                    </p>
                  )}
                </li>
              )
            })}
          </ul>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line/70 pt-2.5">
        {pending && (
          <>
            <button
              type="button"
              disabled={busy}
              onClick={onDecline}
              aria-label="Decline proposal"
              className="inline-flex items-center gap-1 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-subtle disabled:opacity-50"
            >
              <XCircle className="h-3.5 w-3.5" />
              Decline
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={onRegenerate}
              className="inline-flex items-center gap-1 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-subtle disabled:opacity-50"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Regenerate proposal
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={onAccept}
              aria-label="Approve and accept proposal"
              className="inline-flex items-center gap-1 rounded-lg bg-primary-solid px-3.5 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
            >
              <CheckCircle2 className="h-3.5 w-3.5" />
              Accept proposal
            </button>
          </>
        )}
      </div>
    </section>
  )
}

function TopicEditor({
  topics,
  onChange,
}: {
  topics: OnboardingTopicDraft[]
  onChange: (topics: OnboardingTopicDraft[]) => void
}) {
  const updateTopic = (idx: number, patch: Partial<OnboardingTopicDraft>) => {
    onChange(topics.map((t, i) => (i === idx ? { ...t, ...patch } : t)))
  }
  const updateSub = (
    topicIdx: number,
    subIdx: number,
    patch: Partial<OnboardingSubtopicDraft>,
  ) => {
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
  return (
    <div className="space-y-2.5">
      {topics.map((topic, tIdx) => (
        <div key={`${topic.id || 'topic'}-${tIdx}`} className="space-y-2 rounded-lg border border-line bg-surface-subtle/50 p-2.5">
          <div className="flex items-start justify-between gap-2">
            <div className="grid flex-1 gap-2 sm:grid-cols-2">
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Topic ID</span>
                <input
                  type="text"
                  aria-label={`Topic ID ${tIdx + 1}`}
                  value={topic.id ?? ''}
                  onChange={(e) => updateTopic(tIdx, { id: e.target.value })}
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2 py-1 font-mono text-xs"
                />
              </label>
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Topic title</span>
                <input
                  type="text"
                  aria-label={`Topic title for ${topic.id}`}
                  value={topic.title ?? ''}
                  onChange={(e) => updateTopic(tIdx, { title: e.target.value })}
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2 py-1 text-xs"
                />
              </label>
              <label className="block text-xs sm:col-span-2">
                <span className="font-medium text-ink-secondary">Topic description</span>
                <input
                  type="text"
                  aria-label={`Topic description for ${topic.id}`}
                  value={topic.description ?? ''}
                  onChange={(e) => updateTopic(tIdx, { description: e.target.value })}
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2 py-1 text-xs"
                />
              </label>
            </div>
            <button
              type="button"
              aria-label={`Remove topic ${topic.id || tIdx + 1}`}
              onClick={() => onChange(topics.filter((_, i) => i !== tIdx))}
              className="mt-4 rounded p-1 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
          <div className="space-y-1.5 pl-2">
            {(topic.subtopics ?? []).map((sub, sIdx) => (
              <div key={`${sub.id || 'sub'}-${sIdx}`} className="space-y-1.5 rounded border border-line bg-surface p-2">
                <div className="flex items-start justify-between gap-2">
                  <div className="grid flex-1 gap-2 sm:grid-cols-2">
                    <label className="block text-[11px]">
                      <span className="font-medium text-ink-muted">Subtopic ID</span>
                      <input
                        type="text"
                        aria-label={`Subtopic ID ${tIdx + 1}-${sIdx + 1}`}
                        value={sub.id ?? ''}
                        onChange={(e) => updateSub(tIdx, sIdx, { id: e.target.value })}
                        className="mt-1 w-full rounded border border-line-strong px-2 py-1 font-mono text-[11px]"
                      />
                    </label>
                    <label className="block text-[11px]">
                      <span className="font-medium text-ink-muted">Subtopic title</span>
                      <input
                        type="text"
                        aria-label={`Subtopic title for ${sub.id}`}
                        value={sub.title ?? ''}
                        onChange={(e) => updateSub(tIdx, sIdx, { title: e.target.value })}
                        className="mt-1 w-full rounded border border-line-strong px-2 py-1 text-xs"
                      />
                    </label>
                    <label className="block text-[11px]">
                      <span className="font-medium text-ink-muted">Prerequisites</span>
                      <input
                        type="text"
                        aria-label={`Prerequisites for ${sub.id}`}
                        value={(sub.prerequisites ?? []).join(', ')}
                        onChange={(e) =>
                          updateSub(tIdx, sIdx, { prerequisites: splitCommaList(e.target.value) })
                        }
                        className="mt-1 w-full rounded border border-line-strong px-2 py-1 font-mono text-[11px]"
                      />
                    </label>
                    <label className="block text-[11px]">
                      <span className="font-medium text-ink-muted">Source IDs</span>
                      <input
                        type="text"
                        aria-label={`Source IDs for ${sub.id}`}
                        value={(sub.source_ids ?? []).join(', ')}
                        onChange={(e) =>
                          updateSub(tIdx, sIdx, { source_ids: splitCommaList(e.target.value) })
                        }
                        className="mt-1 w-full rounded border border-line-strong px-2 py-1 font-mono text-[11px]"
                      />
                    </label>
                  </div>
                  <button
                    type="button"
                    aria-label={`Remove subtopic ${sub.id || sIdx + 1}`}
                    onClick={() =>
                      updateTopic(tIdx, {
                        subtopics: (topic.subtopics ?? []).filter((_, i) => i !== sIdx),
                      })
                    }
                    className="mt-4 rounded p-1 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
                  >
                    <Trash2 className="h-3 w-3" />
                  </button>
                </div>
              </div>
            ))}
            <button
              type="button"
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
              className="inline-flex items-center gap-1 rounded border border-line-strong bg-surface px-2 py-0.5 text-[11px] font-medium text-ink-secondary hover:bg-surface-subtle"
            >
              <Plus className="h-3 w-3" />
              Add subtopic
            </button>
          </div>
        </div>
      ))}
      <button
        type="button"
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
        className="inline-flex items-center gap-1 rounded-md border border-dashed border-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-ink-secondary hover:border-primary-line-emphasis hover:text-primary-strong"
      >
        <Plus className="h-3.5 w-3.5" />
        Add topic
      </button>
    </div>
  )
}

function editChangeTitle(change: SubjectEditDiffChange): string {
  if (change.kind === 'subject') {
    return change.label || change.path || 'Subject'
  }
  if (change.kind === 'topic') return `Topic: ${change.title || change.id || ''}`
  if (change.kind === 'subtopic') return `Subtopic: ${change.title || change.id || ''}`
  if (change.kind === 'source') return `Source: ${change.title || change.id || ''}`
  return change.title || change.id || change.path || change.kind
}

function formatEditPreview(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'string') return value || '—'
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

function EditDiffPanel({ diff }: { diff: SubjectEditDiff }) {
  const changes = diff.changes ?? []
  return (
    <section
      data-testid="subject-edit-diff"
      aria-label="Staged Subject changes"
      className="space-y-2 rounded-xl border border-line bg-surface-subtle/50 p-3.5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h4 className="text-sm font-semibold text-ink">Staged changes</h4>
          <p className="text-xs text-ink-subtle">
            Nothing changes in the Subject until you click Apply changes.
          </p>
        </div>
        <span
          className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ${
            changes.length > 0
              ? 'bg-warning-soft-hover text-warning-text-darker ring-warning-line'
              : 'bg-surface-muted text-ink-muted ring-line'
          }`}
        >
          {changes.length > 0 ? `${changes.length} staged` : 'No changes'}
        </span>
      </div>
      {changes.length === 0 ? (
        <p className="text-xs text-ink-subtle">
          Ask the Builder to propose a change, then accept it to stage it for review.
        </p>
      ) : (
        <ul className="space-y-1.5">
          {changes.map((change, idx) => {
            const archived = change.kind === 'subtopic' && change.action === 'removed'
            return (
              <li
                key={`${change.kind}-${change.action}-${change.path ?? change.id ?? idx}`}
                data-diff-kind={change.kind}
                data-diff-action={change.action}
                className="rounded-lg border border-line bg-surface px-2.5 py-2 text-xs"
              >
                <div className="flex flex-wrap items-center gap-1.5">
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
                      change.action === 'removed'
                        ? 'bg-danger-soft text-danger-text-strong'
                        : change.action === 'added'
                          ? 'bg-success-soft text-success-text-strong'
                          : 'bg-warning-soft text-warning-text-darkest'
                    }`}
                  >
                    {change.action}
                  </span>
                  <span className="font-medium text-ink-secondary">
                    {editChangeTitle(change)}
                  </span>
                  {change.kind !== 'subject' && change.id && (
                    <span className="font-mono text-[10px] text-ink-faint">{change.id}</span>
                  )}
                </div>
                {archived && change.archived_on_apply ? (
                  <p className="mt-1 inline-flex items-center gap-1 text-[11px] font-medium text-warning-text-darker">
                    <Archive className="h-3 w-3" />
                    Will be archived on apply — learning history, notes, evidence, packs, and
                    sources are preserved.
                  </p>
                ) : archived ? (
                  <p className="mt-1 text-[11px] text-ink-muted">
                    Unstudied subtopic will be removed on apply.
                  </p>
                ) : (
                  <div className="mt-1 gap-1 text-[11px] text-ink-muted">
                    {change.action === 'updated' && (
                      <p>
                        <span className="font-medium">Before:</span>{' '}
                        <span className="break-words">{formatEditPreview(change.before)}</span>
                      </p>
                    )}
                    {change.action !== 'removed' && (
                      <p>
                        <span className="font-medium">
                          {change.action === 'added' ? 'New:' : 'After:'}
                        </span>{' '}
                        <span className="break-words">{formatEditPreview(change.after)}</span>
                      </p>
                    )}
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

export function SubjectDraftWorkspace({
  draft,
  localDoc,
  busy,
  mode = 'create',
  error,
  errorCode,
  statusNote,
  stages,
  currentStage,
  startedAt,
  streamingText,
  pendingUserMessage,
  onDismissError,
  onDismissStatus,
  onUpdateDraft,
  onFlushEdits,
  onEditProposalValue,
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

  const submitMessage = async (e: React.FormEvent) => {
    e.preventDefault()
    const trimmed = message.trim()
    if (!trimmed || busy) return
    setMessage('')
    await onSendMessage(trimmed)
  }

  const messages = draft.messages ?? []
  const creationReady = Boolean(draft.grounding_ready && draft.search_primary_ok)
  const hasGroundingBlock = !creationReady && draft.status === 'draft' && !isEdit

  return (
    <div className="space-y-4" data-testid="subject-draft-workspace">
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
            ) : onOpenSearchSettings && errorCode === 'GROUNDING_REQUIRED' ? (
              <button
                type="button"
                onClick={() => onOpenSearchSettings('search')}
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
              {creationReady
                ? 'Grounded'
                : draft.grounding_ready
                  ? 'Needs keyed search'
                  : 'Needs sourced research'}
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

      {isEdit && draft.diff && <EditDiffPanel diff={draft.diff} />}

      <div
        className={`grid gap-4 ${
          showFullForm ? 'lg:grid-cols-[minmax(0,0.95fr)_minmax(0,1.05fr)]' : 'grid-cols-1'
        }`}
      >
        {showFullForm && (
          <section
            aria-label="Full draft panel"
            data-testid="subject-draft-full-form"
            className="max-h-[64vh] space-y-4 overflow-y-auto rounded-xl border border-line bg-surface p-4 pr-3"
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
                  onOpenSearchSettings ? () => onOpenSearchSettings('search') : undefined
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
                    <p className="text-warning-text-deep">
                      AI creation requires a working keyed search provider and successfully read
                      relevant source material. Approved local material can ground research and
                      factual edits, but live search must succeed for the latest scope before
                      creating the Subject. Your draft is preserved; fix search settings and retry
                      research before creating the Subject.
                    </p>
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
                      {onOpenSearchSettings && (draft.search_errors ?? []).length === 0 && (
                        <button
                          type="button"
                          onClick={() => onOpenSearchSettings('search')}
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
                        Keyed search grounding required before creation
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
            </div>
          </section>
        )}

        <section aria-label="Subject Builder conversation" className="flex max-h-[64vh] min-h-[360px] flex-col rounded-xl border border-line bg-surface">
          <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
            <div>
              <h4 className="text-sm font-semibold text-ink">Subject Builder</h4>
              <p className="text-[11px] text-ink-subtle">
                One decision at a time — ask freely or approve a proposed section.
              </p>
            </div>
          </div>

          <div
            data-testid="subject-draft-conversation"
            className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-3"
          >
            {messages.length === 0 && !pendingUserMessage && !streamingText && (
              <p className="text-xs text-ink-subtle">
                Describe what you want to learn to start shaping the Subject Draft.
              </p>
            )}
            {messages.map((m: SubjectDraftMessage, idx: number) => (
              <div
                key={m.id || idx}
                data-testid={`subject-draft-message-${m.role}`}
                className={`rounded-xl px-3 py-2 text-sm whitespace-pre-wrap ${
                  m.role === 'user'
                    ? 'ml-auto max-w-[88%] bg-primary-soft text-ink'
                    : 'mr-auto max-w-[92%] border border-line bg-surface-subtle/70 text-ink'
                }`}
              >
                <span className="mb-0.5 block text-[10px] font-semibold uppercase tracking-wide text-ink-subtle">
                  {m.role === 'user' ? 'You' : 'Builder'}
                </span>
                {m.content}
              </div>
            ))}
            {pendingUserMessage && (
              <div
                data-testid="subject-draft-message-user"
                className="ml-auto max-w-[88%] whitespace-pre-wrap rounded-xl bg-primary-soft px-3 py-2 text-sm text-ink"
              >
                <span className="mb-0.5 block text-[10px] font-semibold uppercase tracking-wide text-ink-subtle">
                  You
                </span>
                {pendingUserMessage}
              </div>
            )}
            {busy && (
              <div className="space-y-2">
                <AgentWorkTrace
                  active
                  stages={stages}
                  currentStage={currentStage}
                  startedAt={startedAt}
                />
                {streamingText && (
                  <div
                    data-testid="subject-draft-message-assistant"
                    className="mr-auto max-w-[92%] whitespace-pre-wrap rounded-xl border border-line bg-surface-subtle/70 px-3 py-2 text-sm text-ink"
                  >
                    <span className="mb-0.5 block text-[10px] font-semibold uppercase tracking-wide text-ink-subtle">
                      Builder
                    </span>
                    {streamingText}
                  </div>
                )}
              </div>
            )}

            {activeProposals.map((proposal) => (
              <ProposalCard
                key={proposal.id}
                proposal={proposal}
                draft={draft}
                busy={busy}
                editedValue={proposalValue(proposal)}
                onEditValue={(next) => {
                  setProposalEdits((prev) => ({ ...prev, [proposal.id]: next }))
                  onEditProposalValue(proposal.id, next)
                }}
                onAccept={() => {
                  const edited = proposal.id in proposalEdits
                  void onAcceptProposal(
                    proposal,
                    proposalValue(proposal),
                    edited || proposal.user_value !== null && proposal.user_value !== undefined,
                  )
                }}
                onDecline={() => void onDeclineProposal(proposal)}
                onRegenerate={() => void onRegenerateProposal()}
              />
            ))}
          </div>

          <form
            onSubmit={(e) => void submitMessage(e)}
            className="space-y-2 border-t border-line px-4 py-3"
          >
            <label className="block text-xs">
              <span className="font-medium text-ink-secondary">Message Subject Builder</span>
              <textarea
                rows={2}
                aria-label="Message Subject Builder"
                value={message}
                onChange={(e) => setMessage(e.target.value)}
                placeholder="Ask a question or describe what to change…"
                disabled={busy}
                className="mt-1 w-full resize-y rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm text-ink focus:border-primary-focus focus:outline-none disabled:opacity-60"
              />
            </label>
            <div className="flex justify-end">
              <button
                type="submit"
                disabled={busy || !message.trim()}
                aria-label="Send message"
                className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-3.5 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
              >
                <Send className="h-3.5 w-3.5" />
                Send
              </button>
            </div>
          </form>
        </section>
      </div>
    </div>
  )
}
