import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { ChevronRight, Pencil } from 'lucide-react'
import type { SubjectGoal } from '../../api/types'
import type {
  CandidateSource,
  OnboardingSubtopicDraft,
  OnboardingTopicDraft,
  SubjectDraftDocument,
  SubjectDraftProposal,
  SubjectDraftState,
  SubjectValidationError,
} from '../../api/runtimeTypes'
import { safeHttpUrl } from '../../lib/format'
import { useInPlaceEdit, type InPlaceEditTarget } from './InPlaceEditController'
import {
  buildOutcomes,
  normalizeSubtopicValue,
  normalizeTopicValue,
  wrapTopicValue,
  type P2SubtopicModel,
  type P2TopicModel,
} from './P2ProposalReceipt'
import { defaultStudyCadence, normalizeStudyCadence } from './subjectCadence'
import { NEUTRAL_DRAFT_LABEL, isUntouchedNewSubjectDraft } from './subjectDraftGrounding'
import { InlineFieldErrors, validationSectionForField } from './subjectDraftValidation'
import { missionTextareaValue, normalizeMissionGoal, parseMissionLines } from './subjectMission'

type AnyRecord = Record<string, any>

interface OutcomeEntry {
  key: string
  value: string
}

interface ProposalMeta {
  proposal: SubjectDraftProposal
  kind: 'topic' | 'subtopic'
  topicModel?: P2TopicModel
  subtopicModel?: P2SubtopicModel
  subtopicIndex?: number
}

interface D1SubtopicNode extends OnboardingSubtopicDraft {
  nodeKey: string
  state?: 'pending' | 'accepted'
  proposalMeta?: ProposalMeta
  fromDraft: boolean
}

interface D1TopicNode extends OnboardingTopicDraft {
  nodeKey: string
  state?: 'pending' | 'accepted'
  proposalMeta?: ProposalMeta
  fromDraft: boolean
  synthetic?: boolean
  subtopics: D1SubtopicNode[]
}

interface SourceRow {
  key: string
  sourceIndex: number
  id: string
  title: string
  url: string
  read: boolean
  excerpt: string
  inDraft: boolean
  initial: { id: string; title: string; url: string }
}

export interface SubjectDraftSidebarProps {
  draft: SubjectDraftState
  localDoc: SubjectDraftDocument
  mode?: 'create' | 'edit'
  busy?: boolean
  readOnly?: boolean
  mutationsDisabled?: boolean
  fieldErrors?: SubjectValidationError[]
  proposalValues?: Record<string, unknown>
  onSaveDraft: (next: SubjectDraftDocument) => Promise<void>
  onSaveProposal?: (proposalId: string, value: unknown) => Promise<void>
  extraTop?: ReactNode
  extraBottom?: ReactNode
  onOpenProposal?: () => void
}

const EMPTY_OUTCOMES: Record<string, string> = {}

function asRecord(value: unknown): AnyRecord {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as AnyRecord)
    : {}
}

function asText(value: unknown): string {
  if (value === null || value === undefined) return ''
  return String(value)
}

function cloneDoc(doc: SubjectDraftDocument): SubjectDraftDocument {
  return JSON.parse(JSON.stringify(doc)) as SubjectDraftDocument
}

function outcomeEntries(outcomes: unknown): OutcomeEntry[] {
  if (Array.isArray(outcomes)) {
    return outcomes.map((value, index) => ({
      key: `o${index + 1}`,
      value: asText(value),
    }))
  }
  if (outcomes && typeof outcomes === 'object') {
    return Object.entries(outcomes as AnyRecord).map(([key, value]) => ({
      key,
      value: asText(value),
    }))
  }
  if (typeof outcomes === 'string' && outcomes.trim()) {
    return [{ key: 'o1', value: outcomes.trim() }]
  }
  return []
}

function outcomeRecord(entries: OutcomeEntry[]): Record<string, string> {
  const next: Record<string, string> = {}
  for (const entry of entries) {
    const key = entry.key || `o${Object.keys(next).length + 1}`
    next[key] = entry.value
  }
  return next
}

function modelOutcomesRecord(model: P2SubtopicModel): Record<string, string> {
  return outcomeRecord(model.outcomes.map((outcome) => ({ key: outcome.key, value: outcome.text })))
}

function proposalValueFor(
  proposal: SubjectDraftProposal,
  proposalValues: Record<string, unknown>,
): unknown {
  if (proposal.id in proposalValues) return proposalValues[proposal.id]
  if (
    proposal.status === 'accepted' &&
    proposal.accepted_value !== null &&
    proposal.accepted_value !== undefined
  ) {
    return proposal.accepted_value
  }
  if (proposal.user_value !== null && proposal.user_value !== undefined) return proposal.user_value
  return proposal.value
}

function proposalTitle(proposal: SubjectDraftProposal, value: unknown): string {
  let item = asRecord(value)
  if (Array.isArray(value) && value.length > 0) item = asRecord(value[0])
  if (Array.isArray(item.topics) && item.topics.length > 0) {
    item = asRecord(item.topics[0])
  }
  if (Array.isArray(item.subtopics) && item.subtopics.length > 0 && !asText(item.title)) {
    const firstSubtopic = asRecord(item.subtopics[0])
    if (asText(firstSubtopic.title)) item = firstSubtopic
  }
  const title = asText(item.title).trim()
  if (title) return title
  const purpose = asText(item.why || item.purpose).trim()
  if (purpose) return purpose
  if (Array.isArray(value) && value.length > 0) {
    const first = asRecord(value[0])
    const firstTitle = asText(first.label || first.title).trim()
    if (firstTitle) return firstTitle
  }
  const label = asText(item.label).trim()
  if (label) return label
  return asText(proposal.summary).trim() || proposal.section
}

function findParentTopicId(proposal: SubjectDraftProposal, model: P2SubtopicModel): string {
  const raw = model.raw
  return (
    asText(proposal.topic_id).trim() ||
    asText(raw.topic_id).trim() ||
    asText(raw.parent_topic_id).trim() ||
    (asText(raw.id).includes('.')
      ? asText(raw.id).slice(0, asText(raw.id).lastIndexOf('.'))
      : '')
  )
}

function subtopicFromModel(
  model: P2SubtopicModel,
  subtopicIndex: number | undefined,
  proposal: SubjectDraftProposal,
  topicModel: P2TopicModel | undefined,
  nodeKey: string,
): D1SubtopicNode {
  return {
    id: asText(model.raw.id),
    title: model.title,
    description: model.description,
    order_index: subtopicIndex,
    tier: asText(model.raw.tier) || 'core',
    outcomes: modelOutcomesRecord(model),
    prerequisites: Array.isArray(model.raw.prerequisites)
      ? (model.raw.prerequisites as string[])
      : [],
    source_ids: Array.isArray(model.raw.source_ids)
      ? (model.raw.source_ids as string[])
      : [],
    nodeKey,
    state: 'pending',
    fromDraft: false,
    proposalMeta: {
      proposal,
      kind: 'topic',
      topicModel,
      subtopicModel: model,
      subtopicIndex,
    },
  }
}

function buildD1Topics(
  draft: SubjectDraftState,
  localDoc: SubjectDraftDocument,
  proposalValues: Record<string, unknown>,
): D1TopicNode[] {
  const nodes: D1TopicNode[] = (localDoc.topics ?? []).map((topic, topicIndex) => {
    const topicKey = `topic:${topic.id || topicIndex}`
    return {
      ...topic,
      nodeKey: topicKey,
      fromDraft: true,
      subtopics: (topic.subtopics ?? []).map((subtopic, subIndex) => ({
        ...subtopic,
        outcomes: outcomeRecord(outcomeEntries(subtopic.outcomes)),
        nodeKey: `subtopic:${subtopic.id || `${topicKey}:${subIndex}`}`,
        fromDraft: true,
      })),
    }
  })

  const findTopic = (topicId: string) =>
    topicId ? nodes.find((topic) => topic.id === topicId) : undefined
  const findSubtopic = (subtopicId: string) => {
    if (!subtopicId) return undefined
    for (const topic of nodes) {
      const found = topic.subtopics.find((subtopic) => subtopic.id === subtopicId)
      if (found) return found
    }
    return undefined
  }
  const ensureParentTopic = (
    topicId: string,
    proposal: SubjectDraftProposal,
    model?: P2SubtopicModel,
  ): D1TopicNode => {
    const existing = findTopic(topicId)
    if (existing) return existing
    const raw = model?.raw ?? {}
    const explicitTitle =
      asText(raw.topic_title).trim() ||
      asText(raw.topicTitle).trim() ||
      (topicId
        ? topicId
            .split('.')
            .pop()!
            .replace(/[-_]+/g, ' ')
            .replace(/\b\w/g, (char) => char.toUpperCase())
        : 'Proposed topic')
    const node: D1TopicNode = {
      id: topicId || `proposed:${proposal.id}`,
      title: explicitTitle || 'Proposed topic',
      description: '',
      order_index: nodes.length,
      nodeKey: `topic:${topicId || `proposed:${proposal.id}`}`,
      fromDraft: false,
      synthetic: true,
      subtopics: [],
    }
    nodes.push(node)
    return node
  }

  const proposals = draft.proposals ?? []
  const acceptedProposals = proposals.filter((proposal) => proposal.status === 'accepted')

  for (const proposal of acceptedProposals) {
    const section = proposal.section.toLowerCase()
    const value = proposalValueFor(proposal, proposalValues)
    if (section === 'topic') {
      const model = normalizeTopicValue(value, proposal)
      const topicId = asText(model.raw.id)
      let topicNode = findTopic(topicId)
      if (!topicNode) {
        topicNode = {
          id: topicId || `accepted:${proposal.id}`,
          title: model.title,
          description: model.description,
          order_index: nodes.length,
          nodeKey: `topic:${topicId || `accepted:${proposal.id}`}`,
          fromDraft: false,
          synthetic: true,
          state: 'accepted',
          subtopics: [],
        }
        nodes.push(topicNode)
      } else {
        topicNode.state = 'accepted'
      }
      for (const subtopicModel of model.subtopics) {
        const subtopicId = asText(subtopicModel.raw.id)
        const existingSubtopic = topicNode.subtopics.find((item) => item.id === subtopicId)
        if (existingSubtopic) {
          existingSubtopic.state = 'accepted'
        } else {
          const subtopicNode = subtopicFromModel(
            subtopicModel,
            subtopicModel.index,
            proposal,
            model,
            `subtopic:${subtopicId || `${topicNode.nodeKey}:${subtopicModel.index}`}`,
          )
          subtopicNode.state = 'accepted'
          topicNode.subtopics.push(subtopicNode)
        }
      }
    } else if (section === 'subtopic') {
      const model = normalizeSubtopicValue(value, proposal)
      const subtopicId = asText(model.raw.id)
      const found = findSubtopic(subtopicId)
      if (found) {
        found.state = 'accepted'
      } else {
        const parentId = findParentTopicId(proposal, model)
        const parent = ensureParentTopic(parentId, proposal, model)
        const key = `subtopic:${subtopicId || `accepted:${proposal.id}`}`
        if (!parent.subtopics.some((item) => item.nodeKey === key)) {
          const subtopicNode = subtopicFromModel(
            model,
            parent.subtopics.length,
            proposal,
            undefined,
            key,
          )
          subtopicNode.state = 'accepted'
          parent.subtopics.push(subtopicNode)
        }
      }
    }
  }

  const pendingProposals = proposals.filter((proposal) => proposal.status === 'pending')
  for (const proposal of pendingProposals) {
    const section = proposal.section.toLowerCase()
    const value = proposalValueFor(proposal, proposalValues)
    if (section === 'topic') {
      const model = normalizeTopicValue(value, proposal)
      const topicId = asText(model.raw.id)
      const existing = findTopic(topicId)
      const proposedSubtopics = model.subtopics.map((subtopicModel, index) => {
        const existingSub = existing?.subtopics.find(
          (subtopic) => subtopic.id === asText(subtopicModel.raw.id),
        )
        return subtopicFromModel(
          subtopicModel,
          index,
          proposal,
          model,
          existingSub?.nodeKey ||
            `proposed-subtopic:${proposal.id}:${asText(subtopicModel.raw.id) || index}`,
        )
      })
      const topicMeta: ProposalMeta = {
        proposal,
        kind: 'topic',
        topicModel: model,
      }
      if (existing) {
        existing.title = model.title || existing.title
        existing.description = model.description || existing.description
        existing.state = 'pending'
        existing.proposalMeta = topicMeta
        existing.subtopics = proposedSubtopics
      } else {
        nodes.push({
          id: topicId || `proposed:${proposal.id}`,
          title: model.title,
          description: model.description,
          order_index: nodes.length,
          nodeKey: `topic:${topicId || `proposed:${proposal.id}`}`,
          state: 'pending',
          fromDraft: false,
          proposalMeta: topicMeta,
          subtopics: proposedSubtopics,
        })
      }
    } else if (section === 'subtopic') {
      const model = normalizeSubtopicValue(value, proposal)
      const subtopicId = asText(model.raw.id)
      const existing = findSubtopic(subtopicId)
      const meta: ProposalMeta = {
        proposal,
        kind: 'subtopic',
        subtopicModel: model,
      }
      if (existing) {
        existing.title = model.title
        existing.description = model.description
        existing.outcomes = modelOutcomesRecord(model)
        existing.state = 'pending'
        existing.proposalMeta = meta
      } else {
        const parentId = findParentTopicId(proposal, model)
        const parent = ensureParentTopic(parentId, proposal, model)
        parent.subtopics.push({
          id: subtopicId,
          title: model.title,
          description: model.description,
          order_index: parent.subtopics.length,
          tier: asText(model.raw.tier) || 'core',
          outcomes: modelOutcomesRecord(model),
          prerequisites: Array.isArray(model.raw.prerequisites)
            ? (model.raw.prerequisites as string[])
            : [],
          source_ids: Array.isArray(model.raw.source_ids)
            ? (model.raw.source_ids as string[])
            : [],
          nodeKey: `proposed-subtopic:${proposal.id}:${subtopicId || 'new'}`,
          state: 'pending',
          fromDraft: false,
          proposalMeta: meta,
        })
      }
    }
  }

  return nodes
}

function pendingFocusProposal(
  draft: SubjectDraftState,
): SubjectDraftProposal | null {
  const proposals = draft.proposals ?? []
  const active = proposals.find(
    (proposal) => proposal.status === 'pending' || proposal.status === 'stale',
  )
  if (active) return active
  const resolved = [...proposals]
    .reverse()
    .find(
      (proposal) => proposal.status === 'accepted' || proposal.status === 'declined',
    )
  return resolved ?? null
}

function useCardEditor<T extends Record<string, unknown>>({
  key,
  target,
  locked,
  makeInitial,
  onStart,
  onCommit,
}: {
  key: string
  target: InPlaceEditTarget
  locked: boolean
  makeInitial: () => T
  onStart?: () => void
  onCommit: (form: T) => Promise<void>
}) {
  const controller = useInPlaceEdit()
  const isActive = controller.editingKey === key
  const [form, setForm] = useState<T | null>(null)
  const firstInputRef = useRef<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement | null>(
    null,
  )

  useEffect(() => {
    if (!isActive && form !== null) setForm(null)
  }, [form, isActive])

  useEffect(() => {
    if (!isActive) return
    const handle = window.setTimeout(() => {
      firstInputRef.current?.focus({ preventScroll: true })
    }, 0)
    return () => window.clearTimeout(handle)
  }, [isActive])

  const editing = isActive && form !== null

  const startEdit = () => {
    if (locked || controller.saving) return
    const initial = makeInitial()
    setForm(initial)
    controller.openEdit(target, initial)
    onStart?.()
  }

  const cancel = () => {
    setForm(null)
    controller.cancelEdit(key)
  }

  const save = async () => {
    if (!form || controller.saving) return
    const values = form
    const ok = await controller.saveEdit(key, () => onCommit(values))
    if (ok) setForm(null)
  }

  return {
    controller,
    editing,
    form,
    setForm,
    firstInputRef,
    startEdit,
    cancel,
    save,
  }
}

function D1CardActions({
  saving,
  locked = false,
  error,
  onCancel,
  onSave,
}: {
  saving: boolean
  locked?: boolean
  error: string | null
  onCancel: () => void
  onSave: () => void
}) {
  return (
    <div className="d1-card-actions" data-edit-only>
      {error && (
        <p
          role="alert"
          data-testid="draft-edit-error"
          className="mr-auto min-w-0 break-words text-[11px] leading-snug text-danger-text-strong [overflow-wrap:anywhere]"
        >
          {error}
        </p>
      )}
      <button
        type="button"
        className="p2-btn p2-btn-outline p2-btn-xs"
        onClick={onCancel}
        disabled={saving}
      >
        Cancel
      </button>
      <button
        type="button"
        className="p2-btn p2-btn-primary p2-btn-xs"
        onClick={onSave}
        disabled={saving || locked}
      >
        ✓ Save
      </button>
    </div>
  )
}

function D1Pencil({
  label,
  onClick,
  disabled,
}: {
  label: string
  onClick: () => void
  disabled?: boolean
}) {
  return (
    <button
      type="button"
      className="p2-card-edit d1-pencil"
      data-view-only
      aria-label={label}
      onClick={onClick}
      disabled={disabled}
    >
      <Pencil className="h-3 w-3" aria-hidden="true" />
    </button>
  )
}

function D1Chevron({
  expanded,
  label,
  onClick,
}: {
  expanded: boolean
  label: string
  onClick: () => void
}) {
  return (
    <button
      type="button"
      className="tree-chevron"
      aria-expanded={expanded}
      aria-label={label}
      onClick={onClick}
    >
      <ChevronRight className="chev h-3.5 w-3.5" aria-hidden="true" />
    </button>
  )
}

function PendingStrip({
  draft,
  proposalValues,
  onOpenProposal,
}: {
  draft: SubjectDraftState
  proposalValues: Record<string, unknown>
  onOpenProposal?: () => void
}) {
  const focus = pendingFocusProposal(draft)
  if (!focus) return null
  const value = proposalValueFor(focus, proposalValues)
  const title = proposalTitle(focus, value)
  const active = focus.status === 'pending' || focus.status === 'stale'
  const accepted = focus.status === 'accepted'
  const declined = focus.status === 'declined'
  const activeCount = (draft.proposals ?? []).filter(
    (proposal) => proposal.status === 'pending' || proposal.status === 'stale',
  ).length
  const count = Math.max(activeCount, 1)
  return (
    <div
      className={`pending-strip${accepted ? ' accepted' : declined ? ' declined' : ''}`}
      data-testid="d1-pending-strip"
      data-draft-pending
      data-accepted-text={`Added to draft — ${title}`}
      data-declined-text="Proposal declined — draft unchanged"
    >
      <span className="red-dot" aria-hidden="true" />
      {active ? (
        <>
          <span className="grow">
            <b>
              {count} proposed change{count === 1 ? '' : 's'}
            </b>{' '}
            {count === 1 ? 'awaits' : 'await'} approval —{' '}
            <span data-draft-proposal-title>{title}</span>
          </span>
          {onOpenProposal ? (
            <button
              type="button"
              className="link"
              onClick={onOpenProposal}
            >
              Review
            </button>
          ) : (
            <span className="link">Review</span>
          )}
        </>
      ) : accepted ? (
        <span className="grow">
          Added to draft — <span data-draft-proposal-title>{title}</span>
        </span>
      ) : (
        <span className="grow">Proposal declined — draft unchanged</span>
      )}
    </div>
  )
}

function SubjectHeroCard({
  draft,
  localDoc,
  readCount,
  cadence,
  locked,
  neutralStart,
  onSaveDraft,
}: {
  draft: SubjectDraftState
  localDoc: SubjectDraftDocument
  readCount: number
  cadence: ReturnType<typeof normalizeStudyCadence>
  locked: boolean
  neutralStart: boolean
  onSaveDraft: (next: SubjectDraftDocument) => Promise<void>
}) {
  const subject = (localDoc.subject ?? {}) as AnyRecord
  const key = 'draft:subject'
  const editor = useCardEditor({
    key,
    target: { key, kind: 'draft', card: 'subject', container: 'subject' },
    locked,
    makeInitial: () => ({
      title: asText(subject.title),
      description: asText(subject.description),
    }),
    onCommit: async (form) => {
      const next = cloneDoc(localDoc)
      const nextSubject = { ...(next.subject as AnyRecord), title: form.title.trim(), description: form.description.trim() }
      next.subject = nextSubject as any
      await onSaveDraft(next)
    },
  })
  const { editing, form, setForm, controller, firstInputRef } = editor
  const grounded = Boolean(draft.grounding_ready) || readCount > 0
  const sessions = cadence.sessions_per_week
  const minutes = cadence.target_session_minutes
  return (
    <div
      className={`dcard d-hero d1-card${editing ? ' is-editing' : ''}`}
      data-dcard="subject"
      data-editable
      data-edit-scope
      data-testid="d1-subject-card"
    >
      <div className="dcard-head d1-hero-head">
        <span className="eyebrow d1-hero-eyebrow">Subject</span>
        {!editing && (
          <D1Pencil
            label="Edit Subject"
            onClick={editor.startEdit}
            disabled={locked || controller.saving}
          />
        )}
      </div>
      {editing && form ? (
        <div className="d1-edit-block" data-edit-only>
          <label className="inplace-field">
            <span className="inplace-field-head">Subject title</span>
            <input
              ref={firstInputRef as React.RefObject<HTMLInputElement>}
              className="inplace-input d1-title-input"
              type="text"
              aria-label="Subject title"
              value={form.title}
              disabled={controller.saving || locked}
              onChange={(event) => {
                controller.clearError()
                const value = event.target.value
                setForm((prev) => (prev ? { ...prev, title: value } : prev))
              }}
            />
          </label>
          <label className="inplace-field">
            <span className="inplace-field-head">Description</span>
            <textarea
              className="inplace-input"
              rows={2}
              aria-label="Description"
              value={form.description}
              disabled={controller.saving || locked}
              onChange={(event) => {
                controller.clearError()
                const value = event.target.value
                setForm((prev) => (prev ? { ...prev, description: value } : prev))
              }}
            />
          </label>
          <D1CardActions
            saving={controller.saving}
            locked={locked}
            error={controller.editError}
            onCancel={editor.cancel}
            onSave={() => void editor.save()}
          />
        </div>
      ) : (
        <>
          <div data-view-only>
            <h3 data-field="subject-title" data-draft-title>
              {asText(subject.title).trim() || 'Untitled Subject'}
            </h3>
            <p data-field="subject-description">
              {asText(subject.description).trim() || 'No description yet.'}
            </p>
          </div>
          <div className="meta" data-view-only>
            {neutralStart ? (
              <span className="pill pill-soft">{NEUTRAL_DRAFT_LABEL}</span>
            ) : (
              <span className={`pill ${grounded ? 'pill-success' : 'pill-soft'}`}>
                {grounded && <span className="dot-success" aria-hidden="true" />}
                {grounded
                  ? `Grounded · ${readCount} source${readCount === 1 ? '' : 's'} read`
                  : 'Needs grounded sources'}
              </span>
            )}
            <span className="pill pill-soft">
              {sessions}×/week · {minutes} min
            </span>
          </div>
        </>
      )}
    </div>
  )
}

function GoalCard({
  localDoc,
  locked,
  onSaveDraft,
  errors,
}: {
  localDoc: SubjectDraftDocument
  locked: boolean
  onSaveDraft: (next: SubjectDraftDocument) => Promise<void>
  errors: SubjectValidationError[]
}) {
  const subject = (localDoc.subject ?? {}) as AnyRecord
  const goal = (subject.goal ?? {}) as AnyRecord
  const normalizedGoal = normalizeMissionGoal(goal as SubjectGoal)
  const key = 'draft:goal'
  const editor = useCardEditor({
    key,
    target: { key, kind: 'draft', card: 'goal', container: 'goal' },
    locked,
    makeInitial: () => ({
      why: normalizedGoal.why || asText(goal.purpose),
      successLooksLike: missionTextareaValue(normalizedGoal.success_looks_like),
      constraints: missionTextareaValue(normalizedGoal.constraints),
      outOfScope: missionTextareaValue(normalizedGoal.out_of_scope),
      urgency: asText(goal.urgency) || 'medium',
      targetDepth: asText(goal.target_depth) || 'practical',
      targetDate: asText(goal.target_date),
    }),
    onCommit: async (form) => {
      const next = cloneDoc(localDoc)
      const nextSubject = (next.subject ?? {}) as AnyRecord
      const currentGoal = (nextSubject.goal ?? {}) as AnyRecord
      const why = form.why.trim()
      next.subject = {
        ...nextSubject,
        goal: {
          ...currentGoal,
          why,
          purpose: why,
          success_looks_like: parseMissionLines(form.successLooksLike),
          constraints: parseMissionLines(form.constraints),
          out_of_scope: parseMissionLines(form.outOfScope),
          urgency: form.urgency,
          target_depth: form.targetDepth,
          target_date: form.targetDate ? form.targetDate : null,
        },
      } as any
      await onSaveDraft(next)
    },
  })
  const { editing, form, setForm, controller, firstInputRef } = editor
  const urgency = asText(goal.urgency) || 'medium'
  const depth = asText(goal.target_depth) || 'practical'
  const targetDate = asText(goal.target_date).trim()
  const successLooksLike = normalizedGoal.success_looks_like
  const constraints = normalizedGoal.constraints
  const outOfScope = normalizedGoal.out_of_scope
  const cap = (value: string) => value.charAt(0).toUpperCase() + value.slice(1)
  return (
    <div
      className={`dcard d1-card${editing ? ' is-editing' : ''}`}
      data-dcard="goal"
      data-editable
      data-edit-scope
      data-testid="d1-goal-card"
    >
      <div className="dcard-head">
        <span className="eyebrow">Goal</span>
        {!editing && (
          <D1Pencil
            label="Edit Goal"
            onClick={editor.startEdit}
            disabled={locked || controller.saving}
          />
        )}
      </div>
      {editing && form ? (
        <div className="d1-edit-block" data-edit-only>
          <label className="inplace-field">
            <span className="inplace-field-head">Goal purpose (Why)</span>
            <textarea
              ref={firstInputRef as React.RefObject<HTMLTextAreaElement>}
              className="inplace-input"
              rows={2}
              aria-label="Goal purpose"
              value={form.why}
              disabled={controller.saving || locked}
              onChange={(event) => {
                controller.clearError()
                const value = event.target.value
                setForm((prev) => (prev ? { ...prev, why: value } : prev))
              }}
            />
          </label>
          <label className="inplace-field">
            <span className="inplace-field-head">Success looks like</span>
            <textarea
              className="inplace-input"
              rows={3}
              aria-label="Success looks like"
              value={form.successLooksLike}
              disabled={controller.saving || locked}
              onChange={(event) => {
                controller.clearError()
                const value = event.target.value
                setForm((prev) => (prev ? { ...prev, successLooksLike: value } : prev))
              }}
            />
          </label>
          <label className="inplace-field">
            <span className="inplace-field-head">Constraints</span>
            <textarea
              className="inplace-input"
              rows={2}
              aria-label="Constraints"
              value={form.constraints}
              disabled={controller.saving || locked}
              onChange={(event) => {
                controller.clearError()
                const value = event.target.value
                setForm((prev) => (prev ? { ...prev, constraints: value } : prev))
              }}
            />
          </label>
          <label className="inplace-field">
            <span className="inplace-field-head">Out of scope</span>
            <textarea
              className="inplace-input"
              rows={2}
              aria-label="Out of scope"
              value={form.outOfScope}
              disabled={controller.saving || locked}
              onChange={(event) => {
                controller.clearError()
                const value = event.target.value
                setForm((prev) => (prev ? { ...prev, outOfScope: value } : prev))
              }}
            />
          </label>
          <div className="d1-edit-grid">
            <label className="inplace-field">
              <span className="inplace-field-head">Urgency</span>
              <select
                className="inplace-input"
                aria-label="Urgency"
                value={form.urgency}
                disabled={controller.saving || locked}
                onChange={(event) => {
                  controller.clearError()
                  const value = event.target.value
                  setForm((prev) => (prev ? { ...prev, urgency: value } : prev))
                }}
              >
                <option value="low">low</option>
                <option value="medium">medium</option>
                <option value="high">high</option>
              </select>
            </label>
            <label className="inplace-field">
              <span className="inplace-field-head">Target depth</span>
              <select
                className="inplace-input"
                aria-label="Target depth"
                value={form.targetDepth}
                disabled={controller.saving || locked}
                onChange={(event) => {
                  controller.clearError()
                  const value = event.target.value
                  setForm((prev) => (prev ? { ...prev, targetDepth: value } : prev))
                }}
              >
                <option value="practical">practical</option>
                <option value="deep">deep</option>
                <option value="hobby">hobby</option>
              </select>
            </label>
            <label className="inplace-field span2">
              <span className="inplace-field-head">Target date</span>
              <input
                className="inplace-input"
                type="date"
                aria-label="Target date"
                value={form.targetDate}
                disabled={controller.saving || locked}
                onChange={(event) => {
                  controller.clearError()
                  const value = event.target.value
                  setForm((prev) => (prev ? { ...prev, targetDate: value } : prev))
                }}
              />
            </label>
          </div>
          <D1CardActions
            saving={controller.saving}
            locked={locked}
            error={controller.editError}
            onCancel={editor.cancel}
            onSave={() => void editor.save()}
          />
        </div>
      ) : (
        <div data-view-only>
          <p className="d-purpose" data-field="goal-purpose">
            {asText(goal.why || goal.purpose).trim() || 'No goal purpose set yet.'}
          </p>
          {(successLooksLike.length > 0 ||
            constraints.length > 0 ||
            outOfScope.length > 0) && (
            <div className="mt-2 space-y-1 text-xs text-ink-muted">
              {successLooksLike.length > 0 && (
                <div data-field="goal-success-looks-like">
                  <span className="font-medium text-ink-secondary">Success looks like</span>
                  <ul className="mt-0.5 list-disc space-y-0.5 pl-4">
                    {successLooksLike.map((item, index) => (
                      <li key={`success:${index}`}>{item}</li>
                    ))}
                  </ul>
                </div>
              )}
              {constraints.length > 0 && (
                <div data-field="goal-constraints">
                  <span className="font-medium text-ink-secondary">Constraints</span>
                  <ul className="mt-0.5 list-disc space-y-0.5 pl-4">
                    {constraints.map((item, index) => (
                      <li key={`constraint:${index}`}>{item}</li>
                    ))}
                  </ul>
                </div>
              )}
              {outOfScope.length > 0 && (
                <div data-field="goal-out-of-scope">
                  <span className="font-medium text-ink-secondary">Out of scope</span>
                  <ul className="mt-0.5 list-disc space-y-0.5 pl-4">
                    {outOfScope.map((item, index) => (
                      <li key={`out-of-scope:${index}`}>{item}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}
          <div className="chips">
            <span className="chip-tag warn">
              <span data-field="goal-urgency" data-format="cap">
                {cap(urgency)}
              </span>{' '}
              urgency
            </span>
            <span className="chip-tag">
              <span data-field="goal-depth" data-format="cap">
                {cap(depth)}
              </span>{' '}
              depth
            </span>
            <span
              className="chip-tag"
              data-field="goal-date"
              data-empty-label="No target date"
            >
              {targetDate || 'No target date'}
            </span>
          </div>
        </div>
      )}
      <InlineFieldErrors errors={errors} testId="draft-error-goal" />
    </div>
  )
}

function CadenceCard({
  localDoc,
  locked,
  onSaveDraft,
  errors,
}: {
  localDoc: SubjectDraftDocument
  locked: boolean
  onSaveDraft: (next: SubjectDraftDocument) => Promise<void>
  errors: SubjectValidationError[]
}) {
  const subject = (localDoc.subject ?? {}) as AnyRecord
  const cadence = normalizeStudyCadence({
    ...defaultStudyCadence(),
    ...((subject.cadence ?? {}) as AnyRecord),
  })
  const key = 'draft:cadence'
  const editor = useCardEditor({
    key,
    target: { key, kind: 'draft', card: 'cadence', container: 'cadence' },
    locked,
    makeInitial: () => ({
      sessions_per_week: String(cadence.sessions_per_week),
      target_session_minutes: String(cadence.target_session_minutes),
      days_between_nudges: String(cadence.days_between_nudges),
    }),
    onCommit: async (form) => {
      const next = cloneDoc(localDoc)
      const nextSubject = (next.subject ?? {}) as AnyRecord
      const currentCadence = {
        ...defaultStudyCadence(),
        ...((nextSubject.cadence ?? {}) as AnyRecord),
      }
      next.subject = {
        ...nextSubject,
        cadence: normalizeStudyCadence({
          ...currentCadence,
          sessions_per_week:
            Number(form.sessions_per_week) || currentCadence.sessions_per_week,
          target_session_minutes:
            Number(form.target_session_minutes) || currentCadence.target_session_minutes,
          days_between_nudges:
            Number(form.days_between_nudges) || currentCadence.days_between_nudges,
        } as any),
      } as any
      await onSaveDraft(next)
    },
  })
  const { editing, form, setForm, controller, firstInputRef } = editor
  return (
    <div
      className={`dcard d1-card${editing ? ' is-editing' : ''}`}
      data-dcard="cadence"
      data-editable
      data-edit-scope
      data-testid="d1-cadence-card"
    >
      <div className="dcard-head">
        <span className="eyebrow">Study cadence</span>
        {!editing && (
          <D1Pencil
            label="Edit Study cadence"
            onClick={editor.startEdit}
            disabled={locked || controller.saving}
          />
        )}
      </div>
      {editing && form ? (
        <div className="d1-edit-block" data-edit-only>
          <div className="d1-edit-grid three">
            <label className="inplace-field">
              <span className="inplace-field-head">Sessions / week</span>
              <input
                ref={firstInputRef as React.RefObject<HTMLInputElement>}
                className="inplace-input"
                type="number"
                min={1}
                aria-label="Sessions per week"
                value={form.sessions_per_week}
                disabled={controller.saving || locked}
                onChange={(event) => {
                  controller.clearError()
                  const value = event.target.value
                  setForm((prev) => (prev ? { ...prev, sessions_per_week: value } : prev))
                }}
              />
            </label>
            <label className="inplace-field">
              <span className="inplace-field-head">Minutes / session</span>
              <input
                className="inplace-input"
                type="number"
                min={1}
                aria-label="Session minutes"
                value={form.target_session_minutes}
                disabled={controller.saving || locked}
                onChange={(event) => {
                  controller.clearError()
                  const value = event.target.value
                  setForm((prev) =>
                    prev ? { ...prev, target_session_minutes: value } : prev,
                  )
                }}
              />
            </label>
            <label className="inplace-field">
              <span className="inplace-field-head">Nudge after days</span>
              <input
                className="inplace-input"
                type="number"
                min={1}
                aria-label="Nudge after days"
                value={form.days_between_nudges}
                disabled={controller.saving || locked}
                onChange={(event) => {
                  controller.clearError()
                  const value = event.target.value
                  setForm((prev) =>
                    prev ? { ...prev, days_between_nudges: value } : prev,
                  )
                }}
              />
            </label>
          </div>
          <D1CardActions
            saving={controller.saving}
            locked={locked}
            error={controller.editError}
            onCancel={editor.cancel}
            onSave={() => void editor.save()}
          />
        </div>
      ) : (
        <div className="stat-grid" data-view-only>
          <div className="stat-card">
            <div className="num">
              <span data-field="cadence-sessions">{cadence.sessions_per_week}</span>
              <span className="stat-suffix">×</span>
            </div>
            <div className="lbl">per week</div>
          </div>
          <div className="stat-card">
            <div className="num">
              <span data-field="cadence-minutes">{cadence.target_session_minutes}</span>
              <span className="stat-suffix"> min</span>
            </div>
            <div className="lbl">per session</div>
          </div>
          <div className="stat-card">
            <div className="num">
              <span data-field="cadence-nudge">{cadence.days_between_nudges}</span>
              <span className="stat-suffix"> days</span>
            </div>
            <div className="lbl">nudge after</div>
          </div>
        </div>
      )}
      <InlineFieldErrors errors={errors} testId="draft-error-cadence" />
    </div>
  )
}

interface MilestoneFormRow {
  id: string
  label: string
  description: string
  raw: AnyRecord
}

function MilestonesCard({
  localDoc,
  locked,
  onSaveDraft,
  errors,
}: {
  localDoc: SubjectDraftDocument
  locked: boolean
  onSaveDraft: (next: SubjectDraftDocument) => Promise<void>
  errors: SubjectValidationError[]
}) {
  const subject = (localDoc.subject ?? {}) as AnyRecord
  const milestones = Array.isArray(subject.milestones)
    ? (subject.milestones as AnyRecord[])
    : []
  const key = 'draft:milestones'
  const editor = useCardEditor({
    key,
    target: { key, kind: 'draft', card: 'milestones', container: 'milestones' },
    locked,
    makeInitial: () => ({
      rows: milestones.map((milestone, index) => ({
        id: asText(milestone.id) || `milestone-${index + 1}`,
        label: asText(milestone.label),
        description: asText(milestone.description),
        raw: { ...milestone },
      })),
    }),
    onCommit: async (form) => {
      const next = cloneDoc(localDoc)
      const nextSubject = (next.subject ?? {}) as AnyRecord
      next.subject = {
        ...nextSubject,
        milestones: (form.rows as unknown as MilestoneFormRow[]).map((row) => ({
          ...row.raw,
          id: row.id,
          label: row.label.trim(),
          description: row.description.trim(),
        })),
      } as any
      await onSaveDraft(next)
    },
  })
  const { editing, form, setForm, controller, firstInputRef } = editor
  return (
    <div
      className={`dcard d1-card${editing ? ' is-editing' : ''}`}
      data-dcard="milestones"
      data-editable
      data-edit-scope
      data-testid="d1-milestones-card"
    >
      <div className="dcard-head">
        <span className="eyebrow">Mastery milestones</span>
        {!editing && (
          <D1Pencil
            label="Edit Mastery milestones"
            onClick={editor.startEdit}
            disabled={locked || controller.saving}
          />
        )}
      </div>
      {editing && form ? (
        <div className="d1-edit-block" data-edit-only>
          {(form.rows as unknown as MilestoneFormRow[]).map((row, index) => (
            <div className="d1-ms-edit-row" key={`${row.id}-${index}`}>
              <span className="ms-dot">{index + 1}</span>
              <div className="d1-ms-fields">
                <label className="inplace-field">
                  <span className="inplace-field-head">Milestone {index + 1} label</span>
                  <input
                    ref={index === 0 ? (firstInputRef as React.RefObject<HTMLInputElement>) : undefined}
                    className="inplace-input"
                    type="text"
                    aria-label={`Milestone ${index + 1} label`}
                    value={row.label}
                    disabled={controller.saving || locked}
                    onChange={(event) => {
                      controller.clearError()
                      const value = event.target.value
                      setForm((prev) =>
                        prev
                          ? {
                              ...prev,
                              rows: (prev.rows as unknown as MilestoneFormRow[]).map((item, itemIndex) =>
                                itemIndex === index ? { ...item, label: value } : item,
                              ),
                            }
                          : prev,
                      )
                    }}
                  />
                </label>
                <label className="inplace-field">
                  <span className="inplace-field-head">Milestone {index + 1} description</span>
                  <input
                    className="inplace-input"
                    type="text"
                    aria-label={`Milestone ${index + 1} description`}
                    value={row.description}
                    disabled={controller.saving || locked}
                    onChange={(event) => {
                      controller.clearError()
                      const value = event.target.value
                      setForm((prev) =>
                        prev
                          ? {
                              ...prev,
                              rows: (prev.rows as unknown as MilestoneFormRow[]).map((item, itemIndex) =>
                                itemIndex === index
                                  ? { ...item, description: value }
                                  : item,
                              ),
                            }
                          : prev,
                      )
                    }}
                  />
                </label>
              </div>
            </div>
          ))}
          {(form.rows as unknown as MilestoneFormRow[]).length === 0 && (
            <p className="text-xs text-ink-subtle">No mastery milestones yet.</p>
          )}
          <D1CardActions
            saving={controller.saving}
            locked={locked}
            error={controller.editError}
            onCancel={editor.cancel}
            onSave={() => void editor.save()}
          />
        </div>
      ) : milestones.length === 0 ? (
        <p className="text-xs text-ink-subtle" data-view-only>
          No mastery milestones yet.
        </p>
      ) : (
        <div className="ms-list" data-view-only>
          {milestones.map((milestone, index) => (
            <div className="ms-row" key={`${asText(milestone.id)}-${index}`}>
              <span className="ms-dot">{index + 1}</span>
              <div className="ms-body">
                <b data-field={`ms${index + 1}-label`}>{asText(milestone.label)}</b>
                <span data-field={`ms${index + 1}-desc`}>{asText(milestone.description)}</span>
              </div>
            </div>
          ))}
        </div>
      )}
      <InlineFieldErrors errors={errors} testId="draft-error-milestones" />
    </div>
  )
}

function TopicTree({
  draft,
  localDoc,
  proposalValues,
  readOnly,
  mutationsDisabled,
  busy,
  onSaveDraft,
  onSaveProposal,
  errors,
}: {
  draft: SubjectDraftState
  localDoc: SubjectDraftDocument
  proposalValues: Record<string, unknown>
  readOnly: boolean
  mutationsDisabled: boolean
  busy: boolean
  onSaveDraft: (next: SubjectDraftDocument) => Promise<void>
  onSaveProposal?: (proposalId: string, value: unknown) => Promise<void>
  errors: SubjectValidationError[]
}) {
  const controller = useInPlaceEdit()
  const topics = useMemo(
    () => buildD1Topics(draft, localDoc, proposalValues),
    [draft, localDoc, proposalValues],
  )
  const [expandedTopics, setExpandedTopics] = useState<Record<string, boolean>>({})
  const [expandedSubtopics, setExpandedSubtopics] = useState<Record<string, boolean>>({})
  const [activeSubKey, setActiveSubKey] = useState<string | null>(null)

  const subtopicCount = topics.reduce((count, topic) => count + topic.subtopics.length, 0)

  const handleDraftDocForTopic = (topicNode: D1TopicNode, fields: { title: string; description: string }) => {
    const next = cloneDoc(localDoc)
    const existingIndex = (next.topics ?? []).findIndex((topic) => topic.id === topicNode.id)
    if (existingIndex < 0) return null
    next.topics = next.topics.map((topic, index) =>
      index === existingIndex
        ? { ...topic, title: fields.title.trim(), description: fields.description.trim() }
        : topic,
    )
    return next
  }

  const handleDraftDocForSubtopic = (
    topicNode: D1TopicNode,
    subtopicNode: D1SubtopicNode,
    fields: { title: string; description: string; outcomes: OutcomeEntry[] },
  ) => {
    const next = cloneDoc(localDoc)
    let changed = false
    next.topics = (next.topics ?? []).map((topic) => {
      if (topic.id !== topicNode.id) return topic
      return {
        ...topic,
        subtopics: (topic.subtopics ?? []).map((subtopic) => {
          if (subtopic.id !== subtopicNode.id) return subtopic
          changed = true
          const currentEntries = outcomeEntries(subtopic.outcomes)
          const keys = currentEntries.map((entry) => entry.key)
          const outcomes: Record<string, string> = {}
          fields.outcomes.forEach((entry, index) => {
            const key = keys[index] ?? entry.key ?? `o${index + 1}`
            outcomes[key] = entry.value
          })
          return {
            ...subtopic,
            title: fields.title.trim(),
            description: fields.description.trim(),
            outcomes,
          }
        }),
      }
    })
    return changed ? next : null
  }

  const commitTopic = (topicNode: D1TopicNode, form: { title: string; description: string }) => {
    const meta = topicNode.proposalMeta
    if (meta && meta.kind === 'topic' && meta.topicModel) {
      if (!onSaveProposal) throw new Error('Proposal editing is unavailable.')
      const sourceSubtopics = Array.isArray(meta.topicModel.raw.subtopics)
        ? (meta.topicModel.raw.subtopics as AnyRecord[])
        : []
      const nextSubtopics = sourceSubtopics.map((raw) => ({ ...raw }))
      if (nextSubtopics.length === 0) {
        nextSubtopics.push(
          ...topicNode.subtopics.map((subtopic) => ({
            ...(subtopic.proposalMeta?.topicModel?.raw.subtopics?.[
              subtopic.proposalMeta.subtopicIndex ?? 0
            ] as AnyRecord ?? {}),
            id: subtopic.id,
            title: subtopic.title,
            description: subtopic.description,
            outcomes: subtopic.outcomes ?? {},
          })),
        )
      }
      const nextTopic = {
        ...meta.topicModel.raw,
        title: form.title.trim(),
        description: form.description.trim(),
        subtopics: nextSubtopics,
      }
      return onSaveProposal(meta.proposal.id, wrapTopicValue(meta.topicModel, nextTopic))
    }
    const next = handleDraftDocForTopic(topicNode, form)
    if (!next) throw new Error('This Topic is no longer in the draft.')
    return onSaveDraft(next)
  }

  const commitSubtopic = (
    topicNode: D1TopicNode,
    subtopicNode: D1SubtopicNode,
    form: { title: string; description: string; outcomes: OutcomeEntry[] },
  ) => {
    const meta = subtopicNode.proposalMeta
    if (meta) {
      if (!onSaveProposal) throw new Error('Proposal editing is unavailable.')
      if (meta.kind === 'subtopic' && meta.subtopicModel) {
        const model = meta.subtopicModel
        const nextSubtopic = {
          ...model.raw,
          title: form.title.trim(),
          description: form.description.trim(),
          outcomes: buildOutcomes(
            model.rawOutcomes,
            form.outcomes.map((entry) => ({ key: entry.key, text: entry.value })),
          ),
        }
        return onSaveProposal(
          meta.proposal.id,
          model.arrayWrapped ? [nextSubtopic] : nextSubtopic,
        )
      }
      if (meta.kind === 'topic' && meta.topicModel) {
        const topicModel = meta.topicModel
        const index = meta.subtopicIndex ?? 0
        const targetModel = topicModel.subtopics.find((item) => item.index === index) ?? topicModel.subtopics[index]
        if (!targetModel) throw new Error('This Subtopic is no longer in the proposal.')
        const nextSubtopic = {
          ...targetModel.raw,
          title: form.title.trim(),
          description: form.description.trim(),
          outcomes: buildOutcomes(
            targetModel.rawOutcomes,
            form.outcomes.map((entry) => ({ key: entry.key, text: entry.value })),
          ),
        }
        const nextSubtopics = topicModel.subtopics.map((item) =>
          item.index === index ? nextSubtopic : item.raw,
        )
        const nextTopic = {
          ...topicModel.raw,
          subtopics: nextSubtopics,
        }
        return onSaveProposal(
          meta.proposal.id,
          wrapTopicValue(topicModel, nextTopic),
        )
      }
    }
    const next = handleDraftDocForSubtopic(topicNode, subtopicNode, form)
    if (!next) throw new Error('This Subtopic is no longer in the draft.')
    return onSaveDraft(next)
  }

  const toggleSubtopic = (subtopicNode: D1SubtopicNode) => {
    const key = `draft:subtopic:${subtopicNode.nodeKey}`
    const nodeExpanded = isSubtopicExpanded(subtopicNode)
    if (controller.editingKey === key) controller.cancelEdit(key)
    if (activeSubKey === key) setActiveSubKey(null)
    setExpandedSubtopics((prev) => ({
      ...prev,
      [subtopicNode.nodeKey]: !nodeExpanded,
    }))
  }

  const isSubtopicExpanded = (subtopicNode: D1SubtopicNode) =>
    expandedSubtopics[subtopicNode.nodeKey] ??
    (subtopicNode.state === 'pending' || activeSubKey === subtopicNode.nodeKey)

  return (
    <div
      className="dcard d1-card d-topics"
      data-dcard="topics"
      data-testid="d1-topics-card"
    >
      <div className="dcard-head">
        <span className="eyebrow">Topics · {topics.length}</span>
        <span className="pill pill-soft d1-subtopic-count">
          {subtopicCount} subtopic{subtopicCount === 1 ? '' : 's'}
        </span>
      </div>
      {topics.length === 0 && (
        <p className="text-xs text-ink-subtle">No topics yet.</p>
      )}
      {topics.map((topicNode, topicIndex) => {
        const topicExpanded = expandedTopics[topicNode.nodeKey] ?? true
        return (
          <div
            key={topicNode.nodeKey}
            className={`d1-topic-block${topicNode.state ? ` ${topicNode.state}` : ''}`}
            data-topic-index={topicIndex}
          >
            <div
              className={`topic-scope${topicNode.state ? ` ${topicNode.state}` : ''}`}
              data-editable
              data-edit-scope
              data-draft-proposal-item={topicNode.state ? 'true' : undefined}
            >
              <TopicHeader
                topicNode={topicNode}
                expanded={topicExpanded}
                onToggle={() => {
                  const key = `draft:topic:${topicNode.nodeKey}`
                  if (controller.editingKey === key) controller.cancelEdit(key)
                  setExpandedTopics((prev) => ({
                    ...prev,
                    [topicNode.nodeKey]: !topicExpanded,
                  }))
                }}
                onEditStart={() =>
                  setExpandedTopics((prev) => ({ ...prev, [topicNode.nodeKey]: true }))
                }
                locked={
                  readOnly ||
                  (mutationsDisabled && !topicNode.proposalMeta) ||
                  (!topicNode.fromDraft && !topicNode.proposalMeta)
                }
                busy={busy}
                onCommit={(form) => commitTopic(topicNode, form)}
              />
              {topicExpanded && (
                <div className="topic-subtopics">
                  {topicNode.subtopics.map((subtopicNode) => {
                    const expanded = isSubtopicExpanded(subtopicNode)
                    return (
                      <SubtopicGroup
                        key={subtopicNode.nodeKey}
                        subtopicNode={subtopicNode}
                        expanded={expanded}
                        onToggle={() => toggleSubtopic(subtopicNode)}
                        locked={
                          readOnly ||
                          (mutationsDisabled && !subtopicNode.proposalMeta) ||
                          (!subtopicNode.fromDraft && !subtopicNode.proposalMeta)
                        }
                        busy={busy}
                        onEditStart={() => {
                          setExpandedSubtopics((prev) => ({
                            ...prev,
                            [subtopicNode.nodeKey]: true,
                          }))
                          setActiveSubKey(subtopicNode.nodeKey)
                        }}
                        onEditEnd={() => {
                          if (activeSubKey === subtopicNode.nodeKey) setActiveSubKey(null)
                        }}
                        onCommit={(form) => commitSubtopic(topicNode, subtopicNode, form)}
                      />
                    )
                  })}
                  {topicNode.subtopics.length === 0 && (
                    <p className="px-1 py-1 text-[11px] text-ink-faint">No subtopics yet.</p>
                  )}
                </div>
              )}
            </div>
          </div>
        )
      })}
      <InlineFieldErrors errors={errors} testId="draft-error-topics" />
      <InlineFieldErrors errors={errors} testId="draft-error-outcomes" />
    </div>
  )
}

function TopicHeader({
  topicNode,
  expanded,
  onToggle,
  onEditStart,
  locked,
  busy,
  onCommit,
}: {
  topicNode: D1TopicNode
  expanded: boolean
  onToggle: () => void
  onEditStart: () => void
  locked: boolean
  busy: boolean
  onCommit: (form: { title: string; description: string }) => Promise<void>
}) {
  const key = `draft:topic:${topicNode.nodeKey}`
  const target: InPlaceEditTarget = topicNode.proposalMeta
    ? {
        key,
        kind: 'draft',
        card: 'proposed-topic',
        proposalId: topicNode.proposalMeta.proposal.id,
        container: 'topic',
      }
    : { key, kind: 'draft', card: 'topic', container: 'topic' }
  const editor = useCardEditor({
    key,
    target,
    locked,
    makeInitial: () => ({
      title: topicNode.title ?? '',
      description: topicNode.description ?? '',
    }),
    onStart: onEditStart,
    onCommit: async (form) => {
      await onCommit({ title: form.title, description: form.description })
    },
  })
  const { editing, form, setForm, controller, firstInputRef } = editor
  return (
    <div className={`d1-topic-wrap${editing ? ' is-editing' : ''}`}>
      <div className="topic-line">
        <D1Chevron
          expanded={expanded}
          label={`Toggle topic ${topicNode.title}`}
          onClick={onToggle}
        />
        <div className="topic-line-main">
          {editing && form ? (
            <label className="inplace-field" data-edit-only>
              <span className="inplace-field-head">Topic title</span>
              <input
                ref={firstInputRef as React.RefObject<HTMLInputElement>}
                className="inplace-input d1-topic-input"
                type="text"
                aria-label="Topic title"
                value={form.title}
                disabled={controller.saving || locked}
                onChange={(event) => {
                  controller.clearError()
                  const value = event.target.value
                  setForm((prev) => (prev ? { ...prev, title: value } : prev))
                }}
              />
            </label>
          ) : (
            <div data-view-only>
              <span
                className="topic-name"
                data-field="topic-title"
                {...(topicNode.state === 'pending' ? { 'data-draft-proposal-title': '' } : {})}
              >
                {topicNode.title || 'Untitled topic'}
              </span>
              {topicNode.state === 'pending' && (
                <span
                  className="pill pill-pending d1-inline-pill"
                  data-view-only
                  data-draft-item-pill
                >
                  Proposed
                </span>
              )}
              {topicNode.state === 'accepted' && (
                <span
                  className="pill pill-success d1-inline-pill"
                  data-view-only
                  data-draft-item-pill
                >
                  Added
                </span>
              )}
            </div>
          )}
        </div>
        {!editing && (
          <D1Pencil
            label={`Edit topic ${topicNode.title}`}
            onClick={editor.startEdit}
            disabled={locked || busy || controller.saving}
          />
        )}
      </div>
      {editing && form ? (
        <div className="d1-edit-block" data-edit-only>
          <label className="inplace-field">
            <span className="inplace-field-head">Topic description</span>
            <textarea
              className="inplace-input"
              rows={2}
              aria-label="Topic description"
              value={form.description}
              disabled={controller.saving || locked}
              onChange={(event) => {
                controller.clearError()
                const value = event.target.value
                setForm((prev) => (prev ? { ...prev, description: value } : prev))
              }}
            />
          </label>
          <D1CardActions
            saving={controller.saving}
            locked={locked}
            error={controller.editError}
            onCancel={editor.cancel}
            onSave={() => void editor.save()}
          />
        </div>
      ) : (
        <div data-view-only>
          <p className="topic-desc" data-field="topic-description">
            {topicNode.description || 'No topic description yet.'}
          </p>
        </div>
      )}
    </div>
  )
}

function SubtopicGroup({
  subtopicNode,
  expanded,
  onToggle,
  locked,
  busy,
  onEditStart,
  onEditEnd,
  onCommit,
}: {
  subtopicNode: D1SubtopicNode
  expanded: boolean
  onToggle: () => void
  locked: boolean
  busy: boolean
  onEditStart: () => void
  onEditEnd: () => void
  onCommit: (form: {
    title: string
    description: string
    outcomes: OutcomeEntry[]
  }) => Promise<void>
}) {
  const key = `draft:subtopic:${subtopicNode.nodeKey}`
  const target: InPlaceEditTarget = subtopicNode.proposalMeta
    ? {
        key,
        kind: 'draft',
        card:
          subtopicNode.proposalMeta.kind === 'topic'
            ? 'proposed-topic-subtopic'
            : 'proposed-subtopic',
        proposalId: subtopicNode.proposalMeta.proposal.id,
        container: 'subtopic',
        subtopicId: subtopicNode.id,
      }
    : {
        key,
        kind: 'draft',
        card: 'subtopic',
        container: 'subtopic',
        subtopicId: subtopicNode.id,
      }
  const editor = useCardEditor({
    key,
    target,
    locked,
    makeInitial: () => ({
      title: subtopicNode.title ?? '',
      description: subtopicNode.description ?? '',
      outcomes: outcomeEntries(subtopicNode.outcomes ?? EMPTY_OUTCOMES),
    }),
    onStart: onEditStart,
    onCommit: async (form) => {
      await onCommit({
        title: form.title,
        description: form.description,
        outcomes: form.outcomes as unknown as OutcomeEntry[],
      })
    },
  })
  const { editing, form, setForm, controller, firstInputRef } = editor
  useEffect(() => {
    if (!editing) onEditEnd()
  }, [editing, onEditEnd])
  const outcomeList = form
    ? (form.outcomes as unknown as OutcomeEntry[])
    : outcomeEntries(subtopicNode.outcomes ?? EMPTY_OUTCOMES)
  return (
    <div
      className={`subtopic-group${subtopicNode.state === 'pending' ? ' proposed' : ''}${
        subtopicNode.state === 'accepted' ? ' accepted' : ''
      }${editing ? ' is-editing' : ''}`}
      data-subtopic-group
      data-editable
      data-edit-scope
      data-draft-proposal-item={subtopicNode.state ? 'true' : undefined}
      data-testid="d1-subtopic-group"
      data-subtopic-id={subtopicNode.id}
    >
      <div className="subtopic-row">
        <D1Chevron
          expanded={expanded}
          label={`Toggle subtopic ${subtopicNode.title}`}
          onClick={onToggle}
        />
        <div className="subtopic-row-main">
          {editing && form ? (
            <label className="inplace-field subtopic-row-edit" data-edit-only>
              <span className="inplace-field-head">Subtopic title</span>
              <input
                ref={firstInputRef as React.RefObject<HTMLInputElement>}
                className="inplace-input p2-input-sub"
                type="text"
                aria-label="Subtopic title"
                value={form.title}
                disabled={controller.saving || locked}
                onChange={(event) => {
                  controller.clearError()
                  const value = event.target.value
                  setForm((prev) => (prev ? { ...prev, title: value } : prev))
                }}
              />
            </label>
          ) : (
            <div data-view-only>
              <span
                className="subtopic-name"
                data-field={`${subtopicNode.nodeKey}-title`}
                {...(subtopicNode.state === 'pending'
                  ? { 'data-draft-proposal-title': '' }
                  : {})}
              >
                {subtopicNode.title || 'Untitled subtopic'}
              </span>
              {subtopicNode.tier && (
                <span className="subtopic-meta">
                  {subtopicNode.tier.charAt(0).toUpperCase() + subtopicNode.tier.slice(1)}
                </span>
              )}
            </div>
          )}
        </div>
        {!editing && subtopicNode.state === 'pending' && (
          <span
            className="pill pill-pending d1-subtopic-pill"
            data-view-only
            data-draft-item-pill
          >
            Proposed
          </span>
        )}
        {!editing && subtopicNode.state === 'accepted' && (
          <span
            className="pill pill-success d1-subtopic-pill"
            data-view-only
            data-draft-item-pill
          >
            Added
          </span>
        )}
        {!editing && (
          <D1Pencil
            label={`Edit ${subtopicNode.title}`}
            onClick={editor.startEdit}
            disabled={locked || busy || controller.saving}
          />
        )}
      </div>
      {expanded && (
        <div className="subtopic-panel" data-subtopic-panel>
          {editing && form ? (
            <div className="d1-edit-block" data-edit-only>
              <label className="inplace-field">
                <span className="inplace-field-head">Subtopic description</span>
                <textarea
                  className="inplace-input"
                  rows={2}
                  aria-label="Subtopic description"
                  value={form.description}
                  disabled={controller.saving || locked}
                  onChange={(event) => {
                    controller.clearError()
                    const value = event.target.value
                    setForm((prev) => (prev ? { ...prev, description: value } : prev))
                  }}
                />
              </label>
              {outcomeList.map((outcome, index) => (
                <label className="inplace-field" key={`${outcome.key}-${index}`}>
                  <span className="inplace-field-head">Intended outcome {index + 1}</span>
                  <textarea
                    className="inplace-input"
                    rows={2}
                    aria-label={`Intended outcome ${index + 1}`}
                    value={outcome.value}
                    disabled={controller.saving || locked}
                    onChange={(event) => {
                      controller.clearError()
                      const value = event.target.value
                      setForm((prev) =>
                        prev
                          ? {
                              ...prev,
                              outcomes: (prev.outcomes as unknown as OutcomeEntry[]).map(
                                (entry, entryIndex) =>
                                  entryIndex === index ? { ...entry, value } : entry,
                              ),
                            }
                          : prev,
                      )
                    }}
                  />
                </label>
              ))}
              <D1CardActions
                saving={controller.saving}
                locked={locked}
                error={controller.editError}
                onCancel={editor.cancel}
                onSave={() => void editor.save()}
              />
            </div>
          ) : (
            <div data-view-only>
              <p
                className="subtopic-desc"
                data-field={`${subtopicNode.nodeKey}-description`}
              >
                {subtopicNode.description || 'No description yet.'}
              </p>
              <div className="p2-learn-head">What you will learn</div>
              <ul className="subtopic-outcomes">
                {outcomeList.map((outcome, index) => (
                  <li key={`${outcome.key}-${index}`}>
                    <span className="tick-mini" aria-hidden="true">
                      ✓
                    </span>
                    <span data-field={`${subtopicNode.nodeKey}-out${index + 1}`}>
                      {outcome.value}
                    </span>
                  </li>
                ))}
                {outcomeList.length === 0 && (
                  <li className="text-ink-faint">No intended outcomes yet.</li>
                )}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function SourcesCard({
  draft,
  localDoc,
  readRows,
  rows,
  locked,
  busy,
  neutralStart,
  onSaveDraft,
  errors,
}: {
  draft: SubjectDraftState
  localDoc: SubjectDraftDocument
  readRows: SourceRow[]
  rows: SourceRow[]
  locked: boolean
  busy: boolean
  neutralStart: boolean
  onSaveDraft: (next: SubjectDraftDocument) => Promise<void>
  errors: SubjectValidationError[]
}) {
  const controller = useInPlaceEdit()
  const [expanded, setExpanded] = useState(false)
  const key = 'draft:sources'
  const editor = useCardEditor({
    key,
    target: { key, kind: 'draft', card: 'sources', container: 'sources' },
    locked,
    makeInitial: () => ({
      rows: rows.map((row) => ({
        ...row,
        initial: { ...row.initial },
      })),
    }),
    onStart: () => setExpanded(true),
    onCommit: async (form) => {
      const next = cloneDoc(localDoc)
      const formRows = form.rows as unknown as SourceRow[]
      const draftSources = localDoc.sources ?? []
      const nextSources: CandidateSource[] = draftSources.map((source, index) => {
        const row = formRows.find((item) => item.sourceIndex === index)
        if (!row) return source
        const id = row.id.trim()
        const url = row.url.trim() || null
        const identityChanged =
          id !== row.initial.id || row.url.trim() !== row.initial.url
        if (!identityChanged) {
          return {
            ...source,
            title: row.title.trim(),
            id,
            url,
          }
        }
        // Source read/provenance metadata belongs to the previous identity and
        // location. Let the backend derive it from matched read evidence.
        const {
          read: _read,
          provenance: _provenance,
          local_path: _localPath,
          snippet: _snippet,
          kind: _kind,
          ...rest
        } = source
        return {
          ...rest,
          id,
          title: row.title.trim(),
          url,
        }
      })
      for (const row of formRows) {
        if (row.sourceIndex >= 0) continue
        const changed =
          row.title.trim() !== row.initial.title ||
          row.id.trim() !== row.initial.id ||
          row.url.trim() !== row.initial.url
        if (changed) {
          nextSources.push({
            id: row.id.trim(),
            title: row.title.trim(),
            url: row.url.trim() || null,
          })
        }
      }
      next.sources = nextSources
      await onSaveDraft(next)
    },
  })
  const { editing, form, setForm, firstInputRef } = editor
  const editingRows = form ? (form.rows as unknown as SourceRow[]) : []
  const readCount = readRows.length
  const names = readRows
    .map((row) => row.title || row.id)
    .filter(Boolean)
    .join(' · ')
  const toggle = () => {
    if (controller.editingKey === key) controller.cancelEdit(key)
    setExpanded((prev) => !prev)
  }
  return (
    <div
      className={`dcard d1-card d-source-card${editing ? ' is-editing' : ''}`}
      data-dcard="sources"
      data-editable
      data-edit-scope
      data-testid={draft.mode === 'edit' || draft.edit_id ? 'subject-edit-read-sources' : 'subject-draft-read-sources'}
    >
      <div className="sources-head">
        <button
          type="button"
          className="sources-toggle"
          data-action="toggle-sources"
          aria-expanded={expanded}
          aria-label="Toggle grounded sources"
          onClick={toggle}
        >
          {!neutralStart && (
            <span className="sources-check" aria-hidden="true">
              ✓
            </span>
          )}
          <span className="sources-toggle-main">
            {neutralStart ? (
              <>
                <b>No read sources yet</b>
                <span className="names">Start the conversation to research sources.</span>
              </>
            ) : (
              <>
                <b>
                  Grounded in {readCount} read source{readCount === 1 ? '' : 's'}
                </b>
                {names && <span className="names">{names}</span>}
              </>
            )}
          </span>
          <ChevronRight className="chev h-3.5 w-3.5" aria-hidden="true" />
        </button>
        {!editing && (
          <D1Pencil
            label="Edit grounded sources"
            onClick={editor.startEdit}
            disabled={locked || busy || controller.saving}
          />
        )}
      </div>
      {expanded && (
        <div className="sources-details" data-sources-details>
          {editing && form ? (
            <div className="sources-edit-list" data-edit-only>
              {editingRows.map((row, index) => (
                <div className="d1-source-edit-card" key={row.key}>
                  <div className="d1-source-edit-head">
                    <span className="chip chip-success">{row.read ? 'Read' : 'Offered link'}</span>
                    <span>Source {index + 1}</span>
                  </div>
                  <label className="inplace-field">
                    <span className="inplace-field-head">Source {index + 1} title</span>
                    <input
                      ref={
                        index === 0
                          ? (firstInputRef as React.RefObject<HTMLInputElement>)
                          : undefined
                      }
                      className="inplace-input"
                      type="text"
                      aria-label={`Source ${index + 1} title`}
                      value={row.title}
                      disabled={controller.saving || locked}
                      onChange={(event) => {
                        controller.clearError()
                        const value = event.target.value
                        setForm((prev) =>
                          prev
                            ? {
                                ...prev,
                                rows: (prev.rows as unknown as SourceRow[]).map((item, itemIndex) =>
                                  itemIndex === index ? { ...item, title: value } : item,
                                ),
                              }
                            : prev,
                        )
                      }}
                    />
                  </label>
                  <div className="d1-source-edit-grid">
                    <label className="inplace-field">
                      <span className="inplace-field-head">Source {index + 1} ID</span>
                      <input
                        className="inplace-input mono"
                        type="text"
                        aria-label={`Source ${index + 1} ID`}
                        value={row.id}
                        disabled={controller.saving || locked}
                        onChange={(event) => {
                          controller.clearError()
                          const value = event.target.value
                          setForm((prev) =>
                            prev
                              ? {
                                  ...prev,
                                  rows: (prev.rows as unknown as SourceRow[]).map(
                                    (item, itemIndex) =>
                                      itemIndex === index ? { ...item, id: value } : item,
                                  ),
                                }
                              : prev,
                          )
                        }}
                      />
                    </label>
                    <label className="inplace-field">
                      <span className="inplace-field-head">Source {index + 1} URL</span>
                      <input
                        className="inplace-input mono"
                        type="text"
                        aria-label={`Source ${index + 1} URL`}
                        value={row.url}
                        disabled={controller.saving || locked}
                        onChange={(event) => {
                          controller.clearError()
                          const value = event.target.value
                          setForm((prev) =>
                            prev
                              ? {
                                  ...prev,
                                  rows: (prev.rows as unknown as SourceRow[]).map(
                                    (item, itemIndex) =>
                                      itemIndex === index ? { ...item, url: value } : item,
                                  ),
                                }
                              : prev,
                          )
                        }}
                      />
                    </label>
                  </div>
                </div>
              ))}
              <D1CardActions
                saving={controller.saving}
                locked={locked}
                error={controller.editError}
                onCancel={editor.cancel}
                onSave={() => void editor.save()}
              />
            </div>
          ) : (
            <div className="sources-view-list" data-view-only>
              {rows.length === 0 && (
                <p className="text-xs text-ink-subtle">No sources attached yet.</p>
              )}
              {rows.map((row, index) => {
                const href = safeHttpUrl(row.url)
                return (
                  <div className="d1-source-row" key={row.key}>
                    <span className={`chip ${row.read ? 'chip-success' : 'chip-warning'}`}>
                      {row.read ? 'Read' : 'Offered link'}
                    </span>
                    <div className="d1-source-main">
                      <b data-field={`source${index + 1}-title`}>
                        {row.title || row.id || 'Untitled source'}
                      </b>{' '}
                      <span className="mono" data-field={`source${index + 1}-id`}>
                        {row.id}
                      </span>
                      {href && (
                        <a
                          className="source-url mono"
                          href={href}
                          target="_blank"
                          rel="noreferrer"
                          data-field={`source${index + 1}-url`}
                        >
                          {href}
                        </a>
                      )}
                      {row.excerpt && <p className="read-excerpt">{row.excerpt}</p>}
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </div>
      )}
      <InlineFieldErrors errors={errors} testId="draft-error-sources" />
    </div>
  )
}

function sourceLocationsCompatible(
  left: { url?: unknown; local_path?: unknown },
  right: { url?: unknown; local_path?: unknown },
): boolean {
  for (const key of ['url', 'local_path'] as const) {
    const leftValue = asText(left[key]).trim()
    const rightValue = asText(right[key]).trim()
    if (leftValue && rightValue && leftValue !== rightValue) return false
  }
  const leftUrl = asText(left.url).trim()
  const rightUrl = asText(right.url).trim()
  const leftPath = asText(left.local_path).trim()
  const rightPath = asText(right.local_path).trim()
  if (leftUrl && !rightUrl && rightPath) return false
  if (rightUrl && !leftUrl && leftPath) return false
  if (leftPath && !rightPath && rightUrl) return false
  if (rightPath && !leftPath && leftUrl) return false
  return true
}

function buildSourceRows(
  draft: SubjectDraftState,
  localDoc: SubjectDraftDocument,
): { rows: SourceRow[]; readRows: SourceRow[] } {
  const readSources = draft.read_sources ?? []
  const readByKey = new Map<string, (typeof readSources)[number]>()
  for (const read of readSources) {
    const sid = asText(read.source_id || read.id).trim()
    if (sid) readByKey.set(sid, read)
  }
  const rows: SourceRow[] = []
  const seen = new Set<string>()
  const draftSources = localDoc.sources ?? []
  draftSources.forEach((source, index) => {
    const id = asText(source.id)
    const url = asText(source.url).trim()
    const matchedRead = id && readByKey.has(id)
      ? sourceLocationsCompatible(source, readByKey.get(id)!) && readByKey.get(id)
      : url
        ? readSources.find(
            (entry) =>
              asText(entry.url).trim() === url &&
              sourceLocationsCompatible(source, entry),
          )
        : undefined
    const read = matchedRead || undefined
    const isRead = Boolean(source.read) || Boolean(read)
    seen.add(id)
    rows.push({
      key: `draft-source-${index}-${id}`,
      sourceIndex: index,
      id,
      title: asText(source.title) || asText(read?.title),
      url: asText(source.url ?? read?.url),
      read: isRead,
      excerpt: asText(read?.excerpt ?? source.snippet),
      inDraft: true,
      initial: {
        id,
        title: asText(source.title) || asText(read?.title),
        url: asText(source.url ?? read?.url),
      },
    })
  })
  readSources.forEach((read, index) => {
    const id = asText(read.source_id || read.id).trim()
    if (!id || seen.has(id)) return
    seen.add(id)
    rows.push({
      key: `read-source-${index}-${id}`,
      sourceIndex: -1,
      id,
      title: asText(read.title) || id,
      url: asText(read.url),
      read: true,
      excerpt: asText(read.excerpt),
      inDraft: false,
      initial: {
        id,
        title: asText(read.title) || id,
        url: asText(read.url),
      },
    })
  })
  return { rows, readRows: rows.filter((row) => row.read) }
}

export function SubjectDraftSidebar({
  draft,
  localDoc,
  mode = 'create',
  busy = false,
  readOnly = false,
  mutationsDisabled = false,
  fieldErrors = [],
  proposalValues = {},
  onSaveDraft,
  onSaveProposal,
  extraTop,
  extraBottom,
  onOpenProposal,
}: SubjectDraftSidebarProps) {
  const subject = (localDoc.subject ?? {}) as AnyRecord
  const cadence = normalizeStudyCadence({
    ...defaultStudyCadence(),
    ...((subject.cadence ?? {}) as AnyRecord),
  })
  const { rows, readRows } = useMemo(
    () => buildSourceRows(draft, localDoc),
    [draft, localDoc],
  )
  const neutralStart = mode !== 'edit' && isUntouchedNewSubjectDraft(draft, localDoc)
  const readIds = readRows.map((row) => row.id).filter(Boolean)
  const subjectId = asText(subject.id) || asText(draft.subject_id) || '—'
  const formErrors = fieldErrors.filter(
    (error) => !String(error.field || '').startsWith('proposal'),
  )
  const unmatchedErrors = formErrors.filter(
    (error) => !validationSectionForField(error.field),
  )
  const sectionErrors = (section: string) =>
    formErrors.filter((error) => validationSectionForField(error.field) === section)
  const locked = readOnly || mutationsDisabled
  const acceptedNeedingReview = (draft.proposals ?? []).filter(
    (proposal) => proposal.status === 'accepted' && proposal.needs_review,
  )
  const pendingLocked = mode === 'edit' && mutationsDisabled && !readOnly

  return (
    <div className="d1-body" data-testid="subject-draft-sidebar" data-d1-body>
      {extraTop}
      <PendingStrip
        draft={draft}
        proposalValues={proposalValues}
        onOpenProposal={onOpenProposal}
      />
      {pendingLocked && (
        <div
          role="status"
          data-testid="subject-edit-pending-lock"
          className="space-y-1 rounded-lg border border-warning-line-strong bg-warning-soft px-3 py-2.5 text-xs leading-relaxed text-warning-text-darkest"
        >
          <p className="font-semibold">Draft editing is paused while a proposal is pending.</p>
          <p>
            Resolve the pending proposal in Chat first: edit its value, accept or decline it, or
            keep discussing it. Field edits resume afterward.
          </p>
        </div>
      )}
      {unmatchedErrors.length > 0 && (
        <InlineFieldErrors errors={unmatchedErrors} testId="draft-error-general" marker="draft" />
      )}
      {acceptedNeedingReview.length > 0 && (
        <div
          role="status"
          data-testid={mode === 'edit' ? 'subject-edit-rereview' : 'subject-draft-rereview'}
          className="space-y-1 rounded-lg border border-warning-line-strong bg-warning-soft px-3 py-2.5 text-xs text-warning-text-darkest"
        >
          <p className="font-semibold">Accepted choices marked for re-review</p>
          <ul className="list-disc space-y-0.5 pl-4">
            {acceptedNeedingReview.map((proposal) => (
              <li key={proposal.id} className="break-words [overflow-wrap:anywhere]">
                {proposal.section}: {proposal.review_reason || 'Goal/scope changed.'}
              </li>
            ))}
          </ul>
        </div>
      )}
      <SubjectHeroCard
        draft={draft}
        localDoc={localDoc}
        readCount={readRows.length}
        cadence={cadence}
        locked={locked}
        neutralStart={neutralStart}
        onSaveDraft={onSaveDraft}
      />
      <GoalCard
        localDoc={localDoc}
        locked={locked}
        onSaveDraft={onSaveDraft}
        errors={sectionErrors('goal')}
      />
      <CadenceCard
        localDoc={localDoc}
        locked={locked}
        onSaveDraft={onSaveDraft}
        errors={sectionErrors('cadence')}
      />
      <MilestonesCard
        localDoc={localDoc}
        locked={locked}
        onSaveDraft={onSaveDraft}
        errors={sectionErrors('milestones')}
      />
      <TopicTree
        draft={draft}
        localDoc={localDoc}
        proposalValues={proposalValues}
        readOnly={readOnly}
        mutationsDisabled={mutationsDisabled}
        busy={busy}
        onSaveDraft={onSaveDraft}
        onSaveProposal={onSaveProposal}
        errors={[...sectionErrors('topics'), ...sectionErrors('outcomes')]}
      />
      <SourcesCard
        draft={draft}
        localDoc={localDoc}
        readRows={readRows}
        rows={rows}
        locked={locked}
        busy={busy}
        neutralStart={neutralStart}
        onSaveDraft={onSaveDraft}
        errors={sectionErrors('sources')}
      />
      {extraBottom}
      <details className="d1-tech-details" data-testid="d1-technical-details">
        <summary>Technical details — Subject ID, source IDs</summary>
        <div className="d1-tech-body">
          <div>
            <span>Subject ID</span>
            <span className="mono">{subjectId}</span>
          </div>
          <div>
            <span>Read source IDs</span>
            <span className="mono">{readIds.length > 0 ? readIds.join(' · ') : '—'}</span>
          </div>
        </div>
      </details>
    </div>
  )
}

export type { OutcomeEntry }
