import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SubjectCreatorModal } from '../features/subjects/SubjectCreatorModal'
import { SUBJECT_DRAFT_STORAGE_KEY } from '../features/subjects/useSubjectDraft'
import type { SubjectResponse } from '../api/types'
import type {
  SubjectDraftDocument,
  SubjectDraftProposal as DraftProposal,
  SubjectDraftState,
} from '../api/runtimeTypes'
import {
  createChunkedSseResponse,
  sseEvent,
} from './mockRuntimeApi'

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const SUBJECT_RESPONSE: SubjectResponse = {
  id: 'python-prep',
  title: 'Python Prep',
  description: 'Python for backend work',
  order_index: 0,
  goal: {
    purpose: 'Backend interviews',
    urgency: 'high',
    target_depth: 'deep',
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

function initialDoc(): SubjectDraftDocument {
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
        { id: 'comfortable', label: 'Comfortable', description: '', default_level: 2.5 },
        { id: 'expert', label: 'Expert', description: '', default_level: 3.5 },
      ],
    },
    topics: [],
    sources: [],
  }
}

interface MockDraftServer {
  state: SubjectDraftState | null
  requests: Array<{ method: string; path: string; body: any }>
  scriptedProposals: Array<Record<string, any> | null>
  grounded: boolean
  searchPrimaryOk: boolean
  createCount: number
  fetch: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
  startStreamResponse: () => Response
  messageStreamResponse: () => Response
}

function createDraftServer(
  options: { groundedInitially?: boolean; searchPrimaryOk?: boolean } = {},
): MockDraftServer {
  const server: MockDraftServer = {
    state: null,
    requests: [],
    scriptedProposals: [],
    grounded: Boolean(options.groundedInitially),
    searchPrimaryOk: options.searchPrimaryOk !== false,
    createCount: 0,
    fetch: async () => json({ detail: 'Not found' }, 404),
    startStreamResponse: () => new Response('', { status: 500 }),
    messageStreamResponse: () => new Response('', { status: 500 }),
  }

  const baseDoc = initialDoc()

  const makeProposal = (
    raw: Record<string, any>,
    draft: SubjectDraftState,
  ): DraftProposal => ({
    id: `prop-${draft.proposals.length + Math.random().toString(16).slice(2, 8)}`,
    draft_id: draft.draft_id,
    base_revision: draft.revision,
    section: raw.section,
    field_key: raw.section === 'goal' ? 'subject.goal' : raw.section,
    topic_id: raw.topic_id ?? null,
    value: raw.value,
    summary: raw.summary ?? `Proposed update to ${raw.section}`,
    rationale: raw.rationale ?? '',
    source_ids: raw.source_ids ?? [],
    status: raw.status ?? 'pending',
    stale_reason: raw.stale_reason ?? null,
    needs_review: false,
    review_reason: null,
    user_value: null,
    accepted_value: null,
    created_at: '2026-01-01T00:00:00Z',
    resolved_at: null,
  })

  const finalFromState = (state: SubjectDraftState, extra: Record<string, any> = {}) => ({
    ...state,
    thread_id: state.thread_id,
    assistant_message: extra.assistant_message ?? 'Builder reply',
    proposal: extra.proposal ?? state.proposals[state.proposals.length - 1] ?? null,
    ...extra,
  })

  const buildStreamResponse = (
    state: SubjectDraftState,
    proposalRaw: Record<string, any> | null,
    assistantMessage: string,
  ) => {
    let proposal: DraftProposal | null = null
    if (proposalRaw) {
      proposal = makeProposal(proposalRaw, state)
      state.proposals = [
        ...state.proposals.map((p) =>
          (p.status === 'pending' || p.status === 'stale') && p.section === proposal!.section
            ? { ...p, status: 'superseded' as const }
            : p,
        ),
        proposal,
      ]
      state.pending_proposals = state.proposals.filter((p) => p.status === 'pending')
      state.latest_proposal = proposal
    }
    state.messages = [
      ...state.messages,
      {
        id: `msg-a-${state.messages.length}`,
        draft_id: state.draft_id,
        role: 'assistant',
        content: assistantMessage,
        metadata: { proposal_id: proposal?.id ?? null },
        position: state.messages.length,
        created_at: '2026-01-01T00:00:00Z',
      },
    ]
    state.updated_at = '2026-01-01T00:00:00Z'
    server.state = state
    const final = finalFromState(state, { assistant_message: assistantMessage, proposal })
    const chunks = [
      sseEvent('stage', {
        stage: 'draft_section',
        label: 'Drafting Draft Section',
        status: 'done',
        timestamp: '2026-01-01T00:00:00Z',
      }),
      ...(assistantMessage
        ? [sseEvent('token', { text: assistantMessage, thread_id: state.draft_id })]
        : []),
      ...(proposal
        ? [
            sseEvent('interrupt', {
              interrupt_id: proposal.id,
              thread_id: state.draft_id,
              payload: {
                kind: 'subject_draft_proposal',
                draft_id: state.draft_id,
                proposal,
                proposals: state.proposals,
                draft: state.draft,
                revision: state.revision,
                messages: state.messages,
                grounding_ready: state.grounding_ready,
                search_primary_ok: state.search_primary_ok,
                read_sources: state.read_sources,
                search_errors: state.search_errors,
                status: state.status,
              },
            }),
          ]
        : []),
      sseEvent('final', final),
      sseEvent('done', {
        thread_id: state.draft_id,
        draft_id: state.draft_id,
        interrupted: Boolean(proposal),
        aborted: false,
        created_subject_id: null,
      }),
    ]
    return createChunkedSseResponse(chunks)
  }

  const newDraftState = (): SubjectDraftState => ({
    id: 'draft-1',
    draft_id: 'draft-1',
    thread_id: 'draft-1',
    status: 'draft',
    revision: 1,
    draft: JSON.parse(JSON.stringify(baseDoc)),
    subject: JSON.parse(JSON.stringify(baseDoc.subject)),
    topics: [],
    sources: [],
    proposals: [],
    pending_proposals: [],
    latest_proposal: null,
    messages: [],
    conversation: [],
    research: {
      grounding_ready: server.grounded,
      search_primary_ok: server.grounded && server.searchPrimaryOk,
      read_sources: server.grounded
        ? [
            {
              source_id: 'PY-DOCS',
              id: 'PY-DOCS',
              title: 'Python Docs',
              url: 'https://docs.python.org/3/',
              kind: 'web_page',
              excerpt: 'Python implements iteration with the iterator protocol.',
            },
          ]
        : [],
      search_errors: server.grounded
        ? []
        : [
            {
              code: 'missing_key',
              provider: 'tavily',
              status_code: null,
              message: 'No API key configured for search provider tavily.',
              settings_url: '#/settings/search',
            },
          ],
    },
    grounding_ready: server.grounded,
    search_primary_ok: server.grounded && server.searchPrimaryOk,
    read_sources: server.grounded
      ? [
          {
            source_id: 'PY-DOCS',
            id: 'PY-DOCS',
            title: 'Python Docs',
            url: 'https://docs.python.org/3/',
            kind: 'web_page',
            excerpt: 'Python implements iteration with the iterator protocol.',
          },
        ]
      : [],
    search_sources: [],
    search_errors: server.grounded
      ? []
      : [
          {
            code: 'missing_key',
            provider: 'tavily',
            status_code: null,
            message: 'No API key configured for search provider tavily.',
            settings_url: '#/settings/search',
          },
        ],
    created_subject_id: null,
    handoff: null,
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  })

  server.startStreamResponse = () => {
    const state = newDraftState()
    const prompt = String(
      server.requests.filter((r) => r.path === '/api/subject-drafts/stream').at(-1)?.body?.message ?? '',
    )
    state.messages = [
      {
        id: 'msg-u-0',
        draft_id: state.draft_id,
        role: 'user',
        content: prompt,
        metadata: {},
        position: 0,
        created_at: '2026-01-01T00:00:00Z',
      },
    ]
    const proposalRaw = server.scriptedProposals.shift() ?? null
    return buildStreamResponse(
      state,
      proposalRaw,
      proposalRaw ? 'Here is my first proposal for review.' : 'Tell me more about your goal.',
    )
  }

  server.messageStreamResponse = () => {
    if (!server.state) return json({ detail: 'No draft' }, 404)
    const body = server.requests.filter((r) => r.path.endsWith('/messages')).at(-1)?.body ?? {}
    const state = JSON.parse(JSON.stringify(server.state)) as SubjectDraftState
    if (body.message) {
      state.messages = [
        ...state.messages,
        {
          id: `msg-u-${state.messages.length}`,
          draft_id: state.draft_id,
          role: 'user',
          content: body.message,
          metadata: {},
          position: state.messages.length,
          created_at: '2026-01-01T00:00:00Z',
        },
      ]
    }
    const proposalRaw = server.scriptedProposals.shift() ?? null
    return buildStreamResponse(
      state,
      proposalRaw,
      proposalRaw ? 'Here is an updated proposal.' : 'Noted.',
    )
  }

  const applyGoalValue = (draft: SubjectDraftDocument, value: any) => {
    const goal = value && typeof value === 'object' ? value : { purpose: String(value ?? '') }
    draft.subject = {
      ...draft.subject,
      goal: { ...(draft.subject.goal as any), ...goal },
    }
  }

  const applyCadenceValue = (draft: SubjectDraftDocument, value: any) => {
    const cadence = value && typeof value === 'object' ? value : {}
    draft.subject = {
      ...draft.subject,
      cadence: { ...(draft.subject.cadence as any), ...cadence },
    }
  }

  server.fetch = async (input, init) => {
    const rawUrl =
      typeof input === 'string'
        ? input
        : input instanceof URL
          ? input.toString()
          : input.url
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

    if (parsed.pathname === '/api/subject-drafts' && method === 'GET') {
      return json(server.state && server.state.status === 'draft' ? [server.state] : [])
    }
    if (parsed.pathname === '/api/subject-drafts' && method === 'POST') {
      const state = newDraftState()
      server.state = state
      return json(state, 201)
    }
    if (parsed.pathname === '/api/subject-drafts/stream' && method === 'POST') {
      return server.startStreamResponse()
    }
    if (parsed.pathname === '/api/subject-drafts/draft-1' && method === 'GET') {
      if (!server.state) return json({ detail: 'Not found' }, 404)
      return json(server.state)
    }
    if (parsed.pathname === '/api/subject-drafts/draft-1' && method === 'PATCH') {
      if (!server.state) return json({ detail: 'Not found' }, 404)
      const state = JSON.parse(JSON.stringify(server.state)) as SubjectDraftState
      if (body?.revision !== undefined && body.revision !== state.revision) {
        return json(
          {
            detail: `Subject Draft 'draft-1' is at revision ${state.revision}; reload before applying edits.`,
            error: { code: 'DRAFT_REVISION_CONFLICT', message: 'Conflict' },
          },
          409,
        )
      }
      state.draft = body.draft
      state.subject = body.draft.subject
      state.topics = body.draft.topics
      state.sources = body.draft.sources
      state.revision += 1
      // Mirror backend overlap behavior: pending proposals become stale when edited.
      const goalChanged =
        JSON.stringify(state.draft.subject.goal) !==
        JSON.stringify(JSON.parse(JSON.stringify(server.state.draft.subject.goal)))
      if (goalChanged) {
        state.proposals = state.proposals.map((p) =>
          p.section === 'goal' && p.status === 'pending'
            ? {
                ...p,
                status: 'stale',
                stale_reason:
                  'Draft was edited while this proposal was pending; review the latest draft or regenerate.',
              }
            : p,
        )
      }
      state.pending_proposals = state.proposals.filter((p) => p.status === 'pending')
      state.latest_proposal = state.pending_proposals.at(-1) ?? null
      server.state = state
      return json(state)
    }
    if (parsed.pathname === '/api/subject-drafts/draft-1/messages' && method === 'POST') {
      return server.messageStreamResponse()
    }
    const acceptMatch = parsed.pathname.match(
      /^\/api\/subject-drafts\/draft-1\/proposals\/([^/]+)\/(accept|decline|edit)$/,
    )
    if (acceptMatch && method === 'POST' && server.state) {
      const [, proposalId, action] = acceptMatch
      const state = JSON.parse(JSON.stringify(server.state)) as SubjectDraftState
      const prop = state.proposals.find((p) => p.id === proposalId)
      if (!prop) return json({ detail: 'Proposal not found' }, 404)
      if (action === 'decline') {
        prop.status = 'declined'
        prop.resolved_at = '2026-01-01T00:00:00Z'
      } else if (action === 'edit') {
        prop.user_value = body?.value
      } else {
        if (body?.revision !== undefined && body.revision !== state.revision) {
          return json({ detail: 'Conflict', error: { code: 'DRAFT_REVISION_CONFLICT' } }, 409)
        }
        if (prop.status === 'stale') {
          return json(
            {
              detail: 'This proposal is stale because the draft changed.',
              error: { code: 'PROPOSAL_STALE', message: 'Stale' },
            },
            409,
          )
        }
        const value = 'value' in (body ?? {}) ? body.value : prop.value
        if (prop.section === 'goal') applyGoalValue(state.draft, value)
        if (prop.section === 'cadence') applyCadenceValue(state.draft, value)
        prop.status = 'accepted'
        prop.accepted_value = value
        prop.resolved_at = '2026-01-01T00:00:00Z'
        state.revision += 1
      }
      state.subject = state.draft.subject
      state.topics = state.draft.topics
      state.sources = state.draft.sources
      state.pending_proposals = state.proposals.filter((p) => p.status === 'pending')
      server.state = state
      return json(state)
    }
    if (parsed.pathname === '/api/subject-drafts/draft-1/research' && method === 'POST') {
      if (!server.state) return json({ detail: 'Not found' }, 404)
      const state = JSON.parse(JSON.stringify(server.state)) as SubjectDraftState
      if (server.grounded) {
        state.grounding_ready = true
        state.search_primary_ok = server.searchPrimaryOk
        state.research = {
          ...(state.research ?? {}),
          grounding_ready: true,
          search_primary_ok: server.searchPrimaryOk,
        }
        state.search_errors = server.searchPrimaryOk
          ? []
          : [
              {
                code: 'missing_key',
                provider: 'tavily',
                status_code: null,
                message: 'No API key configured for search provider tavily.',
                settings_url: '#/settings/search',
              },
            ]
        state.read_sources = [
          {
            source_id: 'PY-DOCS',
            id: 'PY-DOCS',
            title: 'Python Docs',
            url: 'https://docs.python.org/3/',
            kind: 'web_page',
            excerpt: 'Python implements iteration with the iterator protocol.',
          },
        ]
      }
      server.state = state
      return json(state)
    }
    if (parsed.pathname === '/api/subject-drafts/draft-1/create' && method === 'POST') {
      if (!server.state) return json({ detail: 'Not found' }, 404)
      if (!server.state.grounding_ready || !server.state.search_primary_ok) {
        return json(
          {
            detail:
              'Create Subject requires grounded source material from a successful keyed web search for the current scope. Configure a working search provider and retry research before creating the Subject.',
            error: { code: 'GROUNDING_REQUIRED', message: 'Grounding required' },
          },
          409,
        )
      }
      server.createCount += 1
      const createdState = JSON.parse(JSON.stringify(server.state)) as SubjectDraftState
      createdState.status = 'created'
      createdState.created_subject_id = 'python-prep'
      createdState.handoff = {
        draft_id: 'draft-1',
        subject_id: 'python-prep',
        accepted_recommendations: [],
        sources: [],
      }
      server.state = createdState
      return json(
        {
          ...SUBJECT_RESPONSE,
          created_subject_id: 'python-prep',
          subject: SUBJECT_RESPONSE,
          subject_id: 'python-prep',
          idempotent: server.createCount > 1,
          draft: createdState,
          handoff: createdState.handoff,
          handoff_error: null,
        },
        201,
      )
    }
    return json({ detail: 'Not found' }, 404)
  }

  return server
}

function goalProposal(overrides: Record<string, any> = {}) {
  return {
    section: 'goal',
    summary: 'Set a concrete Subject Goal before planning milestones.',
    rationale: 'The learner mentioned backend interviews.',
    value: {
      purpose: 'Backend interviews',
      urgency: 'high',
      target_depth: 'deep',
      target_date: null,
      coaching_profile: '',
    },
    source_ids: ['PY-DOCS'],
    ...overrides,
  }
}

function topicProposal() {
  return {
    section: 'topic',
    summary: 'Start with iterators.',
    value: {
      id: 'python-prep.core',
      title: 'Core Language',
      description: 'Syntax and runtime',
      order_index: 0,
      subtopics: [
        {
          id: 'python-prep.core.iterators',
          title: 'Iterators',
          description: 'Lazy iteration',
          order_index: 0,
          tier: 'core',
          outcomes: {},
          prerequisites: [],
          source_ids: [],
        },
      ],
    },
  }
}

function cadenceProposal(overrides: Record<string, any> = {}) {
  return {
    section: 'cadence',
    summary: 'Set a weekly cadence with four sessions per week.',
    value: {
      frequency: 'weekly',
      target_session_minutes: 30,
      days_between_nudges: 7,
      sessions_per_week: 4,
      preferred_days: [],
    },
    ...overrides,
  }
}

function milestonesProposal() {
  return {
    section: 'milestones',
    summary: 'Use two focused mastery milestones.',
    value: [
      { id: 'base', label: 'Base', description: 'Core syntax', default_level: 1.5 },
      { id: 'expert', label: 'Expert', description: 'Deep mastery', default_level: 3.5 },
    ],
  }
}

describe('Spec 6 #45 Conversational Subject Draft and creation', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    window.localStorage.clear()
  })

  it('guides one proposal at a time, shares edits across both views, accepts or declines, and restores after reload', async () => {
    const user = userEvent.setup()
    const server = createDraftServer({ groundedInitially: true })
    server.scriptedProposals = [goalProposal(), topicProposal()]
    vi.stubGlobal('fetch', server.fetch)
    const onCreated = vi.fn()

    const { unmount } = render(
      <SubjectCreatorModal open onOpenChange={() => {}} onCreated={onCreated} />,
    )
    expect(screen.getByRole('tab', { name: /ai builder/i })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    await user.type(screen.getByLabelText('Curriculum prompt'), 'Learn Python for backend work')
    await user.click(screen.getByRole('button', { name: /draft subject curriculum/i }))

    await screen.findByTestId('subject-draft-workspace')
    await screen.findByText('Learn Python for backend work')
    const proposalCard = await screen.findByTestId('subject-draft-proposal-card')
    expect(proposalCard).toHaveAttribute('data-proposal-status', 'pending')
    expect(proposalCard).toHaveTextContent(/Proposed Subject Goal/i)
    expect(proposalCard).toHaveTextContent('The learner mentioned backend interviews.')
    expect(within(proposalCard).getByTestId('subject-draft-proposal-sources')).toHaveTextContent(
      'iterator protocol',
    )

    // Pending proposal is highlighted in full form without changing current values.
    const fullForm = screen.getByTestId('subject-draft-full-form')
    expect(within(fullForm).getByLabelText('Draft Subject Goal Purpose')).toHaveValue('')
    expect(fullForm.querySelector('[data-pending-change="subject.goal"]')).toBeTruthy()
    expect(within(fullForm).getByText(/pending change/i)).toBeInTheDocument()

    // Editing proposal value updates the pending highlight in the full form view.
    const proposedGoalInput = within(proposalCard).getByLabelText('Proposed Goal Purpose')
    await user.clear(proposedGoalInput)
    await user.type(proposedGoalInput, 'Staff backend interviews')
    await waitFor(() => {
      expect(fullForm).toHaveTextContent('purpose: Staff backend interviews')
    })
    expect(within(fullForm).getByLabelText('Draft Subject Goal Purpose')).toHaveValue('')

    await user.click(within(proposalCard).getByRole('button', { name: /accept proposal/i }))
    await waitFor(() => expect(server.requests.some((r) => r.method === 'POST' && r.path.endsWith('/accept'))).toBe(true))
    const acceptedBody = server.requests.find((r) => r.path.endsWith('/accept'))?.body
    expect(acceptedBody.value.purpose).toBe('Staff backend interviews')
    await waitFor(() => {
      expect(within(fullForm).getByLabelText('Draft Subject Goal Purpose')).toHaveValue(
        'Staff backend interviews',
      )
    })
    expect(screen.queryByTestId('subject-draft-proposal-card')).not.toBeInTheDocument()

    // Discuss the next section; decline without changing the draft.
    await user.type(screen.getByLabelText('Message Subject Builder'), 'Propose the first topic')
    await user.click(screen.getByRole('button', { name: /send message/i }))
    const topicCard = await screen.findByTestId('subject-draft-proposal-card')
    expect(topicCard).toHaveTextContent(/Proposed Topic/i)
    expect(within(topicCard).getByLabelText('Proposed Topic Title')).toHaveValue('Core Language')
    await user.click(within(topicCard).getByRole('button', { name: /decline proposal/i }))
    await waitFor(() =>
      expect(server.requests.some((r) => r.method === 'POST' && r.path.endsWith('/decline'))).toBe(true),
    )
    await waitFor(() =>
      expect(screen.queryByTestId('subject-draft-proposal-card')).not.toBeInTheDocument(),
    )
    expect(server.state?.draft.topics).toHaveLength(0)

    // Reload restores the same persisted draft and conversation.
    expect(window.localStorage.getItem(SUBJECT_DRAFT_STORAGE_KEY)).toBe('draft-1')
    unmount()
    render(<SubjectCreatorModal open onOpenChange={() => {}} onCreated={onCreated} />)
    await screen.findByTestId('subject-draft-workspace')
    expect(await screen.findByText('Learn Python for backend work')).toBeInTheDocument()
    expect(screen.getByText('Propose the first topic')).toBeInTheDocument()
    expect(screen.getByLabelText('Draft Subject Goal Purpose')).toHaveValue(
      'Staff backend interviews',
    )
  })

  it('keeps concurrent full-form edits, shows stale proposals for review or regeneration, and preserves title edits', async () => {
    const user = userEvent.setup()
    const server = createDraftServer({ groundedInitially: true })
    server.scriptedProposals = [goalProposal()]
    vi.stubGlobal('fetch', server.fetch)

    render(<SubjectCreatorModal open onOpenChange={() => {}} onCreated={() => {}} />)
    await user.click(screen.getByRole('tab', { name: /ai builder/i }))
    await user.type(screen.getByLabelText('Curriculum prompt'), 'Learn Python')
    await user.click(screen.getByRole('button', { name: /draft subject curriculum/i }))
    await screen.findByTestId('subject-draft-proposal-card')

    // Full form edits persist; the overlapping goal edit marks the pending proposal stale.
    const fullForm = screen.getByTestId('subject-draft-full-form')
    const titleInput = within(fullForm).getByLabelText('Draft Subject Title')
    await user.clear(titleInput)
    await user.type(titleInput, 'Python Prep')
    await user.tab()
    const purposeInput = within(fullForm).getByLabelText('Draft Subject Goal Purpose')
    await user.clear(purposeInput)
    await user.type(purposeInput, 'Latest learner edit')
    await user.tab()
    await waitFor(() => {
      const staleCard = screen.getByTestId('subject-draft-proposal-card')
      expect(staleCard).toHaveAttribute('data-proposal-status', 'stale')
    })
    await waitFor(() => {
      const patches = server.requests.filter((r) => r.method === 'PATCH')
      expect(patches.length).toBeGreaterThan(0)
      expect(patches.at(-1)?.body.draft.subject.goal.purpose).toBe('Latest learner edit')
    })
    expect(server.state?.draft.subject.title).toBe('Python Prep')
    const staleCard = screen.getByTestId('subject-draft-proposal-card')
    expect(staleCard).toHaveTextContent(/stale because the draft changed/i)
    expect(within(staleCard).queryByRole('button', { name: /accept proposal/i })).not.toBeInTheDocument()

    // Regenerate requests a fresh proposal from the latest persisted draft.
    server.scriptedProposals = [goalProposal({ value: { ...goalProposal().value, purpose: 'Regenerated goal' } })]
    await user.click(within(staleCard).getByRole('button', { name: /regenerate proposal/i }))
    const freshCard = await screen.findByTestId('subject-draft-proposal-card')
    expect(freshCard).toHaveAttribute('data-proposal-status', 'pending')
    expect(within(freshCard).getByLabelText('Proposed Goal Purpose')).toHaveValue('Regenerated goal')
    const messageCall = server.requests.find((r) => r.method === 'POST' && r.path.endsWith('/messages'))
    expect(messageCall?.body.message).toMatch(/regenerate/i)
    expect(server.requests.filter((r) => r.method === 'PATCH').at(-1)?.body.draft.subject.title).toBe(
      'Python Prep',
    )
  })

  it('blocks Create Subject until sourced research succeeds, offers Settings recovery, and creates atomically', async () => {
    const user = userEvent.setup()
    const server = createDraftServer({ groundedInitially: false })
    server.scriptedProposals = [goalProposal()]
    vi.stubGlobal('fetch', server.fetch)
    const onCreated = vi.fn()
    const onOpenSettings = vi.fn()

    render(
      <SubjectCreatorModal
        open
        onOpenChange={() => {}}
        onCreated={onCreated}
        onOpenSettings={onOpenSettings}
      />,
    )
    await user.click(screen.getByRole('tab', { name: /ai builder/i }))
    await user.type(screen.getByLabelText('Curriculum prompt'), 'Python iterators')
    await user.click(screen.getByRole('button', { name: /draft subject curriculum/i }))

    await screen.findByTestId('subject-draft-grounding-blocked')
    expect(screen.getByTestId('subject-draft-grounding-blocked')).toHaveTextContent(
      /Create Subject blocked: source grounding required/i,
    )
    expect(screen.getByRole('button', { name: /create subject/i })).toBeDisabled()
    expect(screen.getByTestId('search-error-banner')).toHaveTextContent(/missing_key/i)

    // Search settings recovery action is exposed from the blocked state.
    await user.click(screen.getByRole('button', { name: /open search settings/i }))
    expect(onOpenSettings).toHaveBeenCalledWith('search')

    // Fixing search and retrying research unblocks creation without losing draft work.
    server.grounded = true
    await user.click(screen.getByRole('button', { name: /retry research/i }))
    await waitFor(() =>
      expect(server.requests.some((r) => r.method === 'POST' && r.path.endsWith('/research'))).toBe(
        true,
      ),
    )
    await waitFor(() => expect(screen.getByRole('button', { name: /create subject/i })).toBeEnabled())
    expect(screen.getByTestId('subject-draft-read-sources')).toHaveTextContent('iterator protocol')
    expect(screen.getByTestId('subject-draft-proposal-card')).toHaveTextContent(/Proposed Subject Goal/i)

    // Fill required metadata and create once.
    const fullForm = screen.getByTestId('subject-draft-full-form')
    const idInput = within(fullForm).getByLabelText('Draft Subject ID')
    const titleInput = within(fullForm).getByLabelText('Draft Subject Title')
    await user.type(titleInput, 'Python Prep')
    await user.type(idInput, 'python-prep')
    await user.tab()
    await user.click(screen.getByRole('button', { name: /create subject/i }))
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith(SUBJECT_RESPONSE))
    expect(server.requests.filter((r) => r.path.endsWith('/create'))).toHaveLength(1)
    expect(server.createCount).toBe(1)
    expect(window.localStorage.getItem(SUBJECT_DRAFT_STORAGE_KEY)).toBeNull()
  })

  it('keeps Create Subject blocked for local-only research until keyed search succeeds', async () => {
    const user = userEvent.setup()
    const server = createDraftServer({ groundedInitially: true, searchPrimaryOk: false })
    server.scriptedProposals = [goalProposal()]
    vi.stubGlobal('fetch', server.fetch)
    const onOpenSettings = vi.fn()

    render(
      <SubjectCreatorModal
        open
        onOpenChange={() => {}}
        onCreated={() => {}}
        onOpenSettings={onOpenSettings}
      />,
    )
    await user.type(screen.getByLabelText('Curriculum prompt'), 'Python iterators')
    await user.click(screen.getByRole('button', { name: /draft subject curriculum/i }))

    await screen.findByTestId('subject-draft-grounding-blocked')
    expect(screen.getByTestId('subject-draft-grounding-blocked')).toHaveTextContent(
      /keyed search provider/i,
    )
    expect(screen.getByText('Needs keyed search')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /create subject/i })).toBeDisabled()
    expect(screen.getByTestId('subject-draft-read-sources')).toHaveTextContent('iterator protocol')

    await user.click(screen.getByRole('button', { name: /open search settings/i }))
    expect(onOpenSettings).toHaveBeenCalledWith('search')

    server.searchPrimaryOk = true
    await user.click(screen.getByRole('button', { name: /retry research/i }))
    await waitFor(() => expect(screen.getByRole('button', { name: /create subject/i })).toBeEnabled())
    expect(screen.getByText('Grounded')).toBeInTheDocument()
  })

  it('opens chat-first by default, keeps manual form secondary, and calls only the Subject Draft stream', async () => {
    const user = userEvent.setup()
    const server = createDraftServer({ groundedInitially: true })
    server.scriptedProposals = [goalProposal()]
    vi.stubGlobal('fetch', server.fetch)

    render(<SubjectCreatorModal open onOpenChange={() => {}} onCreated={() => {}} />)

    expect(screen.getByRole('tab', { name: /ai builder/i })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    expect(screen.getByLabelText('Curriculum prompt')).toBeInTheDocument()
    expect(screen.queryByLabelText(/subject title/i)).not.toBeInTheDocument()

    await user.type(screen.getByLabelText('Curriculum prompt'), 'Learn Python')
    await user.click(screen.getByRole('button', { name: /draft subject curriculum/i }))
    await screen.findByTestId('subject-draft-workspace')
    expect(
      server.requests.some((r) => r.path === '/api/subject-drafts/stream' && r.method === 'POST'),
    ).toBe(true)
    expect(server.requests.some((r) => r.path.startsWith('/api/onboarding/'))).toBe(false)

    // Manual form remains available as a secondary tab.
    const dialog = screen.getByRole('dialog')
    await user.click(within(dialog).getByRole('tab', { name: /manual form/i }))
    expect(within(dialog).getByLabelText(/subject title/i)).toBeInTheDocument()
  })

  it('edits sessions_per_week in proposals and supports add/remove of individual milestones', async () => {
    const user = userEvent.setup()
    const server = createDraftServer({ groundedInitially: true })
    server.scriptedProposals = [milestonesProposal()]
    vi.stubGlobal('fetch', server.fetch)

    render(<SubjectCreatorModal open onOpenChange={() => {}} onCreated={() => {}} />)
    await user.type(screen.getByLabelText('Curriculum prompt'), 'Learn Python')
    await user.click(screen.getByRole('button', { name: /draft subject curriculum/i }))

    // Remove any individual draft milestone, not only the last one.
    const fullForm = await screen.findByTestId('subject-draft-full-form')
    expect(within(fullForm).getByLabelText('Milestone label 2')).toHaveValue('Comfortable')
    await user.click(within(fullForm).getByRole('button', { name: /remove milestone 2/i }))
    expect(within(fullForm).getByLabelText('Milestone label 1')).toHaveValue('Base')
    expect(within(fullForm).getByLabelText('Milestone label 2')).toHaveValue('Expert')
    expect(within(fullForm).queryByLabelText('Milestone label 3')).not.toBeInTheDocument()
    await user.click(within(fullForm).getByRole('button', { name: /add milestone/i }))
    expect(within(fullForm).getByLabelText('Milestone label 3')).toHaveValue('')

    // Proposal editor also supports per-item milestone removal and addition.
    const proposalCard = await screen.findByTestId('subject-draft-proposal-card')
    expect(within(proposalCard).getByLabelText('Proposed Milestone Label 2')).toHaveValue('Expert')
    await user.click(within(proposalCard).getByRole('button', { name: /remove proposed milestone 1/i }))
    expect(within(proposalCard).queryByLabelText('Proposed Milestone Label 2')).not.toBeInTheDocument()
    await user.click(within(proposalCard).getByRole('button', { name: /add proposed milestone/i }))
    expect(within(proposalCard).getByLabelText('Proposed Milestone Label 2')).toHaveValue('')

    // Cadence proposal exposes and persists sessions_per_week.
    await user.click(within(proposalCard).getByRole('button', { name: /decline proposal/i }))
    server.scriptedProposals = [cadenceProposal()]
    await user.type(screen.getByLabelText('Message Subject Builder'), 'Propose cadence')
    await user.click(screen.getByRole('button', { name: /send message/i }))
    const cadenceCard = await screen.findByTestId('subject-draft-proposal-card')
    const sessionsInput = within(cadenceCard).getByLabelText('Proposed Sessions Per Week')
    expect(sessionsInput).toHaveValue(4)
    await user.clear(sessionsInput)
    await user.type(sessionsInput, '5')
    await user.click(within(cadenceCard).getByRole('button', { name: /accept proposal/i }))
    await waitFor(() =>
      expect(within(fullForm).getByLabelText('Draft Sessions Per Week')).toHaveValue(5),
    )
  })
})
