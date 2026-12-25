import { useEffect, useState } from 'react'
import {
  AlertTriangle,
  ArrowLeft,
  Bug,
  CheckCircle2,
  FileText,
  RefreshCw,
  Settings,
  Sparkles,
} from 'lucide-react'
import type { SubjectResponse } from '../../api/types'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'
import { useBuilderWideViewport } from './BuilderDraftLayout'
import { BuilderDebugInspector } from './BuilderDebugInspector'
import { SubjectBuilderHeader, SubjectBuilderShell } from './SubjectBuilderShell'
import { SubjectCreatorModal } from './SubjectCreatorModal'
import { SubjectDraftWorkspace } from './SubjectDraftWorkspace'
import { useSubjectDraft } from './useSubjectDraft'

interface SubjectBuilderPageProps {
  draftId?: string
  debugMode?: boolean
  onLeave: () => void
  onCreated: (subject: SubjectResponse) => void
  onOpenSettings?: (tab?: 'providers' | 'search') => void
}

const PROVIDER_ERROR_CODES = new Set([
  'MODEL_NOT_SPECIFIED',
  'PROVIDER_NOT_FOUND',
  'PROVIDER_DISABLED',
  'MISSING_API_KEY',
  'INVALID_API_KEY',
])

function useViewportHeight(): number {
  const [height, setHeight] = useState(() => {
    if (typeof window === 'undefined') return 900
    return window.innerHeight || 900
  })
  useEffect(() => {
    if (typeof window === 'undefined') return
    const onResize = () => setHeight(window.innerHeight || 900)
    onResize()
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])
  return height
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

  useEffect(() => {
    if (!debugMode) setDebugOpen(false)
  }, [debugMode])

  const edit = useSubjectDraft({
    enabled: true,
    draftId,
    onCreated: (subject) => {
      onCreated(subject as SubjectResponse)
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
  const readinessLabel = !draft
    ? 'Preparing'
    : creationReady
      ? 'Grounded'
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
      : edit.busy
        ? 'Wait for the Builder to finish before creating the Subject.'
        : draft.status !== 'draft'
          ? 'This draft has already been created.'
          : unmetActive.length > 0
            ? 'Resolve active citations before creation'
            : unmetRead && !unmetKeyed
              ? 'Read relevant source material before creation'
              : !creationReady
                ? 'Keyed search grounding required before creation'
                : null
  const createDisabled = Boolean(createReason) || edit.busy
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
        <div className={`${compactChrome ? 'gap-1.5' : 'gap-2 sm:gap-3'} flex min-w-[max-content] flex-1 items-center`}>
          <button
            type="button"
            aria-label="Leave New Subject"
            title="Leave New Subject"
            onClick={() => void handleLeave()}
            disabled={leaving}
            className={`${compactChrome ? 'h-7 w-7' : 'h-8 w-8'} inline-flex shrink-0 items-center justify-center rounded-lg text-ink-muted transition hover:bg-surface-muted hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus disabled:opacity-50`}
          >
            <ArrowLeft className="h-[18px] w-[18px]" />
          </button>
          <h1
            className={`inline-flex shrink-0 items-center gap-[7px] font-semibold tracking-[-0.01em] whitespace-nowrap text-ink ${
              compactChrome ? 'text-[13px]' : 'text-[15px] leading-[22px]'
            }`}
          >
            <Sparkles className="h-4 w-4 shrink-0 text-primary" />
            New Subject
          </h1>
          {draft ? (
            <div className="flex min-w-0 flex-wrap items-center gap-2">
              {!compactChrome && (
                <span className="truncate text-[11px] leading-4 text-ink-subtle">
                  Subject Draft{' '}
                  <span className="font-mono text-ink-faint">{draft.draft_id}</span> · rev{' '}
                  {draft.revision}
                </span>
              )}
              <span
                data-testid="subject-builder-status"
                className={`${
                  compactChrome ? 'hidden' : 'inline-flex'
                } shrink-0 items-center gap-1 rounded-full border border-transparent px-2 py-0.5 text-[11px] leading-4 font-semibold whitespace-nowrap ${
                  creationReady
                    ? 'border-success-line bg-success-soft text-success-text-strong'
                    : 'border-warning-line-strong bg-warning-soft-hover text-warning-text-darkest'
                }`}
              >
                {creationReady && (
                  <span
                    aria-hidden="true"
                    className="h-1.5 w-1.5 rounded-full bg-success-text-strong"
                  />
                )}
                {readinessLabel}
              </span>
            </div>
          ) : (
            <span className="h-4 w-28 animate-pulse rounded-full bg-surface-muted" />
          )}
        </div>
      }
      actions={
        <div className="flex shrink-0 items-center justify-end gap-1.5 sm:gap-2">
          {debugMode && (
            <button
              type="button"
              onClick={() => setDebugOpen(true)}
              aria-label="Open builder debug inspector"
              title="Open builder debug inspector"
              className="inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition hover:bg-surface-subtle focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus"
            >
              <Bug className="h-3.5 w-3.5" />
              <span className={compactChrome ? 'sr-only' : ''}>Debug</span>
            </button>
          )}
          <button
            type="button"
            aria-label="Draft"
            aria-pressed={draftOpen}
            onClick={() => setDraftOpen((open) => !open)}
            className={`${compactChrome ? 'min-h-7 px-2 text-[11px]' : 'min-h-8 px-2.5 text-xs'} inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface py-1.5 font-medium text-ink-secondary transition hover:bg-surface-subtle focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus`}
          >
            <FileText className="h-3.5 w-3.5" />
            Draft
            {pendingCount > 0 && (
              <span className="rounded-full bg-warning-soft-hover px-1.5 py-0.5 text-[10px] font-semibold text-warning-text-darkest">
                {pendingCount}
              </span>
            )}
          </button>
          {createReason && (
            <p
              id="subject-builder-create-reason"
              className={`${
                compactChrome ? 'hidden' : 'block'
              } text-right text-[11px] leading-4 font-medium whitespace-nowrap text-warning-text-darkest`}
            >
              {createReason}
            </p>
          )}
          <button
            type="button"
            onClick={() => void edit.createSubject()}
            disabled={createDisabled}
            aria-describedby={createReason ? 'subject-builder-create-reason' : undefined}
            title={createReason ?? 'Create the Subject from this grounded draft.'}
            className={`${compactChrome ? 'min-h-7 px-2.5 text-[11px]' : 'min-h-8 px-3.5 text-xs'} inline-flex shrink-0 items-center justify-center gap-1.5 rounded-lg bg-primary-solid py-1.5 font-medium whitespace-nowrap text-on-accent shadow-xs transition hover:bg-primary-solid-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus disabled:cursor-default disabled:opacity-50 sm:px-4 sm:py-2 sm:text-sm`}
          >
            <CheckCircle2 className="h-4 w-4" />
            Create Subject
          </button>
        </div>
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
        <SubjectBuilderShell compactChrome={compactChrome}>
          {header}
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
        {edit.error ? (
          <div
            data-testid="subject-builder-load-error"
            className="flex min-h-0 flex-1 items-center justify-center rounded-xl border border-line bg-surface p-6"
          >
            <div className="max-w-md space-y-3 text-center">
              <p className="text-sm font-medium text-ink">The Subject Draft could not be opened.</p>
              <p className="text-xs leading-relaxed text-ink-subtle">
                Your workbench data was not changed. Retry loading the draft, or go back to the
                Home Hub and start again.
              </p>
              <div className="flex flex-wrap justify-center gap-2">
                <button
                  type="button"
                  onClick={() => void edit.restore()}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink-secondary transition hover:bg-surface-subtle"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                  Try again
                </button>
                <button
                  type="button"
                  onClick={onLeave}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent transition hover:bg-primary-solid-hover"
                >
                  <ArrowLeft className="h-3.5 w-3.5" />
                  Back to Home
                </button>
              </div>
            </div>
          </div>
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

  return (
    <>
      <SubjectBuilderShell compactChrome={compactChrome}>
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
          onUpdateDraft={edit.updateLocalDraft}
          onFlushEdits={() => void edit.flushEdits().catch(() => {})}
          onSaveDraftDocument={edit.saveDraftDocument}
          onDraftOpenChange={setDraftOpen}
          onEditProposalValue={edit.editProposalValue}
          onSaveProposalValue={edit.saveProposalValue}
          onSendMessage={edit.sendMessage}
          onAcceptProposal={edit.acceptProposal}
          onDeclineProposal={edit.declineProposal}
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
    </>
  )
}
