import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { buildHash, parseHash } from '../lib/router'
import { SUBJECT_DRAFT_STORAGE_KEY } from '../features/subjects/useSubjectDraft'
import type { SubjectResponse } from '../api/types'
import type {
  SubjectDraftDocument,
  SubjectDraftMessage,
  SubjectDraftProposal,
  SubjectDraftState,
  SubjectEditState,
} from '../api/runtimeTypes'
import { createChunkedSseResponse, createControlledSseResponse, sseEvent } from './mockRuntimeApi'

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

function createBuilderServer(options: { draft?: SubjectDraftState | null; edit?: SubjectEditState | null } = {}) {
  const server = {
    draft: options.draft ?? null,
    edit: options.edit ?? null,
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
      return json({ debug_mode: false, prompt_capture_enabled: false, updated_at: null })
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

  it('renders a whole Topic receipt as a New Topic card plus separate nested New Subtopic cards, switches edits, and saves whole-topic values atomically', async () => {
    const doc = receiptDoc()
    const proposal = wholeTopicProposal()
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

})
