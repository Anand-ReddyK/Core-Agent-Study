import type {
  ApplicationPolicy,
  ApplicationPolicyUpdate,
  AssessmentEvidenceRecord,
  BuilderDebugRunDetail,
  BuilderDebugRunsResponse,
  BuilderDebugUsageReport,
  CoachBoardResponse,
  CoachBoardUpdateRequest,
  CoachHistoryResponse,
  DiagnosticsSettings,
  DiagnosticsSettingsUpdate,
  KnowledgePackDetailResponse,
  KnowledgePackDraft,
  KnowledgePackListResponse,
  ManualModelCreate,
  OpeningPromptResponse,
  ProviderCreate,
  ProviderModelOut,
  ProviderModelsPreviewRequest,
  ProviderModelsResponse,
  ProviderOut,
  ProviderTestResult,
  ProviderUpdate,
  ReadinessResult,
  SearchSettingsOut,
  SearchSettingsUpdate,
  SearchTestRequest,
  SearchTestResult,
  SideQuestionTitleSettings,
  SideQuestionTitleSettingsUpdate,
  SessionStopResponse,
  SessionSummaryOut,
  SessionTurnsResponse,
  SessionUsageResponse,
  StudyTimelineResponse,
  StudyTimelineEvent,
  SubjectDraftCreateRequest,
  SubjectDraftCreateSubjectRequest,
  SubjectDraftCreateSubjectResponse,
  SubjectDraftProposalResolveRequest,
  SubjectDraftResearchRequest,
  SubjectDraftState,
  SubjectDraftUpdateRequest,
  SubjectEditApplyRequest,
  SubjectEditApplyResponse,
  SubjectEditCreateRequest,
  SubjectEditState,
  SubjectUnmetRequirement,
  SubjectValidationError,
  SubjectMilestoneProgress,
  TeachingAnchorCreate,
  TeachingAnchorOut,
  TeachingAnchorUpdate,
} from './runtimeTypes'
import type {
  CurriculumTreeResponse,
  FlashcardCreate,
  FlashcardResponse,
  FlashcardReviewResponse,
  FlashcardUpdate,
  GlossaryResponse,
  GlossaryTermCreate,
  GlossaryTermResponse,
  GlossaryTermUpdate,
  HealthResponse,
  LessonPageListItem,
  LessonPageResponse,
  LearningRecordDetailResponse,
  LearningRecordResponse,
  NoteResponse,
  NoteUpsert,
  ResourceCreate,
  ResourceGapCreate,
  ResourceGapResponse,
  ResourceGapUpdate,
  ResourceResponse,
  ResourceUpdate,
  SessionCreate,
  SessionResponse,
  SessionStatus,
  SessionUpdate,
  SourceCreate,
  SourceResponse,
  SourceUpdate,
  SubjectCreate,
  SubjectGoal,
  SubjectImportRequest,
  SubjectMissionResponse,
  SubjectMissionUpdate,
  SubjectResponse,
  SubjectUpdate,
  SubtopicCreate,
  SubtopicNode,
  SubtopicUpdate,
  TopicCreate,
  TopicNode,
  TopicUpdate,
  VisualArtifactCreate,
  VisualArtifactResponse,
  VisualArtifactUpdate,
} from './types'

export class ApiError extends Error {
  readonly status: number
  readonly detail: string
  readonly code?: string
  readonly providerId?: string | null
  readonly field?: string | null
  readonly readiness?: ReadinessResult
  readonly validationErrors?: string[]
  readonly fieldErrors?: SubjectValidationError[]
  readonly unmetRequirements?: SubjectUnmetRequirement[]
  readonly confirmationRequired?: boolean
  readonly existingMission?: SubjectGoal
  readonly proposedMission?: SubjectGoal
  readonly previewMarkdown?: string

  constructor(
    status: number,
    detail: string,
    meta: {
      code?: string
      providerId?: string | null
      field?: string | null
      readiness?: ReadinessResult
      validationErrors?: string[]
      fieldErrors?: SubjectValidationError[]
      unmetRequirements?: SubjectUnmetRequirement[]
      confirmationRequired?: boolean
      existingMission?: SubjectGoal
      proposedMission?: SubjectGoal
      previewMarkdown?: string
    } = {},
  ) {
    super(detail)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
    this.code = meta.code
    this.providerId = meta.providerId
    this.field = meta.field
    this.readiness = meta.readiness
    this.validationErrors = meta.validationErrors
    this.fieldErrors = meta.fieldErrors
    this.unmetRequirements = meta.unmetRequirements
    this.confirmationRequired = meta.confirmationRequired
    this.existingMission = meta.existingMission
    this.proposedMission = meta.proposedMission
    this.previewMarkdown = meta.previewMarkdown
  }
}

function normalizeValidationErrors(raw: unknown): {
  validationErrors?: string[]
  fieldErrors?: SubjectValidationError[]
} {
  if (!Array.isArray(raw)) return {}
  const strings: string[] = []
  const structured: SubjectValidationError[] = []
  for (const item of raw) {
    if (typeof item === 'string') {
      strings.push(item)
      continue
    }
    if (item && typeof item === 'object') {
      const record = item as Record<string, unknown>
      const message = typeof record.message === 'string' ? record.message : ''
      if (!message) continue
      const field = typeof record.field === 'string' ? record.field : undefined
      const code = typeof record.code === 'string' ? record.code : 'VALIDATION_ERROR'
      structured.push({
        ...record,
        code,
        ...(field ? { field } : {}),
        message,
      })
    }
  }
  return {
    validationErrors: strings.length > 0 ? strings : undefined,
    fieldErrors: structured.length > 0 ? structured : undefined,
  }
}

function extractErrorMeta(body: unknown): {
  code?: string
  providerId?: string | null
  field?: string | null
  readiness?: ReadinessResult
  validationErrors?: string[]
  fieldErrors?: SubjectValidationError[]
  unmetRequirements?: SubjectUnmetRequirement[]
  confirmationRequired?: boolean
  existingMission?: SubjectGoal
  proposedMission?: SubjectGoal
  previewMarkdown?: string
} {
  if (!body || typeof body !== 'object') return {}
  const top = body as Record<string, unknown>
  const err = top.error && typeof top.error === 'object' ? (top.error as Record<string, unknown>) : null
  const readiness =
    top.readiness && typeof top.readiness === 'object'
      ? (top.readiness as ReadinessResult)
      : undefined
  const { validationErrors: rawValidationErrors, fieldErrors } = normalizeValidationErrors(
    top.validation_errors,
  )
  const unmetRequirements = Array.isArray(top.unmet_requirements)
    ? (top.unmet_requirements as SubjectUnmetRequirement[])
    : undefined
  const errorField =
    err && (typeof err.field === 'string' || err.field === null)
      ? (err.field as string | null)
      : undefined
  const structuredField = fieldErrors?.[0]?.field ?? undefined
  return {
    code: err && typeof err.code === 'string' ? err.code : undefined,
    providerId:
      err && (typeof err.provider_id === 'string' || err.provider_id === null)
        ? (err.provider_id as string | null)
        : undefined,
    field: errorField ?? structuredField,
    readiness,
    validationErrors: rawValidationErrors,
    fieldErrors,
    unmetRequirements,
    confirmationRequired:
      typeof top.confirmation_required === 'boolean'
        ? top.confirmation_required
        : undefined,
    existingMission:
      top.existing_mission && typeof top.existing_mission === 'object'
        ? (top.existing_mission as SubjectGoal)
        : undefined,
    proposedMission:
      top.proposed_mission && typeof top.proposed_mission === 'object'
        ? (top.proposed_mission as SubjectGoal)
        : undefined,
    previewMarkdown:
      typeof top.preview_markdown === 'string' ? top.preview_markdown : undefined,
  }
}

export async function parseApiError(response: Response): Promise<ApiError> {
  let body: unknown = null
  try {
    const text = await response.text()
    if (text) {
      body = JSON.parse(text) as unknown
    }
  } catch {
    body = null
  }
  return new ApiError(
    response.status,
    extractErrorDetail(body, response.status),
    extractErrorMeta(body),
  )
}

function extractErrorDetail(body: unknown, fallbackStatus: number): string {
  if (body && typeof body === 'object' && 'detail' in body) {
    const raw = (body as { detail: unknown }).detail
    if (typeof raw === 'string' && raw.trim()) {
      return raw
    }
    if (Array.isArray(raw)) {
      const msgs = raw
        .map((item) => {
          if (typeof item === 'string') return item
          if (item && typeof item === 'object' && 'msg' in item) {
            const loc =
              'loc' in item && Array.isArray((item as { loc?: unknown[] }).loc)
                ? (item as { loc: unknown[] }).loc.slice(1).join('.')
                : ''
            const msg = String((item as { msg: unknown }).msg)
            return loc ? `${loc}: ${msg}` : msg
          }
          return null
        })
        .filter((s): s is string => Boolean(s))
      if (msgs.length > 0) return msgs.join('; ')
    }
  }
  return `Request failed with HTTP ${fallbackStatus}`
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body !== undefined && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  const response = await fetch(path, {
    ...init,
    headers,
  })

  if (!response.ok) {
    throw await parseApiError(response)
  }

  if (response.status === 204) {
    return undefined as T
  }

  return (await response.json()) as T
}

function enc(segment: string | number): string {
  return encodeURIComponent(String(segment))
}

export function recordBuilderDecision(
  isEdit: boolean, draftId: string, proposalId: string,
  payload: import('./runtimeTypes').BuilderDecisionRequest,
): Promise<SubjectDraftState> {
  const collection = isEdit ? 'subject-edits' : 'subject-drafts'
  return request<SubjectDraftState>(
    `/api/${collection}/${enc(draftId)}/proposals/${enc(proposalId)}/decision`,
    { method: 'POST', body: JSON.stringify(payload) },
  )
}

export const api = {
  health(signal?: AbortSignal): Promise<HealthResponse> {
    return request<HealthResponse>('/api/health', { signal })
  },

  subjects: {
    list(signal?: AbortSignal): Promise<SubjectResponse[]> {
      return request<SubjectResponse[]>('/api/subjects', { signal })
    },
    get(subjectId: string, signal?: AbortSignal): Promise<SubjectResponse> {
      return request<SubjectResponse>(`/api/subjects/${enc(subjectId)}`, { signal })
    },
    create(payload: SubjectCreate): Promise<SubjectResponse> {
      return request<SubjectResponse>('/api/subjects', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
    importJson(payload: SubjectImportRequest): Promise<SubjectResponse> {
      return request<SubjectResponse>('/api/subjects/import', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
    update(subjectId: string, payload: SubjectUpdate): Promise<SubjectResponse> {
      return request<SubjectResponse>(`/api/subjects/${enc(subjectId)}`, {
        method: 'PATCH',
        body: JSON.stringify(payload),
      })
    },
    getMission(subjectId: string, signal?: AbortSignal): Promise<SubjectMissionResponse> {
      return request<SubjectMissionResponse>(
        `/api/subjects/${enc(subjectId)}/mission`,
        { signal },
      )
    },
    updateMission(
      subjectId: string,
      payload: SubjectMissionUpdate,
    ): Promise<SubjectMissionResponse> {
      return request<SubjectMissionResponse>(
        `/api/subjects/${enc(subjectId)}/mission`,
        {
          method: 'PATCH',
          body: JSON.stringify(payload),
        },
      )
    },
    delete(subjectId: string): Promise<void> {
      return request<void>(`/api/subjects/${enc(subjectId)}`, {
        method: 'DELETE',
      })
    },
  },

  curriculum: {
    getTree(subjectId: string, signal?: AbortSignal): Promise<CurriculumTreeResponse> {
      return request<CurriculumTreeResponse>(`/api/subjects/${enc(subjectId)}/curriculum`, {
        signal,
      })
    },
    createTopic(payload: TopicCreate): Promise<TopicNode> {
      return request<TopicNode>('/api/curriculum/topics', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
    updateTopic(topicId: string, payload: TopicUpdate): Promise<TopicNode> {
      return request<TopicNode>(`/api/curriculum/topics/${enc(topicId)}`, {
        method: 'PATCH',
        body: JSON.stringify(payload),
      })
    },
    deleteTopic(topicId: string): Promise<void> {
      return request<void>(`/api/curriculum/topics/${enc(topicId)}`, {
        method: 'DELETE',
      })
    },
    createSubtopic(payload: SubtopicCreate): Promise<SubtopicNode> {
      return request<SubtopicNode>('/api/curriculum/subtopics', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
    updateSubtopic(subtopicId: string, payload: SubtopicUpdate): Promise<SubtopicNode> {
      return request<SubtopicNode>(`/api/curriculum/subtopics/${enc(subtopicId)}`, {
        method: 'PATCH',
        body: JSON.stringify(payload),
      })
    },
    deleteSubtopic(subtopicId: string): Promise<void> {
      return request<void>(`/api/curriculum/subtopics/${enc(subtopicId)}`, {
        method: 'DELETE',
      })
    },
    setPrerequisites(subtopicId: string, prerequisiteIds: string[]): Promise<SubtopicNode> {
      return request<SubtopicNode>(`/api/curriculum/subtopics/${enc(subtopicId)}/prerequisites`, {
        method: 'PUT',
        body: JSON.stringify({ prerequisite_ids: prerequisiteIds }),
      })
    },
  },

  notes: {
    list(subjectId: string, signal?: AbortSignal): Promise<NoteResponse[]> {
      return request<NoteResponse[]>(`/api/subjects/${enc(subjectId)}/notes`, { signal })
    },
    get(subjectId: string, subtopicId: string, signal?: AbortSignal): Promise<NoteResponse> {
      return request<NoteResponse>(
        `/api/subjects/${enc(subjectId)}/notes/${enc(subtopicId)}`,
        { signal },
      )
    },
    upsert(subjectId: string, subtopicId: string, payload: NoteUpsert): Promise<NoteResponse> {
      return request<NoteResponse>(`/api/subjects/${enc(subjectId)}/notes/${enc(subtopicId)}`, {
        method: 'PUT',
        body: JSON.stringify(payload),
      })
    },
    delete(subjectId: string, subtopicId: string): Promise<void> {
      return request<void>(`/api/subjects/${enc(subjectId)}/notes/${enc(subtopicId)}`, {
        method: 'DELETE',
      })
    },
  },

  learningRecords: {
    list(
      subjectId: string,
      filters: { subtopic_id?: string; outcome_id?: string } = {},
      signal?: AbortSignal,
    ): Promise<LearningRecordResponse[]> {
      const search = new URLSearchParams()
      if (filters.subtopic_id) search.set('subtopic_id', filters.subtopic_id)
      if (filters.outcome_id) search.set('outcome_id', filters.outcome_id)
      const qs = search.toString()
      return request<LearningRecordResponse[]>(
        `/api/subjects/${enc(subjectId)}/learning-records${qs ? `?${qs}` : ''}`,
        { signal },
      )
    },
    get(
      subjectId: string,
      recordId: string,
      signal?: AbortSignal,
    ): Promise<LearningRecordDetailResponse> {
      return request<LearningRecordDetailResponse>(
        `/api/subjects/${enc(subjectId)}/learning-records/${enc(recordId)}`,
        { signal },
      )
    },
  },

  flashcards: {
    list(
      params: {
        subject_id?: string
        subtopic_id?: string
        due_only?: boolean
        include_archived?: boolean
      } = {},
      signal?: AbortSignal,
    ): Promise<FlashcardResponse[]> {
      const search = new URLSearchParams()
      if (params.subject_id) search.set('subject_id', params.subject_id)
      if (params.subtopic_id) search.set('subtopic_id', params.subtopic_id)
      if (params.due_only) search.set('due_only', 'true')
      if (params.include_archived) search.set('include_archived', 'true')
      const qs = search.toString()
      return request<FlashcardResponse[]>(`/api/flashcards${qs ? `?${qs}` : ''}`, { signal })
    },
    create(payload: FlashcardCreate): Promise<FlashcardResponse> {
      return request<FlashcardResponse>('/api/flashcards', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
    update(cardId: string, payload: FlashcardUpdate): Promise<FlashcardResponse> {
      return request<FlashcardResponse>(`/api/flashcards/${enc(cardId)}`, {
        method: 'PATCH',
        body: JSON.stringify(payload),
      })
    },
    delete(cardId: string): Promise<void> {
      return request<void>(`/api/flashcards/${enc(cardId)}`, {
        method: 'DELETE',
      })
    },
    review(cardId: string, score: number): Promise<FlashcardReviewResponse> {
      return request<FlashcardReviewResponse>(`/api/flashcards/${enc(cardId)}/review`, {
        method: 'POST',
        body: JSON.stringify({ score }),
      })
    },
  },

  glossary: {
    get(subjectId: string, signal?: AbortSignal): Promise<GlossaryResponse> {
      return request<GlossaryResponse>(`/api/subjects/${enc(subjectId)}/glossary`, { signal })
    },
    createTerm(subjectId: string, payload: GlossaryTermCreate): Promise<GlossaryTermResponse> {
      return request<GlossaryTermResponse>(`/api/subjects/${enc(subjectId)}/glossary/terms`, {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
    updateTerm(
      subjectId: string,
      termId: number,
      payload: GlossaryTermUpdate,
    ): Promise<GlossaryTermResponse> {
      return request<GlossaryTermResponse>(
        `/api/subjects/${enc(subjectId)}/glossary/terms/${enc(termId)}`,
        {
          method: 'PATCH',
          body: JSON.stringify(payload),
        },
      )
    },
    deleteTerm(subjectId: string, termId: number): Promise<void> {
      return request<void>(`/api/subjects/${enc(subjectId)}/glossary/terms/${enc(termId)}`, {
        method: 'DELETE',
      })
    },
  },

  teachingAnchors: {
    list(
      subjectId: string,
      subtopicId?: string,
      signal?: AbortSignal,
    ): Promise<TeachingAnchorOut[]> {
      const qs = subtopicId ? `?subtopic_id=${enc(subtopicId)}` : ''
      return request<TeachingAnchorOut[]>(
        `/api/subjects/${enc(subjectId)}/teaching-anchors${qs}`,
        { signal },
      )
    },
    create(subjectId: string, payload: TeachingAnchorCreate): Promise<TeachingAnchorOut> {
      return request<TeachingAnchorOut>(
        `/api/subjects/${enc(subjectId)}/teaching-anchors`,
        {
          method: 'POST',
          body: JSON.stringify(payload),
        },
      )
    },
    update(
      subjectId: string,
      anchorId: string,
      payload: TeachingAnchorUpdate,
    ): Promise<TeachingAnchorOut> {
      return request<TeachingAnchorOut>(
        `/api/subjects/${enc(subjectId)}/teaching-anchors/${enc(anchorId)}`,
        {
          method: 'PATCH',
          body: JSON.stringify(payload),
        },
      )
    },
    delete(subjectId: string, anchorId: string): Promise<void> {
      return request<void>(
        `/api/subjects/${enc(subjectId)}/teaching-anchors/${enc(anchorId)}`,
        {
          method: 'DELETE',
        },
      )
    },
  },

  visualArtifacts: {
    list(
      subjectId: string,
      params: { subtopic_id?: string; q?: string } = {},
      signal?: AbortSignal,
    ): Promise<VisualArtifactResponse[]> {
      const search = new URLSearchParams()
      if (params.subtopic_id) search.set('subtopic_id', params.subtopic_id)
      if (params.q && params.q.trim()) search.set('q', params.q.trim())
      const qs = search.toString()
      return request<VisualArtifactResponse[]>(
        `/api/subjects/${enc(subjectId)}/visual-artifacts${qs ? `?${qs}` : ''}`,
        { signal },
      )
    },
    get(artifactId: string, signal?: AbortSignal): Promise<VisualArtifactResponse> {
      return request<VisualArtifactResponse>(
        `/api/visual-artifacts/${enc(artifactId)}`,
        { signal },
      )
    },
    create(
      subjectId: string,
      payload: VisualArtifactCreate,
    ): Promise<VisualArtifactResponse> {
      return request<VisualArtifactResponse>(
        `/api/subjects/${enc(subjectId)}/visual-artifacts`,
        {
          method: 'POST',
          body: JSON.stringify(payload),
        },
      )
    },
    update(
      subjectId: string,
      artifactId: string,
      payload: VisualArtifactUpdate,
    ): Promise<VisualArtifactResponse> {
      return request<VisualArtifactResponse>(
        `/api/subjects/${enc(subjectId)}/visual-artifacts/${enc(artifactId)}`,
        {
          method: 'PATCH',
          body: JSON.stringify(payload),
        },
      )
    },
    delete(subjectId: string, artifactId: string): Promise<void> {
      return request<void>(
        `/api/subjects/${enc(subjectId)}/visual-artifacts/${enc(artifactId)}`,
        {
          method: 'DELETE',
        },
      )
    },
  },

  lessons: {
    list(subjectId: string, signal?: AbortSignal): Promise<LessonPageListItem[]> {
      return request<LessonPageListItem[]>(
        `/api/subjects/${enc(subjectId)}/lessons`,
        { signal },
      )
    },
    get(subtopicId: string, signal?: AbortSignal): Promise<LessonPageResponse> {
      return request<LessonPageResponse>(
        `/api/lessons/${enc(subtopicId)}`,
        { signal },
      )
    },
    refresh(subtopicId: string): Promise<LessonPageResponse> {
      return request<LessonPageResponse>(
        `/api/lessons/${enc(subtopicId)}/refresh`,
        { method: 'POST' },
      )
    },
    async exportHtml(subtopicId: string): Promise<string> {
      const response = await fetch(
        `/api/lessons/${enc(subtopicId)}/export`,
      )
      if (!response.ok) {
        throw await parseApiError(response)
      }
      return response.text()
    },
  },

  sources: {
    list(subjectId: string, signal?: AbortSignal): Promise<SourceResponse[]> {
      return request<SourceResponse[]>(`/api/subjects/${enc(subjectId)}/sources`, { signal })
    },
    createOrAttach(subjectId: string, payload: SourceCreate): Promise<SourceResponse> {
      return request<SourceResponse>(`/api/subjects/${enc(subjectId)}/sources`, {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
    update(
      subjectId: string,
      sourceId: string,
      payload: SourceUpdate,
      updateShared = false,
    ): Promise<SourceResponse> {
      const qs = updateShared ? '?update_shared=true' : ''
      return request<SourceResponse>(
        `/api/subjects/${enc(subjectId)}/sources/${enc(sourceId)}${qs}`,
        {
          method: 'PATCH',
          body: JSON.stringify(payload),
        },
      )
    },
    unlinkOrDelete(subjectId: string, sourceId: string): Promise<void> {
      return request<void>(`/api/subjects/${enc(subjectId)}/sources/${enc(sourceId)}`, {
        method: 'DELETE',
      })
    },
  },

  resources: {
    list(
      subjectId: string,
      includeArchived = false,
      signal?: AbortSignal,
    ): Promise<ResourceResponse[]> {
      const qs = includeArchived ? '?include_archived=true' : ''
      return request<ResourceResponse[]>(
        `/api/subjects/${enc(subjectId)}/resources${qs}`,
        { signal },
      )
    },
    get(subjectId: string, resourceId: string, signal?: AbortSignal): Promise<ResourceResponse> {
      return request<ResourceResponse>(
        `/api/subjects/${enc(subjectId)}/resources/${enc(resourceId)}`,
        { signal },
      )
    },
    create(subjectId: string, payload: ResourceCreate): Promise<ResourceResponse> {
      return request<ResourceResponse>(`/api/subjects/${enc(subjectId)}/resources`, {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
    update(
      subjectId: string,
      resourceId: string,
      payload: ResourceUpdate,
    ): Promise<ResourceResponse> {
      return request<ResourceResponse>(
        `/api/subjects/${enc(subjectId)}/resources/${enc(resourceId)}`,
        {
          method: 'PATCH',
          body: JSON.stringify(payload),
        },
      )
    },
    delete(subjectId: string, resourceId: string): Promise<void> {
      return request<void>(
        `/api/subjects/${enc(subjectId)}/resources/${enc(resourceId)}`,
        {
          method: 'DELETE',
        },
      )
    },
    read(subjectId: string, resourceId: string): Promise<ResourceResponse> {
      return request<ResourceResponse>(
        `/api/subjects/${enc(subjectId)}/resources/${enc(resourceId)}/read`,
        { method: 'POST' },
      )
    },
  },

  resourceGaps: {
    list(subjectId: string, signal?: AbortSignal): Promise<ResourceGapResponse[]> {
      return request<ResourceGapResponse[]>(
        `/api/subjects/${enc(subjectId)}/resource-gaps`,
        { signal },
      )
    },
    create(subjectId: string, payload: ResourceGapCreate): Promise<ResourceGapResponse> {
      return request<ResourceGapResponse>(
        `/api/subjects/${enc(subjectId)}/resource-gaps`,
        {
          method: 'POST',
          body: JSON.stringify(payload),
        },
      )
    },
    update(
      subjectId: string,
      gapId: string,
      payload: ResourceGapUpdate,
    ): Promise<ResourceGapResponse> {
      return request<ResourceGapResponse>(
        `/api/subjects/${enc(subjectId)}/resource-gaps/${enc(gapId)}`,
        {
          method: 'PATCH',
          body: JSON.stringify(payload),
        },
      )
    },
    delete(subjectId: string, gapId: string): Promise<void> {
      return request<void>(
        `/api/subjects/${enc(subjectId)}/resource-gaps/${enc(gapId)}`,
        {
          method: 'DELETE',
        },
      )
    },
  },

  sessions: {
    list(
      params: { subject_id?: string; status?: SessionStatus } = {},
      signal?: AbortSignal,
    ): Promise<SessionResponse[]> {
      const search = new URLSearchParams()
      if (params.subject_id) search.set('subject_id', params.subject_id)
      if (params.status) search.set('status', params.status)
      const qs = search.toString()
      return request<SessionResponse[]>(`/api/sessions${qs ? `?${qs}` : ''}`, { signal })
    },
    get(sessionId: string, signal?: AbortSignal): Promise<SessionResponse> {
      return request<SessionResponse>(`/api/sessions/${enc(sessionId)}`, { signal })
    },
    create(payload: SessionCreate): Promise<SessionResponse> {
      return request<SessionResponse>('/api/sessions', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
    update(sessionId: string, payload: SessionUpdate): Promise<SessionResponse> {
      return request<SessionResponse>(`/api/sessions/${enc(sessionId)}`, {
        method: 'PATCH',
        body: JSON.stringify(payload),
      })
    },
    pause(sessionId: string): Promise<SessionResponse> {
      return request<SessionResponse>(`/api/sessions/${enc(sessionId)}/pause`, {
        method: 'POST',
      })
    },
    resume(sessionId: string): Promise<SessionResponse> {
      return request<SessionResponse>(`/api/sessions/${enc(sessionId)}/resume`, {
        method: 'POST',
      })
    },
    close(
      sessionId: string,
    ): Promise<
      SessionResponse & {
        session_summary?: SessionSummaryOut | null
        lesson_pages?: LessonPageResponse[]
      }
    > {
      return request<
        SessionResponse & {
          session_summary?: SessionSummaryOut | null
          lesson_pages?: LessonPageResponse[]
        }
      >(
        `/api/sessions/${enc(sessionId)}/close`,
        {
          method: 'POST',
        },
      )
    },
    stop(sessionId: string): Promise<SessionStopResponse> {
      return request<SessionStopResponse>(`/api/sessions/${enc(sessionId)}/stop`, {
        method: 'POST',
      })
    },
    turns(sessionId: string, signal?: AbortSignal): Promise<SessionTurnsResponse> {
      return request<SessionTurnsResponse>(`/api/sessions/${enc(sessionId)}/turns`, {
        signal,
      })
    },
    timeline(sessionId: string, signal?: AbortSignal): Promise<StudyTimelineResponse> {
      return request<StudyTimelineResponse>(
        `/api/sessions/${enc(sessionId)}/timeline`,
        { signal },
      )
    },
    assessment(sessionId: string, eventId: string, signal?: AbortSignal): Promise<StudyTimelineEvent> {
      return request<StudyTimelineEvent>(`/api/sessions/${enc(sessionId)}/timeline/${enc(eventId)}`, { signal })
    },
    challengeAssessment(
      sessionId: string, eventId: string, expectedRevision: number, reason: string,
    ): Promise<StudyTimelineEvent> {
      return request<StudyTimelineEvent>(`/api/sessions/${enc(sessionId)}/timeline/${enc(eventId)}/challenge`, {
        method: 'POST', body: JSON.stringify({ expected_revision: expectedRevision, reason }),
      })
    },
    summary(sessionId: string, signal?: AbortSignal): Promise<SessionSummaryOut> {
      return request<SessionSummaryOut>(
        `/api/sessions/${enc(sessionId)}/summary`,
        { signal },
      )
    },
    usage(sessionId: string, signal?: AbortSignal): Promise<SessionUsageResponse> {
      return request<SessionUsageResponse>(`/api/sessions/${enc(sessionId)}/usage`, {
        signal,
      })
    },
    openingPrompt(
      sessionId: string,
      signal?: AbortSignal,
    ): Promise<OpeningPromptResponse> {
      return request<OpeningPromptResponse>(
        `/api/sessions/${enc(sessionId)}/opening-prompt`,
        { signal },
      )
    },
    updateToolCall(
      sessionId: string,
      turnId: string,
      callId: string,
      payload: { undone: boolean; undone_message?: string | null },
    ): Promise<Record<string, unknown>> {
      return request<Record<string, unknown>>(
        `/api/sessions/${enc(sessionId)}/turns/${enc(turnId)}/tool-calls/${enc(callId)}`,
        {
          method: 'PATCH',
          body: JSON.stringify(payload),
        },
      )
    },
  },

  policySettings: {
    get(signal?: AbortSignal): Promise<ApplicationPolicy> {
      return request<ApplicationPolicy>('/api/settings/policy', { signal })
    },
    update(payload: ApplicationPolicyUpdate): Promise<ApplicationPolicy> {
      return request<ApplicationPolicy>('/api/settings/policy', {
        method: 'PUT',
        body: JSON.stringify(payload),
      })
    },
  },

  diagnostics: {
    get(signal?: AbortSignal): Promise<DiagnosticsSettings> {
      return request<DiagnosticsSettings>('/api/settings/diagnostics', { signal })
    },
    update(payload: DiagnosticsSettingsUpdate): Promise<DiagnosticsSettings> {
      return request<DiagnosticsSettings>('/api/settings/diagnostics', {
        method: 'PUT',
        body: JSON.stringify(payload),
      })
    },
  },

  providers: {
    list(signal?: AbortSignal): Promise<ProviderOut[]> {
      return request<ProviderOut[]>('/api/providers', { signal })
    },
    get(providerId: string, signal?: AbortSignal): Promise<ProviderOut> {
      return request<ProviderOut>(`/api/providers/${enc(providerId)}`, { signal })
    },
    create(payload: ProviderCreate): Promise<ProviderOut> {
      return request<ProviderOut>('/api/providers', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
    update(providerId: string, payload: ProviderUpdate): Promise<ProviderOut> {
      return request<ProviderOut>(`/api/providers/${enc(providerId)}`, {
        method: 'PATCH',
        body: JSON.stringify(payload),
      })
    },
    delete(providerId: string): Promise<void> {
      return request<void>(`/api/providers/${enc(providerId)}`, {
        method: 'DELETE',
      })
    },
    test(providerId: string): Promise<ProviderTestResult> {
      return request<ProviderTestResult>(`/api/providers/${enc(providerId)}/test`, {
        method: 'POST',
      })
    },
    previewModels(
      payload: ProviderModelsPreviewRequest,
      signal?: AbortSignal,
    ): Promise<ProviderModelsResponse> {
      return request<ProviderModelsResponse>('/api/providers/preview-models', {
        method: 'POST',
        body: JSON.stringify(payload),
        signal,
      })
    },
    listModels(
      providerId: string,
      options: { refresh?: boolean; signal?: AbortSignal } = {},
    ): Promise<ProviderModelsResponse> {
      const qs = options.refresh ? '?refresh=true' : ''
      return request<ProviderModelsResponse>(
        `/api/providers/${enc(providerId)}/models${qs}`,
        { signal: options.signal },
      )
    },
    addModel(providerId: string, payload: ManualModelCreate): Promise<ProviderModelOut> {
      return request<ProviderModelOut>(`/api/providers/${enc(providerId)}/models`, {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
    deleteModel(providerId: string, modelId: string): Promise<void> {
      return request<void>(
        `/api/providers/${enc(providerId)}/models/${enc(modelId)}`,
        { method: 'DELETE' },
      )
    },
  },

  sideQuestionSettings: {
    get(signal?: AbortSignal): Promise<SideQuestionTitleSettings> {
      return request<SideQuestionTitleSettings>('/api/settings/side-question-title', { signal })
    },
    update(payload: SideQuestionTitleSettingsUpdate): Promise<SideQuestionTitleSettings> {
      return request<SideQuestionTitleSettings>('/api/settings/side-question-title', {
        method: 'PUT',
        body: JSON.stringify(payload),
      })
    },
  },

  searchSettings: {
    get(signal?: AbortSignal): Promise<SearchSettingsOut> {
      return request<SearchSettingsOut>('/api/settings/search', { signal })
    },
    update(payload: SearchSettingsUpdate): Promise<SearchSettingsOut> {
      return request<SearchSettingsOut>('/api/settings/search', {
        method: 'PUT',
        body: JSON.stringify(payload),
      })
    },
    clearKey(): Promise<SearchSettingsOut> {
      return request<SearchSettingsOut>('/api/settings/search', {
        method: 'DELETE',
      })
    },
    test(payload: SearchTestRequest = {}): Promise<SearchTestResult> {
      return request<SearchTestResult>('/api/settings/search/test', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
  },

  knowledgePacks: {
    list(subjectId: string, signal?: AbortSignal): Promise<KnowledgePackListResponse> {
      return request<KnowledgePackListResponse>(
        `/api/subjects/${enc(subjectId)}/knowledge-packs`,
        { signal },
      )
    },
    get(
      subjectId: string,
      subtopicId: string,
      signal?: AbortSignal,
    ): Promise<KnowledgePackDetailResponse> {
      return request<KnowledgePackDetailResponse>(
        `/api/subjects/${enc(subjectId)}/knowledge-packs/${enc(subtopicId)}`,
        { signal },
      )
    },
    update(
      subjectId: string,
      subtopicId: string,
      payload: KnowledgePackDraft,
    ): Promise<KnowledgePackDetailResponse> {
      return request<KnowledgePackDetailResponse>(
        `/api/subjects/${enc(subjectId)}/knowledge-packs/${enc(subtopicId)}`,
        {
          method: 'PUT',
          body: JSON.stringify(payload),
        },
      )
    },
    restore(
      subjectId: string, subtopicId: string, revision: number, expectedRevision: number,
    ): Promise<KnowledgePackDetailResponse> {
      return request<KnowledgePackDetailResponse>(
        `/api/subjects/${enc(subjectId)}/knowledge-packs/${enc(subtopicId)}/revisions/${revision}/restore`,
        { method: 'POST', body: JSON.stringify({ expected_revision: expectedRevision }) },
      )
    },
    readiness(
      subjectId: string,
      mode: string,
      targets: string[] = [],
      signal?: AbortSignal,
    ): Promise<ReadinessResult> {
      const search = new URLSearchParams({ mode })
      for (const target of targets) {
        search.append('target', target)
      }
      return request<ReadinessResult>(
        `/api/subjects/${enc(subjectId)}/readiness?${search.toString()}`,
        { signal },
      )
    },
  },

  subjectDrafts: {
    list(status?: string, signal?: AbortSignal): Promise<SubjectDraftState[]> {
      const qs = status ? `?status=${encodeURIComponent(status)}` : ''
      return request<SubjectDraftState[]>(`/api/subject-drafts${qs}`, { signal })
    },
    get(draftId: string, signal?: AbortSignal): Promise<SubjectDraftState> {
      return request<SubjectDraftState>(`/api/subject-drafts/${enc(draftId)}`, { signal })
    },
    debug(draftId: string, signal?: AbortSignal): Promise<BuilderDebugRunsResponse> {
      return request<BuilderDebugRunsResponse>(`/api/subject-drafts/${enc(draftId)}/debug`, {
        signal,
      })
    },
    debugRun(
      draftId: string,
      runId: string,
      signal?: AbortSignal,
    ): Promise<BuilderDebugRunDetail> {
      return request<BuilderDebugRunDetail>(
        `/api/subject-drafts/${enc(draftId)}/debug/runs/${enc(runId)}`,
        { signal },
      )
    },
    debugUsage(
      draftId: string,
      signal?: AbortSignal,
    ): Promise<BuilderDebugUsageReport> {
      return request<BuilderDebugUsageReport>(
        `/api/subject-drafts/${enc(draftId)}/debug/usage`,
        { signal },
      )
    },
    create(
      payload: SubjectDraftCreateRequest = {},
      signal?: AbortSignal,
    ): Promise<SubjectDraftState> {
      return request<SubjectDraftState>('/api/subject-drafts', {
        method: 'POST',
        body: JSON.stringify(payload),
        signal,
      })
    },
    update(
      draftId: string,
      payload: SubjectDraftUpdateRequest,
      signal?: AbortSignal,
    ): Promise<SubjectDraftState> {
      return request<SubjectDraftState>(`/api/subject-drafts/${enc(draftId)}`, {
        method: 'PATCH',
        body: JSON.stringify(payload),
        signal,
      })
    },
    acceptProposal(
      draftId: string,
      proposalId: string,
      payload: SubjectDraftProposalResolveRequest = {},
    ): Promise<SubjectDraftState> {
      return request<SubjectDraftState>(
        `/api/subject-drafts/${enc(draftId)}/proposals/${enc(proposalId)}/accept`,
        { method: 'POST', body: JSON.stringify(payload) },
      )
    },
    declineProposal(
      draftId: string,
      proposalId: string,
      payload: SubjectDraftProposalResolveRequest = {},
    ): Promise<SubjectDraftState> {
      return request<SubjectDraftState>(
        `/api/subject-drafts/${enc(draftId)}/proposals/${enc(proposalId)}/decline`,
        { method: 'POST', body: JSON.stringify(payload) },
      )
    },
    editProposal(
      draftId: string,
      proposalId: string,
      payload: SubjectDraftProposalResolveRequest,
    ): Promise<SubjectDraftState> {
      return request<SubjectDraftState>(
        `/api/subject-drafts/${enc(draftId)}/proposals/${enc(proposalId)}/edit`,
        { method: 'POST', body: JSON.stringify(payload) },
      )
    },
    research(
      draftId: string,
      payload: SubjectDraftResearchRequest = {},
    ): Promise<SubjectDraftState> {
      return request<SubjectDraftState>(`/api/subject-drafts/${enc(draftId)}/research`, {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
    discard(draftId: string): Promise<SubjectDraftState> {
      return request<SubjectDraftState>(`/api/subject-drafts/${enc(draftId)}/discard`, {
        method: 'POST',
      })
    },
    createSubject(
      draftId: string,
      payload: SubjectDraftCreateSubjectRequest = {},
    ): Promise<SubjectDraftCreateSubjectResponse> {
      return request<SubjectDraftCreateSubjectResponse>(
        `/api/subject-drafts/${enc(draftId)}/create`,
        { method: 'POST', body: JSON.stringify(payload) },
      )
    },
  },

  subjectEdits: {
    list(
      subjectId?: string,
      status?: string,
      signal?: AbortSignal,
    ): Promise<SubjectEditState[]> {
      const params = new URLSearchParams()
      if (subjectId) params.set('subject_id', subjectId)
      if (status) params.set('status', status)
      const qs = params.toString()
      return request<SubjectEditState[]>(`/api/subject-edits${qs ? `?${qs}` : ''}`, { signal })
    },
    get(editId: string, signal?: AbortSignal): Promise<SubjectEditState> {
      return request<SubjectEditState>(`/api/subject-edits/${enc(editId)}`, { signal })
    },
    debug(editId: string, signal?: AbortSignal): Promise<BuilderDebugRunsResponse> {
      return request<BuilderDebugRunsResponse>(`/api/subject-edits/${enc(editId)}/debug`, {
        signal,
      })
    },
    debugRun(
      editId: string,
      runId: string,
      signal?: AbortSignal,
    ): Promise<BuilderDebugRunDetail> {
      return request<BuilderDebugRunDetail>(
        `/api/subject-edits/${enc(editId)}/debug/runs/${enc(runId)}`,
        { signal },
      )
    },
    debugUsage(
      editId: string,
      signal?: AbortSignal,
    ): Promise<BuilderDebugUsageReport> {
      return request<BuilderDebugUsageReport>(
        `/api/subject-edits/${enc(editId)}/debug/usage`,
        { signal },
      )
    },
    create(
      subjectId: string,
      payload: SubjectEditCreateRequest = {},
      signal?: AbortSignal,
    ): Promise<SubjectEditState> {
      return request<SubjectEditState>('/api/subject-edits', {
        method: 'POST',
        body: JSON.stringify({ subject_id: subjectId, ...payload }),
        signal,
      })
    },
    update(
      editId: string,
      payload: SubjectDraftUpdateRequest,
      signal?: AbortSignal,
    ): Promise<SubjectEditState> {
      return request<SubjectEditState>(`/api/subject-edits/${enc(editId)}`, {
        method: 'PATCH',
        body: JSON.stringify(payload),
        signal,
      })
    },
    acceptProposal(
      editId: string,
      proposalId: string,
      payload: SubjectDraftProposalResolveRequest = {},
    ): Promise<SubjectEditState> {
      return request<SubjectEditState>(
        `/api/subject-edits/${enc(editId)}/proposals/${enc(proposalId)}/accept`,
        { method: 'POST', body: JSON.stringify(payload) },
      )
    },
    declineProposal(
      editId: string,
      proposalId: string,
      payload: SubjectDraftProposalResolveRequest = {},
    ): Promise<SubjectEditState> {
      return request<SubjectEditState>(
        `/api/subject-edits/${enc(editId)}/proposals/${enc(proposalId)}/decline`,
        { method: 'POST', body: JSON.stringify(payload) },
      )
    },
    editProposal(
      editId: string,
      proposalId: string,
      payload: SubjectDraftProposalResolveRequest,
    ): Promise<SubjectEditState> {
      return request<SubjectEditState>(
        `/api/subject-edits/${enc(editId)}/proposals/${enc(proposalId)}/edit`,
        { method: 'POST', body: JSON.stringify(payload) },
      )
    },
    research(
      editId: string,
      payload: SubjectDraftResearchRequest = {},
    ): Promise<SubjectEditState> {
      return request<SubjectEditState>(`/api/subject-edits/${enc(editId)}/research`, {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
    apply(
      editId: string,
      payload: SubjectEditApplyRequest = {},
    ): Promise<SubjectEditApplyResponse> {
      return request<SubjectEditApplyResponse>(`/api/subject-edits/${enc(editId)}/apply`, {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
    discard(editId: string): Promise<SubjectEditState> {
      return request<SubjectEditState>(`/api/subject-edits/${enc(editId)}/discard`, {
        method: 'POST',
      })
    },
  },

  getSubjectEvidence(
    subjectId: string,
    subtopicId?: string,
    signal?: AbortSignal,
  ): Promise<AssessmentEvidenceRecord[]> {
    const qs = subtopicId ? `?subtopic_id=${enc(subtopicId)}` : ''
    return request<AssessmentEvidenceRecord[]>(
      `/api/subjects/${enc(subjectId)}/evidence${qs}`,
      { signal },
    )
  },

  getSubjectMilestones(
    subjectId: string,
    signal?: AbortSignal,
  ): Promise<SubjectMilestoneProgress[]> {
    return request<SubjectMilestoneProgress[]>(
      `/api/subjects/${enc(subjectId)}/milestones`,
      { signal },
    )
  },

  coach: {
    getBoard(signal?: AbortSignal): Promise<CoachBoardResponse> {
      return request<CoachBoardResponse>('/api/coach/board', { signal })
    },
    updateBoard(payload: CoachBoardUpdateRequest): Promise<CoachBoardResponse> {
      return request<CoachBoardResponse>('/api/coach/board', {
        method: 'PUT',
        body: JSON.stringify(payload),
      })
    },
    refresh(constraintNote = ''): Promise<CoachBoardResponse> {
      return request<CoachBoardResponse>('/api/coach/refresh', {
        method: 'POST',
        body: JSON.stringify({ constraint_note: constraintNote }),
      })
    },
    getHistory(signal?: AbortSignal): Promise<CoachHistoryResponse> {
      return request<CoachHistoryResponse>('/api/coach/history', { signal })
    },
    reset(): Promise<CoachHistoryResponse> {
      return request<CoachHistoryResponse>('/api/coach/reset', {
        method: 'POST',
      })
    },
  },
}

export function getErrorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.detail
  if (err instanceof Error) return err.message
  return 'Unexpected error occurred'
}
