import { useEffect, useState } from 'react'
import { AlertTriangle, CheckCircle2, Plus, RefreshCw, Trash2, XCircle } from 'lucide-react'
import type {
  CandidateSource,
  CurriculumOnboardingReviewPayload,
  OnboardingSubjectDraft,
  OnboardingTopicDraft,
} from '../api/runtimeTypes'
import { safeHttpUrl, splitCommaList } from '../lib/format'
import { DEFAULT_STUDY_CADENCE } from '../features/subjects/subjectCadence'
import { OutcomesTextarea } from './KnowledgePackEditors'
import { SearchErrorBanner } from './SearchErrorBanner'

interface CurriculumOnboardingReviewCardProps {
  payload: CurriculumOnboardingReviewPayload
  busy?: boolean
  onApprove: (
    subject: OnboardingSubjectDraft,
    topics: OnboardingTopicDraft[],
    sources: CandidateSource[],
  ) => void
  onRetryResearch?: (
    subject: OnboardingSubjectDraft,
    topics: OnboardingTopicDraft[],
    sources: CandidateSource[],
  ) => void
  onCancel: () => void
  onOpenSearchSettings?: () => void
}

function cloneSubject(s: OnboardingSubjectDraft): OnboardingSubjectDraft {
  return {
    ...s,
    goal: { ...(s.goal ?? {}) },
    cadence: { ...(s.cadence ?? {}) },
    milestones: (s.milestones ?? []).map((m) => ({ ...m })),
  }
}

function cloneTopics(topics: OnboardingTopicDraft[]): OnboardingTopicDraft[] {
  return topics.map((t) => ({
    ...t,
    subtopics: (t.subtopics ?? []).map((s) => ({
      ...s,
      outcomes: { ...(s.outcomes ?? {}) },
      prerequisites: [...(s.prerequisites ?? [])],
      source_ids: [...(s.source_ids ?? [])],
    })),
  }))
}

export function CurriculumOnboardingReviewCard({
  payload,
  busy = false,
  onApprove,
  onRetryResearch,
  onCancel,
  onOpenSearchSettings,
}: CurriculumOnboardingReviewCardProps) {
  const [subject, setSubject] = useState<OnboardingSubjectDraft>(() =>
    cloneSubject(payload.subject ?? {}),
  )
  const [topics, setTopics] = useState<OnboardingTopicDraft[]>(() =>
    cloneTopics(payload.topics ?? []),
  )
  const [sources, setSources] = useState<CandidateSource[]>(() =>
    (payload.sources ?? []).map((s) => ({ ...s })),
  )

  useEffect(() => {
    setSubject(cloneSubject(payload.subject ?? {}))
    setTopics(cloneTopics(payload.topics ?? []))
    setSources((payload.sources ?? []).map((s) => ({ ...s })))
  }, [payload])

  const updateGoal = (patch: Partial<NonNullable<OnboardingSubjectDraft['goal']>>) => {
    setSubject((prev) => ({
      ...prev,
      goal: { ...(prev.goal ?? {}), ...patch },
    }))
  }

  const updateCadence = (patch: Partial<NonNullable<OnboardingSubjectDraft['cadence']>>) => {
    setSubject((prev) => ({
      ...prev,
      cadence: { ...(prev.cadence ?? {}), ...patch },
    }))
  }

  const updateMilestone = (
    idx: number,
    patch: Partial<NonNullable<OnboardingSubjectDraft['milestones']>[number]>,
  ) => {
    setSubject((prev) => ({
      ...prev,
      milestones: (prev.milestones ?? []).map((m, i) => (i === idx ? { ...m, ...patch } : m)),
    }))
  }

  const updateTopic = (idx: number, patch: Partial<OnboardingTopicDraft>) => {
    setTopics((prev) => prev.map((t, i) => (i === idx ? { ...t, ...patch } : t)))
  }

  const updateSubtopic = (
    topicIdx: number,
    subIdx: number,
    patch: Partial<OnboardingTopicDraft['subtopics'][number]>,
  ) => {
    setTopics((prev) =>
      prev.map((t, ti) =>
        ti === topicIdx
          ? {
              ...t,
              subtopics: t.subtopics.map((s, si) =>
                si === subIdx ? { ...s, ...patch } : s,
              ),
            }
          : t,
      ),
    )
  }

  const addTopic = () => {
    setTopics((prev) => {
      const nextIdx = prev.length + 1
      const prefix = subject.id ? `${subject.id}.` : ''
      return [
        ...prev,
        {
          id: `${prefix}topic-${nextIdx}`,
          title: '',
          description: '',
          order_index: prev.length,
          subtopics: [],
        },
      ]
    })
  }

  const removeTopic = (idx: number) => {
    setTopics((prev) => prev.filter((_, i) => i !== idx))
  }

  const addSubtopic = (topicIdx: number) => {
    setTopics((prev) =>
      prev.map((t, ti) => {
        if (ti !== topicIdx) return t
        const nextIdx = t.subtopics.length + 1
        return {
          ...t,
          subtopics: [
            ...t.subtopics,
            {
              id: `${t.id || 'topic'}.sub-${nextIdx}`,
              title: '',
              description: '',
              order_index: t.subtopics.length,
              tier: 'core',
              outcomes: {},
              prerequisites: [],
              source_ids: [],
            },
          ],
        }
      }),
    )
  }

  const removeSubtopic = (topicIdx: number, subIdx: number) => {
    setTopics((prev) =>
      prev.map((t, ti) =>
        ti === topicIdx
          ? { ...t, subtopics: t.subtopics.filter((_, si) => si !== subIdx) }
          : t,
      ),
    )
  }

  const addSource = () => {
    setSources((prev) => [
      ...prev,
      {
        id: `SRC-${prev.length + 1}`,
        title: '',
        url: '',
        authority_type: 'reference',
        evidence_quality: 'reference',
      },
    ])
  }

  const updateSource = (idx: number, patch: Partial<CandidateSource>) => {
    setSources((prev) => prev.map((s, i) => (i === idx ? { ...s, ...patch } : s)))
  }

  const readSources = payload.read_sources ?? []
  const groundingBlocked = payload.grounding_ready === false
  const hasSearchErrorBanner = (payload.search_errors ?? []).length > 0

  return (
    <div
      data-testid="curriculum-onboarding-review-card"
      className="space-y-4 rounded-xl border border-primary-line-strong bg-surface p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-line pb-3">
        <div>
          <h4 className="text-sm font-semibold text-ink">
            Review AI-Generated Subject Curriculum
          </h4>
          <p className="text-xs text-ink-subtle">
            Edit Subject metadata, Subject Goal, Mastery Milestones, Study Cadence, Topics, and Sources before creating this isolated Subject.
          </p>
        </div>
        <span className="rounded-full bg-primary-soft px-2.5 py-0.5 text-[11px] font-medium text-primary-strong ring-1 ring-primary-line">
          Draft Review
        </span>
      </div>

      <SearchErrorBanner
        errors={payload.search_errors ?? []}
        onOpenSearchSettings={onOpenSearchSettings}
      />

      {groundingBlocked && (
        <div
          role="alert"
          data-testid="onboarding-grounding-blocked"
          className="rounded-lg border border-warning-line-strong bg-warning-soft px-3.5 py-2.5 text-xs text-warning-text-darkest"
        >
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning-text" />
            <div className="space-y-1">
              <p className="font-semibold">
                Create Subject blocked: source grounding required
              </p>
              <p className="text-warning-text-deep">
                AI creation requires a working search provider and source material that was actually
                read. Your draft is preserved; fix search settings and retry research before creating
                the Subject.
              </p>
              <div className="flex flex-wrap items-center gap-2 pt-1">
                {onRetryResearch && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onRetryResearch(subject, topics, sources)}
                    className="inline-flex items-center gap-1 rounded-md bg-primary-solid px-2.5 py-1 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    Retry Research
                  </button>
                )}
                {!hasSearchErrorBanner && onOpenSearchSettings && (
                  <button
                    type="button"
                    onClick={onOpenSearchSettings}
                    className="inline-flex items-center gap-1 rounded-md border border-warning-line-emphasis bg-surface px-2.5 py-1 text-xs font-medium text-warning-text-darker hover:bg-warning-soft-hover"
                  >
                    Open Search Settings
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {payload.validation_errors && payload.validation_errors.length > 0 && (
        <div
          role="alert"
          className="rounded-lg border border-danger-line bg-danger-soft px-3.5 py-2.5 text-xs text-danger-text-deep"
        >
          <p className="font-semibold">Validation Errors</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-4">
            {payload.validation_errors.map((err, i) => (
              <li key={i}>{err}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Subject Metadata, Goal, Cadence */}
      <section className="space-y-3 rounded-lg border border-line bg-surface-subtle/50 p-3">
        <h5 className="text-xs font-semibold text-ink-soft">Subject &amp; Goal</h5>
        <div className="grid gap-2.5 sm:grid-cols-2">
          <label className="block text-xs">
            <span className="font-medium text-ink-secondary">Subject Title</span>
            <input
              type="text"
              aria-label="Draft Subject Title"
              value={subject.title ?? ''}
              onChange={(e) => setSubject((prev) => ({ ...prev, title: e.target.value }))}
              className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm focus:border-primary-focus focus:outline-none"
            />
          </label>
          <label className="block text-xs">
            <span className="font-medium text-ink-secondary">Subject ID</span>
            <input
              type="text"
              aria-label="Draft Subject ID"
              value={subject.id ?? ''}
              onChange={(e) => setSubject((prev) => ({ ...prev, id: e.target.value }))}
              className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-sm focus:border-primary-focus focus:outline-none"
            />
          </label>
          <label className="block text-xs sm:col-span-2">
            <span className="font-medium text-ink-secondary">Description</span>
            <input
              type="text"
              aria-label="Draft Subject Description"
              value={subject.description ?? ''}
              onChange={(e) => setSubject((prev) => ({ ...prev, description: e.target.value }))}
              className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm focus:border-primary-focus focus:outline-none"
            />
          </label>
          <label className="block text-xs sm:col-span-2">
            <span className="font-medium text-ink-secondary">Subject Goal Purpose</span>
            <input
              type="text"
              aria-label="Draft Subject Goal Purpose"
              value={subject.goal?.purpose ?? ''}
              onChange={(e) => updateGoal({ purpose: e.target.value })}
              className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm focus:border-primary-focus focus:outline-none"
            />
          </label>
          <label className="block text-xs">
            <span className="font-medium text-ink-secondary">Urgency</span>
            <select
              aria-label="Draft Subject Goal Urgency"
              value={subject.goal?.urgency ?? 'medium'}
              onChange={(e) => updateGoal({ urgency: e.target.value })}
              className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm focus:border-primary-focus focus:outline-none"
            >
              <option value="low">low</option>
              <option value="medium">medium</option>
              <option value="high">high</option>
            </select>
          </label>
          <label className="block text-xs">
            <span className="font-medium text-ink-secondary">Target Depth</span>
            <select
              aria-label="Draft Subject Goal Target Depth"
              value={subject.goal?.target_depth ?? 'practical'}
              onChange={(e) => updateGoal({ target_depth: e.target.value })}
              className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm focus:border-primary-focus focus:outline-none"
            >
              <option value="practical">practical</option>
              <option value="deep">deep</option>
            </select>
          </label>
          <label className="block text-xs">
            <span className="font-medium text-ink-secondary">Target Date</span>
            <input
              type="date"
              aria-label="Draft Subject Goal Target Date"
              value={subject.goal?.target_date ?? ''}
              onChange={(e) => updateGoal({ target_date: e.target.value || null })}
              className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm focus:border-primary-focus focus:outline-none"
            />
          </label>
          <label className="block text-xs">
            <span className="font-medium text-ink-secondary">Study Cadence Frequency</span>
            <input
              type="text"
              aria-label="Draft Study Cadence Frequency"
              value={subject.cadence?.frequency ?? ''}
              onChange={(e) => updateCadence({ frequency: e.target.value })}
              className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm focus:border-primary-focus focus:outline-none"
            />
          </label>
          <label className="block text-xs">
            <span className="font-medium text-ink-secondary">Session Minutes</span>
            <input
              type="number"
              min={5}
              aria-label="Draft Session Minutes"
              value={
                subject.cadence?.target_session_minutes ?? DEFAULT_STUDY_CADENCE.target_session_minutes
              }
              onChange={(e) =>
                updateCadence({
                  target_session_minutes:
                    Number(e.target.value) || DEFAULT_STUDY_CADENCE.target_session_minutes,
                })
              }
              className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm focus:border-primary-focus focus:outline-none"
            />
          </label>
        </div>

        {/* Mastery Milestones */}
        <div className="space-y-1.5 pt-1">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-ink-secondary">
              Mastery Milestones ({subject.milestones?.length ?? 0})
            </span>
            <button
              type="button"
              onClick={() =>
                setSubject((prev) => ({
                  ...prev,
                  milestones: [
                    ...(prev.milestones ?? []),
                    {
                      id: `milestone-${(prev.milestones?.length ?? 0) + 1}`,
                      label: '',
                      description: '',
                      default_level: 2.0,
                    },
                  ],
                }))
              }
              className="inline-flex items-center gap-1 rounded border border-line-strong bg-surface px-2 py-0.5 text-[11px] font-medium text-ink-secondary hover:bg-surface-subtle"
            >
              <Plus className="h-3 w-3" />
              Add Milestone
            </button>
          </div>
          {(subject.milestones ?? []).map((m, mIdx) => (
            <div
              key={`${m.id ?? mIdx}-${mIdx}`}
              className="grid gap-2 rounded border border-line bg-surface p-2 sm:grid-cols-[1fr_1.5fr_auto]"
            >
              <input
                type="text"
                aria-label={`Milestone label ${mIdx + 1}`}
                placeholder="Label"
                value={m.label ?? ''}
                onChange={(e) => updateMilestone(mIdx, { label: e.target.value })}
                className="rounded border border-line-strong px-2 py-1 text-xs"
              />
              <input
                type="text"
                aria-label={`Milestone description ${mIdx + 1}`}
                placeholder="Description"
                value={m.description ?? ''}
                onChange={(e) => updateMilestone(mIdx, { description: e.target.value })}
                className="rounded border border-line-strong px-2 py-1 text-xs"
              />
              <button
                type="button"
                aria-label={`Remove milestone ${mIdx + 1}`}
                onClick={() =>
                  setSubject((prev) => ({
                    ...prev,
                    milestones: (prev.milestones ?? []).filter((_, i) => i !== mIdx),
                  }))
                }
                className="rounded p-1 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      </section>

      {/* Topic / Subtopic Tree */}
      <section className="space-y-2.5">
        <div className="flex items-center justify-between">
          <h5 className="text-xs font-semibold text-ink-soft">
            Topics &amp; Subtopics ({topics.length})
          </h5>
          <button
            type="button"
            onClick={addTopic}
            className="inline-flex items-center gap-1 rounded border border-line-strong bg-surface px-2 py-0.5 text-[11px] font-medium text-ink-secondary hover:bg-surface-subtle"
          >
            <Plus className="h-3 w-3" />
            Add Topic
          </button>
        </div>
        {topics.map((topic, tIdx) => (
          <div
            key={tIdx}
            className="space-y-2 rounded-lg border border-line bg-surface-subtle/40 p-3"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="grid flex-1 gap-2 sm:grid-cols-3">
                <label className="block text-xs">
                  <span className="font-medium text-ink-secondary">Topic ID</span>
                  <input
                    type="text"
                    aria-label={`Topic ID ${tIdx + 1}`}
                    value={topic.id ?? ''}
                    onChange={(e) => updateTopic(tIdx, { id: e.target.value })}
                    className="mt-0.5 w-full rounded border border-line-strong bg-surface px-2 py-1 font-mono text-xs focus:border-primary-focus focus:outline-none"
                  />
                </label>
                <label className="block text-xs">
                  <span className="font-medium text-ink-secondary">Topic Title</span>
                  <input
                    type="text"
                    aria-label={`Topic title for ${topic.id}`}
                    value={topic.title ?? ''}
                    onChange={(e) => updateTopic(tIdx, { title: e.target.value })}
                    className="mt-0.5 w-full rounded border border-line-strong bg-surface px-2.5 py-1 text-xs font-medium focus:border-primary-focus focus:outline-none"
                  />
                </label>
                <label className="block text-xs">
                  <span className="font-medium text-ink-secondary">Topic Description</span>
                  <input
                    type="text"
                    aria-label={`Topic description for ${topic.id}`}
                    value={topic.description ?? ''}
                    onChange={(e) => updateTopic(tIdx, { description: e.target.value })}
                    className="mt-0.5 w-full rounded border border-line-strong bg-surface px-2.5 py-1 text-xs focus:border-primary-focus focus:outline-none"
                  />
                </label>
              </div>
              <button
                type="button"
                aria-label={`Remove topic ${topic.id || tIdx + 1}`}
                onClick={() => removeTopic(tIdx)}
                className="mt-4 rounded p-1 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>

            <div className="space-y-1.5 pl-2">
              {topic.subtopics.map((sub, sIdx) => (
                <div
                  key={sIdx}
                  className="space-y-1.5 rounded border border-line bg-surface p-2.5"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="grid flex-1 gap-2 sm:grid-cols-3">
                      <label className="block text-[11px]">
                        <span className="font-medium text-ink-muted">Subtopic ID</span>
                        <input
                          type="text"
                          aria-label={`Subtopic ID ${tIdx + 1}-${sIdx + 1}`}
                          value={sub.id ?? ''}
                          onChange={(e) => updateSubtopic(tIdx, sIdx, { id: e.target.value })}
                          className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 font-mono text-[11px] focus:border-primary-focus focus:outline-none"
                        />
                      </label>
                      <label className="block text-[11px]">
                        <span className="font-medium text-ink-muted">
                          Subtopic Title ({sub.id})
                        </span>
                        <input
                          type="text"
                          aria-label={`Subtopic title for ${sub.id}`}
                          value={sub.title ?? ''}
                          onChange={(e) => updateSubtopic(tIdx, sIdx, { title: e.target.value })}
                          className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 text-xs focus:border-primary-focus focus:outline-none"
                        />
                      </label>
                      <label className="block text-[11px]">
                        <span className="font-medium text-ink-muted">Tier</span>
                        <select
                          aria-label={`Tier for ${sub.id}`}
                          value={sub.tier ?? 'core'}
                          onChange={(e) => updateSubtopic(tIdx, sIdx, { tier: e.target.value })}
                          className="mt-0.5 w-full rounded border border-line-strong bg-surface px-2 py-1 text-[11px] focus:border-primary-focus focus:outline-none"
                        >
                          <option value="core">core</option>
                          <option value="prepared">prepared</option>
                          <option value="expert">expert</option>
                        </select>
                      </label>
                    </div>
                    <button
                      type="button"
                      aria-label={`Remove subtopic ${sub.id || sIdx + 1}`}
                      onClick={() => removeSubtopic(tIdx, sIdx)}
                      className="mt-4 rounded p-1 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                  <div className="grid gap-2 sm:grid-cols-2">
                    <label className="block text-[11px]">
                      <span className="font-medium text-ink-muted">
                        Prerequisites (comma-separated)
                      </span>
                      <input
                        type="text"
                        aria-label={`Prerequisites for ${sub.id}`}
                        value={(sub.prerequisites ?? []).join(', ')}
                        onChange={(e) =>
                          updateSubtopic(tIdx, sIdx, {
                            prerequisites: splitCommaList(e.target.value),
                          })
                        }
                        className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 font-mono text-[11px] focus:border-primary-focus focus:outline-none"
                      />
                    </label>
                    <label className="block text-[11px]">
                      <span className="font-medium text-ink-muted">
                        Source IDs (comma-separated)
                      </span>
                      <input
                        type="text"
                        aria-label={`Source IDs for ${sub.id}`}
                        value={(sub.source_ids ?? []).join(', ')}
                        onChange={(e) =>
                          updateSubtopic(tIdx, sIdx, {
                            source_ids: splitCommaList(e.target.value),
                          })
                        }
                        className="mt-0.5 w-full rounded border border-line-strong px-2 py-1 font-mono text-[11px] focus:border-primary-focus focus:outline-none"
                      />
                    </label>
                  </div>
                  <label className="block text-[11px]">
                    <span className="font-medium text-ink-muted">Outcomes (key: text per line)</span>
                    <OutcomesTextarea
                      rows={1}
                      ariaLabel={`Outcomes for ${sub.id}`}
                      outcomes={sub.outcomes}
                      onChange={(outcomes) => updateSubtopic(tIdx, sIdx, { outcomes })}
                    />
                  </label>
                </div>
              ))}
              <button
                type="button"
                onClick={() => addSubtopic(tIdx)}
                className="inline-flex items-center gap-1 rounded border border-line-strong bg-surface px-2 py-0.5 text-[11px] font-medium text-ink-secondary hover:bg-surface-subtle"
              >
                <Plus className="h-3 w-3" />
                Add Subtopic
              </button>
            </div>
          </div>
        ))}
      </section>

      {/* Read source material */}
      {readSources.length > 0 && (
        <section
          data-testid="curriculum-read-sources"
          className="space-y-2 rounded-lg border border-success-line bg-success-soft/30 p-3"
        >
          <h5 className="text-xs font-semibold text-ink-soft">
            Read Source Material ({readSources.length})
          </h5>
          <ul className="space-y-2">
            {readSources.map((readSource, idx) => {
              const href = safeHttpUrl(readSource.url)
              const label =
                readSource.title || readSource.source_id || readSource.id || `Source ${idx + 1}`
              return (
                <li
                  key={`${readSource.source_id ?? readSource.id ?? idx}`}
                  className="space-y-1 rounded border border-line bg-surface px-2.5 py-2 text-xs"
                >
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="rounded bg-success-soft px-1.5 py-0.5 text-[10px] font-semibold text-success-text-strong">
                      Read
                    </span>
                    <span className="font-medium text-ink-secondary">{label}</span>
                    {readSource.kind === 'local_document' && (
                      <span className="rounded bg-surface-muted px-1.5 py-0.5 text-[10px] text-ink-muted">
                        Local document
                      </span>
                    )}
                    <span className="font-mono text-[10px] text-ink-faint">
                      {readSource.source_id || readSource.id}
                    </span>
                  </div>
                  {readSource.url && href && (
                    <a
                      href={href}
                      target="_blank"
                      rel="noreferrer"
                      className="block truncate font-mono text-[11px] text-primary hover:underline"
                    >
                      {readSource.url}
                    </a>
                  )}
                  <p className="whitespace-pre-wrap text-ink-muted">
                    {readSource.excerpt}
                  </p>
                </li>
              )
            })}
          </ul>
        </section>
      )}

      {/* Sources */}
      <section className="space-y-2 rounded-lg border border-line bg-surface-subtle/50 p-3">
        <div className="flex items-center justify-between">
          <h5 className="text-xs font-semibold text-ink-soft">
            Candidate Sources ({sources.length})
          </h5>
          <button
            type="button"
            onClick={addSource}
            className="inline-flex items-center gap-1 rounded border border-line-strong bg-surface px-2 py-0.5 text-[11px] font-medium text-ink-secondary hover:bg-surface-subtle"
          >
            <Plus className="h-3 w-3" />
            Add Source
          </button>
        </div>
        {sources.length === 0 ? (
          <p className="text-xs text-ink-subtle">No sources attached.</p>
        ) : (
          <ul className="space-y-1.5">
            {sources.map((src, sIdx) => {
              const safeHref = safeHttpUrl(src.url)
              return (
                <li
                  key={sIdx}
                  className="space-y-1.5 rounded border border-line bg-surface px-2.5 py-2 text-xs"
                >
                  <div className="grid gap-2 sm:grid-cols-[1fr_1.5fr_auto]">
                    <input
                      type="text"
                      aria-label={`Source ID ${sIdx + 1}`}
                      placeholder="SRC-ID"
                      value={src.id ?? ''}
                      onChange={(e) => updateSource(sIdx, { id: e.target.value })}
                      className="rounded border border-line-strong px-2 py-1 font-mono text-[11px]"
                    />
                    <input
                      type="text"
                      aria-label={`Source title ${sIdx + 1}`}
                      placeholder="Title"
                      value={src.title ?? ''}
                      onChange={(e) => updateSource(sIdx, { title: e.target.value })}
                      className="rounded border border-line-strong px-2 py-1 text-xs"
                    />
                    <button
                      type="button"
                      aria-label={`Remove onboarding source ${src.id}`}
                      onClick={() => setSources((prev) => prev.filter((_, i) => i !== sIdx))}
                      className="rounded p-1 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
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
                      aria-label={`Source URL ${sIdx + 1}`}
                      placeholder="https://..."
                      value={src.url ?? ''}
                      onChange={(e) => updateSource(sIdx, { url: e.target.value })}
                      className="min-w-0 flex-1 rounded border border-line-strong px-2 py-1 font-mono text-[11px]"
                    />
                    {src.url &&
                      (safeHref ? (
                        <a
                          href={safeHref}
                          target="_blank"
                          rel="noreferrer"
                          className="truncate font-mono text-[11px] text-primary hover:underline"
                        >
                          Open
                        </a>
                      ) : (
                        <span className="truncate font-mono text-[11px] text-ink-subtle">
                          Unsafe URL
                        </span>
                      ))}
                  </div>
                </li>
              )
            })}
          </ul>
        )}
      </section>

      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line pt-3">
        <button
          type="button"
          disabled={busy}
          onClick={onCancel}
          className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-3.5 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-subtle disabled:opacity-50"
        >
          <XCircle className="h-3.5 w-3.5" />
          Cancel
        </button>
        <button
          type="button"
          disabled={busy || groundingBlocked}
          onClick={() => onApprove(subject, topics, sources)}
          className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-4 py-2 text-xs font-medium text-on-accent shadow-xs hover:bg-primary-solid-hover disabled:opacity-50"
        >
          <CheckCircle2 className="h-3.5 w-3.5" />
          {busy ? 'Creating…' : 'Approve & Create Subject'}
        </button>
      </div>
    </div>
  )
}
