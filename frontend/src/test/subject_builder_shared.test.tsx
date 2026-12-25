import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { buildHash, parseHash } from '../lib/router'
import { SUBJECT_DRAFT_STORAGE_KEY } from '../features/subjects/useSubjectDraft'
import type { SubjectResponse } from '../api/types'
import type {
  BuilderDebugEvent,
  BuilderDebugPrompt,
  BuilderDebugRunDetail,
  BuilderDebugRunSummary,
  SubjectDraftDocument,
  SubjectDraftMessage,
  SubjectDraftProposal,
  SubjectDraftState,
  SubjectEditState,
  UsageAggregate,
} from '../api/runtimeTypes'
import { createChunkedSseResponse, sseEvent } from './mockRuntimeApi'

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const SUBJECT: SubjectResponse = {
  id: 'algo',
  title: 'Algorithms',
  description: 'Graph algorithms',
  order_index: 0,
  goal: {
    purpose: 'Pass interviews',
    urgency: 'high',
    target_depth: 'practical',
    target_date: null,
    coaching_profile: '',
  },
  cadence: {
    frequency: 'weekly',
    target_session_minutes: 30,
    days_between_nudges: 7,
    preferred_days: [],
  },
  milestones: [
    {
      id: 'base',
      label: 'Base',
      description: '',
      default_level: 1.5,
      tier_thresholds: {},
      subtopic_thresholds: {},
    },
  ],
  stats: {
    topic_count: 0,
    subtopic_count: 0,
    notes_count: 0,
    due_flashcard_count: 0,
    average_mastery: 0,
    has_active_session: false,
    latest_activity_at: null,
  },
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

function draftDoc(): SubjectDraftDocument {
  return {
    subject: {
      id: '',
      title: '',
      description: '',
      goal: {
        purpose: '',
        urgency: 'medium',
        target_depth: 'practical',
        target_date: null,
        coaching_profile: '',
      },
      cadence: {
        frequency: 'weekly',
        target_session_minutes: 30,
        days_between_nudges: 7,
        preferred_days: [],
      },
      milestones: [
        { id: 'base', label: 'Base', description: '', default_level: 1.5 },
      ],
    },
    topics: [],
    sources: [],
  }
}

function goalProposal(draftId: string): SubjectDraftProposal {
  return {
    id: 'prop-1',
    draft_id: draftId,
    base_revision: 1,
    section: 'goal',
    field_key: 'subject.goal',
    topic_id: null,
    value: {
      purpose: 'Backend interviews',
      urgency: 'high',
      target_depth: 'deep',
      target_date: null,
      coaching_profile: '',
    },
    summary: 'Set a concrete Subject Goal before planning milestones.',
    rationale: 'The learner mentioned backend interviews.',
    source_ids: [],
    status: 'pending',
    stale_reason: null,
    needs_review: false,
    review_reason: null,
    user_value: null,
    accepted_value: null,
    reviewed_source_ids: null,
    effective_source_ids: [],
    created_at: '2026-01-01T00:00:00Z',
    resolved_at: null,
  }
}

function message(
  draftId: string,
  id: string,
  role: 'user' | 'assistant',
  content: string,
  position: number,
  proposalId: string | null = null,
): SubjectDraftMessage {
  return {
    id,
    draft_id: draftId,
    role,
    content,
    metadata: proposalId ? { proposal_id: proposalId } : {},
    position,
    created_at: '2026-01-01T00:00:00Z',
  }
}

function makeDraftState(overrides: Partial<SubjectDraftState> = {}): SubjectDraftState {
  const doc = draftDoc()
  const proposal = goalProposal('draft-1')
  const messages = [
    message('draft-1', 'msg-u-0', 'user', 'Learn Python for backend work', 0),
    message('draft-1', 'msg-a-1', 'assistant', 'Great starting point.', 1, proposal.id),
  ]
  return {
    id: 'draft-1',
    draft_id: 'draft-1',
    thread_id: 'draft-1',
    status: 'draft',
    revision: 1,
    draft: doc,
    subject: doc.subject,
    topics: doc.topics,
    sources: doc.sources,
    proposals: [proposal],
    pending_proposals: [proposal],
    latest_proposal: proposal,
    messages,
    conversation: messages,
    grounding_ready: true,
    search_primary_ok: true,
    read_sources: [],
    search_sources: [],
    search_errors: [],
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    created_subject_id: null,
    handoff: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

function makeEditState(overrides: Partial<SubjectEditState> = {}): SubjectEditState {
  const doc = draftDoc()
  doc.subject.id = 'algo'
  doc.subject.title = 'Algorithms'
  const proposal = goalProposal('edit-1')
  const messages = [
    message('edit-1', 'edit-u-0', 'user', 'Change the subject goal.', 0),
    message('edit-1', 'edit-a-1', 'assistant', 'Here is my proposed change.', 1, proposal.id),
  ]
  return {
    id: 'edit-1',
    draft_id: 'edit-1',
    thread_id: 'edit-1',
    status: 'editing',
    mode: 'edit',
    edit_id: 'edit-1',
    subject_id: 'algo',
    revision: 1,
    draft: doc,
    subject: doc.subject,
    topics: doc.topics,
    sources: doc.sources,
    base_draft: draftDoc(),
    base_fingerprint: 'fp-1',
    diff: { changes: [], has_changes: false, counts: {} },
    has_changes: false,
    can_apply: false,
    proposals: [proposal],
    pending_proposals: [proposal],
    latest_proposal: proposal,
    messages,
    conversation: messages,
    grounding_ready: true,
    read_sources: [],
    search_sources: [],
    search_errors: [],
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    created_subject_id: 'algo',
    handoff: { subject_id: 'algo', accepted_recommendations: [], sources: [] },
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

function createBuilderServer(options: {
  draft?: SubjectDraftState | null
  edit?: SubjectEditState | null
  debugMode?: boolean
  debugRuns?: BuilderDebugRunSummary[]
  debugDetails?: Record<string, BuilderDebugRunDetail>
} = {}) {
  const server = {
    draft: options.draft ?? null,
    edit: options.edit ?? null,
    debugMode: options.debugMode ?? false,
    debugRuns: options.debugRuns ?? [],
    debugDetails: options.debugDetails ?? {},
    debugFailure: false,
    requests: [] as Array<{ method: string; path: string; body: any }>,
    streamRequested: 0,
    fetch: async (_input: RequestInfo | URL, _init?: RequestInit): Promise<Response> =>
      json({ detail: 'Not found' }, 404),
  }

  const draftStreamResponse = (prompt: string) => {
    const state = makeDraftState()
    const proposal = state.proposals[0]
    state.messages = [
      message('draft-1', 'msg-u-0', 'user', prompt, 0),
      message('draft-1', 'msg-a-1', 'assistant', 'Great starting point.', 1, proposal.id),
    ]
    state.conversation = state.messages
    server.draft = state
    server.streamRequested += 1
    return createChunkedSseResponse([
      sseEvent('stage', {
        stage: 'draft_section',
        label: 'Drafting Draft Section',
        status: 'done',
        timestamp: '2026-01-01T00:00:00Z',
      }),
      sseEvent('token', { text: 'Great starting point.', thread_id: state.draft_id }),
      sseEvent('interrupt', {
        interrupt_id: proposal.id,
        thread_id: state.draft_id,
        payload: {
          kind: 'subject_draft_proposal',
          ...state,
          proposal,
        },
      }),
      sseEvent('final', {
        ...state,
        assistant_message: 'Great starting point.',
        proposal,
      }),
      sseEvent('done', {
        thread_id: state.draft_id,
        draft_id: state.draft_id,
        interrupted: true,
        aborted: false,
        created_subject_id: null,
      }),
    ])
  }

  server.fetch = async (input, init) => {
    const rawUrl =
      typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
    const parsed = new URL(rawUrl, 'http://localhost')
    const method = (init?.method || 'GET').toUpperCase()
    let body: any = undefined
    if (typeof init?.body === 'string' && init.body) {
      try {
        body = JSON.parse(init.body)
      } catch {
        body = init.body
      }
    }
    server.requests.push({ method, path: parsed.pathname, body })

    if (parsed.pathname === '/api/health' && method === 'GET') {
      return json({ status: 'ok', db: { schema_version: 1 }, checkpointer: { ready: true } })
    }
    if (parsed.pathname === '/api/settings/diagnostics' && method === 'GET') {
      return json({
        debug_mode: server.debugMode,
        prompt_capture_enabled: false,
        updated_at: null,
      })
    }
    if (parsed.pathname === '/api/settings/diagnostics' && method === 'PUT') {
      if (typeof body?.debug_mode === 'boolean') server.debugMode = body.debug_mode
      return json({
        debug_mode: server.debugMode,
        prompt_capture_enabled: false,
        updated_at: '2026-01-01T00:00:00Z',
      })
    }
    if (parsed.pathname === '/api/subjects' && method === 'GET') {
      return json([SUBJECT])
    }
    if (parsed.pathname === '/api/subject-drafts' && method === 'GET') {
      return json(server.draft && server.draft.status === 'draft' ? [server.draft] : [])
    }
    if (parsed.pathname === '/api/subject-drafts/stream' && method === 'POST') {
      return draftStreamResponse(String(body?.message ?? ''))
    }
    if (parsed.pathname === '/api/subject-drafts/draft-1' && method === 'GET') {
      if (!server.draft) return json({ detail: 'Not found' }, 404)
      return json(server.draft)
    }
    if (parsed.pathname === '/api/subject-drafts/draft-1' && method === 'PATCH') {
      if (!server.draft) return json({ detail: 'Not found' }, 404)
      const next = JSON.parse(JSON.stringify(server.draft)) as SubjectDraftState
      next.draft = body.draft
      next.subject = body.draft.subject
      next.topics = body.draft.topics
      next.sources = body.draft.sources
      next.revision += 1
      server.draft = next
      return json(next)
    }
    if (parsed.pathname === '/api/subject-drafts/draft-1/messages' && method === 'POST') {
      if (!server.draft) return json({ detail: 'Not found' }, 404)
      const next = JSON.parse(JSON.stringify(server.draft)) as SubjectDraftState
      if (body?.message) {
        next.messages = [
          ...next.messages,
          message('draft-1', `msg-u-${next.messages.length}`, 'user', body.message, next.messages.length),
        ]
      }
      const proposal = next.proposals[0]
      next.messages = [
        ...next.messages,
        message('draft-1', `msg-a-${next.messages.length}`, 'assistant', 'Here is my proposed change.', next.messages.length, proposal.id),
      ]
      next.conversation = next.messages
      server.draft = next
      return createChunkedSseResponse([
        sseEvent('token', { text: 'Here is my proposed change.', thread_id: next.draft_id }),
        sseEvent('interrupt', {
          interrupt_id: proposal.id,
          thread_id: next.draft_id,
          payload: { kind: 'subject_draft_proposal', ...next, proposal },
        }),
        sseEvent('final', { ...next, assistant_message: 'Here is my proposed change.', proposal }),
        sseEvent('done', {
          thread_id: next.draft_id,
          draft_id: next.draft_id,
          interrupted: true,
          aborted: false,
          created_subject_id: null,
        }),
      ])
    }
    if (parsed.pathname === '/api/subject-edits' && method === 'GET') {
      if (parsed.searchParams.get('status') === 'editing' && server.edit) {
        return json([server.edit])
      }
      return json([])
    }
    if (parsed.pathname === '/api/subject-edits/edit-1' && method === 'GET') {
      if (!server.edit) return json({ detail: 'Not found' }, 404)
      return json(server.edit)
    }
    const debugListMatch = parsed.pathname.match(
      /^\/api\/subject-(drafts|edits)\/([^/]+)\/debug$/,
    )
    if (debugListMatch && method === 'GET') {
      const resource = debugListMatch[1]
      const requestedId = decodeURIComponent(debugListMatch[2])
      const ownedId = resource === 'drafts' ? server.draft?.draft_id : server.edit?.draft_id
      if (!ownedId || requestedId !== ownedId) {
        return json({ detail: 'Not found' }, 404)
      }
      if (server.debugFailure) {
        return json({ detail: 'Debug runs failed to load' }, 500)
      }
      return json({
        runs: server.debugRuns,
        latest_run_id: server.debugRuns.at(-1)?.run_id ?? null,
      })
    }
    const debugRunMatch = parsed.pathname.match(
      /^\/api\/subject-(drafts|edits)\/([^/]+)\/debug\/runs\/([^/]+)$/,
    )
    if (debugRunMatch && method === 'GET') {
      const resource = debugRunMatch[1]
      const requestedId = decodeURIComponent(debugRunMatch[2])
      const ownedId = resource === 'drafts' ? server.draft?.draft_id : server.edit?.draft_id
      if (!ownedId || requestedId !== ownedId) {
        return json({ detail: 'Not found' }, 404)
      }
      const runId = decodeURIComponent(debugRunMatch[3])
      const detail = server.debugDetails[runId]
      if (!detail) return json({ detail: 'Not found' }, 404)
      return json(detail)
    }
    return json({ detail: 'Not found' }, 404)
  }

  return server
}

const CREATE_SYSTEM_PROMPT =
  'You are the conversational Subject Builder for this test.\nSYSTEM_RULES_MARKER'

const CREATE_ATTEMPT_1_MESSAGES = [
  { role: 'system', content: CREATE_SYSTEM_PROMPT },
  {
    role: 'user',
    content: JSON.stringify({
      mode: 'create',
      draft_id: 'draft-1',
      revision: 1,
      draft: {
        subject: { title: 'DRAFT_TITLE_MARKER' },
        topics: [],
        sources: [],
      },
      current_values: {
        subject: { title: 'CURRENT_VALUE_MARKER' },
        topics: [],
        sources: [],
      },
      proposals: [],
      grounding: {
        ready: true,
        keyed_search_ok: true,
        read_sources: [
          {
            source_id: 'SRC-1',
            title: 'READ_SOURCE_MARKER',
            excerpt: 'Grounded excerpt.',
          },
        ],
        candidate_sources: [],
        search_errors: [],
      },
      conversation: [{ role: 'user', content: 'EARLIER_CONVERSATION_MARKER' }],
      learner_message: 'LEARNER_MESSAGE_MARKER',
    }),
  },
]

function debugAgg(overrides: Partial<UsageAggregate> = {}): UsageAggregate {
  return {
    call_count: 1,
    input_tokens: null,
    output_tokens: null,
    cached_input_tokens: null,
    total_tokens: null,
    input_complete: false,
    output_complete: false,
    cached_input_complete: false,
    total_complete: false,
    cache_read_percent: null,
    ...overrides,
  }
}

const DEBUG_FULL_AGG = debugAgg({
  call_count: 1,
  input_tokens: 100,
  output_tokens: 10,
  cached_input_tokens: 0,
  total_tokens: 110,
  input_complete: true,
  output_complete: true,
  cached_input_complete: true,
  total_complete: true,
  cache_read_percent: 0,
})

const DEBUG_PARTIAL_AGG = debugAgg({
  call_count: 1,
  cached_input_tokens: 0,
  cached_input_complete: true,
})

const DEBUG_TOTALS = debugAgg({
  call_count: 2,
  cached_input_tokens: 0,
  cached_input_complete: true,
})

function debugRunSummary(
  overrides: Partial<BuilderDebugRunSummary> = {},
): BuilderDebugRunSummary {
  return {
    run_id: 'brun-create-new',
    record_id: 'draft-1',
    mode: 'create',
    subject_id: null,
    action: 'message',
    status: 'completed',
    started_at: '2026-01-01T00:00:00Z',
    finished_at: '2026-01-01T00:00:02Z',
    duration_ms: 2000,
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    debug_captured: true,
    event_count: 5,
    aborted: false,
    interrupted: false,
    error_code: null,
    error_message: null,
    metadata: {},
    ...overrides,
  }
}

function debugEvent(
  overrides: Partial<BuilderDebugEvent> &
    Pick<BuilderDebugEvent, 'id' | 'seq' | 'kind' | 'name'>,
): BuilderDebugEvent {
  return {
    run_id: 'brun-create-new',
    ts: '2026-01-01T00:00:01Z',
    parent_id: null,
    status: 'ok',
    duration_ms: 5,
    payload_captured: true,
    input: null,
    action: null,
    output: null,
    metadata: {},
    truncation: {},
    truncated: false,
    truncated_fields: [],
    ...overrides,
  }
}

function debugPrompt(overrides: Partial<BuilderDebugPrompt> = {}): BuilderDebugPrompt {
  return {
    event_id: 'bev-llm-1',
    seq: 3,
    status: 'ok',
    duration_ms: 250,
    attempt: 1,
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    messages: [],
    payload_captured: true,
    payload_unavailable_reason: null,
    truncated: false,
    truncated_fields: [],
    raw_text: 'RAW_OUTPUT_MARKER',
    reasoning: 'REASONING_MARKER',
    retry_decision: null,
    validation_errors: [],
    usage: {},
    ...overrides,
  }
}

function makeDebugUsage(
  mode: 'create' | 'edit',
  recordId: string,
  runId: string,
) {
  return {
    calls: [
      {
        ...DEBUG_FULL_AGG,
        id: 1,
        session_id: null,
        turn_id: null,
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        role: 'builder',
        kind: 'foreground',
        created_at: '2026-01-01T00:00:01Z',
        builder_run_id: runId,
        builder_record_id: recordId,
        builder_mode: mode,
        builder_attempt: 1,
      },
      {
        ...DEBUG_PARTIAL_AGG,
        id: 2,
        session_id: null,
        turn_id: null,
        provider_id: 'anthropic',
        model_id: 'claude-sonnet-4-5',
        role: 'builder',
        kind: 'foreground',
        created_at: '2026-01-01T00:00:02Z',
        builder_run_id: runId,
        builder_record_id: recordId,
        builder_mode: mode,
        builder_attempt: 2,
      },
    ],
    groups: [
      {
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        role: 'builder',
        kind: 'foreground',
        ...DEBUG_FULL_AGG,
      },
      {
        provider_id: 'anthropic',
        model_id: 'claude-sonnet-4-5',
        role: 'builder',
        kind: 'foreground',
        ...DEBUG_PARTIAL_AGG,
      },
    ],
    totals: DEBUG_TOTALS,
  }
}

function withDraftDiagnostics(state: SubjectDraftState): SubjectDraftState {
  return {
    ...state,
    grounding_ready: false,
    search_primary_ok: false,
    validation_errors: [
      {
        code: 'DRAFT_VALIDATION_MARKER',
        field: 'draft.subject.goal',
        message: 'LOCAL_VALIDATION_MARKER',
        timestamp: '2026-01-01T00:00:04Z',
      },
    ],
    repair_errors: [
      {
        code: 'REPAIR_ERROR_MARKER',
        field: 'draft.topics[0].subtopics[0].outcomes',
        message: 'LOCAL_REPAIR_ERROR_MARKER',
        attempt: 1,
      },
    ],
    repair_trace: [
      {
        attempt: 1,
        stage: 'generation',
        timestamp: '2026-01-01T00:00:05Z',
        errors: [
          {
            code: 'OUTCOMES_REQUIRED',
            field: 'draft.topics[0].subtopics[0].outcomes',
            message: 'LOCAL_REPAIR_TRACE_MARKER',
          },
        ],
      },
      { attempt: 2, stage: 'generation', timestamp: '2026-01-01T00:00:06Z', errors: [] },
    ],
    research: {
      edit: {
        repair: {
          history: [
            {
              attempt: 1,
              stage: 'research_generation',
              timestamp: '2026-01-01T00:00:07Z',
              errors: [
                {
                  code: 'GROUNDING_REQUIRED',
                  field: 'draft.sources',
                  message: 'LOCAL_RESEARCH_REPAIR_MARKER',
                },
              ],
            },
          ],
        },
      },
    } as any,
  }
}

function withEditDiagnostics(state: SubjectEditState): SubjectEditState {
  return {
    ...state,
    validation_errors: [
      {
        code: 'EDIT_DRAFT_VALIDATION',
        field: 'draft.subject.goal',
        message: 'EDIT_LOCAL_VALIDATION_MARKER',
        timestamp: '2026-01-01T00:00:04Z',
      },
    ],
    repair_errors: [
      {
        code: 'EDIT_REPAIR_ERROR',
        field: 'draft.topics[0].subtopics[0].outcomes',
        message: 'EDIT_LOCAL_REPAIR_ERROR_MARKER',
        attempt: 1,
      },
    ],
    repair_trace: [
      {
        attempt: 1,
        stage: 'generation',
        timestamp: '2026-01-01T00:00:05Z',
        errors: [
          {
            code: 'OUTCOMES_REQUIRED',
            field: 'draft.topics[0].subtopics[0].outcomes',
            message: 'EDIT_REPAIR_TRACE_MARKER',
          },
        ],
      },
    ],
    research: {
      edit: {
        repair: {
          history: [
            {
              attempt: 1,
              stage: 'research_generation',
              timestamp: '2026-01-01T00:00:07Z',
              errors: [
                {
                  code: 'GROUNDING_REQUIRED',
                  field: 'draft.sources',
                  message: 'EDIT_RESEARCH_REPAIR_MARKER',
                },
              ],
            },
          ],
        },
      },
    } as any,
  }
}

function makeCreateDebugRunDetail(): BuilderDebugRunDetail {
  const run = debugRunSummary()
  const validationError = {
    code: 'INVALID_TOPIC_SUBTOPICS',
    field: 'proposal.value.subtopics',
    message: 'Topic subtopics must be complete Subtopic objects.',
  }
  const attempt2Payload = {
    mode: 'create',
    draft_id: 'draft-1',
    revision: 1,
    draft: {
      subject: { title: 'DRAFT_RETRY_MARKER' },
      topics: [],
      sources: [],
    },
    current_values: {
      subject: { title: 'CURRENT_RETRY_MARKER' },
      topics: [],
      sources: [],
    },
    grounding: {
      ready: true,
      keyed_search_ok: true,
      read_sources: [{ source_id: 'SRC-1', title: 'RETRY_READ_SOURCE_MARKER' }],
      candidate_sources: [],
      search_errors: [],
    },
    conversation: [{ role: 'user', content: 'RETRY_CONVERSATION_MARKER' }],
    learner_message: 'RETRY_LEARNER_MARKER',
    validation_feedback: {
      attempt: 1,
      max_attempts: 3,
      errors: [
        {
          code: 'INVALID_TOPIC_SUBTOPICS',
          field: 'proposal.value.subtopics',
          message: 'VALIDATION_FEEDBACK_MARKER',
        },
      ],
    },
  }
  const attempt2Messages = [
    { role: 'system', content: CREATE_SYSTEM_PROMPT },
    { role: 'user', content: JSON.stringify(attempt2Payload) },
    { role: 'assistant', content: '{"message":"previous raw"}' },
    {
      role: 'user',
      content: JSON.stringify({
        tool_result: {
          tool: 'validate_proposal_against_draft',
          ok: false,
          attempt: 1,
          max_attempts: 3,
          errors: [validationError],
        },
        validation_feedback: {
          attempt: 1,
          max_attempts: 3,
          errors: [validationError],
        },
        instruction: 'RETRY_INSTRUCTION_MARKER',
      }),
    },
  ]
  const validationOne = debugEvent({
    id: 'bev-val-1',
    seq: 4,
    kind: 'validation',
    name: 'Proposal validation',
    status: 'error',
    input: { attempt: 1, proposal_section: 'topic', has_proposal: true },
    action: {
      check: 'validate_proposal_against_draft',
      decision: 'invalid',
      retry_decision: 'retry_validation_feedback',
    },
    output: { attempt: 1, max_attempts: 3, valid: false, errors: [validationError] },
    metadata: {
      check: 'proposal_validation',
      attempt: 1,
      outcome: 'invalid',
      retry_decision: 'retry_validation_feedback',
      error_count: 1,
      error_codes: ['INVALID_TOPIC_SUBTOPICS'],
    },
  })
  const groundingEvent = debugEvent({
    id: 'bev-ground-1',
    seq: 5,
    kind: 'validation',
    name: 'Grounding check',
    status: 'ok',
    input: { check: 'grounding', mode: 'create' },
    action: { check: 'grounding', decision: 'grounded' },
    output: {
      grounding_ready: true,
      search_primary_ok: true,
      research_ready: true,
      read_source_count: 1,
      search_errors: [],
    },
    metadata: {
      check: 'grounding',
      outcome: 'grounded',
      decision: 'grounded',
    },
  })
  const validationTwo = debugEvent({
    id: 'bev-val-2',
    seq: 6,
    kind: 'validation',
    name: 'Proposal validation',
    status: 'ok',
    input: { attempt: 2, proposal_section: 'goal', has_proposal: true },
    action: {
      check: 'validate_proposal_against_draft',
      decision: 'accepted',
      retry_decision: 'accept',
    },
    output: { attempt: 2, max_attempts: 3, valid: true, errors: [] },
    metadata: {
      check: 'proposal_validation',
      attempt: 2,
      outcome: 'accepted',
      retry_decision: 'accept',
      error_count: 0,
      error_codes: [],
    },
  })
  return {
    run,
    events: [
      debugEvent({
        id: 'bev-user-1',
        seq: 1,
        kind: 'user_message',
        name: 'send',
        input: { message: 'LEARNER_MESSAGE_MARKER' },
      }),
      debugEvent({
        id: 'bev-node-1',
        seq: 2,
        kind: 'graph_node',
        name: 'builder_turn',
      }),
      debugEvent({
        id: 'bev-llm-1',
        seq: 3,
        kind: 'llm_attempt',
        name: 'LLM attempt 1',
      }),
      validationOne,
      groundingEvent,
      validationTwo,
      debugEvent({ id: 'bev-end-1', seq: 7, kind: 'run_end', name: 'Run ended' }),
    ],
    usage: makeDebugUsage('create', 'draft-1', 'brun-create-new'),
    prompts: [
      debugPrompt({
        event_id: 'bev-llm-1',
        seq: 3,
        attempt: 1,
        messages: CREATE_ATTEMPT_1_MESSAGES,
        retry_decision: 'retry_validation_feedback',
        validation_errors: [validationError],
        raw_text: 'RAW_RESPONSE_MARKER',
        reasoning: 'REASONING_MARKER',
      }),
      debugPrompt({
        event_id: 'bev-llm-2',
        seq: 7,
        attempt: 2,
        messages: attempt2Messages,
        retry_decision: 'accept',
        raw_text: 'RETRY_RAW_RESPONSE_MARKER',
      }),
    ],
    validation: [validationOne, groundingEvent, validationTwo],
  }
}

function makeCreateOldRunDetail(): BuilderDebugRunDetail {
  const reason = 'payload not captured — Debug Mode was off'
  const run = debugRunSummary({
    run_id: 'brun-create-old',
    record_id: 'draft-1',
    mode: 'create',
    debug_captured: false,
    started_at: '2026-01-01T00:00:00Z',
    finished_at: '2026-01-01T00:00:01Z',
    event_count: 3,
  })
  return {
    run,
    events: [
      debugEvent({
        id: 'bev-old-user',
        seq: 1,
        run_id: 'brun-create-old',
        kind: 'user_message',
        name: 'send',
        payload_captured: false,
        metadata: { payload_captured: false, payload_unavailable_reason: reason },
      }),
      debugEvent({
        id: 'bev-old-end',
        seq: 2,
        run_id: 'brun-create-old',
        kind: 'run_end',
        name: 'Run ended',
        payload_captured: false,
        metadata: { payload_captured: false, payload_unavailable_reason: reason },
      }),
    ],
    usage: { calls: [], groups: [], totals: debugAgg({ call_count: 0 }) },
    prompts: [
      debugPrompt({
        event_id: 'bev-old-llm',
        seq: 2,
        status: 'ok',
        attempt: 1,
        messages: null,
        payload_captured: false,
        payload_unavailable_reason: reason,
        raw_text: null,
        reasoning: null,
        validation_errors: null,
      }),
    ],
    validation: [
      debugEvent({
        id: 'bev-old-val',
        seq: 3,
        run_id: 'brun-create-old',
        kind: 'validation',
        name: 'Proposal validation',
        status: 'ok',
        payload_captured: false,
        input: null,
        action: null,
        output: null,
        metadata: {
          payload_captured: false,
          payload_unavailable_reason: reason,
          outcome: 'captured skeleton',
          error_codes: ['OUTCOMES_REQUIRED'],
        },
      }),
    ],
  }
}

function makeEditDebugRunDetail(): BuilderDebugRunDetail {
  const run = debugRunSummary({
    run_id: 'brun-edit-new',
    record_id: 'edit-1',
    mode: 'edit',
    subject_id: 'algo',
  })
  const payload = {
    mode: 'edit',
    draft_id: 'edit-1',
    revision: 1,
    draft: {
      subject: { id: 'algo', title: 'Algorithms' },
      topics: [],
      sources: [],
    },
    current_values: {
      subject: { id: 'algo', title: 'Algorithms' },
      topics: [],
      sources: [],
    },
    proposals: [],
    grounding: {
      ready: true,
      keyed_search_ok: true,
      read_sources: [{ source_id: 'SRC-EDIT', title: 'EDIT_READ_SOURCE_MARKER' }],
      candidate_sources: [],
      search_errors: [],
    },
    conversation: [{ role: 'user', content: 'EDIT_EARLIER_MARKER' }],
    learner_message: 'EDIT_LEARNER_MARKER',
    existing_subject: {
      id: 'algo',
      title: 'EXISTING_SUBJECT_MARKER',
      goal: { purpose: 'EXISTING_GOAL_MARKER' },
    },
    handoff: {
      intent: 'HANDOFF_MARKER',
      accepted_recommendations: ['HANDOFF_RECOMMENDATION_MARKER'],
    },
    validation_feedback: {
      attempt: 1,
      max_attempts: 3,
      errors: [
        {
          code: 'INVALID_TOPIC_SUBTOPICS',
          field: 'proposal.value.subtopics',
          message: 'EDIT_VALIDATION_FEEDBACK_MARKER',
        },
      ],
    },
  }
  const proposalValidation = debugEvent({
    id: 'bev-edit-val-1',
    seq: 3,
    run_id: 'brun-edit-new',
    kind: 'validation',
    name: 'Proposal validation',
    status: 'error',
    input: { attempt: 1, proposal_section: 'topic', has_proposal: true },
    action: {
      check: 'validate_proposal_against_draft',
      decision: 'invalid',
      retry_decision: 'retry_validation_feedback',
    },
    output: {
      attempt: 1,
      max_attempts: 3,
      valid: false,
      errors: [
        {
          code: 'INVALID_TOPIC_SUBTOPICS',
          field: 'proposal.value.subtopics',
          message: 'EDIT_PROPOSAL_VALIDATION_MARKER',
        },
      ],
    },
    metadata: {
      check: 'proposal_validation',
      attempt: 1,
      outcome: 'invalid',
      retry_decision: 'retry_validation_feedback',
      error_count: 1,
      error_codes: ['INVALID_TOPIC_SUBTOPICS'],
    },
  })
  const grounding = debugEvent({
    id: 'bev-edit-ground',
    seq: 4,
    run_id: 'brun-edit-new',
    kind: 'validation',
    name: 'Grounding check',
    status: 'error',
    input: { check: 'grounding', mode: 'edit' },
    action: { check: 'grounding', decision: 'ungrounded' },
    output: {
      grounding_ready: false,
      search_primary_ok: false,
      research_ready: false,
      read_source_count: 0,
      search_errors: [{ provider: 'tavily', message: 'SEARCH_FAILURE_MARKER' }],
    },
    metadata: {
      check: 'grounding',
      outcome: 'ungrounded',
      decision: 'ungrounded',
    },
  })
  const repair = debugEvent({
    id: 'bev-edit-repair',
    seq: 5,
    run_id: 'brun-edit-new',
    kind: 'validation',
    name: 'Edit repair decision',
    status: 'ok',
    input: {
      check: 'edit_repair',
      attempts: 2,
      max_attempts: 3,
      exhausted: false,
    },
    action: { check: 'edit_repair', decision: 'clean' },
    output: {
      attempts: 2,
      max_attempts: 3,
      exhausted: false,
      errors: [],
      history: [
        {
          attempt: 1,
          stage: 'repair',
          timestamp: '2026-01-01T00:00:02Z',
          errors: [
            {
              code: 'OUTCOMES_REQUIRED',
              field: 'draft.topics[0].subtopics[0].outcomes',
              message: 'EDIT_REPAIR_HISTORY_MARKER',
            },
          ],
        },
        {
          attempt: 2,
          stage: 'repair',
          timestamp: '2026-01-01T00:00:03Z',
          errors: [],
        },
      ],
    },
    metadata: {
      check: 'edit_repair',
      attempt: 2,
      outcome: 'clean',
      retry_decision: 'accept',
      error_count: 0,
      error_codes: [],
    },
  })
  return {
    run,
    events: [
      debugEvent({
        id: 'bev-edit-user',
        seq: 1,
        run_id: 'brun-edit-new',
        kind: 'user_message',
        name: 'send',
      }),
      debugEvent({
        id: 'bev-edit-llm',
        seq: 2,
        run_id: 'brun-edit-new',
        kind: 'llm_attempt',
        name: 'LLM attempt 1',
      }),
      proposalValidation,
      grounding,
      repair,
      debugEvent({
        id: 'bev-edit-end',
        seq: 6,
        run_id: 'brun-edit-new',
        kind: 'run_end',
        name: 'Run ended',
      }),
    ],
    usage: makeDebugUsage('edit', 'edit-1', 'brun-edit-new'),
    prompts: [
      debugPrompt({
        event_id: 'bev-edit-llm',
        seq: 2,
        attempt: 1,
        messages: [
          { role: 'system', content: 'EDIT_SYSTEM_MARKER\nRules for editing.' },
          { role: 'user', content: JSON.stringify(payload) },
        ],
        retry_decision: 'retry_validation_feedback',
      }),
    ],
    validation: [proposalValidation, grounding, repair],
  }
}

describe('Subject Builder shared full-page shell', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    window.localStorage.clear()
    window.location.hash = '#/'
  })

  it('parses and builds the addressable full-page New Subject route', () => {
    expect(parseHash('#/subjects/new')).toEqual({ view: 'builder', draftId: undefined })
    expect(parseHash('#/subjects/new/draft-1')).toEqual({
      view: 'builder',
      draftId: 'draft-1',
    })
    expect(buildHash({ view: 'builder', draftId: 'draft-1' })).toBe(
      '#/subjects/new/draft-1',
    )
  })

  it('launches New Subject AI Builder into the full-page route, renders the shared chat timeline, and restores after reload', async () => {
    const server = createBuilderServer()
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    const { unmount } = render(<App />)

    await screen.findByText('Algorithms')
    await user.click(screen.getByRole('button', { name: /new subject/i }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('tab', { name: /ai builder/i })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    await user.type(screen.getByLabelText('Curriculum prompt'), 'Learn Python for backend work')
    await user.click(screen.getByRole('button', { name: /draft subject curriculum/i }))

    await waitFor(() => expect(window.location.hash).toBe('#/subjects/new/draft-1'))
    await screen.findByTestId('subject-draft-workspace')
    expect(screen.getByTestId('subject-builder-page')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /new subject/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /leave new subject/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /create subject/i })).toBeEnabled()

    const userMessage = screen.getByTestId('subject-draft-message-user')
    expect(userMessage).toHaveTextContent('Learn Python for backend work')
    const userBubble = userMessage.querySelector('[data-chat-bubble="user"]')
    expect(userBubble).not.toBeNull()
    expect(userBubble?.className).toContain('max-w-[82%]')
    expect(userBubble?.className).toContain('bg-primary-solid')
    expect(userBubble?.className).toContain('rounded-[18px_18px_6px_18px]')

    const assistant = screen.getByTestId('subject-draft-message-assistant')
    expect(assistant).toHaveTextContent('Great starting point.')
    expect(assistant.querySelector('[data-builder-avatar]')).not.toBeNull()
    expect(assistant).toHaveTextContent('Subject Builder')
    const prose = assistant.querySelector('[data-chat-bubble="assistant"]')
    expect(prose).not.toBeNull()
    expect(prose?.className).toContain('text-sm')
    expect(prose?.className).not.toContain('bg-surface')
    expect(prose?.className).not.toContain('border')
    const proposal = within(assistant).getByTestId('subject-draft-proposal-card')
    expect(proposal).toHaveTextContent(/Proposed Subject Goal/i)
    expect(assistant.contains(proposal)).toBe(true)
    expect(
      assistant.compareDocumentPosition(proposal) & Node.DOCUMENT_POSITION_CONTAINED_BY,
    ).toBeTruthy()
    expect(
      userMessage.compareDocumentPosition(assistant) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()

    // Composer is the shared builder composer in the chat pane.
    expect(screen.getByLabelText('Message Subject Builder')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Subject Builder chat' })).toBeInTheDocument()

    // Reload restores the same draft and chronological chat without starting another stream.
    unmount()
    render(<App />)
    expect(await screen.findByText('Learn Python for backend work')).toBeInTheDocument()
    expect(screen.getByTestId('subject-builder-page')).toBeInTheDocument()
    expect(screen.getByText('Great starting point.')).toBeInTheDocument()
    expect(screen.getByTestId('subject-draft-proposal-card')).toBeInTheDocument()
    expect(server.streamRequested).toBe(1)
    expect(
      server.requests.some(
        (r) => r.method === 'GET' && r.path === '/api/subject-drafts/draft-1',
      ),
    ).toBe(true)
  })

  it('restores an existing Subject Draft from the modal AI Builder entry into the full-page route', async () => {
    const server = createBuilderServer({ draft: makeDraftState() })
    vi.stubGlobal('fetch', server.fetch)
    window.localStorage.setItem(SUBJECT_DRAFT_STORAGE_KEY, 'draft-1')
    const user = userEvent.setup()
    render(<App />)

    await screen.findByText('Algorithms')
    await user.click(screen.getByRole('button', { name: /new subject/i }))
    await waitFor(() => expect(window.location.hash).toBe('#/subjects/new/draft-1'))
    expect(await screen.findByText('Great starting point.')).toBeInTheDocument()
    expect(screen.getByTestId('subject-builder-page')).toBeInTheDocument()
    expect(screen.getByTestId('subject-draft-proposal-card')).toBeInTheDocument()
    expect(server.streamRequested).toBe(0)
  })

  it('keeps Manual Form and JSON Import in the creator modal without opening the builder route', async () => {
    const server = createBuilderServer()
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    render(<App />)
    await screen.findByText('Algorithms')
    await user.click(screen.getByRole('button', { name: /new subject/i }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('tab', { name: /manual form/i }))
    expect(within(dialog).getByLabelText(/subject title/i)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('tab', { name: /json import/i }))
    expect(within(dialog).getByPlaceholderText(/"subject"/i)).toBeInTheDocument()
    expect(window.location.hash).toBe('#/')
    expect(server.streamRequested).toBe(0)
  })

  it('renders Edit Subject through the shared shell with identical chat markup and keeps edit controls', async () => {
    const server = createBuilderServer({ edit: makeEditState() })
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/algo/edit/edit-1'
    render(<App />)

    await screen.findByRole('button', { name: /^discard$/i })
    expect(screen.getByTestId('subject-builder-page')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /edit ai builder/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /leave/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /edit history/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /apply changes/i })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: /draft/i })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: /changes/i })).toBeInTheDocument()

    const userMessage = screen.getByTestId('subject-draft-message-user')
    const userBubble = userMessage.querySelector('[data-chat-bubble="user"]')
    expect(userBubble?.className).toContain('max-w-[82%]')
    expect(userBubble?.className).toContain('bg-primary-solid')
    expect(userBubble?.className).toContain('rounded-[18px_18px_6px_18px]')

    const assistant = screen.getByTestId('subject-draft-message-assistant')
    expect(assistant.querySelector('[data-builder-avatar]')).not.toBeNull()
    const prose = assistant.querySelector('[data-chat-bubble="assistant"]')
    expect(prose?.className).not.toContain('bg-surface')
    expect(prose?.className).not.toContain('border')
    expect(within(assistant).getByTestId('subject-draft-proposal-card')).toBeInTheDocument()
    expect(screen.getByLabelText('Message Subject Builder')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Subject Builder chat' })).toBeInTheDocument()
  })

  it('gates the shared Debug action on Debug Mode in both builders and opens the same inspector drawer', async () => {
    const server = createBuilderServer({
      draft: makeDraftState(),
      edit: makeEditState(),
      debugMode: false,
    })
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/new/draft-1'
    const { unmount } = render(<App />)

    await screen.findByTestId('subject-builder-page')
    await screen.findByText('Great starting point.')
    expect(
      screen.queryByRole('button', { name: 'Open builder debug inspector' }),
    ).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Debug Mode' }))
    await waitFor(() => expect(server.debugMode).toBe(true))
    const createDebugButton = await screen.findByRole('button', {
      name: 'Open builder debug inspector',
    })
    await user.click(createDebugButton)
    const createInspector = await screen.findByTestId('builder-debug-inspector')
    expect(within(createInspector).getByText('Builder Inspector')).toBeInTheDocument()
    expect(within(createInspector).getByText('create · draft-1')).toBeInTheDocument()
    expect(within(createInspector).getByRole('tab', { name: 'Prompt' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    expect(within(createInspector).getByRole('tab', { name: 'Usage' })).toBeInTheDocument()
    expect(within(createInspector).getByRole('tab', { name: 'Validation' })).toBeInTheDocument()
    expect(
      await within(createInspector).findByTestId('builder-debug-empty'),
    ).toHaveTextContent(/No builder runs recorded yet/i)
    await user.click(
      within(createInspector).getByRole('button', {
        name: 'Close builder debug inspector',
      }),
    )
    await waitFor(() =>
      expect(screen.queryByTestId('builder-debug-inspector')).not.toBeInTheDocument(),
    )

    unmount()
    window.location.hash = '#/subjects/algo/edit/edit-1'
    render(<App />)
    await screen.findByRole('heading', { name: /edit ai builder/i })
    // Diagnostics persisted as on; turn Debug Mode off and confirm the action hides.
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Open builder debug inspector' }),
      ).toBeInTheDocument(),
    )
    await user.click(screen.getByRole('button', { name: 'Debug Mode' }))
    await waitFor(() => expect(server.debugMode).toBe(false))
    await waitFor(() =>
      expect(
        screen.queryByRole('button', { name: 'Open builder debug inspector' }),
      ).not.toBeInTheDocument(),
    )
    await user.click(screen.getByRole('button', { name: 'Debug Mode' }))
    await waitFor(() => expect(server.debugMode).toBe(true))
    await user.click(
      await screen.findByRole('button', { name: 'Open builder debug inspector' }),
    )
    const editInspector = await screen.findByTestId('builder-debug-inspector')
    expect(within(editInspector).getByText('Builder Inspector')).toBeInTheDocument()
    expect(within(editInspector).getByText('edit · edit-1')).toBeInTheDocument()
    expect(within(editInspector).getByRole('tab', { name: 'Prompt' })).toBeInTheDocument()
    expect(within(editInspector).getByRole('tab', { name: 'Usage' })).toBeInTheDocument()
    expect(within(editInspector).getByRole('tab', { name: 'Validation' })).toBeInTheDocument()
    expect(
      await within(editInspector).findByTestId('builder-debug-empty'),
    ).toHaveTextContent(/No builder runs recorded yet/i)
  })

  it('shows shared Prompt, Usage, and Validation tabs for New Subject with exact raw/rendered capture, usage states, and diagnostics', async () => {
    const newDetail = makeCreateDebugRunDetail()
    const oldDetail = makeCreateOldRunDetail()
    const server = createBuilderServer({
      draft: withDraftDiagnostics(makeDraftState()),
      debugMode: true,
      debugRuns: [oldDetail.run, newDetail.run],
      debugDetails: {
        [oldDetail.run.run_id]: oldDetail,
        [newDetail.run.run_id]: newDetail,
      },
    })
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    await screen.findByText('Great starting point.')
    await user.click(
      await screen.findByRole('button', { name: 'Open builder debug inspector' }),
    )
    const inspector = await screen.findByTestId('builder-debug-inspector')
    const runSelect = await within(inspector).findByLabelText('Select builder run')
    await waitFor(() => expect(runSelect).toHaveValue('brun-create-new'))
    expect(
      within(inspector).getByRole('option', { name: /brun-create-old/ }),
    ).toBeInTheDocument()
    expect(
      within(inspector).getByRole('option', { name: /brun-create-new/ }),
    ).toBeInTheDocument()

    // Newest run selected by default; latest attempt shows retry validation feedback.
    const meta = await within(inspector).findByTestId('builder-prompt-meta')
    expect(meta).toHaveTextContent('openai')
    expect(meta).toHaveTextContent('gpt-4o-mini')
    expect(within(inspector).getByLabelText('Select prompt attempt')).toHaveValue('1')
    expect(
      within(inspector).getByTestId('builder-prompt-section-validation-feedback'),
    ).toHaveTextContent('VALIDATION_FEEDBACK_MARKER')
    expect(
      within(inspector).getByTestId('builder-prompt-section-validation-feedback-2'),
    ).toHaveTextContent('RETRY_INSTRUCTION_MARKER')

    // Attempt selector switches to the first attempt with exact readable sections.
    await user.selectOptions(
      within(inspector).getByLabelText('Select prompt attempt'),
      '0',
    )
    expect(
      within(inspector).getByTestId('builder-prompt-section-system-rules'),
    ).toHaveTextContent('SYSTEM_RULES_MARKER')
    expect(
      within(inspector).getByTestId('builder-prompt-section-draft-current-values'),
    ).toHaveTextContent('DRAFT_TITLE_MARKER')
    expect(
      within(inspector).getByTestId('builder-prompt-section-draft-current-values'),
    ).toHaveTextContent('CURRENT_VALUE_MARKER')
    expect(
      within(inspector).getByTestId('builder-prompt-section-learner-message'),
    ).toHaveTextContent('LEARNER_MESSAGE_MARKER')
    expect(
      within(inspector).getByTestId('builder-prompt-section-conversation-history'),
    ).toHaveTextContent('EARLIER_CONVERSATION_MARKER')
    expect(
      within(inspector).getByTestId('builder-prompt-section-research-grounding'),
    ).toHaveTextContent('READ_SOURCE_MARKER')

    await user.click(within(inspector).getByRole('button', { name: 'Raw request' }))
    expect(
      within(inspector).getByTestId('builder-prompt-raw-view').textContent,
    ).toBe(JSON.stringify(CREATE_ATTEMPT_1_MESSAGES, null, 2))
    await user.click(
      within(inspector).getByRole('button', { name: 'Rendered sections' }),
    )
    expect(
      within(inspector).getByTestId('builder-prompt-section-system-rules'),
    ).toBeInTheDocument()

    // Selecting the older debug-off run shows explicit not-captured states.
    await user.selectOptions(runSelect, 'brun-create-old')
    expect(
      await within(inspector).findByTestId('builder-prompt-not-captured'),
    ).toHaveTextContent('payload not captured — Debug Mode was off')
    expect(
      within(inspector).queryByTestId('builder-prompt-section-system-rules'),
    ).not.toBeInTheDocument()
    expect(
      within(inspector).queryByTestId('builder-prompt-raw-view'),
    ).not.toBeInTheDocument()

    await user.click(within(inspector).getByRole('tab', { name: 'Validation' }))
    const oldValidationCard = await within(inspector).findByTestId(
      'builder-validation-card',
    )
    expect(oldValidationCard).toHaveTextContent('Proposal validation')
    expect(within(inspector).getByTestId('builder-validation-not-captured')).toHaveTextContent(
      'payload not captured — Debug Mode was off',
    )
    expect(oldValidationCard).toHaveTextContent('OUTCOMES_REQUIRED')

    // Back to the newest run: validation, grounding, repair, and create gate diagnostics.
    await user.selectOptions(runSelect, 'brun-create-new')
    await waitFor(() =>
      expect(within(inspector).getAllByTestId('builder-validation-card')).toHaveLength(3),
    )
    const validationCards = within(inspector).getAllByTestId('builder-validation-card')
    const validationText = validationCards.map((card) => card.textContent).join('\n')
    expect(validationText).toContain('Proposal validation')
    expect(validationText).toContain('retry_validation_feedback')
    expect(validationText).toContain('INVALID_TOPIC_SUBTOPICS')
    expect(validationText).toContain('Topic subtopics must be complete Subtopic objects.')
    const groundingCard = within(inspector).getByTestId('builder-validation-grounding')
    expect(groundingCard).toHaveTextContent('grounded')
    expect(groundingCard).toHaveTextContent('Research ready: yes')
    expect(groundingCard).toHaveTextContent('Read sources: 1')

    const localText = within(inspector)
      .getAllByTestId('builder-validation-local-entry')
      .map((entry) => entry.textContent)
      .join('\n')
    expect(localText).toContain('LOCAL_VALIDATION_MARKER')
    expect(localText).toContain('LOCAL_REPAIR_ERROR_MARKER')
    expect(localText).toContain('LOCAL_REPAIR_TRACE_MARKER')
    expect(localText).toContain('LOCAL_RESEARCH_REPAIR_MARKER')
    expect(localText).toContain('client-create-gate')
    expect(localText).toContain('Keyed search grounding required before creation')

    // Usage tab matches Learn metrics/charts/call-log semantics with builder scope.
    await user.click(within(inspector).getByRole('tab', { name: 'Usage' }))
    const summary = await within(inspector).findByTestId('usage-summary')
    expect(within(summary).getByTestId('usage-metric-calls')).toHaveTextContent('2')
    const inputMetric = within(summary).getByTestId('usage-metric-input')
    expect(inputMetric).toHaveAttribute('data-missing', 'true')
    expect(inputMetric).toHaveTextContent('—')
    const outputMetric = within(summary).getByTestId('usage-metric-output')
    expect(outputMetric).toHaveAttribute('data-missing', 'true')
    const cachedMetric = within(summary).getByTestId('usage-metric-cached')
    expect(cachedMetric).toHaveAttribute('data-missing', 'false')
    expect(cachedMetric).toHaveTextContent('0')
    expect(within(summary).getByTestId('usage-metric-total')).toHaveAttribute(
      'data-missing',
      'true',
    )
    expect(within(summary).getByTestId('usage-metric-cache-percent')).toHaveTextContent('—')

    const scope = within(inspector).getByTestId('builder-usage-scope')
    expect(scope).toHaveTextContent('draft draft-1')
    expect(scope).toHaveTextContent('run brun-create-new')
    expect(within(inspector).getByTestId('usage-chart-work-split')).toHaveTextContent(
      'Builder · Foreground',
    )
    const providerChart = within(inspector).getByTestId('usage-chart-providers')
    const providerRows = within(providerChart).getAllByTestId('usage-chart-row')
    const openaiRow = providerRows.find((row) => row.textContent?.includes('openai'))!
    expect(openaiRow).toHaveAttribute('data-missing', 'false')
    expect(openaiRow).toHaveTextContent('Cached 0')
    expect(openaiRow).toHaveTextContent('Cache hit 0%')
    const anthropicRow = providerRows.find((row) =>
      row.textContent?.includes('anthropic'),
    )!
    expect(anthropicRow).toHaveAttribute('data-missing', 'true')
    expect(within(anthropicRow).getByTestId('usage-bar-missing')).toBeInTheDocument()
    expect(within(anthropicRow).getByTestId('usage-missing-label')).toHaveTextContent(
      'Not reported',
    )
    expect(within(anthropicRow).queryByTestId('usage-zero-label')).not.toBeInTheDocument()
    expect(within(inspector).getByTestId('usage-chart-models')).toHaveTextContent(
      'gpt-4o-mini',
    )
    expect(within(inspector).getByTestId('usage-chart-roles')).toHaveTextContent(
      'Builder · Foreground',
    )
    const callLog = within(inspector).getByTestId('usage-call-log')
    expect(callLog).toHaveTextContent('Call log (2)')
    await user.click(within(callLog).getByText('Call log (2)'))
    expect(callLog).toHaveTextContent('Run brun-create-new · Attempt 1 · Draft draft-1')
    expect(callLog).toHaveTextContent('Run brun-create-new · Attempt 2 · Draft draft-1')

    // Debug reads are scoped to the owning draft resource.
    expect(
      server.requests.some(
        (request) =>
          request.method === 'GET' &&
          request.path === '/api/subject-drafts/draft-1/debug',
      ),
    ).toBe(true)
    expect(
      server.requests.some(
        (request) =>
          request.method === 'GET' &&
          request.path === '/api/subject-drafts/draft-1/debug/runs/brun-create-new',
      ),
    ).toBe(true)
  })

  it('shows edit handoff, repair, grounding, and apply-gate diagnostics in the shared Edit builder inspector', async () => {
    const detail = makeEditDebugRunDetail()
    const server = createBuilderServer({
      edit: withEditDiagnostics(makeEditState()),
      debugMode: true,
      debugRuns: [detail.run],
      debugDetails: { [detail.run.run_id]: detail },
    })
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algo/edit/edit-1'
    render(<App />)

    await screen.findByRole('heading', { name: /edit ai builder/i })
    await user.click(
      await screen.findByRole('button', { name: 'Open builder debug inspector' }),
    )
    const inspector = await screen.findByTestId('builder-debug-inspector')
    expect(within(inspector).getByText('Builder Inspector')).toBeInTheDocument()
    expect(within(inspector).getByText('edit · edit-1')).toBeInTheDocument()

    const existingSection = await within(inspector).findByTestId(
      'builder-prompt-section-existing-subject',
    )
    expect(existingSection).toHaveTextContent('EXISTING_SUBJECT_MARKER')
    expect(existingSection).toHaveTextContent('EXISTING_GOAL_MARKER')
    expect(
      within(inspector).getByTestId('builder-prompt-section-edit-handoff'),
    ).toHaveTextContent('HANDOFF_MARKER')
    expect(
      within(inspector).getByTestId('builder-prompt-section-validation-feedback'),
    ).toHaveTextContent('EDIT_VALIDATION_FEEDBACK_MARKER')
    expect(
      within(inspector).getByTestId('builder-prompt-section-system-rules'),
    ).toHaveTextContent('EDIT_SYSTEM_MARKER')

    await user.click(within(inspector).getByRole('tab', { name: 'Validation' }))
    await waitFor(() =>
      expect(within(inspector).getAllByTestId('builder-validation-card')).toHaveLength(3),
    )
    const cardsText = within(inspector)
      .getAllByTestId('builder-validation-card')
      .map((card) => card.textContent)
      .join('\n')
    expect(cardsText).toContain('Proposal validation')
    expect(cardsText).toContain('EDIT_PROPOSAL_VALIDATION_MARKER')
    expect(cardsText).toContain('INVALID_TOPIC_SUBTOPICS')
    expect(cardsText).toContain('retry_validation_feedback')
    expect(cardsText).toContain('Edit repair decision')
    expect(cardsText).toContain('clean')
    const repairHistory = within(inspector).getByTestId(
      'builder-validation-repair-history',
    )
    expect(repairHistory).toHaveTextContent('EDIT_REPAIR_HISTORY_MARKER')
    expect(repairHistory).toHaveTextContent('No validation errors.')
    const grounding = within(inspector).getByTestId('builder-validation-grounding')
    expect(grounding).toHaveTextContent('ungrounded')
    expect(grounding).toHaveTextContent('Research ready: no')
    expect(grounding).toHaveTextContent('Search errors: 1')

    const localText = within(inspector)
      .getAllByTestId('builder-validation-local-entry')
      .map((entry) => entry.textContent)
      .join('\n')
    expect(localText).toContain('EDIT_LOCAL_VALIDATION_MARKER')
    expect(localText).toContain('EDIT_LOCAL_REPAIR_ERROR_MARKER')
    expect(localText).toContain('EDIT_REPAIR_TRACE_MARKER')
    expect(localText).toContain('EDIT_RESEARCH_REPAIR_MARKER')
    expect(localText).toContain('client-apply-gate')
    expect(localText).toContain('Resolve the pending proposal before applying')

    await user.click(within(inspector).getByRole('tab', { name: 'Usage' }))
    const scope = await within(inspector).findByTestId('builder-usage-scope')
    expect(scope).toHaveTextContent('edit edit-1')
    expect(scope).toHaveTextContent('run brun-edit-new')
    const callLog = within(inspector).getByTestId('usage-call-log')
    expect(callLog).toHaveTextContent('Edit edit-1')

    expect(
      server.requests.some(
        (request) =>
          request.method === 'GET' &&
          request.path === '/api/subject-edits/edit-1/debug',
      ),
    ).toBe(true)
    expect(
      server.requests.some(
        (request) =>
          request.method === 'GET' &&
          request.path === '/api/subject-edits/edit-1/debug/runs/brun-edit-new',
      ),
    ).toBe(true)
    expect(
      server.requests.some((request) =>
        request.path.includes('/api/subject-drafts/edit-1/debug'),
      ),
    ).toBe(false)
  })

  it('renders empty and error states cleanly in the builder inspector', async () => {
    const server = createBuilderServer({
      draft: makeDraftState(),
      debugMode: true,
      debugRuns: [],
      debugDetails: {},
    })
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    await screen.findByText('Great starting point.')
    await user.click(
      await screen.findByRole('button', { name: 'Open builder debug inspector' }),
    )
    const inspector = await screen.findByTestId('builder-debug-inspector')
    expect(await within(inspector).findByTestId('builder-debug-empty')).toHaveTextContent(
      /No builder runs recorded yet/i,
    )

    server.debugFailure = true
    await user.click(
      within(inspector).getByRole('button', { name: 'Refresh inspector data' }),
    )
    expect(
      await within(inspector).findByText('Debug runs failed to load'),
    ).toBeInTheDocument()

    const detail = makeCreateDebugRunDetail()
    server.debugFailure = false
    server.debugRuns = [detail.run]
    server.debugDetails = { [detail.run.run_id]: detail }
    await user.click(
      within(inspector).getByRole('button', { name: 'Refresh inspector data' }),
    )
    expect(
      await within(inspector).findByTestId('builder-prompt-meta'),
    ).toHaveTextContent('openai')
  })
})
