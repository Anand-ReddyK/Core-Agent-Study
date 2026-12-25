import { useState } from 'react'
import {
  Anchor,
  BookOpen,
  Check,
  FileText,
  Layers,
  Pencil,
  RotateCcw,
  X,
} from 'lucide-react'
import { api, getErrorMessage } from '../api/client'
import type {
  StudyToolEntityType,
  StudyToolResult,
  ToolCallSummary,
} from '../api/runtimeTypes'
import type { AvoidTerm, GlossaryTier } from '../api/types'

const STUDY_TOOL_NAMES = new Set([
  'save_teaching_anchor',
  'upsert_note',
  'create_flashcard',
  'add_glossary_term',
])

const ENTITY_TYPES = new Set<StudyToolEntityType>([
  'teaching_anchor',
  'note',
  'flashcard',
  'glossary_term',
])

const ENTITY_META: Record<
  StudyToolEntityType,
  { label: string; badgeClass: string; borderClass: string; bgClass: string }
> = {
  teaching_anchor: {
    label: 'Teaching Anchor',
    badgeClass: 'bg-warning-soft-hover text-warning-text-deep',
    borderClass: 'border-warning-line',
    bgClass: 'bg-warning-soft/50',
  },
  note: {
    label: 'Agent Note',
    badgeClass: 'bg-info-soft-hover text-info-text-strong',
    borderClass: 'border-info-line',
    bgClass: 'bg-info-soft/50',
  },
  flashcard: {
    label: 'Flashcard',
    badgeClass: 'bg-secondary-soft-hover text-secondary-text-strong',
    borderClass: 'border-secondary-line',
    bgClass: 'bg-secondary-soft/50',
  },
  glossary_term: {
    label: 'Glossary Term',
    badgeClass: 'bg-success-soft-hover text-success-text-deep',
    borderClass: 'border-success-line',
    bgClass: 'bg-success-soft/50',
  },
}

const GLOSSARY_TIERS: GlossaryTier[] = ['must-know', 'recognise', 'incidental']

function asString(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function asStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  return value.filter((item): item is string => typeof item === 'string')
}

function asAvoidTerms(value: unknown): AvoidTerm[] {
  if (!Array.isArray(value)) return []
  const items: AvoidTerm[] = []
  for (const raw of value) {
    if (raw && typeof raw === 'object' && typeof (raw as { term?: unknown }).term === 'string') {
      items.push({
        term: (raw as { term: string }).term,
        why: typeof (raw as { why?: unknown }).why === 'string' ? (raw as { why: string }).why : '',
      })
    }
  }
  return items
}

function asGlossaryTier(value: unknown): GlossaryTier {
  if (value === 'must-know' || value === 'recognise' || value === 'incidental') {
    return value
  }
  return 'must-know'
}

export function parseStudyToolResult(tool: ToolCallSummary): StudyToolResult | null {
  if (!STUDY_TOOL_NAMES.has(tool.name) || tool.status === 'error' || tool.output === undefined) {
    return null
  }
  let raw: unknown = tool.output
  if (typeof raw === 'string') {
    const trimmed = raw.trim()
    if (!trimmed.startsWith('{')) return null
    try {
      raw = JSON.parse(trimmed) as unknown
    } catch {
      return null
    }
  }
  if (!raw || typeof raw !== 'object') return null
  const rec = raw as Record<string, unknown>
  if (rec.error) return null
  const entityType = rec.entity_type
  if (typeof entityType !== 'string' || !ENTITY_TYPES.has(entityType as StudyToolEntityType)) {
    return null
  }
  const entityId = rec.entity_id
  if (typeof entityId !== 'string' && typeof entityId !== 'number') {
    return null
  }
  const action = rec.action
  if (action !== 'created' && action !== 'updated') {
    return null
  }
  if (!rec.current_state || typeof rec.current_state !== 'object') {
    return null
  }
  return {
    entity_type: entityType as StudyToolEntityType,
    entity_id: entityId,
    action,
    subject_id: typeof rec.subject_id === 'string' ? rec.subject_id : '',
    subtopic_id: typeof rec.subtopic_id === 'string' ? rec.subtopic_id : null,
    previous_state:
      rec.previous_state && typeof rec.previous_state === 'object'
        ? (rec.previous_state as Record<string, unknown>)
        : null,
    current_state: rec.current_state as Record<string, unknown>,
  }
}

function EntityIcon({ entityType }: { entityType: StudyToolEntityType }) {
  switch (entityType) {
    case 'teaching_anchor':
      return <Anchor className="h-3.5 w-3.5 text-warning-text-strong" />
    case 'note':
      return <FileText className="h-3.5 w-3.5 text-info-text" />
    case 'flashcard':
      return <Layers className="h-3.5 w-3.5 text-secondary-text" />
    case 'glossary_term':
      return <BookOpen className="h-3.5 w-3.5 text-success-text-strong" />
  }
}

interface StudyToolCardProps {
  tool: ToolCallSummary
  result: StudyToolResult
  fallbackSubjectId?: string
  sessionId?: string
  turnId?: string
}

export function StudyToolCard({
  tool,
  result,
  fallbackSubjectId = '',
  sessionId,
  turnId,
}: StudyToolCardProps) {
  const subjectId = result.subject_id || fallbackSubjectId
  const meta = ENTITY_META[result.entity_type]
  const defaultUndoneMessage =
    result.action === 'created' || result.previous_state === null
      ? `Removed ${meta.label.toLowerCase()}.`
      : `Restored previous ${meta.label.toLowerCase()}.`
  const [currentState, setCurrentState] = useState<Record<string, unknown>>(result.current_state)
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [undoneMessage, setUndoneMessage] = useState<string | null>(
    tool.undone ? tool.undone_message || defaultUndoneMessage : null,
  )
  const [savedNotice, setSavedNotice] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Editable draft fields (initialized on entering edit mode)
  const [draftTitle, setDraftTitle] = useState('')
  const [draftScenario, setDraftScenario] = useState('')
  const [draftHook, setDraftHook] = useState('')
  const [draftMentalModel, setDraftMentalModel] = useState('')
  const [draftContent, setDraftContent] = useState('')
  const [draftFront, setDraftFront] = useState('')
  const [draftBack, setDraftBack] = useState('')
  const [draftTerm, setDraftTerm] = useState('')
  const [draftDefinition, setDraftDefinition] = useState('')
  const [draftTier, setDraftTier] = useState<GlossaryTier>('must-know')
  const [draftCluster, setDraftCluster] = useState('')
  const [draftAmbiguity, setDraftAmbiguity] = useState('')
  const [draftAliases, setDraftAliases] = useState('')
  const [draftAvoid, setDraftAvoid] = useState('')

  const startEditing = () => {
    setError(null)
    setSavedNotice(false)
    if (result.entity_type === 'teaching_anchor') {
      setDraftTitle(asString(currentState.title))
      setDraftScenario(asString(currentState.scenario))
      setDraftHook(asString(currentState.explanation_hook))
      setDraftMentalModel(asString(currentState.mental_model))
    } else if (result.entity_type === 'note') {
      setDraftTitle(asString(currentState.title))
      setDraftContent(asString(currentState.content_markdown))
    } else if (result.entity_type === 'flashcard') {
      setDraftFront(asString(currentState.front))
      setDraftBack(asString(currentState.back))
    } else if (result.entity_type === 'glossary_term') {
      setDraftTerm(asString(currentState.term))
      setDraftDefinition(asString(currentState.definition))
      setDraftTier(asGlossaryTier(currentState.tier))
      setDraftCluster(asString(currentState.cluster))
      setDraftAmbiguity(asString(currentState.ambiguity_note))
      setDraftAliases(asStringArray(currentState.aliases).join(', '))
      setDraftAvoid(asAvoidTerms(currentState.avoid).map((a) => a.term).join(', '))
    }
    setEditing(true)
  }

  const handleSave = async () => {
    setBusy(true)
    setError(null)
    setSavedNotice(false)
    try {
      if (result.entity_type === 'teaching_anchor') {
        const payload = {
          title: draftTitle.trim(),
          scenario: draftScenario,
          explanation_hook: draftHook,
          mental_model: draftMentalModel,
        }
        const updated = await api.teachingAnchors.update(
          subjectId,
          String(result.entity_id),
          payload,
        )
        setCurrentState({ ...currentState, ...updated })
      } else if (result.entity_type === 'note') {
        const subtopicId = result.subtopic_id || asString(currentState.subtopic_id)
        const payload = {
          title: draftTitle.trim(),
          content_markdown: draftContent,
        }
        const updated = await api.notes.upsert(subjectId, subtopicId, payload)
        setCurrentState({ ...currentState, ...updated })
      } else if (result.entity_type === 'flashcard') {
        const payload = {
          front: draftFront,
          back: draftBack,
        }
        const updated = await api.flashcards.update(String(result.entity_id), payload)
        setCurrentState({ ...currentState, ...updated })
      } else if (result.entity_type === 'glossary_term') {
        const aliases = draftAliases
          .split(',')
          .map((item) => item.trim())
          .filter(Boolean)
        const existingAvoidByTerm = new Map(
          asAvoidTerms(currentState.avoid).map((a) => [a.term.toLowerCase(), a.why]),
        )
        const avoid = draftAvoid
          .split(',')
          .map((item) => item.trim())
          .filter(Boolean)
          .map((term) => ({
            term,
            why: existingAvoidByTerm.get(term.toLowerCase()) ?? '',
          }))
        const payload = {
          term: draftTerm.trim(),
          definition: draftDefinition,
          tier: draftTier,
          aliases,
          avoid,
          ...(draftCluster.trim() || 'cluster' in currentState
            ? { cluster: draftCluster.trim() || null }
            : {}),
          ...(draftAmbiguity.trim() || 'ambiguity_note' in currentState
            ? { ambiguity_note: draftAmbiguity.trim() || null }
            : {}),
        }
        const updated = await api.glossary.updateTerm(
          subjectId,
          Number(result.entity_id),
          payload,
        )
        setCurrentState({ ...currentState, ...updated })
      }
      setEditing(false)
      setSavedNotice(true)
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const handleUndo = async () => {
    setBusy(true)
    setError(null)
    setSavedNotice(false)
    try {
      const prev = result.previous_state
      const shouldDelete = result.action === 'created' || prev === null
      let nextUndoneMessage: string
      if (shouldDelete) {
        if (result.entity_type === 'teaching_anchor') {
          await api.teachingAnchors.delete(subjectId, String(result.entity_id))
        } else if (result.entity_type === 'note') {
          const subtopicId = result.subtopic_id || asString(currentState.subtopic_id)
          await api.notes.delete(subjectId, subtopicId)
        } else if (result.entity_type === 'flashcard') {
          await api.flashcards.delete(String(result.entity_id))
        } else if (result.entity_type === 'glossary_term') {
          await api.glossary.deleteTerm(subjectId, Number(result.entity_id))
        }
        nextUndoneMessage = `Removed ${meta.label.toLowerCase()}.`
      } else {
        if (result.entity_type === 'teaching_anchor') {
          const updated = await api.teachingAnchors.update(subjectId, String(result.entity_id), {
            title: asString(prev.title),
            scenario: asString(prev.scenario),
            explanation_hook: asString(prev.explanation_hook),
            mental_model: asString(prev.mental_model),
          })
          setCurrentState({ ...currentState, ...updated })
        } else if (result.entity_type === 'note') {
          const subtopicId = result.subtopic_id || asString(currentState.subtopic_id)
          const updated = await api.notes.upsert(subjectId, subtopicId, {
            title: asString(prev.title),
            content_markdown: asString(prev.content_markdown),
          })
          setCurrentState({ ...currentState, ...updated })
        } else if (result.entity_type === 'flashcard') {
          const updated = await api.flashcards.update(String(result.entity_id), {
            front: asString(prev.front),
            back: asString(prev.back),
          })
          setCurrentState({ ...currentState, ...updated })
        } else if (result.entity_type === 'glossary_term') {
          const updated = await api.glossary.updateTerm(subjectId, Number(result.entity_id), {
            term: asString(prev.term),
            definition: asString(prev.definition),
            tier: asGlossaryTier(prev.tier),
            aliases: asStringArray(prev.aliases),
            avoid: asAvoidTerms(prev.avoid),
            ...('cluster' in prev ? { cluster: asString(prev.cluster) || null } : {}),
            ...('ambiguity_note' in prev
              ? { ambiguity_note: asString(prev.ambiguity_note) || null }
              : {}),
          })
          setCurrentState({ ...currentState, ...updated })
        }
        nextUndoneMessage = `Restored previous ${meta.label.toLowerCase()}.`
      }
      setUndoneMessage(nextUndoneMessage)
      setEditing(false)
      if (sessionId && turnId) {
        try {
          await api.sessions.updateToolCall(sessionId, turnId, tool.call_id, {
            undone: true,
            undone_message: nextUndoneMessage,
          })
        } catch (persistErr) {
          setError(`Undone, but failed to save card status: ${getErrorMessage(persistErr)}`)
        }
      }
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const isUndone = undoneMessage !== null
  const aliases = asStringArray(currentState.aliases)
  const avoidTerms = asAvoidTerms(currentState.avoid)

  return (
    <div
      data-testid={`study-tool-card-${tool.name}`}
      data-entity-type={result.entity_type}
      className={`rounded-lg border p-3 text-xs ${
        isUndone ? 'border-line bg-surface-subtle opacity-80' : `${meta.borderClass} ${meta.bgClass}`
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5">
          <EntityIcon entityType={result.entity_type} />
          <span className="font-semibold text-ink-soft">{meta.label}</span>
          <span
            className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium capitalize ${
              isUndone ? 'bg-surface-strong text-ink-secondary' : meta.badgeClass
            }`}
          >
            {isUndone ? 'undone' : result.action}
          </span>
          {result.subtopic_id && (
            <span className="rounded bg-surface/80 px-1.5 py-0.5 font-mono text-[10px] text-ink-muted ring-1 ring-line">
              {result.subtopic_id}
            </span>
          )}
          {savedNotice && !editing && !isUndone && (
            <span className="inline-flex items-center gap-0.5 rounded-full bg-success-soft-hover px-1.5 py-0.5 text-[10px] font-medium text-success-text-deep">
              <Check className="h-3 w-3" />
              Saved
            </span>
          )}
        </div>

        {!isUndone && !editing && (
          <div className="flex shrink-0 items-center gap-1">
            <button
              type="button"
              disabled={busy}
              onClick={startEditing}
              className="inline-flex items-center gap-1 rounded border border-line-strong bg-surface px-2 py-0.5 text-[11px] font-medium text-ink-secondary hover:bg-surface-subtle disabled:opacity-50"
            >
              <Pencil className="h-3 w-3" />
              Edit
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={handleUndo}
              className="inline-flex items-center gap-1 rounded border border-danger-line bg-surface px-2 py-0.5 text-[11px] font-medium text-danger-text-strong hover:bg-danger-soft disabled:opacity-50"
            >
              <RotateCcw className="h-3 w-3" />
              Undo
            </button>
          </div>
        )}
      </div>

      {error && (
        <p role="alert" className="mt-2 rounded bg-danger-soft px-2 py-1 text-[11px] text-danger-text-strong ring-1 ring-danger-line">
          {error}
        </p>
      )}

      {isUndone ? (
        <p className="mt-2 text-[11px] italic text-ink-muted">{undoneMessage}</p>
      ) : editing ? (
        <div className="mt-2.5 space-y-2 rounded bg-surface p-2.5 ring-1 ring-line">
          {result.entity_type === 'teaching_anchor' && (
            <>
              <label className="block">
                <span className="text-[10px] font-semibold text-ink-subtle">Title</span>
                <input
                  aria-label="Title"
                  value={draftTitle}
                  onChange={(e) => setDraftTitle(e.target.value)}
                  className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink-soft"
                />
              </label>
              <label className="block">
                <span className="text-[10px] font-semibold text-ink-subtle">Scenario</span>
                <textarea
                  aria-label="Scenario"
                  rows={2}
                  value={draftScenario}
                  onChange={(e) => setDraftScenario(e.target.value)}
                  className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink-soft"
                />
              </label>
              <label className="block">
                <span className="text-[10px] font-semibold text-ink-subtle">Explanation Hook</span>
                <textarea
                  aria-label="Explanation Hook"
                  rows={2}
                  value={draftHook}
                  onChange={(e) => setDraftHook(e.target.value)}
                  className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink-soft"
                />
              </label>
              <label className="block">
                <span className="text-[10px] font-semibold text-ink-subtle">Mental Model</span>
                <textarea
                  aria-label="Mental Model"
                  rows={2}
                  value={draftMentalModel}
                  onChange={(e) => setDraftMentalModel(e.target.value)}
                  className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink-soft"
                />
              </label>
            </>
          )}

          {result.entity_type === 'note' && (
            <>
              <label className="block">
                <span className="text-[10px] font-semibold text-ink-subtle">Title</span>
                <input
                  aria-label="Title"
                  value={draftTitle}
                  onChange={(e) => setDraftTitle(e.target.value)}
                  className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink-soft"
                />
              </label>
              <label className="block">
                <span className="text-[10px] font-semibold text-ink-subtle">Content</span>
                <textarea
                  aria-label="Content"
                  rows={4}
                  value={draftContent}
                  onChange={(e) => setDraftContent(e.target.value)}
                  className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 font-mono text-[11px] text-ink-soft"
                />
              </label>
            </>
          )}

          {result.entity_type === 'flashcard' && (
            <>
              <label className="block">
                <span className="text-[10px] font-semibold text-ink-subtle">Front</span>
                <textarea
                  aria-label="Front"
                  rows={2}
                  value={draftFront}
                  onChange={(e) => setDraftFront(e.target.value)}
                  className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink-soft"
                />
              </label>
              <label className="block">
                <span className="text-[10px] font-semibold text-ink-subtle">Back</span>
                <textarea
                  aria-label="Back"
                  rows={2}
                  value={draftBack}
                  onChange={(e) => setDraftBack(e.target.value)}
                  className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink-soft"
                />
              </label>
            </>
          )}

          {result.entity_type === 'glossary_term' && (
            <>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                <label className="block sm:col-span-2">
                  <span className="text-[10px] font-semibold text-ink-subtle">Term</span>
                  <input
                    aria-label="Term"
                    value={draftTerm}
                    onChange={(e) => setDraftTerm(e.target.value)}
                    className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink-soft"
                  />
                </label>
                <label className="block">
                  <span className="text-[10px] font-semibold text-ink-subtle">Tier</span>
                  <select
                    aria-label="Tier"
                    value={draftTier}
                    onChange={(e) => setDraftTier(asGlossaryTier(e.target.value))}
                    className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink-soft"
                  >
                    {GLOSSARY_TIERS.map((tier) => (
                      <option key={tier} value={tier}>
                        {tier}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <label className="block">
                <span className="text-[10px] font-semibold text-ink-subtle">Definition</span>
                <textarea
                  aria-label="Definition"
                  rows={2}
                  value={draftDefinition}
                  onChange={(e) => setDraftDefinition(e.target.value)}
                  className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink-soft"
                />
              </label>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <label className="block">
                  <span className="text-[10px] font-semibold text-ink-subtle">Cluster</span>
                  <input
                    aria-label="Cluster"
                    value={draftCluster}
                    onChange={(e) => setDraftCluster(e.target.value)}
                    className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink-soft"
                  />
                </label>
                <label className="block">
                  <span className="text-[10px] font-semibold text-ink-subtle">Ambiguity note</span>
                  <input
                    aria-label="Ambiguity note"
                    value={draftAmbiguity}
                    onChange={(e) => setDraftAmbiguity(e.target.value)}
                    className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink-soft"
                  />
                </label>
              </div>
              <label className="block">
                <span className="text-[10px] font-semibold text-ink-subtle">
                  Aliases (comma-separated)
                </span>
                <input
                  aria-label="Aliases"
                  value={draftAliases}
                  onChange={(e) => setDraftAliases(e.target.value)}
                  className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink-soft"
                />
              </label>
              <label className="block">
                <span className="text-[10px] font-semibold text-ink-subtle">
                  Avoid terms (comma-separated)
                </span>
                <input
                  aria-label="Avoid terms"
                  value={draftAvoid}
                  onChange={(e) => setDraftAvoid(e.target.value)}
                  className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs text-ink-soft"
                />
              </label>
            </>
          )}

          <div className="flex justify-end gap-1.5 pt-1">
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                setEditing(false)
                setError(null)
              }}
              className="inline-flex items-center gap-1 rounded border border-line-strong bg-surface px-2.5 py-1 text-[11px] font-medium text-ink-secondary hover:bg-surface-subtle"
            >
              <X className="h-3 w-3" />
              Cancel
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={handleSave}
              className="inline-flex items-center gap-1 rounded bg-primary-solid px-2.5 py-1 text-[11px] font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
            >
              <Check className="h-3 w-3" />
              Save
            </button>
          </div>
        </div>
      ) : (
        <div className="mt-2 space-y-1 text-ink-secondary">
          {result.entity_type === 'teaching_anchor' && (
            <>
              <p className="font-semibold text-ink">{asString(currentState.title)}</p>
              {asString(currentState.scenario) && (
                <p>
                  <span className="font-medium text-ink-subtle">Scenario:</span>{' '}
                  {asString(currentState.scenario)}
                </p>
              )}
              {asString(currentState.explanation_hook) && (
                <p>
                  <span className="font-medium text-ink-subtle">Hook:</span>{' '}
                  {asString(currentState.explanation_hook)}
                </p>
              )}
              {asString(currentState.mental_model) && (
                <p>
                  <span className="font-medium text-ink-subtle">Mental model:</span>{' '}
                  {asString(currentState.mental_model)}
                </p>
              )}
            </>
          )}

          {result.entity_type === 'note' && (
            <>
              <p className="font-semibold text-ink">{asString(currentState.title)}</p>
              {asString(currentState.content_markdown) && (
                <pre className="whitespace-pre-wrap rounded bg-surface/80 p-2 font-mono text-[11px] text-ink-secondary ring-1 ring-line/70">
                  {asString(currentState.content_markdown)}
                </pre>
              )}
            </>
          )}

          {result.entity_type === 'flashcard' && (
            <>
              <p>
                <span className="font-medium text-ink-subtle">Front:</span>{' '}
                <span className="font-medium text-ink">{asString(currentState.front)}</span>
              </p>
              <p>
                <span className="font-medium text-ink-subtle">Back:</span>{' '}
                {asString(currentState.back)}
              </p>
            </>
          )}

          {result.entity_type === 'glossary_term' && (
            <>
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-semibold text-ink">{asString(currentState.term)}</span>
                <span className="rounded bg-surface px-1.5 py-0.5 text-[10px] text-ink-muted ring-1 ring-line">
                  {asGlossaryTier(currentState.tier)}
                </span>
              </div>
              <p>{asString(currentState.definition)}</p>
              {asString(currentState.cluster) && (
                <p className="text-[11px] text-ink-subtle">
                  Cluster: {asString(currentState.cluster)}
                </p>
              )}
              {asString(currentState.ambiguity_note) && (
                <p className="text-[11px] text-ink-subtle">
                  Ambiguity: {asString(currentState.ambiguity_note)}
                </p>
              )}
              {aliases.length > 0 && (
                <p className="text-[11px] text-ink-subtle">Aliases: {aliases.join(', ')}</p>
              )}
              {avoidTerms.length > 0 && (
                <p className="text-[11px] text-ink-subtle">
                  Avoid:{' '}
                  {avoidTerms
                    .map((item) => (item.why ? `${item.term} (${item.why})` : item.term))
                    .join(', ')}
                </p>
              )}
              {(asString(currentState.introduced_session_id) ||
                asString(currentState.introduced_subtopic_id) ||
                asString(currentState.introduced_timestamp)) && (
                <p className="text-[11px] text-ink-subtle">
                  Introduced:{' '}
                  {[
                    asString(currentState.introduced_session_id),
                    asString(currentState.introduced_subtopic_id),
                    asString(currentState.introduced_timestamp),
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </p>
              )}
            </>
          )}
        </div>
      )}
    </div>
  )
}
