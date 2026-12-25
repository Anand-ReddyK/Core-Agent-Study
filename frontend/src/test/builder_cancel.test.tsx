import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import {
  SUBJECT_DRAFT_STORAGE_KEY,
  SUBJECT_EDIT_STORAGE_KEY,
} from '../features/subjects/useSubjectDraft'
import type { SubjectResponse } from '../api/types'
import type {
  SubjectDraftDocument,
  SubjectDraftProposal,
  SubjectDraftState,
  SubjectEditState,
} from '../api/runtimeTypes'

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

function emptyDoc(): SubjectDraftDocument {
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

function liveSubject(): SubjectResponse {
  return {
    id: 'algo',
    title: 'Algorithms Live',
    description: 'Graph algorithms',
    order_index: 0,
    goal: {
      why: 'Pass interviews',
      purpose: 'Pass interviews',
      success_looks_like: [],
      constraints: [],
      out_of_scope: [],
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
    mission_markdown: '# Mission\n\n## Why\nPass interviews',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }
}

function liveDoc(): SubjectDraftDocument {
  const doc = emptyDoc()
  doc.subject.id = 'algo'
  doc.subject.title = 'Algorithms Live'
  doc.subject.description = 'Graph algorithms'
  doc.subject.goal = {
    purpose: 'Pass interviews',
    urgency: 'high',
    target_depth: 'deep',
    target_date: null,
    coaching_profile: '',
  }
  return doc
}

function oldDraft(id = 'draft-1'): SubjectDraftState {
  const doc = emptyDoc()
  doc.subject.title = 'Rust systems programming'
  doc.subject.id = 'rust-prep'
  const proposal: SubjectDraftProposal = {
    id: 'prop-old',
    draft_id: id,
    base_revision: 1,
    section: 'goal',
    field_key: 'subject.goal',
    topic_id: null,
    value: {
      purpose: 'Write Rust CLIs',
      urgency: 'high',
      target_depth: 'deep',
      target_date: null,
      coaching_profile: '',
    },
    summary: 'Set a Rust goal.',
    rationale: 'Learner asked for Rust.',
    source_ids: [],
    status: 'pending',
    stale_reason: null,
    needs_review: false,
    review_reason: null,
    user_value: null,
    accepted_value: null,
    created_at: '2026-01-01T00:00:00Z',
    resolved_at: null,
  }
  const messages = [
    {
      id: 'msg-u-0',
      draft_id: id,
      role: 'user',
      content: 'I want to learn Rust systems programming.',
      metadata: {},
      position: 0,
      created_at: '2026-01-01T00:00:00Z',
    },
    {
      id: 'msg-a-1',
      draft_id: id,
      role: 'assistant',
      content: 'Old Rust error chat reply.',
      metadata: { proposal_id: proposal.id },
      position: 1,
      created_at: '2026-01-01T00:00:00Z',
    },
  ]
  return {
    id,
    draft_id: id,
    thread_id: id,
    status: 'draft',
    revision: 2,
    draft: doc,
    subject: doc.subject,
    topics: doc.topics,
    sources: doc.sources,
    proposals: [proposal],
    pending_proposals: [proposal],
    latest_proposal: proposal,
    messages,
    conversation: messages,
    grounding_ready: false,
    search_primary_ok: false,
    read_sources: [],
    search_sources: [],
    search_errors: [{ code: 'missing_key', provider: 'tavily', message: 'Old Rust error.' }],
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    created_subject_id: null,
    handoff: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }
}

function blankDraftResearch() {
  return {
    grounding_ready: false,
    read_sources: [],
    search_sources: [],
    search_errors: [],
    search_primary_ok: false,
    local_paths: [],
    use_web_search: true,
    query: null,
    scope_signature: null,
  }
}

function blankDraftUnmetRequirements() {
  return [
    {
      code: 'KEYED_SEARCH_REQUIRED',
      requirement: 'keyed_search',
      reasons: ['stale_scope', 'keyed_search_not_succeeded'],
      message:
        'Source grounding is stale for the current Subject scope; rerun research with keyed web search. AI creation requires a successful keyed web search for the current Subject scope; configure a search provider in Settings and rerun research.',
    },
    {
      code: 'READ_SOURCE_REQUIRED',
      requirement: 'read_source',
      reasons: ['no_read_sources', 'grounding_not_ready'],
      message:
        'No successfully read source material is stored. Source grounding is not ready; rerun research and successfully read relevant source material.',
    },
  ]
}

function blankDraft(id: string): SubjectDraftState {
  const doc = emptyDoc()
  return {
    id,
    draft_id: id,
    thread_id: id,
    status: 'draft',
    revision: 1,
    draft: doc,
    subject: doc.subject,
    topics: doc.topics,
    sources: doc.sources,
    proposals: [],
    pending_proposals: [],
    latest_proposal: null,
    messages: [],
    conversation: [],
    research: blankDraftResearch(),
    grounding_ready: false,
    search_primary_ok: false,
    read_sources: [],
    search_sources: [],
    search_errors: [],
    unmet_requirements: blankDraftUnmetRequirements(),
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    created_subject_id: null,
    handoff: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }
}

function oldEdit(id = 'edit-1'): SubjectEditState {
  const doc = liveDoc()
  doc.subject.title = 'Algorithms Staged'
  const base = liveDoc()
  const proposal: SubjectDraftProposal = {
    id: 'prop-edit-old',
    draft_id: id,
    base_revision: 1,
    section: 'subject',
    field_key: 'subject.title',
    topic_id: null,
    value: { title: 'Algorithms Staged' },
    summary: 'Rename subject.',
    rationale: 'Learner asked.',
    source_ids: [],
    status: 'pending',
    stale_reason: null,
    needs_review: false,
    review_reason: null,
    user_value: null,
    accepted_value: null,
    created_at: '2026-01-01T00:00:00Z',
    resolved_at: null,
  }
  const messages = [
    {
      id: 'edit-u-0',
      draft_id: id,
      role: 'user',
      content: 'Change title through old edit chat.',
      metadata: {},
      position: 0,
      created_at: '2026-01-01T00:00:00Z',
    },
    {
      id: 'edit-a-1',
      draft_id: id,
      role: 'assistant',
      content: 'Old staged edit reply.',
      metadata: { proposal_id: proposal.id },
      position: 1,
      created_at: '2026-01-01T00:00:00Z',
    },
  ]
  return {
    id,
    draft_id: id,
    thread_id: id,
    status: 'editing',
    mode: 'edit',
    edit_id: id,
    subject_id: 'algo',
    revision: 2,
    draft: doc,
    subject: doc.subject,
    topics: doc.topics,
    sources: doc.sources,
    base_draft: base,
    base_fingerprint: 'fp-old',
    diff: {
      changes: [
        {
          kind: 'subject',
          action: 'updated',
          path: 'subject.title',
          label: 'Subject title',
          before: 'Algorithms Live',
          after: 'Algorithms Staged',
        },
      ],
      has_changes: true,
      counts: { subject: 1 },
    },
    has_changes: true,
    can_apply: false,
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
    created_subject_id: 'algo',
    handoff: {
      subject_id: 'algo',
      purpose: 'Pass interviews',
      accepted_recommendations: [],
      sources: [],
    },
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }
}

function freshEdit(id: string): SubjectEditState {
  const doc = liveDoc()
  return {
    id,
    draft_id: id,
    thread_id: id,
    status: 'editing',
    mode: 'edit',
    edit_id: id,
    subject_id: 'algo',
    revision: 1,
    draft: doc,
    subject: doc.subject,
    topics: doc.topics,
    sources: doc.sources,
    base_draft: clone(doc),
    base_fingerprint: 'fp-live',
    diff: { changes: [], has_changes: false, counts: {} },
    has_changes: false,
    can_apply: false,
    proposals: [],
    pending_proposals: [],
    latest_proposal: null,
    messages: [],
    conversation: [],
    grounding_ready: true,
    search_primary_ok: true,
    read_sources: [],
    search_sources: [],
    search_errors: [],
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    created_subject_id: 'algo',
    handoff: { subject_id: 'algo', accepted_recommendations: [], sources: [] },
    created_at: '2026-01-02T00:00:00Z',
    updated_at: '2026-01-02T00:00:00Z',
  }
}

interface RequestLog {
  method: string
  path: string
  body: any
}

function baseAppHandlers(
  server: { requests: RequestLog[]; subjects?: SubjectResponse[] },
  parsed: URL,
  method: string,
): Response | null {
  if (parsed.pathname === '/api/health' && method === 'GET') {
    return json({ status: 'ok', db: { schema_version: 8 }, checkpointer: { ready: true } })
  }
  if (parsed.pathname === '/api/settings/diagnostics' && method === 'GET') {
    return json({ debug_mode: false, prompt_capture_enabled: false, updated_at: null })
  }
  if (parsed.pathname === '/api/subjects' && method === 'GET') {
    return json(server.subjects ?? [])
  }
  return null
}

function createDraftCancelServer(options: {
  drafts?: SubjectDraftState[]
  discardFailure?: boolean
  createFailure?: boolean
} = {}) {
  const drafts = new Map<string, SubjectDraftState>()
  for (const item of options.drafts ?? [oldDraft()]) drafts.set(item.draft_id, clone(item))
  let nextId = 2
  const server = {
    drafts,
    requests: [] as RequestLog[],
    subjects: [] as SubjectResponse[],
    discardFailure: Boolean(options.discardFailure),
    createFailure: Boolean(options.createFailure),
    fetch: async (_input: RequestInfo | URL, _init?: RequestInit): Promise<Response> =>
      json({ detail: 'Not found' }, 404),
  }

  server.fetch = async (input, init) => {
    const rawUrl =
      typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
    const parsed = new URL(rawUrl, 'http://localhost')
    const method = (init?.method || 'GET').toUpperCase()
    let body: any
    if (typeof init?.body === 'string' && init.body) {
      try {
        body = JSON.parse(init.body)
      } catch {
        body = init.body
      }
    }
    server.requests.push({ method, path: parsed.pathname, body })
    const base = baseAppHandlers(server, parsed, method)
    if (base) return base

    if (parsed.pathname === '/api/subject-drafts' && method === 'GET') {
      const status = parsed.searchParams.get('status')
      return json(
        [...server.drafts.values()].filter((item) => !status || item.status === status),
      )
    }
    if (parsed.pathname === '/api/subject-drafts' && method === 'POST') {
      if (server.createFailure) {
        return json(
          {
            detail: 'Could not start a fresh Subject Draft. Nothing else was changed.',
            error: { code: 'DRAFT_CREATE_FAILED', message: 'Could not start a fresh Subject Draft.' },
          },
          500,
        )
      }
      const id = `draft-${nextId++}`
      const created = blankDraft(id)
      server.drafts.set(id, created)
      return json(created, 201)
    }
    const draftGet = parsed.pathname.match(/^\/api\/subject-drafts\/([^/]+)$/)
    if (draftGet && method === 'GET') {
      const id = decodeURIComponent(draftGet[1])
      const found = server.drafts.get(id)
      if (!found) return json({ detail: 'Not found' }, 404)
      return json(found)
    }
    const draftDiscard = parsed.pathname.match(/^\/api\/subject-drafts\/([^/]+)\/discard$/)
    if (draftDiscard && method === 'POST') {
      if (server.discardFailure) {
        return json(
          {
            detail: 'The Subject Draft could not be cancelled. Nothing was changed; retry.',
            error: { code: 'DRAFT_DISCARD_FAILED', message: 'Could not cancel draft.' },
          },
          500,
        )
      }
      const id = decodeURIComponent(draftDiscard[1])
      const found = server.drafts.get(id)
      if (!found) return json({ detail: 'Not found' }, 404)
      if (found.status === 'cancelled') return json(found)
      if (found.status !== 'draft') {
        return json(
          {
            detail: 'Only an in-progress Subject Draft can be cancelled.',
            error: { code: 'DRAFT_NOT_EDITABLE', message: 'Not editable.' },
          },
          409,
        )
      }
      const next = clone(found)
      next.status = 'cancelled'
      next.pending_proposals = []
      next.latest_proposal = null
      next.proposals = next.proposals.map((proposal) =>
        proposal.status === 'pending'
          ? {
              ...proposal,
              status: 'superseded' as const,
              stale_reason: 'Subject Draft was cancelled; proposal is no longer pending.',
              resolved_at: '2026-01-02T00:00:00Z',
            }
          : proposal,
      )
      server.drafts.set(id, next)
      return json(next)
    }
    return json({ detail: 'Not found' }, 404)
  }
  return server
}

function expectNeutralFreshDraft() {
  const create = screen.getByRole('button', { name: /create subject/i })
  expect(create).toBeDisabled()
  expect(create).toHaveAttribute('aria-describedby', 'subject-builder-create-reason')
  expect(screen.getByText('Start the conversation to ground this Subject')).toBeInTheDocument()
  const status = screen.getByTestId('subject-builder-status')
  expect(status).toHaveTextContent('Ready to start')
  expect(status).toHaveClass('bg-surface-muted')
  expect(screen.queryByText('Needs keyed search')).not.toBeInTheDocument()
  expect(screen.queryByText('Needs relevant read')).not.toBeInTheDocument()
  expect(screen.queryByTestId('subject-draft-grounding-blocked')).not.toBeInTheDocument()
  expect(screen.queryByTestId('search-error-banner')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /retry research/i })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /open search settings/i })).not.toBeInTheDocument()
  const sidebar = screen.getByTestId('subject-draft-sidebar')
  expect(within(sidebar).getByTestId('d1-subject-card')).toHaveTextContent('Ready to start')
  expect(within(sidebar).getByTestId('d1-subject-card')).not.toHaveTextContent(
    'Needs grounded sources',
  )
  const sourcesCard = screen.getByTestId('subject-draft-read-sources')
  expect(sourcesCard).toHaveTextContent('No read sources yet')
  expect(sourcesCard).not.toHaveTextContent('Grounded in 0 read sources')
}

function createEditCancelServer(options: {
  edit?: SubjectEditState
  discardFailure?: boolean
  createFailure?: boolean
} = {}) {
  let nextId = 2
  const initial = clone(options.edit ?? oldEdit())
  const server = {
    active: initial as SubjectEditState | null,
    completed: [] as SubjectEditState[],
    live: liveSubject(),
    requests: [] as RequestLog[],
    subjects: [liveSubject()] as SubjectResponse[],
    discardFailure: Boolean(options.discardFailure),
    createFailure: Boolean(options.createFailure),
    applyCount: 0,
    fetch: async (_input: RequestInfo | URL, _init?: RequestInit): Promise<Response> =>
      json({ detail: 'Not found' }, 404),
  }
  if (['applied', 'discarded'].includes(initial.status)) {
    server.completed.push(initial)
    server.active = null
  }
  const findState = (id: string) =>
    (server.active && server.active.edit_id === id ? server.active : null) ??
    server.completed.find((item) => item.edit_id === id) ??
    null

  server.fetch = async (input, init) => {
    const rawUrl =
      typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
    const parsed = new URL(rawUrl, 'http://localhost')
    const method = (init?.method || 'GET').toUpperCase()
    let body: any
    if (typeof init?.body === 'string' && init.body) {
      try {
        body = JSON.parse(init.body)
      } catch {
        body = init.body
      }
    }
    server.requests.push({ method, path: parsed.pathname, body })
    const base = baseAppHandlers(server, parsed, method)
    if (base) return base

    if (parsed.pathname === '/api/subject-edits' && method === 'GET') {
      const status = parsed.searchParams.get('status')
      if (status === 'completed') return json(server.completed)
      if (status === 'editing') return json(server.active ? [server.active] : [])
      return json([...(server.active ? [server.active] : []), ...server.completed])
    }
    if (parsed.pathname === '/api/subject-edits' && method === 'POST') {
      if (server.createFailure) {
        return json(
          {
            detail: 'Could not start a fresh edit from the live Subject.',
            error: { code: 'EDIT_CREATE_FAILED', message: 'Could not start fresh edit.' },
          },
          500,
        )
      }
      const id = `edit-${nextId++}`
      const created = freshEdit(id)
      server.active = created
      return json(created, 201)
    }
    const editGet = parsed.pathname.match(/^\/api\/subject-edits\/([^/]+)$/)
    if (editGet && method === 'GET') {
      const found = findState(decodeURIComponent(editGet[1]))
      if (!found) return json({ detail: 'Not found' }, 404)
      return json(found)
    }
    const editDiscard = parsed.pathname.match(/^\/api\/subject-edits\/([^/]+)\/(discard|apply)$/)
    if (editDiscard && method === 'POST') {
      const id = decodeURIComponent(editDiscard[1])
      const found = findState(id)
      if (!found) return json({ detail: 'Not found' }, 404)
      if (editDiscard[2] === 'apply') {
        if (found.status !== 'editing') {
          return json(
            {
              detail: 'This Subject edit is no longer editable.',
              error: { code: 'EDIT_NOT_EDITABLE', message: 'Not editable.' },
            },
            409,
          )
        }
        server.applyCount += 1
        server.active = { ...clone(found), status: 'applied', has_changes: false, can_apply: false }
        return json({
          ...server.live,
          subject_id: 'algo',
          subject: server.live,
          edit_id: id,
          idempotent: false,
          applied: true,
          draft: server.active,
          edit: server.active,
        })
      }
      if (server.discardFailure) {
        return json(
          {
            detail: 'The Subject edit could not be discarded. Nothing in the live Subject was changed; retry.',
            error: { code: 'EDIT_DISCARD_FAILED', message: 'Could not discard edit.' },
          },
          500,
        )
      }
      if (found.status === 'applied') {
        return json(
          {
            detail: 'Only an in-progress Subject edit can be discarded.',
            error: { code: 'EDIT_NOT_EDITABLE', message: 'Not editable.' },
          },
          409,
        )
      }
      if (found.status === 'discarded') return json(found)
      const next = clone(found)
      next.status = 'discarded'
      next.can_apply = false
      next.pending_proposals = []
      next.latest_proposal = null
      next.proposals = next.proposals.map((proposal) =>
        proposal.status === 'pending'
          ? {
              ...proposal,
              status: 'superseded' as const,
              stale_reason: 'Subject edit was discarded; proposal is no longer pending.',
              resolved_at: '2026-01-02T00:00:00Z',
            }
          : proposal,
      )
      if (server.active && server.active.edit_id === id) server.active = null
      const index = server.completed.findIndex((item) => item.edit_id === id)
      if (index >= 0) server.completed[index] = next
      else server.completed.push(next)
      return json(next)
    }
    return json({ detail: 'Not found' }, 404)
  }
  return server
}

describe('Builder cancel and fresh-session lifecycle', () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    window.localStorage.clear()
    window.location.hash = '#/'
  })

  it('presents a fresh untouched draft as a neutral start on the normal route and reload', async () => {
    const server = createDraftCancelServer({ drafts: [] })
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/new'
    const { unmount } = render(<App />)

    expect(
      await screen.findByRole('heading', { name: 'What do you want to learn?' }),
    ).toBeInTheDocument()
    expect(window.location.hash).toBe('#/subjects/new/draft-2')
    expectNeutralFreshDraft()

    unmount()
    render(<App />)
    expect(
      await screen.findByRole('heading', { name: 'What do you want to learn?' }),
    ).toBeInTheDocument()
    expectNeutralFreshDraft()
    expect(
      server.requests.some((r) => r.method === 'POST' && r.path.endsWith('/discard')),
    ).toBe(false)
    expect(
      server.requests.some((r) => r.method === 'POST' && r.path.endsWith('/create')),
    ).toBe(false)
  })

  it('shows the neutral start after confirmed Cancel replaces an active draft and stays neutral after reload', async () => {
    const user = userEvent.setup()
    const server = createDraftCancelServer()
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/new/draft-1'
    const { unmount } = render(<App />)

    expect(await screen.findByText('Old Rust error chat reply.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(
      within(dialog).getByRole('button', { name: /discard and start fresh/i }),
    )
    await waitFor(() => expect(window.location.hash).toBe('#/subjects/new/draft-2'))
    expect(
      await screen.findByRole('heading', { name: 'What do you want to learn?' }),
    ).toBeInTheDocument()
    expectNeutralFreshDraft()

    unmount()
    render(<App />)
    expect(
      await screen.findByRole('heading', { name: 'What do you want to learn?' }),
    ).toBeInTheDocument()
    expectNeutralFreshDraft()
    expect(window.location.hash).toBe('#/subjects/new/draft-2')
    expect(window.localStorage.getItem(SUBJECT_DRAFT_STORAGE_KEY)).toBe('draft-2')
  })

  it('cancels a New Subject only after confirmation, preserves work on dismiss, and reloads a new blank draft', async () => {
    const user = userEvent.setup()
    const server = createDraftCancelServer()
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/new/draft-1'
    const { unmount } = render(<App />)

    expect(await screen.findByText('Old Rust error chat reply.')).toBeInTheDocument()
    expect(screen.getByTestId('subject-draft-proposal-card')).toHaveTextContent('Set a Rust goal.')
    expect(await screen.findByTestId('subject-draft-grounding-blocked')).toHaveTextContent(
      /Create Subject blocked: source grounding required/i,
    )
    expect(screen.getByRole('button', { name: /retry research/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /create subject/i })).toBeDisabled()
    const cancel = screen.getByRole('button', { name: 'Cancel' })
    expect(cancel).toBeVisible()

    await user.click(cancel)
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/cancel this new subject\?/i)).toBeInTheDocument()
    expect(within(dialog).getByText(/chat, proposals, and staged draft changes will be discarded/i)).toBeInTheDocument()
    expect(within(dialog).getByText(/live subject is unaffected/i)).toBeInTheDocument()
    expect(within(dialog).getByText(/no live subject is created or changed/i)).toBeInTheDocument()
    const dismiss = within(dialog).getByRole('button', { name: /^cancel$/i })
    await waitFor(() => expect(dismiss).toHaveFocus())

    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(server.requests.some((r) => r.path.endsWith('/discard'))).toBe(false)
    expect(screen.getByText('Old Rust error chat reply.')).toBeInTheDocument()
    expect(window.localStorage.getItem(SUBJECT_DRAFT_STORAGE_KEY)).toBe('draft-1')

    await user.click(cancel)
    const again = await screen.findByRole('dialog')
    await user.click(within(again).getByRole('button', { name: /^cancel$/i }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(server.requests.some((r) => r.path.endsWith('/discard'))).toBe(false)
    expect(screen.getByText('Old Rust error chat reply.')).toBeInTheDocument()

    await user.click(cancel)
    const confirmDialog = await screen.findByRole('dialog')
    await user.click(
      within(confirmDialog).getByRole('button', { name: /discard and start fresh/i }),
    )
    await waitFor(() => expect(window.location.hash).toBe('#/subjects/new/draft-2'))
    expect(await screen.findByRole('heading', { name: 'What do you want to learn?' })).toBeInTheDocument()
    expect(screen.queryByText('Old Rust error chat reply.')).not.toBeInTheDocument()
    expect(screen.queryByText('I want to learn Rust systems programming.')).not.toBeInTheDocument()
    expect(screen.queryByTestId('subject-draft-proposal-card')).not.toBeInTheDocument()
    expect(window.localStorage.getItem(SUBJECT_DRAFT_STORAGE_KEY)).toBe('draft-2')
    expect(server.drafts.get('draft-1')?.status).toBe('cancelled')
    expect(
      server.requests.some((r) => r.method === 'POST' && r.path === '/api/subject-drafts/draft-1/discard'),
    ).toBe(true)
    expect(
      server.requests.filter((r) => r.method === 'POST' && r.path === '/api/subject-drafts'),
    ).toHaveLength(1)
    expect(
      server.requests.some((r) => r.method === 'POST' && r.path.endsWith('/create')),
    ).toBe(false)

    // Reload restores the new blank draft, never the cancelled chat/error attempt.
    unmount()
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'What do you want to learn?' })).toBeInTheDocument()
    expect(screen.queryByText('Old Rust error chat reply.')).not.toBeInTheDocument()
    expect(screen.queryByTestId('subject-draft-proposal-card')).not.toBeInTheDocument()
    expect(window.location.hash).toBe('#/subjects/new/draft-2')
    expect(
      server.requests.some((r) => r.method === 'GET' && r.path === '/api/subject-drafts/draft-1'),
    ).toBe(true)
    expect(
      server.requests.some((r) => r.method === 'GET' && r.path === '/api/subject-drafts/draft-2'),
    ).toBe(true)
  })

  it('surfaces cancel failures without losing work and supports retry', async () => {
    const user = userEvent.setup()
    const server = createDraftCancelServer({ discardFailure: true })
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    expect(await screen.findByText('Old Rust error chat reply.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    let dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: /discard and start fresh/i }))
    await waitFor(() =>
      expect(within(dialog).getByText(/could not be cancelled\. nothing was changed/i)).toBeInTheDocument(),
    )
    expect(server.drafts.get('draft-1')?.status).toBe('draft')
    expect(screen.getByText('Old Rust error chat reply.')).toBeInTheDocument()
    expect(
      server.requests.some((r) => r.method === 'POST' && r.path === '/api/subject-drafts'),
    ).toBe(false)
    await user.click(within(dialog).getByRole('button', { name: /^cancel$/i }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.getByText('Old Rust error chat reply.')).toBeInTheDocument()
    expect(screen.getByTestId('subject-draft-proposal-card')).toBeInTheDocument()

    server.discardFailure = false
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: /discard and start fresh/i }))
    await waitFor(() => expect(window.location.hash).toBe('#/subjects/new/draft-2'))
    expect(await screen.findByRole('heading', { name: 'What do you want to learn?' })).toBeInTheDocument()
  })

  it('does not resurrect a discarded draft when starting the fresh session fails, and retries safely', async () => {
    const user = userEvent.setup()
    const server = createDraftCancelServer({ createFailure: true })
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    expect(await screen.findByText('Old Rust error chat reply.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: /discard and start fresh/i }))
    await waitFor(() =>
      expect(screen.getByTestId('subject-builder-load-error')).toBeInTheDocument(),
    )
    expect(await screen.findByText(/could not start a fresh Subject Draft/i)).toBeInTheDocument()
    expect(screen.queryByText('Old Rust error chat reply.')).not.toBeInTheDocument()
    expect(server.drafts.get('draft-1')?.status).toBe('cancelled')
    expect(window.localStorage.getItem(SUBJECT_DRAFT_STORAGE_KEY)).toBeNull()

    server.createFailure = false
    await user.click(screen.getByRole('button', { name: /try again/i }))
    await waitFor(() => expect(window.location.hash).toBe('#/subjects/new/draft-2'))
    expect(await screen.findByRole('heading', { name: 'What do you want to learn?' })).toBeInTheDocument()
    expect(screen.queryByText('Old Rust error chat reply.')).not.toBeInTheDocument()
  })

  it('recovers an explicit cancelled draft route into a fresh blank draft instead of an unrelated legacy draft', async () => {
    const cancelled = oldDraft('draft-old')
    cancelled.status = 'cancelled'
    const legacyActive = oldDraft('draft-legacy')
    legacyActive.messages = legacyActive.messages.map((item) =>
      item.role === 'assistant'
        ? { ...item, content: 'Legacy active draft reply.' }
        : item,
    )
    const server = createDraftCancelServer({ drafts: [cancelled, legacyActive] })
    vi.stubGlobal('fetch', server.fetch)
    window.localStorage.setItem(SUBJECT_DRAFT_STORAGE_KEY, 'draft-legacy')
    window.location.hash = '#/subjects/new/draft-old'
    render(<App />)

    await waitFor(() => expect(window.location.hash).toBe('#/subjects/new/draft-2'))
    expect(
      await screen.findByRole('heading', { name: 'What do you want to learn?' }),
    ).toBeInTheDocument()
    expect(screen.queryByText('Old Rust error chat reply.')).not.toBeInTheDocument()
    expect(screen.queryByText('Legacy active draft reply.')).not.toBeInTheDocument()
    expect(window.localStorage.getItem(SUBJECT_DRAFT_STORAGE_KEY)).toBe('draft-2')
    expect(
      server.requests.filter((r) => r.method === 'POST' && r.path === '/api/subject-drafts'),
    ).toHaveLength(1)
  })

  it('keeps restoring an unrelated legacy active draft on the default New Subject route', async () => {
    const legacyActive = oldDraft('draft-legacy')
    legacyActive.messages = legacyActive.messages.map((item) =>
      item.role === 'assistant'
        ? { ...item, content: 'Legacy active draft reply.' }
        : item,
    )
    const server = createDraftCancelServer({ drafts: [legacyActive] })
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/new'
    render(<App />)

    expect(await screen.findByText('Legacy active draft reply.')).toBeInTheDocument()
    expect(window.localStorage.getItem(SUBJECT_DRAFT_STORAGE_KEY)).toBe('draft-legacy')
    expect(
      server.requests.some((r) => r.method === 'POST' && r.path === '/api/subject-drafts'),
    ).toBe(false)
  })

  it('reloads a fresh draft rather than an unrelated legacy draft after discard then failed create', async () => {
    const user = userEvent.setup()
    const cancelled = oldDraft('draft-1')
    const legacyActive = oldDraft('draft-legacy')
    legacyActive.messages = legacyActive.messages.map((item) =>
      item.role === 'assistant'
        ? { ...item, content: 'Legacy active draft reply.' }
        : item,
    )
    const server = createDraftCancelServer({
      drafts: [cancelled, legacyActive],
      createFailure: true,
    })
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/new/draft-1'
    const first = render(<App />)

    expect(await screen.findByText('Old Rust error chat reply.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(
      within(dialog).getByRole('button', { name: /discard and start fresh/i }),
    )
    await waitFor(() =>
      expect(screen.getByTestId('subject-builder-load-error')).toBeInTheDocument(),
    )
    expect(screen.queryByText('Old Rust error chat reply.')).not.toBeInTheDocument()
    expect(screen.queryByText('Legacy active draft reply.')).not.toBeInTheDocument()
    expect(server.drafts.get('draft-1')?.status).toBe('cancelled')
    expect(window.localStorage.getItem(SUBJECT_DRAFT_STORAGE_KEY)).toBeNull()
    first.unmount()

    server.createFailure = false
    render(<App />)
    await waitFor(() => expect(window.location.hash).toBe('#/subjects/new/draft-2'))
    expect(
      await screen.findByRole('heading', { name: 'What do you want to learn?' }),
    ).toBeInTheDocument()
    expect(screen.queryByText('Old Rust error chat reply.')).not.toBeInTheDocument()
    expect(screen.queryByText('Legacy active draft reply.')).not.toBeInTheDocument()
    expect(window.localStorage.getItem(SUBJECT_DRAFT_STORAGE_KEY)).toBe('draft-2')
  })

  it('ignores delayed fresh-draft responses after the user leaves the builder route', async () => {
    const user = userEvent.setup()
    const server = createDraftCancelServer()
    const originalFetch = server.fetch
    let releaseCreate!: () => void
    const createGate = new Promise<void>((resolve) => {
      releaseCreate = resolve
    })
    let createStarted!: () => void
    const started = new Promise<void>((resolve) => {
      createStarted = resolve
    })
    server.fetch = async (input, init) => {
      const rawUrl =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method || 'GET').toUpperCase()
      if (parsed.pathname === '/api/subject-drafts' && method === 'POST') {
        createStarted()
        await createGate
      }
      return originalFetch(input, init)
    }
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/new/draft-1'
    render(<App />)

    expect(await screen.findByText('Old Rust error chat reply.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(
      within(dialog).getByRole('button', { name: /discard and start fresh/i }),
    )
    await started
    window.location.hash = '#/'
    await waitFor(() => expect(window.location.hash).toBe('#/'))
    await waitFor(() =>
      expect(screen.queryByTestId('subject-builder-page')).not.toBeInTheDocument(),
    )

    await act(async () => {
      releaseCreate()
      await new Promise((resolve) => setTimeout(resolve, 25))
    })
    expect(server.drafts.get('draft-1')?.status).toBe('cancelled')
    expect(window.location.hash).toBe('#/')
    expect(window.localStorage.getItem(SUBJECT_DRAFT_STORAGE_KEY)).toBeNull()
  })

  it('ignores delayed cancelled-draft restores after the user leaves the builder route', async () => {
    const cancelled = oldDraft('draft-old')
    cancelled.status = 'cancelled'
    const server = createDraftCancelServer({ drafts: [cancelled] })
    const originalFetch = server.fetch
    let releaseGet!: () => void
    const getGate = new Promise<void>((resolve) => {
      releaseGet = resolve
    })
    let getStarted!: () => void
    const started = new Promise<void>((resolve) => {
      getStarted = resolve
    })
    server.fetch = async (input, init) => {
      const rawUrl =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method || 'GET').toUpperCase()
      if (parsed.pathname === '/api/subject-drafts/draft-old' && method === 'GET') {
        getStarted()
        await getGate
      }
      return originalFetch(input, init)
    }
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/new/draft-old'
    render(<App />)
    await started
    window.location.hash = '#/'
    await waitFor(() => expect(window.location.hash).toBe('#/'))
    await waitFor(() =>
      expect(screen.queryByTestId('subject-builder-page')).not.toBeInTheDocument(),
    )

    await act(async () => {
      releaseGet()
      await new Promise((resolve) => setTimeout(resolve, 25))
    })
    expect(window.location.hash).toBe('#/')
    expect(window.localStorage.getItem(SUBJECT_DRAFT_STORAGE_KEY)).toBeNull()
    expect(
      server.requests.some((r) => r.method === 'POST' && r.path === '/api/subject-drafts'),
    ).toBe(false)
  })

  it('cancels Edit with AI after confirmation, keeps history read-only, and seeds a new blank edit from the live Subject', async () => {
    const user = userEvent.setup()
    const server = createEditCancelServer()
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/algo/edit/edit-1'
    const { unmount } = render(<App />)

    expect(await screen.findByText('Old staged edit reply.')).toBeInTheDocument()
    expect(screen.getByTestId('subject-edit-status')).toHaveTextContent('Pending proposal')
    expect(screen.getByRole('button', { name: /^discard$/i })).toBeInTheDocument()
    const cancel = screen.getByRole('button', { name: 'Cancel' })
    expect(cancel).toBeVisible()

    await user.click(cancel)
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/cancel this edit\?/i)).toBeInTheDocument()
    expect(within(dialog).getByText(/chat, proposals, and staged draft changes will be discarded/i)).toBeInTheDocument()
    expect(within(dialog).getByText(/live subject is unaffected/i)).toBeInTheDocument()
    expect(within(dialog).getByText(/read-only in edit history/i)).toBeInTheDocument()
    expect(within(dialog).getByText(/blank chat/i)).toBeInTheDocument()
    const dismiss = within(dialog).getByRole('button', { name: /^cancel$/i })
    await waitFor(() => expect(dismiss).toHaveFocus())
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(server.requests.some((r) => r.path.endsWith('/discard'))).toBe(false)
    expect(screen.getByText('Old staged edit reply.')).toBeInTheDocument()
    expect(screen.getByTestId('subject-edit-status')).toHaveTextContent('Pending proposal')

    await user.click(cancel)
    const confirmDialog = await screen.findByRole('dialog')
    await user.click(
      within(confirmDialog).getByRole('button', { name: /discard and start fresh/i }),
    )
    await waitFor(() => expect(window.location.hash).toBe('#/subjects/algo/edit/edit-2'))
    await waitFor(() => expect(screen.getByTestId('subject-edit-status')).toHaveTextContent('Editing'))
    expect(screen.queryByText('Old staged edit reply.')).not.toBeInTheDocument()
    expect(screen.queryByText('Change title through old edit chat.')).not.toBeInTheDocument()
    expect(screen.queryByTestId('subject-draft-proposal-card')).not.toBeInTheDocument()
    expect(
      within(screen.getByTestId('subject-draft-sidebar')).getByRole('heading', {
        name: 'Algorithms Live',
      }),
    ).toBeInTheDocument()
    expect(screen.getByText(/Describe the change you want for this Subject/)).toBeInTheDocument()
    expect(server.live.title).toBe('Algorithms Live')
    expect(server.applyCount).toBe(0)
    expect(server.active?.edit_id).toBe('edit-2')
    expect(server.active?.messages).toEqual([])
    expect(server.completed.find((item) => item.edit_id === 'edit-1')?.status).toBe('discarded')
    expect(
      server.requests.some((r) => r.method === 'POST' && r.path === '/api/subject-edits/edit-1/discard'),
    ).toBe(true)
    expect(
      server.requests.filter((r) => r.method === 'POST' && r.path === '/api/subject-edits'),
    ).toHaveLength(1)

    // The discarded edit remains available read-only in Edit history.
    await user.click(screen.getByRole('button', { name: /edit history/i }))
    const history = await screen.findByTestId('subject-edit-history-dialog')
    expect(await within(history).findByTestId('subject-edit-history-item-edit-1')).toHaveTextContent('Discarded')
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByTestId('subject-edit-history-dialog')).not.toBeInTheDocument())

    // Reload returns the fresh blank edit, never the discarded conversation.
    unmount()
    render(<App />)
    await waitFor(() => expect(screen.getByTestId('subject-edit-status')).toHaveTextContent('Editing'))
    expect(await screen.findByText(/Describe the change you want for this Subject/)).toBeInTheDocument()
    expect(screen.queryByText('Old staged edit reply.')).not.toBeInTheDocument()
    expect(screen.queryByTestId('subject-draft-proposal-card')).not.toBeInTheDocument()
    expect(window.location.hash).toBe('#/subjects/algo/edit/edit-2')
  })

  it('surfaces Edit cancel failure in the dialog, preserves the old edit, and hides cancel on read-only history', async () => {
    const user = userEvent.setup()
    const server = createEditCancelServer({ discardFailure: true })
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/algo/edit/edit-1'
    const { unmount } = render(<App />)

    expect(await screen.findByText('Old staged edit reply.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: /discard and start fresh/i }))
    await waitFor(() =>
      expect(within(dialog).getByText(/could not be discarded\. nothing in the live Subject was changed/i)).toBeInTheDocument(),
    )
    expect(server.active?.edit_id).toBe('edit-1')
    expect(server.active?.status).toBe('editing')
    expect(screen.getByText('Old staged edit reply.')).toBeInTheDocument()
    expect(server.requests.some((r) => r.method === 'POST' && r.path === '/api/subject-edits')).toBe(false)
    expect(server.applyCount).toBe(0)
    unmount()

    cleanup()
    const readOnly = createEditCancelServer()
    readOnly.active = null
    const applied = freshEdit('edit-applied')
    applied.status = 'applied'
    readOnly.completed = [applied]
    vi.stubGlobal('fetch', readOnly.fetch)
    window.location.hash = '#/subjects/algo/edit/edit-applied'
    render(<App />)
    await screen.findByTestId('subject-edit-page')
    await waitFor(() => expect(screen.getByTestId('subject-edit-status')).toHaveTextContent('Applied'))
    expect(screen.queryByRole('button', { name: /^cancel$/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^discard$/i })).not.toBeInTheDocument()
  })

  it('does not resurrect a discarded edit when starting the fresh edit fails, and retries safely', async () => {
    const user = userEvent.setup()
    const server = createEditCancelServer({ createFailure: true })
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/algo/edit/edit-1'
    render(<App />)

    expect(await screen.findByText('Old staged edit reply.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: /discard and start fresh/i }))
    await waitFor(() => expect(screen.getByTestId('subject-edit-load-error')).toBeInTheDocument())
    expect(
      await screen.findByText(/could not start a fresh edit from the live Subject/i),
    ).toBeInTheDocument()
    expect(screen.queryByText('Old staged edit reply.')).not.toBeInTheDocument()
    expect(screen.queryByTestId('subject-draft-proposal-card')).not.toBeInTheDocument()
    expect(server.completed.find((item) => item.edit_id === 'edit-1')?.status).toBe('discarded')
    expect(server.applyCount).toBe(0)
    expect(server.live.title).toBe('Algorithms Live')
    expect(window.localStorage.getItem(`${SUBJECT_EDIT_STORAGE_KEY}:algo`)).toBeNull()
    expect(window.location.hash).toBe('#/subjects/algo/edit/edit-1')

    server.createFailure = false
    await user.click(screen.getByRole('button', { name: /try again/i }))
    await waitFor(() => expect(window.location.hash).toBe('#/subjects/algo/edit/edit-2'))
    await waitFor(() => expect(screen.getByTestId('subject-edit-status')).toHaveTextContent('Editing'))
    expect(screen.queryByText('Old staged edit reply.')).not.toBeInTheDocument()
    expect(server.active?.edit_id).toBe('edit-2')
    expect(server.active?.messages).toEqual([])
  })

  it('preserves the requested edit pane when cancelling and starting fresh', async () => {
    const user = userEvent.setup()
    const server = createEditCancelServer()
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/algo/edit/edit-1?pane=chat'
    render(<App />)

    expect(await screen.findByText('Old staged edit reply.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(
      within(dialog).getByRole('button', { name: /discard and start fresh/i }),
    )
    await waitFor(() =>
      expect(window.location.hash).toBe('#/subjects/algo/edit/edit-2?pane=chat'),
    )
    await waitFor(() =>
      expect(screen.getByTestId('subject-edit-status')).toHaveTextContent('Editing'),
    )
    expect(screen.queryByText('Old staged edit reply.')).not.toBeInTheDocument()
  })

  it('restores an active edit with the edit id while preserving the requested pane', async () => {
    const server = createEditCancelServer()
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/algo/edit?pane=chat'
    render(<App />)

    expect(await screen.findByText('Old staged edit reply.')).toBeInTheDocument()
    await waitFor(() =>
      expect(window.location.hash).toBe('#/subjects/algo/edit/edit-1?pane=chat'),
    )
    expect(screen.getByTestId('subject-edit-status')).toHaveTextContent('Pending proposal')
  })
})
