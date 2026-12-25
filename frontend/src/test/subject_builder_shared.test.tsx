import { render, screen, waitFor, within } from '@testing-library/react'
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

function createBuilderServer(options: { draft?: SubjectDraftState | null; edit?: SubjectEditState | null } = {}) {
  const server = {
    draft: options.draft ?? null,
    edit: options.edit ?? null,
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
    return json({ detail: 'Not found' }, 404)
  }

  return server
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
})
