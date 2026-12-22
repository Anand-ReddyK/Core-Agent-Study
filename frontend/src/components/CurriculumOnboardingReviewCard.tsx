import { useEffect, useState } from 'react'
import { CheckCircle2, Plus, Trash2, XCircle } from 'lucide-react'
import type {
  CandidateSource,
  CurriculumOnboardingReviewPayload,
  OnboardingSubjectDraft,
  OnboardingTopicDraft,
} from '../api/runtimeTypes'
import { splitCommaList } from '../lib/format'
import { SearchErrorBanner } from './SearchErrorBanner'

interface CurriculumOnboardingReviewCardProps {
  payload: CurriculumOnboardingReviewPayload
  busy?: boolean
  onApprove: (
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

  return (
    <div
      data-testid="curriculum-onboarding-review-card"
      className="space-y-4 rounded-xl border border-indigo-300 bg-white p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-200 pb-3">
        <div>
          <h4 className="text-sm font-semibold text-slate-900">
            Review AI-Generated Subject Curriculum
          </h4>
          <p className="text-xs text-slate-500">
            Edit Subject metadata, Subject Goal, Mastery Milestones, Study Cadence, Topics, and Sources before creating this isolated Subject.
          </p>
        </div>
        <span className="rounded-full bg-indigo-50 px-2.5 py-0.5 text-[11px] font-medium text-indigo-700 ring-1 ring-indigo-200">
          Draft Review
        </span>
      </div>

      <SearchErrorBanner
        errors={payload.search_errors ?? []}
        onOpenSearchSettings={onOpenSearchSettings}
      />

      {payload.validation_errors && payload.validation_errors.length > 0 && (
        <div
          role="alert"
          className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800"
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
      <section className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/50 p-3">
        <h5 className="text-xs font-semibold text-slate-800">Subject &amp; Goal</h5>
        <div className="grid gap-2.5 sm:grid-cols-2">
          <label className="block text-xs">
            <span className="font-medium text-slate-700">Subject Title</span>
            <input
              type="text"
              aria-label="Draft Subject Title"
              value={subject.title ?? ''}
              onChange={(e) => setSubject((prev) => ({ ...prev, title: e.target.value }))}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs">
            <span className="font-medium text-slate-700">Subject ID</span>
            <input
              type="text"
              aria-label="Draft Subject ID"
              value={subject.id ?? ''}
              onChange={(e) => setSubject((prev) => ({ ...prev, id: e.target.value }))}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-sm focus:border-indigo-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs sm:col-span-2">
            <span className="font-medium text-slate-700">Description</span>
            <input
              type="text"
              aria-label="Draft Subject Description"
              value={subject.description ?? ''}
              onChange={(e) => setSubject((prev) => ({ ...prev, description: e.target.value }))}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs sm:col-span-2">
            <span className="font-medium text-slate-700">Subject Goal Purpose</span>
            <input
              type="text"
              aria-label="Draft Subject Goal Purpose"
              value={subject.goal?.purpose ?? ''}
              onChange={(e) => updateGoal({ purpose: e.target.value })}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs">
            <span className="font-medium text-slate-700">Study Cadence Frequency</span>
            <input
              type="text"
              aria-label="Draft Study Cadence Frequency"
              value={subject.cadence?.frequency ?? ''}
              onChange={(e) => updateCadence({ frequency: e.target.value })}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs">
            <span className="font-medium text-slate-700">Session Minutes</span>
            <input
              type="number"
              min={5}
              aria-label="Draft Session Minutes"
              value={subject.cadence?.target_session_minutes ?? 30}
              onChange={(e) =>
                updateCadence({ target_session_minutes: Number(e.target.value) || 30 })
              }
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
            />
          </label>
        </div>

        {/* Mastery Milestones */}
        <div className="space-y-1.5 pt-1">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-700">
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
              className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-700 hover:bg-slate-50"
            >
              <Plus className="h-3 w-3" />
              Add Milestone
            </button>
          </div>
          {(subject.milestones ?? []).map((m, mIdx) => (
            <div
              key={`${m.id ?? mIdx}-${mIdx}`}
              className="grid gap-2 rounded border border-slate-200 bg-white p-2 sm:grid-cols-[1fr_1.5fr_auto]"
            >
              <input
                type="text"
                aria-label={`Milestone label ${mIdx + 1}`}
                placeholder="Label"
                value={m.label ?? ''}
                onChange={(e) => updateMilestone(mIdx, { label: e.target.value })}
                className="rounded border border-slate-300 px-2 py-1 text-xs"
              />
              <input
                type="text"
                aria-label={`Milestone description ${mIdx + 1}`}
                placeholder="Description"
                value={m.description ?? ''}
                onChange={(e) => updateMilestone(mIdx, { description: e.target.value })}
                className="rounded border border-slate-300 px-2 py-1 text-xs"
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
                className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      </section>

      {/* Topic / Subtopic Tree */}
      <section className="space-y-2.5">
        <h5 className="text-xs font-semibold text-slate-800">
          Topics &amp; Subtopics ({topics.length})
        </h5>
        {topics.map((topic, tIdx) => (
          <div
            key={`${topic.id}-${tIdx}`}
            className="space-y-2 rounded-lg border border-slate-200 bg-slate-50/40 p-3"
          >
            <div className="grid gap-2 sm:grid-cols-2">
              <label className="block text-xs">
                <span className="font-medium text-slate-700">Topic Title</span>
                <input
                  type="text"
                  aria-label={`Topic title for ${topic.id}`}
                  value={topic.title ?? ''}
                  onChange={(e) => updateTopic(tIdx, { title: e.target.value })}
                  className="mt-0.5 w-full rounded border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium focus:border-indigo-500 focus:outline-none"
                />
              </label>
              <label className="block text-xs">
                <span className="font-medium text-slate-700">Topic Description</span>
                <input
                  type="text"
                  aria-label={`Topic description for ${topic.id}`}
                  value={topic.description ?? ''}
                  onChange={(e) => updateTopic(tIdx, { description: e.target.value })}
                  className="mt-0.5 w-full rounded border border-slate-300 bg-white px-2.5 py-1 text-xs focus:border-indigo-500 focus:outline-none"
                />
              </label>
            </div>

            <div className="space-y-1.5 pl-2">
              {topic.subtopics.map((sub, sIdx) => (
                <div
                  key={`${sub.id}-${sIdx}`}
                  className="space-y-1.5 rounded border border-slate-200 bg-white p-2.5"
                >
                  <div className="grid gap-2 sm:grid-cols-2">
                    <label className="block text-[11px]">
                      <span className="font-medium text-slate-600">
                        Subtopic Title ({sub.id})
                      </span>
                      <input
                        type="text"
                        aria-label={`Subtopic title for ${sub.id}`}
                        value={sub.title ?? ''}
                        onChange={(e) => updateSubtopic(tIdx, sIdx, { title: e.target.value })}
                        className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 text-xs focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                    <label className="block text-[11px]">
                      <span className="font-medium text-slate-600">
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
                        className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 font-mono text-[11px] focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                  </div>
                  <label className="block text-[11px]">
                    <span className="font-medium text-slate-600">Outcomes (key: text per line)</span>
                    <textarea
                      rows={1}
                      aria-label={`Outcomes for ${sub.id}`}
                      value={Object.entries(sub.outcomes ?? {})
                        .map(([k, v]) => `${k}: ${v}`)
                        .join('\n')}
                      onChange={(e) => {
                        const outcomes: Record<string, string> = {}
                        e.target.value
                          .split('\n')
                          .map((l) => l.trim())
                          .filter(Boolean)
                          .forEach((line, idx) => {
                            const colon = line.indexOf(':')
                            if (colon > 0) {
                              outcomes[line.slice(0, colon).trim()] = line.slice(colon + 1).trim()
                            } else {
                              outcomes[`o${idx + 1}`] = line
                            }
                          })
                        updateSubtopic(tIdx, sIdx, { outcomes })
                      }}
                      className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 text-[11px] focus:border-indigo-500 focus:outline-none"
                    />
                  </label>
                </div>
              ))}
            </div>
          </div>
        ))}
      </section>

      {/* Sources */}
      <section className="space-y-2 rounded-lg border border-slate-200 bg-slate-50/50 p-3">
        <h5 className="text-xs font-semibold text-slate-800">
          Candidate Sources ({sources.length})
        </h5>
        {sources.length === 0 ? (
          <p className="text-xs text-slate-500">No sources attached.</p>
        ) : (
          <ul className="space-y-1.5">
            {sources.map((src, sIdx) => (
              <li
                key={`${src.id}-${sIdx}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              >
                <div className="min-w-0 space-y-0.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="font-mono font-semibold text-slate-800">{src.id}</span>
                    <span className="text-slate-700">{src.title || src.id}</span>
                  </div>
                  {src.url && (
                    <a
                      href={src.url}
                      target="_blank"
                      rel="noreferrer"
                      className="block truncate font-mono text-[11px] text-indigo-600 hover:underline"
                    >
                      {src.url}
                    </a>
                  )}
                </div>
                <button
                  type="button"
                  aria-label={`Remove onboarding source ${src.id}`}
                  onClick={() => setSources((prev) => prev.filter((_, i) => i !== sIdx))}
                  className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-slate-200 pt-3">
        <button
          type="button"
          disabled={busy}
          onClick={onCancel}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          <XCircle className="h-3.5 w-3.5" />
          Cancel
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => onApprove(subject, topics, sources)}
          className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white shadow-xs hover:bg-indigo-700 disabled:opacity-50"
        >
          <CheckCircle2 className="h-3.5 w-3.5" />
          {busy ? 'Creating…' : 'Approve & Create Subject'}
        </button>
      </div>
    </div>
  )
}
