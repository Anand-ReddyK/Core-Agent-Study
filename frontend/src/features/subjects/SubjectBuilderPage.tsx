import { useEffect, useRef, useState } from 'react'
import { AlertTriangle } from 'lucide-react'
import type { SubjectResponse } from '../../api/types'
import { navigate } from '../../lib/router'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'
import { useBuilderWideViewport } from './BuilderDraftLayout'
import { BuilderCancelDialog } from './BuilderCancelDialog'
import { BuilderDebugInspector } from './BuilderDebugInspector'
import {
  BuilderHeaderActions,
  BuilderHeaderBackButton,
  BuilderHeaderCancelButton,
  BuilderHeaderDebugButton,
  BuilderHeaderDraftDetails,
  BuilderHeaderDraftToggle,
  BuilderHeaderLeading,
  BuilderHeaderPrimaryAction,
  BuilderHeaderReason,
  BuilderHeaderSkeleton,
  BuilderHeaderStatusChip,
  BuilderHeaderTitle,
  BuilderLoadError,
  ProviderSettingsAction,
  SubjectBuilderHeader,
  SubjectBuilderShell,
  isProviderErrorCode,
  useViewportHeight,
} from './SubjectBuilderShell'
import { SubjectCreatorModal } from './SubjectCreatorModal'
import { SubjectDraftWorkspace } from './SubjectDraftWorkspace'
import {
  NEUTRAL_DRAFT_CREATE_REASON,
  NEUTRAL_DRAFT_LABEL,
  isUntouchedNewSubjectDraft,
} from './subjectDraftGrounding'
import { useSubjectDraft } from './useSubjectDraft'

interface SubjectBuilderPageProps {
  draftId?: string
  debugMode?: boolean
  onLeave: () => void
  onCreated: (subject: SubjectResponse, completedDraftId?: string) => void
  onOpenSettings?: (tab?: 'providers' | 'search') => void
}

export function SubjectBuilderPage({
  draftId,
  debugMode = false,
  onLeave,
  onCreated,
  onOpenSettings,
}: SubjectBuilderPageProps) {
  const isWide = useBuilderWideViewport()
  const viewportHeight = useViewportHeight()
  const compactChrome = !isWide || viewportHeight < 720
  const [draftOpen, setDraftOpen] = useState(true)
  const [debugOpen, setDebugOpen] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [leaving, setLeaving] = useState(false)
  const [cancelOpen, setCancelOpen] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [cancelError, setCancelError] = useState<string | null>(null)
  const cancelTriggerRef = useRef<HTMLButtonElement | null>(null)

  useEffect(() => {
    if (!debugMode) setDebugOpen(false)
  }, [debugMode])

  const edit = useSubjectDraft({
    enabled: true,
    draftId,
    restoreCreatesFresh: true,
    onCreated: (subject, completedDraftId) => {
      onCreated(subject as SubjectResponse, completedDraftId)
    },
  })

  const draft = edit.draft
  const localDoc = edit.localDoc
  const structuredUnmet = draft && Array.isArray(draft.unmet_requirements)
    ? draft.unmet_requirements
    : undefined
  const unmetKeyed = structuredUnmet?.find((req) => req.requirement === 'keyed_search')
  const unmetRead = structuredUnmet?.find((req) => req.requirement === 'read_source')
  const unmetActive =
    structuredUnmet?.filter((req) => req.requirement === 'active_citation') ?? []
  const creationReady = draft
    ? structuredUnmet
      ? structuredUnmet.length === 0
      : Boolean(draft.grounding_ready && draft.search_primary_ok)
    : false
  const neutralStart =
    Boolean(draft) &&
    !creationReady &&
    isUntouchedNewSubjectDraft(draft, localDoc)
  const readinessLabel = !draft
    ? 'Preparing'
    : creationReady
      ? 'Grounded'
      : neutralStart
        ? NEUTRAL_DRAFT_LABEL
        : unmetActive.length > 0
          ? 'Needs citation review'
          : unmetKeyed
            ? 'Needs keyed search'
            : structuredUnmet
              ? 'Needs relevant read'
              : draft.grounding_ready
                ? 'Needs keyed search'
                : 'Needs sourced research'
  const pendingCount = (draft?.proposals ?? []).filter(
    (proposal) => proposal.status === 'pending' || proposal.status === 'stale',
  ).length
  const createReason = !draft
    ? 'Preparing the Subject Draft…'
    : edit.loading
      ? 'Loading the Subject Draft…'
      : edit.busy || draft.continuation
        ? 'Wait for the Builder to finish before creating the Subject.'
        : draft.status !== 'draft'
          ? 'This draft has already been created.'
          : neutralStart
            ? NEUTRAL_DRAFT_CREATE_REASON
            : unmetActive.length > 0
              ? 'Resolve active citations before creation'
              : unmetRead && !unmetKeyed
                ? 'Read relevant source material before creation'
                : !creationReady
                  ? 'Keyed search grounding required before creation'
                  : draft.pending_proposals.length
                    ? 'Decide the pending proposal before creating the Subject.'
                    : null
  const createDisabled = Boolean(createReason) || edit.busy
  const openCancelDialog = () => {
    if (!draft || draft.status !== 'draft' || cancelling || leaving) return
    setCancelError(null)
    setCancelOpen(true)
  }

  const closeCancelDialog = () => {
    if (cancelling) return
    setCancelOpen(false)
    setCancelError(null)
  }

  const handleConfirmCancel = async () => {
    if (cancelling || !draft || draft.status !== 'draft') return
    setCancelling(true)
    setCancelError(null)
    const result = await edit.cancelAndRestart()
    setCancelling(false)
    if (result.ok || result.discarded) {
      setCancelOpen(false)
      setCancelError(null)
      return
    }
    setCancelError(
      result.error ||
        'This Subject Draft could not be cancelled. Your work is unchanged; review the error and try again.',
    )
  }

  const handleLeave = async () => {
    if (leaving) return
    setLeaving(true)
    try {
      await edit.flushAll()
    } catch {
      setLeaving(false)
      return
    }
    setLeaving(false)
    onLeave()
  }

  const header = (
    <SubjectBuilderHeader
      testId="subject-builder-header"
      compactChrome={compactChrome}
      leading={
        <BuilderHeaderLeading compactChrome={compactChrome}>
          <BuilderHeaderBackButton
            label="Leave New Subject"
            onClick={() => void handleLeave()}
            disabled={leaving}
            compactChrome={compactChrome}
          />
          <BuilderHeaderTitle title="New Subject" compactChrome={compactChrome} />
          {draft ? (
            <BuilderHeaderDraftDetails>
              {!compactChrome && (
                <span className="min-w-0 truncate text-[11px] leading-4 text-ink-subtle">
                  Subject Draft{' '}
                  <span className="font-mono text-ink-faint">{draft.draft_id}</span> · rev{' '}
                  {draft.revision}
                </span>
              )}
              <BuilderHeaderStatusChip
                testId="subject-builder-status"
                label={readinessLabel}
                tone={creationReady ? 'success' : neutralStart ? 'neutral' : 'warning'}
                compactChrome={compactChrome}
                showDot={creationReady}
              />
            </BuilderHeaderDraftDetails>
          ) : (
            <BuilderHeaderSkeleton />
          )}
        </BuilderHeaderLeading>
      }
      actions={
        <BuilderHeaderActions>
          {debugMode && (
            <BuilderHeaderDebugButton
              onOpen={() => setDebugOpen(true)}
              compactChrome={compactChrome}
            />
          )}
          <BuilderHeaderDraftToggle
            pressed={draftOpen}
            onToggle={() => setDraftOpen((open) => !open)}
            badgeCount={pendingCount}
            compactChrome={compactChrome}
          />
          {draft?.status === 'draft' && (
            <BuilderHeaderCancelButton
              buttonRef={cancelTriggerRef}
              onClick={openCancelDialog}
              disabled={cancelling || leaving}
              compactChrome={compactChrome}
            />
          )}
          {createReason && (
            <BuilderHeaderReason
              id="subject-builder-create-reason"
              tone={neutralStart ? 'neutral' : 'warning'}
              compactChrome={compactChrome}
            >
              {createReason}
            </BuilderHeaderReason>
          )}
          <BuilderHeaderPrimaryAction
            onClick={() => void edit.createSubject()}
            disabled={createDisabled}
            describedBy={createReason ? 'subject-builder-create-reason' : undefined}
            title={createReason ?? 'Create the Subject from this grounded draft.'}
            compactChrome={compactChrome}
          >
            Create Subject
          </BuilderHeaderPrimaryAction>
        </BuilderHeaderActions>
      }
    />
  )

  const debugInspector = debugMode ? (
    <BuilderDebugInspector
      open={debugOpen}
      onClose={() => setDebugOpen(false)}
      mode="create"
      recordId={draft?.draft_id ?? draftId ?? null}
      liveDebugEvents={edit.liveDebugEvents}
      validation={{
        draft,
        isEditable: draft?.status === 'draft',
        clientValidationErrors: edit.validationErrors,
        error: edit.error,
        errorCode: edit.errorCode,
        errorField: edit.errorField,
        errorAt: edit.errorAt,
        applyGate: {
          stage: 'client-create-gate',
          blockedReason: createReason,
          passedMessage: 'Create preconditions passed for the grounded draft.',
          blockedCode: 'CREATE_BLOCKED',
          readyCode: 'CREATE_READY',
          code: edit.errorCode,
          field: edit.errorField,
          details: structuredUnmet
            ? structuredUnmet.map((req) =>
                [req.requirement, req.message || req.code].filter(Boolean).join(': '),
              )
            : undefined,
        },
      }}
    />
  ) : null

  if (!draft || !localDoc) {
    return (
      <>
        <SubjectBuilderShell>
          {header}
          {edit.error && (
          <FeedbackBanner
            tone="error"
            message={edit.error}
            onDismiss={edit.clearError}
            action={
              onOpenSettings && isProviderErrorCode(edit.errorCode) ? (
                <ProviderSettingsAction onOpenSettings={onOpenSettings} />
              ) : undefined
            }
          />
        )}
        {edit.error ? (
          <BuilderLoadError
            testId="subject-builder-load-error"
            title="The Subject Draft could not be opened."
            description="Your workbench data was not changed. Retry loading the draft, or go back to the Home Hub and start again."
            backLabel="Back to Home"
            onRetry={() => void edit.restore()}
            onLeave={onLeave}
          />
        ) : (
          <div
            aria-label="Loading Subject Draft"
            className="flex min-h-0 flex-1 items-center justify-center rounded-xl border border-line bg-surface p-6"
          >
            <div className="max-w-sm space-y-3 text-center">
              <AlertTriangle className="mx-auto h-5 w-5 text-ink-faint" />
              <p className="text-sm font-medium text-ink">
                {edit.loading ? 'Loading the Subject Draft…' : 'No Subject Draft is active yet.'}
              </p>
              <p className="text-xs leading-relaxed text-ink-subtle">
                Start a New Subject conversation from the Home Hub to shape a grounded draft.
              </p>
            </div>
          </div>
        )}
        </SubjectBuilderShell>
        {debugInspector}
      </>
    )
  }

  if (draft.status === 'created') {
    const subjectId = draft.created_subject_id
    return (
      <SubjectBuilderShell>
        {header}
        <FeedbackBanner
          tone="success"
          message={draft.conclusion ?? `Created ${draft.subject.title}.`}
          action={subjectId ? (
            <button type="button" className="p2-btn p2-btn-outline p2-btn-xs"
              onClick={() => navigate({ view: 'subject', subjectId, tab: 'curriculum' })}>
              Open Subject
            </button>
          ) : undefined}
        />
      </SubjectBuilderShell>
    )
  }

  return (
    <>
      <SubjectBuilderShell>
        {header}
        <SubjectDraftWorkspace
          draft={draft}
          localDoc={localDoc}
          busy={edit.busy}
          fullPage
          showDraft={draftOpen}
          compactChrome={compactChrome}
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
          onSaveDraftDocument={edit.saveDraftDocument}
          onDraftOpenChange={setDraftOpen}
          onEditProposalValue={edit.editProposalValue}
          onSaveProposalValue={edit.saveProposalValue}
          onSendMessage={edit.sendMessage}
          onAcceptProposal={edit.acceptProposal}
          onDeclineProposal={edit.declineProposal}
          onResumeContinuation={edit.resumeContinuation}
          onRegenerateProposal={edit.regenerateProposal}
          onRetryResearch={edit.retryResearch}
          onCreateSubject={edit.createSubject}
          onOpenSearchSettings={onOpenSettings}
          onImportJson={() => setImportOpen(true)}
        />
      </SubjectBuilderShell>
      {debugInspector}
      <SubjectCreatorModal
        open={importOpen}
        initialTab="import"
        onOpenChange={setImportOpen}
        onOpenSettings={onOpenSettings}
        onCreated={(created) => {
          setImportOpen(false)
          onCreated(created)
        }}
      />
      <BuilderCancelDialog
        open={cancelOpen}
        mode="create"
        busy={cancelling}
        error={cancelError}
        triggerRef={cancelTriggerRef}
        onOpenChange={(next) => {
          if (!next) closeCancelDialog()
        }}
        onConfirm={handleConfirmCancel}
        onDismissError={() => {
          setCancelError(null)
          edit.clearError()
        }}
      />
    </>
  )
}
