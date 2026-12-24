import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { Tabs } from '@base-ui/react/tabs'
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  FileText,
  History,
  MessageSquare,
  RefreshCw,
  Send,
  Settings,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import { api, getErrorMessage } from '../../api/client'
import type { SubjectResponse } from '../../api/types'
import type {
  SubjectDraftMessage,
  SubjectDraftProposal,
  SubjectDraftState,
  SubjectEditState,
  SubjectValidationError,
} from '../../api/runtimeTypes'
import { buildHash, navigate, parseHash, type EditPane } from '../../lib/router'
import { AgentWorkTrace } from '../../components/AgentWorkTrace'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'
import { GrowingTextarea } from '../live_study/GrowingTextarea'
import { SubjectEditDiff } from './SubjectEditDiff'
import { SubjectEditHistoryDialog } from './SubjectEditHistoryDialog'
import {
  ProposalCard,
  SubjectEditDraftForm,
  conciseValidationMessage,
  validationFieldLabel,
  validationSectionForField,
} from './SubjectDraftWorkspace'
import { useSubjectDraft } from './useSubjectDraft'

interface SubjectEditPageProps {
  subject: SubjectResponse
  editId?: string
  initialPane?: EditPane
  debugMode?: boolean
  onLeave: () => void
  onSubjectUpdated: (subject: SubjectResponse) => void
  onRefreshWorkspace: () => Promise<void>
  onOpenSettings?: (tab?: 'providers' | 'search') => void
  onSelectEdit?: (editId: string) => void
}

const PROVIDER_ERROR_CODES = new Set([
  'MODEL_NOT_SPECIFIED',
  'PROVIDER_NOT_FOUND',
  'PROVIDER_DISABLED',
  'MISSING_API_KEY',
  'INVALID_API_KEY',
])

const APPLY_CONFLICT_CODES = new Set([
  'EDIT_REVISION_CONFLICT',
  'DRAFT_REVISION_CONFLICT',
  'SUBJECT_EDIT_CONFLICT',
])

type ReviewNotice = { id: number; message: string }

interface ValidationLogEntry {
  id: string
  timestamp: string
  stage: string
  severity: string
  code: string
  field?: string
  message: string
  outcome?: string
}

function useIsWideViewport(): boolean {
  const [isWide, setIsWide] = useState(() => {
    if (typeof window === 'undefined') return true
    if (typeof window.matchMedia !== 'function') return true
    return window.matchMedia('(min-width: 1024px)').matches
  })
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const query = window.matchMedia('(min-width: 1024px)')
    const onChange = () => setIsWide(query.matches)
    onChange()
    if (typeof query.addEventListener === 'function') {
      query.addEventListener('change', onChange)
      return () => query.removeEventListener('change', onChange)
    }
    query.addListener?.(onChange)
    return () => query.removeListener?.(onChange)
  }, [])
  return isWide
}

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

function dedupeValidationErrors(errors: SubjectValidationError[]): SubjectValidationError[] {
  const seen = new Set<string>()
  const result: SubjectValidationError[] = []
  for (const error of errors) {
    if (!error || typeof error !== 'object') continue
    const code = String(error.code || 'VALIDATION_ERROR')
    const field = String(error.field || '')
    const message = String(error.message || '').trim()
    if (!message) continue
    const key = `${code}|${field}|${message}`
    if (seen.has(key)) continue
    seen.add(key)
    result.push({ ...error, code, message, ...(field ? { field } : {}) })
  }
  return result
}

function validationSummaryText(errors: SubjectValidationError[]): string {
  const visible = errors.slice(0, 2).map((error) => {
    const label = validationFieldLabel(error.field)
    return `${label}: ${conciseValidationMessage(error)}`
  })
  const remaining = errors.length > visible.length ? ` (and ${errors.length - visible.length} more)` : ''
  return `${visible.join(' ')}${remaining} Fix the highlighted field, then try again.`
}

function isProposalValidationError(error: SubjectValidationError): boolean {
  const field = String(error.field || '')
  return field.startsWith('proposal') || error.code === 'PROPOSAL_VALIDATION_ERROR'
}

function asRecord(value: unknown): Record<string, any> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, any>)
    : null
}

export function SubjectEditPage({
  subject,
  editId,
  initialPane,
  debugMode = false,
  onLeave,
  onSubjectUpdated,
  onRefreshWorkspace,
  onOpenSettings,
  onSelectEdit,
}: SubjectEditPageProps) {
  const isWide = useIsWideViewport()
  const viewportHeight = useViewportHeight()
  const compactChrome = !isWide || viewportHeight < 720
  const edit = useSubjectDraft({
    enabled: true,
    mode: 'edit',
    subjectId: subject.id,
    editId,
    onApplied: (result) => {
      const updated = result.subject ?? (result as unknown as SubjectResponse)
      if (updated && updated.id) onSubjectUpdated(updated)
      void onRefreshWorkspace()
    },
  })

  const draft = edit.draft
  const localDoc = edit.localDoc
  const isEditable = draft?.status === 'editing'
  const isReadOnly = !isEditable
  const isApplied = draft?.status === 'applied'
  const isDiscarded = draft?.status === 'discarded'
  const isCompleted = isApplied || isDiscarded
  const proposals = draft?.proposals ?? []
  const activeProposals = useMemo(
    () => proposals.filter((p) => p.status === 'pending' || p.status === 'stale'),
    [proposals],
  )
  const pendingProposals = activeProposals.filter((p) => p.status === 'pending')
  const staleProposals = activeProposals.filter((p) => p.status === 'stale')
  const pendingCount = pendingProposals.length
  const staleCount = staleProposals.length
  const hasPendingProposal = pendingCount > 0
  const hasBlockingProposal = activeProposals.length > 0
  const mutationsDisabled = hasPendingProposal
  const diff = draft?.diff ?? null
  const stagedCount = diff?.changes?.length ?? 0
  const hasStagedChanges = Boolean(draft?.has_changes || stagedCount > 0)

  const serverValidationErrors = useMemo(
    () =>
      dedupeValidationErrors([
        ...(draft?.validation_errors ?? []),
        ...(draft?.repair_errors ?? []),
      ]),
    [draft?.validation_errors, draft?.repair_errors],
  )
  const clientValidationErrors = useMemo(() => {
    if (edit.validationErrors.length > 0) return edit.validationErrors
    if (edit.error && edit.errorField) {
      return [
        {
          code: edit.errorCode ?? 'VALIDATION_ERROR',
          field: edit.errorField,
          message: edit.error,
        },
      ]
    }
    return []
  }, [edit.error, edit.errorCode, edit.errorField, edit.validationErrors])
  const allValidationErrors = useMemo(
    () => dedupeValidationErrors([...clientValidationErrors, ...serverValidationErrors]),
    [clientValidationErrors, serverValidationErrors],
  )
  const draftFieldErrors = useMemo(
    () => allValidationErrors.filter((error) => !isProposalValidationError(error)),
    [allValidationErrors],
  )
  const proposalFieldErrors = useMemo(
    () => allValidationErrors.filter((error) => isProposalValidationError(error)),
    [allValidationErrors],
  )
  const hasClientValidationErrors = clientValidationErrors.length > 0

  const [mobilePane, setMobilePane] = useState<'chat' | 'draft'>(
    initialPane === 'chat' ? 'chat' : 'draft',
  )
  const [leftPane, setLeftPane] = useState<'draft' | 'changes'>(
    initialPane === 'changes' ? 'changes' : 'draft',
  )
  const [message, setMessage] = useState('')
  const [proposalEdits, setProposalEdits] = useState<Record<string, unknown>>({})
  const [leaving, setLeaving] = useState(false)
  const [appliedDismissed, setAppliedDismissed] = useState(false)
  const [discardedDismissed, setDiscardedDismissed] = useState(false)
  const [announcement, setAnnouncement] = useState('')
  const [historyOpen, setHistoryOpen] = useState(false)
  const [discardOpen, setDiscardOpen] = useState(false)
  const [discarding, setDiscarding] = useState(false)
  const [discardError, setDiscardError] = useState<string | null>(null)
  const [applyOpen, setApplyOpen] = useState(false)
  const [applyChecking, setApplyChecking] = useState(false)
  const [applyApplying, setApplyApplying] = useState(false)
  const [applyNotice, setApplyNotice] = useState<ReviewNotice | null>(null)
  const [applyError, setApplyError] = useState<string | null>(null)
  const [applyErrorCode, setApplyErrorCode] = useState<string | null>(null)
  const [applyErrorValidation, setApplyErrorValidation] = useState<SubjectValidationError[]>([])
  const [reviewRequired, setReviewRequired] = useState(false)
  const [reviewAcknowledged, setReviewAcknowledged] = useState(false)
  const [chatPaneHeight, setChatPaneHeight] = useState(0)
  const [debugSeverity, setDebugSeverity] = useState('all')
  const applyAttemptedRef = useRef(false)
  const reviewNoticeIdRef = useRef(0)
  const transcriptRef = useRef<HTMLDivElement | null>(null)
  const chatPaneRef = useRef<HTMLElement | null>(null)
  const reviewNoticeRef = useRef<HTMLDivElement | null>(null)
  const applyTriggerRef = useRef<HTMLButtonElement | null>(null)
  const discardTriggerRef = useRef<HTMLButtonElement | null>(null)
  const cancelDiscardRef = useRef<HTMLButtonElement | null>(null)
  const prevAcceptedCountRef = useRef<number | null>(null)
  const transcriptInitialScrollDoneRef = useRef(false)
  const lastTranscriptActivityRef = useRef<string | null>(null)

  const showReviewNotice = useCallback((noticeMessage: string) => {
    reviewNoticeIdRef.current += 1
    setApplyNotice({ id: reviewNoticeIdRef.current, message: noticeMessage })
    setReviewRequired(true)
    setReviewAcknowledged(false)
  }, [])

  const clearApplyError = useCallback(() => {
    setApplyError(null)
    setApplyErrorCode(null)
    setApplyErrorValidation([])
  }, [])

  useEffect(() => {
    setProposalEdits((prev) => {
      const ids = new Set((draft?.proposals ?? []).map((p) => p.id))
      const next: Record<string, unknown> = {}
      let changed = false
      for (const [key, value] of Object.entries(prev)) {
        if (ids.has(key)) next[key] = value
        else changed = true
      }
      return changed ? next : prev
    })
  }, [draft?.proposals])

  useEffect(() => {
    setAppliedDismissed(false)
    setDiscardedDismissed(false)
    setApplyOpen(false)
    setApplyNotice(null)
    setApplyError(null)
    setApplyErrorCode(null)
    setApplyErrorValidation([])
    setReviewRequired(false)
    setReviewAcknowledged(false)
    setDiscardOpen(false)
    setDiscarding(false)
    setDiscardError(null)
    setHistoryOpen(false)
    setDebugSeverity('all')
    transcriptInitialScrollDoneRef.current = false
    lastTranscriptActivityRef.current = null
  }, [draft?.draft_id])

  useEffect(() => {
    if (!isCompleted) return
    setApplyOpen(false)
    setApplyNotice(null)
    setApplyError(null)
    setApplyErrorCode(null)
    setApplyErrorValidation([])
    setReviewRequired(false)
    setReviewAcknowledged(false)
    setLeftPane('changes')
    if (!isWide) setMobilePane('draft')
    // Only transition when the edit completes, not on every width change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isCompleted])

  useEffect(() => {
    if (!draft) return
    const acceptedCount = (draft.proposals ?? []).filter((p) => p.status === 'accepted').length
    if (prevAcceptedCountRef.current === null) {
      prevAcceptedCountRef.current = acceptedCount
      return
    }
    if (acceptedCount > prevAcceptedCountRef.current) {
      setLeftPane('changes')
    }
    prevAcceptedCountRef.current = acceptedCount
  }, [draft, draft?.proposals])

  useEffect(() => {
    if (!draft || typeof window === 'undefined') return
    const current = parseHash(window.location.hash)
    if (current.view !== 'edit' || current.subjectId !== subject.id || current.editId) return
    if (current.pane) return
    const id = draft.edit_id || draft.draft_id
    if (!id) return
    window.history.replaceState(
      null,
      '',
      buildHash({ view: 'edit', subjectId: subject.id, editId: id }),
    )
  }, [draft?.draft_id, draft?.edit_id, subject.id])

  useEffect(() => {
    if (isApplied) {
      setAnnouncement(
        'Changes applied. The live Subject was updated and this edit is now read-only history.',
      )
    } else if (isDiscarded) {
      setAnnouncement(
        'Edit discarded. The live Subject was untouched and this edit is now read-only history.',
      )
    } else if (staleCount > 0) {
      setAnnouncement('A stale proposal needs review or regeneration before applying.')
    } else if (pendingCount > 0) {
      setAnnouncement('A proposal is awaiting your decision.')
    } else if (allValidationErrors.length > 0) {
      setAnnouncement(`${allValidationErrors.length} validation errors need attention.`)
    } else if (applyNotice) {
      setAnnouncement(applyNotice.message)
    } else if (edit.statusNote) {
      setAnnouncement(edit.statusNote)
    }
  }, [
    isApplied,
    isDiscarded,
    pendingCount,
    staleCount,
    applyNotice,
    allValidationErrors.length,
    edit.statusNote,
  ])

  useEffect(() => {
    if (!applyOpen || !applyNotice) return
    const resetScroll = () => {
      const el = document.querySelector('[data-testid="subject-edit-confirm-diff-scroll"]')
      if (el instanceof HTMLElement) el.scrollTop = 0
    }
    resetScroll()
    const timer = setTimeout(() => {
      resetScroll()
      reviewNoticeRef.current?.focus()
    }, 30)
    return () => clearTimeout(timer)
  }, [applyOpen, applyNotice?.id])

  useEffect(() => {
    const el = chatPaneRef.current
    if (!el) return
    const measure = () => setChatPaneHeight(el.clientHeight)
    measure()
    if (typeof ResizeObserver !== 'undefined') {
      const observer = new ResizeObserver(measure)
      observer.observe(el)
      return () => observer.disconnect()
    }
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [draft?.draft_id])

  const composerMaxHeight = useMemo(() => {
    const basis = chatPaneHeight > 0 ? chatPaneHeight * 0.26 : viewportHeight * 0.2
    return Math.max(76, Math.min(200, Math.floor(basis)))
  }, [chatPaneHeight, viewportHeight])

  const messages = useMemo(() => {
    const raw = draft?.messages ?? []
    return [...raw].sort((a, b) => (a.position ?? 0) - (b.position ?? 0))
  }, [draft?.messages])

  const timeline = useMemo(() => {
    const byId = new Map(proposals.map((p) => [p.id, p]))
    const emitted = new Set<string>()
    const items: Array<
      | { key: string; kind: 'message'; message: SubjectDraftMessage }
      | { key: string; kind: 'proposal'; proposal: SubjectDraftProposal }
    > = []
    messages.forEach((item, index) => {
      items.push({ key: `m-${item.id || index}`, kind: 'message', message: item })
      const proposalId =
        typeof item.metadata?.proposal_id === 'string' ? item.metadata.proposal_id : null
      if (proposalId && byId.has(proposalId) && !emitted.has(proposalId)) {
        emitted.add(proposalId)
        items.push({
          key: `p-${proposalId}`,
          kind: 'proposal',
          proposal: byId.get(proposalId)!,
        })
      }
    })
    for (const proposal of proposals) {
      if (!emitted.has(proposal.id)) {
        items.push({ key: `p-${proposal.id}`, kind: 'proposal', proposal })
      }
    }
    return items
  }, [messages, proposals])

  const chatVisible = isWide || mobilePane === 'chat'
  const transcriptActivityKey = [
    draft?.draft_id ?? '',
    messages.length,
    proposals.map((p) => p.status).join(','),
    edit.streamingText ?? '',
    edit.pendingUserMessage ?? '',
    edit.busy ? '1' : '0',
  ].join('|')

  useEffect(() => {
    if (!chatVisible) {
      // Record hidden-tab activity so returning to Chat preserves the prior scroll
      // position unless the user opened Chat for the first time.
      lastTranscriptActivityRef.current = transcriptActivityKey
      return
    }
    const el = transcriptRef.current
    if (!el) return
    if (!transcriptInitialScrollDoneRef.current) {
      el.scrollTop = el.scrollHeight
      transcriptInitialScrollDoneRef.current = true
    } else if (lastTranscriptActivityRef.current !== transcriptActivityKey) {
      el.scrollTop = el.scrollHeight
    }
    lastTranscriptActivityRef.current = transcriptActivityKey
  }, [chatVisible, transcriptActivityKey])

  const proposalValue = (proposal: SubjectDraftProposal): unknown => {
    if (proposal.id in proposalEdits) return proposalEdits[proposal.id]
    if (proposal.user_value !== null && proposal.user_value !== undefined) {
      return proposal.user_value
    }
    return proposal.value
  }

  const applyBlockedReason: string | null = !draft
    ? 'Preparing the edit session…'
    : !isEditable
      ? isApplied
        ? 'This edit has been applied and is read-only.'
        : isDiscarded
          ? 'This edit was discarded and is read-only.'
          : 'This edit is read-only.'
      : edit.loading
        ? 'Loading the edit session…'
        : edit.busy
          ? 'Wait for the Builder to finish before applying.'
          : pendingCount > 0
            ? 'Resolve the pending proposal before applying.'
            : staleCount > 0
              ? 'Regenerate or resolve the stale proposal before applying.'
              : hasClientValidationErrors
                ? 'Fix the highlighted validation errors before applying.'
                : !draft.has_changes || stagedCount === 0
                  ? 'No staged changes to apply yet.'
                  : draft.can_apply === false
                    ? 'Review the staged changes before applying.'
                    : null

  const debugEntries = useMemo<ValidationLogEntry[]>(() => {
    if (!debugMode) return []
    const entries: ValidationLogEntry[] = []
    const baseTimestamp = edit.errorAt || draft?.updated_at || ''
    const pushError = (
      error: SubjectValidationError,
      fallbackStage: string,
      outcome: string,
      fallbackTimestamp = baseTimestamp,
      prefix = 'server',
      index = 0,
    ) => {
      entries.push({
        id: `${prefix}-${index}-${error.code || 'validation'}-${error.field || 'field'}`,
        timestamp: String(error.timestamp || fallbackTimestamp || '—'),
        stage: String(error.stage || fallbackStage),
        severity: String(error.severity || 'error').toLowerCase(),
        code: String(error.code || 'VALIDATION_ERROR'),
        field: error.field ? String(error.field) : undefined,
        message: String(error.message || ''),
        outcome,
      })
    }
    ;(draft?.validation_errors ?? []).forEach((error, index) =>
      pushError(error, 'validation', 'blocked', baseTimestamp, 'validation', index),
    )
    ;(draft?.repair_errors ?? []).forEach((error, index) =>
      pushError(
        error,
        `repair${error.attempt ? ` #${error.attempt}` : ''}`,
        'repair attempt failed',
        baseTimestamp,
        'repair-error',
        index,
      ),
    )
    const pushTrace = (rawHistory: unknown, prefix: string) => {
      if (!Array.isArray(rawHistory)) return
      rawHistory.forEach((rawAttempt, attemptIndex) => {
        const attempt = asRecord(rawAttempt)
        if (!attempt) return
        const attemptNo = attempt.attempt ?? attemptIndex + 1
        const timestamp = String(attempt.timestamp || baseTimestamp || '—')
        const stage = String(attempt.stage || `repair #${attemptNo}`)
        const attemptErrors = Array.isArray(attempt.errors) ? attempt.errors : []
        if (attemptErrors.length === 0) {
          entries.push({
            id: `${prefix}-${attemptIndex}-passed`,
            timestamp,
            stage,
            severity: 'passed',
            code: 'REPAIR_ATTEMPT',
            field: undefined,
            message: `Attempt ${attemptNo} completed without validation errors.`,
            outcome: 'passed',
          })
          return
        }
        attemptErrors.forEach((rawError, errorIndex) => {
          const error = asRecord(rawError)
          if (!error) return
          pushError(
            error as SubjectValidationError,
            stage,
            'repair trace',
            timestamp,
            `${prefix}-attempt-${attemptNo}`,
            errorIndex,
          )
          entries[entries.length - 1].stage = String(error.stage || stage)
        })
      })
    }
    pushTrace(draft?.repair_trace, 'repair-trace')
    const research = asRecord(draft?.research)
    pushTrace(asRecord(asRecord(research?.edit)?.repair)?.history, 'research-repair')
    if (clientValidationErrors.length > 0) {
      clientValidationErrors.forEach((error, index) =>
        pushError(
          error,
          'client-validation',
          `blocked ${edit.errorCode || 'action'}`,
          edit.errorAt || baseTimestamp || '—',
          'client',
          index,
        ),
      )
    } else if (edit.error) {
      entries.push({
        id: 'client-error',
        timestamp: edit.errorAt || baseTimestamp || '—',
        stage: 'client-error',
        severity: 'error',
        code: edit.errorCode || 'CLIENT_ERROR',
        field: edit.errorField || undefined,
        message: edit.error,
        outcome: 'blocked action',
      })
    }
    if (draft && isEditable) {
      entries.push({
        id: 'apply-gate',
        timestamp: baseTimestamp || '—',
        stage: 'client-apply-gate',
        severity: applyBlockedReason ? 'warning' : 'passed',
        code: applyBlockedReason ? edit.errorCode || 'APPLY_BLOCKED' : 'APPLY_READY',
        field: edit.errorField || undefined,
        message: applyBlockedReason || 'Apply preconditions passed for the staged changes.',
        outcome: applyBlockedReason ? 'blocked action' : 'passed',
      })
    }
    return entries
  }, [
    debugMode,
    draft,
    isEditable,
    edit.error,
    edit.errorAt,
    edit.errorCode,
    edit.errorField,
    clientValidationErrors,
    applyBlockedReason,
  ])

  const severityOptions = useMemo(() => {
    const standard = ['all', 'error', 'warning', 'info', 'passed']
    const extras = Array.from(new Set(debugEntries.map((entry) => entry.severity))).filter(
      (severity) => !standard.includes(severity),
    )
    return [...standard, ...extras]
  }, [debugEntries])

  const filteredDebugEntries =
    debugSeverity === 'all'
      ? debugEntries
      : debugEntries.filter((entry) => entry.severity === debugSeverity)

  const statusLabel = !draft
    ? 'Preparing'
    : isApplied
      ? 'Applied'
      : isDiscarded
        ? 'Discarded'
        : staleCount > 0
          ? 'Stale proposal'
          : pendingCount > 0
            ? 'Pending proposal'
            : hasStagedChanges
              ? 'Staged changes'
              : isEditable
                ? 'Editing'
                : 'Read-only'

  const statusChipClass = !draft
    ? 'bg-surface-muted text-ink-muted ring-line'
    : isApplied
      ? 'bg-success-soft text-success-text-strong ring-success-line'
      : isDiscarded
        ? 'bg-surface-muted text-ink-secondary ring-line'
        : staleCount > 0
          ? 'bg-danger-soft text-danger-text-strong ring-danger-line'
          : pendingCount > 0 || hasStagedChanges
            ? 'bg-warning-soft text-warning-text-darker ring-warning-line'
            : isEditable
              ? 'bg-primary-soft text-primary-deep ring-primary-line'
              : 'bg-surface-muted text-ink-muted ring-line'

  const settingsAction = (errorCode?: string | null) => {
    if (!onOpenSettings || !errorCode) return undefined
    if (PROVIDER_ERROR_CODES.has(errorCode)) {
      return (
        <button
          type="button"
          onClick={() => onOpenSettings('providers')}
          className="inline-flex items-center gap-1 rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft"
        >
          <Settings className="h-3.5 w-3.5" />
          Open Settings
        </button>
      )
    }
    if (errorCode === 'GROUNDING_REQUIRED' || errorCode.startsWith('SEARCH_')) {
      return (
        <button
          type="button"
          onClick={() => onOpenSettings('search')}
          className="inline-flex items-center gap-1 rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft"
        >
          <Settings className="h-3.5 w-3.5" />
          Open Search Settings
        </button>
      )
    }
    return undefined
  }

  const focusValidationError = (error: SubjectValidationError) => {
    const focusWithDelay = (selectors: string[]) => {
      setTimeout(() => {
        let target: HTMLElement | null = null
        for (const selector of selectors) {
          const candidate = document.querySelector(selector)
          if (candidate instanceof HTMLElement) {
            target = candidate
            break
          }
        }
        target?.scrollIntoView?.({ block: 'center' })
        target?.focus?.()
      }, 40)
    }
    if (isProposalValidationError(error)) {
      if (!isWide) setMobilePane('chat')
      focusWithDelay([
        '[data-testid="proposal-validation-errors"]',
        '[data-testid="subject-draft-proposal-card"][data-proposal-status="pending"]',
        '[data-testid="subject-edit-chat-pane"]',
      ])
      return
    }
    const section = validationSectionForField(error.field)
    setLeftPane('draft')
    if (!isWide) setMobilePane('draft')
    focusWithDelay([
      section ? `[data-testid="draft-error-${section}"]` : '[data-testid="draft-error-general"]',
      '[data-testid="subject-edit-draft-pane"]',
    ])
  }

  const validationSummaryAction = () => {
    const primary = allValidationErrors[0]
    if (!primary) return undefined
    const settings = settingsAction(primary.code) ?? settingsAction(edit.errorCode)
    if (settings) return settings
    if (isProposalValidationError(primary)) {
      return (
        <button
          type="button"
          onClick={() => focusValidationError(primary)}
          className="inline-flex items-center gap-1 rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft"
        >
          Review proposal
        </button>
      )
    }
    return (
      <button
        type="button"
        onClick={() => focusValidationError(primary)}
        className="inline-flex items-center gap-1 rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft"
      >
        Review highlighted field
      </button>
    )
  }

  const handleLeave = async () => {
    if (leaving) return
    if (!isEditable) {
      onLeave()
      return
    }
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

  const sendCurrentMessage = async () => {
    const trimmed = message.trim()
    if (!trimmed || edit.busy || !isEditable) return
    setMessage('')
    await edit.sendMessage(trimmed)
  }

  const submitMessage = (event: React.FormEvent) => {
    event.preventDefault()
    void sendCurrentMessage()
  }

  const handleUpdateDraft = (next: typeof localDoc) => {
    if (!next) return
    edit.updateLocalDraft(next)
  }

  const handleEditProposalValue = (proposal: SubjectDraftProposal, next: unknown) => {
    setProposalEdits((prev) => ({ ...prev, [proposal.id]: next }))
    edit.editProposalValue(proposal.id, next)
  }

  const handleAcceptProposal = (proposal: SubjectDraftProposal) => {
    const edited = proposal.id in proposalEdits
    void edit.acceptProposal(
      proposal,
      proposalValue(proposal),
      edited || (proposal.user_value !== null && proposal.user_value !== undefined),
    )
  }

  const openDiscardDialog = () => {
    if (!isEditable || discarding) return
    setDiscardError(null)
    setDiscardOpen(true)
  }

  const closeDiscardDialog = () => {
    if (discarding) return
    setDiscardOpen(false)
    setDiscardError(null)
  }

  const handleConfirmDiscard = async () => {
    if (discarding || !isEditable) return
    setDiscarding(true)
    setDiscardError(null)
    const ok = await edit.discardEdit()
    setDiscarding(false)
    if (ok) {
      setDiscardOpen(false)
      return
    }
    setDiscardError(
      'This edit could not be discarded. Nothing in the live Subject was changed. Review the error message above and try again, or cancel to keep editing.',
    )
  }

  const handleSelectEdit = (nextEditId: string) => {
    setHistoryOpen(false)
    if (onSelectEdit) {
      onSelectEdit(nextEditId)
      return
    }
    navigate({ view: 'edit', subjectId: subject.id, editId: nextEditId })
  }

  const checkBeforeApply = async (
    reviewed: SubjectDraftState,
    options: { forceRefresh?: boolean } = {},
  ): Promise<boolean> => {
    setApplyChecking(true)
    setApplyError(null)
    setApplyErrorCode(null)
    setApplyErrorValidation([])
    try {
      const latest = await api.subjectEdits.get(reviewed.draft_id)
      if (latest.status !== 'editing') {
        edit.replaceStateFromServer(latest, { persist: false })
        setApplyError(
          latest.status === 'discarded'
            ? 'This edit was discarded and is read-only.'
            : 'This edit is no longer editable. It may already have been applied.',
        )
        setReviewRequired(false)
        setReviewAcknowledged(false)
        return false
      }
      if (
        latest.revision !== reviewed.revision ||
        latest.base_fingerprint !== reviewed.base_fingerprint ||
        options.forceRefresh
      ) {
        edit.replaceStateFromServer(latest, { persist: false })
        showReviewNotice(
          'This review was based on an older revision of the edit or Subject. The latest changes are shown below; review them and confirm again.',
        )
        return false
      }
      setApplyNotice(null)
      setReviewRequired(false)
      setReviewAcknowledged(true)
      return true
    } catch (err) {
      setApplyError(getErrorMessage(err))
      return false
    } finally {
      setApplyChecking(false)
    }
  }

  const openApplyDialog = async () => {
    if (applyBlockedReason || !draft || !isEditable || applyChecking || applyApplying) return
    applyAttemptedRef.current = false
    clearApplyError()
    setApplyNotice(null)
    setReviewRequired(false)
    setReviewAcknowledged(true)
    setApplyChecking(true)
    let reviewed: SubjectDraftState = draft
    try {
      const flushed = await edit.flushAll()
      if (flushed) reviewed = flushed
    } catch {
      setApplyChecking(false)
      return
    }
    if (reviewed.status !== 'editing') {
      setApplyChecking(false)
      return
    }
    setApplyOpen(true)
    await checkBeforeApply(reviewed)
  }

  const closeApplyDialog = () => {
    if (applyApplying) return
    setApplyOpen(false)
    setApplyNotice(null)
    setApplyError(null)
    setApplyErrorCode(null)
    setApplyErrorValidation([])
    setReviewRequired(false)
    setReviewAcknowledged(false)
    applyAttemptedRef.current = false
  }

  const handleCloseAndFixValidation = () => {
    const targetError = applyErrorValidation[0] ?? allValidationErrors[0]
    closeApplyDialog()
    if (targetError) focusValidationError(targetError)
  }

  const refreshLatestForReview = async (reviewed: SubjectDraftState, conflictMessage?: string) => {
    try {
      const latest = await api.subjectEdits.get(reviewed.draft_id)
      if (latest.status !== 'editing') {
        edit.replaceStateFromServer(latest, { persist: false })
        edit.clearError()
        setApplyError(
          latest.status === 'discarded'
            ? 'This edit was discarded and is read-only.'
            : 'This edit is no longer editable. It may already have been applied.',
        )
        setReviewRequired(false)
        setReviewAcknowledged(false)
        return
      }
      edit.replaceStateFromServer(latest, { persist: false })
      edit.clearError()
      clearApplyError()
      showReviewNotice(
        conflictMessage ||
          'This edit changed before it could be applied. Nothing was applied. The latest changes are shown below; review them and confirm again.',
      )
    } catch (err) {
      setApplyError(getErrorMessage(err))
    }
  }

  const handleConfirmApply = async () => {
    if (
      !draft ||
      !isEditable ||
      applyChecking ||
      applyApplying ||
      applyBlockedReason ||
      applyError
    ) {
      return
    }
    if (reviewRequired && !reviewAcknowledged) return
    applyAttemptedRef.current = true
    setApplyApplying(true)
    clearApplyError()
    const reviewed = draft
    const expectedRevision = reviewed.revision
    setApplyChecking(true)
    try {
      const latest: SubjectEditState = await api.subjectEdits.get(reviewed.draft_id)
      if (latest.status !== 'editing') {
        edit.replaceStateFromServer(latest, { persist: false })
        setApplyError(
          latest.status === 'discarded'
            ? 'This edit was discarded and is read-only.'
            : 'This edit is no longer editable. It may already have been applied.',
        )
        return
      }
      if (
        latest.revision !== expectedRevision ||
        latest.base_fingerprint !== reviewed.base_fingerprint
      ) {
        edit.replaceStateFromServer(latest, { persist: false })
        showReviewNotice(
          'This review was based on an older revision of the edit or Subject. The latest changes are shown below; review them and confirm again.',
        )
        return
      }
      setApplyNotice(null)
      setReviewRequired(false)
      setReviewAcknowledged(false)
      setApplyChecking(false)
      const result = await edit.applyChangesResult(expectedRevision)
      if (result.ok) {
        setApplyOpen(false)
        setApplyNotice(null)
        return
      }
      const code = result.code ?? ''
      if (APPLY_CONFLICT_CODES.has(code)) {
        const conflictMessage =
          code === 'SUBJECT_EDIT_CONFLICT'
            ? result.error ||
              'The Subject changed after this edit started. Nothing was applied. Review the latest changes and confirm again.'
            : 'This edit changed before it could be applied. Nothing was applied. The latest changes are shown below; review them and confirm again.'
        await refreshLatestForReview(reviewed, conflictMessage)
        return
      }
      if (code === 'PENDING_PROPOSAL_DECISION_REQUIRED') {
        setApplyError(
          result.error ||
            'Resolve the pending proposal before applying changes.',
        )
        setApplyErrorCode(code)
        try {
          const latestPending = await api.subjectEdits.get(reviewed.draft_id)
          edit.replaceStateFromServer(latestPending, { persist: false })
        } catch {
          // keep the pending decision error visible
        }
        return
      }
      if (result.validationErrors && result.validationErrors.length > 0) {
        setApplyError(validationSummaryText(result.validationErrors))
        setApplyErrorCode(code || 'EDIT_VALIDATION_ERROR')
        setApplyErrorValidation(result.validationErrors)
        return
      }
      if (code.endsWith('VALIDATION_ERROR')) {
        setApplyError(result.error || 'The staged changes could not be validated.')
        setApplyErrorCode(code)
        return
      }
      setApplyError(
        result.error ||
          (code === 'EDIT_NOT_EDITABLE'
            ? 'This edit is no longer editable. It may already have been applied or discarded.'
            : 'The edit could not be applied. Nothing in the live Subject was changed.'),
      )
      setApplyErrorCode(code || null)
      if (code === 'EDIT_NOT_EDITABLE') {
        try {
          const latestState = await api.subjectEdits.get(reviewed.draft_id)
          edit.replaceStateFromServer(latestState, { persist: false })
        } catch {
          // keep the error visible
        }
      }
    } catch (err) {
      setApplyError(getErrorMessage(err))
    } finally {
      setApplyChecking(false)
      setApplyApplying(false)
    }
  }

  const confirmAllowed =
    Boolean(draft) &&
    isEditable &&
    !applyChecking &&
    !applyApplying &&
    !applyBlockedReason &&
    !applyError &&
    (!reviewRequired || reviewAcknowledged)

  const onConfirmApply = confirmAllowed ? () => void handleConfirmApply() : undefined

  const renderMessage = (item: SubjectDraftMessage, key: string) => {
    if (item.role === 'user') {
      return (
        <div key={key} data-testid="subject-draft-message-user" className="flex justify-end">
          <div className="max-w-[88%] whitespace-pre-wrap break-words rounded-2xl rounded-tr-sm bg-primary-solid px-4 py-2.5 text-sm leading-relaxed text-on-accent shadow-xs [overflow-wrap:anywhere]">
            {item.content}
          </div>
        </div>
      )
    }
    return (
      <div key={key} data-testid="subject-draft-message-assistant" className="flex justify-start">
        <div className="max-w-[92%] whitespace-pre-wrap break-words rounded-2xl rounded-tl-sm border border-line bg-surface px-4 py-2.5 text-sm leading-relaxed text-ink shadow-xs [overflow-wrap:anywhere]">
          <span className="mb-0.5 block text-[10px] font-semibold uppercase tracking-wide text-ink-subtle">
            Builder
          </span>
          {item.content}
        </div>
      </div>
    )
  }

  const renderProposal = (proposal: SubjectDraftProposal) => {
    if (!draft) return null
    return (
      <ProposalCard
        key={proposal.id}
        proposal={proposal}
        draft={draft}
        readOnly={isReadOnly}
        busy={edit.busy}
        editedValue={proposalValue(proposal)}
        fieldErrors={proposalFieldErrors}
        onEditValue={(next) => handleEditProposalValue(proposal, next)}
        onAccept={() => handleAcceptProposal(proposal)}
        onDecline={() => void edit.declineProposal(proposal)}
        onRegenerate={() => void edit.regenerateProposal()}
      />
    )
  }

  const header = (
    <header
      data-testid="subject-edit-header"
      className={`flex shrink-0 min-w-0 flex-col rounded-xl border border-line bg-surface shadow-xs ${
        compactChrome ? 'gap-2 px-3 py-2.5' : 'gap-3 px-4 py-3 sm:px-5'
      } lg:flex-row lg:items-center lg:justify-between`}
    >
      <div className="flex min-w-0 items-start gap-2 sm:gap-3">
        <button
          type="button"
          onClick={() => void handleLeave()}
          disabled={leaving}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition hover:bg-surface-subtle focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus disabled:opacity-50"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          {leaving
            ? 'Leaving…'
            : isApplied || isDiscarded
              ? 'Back to Subject'
              : 'Leave'}
        </button>
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex min-w-0 flex-wrap items-center gap-1.5 sm:gap-2">
            <h1
              className={`inline-flex min-w-0 items-center gap-1.5 font-semibold tracking-tight text-ink ${
                compactChrome ? 'text-base' : 'text-lg'
              }`}
            >
              <Sparkles className="h-4 w-4 shrink-0 text-primary" />
              Edit AI Builder
            </h1>
            {draft ? (
              <>
                <span className="rounded-full bg-surface-muted px-2 py-0.5 font-mono text-[10px] font-medium text-ink-muted ring-1 ring-line sm:text-[11px]">
                  rev {draft.revision}
                </span>
                <span
                  data-testid="subject-edit-status"
                  className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ring-1 sm:text-[11px] ${statusChipClass}`}
                >
                  {statusLabel}
                </span>
              </>
            ) : (
              <span className="h-5 w-28 animate-pulse rounded-full bg-surface-muted" />
            )}
          </div>
          <p
            className={`flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 text-ink-muted ${
              compactChrome ? 'text-[11px]' : 'text-xs'
            }`}
          >
            <span className="min-w-0 break-words font-medium text-ink-secondary [overflow-wrap:anywhere]">
              {subject.title}
            </span>
            <span aria-hidden="true" className="text-ink-ghost">
              ·
            </span>
            <span className="min-w-0 break-all font-mono text-[11px] text-ink-faint [overflow-wrap:anywhere]">
              {subject.id}
            </span>
            {draft && (
              <>
                <span aria-hidden="true" className="text-ink-ghost">
                  ·
                </span>
                <span className="min-w-0 text-[11px] text-ink-subtle">
                  Edit{' '}
                  <span className="break-all font-mono [overflow-wrap:anywhere]">
                    {draft.edit_id || draft.draft_id}
                  </span>
                </span>
              </>
            )}
          </p>
        </div>
      </div>

      <div
        className={`flex shrink-0 flex-wrap items-start gap-1.5 ${
          compactChrome ? '' : 'sm:flex-row sm:items-center sm:gap-2'
        } lg:justify-end`}
      >
        <button
          type="button"
          aria-label="Edit history"
          title="Edit history"
          onClick={() => setHistoryOpen(true)}
          className="inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-ink-secondary transition hover:bg-surface-subtle focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus"
        >
          <History className="h-3.5 w-3.5" />
          <span className={compactChrome ? 'hidden sm:inline' : 'inline'}>Edit history</span>
        </button>
        {isEditable && (
          <button
            ref={discardTriggerRef}
            type="button"
            onClick={openDiscardDialog}
            disabled={discarding || leaving}
            className="inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-danger-line-strong bg-surface px-2.5 py-1.5 text-xs font-medium text-danger-text-strong transition hover:bg-danger-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Trash2 className="h-3.5 w-3.5" />
            Discard
          </button>
        )}
        {!isReadOnly && (
          <div className="flex min-w-0 max-w-[185px] flex-col items-end gap-1 sm:max-w-none">
            <button
              ref={applyTriggerRef}
              type="button"
              onClick={() => void openApplyDialog()}
              disabled={Boolean(applyBlockedReason) || applyChecking}
              aria-describedby="subject-edit-apply-reason"
              title={applyBlockedReason ?? 'Review the staged changes and apply them to the live Subject.'}
              className="inline-flex min-h-8 shrink-0 items-center justify-center gap-1.5 rounded-lg bg-primary-solid px-3.5 py-1.5 text-xs font-medium text-on-accent shadow-xs transition hover:bg-primary-solid-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus disabled:cursor-not-allowed disabled:opacity-50 sm:px-4 sm:py-2 sm:text-sm"
            >
              <CheckCircle2 className="h-4 w-4" />
              Apply changes
            </button>
            <p
              id="subject-edit-apply-reason"
              className={`text-right leading-snug ${
                compactChrome ? 'text-[10px]' : 'text-[11px] sm:max-w-[320px]'
              } ${applyBlockedReason ? 'text-ink-muted' : 'text-success-text-strong'}`}
            >
              {applyBlockedReason ?? 'Ready for final review before applying.'}
            </p>
          </div>
        )}
      </div>
    </header>
  )

  if (!draft) {
    return (
      <div
        data-testid="subject-edit-page"
        className="flex h-full min-h-0 min-w-0 flex-col gap-2 overflow-hidden sm:gap-3"
      >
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
            data-testid="subject-edit-load-error"
            className="flex min-h-0 flex-1 items-center justify-center rounded-xl border border-line bg-surface p-6"
          >
            <div className="max-w-md space-y-3 text-center">
              <p className="text-sm font-medium text-ink">The edit session could not be opened.</p>
              <p className="text-xs leading-relaxed text-ink-subtle">
                Nothing in the live Subject was changed. Retry loading the edit, or go back to the
                Subject and start again.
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
                  Back to Subject
                </button>
              </div>
            </div>
          </div>
        ) : (
          <div
            aria-label="Loading edit session"
            className="grid min-h-0 flex-1 gap-3 overflow-hidden lg:grid-cols-[minmax(0,1.65fr)_minmax(360px,1fr)]"
          >
            <div className="animate-pulse space-y-4 rounded-xl border border-line bg-surface p-5">
              <div className="h-8 w-1/3 rounded-lg bg-surface-muted" />
              <div className="h-5 w-1/2 rounded bg-surface-muted" />
              <div className="h-32 rounded-lg bg-surface-muted" />
              <div className="h-24 rounded-lg bg-surface-muted" />
              <p className="text-xs text-ink-subtle">Loading the live Subject and edit handoff…</p>
            </div>
            <div className="hidden animate-pulse space-y-4 rounded-xl border border-line bg-surface p-5 lg:block">
              <div className="h-6 w-1/2 rounded bg-surface-muted" />
              <div className="h-24 rounded-2xl bg-surface-muted" />
              <div className="ml-auto h-16 w-2/3 rounded-2xl bg-surface-muted" />
              <div className="h-40 rounded-xl bg-surface-muted" />
            </div>
          </div>
        )}
      </div>
    )
  }

  const draftPane = (
    <section
      aria-label="Draft and staged changes"
      data-testid="subject-edit-draft-pane"
      className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden rounded-xl border border-line bg-surface"
    >
      <Tabs.Root
        value={leftPane}
        onValueChange={(value) => setLeftPane(value as 'draft' | 'changes')}
        className="flex h-full min-h-0 flex-col"
      >
        <div
          className={`flex shrink-0 min-w-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-surface ${
            compactChrome ? 'px-3 py-2' : 'px-4 py-2.5'
          }`}
        >
          <Tabs.List
            aria-label="Draft and changes view"
            className="inline-flex min-w-0 max-w-full items-center gap-0.5 rounded-lg border border-line bg-surface-subtle p-0.5"
          >
            <Tabs.Tab
              value="draft"
              className="inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium text-ink-muted transition hover:text-ink data-[active]:bg-surface data-[active]:text-ink data-[active]:shadow-xs"
            >
              Draft
            </Tabs.Tab>
            <Tabs.Tab
              value="changes"
              className="inline-flex min-w-0 items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium text-ink-muted transition hover:text-ink data-[active]:bg-surface data-[active]:text-ink data-[active]:shadow-xs"
            >
              Changes
              <span
                className={`rounded-full px-1.5 py-0.5 text-[10px] font-semibold ${
                  hasStagedChanges
                    ? 'bg-warning-soft text-warning-text-darkest'
                    : 'bg-surface-muted text-ink-muted'
                }`}
              >
                {stagedCount} staged
              </span>
              {hasBlockingProposal && (
                <span className="rounded-full bg-warning-soft-hover px-1.5 py-0.5 text-[10px] font-semibold text-warning-text-darkest">
                  {pendingCount + staleCount} pending
                </span>
              )}
            </Tabs.Tab>
          </Tabs.List>
          {!compactChrome && (
            <p className="text-[11px] leading-snug text-ink-subtle">
              Live Subject stays unchanged until you apply.
            </p>
          )}
        </div>
        <div className="min-h-0 flex-1 overflow-hidden">
          <Tabs.Panel
            value="draft"
            keepMounted
            className={`h-full min-h-0 overflow-y-auto ${
              compactChrome ? 'px-3 py-3' : 'px-4 py-5 sm:px-6'
            }`}
          >
            <div className="mx-auto w-full min-w-0 max-w-[860px]">
              {localDoc && (
                <SubjectEditDraftForm
                  draft={draft}
                  localDoc={localDoc}
                  proposalValues={proposalEdits}
                  readOnly={isReadOnly}
                  mutationsDisabled={mutationsDisabled}
                  fieldErrors={draftFieldErrors}
                  busy={edit.busy}
                  onUpdateDraft={handleUpdateDraft}
                  onFlushEdits={() => void edit.flushEdits().catch(() => {})}
                  onRetryResearch={edit.retryResearch}
                  onOpenSearchSettings={onOpenSettings}
                />
              )}
            </div>
          </Tabs.Panel>
          <Tabs.Panel
            value="changes"
            keepMounted
            className={`h-full min-h-0 overflow-y-auto ${
              compactChrome ? 'px-3 py-3' : 'px-4 py-5 sm:px-6'
            }`}
          >
            <div className="mx-auto w-full min-w-0 max-w-[860px] space-y-4">
              {hasBlockingProposal && !isReadOnly && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warning-line-strong bg-warning-soft px-3 py-2.5 text-xs text-warning-text-darkest">
                  <span className="inline-flex items-start gap-1.5">
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning-text" />
                    {pendingCount > 0
                      ? 'A proposal is awaiting your decision in Chat. Resolve it before applying.'
                      : 'A stale proposal needs regeneration or review in Chat before applying.'}
                  </span>
                  {!isWide && (
                    <button
                      type="button"
                      onClick={() => setMobilePane('chat')}
                      className="rounded-md border border-warning-line-emphasis bg-surface px-2.5 py-1 text-[11px] font-medium text-warning-text-darkest transition hover:bg-warning-soft-hover"
                    >
                      Open Chat
                    </button>
                  )}
                </div>
              )}
              <SubjectEditDiff
                diff={diff}
                mode={isApplied ? 'applied' : isDiscarded ? 'discarded' : 'draft'}
                headingLevel={3}
              />
            </div>
          </Tabs.Panel>
        </div>
      </Tabs.Root>
    </section>
  )

  const chatPane = (
    <section
      ref={chatPaneRef}
      aria-label="Builder chat"
      data-testid="subject-edit-chat-pane"
      className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden rounded-xl border border-line bg-chat-surface"
    >
      <div
        className={`flex shrink-0 min-w-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-surface ${
          compactChrome ? 'px-3 py-2' : 'px-4 py-3'
        }`}
      >
        <div className="min-w-0">
          <h2 className={`${compactChrome ? 'text-xs' : 'text-sm'} font-semibold text-ink`}>
            Builder chat
          </h2>
          {!compactChrome && (
            <p className="mt-0.5 text-xs leading-relaxed text-ink-subtle">
              One proposal at a time. Keep asking questions while a proposal waits for your
              decision.
            </p>
          )}
        </div>
        {isApplied ? (
          <span className="shrink-0 rounded-full bg-success-soft px-2 py-0.5 text-[10px] font-semibold text-success-text-strong ring-1 ring-success-line sm:text-[11px]">
            Read-only history
          </span>
        ) : isDiscarded ? (
          <span className="shrink-0 rounded-full bg-surface-muted px-2 py-0.5 text-[10px] font-semibold text-ink-secondary ring-1 ring-line sm:text-[11px]">
            Discarded
          </span>
        ) : staleCount > 0 ? (
          <span className="shrink-0 rounded-full bg-danger-soft px-2 py-0.5 text-[10px] font-semibold text-danger-text-strong ring-1 ring-danger-line sm:text-[11px]">
            {staleCount} stale
          </span>
        ) : pendingCount > 0 ? (
          <span className="shrink-0 rounded-full bg-warning-soft-hover px-2 py-0.5 text-[10px] font-semibold text-warning-text-darker ring-1 ring-warning-line sm:text-[11px]">
            {pendingCount} pending
          </span>
        ) : null}
      </div>

      {serverValidationErrors.length > 0 && (
        <div
          role="status"
          data-testid="builder-validation-notice"
          className="shrink-0 space-y-1 border-b border-danger-line bg-danger-soft px-3 py-2 text-xs leading-relaxed text-danger-text-deep sm:px-4"
        >
          <p className="font-semibold">
            The Builder could not validate its last response. Nothing was proposed or changed.
          </p>
          <ul className="space-y-0.5">
            {serverValidationErrors.slice(0, 2).map((error, index) => (
              <li
                key={`${error.code}-${error.field ?? index}-${index}`}
                className="break-words [overflow-wrap:anywhere]"
              >
                <span className="font-semibold">{validationFieldLabel(error.field)}:</span>{' '}
                {conciseValidationMessage(error)}
              </li>
            ))}
          </ul>
          {serverValidationErrors.length > 2 && (
            <p className="text-[11px]">
              {serverValidationErrors.length - 2} more validation issue
              {serverValidationErrors.length - 2 === 1 ? '' : 's'} in the validation summary.
            </p>
          )}
        </div>
      )}

      <div
        ref={transcriptRef}
        data-testid="subject-draft-conversation"
        className={`min-h-0 min-w-0 flex-1 space-y-3 overflow-x-hidden overflow-y-auto ${
          compactChrome ? 'px-3 py-3' : 'px-4 py-4'
        }`}
        style={{
          backgroundImage: 'radial-gradient(var(--wb-dot-grid) 1px, transparent 1px)',
          backgroundSize: '18px 18px',
        }}
      >
        {timeline.length === 0 && !edit.pendingUserMessage && !edit.streamingText && !edit.busy && (
          <div className="mx-auto max-w-md rounded-xl border border-dashed border-line-strong bg-surface/90 px-4 py-6 text-center">
            <MessageSquare className="mx-auto h-5 w-5 text-ink-faint" />
            <p className="mt-2 text-sm font-medium text-ink">
              Describe the change you want for this Subject.
            </p>
            <p className="mt-1 text-xs leading-relaxed text-ink-subtle">
              The Builder proposes one change at a time for review. Nothing touches the live
              Subject until you confirm Apply changes.
            </p>
          </div>
        )}

        {timeline.map((item) =>
          item.kind === 'message'
            ? renderMessage(item.message, item.key)
            : renderProposal(item.proposal),
        )}

        {edit.pendingUserMessage && (
          <div className="flex justify-end">
            <div
              data-testid="subject-draft-message-user"
              className="max-w-[88%] whitespace-pre-wrap break-words rounded-2xl rounded-tr-sm bg-primary-solid px-4 py-2.5 text-sm leading-relaxed text-on-accent shadow-xs [overflow-wrap:anywhere]"
            >
              {edit.pendingUserMessage}
            </div>
          </div>
        )}

        {edit.busy && (
          <div className="space-y-2">
            <AgentWorkTrace
              active
              stages={edit.stages}
              currentStage={edit.currentStage}
              startedAt={edit.startedAt}
            />
            {edit.streamingText && (
              <div
                data-testid="subject-draft-message-assistant"
                className="mr-auto max-w-[92%] whitespace-pre-wrap break-words rounded-2xl rounded-tl-sm border border-line bg-surface px-4 py-2.5 text-sm leading-relaxed text-ink shadow-xs [overflow-wrap:anywhere]"
              >
                <span className="mb-0.5 block text-[10px] font-semibold uppercase tracking-wide text-ink-subtle">
                  Builder
                </span>
                {edit.streamingText}
              </div>
            )}
          </div>
        )}
      </div>

      {isReadOnly ? (
        <div
          data-testid="subject-edit-readonly-note"
          className="shrink-0 border-t border-line bg-surface-subtle px-4 py-2.5 text-xs leading-relaxed text-ink-muted"
        >
          {isApplied
            ? 'This edit is complete and read-only. The applied changes remain available in Changes, and resolved proposal decisions stay above.'
            : isDiscarded
              ? 'This edit was discarded and is read-only. The live Subject was untouched; staged changes and resolved proposals stay above for reference.'
              : 'This edit is read-only. Return to the Subject to open a new edit from the live configuration.'}
        </div>
      ) : (
        <form
          onSubmit={submitMessage}
          className={`shrink-0 min-w-0 border-t border-line bg-surface ${
            compactChrome ? 'px-3 py-2' : 'space-y-2 px-4 py-3'
          }`}
        >
          <GrowingTextarea
            data-testid="subject-edit-composer"
            rows={2}
            maxHeightPx={composerMaxHeight}
            aria-label="Message Subject Builder"
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                void sendCurrentMessage()
              }
            }}
            placeholder="Ask a question or describe what to change…"
            disabled={edit.busy}
            className="w-full min-w-0 resize-none rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm leading-relaxed text-ink focus:border-primary-focus focus:outline-none disabled:bg-surface-subtle disabled:text-ink-muted"
          />
          <div
            className={`flex min-w-0 items-center justify-between gap-2 ${
              compactChrome ? 'mt-1.5' : ''
            }`}
          >
            {!compactChrome && (
              <p className="text-[11px] leading-snug text-ink-subtle">
                Enter to send · Shift+Enter for a new line
              </p>
            )}
            <button
              type="submit"
              disabled={edit.busy || !message.trim()}
              aria-label="Send message"
              className="ml-auto inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-primary-solid px-3.5 py-1.5 text-xs font-medium text-on-accent transition hover:bg-primary-solid-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Send className="h-3.5 w-3.5" />
              {edit.busy ? 'Sending…' : 'Send'}
            </button>
          </div>
        </form>
      )}
    </section>
  )

  const workspace = isWide ? (
    <div
      data-testid="subject-edit-workspace"
      className="grid min-h-0 min-w-0 flex-1 grid-cols-[minmax(0,1.65fr)_minmax(360px,1fr)] gap-3 overflow-hidden"
    >
      {draftPane}
      {chatPane}
    </div>
  ) : (
    <Tabs.Root
      value={mobilePane}
      onValueChange={(value) => setMobilePane(value as 'chat' | 'draft')}
      className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden"
    >
      <Tabs.List
        aria-label="Edit builder sections"
        className="flex shrink-0 min-w-0 items-center gap-1 rounded-xl border border-line bg-surface p-1 shadow-xs"
      >
        <Tabs.Tab
          value="chat"
          className={`inline-flex min-w-0 flex-1 items-center justify-center gap-1.5 rounded-lg px-3 text-ink-muted transition hover:text-ink data-[active]:bg-surface-subtle data-[active]:text-ink data-[active]:shadow-xs ${
            compactChrome ? 'py-1.5 text-xs' : 'py-2 text-sm'
          }`}
        >
          <MessageSquare className="h-4 w-4" />
          Chat
          {hasBlockingProposal && (
            <span className="rounded-full bg-warning-soft-hover px-1.5 py-0.5 text-[10px] font-semibold text-warning-text-darkest">
              {pendingCount + staleCount} pending
            </span>
          )}
        </Tabs.Tab>
        <Tabs.Tab
          value="draft"
          className={`inline-flex min-w-0 flex-1 items-center justify-center gap-1.5 rounded-lg px-3 text-ink-muted transition hover:text-ink data-[active]:bg-surface-subtle data-[active]:text-ink data-[active]:shadow-xs ${
            compactChrome ? 'py-1.5 text-xs' : 'py-2 text-sm'
          }`}
        >
          <FileText className="h-4 w-4" />
          Draft
          {hasStagedChanges && (
            <span className="rounded-full bg-warning-soft px-1.5 py-0.5 text-[10px] font-semibold text-warning-text-darkest">
              {stagedCount} staged
            </span>
          )}
          {hasBlockingProposal && (
            <span className="rounded-full bg-warning-soft-hover px-1.5 py-0.5 text-[10px] font-semibold text-warning-text-darkest">
              pending
            </span>
          )}
        </Tabs.Tab>
      </Tabs.List>
      <div className="min-h-0 min-w-0 flex-1 overflow-hidden pt-2">
        <Tabs.Panel value="chat" keepMounted className="h-full min-h-0 overflow-hidden">
          {chatPane}
        </Tabs.Panel>
        <Tabs.Panel value="draft" keepMounted className="h-full min-h-0 overflow-hidden">
          {draftPane}
        </Tabs.Panel>
      </div>
    </Tabs.Root>
  )

  return (
    <div
      data-testid="subject-edit-page"
      className={`flex h-full min-h-0 min-w-0 flex-col overflow-hidden ${
        compactChrome ? 'gap-2' : 'gap-3'
      }`}
    >
      {header}

      <p aria-live="polite" data-testid="subject-edit-announcement" className="sr-only">
        {announcement}
      </p>

      {isApplied && !appliedDismissed && (
        <FeedbackBanner
          tone="success"
          message={`Changes applied to ${String(draft?.subject?.title ?? subject.title)}. The live Subject is updated and this edit is now read-only history.`}
          onDismiss={() => setAppliedDismissed(true)}
        />
      )}

      {isDiscarded && !discardedDismissed && (
        <FeedbackBanner
          tone="info"
          message="Edit discarded. The live Subject was untouched; this edit remains available read-only in Edit history."
          onDismiss={() => setDiscardedDismissed(true)}
        />
      )}

      {edit.statusNote && !isDiscarded && (
        <FeedbackBanner
          tone="info"
          message={edit.statusNote}
          onDismiss={edit.clearStatusNote}
        />
      )}

      {allValidationErrors.length > 0 && (
        <div data-testid="subject-edit-validation-summary" className="shrink-0">
          <FeedbackBanner
            tone="error"
            message={validationSummaryText(allValidationErrors)}
            action={validationSummaryAction()}
            onDismiss={clientValidationErrors.length > 0 ? edit.clearError : undefined}
          />
        </div>
      )}

      {edit.error && clientValidationErrors.length === 0 && (
        <FeedbackBanner
          tone="error"
          message={edit.error}
          onDismiss={edit.clearError}
          action={settingsAction(edit.errorCode)}
        />
      )}

      {debugMode && (
        <details
          data-testid="subject-edit-debug-log"
          className="shrink-0 min-w-0 overflow-hidden rounded-lg border border-info-line bg-surface text-[11px] text-ink-secondary"
        >
          <summary className="flex cursor-pointer list-none flex-wrap items-center justify-between gap-2 px-3 py-2 font-medium text-ink-secondary hover:bg-surface-subtle focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-focus [&::-webkit-details-marker]:hidden">
            <span className="inline-flex min-w-0 items-center gap-1.5">
              <span>Validation log</span>
              <span className="rounded-full bg-surface-muted px-1.5 py-0.5 text-[10px] font-semibold text-ink-muted">
                {debugEntries.length} entries
              </span>
              <span className="rounded-full bg-info-soft px-1.5 py-0.5 text-[10px] font-semibold text-info-text-strong">
                Debug Mode
              </span>
            </span>
            <span className="text-[10px] text-ink-faint">Read-only diagnostics</span>
          </summary>
          <div className="max-h-[32dvh] space-y-2 overflow-y-auto border-t border-line bg-surface-subtle/50 p-3">
            <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
              <p className="min-w-0 text-[11px] leading-relaxed text-ink-subtle">
                Client and server validation checks, including blocked and passed preconditions.
                Secrets and prompts are never shown.
              </p>
              <label className="inline-flex shrink-0 items-center gap-1.5 text-[11px] font-medium text-ink-secondary">
                <span>Severity</span>
                <select
                  aria-label="Filter validation log by severity"
                  data-testid="validation-log-severity-filter"
                  value={debugSeverity}
                  onChange={(e) => setDebugSeverity(e.target.value)}
                  className="rounded-md border border-line-strong bg-surface px-2 py-1 text-[11px] text-ink focus:border-primary-focus focus:outline-none"
                >
                  {severityOptions.map((option) => (
                    <option key={option} value={option}>
                      {option === 'all' ? 'All severities' : option}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {filteredDebugEntries.length === 0 ? (
              <p data-testid="validation-log-empty" className="text-[11px] text-ink-subtle">
                No validation entries for this severity.
              </p>
            ) : (
              <div className="space-y-1.5">
                {filteredDebugEntries.map((entry, index) => (
                  <div
                    key={`${entry.id}-${index}`}
                    data-testid="validation-log-entry"
                    data-severity={entry.severity}
                    className="grid min-w-0 gap-1 rounded-md border border-line bg-surface p-2 text-[11px] leading-relaxed sm:grid-cols-2"
                  >
                    <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
                      <span className="break-all font-mono text-ink-muted [overflow-wrap:anywhere]">
                        {entry.timestamp || '—'}
                      </span>
                      <span className="font-semibold text-ink">{entry.stage}</span>
                      <span className="rounded bg-surface-muted px-1 font-semibold uppercase text-ink-secondary">
                        {entry.severity}
                      </span>
                    </div>
                    <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
                      <span className="break-all font-mono text-ink-secondary [overflow-wrap:anywhere]">
                        {entry.code}
                      </span>
                      <span className="break-all font-mono text-ink-muted [overflow-wrap:anywhere]">
                        {entry.field || 'no field path'}
                      </span>
                    </div>
                    <p className="min-w-0 break-words [overflow-wrap:anywhere] sm:col-span-2">
                      {entry.message}
                      {entry.outcome ? ` — ${entry.outcome}` : ''}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </div>
        </details>
      )}

      {workspace}

      <Dialog.Root
        open={applyOpen}
        onOpenChange={(next) => {
          if (!next) closeApplyDialog()
        }}
      >
        <Dialog.Portal>
          <Dialog.Backdrop className="fixed inset-0 z-40 bg-overlay backdrop-blur-[1px]" />
          <Dialog.Viewport className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto p-3 sm:p-4">
            <Dialog.Popup
              data-testid="subject-edit-apply-dialog"
              finalFocus={applyTriggerRef}
              className="flex max-h-[calc(100dvh-1.5rem)] w-full min-w-0 max-w-3xl flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-xl outline-none sm:max-h-[90vh]"
            >
              <div className="flex shrink-0 items-start justify-between gap-3 border-b border-line px-3 py-2.5 sm:px-5 sm:py-4">
                <div className="min-w-0">
                  <Dialog.Title className="text-base font-semibold text-ink sm:text-lg">
                    Apply and end this edit?
                  </Dialog.Title>
                  <Dialog.Description className="mt-0.5 text-[11px] leading-snug text-ink-subtle sm:text-sm sm:leading-relaxed">
                    Confirm the exact staged changes below. Applying updates the live Subject
                    once and turns this edit session into read-only history.
                  </Dialog.Description>
                </div>
                <button
                  type="button"
                  aria-label="Close apply confirmation"
                  onClick={closeApplyDialog}
                  disabled={applyApplying}
                  className="rounded-md p-1.5 text-ink-faint transition hover:bg-surface-muted hover:text-ink-secondary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus disabled:opacity-50"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-2 overflow-hidden px-3 py-2.5 sm:gap-3 sm:px-5 sm:py-4">
                {(applyChecking || applyNotice || applyError || applyBlockedReason) && (
                  <div className="max-h-[30dvh] shrink-0 space-y-2.5 overflow-y-auto pr-0.5">
                    {applyChecking && (
                      <div
                        data-testid="subject-edit-apply-checking"
                        className="flex items-center gap-2 rounded-lg border border-line bg-surface-subtle px-3 py-2.5 text-xs text-ink-muted"
                      >
                        <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                        Checking the latest edit revision and Subject fingerprint…
                      </div>
                    )}

                    {applyNotice && (
                      <div
                        ref={reviewNoticeRef}
                        role="alert"
                        tabIndex={-1}
                        data-testid="subject-edit-review-notice"
                        className="flex items-start gap-2 rounded-lg border border-warning-line-strong bg-warning-soft px-3.5 py-3 text-xs leading-relaxed text-warning-text-darkest outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
                      >
                        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning-text" />
                        <div className="min-w-0 space-y-2">
                          <p className="break-words [overflow-wrap:anywhere]">
                            {applyNotice.message}
                          </p>
                          {reviewRequired && (
                            <label className="flex cursor-pointer items-start gap-2 text-[11px] font-medium text-warning-text-darkest">
                              <input
                                type="checkbox"
                                data-testid="subject-edit-review-ack"
                                checked={reviewAcknowledged}
                                disabled={applyApplying}
                                onChange={(e) => setReviewAcknowledged(e.target.checked)}
                                className="mt-0.5 h-3.5 w-3.5 shrink-0 rounded border-warning-line-emphasis text-primary focus:ring-primary-focus"
                              />
                              <span className="min-w-0 break-words [overflow-wrap:anywhere]">
                                I reviewed the refreshed changes and want to apply revision{' '}
                                {draft.revision}.
                              </span>
                            </label>
                          )}
                        </div>
                      </div>
                    )}

                    {applyError && (
                      <FeedbackBanner
                        tone="error"
                        message={applyError}
                        onDismiss={clearApplyError}
                        action={
                          <div className="flex flex-wrap items-center gap-2">
                            {applyErrorValidation.length > 0 && (
                              <button
                                type="button"
                                onClick={handleCloseAndFixValidation}
                                className="inline-flex items-center gap-1.5 rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft"
                              >
                                Close and fix field
                              </button>
                            )}
                            {applyErrorValidation.length === 0 && (
                              <button
                                type="button"
                                onClick={() => void checkBeforeApply(draft)}
                                disabled={applyChecking || applyApplying}
                                className="inline-flex items-center gap-1.5 rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft disabled:opacity-50"
                              >
                                <RefreshCw className="h-3.5 w-3.5" />
                                Retry check
                              </button>
                            )}
                            {settingsAction(
                              applyErrorCode ?? edit.errorCode,
                            )}
                          </div>
                        }
                      />
                    )}

                    {(applyBlockedReason || applyError) && !applyChecking && (
                      <p
                        id="subject-edit-confirm-blocked"
                        data-testid="subject-edit-confirm-blocked"
                        className="rounded-lg border border-line bg-surface-subtle px-3 py-2.5 text-xs leading-relaxed text-ink-muted"
                      >
                        {applyBlockedReason ??
                          'Resolve the error and retry the revision check before applying.'}
                      </p>
                    )}
                  </div>
                )}

                <SubjectEditDiff
                  diff={diff}
                  mode="confirm"
                  subjectTitle={subject.title}
                  onConfirmApply={onConfirmApply}
                  onCancelApply={closeApplyDialog}
                  applying={applyApplying}
                  headingLevel={3}
                  className="min-h-0"
                />
              </div>
            </Dialog.Popup>
          </Dialog.Viewport>
        </Dialog.Portal>
      </Dialog.Root>

      <Dialog.Root
        open={discardOpen}
        onOpenChange={(next) => {
          if (!next) closeDiscardDialog()
        }}
      >
        <Dialog.Portal>
          <Dialog.Backdrop className="fixed inset-0 z-40 bg-overlay backdrop-blur-[1px]" />
          <Dialog.Viewport className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto p-4">
            <Dialog.Popup
              data-testid="subject-edit-discard-dialog"
              initialFocus={cancelDiscardRef}
              finalFocus={discardTriggerRef}
              className="flex max-h-[90dvh] w-full min-w-0 max-w-md flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-xl outline-none"
            >
              <div className="flex shrink-0 items-start justify-between gap-3 border-b border-line px-5 py-4">
                <div className="min-w-0">
                  <Dialog.Title className="text-base font-semibold text-ink sm:text-lg">
                    Discard this edit?
                  </Dialog.Title>
                  <Dialog.Description className="mt-0.5 text-xs leading-relaxed text-ink-subtle">
                    This ends the edit without applying anything. It cannot be resumed for editing
                    afterward.
                  </Dialog.Description>
                </div>
                <button
                  type="button"
                  aria-label="Close discard confirmation"
                  onClick={closeDiscardDialog}
                  disabled={discarding}
                  className="rounded-md p-1.5 text-ink-faint transition hover:bg-surface-muted hover:text-ink-secondary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-focus disabled:opacity-50"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
              <div className="min-h-0 flex-1 space-y-2.5 overflow-y-auto px-5 py-4 text-xs leading-relaxed text-ink-secondary">
                <p className="font-medium text-ink">The live Subject stays completely untouched.</p>
                <p>
                  The staged changes, edit conversation, and proposal decisions are kept read-only
                  in Edit history rather than applied to the Subject. No further editing or Apply
                  is possible for this edit.
                </p>
                {discardError && (
                  <FeedbackBanner
                    tone="error"
                    message={discardError}
                    onDismiss={() => setDiscardError(null)}
                  />
                )}
              </div>
              <div className="flex shrink-0 flex-col-reverse gap-2 border-t border-line bg-surface px-5 py-3 sm:flex-row sm:items-center sm:justify-end">
                <button
                  ref={cancelDiscardRef}
                  type="button"
                  onClick={closeDiscardDialog}
                  disabled={discarding}
                  className="inline-flex min-h-9 items-center justify-center rounded-lg border border-line-strong bg-surface px-3.5 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-subtle focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus disabled:opacity-50"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={() => void handleConfirmDiscard()}
                  disabled={discarding}
                  className="inline-flex min-h-9 items-center justify-center gap-1.5 rounded-lg bg-danger px-4 py-2 text-xs font-medium text-on-accent shadow-xs transition hover:bg-danger-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {discarding ? (
                    <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Trash2 className="h-3.5 w-3.5" />
                  )}
                  {discarding ? 'Discarding…' : 'Discard edit'}
                </button>
              </div>
            </Dialog.Popup>
          </Dialog.Viewport>
        </Dialog.Portal>
      </Dialog.Root>

      <SubjectEditHistoryDialog
        open={historyOpen}
        onOpenChange={setHistoryOpen}
        subjectId={subject.id}
        currentEditId={draft.edit_id || draft.draft_id}
        onSelectEdit={handleSelectEdit}
      />
    </div>
  )
}
