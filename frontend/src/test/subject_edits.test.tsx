import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SubjectEditModal } from '../features/subjects/SubjectEditModal'
import type { SubjectResponse } from '../api/types'
import type {
  SubjectDraftDocument,
  SubjectDraftProposal,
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
    topic_count: 1,
    subtopic_count: 2,
    notes_count: 0,
    due_flashcard_count: 0,
    average_mastery: 0,
    has_active_session: false,
    latest_activity_at: null,
  },
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

function baseDoc(): SubjectDraftDocument {
  return {
    subject: {
      id: 'algo',
      title: 'Algorithms',
      description: 'Graph algorithms',
      order_index: 0,
      goal: {
        purpose: 'Pass interviews',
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
        },
      ],
    },
    topics: [
      {
        id: 'algo.graphs',
        title: 'Graphs',
        description: '',
        order_index: 0,
        subtopics: [
          {
            id: 'algo.graphs.bfs',
            title: 'BFS',
            description: 'Breadth-first search',
            order_index: 0,
            tier: 'core',
            outcomes: { o1: 'Traverse level by level' },
            prerequisites: [],
            source_ids: ['SRC-GRAPHS'],
          },
          {
            id: 'algo.graphs.extra',
            title: 'Extra',
            description: 'Unstudied extra',
            order_index: 1,
            tier: 'core',
            outcomes: { o1: 'Something optional' },
            prerequisites: [],
            source_ids: ['SRC-GRAPHS'],
          },
        ],
      },
    ],
    sources: [
      {
        id: 'SRC-GRAPHS',
        title: 'Graph Notes',
        url: 'https://example.com/graphs',
        authority_type: 'reference',
        evidence_quality: 'reference',
        read: true,
      },
    ],
  }
}

function emptyDiff() {
  return { changes: [], has_changes: false, counts: {} }
}

function makeProposal(state: SubjectEditState, raw: Record<string, any>): SubjectDraftProposal {
  return {
    id: `prop-${state.proposals.length + 1}`,
    draft_id: state.draft_id,
    base_revision: state.revision,
    section: raw.section,
    field_key: raw.section,
    topic_id: raw.topic_id ?? null,
    value: raw.value,
    summary: raw.summary ?? `Proposed update to ${raw.section}`,
    rationale: raw.rationale ?? '',
    source_ids: raw.source_ids ?? [],
    status: raw.status ?? 'pending',
    stale_reason: null,
    needs_review: false,
    review_reason: null,
    user_value: null,
    accepted_value: null,
    created_at: '2026-01-01T00:00:00Z',
    resolved_at: null,
  }
}

function makeEditState(overrides: Partial<SubjectEditState> = {}): SubjectEditState {
  const doc = baseDoc()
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
    base_draft: baseDoc(),
    base_fingerprint: 'fp-1',
    diff: emptyDiff(),
    has_changes: false,
    can_apply: false,
    proposals: [],
    pending_proposals: [],
    latest_proposal: null,
    messages: [],
    conversation: [],
    grounding_ready: false,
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

function createEditServer(options: {
  scriptedProposals?: Array<Record<string, any>>
  initial?: SubjectEditState | null
} = {}) {
  const server = {
    state: options.initial ?? null,
    live: JSON.parse(JSON.stringify(SUBJECT)) as SubjectResponse,
    requests: [] as Array<{ method: string; path: string; body: any }>,
    scriptedProposals: [...(options.scriptedProposals ?? [])],
    applyCount: 0,
    fetch: async (_input: RequestInfo | URL, _init?: RequestInit): Promise<Response> =>
      json({ detail: 'Not found' }, 404),
  }

  const streamResponse = (state: SubjectEditState, proposalRaw: Record<string, any> | null) => {
    const next = JSON.parse(JSON.stringify(state)) as SubjectEditState
    let proposal: SubjectDraftProposal | null = null
    const assistantMessage = proposalRaw
      ? 'Here is the proposed change to review.'
      : 'Noted, no draft change proposed.'
    if (proposalRaw) {
      proposal = makeProposal(next, proposalRaw)
      next.proposals = [
        ...next.proposals.map((p) =>
          p.status === 'pending' && p.section === proposal!.section
            ? { ...p, status: 'superseded' as const }
            : p,
        ),
        proposal,
      ]
      next.pending_proposals = next.proposals.filter((p) => p.status === 'pending')
      next.latest_proposal = proposal
    }
    next.messages = [
      ...next.messages,
      {
        id: `msg-a-${next.messages.length}`,
        draft_id: next.draft_id,
        role: 'assistant',
        content: assistantMessage,
        metadata: { proposal_id: proposal?.id ?? null },
        position: next.messages.length,
        created_at: '2026-01-01T00:00:00Z',
      },
    ]
    next.updated_at = '2026-01-01T00:00:00Z'
    server.state = next
    const chunks = [
      sseEvent('stage', {
        stage: 'draft_section',
        label: 'Drafting Draft Section',
        status: 'done',
        timestamp: '2026-01-01T00:00:00Z',
      }),
      sseEvent('token', { text: assistantMessage, thread_id: next.draft_id }),
      ...(proposal
        ? [
            sseEvent('interrupt', {
              interrupt_id: proposal.id,
              thread_id: next.draft_id,
              payload: {
                kind: 'subject_draft_proposal',
                ...next,
                proposal,
                revision: next.revision,
                diff: next.diff,
                has_changes: next.has_changes,
                can_apply: next.can_apply,
              },
            }),
          ]
        : []),
      sseEvent('final', {
        ...next,
        assistant_message: assistantMessage,
        proposal,
        thread_id: next.thread_id,
        draft_id: next.draft_id,
      }),
      sseEvent('done', {
        thread_id: next.draft_id,
        draft_id: next.draft_id,
        interrupted: Boolean(proposal),
        aborted: false,
        created_subject_id: 'algo',
      }),
    ]
    return createChunkedSseResponse(chunks)
  }

  const subjectFromDoc = (doc: SubjectDraftDocument): SubjectResponse => ({
    ...server.live,
    title: String(doc.subject.title ?? server.live.title),
    description: String(doc.subject.description ?? server.live.description),
    goal: doc.subject.goal as any,
    cadence: doc.subject.cadence as any,
    milestones: doc.subject.milestones as any,
  })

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

    if (parsed.pathname === '/api/subject-edits' && method === 'GET') {
      return json(server.state && server.state.status === 'editing' ? [server.state] : [])
    }
    if (parsed.pathname === '/api/subject-edits' && method === 'POST') {
      const state = makeEditState()
      if (options.initial) {
        server.state = JSON.parse(JSON.stringify(options.initial)) as SubjectEditState
      } else {
        server.state = state
      }
      return json(server.state, 201)
    }
    if (parsed.pathname === '/api/subject-edits/edit-1' && method === 'GET') {
      if (!server.state) return json({ detail: 'Not found' }, 404)
      return json(server.state)
    }
    if (parsed.pathname === '/api/subject-edits/edit-1' && method === 'PATCH') {
      if (!server.state) return json({ detail: 'Not found' }, 404)
      const next = JSON.parse(JSON.stringify(server.state)) as SubjectEditState
      if (body?.revision !== undefined && body.revision !== next.revision) {
        return json(
          {
            detail: 'Conflict',
            error: { code: 'EDIT_REVISION_CONFLICT', message: 'Conflict' },
          },
          409,
        )
      }
      next.draft = body.draft
      next.subject = next.draft.subject
      next.topics = next.draft.topics
      next.sources = next.draft.sources
      next.revision += 1
      server.state = next
      return json(next)
    }
    if (parsed.pathname === '/api/subject-edits/edit-1/messages' && method === 'POST') {
      if (!server.state) return json({ detail: 'No edit' }, 404)
      const next = JSON.parse(JSON.stringify(server.state)) as SubjectEditState
      if (body?.message) {
        next.messages = [
          ...next.messages,
          {
            id: `msg-u-${next.messages.length}`,
            draft_id: next.draft_id,
            role: 'user',
            content: body.message,
            metadata: {},
            position: next.messages.length,
            created_at: '2026-01-01T00:00:00Z',
          },
        ]
      }
      const proposalRaw = server.scriptedProposals.shift() ?? null
      return streamResponse(next, proposalRaw)
    }
    const proposalMatch = parsed.pathname.match(
      /^\/api\/subject-edits\/edit-1\/proposals\/([^/]+)\/(accept|decline|edit)$/,
    )
    if (proposalMatch && method === 'POST' && server.state) {
      const [, proposalId, action] = proposalMatch
      const next = JSON.parse(JSON.stringify(server.state)) as SubjectEditState
      const prop = next.proposals.find((p) => p.id === proposalId)
      if (!prop) return json({ detail: 'Proposal not found' }, 404)
      if (action === 'decline') {
        prop.status = 'declined'
        prop.resolved_at = '2026-01-01T00:00:00Z'
      } else {
        if (body?.revision !== undefined && body.revision !== next.revision) {
          return json(
            { detail: 'Conflict', error: { code: 'EDIT_REVISION_CONFLICT' } },
            409,
          )
        }
        const value = 'value' in (body ?? {}) ? body.value : prop.value
        if (prop.section === 'subject') {
          next.draft.subject = {
            ...next.draft.subject,
            ...(value && typeof value === 'object' ? value : {}),
          }
        }
        prop.status = 'accepted'
        prop.accepted_value = value
        prop.resolved_at = '2026-01-01T00:00:00Z'
        next.revision += 1
        next.diff = {
          changes: [
            {
              kind: 'subject',
              action: 'updated',
              path: 'subject.title',
              label: 'Subject title',
              before: 'Algorithms',
              after: String(next.draft.subject.title),
            },
            {
              kind: 'subtopic',
              action: 'removed',
              id: 'algo.graphs.bfs',
              title: 'BFS',
              archived_on_apply: true,
            },
          ],
          has_changes: true,
          counts: { subject: 1, subtopic: 1 },
        }
        next.has_changes = true
        next.can_apply = true
      }
      next.subject = next.draft.subject
      next.topics = next.draft.topics
      next.sources = next.draft.sources
      next.pending_proposals = next.proposals.filter((p) => p.status === 'pending')
      next.latest_proposal = next.pending_proposals.at(-1) ?? null
      server.state = next
      return json(next)
    }
    if (parsed.pathname === '/api/subject-edits/edit-1/apply' && method === 'POST') {
      if (!server.state) return json({ detail: 'No edit' }, 404)
      const next = JSON.parse(JSON.stringify(server.state)) as SubjectEditState
      if (body?.revision !== undefined && body.revision !== next.revision) {
        return json(
          {
            detail: 'Revision conflict',
            error: { code: 'EDIT_REVISION_CONFLICT', message: 'Conflict' },
          },
          409,
        )
      }
      server.applyCount += 1
      const updated = subjectFromDoc(next.draft)
      server.live = updated
      const appliedState: SubjectEditState = {
        ...next,
        status: 'applied',
        can_apply: false,
        updated_at: '2026-01-01T00:01:00Z',
      }
      server.state = appliedState
      return json({
        ...updated,
        subject_id: 'algo',
        subject: updated,
        edit_id: 'edit-1',
        idempotent: server.applyCount > 1,
        applied: true,
        diff: next.diff,
        draft: appliedState,
        edit: appliedState,
        handoff: { subject_id: 'algo', accepted_recommendations: [], sources: [] },
        handoff_error: null,
      })
    }
    return json({ detail: 'Not found' }, 404)
  }

  return server
}

describe('Spec 6 #46 AI-assisted Subject editing UI', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    window.localStorage.clear()
  })

  it('stages a diff from Builder proposals without changing live state and applies once', async () => {
    const user = userEvent.setup()
    const server = createEditServer({
      scriptedProposals: [
        {
          section: 'subject',
          summary: 'Rename to match the expanded scope.',
          rationale: 'Learner asked for the clearer title.',
          value: { title: 'Algorithms II' },
        },
      ],
    })
    vi.stubGlobal('fetch', server.fetch)
    const onApplied = vi.fn()

    render(
      <SubjectEditModal
        open
        onOpenChange={() => {}}
        subject={SUBJECT}
        onApplied={onApplied}
      />,
    )

    await screen.findByTestId('subject-draft-workspace')
    expect(screen.getByTestId('subject-edit-diff')).toHaveTextContent(/no changes/i)
    expect(screen.getByRole('button', { name: /apply changes/i })).toBeDisabled()
    expect(window.localStorage.getItem('workbench.subject-edit-id:algo')).toBe('edit-1')

    await user.type(
      screen.getByLabelText('Message Subject Builder'),
      'Rename this subject to Algorithms II.',
    )
    await user.click(screen.getByRole('button', { name: /send message/i }))

    const proposalCard = await screen.findByTestId('subject-draft-proposal-card')
    expect(proposalCard).toHaveTextContent(/Proposed Subject Metadata/i)
    const messageRequest = server.requests.find(
      (r) => r.method === 'POST' && r.path === '/api/subject-edits/edit-1/messages',
    )
    expect(messageRequest?.body.message).toBe('Rename this subject to Algorithms II.')

    await user.click(within(proposalCard).getByRole('button', { name: /accept proposal/i }))
    await waitFor(() => expect(screen.getByRole('button', { name: /apply changes/i })).toBeEnabled())

    const diff = await screen.findByTestId('subject-edit-diff')
    expect(diff).toHaveTextContent('Algorithms II')
    expect(diff).toHaveTextContent(/archived on apply/i)
    expect(diff).toHaveTextContent(/learning history, notes, evidence, packs, and sources are preserved/i)
    expect(within(screen.getByTestId('subject-edit-diff')).getByText(/1 staged|2 staged/i)).toBeInTheDocument()

    // Staged only: the live Subject route was never mutated before Apply.
    expect(server.requests.some((r) => r.path === '/api/subject-edits/edit-1/apply')).toBe(false)
    expect(server.live.title).toBe('Algorithms')
    expect(screen.getByLabelText('Draft Subject ID')).toBeDisabled()

    await user.click(screen.getByRole('button', { name: /apply changes/i }))
    await waitFor(() => expect(onApplied).toHaveBeenCalled())
    const appliedSubject = onApplied.mock.calls[0][0] as SubjectResponse
    expect(appliedSubject.id).toBe('algo')
    expect(appliedSubject.title).toBe('Algorithms II')
    expect(server.live.title).toBe('Algorithms II')
    const applyRequests = server.requests.filter(
      (r) => r.method === 'POST' && r.path === '/api/subject-edits/edit-1/apply',
    )
    expect(applyRequests).toHaveLength(1)
    expect(applyRequests[0].body.revision).toBe(2)
  })

  it('resumes an existing edit session and shows an edit conflict without losing the staged diff', async () => {
    const user = userEvent.setup()
    const staged = makeEditState({
      revision: 3,
      has_changes: true,
      can_apply: true,
      diff: {
        changes: [
          {
            kind: 'subtopic',
            action: 'removed',
            id: 'algo.graphs.bfs',
            title: 'BFS',
            archived_on_apply: true,
          },
        ],
        has_changes: true,
        counts: { subtopic: 1 },
      },
    })
    staged.draft.subject.title = 'Algorithms II'
    staged.subject = staged.draft.subject
    const server = createEditServer({ initial: staged })
    const originalFetch = server.fetch
    server.fetch = async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(url, 'http://localhost')
      const method = (init?.method || 'GET').toUpperCase()
      if (parsed.pathname === '/api/subject-edits/edit-1/apply' && method === 'POST') {
        server.requests.push({ method, path: parsed.pathname, body: {} })
        return json(
          {
            detail:
              'The Subject changed after this edit started. Review the latest configuration and regenerate the edit.',
            error: { code: 'SUBJECT_EDIT_CONFLICT', message: 'Conflict' },
          },
          409,
        )
      }
      return originalFetch(input, init)
    }
    vi.stubGlobal('fetch', server.fetch)
    const onApplied = vi.fn()

    render(
      <SubjectEditModal
        open
        onOpenChange={() => {}}
        subject={{ ...SUBJECT, title: 'Changed Elsewhere' }}
        onApplied={onApplied}
      />,
    )

    await screen.findByTestId('subject-draft-workspace')
    const diff = screen.getByTestId('subject-edit-diff')
    expect(diff).toHaveTextContent(/archived on apply/i)
    expect(diff).toHaveTextContent('BFS')
    expect(screen.getByRole('button', { name: /apply changes/i })).toBeEnabled()

    await user.click(screen.getByRole('button', { name: /apply changes/i }))
    await waitFor(() => expect(screen.getByText(/changed after this edit started/i)).toBeInTheDocument())
    expect(onApplied).not.toHaveBeenCalled()
    expect(screen.getByTestId('subject-draft-workspace')).toBeInTheDocument()
    expect(screen.getByTestId('subject-edit-diff')).toHaveTextContent('BFS')
  })
})
