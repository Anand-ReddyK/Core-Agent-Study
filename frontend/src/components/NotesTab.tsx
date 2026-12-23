import { useEffect, useMemo, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import { FileText, Save, Trash2 } from 'lucide-react'
import { api, getErrorMessage } from '../api/client'
import type {
  CurriculumTreeResponse,
  NoteResponse,
  SubjectResponse,
} from '../api/types'
import { FeedbackBanner } from './ui/FeedbackBanner'

interface NotesTabProps {
  subject: SubjectResponse
  curriculum: CurriculumTreeResponse | null
  notes: NoteResponse[]
  initialSubtopicId?: string
  onRefresh: () => Promise<void>
}

export function NotesTab({
  subject,
  curriculum,
  notes,
  initialSubtopicId,
  onRefresh,
}: NotesTabProps) {
  const subtopics = useMemo(
    () => (curriculum?.topics ?? []).flatMap((t) => t.subtopics),
    [curriculum],
  )
  const notesBySubtopic = useMemo(
    () => new Map(notes.map((n) => [n.subtopic_id, n])),
    [notes],
  )

  const [selectedSubId, setSelectedSubId] = useState<string | null>(
    initialSubtopicId ?? subtopics[0]?.id ?? null,
  )
  const [mode, setMode] = useState<'split' | 'edit' | 'preview'>('split')
  const [title, setTitle] = useState('')
  const [content, setContent] = useState('')
  const [saving, setSaving] = useState(false)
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

  const selectedSubtopic = subtopics.find((s) => s.id === selectedSubId) ?? null
  const existingNote = selectedSubId ? notesBySubtopic.get(selectedSubId) ?? null : null

  useEffect(() => {
    if (existingNote) {
      setTitle(existingNote.title)
      setContent(existingNote.content_markdown)
    } else if (selectedSubtopic) {
      setTitle(selectedSubtopic.title)
      setContent('')
    } else {
      setTitle('')
      setContent('')
    }
    // Only sync draft when switching subtopic or when the persisted note record changes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedSubId, existingNote?.id, existingNote?.updated_at, selectedSubtopic?.id])

  useEffect(() => {
    setError(null)
    setStatusMsg(null)
  }, [selectedSubId])

  const isDirty = existingNote
    ? title !== existingNote.title || content !== existingNote.content_markdown
    : Boolean(content.trim() || (selectedSubtopic && title !== selectedSubtopic.title))

  const handleSave = async () => {
    if (!selectedSubId) return
    setSaving(true)
    setError(null)
    setStatusMsg(null)
    try {
      await api.notes.upsert(subject.id, selectedSubId, {
        title: title.trim() || selectedSubtopic?.title || selectedSubId,
        content_markdown: content,
      })
      await onRefresh()
      setStatusMsg('Agent Note saved.')
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = async () => {
    if (!selectedSubId || !existingNote) return
    setSaving(true)
    setError(null)
    setStatusMsg(null)
    try {
      await api.notes.delete(subject.id, selectedSubId)
      setContent('')
      await onRefresh()
      setStatusMsg('Agent Note deleted.')
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  if (subtopics.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-line-strong bg-surface p-8 text-center text-sm text-ink-subtle">
        Add a topic and subtopic in the <strong>Curriculum</strong> tab before creating Agent Notes.
      </div>
    )
  }

  return (
    <div className="grid gap-4 lg:grid-cols-[260px_1fr]">
      {/* Left: Subtopic list */}
      <aside className="overflow-hidden rounded-xl border border-line bg-surface shadow-xs">
        <div className="border-b border-line-subtle bg-surface-subtle px-3.5 py-2.5">
          <div className="text-sm font-semibold text-ink-soft">
            Agent Notes <span className="text-ink-subtle">({notes.length} saved)</span>
          </div>
          <p className="mt-0.5 text-xs leading-5 text-ink-subtle">
            Edit them here; learn and revise agents can also update them.
          </p>
        </div>
        <ul className="max-h-[70vh] divide-y divide-line-subtle overflow-y-auto">
          {subtopics.map((sub) => {
            const hasNote = notesBySubtopic.has(sub.id)
            const active = selectedSubId === sub.id
            return (
              <li key={sub.id}>
                <button
                  type="button"
                  onClick={() => setSelectedSubId(sub.id)}
                  className={`flex w-full items-center justify-between gap-2 px-3.5 py-2.5 text-left text-sm transition ${
                    active
                      ? 'bg-primary-soft font-medium text-primary-darker'
                      : 'text-ink-secondary hover:bg-surface-subtle'
                  }`}
                >
                  <span className="truncate">{sub.title}</span>
                  <FileText
                    className={`h-3.5 w-3.5 shrink-0 ${
                      hasNote ? 'text-primary' : 'text-ink-ghost'
                    }`}
                  />
                </button>
              </li>
            )
          })}
        </ul>
      </aside>

      {/* Right: Editor & Markdown Preview */}
      <section className="flex flex-col overflow-hidden rounded-xl border border-line bg-surface shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-surface-subtle/70 px-4 py-2.5">
          <div className="flex min-w-0 items-center gap-2">
            <span className="truncate text-sm font-semibold text-ink">
              {selectedSubtopic?.title ?? 'Select a subtopic'}
            </span>
            {isDirty && (
              <span className="rounded-full bg-warning-soft-hover px-2 py-0.5 text-[11px] font-medium text-warning-text-deep">
                Unsaved
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded-md border border-line bg-surface p-0.5 text-xs">
              {(['edit', 'split', 'preview'] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setMode(m)}
                  className={`rounded px-2 py-1 capitalize font-medium transition ${
                    mode === m
                      ? 'bg-solid-neutral-strong text-on-accent'
                      : 'text-ink-muted hover:text-ink'
                  }`}
                >
                  {m}
                </button>
              ))}
            </div>

            {existingNote && (
              <button
                type="button"
                disabled={saving}
                onClick={() => void handleDelete()}
                className="inline-flex items-center gap-1 rounded-md border border-danger-line bg-surface px-2.5 py-1.5 text-xs font-medium text-danger-text-strong hover:bg-danger-soft disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
                Delete Agent Note
              </button>
            )}

            <button
              type="button"
              disabled={saving || !selectedSubId}
              onClick={() => void handleSave()}
              className="inline-flex items-center gap-1 rounded-md bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
            >
              <Save className="h-3.5 w-3.5" />
              Save Agent Note
            </button>
          </div>
        </div>

        {(error || statusMsg) && (
          <div className="px-4 pt-3">
            {error && (
              <FeedbackBanner tone="error" message={error} onDismiss={() => setError(null)} />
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

        <div className="border-b border-line-subtle px-4 py-2.5">
          <input
            type="text"
            aria-label="Agent Note title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Agent Note title"
            className="w-full text-base font-semibold text-ink placeholder:text-ink-subtle focus:outline-none"
          />
        </div>

        <div
          className={`grid min-h-[420px] flex-1 ${
            mode === 'split' ? 'md:grid-cols-2 md:divide-x md:divide-line' : 'grid-cols-1'
          }`}
        >
          {(mode === 'edit' || mode === 'split') && (
            <textarea
              aria-label="Agent Note markdown"
              value={content}
              onChange={(e) => setContent(e.target.value)}
              placeholder="Write your Agent Note in Markdown…"
              className="h-full min-h-[380px] w-full resize-none p-4 font-mono text-sm leading-relaxed text-ink-soft focus:outline-none"
            />
          )}
          {(mode === 'preview' || mode === 'split') && (
            <div
              data-testid="note-preview"
              className="markdown-body overflow-y-auto bg-surface-subtle/40 p-4 text-sm"
            >
              {content.trim() ? (
                <ReactMarkdown>{content}</ReactMarkdown>
              ) : (
                <p className="italic text-ink-faint">
                  Nothing to preview yet. Start writing markdown to see it rendered here.
                </p>
              )}
            </div>
          )}
        </div>
      </section>
    </div>
  )
}
