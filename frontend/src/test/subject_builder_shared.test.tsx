import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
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
import { createChunkedSseResponse, createControlledSseResponse, sseEvent } from './mockRuntimeApi'
import { mirrorSourcePatch, validateSourceDraft } from './sourcePatchMirror'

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
    why: 'Pass interviews',
    purpose: 'Pass interviews',
    success_looks_like: [],
    constraints: [],
    out_of_scope: [],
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
  mission_markdown: '# Mission\n\n## Why\nPass interviews',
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
    proposalActionError: null as { status: number; body: any } | null,
    holdNextMessageStream: false,
    releaseHeldMessageStream: null as (() => void) | null,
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
    if (parsed.pathname === '/api/subject-drafts' && method === 'POST') {
      const blank = makeDraftState({
        messages: [],
        conversation: [],
        proposals: [],
        pending_proposals: [],
        latest_proposal: null,
      })
      server.draft = blank
      return json(blank, 201)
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
      const invalidSources = validateSourceDraft(body?.draft ?? {})
      if (invalidSources) return json(invalidSources, 400)
      const nextDraft = JSON.parse(JSON.stringify(body.draft))
      mirrorSourcePatch(server.draft.draft, nextDraft, next, next.proposals)
      next.draft = nextDraft
      next.subject = nextDraft.subject
      next.topics = nextDraft.topics
      next.sources = nextDraft.sources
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
      const existingProposal = next.proposals[0]
      const proposal = existingProposal ?? goalProposal('draft-1')
      if (!existingProposal) {
        next.proposals = [proposal]
        next.pending_proposals = [proposal]
        next.latest_proposal = proposal
      }
      next.messages = [
        ...next.messages,
        message('draft-1', `msg-a-${next.messages.length}`, 'assistant', 'Here is my proposed change.', next.messages.length, proposal.id),
      ]
      next.conversation = next.messages
      server.draft = next
      const response = createChunkedSseResponse([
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
      if (server.holdNextMessageStream) {
        server.holdNextMessageStream = false
        return await new Promise<Response>((resolve) => {
          server.releaseHeldMessageStream = () => resolve(response)
        })
      }
      return response
    }
    const draftProposalMatch = parsed.pathname.match(
      /^\/api\/subject-drafts\/draft-1\/proposals\/([^/]+)\/(accept|decline|edit)$/,
    )
    if (draftProposalMatch && method === 'POST' && server.draft) {
      const [, proposalId, action] = draftProposalMatch
      if (server.proposalActionError) {
        const error = server.proposalActionError
        server.proposalActionError = null
        return json(error.body, error.status)
      }
      const next = JSON.parse(JSON.stringify(server.draft)) as SubjectDraftState
      const proposal = next.proposals.find((item) => item.id === proposalId)
      if (!proposal) return json({ detail: 'Proposal not found' }, 404)
      if (action === 'edit') {
        proposal.user_value = body?.value
        if (proposal.proposal_revision !== undefined) proposal.proposal_revision += 1
      } else if (action === 'decline') {
        proposal.status = 'declined'
        proposal.resolved_at = '2026-01-01T00:00:00Z'
      } else {
        proposal.status = 'accepted'
        proposal.accepted_value = body?.value ?? proposal.user_value ?? proposal.value
        proposal.resolved_at = '2026-01-01T00:00:00Z'
      }
      next.pending_proposals = next.proposals.filter((item) => item.status === 'pending')
      next.latest_proposal = next.pending_proposals.at(-1) ?? null
      server.draft = next
      return json(next)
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
    const editProposalMatch = parsed.pathname.match(
      /^\/api\/subject-edits\/edit-1\/proposals\/([^/]+)\/(accept|decline|edit)$/,
    )
    if (editProposalMatch && method === 'POST' && server.edit) {
      const [, proposalId, action] = editProposalMatch
      if (server.proposalActionError) {
        const error = server.proposalActionError
        server.proposalActionError = null
        return json(error.body, error.status)
      }
      const next = JSON.parse(JSON.stringify(server.edit)) as SubjectEditState
      const proposal = next.proposals.find((item) => item.id === proposalId)
      if (!proposal) return json({ detail: 'Proposal not found' }, 404)
      if (action === 'edit') {
        proposal.user_value = body?.value
      } else if (action === 'decline') {
        proposal.status = 'declined'
        proposal.resolved_at = '2026-01-01T00:00:00Z'
      } else {
        proposal.status = 'accepted'
        proposal.accepted_value = body?.value ?? proposal.user_value ?? proposal.value
        proposal.resolved_at = '2026-01-01T00:00:00Z'
      }
      next.pending_proposals = next.proposals.filter((item) => item.status === 'pending')
      next.latest_proposal = next.pending_proposals.at(-1) ?? null
      server.edit = next
      return json(next)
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

function builderTraceMetadata(overrides: Record<string, unknown> = {}) {
  return {
    thinking: 'Reasoning about the next change.',
    tool_calls: [
      {
        call_id: 'call-1',
        name: 'search_web',
        input: { query: 'Python backend' },
        output: { result_count: 1 },
        status: 'ok',
      },
    ],
    stages: [
      {
        stage: 'research_sources',
        label: 'Researching Grounded Sources',
        status: 'done',
        detail: 'Grounded with 1 read source(s).',
        timestamp: '2026-01-01T00:00:01Z',
      },
      {
        stage: 'draft_section',
        label: 'Drafting Draft Section',
        status: 'done',
        detail: 'Proposed update to goal.',
        timestamp: '2026-01-01T00:00:02Z',
      },
    ],
    duration_ms: 2500,
    usage: {
      input_tokens: 120,
      output_tokens: 24,
      cached_input_tokens: 30,
      total_tokens: 144,
      cache_read_percent: 25,
      input_complete: true,
      output_complete: true,
      cached_input_complete: true,
      total_complete: true,
      call_count: 1,
      calls: [
        {
          provider_id: 'openai',
          model_id: 'gpt-4o-mini',
          role: 'builder',
          kind: 'foreground',
          input_tokens: 120,
          output_tokens: 24,
          cached_input_tokens: 30,
          total_tokens: 144,
          cache_read_percent: 25,
        },
      ],
    },
    ...overrides,
  }
}

function assertBuilderArchiveAndUsage() {
  expect(screen.getByTestId('agent-steps-history')).toHaveTextContent('Worked for 3s')
  expect(screen.getByTestId('agent-steps-history')).toHaveTextContent('1 tool')
  expect(screen.getByTestId('agent-steps-history')).toHaveTextContent('reasoning')
  expect(screen.getByTestId('thinking-line')).toHaveTextContent('Reasoning about the next change.')
  const toolRow = screen.getByTestId('tool-line-search_web')
  expect(toolRow).toHaveTextContent('Input')
  expect(toolRow).toHaveTextContent('"query": "Python backend"')
  expect(toolRow).toHaveTextContent('Output')
  expect(toolRow).toHaveTextContent('"result_count": 1')
  const footer = screen.getByTestId('usage-footer')
  expect(footer).toHaveTextContent(/Input:\s*120/)
  expect(footer).toHaveTextContent(/Output:\s*24/)
  expect(footer).toHaveTextContent(/Cached:\s*25%/)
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

function actionChainDetail(
  options: {
    mode?: 'create' | 'edit'
    recordId?: string
    runId?: string
    skeleton?: boolean
    status?: 'completed' | 'failed' | 'aborted'
  } = {},
): BuilderDebugRunDetail {
  const mode = options.mode ?? 'create'
  const recordId = options.recordId ?? (mode === 'edit' ? 'edit-1' : 'draft-1')
  const runId =
    options.runId ??
    (mode === 'edit' ? 'brun-edit-chain' : 'brun-create-chain')
  const skeleton = Boolean(options.skeleton)
  const status = options.status ?? (skeleton ? 'completed' : 'completed')
  const subjectId = mode === 'edit' ? 'algo' : null
  const payloadUnavailable = 'payload not captured — Debug Mode was off'
  const run = debugRunSummary({
    run_id: runId,
    record_id: recordId,
    mode,
    subject_id: subjectId,
    status,
    debug_captured: !skeleton,
    aborted: status === 'aborted',
    interrupted: false,
    error_code: status === 'failed' ? 'STREAM_ERROR' : null,
    error_message: status === 'failed' ? 'ACTION_RUN_ERROR_MARKER' : null,
    metadata:
      status === 'failed' || status === 'aborted'
        ? { status, aborted: status === 'aborted', interrupted: false }
        : { status, aborted: false, interrupted: false },
  })
  const event = (
    seq: number,
    suffix: string,
    kind: string,
    name: string,
    overrides: Partial<BuilderDebugEvent> = {},
  ): BuilderDebugEvent =>
    debugEvent({
      id: `${runId}-ev-${suffix}`,
      run_id: runId,
      seq,
      kind,
      name,
      ...overrides,
    })

  if (skeleton) {
    const skeletonMeta = (metadata: Record<string, unknown> = {}) => ({
      payload_captured: false,
      payload_unavailable_reason: payloadUnavailable,
      mode,
      record_id: recordId,
      ...metadata,
    })
    const baseSkeleton = {
      payload_captured: false,
      input: null,
      action: null,
      output: null,
    }
    return {
      run,
      events: [
        event(1, 'user', 'user_message', 'send', {
          ...baseSkeleton,
          metadata: skeletonMeta({ action: 'send', provider_id: 'openai', model_id: 'gpt-4o-mini' }),
        }),
        event(2, 'val', 'validation', 'Proposal validation', {
          ...baseSkeleton,
          metadata: skeletonMeta({
            check: 'proposal_validation',
            outcome: 'captured skeleton',
            error_codes: ['SKELETON_CODE_MARKER'],
            retry_decision: 'retry_validation_feedback',
          }),
        }),
        event(3, 'end', 'run_end', 'Run ended', {
          ...baseSkeleton,
          metadata: skeletonMeta({ status, aborted: false, interrupted: false }),
        }),
      ],
      usage: { calls: [], groups: [], totals: debugAgg({ call_count: 0 }) },
      prompts: [],
      validation: [],
    }
  }

  const nodeId = `${runId}-ev-node`
  const events: BuilderDebugEvent[] = [
    event(1, 'user', 'user_message', 'send', {
      input: {
        message: 'ACTION_LEARNER_MARKER',
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
      },
      action: {
        action: 'send',
        use_web_search: true,
        local_paths: ['/docs/notes.md'],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
      },
      metadata: {
        action: 'send',
        mode,
        record_id: recordId,
        subject_id: subjectId,
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
      },
    }),
    event(2, 'node', 'graph_node', 'builder_turn', {
      id: nodeId,
      duration_ms: 1500,
      input: {
        draft_id: recordId,
        message: 'ACTION_LEARNER_MARKER',
        action: 'send',
      },
      output: {
        result: {
          assistant_message: 'NODE_OUTPUT_MARKER',
          draft_id: recordId,
        },
      },
      metadata: { node: 'builder_turn', stream_run_id: 'stream-run-1' },
    }),
    event(3, 'research', 'tool', 'research', {
      parent_id: nodeId,
      duration_ms: 420,
      input: {
        query_hint: 'ACTION_LEARNER_MARKER',
        use_web_search: true,
        local_paths: ['/docs/notes.md'],
      },
      action: { operation: 'research', tool: 'research_sources' },
      output: {
        query: 'ACTION_SEARCH_QUERY_MARKER',
        provider: 'tavily',
        search_primary_ok: true,
        grounding_ready: true,
        search_errors: [
          { provider: 'tavily', message: 'ACTION_SEARCH_ERROR_MARKER' },
        ],
        read_sources: [
          {
            source_id: 'SRC-1',
            title: 'ACTION_READ_SOURCE_TITLE',
            url: 'https://docs.example.test/guide?api_key=[REDACTED]',
            excerpt: 'ACTION_READ_EXCERPT_MARKER',
          },
        ],
        urls: ['https://docs.example.test/guide?api_key=[REDACTED]'],
      },
      metadata: { operation: 'research', tool_name: 'research_sources' },
    }),
    event(4, 'search', 'tool', 'search', {
      parent_id: nodeId,
      status: 'error',
      duration_ms: 90,
      input: { query: 'ACTION_SEARCH_QUERY_MARKER' },
      action: { operation: 'search', tool: 'search_web' },
      output: {
        error: 'ACTION_TOOL_ERROR_MARKER',
        error_code: 'SEARCH_TIMEOUT',
      },
      metadata: {
        operation: 'search',
        tool_name: 'search_web',
        error_code: 'SEARCH_TIMEOUT',
      },
    }),
    event(5, 'llm', 'llm_attempt', 'LLM attempt 1', {
      parent_id: nodeId,
      duration_ms: 280,
      input: {
        attempt: 1,
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        messages: [
          { role: 'system', content: 'ACTION_SYSTEM_MARKER' },
          {
            role: 'user',
            content: JSON.stringify({
              learner_message: 'ACTION_PROMPT_LEARNER_MARKER',
            }),
          },
        ],
      },
      action: {
        attempt: 1,
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
      },
      output: {
        raw_text: 'ACTION_RAW_REPLY_MARKER',
        reasoning: 'ACTION_REASONING_MARKER',
        reply: 'ACTION_REPLY_MARKER',
        proposal: {
          section: 'goal',
          summary: 'ACTION_PROPOSAL_SUMMARY_MARKER',
        },
        parse_issues: [],
        validation_errors: [
          {
            code: 'VALIDATION_CODE_MARKER',
            field: 'proposal.value',
            message: 'ACTION_LLM_VALIDATION_MARKER',
          },
        ],
        usage: {
          input_tokens: 120,
          output_tokens: 24,
          total_tokens: 144,
          cached_input_tokens: 30,
        },
        retry_decision: 'retry_validation_feedback',
      },
      metadata: {
        attempt: 1,
        max_attempts: 3,
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        retry_decision: 'retry_validation_feedback',
        outcome: 'invalid',
        error_codes: ['VALIDATION_CODE_MARKER'],
      },
      truncation: {
        output: {
          truncated: true,
          original_chars: 9200,
          stored_chars: 1000,
          original_bytes: 9200,
          stored_bytes: 1000,
        },
      },
      truncated: true,
      truncated_fields: ['output'],
    }),
    event(6, 'val', 'validation', 'Proposal validation', {
      parent_id: nodeId,
      status: 'error',
      input: {
        attempt: 1,
        proposal_section: 'goal',
        has_proposal: true,
      },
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
            code: 'VALIDATION_CODE_MARKER',
            field: 'proposal.value',
            message: 'ACTION_VALIDATION_ERROR_MARKER',
          },
        ],
      },
      metadata: {
        check: 'proposal_validation',
        attempt: 1,
        outcome: 'invalid',
        retry_decision: 'retry_validation_feedback',
        error_codes: ['VALIDATION_CODE_MARKER'],
      },
    }),
    event(7, 'saved', 'proposal_saved', 'Proposal saved', {
      parent_id: nodeId,
      duration_ms: 12,
      input: {
        candidate_section: 'goal',
        candidate_summary: 'ACTION_PROPOSAL_CANDIDATE_MARKER',
        had_candidate: true,
      },
      action: { decision: 'saved' },
      output: {
        saved: true,
        proposal_id: 'prop-action-1',
        section: 'goal',
        status: 'pending',
        summary: 'ACTION_SAVED_PROPOSAL_MARKER',
        revision: 2,
      },
      metadata: {
        saved: true,
        section: 'goal',
        proposal_id: 'prop-action-1',
        outcome: 'saved',
      },
    }),
  ]

  if (status === 'failed' || status === 'aborted') {
    events.push(
      ...(status === 'failed'
        ? [
            event(8, 'err', 'error', 'STREAM_ERROR', {
              status: 'error',
              duration_ms: 0,
              action: {
                code: 'STREAM_ERROR',
                message: 'ACTION_RUN_ERROR_MARKER',
                detail: 'ACTION_RUN_ERROR_DETAIL_MARKER',
              },
              output: {
                code: 'STREAM_ERROR',
                message: 'ACTION_RUN_ERROR_MARKER',
                detail: 'ACTION_RUN_ERROR_DETAIL_MARKER',
              },
              metadata: {
                error_code: 'STREAM_ERROR',
                error_message: 'ACTION_RUN_ERROR_MARKER',
              },
            }),
          ]
        : []),
      event(status === 'failed' ? 9 : 8, 'end', 'run_end', 'Run ended', {
        status: status === 'aborted' ? 'aborted' : 'error',
        duration_ms: 900,
        input: { run_id: runId, record_id: recordId, mode, subject_id: subjectId },
        action: {
          status,
          aborted: status === 'aborted',
          interrupted: false,
        },
        output: {
          status,
          duration_ms: 900,
          event_count: status === 'failed' ? 9 : 8,
          error_code: status === 'failed' ? 'STREAM_ERROR' : null,
          error_message: status === 'failed' ? 'ACTION_RUN_ERROR_MARKER' : null,
        },
        metadata: {
          aborted: status === 'aborted',
          interrupted: false,
          status,
          ...(status === 'failed'
            ? { error_code: 'STREAM_ERROR', error_message: 'ACTION_RUN_ERROR_MARKER' }
            : {}),
        },
      }),
    )
  } else {
    events.push(
      event(8, 'end', 'run_end', 'Run ended', {
        duration_ms: 2000,
        input: { run_id: runId, record_id: recordId, mode, subject_id: subjectId },
        action: { status: 'completed', aborted: false, interrupted: false },
        output: {
          status: 'completed',
          duration_ms: 2000,
          event_count: 8,
          error_code: null,
          error_message: null,
        },
        metadata: { aborted: false, interrupted: false, status: 'completed' },
      }),
    )
  }

  return {
    run,
    events,
    usage: makeDebugUsage(
      mode,
      recordId,
      runId,
    ),
    prompts: [],
    validation: events.filter((item) => item.kind === 'validation'),
  }
}

describe('Subject Builder shared full-page shell', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    window.localStorage.clear()
    window.location.hash = '#/'
    Object.defineProperty(window, 'innerWidth', {
      configurable: true,
      writable: true,
      value: 1024,
    })
  })

  it.each([
    ['create', 'accept', false],
    ['edit', 'request_changes', false],
    ['create', 'request_changes', false],
    ['create', 'decline', false],
    ['edit', 'accept', false],
    ['create', 'accept', true],
    ['edit', 'accept', true],
  ] as const)('continues a %s %s decision without sending a chat message (reload: %s)', async (mode, decision, reload) => {
    const edit = mode === 'edit'
    const id = edit ? 'edit-1' : 'draft-1'
    const root = `/api/${edit ? 'subject-edits' : 'subject-drafts'}/${id}`
    const proposal = { ...goalProposal(id), proposal_revision: 2 }
    const pending = { proposals: [proposal], pending_proposals: [proposal], latest_proposal: proposal }
    const server = createBuilderServer(edit ? { edit: makeEditState(pending) } : { draft: makeDraftState(pending) })
    const originalFetch = server.fetch
    const decisions: unknown[] = []
    let starts = 0
    const status = decision === 'accept' ? 'accepted' : decision === 'decline' ? 'declined' : 'changes_requested'
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith(`${root}/proposals/prop-1/decision`)) {
        decisions.push(JSON.parse(String(init?.body)))
        const current = (edit ? server.edit : server.draft)!
        const committed = {
          ...current, proposals: [{ ...proposal, status }], pending_proposals: [],
          latest_proposal: null, continuation: { proposal_id: 'prop-1' },
        } as typeof current
        if (edit) server.edit = committed as SubjectEditState
        else server.draft = committed
        return json(committed)
      }
      if (url.endsWith(`${root}/continuations/prop-1`)) {
        starts += 1
        if (reload && starts === 1) return createChunkedSseResponse([])
        const current = (edit ? server.edit : server.draft)!
        const messages = [...current.messages, message(id, 'continued', 'assistant', 'Continued the objective.', 2)]
        const finished = { ...current, messages, conversation: messages, continuation: null }
        if (edit) server.edit = finished as SubjectEditState
        else server.draft = finished
        return createChunkedSseResponse([sseEvent('final', finished), sseEvent('done', {})])
      }
      return originalFetch(input, init)
    })
    window.location.hash = edit ? '#/subjects/algo/edit/edit-1' : '#/subjects/new/draft-1'
    const user = userEvent.setup()
    const app = render(<App />)
    const card = await screen.findByTestId('subject-draft-proposal-card')
    if (decision !== 'accept') {
      await user.type(within(card).getByLabelText('Feedback (optional)'), 'Focus on graph search.')
    }
    const action = decision === 'accept' ? /approve and accept/i
      : decision === 'decline' ? /decline proposal/i : /^request changes$/i
    await user.dblClick(within(card).getByRole('button', { name: action }))
    if (reload) {
      expect(await screen.findByRole('button', { name: 'Resume Builder' })).toBeInTheDocument()
      app.unmount()
      render(<App />)
    }
    expect(await screen.findByText('Continued the objective.')).toBeInTheDocument()
    if (decision === 'request_changes') {
      const resolved = await screen.findByTestId('subject-draft-proposal-card')
      expect(resolved).toHaveAttribute('data-proposal-status', 'changes_requested')
      expect(resolved).toHaveTextContent('Changes requested')
      expect(resolved).toHaveTextContent('Decision recorded · revision requested')
    }
    expect(decisions).toEqual([expect.objectContaining({
      decision, revision: 1, proposal_revision: 2, feedback: decision === 'accept' ? '' : 'Focus on graph search.',
    })])
    expect(starts).toBe(reload ? 2 : 1)
    expect(server.requests.filter((item) => item.path.endsWith('/messages'))).toEqual([])
  })

  it.each(['create', 'edit'] as const)(
    'keeps revision-bound %s pending cards on Request changes and Regenerate with growing feedback',
    async (mode) => {
      const editing = mode === 'edit'
      const draftId = editing ? 'edit-1' : 'draft-1'
      const proposal = { ...goalProposal(draftId), proposal_revision: 2 }
      const pending = { proposals: [proposal], pending_proposals: [proposal], latest_proposal: proposal }
      const server = createBuilderServer(
        editing ? { edit: makeEditState(pending) } : { draft: makeDraftState(pending) },
      )
      vi.stubGlobal('fetch', server.fetch)
      window.location.hash = editing ? '#/subjects/algo/edit/edit-1' : '#/subjects/new/draft-1'
      const user = userEvent.setup()
      render(<App />)

      const card = await screen.findByTestId('subject-draft-proposal-card')
      const feedback = within(card).getByLabelText('Feedback (optional)')
      expect(feedback.tagName).toBe('TEXTAREA')
      expect(feedback).toHaveAttribute('maxLength', '4000')
      expect(feedback).toHaveAttribute('style', expect.stringContaining('max-height'))
      Object.defineProperty(feedback, 'scrollHeight', { configurable: true, value: 320 })
      await user.type(feedback, 'Focus on graph search.')
      expect(feedback.style.height).toBe('160px')
      expect(feedback.style.overflowY).toBe('auto')

      const decline = within(card).getByRole('button', { name: 'Decline proposal' })
      const requestChanges = within(card).getByRole('button', { name: 'Request changes' })
      const regenerate = within(card).getByRole('button', { name: 'Regenerate proposal' })
      const accept = within(card).getByRole('button', { name: /approve and accept/i })
      expect(decline.compareDocumentPosition(requestChanges) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
      expect(requestChanges.compareDocumentPosition(regenerate) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
      expect(regenerate.compareDocumentPosition(accept) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
      expect(requestChanges).toBeEnabled()
      if (editing) {
        expect(regenerate).toBeDisabled()
      } else {
        expect(regenerate).toBeEnabled()
        await user.click(regenerate)
        await waitFor(() =>
          expect(
            server.requests.some(
              (request) =>
                request.method === 'POST' &&
                request.path === '/api/subject-drafts/draft-1/messages' &&
                /regenerate/i.test(String(request.body?.message ?? '')),
            ),
          ).toBe(true),
        )
      }
    },
  )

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
    await user.click(within(dialog).getByRole('button', { name: /open ai builder/i }))

    await waitFor(() => expect(window.location.hash).toBe('#/subjects/new/draft-1'))
    await screen.findByTestId('subject-draft-workspace')
    expect(screen.getByTestId('subject-builder-page')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /new subject/i })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'What do you want to learn?' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /leave new subject/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /create subject/i })).toBeEnabled()
    expect(
      server.requests.filter(
        (request) => request.method === 'POST' && request.path === '/api/subject-drafts',
      ),
    ).toHaveLength(1)
    expect(
      server.requests.some((request) => request.path === '/api/subject-drafts/stream'),
    ).toBe(false)
    expect(
      server.requests.some((request) => request.path === '/api/subject-drafts/draft-1/messages'),
    ).toBe(false)

    await user.type(screen.getByLabelText('Message Subject Builder'), 'Learn Python for backend work')
    await user.click(screen.getByRole('button', { name: 'Send message' }))

    const userMessage = await screen.findByTestId('subject-draft-message-user')
    expect(userMessage).toHaveTextContent('Learn Python for backend work')
    const userBubble = userMessage.querySelector('[data-chat-bubble="user"]')
    expect(userBubble).not.toBeNull()
    expect(userBubble?.className).toContain('max-w-[82%]')
    expect(userBubble?.className).toContain('bg-primary-solid')
    expect(userBubble?.className).toContain('rounded-[18px_18px_6px_18px]')

    const assistant = await screen.findByTestId('subject-draft-message-assistant')
    expect(assistant).toHaveTextContent('Here is my proposed change.')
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
    expect(
      screen.getByText('One proposal is active at a time. Nothing becomes a live Subject until Create Subject.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Subject Builder chat' })).toBeInTheDocument()

    // Reload restores the same draft and chronological chat without starting another stream.
    unmount()
    render(<App />)
    expect(await screen.findByText('Learn Python for backend work')).toBeInTheDocument()
    expect(screen.getByTestId('subject-builder-page')).toBeInTheDocument()
    expect(screen.getByText('Here is my proposed change.')).toBeInTheDocument()
    expect(screen.getByTestId('subject-draft-proposal-card')).toBeInTheDocument()
    expect(server.streamRequested).toBe(0)
    expect(
      server.requests.filter(
        (request) =>
          request.method === 'POST' &&
          request.path === '/api/subject-drafts/draft-1/messages',
      ),
    ).toHaveLength(1)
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

  it.each(['create', 'edit'] as const)('shows current %s milestones through streaming and navigation', async (mode) => {
    const editing = mode === 'edit'
    const draftId = editing ? 'edit-1' : 'draft-1'
    const route = editing ? '#/subjects/algo/edit/edit-1' : '#/subjects/new/draft-1'
    const objective = 'Plan the next learning goal'
    const empty = { messages: [], conversation: [], proposals: [], pending_proposals: [], latest_proposal: null }
    const baseline = makeDraftState(empty)
    const baseEdit = makeEditState(empty)
    const server = createBuilderServer({ draft: baseline, edit: baseEdit })
    let stream: ReturnType<typeof createControlledSseResponse> | undefined
    vi.stubGlobal('fetch', async (input: string, init?: RequestInit) => {
      const path = new URL(input, 'http://localhost').pathname
      if (init?.method === 'POST' && path.endsWith(`/${draftId}/messages`)) {
        stream = createControlledSseResponse(init.signal ?? undefined)
        return stream.response
      }
      return server.fetch(input, init)
    })
    const progress = {
      schema_version: 1 as const,
      owner: { kind: 'builder' as const, run_id: 'run-1', draft_id: draftId, subject_id: editing ? 'algo' : null, session_id: null, turn_id: 'msg-1' },
      objective,
      revision: 2,
      tasks: [{
        id: 'proposal', order: 0, label: 'Prepare a draft recommendation',
        status: 'in_progress' as const, reason: null, required: true, depends_on: [],
      }],
    }
    window.location.hash = route
    const user = userEvent.setup()
    render(<App />)
    await user.type(await screen.findByLabelText('Message Subject Builder'), objective)
    await user.click(screen.getByRole('button', { name: 'Send message' }))
    await waitFor(() => expect(stream).toBeDefined())
    stream!.push(sseEvent('progress', {
      ...progress, owner: { ...progress.owner, draft_id: 'another-draft' }, revision: 99, objective: 'Foreign objective',
    }))
    stream!.push(sseEvent('progress', progress))
    const region = await screen.findByRole('region', { name: 'Builder progress' })
    expect(within(region).getByText(objective)).toBeVisible()
    expect(within(region).getByText('In progress')).toBeVisible()

    const completed = {
      ...progress, revision: 3, tasks: [{ ...progress.tasks[0], status: 'completed' as const }],
    }
    server.draft = { ...baseline, progress: completed }
    server.edit = { ...baseEdit, progress: completed }
    stream!.push(sseEvent('progress', completed))
    stream!.push(sseEvent('progress', progress))
    stream!.push(sseEvent('final', editing ? server.edit : server.draft))
    stream!.push(sseEvent('done', {}))
    stream!.close()
    expect(await within(region).findByText('1 of 1 required milestones completed')).toBeVisible()
    expect(screen.queryByText('Foreign objective')).not.toBeInTheDocument()

    await act(async () => { window.location.hash = '#/' })
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Builder progress' })).not.toBeInTheDocument())
    await act(async () => { window.location.hash = route })
    const restored = await screen.findByRole('region', { name: 'Builder progress' })
    expect(within(restored).getByText(objective)).toBeVisible()
    expect(within(restored).getByText('Completed')).toBeVisible()
  })

  it('centers the blocked-create grounding warning inside the shared chat column', async () => {
    const server = createBuilderServer({
      draft: makeDraftState({
        grounding_ready: false,
        search_primary_ok: false,
        unmet_requirements: [
          {
            code: 'KEYED_SEARCH_REQUIRED',
            requirement: 'keyed_search',
            message:
              'Keyed search must succeed for the latest scope before creating the Subject.',
            reasons: ['keyed_search_not_succeeded'],
          },
        ],
      }),
    })
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    const alert = await screen.findByTestId('subject-draft-grounding-blocked')
    expect(screen.getByTestId('subject-draft-conversation').contains(alert)).toBe(true)
    const column = screen.getByTestId('subject-builder-chat-column')
    expect(column.contains(alert)).toBe(true)
    expect(column.className).toContain('max-w-[768px]')
    expect(column.className).toContain('mx-auto')
    expect(screen.getByRole('button', { name: /create subject/i })).toBeDisabled()
  })

  it('keeps the grounded block for a manually staged draft without conversation activity', async () => {
    const doc = draftDoc()
    doc.subject.id = 'python-prep'
    doc.subject.title = 'Python Prep'
    const server = createBuilderServer({
      draft: makeDraftState({
        draft: doc,
        subject: doc.subject,
        messages: [],
        conversation: [],
        proposals: [],
        pending_proposals: [],
        latest_proposal: null,
        grounding_ready: false,
        search_primary_ok: false,
        read_sources: [],
        search_sources: [],
        unmet_requirements: [
          {
            code: 'KEYED_SEARCH_REQUIRED',
            requirement: 'keyed_search',
            reasons: ['keyed_search_not_succeeded'],
            message: 'AI creation requires a successful keyed web search.',
          },
          {
            code: 'READ_SOURCE_REQUIRED',
            requirement: 'read_source',
            reasons: ['no_read_sources', 'grounding_not_ready'],
            message: 'No successfully read source material is stored.',
          },
        ],
      }),
    })
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    const alert = await screen.findByTestId('subject-draft-grounding-blocked')
    expect(alert).toHaveTextContent(/Keyed search grounding required|Fresh keyed search required/i)
    expect(screen.getByRole('button', { name: /retry research/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /create subject/i })).toBeDisabled()
    expect(screen.queryByText('Ready to start')).not.toBeInTheDocument()
  })

  it('keeps shared builder headers shrinkable on one row with the Debug action', async () => {
    const server = createBuilderServer({
      draft: makeDraftState(),
      edit: makeEditState(),
      debugMode: true,
    })
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/new/draft-1'
    const { unmount } = render(<App />)

    const createHeader = await screen.findByTestId('subject-builder-header')
    expect(
      within(createHeader).getByRole('button', { name: 'Open builder debug inspector' }),
    ).toBeInTheDocument()
    const createLeading = createHeader.children[0] as HTMLElement
    expect(createLeading.className).toContain('min-w-0')
    expect(createLeading.className).not.toContain('min-w-[max-content]')

    unmount()
    window.location.hash = '#/subjects/algo/edit/edit-1'
    render(<App />)
    const editHeader = await screen.findByTestId('subject-edit-header')
    expect(
      within(editHeader).getByRole('button', { name: 'Open builder debug inspector' }),
    ).toBeInTheDocument()
    const editLeading = editHeader.children[0] as HTMLElement
    expect(editLeading.className).toContain('min-w-0')
    expect(editLeading.className).not.toContain('min-w-[max-content]')
  })

  it('restores the current proposal after a Create conflict and shows the verified result after reload', async () => {
    const user = userEvent.setup()
    const ready = makeDraftState({ proposals: [], pending_proposals: [], latest_proposal: null })
    const server = createBuilderServer({ draft: ready })
    const createRequests: unknown[] = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith('/draft-1/create')) {
        createRequests.push(JSON.parse(String(init?.body)))
        if (createRequests.length === 1) {
          server.draft = makeDraftState({ revision: 2 })
          return json({
            detail: 'The Subject Draft changed. Review it before creating the Subject.',
            error: { code: 'DRAFT_REVISION_CONFLICT' },
          }, 409)
        }
        server.draft = {
          ...ready, revision: 3, status: 'created', created_subject_id: 'python-prep',
          conclusion: 'Created Python Prep with 1 topic and 1 subtopic.',
        }
        return json({ subject: { ...SUBJECT, id: 'python-prep' }, draft: server.draft }, 201)
      }
      return server.fetch(input, init)
    })
    window.location.hash = '#/subjects/new/draft-1'
    const view = render(<App />)
    const create = () => within(screen.getByTestId('subject-builder-header')).getByRole(
      'button', { name: 'Create Subject' },
    )
    await screen.findByTestId('subject-builder-header')
    await waitFor(() => expect(create()).toBeEnabled())
    expect(createRequests).toHaveLength(0)
    await user.click(create())
    await screen.findByTestId('subject-draft-proposal-card')
    expect(create()).toBeDisabled()
    expect(createRequests).toEqual([{ revision: 1 }])
    await user.click(screen.getByRole('button', { name: /^Decline proposal$/i }))
    await waitFor(() => expect(create()).toBeEnabled())
    await user.click(create())
    expect(await screen.findByText('Created Python Prep with 1 topic and 1 subtopic.')).toBeVisible()
    expect(createRequests).toEqual([{ revision: 1 }, { revision: 2 }])
    view.unmount()
    render(<App />)
    expect(await screen.findByText('Created Python Prep with 1 topic and 1 subtopic.')).toBeVisible()
    expect(createRequests).toHaveLength(2)
  })

  it('disables Apply changes with an accessible reason when the staged edit cannot be applied', async () => {
    const server = createBuilderServer({
      edit: makeEditState({
        proposals: [],
        pending_proposals: [],
        latest_proposal: null,
        messages: [],
        conversation: [],
        diff: {
          changes: [
            {
              kind: 'subject',
              action: 'updated',
              path: 'subject.description',
              label: 'Description',
              before: 'Old description',
              after: 'Graph algorithms',
            },
          ],
          has_changes: true,
          counts: { subject: 1 },
        },
        has_changes: true,
        can_apply: false,
        grounding_ready: false,
        search_primary_ok: false,
      }),
    })
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algo/edit/edit-1'
    render(<App />)

    const applyButton = await screen.findByRole('button', { name: /apply changes/i })
    expect(applyButton).toBeDisabled()
    expect(applyButton).toHaveAttribute('aria-describedby', 'subject-edit-apply-reason')
    expect(
      screen.getByText('Review the staged changes before applying.'),
    ).toBeInTheDocument()
    await user.click(applyButton)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('streams live Builder trace, renders archived reasoning/tool/usage footer, and restores it on New Subject reload', async () => {
    const baseDraft = makeDraftState({
      messages: [],
      conversation: [],
      proposals: [],
      pending_proposals: [],
      latest_proposal: null,
      read_sources: [],
      search_sources: [],
    })
    const server = createBuilderServer({ draft: baseDraft })
    const baseFetch = server.fetch
    const refs: { push?: (text: string) => void; close?: () => void } = {}
    let streamRequests = 0
    const streamedDraft: SubjectDraftState = {
      ...baseDraft,
      messages: [
        message('draft-1', 'msg-u-stream', 'user', 'Plan my Python goal', 0),
        {
          ...message('draft-1', 'msg-a-stream', 'assistant', 'Goal drafted.', 1),
          metadata: builderTraceMetadata(),
        },
      ],
      conversation: [],
    }
    streamedDraft.conversation = streamedDraft.messages
    server.fetch = async (input, init) => {
      const rawUrl =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method || 'GET').toUpperCase()
      if (parsed.pathname === '/api/subject-drafts/draft-1/messages' && method === 'POST') {
        streamRequests += 1
        server.draft = streamedDraft
        const controlled = createControlledSseResponse(init?.signal ?? undefined)
        refs.push = controlled.push
        refs.close = controlled.close
        return controlled.response
      }
      return baseFetch(input, init)
    }
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/new/draft-1'
    const user = userEvent.setup()
    const { unmount } = render(<App />)

    const composer = await screen.findByLabelText('Message Subject Builder')
    await user.type(composer, 'Plan my Python goal')
    await user.click(screen.getByRole('button', { name: 'Send message' }))
    await waitFor(() => expect(refs.push).toBeDefined())

    refs.push!(
      sseEvent('stage', {
        stage: 'research_sources',
        label: 'Researching Grounded Sources',
        status: 'running',
        detail: 'Searching for source material...',
        timestamp: '2026-01-01T00:00:01Z',
        thread_id: 'draft-1',
      }),
    )
    refs.push!(sseEvent('thinking', { text: 'Reasoning about the next change.', thread_id: 'draft-1' }))
    refs.push!(
      sseEvent('tool:start', {
        call_id: 'call-1',
        name: 'search_web',
        input: { query: 'Python backend' },
        thread_id: 'draft-1',
      }),
    )
    const liveCard = await screen.findByTestId('live-progress-card')
    expect(liveCard).toHaveTextContent('Researching Grounded Sources')
    expect(within(liveCard).getByTestId('thinking-line')).toHaveTextContent(
      'Reasoning about the next change.',
    )
    expect(within(liveCard).getByTestId('tool-line-search_web')).toHaveTextContent('search_web')

    refs.push!(
      sseEvent('tool:end', {
        call_id: 'call-1',
        name: 'search_web',
        output: { result_count: 1 },
        status: 'ok',
        thread_id: 'draft-1',
      }),
    )
    refs.push!(
      sseEvent('stage', {
        stage: 'draft_section',
        label: 'Drafting Draft Section',
        status: 'done',
        detail: 'Proposed update to goal.',
        timestamp: '2026-01-01T00:00:02Z',
        thread_id: 'draft-1',
      }),
    )
    refs.push!(sseEvent('token', { text: 'Goal drafted.', thread_id: 'draft-1' }))
    refs.push!(
      sseEvent('final', {
        ...streamedDraft,
        assistant_message: 'Goal drafted.',
        proposal: null,
        usage: streamedDraft.messages[1].metadata?.usage,
      }),
    )
    refs.push!(
      sseEvent('done', {
        thread_id: 'draft-1',
        draft_id: 'draft-1',
        interrupted: false,
        aborted: false,
        created_subject_id: null,
      }),
    )
    refs.close?.()

    await waitFor(() => expect(screen.queryByTestId('live-progress-card')).not.toBeInTheDocument())
    await screen.findByText('Goal drafted.')
    assertBuilderArchiveAndUsage()
    expect(screen.getByTestId('subject-draft-message-assistant')).toHaveTextContent(
      'Subject Builder',
    )

    unmount()
    render(<App />)
    expect(await screen.findByText('Goal drafted.')).toBeInTheDocument()
    assertBuilderArchiveAndUsage()
    expect(streamRequests).toBe(1)
  })

  it('renders the same live and archived Builder trace and usage footer in Edit Subject after reload', async () => {
    const baseEdit = makeEditState({
      messages: [],
      conversation: [],
      proposals: [],
      pending_proposals: [],
      latest_proposal: null,
      read_sources: [],
      search_sources: [],
    })
    const server = createBuilderServer({ edit: baseEdit })
    const baseFetch = server.fetch
    const refs: { push?: (text: string) => void; close?: () => void } = {}
    const streamedEdit: SubjectEditState = {
      ...baseEdit,
      messages: [
        message('edit-1', 'edit-u-stream', 'user', 'Rename it', 0),
        {
          ...message('edit-1', 'edit-a-stream', 'assistant', 'Updated proposal.', 1),
          metadata: builderTraceMetadata(),
        },
      ],
      conversation: [],
    }
    streamedEdit.conversation = streamedEdit.messages
    server.fetch = async (input, init) => {
      const rawUrl =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method || 'GET').toUpperCase()
      if (parsed.pathname === '/api/subject-edits/edit-1/messages' && method === 'POST') {
        server.edit = streamedEdit
        const controlled = createControlledSseResponse(init?.signal ?? undefined)
        refs.push = controlled.push
        refs.close = controlled.close
        return controlled.response
      }
      return baseFetch(input, init)
    }
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/algo/edit/edit-1'
    const user = userEvent.setup()
    const { unmount } = render(<App />)

    const composer = await screen.findByLabelText('Message Subject Builder')
    await user.type(composer, 'Rename it')
    await user.click(screen.getByRole('button', { name: 'Send message' }))
    await waitFor(() => expect(refs.push).toBeDefined())

    refs.push!(sseEvent('thinking', { text: 'Reasoning about the next change.', thread_id: 'edit-1' }))
    refs.push!(
      sseEvent('tool:start', {
        call_id: 'call-1',
        name: 'search_web',
        input: { query: 'Python backend' },
        thread_id: 'edit-1',
      }),
    )
    const liveCard = await screen.findByTestId('live-progress-card')
    expect(within(liveCard).getByTestId('thinking-line')).toHaveTextContent(
      'Reasoning about the next change.',
    )
    expect(within(liveCard).getByTestId('tool-line-search_web')).toHaveTextContent('running')

    refs.push!(
      sseEvent('tool:end', {
        call_id: 'call-1',
        name: 'search_web',
        output: { result_count: 1 },
        status: 'ok',
        thread_id: 'edit-1',
      }),
    )
    refs.push!(sseEvent('token', { text: 'Updated proposal.', thread_id: 'edit-1' }))
    refs.push!(
      sseEvent('final', {
        ...streamedEdit,
        assistant_message: 'Updated proposal.',
        proposal: null,
      }),
    )
    refs.push!(
      sseEvent('done', {
        thread_id: 'edit-1',
        draft_id: 'edit-1',
        interrupted: false,
        aborted: false,
        created_subject_id: null,
      }),
    )
    refs.close?.()

    await waitFor(() => expect(screen.queryByTestId('live-progress-card')).not.toBeInTheDocument())
    await screen.findByText('Updated proposal.')
    assertBuilderArchiveAndUsage()

    unmount()
    render(<App />)
    expect(await screen.findByText('Updated proposal.')).toBeInTheDocument()
    assertBuilderArchiveAndUsage()
  })

  it('closes a failed Builder stream cleanly without leaving an active trace or usage footer', async () => {
    const baseDraft = makeDraftState({
      messages: [],
      conversation: [],
      proposals: [],
      pending_proposals: [],
      latest_proposal: null,
      read_sources: [],
      search_sources: [],
    })
    const server = createBuilderServer({ draft: baseDraft })
    const baseFetch = server.fetch
    server.fetch = async (input, init) => {
      const rawUrl =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method || 'GET').toUpperCase()
      if (parsed.pathname === '/api/subject-drafts/draft-1/messages' && method === 'POST') {
        return createChunkedSseResponse([
          sseEvent('stage', {
            stage: 'builder',
            label: 'Subject Builder',
            status: 'running',
            timestamp: '2026-01-01T00:00:01Z',
            thread_id: 'draft-1',
          }),
          sseEvent('thinking', { text: 'Halfway thought', thread_id: 'draft-1' }),
          sseEvent('error', {
            code: 'STREAM_ERROR',
            message: 'Builder failed.',
            detail: 'Builder failed.',
          }),
          sseEvent('done', {
            thread_id: 'draft-1',
            draft_id: 'draft-1',
            interrupted: false,
            aborted: true,
            created_subject_id: null,
          }),
        ])
      }
      return baseFetch(input, init)
    }
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/new/draft-1'
    const user = userEvent.setup()
    render(<App />)

    const composer = await screen.findByLabelText('Message Subject Builder')
    await user.type(composer, 'Trigger failure')
    await user.click(screen.getByRole('button', { name: 'Send message' }))

    expect(await screen.findByText('Builder failed.')).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByTestId('live-progress-card')).not.toBeInTheDocument())
    expect(screen.queryByTestId('agent-steps-history')).not.toBeInTheDocument()
    expect(screen.queryByTestId('usage-footer')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Message Subject Builder')).toBeEnabled()
    expect(screen.queryByText('Trigger failure')).not.toBeInTheDocument()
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

  it('renders the Action chain timeline with ordered nested events, structured details, truncation/redaction, and debug-off history', async () => {
    const detail = actionChainDetail()
    const skeleton = actionChainDetail({
      runId: 'brun-create-skeleton',
      skeleton: true,
    })
    const server = createBuilderServer({
      draft: makeDraftState(),
      debugMode: true,
      debugRuns: [skeleton.run, detail.run],
      debugDetails: {
        [skeleton.run.run_id]: skeleton,
        [detail.run.run_id]: detail,
      },
    })
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/new/draft-1'
    const { unmount } = render(<App />)

    await screen.findByText('Great starting point.')
    await user.click(
      await screen.findByRole('button', { name: 'Open builder debug inspector' }),
    )
    const inspector = await screen.findByTestId('builder-debug-inspector')
    const runSelect = await within(inspector).findByLabelText('Select builder run')
    await waitFor(() => expect(runSelect).toHaveValue('brun-create-chain'))
    await user.click(within(inspector).getByRole('tab', { name: 'Action chain' }))

    const panel = await within(inspector).findByTestId('builder-action-chain')
    expect(within(panel).getByTestId('builder-action-run-status')).toHaveTextContent(
      'completed',
    )
    expect(panel).toHaveTextContent('#1')
    const events = within(panel).getAllByTestId('builder-action-event')
    expect(events).toHaveLength(8)
    expect(events.map((item) => item.getAttribute('data-seq'))).toEqual([
      '1',
      '2',
      '3',
      '4',
      '5',
      '6',
      '7',
      '8',
    ])
    expect(events.map((item) => item.getAttribute('data-kind'))).toEqual([
      'user_message',
      'graph_node',
      'tool',
      'tool',
      'llm_attempt',
      'validation',
      'proposal_saved',
      'run_end',
    ])
    for (const item of events) {
      expect(item.tagName).toBe('DETAILS')
      expect(item).not.toHaveAttribute('open')
    }

    const node = events[1]
    const nodeItem = node.closest('li')
    const firstChild = events[2]
    expect(nodeItem).not.toBeNull()
    expect(nodeItem?.contains(firstChild)).toBe(true)
    expect(node).toHaveAttribute('data-depth', '0')
    expect(firstChild).toHaveAttribute('data-depth', '1')
    expect(firstChild).toHaveAttribute('data-parent-id', node.getAttribute('data-id'))

    const expand = async (element: HTMLElement) => {
      await user.click(within(element).getByTestId('builder-action-event-summary'))
      await waitFor(() => expect(element).toHaveAttribute('open'))
    }

    await expand(events[0])
    expect(
      within(events[0]).getByTestId('builder-action-event-input'),
    ).toHaveTextContent('ACTION_LEARNER_MARKER')
    const userAction = within(events[0]).getByTestId('builder-action-event-action')
    expect(userAction).toHaveTextContent('send')
    expect(userAction).toHaveTextContent('/docs/notes.md')
    await user.click(within(events[0]).getByTestId('builder-action-event-summary'))
    await waitFor(() => expect(events[0]).not.toHaveAttribute('open'))

    await expand(node)
    expect(
      within(node).getByTestId('builder-action-event-input'),
    ).toHaveTextContent('ACTION_LEARNER_MARKER')
    expect(
      within(node).getByTestId('builder-action-event-output'),
    ).toHaveTextContent('NODE_OUTPUT_MARKER')

    const research = events[2]
    await expand(research)
    const researchOutput = within(research).getByTestId('builder-action-event-output')
    expect(within(research).getByTestId('builder-action-event-input')).toHaveTextContent(
      'ACTION_LEARNER_MARKER',
    )
    expect(researchOutput).toHaveTextContent('ACTION_SEARCH_QUERY_MARKER')
    expect(researchOutput).toHaveTextContent('ACTION_SEARCH_ERROR_MARKER')
    expect(researchOutput).toHaveTextContent('ACTION_READ_EXCERPT_MARKER')
    expect(researchOutput).toHaveTextContent('[REDACTED]')
    expect(
      within(research).getByTestId('builder-action-event-action'),
    ).toHaveTextContent('research_sources')
    expect(
      within(research).getByTestId('builder-action-event-redacted'),
    ).toHaveTextContent(/redacted/i)
    expect(research).not.toHaveTextContent('sk-test')

    const searchError = events[3]
    await expand(searchError)
    expect(searchError).toHaveTextContent('search')
    expect(
      within(searchError).getByTestId('builder-action-event-output'),
    ).toHaveTextContent('ACTION_TOOL_ERROR_MARKER')

    const llm = events[4]
    await expand(llm)
    const llmInput = within(llm).getByTestId('builder-action-event-input')
    expect(llmInput).toHaveTextContent('ACTION_SYSTEM_MARKER')
    expect(llmInput).toHaveTextContent('ACTION_PROMPT_LEARNER_MARKER')
    const llmOutput = within(llm).getByTestId('builder-action-event-output')
    expect(llmOutput).toHaveTextContent('ACTION_RAW_REPLY_MARKER')
    expect(llmOutput).toHaveTextContent('ACTION_REASONING_MARKER')
    expect(llmOutput).toHaveTextContent('ACTION_REPLY_MARKER')
    expect(llmOutput).toHaveTextContent('ACTION_LLM_VALIDATION_MARKER')
    expect(llmOutput).toHaveTextContent('ACTION_PROPOSAL_SUMMARY_MARKER')
    expect(llmOutput).toHaveTextContent('input_tokens')
    expect(llmOutput).toHaveTextContent('retry_validation_feedback')
    expect(
      within(llm).getByTestId('builder-action-event-truncated'),
    ).toHaveTextContent(/output/i)

    const validation = events[5]
    await expand(validation)
    expect(
      within(validation).getByTestId('builder-action-event-output'),
    ).toHaveTextContent('ACTION_VALIDATION_ERROR_MARKER')

    const saved = events[6]
    await expand(saved)
    expect(
      within(saved).getByTestId('builder-action-event-output'),
    ).toHaveTextContent('ACTION_SAVED_PROPOSAL_MARKER')

    const end = events[7]
    await expand(end)
    expect(
      within(end).getByTestId('builder-action-event-output'),
    ).toHaveTextContent('completed')

    // Older Debug-off run keeps skeleton metadata and an explicit not-captured state.
    await user.selectOptions(runSelect, 'brun-create-skeleton')
    await waitFor(() =>
      expect(within(inspector).getAllByTestId('builder-action-event')).toHaveLength(3),
    )
    const skeletonPanel = await within(inspector).findByTestId('builder-action-chain')
    const skeletonEvents = within(skeletonPanel).getAllByTestId('builder-action-event')
    expect(within(skeletonPanel).getByTestId('builder-action-run-status')).toHaveTextContent(
      'completed',
    )
    await expand(skeletonEvents[0])
    expect(
      within(skeletonEvents[0]).getByTestId('builder-action-event-not-captured'),
    ).toHaveTextContent('payload not captured — Debug Mode was off')
    expect(
      within(skeletonEvents[0]).queryByTestId('builder-action-event-input'),
    ).not.toBeInTheDocument()
    await expand(skeletonEvents[1])
    expect(skeletonEvents[1]).toHaveTextContent('SKELETON_CODE_MARKER')

    // Refreshing keeps the manually selected older run and reloads its detail.
    await user.click(within(inspector).getByRole('button', { name: 'Refresh inspector data' }))
    await waitFor(() => expect(runSelect).toHaveValue('brun-create-skeleton'))
    await waitFor(() =>
      expect(within(inspector).getAllByTestId('builder-action-event')).toHaveLength(3),
    )
    expect(within(inspector).getByTestId('builder-action-run-status')).toHaveTextContent(
      'completed',
    )
    expect(
      server.requests.some(
        (request) =>
          request.method === 'GET' &&
          request.path === '/api/subject-drafts/draft-1/debug/runs/brun-create-skeleton',
      ),
    ).toBe(true)

    // Reloading the app restores the persisted run history and newest-run default.
    unmount()
    render(<App />)
    await screen.findByText('Great starting point.')
    await user.click(
      await screen.findByRole('button', { name: 'Open builder debug inspector' }),
    )
    const reloadedInspector = await screen.findByTestId('builder-debug-inspector')
    const reloadedSelect = await within(reloadedInspector).findByLabelText(
      'Select builder run',
    )
    await waitFor(() => expect(reloadedSelect).toHaveValue('brun-create-chain'))
    await user.click(within(reloadedInspector).getByRole('tab', { name: 'Action chain' }))
    await waitFor(() =>
      expect(within(reloadedInspector).getAllByTestId('builder-action-event')).toHaveLength(8),
    )
    expect(
      within(reloadedInspector).getByTestId('builder-action-run-status'),
    ).toHaveTextContent('completed')
  })

  it('shares the Action chain timeline in Edit Subject and closes failed and aborted runs with partial trace', async () => {
    const completed = actionChainDetail({ mode: 'edit' })
    const failed = actionChainDetail({
      mode: 'edit',
      runId: 'brun-edit-failed',
      status: 'failed',
    })
    const aborted = actionChainDetail({
      mode: 'edit',
      runId: 'brun-edit-aborted',
      status: 'aborted',
    })
    const server = createBuilderServer({
      edit: makeEditState(),
      debugMode: true,
      debugRuns: [completed.run, failed.run, aborted.run],
      debugDetails: {
        [completed.run.run_id]: completed,
        [failed.run.run_id]: failed,
        [aborted.run.run_id]: aborted,
      },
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
    const runSelect = await within(inspector).findByLabelText('Select builder run')
    await waitFor(() => expect(runSelect).toHaveValue('brun-edit-aborted'))
    await user.click(within(inspector).getByRole('tab', { name: 'Action chain' }))

    const panel = await within(inspector).findByTestId('builder-action-chain')
    expect(within(panel).getByTestId('builder-action-run-status')).toHaveTextContent(
      'aborted',
    )
    expect(within(panel).getByTestId('builder-action-run-closing')).toHaveTextContent(
      'Closed by run_end as aborted',
    )
    expect(within(panel).getByTestId('builder-action-run-flags')).toHaveTextContent(
      'aborted',
    )
    const abortedEvents = within(panel).getAllByTestId('builder-action-event')
    expect(abortedEvents).toHaveLength(8)
    expect(abortedEvents[0]).toHaveAttribute('data-kind', 'user_message')
    const abortedEnd = abortedEvents.at(-1)!
    expect(abortedEnd).toHaveAttribute('data-kind', 'run_end')
    expect(abortedEnd).toHaveAttribute('data-status', 'aborted')
    await user.click(within(abortedEnd).getByTestId('builder-action-event-summary'))
    expect(within(abortedEnd).getByTestId('builder-action-event-output')).toHaveTextContent(
      'aborted',
    )

    await user.selectOptions(runSelect, 'brun-edit-failed')
    await waitFor(() =>
      expect(
        within(inspector).getByTestId('builder-action-run-status'),
      ).toHaveTextContent('failed'),
    )
    const failedPanel = await within(inspector).findByTestId('builder-action-chain')
    expect(within(failedPanel).getByTestId('builder-action-run-closing')).toHaveTextContent(
      'Closed by run_end as failed',
    )
    expect(within(failedPanel).getByTestId('builder-action-run-error')).toHaveTextContent(
      'ACTION_RUN_ERROR_MARKER',
    )
    const failedEvents = within(failedPanel).getAllByTestId('builder-action-event')
    expect(failedEvents).toHaveLength(9)
    expect(failedEvents[0]).toHaveTextContent('send')
    const failedError = failedEvents.find(
      (item) => item.getAttribute('data-kind') === 'error',
    )!
    expect(failedError).toBeInTheDocument()
    await user.click(within(failedError).getByTestId('builder-action-event-summary'))
    expect(within(failedError).getByTestId('builder-action-event-error')).toHaveTextContent(
      'ACTION_RUN_ERROR_MARKER',
    )
    const failedEnd = failedEvents.at(-1)!
    expect(failedEnd).toHaveAttribute('data-status', 'error')
    await user.click(within(failedEnd).getByTestId('builder-action-event-summary'))
    expect(within(failedEnd).getByTestId('builder-action-event-output')).toHaveTextContent(
      'failed',
    )

    await user.selectOptions(runSelect, 'brun-edit-chain')
    await waitFor(() =>
      expect(within(inspector).getAllByTestId('builder-action-event')).toHaveLength(8),
    )
    const completedPanel = await within(inspector).findByTestId('builder-action-chain')
    expect(completedPanel).toHaveTextContent('edit · edit-1')
    expect(
      server.requests.some(
        (request) =>
          request.method === 'GET' &&
          request.path === '/api/subject-edits/edit-1/debug/runs/brun-edit-chain',
      ),
    ).toBe(true)
    expect(
      server.requests.some((request) =>
        request.path.includes('/api/subject-drafts/edit-1/debug'),
      ),
    ).toBe(false)
  })

  it('appends live debug frames with upsert and run closing semantics while preserving a manually selected older run', async () => {
    const old = actionChainDetail({ runId: 'brun-create-old', skeleton: true })
    const server = createBuilderServer({
      draft: makeDraftState(),
      debugMode: true,
      debugRuns: [old.run],
      debugDetails: { [old.run.run_id]: old },
    })
    const baseFetch = server.fetch
    const controlledStreams: ReturnType<typeof createControlledSseResponse>[] = []
    server.fetch = async (input, init) => {
      const rawUrl =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method || 'GET').toUpperCase()
      if (parsed.pathname === '/api/subject-drafts/draft-1/messages' && method === 'POST') {
        const stream = createControlledSseResponse(init?.signal ?? undefined)
        controlledStreams.push(stream)
        return stream.response
      }
      return baseFetch(input, init)
    }
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    await screen.findByText('Great starting point.')
    const composer = await screen.findByLabelText('Message Subject Builder')
    const sendButton = await screen.findByRole('button', { name: 'Send message' })
    await user.type(composer, 'First live turn')
    await user.click(sendButton)
    await waitFor(() => expect(controlledStreams).toHaveLength(1))
    const firstStream = controlledStreams[0]

    await user.click(
      await screen.findByRole('button', { name: 'Open builder debug inspector' }),
    )
    const inspector = await screen.findByTestId('builder-debug-inspector')
    const runSelect = await within(inspector).findByLabelText('Select builder run')
    await waitFor(() => expect(runSelect).toHaveValue('brun-create-old'))
    await user.click(within(inspector).getByRole('tab', { name: 'Action chain' }))
    await waitFor(() =>
      expect(within(inspector).getAllByTestId('builder-action-event')).toHaveLength(3),
    )

    const live1Prefix = 'brun-live-1'
    const live1User = debugEvent({
      id: 'live1-user',
      run_id: live1Prefix,
      seq: 1,
      kind: 'user_message',
      name: 'send',
      ts: '2026-01-01T00:00:10Z',
      input: {
        message: 'LIVE_ONE_MESSAGE',
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
      },
      action: {
        action: 'send',
        use_web_search: true,
        local_paths: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
      },
      metadata: {
        action: 'send',
        mode: 'create',
        record_id: 'draft-1',
        subject_id: null,
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
      },
    })
    const live1NodeRunning = debugEvent({
      id: 'live1-node',
      run_id: live1Prefix,
      seq: 2,
      kind: 'graph_node',
      name: 'builder_turn',
      status: 'running',
      duration_ms: null,
      ts: '2026-01-01T00:00:11Z',
      input: { draft_id: 'draft-1', message: 'LIVE_ONE_MESSAGE' },
      output: null,
      metadata: { node: 'builder_turn', stream_run_id: 'live-stream-1' },
    })
    const live1ToolRunning = debugEvent({
      id: 'live1-tool',
      run_id: live1Prefix,
      seq: 3,
      kind: 'tool',
      name: 'research',
      parent_id: 'live1-node',
      status: 'running',
      duration_ms: null,
      ts: '2026-01-01T00:00:12Z',
      input: { query_hint: 'LIVE_ONE_MESSAGE' },
      action: { operation: 'research', tool: 'research_sources' },
      output: null,
      metadata: { operation: 'research', tool_name: 'research_sources' },
    })

    await act(async () => {
      firstStream.push(sseEvent('debug', live1User))
      firstStream.push(sseEvent('debug', live1NodeRunning))
      firstStream.push(sseEvent('debug', live1ToolRunning))
    })
    await waitFor(() => expect(runSelect).toHaveValue('brun-live-1'))
    const runningPanel = await within(inspector).findByTestId('builder-action-chain')
    expect(within(runningPanel).getByTestId('builder-action-run-status')).toHaveTextContent(
      'running',
    )
    expect(within(runningPanel).getByTestId('builder-action-run-closing')).toHaveTextContent(
      /Run in progress/,
    )
    const runningEvents = within(runningPanel).getAllByTestId('builder-action-event')
    expect(runningEvents).toHaveLength(3)
    expect(runningEvents[1]).toHaveAttribute('data-status', 'running')
    expect(runningEvents[2]).toHaveAttribute('data-status', 'running')
    expect(runningEvents[2]).toHaveAttribute('data-depth', '1')

    const live1ToolDone = {
      ...live1ToolRunning,
      status: 'ok',
      duration_ms: 120,
      output: {
        read_sources: [{ title: 'LIVE_TOOL_SOURCE_MARKER', excerpt: 'LIVE_TOOL_EXCERPT' }],
      },
    }
    const live1NodeDone = {
      ...live1NodeRunning,
      status: 'ok',
      duration_ms: 500,
      output: { result: { assistant_message: 'LIVE_NODE_OUTPUT_MARKER' } },
    }
    const live1Saved = debugEvent({
      id: 'live1-saved',
      run_id: live1Prefix,
      seq: 4,
      kind: 'proposal_saved',
      name: 'Proposal saved',
      parent_id: 'live1-node',
      ts: '2026-01-01T00:00:13Z',
      output: { saved: true, proposal_id: 'prop-live-1', summary: 'LIVE_SAVED_MARKER' },
      metadata: { saved: true, outcome: 'saved' },
    })
    const live1End = debugEvent({
      id: 'live1-end',
      run_id: live1Prefix,
      seq: 5,
      kind: 'run_end',
      name: 'Run ended',
      ts: '2026-01-01T00:00:14Z',
      duration_ms: 600,
      input: { run_id: live1Prefix, record_id: 'draft-1', mode: 'create', subject_id: null },
      action: { status: 'completed', aborted: false, interrupted: false },
      output: { status: 'completed', duration_ms: 600, event_count: 5 },
      metadata: { status: 'completed', aborted: false, interrupted: false },
    })

    await act(async () => {
      firstStream.push(sseEvent('debug', live1ToolDone))
      firstStream.push(sseEvent('debug', live1NodeDone))
      firstStream.push(sseEvent('debug', live1Saved))
      firstStream.push(sseEvent('debug', live1End))
      firstStream.push(
        sseEvent('token', { text: 'Live reply.', thread_id: 'draft-1' }),
      )
      firstStream.push(
        sseEvent('final', {
          ...server.draft,
          assistant_message: 'Live reply.',
          proposal: null,
        }),
      )
      firstStream.push(
        sseEvent('done', {
          thread_id: 'draft-1',
          draft_id: 'draft-1',
          interrupted: false,
          aborted: false,
          created_subject_id: null,
        }),
      )
      firstStream.close()
    })
    await waitFor(() =>
      expect(
        within(inspector).getByTestId('builder-action-run-status'),
      ).toHaveTextContent('completed'),
    )
    const finishedPanel = await within(inspector).findByTestId('builder-action-chain')
    expect(within(finishedPanel).getByTestId('builder-action-run-closing')).toHaveTextContent(
      'Closed by run_end as completed',
    )
    const finishedEvents = within(finishedPanel).getAllByTestId('builder-action-event')
    expect(finishedEvents).toHaveLength(5)
    expect(finishedEvents.map((item) => item.getAttribute('data-seq'))).toEqual([
      '1',
      '2',
      '3',
      '4',
      '5',
    ])
    expect(
      finishedEvents.filter((item) => item.getAttribute('data-id') === 'live1-tool'),
    ).toHaveLength(1)
    expect(
      finishedEvents.filter((item) => item.getAttribute('data-id') === 'live1-node'),
    ).toHaveLength(1)
    expect(finishedEvents[2]).toHaveAttribute('data-status', 'ok')
    await user.click(within(finishedEvents[2]).getByTestId('builder-action-event-summary'))
    expect(
      within(finishedEvents[2]).getByTestId('builder-action-event-output'),
    ).toHaveTextContent('LIVE_TOOL_SOURCE_MARKER')
    expect(finishedEvents[1]).toHaveAttribute('data-status', 'ok')

    // Selecting an older run manually; a later live run must not steal it.
    await user.selectOptions(runSelect, 'brun-create-old')
    await waitFor(() =>
      expect(within(inspector).getAllByTestId('builder-action-event')).toHaveLength(3),
    )
    await user.clear(composer)
    await user.type(composer, 'Second live turn')
    await user.click(sendButton)
    await waitFor(() => expect(controlledStreams).toHaveLength(2))
    const secondStream = controlledStreams[1]
    const live2Prefix = 'brun-live-2'
    const live2User = debugEvent({
      id: 'live2-user',
      run_id: live2Prefix,
      seq: 1,
      kind: 'user_message',
      name: 'send',
      ts: '2026-01-01T00:01:00Z',
      input: { message: 'LIVE_TWO_MESSAGE', provider_id: 'openai', model_id: 'gpt-4o-mini' },
      action: { action: 'send', use_web_search: true, local_paths: [] },
      metadata: {
        action: 'send',
        mode: 'create',
        record_id: 'draft-1',
        subject_id: null,
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
      },
    })
    const live2NodeRunning = debugEvent({
      id: 'live2-node',
      run_id: live2Prefix,
      seq: 2,
      kind: 'graph_node',
      name: 'builder_turn',
      status: 'running',
      duration_ms: null,
      ts: '2026-01-01T00:01:01Z',
      input: { draft_id: 'draft-1', message: 'LIVE_TWO_MESSAGE' },
      output: null,
      metadata: { node: 'builder_turn', stream_run_id: 'live-stream-2' },
    })
    await act(async () => {
      secondStream.push(sseEvent('debug', live2User))
      secondStream.push(sseEvent('debug', live2NodeRunning))
    })
    await waitFor(() =>
      expect(
        within(runSelect).getByRole('option', { name: /brun-live-2/ }),
      ).toBeInTheDocument(),
    )
    expect(runSelect).toHaveValue('brun-create-old')
    expect(within(inspector).getAllByTestId('builder-action-event')).toHaveLength(3)

    const live2NodeFailed = {
      ...live2NodeRunning,
      status: 'error',
      duration_ms: 80,
      output: { error: 'LIVE_GRAPH_FAILURE_MARKER' },
    }
    const live2Error = debugEvent({
      id: 'live2-error',
      run_id: live2Prefix,
      seq: 3,
      kind: 'error',
      name: 'STREAM_ERROR',
      status: 'error',
      ts: '2026-01-01T00:01:02Z',
      duration_ms: 10,
      action: {
        code: 'STREAM_ERROR',
        message: 'LIVE_RUN_ERROR_MARKER',
        detail: 'LIVE_RUN_ERROR_DETAIL_MARKER',
      },
      output: {
        code: 'STREAM_ERROR',
        message: 'LIVE_RUN_ERROR_MARKER',
        detail: 'LIVE_RUN_ERROR_DETAIL_MARKER',
      },
      metadata: {
        error_code: 'STREAM_ERROR',
        error_message: 'LIVE_RUN_ERROR_MARKER',
      },
    })
    const live2End = debugEvent({
      id: 'live2-end',
      run_id: live2Prefix,
      seq: 4,
      kind: 'run_end',
      name: 'Run ended',
      status: 'error',
      ts: '2026-01-01T00:01:03Z',
      duration_ms: 140,
      input: { run_id: live2Prefix, record_id: 'draft-1', mode: 'create', subject_id: null },
      action: { status: 'failed', aborted: false, interrupted: false },
      output: {
        status: 'failed',
        duration_ms: 140,
        event_count: 4,
        error_code: 'STREAM_ERROR',
        error_message: 'LIVE_RUN_ERROR_MARKER',
      },
      metadata: {
        status: 'failed',
        aborted: false,
        interrupted: false,
        error_code: 'STREAM_ERROR',
        error_message: 'LIVE_RUN_ERROR_MARKER',
      },
    })
    await act(async () => {
      secondStream.push(sseEvent('debug', live2NodeFailed))
      secondStream.push(sseEvent('debug', live2Error))
      secondStream.push(sseEvent('debug', live2End))
      secondStream.push(sseEvent('token', { text: 'Second reply.', thread_id: 'draft-1' }))
      secondStream.push(
        sseEvent('final', {
          ...server.draft,
          assistant_message: 'Second reply.',
          proposal: null,
        }),
      )
      secondStream.push(
        sseEvent('done', {
          thread_id: 'draft-1',
          draft_id: 'draft-1',
          interrupted: false,
          aborted: false,
          created_subject_id: null,
        }),
      )
      secondStream.close()
    })
    await waitFor(() =>
      expect(
        within(runSelect).getByRole('option', { name: /brun-live-2/ }),
      ).toHaveTextContent(/failed/),
    )
    expect(runSelect).toHaveValue('brun-create-old')
    expect(within(inspector).getAllByTestId('builder-action-event')).toHaveLength(3)

    await user.selectOptions(runSelect, 'brun-live-2')
    await waitFor(() =>
      expect(
        within(inspector).getByTestId('builder-action-run-status'),
      ).toHaveTextContent('failed'),
    )
    const failedPanel = await within(inspector).findByTestId('builder-action-chain')
    expect(within(failedPanel).getByTestId('builder-action-run-closing')).toHaveTextContent(
      'Closed by run_end as failed',
    )
    expect(within(failedPanel).getByTestId('builder-action-run-error')).toHaveTextContent(
      'LIVE_RUN_ERROR_MARKER',
    )
    const liveFailedEvents = within(failedPanel).getAllByTestId('builder-action-event')
    expect(liveFailedEvents).toHaveLength(4)
    expect(liveFailedEvents.map((item) => item.getAttribute('data-kind'))).toEqual([
      'user_message',
      'graph_node',
      'error',
      'run_end',
    ])
    await user.click(within(liveFailedEvents[2]).getByTestId('builder-action-event-summary'))
    expect(
      within(liveFailedEvents[2]).getByTestId('builder-action-event-error'),
    ).toHaveTextContent('LIVE_RUN_ERROR_MARKER')
  })

  it('appends live Action chain events on the Edit Subject route from shared debug frames', async () => {
    const server = createBuilderServer({
      edit: makeEditState(),
      debugMode: true,
      debugRuns: [],
      debugDetails: {},
    })
    const baseFetch = server.fetch
    const controlledStreams: ReturnType<typeof createControlledSseResponse>[] = []
    server.fetch = async (input, init) => {
      const rawUrl =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method || 'GET').toUpperCase()
      if (parsed.pathname === '/api/subject-edits/edit-1/messages' && method === 'POST') {
        const stream = createControlledSseResponse(init?.signal ?? undefined)
        controlledStreams.push(stream)
        return stream.response
      }
      return baseFetch(input, init)
    }
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algo/edit/edit-1'
    render(<App />)

    await screen.findByRole('heading', { name: /edit ai builder/i })
    const composer = await screen.findByLabelText('Message Subject Builder')
    const sendButton = await screen.findByRole('button', { name: 'Send message' })
    await user.type(composer, 'Live edit trace')
    await user.click(sendButton)
    await waitFor(() => expect(controlledStreams).toHaveLength(1))
    const stream = controlledStreams[0]

    await user.click(
      await screen.findByRole('button', { name: 'Open builder debug inspector' }),
    )
    const inspector = await screen.findByTestId('builder-debug-inspector')
    await user.click(within(inspector).getByRole('tab', { name: 'Action chain' }))
    await within(inspector).findByTestId('builder-debug-empty')

    const prefix = 'brun-edit-live'
    const editUserTrace = debugEvent({
      id: 'edit-live-user',
      run_id: prefix,
      seq: 1,
      kind: 'user_message',
      name: 'send',
      ts: '2026-01-01T00:02:00Z',
      input: {
        message: 'EDIT_LIVE_MESSAGE',
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
      },
      action: {
        action: 'send',
        use_web_search: true,
        local_paths: ['/docs/edit-notes.md'],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
      },
      metadata: {
        action: 'send',
        mode: 'edit',
        record_id: 'edit-1',
        subject_id: 'algo',
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
      },
    })
    const nodeRunning = debugEvent({
      id: 'edit-live-node',
      run_id: prefix,
      seq: 2,
      kind: 'graph_node',
      name: 'builder_turn',
      status: 'running',
      duration_ms: null,
      ts: '2026-01-01T00:02:01Z',
      input: { draft_id: 'edit-1', message: 'EDIT_LIVE_MESSAGE' },
      output: null,
      metadata: { node: 'builder_turn', stream_run_id: 'edit-stream-1' },
    })
    await act(async () => {
      stream.push(sseEvent('debug', editUserTrace))
      stream.push(sseEvent('debug', nodeRunning))
    })
    const runSelect = await within(inspector).findByLabelText('Select builder run')
    await waitFor(() => expect(runSelect).toHaveValue('brun-edit-live'))
    const runningPanel = await within(inspector).findByTestId('builder-action-chain')
    expect(within(runningPanel).getByTestId('builder-action-run-status')).toHaveTextContent(
      'running',
    )
    expect(runningPanel).toHaveTextContent('edit · edit-1 · run brun-edit-live')
    expect(within(runningPanel).getAllByTestId('builder-action-event')).toHaveLength(2)

    const nodeDone = {
      ...nodeRunning,
      status: 'ok',
      duration_ms: 240,
      output: { result: { assistant_message: 'EDIT_LIVE_NODE_MARKER' } },
    }
    const validation = debugEvent({
      id: 'edit-live-validation',
      run_id: prefix,
      seq: 3,
      kind: 'validation',
      name: 'Proposal validation',
      parent_id: 'edit-live-node',
      ts: '2026-01-01T00:02:02Z',
      input: { attempt: 1, proposal_section: 'goal', has_proposal: true },
      action: {
        check: 'validate_proposal_against_draft',
        decision: 'accepted',
        retry_decision: 'accept',
      },
      output: {
        attempt: 1,
        valid: true,
        errors: [],
        summary: 'EDIT_LIVE_VALIDATION_MARKER',
      },
      metadata: { check: 'proposal_validation', outcome: 'accepted' },
    })
    const runEnd = debugEvent({
      id: 'edit-live-end',
      run_id: prefix,
      seq: 4,
      kind: 'run_end',
      name: 'Run ended',
      ts: '2026-01-01T00:02:03Z',
      duration_ms: 500,
      input: {
        run_id: prefix,
        record_id: 'edit-1',
        mode: 'edit',
        subject_id: 'algo',
      },
      action: { status: 'completed', aborted: false, interrupted: false },
      output: { status: 'completed', duration_ms: 500, event_count: 4 },
      metadata: { status: 'completed', aborted: false, interrupted: false },
    })
    await act(async () => {
      stream.push(sseEvent('debug', nodeDone))
      stream.push(sseEvent('debug', validation))
      stream.push(sseEvent('debug', runEnd))
      stream.push(sseEvent('token', { text: 'Edit reply.', thread_id: 'edit-1' }))
      stream.push(
        sseEvent('final', {
          ...server.edit,
          assistant_message: 'Edit reply.',
          proposal: null,
        }),
      )
      stream.push(
        sseEvent('done', {
          thread_id: 'edit-1',
          draft_id: 'edit-1',
          interrupted: false,
          aborted: false,
          created_subject_id: null,
        }),
      )
      stream.close()
    })
    await waitFor(() =>
      expect(
        within(inspector).getByTestId('builder-action-run-status'),
      ).toHaveTextContent('completed'),
    )
    const finishedPanel = await within(inspector).findByTestId('builder-action-chain')
    expect(within(finishedPanel).getByTestId('builder-action-run-closing')).toHaveTextContent(
      'Closed by run_end as completed',
    )
    const finishedEvents = within(finishedPanel).getAllByTestId('builder-action-event')
    expect(finishedEvents).toHaveLength(4)
    expect(finishedEvents.map((item) => item.getAttribute('data-kind'))).toEqual([
      'user_message',
      'graph_node',
      'validation',
      'run_end',
    ])
    expect(finishedEvents[1]).toHaveAttribute('data-status', 'ok')
    expect(finishedEvents[2]).toHaveAttribute('data-depth', '1')
    await user.click(within(finishedEvents[2]).getByTestId('builder-action-event-summary'))
    expect(
      within(finishedEvents[2]).getByTestId('builder-action-event-output'),
    ).toHaveTextContent('EDIT_LIVE_VALIDATION_MARKER')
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
          request.path === '/api/subject-edits/edit-1/debug/runs/brun-edit-live',
      ),
    ).toBe(true)
    expect(
      server.requests.some((request) =>
        request.path.includes('/api/subject-drafts/edit-1/debug'),
      ),
    ).toBe(false)
  })

})

function receiptDoc(): SubjectDraftDocument {
  const doc = draftDoc()
  doc.subject.title = 'Algorithms'
  doc.subject.description = 'Graph algorithms'
  doc.topics = [
    {
      id: 'algo.graphs',
      title: 'Graphs',
      description: 'Traversal and connectivity',
      order_index: 0,
      subtopics: [],
    },
  ]
  doc.sources = [
    {
      id: 'SRC-GRAPHS',
      title: 'Graph Notes',
      url: 'https://example.com/graphs',
      read: true,
    },
  ]
  return doc
}

function subtopicProposal(draftId = 'draft-1', overrides: Partial<SubjectDraftProposal> = {}): SubjectDraftProposal {
  return {
    id: 'prop-sub',
    draft_id: draftId,
    base_revision: 1,
    section: 'subtopic',
    field_key: 'subtopics.algo.graphs.bfs',
    topic_id: 'algo.graphs',
    value: {
      id: 'algo.graphs.bfs',
      title: 'BFS',
      description: 'Breadth-first search',
      outcomes: {
        o1: 'Explain BFS queue order',
        o2: 'Trace BFS layers',
      },
      why_now: 'Breadth-first traversal unlocks shortest-path reasoning.',
    },
    summary: 'Add BFS under Graphs.',
    rationale: 'Interview prep starts with graph traversal.',
    source_ids: ['SRC-GRAPHS'],
    effective_source_ids: ['SRC-GRAPHS'],
    status: 'pending',
    stale_reason: null,
    needs_review: false,
    review_reason: null,
    user_value: null,
    accepted_value: null,
    reviewed_source_ids: null,
    created_at: '2026-01-01T00:00:00Z',
    resolved_at: null,
    ...overrides,
  }
}

function wholeTopicProposal(draftId = 'draft-1', overrides: Partial<SubjectDraftProposal> = {}): SubjectDraftProposal {
  return {
    id: 'prop-topic',
    draft_id: draftId,
    base_revision: 1,
    section: 'topic',
    field_key: 'topics.algo.patterns',
    topic_id: null,
    value: {
      id: 'algo.patterns',
      title: 'Patterns',
      description: 'Common graph patterns and when to apply them.',
      why_now: 'Patterns bridge traversal and interview questions.',
      subtopics: [
        {
          id: 'algo.patterns.range',
          title: 'Range vs. hash partitioning',
          description: 'Compare how keys map to partitions and when ordered scans matter.',
          outcomes: {
            o1: 'Explain how range and hash partitioning place keys',
            o2: 'Choose a partitioning strategy for an access pattern',
          },
          why_now: 'Keys map to partitions before rebalancing builds on it.',
        },
        {
          id: 'algo.patterns.rebalance',
          title: 'Rebalancing & hot partitions',
          description: 'Move ranges or hash slots safely and detect hotspots.',
          outcomes: {
            o1: 'Describe how a cluster rebalances after membership changes',
            o2: 'Diagnose a hot partition and propose a mitigation',
          },
          why_now: 'Skew and hot partitions are the follow-up interview probe.',
        },
      ],
    },
    summary: 'Add Patterns with two Subtopics.',
    rationale: 'Patterns are the next step after graph traversal.',
    source_ids: ['SRC-GRAPHS'],
    effective_source_ids: ['SRC-GRAPHS'],
    status: 'pending',
    stale_reason: null,
    needs_review: false,
    review_reason: null,
    user_value: null,
    accepted_value: null,
    reviewed_source_ids: null,
    created_at: '2026-01-01T00:00:00Z',
    resolved_at: null,
    ...overrides,
  }
}

function pendingNoticeText(_part: string): string {
  const sidebar = screen.getByTestId('subject-draft-sidebar')
  const strip = sidebar.querySelector('[data-draft-pending]')
  return strip?.textContent || ''
}

describe('Subject Builder P2 change receipt and per-container in-place editing', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    window.localStorage.clear()
    window.location.hash = '#/'
    Object.defineProperty(window, 'innerWidth', {
      configurable: true,
      writable: true,
      value: 1024,
    })
  })

  it('renders the P2 subtopic tree, grounded sources, and footer, then cancels and saves title edits in place', async () => {
    const doc = receiptDoc()
    const proposal = subtopicProposal()
    const state = makeDraftState({
      draft: doc,
      subject: doc.subject,
      topics: doc.topics,
      sources: doc.sources,
      proposals: [proposal],
      pending_proposals: [proposal],
      latest_proposal: proposal,
      messages: [
        message('draft-1', 'msg-u-0', 'user', 'Add BFS under Graphs.', 0),
        message('draft-1', 'msg-a-1', 'assistant', 'Here is the proposed Subtopic.', 1, proposal.id),
      ],
      conversation: [
        message('draft-1', 'msg-u-0', 'user', 'Add BFS under Graphs.', 0),
        message('draft-1', 'msg-a-1', 'assistant', 'Here is the proposed Subtopic.', 1, proposal.id),
      ],
      read_sources: [
        {
          source_id: 'SRC-GRAPHS',
          id: 'SRC-GRAPHS',
          title: 'Graph Notes',
          url: 'https://example.com/graphs',
          excerpt:
            'Breadth-first search visits every vertex at distance k before distance k + 1.',
        },
      ],
    })
    const server = createBuilderServer({ draft: state })
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    const card = await screen.findByTestId('subject-draft-proposal-card')
    expect(card).toHaveAttribute('data-proposal-status', 'pending')
    expect(card).toHaveAttribute('data-proposal-kind', 'subtopic')
    expect(card).toHaveAttribute('data-proposal-card')
    expect(within(card).getByText('Proposed change to Subject Draft')).toBeInTheDocument()
    expect(within(card).getByTestId('proposal-status-pill')).toHaveTextContent(
      '1 addition · Awaiting approval',
    )

    const tree = within(card).getByTestId('p2-tree')
    expect(within(tree).getByTestId('p2-subject-root')).toHaveTextContent('Algorithms')
    const topicRow = within(tree).getByTestId('p2-existing-topic-row')
    expect(topicRow).toHaveTextContent('Graphs')
    expect(topicRow).toHaveTextContent('existing topic')
    expect(tree.querySelector('.p2-tree-branch-nested')).not.toBeNull()

    const subtopicCard = within(tree).getByTestId('p2-subtopic-card')
    expect(subtopicCard).toHaveTextContent(/new subtopic/i)
    expect(subtopicCard).toHaveTextContent('Pending')
    expect(within(subtopicCard).getByRole('button', { name: 'Edit new subtopic' })).toBeInTheDocument()
    expect(subtopicCard).toHaveTextContent('BFS')
    expect(subtopicCard).toHaveTextContent('Breadth-first search')
    expect(subtopicCard).toHaveTextContent('What you will learn')
    expect(subtopicCard).toHaveTextContent('Explain BFS queue order')
    expect(subtopicCard).toHaveTextContent('Trace BFS layers')
    expect(subtopicCard).toHaveTextContent('Why now')
    expect(subtopicCard).toHaveTextContent('Breadth-first traversal unlocks shortest-path reasoning.')
    expect(within(subtopicCard).queryByLabelText('Subtopic title')).not.toBeInTheDocument()

    const sources = within(card).getByTestId('subject-draft-proposal-sources')
    expect(sources).toHaveTextContent('Grounded in 1 read source')
    expect(sources).toHaveTextContent('Graph Notes')
    expect(sources).toHaveTextContent('SRC-GRAPHS')
    expect(sources).toHaveTextContent(
      'Breadth-first search visits every vertex at distance k before distance k + 1.',
    )
    expect(within(sources).getByRole('link', { name: 'https://example.com/graphs' })).toHaveAttribute(
      'href',
      'https://example.com/graphs',
    )
    expect(sources.querySelector('details')).not.toHaveAttribute('open')

    const decline = within(card).getByRole('button', { name: 'Decline proposal' })
    const regenerate = within(card).getByRole('button', { name: 'Regenerate proposal' })
    const accept = within(card).getByRole('button', { name: 'Accept addition' })
    expect(decline).toHaveTextContent('Decline')
    expect(regenerate).toHaveTextContent('Regenerate')
    expect(within(card).queryByRole('button', { name: 'Request changes' })).not.toBeInTheDocument()
    expect(within(card).queryByLabelText('Feedback (optional)')).not.toBeInTheDocument()
    expect(accept).toHaveTextContent('✓ Accept addition')
    expect(decline.compareDocumentPosition(regenerate) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(regenerate.compareDocumentPosition(accept) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

    await user.click(within(subtopicCard).getByRole('button', { name: 'Edit new subtopic' }))
    expect(within(subtopicCard).getByText('Editing')).toBeInTheDocument()
    expect(within(subtopicCard).queryByText('Pending')).not.toBeInTheDocument()
    expect(within(card).queryByRole('button', { name: 'Decline proposal' })).not.toBeInTheDocument()
    expect(within(card).queryByRole('button', { name: 'Regenerate proposal' })).not.toBeInTheDocument()
    expect(within(card).queryByRole('button', { name: 'Accept addition' })).not.toBeInTheDocument()
    const titleInput = within(subtopicCard).getByLabelText('Subtopic title')
    expect(titleInput).toHaveValue('BFS')
    expect(within(subtopicCard).getByLabelText('Description')).toHaveValue('Breadth-first search')
    expect(within(subtopicCard).getByLabelText('Intended outcome 1')).toHaveValue(
      'Explain BFS queue order',
    )
    expect(within(subtopicCard).getByLabelText('Intended outcome 2')).toHaveValue('Trace BFS layers')
    await user.clear(titleInput)
    await user.type(titleInput, 'BFS discarded')
    await user.click(within(subtopicCard).getByRole('button', { name: 'Cancel' }))
    expect(within(subtopicCard).getByText('BFS')).toBeInTheDocument()
    expect(within(subtopicCard).queryByText('BFS discarded')).not.toBeInTheDocument()
    expect(within(card).getByRole('button', { name: 'Accept addition' })).toBeInTheDocument()
    expect(
      server.requests.filter((request) => request.path.endsWith('/proposals/prop-sub/edit')),
    ).toHaveLength(0)

    await user.click(within(subtopicCard).getByRole('button', { name: 'Edit new subtopic' }))
    const revisit = within(subtopicCard).getByLabelText('Subtopic title')
    expect(revisit).toHaveValue('BFS')
    await user.clear(revisit)
    await user.type(revisit, 'BFS revised')
    await user.click(within(subtopicCard).getByRole('button', { name: /save/i }))
    await waitFor(() =>
      expect(
        server.requests.some(
          (request) =>
            request.method === 'POST' &&
            request.path === '/api/subject-drafts/draft-1/proposals/prop-sub/edit',
        ),
      ).toBe(true),
    )
    const editRequest = server.requests.find((request) =>
      request.path.endsWith('/proposals/prop-sub/edit'),
    )
    expect(editRequest?.body.value).toMatchObject({
      id: 'algo.graphs.bfs',
      title: 'BFS revised',
      description: 'Breadth-first search',
      outcomes: {
        o1: 'Explain BFS queue order',
        o2: 'Trace BFS layers',
      },
      why_now: 'Breadth-first traversal unlocks shortest-path reasoning.',
    })
    await waitFor(() => expect(within(card).getByText('BFS revised')).toBeInTheDocument())
    expect(within(card).queryByLabelText('Subtopic title')).not.toBeInTheDocument()
    expect(within(card).getByRole('button', { name: 'Accept addition' })).toBeInTheDocument()
    await waitFor(() =>
      expect(pendingNoticeText('subtopics')).toContain('BFS revised'),
    )
  })

  it('hides outcome tick marks while editing a P2 subtopic card and restores them on cancel', async () => {
    const doc = receiptDoc()
    const proposal = subtopicProposal()
    const state = makeDraftState({
      draft: doc,
      subject: doc.subject,
      topics: doc.topics,
      sources: doc.sources,
      proposals: [proposal],
      pending_proposals: [proposal],
      latest_proposal: proposal,
      messages: [
        message('draft-1', 'msg-a-1', 'assistant', 'Here is the proposed Subtopic.', 0, proposal.id),
      ],
      conversation: [
        message('draft-1', 'msg-a-1', 'assistant', 'Here is the proposed Subtopic.', 0, proposal.id),
      ],
    })
    const server = createBuilderServer({ draft: state })
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    const card = await screen.findByTestId('subject-draft-proposal-card')
    const subtopicCard = within(card).getByTestId('p2-subtopic-card')
    expect(within(subtopicCard).getAllByText('✓')).toHaveLength(2)

    await user.click(within(subtopicCard).getByRole('button', { name: 'Edit new subtopic' }))
    expect(within(subtopicCard).getByText('Editing')).toBeInTheDocument()
    expect(within(subtopicCard).queryByText('✓')).not.toBeInTheDocument()
    expect(within(subtopicCard).getAllByRole('listitem')).toHaveLength(2)
    expect(within(subtopicCard).getByLabelText('Intended outcome 1')).toHaveValue(
      'Explain BFS queue order',
    )

    await user.click(within(subtopicCard).getByRole('button', { name: 'Cancel' }))
    expect(within(subtopicCard).getAllByText('✓')).toHaveLength(2)
  })

  it('renders a whole Topic receipt as a New Topic card plus separate nested New Subtopic cards, switches edits, and saves whole-topic values atomically', async () => {
    const doc = receiptDoc()
    const proposal = { ...wholeTopicProposal(), proposal_revision: 2 }
    const state = makeDraftState({
      draft: doc,
      subject: doc.subject,
      topics: doc.topics,
      sources: doc.sources,
      proposals: [proposal],
      pending_proposals: [proposal],
      latest_proposal: proposal,
      messages: [
        message('draft-1', 'msg-u-0', 'user', 'Add a Patterns topic with two Subtopics.', 0),
        message('draft-1', 'msg-a-1', 'assistant', 'Here is the proposed Topic.', 1, proposal.id),
      ],
      conversation: [
        message('draft-1', 'msg-u-0', 'user', 'Add a Patterns topic with two Subtopics.', 0),
        message('draft-1', 'msg-a-1', 'assistant', 'Here is the proposed Topic.', 1, proposal.id),
      ],
      read_sources: [
        {
          source_id: 'SRC-GRAPHS',
          id: 'SRC-GRAPHS',
          title: 'Graph Notes',
          url: 'https://example.com/graphs',
          excerpt: 'Graph pattern notes.',
        },
      ],
    })
    const server = createBuilderServer({ draft: state })
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    const card = await screen.findByTestId('subject-draft-proposal-card')
    expect(card).toHaveAttribute('data-proposal-kind', 'topic')
    expect(within(card).getByTestId('proposal-status-pill')).toHaveTextContent(
      '1 new topic · Awaiting approval',
    )
    const tree = within(card).getByTestId('p2-tree')
    expect(within(tree).getByTestId('p2-subject-root')).toHaveTextContent('Algorithms')

    const topicCard = within(tree).getByTestId('p2-topic-card')
    expect(topicCard).toHaveAttribute('data-p2-card', 'topic')
    expect(topicCard).toHaveTextContent(/new topic/i)
    expect(topicCard).toHaveTextContent('Pending')
    expect(topicCard).toHaveTextContent('Patterns')
    expect(topicCard).toHaveTextContent('Common graph patterns and when to apply them.')
    expect(topicCard).toHaveTextContent('Why now')
    expect(topicCard).toHaveTextContent('Patterns bridge traversal and interview questions.')
    expect(within(topicCard).getByRole('button', { name: 'Edit new topic' })).toBeInTheDocument()
    expect(within(topicCard).queryByText(/Range vs\. hash partitioning/i)).not.toBeInTheDocument()
    expect(within(topicCard).queryByText('Rebalancing & hot partitions')).not.toBeInTheDocument()
    expect(within(topicCard).queryByText('What you will learn')).not.toBeInTheDocument()
    expect(topicCard).not.toHaveTextContent('Subtopics included')

    const subtopicCards = within(tree).getAllByTestId('p2-subtopic-card')
    expect(subtopicCards).toHaveLength(2)
    const firstSubtopic = subtopicCards[0]
    const secondSubtopic = subtopicCards[1]
    expect(firstSubtopic).toHaveTextContent(/new subtopic/i)
    expect(firstSubtopic).toHaveTextContent('Range vs. hash partitioning')
    expect(firstSubtopic).toHaveTextContent('Compare how keys map to partitions and when ordered scans matter.')
    expect(firstSubtopic).toHaveTextContent('What you will learn')
    expect(firstSubtopic).toHaveTextContent('Explain how range and hash partitioning place keys')
    expect(firstSubtopic).toHaveTextContent('Choose a partitioning strategy for an access pattern')
    expect(firstSubtopic).toHaveTextContent('Keys map to partitions before rebalancing builds on it.')
    expect(secondSubtopic).toHaveTextContent('Rebalancing & hot partitions')
    expect(secondSubtopic).toHaveTextContent('Move ranges or hash slots safely and detect hotspots.')
    expect(secondSubtopic).toHaveTextContent('Describe how a cluster rebalances after membership changes')
    expect(secondSubtopic).toHaveTextContent('Diagnose a hot partition and propose a mitigation')
    expect(secondSubtopic).toHaveTextContent('Skew and hot partitions are the follow-up interview probe.')
    expect(
      within(firstSubtopic).getByRole('button', {
        name: 'Edit new subtopic Range vs. hash partitioning',
      }),
    ).toBeInTheDocument()
    expect(
      within(secondSubtopic).getByRole('button', {
        name: 'Edit new subtopic Rebalancing & hot partitions',
      }),
    ).toBeInTheDocument()
    expect(within(card).getByRole('button', { name: 'Accept topic' })).toHaveTextContent(
      '✓ Accept topic',
    )

    await user.click(within(topicCard).getByRole('button', { name: 'Edit new topic' }))
    const topicInput = within(topicCard).getByLabelText('Topic title')
    expect(topicInput).toHaveValue('Patterns')
    expect(within(topicCard).getByLabelText('Topic description')).toHaveValue(
      'Common graph patterns and when to apply them.',
    )
    expect(within(card).getByText('Editing')).toBeInTheDocument()
    expect(within(card).queryByRole('button', { name: 'Accept topic' })).not.toBeInTheDocument()
    await user.clear(topicInput)
    await user.type(topicInput, 'Patterns discarded')

    await user.click(
      within(firstSubtopic).getByRole('button', {
        name: 'Edit new subtopic Range vs. hash partitioning',
      }),
    )
    expect(within(card).getAllByText('Editing')).toHaveLength(1)
    expect(within(topicCard).queryByLabelText('Topic title')).not.toBeInTheDocument()
    expect(within(topicCard).getByText('Patterns')).toBeInTheDocument()
    const subTitleInput = within(firstSubtopic).getByLabelText('Subtopic title')
    expect(subTitleInput).toHaveValue('Range vs. hash partitioning')
    expect(within(firstSubtopic).getByLabelText('Intended outcome 1')).toHaveValue(
      'Explain how range and hash partitioning place keys',
    )
    await user.clear(subTitleInput)
    await user.type(subTitleInput, 'Range & hash routing')
    await user.click(within(firstSubtopic).getByRole('button', { name: /save/i }))
    await waitFor(() =>
      expect(
        server.requests.some(
          (request) =>
            request.method === 'POST' &&
            request.path === '/api/subject-drafts/draft-1/proposals/prop-topic/edit',
        ),
      ).toBe(true),
    )
    const subtopicSave = server.requests
      .filter((request) => request.path.endsWith('/proposals/prop-topic/edit'))
      .at(-1)
    expect(subtopicSave?.body.proposal_revision).toBe(2)
    expect(subtopicSave?.body.value.title).toBe('Patterns')
    expect(subtopicSave?.body.value.description).toBe('Common graph patterns and when to apply them.')
    expect(subtopicSave?.body.value.subtopics).toHaveLength(2)
    expect(subtopicSave?.body.value.subtopics[0]).toMatchObject({
      id: 'algo.patterns.range',
      title: 'Range & hash routing',
      outcomes: {
        o1: 'Explain how range and hash partitioning place keys',
        o2: 'Choose a partitioning strategy for an access pattern',
      },
    })
    expect(subtopicSave?.body.value.subtopics[1]).toMatchObject({
      id: 'algo.patterns.rebalance',
      title: 'Rebalancing & hot partitions',
      description: 'Move ranges or hash slots safely and detect hotspots.',
    })
    await waitFor(() =>
      expect(within(card).getByText('Range & hash routing')).toBeInTheDocument(),
    )
    expect(within(topicCard).getByText('Patterns')).toBeInTheDocument()
    expect(pendingNoticeText('topics')).toContain('Patterns')
    expect(pendingNoticeText('topics')).not.toContain('Range & hash routing')
    expect(within(card).getByRole('button', { name: 'Accept topic' })).toBeInTheDocument()

    await user.click(within(topicCard).getByRole('button', { name: 'Edit new topic' }))
    const revisitTopic = within(topicCard).getByLabelText('Topic title')
    expect(revisitTopic).toHaveValue('Patterns')
    await user.clear(revisitTopic)
    await user.type(revisitTopic, 'Patterns revised')
    await user.click(within(topicCard).getByRole('button', { name: /save/i }))
    await waitFor(() => expect(server.requests.filter((request) => request.path.endsWith('/proposals/prop-topic/edit'))).toHaveLength(2))
    const topicSave = server.requests
      .filter((request) => request.path.endsWith('/proposals/prop-topic/edit'))
      .at(-1)
    expect(topicSave?.body.proposal_revision).toBe(3)
    expect(topicSave?.body.value.title).toBe('Patterns revised')
    expect(topicSave?.body.value.subtopics).toHaveLength(2)
    expect(topicSave?.body.value.subtopics[0].title).toBe('Range & hash routing')
    expect(topicSave?.body.value.subtopics[1].title).toBe('Rebalancing & hot partitions')
    await waitFor(() => expect(within(card).getByText('Patterns revised')).toBeInTheDocument())
    await waitFor(() =>
      expect(pendingNoticeText('topics')).toContain('Patterns revised'),
    )
  })

  it('preserves a topics-wrapped Whole Topic proposal value when a nested Subtopic is saved', async () => {
    const doc = receiptDoc()
    const rawProposal = wholeTopicProposal()
    const wrappedProposal = {
      ...rawProposal,
      value: { topics: [rawProposal.value] },
    }
    const state = makeDraftState({
      draft: doc,
      subject: doc.subject,
      topics: doc.topics,
      sources: doc.sources,
      proposals: [wrappedProposal],
      pending_proposals: [wrappedProposal],
      latest_proposal: wrappedProposal,
      messages: [],
      conversation: [],
    })
    const server = createBuilderServer({ draft: state })
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    const card = await screen.findByTestId('subject-draft-proposal-card')
    const subtopicCards = within(card).getAllByTestId('p2-subtopic-card')
    await user.click(
      within(subtopicCards[0]).getByRole('button', {
        name: 'Edit new subtopic Range vs. hash partitioning',
      }),
    )
    const titleInput = within(subtopicCards[0]).getByLabelText('Subtopic title')
    await user.clear(titleInput)
    await user.type(titleInput, 'Range routing')
    await user.click(within(subtopicCards[0]).getByRole('button', { name: /save/i }))
    await waitFor(() =>
      expect(
        server.requests.some(
          (request) =>
            request.method === 'POST' &&
            request.path === '/api/subject-drafts/draft-1/proposals/prop-topic/edit',
        ),
      ).toBe(true),
    )
    const editRequest = server.requests.find((request) =>
      request.path.endsWith('/proposals/prop-topic/edit'),
    )
    expect(editRequest?.body.value.topics).toHaveLength(1)
    expect(editRequest?.body.value.topics[0].title).toBe('Patterns')
    expect(editRequest?.body.value.topics[0].subtopics).toHaveLength(2)
    expect(editRequest?.body.value.topics[0].subtopics[0].title).toBe('Range routing')
    expect(editRequest?.body.value.topics[0].subtopics[1].title).toBe(
      'Rebalancing & hot partitions',
    )
  })

  it('keeps the container open with entered input and an inline error when Save fails, and Cancel restores the snapshot', async () => {
    const doc = receiptDoc()
    const proposal = subtopicProposal()
    const state = makeDraftState({
      draft: doc,
      subject: doc.subject,
      topics: doc.topics,
      sources: doc.sources,
      proposals: [proposal],
      pending_proposals: [proposal],
      latest_proposal: proposal,
      messages: [
        message('draft-1', 'msg-a-1', 'assistant', 'Here is the proposed Subtopic.', 0, proposal.id),
      ],
      conversation: [
        message('draft-1', 'msg-a-1', 'assistant', 'Here is the proposed Subtopic.', 0, proposal.id),
      ],
    })
    const server = createBuilderServer({ draft: state })
    server.proposalActionError = {
      status: 409,
      body: {
        detail: 'Revision conflict while saving proposal.',
        error: { code: 'DRAFT_REVISION_CONFLICT', message: 'Revision conflict while saving proposal.' },
      },
    }
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    const card = await screen.findByTestId('subject-draft-proposal-card')
    const subtopicCard = within(card).getByTestId('p2-subtopic-card')
    await user.click(within(subtopicCard).getByRole('button', { name: 'Edit new subtopic' }))
    const titleInput = within(subtopicCard).getByLabelText('Subtopic title')
    await user.clear(titleInput)
    await user.type(titleInput, 'BFS failed save')
    await user.click(within(subtopicCard).getByRole('button', { name: /save/i }))

    const error = await within(subtopicCard).findByTestId('proposal-edit-error')
    expect(error).toHaveTextContent(/revision conflict/i)
    expect(within(subtopicCard).getByLabelText('Subtopic title')).toHaveValue('BFS failed save')
    expect(within(subtopicCard).getByText('Editing')).toBeInTheDocument()
    expect(within(card).queryByRole('button', { name: 'Decline proposal' })).not.toBeInTheDocument()
    expect(
      server.requests.filter((request) => request.path.endsWith('/proposals/prop-sub/edit')),
    ).toHaveLength(1)

    await user.click(within(subtopicCard).getByRole('button', { name: 'Cancel' }))
    expect(within(card).getByRole('button', { name: 'Accept addition' })).toBeInTheDocument()
    expect(within(subtopicCard).getByText('BFS')).toBeInTheDocument()
    expect(within(subtopicCard).queryByText('BFS failed save')).not.toBeInTheDocument()
    expect(within(subtopicCard).queryByTestId('proposal-edit-error')).not.toBeInTheDocument()
    expect(
      server.requests.filter((request) => request.path.endsWith('/proposals/prop-sub/edit')),
    ).toHaveLength(1)
  })

  it('renders accepted and declined receipts read-only with resolved pills and no pencils or buttons', async () => {
    const doc = receiptDoc()
    const accepted = subtopicProposal('draft-1', {
      id: 'prop-accepted',
      status: 'accepted',
      accepted_value: {
        ...(subtopicProposal().value as Record<string, unknown>),
        title: 'BFS accepted',
      },
      resolved_at: '2026-01-01T00:01:00Z',
    })
    const declined = wholeTopicProposal('draft-1', {
      id: 'prop-declined',
      status: 'declined',
      resolved_at: '2026-01-01T00:01:00Z',
    })
    const state = makeDraftState({
      draft: doc,
      subject: doc.subject,
      topics: doc.topics,
      sources: doc.sources,
      proposals: [accepted, declined],
      pending_proposals: [],
      latest_proposal: null,
      messages: [],
      conversation: [],
      read_sources: [
        {
          source_id: 'SRC-GRAPHS',
          id: 'SRC-GRAPHS',
          title: 'Graph Notes',
          url: 'https://example.com/graphs',
          excerpt: 'Graph notes excerpt.',
        },
      ],
    })
    const server = createBuilderServer({ draft: state })
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    await waitFor(() => expect(screen.getAllByTestId('subject-draft-proposal-card')).toHaveLength(2))
    const cards = screen.getAllByTestId('subject-draft-proposal-card')
    const acceptedCard = cards.find((item) => item.getAttribute('data-proposal-id') === 'prop-accepted')!
    const declinedCard = cards.find((item) => item.getAttribute('data-proposal-id') === 'prop-declined')!
    expect(acceptedCard).toHaveAttribute('data-state', 'accepted')
    expect(acceptedCard).toHaveAttribute('data-proposal-status', 'accepted')
    expect(acceptedCard).toHaveTextContent('Accepted')
    expect(acceptedCard).toHaveTextContent('BFS accepted')
    expect(acceptedCard).toHaveTextContent('Decision recorded · read-only in history')
    expect(within(acceptedCard).queryByRole('button')).not.toBeInTheDocument()
    expect(within(acceptedCard).queryByRole('button', { name: /edit new/i })).not.toBeInTheDocument()

    expect(declinedCard).toHaveAttribute('data-state', 'declined')
    expect(declinedCard).toHaveAttribute('data-proposal-status', 'declined')
    expect(declinedCard).toHaveTextContent('Declined')
    expect(declinedCard).toHaveTextContent('Patterns')
    expect(declinedCard).toHaveTextContent('Decision recorded · draft unchanged')
    expect(within(declinedCard).queryByRole('button')).not.toBeInTheDocument()
    expect(within(declinedCard).queryByRole('button', { name: /edit new/i })).not.toBeInTheDocument()
  })

  it('shows regenerating busy state that blocks editing and footer actions until the stream settles', async () => {
    const doc = receiptDoc()
    const proposal = subtopicProposal()
    const state = makeDraftState({
      draft: doc,
      subject: doc.subject,
      topics: doc.topics,
      sources: doc.sources,
      proposals: [proposal],
      pending_proposals: [proposal],
      latest_proposal: proposal,
      messages: [
        message('draft-1', 'msg-a-1', 'assistant', 'Here is the proposed Subtopic.', 0, proposal.id),
      ],
      conversation: [
        message('draft-1', 'msg-a-1', 'assistant', 'Here is the proposed Subtopic.', 0, proposal.id),
      ],
    })
    const server = createBuilderServer({ draft: state })
    server.holdNextMessageStream = true
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    const card = await screen.findByTestId('subject-draft-proposal-card')
    const subtopicCard = within(card).getByTestId('p2-subtopic-card')
    const regenerate = within(card).getByRole('button', { name: 'Regenerate proposal' })
    expect(regenerate).toBeEnabled()
    await user.click(regenerate)

    await waitFor(() => expect(card).toHaveAttribute('data-busy', 'true'))
    expect(within(card).getByTestId('proposal-status-pill')).toHaveTextContent('Regenerating…')
    expect(within(subtopicCard).queryByRole('button', { name: 'Edit new subtopic' })).not.toBeInTheDocument()
    expect(within(card).getByRole('button', { name: 'Decline proposal' })).toBeDisabled()
    expect(within(card).getByRole('button', { name: 'Regenerate proposal' })).toBeDisabled()
    expect(within(card).getByRole('button', { name: 'Accept addition' })).toBeDisabled()
    await waitFor(() => expect(server.releaseHeldMessageStream).not.toBeNull())
    await act(async () => {
      server.releaseHeldMessageStream?.()
    })
    await waitFor(() => expect(card).not.toHaveAttribute('data-busy', 'true'))
    expect(within(card).getByTestId('proposal-status-pill')).toHaveTextContent(
      '1 addition · Awaiting approval',
    )
    expect(within(subtopicCard).getByRole('button', { name: 'Edit new subtopic' })).toBeInTheDocument()
    expect(within(card).getByRole('button', { name: 'Decline proposal' })).toBeEnabled()
    expect(within(card).getByRole('button', { name: 'Accept addition' })).toBeEnabled()
  })

  it('shares the P2 receipt editor on the Edit Subject route and saves through the edit proposal endpoint', async () => {
    const doc = receiptDoc()
    doc.subject.id = 'algo'
    const proposal = subtopicProposal('edit-1')
    const editState = makeEditState({
      draft: doc,
      subject: doc.subject,
      topics: doc.topics,
      sources: doc.sources,
      proposals: [proposal],
      pending_proposals: [proposal],
      latest_proposal: proposal,
      messages: [
        message('edit-1', 'edit-u-0', 'user', 'Add BFS under Graphs.', 0),
        message('edit-1', 'edit-a-1', 'assistant', 'Here is the proposed Subtopic.', 1, proposal.id),
      ],
      conversation: [
        message('edit-1', 'edit-u-0', 'user', 'Add BFS under Graphs.', 0),
        message('edit-1', 'edit-a-1', 'assistant', 'Here is the proposed Subtopic.', 1, proposal.id),
      ],
    })
    const server = createBuilderServer({ edit: editState })
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algo/edit/edit-1'
    render(<App />)

    await screen.findByRole('button', { name: /apply changes/i })
    const card = await screen.findByTestId('subject-draft-proposal-card')
    expect(card).toHaveAttribute('data-proposal-kind', 'subtopic')
    const subtopicCard = within(card).getByTestId('p2-subtopic-card')
    await user.click(within(subtopicCard).getByRole('button', { name: 'Edit new subtopic' }))
    const titleInput = within(subtopicCard).getByLabelText('Subtopic title')
    await user.clear(titleInput)
    await user.type(titleInput, 'BFS edit route')
    await user.click(within(subtopicCard).getByRole('button', { name: /save/i }))
    await waitFor(() =>
      expect(
        server.requests.some(
          (request) =>
            request.method === 'POST' &&
            request.path === '/api/subject-edits/edit-1/proposals/prop-sub/edit',
        ),
      ).toBe(true),
    )
    const editRequest = server.requests.find((request) =>
      request.path.endsWith('/proposals/prop-sub/edit'),
    )
    expect(editRequest?.body.value.title).toBe('BFS edit route')
    await waitFor(() => expect(within(card).getByText('BFS edit route')).toBeInTheDocument())
    expect(within(card).getByRole('button', { name: 'Accept addition' })).toBeInTheDocument()
  })
  it('shares the resizable D1 draft pane on the New Subject route with header toggle and close control', async () => {
    const listeners = new Set<() => void>()
    vi.stubGlobal(
      'matchMedia',
      vi.fn().mockImplementation((query: string) => ({
        matches: query.includes('min-width: 1025px'),
        media: query,
        onchange: null,
        addEventListener: (_: string, cb: () => void) => listeners.add(cb),
        removeEventListener: (_: string, cb: () => void) => listeners.delete(cb),
        addListener: (cb: () => void) => listeners.add(cb),
        removeListener: (cb: () => void) => listeners.delete(cb),
        dispatchEvent: () => true,
      })),
    )
    Object.defineProperty(window, 'innerWidth', {
      configurable: true,
      writable: true,
      value: 1440,
    })
    const server = createBuilderServer({ draft: makeDraftState() })
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    await screen.findByTestId('subject-draft-sidebar')
    const draftPane = screen.getByTestId('subject-builder-draft-pane')
    expect(draftPane).not.toHaveAttribute('hidden')
    const workspace = screen.getByTestId('subject-builder-workspace')
    expect(workspace.style.getPropertyValue('--draft-width')).toBe('520px')
    let handle = screen.getByRole('separator', {
      name: 'Resize Subject Draft panel — drag, or use left and right arrow keys; double-click resets',
    })
    expect(handle).toHaveAttribute('aria-valuenow', '520')
    expect(handle).toHaveAttribute('aria-valuemax', '820')
    handle.focus()
    await user.keyboard('{ArrowLeft}')
    expect(handle).toHaveAttribute('aria-valuenow', '544')
    expect(workspace.style.getPropertyValue('--draft-width')).toBe('544px')

    const draftToggle = screen.getByRole('button', { name: 'Draft' })
    expect(draftToggle).toHaveAttribute('aria-pressed', 'true')
    await user.click(screen.getByRole('button', { name: 'Close draft panel' }))
    expect(draftPane).toHaveAttribute('hidden')
    expect(draftToggle).toHaveAttribute('aria-pressed', 'false')
    expect(screen.queryByRole('separator')).not.toBeInTheDocument()
    await user.click(draftToggle)
    expect(draftPane).not.toHaveAttribute('hidden')
    expect(draftToggle).toHaveAttribute('aria-pressed', 'true')
    handle = screen.getByRole('separator', {
      name: 'Resize Subject Draft panel — drag, or use left and right arrow keys; double-click resets',
    })
    expect(handle).toHaveAttribute('aria-valuenow', '544')
  })

  it('renders the New Subject start hero with prototype suggestions, JSON import entry, and composer note', async () => {
    const server = createBuilderServer({
      draft: makeDraftState({
        messages: [],
        conversation: [],
        proposals: [],
        pending_proposals: [],
        latest_proposal: null,
      }),
    })
    vi.stubGlobal('fetch', server.fetch)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    const heading = await screen.findByRole('heading', { name: 'What do you want to learn?' })
    expect(heading).toBeInTheDocument()
    expect(
      screen.getByText(/Describe a Subject and the Builder will shape it with you/),
    ).toBeInTheDocument()
    const prompts = screen.getByRole('group', { name: 'Example prompts' })
    expect(within(prompts).getByRole('button', { name: 'Distributed systems for interviews' })).toBeInTheDocument()
    expect(within(prompts).getByRole('button', { name: 'Rust systems programming' })).toBeInTheDocument()
    const suggestion = within(prompts).getByRole('button', { name: 'Linear algebra for ML' })
    await user.click(suggestion)
    const composer = screen.getByLabelText('Message Subject Builder')
    expect(composer).toHaveValue(
      'I want to learn linear algebra well enough to understand machine learning papers.',
    )
    await waitFor(() => expect(composer).toHaveFocus())

    expect(
      screen.getByText('Nothing becomes a live Subject until you approve Create Subject.'),
    ).toBeInTheDocument()
    expect(composer).toHaveAttribute('placeholder', 'Describe the Subject you want to learn…')
    expect(screen.queryByText(/One decision at a time/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send message' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Import JSON instead' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('tab', { name: /json import/i })).toHaveAttribute(
      'aria-selected',
      'true',
    )
  })

  it('keeps the Edit chat chrome identical to New Subject and removes the prototype-only chat header and empty card', async () => {
    const server = createBuilderServer({
      edit: makeEditState({
        messages: [],
        conversation: [],
        proposals: [],
        pending_proposals: [],
        latest_proposal: null,
      }),
    })
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/algo/edit/edit-1'
    render(<App />)

    await screen.findByTestId('subject-draft-sidebar')
    expect(screen.getByTestId('subject-edit-chat-pane')).toHaveAttribute(
      'data-builder-chat',
      'shared',
    )
    expect(screen.getByRole('region', { name: 'Subject Builder chat' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: /Builder chat/i })).not.toBeInTheDocument()
    expect(screen.queryByText(/One proposal at a time/)).not.toBeInTheDocument()
    expect(
      screen.getByText('One proposal is active at a time. Nothing becomes a live Subject until you approve Apply changes.'),
    ).toBeInTheDocument()
    expect(
      screen.getByText(/Describe the change you want for this Subject/),
    ).toBeInTheDocument()
  })

  it('keeps D1 topic descriptions flush with the prototype instead of adding a 24px indent', () => {
    const css = readFileSync('src/index.css', 'utf8')
    expect(css).toMatch(/\.topic-desc\s*\{[^}]*\}/)
    expect(css).not.toMatch(/\.topic-desc\s*\{[^}]*padding-left/)
    expect(css).not.toMatch(/\.topic-line \.inplace-field,[^{]*padding-left:\s*24px/)
  })

})
