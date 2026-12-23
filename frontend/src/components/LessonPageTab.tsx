import { useEffect, useMemo, useState } from 'react'
import { BookOpen } from 'lucide-react'
import { api, getErrorMessage } from '../api/client'
import type {
  CurriculumTreeResponse,
  LessonPageResponse,
  SubjectResponse,
} from '../api/types'
import { LessonPageActions } from './LessonPageActions'
import { LessonPageViewer } from './LessonPageViewer'
import { FeedbackBanner } from './ui/FeedbackBanner'

interface LessonPageTabProps {
  subject: SubjectResponse
  curriculum: CurriculumTreeResponse | null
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
  curriculum,
  initialSubtopicId,
}: LessonPageTabProps) {
  const subtopics = useMemo(
    () => (curriculum?.topics ?? []).flatMap((t) => t.subtopics),
    [curriculum],
  )
  const [selectedSubId, setSelectedSubId] = useState<string | null>(
    initialSubtopicId ?? subtopics[0]?.id ?? null,
  )
  const [page, setPage] = useState<LessonPageResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)

  useEffect(() => {
    if (initialSubtopicId) {
      setSelectedSubId(initialSubtopicId)
    }
  }, [initialSubtopicId])

  useEffect(() => {
    if (subtopics.length === 0) {
      setSelectedSubId(null)
    } else if (!selectedSubId || !subtopics.some((s) => s.id === selectedSubId)) {
      setSelectedSubId(subtopics[0].id)
    }
  }, [subtopics, selectedSubId])

  useEffect(() => {
    if (!selectedSubId) {
      setPage(null)
      return
    }
    const controller = new AbortController()
    setLoading(true)
    setError(null)
    setStatusMsg(null)
    api.lessons
      .get(selectedSubId, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return
        setPage(data)
      })
      .catch((err) => {
        if (controller.signal.aborted) return
        setPage(null)
        setError(getErrorMessage(err))
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [selectedSubId])

  const handleRefresh = async () => {
    if (!selectedSubId) return
    setRefreshing(true)
    setError(null)
    setStatusMsg(null)
    try {
      const updated = await api.lessons.refresh(selectedSubId)
      setPage(updated)
      setStatusMsg('Lesson Page refreshed.')
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setRefreshing(false)
    }
  }

  const handleExport = async () => {
    if (!selectedSubId) return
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

  if (subtopics.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-line-strong bg-surface p-8 text-center text-sm text-ink-subtle">
        Add a topic and subtopic in the <strong>Curriculum</strong> tab before building a Lesson Page.
      </div>
    )
  }

  const selectedSubtopic = subtopics.find((s) => s.id === selectedSubId) ?? null

  return (
    <div className="grid gap-4 lg:grid-cols-[260px_1fr]">
      <aside className="overflow-hidden rounded-xl border border-line bg-surface shadow-xs">
        <div className="border-b border-line-subtle bg-surface-subtle px-3.5 py-2.5 text-xs font-semibold uppercase tracking-wide text-ink-subtle">
          Lesson Pages · {subject.title}
        </div>
        <ul className="max-h-[70vh] divide-y divide-line-subtle overflow-y-auto">
          {subtopics.map((sub) => {
            const active = selectedSubId === sub.id
            return (
              <li key={sub.id}>
                <button
                  type="button"
                  data-testid={`lesson-subtopic-${sub.id}`}
                  onClick={() => setSelectedSubId(sub.id)}
                  className={`flex w-full items-center justify-between gap-2 px-3.5 py-2.5 text-left text-sm transition ${
                    active
                      ? 'bg-primary-soft font-medium text-primary-darker'
                      : 'text-ink-secondary hover:bg-surface-subtle'
                  }`}
                >
                  <span className="truncate">{sub.title}</span>
                  <BookOpen
                    className={`h-3.5 w-3.5 shrink-0 ${
                      active ? 'text-primary' : 'text-ink-ghost'
                    }`}
                  />
                </button>
              </li>
            )
          })}
        </ul>
      </aside>

      <section className="min-w-0 space-y-3">
        {(error || statusMsg) && (
          <div>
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
          </div>
        )}

        {loading && !page ? (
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
        ) : (
          !error && (
            <div className="rounded-xl border border-dashed border-line-strong bg-surface p-8 text-center text-sm text-ink-subtle">
              {selectedSubtopic
                ? 'No Lesson Page yet. Use Generate / Refresh Lesson Page to build one.'
                : 'Select a subtopic to view its Lesson Page.'}
            </div>
          )
        )}

        {!page && selectedSubtopic && !loading && (
          <div className="flex justify-end">
            <LessonPageActions
              onRefresh={handleRefresh}
              onExport={handleExport}
              refreshing={refreshing}
              exporting={exporting}
            />
          </div>
        )}
      </section>
    </div>
  )
}
