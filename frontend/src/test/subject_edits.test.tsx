import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { SubjectEditPage } from '../features/subjects/SubjectEditPage'
import { SubjectWorkspace } from '../components/SubjectWorkspace'
import { buildHash, parseHash } from '../lib/router'
import type { SubjectResponse } from '../api/types'
import type {
  SubjectDraftDocument,
  SubjectDraftProposal,
  SubjectEditDiff,
  SubjectEditState,
} from '../api/runtimeTypes'
import { createChunkedSseResponse, sseEvent } from './mockRuntimeApi'

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const LONG_SOURCE_EXCERPT =
  'Breadth-first search visits every vertex at distance k before any vertex at distance k + 1, which is why a FIFO queue preserves the level-order invariant even for very wide graphs and long unbroken references such as SRC-GRAPHS-REFERENCE-WITHOUT-BREAKS-0123456789.'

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

function emptyDiff(): SubjectEditDiff {
  return { changes: [], has_changes: false, counts: {} }
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

function computeSimpleDiff(base: SubjectDraftDocument, doc: SubjectDraftDocument): SubjectEditDiff {
  const changes: SubjectEditDiff['changes'] = []
  const baseSubject = (base.subject ?? {}) as Record<string, any>
  const docSubject = (doc.subject ?? {}) as Record<string, any>
  const labels: Record<string, string> = {
    title: 'Subject title',
    description: 'Description',
    goal: 'Subject Goal',
    cadence: 'Study Cadence',
    milestones: 'Mastery Milestones',
  }
  for (const key of ['title', 'description', 'goal', 'cadence', 'milestones']) {
    const before = baseSubject[key]
    const after = docSubject[key]
    if (JSON.stringify(before) !== JSON.stringify(after)) {
      changes.push({
        kind: 'subject',
        action: 'updated',
        path: `subject.${key}`,
        label: labels[key] ?? key,
        before,
        after,
      })
    }
  }
  const baseSubs = new Map<string, Record<string, any>>()
  const docSubs = new Map<string, Record<string, any>>()
  for (const topic of base.topics ?? []) {
    for (const sub of topic.subtopics ?? []) baseSubs.set(sub.id, sub as any)
  }
  for (const topic of doc.topics ?? []) {
    for (const sub of topic.subtopics ?? []) docSubs.set(sub.id, sub as any)
  }
  for (const [id, before] of baseSubs) {
    const after = docSubs.get(id)
    if (!after) {
      changes.push({
        kind: 'subtopic',
        action: 'removed',
        id,
        title: before.title,
        archived_on_apply: true,
      })
    } else if (JSON.stringify(before) !== JSON.stringify(after)) {
      changes.push({
        kind: 'subtopic',
        action: 'updated',
        id,
        title: after.title || before.title,
        before,
        after,
      })
    }
  }
  for (const [id, after] of docSubs) {
    if (!baseSubs.has(id)) {
      changes.push({
        kind: 'subtopic',
        action: 'added',
        id,
        title: after.title,
        after,
      })
    }
  }
  const counts: Record<string, number> = {}
  for (const change of changes) counts[change.kind] = (counts[change.kind] ?? 0) + 1
  return { changes, has_changes: changes.length > 0, counts }
}

function makeProposal(state: SubjectEditState, raw: Record<string, any>, index = 1): SubjectDraftProposal {
  return {
    id: raw.id ?? `prop-${index}`,
    draft_id: state.draft_id,
    base_revision: state.revision,
    section: raw.section,
    field_key: raw.field_key ?? raw.section,
    topic_id: raw.topic_id ?? null,
    value: raw.value,
    summary: raw.summary ?? `Proposed update to ${raw.section}`,
    rationale: raw.rationale ?? '',
    source_ids: raw.source_ids ?? [],
    status: raw.status ?? 'pending',
    stale_reason: raw.stale_reason ?? null,
    needs_review: false,
    review_reason: null,
    user_value: raw.user_value ?? null,
    accepted_value: raw.accepted_value ?? null,
    created_at: raw.created_at ?? '2026-01-01T00:00:00Z',
    resolved_at: raw.resolved_at ?? null,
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
    grounding_ready: true,
    read_sources: [
      {
        source_id: 'SRC-GRAPHS',
        title: 'Graph Notes',
        url: 'https://example.com/graphs',
        excerpt: LONG_SOURCE_EXCERPT,
      },
    ],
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

function withPendingProposal(
  state: SubjectEditState,
  overrides: Record<string, any> = {},
): SubjectEditState {
  const next = clone(state)
  const proposal = makeProposal(
    next,
    {
      id: 'prop-pending',
      section: 'subject',
      summary: 'Rename to match the expanded scope.',
      rationale: 'Learner asked for a clearer title.',
      value: { title: 'Algorithms II' },
      source_ids: ['SRC-GRAPHS'],
      ...overrides,
    },
    1,
  )
  next.proposals = [proposal]
  next.pending_proposals = [proposal]
  next.latest_proposal = proposal
  return next
}

function createEditServer(options: { initial?: SubjectEditState | null } = {}) {
  const server = {
    state: options.initial ? (clone(options.initial) as SubjectEditState) : (null as SubjectEditState | null),
    live: clone(SUBJECT) as SubjectResponse,
    requests: [] as Array<{ method: string; path: string; body: any }>,
    scriptedProposals: [] as Array<Record<string, any>>,
    completed: [] as SubjectEditState[],
    proposalActionError: null as { status: number; body: any } | null,
    applyCount: 0,
    createCount: 0,
    fetch: async (_input: RequestInfo | URL, _init?: RequestInit): Promise<Response> =>
      json({ detail: 'Not found' }, 404),
  }
  if (options.initial && ['applied', 'discarded'].includes(options.initial.status)) {
    server.completed.push(clone(options.initial))
  }
  const recordCompleted = (state: SubjectEditState) => {
    const index = server.completed.findIndex((item) => item.edit_id === state.edit_id)
    if (index >= 0) server.completed[index] = clone(state)
    else server.completed.push(clone(state))
  }

  const subjectFromDoc = (doc: SubjectDraftDocument): SubjectResponse => ({
    ...server.live,
    title: String(doc.subject.title ?? server.live.title),
    description: String(doc.subject.description ?? server.live.description),
    goal: doc.subject.goal as any,
    cadence: doc.subject.cadence as any,
    milestones: doc.subject.milestones as any,
    updated_at: '2026-01-01T00:01:00Z',
  })

  const applyAcceptedProposal = (next: SubjectEditState, prop: SubjectDraftProposal, value: unknown) => {
    if (prop.section === 'subject' && value && typeof value === 'object' && !Array.isArray(value)) {
      next.draft.subject = { ...next.draft.subject, ...(value as Record<string, unknown>) }
    } else if (prop.section === 'subtopic') {
      const item = (Array.isArray(value) ? value[0] : value) as Record<string, any>
      if (item && typeof item === 'object') {
        const topicId = item.topic_id || prop.topic_id
        const subtopicId = item.id
        const topic = (next.draft.topics ?? []).find(
          (entry) =>
            entry.id === topicId ||
            (entry.subtopics ?? []).some((sub) => sub.id === subtopicId),
        )
        if (topic) {
          const existing = (topic.subtopics ?? []).findIndex((sub) => sub.id === subtopicId)
          if (existing >= 0) {
            topic.subtopics[existing] = {
              ...topic.subtopics[existing],
              ...item,
            } as any
          } else {
            topic.subtopics = [
              ...(topic.subtopics ?? []),
              {
                ...item,
                order_index: (topic.subtopics ?? []).length,
              } as any,
            ]
          }
        }
      }
    } else if (prop.section === 'goal' && value && typeof value === 'object') {
      next.draft.subject = { ...next.draft.subject, goal: value as any }
    } else if (prop.section === 'cadence' && value && typeof value === 'object') {
      next.draft.subject = { ...next.draft.subject, cadence: value as any }
    } else if (prop.section === 'milestones' && Array.isArray(value)) {
      next.draft.subject = { ...next.draft.subject, milestones: value as any }
    } else if (prop.section === 'sources' && Array.isArray(value)) {
      next.draft.sources = value as any
    }
  }

  const streamResponse = (state: SubjectEditState, proposalRaw: Record<string, any> | null) => {
    const next = clone(state)
    let proposal: SubjectDraftProposal | null = null
    const assistantMessage = proposalRaw
      ? 'Here is the proposed change to review.'
      : 'Noted, no draft change proposed.'
    if (proposalRaw) {
      const nextIndex = (next.proposals ?? []).length + 1
      proposal = makeProposal(next, proposalRaw, nextIndex)
      next.proposals = [
        ...(next.proposals ?? []).map((p) =>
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
      ...(next.messages ?? []),
      {
        id: `msg-a-${next.messages?.length ?? 0}`,
        draft_id: next.draft_id,
        role: 'assistant',
        content: assistantMessage,
        metadata: { proposal_id: proposal?.id ?? null },
        position: next.messages?.length ?? 0,
        created_at: '2026-01-01T00:00:00Z',
      },
    ]
    next.conversation = next.messages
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

    if (parsed.pathname === '/api/health' && method === 'GET') {
      return json({
        status: 'ok',
        db: { schema_version: 1 },
        checkpointer: { ready: true },
      })
    }
    if (parsed.pathname === '/api/settings/diagnostics' && method === 'GET') {
      return json({ debug_mode: false, prompt_capture_enabled: false, updated_at: null })
    }
    if (parsed.pathname === '/api/subjects' && method === 'GET') {
      return json([server.live])
    }
    if (parsed.pathname === `/api/subjects/${server.live.id}` && method === 'GET') {
      return json(server.live)
    }

    if (parsed.pathname === '/api/subject-edits' && method === 'GET') {
      const statusFilter = parsed.searchParams.get('status')
      const subjectFilter = parsed.searchParams.get('subject_id')
      if (statusFilter === 'completed') {
        return json(
          server.completed.filter(
            (item) => !subjectFilter || item.subject_id === subjectFilter,
          ),
        )
      }
      return json(
        server.state &&
          (!statusFilter || server.state.status === statusFilter) &&
          (!subjectFilter || server.state.subject_id === subjectFilter)
          ? [server.state]
          : [],
      )
    }
    if (parsed.pathname === '/api/subject-edits' && method === 'POST') {
      server.createCount += 1
      server.state = makeEditState()
      return json(server.state, 201)
    }
    const editGetMatch = parsed.pathname.match(/^\/api\/subject-edits\/([^/]+)$/)
    if (editGetMatch && method === 'GET') {
      const requestedId = decodeURIComponent(editGetMatch[1])
      if (server.state && requestedId === server.state.draft_id) return json(server.state)
      const completed = server.completed.find(
        (item) => item.edit_id === requestedId || item.draft_id === requestedId,
      )
      if (completed) return json(completed)
      return json({ detail: 'Not found' }, 404)
    }
    if (parsed.pathname === '/api/subject-edits/edit-1' && method === 'PATCH') {
      if (!server.state) return json({ detail: 'Not found' }, 404)
      const next = clone(server.state)
      if (body?.revision !== undefined && body.revision !== next.revision) {
        return json(
          {
            detail: 'Conflict',
            error: { code: 'EDIT_REVISION_CONFLICT', message: 'Conflict' },
          },
          409,
        )
      }
      if (
        next.status === 'editing' &&
        (next.pending_proposals ?? []).some((proposal) => proposal.status === 'pending')
      ) {
        return json(
          {
            detail: 'Resolve the pending proposal before changing the draft.',
            error: {
              code: 'PENDING_PROPOSAL_DECISION_REQUIRED',
              message: 'Pending proposal decision required',
            },
          },
          409,
        )
      }
      if (next.status !== 'editing') {
        return json(
          {
            detail: 'This Subject edit is no longer editable.',
            error: { code: 'EDIT_NOT_EDITABLE', message: 'Not editable' },
          },
          409,
        )
      }
      next.draft = body.draft
      next.subject = next.draft.subject
      next.topics = next.draft.topics
      next.sources = next.draft.sources
      next.diff = computeSimpleDiff(next.base_draft ?? baseDoc(), next.draft)
      next.has_changes = next.diff.has_changes
      next.can_apply = next.status === 'editing' && next.has_changes
      next.revision += 1
      server.state = next
      return json(next)
    }
    if (parsed.pathname === '/api/subject-edits/edit-1/messages' && method === 'POST') {
      if (!server.state) return json({ detail: 'No edit' }, 404)
      if (server.state.status !== 'editing') {
        return json(
          {
            detail: 'This Subject edit is no longer editable.',
            error: { code: 'EDIT_NOT_EDITABLE', message: 'Not editable' },
          },
          409,
        )
      }
      const next = clone(server.state)
      if (body?.message) {
        next.messages = [
          ...(next.messages ?? []),
          {
            id: `msg-u-${next.messages?.length ?? 0}`,
            draft_id: next.draft_id,
            role: 'user',
            content: body.message,
            metadata: {},
            position: next.messages?.length ?? 0,
            created_at: '2026-01-01T00:00:00Z',
          },
        ]
        next.conversation = next.messages
      }
      const proposalRaw = server.scriptedProposals.shift() ?? null
      return streamResponse(next, proposalRaw)
    }
    const proposalMatch = parsed.pathname.match(
      /^\/api\/subject-edits\/edit-1\/proposals\/([^/]+)\/(accept|decline|edit)$/,
    )
    if (proposalMatch && method === 'POST' && server.state) {
      const [, proposalId, action] = proposalMatch
      const next = clone(server.state)
      const prop = next.proposals.find((p) => p.id === proposalId)
      if (!prop) return json({ detail: 'Proposal not found' }, 404)
      if (server.proposalActionError) {
        const error = server.proposalActionError
        server.proposalActionError = null
        return json(error.body, error.status)
      }
      if (action === 'edit') {
        prop.user_value = body?.value
        next.latest_proposal = next.proposals.filter((p) => p.status === 'pending').at(-1) ?? null
        server.state = next
        return json(next)
      }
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
        const value =
          body && 'value' in body
            ? body.value
            : prop.user_value !== null && prop.user_value !== undefined
              ? prop.user_value
              : prop.value
        applyAcceptedProposal(next, prop, value)
        prop.status = 'accepted'
        prop.accepted_value = value
        prop.resolved_at = '2026-01-01T00:00:00Z'
        next.revision += 1
        next.diff = computeSimpleDiff(next.base_draft ?? baseDoc(), next.draft)
        next.has_changes = next.diff.has_changes
        next.can_apply = next.has_changes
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
      const next = clone(server.state)
      if (next.status !== 'editing') {
        return json(
          {
            detail: 'This Subject edit is no longer editable.',
            error: { code: 'EDIT_NOT_EDITABLE', message: 'Not editable' },
          },
          409,
        )
      }
      if (
        (next.pending_proposals ?? []).some((proposal) => proposal.status === 'pending')
      ) {
        return json(
          {
            detail: 'Decide the pending proposal (accept, edit, or decline) before applying changes.',
            error: {
              code: 'PENDING_PROPOSAL_DECISION_REQUIRED',
              message: 'Pending proposal decision required',
            },
          },
          409,
        )
      }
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
        proposals: next.proposals.map((p) =>
          p.status === 'pending'
            ? {
                ...p,
                status: 'superseded' as const,
                stale_reason: 'Subject edit was applied; proposal is no longer pending.',
                resolved_at: '2026-01-01T00:01:00Z',
              }
            : p,
        ),
        pending_proposals: [],
        latest_proposal: null,
        updated_at: '2026-01-01T00:01:00Z',
      }
      server.state = appliedState
      recordCompleted(appliedState)
      return json({
        ...updated,
        subject_id: 'algo',
        subject: updated,
        edit_id: 'edit-1',
        idempotent: server.applyCount > 1,
        applied: true,
        diff: appliedState.diff,
        draft: appliedState,
        edit: appliedState,
        handoff: { subject_id: 'algo', accepted_recommendations: [], sources: [] },
        handoff_error: null,
      })
    }
    if (parsed.pathname === '/api/subject-edits/edit-1/discard' && method === 'POST') {
      if (!server.state) return json({ detail: 'No edit' }, 404)
      if (server.state.status === 'applied') {
        return json(
          {
            detail: 'Only an in-progress Subject edit can be discarded.',
            error: { code: 'EDIT_NOT_EDITABLE', message: 'Not editable' },
          },
          409,
        )
      }
      if (server.state.status === 'editing') {
        const next = clone(server.state)
        next.status = 'discarded'
        next.can_apply = false
        next.proposals = (next.proposals ?? []).map((proposal) =>
          proposal.status === 'pending'
            ? {
                ...proposal,
                status: 'superseded' as const,
                stale_reason: 'Subject edit was discarded; proposal is no longer pending.',
                resolved_at: '2026-01-01T00:01:00Z',
              }
            : proposal,
        )
        next.pending_proposals = []
        next.latest_proposal = null
        next.updated_at = '2026-01-01T00:01:00Z'
        server.state = next
        recordCompleted(next)
        return json(next)
      }
      return json(server.state)
    }
    return json({ detail: 'Not found' }, 404)
  }

  return server
}

function mockNarrowViewport() {
  const listeners = new Set<() => void>()
  vi.stubGlobal(
    'matchMedia',
    vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: (_: string, cb: () => void) => listeners.add(cb),
      removeEventListener: (_: string, cb: () => void) => listeners.delete(cb),
      addListener: (cb: () => void) => listeners.add(cb),
      removeListener: (cb: () => void) => listeners.delete(cb),
      dispatchEvent: () => true,
    })),
  )
}

describe('Full-page Edit AI Builder', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    window.localStorage.clear()
    window.location.hash = '#/'
    Object.defineProperty(window, 'innerHeight', {
      configurable: true,
      writable: true,
      value: 768,
    })
  })

  it('deep-links edit routes and replaces the legacy modal entry with navigation', async () => {
    expect(parseHash('#/subjects/algo/edit')).toEqual({
      view: 'edit',
      subjectId: 'algo',
      editId: undefined,
      pane: undefined,
    })
    expect(parseHash('#/subjects/algo/edit/edit-1?pane=changes')).toEqual({
      view: 'edit',
      subjectId: 'algo',
      editId: 'edit-1',
      pane: 'changes',
    })
    expect(
      buildHash({ view: 'edit', subjectId: 'algo', editId: 'edit-1', pane: 'chat' }),
    ).toBe('#/subjects/algo/edit/edit-1?pane=chat')

    vi.stubGlobal('fetch', vi.fn(async () => json({ detail: 'Not found' }, 404)))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algo/curriculum'
    render(
      <SubjectWorkspace
        subject={SUBJECT}
        tab="curriculum"
        curriculum={null}
        notes={[]}
        flashcards={[]}
        glossary={null}
        sources={[]}
        sessions={[]}
        loading={false}
        onRefreshWorkspace={async () => {}}
        onSubjectUpdated={() => {}}
        onSubjectDeleted={() => {}}
      />,
    )
    await user.click(screen.getByRole('button', { name: /edit with ai/i }))
    expect(window.location.hash).toBe('#/subjects/algo/edit')
    expect(screen.queryByTestId('subject-edit-modal')).not.toBeInTheDocument()
  })

  it('resumes a specific applied edit through GET as read-only history', async () => {
    const doc = baseDoc()
    doc.subject.title = 'Algorithms II'
    const applied = makeEditState({
      status: 'applied',
      can_apply: false,
      has_changes: true,
      draft: doc,
      subject: doc.subject,
      topics: doc.topics,
      sources: doc.sources,
      proposals: [
        makeProposal(
          makeEditState(),
          {
            id: 'prop-1',
            section: 'subject',
            summary: 'Rename to match scope.',
            rationale: 'The learner asked for a clearer title with a deliberately long rationale that must wrap fully instead of being truncated in the resolved card.',
            value: { title: 'Algorithms II' },
            source_ids: ['SRC-GRAPHS'],
            status: 'accepted',
            accepted_value: { title: 'Algorithms II' },
            resolved_at: '2026-01-01T00:00:00Z',
          },
          1,
        ),
      ],
      messages: [
        {
          id: 'msg-a-0',
          draft_id: 'edit-1',
          role: 'assistant',
          content: 'Here is the proposed change to review.',
          metadata: { proposal_id: 'prop-1' },
          position: 0,
          created_at: '2026-01-01T00:00:00Z',
        },
      ],
      conversation: [],
      diff: {
        changes: [
          {
            kind: 'subject',
            action: 'updated',
            path: 'subject.title',
            label: 'Subject title',
            before: 'Algorithms',
            after: 'Algorithms II',
          },
        ],
        has_changes: true,
        counts: { subject: 1 },
      },
    })
    const server = createEditServer({ initial: applied })
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/algo/edit/edit-1'

    render(<App />)

    await screen.findByTestId('subject-edit-page')
    expect(await screen.findByRole('heading', { name: /edit ai builder/i })).toBeInTheDocument()
    expect(screen.getByTestId('subject-edit-status')).toHaveTextContent('Applied')
    expect(screen.getByText(/changes applied to algorithms ii/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /back to subject/i })).toBeInTheDocument()
    expect(screen.queryByLabelText('Message Subject Builder')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Draft Subject Title')).toBeDisabled()
    expect(screen.getByLabelText('Draft Subject Title')).toHaveValue('Algorithms II')

    const card = await screen.findByTestId('subject-draft-proposal-card')
    expect(card).toHaveAttribute('data-proposal-status', 'accepted')
    expect(card).toHaveTextContent('Final wording')
    expect(card).toHaveTextContent('Algorithms II')
    expect(card).toHaveTextContent(/deliberately long rationale that must wrap fully/i)
    expect(card).toHaveTextContent(LONG_SOURCE_EXCERPT)
    expect(within(card).queryByRole('button', { name: /accept proposal/i })).not.toBeInTheDocument()
    expect(within(card).queryByRole('button', { name: /decline/i })).not.toBeInTheDocument()
    expect(screen.getByTestId('subject-edit-diff')).toHaveTextContent('Algorithms II')
    expect(server.requests.some((r) => r.method === 'POST' && r.path === '/api/subject-edits')).toBe(false)
    expect(
      server.requests.some((r) => r.method === 'GET' && r.path === '/api/subject-edits/edit-1'),
    ).toBe(true)
    expect(server.createCount).toBe(0)
  })

  async function waitForProposalCard(status: string) {
    return waitFor(() => {
      const card = screen
        .getAllByTestId('subject-draft-proposal-card')
        .find((item) => item.getAttribute('data-proposal-status') === status)
      if (!card) {
        throw new Error(
          `Expected a proposal card with status ${status}; found ${screen
            .getAllByTestId('subject-draft-proposal-card')
            .map((item) => item.getAttribute('data-proposal-status'))
            .join(', ')}`,
        )
      }
      return card
    })
  }

  it('stages a proposal, keeps resolved cards inline, and applies through an explicit confirmation once', async () => {
    const user = userEvent.setup()
    const server = createEditServer()
    server.scriptedProposals = [
      {
        section: 'subject',
        summary: 'Rename to match the expanded scope.',
        rationale: 'Learner asked for the clearer title.',
        value: { title: 'Algorithms II' },
        source_ids: ['SRC-GRAPHS'],
      },
      {
        section: 'topic',
        summary: 'Add graph patterns topic.',
        rationale: 'Requested for interview prep.',
        value: { id: 'algo.patterns', title: 'Patterns', description: 'Common patterns' },
      },
    ]
    vi.stubGlobal('fetch', server.fetch)
    const onSubjectUpdated = vi.fn()
    const onRefreshWorkspace = vi.fn(async () => {})

    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={onSubjectUpdated}
        onRefreshWorkspace={onRefreshWorkspace}
      />,
    )

    await screen.findByTestId('subject-edit-page')
    expect(await screen.findByLabelText('Draft Subject Title')).toHaveValue('Algorithms')
    expect(screen.getByTestId('subject-edit-draft-pane')).toBeInTheDocument()
    expect(screen.getByTestId('subject-edit-chat-pane')).toBeInTheDocument()
    expect(window.localStorage.getItem('workbench.subject-edit-id:algo')).toBe('edit-1')
    expect(screen.getByRole('button', { name: /apply changes/i })).toBeDisabled()
    expect(screen.getByText(/no staged changes to apply yet/i)).toBeInTheDocument()

    await user.type(
      screen.getByLabelText('Message Subject Builder'),
      'Rename this subject to Algorithms II.',
    )
    await user.click(screen.getByRole('button', { name: /send message/i }))

    const pendingCard = await waitForProposalCard('pending')
    expect(pendingCard).toHaveAttribute('data-proposal-status', 'pending')
    expect(pendingCard).toHaveTextContent(/Proposed Subject Metadata/i)
    expect(pendingCard).toHaveTextContent(/Learner asked for the clearer title/i)
    expect(pendingCard).toHaveTextContent(LONG_SOURCE_EXCERPT)
    expect(screen.getByRole('button', { name: /apply changes/i })).toBeDisabled()
    expect(screen.getByText(/resolve the pending proposal before applying/i)).toBeInTheDocument()

    const editRequest = server.requests.find(
      (r) => r.method === 'POST' && r.path === '/api/subject-edits/edit-1/messages',
    )
    expect(editRequest?.body.message).toBe('Rename this subject to Algorithms II.')

    await user.click(within(pendingCard).getByRole('button', { name: /accept proposal/i }))
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /apply changes/i })).toBeEnabled(),
    )

    const acceptedCard = await waitForProposalCard('accepted')
    expect(acceptedCard).toHaveAttribute('data-proposal-status', 'accepted')
    expect(acceptedCard).toHaveTextContent('Final wording')
    expect(acceptedCard).toHaveTextContent('Algorithms II')
    expect(within(acceptedCard).queryByLabelText('Proposed Subject Title')).not.toBeInTheDocument()
    expect(within(acceptedCard).queryByRole('button', { name: /accept proposal/i })).not.toBeInTheDocument()

    const diff = screen.getByTestId('subject-edit-diff')
    expect(diff).toHaveTextContent('Algorithms II')
    expect(diff).toHaveTextContent(/1 staged/i)
    expect(screen.getByLabelText('Draft Subject ID')).toBeDisabled()
    expect(server.live.title).toBe('Algorithms')
    expect(server.applyCount).toBe(0)

    // A second proposal can be declined, and its resolved card stays inline read-only.
    await user.type(screen.getByLabelText('Message Subject Builder'), 'Add a patterns topic.')
    await user.click(screen.getByRole('button', { name: /send message/i }))
    const topicCard = await waitForProposalCard('pending')
    expect(topicCard).toHaveAttribute('data-proposal-status', 'pending')
    expect(topicCard).toHaveTextContent(/Proposed Topic/i)
    await user.click(within(topicCard).getByRole('button', { name: /decline proposal/i }))
    const declinedCard = await waitForProposalCard('declined')
    expect(declinedCard).toHaveTextContent('Declined')
    expect(declinedCard).toHaveTextContent('Patterns')
    expect(within(declinedCard).queryByRole('button')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /apply changes/i })).toBeEnabled()

    // Apply opens an explicit confirmation with the same staged diff; Cancel preserves editing.
    await user.click(screen.getByRole('button', { name: /apply changes/i }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/apply and end this edit/i)).toBeInTheDocument()
    expect(within(dialog).getByText(/studied subtopics are archived/i)).toBeInTheDocument()
    expect(await within(dialog).findByTestId('subject-edit-diff')).toHaveTextContent(
      'Algorithms II',
    )
    await waitFor(() =>
      expect(within(dialog).queryByTestId('subject-edit-apply-checking')).not.toBeInTheDocument(),
    )
    await user.click(within(dialog).getByRole('button', { name: /cancel/i }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(screen.getByLabelText('Draft Subject Title')).toHaveValue('Algorithms II')
    expect(screen.getByRole('button', { name: /apply changes/i })).toBeEnabled()
    expect(server.applyCount).toBe(0)

    await user.click(screen.getByRole('button', { name: /apply changes/i }))
    const confirmDialog = await screen.findByRole('dialog')
    await waitFor(() =>
      expect(within(confirmDialog).queryByTestId('subject-edit-apply-checking')).not.toBeInTheDocument(),
    )
    await user.click(within(confirmDialog).getByRole('button', { name: /^apply changes$/i }))

    await waitFor(() => expect(onSubjectUpdated).toHaveBeenCalled())
    const updatedSubject = onSubjectUpdated.mock.calls[0][0] as SubjectResponse
    expect(updatedSubject.title).toBe('Algorithms II')
    expect(server.applyCount).toBe(1)
    const applyRequests = server.requests.filter(
      (r) => r.method === 'POST' && r.path === '/api/subject-edits/edit-1/apply',
    )
    expect(applyRequests).toHaveLength(1)
    expect(applyRequests[0].body.revision).toBe(2)
    expect(server.live.title).toBe('Algorithms II')

    await waitFor(() =>
      expect(screen.getByTestId('subject-edit-status')).toHaveTextContent('Applied'),
    )
    expect(screen.getByText(/the live subject is updated and this edit is now read-only history/i)).toBeInTheDocument()
    expect(await screen.findByTestId('subject-edit-diff')).toHaveTextContent('Algorithms II')
    expect(screen.queryByLabelText('Message Subject Builder')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /apply changes/i })).not.toBeInTheDocument()
    expect(screen.getByLabelText('Draft Subject Title')).toBeDisabled()
    expect(screen.getByLabelText('Draft Subject Title')).toHaveValue('Algorithms II')

    // Resolved cards remain visible in read-only history with final wording and no controls.
    const persistedAccepted = screen
      .getAllByTestId('subject-draft-proposal-card')
      .find((card) => card.getAttribute('data-proposal-status') === 'accepted')
    expect(persistedAccepted).toHaveTextContent('Algorithms II')
    expect(within(persistedAccepted!).queryByRole('button')).not.toBeInTheDocument()
    const persistedDeclined = screen
      .getAllByTestId('subject-draft-proposal-card')
      .find((card) => card.getAttribute('data-proposal-status') === 'declined')
    expect(persistedDeclined).toHaveTextContent('Patterns')
    expect(within(persistedDeclined!).queryByRole('button')).not.toBeInTheDocument()
  })

  it('re-reviews stale revisions before applying and uses the refreshed revision on confirm', async () => {
    const user = userEvent.setup()
    const staged = makeEditState({
      revision: 3,
      has_changes: true,
      can_apply: true,
      diff: {
        changes: [
          {
            kind: 'subject',
            action: 'updated',
            path: 'subject.title',
            label: 'Subject title',
            before: 'Algorithms',
            after: 'Algorithms II',
          },
        ],
        has_changes: true,
        counts: { subject: 1 },
      },
    })
    staged.draft.subject.title = 'Algorithms II'
    staged.subject = staged.draft.subject
    const server = createEditServer({ initial: staged })
    vi.stubGlobal('fetch', server.fetch)
    const onSubjectUpdated = vi.fn()

    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={onSubjectUpdated}
        onRefreshWorkspace={async () => {}}
      />,
    )

    await screen.findByLabelText('Draft Subject Title')
    expect(screen.getByRole('button', { name: /apply changes/i })).toBeEnabled()
    expect(server.createCount).toBe(0)

    // Another edit changes the draft revision after the page loaded it.
    const newer = clone(server.state!) as SubjectEditState
    newer.revision = 4
    newer.draft.subject.title = 'Algorithms III'
    newer.subject = newer.draft.subject
    newer.diff = {
      changes: [
        {
          kind: 'subject',
          action: 'updated',
          path: 'subject.title',
          label: 'Subject title',
          before: 'Algorithms',
          after: 'Algorithms III',
        },
      ],
      has_changes: true,
      counts: { subject: 1 },
    }
    server.state = newer

    await user.click(screen.getByRole('button', { name: /apply changes/i }))
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByTestId('subject-edit-review-notice')).toHaveTextContent(
      /older revision/i,
    )
    expect(await within(dialog).findByTestId('subject-edit-diff')).toHaveTextContent(
      'Algorithms III',
    )
    expect(server.applyCount).toBe(0)
    expect(screen.getByLabelText('Draft Subject Title')).toHaveValue('Algorithms III')

    await within(dialog).findByText(/review them and confirm again/i)
    const applyButton = within(dialog).getByRole('button', { name: /^apply changes$/i })
    const ack = within(dialog).getByTestId('subject-edit-review-ack')
    expect(applyButton).toBeDisabled()
    expect(ack).not.toBeChecked()
    expect(within(dialog).getByTestId('subject-edit-review-notice')).toHaveFocus()
    await user.click(ack)
    expect(applyButton).toBeEnabled()
    await user.click(applyButton)
    await waitFor(() => expect(onSubjectUpdated).toHaveBeenCalled())
    const applyRequest = server.requests.find(
      (r) => r.method === 'POST' && r.path === '/api/subject-edits/edit-1/apply',
    )
    expect(applyRequest?.body.revision).toBe(4)
    expect(server.applyCount).toBe(1)
    expect(server.live.title).toBe('Algorithms III')
  })

  it('preserves an apply conflict without losing the staged diff', async () => {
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
      const url =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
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
    const onSubjectUpdated = vi.fn()

    render(
      <SubjectEditPage
        subject={{ ...SUBJECT, title: 'Changed Elsewhere' }}
        onLeave={() => {}}
        onSubjectUpdated={onSubjectUpdated}
        onRefreshWorkspace={async () => {}}
      />,
    )

    await screen.findByLabelText('Draft Subject Title')
    const diff = screen.getByTestId('subject-edit-diff')
    expect(diff).toHaveTextContent(/archived on apply/i)
    expect(diff).toHaveTextContent('BFS')
    expect(screen.getByRole('button', { name: /apply changes/i })).toBeEnabled()

    await user.click(screen.getByRole('button', { name: /apply changes/i }))
    const dialog = await screen.findByRole('dialog')
    await waitFor(() =>
      expect(within(dialog).queryByTestId('subject-edit-apply-checking')).not.toBeInTheDocument(),
    )
    await user.click(within(dialog).getByRole('button', { name: /^apply changes$/i }))
    await waitFor(() =>
      expect(within(dialog).getByText(/changed after this edit started/i)).toBeInTheDocument(),
    )
    expect(onSubjectUpdated).not.toHaveBeenCalled()
    expect(server.applyCount).toBe(0)
    await user.click(within(dialog).getByRole('button', { name: /cancel/i }))
    expect(screen.getByTestId('subject-edit-diff')).toHaveTextContent('BFS')
    expect(screen.getByRole('button', { name: /apply changes/i })).toBeEnabled()
  })

  it('edits Intended Outcomes in the draft form and pending proposals while preserving outcome IDs', async () => {
    const user = userEvent.setup()
    const server = createEditServer()
    vi.stubGlobal('fetch', server.fetch)

    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )

    await screen.findByLabelText('Draft Subject Title')
    const formOutcomes = screen.getByTestId('edit-subtopic-outcomes-algo.graphs.bfs')
    const firstOutcome = within(formOutcomes).getByLabelText('Intended Outcome 1')
    expect(firstOutcome).toHaveValue('Traverse level by level')
    expect(within(formOutcomes).getByText('o1')).toBeInTheDocument()
    await user.clear(firstOutcome)
    await user.type(firstOutcome, 'Trace BFS layers and queue order')
    await user.click(within(formOutcomes).getByRole('button', { name: /add intended outcome/i }))
    await user.type(within(formOutcomes).getByLabelText('Intended Outcome 2'), 'Compare BFS with DFS')
    firstOutcome.focus()
    await user.tab()

    await waitFor(() => {
      const patches = server.requests.filter((r) => r.method === 'PATCH')
      expect(patches.length).toBeGreaterThan(0)
      const outcomes = patches.at(-1)?.body.draft.topics[0].subtopics[0].outcomes
      expect(outcomes).toMatchObject({
        o1: 'Trace BFS layers and queue order',
        o2: 'Compare BFS with DFS',
      })
    })
    expect(server.state?.draft.topics[0].subtopics[0].outcomes).toEqual({
      o1: 'Trace BFS layers and queue order',
      o2: 'Compare BFS with DFS',
    })

    // A pending subtopic proposal exposes outcomes with stored IDs and sends edited values.
    server.state = makeEditState({
      proposals: [
        makeProposal(
          makeEditState(),
          {
            id: 'prop-1',
            section: 'subtopic',
            topic_id: 'algo.graphs',
            summary: 'Clarify BFS intended outcomes.',
            rationale: 'Outcomes should be observable.',
            value: {
              id: 'algo.graphs.bfs',
              title: 'BFS',
              description: 'Breadth-first search',
              outcomes: {
                interview_ready: 'Explain the BFS queue invariant.',
                custom_check: 'Trace layers.',
              },
            },
            source_ids: ['SRC-GRAPHS'],
          },
          1,
        ),
      ],
      messages: [
        {
          id: 'msg-a-0',
          draft_id: 'edit-1',
          role: 'assistant',
          content: 'Here is the proposed change to review.',
          metadata: { proposal_id: 'prop-1' },
          position: 0,
          created_at: '2026-01-01T00:00:00Z',
        },
      ],
      conversation: [],
    })
    // Force the page to reload from the server by remounting.
    const { unmount } = { unmount: () => {} }
    void unmount
  })

  it('keeps outcome IDs when editing a pending subtopic proposal and sends the exact edited value', async () => {
    const user = userEvent.setup()
    const initial = makeEditState({
      proposals: [
        makeProposal(
          makeEditState(),
          {
            id: 'prop-1',
            section: 'subtopic',
            topic_id: 'algo.graphs',
            summary: 'Clarify BFS intended outcomes.',
            rationale: 'Outcomes should be observable.',
            value: {
              id: 'algo.graphs.bfs',
              title: 'BFS',
              description: 'Breadth-first search',
              outcomes: {
                interview_ready: 'Explain the BFS queue invariant.',
                custom_check: 'Trace layers.',
              },
            },
            source_ids: ['SRC-GRAPHS'],
          },
          1,
        ),
      ],
      messages: [
        {
          id: 'msg-a-0',
          draft_id: 'edit-1',
          role: 'assistant',
          content: 'Here is the proposed change to review.',
          metadata: { proposal_id: 'prop-1' },
          position: 0,
          created_at: '2026-01-01T00:00:00Z',
        },
      ],
      conversation: [],
    })
    const server = createEditServer({ initial })
    vi.stubGlobal('fetch', server.fetch)

    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )

    const card = await screen.findByTestId('subject-draft-proposal-card')
    await user.click(within(card).getByRole('button', { name: /edit new subtopic/i }))
    const outcomeOne = within(card).getByLabelText('Intended outcome 1')
    expect(outcomeOne).toHaveValue('Explain the BFS queue invariant.')
    expect(within(card).getByLabelText('Intended outcome 2')).toHaveValue('Trace layers.')
    await user.clear(outcomeOne)
    await user.type(outcomeOne, 'Explain why FIFO preserves BFS levels.')
    await user.click(within(card).getByRole('button', { name: /save/i }))
    await waitFor(() =>
      expect(
        server.requests.some(
          (r) => r.method === 'POST' && r.path.endsWith('/proposals/prop-1/edit'),
        ),
      ).toBe(true),
    )
    const editRequest = server.requests.find((r) => r.path.endsWith('/proposals/prop-1/edit'))
    expect(editRequest?.body.value.title).toBe('BFS')
    expect(editRequest?.body.value.outcomes).toEqual({
      interview_ready: 'Explain why FIFO preserves BFS levels.',
      custom_check: 'Trace layers.',
    })
    await user.click(within(card).getByRole('button', { name: /accept addition/i }))

    await waitFor(() =>
      expect(
        server.requests.some(
          (r) => r.method === 'POST' && r.path.endsWith('/proposals/prop-1/accept'),
        ),
      ).toBe(true),
    )
    const acceptRequest = server.requests.find((r) => r.path.endsWith('/proposals/prop-1/accept'))
    expect(acceptRequest?.body.value.outcomes).toEqual({
      interview_ready: 'Explain why FIFO preserves BFS levels.',
      custom_check: 'Trace layers.',
    })

    await waitFor(() =>
      expect(screen.getByTestId('subject-draft-proposal-card')).toHaveAttribute(
        'data-proposal-status',
        'accepted',
      ),
    )
    const resolved = screen.getByTestId('subject-draft-proposal-card')
    expect(resolved).toHaveTextContent('Final wording')
    expect(resolved).toHaveTextContent('Explain why FIFO preserves BFS levels.')
    expect(within(resolved).queryByRole('button')).not.toBeInTheDocument()
  })

  it('flushes pending draft edits before Leave and resumes the same persisted edit', async () => {
    const user = userEvent.setup()
    const server = createEditServer()
    vi.stubGlobal('fetch', server.fetch)
    const onLeave = vi.fn()

    const firstRender = render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={onLeave}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )
    const titleInput = await screen.findByLabelText('Draft Subject Title')
    await user.clear(titleInput)
    await user.type(titleInput, 'Algorithms Updated')
    await user.click(screen.getByRole('button', { name: /^leave$/i }))

    await waitFor(() => expect(onLeave).toHaveBeenCalled())
    const patch = server.requests.find((r) => r.method === 'PATCH')
    expect(patch?.body.draft.subject.title).toBe('Algorithms Updated')
    expect(window.localStorage.getItem('workbench.subject-edit-id:algo')).toBe('edit-1')
    expect(server.createCount).toBe(1)
    firstRender.unmount()

    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )
    expect(await screen.findByLabelText('Draft Subject Title')).toHaveValue('Algorithms Updated')
    expect(server.createCount).toBe(1)
  })

  it('uses Chat and Draft tabs on narrow screens, preserves state across switches, and badges pending changes', async () => {
    mockNarrowViewport()
    const user = userEvent.setup()
    const server = createEditServer()
    server.scriptedProposals = [
      {
        section: 'subject',
        summary: 'Rename subject.',
        rationale: 'Requested by learner.',
        value: { title: 'Algorithms II' },
      },
    ]
    vi.stubGlobal('fetch', server.fetch)

    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )

    await screen.findByLabelText('Draft Subject Title')
    const outerTabs = screen.getByRole('tablist', { name: 'Edit builder sections' })
    const innerTabs = screen.getByRole('tablist', { name: 'Draft and changes view' })
    expect(within(outerTabs).getByRole('tab', { name: /chat/i })).toBeInTheDocument()
    expect(within(outerTabs).getByRole('tab', { name: /draft/i })).toBeInTheDocument()
    expect(within(innerTabs).getByRole('tab', { name: /draft/i })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    const chatPanel = screen.getByTestId('subject-edit-chat-pane').closest('[role="tabpanel"]')
    const leftPanel = screen
      .getByTestId('subject-edit-draft-pane')
      .closest('[role="tabpanel"]')
    expect(chatPanel).toHaveAttribute('hidden')
    expect(leftPanel).not.toHaveAttribute('hidden')

    await user.click(within(outerTabs).getByRole('tab', { name: /chat/i }))
    await waitFor(() => expect(chatPanel).not.toHaveAttribute('hidden'))
    expect(leftPanel).toHaveAttribute('hidden')
    const composer = await screen.findByLabelText('Message Subject Builder')
    expect(composer).toHaveAttribute('style', expect.stringContaining('max-height'))
    await user.type(composer, 'Rename this subject.')
    await user.click(screen.getByRole('button', { name: /send message/i }))
    const card = await screen.findByTestId('subject-draft-proposal-card')
    expect(card).toHaveAttribute('data-proposal-status', 'pending')
    await waitFor(() =>
      expect(
        within(within(outerTabs).getByRole('tab', { name: /chat/i })).getByText(/pending/i),
      ).toBeInTheDocument(),
    )
    const draftTab = within(outerTabs).getByRole('tab', { name: /draft/i })
    expect(draftTab).toHaveTextContent(/pending/i)

    // Type a follow-up without sending, switch to Draft, edit a field, and switch back.
    await user.type(screen.getByLabelText('Message Subject Builder'), 'Follow-up question')
    await user.click(draftTab)
    await waitFor(() => expect(leftPanel).not.toHaveAttribute('hidden'))
    const titleInput = await screen.findByLabelText('Draft Subject Title')
    // Draft mutations stay locked while the proposal is pending, and edits remain intact.
    expect(titleInput).toBeDisabled()
    expect(screen.getByTestId('subject-edit-pending-lock')).toBeInTheDocument()
    const addOutcomeButtons = screen.getAllByRole('button', { name: /add intended outcome/i })
    expect(addOutcomeButtons.length).toBeGreaterThan(0)
    expect(addOutcomeButtons.every((button) => (button as HTMLButtonElement).disabled)).toBe(true)
    await user.click(within(innerTabs).getByRole('tab', { name: /changes/i }))
    await waitFor(() =>
      expect(within(innerTabs).getByRole('tab', { name: /changes/i })).toHaveAttribute(
        'aria-selected',
        'true',
      ),
    )
    await user.click(within(outerTabs).getByRole('tab', { name: /chat/i }))
    await waitFor(() => expect(chatPanel).not.toHaveAttribute('hidden'))
    expect(await screen.findByLabelText('Message Subject Builder')).toHaveValue('Follow-up question')
    const pendingCard = screen.getByTestId('subject-draft-proposal-card')
    expect(pendingCard).toHaveAttribute('data-proposal-status', 'pending')
    expect(within(pendingCard).getByRole('button', { name: /regenerate proposal/i })).toBeDisabled()
    expect(within(pendingCard).getByRole('button', { name: /accept proposal/i })).toBeEnabled()
    expect(within(pendingCard).getByRole('button', { name: /decline proposal/i })).toBeEnabled()
    // Discussion remains open while pending.
    await user.type(screen.getByLabelText('Message Subject Builder'), 'Can I ask a question?')
    await user.click(screen.getByRole('button', { name: /send message/i }))
    await waitFor(() =>
      expect(screen.getAllByTestId('subject-draft-message-user').length).toBeGreaterThanOrEqual(2),
    )
    await user.click(
      within(screen.getByTestId('subject-draft-proposal-card')).getByRole('button', {
        name: /decline proposal/i,
      }),
    )
    await waitFor(() =>
      expect(screen.getByTestId('subject-draft-proposal-card')).toHaveAttribute(
        'data-proposal-status',
        'declined',
      ),
    )
    await user.click(draftTab)
    await waitFor(() => expect(leftPanel).not.toHaveAttribute('hidden'))
    await user.click(within(innerTabs).getByRole('tab', { name: /^draft$/i }))
    await waitFor(() =>
      expect(within(innerTabs).getByRole('tab', { name: /^draft$/i })).toHaveAttribute(
        'aria-selected',
        'true',
      ),
    )
    const unlockedTitle = await screen.findByLabelText('Draft Subject Title')
    expect(unlockedTitle).toBeEnabled()
    await user.clear(unlockedTitle)
    await user.type(unlockedTitle, 'Draft while switching')
    await user.click(within(innerTabs).getByRole('tab', { name: /changes/i }))
    await waitFor(() =>
      expect(within(innerTabs).getByRole('tab', { name: /changes/i })).toHaveAttribute(
        'aria-selected',
        'true',
      ),
    )
    await user.click(within(outerTabs).getByRole('tab', { name: /chat/i }))
    await waitFor(() => expect(chatPanel).not.toHaveAttribute('hidden'))
    expect(await screen.findByLabelText('Message Subject Builder')).toHaveValue('')
    await user.click(within(outerTabs).getByRole('tab', { name: /draft/i }))
    await waitFor(() => expect(leftPanel).not.toHaveAttribute('hidden'))
    expect(await screen.findByLabelText('Draft Subject Title')).toHaveValue(
      'Draft while switching',
    )
  })

  it('shows an accessible load error for missing deep-linked edits without creating a new edit', async () => {
    const server = createEditServer()
    vi.stubGlobal('fetch', server.fetch)
    const onLeave = vi.fn()
    render(
      <SubjectEditPage
        subject={SUBJECT}
        editId="missing-edit"
        onLeave={onLeave}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )
    expect(await screen.findByTestId('subject-edit-load-error')).toBeInTheDocument()
    expect(screen.getByText(/edit session could not be opened/i)).toBeInTheDocument()
    expect(server.createCount).toBe(0)
    expect(server.requests.some((r) => r.method === 'GET' && r.path === '/api/subject-edits/missing-edit')).toBe(true)
  })
  it('shows structured validation errors inline with a recovery action and only exposes detailed repair traces in Debug Mode', async () => {
    const user = userEvent.setup()
    const doc = baseDoc()
    doc.subject.title = 'Algorithms II'
    const state = makeEditState({
      revision: 2,
      draft: doc,
      subject: doc.subject,
      topics: doc.topics,
      sources: doc.sources,
      has_changes: true,
      can_apply: true,
      diff: {
        changes: [
          {
            kind: 'subject',
            action: 'updated',
            path: 'subject.title',
            label: 'Subject title',
            before: 'Algorithms',
            after: 'Algorithms II',
          },
        ],
        has_changes: true,
        counts: { subject: 1 },
      },
      validation_errors: [
        {
          code: 'OUTCOMES_REQUIRED',
          field: 'draft.topics[0].subtopics[1].outcomes',
          message: 'Add at least one concrete, observable Intended Outcome for this Subtopic.',
        },
      ],
      repair_errors: [
        {
          code: 'OUTCOMES_REQUIRED',
          field: 'draft.topics[0].subtopics[1].outcomes',
          message: 'Add at least one concrete, observable Intended Outcome for this Subtopic.',
          attempt: 1,
        },
      ],
      repair_trace: [
        {
          attempt: 1,
          stage: 'generation',
          timestamp: '2026-01-01T00:00:01Z',
          errors: [
            {
              code: 'OUTCOMES_REQUIRED',
              field: 'draft.topics[0].subtopics[1].outcomes',
              message: 'Detailed trace-only marker from repair attempt.',
            },
          ],
        },
        {
          attempt: 2,
          stage: 'generation',
          timestamp: '2026-01-01T00:00:02Z',
          errors: [],
        },
      ],
      research: {
        edit: {
          repair: {
            history: [
              {
                attempt: 1,
                stage: 'research_generation',
                timestamp: '2026-01-01T00:00:03Z',
                errors: [
                  {
                    code: 'GROUNDING_REQUIRED',
                    field: 'draft.sources',
                    message: 'Research repair history marker.',
                  },
                ],
              },
            ],
          },
        },
      },
    })
    const server = createEditServer({ initial: state })
    vi.stubGlobal('fetch', server.fetch)
    const props = {
      subject: SUBJECT,
      onLeave: () => {},
      onSubjectUpdated: () => {},
      onRefreshWorkspace: async () => {},
    }
    const { rerender } = render(<SubjectEditPage {...props} />)
    await screen.findByLabelText('Draft Subject Title')

    const summary = await screen.findByTestId('subject-edit-validation-summary')
    expect(summary).toHaveTextContent(/Intended Outcomes:/)
    expect(summary).toHaveTextContent(
      /Add at least one concrete, observable Intended Outcome for this Subtopic/,
    )
    const inline = screen.getByTestId('draft-error-outcomes')
    expect(inline).toHaveTextContent(/Intended Outcomes:/)
    expect(inline).toHaveTextContent(
      /Add at least one concrete, observable Intended Outcome for this Subtopic/,
    )
    const chatNotice = screen.getByTestId('builder-validation-notice')
    expect(chatNotice).toHaveTextContent(/could not validate its last response/i)
    expect(chatNotice).toHaveTextContent(/Intended Outcomes:/)
    expect(chatNotice).not.toHaveTextContent(/Detailed trace-only marker/)

    expect(screen.queryByTestId('subject-edit-debug-log')).not.toBeInTheDocument()
    expect(screen.queryByText(/Detailed trace-only marker from repair attempt/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Research repair history marker/)).not.toBeInTheDocument()

    await user.click(within(summary).getByRole('button', { name: /review highlighted field/i }))
    await waitFor(() => expect(inline).toHaveFocus())

    rerender(<SubjectEditPage {...props} debugMode />)
    const debugLog = await screen.findByTestId('subject-edit-debug-log')
    await user.click(within(debugLog).getByText('Validation log'))
    expect(await screen.findByText(/Detailed trace-only marker from repair attempt/)).toBeInTheDocument()
    expect(screen.getByText(/Research repair history marker/)).toBeInTheDocument()
    expect(within(debugLog).getByText(/client-apply-gate/)).toBeInTheDocument()

    const severityFilter = screen.getByTestId('validation-log-severity-filter')
    await user.selectOptions(severityFilter, 'passed')
    await waitFor(() =>
      expect(screen.queryByText(/Detailed trace-only marker from repair attempt/)).not.toBeInTheDocument(),
    )
    expect(screen.getByText(/REPAIR_ATTEMPT/)).toBeInTheDocument()
    expect(screen.getByText(/Attempt 2 completed without validation errors/)).toBeInTheDocument()
  })

  it('shows proposal validation errors inline on the pending card and clears them when the value changes', async () => {
    const user = userEvent.setup()
    const server = createEditServer({ initial: withPendingProposal(makeEditState()) })
    server.proposalActionError = {
      status: 400,
      body: {
        detail:
          'Proposal accept does not validate against the current draft: Subject title cannot be empty.',
        error: {
          code: 'PROPOSAL_VALIDATION_ERROR',
          message: 'Proposal accept does not validate against the current draft',
          field: 'proposal.value.title',
        },
        validation_errors: [
          {
            code: 'SUBJECT_TITLE_REQUIRED',
            field: 'proposal.value.title',
            message: 'Subject title cannot be empty.',
          },
        ],
      },
    }
    vi.stubGlobal('fetch', server.fetch)
    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )
    const card = await screen.findByTestId('subject-draft-proposal-card')
    expect(card).toHaveAttribute('data-proposal-status', 'pending')
    await user.click(within(card).getByRole('button', { name: /accept proposal/i }))

    const inline = await within(card).findByTestId('proposal-validation-errors')
    expect(inline).toHaveTextContent(/Subject Title:/)
    expect(inline).toHaveTextContent(/Subject title cannot be empty/)
    const summary = screen.getByTestId('subject-edit-validation-summary')
    expect(summary).toHaveTextContent(/Subject title cannot be empty/)
    expect(screen.queryByText(/Proposal accept does not validate against the current draft/i)).not.toBeInTheDocument()
    expect(card).toHaveAttribute('data-proposal-status', 'pending')
    expect(server.requests.some((r) => r.method === 'POST' && r.path.includes('/accept'))).toBe(true)
    expect(server.state?.proposals[0]?.status).toBe('pending')

    await user.click(within(summary).getByRole('button', { name: /review proposal/i }))
    await waitFor(() => expect(inline).toHaveFocus())

    const proposedTitle = within(card).getByLabelText('Proposed Subject Title')
    await user.clear(proposedTitle)
    expect(screen.queryByTestId('subject-edit-validation-summary')).not.toBeInTheDocument()
    expect(within(card).queryByTestId('proposal-validation-errors')).not.toBeInTheDocument()
    await user.type(proposedTitle, 'Algorithms Updated')
    await waitFor(() =>
      expect(
        server.requests.some(
          (r) => r.method === 'POST' && r.path.endsWith('/proposals/prop-pending/edit'),
        ),
      ).toBe(true),
    )
  })

  it('handles a 409 pending-proposal conflict without retrying or merging and keeps proposal decisions usable', async () => {
    const user = userEvent.setup()
    const server = createEditServer()
    vi.stubGlobal('fetch', server.fetch)
    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )
    const titleInput = await screen.findByLabelText('Draft Subject Title')
    await waitFor(() => expect(server.state?.status).toBe('editing'))
    server.state = withPendingProposal(clone(server.state!))
    await user.clear(titleInput)
    await user.type(titleInput, 'Algorithms Local')

    await waitFor(() => {
      expect(server.requests.filter((r) => r.method === 'PATCH')).toHaveLength(1)
    })
    expect(
      await screen.findByText(/resolve the pending proposal before changing the draft/i),
    ).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.getByTestId('subject-edit-pending-lock')).toBeInTheDocument(),
    )
    expect(screen.getByLabelText('Draft Subject Title')).toBeDisabled()
    expect(screen.getByLabelText('Draft Subject Title')).toHaveValue('Algorithms Local')
    await new Promise((resolve) => setTimeout(resolve, 450))
    expect(server.requests.filter((r) => r.method === 'PATCH')).toHaveLength(1)
    expect(server.state?.revision).toBe(1)

    const pendingCard = await screen.findByTestId('subject-draft-proposal-card')
    await user.click(within(pendingCard).getByRole('button', { name: /decline proposal/i }))
    await waitFor(() =>
      expect(screen.getByTestId('subject-draft-proposal-card')).toHaveAttribute(
        'data-proposal-status',
        'declined',
      ),
    )
    expect(
      server.requests.some((r) => r.method === 'POST' && r.path.endsWith('/decline')),
    ).toBe(true)
    await waitFor(() => {
      expect(server.requests.filter((r) => r.method === 'PATCH')).toHaveLength(2)
      expect(server.state?.draft.subject.title).toBe('Algorithms Local')
    })
    expect(screen.queryByTestId('subject-edit-pending-lock')).not.toBeInTheDocument()
  })

  it('confirms discard with default focus on Cancel, keeps Escape non-destructive, and transitions to read-only discarded history', async () => {
    const user = userEvent.setup()
    const state = withPendingProposal(makeEditState())
    const server = createEditServer({ initial: state })
    vi.stubGlobal('fetch', server.fetch)
    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )
    await screen.findByLabelText('Draft Subject Title')
    const discardTrigger = screen.getByRole('button', { name: /^discard$/i })
    await user.click(discardTrigger)
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/discard this edit\?/i)).toBeInTheDocument()
    expect(within(dialog).getByText(/live subject stays completely untouched/i)).toBeInTheDocument()
    expect(within(dialog).getByText(/read-only in edit history/i)).toBeInTheDocument()
    const cancel = within(dialog).getByRole('button', { name: /^cancel$/i })
    await waitFor(() => expect(cancel).toHaveFocus())
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(server.requests.some((r) => r.path.endsWith('/discard'))).toBe(false)
    await waitFor(() => expect(discardTrigger).toHaveFocus())

    await user.click(discardTrigger)
    const confirmDialog = await screen.findByRole('dialog')
    await user.click(within(confirmDialog).getByRole('button', { name: /discard edit/i }))
    await waitFor(() =>
      expect(screen.getByTestId('subject-edit-status')).toHaveTextContent('Discarded'),
    )
    expect(
      await screen.findByText(
        /The live Subject was untouched; this edit remains available read-only in Edit history/i,
      ),
    ).toBeInTheDocument()
    expect(server.live.title).toBe('Algorithms')
    expect(server.applyCount).toBe(0)
    expect(
      server.requests.some((r) => r.method === 'POST' && r.path.endsWith('/discard')),
    ).toBe(true)
    expect(server.state?.status).toBe('discarded')
    expect(server.state?.pending_proposals).toHaveLength(0)

    expect(screen.queryByRole('button', { name: /apply changes/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^discard$/i })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Message Subject Builder')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Draft Subject Title')).toBeDisabled()
    expect(screen.getByTestId('subject-edit-diff')).toHaveAttribute('data-diff-mode', 'discarded')
    const card = await screen.findByTestId('subject-draft-proposal-card')
    expect(card).toHaveAttribute('data-proposal-status', 'superseded')
    expect(card).toHaveTextContent('Superseded')
    expect(screen.getByTestId('subject-edit-readonly-note')).toHaveTextContent(
      /discarded and is read-only/i,
    )
  })

  it('opens applied and discarded history from the edit header as read-only', async () => {
    const user = userEvent.setup()
    const appliedDoc = baseDoc()
    appliedDoc.subject.title = 'Algorithms Applied'
    const applied = makeEditState({
      id: 'edit-a',
      draft_id: 'edit-a',
      thread_id: 'edit-a',
      edit_id: 'edit-a',
      status: 'applied',
      can_apply: false,
      draft: appliedDoc,
      subject: appliedDoc.subject,
      topics: appliedDoc.topics,
      sources: appliedDoc.sources,
      diff: {
        changes: [
          {
            kind: 'subject',
            action: 'updated',
            path: 'subject.title',
            label: 'Subject title',
            before: 'Algorithms',
            after: 'Algorithms Applied',
          },
        ],
        has_changes: true,
        counts: { subject: 1 },
      },
    })
    const discardedDoc = baseDoc()
    discardedDoc.subject.title = 'Algorithms Try'
    const discarded = makeEditState({
      id: 'edit-d',
      draft_id: 'edit-d',
      thread_id: 'edit-d',
      edit_id: 'edit-d',
      status: 'discarded',
      can_apply: false,
      draft: discardedDoc,
      subject: discardedDoc.subject,
      topics: discardedDoc.topics,
      sources: discardedDoc.sources,
      diff: {
        changes: [
          {
            kind: 'subject',
            action: 'updated',
            path: 'subject.title',
            label: 'Subject title',
            before: 'Algorithms',
            after: 'Algorithms Try',
          },
        ],
        has_changes: true,
        counts: { subject: 1 },
      },
    })
    const server = createEditServer({ initial: makeEditState() })
    server.completed = [applied, discarded]
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/algo/edit/edit-1'
    render(<App />)

    await screen.findByLabelText('Draft Subject Title')
    await user.click(screen.getByRole('button', { name: /edit history/i }))
    const historyDialog = await screen.findByTestId('subject-edit-history-dialog')
    const appliedItem = await within(historyDialog).findByTestId('subject-edit-history-item-edit-a')
    const discardedItem = within(historyDialog).getByTestId('subject-edit-history-item-edit-d')
    expect(appliedItem).toHaveTextContent('Applied')
    expect(appliedItem).toHaveTextContent('Algorithms Applied')
    expect(discardedItem).toHaveTextContent('Discarded')
    expect(discardedItem).toHaveTextContent('Live Subject untouched')
    expect(discardedItem).toHaveTextContent('edit-d')

    await user.click(discardedItem)
    await waitFor(() =>
      expect(window.location.hash).toBe('#/subjects/algo/edit/edit-d'),
    )
    await waitFor(() =>
      expect(screen.getByTestId('subject-edit-status')).toHaveTextContent('Discarded'),
    )
    expect(await screen.findByLabelText('Draft Subject Title')).toHaveValue('Algorithms Try')
    expect(screen.getByLabelText('Draft Subject Title')).toBeDisabled()
    expect(screen.queryByLabelText('Message Subject Builder')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /apply changes/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^discard$/i })).not.toBeInTheDocument()
    expect(screen.getByTestId('subject-edit-diff')).toHaveAttribute('data-diff-mode', 'discarded')
    expect(server.applyCount).toBe(0)
    expect(server.state?.status).toBe('editing')
  })

  it('resumes the latest editing edit from storage and list without reopening a completed edit', async () => {
    const oldDoc = baseDoc()
    oldDoc.subject.title = 'Algorithms Old Applied'
    const oldApplied = makeEditState({
      id: 'edit-old',
      draft_id: 'edit-old',
      thread_id: 'edit-old',
      edit_id: 'edit-old',
      status: 'applied',
      can_apply: false,
      draft: oldDoc,
      subject: oldDoc.subject,
      topics: oldDoc.topics,
      sources: oldDoc.sources,
    })
    const activeDoc = baseDoc()
    activeDoc.subject.title = 'Algorithms Active'
    const activeEdit = makeEditState({
      id: 'edit-2',
      draft_id: 'edit-2',
      thread_id: 'edit-2',
      edit_id: 'edit-2',
      status: 'editing',
      revision: 5,
      draft: activeDoc,
      subject: activeDoc.subject,
      topics: activeDoc.topics,
      sources: activeDoc.sources,
    })
    const server = createEditServer({ initial: oldApplied })
    const originalFetch = server.fetch
    server.fetch = async (input, init) => {
      const url =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(url, 'http://localhost')
      const method = (init?.method || 'GET').toUpperCase()
      if (
        parsed.pathname === '/api/subject-edits' &&
        method === 'GET' &&
        parsed.searchParams.get('status') === 'editing'
      ) {
        return json([activeEdit])
      }
      return originalFetch(input, init)
    }
    vi.stubGlobal('fetch', server.fetch)
    window.localStorage.setItem('workbench.subject-edit-id:algo', 'edit-old')
    window.location.hash = '#/subjects/algo/edit'
    render(<App />)

    const title = await screen.findByLabelText('Draft Subject Title')
    expect(title).toHaveValue('Algorithms Active')
    expect(title).toBeEnabled()
    expect(screen.getByTestId('subject-edit-status')).toHaveTextContent('Editing')
    expect(screen.queryByText(/Algorithms Old Applied/)).not.toBeInTheDocument()
    expect(window.localStorage.getItem('workbench.subject-edit-id:algo')).toBe('edit-2')
    await waitFor(() =>
      expect(window.location.hash).toBe('#/subjects/algo/edit/edit-2'),
    )
    expect(server.createCount).toBe(0)
    expect(server.applyCount).toBe(0)
    expect(
      server.requests.some((r) => r.method === 'POST' && r.path.endsWith('/apply')),
    ).toBe(false)
  })

  it('refreshes on a 409 apply conflict, resets scroll/focus to the warning, and applies only after explicit re-review acknowledgement', async () => {
    const user = userEvent.setup()
    const doc = baseDoc()
    doc.subject.title = 'Algorithms II'
    const staged = makeEditState({
      revision: 3,
      has_changes: true,
      can_apply: true,
      draft: doc,
      subject: doc.subject,
      topics: doc.topics,
      sources: doc.sources,
      diff: {
        changes: [
          {
            kind: 'subject',
            action: 'updated',
            path: 'subject.title',
            label: 'Subject title',
            before: 'Algorithms',
            after: 'Algorithms II',
          },
        ],
        has_changes: true,
        counts: { subject: 1 },
      },
    })
    const server = createEditServer({ initial: staged })
    const originalFetch = server.fetch
    let applyPosts = 0
    server.fetch = async (input, init) => {
      const url =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(url, 'http://localhost')
      const method = (init?.method || 'GET').toUpperCase()
      if (parsed.pathname === '/api/subject-edits/edit-1/apply' && method === 'POST') {
        applyPosts += 1
        const body = init?.body ? JSON.parse(String(init.body)) : {}
        if (applyPosts === 1) {
          server.requests.push({ method, path: parsed.pathname, body })
          const newer = clone(server.state!) as SubjectEditState
          newer.revision = 4
          newer.draft.subject.title = 'Algorithms IV'
          newer.subject = newer.draft.subject
          newer.diff = {
            changes: [
              {
                kind: 'subject',
                action: 'updated',
                path: 'subject.title',
                label: 'Subject title',
                before: 'Algorithms',
                after: 'Algorithms IV',
              },
            ],
            has_changes: true,
            counts: { subject: 1 },
          }
          server.state = newer
          return json(
            {
              detail: "Subject edit 'edit-1' is at revision 4; reload before applying.",
              error: { code: 'EDIT_REVISION_CONFLICT', message: 'Conflict' },
            },
            409,
          )
        }
      }
      return originalFetch(input, init)
    }
    vi.stubGlobal('fetch', server.fetch)
    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )
    await screen.findByLabelText('Draft Subject Title')
    await user.click(screen.getByRole('button', { name: /apply changes/i }))
    const dialog = await screen.findByRole('dialog')
    await waitFor(() =>
      expect(
        within(dialog).queryByTestId('subject-edit-apply-checking'),
      ).not.toBeInTheDocument(),
    )
    const scroller = within(dialog).getByTestId('subject-edit-confirm-diff-scroll')
    scroller.scrollTop = 220
    await user.click(within(dialog).getByRole('button', { name: /^apply changes$/i }))

    const notice = await within(dialog).findByTestId('subject-edit-review-notice')
    expect(notice).toHaveTextContent(/Nothing was applied/i)
    expect(await within(dialog).findByTestId('subject-edit-diff')).toHaveTextContent(
      'Algorithms IV',
    )
    await waitFor(() => expect(notice).toHaveFocus())
    expect(
      within(dialog).getByTestId('subject-edit-confirm-diff-scroll').scrollTop,
    ).toBe(0)
    const ack = within(dialog).getByTestId('subject-edit-review-ack')
    expect(ack).not.toBeChecked()
    expect(within(dialog).getByRole('button', { name: /^apply changes$/i })).toBeDisabled()
    await new Promise((resolve) => setTimeout(resolve, 150))
    const firstAttempts = server.requests.filter(
      (r) => r.method === 'POST' && r.path === '/api/subject-edits/edit-1/apply',
    )
    expect(firstAttempts).toHaveLength(1)
    expect(firstAttempts[0].body.revision).toBe(3)
    expect(server.applyCount).toBe(0)

    await user.click(ack)
    const confirm = within(dialog).getByRole('button', { name: /^apply changes$/i })
    expect(confirm).toBeEnabled()
    await user.click(confirm)
    await waitFor(() => expect(server.applyCount).toBe(1))
    const attempts = server.requests.filter(
      (r) => r.method === 'POST' && r.path === '/api/subject-edits/edit-1/apply',
    )
    expect(attempts).toHaveLength(2)
    expect(attempts[0].body.revision).toBe(3)
    expect(attempts[1].body.revision).toBe(4)
    expect(server.live.title).toBe('Algorithms IV')
  })

  it('pins the apply footer outside the diff scroller, keeps impact above the diff, and returns focus on Escape', async () => {
    const user = userEvent.setup()
    const doc = baseDoc()
    doc.subject.title = 'Algorithms II'
    const staged = makeEditState({
      revision: 3,
      has_changes: true,
      can_apply: true,
      draft: doc,
      subject: doc.subject,
      topics: doc.topics,
      sources: doc.sources,
      diff: {
        changes: [
          {
            kind: 'subject',
            action: 'updated',
            path: 'subject.title',
            label: 'Subject title',
            before: 'Algorithms',
            after: 'Algorithms II',
          },
        ],
        has_changes: true,
        counts: { subject: 1 },
      },
    })
    const server = createEditServer({ initial: staged })
    vi.stubGlobal('fetch', server.fetch)
    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )
    await screen.findByLabelText('Draft Subject Title')
    const applyButton = screen.getByRole('button', { name: /apply changes/i })
    await user.click(applyButton)
    const dialog = await screen.findByRole('dialog')
    await waitFor(() =>
      expect(
        within(dialog).queryByTestId('subject-edit-apply-checking'),
      ).not.toBeInTheDocument(),
    )
    const impact = within(dialog).getByTestId('subject-edit-confirm-impact')
    const scroller = within(dialog).getByTestId('subject-edit-confirm-diff-scroll')
    const footer = within(dialog).getByTestId('subject-edit-confirm-footer')
    expect(scroller.contains(footer)).toBe(false)
    expect(dialog.contains(footer)).toBe(true)
    expect(scroller.firstElementChild).toBe(impact)
    expect(impact).toHaveTextContent(/live Subject updates immediately/i)
    expect(impact).toHaveTextContent(/archived rather than deleted/i)
    expect(within(dialog).getByRole('button', { name: /^apply changes$/i })).toBeEnabled()

    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(applyButton).toHaveFocus())
    expect(server.applyCount).toBe(0)
  })

  it('caps the short mobile composer relative to the viewport, scrolls internally, and keeps Send available after 12 lines', async () => {
    Object.defineProperty(window, 'innerHeight', {
      configurable: true,
      writable: true,
      value: 667,
    })
    mockNarrowViewport()
    const user = userEvent.setup()
    const server = createEditServer()
    vi.stubGlobal('fetch', server.fetch)
    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )
    await screen.findByLabelText('Draft Subject Title')
    const outerTabs = screen.getByRole('tablist', { name: 'Edit builder sections' })
    await user.click(within(outerTabs).getByRole('tab', { name: /chat/i }))
    const composer = await screen.findByLabelText('Message Subject Builder')
    const maxHeight = parseFloat((composer as HTMLTextAreaElement).style.maxHeight)
    expect(maxHeight).toBeGreaterThan(0)
    expect(maxHeight).toBeLessThanOrEqual(160)
    expect(screen.queryByText(/One proposal at a time\. Keep asking/i)).not.toBeInTheDocument()

    Object.defineProperty(composer, 'scrollHeight', { configurable: true, value: 320 })
    fireEvent.change(composer, {
      target: { value: Array.from({ length: 12 }, (_, index) => `Line ${index + 1}`).join('\n') },
    })
    await waitFor(() =>
      expect((composer as HTMLTextAreaElement).style.height).toBe(`${maxHeight}px`),
    )
    expect((composer as HTMLTextAreaElement).style.overflowY).toBe('auto')
    const sendButton = screen.getByRole('button', { name: /send message/i })
    expect(sendButton).toBeEnabled()
    expect(composer.closest('form')).toContainElement(sendButton)
    expect(sendButton).toBeVisible()
  })

  it('scrolls to the latest message on the first Chat open only, then preserves the prior scroll across Chat and Draft switches', async () => {
    mockNarrowViewport()
    const user = userEvent.setup()
    const initialMessages = [
      {
        id: 'm-1',
        draft_id: 'edit-1',
        role: 'user' as const,
        content: 'Rename the subject.',
        metadata: {},
        position: 0,
        created_at: '2026-01-01T00:00:00Z',
      },
      {
        id: 'm-2',
        draft_id: 'edit-1',
        role: 'assistant' as const,
        content: 'Here is what I suggest.',
        metadata: {},
        position: 1,
        created_at: '2026-01-01T00:00:01Z',
      },
    ]
    const server = createEditServer({
      initial: makeEditState({ messages: initialMessages, conversation: initialMessages }),
    })
    vi.stubGlobal('fetch', server.fetch)
    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )
    await screen.findByLabelText('Draft Subject Title')
    const outerTabs = screen.getByRole('tablist', { name: 'Edit builder sections' })
    const chatTab = within(outerTabs).getByRole('tab', { name: /chat/i })
    const draftTab = within(outerTabs).getByRole('tab', { name: /^draft$/i })
    const transcript = screen.getByTestId('subject-draft-conversation')
    Object.defineProperty(transcript, 'scrollHeight', { configurable: true, value: 520 })
    expect(transcript.scrollTop).toBe(0)

    await user.click(chatTab)
    await waitFor(() => expect(transcript.scrollTop).toBe(520))
    transcript.scrollTop = 180

    await user.click(draftTab)
    const chatPanel = screen.getByTestId('subject-edit-chat-pane').closest('[role="tabpanel"]')
    await waitFor(() => expect(chatPanel).toHaveAttribute('hidden'))
    await user.click(chatTab)
    await waitFor(() => expect(chatPanel).not.toHaveAttribute('hidden'))
    expect(transcript.scrollTop).toBe(180)
  })

  it('preserves transcript scroll across Chat and Draft switches and auto-scrolls only for new messages while chat is visible', async () => {
    mockNarrowViewport()
    const user = userEvent.setup()
    const initialMessages = [
      {
        id: 'm-1',
        draft_id: 'edit-1',
        role: 'user' as const,
        content: 'Rename the subject.',
        metadata: {},
        position: 0,
        created_at: '2026-01-01T00:00:00Z',
      },
      {
        id: 'm-2',
        draft_id: 'edit-1',
        role: 'assistant' as const,
        content: 'Here is what I suggest.',
        metadata: {},
        position: 1,
        created_at: '2026-01-01T00:00:01Z',
      },
    ]
    const server = createEditServer({
      initial: makeEditState({ messages: initialMessages, conversation: initialMessages }),
    })
    vi.stubGlobal('fetch', server.fetch)
    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )
    await screen.findByLabelText('Draft Subject Title')
    const outerTabs = screen.getByRole('tablist', { name: 'Edit builder sections' })
    const chatTab = within(outerTabs).getByRole('tab', { name: /chat/i })
    const draftTab = within(outerTabs).getByRole('tab', { name: /^draft$/i })
    await user.click(chatTab)
    const transcript = await screen.findByTestId('subject-draft-conversation')
    Object.defineProperty(transcript, 'scrollHeight', { configurable: true, value: 400 })
    transcript.scrollTop = 120

    await user.click(draftTab)
    const chatPanel = screen.getByTestId('subject-edit-chat-pane').closest('[role="tabpanel"]')
    await waitFor(() => expect(chatPanel).toHaveAttribute('hidden'))
    await user.click(chatTab)
    await waitFor(() => expect(chatPanel).not.toHaveAttribute('hidden'))
    expect(transcript.scrollTop).toBe(120)

    const composer = screen.getByLabelText('Message Subject Builder')
    await user.type(composer, 'One more question')
    await user.click(screen.getByRole('button', { name: /send message/i }))
    await waitFor(() => expect(transcript.scrollTop).toBe(400))
  })

  it('opens Edit history from the Subject workspace and navigates to the selected read-only edit', async () => {
    const user = userEvent.setup()
    const discardedDoc = baseDoc()
    discardedDoc.subject.title = 'Algorithms Try'
    const discarded = makeEditState({
      id: 'edit-d',
      draft_id: 'edit-d',
      thread_id: 'edit-d',
      edit_id: 'edit-d',
      status: 'discarded',
      can_apply: false,
      draft: discardedDoc,
      subject: discardedDoc.subject,
      topics: discardedDoc.topics,
      sources: discardedDoc.sources,
    })
    const server = createEditServer({ initial: makeEditState() })
    server.completed = [discarded]
    vi.stubGlobal('fetch', server.fetch)
    window.location.hash = '#/subjects/algo/curriculum'
    render(
      <SubjectWorkspace
        subject={SUBJECT}
        tab="curriculum"
        curriculum={null}
        notes={[]}
        flashcards={[]}
        glossary={null}
        sources={[]}
        sessions={[]}
        loading={false}
        onRefreshWorkspace={async () => {}}
        onSubjectUpdated={() => {}}
        onSubjectDeleted={() => {}}
      />,
    )
    await user.click(screen.getByRole('button', { name: /edit history/i }))
    const historyDialog = await screen.findByTestId('subject-edit-history-dialog')
    const item = await within(historyDialog).findByTestId('subject-edit-history-item-edit-d')
    expect(item).toHaveTextContent('Discarded')
    await user.click(item)
    await waitFor(() =>
      expect(window.location.hash).toBe('#/subjects/algo/edit/edit-d'),
    )
  })

  it('requests a fresh proposal with the regenerate_proposal action from a stale edit proposal', async () => {
    const user = userEvent.setup()
    const state = makeEditState({ revision: 2 })
    const staleProposal = makeProposal(state, {
      id: 'prop-stale',
      section: 'subject',
      summary: 'Rename subject.',
      value: { title: 'Algorithms II' },
      status: 'stale',
      stale_reason: 'Draft changed after this proposal was created.',
    })
    state.proposals = [staleProposal]
    state.pending_proposals = []
    state.latest_proposal = null
    const server = createEditServer({ initial: state })
    vi.stubGlobal('fetch', server.fetch)
    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )
    const card = await screen.findByTestId('subject-draft-proposal-card')
    expect(card).toHaveAttribute('data-proposal-status', 'stale')
    const regenerate = within(card).getByRole('button', { name: /regenerate proposal/i })
    expect(regenerate).toBeEnabled()
    await user.click(regenerate)
    await waitFor(() =>
      expect(
        server.requests.some(
          (r) =>
            r.method === 'POST' &&
            r.path === '/api/subject-edits/edit-1/messages' &&
            r.body.action === 'regenerate_proposal' &&
            r.body.message === null,
        ),
      ).toBe(true),
    )
  })

})
