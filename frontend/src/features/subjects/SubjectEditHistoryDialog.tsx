import { useEffect, useMemo, useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { AlertTriangle, CheckCircle2, History, RefreshCw, X, XCircle } from 'lucide-react'
import { api, getErrorMessage } from '../../api/client'
import type { SubjectEditState } from '../../api/runtimeTypes'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'

interface SubjectEditHistoryDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  subjectId: string
  currentEditId?: string
  onSelectEdit: (editId: string) => void
}

function editTitle(edit: SubjectEditState): string {
  const title = edit.subject?.title ?? edit.draft?.subject?.title
  return typeof title === 'string' && title.trim() ? title : edit.subject_id || edit.edit_id
}

function editTimestamp(edit: SubjectEditState): string {
  const raw = edit.updated_at || edit.created_at
  if (!raw) return 'Unknown time'
  const date = new Date(raw)
  if (Number.isNaN(date.getTime())) return raw
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  })
}

export function SubjectEditHistoryDialog({
  open,
  onOpenChange,
  subjectId,
  currentEditId,
  onSelectEdit,
}: SubjectEditHistoryDialogProps) {
  const [edits, setEdits] = useState<SubjectEditState[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [reloadToken, setReloadToken] = useState(0)

  useEffect(() => {
    if (!open) return
    let active = true
    setLoading(true)
    setError(null)
    api.subjectEdits
      .list(subjectId, 'completed')
      .then((items) => {
        if (!active) return
        setEdits(Array.isArray(items) ? items : [])
      })
      .catch((err) => {
        if (!active) return
        setError(getErrorMessage(err))
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [open, reloadToken, subjectId])

  const sorted = useMemo(
    () =>
      [...edits].sort((a, b) => {
        const left = a.updated_at || a.created_at || ''
        const right = b.updated_at || b.created_at || ''
        return right.localeCompare(left)
      }),
    [edits],
  )

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-40 bg-overlay backdrop-blur-[1px]" />
        <Dialog.Viewport className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto p-4">
          <Dialog.Popup
            data-testid="subject-edit-history-dialog"
            className="flex max-h-[88dvh] w-full min-w-0 max-w-xl flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-xl outline-none"
          >
            <div className="flex shrink-0 items-start justify-between gap-3 border-b border-line px-5 py-4">
              <div className="min-w-0">
                <Dialog.Title className="inline-flex items-center gap-2 text-base font-semibold text-ink">
                  <History className="h-4 w-4 text-ink-subtle" />
                  Edit history
                </Dialog.Title>
                <Dialog.Description className="mt-0.5 break-words text-xs leading-relaxed text-ink-subtle [overflow-wrap:anywhere]">
                  Applied and discarded edits for this Subject. Open any item read-only.
                </Dialog.Description>
              </div>
              <Dialog.Close
                aria-label="Close edit history"
                className="rounded-md p-1.5 text-ink-faint transition hover:bg-surface-muted hover:text-ink-secondary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus"
              >
                <X className="h-4 w-4" />
              </Dialog.Close>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
              {loading && (
                <div
                  aria-label="Loading edit history"
                  data-testid="subject-edit-history-loading"
                  className="space-y-2.5"
                >
                  {[0, 1, 2].map((item) => (
                    <div
                      key={item}
                      className="h-20 animate-pulse rounded-xl border border-line bg-surface-subtle"
                    />
                  ))}
                </div>
              )}

              {!loading && error && (
                <FeedbackBanner
                  tone="error"
                  message={error}
                  action={
                    <button
                      type="button"
                      onClick={() => setReloadToken((value) => value + 1)}
                      className="inline-flex items-center gap-1.5 rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft"
                    >
                      <RefreshCw className="h-3.5 w-3.5" />
                      Retry
                    </button>
                  }
                />
              )}

              {!loading && !error && sorted.length === 0 && (
                <div
                  data-testid="subject-edit-history-empty"
                  className="rounded-xl border border-dashed border-line-strong bg-surface-subtle/50 px-4 py-8 text-center"
                >
                  <History className="mx-auto h-5 w-5 text-ink-faint" />
                  <p className="mt-2 text-sm font-medium text-ink">No completed edits yet.</p>
                  <p className="mt-1 text-xs leading-relaxed text-ink-subtle">
                    Applied and discarded edits will appear here as read-only history.
                  </p>
                </div>
              )}

              {!loading && !error && sorted.length > 0 && (
                <ul className="space-y-2.5" data-testid="subject-edit-history-list">
                  {sorted.map((edit) => {
                    const applied = edit.status === 'applied'
                    const discarded = edit.status === 'discarded'
                    const isCurrent = edit.edit_id === currentEditId
                    const changes = edit.diff?.changes?.length ?? 0
                    return (
                      <li key={edit.edit_id}>
                        <button
                          type="button"
                          data-testid={`subject-edit-history-item-${edit.edit_id}`}
                          aria-current={isCurrent ? 'page' : undefined}
                          onClick={() => {
                            onSelectEdit(edit.edit_id)
                            onOpenChange(false)
                          }}
                          className={`flex w-full min-w-0 flex-col gap-2 rounded-xl border p-3 text-left transition hover:bg-surface-subtle focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus ${
                            isCurrent
                              ? 'border-primary-line bg-primary-soft/40'
                              : 'border-line bg-surface'
                          }`}
                        >
                          <span className="flex flex-wrap items-start justify-between gap-2">
                            <span className="min-w-0 flex-1">
                              <span className="flex flex-wrap items-center gap-2">
                                <span
                                  className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ${
                                    applied
                                      ? 'bg-success-soft text-success-text-strong ring-success-line'
                                      : discarded
                                        ? 'bg-surface-muted text-ink-secondary ring-line'
                                        : 'bg-surface-muted text-ink-muted ring-line'
                                  }`}
                                >
                                  {applied ? (
                                    <CheckCircle2 className="h-3 w-3" />
                                  ) : (
                                    <XCircle className="h-3 w-3" />
                                  )}
                                  {applied ? 'Applied' : discarded ? 'Discarded' : edit.status}
                                </span>
                                {isCurrent && (
                                  <span className="rounded-full bg-primary-soft px-2 py-0.5 text-[10px] font-semibold text-primary-strong ring-1 ring-primary-line">
                                    Viewing now
                                  </span>
                                )}
                              </span>
                              <span className="mt-1 block break-words text-sm font-medium text-ink [overflow-wrap:anywhere]">
                                {editTitle(edit)}
                              </span>
                            </span>
                            {discarded && (
                              <span className="shrink-0 rounded-full bg-surface-muted px-2 py-0.5 text-[10px] font-semibold text-ink-muted">
                                Live Subject untouched
                              </span>
                            )}
                          </span>
                          <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-ink-subtle">
                            <span className="break-all font-mono [overflow-wrap:anywhere]">
                              {edit.edit_id}
                            </span>
                            <span aria-hidden="true">·</span>
                            <span>rev {edit.revision}</span>
                            <span aria-hidden="true">·</span>
                            <span>
                              {changes} {changes === 1 ? 'change' : 'changes'}
                            </span>
                            <span aria-hidden="true">·</span>
                            <span>{editTimestamp(edit)}</span>
                          </span>
                        </button>
                      </li>
                    )
                  })}
                </ul>
              )}
            </div>

            {error && (
              <div className="flex shrink-0 items-center gap-2 border-t border-line bg-surface-subtle px-5 py-2.5 text-[11px] text-ink-muted">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                History could not be loaded. The current edit is unchanged; retry above.
              </div>
            )}
          </Dialog.Popup>
        </Dialog.Viewport>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
