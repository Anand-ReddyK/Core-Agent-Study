import { useEffect, useMemo, useState } from 'react'
import { BookOpen, FileText, Link2, ShieldCheck, Target } from 'lucide-react'
import { api, getErrorMessage } from '../api/client'
import type {
  CurriculumTreeResponse,
  LearningRecordDetailResponse,
  LearningRecordResponse,
  SubjectGoal,
  SubjectResponse,
} from '../api/types'
import { normalizeMissionGoal } from '../features/subjects/subjectMission'
import { FeedbackBanner } from './ui/FeedbackBanner'

interface LearningRecordsTabProps {
  subject: SubjectResponse
  curriculum: CurriculumTreeResponse | null
  records: LearningRecordResponse[]
}

const RECORD_TYPE_LABELS: Record<string, string> = {
  understanding: 'Demonstrated understanding',
  prior_knowledge: 'Prior knowledge',
  misconception_correction: 'Corrected misconception',
  mission_change: 'Mission change',
  synthesis: 'Synthesis outcome',
}

const SOURCE_LABELS: Record<string, string> = {
  agent: 'Study agent',
  learner_requested: 'Learner-requested through agent',
  mission_change: 'Mission change flow',
}

function StatusBadge({ status }: { status: string }) {
  const active = status === 'active'
  return (
    <span
      className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${
        active
          ? 'border-success-line bg-success-soft text-success-text-deep'
          : 'border-warning-line bg-warning-soft text-warning-text-deep'
      }`}
    >
      {active ? 'Active' : 'Superseded'}
    </span>
  )
}

function dataText(data: Record<string, unknown>, key: string): string | null {
  const value = data[key]
  return typeof value === 'string' && value.trim() ? value.trim() : null
}

function missionSnapshot(data: Record<string, unknown>): SubjectGoal | null {
  const raw = data.mission
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  return normalizeMissionGoal(raw as Partial<SubjectGoal>)
}

function missionHasContent(mission: SubjectGoal): boolean {
  return Boolean(
    mission.why ||
      mission.success_looks_like.length > 0 ||
      mission.constraints.length > 0 ||
      mission.out_of_scope.length > 0,
  )
}

function MisconceptionSection({ data }: { data: Record<string, unknown> }) {
  const misconceptionId = dataText(data, 'misconception_id')
  const resolution = dataText(data, 'resolution')
  if (!misconceptionId && !resolution) return null
  return (
    <section
      data-testid="learning-record-misconception"
      className="rounded-lg border border-line-subtle bg-surface-subtle/50 p-3.5"
    >
      <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
        <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
        Corrected misconception
      </h3>
      <dl className="mt-2 grid gap-1.5 text-sm text-ink-secondary sm:grid-cols-[minmax(0,auto)_minmax(0,1fr)] sm:gap-x-4">
        {misconceptionId && (
          <div className="contents">
            <dt className="text-[11px] font-medium text-ink-subtle">Misconception</dt>
            <dd className="break-words font-mono text-xs">{misconceptionId}</dd>
          </div>
        )}
        {resolution && (
          <div className="contents">
            <dt className="text-[11px] font-medium text-ink-subtle">Resolution</dt>
            <dd className="break-words leading-6">{resolution}</dd>
          </div>
        )}
      </dl>
    </section>
  )
}

function MissionSection({
  subject,
  detail,
}: {
  subject: SubjectResponse
  detail: LearningRecordDetailResponse
}) {
  const mission = missionSnapshot(detail.data)
  const rows: Array<[string, string[]]> = mission
    ? [
        ['Success looks like', mission.success_looks_like],
        ['Constraints', mission.constraints],
        ['Out of scope', mission.out_of_scope],
      ]
    : []
  return (
    <section
      data-testid="learning-record-mission"
      className="rounded-lg border border-line-subtle bg-surface-subtle/50 p-3.5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
          <Target className="h-3.5 w-3.5" aria-hidden="true" />
          Mission snapshot
        </h3>
        <a
          href={`#/subjects/${encodeURIComponent(subject.id)}/edit`}
          className="rounded-md px-1.5 py-0.5 text-xs font-medium text-primary-strong transition hover:bg-primary-soft focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-focus"
        >
          Open Mission
        </a>
      </div>
      {!mission ? (
        <p className="mt-2 text-sm text-ink-muted">
          This record does not include a Mission snapshot.
        </p>
      ) : !missionHasContent(mission) ? (
        <p className="mt-2 text-sm text-ink-muted">
          Mission cleared — no Mission fields are set.
        </p>
      ) : (
        <dl className="mt-2.5 grid gap-2 text-sm text-ink-secondary sm:grid-cols-2">
          <div className="sm:col-span-2">
            <dt className="text-[11px] font-medium text-ink-subtle">Why</dt>
            <dd className="mt-0.5 break-words">{mission.why || 'Not recorded'}</dd>
          </div>
          {rows.map(([label, items]) => (
            <div key={label}>
              <dt className="text-[11px] font-medium text-ink-subtle">{label}</dt>
              <dd className="mt-0.5 break-words">
                {items.length > 0 ? (
                  <ul className="list-disc space-y-0.5 pl-4">
                    {items.map((item) => (
                      <li key={item}>{item}</li>
                    ))}
                  </ul>
                ) : (
                  'None recorded'
                )}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </section>
  )
}

export function LearningRecordsTab({
  subject,
  curriculum,
  records,
}: LearningRecordsTabProps) {
  const subtopics = useMemo(
    () => (curriculum?.topics ?? []).flatMap((topic) => topic.subtopics),
    [curriculum],
  )
  const subtopicTitles = useMemo(
    () => new Map(subtopics.map((subtopic) => [subtopic.id, subtopic.title])),
    [subtopics],
  )
  const outcomeLabels = useMemo(() => {
    const labels = new Map<string, string>()
    for (const subtopic of subtopics) {
      for (const [key, statement] of Object.entries(subtopic.outcomes ?? {})) {
        if (!labels.has(key)) {
          labels.set(
            key,
            statement.trim() ? `${statement}` : `${subtopic.title} · ${key}`,
          )
        }
      }
    }
    return labels
  }, [subtopics])
  const outcomeOptions = useMemo(
    () => [...outcomeLabels.entries()].map(([id, label]) => ({ id, label })),
    [outcomeLabels],
  )

  const [subtopicFilter, setSubtopicFilter] = useState('')
  const [outcomeFilter, setOutcomeFilter] = useState('')
  const [selectedId, setSelectedId] = useState<string | null>(records[0]?.id ?? null)
  const [detail, setDetail] = useState<LearningRecordDetailResponse | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [evidenceSessions, setEvidenceSessions] = useState<Record<string, string | null>>({})

  const filteredRecords = useMemo(
    () =>
      records
        .filter(
          (record) =>
            !subtopicFilter || record.subtopic_ids.includes(subtopicFilter),
        )
        .filter(
          (record) => !outcomeFilter || record.outcome_ids.includes(outcomeFilter),
        ),
    [records, subtopicFilter, outcomeFilter],
  )

  useEffect(() => {
    if (!filteredRecords.some((record) => record.id === selectedId)) {
      setSelectedId(filteredRecords[0]?.id ?? null)
    }
  }, [filteredRecords, selectedId])

  useEffect(() => {
    if (!selectedId) {
      setDetail(null)
      setDetailError(null)
      setDetailLoading(false)
      return
    }
    const controller = new AbortController()
    setDetail(null)
    setDetailError(null)
    setDetailLoading(true)
    void api.learningRecords
      .get(subject.id, selectedId, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return
        setDetail(result)
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        setDetailError(getErrorMessage(err))
      })
      .finally(() => {
        if (!controller.signal.aborted) setDetailLoading(false)
      })
    return () => controller.abort()
  }, [subject.id, selectedId])

  const detailId = detail?.id
  const detailHasEvidence = Boolean(detail && detail.evidence_ids.length > 0)
  useEffect(() => {
    if (!detailHasEvidence) {
      setEvidenceSessions({})
      return
    }
    const controller = new AbortController()
    void api
      .getSubjectEvidence(subject.id, undefined, controller.signal)
      .then((items) => {
        if (controller.signal.aborted) return
        const next: Record<string, string | null> = {}
        for (const item of items) next[item.evidence_id] = item.session_id
        setEvidenceSessions(next)
      })
      .catch(() => {
        if (!controller.signal.aborted) setEvidenceSessions({})
      })
    return () => controller.abort()
  }, [subject.id, detailId, detailHasEvidence])

  const liveSessionHref = (sessionId: string) =>
    `#/subjects/${encodeURIComponent(subject.id)}/live/${encodeURIComponent(sessionId)}`

  const activeFilterCount = [subtopicFilter, outcomeFilter].filter(Boolean).length

  if (records.length === 0) {
    return (
      <div
        data-testid="learning-records-workspace"
        className="rounded-xl border border-dashed border-line-strong bg-surface px-6 py-10 text-center shadow-xs"
      >
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-surface-muted text-ink-subtle">
          <BookOpen className="h-5 w-5" aria-hidden="true" />
        </div>
        <h2 className="mt-3 text-base font-semibold text-ink">No Learning Records yet</h2>
        <p className="mx-auto mt-1.5 max-w-xl text-sm leading-6 text-ink-muted">
          Learning Records are written by study agents only when meaningful understanding,
          prior knowledge, a corrected misconception, or a Mission shift changes future
          teaching. They are read-only here; ask the agent to record or correct one.
        </p>
      </div>
    )
  }

  return (
    <div
      data-testid="learning-records-workspace"
      className="grid gap-4 lg:grid-cols-[310px_minmax(0,1fr)]"
    >
      <aside className="overflow-hidden rounded-xl border border-line bg-surface shadow-xs">
        <div className="border-b border-line-subtle bg-surface-subtle px-3.5 py-3">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-ink-soft">Learning Records</h2>
            <span className="inline-flex items-center gap-1 rounded-full bg-surface-muted px-2 py-0.5 text-[11px] font-medium text-ink-muted">
              <ShieldCheck className="h-3 w-3" aria-hidden="true" />
              Read-only
            </span>
          </div>
          <p className="mt-1 text-xs leading-5 text-ink-subtle">
            {records.length} record{records.length === 1 ? '' : 's'} · written by study agents
            from evidence
          </p>

          <div className="mt-3 space-y-2">
            <label className="block text-[11px] font-medium text-ink-muted" htmlFor="lr-subtopic-filter">
              Filter by subtopic
            </label>
            <select
              id="lr-subtopic-filter"
              value={subtopicFilter}
              onChange={(event) => setSubtopicFilter(event.target.value)}
              className="w-full rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-ink-secondary shadow-xs transition hover:border-line-strong focus:border-primary-line-strong focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-focus"
            >
              <option value="">All subtopics</option>
              {subtopics.map((subtopic) => (
                <option key={subtopic.id} value={subtopic.id}>
                  {subtopic.title}
                </option>
              ))}
            </select>

            <label className="block text-[11px] font-medium text-ink-muted" htmlFor="lr-outcome-filter">
              Filter by intended outcome
            </label>
            <select
              id="lr-outcome-filter"
              value={outcomeFilter}
              onChange={(event) => setOutcomeFilter(event.target.value)}
              className="w-full rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-ink-secondary shadow-xs transition hover:border-line-strong focus:border-primary-line-strong focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-focus"
            >
              <option value="">All intended outcomes</option>
              {outcomeOptions.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.label}
                </option>
              ))}
            </select>

            {activeFilterCount > 0 && (
              <div className="flex items-center justify-between gap-2 pt-0.5">
                <span className="text-[11px] text-ink-subtle">
                  {filteredRecords.length} of {records.length} shown
                </span>
                <button
                  type="button"
                  onClick={() => {
                    setSubtopicFilter('')
                    setOutcomeFilter('')
                  }}
                  className="rounded px-1.5 py-0.5 text-[11px] font-medium text-primary-strong transition hover:bg-primary-soft focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-focus"
                >
                  Clear filters
                </button>
              </div>
            )}
          </div>
        </div>

        {filteredRecords.length === 0 ? (
          <div className="px-3.5 py-6 text-center text-xs text-ink-muted">
            No records match these filters.
          </div>
        ) : (
          <ul data-testid="learning-records-list" className="max-h-[70vh] divide-y divide-line-subtle overflow-y-auto">
            {filteredRecords.map((record) => {
              const active = record.id === selectedId
              return (
                <li key={record.id}>
                  <button
                    type="button"
                    data-testid={`learning-record-item-${record.id}`}
                    aria-current={active ? 'true' : undefined}
                    onClick={() => setSelectedId(record.id)}
                    className={`flex w-full flex-col gap-1.5 px-3.5 py-3 text-left transition focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary-focus ${
                      active
                        ? 'bg-primary-soft text-primary-darker'
                        : 'text-ink-secondary hover:bg-surface-subtle'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-[11px] text-ink-subtle">
                        {record.display_id}
                      </span>
                      <StatusBadge status={record.status} />
                    </div>
                    <span className="text-sm font-medium leading-5 text-ink">
                      {record.title}
                    </span>
                    <span className="text-[11px] text-ink-subtle">
                      {RECORD_TYPE_LABELS[record.record_type] ?? record.record_type}
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        )}
      </aside>

      <section className="min-w-0 overflow-hidden rounded-xl border border-line bg-surface shadow-xs">
        {!selectedId || filteredRecords.length === 0 ? (
          <div className="flex h-full min-h-[320px] items-center justify-center px-6 py-10 text-center text-sm text-ink-muted">
            Select a Learning Record to review what changed future teaching.
          </div>
        ) : detailError ? (
          <div className="p-4">
            <FeedbackBanner
              tone="error"
              message={detailError}
              onDismiss={() => setDetailError(null)}
            />
          </div>
        ) : detailLoading || !detail ? (
          <div
            role="status"
            className="space-y-4 p-5"
            aria-label="Loading Learning Record"
          >
            <div className="h-5 w-1/3 animate-pulse rounded bg-surface-muted" />
            <div className="h-4 w-2/3 animate-pulse rounded bg-surface-subtle" />
            <div className="h-20 animate-pulse rounded-lg bg-surface-subtle" />
          </div>
        ) : (
          <article data-testid="learning-record-detail" className="min-w-0 p-5">
            <header className="border-b border-line-subtle pb-4">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-xs text-ink-subtle">{detail.display_id}</span>
                <StatusBadge status={detail.status} />
                <span className="rounded-full bg-surface-muted px-2 py-0.5 text-[11px] font-medium text-ink-muted">
                  {RECORD_TYPE_LABELS[detail.record_type] ?? detail.record_type}
                </span>
              </div>
              <h2 className="mt-2 break-words text-lg font-semibold tracking-tight text-ink">
                {detail.title}
              </h2>
              <p className="mt-1 text-xs text-ink-subtle">
                {SOURCE_LABELS[detail.source] ?? detail.source} · {detail.author} · recorded{' '}
                {detail.created_at}
              </p>
            </header>

            <div className="mt-4 space-y-4">
              <section>
                <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-subtle">
                  What was learned
                </h3>
                <p className="mt-1.5 whitespace-pre-wrap break-words text-sm leading-6 text-ink-secondary">
                  {detail.what_learned}
                </p>
              </section>

              <section className="rounded-lg border border-line-subtle bg-surface-subtle/50 p-3.5">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-subtle">
                  Why future teaching changes
                </h3>
                <p className="mt-1.5 whitespace-pre-wrap break-words text-sm leading-6 text-ink-secondary">
                  {detail.teaching_implication}
                </p>
              </section>

              <MisconceptionSection data={detail.data} />

              {detail.record_type === 'mission_change' && (
                <MissionSection subject={subject} detail={detail} />
              )}

              {(detail.subtopic_ids.length > 0 || detail.outcome_ids.length > 0) && (
                <section>
                  <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
                    <Link2 className="h-3.5 w-3.5" aria-hidden="true" />
                    Curriculum links
                  </h3>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {detail.subtopic_ids.map((subtopicId) => (
                      <span
                        key={subtopicId}
                        className="rounded-md border border-line bg-surface px-2 py-1 text-[11px] text-ink-secondary"
                      >
                        {subtopicTitles.get(subtopicId) ?? subtopicId}
                        <span className="ml-1.5 font-mono text-ink-faint">{subtopicId}</span>
                      </span>
                    ))}
                    {detail.outcome_ids.map((outcomeId) => (
                      <span
                        key={outcomeId}
                        className="rounded-md border border-info-line bg-info-soft/50 px-2 py-1 text-[11px] text-info-text-deep"
                      >
                        {outcomeLabels.get(outcomeId) ?? outcomeId}
                        <span className="ml-1.5 font-mono text-ink-faint">{outcomeId}</span>
                      </span>
                    ))}
                  </div>
                </section>
              )}

              {(detail.evidence_ids.length > 0 || detail.session_ids.length > 0) && (
                <section>
                  <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
                    <FileText className="h-3.5 w-3.5" aria-hidden="true" />
                    Evidence and sessions
                  </h3>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {detail.evidence_ids.map((evidenceId) => {
                      const evidenceSession = evidenceSessions[evidenceId]
                      return evidenceSession ? (
                        <a
                          key={evidenceId}
                          href={liveSessionHref(evidenceSession)}
                          title={`Evidence recorded in session ${evidenceSession}`}
                          className="rounded-md border border-primary-line bg-primary-soft/40 px-2 py-1 font-mono text-[11px] text-primary-strong transition hover:bg-primary-soft focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-focus"
                        >
                          {evidenceId}
                        </a>
                      ) : (
                        <span
                          key={evidenceId}
                          className="rounded-md border border-line bg-surface px-2 py-1 font-mono text-[11px] text-ink-secondary"
                        >
                          {evidenceId}
                        </span>
                      )
                    })}
                    {detail.session_ids.map((sessionId) => (
                      <a
                        key={sessionId}
                        href={liveSessionHref(sessionId)}
                        className="rounded-md border border-primary-line bg-primary-soft/40 px-2 py-1 font-mono text-[11px] text-primary-strong transition hover:bg-primary-soft focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-focus"
                      >
                        {sessionId}
                      </a>
                    ))}
                  </div>
                </section>
              )}

              {detail.chain.length > 1 && (
                <section className="border-t border-line-subtle pt-4">
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-subtle">
                    Supersession history
                  </h3>
                  <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
                    {detail.supersedes && (
                      <button
                        type="button"
                        onClick={() => setSelectedId(detail.supersedes!.id)}
                        className="rounded-md border border-line bg-surface px-2 py-1 text-left font-medium text-primary-strong transition hover:bg-primary-soft focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-focus"
                      >
                        Supersedes {detail.supersedes.display_id}
                      </button>
                    )}
                    {detail.superseded_by && (
                      <button
                        type="button"
                        onClick={() => setSelectedId(detail.superseded_by!.id)}
                        className="rounded-md border border-warning-line bg-warning-soft px-2 py-1 text-left font-medium text-warning-text-deep transition hover:bg-warning-soft-hover focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-focus"
                      >
                        Superseded by {detail.superseded_by.display_id}
                      </button>
                    )}
                  </div>
                  <ol
                    data-testid="learning-record-chain"
                    className="mt-2.5 flex flex-wrap items-center gap-1.5 text-[11px]"
                  >
                    {detail.chain.map((entry, index) => (
                      <li key={entry.id} className="flex items-center gap-1.5">
                        {index > 0 && (
                          <span className="text-ink-faint" aria-hidden="true">
                            →
                          </span>
                        )}
                        {entry.id === detail.id ? (
                          <span className="rounded-md bg-primary-soft px-2 py-1 font-medium text-primary-darker">
                            Current · {entry.display_id}
                          </span>
                        ) : (
                          <button
                            type="button"
                            onClick={() => setSelectedId(entry.id)}
                            className="rounded-md border border-line bg-surface px-2 py-1 text-left text-ink-secondary transition hover:bg-surface-subtle focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-focus"
                          >
                            {entry.display_id} · {entry.title}
                          </button>
                        )}
                      </li>
                    ))}
                  </ol>
                </section>
              )}
            </div>
          </article>
        )}
      </section>
    </div>
  )
}
