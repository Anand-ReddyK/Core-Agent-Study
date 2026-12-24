import { useEffect, useRef, useState } from 'react'
import { BookOpen } from 'lucide-react'
import { ApiError, api, getErrorMessage } from '../api/client'
import type {
  LessonPageListItem,
  LessonPageResponse,
  SubjectResponse,
} from '../api/types'
import { LessonPageViewer } from './LessonPageViewer'
import { FeedbackBanner } from './ui/FeedbackBanner'

interface LessonPageTabProps {
  subject: SubjectResponse
  initialSubtopicId?: string
}

function triggerHtmlDownload(filename: string, html: string): void {
  const blob = new Blob([html], { type: 'text/html;charset=utf-8' })
  const url =
    typeof URL.createObjectURL === 'function'
      ? URL.createObjectURL(blob)
      : `data:text/html;charset=utf-8,${encodeURIComponent(html)}`
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  if (url.startsWith('blob:') && typeof URL.revokeObjectURL === 'function') {
    URL.revokeObjectURL(url)
  }
}

export function LessonPageTab({
  subject,
  initialSubtopicId,
}: LessonPageTabProps) {
  const [lessons, setLessons] = useState<LessonPageListItem[]>([])
  const [selection, setSelection] = useState<string | null>(
    initialSubtopicId ?? null,
  )
  const [page, setPage] = useState<LessonPageResponse | null>(null)
  const [listLoading, setListLoading] = useState(true)
  const [listError, setListError] = useState<string | null>(null)
  const [listAttempt, setListAttempt] = useState(0)
  const [loading, setLoading] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)

  const selectedSubId = lessons.some(
    (lesson) => lesson.subtopic_id === selection,
  )
    ? selection
    : lessons[0]?.subtopic_id ?? null
  const selectedSubIdRef = useRef(selectedSubId)
  selectedSubIdRef.current = selectedSubId

  useEffect(() => {
    if (initialSubtopicId) setSelection(initialSubtopicId)
  }, [initialSubtopicId])

  useEffect(() => {
    const controller = new AbortController()
    setListLoading(true)
    setListError(null)
    api.lessons
      .list(subject.id, controller.signal)
      .then((items) => {
        if (controller.signal.aborted) return
        setLessons(items)
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        setLessons([])
        setPage(null)
        setListError(getErrorMessage(err))
      })
      .finally(() => {
        if (!controller.signal.aborted) setListLoading(false)
      })
    return () => controller.abort()
  }, [subject.id, listAttempt])

  useEffect(() => {
    setPage(null)
    setError(null)
    setStatusMsg(null)
    if (!selectedSubId || listLoading || listError) {
      setLoading(false)
      return
    }
    const controller = new AbortController()
    setLoading(true)
    api.lessons
      .get(selectedSubId, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return
        setPage(data)
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        setPage(null)
        if (err instanceof ApiError && err.status === 404) {
          setLessons((current) =>
            current.filter(
              (lesson) => lesson.subtopic_id !== selectedSubId,
            ),
          )
          setError(
            'That Lesson Page no longer exists. It was removed from the list.',
          )
        } else {
          setError(getErrorMessage(err))
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [selectedSubId, listLoading, listError])

  const handleRefresh = async () => {
    if (!selectedSubId || !page) return
    const subtopicId = selectedSubId
    setRefreshing(true)
    setError(null)
    setStatusMsg(null)
    try {
      const updated = await api.lessons.refresh(subtopicId)
      setLessons((current) =>
        current.map((lesson) =>
          lesson.subtopic_id === subtopicId
            ? {
                ...lesson,
                subtopic_title: updated.subtopic_title,
                generated_reason: updated.generated_reason,
                updated_at: updated.updated_at,
              }
            : lesson,
        ),
      )
      if (selectedSubIdRef.current === subtopicId) setPage(updated)
      setStatusMsg('Lesson Page refreshed.')
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setRefreshing(false)
    }
  }

  const handleExport = async () => {
    if (!selectedSubId || !page) return
    setExporting(true)
    setError(null)
    setStatusMsg(null)
    try {
      const html = await api.lessons.exportHtml(selectedSubId)
      triggerHtmlDownload(`lesson-${selectedSubId}.html`, html)
      setStatusMsg('Self-contained HTML export downloaded.')
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setExporting(false)
    }
  }

  return (
    <div className="space-y-3">
      {listError && (
        <FeedbackBanner
          tone="error"
          message={`Could not load saved Lesson Pages: ${listError}`}
          action={
            <button
              type="button"
              onClick={() => setListAttempt((attempt) => attempt + 1)}
              className="rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-deep hover:bg-danger-soft-hover"
            >
              Try again
            </button>
          }
          onDismiss={() => setListError(null)}
        />
      )}

      {listLoading ? (
        <div className="rounded-xl border border-line bg-surface p-8 text-center text-sm text-ink-subtle">
          Loading saved Lesson Pages…
        </div>
      ) : !listError && lessons.length === 0 ? (
        <div className="space-y-3">
          {error && (
            <FeedbackBanner
              tone="info"
              message={error}
              onDismiss={() => setError(null)}
            />
          )}
          <div className="rounded-xl border border-dashed border-line-strong bg-surface px-6 py-10 text-center">
            <BookOpen className="mx-auto h-6 w-6 text-ink-faint" />
            <h2 className="mt-3 text-base font-semibold text-ink">
              No Lesson Pages yet
            </h2>
            <p className="mx-auto mt-1.5 max-w-md text-sm leading-6 text-ink-subtle">
              Saved revision pages for {subject.title} will appear here after
              they are generated. Browsing this tab never generates a page.
            </p>
          </div>
        </div>
      ) : !listError ? (
        <div className="grid gap-4 lg:grid-cols-[260px_minmax(0,1fr)]">
          <aside
            aria-label="Saved Lesson Pages"
            className="overflow-hidden rounded-xl border border-line bg-surface shadow-xs"
          >
            <div className="border-b border-line-subtle bg-surface-subtle px-3.5 py-2.5">
              <div className="text-sm font-semibold text-ink-soft">
                Lesson Pages <span className="text-ink-subtle">({lessons.length})</span>
              </div>
              <p className="mt-0.5 text-xs text-ink-subtle">Saved for {subject.title}</p>
            </div>
            <ul className="max-h-64 divide-y divide-line-subtle overflow-y-auto lg:max-h-[70vh]">
              {lessons.map((lesson) => {
                const active = selectedSubId === lesson.subtopic_id
                return (
                  <li key={lesson.subtopic_id}>
                    <button
                      type="button"
                      data-testid={`lesson-subtopic-${lesson.subtopic_id}`}
                      aria-current={active ? 'page' : undefined}
                      onClick={() => setSelection(lesson.subtopic_id)}
                      className={`flex w-full items-center justify-between gap-2 px-3.5 py-2.5 text-left text-sm transition ${
                        active
                          ? 'bg-primary-soft font-medium text-primary-darker'
                          : 'text-ink-secondary hover:bg-surface-subtle'
                      }`}
                    >
                      <span className="truncate">{lesson.subtopic_title}</span>
                      <BookOpen
                        className={`h-3.5 w-3.5 shrink-0 ${
                          active ? 'text-primary' : 'text-ink-faint'
                        }`}
                      />
                    </button>
                  </li>
                )
              })}
            </ul>
          </aside>

          <section className="min-w-0 space-y-3" aria-live="polite">
            {error && (
              <FeedbackBanner
                tone="error"
                message={error}
                onDismiss={() => setError(null)}
              />
            )}
            {statusMsg && (
              <FeedbackBanner
                tone="success"
                message={statusMsg}
                onDismiss={() => setStatusMsg(null)}
              />
            )}

            {loading ? (
              <div className="rounded-xl border border-line bg-surface p-8 text-center text-sm text-ink-subtle">
                Loading Lesson Page…
              </div>
            ) : page ? (
              <LessonPageViewer
                page={page}
                onRefresh={handleRefresh}
                onExport={handleExport}
                refreshing={refreshing}
                exporting={exporting}
              />
            ) : !error ? (
              <div className="rounded-xl border border-dashed border-line-strong bg-surface p-8 text-center text-sm text-ink-subtle">
                Select a saved Lesson Page to review it.
              </div>
            ) : null}
          </section>
        </div>
      ) : null}
    </div>
  )
}
