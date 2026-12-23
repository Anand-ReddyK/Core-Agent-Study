import { useEffect, useMemo, useState } from 'react'
import { CheckCircle2, Edit3, Eye, Layers, Plus, Trash2 } from 'lucide-react'
import { api, getErrorMessage } from '../api/client'
import type {
  CurriculumTreeResponse,
  FlashcardResponse,
  SchedulingDelta,
  SubjectResponse,
} from '../api/types'
import { formatDateTime, isCardDue } from '../lib/format'
import { FeedbackBanner } from './ui/FeedbackBanner'

const RATINGS = [
  { score: 0, label: 'Blackout', className: 'border-danger-line-strong bg-danger-soft text-danger-text-deep hover:bg-danger-soft-hover' },
  { score: 1, label: 'Wrong', className: 'border-caution-line bg-caution-soft text-caution-text-deep hover:bg-caution-soft-hover' },
  { score: 2, label: 'Hard', className: 'border-warning-line-strong bg-warning-soft text-warning-text-deep hover:bg-warning-soft-hover' },
  { score: 3, label: 'Good', className: 'border-success-line-strong bg-success-soft text-success-text-deep hover:bg-success-soft-hover' },
  { score: 4, label: 'Easy', className: 'border-info-line-strong bg-info-soft text-info-text-strong hover:bg-info-soft-hover' },
] as const

interface FlashcardsTabProps {
  /** When omitted, renders cross-subject due deck */
  subject?: SubjectResponse
  subjects?: SubjectResponse[]
  curriculum?: CurriculumTreeResponse | null
  cards: FlashcardResponse[]
  initialSubtopicFilter?: string
  onRefresh: () => Promise<void>
}

export function FlashcardsTab({
  subject,
  subjects = [],
  curriculum,
  cards,
  initialSubtopicFilter,
  onRefresh,
}: FlashcardsTabProps) {
  const isCrossSubject = !subject
  const [view, setView] = useState<'review' | 'manage'>('review')
  const [subjectFilter, setSubjectFilter] = useState('')
  const [subtopicFilter, setSubtopicFilter] = useState(initialSubtopicFilter ?? '')
  const [dueOnlyFilter, setDueOnlyFilter] = useState(false)
  const [revealed, setRevealed] = useState(false)
  const [reviewing, setReviewing] = useState(false)
  const [reviewedIds, setReviewedIds] = useState<Set<string>>(new Set())
  const [lastDelta, setLastDelta] = useState<SchedulingDelta | null>(null)
  const [lastReviewedFront, setLastReviewedFront] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  // Manage CRUD form
  const [showForm, setShowForm] = useState(false)
  const [editingCardId, setEditingCardId] = useState<string | null>(null)
  const [cardSubjectId, setCardSubjectId] = useState(subject?.id ?? subjects[0]?.id ?? '')
  const [cardSubtopicId, setCardSubtopicId] = useState('')
  const [cardFront, setCardFront] = useState('')
  const [cardBack, setCardBack] = useState('')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (initialSubtopicFilter) {
      setSubtopicFilter(initialSubtopicFilter)
      setView('manage')
    }
  }, [initialSubtopicFilter])

  useEffect(() => {
    setReviewedIds(new Set())
    setRevealed(false)
    setLastDelta(null)
    setLastReviewedFront(null)
  }, [subject?.id])

  const subtopics = useMemo(
    () => (curriculum?.topics ?? []).flatMap((t) => t.subtopics),
    [curriculum],
  )
  const subtopicTitle = useMemo(
    () => new Map(subtopics.map((s) => [s.id, s.title])),
    [subtopics],
  )
  const subjectTitle = useMemo(
    () => new Map(subjects.map((s) => [s.id, s.title])),
    [subjects],
  )

  const dueCards = useMemo(
    () => cards.filter((c) => isCardDue(c.due_at) && !reviewedIds.has(c.id)),
    [cards, reviewedIds],
  )
  const currentCard = dueCards[0] ?? null

  const filteredManageCards = useMemo(() => {
    return cards.filter((c) => {
      if (isCrossSubject && subjectFilter && c.subject_id !== subjectFilter) return false
      if (subtopicFilter && c.subtopic_id !== subtopicFilter) return false
      if (dueOnlyFilter && !isCardDue(c.due_at)) return false
      return true
    })
  }, [cards, isCrossSubject, subjectFilter, subtopicFilter, dueOnlyFilter])

  const handleReview = async (score: number) => {
    if (!currentCard) return
    setReviewing(true)
    setError(null)
    try {
      const reviewedFront = currentCard.front
      const result = await api.flashcards.review(currentCard.id, score)
      setLastDelta(result.delta)
      setLastReviewedFront(reviewedFront)
      setRevealed(false)
      setReviewedIds((prev) => {
        const next = new Set(prev)
        next.add(currentCard.id)
        return next
      })
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setReviewing(false)
    }
  }

  const openCreateForm = () => {
    setEditingCardId(null)
    setCardSubjectId(subject?.id ?? subjects[0]?.id ?? '')
    setCardSubtopicId(subtopicFilter || '')
    setCardFront('')
    setCardBack('')
    setShowForm(true)
    setError(null)
  }

  const openEditForm = (card: FlashcardResponse) => {
    setEditingCardId(card.id)
    setCardSubjectId(card.subject_id)
    setCardSubtopicId(card.subtopic_id ?? '')
    setCardFront(card.front)
    setCardBack(card.back)
    setShowForm(true)
    setError(null)
  }

  const handleSaveCard = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!cardFront.trim() || !cardBack.trim()) return
    setSaving(true)
    setError(null)
    try {
      if (editingCardId) {
        await api.flashcards.update(editingCardId, {
          subtopic_id: cardSubtopicId || null,
          front: cardFront.trim(),
          back: cardBack.trim(),
        })
      } else {
        await api.flashcards.create({
          subject_id: subject?.id ?? cardSubjectId,
          subtopic_id: cardSubtopicId || null,
          front: cardFront.trim(),
          back: cardBack.trim(),
        })
      }
      setShowForm(false)
      setEditingCardId(null)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  const handleDeleteCard = async (cardId: string) => {
    setSaving(true)
    setError(null)
    try {
      await api.flashcards.delete(cardId)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-ink">
            {isCrossSubject ? 'All Due Flashcards' : 'Flashcards'}
          </h2>
          <p className="text-xs text-ink-subtle">
            {dueCards.length} due for review · {cards.length} total cards. Ratings update spaced-repetition intervals immediately.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="inline-flex rounded-lg border border-line bg-surface-muted p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setView('review')}
              className={`rounded-md px-3 py-1.5 font-medium transition ${
                view === 'review'
                  ? 'bg-surface text-ink shadow-xs'
                  : 'text-ink-muted hover:text-ink'
              }`}
            >
              Due Review Deck ({dueCards.length})
            </button>
            <button
              type="button"
              onClick={() => setView('manage')}
              className={`rounded-md px-3 py-1.5 font-medium transition ${
                view === 'manage'
                  ? 'bg-surface text-ink shadow-xs'
                  : 'text-ink-muted hover:text-ink'
              }`}
            >
              Manage Cards ({cards.length})
            </button>
          </div>
          <button
            type="button"
            disabled={isCrossSubject && subjects.length === 0}
            onClick={openCreateForm}
            className="inline-flex items-center gap-1 rounded-lg bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5" />
            New Card
          </button>
        </div>
      </div>

      {error && (
        <FeedbackBanner tone="error" message={error} onDismiss={() => setError(null)} />
      )}

      {lastDelta && (
        <div
          data-testid="scheduling-delta"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-success-line bg-success-soft px-4 py-2.5 text-xs text-success-text-darkest"
        >
          <span className="inline-flex items-center gap-1.5">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-success-text" />
            Rated <strong>{lastDelta.score}</strong>
            {lastReviewedFront ? ` on “${lastReviewedFront}”` : ''}
          </span>
          <span className="font-mono">
            interval: {lastDelta.previous_interval_days}d → <strong>{lastDelta.new_interval_days}d</strong> ·
            streak: {lastDelta.previous_streak} → <strong>{lastDelta.new_streak}</strong> ·
            due: {formatDateTime(lastDelta.new_due_at)}
          </span>
        </div>
      )}

      {showForm && (
        <form
          onSubmit={(e) => void handleSaveCard(e)}
          className="rounded-xl border border-primary-line bg-primary-soft/30 p-4 space-y-3"
        >
          <h3 className="text-sm font-semibold text-ink">
            {editingCardId ? 'Edit Flashcard' : 'Create Flashcard'}
          </h3>
          <div className="grid gap-3 sm:grid-cols-2">
            {isCrossSubject && !editingCardId && (
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Subject</span>
                <select
                  value={cardSubjectId}
                  onChange={(e) => setCardSubjectId(e.target.value)}
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                >
                  {subjects.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.title}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {!isCrossSubject && (
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Subtopic (optional)</span>
                <select
                  value={cardSubtopicId}
                  onChange={(e) => setCardSubtopicId(e.target.value)}
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                >
                  <option value="">None</option>
                  {subtopics.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.title}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label className="block text-xs sm:col-span-2">
              <span className="font-medium text-ink-secondary">Front *</span>
              <textarea
                required
                rows={2}
                value={cardFront}
                onChange={(e) => setCardFront(e.target.value)}
                className="mt-1 w-full rounded border border-line-strong bg-surface px-3 py-1.5 text-sm focus:border-primary-focus focus:outline-none"
              />
            </label>
            <label className="block text-xs sm:col-span-2">
              <span className="font-medium text-ink-secondary">Back *</span>
              <textarea
                required
                rows={2}
                value={cardBack}
                onChange={(e) => setCardBack(e.target.value)}
                className="mt-1 w-full rounded border border-line-strong bg-surface px-3 py-1.5 text-sm focus:border-primary-focus focus:outline-none"
              />
            </label>
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowForm(false)}
              className="rounded border border-line-strong bg-surface px-3 py-1.5 text-xs text-ink-secondary"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="rounded bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover"
            >
              Save Card
            </button>
          </div>
        </form>
      )}

      {view === 'review' ? (
        currentCard ? (
          <section className="mx-auto max-w-2xl rounded-2xl border border-line bg-surface p-6 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink-subtle">
              <div className="flex items-center gap-2">
                {isCrossSubject && (
                  <span className="rounded-full bg-primary-soft px-2 py-0.5 font-medium text-primary-strong">
                    {subjectTitle.get(currentCard.subject_id) ?? currentCard.subject_id}
                  </span>
                )}
                {currentCard.subtopic_id && (
                  <span className="rounded bg-surface-muted px-2 py-0.5 text-ink-muted">
                    {subtopicTitle.get(currentCard.subtopic_id) ?? currentCard.subtopic_id}
                  </span>
                )}
              </div>
              <span className="font-mono">
                Streak {currentCard.streak} · Interval {currentCard.interval_days}d · {dueCards.length} left
              </span>
            </div>

            <div className="mt-6 min-h-[120px] rounded-xl border border-line-subtle bg-surface-subtle/70 p-6 text-center flex flex-col justify-center">
              <p className="text-xs font-semibold uppercase tracking-wide text-ink-faint">
                Prompt
              </p>
              <p className="mt-2 text-lg font-medium text-ink">
                {currentCard.front}
              </p>
            </div>

            {revealed ? (
              <div className="mt-4 space-y-5">
                <div className="rounded-xl border border-primary-line-subtle bg-primary-soft/50 p-6 text-center">
                  <p className="text-xs font-semibold uppercase tracking-wide text-primary-bright">
                    Answer
                  </p>
                  <p className="mt-2 text-base text-ink whitespace-pre-wrap">
                    {currentCard.back}
                  </p>
                </div>

                <div>
                  <p className="mb-2 text-center text-xs font-medium text-ink-subtle">
                    How well did you recall this?
                  </p>
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
                    {RATINGS.map((r) => (
                      <button
                        key={r.score}
                        type="button"
                        disabled={reviewing}
                        onClick={() => void handleReview(r.score)}
                        className={`rounded-lg border px-2 py-2.5 text-xs font-semibold transition disabled:opacity-50 ${r.className}`}
                      >
                        <span className="block text-sm font-bold">{r.score}</span>
                        <span>{r.label}</span>
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            ) : (
              <div className="mt-5 flex justify-center">
                <button
                  type="button"
                  onClick={() => setRevealed(true)}
                  className="inline-flex items-center gap-2 rounded-lg bg-solid-neutral-strong px-5 py-2.5 text-sm font-medium text-on-accent shadow-xs transition hover:bg-solid-neutral"
                >
                  <Eye className="h-4 w-4" />
                  Reveal Answer
                </button>
              </div>
            )}
          </section>
        ) : (
          <div className="rounded-xl border border-dashed border-line-strong bg-surface p-10 text-center">
            <Layers className="mx-auto h-8 w-8 text-success" />
            <h3 className="mt-2 text-base font-semibold text-ink">
              All caught up!
            </h3>
            <p className="mt-1 text-sm text-ink-subtle">
              No flashcards are due right now.
            </p>
          </div>
        )
      ) : (
        <section className="space-y-3">
          <div className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-surface px-3.5 py-2.5 text-xs">
            {isCrossSubject && (
              <label className="inline-flex items-center gap-2">
                <span className="font-medium text-ink-muted">Subject</span>
                <select
                  aria-label="Filter by Subject"
                  value={subjectFilter}
                  onChange={(e) => setSubjectFilter(e.target.value)}
                  className="rounded border border-line-strong bg-surface px-2 py-1 text-xs"
                >
                  <option value="">All subjects</option>
                  {subjects.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.title}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {!isCrossSubject && (
              <label className="inline-flex items-center gap-2">
                <span className="font-medium text-ink-muted">Subtopic</span>
                <select
                  value={subtopicFilter}
                  onChange={(e) => setSubtopicFilter(e.target.value)}
                  className="rounded border border-line-strong bg-surface px-2 py-1 text-xs"
                >
                  <option value="">All subtopics</option>
                  {subtopics.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.title}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label className="inline-flex cursor-pointer items-center gap-1.5 text-ink-secondary">
              <input
                type="checkbox"
                checked={dueOnlyFilter}
                onChange={(e) => setDueOnlyFilter(e.target.checked)}
                className="rounded border-line-strong text-primary"
              />
              Due only
            </label>
          </div>

          {filteredManageCards.length === 0 ? (
            <div className="rounded-xl border border-dashed border-line-strong bg-surface p-8 text-center text-sm text-ink-subtle">
              No flashcards match the current filter.
            </div>
          ) : (
            <div className="overflow-hidden rounded-xl border border-line bg-surface shadow-xs">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-line bg-surface-subtle text-xs font-semibold uppercase tracking-wide text-ink-subtle">
                  <tr>
                    <th className="px-4 py-2.5">Front</th>
                    <th className="px-4 py-2.5">Back</th>
                    <th className="px-4 py-2.5">Schedule</th>
                    <th className="px-4 py-2.5 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line-subtle">
                  {filteredManageCards.map((card) => (
                    <tr key={card.id} className="hover:bg-surface-subtle/70">
                      <td className="px-4 py-3 font-medium text-ink">
                        <div>{card.front}</div>
                        <div className="mt-0.5 text-[11px] text-ink-faint">
                          {isCrossSubject
                            ? subjectTitle.get(card.subject_id) ?? card.subject_id
                            : card.subtopic_id
                              ? subtopicTitle.get(card.subtopic_id) ?? card.subtopic_id
                              : 'General'}
                        </div>
                      </td>
                      <td className="px-4 py-3 text-ink-muted">{card.back}</td>
                      <td className="px-4 py-3 font-mono text-xs text-ink-subtle">
                        <div>
                          {card.interval_days}d · streak {card.streak}
                        </div>
                        <div
                          className={
                            isCardDue(card.due_at) ? 'text-warning-text-strong font-medium' : ''
                          }
                        >
                          {isCardDue(card.due_at) ? 'Due now' : formatDateTime(card.due_at)}
                        </div>
                      </td>
                      <td className="px-4 py-3 text-right">
                        <div className="inline-flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => openEditForm(card)}
                            aria-label={`Edit card ${card.id}`}
                            className="rounded p-1.5 text-ink-faint hover:bg-surface-muted hover:text-ink-secondary"
                          >
                            <Edit3 className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            disabled={saving}
                            onClick={() => void handleDeleteCard(card.id)}
                            aria-label={`Delete card ${card.id}`}
                            className="rounded p-1.5 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  )
}
