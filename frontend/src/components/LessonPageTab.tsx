import { useEffect, useMemo, useState } from 'react'
import { BookOpen, Download, RefreshCw } from 'lucide-react'
import { api, getErrorMessage } from '../api/client'
import type {
  CurriculumTreeResponse,
  LessonPageResponse,
  SubjectResponse,
} from '../api/types'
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
    } else if (
      (!selectedSubId || !subtopics.some((s) => s.id === selectedSubId)) &&
      subtopics.length > 0
    ) {
      setSelectedSubId(subtopics[0].id)
    } else if (subtopics.length === 0) {
      setSelectedSubId(null)
    }
  }, [initialSubtopicId, subtopics, selectedSubId])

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
      <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">
        Add a topic and subtopic in the <strong>Curriculum</strong> tab before building a Lesson Page.
      </div>
    )
  }

  const selectedSubtopic = subtopics.find((s) => s.id === selectedSubId) ?? null

  return (
    <div className="grid gap-4 lg:grid-cols-[260px_1fr]">
      <aside className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="border-b border-slate-100 bg-slate-50 px-3.5 py-2.5 text-xs font-semibold uppercase tracking-wide text-slate-500">
          Lesson Pages · {subject.title}
        </div>
        <ul className="max-h-[70vh] divide-y divide-slate-100 overflow-y-auto">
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
                      ? 'bg-indigo-50 font-medium text-indigo-900'
                      : 'text-slate-700 hover:bg-slate-50'
                  }`}
                >
                  <span className="truncate">{sub.title}</span>
                  <BookOpen
                    className={`h-3.5 w-3.5 shrink-0 ${
                      active ? 'text-indigo-600' : 'text-slate-300'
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
          <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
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
            <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">
              {selectedSubtopic
                ? 'No Lesson Page yet. Use Generate / Refresh Lesson Page to build one.'
                : 'Select a subtopic to view its Lesson Page.'}
            </div>
          )
        )}

        {!page && selectedSubtopic && !loading && (
          <div className="flex justify-end">
            <button
              type="button"
              data-testid="lesson-page-refresh"
              disabled={refreshing}
              onClick={() => void handleRefresh()}
              className="inline-flex items-center gap-1.5 rounded-md bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Generate / Refresh Lesson Page
            </button>
            <button
              type="button"
              data-testid="lesson-page-export"
              disabled={exporting}
              onClick={() => void handleExport()}
              className="ml-2 inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              <Download className="h-3.5 w-3.5" />
              Export HTML
            </button>
          </div>
        )}
      </section>
    </div>
  )
}
