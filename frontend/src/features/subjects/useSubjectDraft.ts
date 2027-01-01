import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, api, getErrorMessage, recordBuilderDecision } from '../../api/client'
import { isProgressSnapshot } from '../../api/progress'
import type {
  BuilderDebugEvent,
  BuilderDecisionRequest,
  SubjectDraftDocument,
  SubjectDraftFinalEventData,
  SubjectDraftProposal,
  SubjectDraftState,
  SubjectDraftStreamEvent,
  SubjectEditApplyActionResult,
  SubjectEditApplyResponse,
  SubjectUnmetRequirement,
  SubjectValidationError,
  StageEvent,
  ToolCallSummary,
} from '../../api/runtimeTypes'
import {
  streamBuilderContinuation,
  streamSubjectDraft,
  streamSubjectDraftMessage,
  streamSubjectEditMessage,
} from '../../api/sse'
import { parseHash, replaceRoute } from '../../lib/router'
import { upsertStageEvent } from '../../components/LiveProgressCard'
import { mergeBuilderDebugEvents } from './builderActionChain'
import { cleanMissionProposalValue } from './subjectMission'

export const SUBJECT_DRAFT_STORAGE_KEY = 'workbench.subject-draft-id'
export const SUBJECT_EDIT_STORAGE_KEY = 'workbench.subject-edit-id'

function builderProgress(value: unknown, draftId: string) {
  return isProgressSnapshot(value) && value.owner.kind === 'builder' &&
    value.owner.draft_id === draftId ? value : null
}

function cloneDoc(doc: SubjectDraftDocument): SubjectDraftDocument {
  return JSON.parse(JSON.stringify(doc)) as SubjectDraftDocument
}

function canonical(value: unknown): string {
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

function normalizeDraftState(
  incoming: Partial<SubjectDraftState> & Partial<SubjectDraftFinalEventData> & Record<string, unknown>,
  previous: SubjectDraftState | null,
): SubjectDraftState | null {
  const draftId =
    (incoming.draft_id as string | undefined) ||
    (incoming.id as string | undefined) ||
    previous?.draft_id
  if (!draftId) return null
  const incomingProgress = builderProgress(incoming.progress, draftId)
  const previousProgress = builderProgress(previous?.progress, draftId)
  const incomingDraft = incoming.draft as SubjectDraftDocument | undefined
  const fallbackDraft = previous?.draft
  const draftDoc: SubjectDraftDocument = incomingDraft
    ? incomingDraft
    : {
        subject: (incoming.subject as SubjectDraftDocument['subject']) ?? fallbackDraft?.subject ?? {},
        topics: (incoming.topics as SubjectDraftDocument['topics']) ?? fallbackDraft?.topics ?? [],
        sources: (incoming.sources as SubjectDraftDocument['sources']) ?? fallbackDraft?.sources ?? [],
      }
  const proposals =
    (incoming.proposals as SubjectDraftState['proposals'] | undefined) ??
    previous?.proposals ??
    []
  const pending = (
    (incoming.pending_proposals as SubjectDraftState['pending_proposals'] | undefined) ??
    proposals.filter((p) => p.status === 'pending')
  )
  let messages =
    (incoming.messages as SubjectDraftState['messages'] | undefined) ??
    (incoming.conversation as SubjectDraftState['messages'] | undefined) ??
    previous?.messages ??
    []
  const incomingUsage = incoming.usage
  if (incomingUsage && typeof incomingUsage === 'object') {
    let lastAssistantIndex = -1
    messages.forEach((item, index) => {
      if (item.role === 'assistant') lastAssistantIndex = index
    })
    if (lastAssistantIndex >= 0) {
      const target = messages[lastAssistantIndex]
      const metadata =
        target.metadata && typeof target.metadata === 'object' ? target.metadata : {}
      if (!('usage' in metadata)) {
        messages = messages.map((item, index) =>
          index === lastAssistantIndex
            ? { ...item, metadata: { ...metadata, usage: incomingUsage } }
            : item,
        )
      }
    }
  }
  return {
    ...(previous ?? {}),
    ...incoming,
    id: draftId,
    draft_id: draftId,
    thread_id:
      (incoming.thread_id as string | undefined) ?? previous?.thread_id ?? draftId,
    status: (incoming.status as string | undefined) ?? previous?.status ?? 'draft',
    revision: Number(incoming.revision ?? previous?.revision ?? 1),
    progress: incomingProgress && incomingProgress.revision > (previousProgress?.revision ?? 0)
      ? incomingProgress : previousProgress,
    draft: draftDoc,
    subject: draftDoc.subject,
    topics: draftDoc.topics,
    sources: draftDoc.sources,
    proposals,
    pending_proposals: pending,
    latest_proposal:
      ((incoming.proposal as SubjectDraftProposal | null | undefined) ??
        pending[pending.length - 1] ??
        previous?.latest_proposal ??
        null),
    messages,
    conversation: messages,
    grounding_ready: Boolean(incoming.grounding_ready ?? previous?.grounding_ready ?? false),
    search_primary_ok: Boolean(
      incoming.search_primary_ok ?? previous?.search_primary_ok ?? false,
    ),
    read_sources:
      (incoming.read_sources as SubjectDraftState['read_sources'] | undefined) ??
      previous?.read_sources ??
      [],
    search_errors:
      (incoming.search_errors as SubjectDraftState['search_errors'] | undefined) ??
      previous?.search_errors ??
      [],
    unmet_requirements: Array.isArray(incoming.unmet_requirements)
      ? (incoming.unmet_requirements as SubjectUnmetRequirement[])
      : previous?.unmet_requirements,
    validation_errors: Array.isArray(incoming.validation_errors)
      ? (incoming.validation_errors as SubjectValidationError[])
      : previous?.validation_errors ?? [],
    repair_errors: Array.isArray(incoming.repair_errors)
      ? (incoming.repair_errors as SubjectValidationError[])
      : previous?.repair_errors ?? [],
    ...('repair_trace' in incoming
      ? {
          repair_trace: Array.isArray(incoming.repair_trace)
            ? (incoming.repair_trace as SubjectDraftState['repair_trace'])
            : undefined,
        }
      : previous?.repair_trace
        ? { repair_trace: previous.repair_trace }
        : {}),
    created_subject_id:
      (incoming.created_subject_id as string | null | undefined) ??
      previous?.created_subject_id ??
      null,
  } as SubjectDraftState
}

function isNewDraftPayload(payload: unknown): payload is Record<string, unknown> {
  if (!payload || typeof payload !== 'object') return false
  const record = payload as Record<string, unknown>
  const kind = record.kind
  if (kind === 'subject_draft_proposal') return true
  if (typeof kind === 'string' && kind.startsWith('curriculum_onboarding_')) return false
  return Boolean(record.draft || record.revision || record.draft_id || record.proposals)
}

function mergeSectionDiff<T extends Record<string, unknown>>(
  local: T | undefined,
  base: T | undefined,
  latest: T | undefined,
): T {
  const result: Record<string, unknown> = { ...(latest ?? {}) }
  const keys = new Set<string>([
    ...Object.keys(local ?? {}),
    ...Object.keys(base ?? {}),
  ])
  for (const key of keys) {
    if (canonical(local?.[key]) !== canonical(base?.[key])) {
      if (local && key in local) result[key] = local[key]
      else delete result[key]
    }
  }
  return result as T
}

function mergeLocalChangesIntoLatest(
  local: SubjectDraftDocument,
  base: SubjectDraftDocument | null,
  latest: SubjectDraftDocument,
): SubjectDraftDocument {
  if (!base) return cloneDoc(local)
  const merged = cloneDoc(latest)
  const baseSubject = (base.subject ?? {}) as Record<string, unknown>
  const localSubject = (local.subject ?? {}) as Record<string, unknown>
  const latestSubject = (merged.subject ?? {}) as Record<string, unknown>
  for (const key of new Set([...Object.keys(localSubject), ...Object.keys(baseSubject)])) {
    if (canonical(localSubject[key]) === canonical(baseSubject[key])) continue
    if (key === 'goal' || key === 'cadence') {
      latestSubject[key] = mergeSectionDiff(
        localSubject[key] as Record<string, unknown> | undefined,
        baseSubject[key] as Record<string, unknown> | undefined,
        latestSubject[key] as Record<string, unknown> | undefined,
      )
    } else {
      latestSubject[key] = localSubject[key]
    }
  }
  merged.subject = latestSubject as SubjectDraftDocument['subject']

  // Merge changed sources by id while preserving newly researched sources.
  const baseSources = new Map(
    ((base.sources ?? []) as Array<Record<string, unknown>>).map((s) => [String(s.id ?? ''), s]),
  )
  const localSources = new Map(
    ((local.sources ?? []) as Array<Record<string, unknown>>).map((s) => [String(s.id ?? ''), s]),
  )
  if (canonical(local.sources) !== canonical(base.sources)) {
    const nextSources = ((merged.sources ?? []) as Array<Record<string, unknown>>).filter(
      (s) => {
        const id = String(s.id ?? '')
        return !(baseSources.has(id) && !localSources.has(id))
      },
    )
    for (const [id, src] of localSources) {
      const baseSrc = baseSources.get(id)
      const latestIdx = nextSources.findIndex((s) => String(s.id ?? '') === id)
      if (baseSrc && canonical(src) === canonical(baseSrc)) continue
      if (latestIdx >= 0) nextSources[latestIdx] = { ...nextSources[latestIdx], ...src }
      else nextSources.push(src)
    }
    merged.sources = nextSources as SubjectDraftDocument['sources']
  }

  // Merge changed topics/subtopics by id while preserving unrelated concurrent edits.
  const baseTopics = new Map(
    ((base.topics ?? []) as unknown as Array<Record<string, unknown>>).map((t) => [String(t.id ?? ''), t]),
  )
  const localTopics = new Map(
    ((local.topics ?? []) as unknown as Array<Record<string, unknown>>).map((t) => [String(t.id ?? ''), t]),
  )
  if (canonical(local.topics) !== canonical(base.topics)) {
    const nextTopics = ((merged.topics ?? []) as unknown as Array<Record<string, unknown>>).slice()
    for (const [id, topic] of localTopics) {
      const baseTopic = baseTopics.get(id)
      if (baseTopic && canonical(topic) === canonical(baseTopic)) continue
      const idx = nextTopics.findIndex((t) => String(t.id ?? '') === id)
      if (idx === -1) {
        nextTopics.push(topic)
        continue
      }
      const existing = nextTopics[idx]
      if (baseTopic) {
        const baseSubs = new Map(
          ((baseTopic.subtopics ?? []) as Array<Record<string, unknown>>).map((s) => [
            String(s.id ?? ''),
            s,
          ]),
        )
        const localSubs = new Map(
          ((topic.subtopics ?? []) as Array<Record<string, unknown>>).map((s) => [
            String(s.id ?? ''),
            s,
          ]),
        )
        const nextSubs = ((existing.subtopics ?? []) as Array<Record<string, unknown>>).slice()
        for (const [sid, sub] of localSubs) {
          const bsub = baseSubs.get(sid)
          if (bsub && canonical(sub) === canonical(bsub)) continue
          const sidx = nextSubs.findIndex((s) => String(s.id ?? '') === sid)
          if (sidx >= 0) nextSubs[sidx] = sub
          else nextSubs.push(sub)
        }
        nextTopics[idx] = {
          ...existing,
          ...mergeSectionDiff(
            topic as Record<string, unknown>,
            baseTopic as Record<string, unknown>,
            { ...existing, subtopics: nextSubs },
          ),
        }
      } else {
        nextTopics[idx] = topic
      }
    }
    for (const id of baseTopics.keys()) {
      if (!localTopics.has(id)) {
        const idx = nextTopics.findIndex((t) => String(t.id ?? '') === id)
        if (idx >= 0) nextTopics.splice(idx, 1)
      }
    }
    merged.topics = nextTopics as unknown as SubjectDraftDocument['topics']
  }
  return merged
}

function readStorage(key: string): string | null {
  try {
    return typeof window !== 'undefined' ? window.localStorage.getItem(key) : null
  } catch {
    return null
  }
}

function writeStorage(key: string, value: string | null): void {
  try {
    if (typeof window === 'undefined') return
    if (value === null) window.localStorage.removeItem(key)
    else window.localStorage.setItem(key, value)
  } catch {
    // Storage can be unavailable in private/restricted contexts.
  }
}

export interface UseSubjectDraftOptions {
  enabled: boolean
  onCreated?: (subject: any, completedDraftId?: string) => void
  mode?: 'create' | 'edit'
  subjectId?: string
  draftId?: string
  editId?: string
  onApplied?: (result: SubjectEditApplyResponse) => void
  restoreCreatesFresh?: boolean
}

export interface CancelRestartResult {
  ok: boolean
  discarded?: boolean
  error?: string
  code?: string | null
}

export interface UseSubjectDraftResult {
  draft: SubjectDraftState | null
  localDoc: SubjectDraftDocument | null
  loading: boolean
  busy: boolean
  error: string | null
  errorCode: string | null
  errorField: string | null
  errorAt: string | null
  validationErrors: SubjectValidationError[]
  statusNote: string | null
  stages: StageEvent[]
  currentStage: StageEvent | null
  startedAt: string | null
  streamingText: string
  thinking: string
  toolCalls: ToolCallSummary[]
  liveDebugEvents: BuilderDebugEvent[]
  pendingUserMessage: string | null
  clearError: () => void
  clearStatusNote: () => void
  restore: () => Promise<void>
  createBlankDraft: () => Promise<string | null>
  startNew: (prompt: string) => Promise<boolean>
  sendMessage: (message: string, options?: { action?: string }) => Promise<void>
  updateLocalDraft: (next: SubjectDraftDocument) => void
  saveDraftDocument: (next: SubjectDraftDocument) => Promise<void>
  flushEdits: () => Promise<SubjectDraftState | null>
  flushAll: () => Promise<SubjectDraftState | null>
  replaceStateFromServer: (
    state: SubjectDraftState,
    options?: { persist?: boolean },
  ) => void
  editProposalValue: (proposalId: string, value: unknown) => void
  saveProposalValue: (proposalId: string, value: unknown) => Promise<void>
  acceptProposal: (
    proposal: SubjectDraftProposal,
    value?: unknown,
    hasValue?: boolean,
    sourceIds?: string[],
    hasSourceIds?: boolean,
    feedback?: string,
  ) => Promise<void>
  declineProposal: (proposal: SubjectDraftProposal, feedback?: string, requestChanges?: boolean) => Promise<void>
  resumeContinuation: () => Promise<void>
  regenerateProposal: () => Promise<void>
  retryResearch: () => Promise<void>
  createSubject: () => Promise<boolean>
  applyChanges: () => Promise<boolean>
  applyChangesResult: (
    expectedRevision?: number,
    reviewFingerprint?: string,
  ) => Promise<SubjectEditApplyActionResult>
  discardEdit: () => Promise<boolean>
  cancelAndRestart: () => Promise<CancelRestartResult>
  resetDraft: () => void
}

function draftRouteId(state: SubjectDraftState, isEdit: boolean): string {
  return isEdit ? state.edit_id || state.draft_id : state.draft_id
}

export function useSubjectDraft({
  enabled,
  onCreated,
  mode = 'create',
  subjectId,
  draftId: routeDraftId,
  editId,
  onApplied,
  restoreCreatesFresh = false,
}: UseSubjectDraftOptions): UseSubjectDraftResult {
  const isEdit = mode === 'edit'
  const storageKey = isEdit && subjectId ? `${SUBJECT_EDIT_STORAGE_KEY}:${subjectId}` : SUBJECT_DRAFT_STORAGE_KEY
  const activeApi = isEdit ? api.subjectEdits : api.subjectDrafts
  const [draft, setDraftState] = useState<SubjectDraftState | null>(null)
  const [localDoc, setLocalDocState] = useState<SubjectDraftDocument | null>(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusyState] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [errorCode, setErrorCode] = useState<string | null>(null)
  const [errorField, setErrorField] = useState<string | null>(null)
  const [errorAt, setErrorAt] = useState<string | null>(null)
  const [validationErrors, setValidationErrors] = useState<SubjectValidationError[]>([])
  const [statusNote, setStatusNote] = useState<string | null>(null)
  const [stages, setStages] = useState<StageEvent[]>([])
  const [currentStage, setCurrentStage] = useState<StageEvent | null>(null)
  const [startedAt, setStartedAt] = useState<string | null>(null)
  const [streamingText, setStreamingText] = useState('')
  const [thinking, setThinking] = useState('')
  const [toolCalls, setToolCalls] = useState<ToolCallSummary[]>([])
  const [liveDebugEvents, setLiveDebugEvents] = useState<BuilderDebugEvent[]>([])
  const [pendingUserMessage, setPendingUserMessage] = useState<string | null>(null)

  const draftRef = useRef<SubjectDraftState | null>(null)
  const localDocRef = useRef<SubjectDraftDocument | null>(null)
  const baselineDocRef = useRef<SubjectDraftDocument | null>(null)
  const dirtyRef = useRef(false)
  const busyRef = useRef(false)
  const attemptedContinuation = useRef<string | null>(null)
  const streamingRef = useRef(false)
  const abortRef = useRef<AbortController | null>(null)
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const restoreAttemptedRef = useRef(false)
  const flushDrainRef = useRef<Promise<SubjectDraftState | null> | null>(null)
  const proposalDrainRef = useRef<Promise<void> | null>(null)
  const saveTokenRef = useRef(0)
  const proposalEditsRef = useRef<Record<string, unknown>>({})
  const proposalEditTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const mountedRef = useRef(true)
  const generationRef = useRef(0)
  const pendingFreshRestartRef = useRef(false)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      abortRef.current?.abort()
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current)
      if (proposalEditTimerRef.current) clearTimeout(proposalEditTimerRef.current)
    }
  }, [])

  const setBusy = useCallback((next: boolean) => {
    busyRef.current = next
    if (mountedRef.current) setBusyState(next)
  }, [])

  const captureError = useCallback((err: unknown): string => {
    const message = err instanceof ApiError ? err.detail : getErrorMessage(err)
    if (!mountedRef.current) return message
    if (err instanceof ApiError) {
      setError(err.detail)
      setErrorCode(err.code ?? null)
      setErrorField(err.field ?? null)
      setValidationErrors(err.fieldErrors ?? [])
      setErrorAt(new Date().toISOString())
      return message
    }
    setError(getErrorMessage(err))
    setErrorCode(null)
    setErrorField(null)
    setValidationErrors([])
    setErrorAt(new Date().toISOString())
    return message
  }, [])

  const clearError = useCallback(() => {
    setError(null)
    setErrorCode(null)
    setErrorField(null)
    setValidationErrors([])
    setErrorAt(null)
  }, [])

  const syncFromServer = useCallback(
    (state: SubjectDraftState, options: { preserveLocal?: boolean; persist?: boolean } = {}) => {
      draftRef.current = state
      if (mountedRef.current) {
        setDraftState(state)
      }
      if (options.persist !== false && mountedRef.current) {
        writeStorage(storageKey, state.draft_id)
      }
      if (!options.preserveLocal || !dirtyRef.current) {
        const nextDoc = cloneDoc(state.draft)
        localDocRef.current = nextDoc
        baselineDocRef.current = cloneDoc(state.draft)
        dirtyRef.current = false
        if (mountedRef.current) setLocalDocState(nextDoc)
      }
    },
    [storageKey],
  )

  const resetDraft = useCallback(() => {
    generationRef.current += 1
    abortRef.current?.abort()
    abortRef.current = null
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current)
    saveTimerRef.current = null
    if (proposalEditTimerRef.current) clearTimeout(proposalEditTimerRef.current)
    proposalEditTimerRef.current = null
    proposalEditsRef.current = {}
    draftRef.current = null
    localDocRef.current = null
    baselineDocRef.current = null
    dirtyRef.current = false
    streamingRef.current = false
    flushDrainRef.current = null
    proposalDrainRef.current = null
    saveTokenRef.current += 1
    writeStorage(storageKey, null)
    if (mountedRef.current) {
      setDraftState(null)
      setLocalDocState(null)
      setBusyState(false)
      setBusy(false)
      setError(null)
      setErrorCode(null)
      setErrorField(null)
      setValidationErrors([])
      setErrorAt(null)
      setStatusNote(null)
      setStages([])
      setCurrentStage(null)
      setStartedAt(null)
      setStreamingText('')
      setThinking('')
      setToolCalls([])
      setLiveDebugEvents([])
      setPendingUserMessage(null)
    }
  }, [setBusy, storageKey])

  const isCurrentRoute = useCallback(() => {
    if (typeof window === 'undefined') return false
    const current = parseHash(window.location.hash)
    if (isEdit) {
      return (
        current.view === 'edit' &&
        current.subjectId === subjectId &&
        (current.editId ?? undefined) === (editId ?? undefined)
      )
    }
    return (
      current.view === 'builder' &&
      (current.draftId ?? undefined) === (routeDraftId ?? undefined)
    )
  }, [editId, isEdit, routeDraftId, subjectId])

  const updateRoute = useCallback(
    (nextId: string) => {
      if (!mountedRef.current || !isCurrentRoute()) return
      if (isEdit) {
        if (!subjectId) return
        const current = parseHash(window.location.hash)
        const pane =
          current.view === 'edit' && current.subjectId === subjectId ? current.pane : undefined
        replaceRoute({
          view: 'edit',
          subjectId,
          editId: nextId,
          ...(pane ? { pane } : {}),
        })
        return
      }
      replaceRoute({ view: 'builder', draftId: nextId })
    },
    [isCurrentRoute, isEdit, subjectId],
  )

  const restore = useCallback(async () => {
    if (restoreAttemptedRef.current) return
    restoreAttemptedRef.current = true
    clearError()
    setLoading(true)
    const stored = readStorage(storageKey)
    try {
      if (pendingFreshRestartRef.current) {
        if (isEdit && !subjectId) {
          if (mountedRef.current) setLoading(false)
          return
        }
        try {
          const created = isEdit
            ? await api.subjectEdits.create(subjectId!)
            : await api.subjectDrafts.create({})
          if (!mountedRef.current) return
          pendingFreshRestartRef.current = false
          syncFromServer(created)
          updateRoute(draftRouteId(created, isEdit))
          return
        } catch (err) {
          if (!mountedRef.current) return
          restoreAttemptedRef.current = false
          captureError(err)
          return
        }
      }
      if (isEdit) {
        if (!subjectId) {
          if (mountedRef.current) setLoading(false)
          return
        }
        if (editId) {
          try {
            const state = await api.subjectEdits.get(editId)
            if (!mountedRef.current) return
            if (state.status === 'editing') {
              syncFromServer(state)
              updateRoute(draftRouteId(state, true))
            } else {
              if (stored === state.draft_id) writeStorage(storageKey, null)
              syncFromServer(state, { persist: false })
            }
            return
          } catch (err) {
            if (!mountedRef.current) return
            if (err instanceof ApiError && err.status === 404) {
              restoreAttemptedRef.current = false
              setError(
                'This Subject edit could not be found. It may have been discarded or removed.',
              )
              setErrorCode(err.code ?? null)
              setErrorField(null)
              setValidationErrors([])
              setErrorAt(new Date().toISOString())
              return
            }
            throw err
          }
        }
        if (stored) {
          try {
            const state = await api.subjectEdits.get(stored)
            if (!mountedRef.current) return
            if (state.status === 'editing') {
              syncFromServer(state)
              updateRoute(draftRouteId(state, true))
              return
            }
            writeStorage(storageKey, null)
          } catch (err) {
            if (!mountedRef.current) return
            if (!(err instanceof ApiError) || err.status !== 404) throw err
            writeStorage(storageKey, null)
          }
        }
        try {
          const list = await api.subjectEdits.list(subjectId, 'editing')
          if (!mountedRef.current) return
          if (Array.isArray(list) && list.length > 0) {
            syncFromServer(list[0])
            updateRoute(draftRouteId(list[0], true))
            return
          }
        } catch (err) {
          if (!mountedRef.current) return
          if (!(err instanceof ApiError) || err.status !== 404) throw err
        }
        const created = await api.subjectEdits.create(subjectId)
        if (!mountedRef.current) return
        syncFromServer(created)
        updateRoute(draftRouteId(created, true))
        return
      }
      const targetDraftId = routeDraftId || stored
      let skipLegacyList = false
      if (targetDraftId) {
        try {
          const state = await api.subjectDrafts.get(targetDraftId)
          if (!mountedRef.current) return
          if (state.status === 'draft') {
            syncFromServer(state)
            return
          }
          if (routeDraftId && state.status === 'created') {
            syncFromServer(state, { persist: false })
            return
          }
          if (routeDraftId || stored === targetDraftId) {
            writeStorage(SUBJECT_DRAFT_STORAGE_KEY, null)
          }
          // An explicit draft that resolved to a terminal/cancelled state must
          // not fall through to an unrelated legacy active draft.
          skipLegacyList = true
        } catch (err) {
          if (!mountedRef.current) return
          if (!(err instanceof ApiError) || err.status !== 404) throw err
          if (stored === targetDraftId) writeStorage(SUBJECT_DRAFT_STORAGE_KEY, null)
          if (routeDraftId) {
            restoreAttemptedRef.current = false
            setError('This Subject Draft could not be found. It may have been created or removed.')
            return
          }
        }
      }
      if (!skipLegacyList) {
        try {
          const list = await api.subjectDrafts.list('draft')
          if (!mountedRef.current) return
          if (Array.isArray(list) && list.length > 0) {
            syncFromServer(list[0])
            return
          }
        } catch (err) {
          if (!mountedRef.current) return
          if (!(err instanceof ApiError) || err.status !== 404) throw err
        }
      }
      if (restoreCreatesFresh) {
        const created = await api.subjectDrafts.create({})
        if (!mountedRef.current) return
        syncFromServer(created)
        updateRoute(created.draft_id)
      }
    } catch (err) {
      if (!mountedRef.current) return
      restoreAttemptedRef.current = false
      captureError(err)
    } finally {
      if (mountedRef.current) setLoading(false)
    }
  }, [
    captureError,
    clearError,
    editId,
    isEdit,
    restoreCreatesFresh,
    routeDraftId,
    storageKey,
    subjectId,
    syncFromServer,
    updateRoute,
  ])
  useEffect(() => {
    if (!enabled) {
      restoreAttemptedRef.current = false
      return
    }
    if (!draftRef.current) void restore()
  }, [enabled, restore])

  const createBlankDraft = useCallback(async (): Promise<string | null> => {
    if (draftRef.current?.draft_id) return draftRef.current.draft_id
    clearError()
    if (mountedRef.current) setLoading(true)
    try {
      const created = await api.subjectDrafts.create({})
      if (mountedRef.current) syncFromServer(created)
      return created.draft_id
    } catch (err) {
      captureError(err)
      return null
    } finally {
      if (mountedRef.current) setLoading(false)
    }
  }, [captureError, clearError, syncFromServer])

  const reconcileSavedDocument = useCallback(
    (updated: SubjectDraftState, basedOnDoc: SubjectDraftDocument) => {
      const currentLocal = localDocRef.current
      const localUnchanged =
        Boolean(currentLocal) && canonical(currentLocal) === canonical(basedOnDoc)
      syncFromServer(updated, { preserveLocal: true })
      if (localUnchanged) {
        const nextDoc = cloneDoc(updated.draft)
        localDocRef.current = nextDoc
        baselineDocRef.current = cloneDoc(updated.draft)
        dirtyRef.current = false
        if (mountedRef.current) setLocalDocState(nextDoc)
      } else {
        if (currentLocal) {
          localDocRef.current = currentLocal
          dirtyRef.current = true
          if (mountedRef.current) setLocalDocState(currentLocal)
        }
        baselineDocRef.current = cloneDoc(updated.draft)
        dirtyRef.current = true
      }
    },
    [syncFromServer],
  )

  const flushEdits = useCallback(async (): Promise<SubjectDraftState | null> => {
    if (saveTimerRef.current) {
      clearTimeout(saveTimerRef.current)
      saveTimerRef.current = null
    }
    if (streamingRef.current) return draftRef.current
    while (true) {
      if (flushDrainRef.current) {
        const state = await flushDrainRef.current
        if (!dirtyRef.current || streamingRef.current) return state ?? draftRef.current
        continue
      }
      if (!dirtyRef.current || !draftRef.current || !localDocRef.current) {
        return draftRef.current
      }
      const drainGeneration = generationRef.current
      const drain = (async () => {
        while (
          dirtyRef.current &&
          draftRef.current &&
          localDocRef.current &&
          !streamingRef.current
        ) {
          if (generationRef.current !== drainGeneration) return null
          const baseDraft = draftRef.current
          const docToSave = cloneDoc(localDocRef.current)
          const baselineSnapshot = cloneDoc(baselineDocRef.current ?? baseDraft.draft)
          try {
            try {
              const updated = await activeApi.update(baseDraft.draft_id, {
                revision: baseDraft.revision,
                draft: docToSave,
              })
              if (generationRef.current !== drainGeneration) return null
              reconcileSavedDocument(updated, docToSave)
            } catch (err) {
              if (err instanceof ApiError && err.status === 409) {
                const conflictCode = err.code ?? ''
                if (
                  conflictCode === 'DRAFT_REVISION_CONFLICT' ||
                  conflictCode === 'EDIT_REVISION_CONFLICT'
                ) {
                  const latest = await activeApi.get(baseDraft.draft_id)
                  if (generationRef.current !== drainGeneration) return null
                  const localForMerge = localDocRef.current ?? docToSave
                  const merged = mergeLocalChangesIntoLatest(
                    localForMerge,
                    baselineSnapshot,
                    latest.draft,
                  )
                  const updated = await activeApi.update(latest.draft_id, {
                    revision: latest.revision,
                    draft: merged,
                  })
                  if (generationRef.current !== drainGeneration) return null
                  reconcileSavedDocument(updated, localForMerge)
                  setStatusNote(
                    isEdit
                      ? 'Staged edit changed elsewhere; your edit was preserved on the latest revision.'
                      : 'Draft changed elsewhere; your edit was preserved on the latest revision.',
                  )
                } else if (conflictCode === 'PENDING_PROPOSAL_DECISION_REQUIRED') {
                  try {
                    const latest = await activeApi.get(baseDraft.draft_id)
                    if (generationRef.current !== drainGeneration) return null
                    syncFromServer(latest, { preserveLocal: true, persist: false })
                  } catch {
                    // keep the original pending-decision error visible
                  }
                  throw err
                } else {
                  throw err
                }
              } else {
                throw err
              }
            }
          } catch (err) {
            if (generationRef.current !== drainGeneration) return null
            captureError(err)
            throw err
          }
        }
        return draftRef.current
      })()
      let tracked: Promise<SubjectDraftState | null>
      tracked = drain.finally(() => {
        if (flushDrainRef.current === tracked) flushDrainRef.current = null
      })
      flushDrainRef.current = tracked
      const state = await tracked
      if (generationRef.current !== drainGeneration) return null
      if (!dirtyRef.current || streamingRef.current) return state ?? draftRef.current
    }
  }, [activeApi, captureError, isEdit, reconcileSavedDocument, syncFromServer])

  const scheduleSave = useCallback(() => {
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current)
    if (streamingRef.current) return
    saveTimerRef.current = setTimeout(() => {
      saveTimerRef.current = null
      void flushEdits().catch(() => {})
    }, 300)
  }, [flushEdits])

  const flushProposalEdits = useCallback(async () => {
    if (proposalEditTimerRef.current) {
      clearTimeout(proposalEditTimerRef.current)
      proposalEditTimerRef.current = null
    }
    while (true) {
      if (!draftRef.current || Object.keys(proposalEditsRef.current).length === 0) return
      if (proposalDrainRef.current) {
        await proposalDrainRef.current
        continue
      }
      const drainGeneration = generationRef.current
      const drain = (async () => {
        const failedIds = new Set<string>()
        let firstError: unknown = null
        while (draftRef.current) {
          if (generationRef.current !== drainGeneration) return
          const nextId = Object.keys(proposalEditsRef.current).find(
            (id) => !failedIds.has(id),
          )
          if (!nextId) break
          const sentValue = proposalEditsRef.current[nextId]
          const active = draftRef.current
          try {
            const updated = await activeApi.editProposal(active.draft_id, nextId, {
              revision: active.revision,
              value: sentValue,
            })
            if (generationRef.current !== drainGeneration) return
            if (
              nextId in proposalEditsRef.current &&
              canonical(proposalEditsRef.current[nextId]) === canonical(sentValue)
            ) {
              const nextPending = { ...proposalEditsRef.current }
              delete nextPending[nextId]
              proposalEditsRef.current = nextPending
            }
            syncFromServer(updated, { preserveLocal: true })
          } catch (err) {
            if (generationRef.current !== drainGeneration) return
            captureError(err)
            if (err instanceof ApiError) {
              const code = err.code ?? ''
              if (
                code === 'DRAFT_REVISION_CONFLICT' ||
                code === 'EDIT_REVISION_CONFLICT' ||
                code === 'PROPOSAL_STALE'
              ) {
                try {
                  const latest = await activeApi.get(active.draft_id)
                  if (generationRef.current !== drainGeneration) return
                  syncFromServer(latest, { preserveLocal: true })
                } catch {
                  // keep the proposal error visible
                }
              } else if (code === 'PROPOSAL_NOT_PENDING' || code === 'DRAFT_NOT_EDITABLE') {
                if (nextId in proposalEditsRef.current) {
                  const nextPending = { ...proposalEditsRef.current }
                  delete nextPending[nextId]
                  proposalEditsRef.current = nextPending
                }
              }
            }
            failedIds.add(nextId)
            if (firstError === null) firstError = err
          }
        }
        if (firstError !== null) throw firstError
      })()
      let tracked: Promise<void>
      tracked = drain.finally(() => {
        if (proposalDrainRef.current === tracked) proposalDrainRef.current = null
      })
      proposalDrainRef.current = tracked
      await tracked
    }
  }, [activeApi, captureError, syncFromServer])

  const replaceStateFromServer = useCallback(
    (state: SubjectDraftState, options: { persist?: boolean } = {}) => {
      syncFromServer(state, { preserveLocal: false, persist: options.persist })
    },
    [syncFromServer],
  )

  const cleanProposalEditValue = useCallback((proposalId: string, value: unknown): unknown => {
    const current = draftRef.current
    if (!current) return value
    const proposal = [...(current.proposals ?? []), ...(current.pending_proposals ?? [])].find(
      (item) => item.id === proposalId,
    )
    if (proposal?.section.toLowerCase() !== 'goal') return value
    return cleanMissionProposalValue(value)
  }, [])

  const editProposalValue = useCallback(
    (proposalId: string, value: unknown) => {
      clearError()
      const cleaned = cleanProposalEditValue(proposalId, value)
      proposalEditsRef.current = { ...proposalEditsRef.current, [proposalId]: cleaned }
      if (proposalEditTimerRef.current) clearTimeout(proposalEditTimerRef.current)
      proposalEditTimerRef.current = setTimeout(() => {
        proposalEditTimerRef.current = null
        void flushProposalEdits().catch(() => {})
      }, 350)
    },
    [cleanProposalEditValue, clearError, flushProposalEdits],
  )

  const saveProposalValue = useCallback(
    async (proposalId: string, value: unknown): Promise<void> => {
      clearError()
      if (!draftRef.current) return
      const cleaned = cleanProposalEditValue(proposalId, value)
      proposalEditsRef.current = { ...proposalEditsRef.current, [proposalId]: cleaned }
      try {
        await flushProposalEdits()
      } catch (err) {
        if (proposalId in proposalEditsRef.current) {
          if (
            canonical(proposalEditsRef.current[proposalId]) === canonical(cleaned)
          ) {
            const nextPending = { ...proposalEditsRef.current }
            delete nextPending[proposalId]
            proposalEditsRef.current = nextPending
          }
          throw err
        }
        return
      }
    },
    [cleanProposalEditValue, clearError, flushProposalEdits],
  )

  const saveDraftDocument = useCallback(
    async (next: SubjectDraftDocument): Promise<void> => {
      const active = draftRef.current
      if (!active) throw new Error('No editable Subject Draft is loaded.')
      if (isEdit) {
        const pending = active.pending_proposals ?? []
        if (
          pending.length > 0 ||
          (active.proposals ?? []).some((proposal) => proposal.status === 'pending')
        ) {
          throw new Error('Resolve the pending proposal before changing the draft.')
        }
      }
      if (streamingRef.current) {
        throw new Error('Wait for the Builder to finish before saving.')
      }
      clearError()
      if (saveTimerRef.current) {
        clearTimeout(saveTimerRef.current)
        saveTimerRef.current = null
      }
      const previousLocal = localDocRef.current
      const previousBaseline = baselineDocRef.current
      const previousDirty = dirtyRef.current
      const saveToken = ++saveTokenRef.current
      if (!baselineDocRef.current) baselineDocRef.current = cloneDoc(active.draft)
      const nextDoc = cloneDoc(next)
      localDocRef.current = nextDoc
      dirtyRef.current = true
      if (mountedRef.current) setLocalDocState(nextDoc)
      setStatusNote(null)
      try {
        await flushEdits()
      } catch (err) {
        if (
          saveTokenRef.current === saveToken &&
          localDocRef.current &&
          canonical(localDocRef.current) === canonical(nextDoc)
        ) {
          localDocRef.current = previousLocal
          baselineDocRef.current = previousBaseline
          dirtyRef.current = previousDirty
          if (mountedRef.current) setLocalDocState(previousLocal)
        }
        throw err
      }
    },
    [clearError, flushEdits, isEdit],
  )

  const updateLocalDraft = useCallback(
    (next: SubjectDraftDocument) => {
      if (!draftRef.current) return
      if (isEdit) {
        const pending = draftRef.current.pending_proposals ?? []
        if (
          pending.length > 0 ||
          (draftRef.current.proposals ?? []).some((proposal) => proposal.status === 'pending')
        ) {
          return
        }
      }
      clearError()
      if (!baselineDocRef.current) baselineDocRef.current = cloneDoc(draftRef.current.draft)
      localDocRef.current = next
      dirtyRef.current = true
      setLocalDocState(next)
      setStatusNote(null)
      scheduleSave()
      if (!streamingRef.current && !busyRef.current) {
        // Blur/actions call flushEdits immediately; debounce handles typing.
      }
    },
    [clearError, isEdit, scheduleSave],
  )

  const handleEvent = useCallback(
    (
      event: SubjectDraftStreamEvent,
      context: {
        finalState: { value: SubjectDraftState | null }
        streamError: { value: string | null }
        streamCode: { value: string | null }
      },
    ) => {
      if (event.type === 'progress') {
        const current = draftRef.current
        if (!current) return
        const progress = builderProgress(event.data, current.draft_id)
        if (!progress || progress.revision <= (current.progress?.revision ?? 0)) return
        const next = { ...current, progress }
        draftRef.current = next
        setDraftState(next)
        return
      }
      if (event.type === 'stage') {
        setStages((prev) => upsertStageEvent(prev, event.data))
        setCurrentStage(event.data)
        return
      }
      if (event.type === 'token') {
        if (event.data?.text) setStreamingText((prev) => prev + event.data.text)
        return
      }
      if (event.type === 'thinking') {
        if (event.data?.text) setThinking((prev) => prev + event.data.text)
        return
      }
      if (event.type === 'tool:start') {
        const callId = event.data.call_id
        const entry: ToolCallSummary = {
          call_id: callId,
          name: event.data.name,
          input: event.data.input,
          status: 'running',
        }
        setToolCalls((prev) => {
          const index = prev.findIndex((tool) => tool.call_id === callId)
          if (index === -1) return [...prev, entry]
          return prev.map((tool, idx) => (idx === index ? { ...tool, ...entry } : tool))
        })
        return
      }
      if (event.type === 'tool:end') {
        const callId = event.data.call_id
        const status: ToolCallSummary['status'] =
          event.data.status === 'error' ? 'error' : 'ok'
        setToolCalls((prev) => {
          const index = prev.findIndex((tool) => tool.call_id === callId)
          if (index === -1) {
            return [
              ...prev,
              {
                call_id: callId,
                name: event.data.name,
                output: event.data.output,
                status,
              },
            ]
          }
          return prev.map((tool, idx) =>
            idx === index
              ? {
                  ...tool,
                  name: event.data.name || tool.name,
                  output: event.data.output,
                  status,
                }
              : tool,
          )
        })
        return
      }
      if (event.type === 'interrupt') {
        const payload = event.data?.payload
        if (isNewDraftPayload(payload)) {
          const next = normalizeDraftState(payload, draftRef.current)
          if (next) {
            context.finalState.value = next
            syncFromServer(next, { preserveLocal: true })
          }
        }
        return
      }
      if (event.type === 'final') {
        const next = normalizeDraftState(
          event.data as SubjectDraftFinalEventData & Record<string, unknown>,
          draftRef.current,
        )
        if (next) {
          context.finalState.value = next
          syncFromServer(next, { preserveLocal: true })
        }
        return
      }
      if (event.type === 'debug') {
        const incoming = event.data
        if (
          incoming &&
          typeof incoming === 'object' &&
          typeof incoming.id === 'string' &&
          typeof incoming.run_id === 'string' &&
          typeof incoming.seq === 'number'
        ) {
          setLiveDebugEvents((prev) => mergeBuilderDebugEvents(prev, [incoming]))
        }
        return
      }
      if (event.type === 'error') {
        context.streamError.value = event.data?.detail || event.data?.message || 'Builder failed.'
        context.streamCode.value = event.data?.code ?? null
        setError(context.streamError.value)
        setErrorCode(context.streamCode.value)
        setErrorField(null)
        setValidationErrors([])
        setErrorAt(new Date().toISOString())
      }
    },
    [syncFromServer],
  )

  const startNew = useCallback(
    async (prompt: string): Promise<boolean> => {
      setError(null)
      setErrorCode(null)
      setErrorField(null)
      setValidationErrors([])
      setErrorAt(null)
      setStatusNote(null)
      setStages([])
      setCurrentStage(null)
      setStreamingText('')
      setThinking('')
      setToolCalls([])
      setPendingUserMessage(prompt)
      setStartedAt(new Date().toISOString())
      setBusy(true)
      const controller = new AbortController()
      abortRef.current = controller
      streamingRef.current = true
      const runGeneration = generationRef.current
      const context = {
        finalState: { value: null as SubjectDraftState | null },
        streamError: { value: null as string | null },
        streamCode: { value: null as string | null },
      }
      try {
        await streamSubjectDraft(
          { message: prompt, use_web_search: true },
          {
            onEvent: (event) => {
              if (generationRef.current === runGeneration) handleEvent(event, context)
            },
          },
          controller.signal,
        )
        if (generationRef.current !== runGeneration) return true
        if (context.streamError.value) {
          if (mountedRef.current) {
            setError(context.streamError.value)
            setErrorCode(context.streamCode.value)
            setErrorField(null)
            setValidationErrors([])
            setErrorAt(new Date().toISOString())
          }
        }
        return true
      } catch (err) {
        if (controller.signal.aborted || generationRef.current !== runGeneration) return true
        captureError(err)
        return true
      } finally {
        if (generationRef.current === runGeneration) {
          streamingRef.current = false
          if (abortRef.current === controller) abortRef.current = null
          if (mountedRef.current) {
            setBusy(false)
            setStartedAt(null)
            setStreamingText('')
            setThinking('')
            setToolCalls([])
            setPendingUserMessage(null)
          }
          if (dirtyRef.current && draftRef.current) {
            try {
              await flushEdits()
            } catch {
              // error surfaced by flushEdits
            }
          }
        }
      }
    },
    [captureError, flushEdits, handleEvent, setBusy],
  )

  const sendMessage = useCallback(
    async (message: string, options: { action?: string; continuationId?: string } = {}) => {
      const active = draftRef.current
      if (!active || busyRef.current) return
      const continuationId = options.continuationId
      if (!continuationId && active.continuation) return
      if (!continuationId) {
        try {
          await flushEdits()
          await flushProposalEdits()
        } catch {
          return
        }
      }
      const latest = draftRef.current
      if (!latest) return
      setError(null)
      setErrorCode(null)
      setErrorField(null)
      setValidationErrors([])
      setErrorAt(null)
      setStatusNote(null)
      setStages([])
      setCurrentStage(null)
      setStreamingText('')
      setThinking('')
      setToolCalls([])
      setPendingUserMessage(message.trim() || null)
      setStartedAt(new Date().toISOString())
      setBusy(true)
      const controller = new AbortController()
      abortRef.current = controller
      streamingRef.current = true
      const runGeneration = generationRef.current
      const context = {
        finalState: { value: null as SubjectDraftState | null },
        streamError: { value: null as string | null },
        streamCode: { value: null as string | null },
      }
      try {
        if (continuationId) {
          await streamBuilderContinuation(
            isEdit, latest.draft_id, continuationId,
            {
              onEvent: (event) => {
                if (generationRef.current === runGeneration) handleEvent(event, context)
              },
            },
            controller.signal,
          )
          if (generationRef.current !== runGeneration) return
          if (!context.finalState.value) {
            const snapshot = await activeApi.get(latest.draft_id, controller.signal)
            if (generationRef.current !== runGeneration) return
            syncFromServer(snapshot, { preserveLocal: true })
            if (snapshot.continuation && !context.streamError.value) {
              throw new Error('The decision is saved. Resume the Builder to continue.')
            }
          }
        } else if (isEdit) {
          await streamSubjectEditMessage(
            latest.draft_id,
            { message: message.trim() || null, action: options.action ?? null, use_web_search: true },
            {
              onEvent: (event) => {
                if (generationRef.current === runGeneration) handleEvent(event, context)
              },
            },
            controller.signal,
          )
        } else {
          await streamSubjectDraftMessage(
            latest.draft_id,
            { message: message.trim() || null, action: options.action ?? null, use_web_search: true },
            {
              onEvent: (event) => {
                if (generationRef.current === runGeneration) handleEvent(event, context)
              },
            },
            controller.signal,
          )
        }
        if (generationRef.current !== runGeneration) return
        if (context.streamError.value) {
          if (mountedRef.current) {
            setError(context.streamError.value)
            setErrorCode(context.streamCode.value)
            setErrorField(null)
            setValidationErrors([])
            setErrorAt(new Date().toISOString())
          }
        }
        const finalState = context.finalState.value
        if (finalState && mountedRef.current) {
          draftRef.current = finalState
        }
      } catch (err) {
        if (controller.signal.aborted || generationRef.current !== runGeneration) return
        captureError(err)
      } finally {
        if (generationRef.current === runGeneration) {
          streamingRef.current = false
          if (abortRef.current === controller) abortRef.current = null
          if (mountedRef.current) {
            setBusy(false)
            setStartedAt(null)
            setStreamingText('')
            setThinking('')
            setToolCalls([])
            setPendingUserMessage(null)
          }
          if (dirtyRef.current && draftRef.current) {
            const hasPending =
              (draftRef.current.pending_proposals ?? []).length > 0 ||
              (draftRef.current.proposals ?? []).some((proposal) => proposal.status === 'pending')
            if (!hasPending) {
              try {
                await flushEdits()
              } catch {
                // error surfaced by flushEdits
              }
            }
          }
        }
      }
    },
    [activeApi, captureError, flushEdits, flushProposalEdits, handleEvent, isEdit, setBusy, syncFromServer],
  )

  const resumeContinuation = useCallback(async () => {
    const id = draftRef.current?.continuation?.proposal_id
    if (id) await sendMessage('', { continuationId: id })
  }, [sendMessage])

  useEffect(() => {
    const id = draft?.continuation?.proposal_id ?? null
    if (!id) attemptedContinuation.current = null
    if (!id || busy || attemptedContinuation.current === id) return
    attemptedContinuation.current = id
    void resumeContinuation()
  }, [busy, draft?.continuation?.proposal_id, resumeContinuation])

  const applyActionResult = useCallback(
    async (
      action: () => Promise<SubjectDraftState>,
      options: { flushBefore?: boolean } = {},
    ) => {
      const actionGeneration = generationRef.current
      clearError()
      setStatusNote(null)
      setBusy(true)
      try {
        if (options.flushBefore !== false) {
          await flushEdits()
          await flushProposalEdits()
        }
        if (generationRef.current !== actionGeneration) return
        const updated = await action()
        if (generationRef.current !== actionGeneration) return
        if (isEdit && dirtyRef.current && localDocRef.current && baselineDocRef.current) {
          const merged = mergeLocalChangesIntoLatest(
            localDocRef.current,
            baselineDocRef.current,
            updated.draft,
          )
          localDocRef.current = merged
          baselineDocRef.current = cloneDoc(updated.draft)
          dirtyRef.current = true
          if (mountedRef.current) setLocalDocState(merged)
          syncFromServer(updated, { preserveLocal: true })
          scheduleSave()
        } else {
          syncFromServer(updated)
        }
      } catch (err) {
        if (generationRef.current !== actionGeneration) return
        captureError(err)
        if (err instanceof ApiError) {
          if (
            err.code === 'PROPOSAL_STALE' ||
            err.code === 'PROPOSAL_REVISION_CONFLICT' ||
            err.code === 'PROPOSAL_NOT_PENDING' ||
            err.code === 'DECISION_ALREADY_RECORDED' ||
            err.code === 'CONTINUATION_PENDING' ||
            err.code === 'DRAFT_REVISION_CONFLICT' ||
            err.code === 'EDIT_REVISION_CONFLICT' ||
            err.code === 'PENDING_PROPOSAL_DECISION_REQUIRED'
          ) {
            const active = draftRef.current
            if (active) {
              try {
                const latest = await activeApi.get(active.draft_id)
                if (generationRef.current !== actionGeneration) return
                syncFromServer(latest, { preserveLocal: true })
                if (
                  dirtyRef.current &&
                  err.code !== 'PENDING_PROPOSAL_DECISION_REQUIRED' &&
                  err.code !== 'PROPOSAL_STALE'
                ) {
                  await flushEdits()
                }
              } catch {
                // keep existing state
              }
            }
          }
        }
      } finally {
        if (generationRef.current === actionGeneration) setBusy(false)
      }
    },
    [
      activeApi,
      captureError,
      clearError,
      flushEdits,
      flushProposalEdits,
      isEdit,
      scheduleSave,
      syncFromServer,
      setBusy,
    ],
  )

  const acceptProposal = useCallback(
    async (
      proposal: SubjectDraftProposal,
      value?: unknown,
      hasValue = false,
      sourceIds?: string[],
      hasSourceIds = false,
      feedback = '',
    ) => {
      const active = draftRef.current
      if (!active || busyRef.current) return
      if (proposal.proposal_revision !== undefined) {
        const payload: BuilderDecisionRequest = {
          decision: 'accept', revision: active.revision,
          proposal_revision: proposal.proposal_revision, feedback,
        }
        if (hasValue) payload.value = cleanProposalEditValue(proposal.id, value)
        if (hasSourceIds) payload.source_ids = sourceIds ?? []
        if (proposalEditTimerRef.current) {
          clearTimeout(proposalEditTimerRef.current)
          proposalEditTimerRef.current = null
        }
        delete proposalEditsRef.current[proposal.id]
        await applyActionResult(
          () => recordBuilderDecision(isEdit, active.draft_id, proposal.id, payload),
          { flushBefore: !isEdit },
        )
        return
      }
      if (isEdit) {
        if (proposalEditTimerRef.current) {
          clearTimeout(proposalEditTimerRef.current)
          proposalEditTimerRef.current = null
        }
        delete proposalEditsRef.current[proposal.id]
      }
      await applyActionResult(
        async () => {
          const current = draftRef.current ?? active
          const payload: Record<string, unknown> = { revision: current.revision }
          const cleanedValue =
            proposal.section.toLowerCase() === 'goal'
              ? cleanMissionProposalValue(value)
              : value
          const cleanedGoal =
            proposal.section.toLowerCase() === 'goal' &&
            canonical(cleanedValue) !== canonical(value)
          if (hasValue || cleanedGoal) payload.value = cleanedValue
          if (hasSourceIds) payload.source_ids = sourceIds ?? []
          return activeApi.acceptProposal(current.draft_id, proposal.id, payload)
        },
        { flushBefore: !isEdit },
      )
    },
    [activeApi, applyActionResult, cleanProposalEditValue, isEdit],
  )

  const declineProposal = useCallback(
    async (proposal: SubjectDraftProposal, feedback = '', requestChanges = false) => {
      const active = draftRef.current
      if (!active || busyRef.current) return
      if (isEdit || proposal.proposal_revision !== undefined) {
        if (proposalEditTimerRef.current) {
          clearTimeout(proposalEditTimerRef.current)
          proposalEditTimerRef.current = null
        }
        delete proposalEditsRef.current[proposal.id]
      }
      if (proposal.proposal_revision !== undefined) {
        const payload: BuilderDecisionRequest = {
          decision: requestChanges ? 'request_changes' : 'decline', revision: active.revision,
          proposal_revision: proposal.proposal_revision, feedback,
        }
        await applyActionResult(
          () => recordBuilderDecision(isEdit, active.draft_id, proposal.id, payload),
          { flushBefore: !isEdit },
        )
        return
      }
      await applyActionResult(
        async () => {
          const current = draftRef.current ?? active
          return activeApi.declineProposal(current.draft_id, proposal.id, {
            revision: current.revision,
          })
        },
        { flushBefore: !isEdit },
      )
    },
    [activeApi, applyActionResult, isEdit],
  )

  const regenerateProposal = useCallback(async () => {
    if (isEdit) {
      const active = draftRef.current
      if (!active) return
      if (
        (active.pending_proposals ?? []).some((proposal) => proposal.status === 'pending') ||
        (active.proposals ?? []).some((proposal) => proposal.status === 'pending')
      ) {
        return
      }
      await sendMessage('', { action: 'regenerate_proposal' })
      return
    }
    await sendMessage('Please regenerate the proposal using the latest draft values.')
  }, [isEdit, sendMessage])

  const retryResearch = useCallback(async () => {
    const active = draftRef.current
    if (!active) return
    if (isEdit) {
      if (
        (active.pending_proposals ?? []).some((proposal) => proposal.status === 'pending') ||
        (active.proposals ?? []).some((proposal) => proposal.status === 'pending')
      ) {
        return
      }
    }
    await applyActionResult(async () => {
      const current = draftRef.current ?? active
      return activeApi.research(current.draft_id, {
        revision: current.revision,
        use_web_search: true,
      })
    })
  }, [activeApi, applyActionResult, isEdit])

  const createSubject = useCallback(async (): Promise<boolean> => {
    const active = draftRef.current
    if (!active || busyRef.current) return false
    clearError()
    const reviewedDocument = canonical(localDocRef.current ?? active.draft)
    setBusy(true)
    try {
      await flushEdits()
      const current = draftRef.current
      if (!current) return false
      if (canonical(current.draft) !== reviewedDocument) {
        setStatusNote('The draft changed while saving. Review the latest draft before creating the Subject.')
        return false
      }
      const result = await api.subjectDrafts.createSubject(current.draft_id, {
        revision: current.revision,
      })
      const subject = result.subject ?? (result as unknown as Record<string, unknown>)
      writeStorage(SUBJECT_DRAFT_STORAGE_KEY, null)
      if (restoreCreatesFresh && result.draft?.status === 'created') {
        syncFromServer(result.draft, { persist: false })
        onCreated?.(subject, result.draft.draft_id)
      } else {
        onCreated?.(subject)
        resetDraft()
      }
      return true
    } catch (err) {
      captureError(err)
      if (err instanceof ApiError && [
        'DRAFT_REVISION_CONFLICT', 'PENDING_PROPOSAL_DECISION_REQUIRED', 'CONTINUATION_PENDING',
      ].includes(err.code ?? '')) {
        try {
          const latest = await api.subjectDrafts.get(active.draft_id)
          syncFromServer(latest, { preserveLocal: true, persist: latest.status === 'draft' })
        } catch {
          // Keep the publication error visible if the latest draft cannot be loaded.
        }
      }
      if (
        err instanceof ApiError &&
        err.code === 'GROUNDING_REQUIRED' &&
        err.unmetRequirements &&
        draftRef.current
      ) {
        syncFromServer(
          {
            ...draftRef.current,
            unmet_requirements: err.unmetRequirements,
          },
          { preserveLocal: true, persist: false },
        )
      }
      return false
    } finally {
      setBusy(false)
    }
  }, [captureError, clearError, flushEdits, onCreated, resetDraft, restoreCreatesFresh, setBusy, syncFromServer])

  const applyChangesResult = useCallback(
    async (expectedRevision?: number, reviewFingerprint?: string): Promise<SubjectEditApplyActionResult> => {
      const active = draftRef.current
      if (!active || !isEdit) {
        return { ok: false, error: 'No editable Subject edit is loaded.' }
      }
      clearError()
      setStatusNote(null)
      if (expectedRevision === undefined) {
        try {
          await flushEdits()
          await flushProposalEdits()
        } catch (err) {
          if (err instanceof ApiError) {
            captureError(err)
            return {
              ok: false,
              code: err.code ?? null,
              error: err.detail,
              field: err.field ?? null,
              validationErrors: err.fieldErrors ?? [],
            }
          }
          const message = getErrorMessage(err)
          captureError(err)
          return { ok: false, error: message }
        }
      }
      const current = draftRef.current ?? active
      setBusy(true)
      try {
        const result = await api.subjectEdits.apply(current.draft_id, {
          revision: expectedRevision ?? current.revision,
          review_fingerprint: reviewFingerprint ?? current.review_fingerprint ?? undefined,
        })
        if (readStorage(storageKey) === current.draft_id) {
          writeStorage(storageKey, null)
        }
        const appliedState = (result.edit ?? result.draft) as SubjectDraftState | undefined
        if (appliedState) {
          syncFromServer(appliedState, { persist: false, preserveLocal: false })
        } else {
          resetDraft()
        }
        onApplied?.(result)
        return { ok: true }
      } catch (err) {
        captureError(err)
        if (err instanceof ApiError) {
          return {
            ok: false,
            code: err.code ?? null,
            error: err.detail,
            field: err.field ?? null,
            validationErrors: err.fieldErrors ?? [],
          }
        }
        return { ok: false, error: getErrorMessage(err) }
      } finally {
        setBusy(false)
      }
    },
    [
      captureError,
      clearError,
      flushEdits,
      flushProposalEdits,
      isEdit,
      onApplied,
      resetDraft,
      setBusy,
      storageKey,
      syncFromServer,
    ],
  )

  const applyChanges = useCallback(async (): Promise<boolean> => {
    const result = await applyChangesResult()
    return result.ok
  }, [applyChangesResult])

  const discardEdit = useCallback(async (): Promise<boolean> => {
    const active = draftRef.current
    if (!active || !isEdit) return false
    if (saveTimerRef.current) {
      clearTimeout(saveTimerRef.current)
      saveTimerRef.current = null
    }
    if (proposalEditTimerRef.current) {
      clearTimeout(proposalEditTimerRef.current)
      proposalEditTimerRef.current = null
    }
    clearError()
    setStatusNote(null)
    setBusy(true)
    try {
      const updated = await api.subjectEdits.discard(active.draft_id)
      if (readStorage(storageKey) === updated.draft_id) {
        writeStorage(storageKey, null)
      }
      proposalEditsRef.current = {}
      syncFromServer(updated, { persist: false, preserveLocal: false })
      setStatusNote('Edit discarded. The live Subject was untouched.')
      return true
    } catch (err) {
      captureError(err)
      if (err instanceof ApiError && err.status === 409) {
        try {
          const latest = await activeApi.get(active.draft_id)
          syncFromServer(latest, { persist: false })
        } catch {
          // keep discard error visible
        }
      }
      return false
    } finally {
      setBusy(false)
    }
  }, [activeApi, captureError, clearError, isEdit, setBusy, storageKey, syncFromServer])

  const cancelAndRestart = useCallback(async (): Promise<CancelRestartResult> => {
    const active = draftRef.current
    if (!active || (isEdit ? active.status !== 'editing' : active.status !== 'draft')) {
      return { ok: false, discarded: false, error: 'There is no active attempt to cancel.' }
    }
    if (isEdit && !subjectId) {
      return { ok: false, discarded: false, error: 'The Subject is unavailable.' }
    }
    clearError()
    setStatusNote(null)
    const previousBusy = busyRef.current
    setBusy(true)
    const oldId = active.draft_id
    try {
      if (isEdit) {
        await api.subjectEdits.discard(oldId)
      } else {
        await api.subjectDrafts.discard(oldId)
      }
    } catch (err) {
      const message = captureError(err)
      if (mountedRef.current) setBusy(previousBusy)
      return {
        ok: false,
        discarded: false,
        error: message,
        code: err instanceof ApiError ? err.code ?? null : null,
      }
    }
    if (!mountedRef.current) {
      return { ok: false, discarded: true }
    }

    // The old attempt is terminally discarded. Stop old async work and clear
    // all local state before requesting the fresh blank session.
    abortRef.current?.abort()
    abortRef.current = null
    if (saveTimerRef.current) {
      clearTimeout(saveTimerRef.current)
      saveTimerRef.current = null
    }
    if (proposalEditTimerRef.current) {
      clearTimeout(proposalEditTimerRef.current)
      proposalEditTimerRef.current = null
    }
    proposalEditsRef.current = {}
    resetDraft()
    setBusy(true)
    setLoading(true)
    const freshGeneration = generationRef.current
    try {
      const fresh = isEdit
        ? await api.subjectEdits.create(subjectId!)
        : await api.subjectDrafts.create({})
      if (!mountedRef.current) {
        return { ok: false, discarded: true }
      }
      if (generationRef.current !== freshGeneration) {
        return { ok: false, discarded: true, error: 'Cancellation was superseded.' }
      }
      pendingFreshRestartRef.current = false
      restoreAttemptedRef.current = true
      syncFromServer(fresh)
      setBusy(false)
      setLoading(false)
      updateRoute(draftRouteId(fresh, isEdit))
      return { ok: true, discarded: true }
    } catch (err) {
      if (!mountedRef.current) {
        return { ok: false, discarded: true }
      }
      if (generationRef.current !== freshGeneration) {
        return { ok: false, discarded: true }
      }
      const message = captureError(err)
      pendingFreshRestartRef.current = true
      restoreAttemptedRef.current = false
      setBusy(false)
      setLoading(false)
      return {
        ok: false,
        discarded: true,
        error: message,
        code: err instanceof ApiError ? err.code ?? null : null,
      }
    }
  }, [
    captureError,
    clearError,
    isEdit,
    resetDraft,
    setBusy,
    subjectId,
    syncFromServer,
    updateRoute,
  ])

  const flushAll = useCallback(async (): Promise<SubjectDraftState | null> => {
    await flushEdits()
    await flushProposalEdits()
    return draftRef.current
  }, [flushEdits, flushProposalEdits])

  const clearStatusNote = useCallback(() => setStatusNote(null), [])

  return {
    draft,
    localDoc,
    loading,
    busy,
    error,
    errorCode,
    errorField,
    errorAt,
    validationErrors,
    statusNote,
    stages,
    currentStage,
    startedAt,
    streamingText,
    thinking,
    toolCalls,
    liveDebugEvents,
    pendingUserMessage,
    clearError,
    clearStatusNote,
    restore,
    createBlankDraft,
    startNew,
    sendMessage,
    updateLocalDraft,
    saveDraftDocument,
    flushEdits,
    flushAll,
    replaceStateFromServer,
    editProposalValue,
    saveProposalValue,
    acceptProposal,
    declineProposal,
    resumeContinuation,
    regenerateProposal,
    retryResearch,
    createSubject,
    applyChanges,
    applyChangesResult,
    discardEdit,
    cancelAndRestart,
    resetDraft,
  }
}
