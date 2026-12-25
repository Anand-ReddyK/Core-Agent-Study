import { useEffect, useRef, useState } from 'react'
import { BookOpen, Folder, Pencil } from 'lucide-react'
import type { SubjectDraftProposal, SubjectDraftState } from '../../api/runtimeTypes'
import { useInPlaceEdit } from './InPlaceEditController'

type AnyRecord = Record<string, any>

export interface P2OutcomeDraft {
  key: string
  text: string
}

export interface P2SubtopicModel {
  title: string
  description: string
  outcomes: P2OutcomeDraft[]
  whyNow: string
  raw: AnyRecord
  rawOutcomes: unknown
  arrayWrapped: boolean
}

export interface P2TopicModel {
  title: string
  description: string
  whyNow: string
  raw: AnyRecord
  arrayWrapped: boolean
  wrapperRecord: AnyRecord | null
  subtopics: Array<P2SubtopicModel & { id?: string; index: number }>
}

function asRecord(value: unknown): AnyRecord {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as AnyRecord)
    : {}
}

function asText(value: unknown): string {
  if (value === null || value === undefined) return ''
  return String(value).trim()
}

function unwrapSingle(
  value: unknown,
): {
  item: AnyRecord
  arrayWrapped: boolean
  wrapperRecord: AnyRecord | null
} {
  if (Array.isArray(value)) {
    return { item: asRecord(value[0]), arrayWrapped: true, wrapperRecord: null }
  }
  const record = asRecord(value)
  if (Array.isArray(record.topics)) {
    return {
      item: asRecord(record.topics[0]),
      arrayWrapped: false,
      wrapperRecord: record,
    }
  }
  return { item: record, arrayWrapped: false, wrapperRecord: null }
}

function extractOutcomes(outcomes: unknown): P2OutcomeDraft[] {
  if (Array.isArray(outcomes)) {
    return outcomes.map((value, index) => ({
      key: `o${index + 1}`,
      text: asText(value),
    }))
  }
  if (outcomes && typeof outcomes === 'object') {
    return Object.entries(outcomes as AnyRecord).map(([key, value]) => ({
      key,
      text: asText(value),
    }))
  }
  if (typeof outcomes === 'string' && outcomes.trim()) {
    return [{ key: 'o1', text: outcomes.trim() }]
  }
  return []
}

export function buildOutcomes(rawOutcomes: unknown, entries: P2OutcomeDraft[]): unknown {
  if (Array.isArray(rawOutcomes)) {
    return entries.map((entry) => entry.text.trim())
  }
  const next: Record<string, string> = {}
  for (const entry of entries) {
    const key = entry.key || `o${Object.keys(next).length + 1}`
    next[key] = entry.text.trim()
  }
  return next
}

function readWhyNow(
  item: AnyRecord,
  proposal: SubjectDraftProposal,
  fallback = '',
): string {
  return (
    asText(item.why_now) ||
    asText(item.whyNow) ||
    asText(item.rationale) ||
    fallback ||
    asText(proposal.rationale) ||
    asText(proposal.summary)
  )
}

function normalizeSubtopic(
  raw: AnyRecord,
  rawOutcomes: unknown,
  arrayWrapped: boolean,
  proposal: SubjectDraftProposal,
  whyFallback = '',
): P2SubtopicModel {
  const outcomes = extractOutcomes(rawOutcomes)
  return {
    title: asText(raw.title),
    description: asText(raw.description),
    outcomes,
    whyNow: readWhyNow(raw, proposal, whyFallback),
    raw,
    rawOutcomes,
    arrayWrapped,
  }
}

export function normalizeSubtopicValue(
  value: unknown,
  proposal: SubjectDraftProposal,
): P2SubtopicModel {
  const { item, arrayWrapped } = unwrapSingle(value)
  return normalizeSubtopic(item, item.outcomes, arrayWrapped, proposal)
}

export function normalizeTopicValue(
  value: unknown,
  proposal: SubjectDraftProposal,
): P2TopicModel {
  const { item, arrayWrapped, wrapperRecord } = unwrapSingle(value)
  const rawSubtopics = Array.isArray(item.subtopics)
    ? item.subtopics.filter((entry) => entry && typeof entry === 'object')
    : []
  const topicFallback = asText(proposal.rationale) || asText(proposal.summary)
  return {
    title: asText(item.title),
    description: asText(item.description),
    whyNow: readWhyNow(item, proposal, topicFallback),
    raw: item,
    arrayWrapped,
    wrapperRecord,
    subtopics: rawSubtopics.map((subtopic, index) => {
      const raw = asRecord(subtopic)
      return {
        ...normalizeSubtopic(raw, raw.outcomes, false, proposal, topicFallback),
        id: asText(raw.id) || undefined,
        index,
      }
    }),
  }
}

export function wrapTopicValue(topic: P2TopicModel, nextTopic: AnyRecord): unknown {
  if (topic.arrayWrapped) return [nextTopic]
  if (topic.wrapperRecord) return { ...topic.wrapperRecord, topics: [nextTopic] }
  return nextTopic
}

export function isP2Proposal(proposal: SubjectDraftProposal): boolean {
  const section = proposal.section.toLowerCase()
  return section === 'topic' || section === 'subtopic'
}

function subjectTitleFromDraft(draft: SubjectDraftState): string {
  const document = asRecord((draft as AnyRecord).draft)
  const subject = asRecord(document.subject)
  const directSubject = asRecord((draft as AnyRecord).subject)
  return (
    asText(subject.title) ||
    asText(directSubject.title) ||
    'Subject Draft'
  )
}

function existingTopicForSubtopic(
  proposal: SubjectDraftProposal,
  model: P2SubtopicModel,
  draft: SubjectDraftState,
): string {
  const document = asRecord((draft as AnyRecord).draft)
  const topics: AnyRecord[] = Array.isArray(document.topics)
    ? (document.topics as AnyRecord[])
    : Array.isArray((draft as AnyRecord).topics)
      ? ((draft as AnyRecord).topics as AnyRecord[])
      : []
  const subtopicId = asText(model.raw.id)
  const topicId =
    asText(proposal.topic_id) ||
    asText(model.raw.topic_id) ||
    asText(model.raw.parent_topic_id) ||
    (subtopicId.includes('.') ? subtopicId.slice(0, subtopicId.lastIndexOf('.')) : '')
  const recordTopics = topics.map(asRecord)
  const byId = recordTopics.find((topic) => asText(topic.id) === topicId)
  if (byId) return asText(byId.title) || asText(byId.id) || 'Current topic'
  const bySubtopic = recordTopics.find((topic) =>
    Array.isArray(topic.subtopics) &&
    topic.subtopics.some((sub: unknown) => asText(asRecord(sub).id) === subtopicId),
  )
  if (bySubtopic) return asText(bySubtopic.title) || asText(bySubtopic.id) || 'Current topic'
  const explicit = asText(model.raw.topic_title) || asText(model.raw.topicTitle)
  if (explicit) return explicit
  if (topicId) {
    const tail = topicId.split('.').pop() || topicId
    return tail
      .replace(/[-_]+/g, ' ')
      .replace(/\b\w/g, (char) => char.toUpperCase())
  }
  return 'Current topic'
}

interface P2ProposalBodyProps {
  proposal: SubjectDraftProposal
  value: unknown
  draft: SubjectDraftState
  busy: boolean
  editable: boolean
  onSaveValue: (next: unknown) => Promise<void>
}

export function P2ProposalBody({
  proposal,
  value,
  draft,
  busy,
  editable,
  onSaveValue,
}: P2ProposalBodyProps) {
  const section = proposal.section.toLowerCase()
  const subjectTitle = subjectTitleFromDraft(draft)

  if (section === 'subtopic') {
    const model = normalizeSubtopicValue(value, proposal)
    const topicTitle = existingTopicForSubtopic(proposal, model, draft)
    const targetKey = `${proposal.id}:subtopic:${asText(model.raw.id) || 'new'}`
    return (
      <div className="p2-tree" data-testid="p2-tree">
        <div className="p2-tree-root" data-testid="p2-subject-root">
          <Folder className="h-3.5 w-3.5 shrink-0 text-ink-faint" aria-hidden="true" />
          <span>{subjectTitle}</span>
        </div>
        <div className="p2-tree-branch">
          <div
            className="p2-tree-row p2-tree-row-topic p2-tree-row-last"
            data-testid="p2-existing-topic-row"
          >
            <div className="p2-tree-topic">
              <BookOpen className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{topicTitle}</span>
              <span className="p2-tree-meta">existing topic</span>
            </div>
          </div>
          <div className="p2-tree-branch p2-tree-branch-nested">
            <div className="p2-tree-row p2-tree-row-last">
              <P2SubtopicCard
                proposalId={proposal.id}
                targetKey={targetKey}
                subtopicId={asText(model.raw.id) || undefined}
                model={model}
                primary
                editable={editable}
                busy={busy}
                editLabel="Edit new subtopic"
                resolvedStatus={
                  proposal.status === 'accepted'
                    ? 'accepted'
                    : proposal.status === 'declined' || proposal.status === 'superseded'
                      ? 'declined'
                      : undefined
                }
                onCommit={async (fields) => {
                  const nextSubtopic = {
                    ...model.raw,
                    title: fields.title.trim(),
                    description: fields.description.trim(),
                    outcomes: buildOutcomes(model.rawOutcomes, fields.outcomes),
                  }
                  await onSaveValue(model.arrayWrapped ? [nextSubtopic] : nextSubtopic)
                }}
              />
            </div>
          </div>
        </div>
      </div>
    )
  }

  const topic = normalizeTopicValue(value, proposal)
  return (
    <div className="p2-tree" data-testid="p2-tree">
      <div className="p2-tree-root" data-testid="p2-subject-root">
        <Folder className="h-3.5 w-3.5 shrink-0 text-ink-faint" aria-hidden="true" />
        <span>{subjectTitle}</span>
      </div>
      <div className="p2-tree-branch">
        <div
          className={`p2-tree-row${topic.subtopics.length === 0 ? ' p2-tree-row-last' : ''}`}
          data-testid="p2-new-topic-row"
        >
          <P2TopicCard
            proposalId={proposal.id}
            targetKey={`${proposal.id}:topic`}
            model={topic}
            editable={editable}
            busy={busy}
            resolvedStatus={
              proposal.status === 'accepted'
                ? 'accepted'
                : proposal.status === 'declined' || proposal.status === 'superseded'
                  ? 'declined'
                  : undefined
            }
            onCommit={async (fields) => {
              const nextTopic = {
                ...topic.raw,
                title: fields.title.trim(),
                description: fields.description.trim(),
              }
              await onSaveValue(wrapTopicValue(topic, nextTopic))
            }}
          />
        </div>
        {topic.subtopics.length > 0 && (
          <div className="p2-tree-branch p2-tree-branch-nested">
            {topic.subtopics.map((subtopic, index) => {
              const isLast = index === topic.subtopics.length - 1
              return (
                <div
                  key={`${subtopic.id || 'new-subtopic'}-${index}`}
                  className={`p2-tree-row${isLast ? ' p2-tree-row-last' : ''}`}
                >
                  <P2SubtopicCard
                    proposalId={proposal.id}
                    targetKey={`${proposal.id}:subtopic:${subtopic.id || index}`}
                    subtopicId={subtopic.id}
                    model={subtopic}
                    editable={editable}
                    busy={busy}
                    editLabel={`Edit new subtopic ${subtopic.title}`}
                    resolvedStatus={
                      proposal.status === 'accepted'
                        ? 'accepted'
                        : proposal.status === 'declined' || proposal.status === 'superseded'
                          ? 'declined'
                          : undefined
                    }
                    onCommit={async (fields) => {
                      const nextSubtopic = {
                        ...subtopic.raw,
                        title: fields.title.trim(),
                        description: fields.description.trim(),
                        outcomes: buildOutcomes(
                          subtopic.rawOutcomes,
                          fields.outcomes,
                        ),
                      }
                      const nextSubtopics = topic.subtopics.map((entry, entryIndex) =>
                        entryIndex === subtopic.index ? nextSubtopic : entry.raw,
                      )
                      const nextTopic = {
                        ...topic.raw,
                        subtopics: nextSubtopics,
                      }
                      await onSaveValue(wrapTopicValue(topic, nextTopic))
                    }}
                  />
                </div>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}

interface P2TopicFields {
  title: string
  description: string
}

function P2TopicCard({
  proposalId,
  targetKey,
  model,
  editable,
  busy,
  resolvedStatus,
  onCommit,
}: {
  proposalId: string
  targetKey: string
  model: P2TopicModel
  editable: boolean
  busy: boolean
  resolvedStatus?: 'accepted' | 'declined'
  onCommit: (fields: P2TopicFields) => Promise<void>
}) {
  const controller = useInPlaceEdit()
  const isEditing = controller.editingKey === targetKey
  const [form, setForm] = useState<P2TopicFields | null>(null)
  const firstInputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    if (!isEditing) return
    const handle = window.setTimeout(() => firstInputRef.current?.focus(), 0)
    return () => window.clearTimeout(handle)
  }, [isEditing])

  useEffect(() => {
    if (isEditing && (busy || !editable)) controller.cancelEdit(targetKey)
  }, [busy, editable, isEditing, controller, targetKey])

  const startEdit = () => {
    if (!editable || controller.saving) return
    const next = { title: model.title, description: model.description }
    setForm(next)
    controller.openEdit(
      {
        key: targetKey,
        kind: 'proposal',
        proposalId,
        container: 'topic',
      },
      { ...model.raw },
    )
  }

  const cancel = () => {
    setForm(null)
    controller.cancelEdit(targetKey)
  }

  const save = async () => {
    if (!form || controller.saving) return
    const ok = await controller.saveEdit(targetKey, () =>
      onCommit({
        title: form.title,
        description: form.description,
      }),
    )
    if (ok) setForm(null)
  }

  const editing = isEditing && form !== null
  const whyNow = model.whyNow

  return (
    <div
      className={`p2-add-card p2-topic-add${editing ? ' is-editing' : ''}`}
      data-p2-card="topic"
      data-testid="p2-topic-card"
      data-editable
      data-edit-scope
      data-sync-draft-title
    >
      <div className="p2-add-top">
        <span className="p2-add-mark" aria-hidden="true">
          +
        </span>
        <span className="p2-add-kind">New topic</span>
        <span className="p2-card-tools">
          {editing ? (
            <span className="p2-pill p2-pill-soft">Editing</span>
          ) : resolvedStatus ? (
            <span
              className={`p2-pill ${
                resolvedStatus === 'accepted' ? 'p2-pill-success' : 'p2-pill-soft'
              }`}
            >
              {resolvedStatus === 'accepted' ? 'Accepted' : 'Declined'}
            </span>
          ) : editable ? (
            <span className="p2-pill p2-pill-pending">Pending</span>
          ) : null}
          {!editing && editable && (
            <button
              type="button"
              className="p2-card-edit"
              aria-label="Edit new topic"
              onClick={startEdit}
            >
              <Pencil className="h-3 w-3" aria-hidden="true" />
            </button>
          )}
        </span>
      </div>

      {editing ? (
        <>
          <label className="p2-ifield">
            <span className="p2-ifield-head">Topic title</span>
            <input
              ref={firstInputRef}
              className="p2-input p2-input-title"
              type="text"
              aria-label="Topic title"
              value={form.title}
              disabled={controller.saving}
              onChange={(event) => {
                controller.clearError()
                setForm((prev) => (prev ? { ...prev, title: event.target.value } : prev))
              }}
            />
          </label>
          <label className="p2-ifield">
            <span className="p2-ifield-head">Topic description</span>
            <textarea
              className="p2-input p2-textarea"
              rows={2}
              aria-label="Topic description"
              value={form.description}
              disabled={controller.saving}
              onChange={(event) => {
                controller.clearError()
                setForm((prev) =>
                  prev ? { ...prev, description: event.target.value } : prev,
                )
              }}
            />
          </label>
          {whyNow && (
            <div className="p2-why">
              <b>Why now</b>
              <span>{whyNow}</span>
            </div>
          )}
          <P2CardActions
            saving={controller.saving}
            error={controller.editError}
            onCancel={cancel}
            onSave={() => void save()}
          />
        </>
      ) : (
        <>
          <div className="p2-ifield">
            <div className="p2-add-title" data-field="title">
              {model.title}
            </div>
          </div>
          <div className="p2-ifield">
            <p className="p2-add-desc" data-field="description">
              {model.description}
            </p>
          </div>
          {whyNow && (
            <div className="p2-why">
              <b>Why now</b>
              <span>{whyNow}</span>
            </div>
          )}
        </>
      )}
    </div>
  )
}

function P2SubtopicCard({
  proposalId,
  targetKey,
  subtopicId,
  model,
  primary = false,
  editable,
  busy,
  editLabel,
  resolvedStatus,
  onCommit,
}: {
  proposalId: string
  targetKey: string
  subtopicId?: string
  model: P2SubtopicModel
  primary?: boolean
  editable: boolean
  busy: boolean
  editLabel: string
  resolvedStatus?: 'accepted' | 'declined'
  onCommit: (fields: {
    title: string
    description: string
    outcomes: P2OutcomeDraft[]
  }) => Promise<void>
}) {
  const controller = useInPlaceEdit()
  const isEditing = controller.editingKey === targetKey
  const [form, setForm] = useState<{
    title: string
    description: string
    outcomes: P2OutcomeDraft[]
  } | null>(null)
  const firstInputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    if (!isEditing) return
    const handle = window.setTimeout(() => firstInputRef.current?.focus(), 0)
    return () => window.clearTimeout(handle)
  }, [isEditing])

  useEffect(() => {
    if (isEditing && (busy || !editable)) controller.cancelEdit(targetKey)
  }, [busy, editable, isEditing, controller, targetKey])

  const startEdit = () => {
    if (!editable || controller.saving) return
    const outcomes =
      model.outcomes.length > 0
        ? model.outcomes.map((outcome) => ({ ...outcome }))
        : [{ key: 'o1', text: '' }]
    setForm({
      title: model.title,
      description: model.description,
      outcomes,
    })
    controller.openEdit(
      {
        key: targetKey,
        kind: 'proposal',
        proposalId,
        container: 'subtopic',
        ...(subtopicId ? { subtopicId } : {}),
      },
      { ...model.raw },
    )
  }

  const cancel = () => {
    setForm(null)
    controller.cancelEdit(targetKey)
  }

  const save = async () => {
    if (!form || controller.saving) return
    const ok = await controller.saveEdit(targetKey, () =>
      onCommit({
        title: form.title,
        description: form.description,
        outcomes: form.outcomes,
      }),
    )
    if (ok) setForm(null)
  }

  const editing = isEditing && form !== null
  const whyNow = model.whyNow
  const outcomes = model.outcomes
  const visibleOutcomes = editing && form ? form.outcomes : outcomes

  return (
    <div
      className={`p2-add-card p2-subtopic-card${editing ? ' is-editing' : ''}`}
      data-p2-card="subtopic"
      data-testid="p2-subtopic-card"
      data-editable
      data-edit-scope
      data-sync-draft-title={primary ? 'true' : undefined}
    >
      <div className="p2-add-top">
        <span className="p2-add-mark" aria-hidden="true">
          +
        </span>
        <span className="p2-add-kind">New subtopic</span>
        <span className="p2-card-tools">
          {editing ? (
            <span className="p2-pill p2-pill-soft">Editing</span>
          ) : resolvedStatus ? (
            <span
              className={`p2-pill ${
                resolvedStatus === 'accepted' ? 'p2-pill-success' : 'p2-pill-soft'
              }`}
            >
              {resolvedStatus === 'accepted' ? 'Accepted' : 'Declined'}
            </span>
          ) : editable ? (
            <span className="p2-pill p2-pill-pending">Pending</span>
          ) : null}
          {!editing && editable && (
            <button
              type="button"
              className="p2-card-edit"
              aria-label={editLabel}
              onClick={startEdit}
            >
              <Pencil className="h-3 w-3" aria-hidden="true" />
            </button>
          )}
        </span>
      </div>

      {editing && form ? (
        <>
          <label className="p2-ifield">
            <span className="p2-ifield-head">Subtopic title</span>
            <input
              ref={firstInputRef}
              className="p2-input p2-input-title"
              type="text"
              aria-label="Subtopic title"
              value={form.title}
              disabled={controller.saving}
              onChange={(event) => {
                controller.clearError()
                setForm((prev) => (prev ? { ...prev, title: event.target.value } : prev))
              }}
            />
          </label>
          <label className="p2-ifield">
            <span className="p2-ifield-head">Description</span>
            <textarea
              className="p2-input p2-textarea"
              rows={3}
              aria-label="Description"
              value={form.description}
              disabled={controller.saving}
              onChange={(event) => {
                controller.clearError()
                setForm((prev) =>
                  prev ? { ...prev, description: event.target.value } : prev,
                )
              }}
            />
          </label>
          <div className="p2-learn-head">What you will learn</div>
          <ul className="p2-outcome-list">
            {form.outcomes.map((outcome, index) => (
              <li key={outcome.key} className="p2-outcome">
                <span className="p2-tick" aria-hidden="true">
                  ✓
                </span>
                <div className="p2-outcome-main">
                  <label className="p2-ifield p2-outcome-edit">
                    <span className="p2-ifield-head">Intended outcome {index + 1}</span>
                    <textarea
                      className="p2-input p2-textarea"
                      rows={2}
                      aria-label={`Intended outcome ${index + 1}`}
                      value={outcome.text}
                      disabled={controller.saving}
                      onChange={(event) => {
                        controller.clearError()
                        setForm((prev) =>
                          prev
                            ? {
                                ...prev,
                                outcomes: prev.outcomes.map((entry, entryIndex) =>
                                  entryIndex === index
                                    ? { ...entry, text: event.target.value }
                                    : entry,
                                ),
                              }
                            : prev,
                        )
                      }}
                    />
                  </label>
                </div>
              </li>
            ))}
          </ul>
          {whyNow && (
            <div className="p2-why">
              <b>Why now</b>
              <span>{whyNow}</span>
            </div>
          )}
          <P2CardActions
            saving={controller.saving}
            error={controller.editError}
            onCancel={cancel}
            onSave={() => void save()}
          />
        </>
      ) : (
        <>
          <div className="p2-ifield">
            <div className="p2-add-title" data-field="title">
              {model.title}
            </div>
          </div>
          <div className="p2-ifield">
            <p className="p2-add-desc" data-field="description">
              {model.description}
            </p>
          </div>
          <div className="p2-learn-head">What you will learn</div>
          <ul className="p2-outcome-list">
            {visibleOutcomes.map((outcome) => (
              <li key={outcome.key} className="p2-outcome">
                <span className="p2-tick" aria-hidden="true">
                  ✓
                </span>
                <div className="p2-outcome-main">{outcome.text}</div>
              </li>
            ))}
          </ul>
          {whyNow && (
            <div className="p2-why">
              <b>Why now</b>
              <span>{whyNow}</span>
            </div>
          )}
        </>
      )}
    </div>
  )
}

function P2CardActions({
  saving,
  error,
  onCancel,
  onSave,
}: {
  saving: boolean
  error: string | null
  onCancel: () => void
  onSave: () => void
}) {
  return (
    <div className="p2-card-actions">
      {error && (
        <p
          role="alert"
          data-testid="proposal-edit-error"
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
        disabled={saving}
      >
        ✓ Save
      </button>
    </div>
  )
}
