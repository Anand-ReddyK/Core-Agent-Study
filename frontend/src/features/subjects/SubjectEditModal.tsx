import { useEffect } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { Settings, Sparkles, X } from 'lucide-react'
import type { SubjectResponse } from '../../api/types'
import type { SubjectEditApplyResponse } from '../../api/runtimeTypes'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'
import { SubjectDraftWorkspace } from './SubjectDraftWorkspace'
import { useSubjectDraft } from './useSubjectDraft'

interface SubjectEditModalProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  subject: SubjectResponse
  onApplied: (subject: SubjectResponse) => void
  onOpenSettings?: (tab?: 'providers' | 'search') => void
}

const PROVIDER_ERROR_CODES = new Set([
  'MODEL_NOT_SPECIFIED',
  'PROVIDER_NOT_FOUND',
  'PROVIDER_DISABLED',
  'MISSING_API_KEY',
  'INVALID_API_KEY',
])

export function SubjectEditModal({
  open,
  onOpenChange,
  subject,
  onApplied,
  onOpenSettings,
}: SubjectEditModalProps) {
  const edit = useSubjectDraft({
    enabled: open,
    mode: 'edit',
    subjectId: subject.id,
    onApplied: (result: SubjectEditApplyResponse) => {
      const updated = result.subject ?? (result as unknown as SubjectResponse)
      onApplied(updated as SubjectResponse)
    },
  })

  const draftStatus = edit.draft?.status
  const resetDraft = edit.resetDraft
  useEffect(() => {
    if (!open) return
    // Re-opening after an earlier applied edit should start from the live Subject.
    if (draftStatus === 'applied') resetDraft()
  }, [open, draftStatus, resetDraft])

  return (
    <Dialog.Root
      open={open}
      onOpenChange={(next) => {
        onOpenChange(next)
      }}
    >
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-40 bg-overlay backdrop-blur-[1px]" />
        <Dialog.Viewport className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto p-4">
          <Dialog.Popup
            data-testid="subject-edit-modal"
            className={`w-full rounded-xl border border-line bg-surface shadow-xl outline-none ${
              edit.draft ? 'max-w-6xl' : 'max-w-2xl'
            }`}
          >
            <div className="flex items-start justify-between border-b border-line px-5 py-4">
              <div>
                <Dialog.Title className="inline-flex items-center gap-1.5 text-lg font-semibold text-ink">
                  <Sparkles className="h-4 w-4 text-primary" />
                  Edit Subject with AI
                </Dialog.Title>
                <Dialog.Description className="mt-0.5 text-sm text-ink-subtle">
                  Editing <span className="font-medium text-ink-secondary">{subject.title}</span>{' '}
                  (<span className="font-mono">{subject.id}</span>) from its live configuration and
                  creation handoff. Changes are staged and only applied when you confirm.
                </Dialog.Description>
              </div>
              <Dialog.Close
                aria-label="Close modal"
                className="rounded-md p-1.5 text-ink-faint transition hover:bg-surface-muted hover:text-ink-secondary"
              >
                <X className="h-4 w-4" />
              </Dialog.Close>
            </div>

            <div className="max-h-[80vh] overflow-y-auto px-5 pt-4 pb-5">
              {edit.draft && edit.localDoc ? (
                <SubjectDraftWorkspace
                  draft={edit.draft}
                  localDoc={edit.localDoc}
                  busy={edit.busy}
                  mode="edit"
                  error={edit.error}
                  errorCode={edit.errorCode}
                  validationErrors={edit.validationErrors}
                  statusNote={edit.statusNote}
                  stages={edit.stages}
                  currentStage={edit.currentStage}
                  startedAt={edit.startedAt}
                  streamingText={edit.streamingText}
                  thinking={edit.thinking}
                  toolCalls={edit.toolCalls}
                  pendingUserMessage={edit.pendingUserMessage}
                  onDismissError={edit.clearError}
                  onDismissStatus={edit.clearStatusNote}
                  onUpdateDraft={edit.updateLocalDraft}
                  onFlushEdits={() => void edit.flushEdits().catch(() => {})}
                  onSaveDraftDocument={edit.saveDraftDocument}
                  onEditProposalValue={edit.editProposalValue}
                  onSaveProposalValue={edit.saveProposalValue}
                  onSendMessage={edit.sendMessage}
                  onAcceptProposal={edit.acceptProposal}
                  onDeclineProposal={edit.declineProposal}
                  onRegenerateProposal={edit.regenerateProposal}
                  onRetryResearch={edit.retryResearch}
                  onCreateSubject={() => Promise.resolve(false)}
                  onApplyChanges={edit.applyChanges}
                  onOpenSearchSettings={onOpenSettings}
                />
              ) : (
                <div className="space-y-3">
                  <div
                    data-testid="subject-edit-starting"
                    className="rounded-lg border border-line bg-surface-subtle px-3.5 py-2.5 text-xs text-ink-muted"
                  >
                    {edit.loading
                      ? 'Loading the live Subject configuration and handoff…'
                      : 'Preparing the Subject edit conversation…'}
                  </div>
                  {edit.error && (
                    <FeedbackBanner
                      tone="error"
                      message={edit.error}
                      onDismiss={edit.clearError}
                      action={
                        onOpenSettings &&
                        edit.errorCode &&
                        PROVIDER_ERROR_CODES.has(edit.errorCode) ? (
                          <button
                            type="button"
                            onClick={() => onOpenSettings('providers')}
                            className="inline-flex items-center gap-1 rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft"
                          >
                            <Settings className="h-3.5 w-3.5" />
                            Open Settings
                          </button>
                        ) : undefined
                      }
                    />
                  )}
                </div>
              )}
            </div>
          </Dialog.Popup>
        </Dialog.Viewport>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
