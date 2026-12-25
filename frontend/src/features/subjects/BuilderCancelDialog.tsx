import { useRef, type RefObject } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { RefreshCw, Trash2, X } from 'lucide-react'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'

interface BuilderCancelDialogProps {
  open: boolean
  mode: 'create' | 'edit'
  busy: boolean
  error: string | null
  triggerRef: RefObject<HTMLButtonElement | null>
  onOpenChange: (open: boolean) => void
  onConfirm: () => void | Promise<void>
  onDismissError?: () => void
}

export function BuilderCancelDialog({
  open,
  mode,
  busy,
  error,
  triggerRef,
  onOpenChange,
  onConfirm,
  onDismissError,
}: BuilderCancelDialogProps) {
  const keepEditingRef = useRef<HTMLButtonElement | null>(null)
  const isEdit = mode === 'edit'
  const close = () => {
    if (!busy) onOpenChange(false)
  }
  return (
    <Dialog.Root
      open={open}
      onOpenChange={(next) => {
        if (!next) close()
      }}
    >
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-40 bg-overlay backdrop-blur-[1px]" />
        <Dialog.Viewport className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto p-4">
          <Dialog.Popup
            data-testid="builder-cancel-dialog"
            initialFocus={keepEditingRef}
            finalFocus={triggerRef}
            className="flex max-h-[90dvh] w-full min-w-0 max-w-md flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-xl outline-none"
          >
            <div className="flex shrink-0 items-start justify-between gap-3 border-b border-line px-5 py-4">
              <div className="min-w-0">
                <Dialog.Title className="text-base font-semibold text-ink sm:text-lg">
                  {isEdit ? 'Cancel this edit?' : 'Cancel this new Subject?'}
                </Dialog.Title>
                <Dialog.Description className="mt-0.5 text-xs leading-relaxed text-ink-subtle">
                  This attempt&apos;s chat, proposals, and staged draft changes will be discarded.
                  The live Subject is unaffected.
                </Dialog.Description>
              </div>
              <button
                type="button"
                aria-label="Close confirmation"
                onClick={close}
                disabled={busy}
                className="rounded-md p-1.5 text-ink-faint transition hover:bg-surface-muted hover:text-ink-secondary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus disabled:opacity-50"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="min-h-0 flex-1 space-y-2.5 overflow-y-auto px-5 py-4 text-xs leading-relaxed text-ink-secondary">
              {isEdit ? (
                <>
                  <p className="font-medium text-ink">
                    The live Subject stays unchanged until you explicitly apply changes.
                  </p>
                  <p>
                    The edit conversation and staged proposals are discarded and kept read-only in
                    Edit history. Starting fresh opens a new edit seeded from the current live
                    Subject with a blank chat.
                  </p>
                </>
              ) : (
                <>
                  <p className="font-medium text-ink">
                    No live Subject is created or changed.
                  </p>
                  <p>
                    Starting fresh opens a new blank Subject Draft with a new ID. This draft&apos;s
                    chat and proposals will not reopen. A Subject only goes live when you explicitly
                    choose Create Subject.
                  </p>
                </>
              )}
              {error && (
                <FeedbackBanner
                  tone="error"
                  message={error}
                  onDismiss={onDismissError}
                />
              )}
            </div>
            <div className="flex shrink-0 flex-col-reverse gap-2 border-t border-line bg-surface px-5 py-3 sm:flex-row sm:items-center sm:justify-end">
              <button
                ref={keepEditingRef}
                type="button"
                onClick={close}
                disabled={busy}
                className="inline-flex min-h-9 items-center justify-center rounded-lg border border-line-strong bg-surface px-3.5 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-subtle focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => void onConfirm()}
                disabled={busy}
                className="inline-flex min-h-9 items-center justify-center gap-1.5 rounded-lg bg-danger px-4 py-2 text-xs font-medium text-on-accent shadow-xs transition hover:bg-danger-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus disabled:cursor-not-allowed disabled:opacity-50"
              >
                {busy ? (
                  <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Trash2 className="h-3.5 w-3.5" />
                )}
                {busy ? 'Discarding…' : 'Discard and start fresh'}
              </button>
            </div>
          </Dialog.Popup>
        </Dialog.Viewport>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
