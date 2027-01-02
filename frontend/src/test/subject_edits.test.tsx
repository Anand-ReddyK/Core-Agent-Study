import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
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
import { mirrorSourcePatch, validateSourceDraft } from './sourcePatchMirror'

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
    topic_count: 1,
    subtopic_count: 2,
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
    if (parsed.pathname === '/api/subject-edits/edit-1/debug' && method === 'GET') {
      if (!server.state || server.state.draft_id !== 'edit-1') {
        return json({ detail: 'Not found' }, 404)
      }
      return json({ runs: [], latest_run_id: null })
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
      const invalidSources = validateSourceDraft(body?.draft ?? {})
      if (invalidSources) return json(invalidSources, 400)
      const nextDraft = JSON.parse(JSON.stringify(body.draft))
      mirrorSourcePatch(server.state.draft, nextDraft, next, next.proposals)
      next.draft = nextDraft
      next.subject = nextDraft.subject
      next.topics = nextDraft.topics
      next.sources = nextDraft.sources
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

function mockWideViewport() {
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
}

function ensureDraftTab() {
  const tabs = screen.queryByRole('tablist', { name: 'Draft and changes view' })
  if (!tabs) return
  const draftTab = within(tabs).getByRole('tab', { name: /^draft/i })
  if (draftTab.getAttribute('aria-selected') !== 'true') fireEvent.click(draftTab)
}

async function waitForDraftSidebar(): Promise<HTMLElement> {
  const sidebar = await screen.findByTestId('subject-draft-sidebar')
  await waitFor(() => ensureDraftTab())
  await waitFor(() =>
    expect(within(sidebar).getByRole('button', { name: 'Edit Subject' })).toBeInTheDocument(),
  )
  return sidebar
}

function draftSidebar(): HTMLElement {
  ensureDraftTab()
  return screen.getByTestId('subject-draft-sidebar')
}

async function openD1Editor(user: ReturnType<typeof userEvent.setup>, label: string) {
  await user.click(within(draftSidebar()).getByRole('button', { name: label }))
}

async function saveD1Editor(user: ReturnType<typeof userEvent.setup>) {
  await user.click(within(draftSidebar()).getByRole('button', { name: /✓ Save/i }))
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
    Object.defineProperty(window, 'innerWidth', {
      configurable: true,
      writable: true,
      value: 1024,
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
    const sidebar = await waitForDraftSidebar()
    expect(within(sidebar).getByRole('button', { name: 'Edit Subject' })).toBeDisabled()
    expect(within(sidebar).getByRole('heading', { name: 'Algorithms II' })).toBeInTheDocument()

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
    await waitForDraftSidebar()
    expect(within(draftSidebar()).getByRole('heading', { name: 'Algorithms' })).toBeInTheDocument()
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
    const details = within(draftSidebar()).getByTestId('d1-technical-details')
    expect(details).toHaveTextContent('algo')
    expect(within(draftSidebar()).queryByLabelText('Subject ID')).not.toBeInTheDocument()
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
    expect(within(draftSidebar()).getByRole('heading', { name: 'Algorithms II' })).toBeInTheDocument()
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
    expect(within(draftSidebar()).getByRole('button', { name: 'Edit Subject' })).toBeDisabled()
    expect(within(draftSidebar()).getByRole('heading', { name: 'Algorithms II' })).toBeInTheDocument()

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

    await waitForDraftSidebar()
    expect(within(draftSidebar()).getByRole('heading', { name: 'Algorithms II' })).toBeInTheDocument()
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
    await waitFor(() =>
      expect(screen.getByTestId('subject-draft-sidebar')).toHaveTextContent('Algorithms III'),
    )

    await within(dialog).findByText(/review them and confirm again/i)
    const applyButton = within(dialog).getByRole('button', { name: /^apply changes$/i })
    const ack = within(dialog).getByTestId('subject-edit-review-ack')
    expect(applyButton).toBeDisabled()
    expect(ack).not.toBeChecked()
    await waitFor(() =>
      expect(within(dialog).getByTestId('subject-edit-review-notice')).toHaveFocus(),
    )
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

    await waitForDraftSidebar()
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

  it('edits Intended Outcomes in the D1 subtopic card while preserving outcome IDs', async () => {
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

    await waitForDraftSidebar()
    await openD1Editor(user, 'Edit BFS')
    const firstOutcome = within(draftSidebar()).getByLabelText('Intended outcome 1')
    expect(firstOutcome).toHaveValue('Traverse level by level')
    await user.clear(firstOutcome)
    await user.type(firstOutcome, 'Trace BFS layers and queue order')
    await saveD1Editor(user)

    await waitFor(() => {
      const patches = server.requests.filter((r) => r.method === 'PATCH')
      expect(patches.length).toBeGreaterThan(0)
      const outcomes = patches.at(-1)?.body.draft.topics[0].subtopics[0].outcomes
      expect(outcomes).toEqual({ o1: 'Trace BFS layers and queue order' })
    })
    expect(server.state?.draft.topics[0].subtopics[0].outcomes).toEqual({
      o1: 'Trace BFS layers and queue order',
    })
    const group = within(draftSidebar())
      .getAllByTestId('d1-subtopic-group')
      .find((item) => item.getAttribute('data-subtopic-id') === 'algo.graphs.bfs')
    expect(group).toBeDefined()
    expect(group).toHaveTextContent('What you will learn')
    expect(group).toHaveTextContent('Trace BFS layers and queue order')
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

  it('saves draft edits immediately before Leave and resumes the same persisted edit after reload', async () => {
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
    await waitForDraftSidebar()
    await openD1Editor(user, 'Edit Subject')
    const titleInput = within(draftSidebar()).getByLabelText('Subject title')
    await user.clear(titleInput)
    await user.type(titleInput, 'Algorithms Updated')
    await saveD1Editor(user)
    await waitFor(() => {
      const patch = server.requests.find((r) => r.method === 'PATCH')
      expect(patch?.body.draft.subject.title).toBe('Algorithms Updated')
    })
    await user.click(screen.getByRole('button', { name: /^leave$/i }))

    await waitFor(() => expect(onLeave).toHaveBeenCalled())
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
    expect(
      await within(await waitForDraftSidebar()).findByRole('heading', {
        name: 'Algorithms Updated',
      }),
    ).toBeInTheDocument()
    expect(server.createCount).toBe(1)
  })

  it('uses a Draft overlay with header toggle on narrow screens, preserves state across switches, and badges pending changes', async () => {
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

    const sidebar = await waitForDraftSidebar()
    const workspace = screen.getByTestId('subject-edit-workspace')
    expect(workspace).toHaveClass('draft-open')
    expect(screen.queryByRole('separator')).not.toBeInTheDocument()
    const draftPane = screen.getByTestId('subject-edit-draft-pane')
    expect(draftPane).not.toHaveAttribute('hidden')
    const headerDraft = screen.getByRole('button', { name: 'Draft' })
    expect(headerDraft).toHaveAttribute('aria-pressed', 'true')

    await user.click(screen.getByRole('button', { name: 'Close draft panel' }))
    expect(draftPane).toHaveAttribute('hidden')
    expect(workspace).not.toHaveClass('draft-open')
    expect(headerDraft).toHaveAttribute('aria-pressed', 'false')

    const composer = await screen.findByLabelText('Message Subject Builder')
    expect(composer).toHaveAttribute('style', expect.stringContaining('max-height'))
    await user.type(composer, 'Rename this subject.')
    await user.click(screen.getByRole('button', { name: /send message/i }))
    const card = await screen.findByTestId('subject-draft-proposal-card')
    expect(card).toHaveAttribute('data-proposal-status', 'pending')
    await waitFor(() => expect(headerDraft).toHaveTextContent('pending'.length ? '1' : ''))

    await user.type(screen.getByLabelText('Message Subject Builder'), 'Follow-up question')
    await user.click(headerDraft)
    await waitFor(() => expect(draftPane).not.toHaveAttribute('hidden'))
    expect(await screen.findByTestId('subject-edit-pending-lock')).toBeInTheDocument()
    expect(within(sidebar).getByRole('button', { name: 'Edit Subject' })).toBeDisabled()
    const innerTabs = screen.getByRole('tablist', { name: 'Draft and changes view' })
    expect(within(innerTabs).getByRole('tab', { name: /draft/i })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    expect(within(innerTabs).getByRole('tab', { name: /changes/i })).toHaveTextContent(/pending/i)

    await user.click(within(innerTabs).getByRole('tab', { name: /changes/i }))
    await waitFor(() =>
      expect(within(innerTabs).getByRole('tab', { name: /changes/i })).toHaveAttribute(
        'aria-selected',
        'true',
      ),
    )
    await user.click(screen.getByRole('button', { name: 'Close draft panel' }))
    expect(await screen.findByLabelText('Message Subject Builder')).toHaveValue('Follow-up question')

    const pendingCard = screen.getByTestId('subject-draft-proposal-card')
    expect(pendingCard).toHaveAttribute('data-proposal-status', 'pending')
    expect(within(pendingCard).getByRole('button', { name: /regenerate proposal/i })).toBeDisabled()
    expect(within(pendingCard).getByRole('button', { name: /accept proposal/i })).toBeEnabled()
    expect(within(pendingCard).getByRole('button', { name: /decline proposal/i })).toBeEnabled()
    await user.click(within(pendingCard).getByRole('button', { name: /decline proposal/i }))
    await waitFor(() =>
      expect(screen.getByTestId('subject-draft-proposal-card')).toHaveAttribute(
        'data-proposal-status',
        'declined',
      ),
    )

    await user.click(headerDraft)
    await waitFor(() => expect(draftPane).not.toHaveAttribute('hidden'))
    await waitFor(() =>
      expect(screen.queryByTestId('subject-edit-pending-lock')).not.toBeInTheDocument(),
    )
    await openD1Editor(user, 'Edit Subject')
    const unlockedTitle = within(sidebar).getByLabelText('Subject title')
    expect(unlockedTitle).toBeEnabled()
    await user.clear(unlockedTitle)
    await user.type(unlockedTitle, 'Draft while switching')
    await saveD1Editor(user)
    await waitFor(() => expect(server.state?.draft.subject.title).toBe('Draft while switching'))

    await user.click(within(innerTabs).getByRole('tab', { name: /changes/i }))
    await waitFor(() =>
      expect(within(innerTabs).getByRole('tab', { name: /changes/i })).toHaveAttribute(
        'aria-selected',
        'true',
      ),
    )
    await user.click(within(innerTabs).getByRole('tab', { name: /^draft$/i }))
    await waitFor(() =>
      expect(within(innerTabs).getByRole('tab', { name: /^draft$/i })).toHaveAttribute(
        'aria-selected',
        'true',
      ),
    )
    expect(
      within(sidebar).getByRole('heading', { name: 'Draft while switching' }),
    ).toBeInTheDocument()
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
  it('shows structured validation errors inline and exposes detailed repair diagnostics only in the shared Debug inspector', async () => {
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
    await waitForDraftSidebar()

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
    expect(screen.queryByTestId('subject-edit-debug-log')).not.toBeInTheDocument()
    expect(screen.queryByTestId('validation-log-severity-filter')).not.toBeInTheDocument()
    await user.click(
      await screen.findByRole('button', { name: 'Open builder debug inspector' }),
    )
    const inspector = await screen.findByTestId('builder-debug-inspector')
    await user.click(within(inspector).getByRole('tab', { name: 'Validation' }))
    const localText = await waitFor(() => {
      const entries = within(inspector).getAllByTestId('builder-validation-local-entry')
      expect(entries.length).toBeGreaterThan(0)
      return entries.map((entry) => entry.textContent).join('\n')
    })
    expect(localText).toContain('Detailed trace-only marker from repair attempt')
    expect(localText).toContain('Research repair history marker')
    expect(localText).toContain('client-apply-gate')
    expect(localText).toContain('REPAIR_ATTEMPT')
    expect(localText).toContain('Attempt 2 completed without validation errors')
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

  it('keeps the D1 edit form open with entered values on a 409 pending-proposal conflict and resumes after decline', async () => {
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
    await waitForDraftSidebar()
    await waitFor(() => expect(server.state?.status).toBe('editing'))
    server.state = withPendingProposal(clone(server.state!))
    await openD1Editor(user, 'Edit Subject')
    const titleInput = within(draftSidebar()).getByLabelText('Subject title')
    await user.clear(titleInput)
    await user.type(titleInput, 'Algorithms Local')
    await saveD1Editor(user)

    await waitFor(() => {
      expect(server.requests.filter((r) => r.method === 'PATCH')).toHaveLength(1)
    })
    await waitFor(() =>
      expect(within(draftSidebar()).getByText(/resolve the pending proposal before changing the draft/i)).toBeInTheDocument(),
    )
    expect(screen.getByTestId('subject-edit-pending-lock')).toBeInTheDocument()
    expect(within(draftSidebar()).getByLabelText('Subject title')).toBeDisabled()
    expect(within(draftSidebar()).getByLabelText('Subject title')).toHaveValue('Algorithms Local')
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
    await waitFor(() =>
      expect(screen.queryByTestId('subject-edit-pending-lock')).not.toBeInTheDocument(),
    )
    expect(within(draftSidebar()).getByLabelText('Subject title')).toBeEnabled()
    await saveD1Editor(user)
    await waitFor(() => {
      expect(server.requests.filter((r) => r.method === 'PATCH')).toHaveLength(2)
      expect(server.state?.draft.subject.title).toBe('Algorithms Local')
    })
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
    await waitForDraftSidebar()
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
    const discardedSidebar = draftSidebar()
    expect(within(discardedSidebar).getByRole('button', { name: 'Edit Subject' })).toBeDisabled()
    expect(within(discardedSidebar).getByRole('heading', { name: 'Algorithms' })).toBeInTheDocument()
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

    await waitForDraftSidebar()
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
    const historySidebar = await waitForDraftSidebar()
    expect(within(historySidebar).getByRole('heading', { name: 'Algorithms Try' })).toBeInTheDocument()
    expect(within(historySidebar).getByRole('button', { name: 'Edit Subject' })).toBeDisabled()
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
      if (parsed.pathname === '/api/subject-edits/edit-2' && method === 'GET') {
        return json(activeEdit)
      }
      return originalFetch(input, init)
    }
    vi.stubGlobal('fetch', server.fetch)
    window.localStorage.setItem('workbench.subject-edit-id:algo', 'edit-old')
    window.location.hash = '#/subjects/algo/edit'
    render(<App />)

    const sidebar = await waitForDraftSidebar()
    expect(within(sidebar).getByRole('heading', { name: 'Algorithms Active' })).toBeInTheDocument()
    expect(within(sidebar).getByRole('button', { name: 'Edit Subject' })).toBeEnabled()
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
          newer.review_fingerprint = 'updated-review'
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
      const response = await originalFetch(input, init)
      if (parsed.pathname === '/api/subject-edits/edit-1/apply' && response.ok && server.state?.status === 'applied') {
        const applied = await response.json()
        server.state.conclusion = 'Applied 1 reviewed change to Algorithms IV.'
        return json({ ...applied, edit: server.state, draft: server.state })
      }
      return response
    }
    vi.stubGlobal('fetch', server.fetch)
    const page = () => (
      <SubjectEditPage
        subject={SUBJECT}
        editId="edit-1"
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />
    )
    const view = render(page())
    await waitForDraftSidebar()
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
    expect(attempts[1].body.review_fingerprint).toBe('updated-review')
    expect(server.live.title).toBe('Algorithms IV')
    expect(await screen.findByText('Applied 1 reviewed change to Algorithms IV.')).toBeVisible()
    view.unmount()
    render(page())
    expect(await screen.findByText('Applied 1 reviewed change to Algorithms IV.')).toBeVisible()
    expect(server.applyCount).toBe(1)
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
    await waitForDraftSidebar()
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
    await waitForDraftSidebar()
    await user.click(screen.getByRole('button', { name: 'Draft' }))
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
    await waitForDraftSidebar()
    const draftToggle = screen.getByRole('button', { name: 'Draft' })
    const draftPane = screen.getByTestId('subject-edit-draft-pane')
    const transcript = screen.getByTestId('subject-draft-conversation')
    Object.defineProperty(transcript, 'scrollHeight', { configurable: true, value: 520 })
    expect(transcript.scrollTop).toBe(0)

    await user.click(draftToggle)
    await waitFor(() => expect(draftPane).toHaveAttribute('hidden'))
    await waitFor(() => expect(transcript.scrollTop).toBe(520))
    transcript.scrollTop = 180

    await user.click(draftToggle)
    await waitFor(() => expect(draftPane).not.toHaveAttribute('hidden'))
    await user.click(draftToggle)
    await waitFor(() => expect(draftPane).toHaveAttribute('hidden'))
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
    await waitForDraftSidebar()
    const draftToggle = screen.getByRole('button', { name: 'Draft' })
    const draftPane = screen.getByTestId('subject-edit-draft-pane')
    await user.click(draftToggle)
    await waitFor(() => expect(draftPane).toHaveAttribute('hidden'))
    const transcript = await screen.findByTestId('subject-draft-conversation')
    Object.defineProperty(transcript, 'scrollHeight', { configurable: true, value: 400 })
    transcript.scrollTop = 120

    await user.click(draftToggle)
    await waitFor(() => expect(draftPane).not.toHaveAttribute('hidden'))
    await user.click(draftToggle)
    await waitFor(() => expect(draftPane).toHaveAttribute('hidden'))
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

  it('renders D1 overview cards in order, collapses/expands topics and sources, and cancels in-place edits without saving', async () => {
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

    const sidebar = await waitForDraftSidebar()
    const draftPane = screen.getByTestId('subject-edit-draft-pane')
    expect(within(draftPane).getByRole('heading', { name: 'Subject Draft' })).toBeInTheDocument()
    expect(draftPane).toHaveTextContent(/edit-1.*rev 1.*staged only/)
    expect(within(draftPane).getByText('Grounded')).toBeInTheDocument()
    expect(within(draftPane).getByRole('button', { name: 'Close draft panel' })).toBeInTheDocument()
    expect(draftPane.querySelector('.draft-foot')).toHaveTextContent(/Editing staged draft ·/)
    const tabs = screen.getByRole('tablist', { name: 'Draft and changes view' })
    expect(within(tabs).getByRole('tab', { name: 'Draft' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    expect(within(tabs).getByRole('tab', { name: /Changes/ })).toBeInTheDocument()

    const cardOrder = Array.from(sidebar.querySelectorAll('[data-dcard]')).map((el) =>
      el.getAttribute('data-dcard'),
    )
    expect(cardOrder).toEqual(['subject', 'goal', 'cadence', 'milestones', 'topics', 'sources'])

    const subjectCard = within(sidebar).getByTestId('d1-subject-card')
    expect(within(subjectCard).getByRole('heading', { name: 'Algorithms' })).toBeInTheDocument()
    expect(subjectCard).toHaveTextContent('Graph algorithms')
    expect(subjectCard).toHaveTextContent(/Grounded · 1 source read/)
    expect(subjectCard).toHaveTextContent(/\/week · 30 min/)
    expect(within(sidebar).getByTestId('d1-goal-card')).toHaveTextContent('Pass interviews')
    expect(within(sidebar).getByTestId('d1-goal-card')).toHaveTextContent('High urgency')
    expect(within(sidebar).getByTestId('d1-goal-card')).toHaveTextContent('Deep depth')
    expect(within(sidebar).getByTestId('d1-cadence-card')).toHaveTextContent('per week')
    expect(within(sidebar).getByTestId('d1-cadence-card')).toHaveTextContent('30')
    expect(within(sidebar).getByTestId('d1-milestones-card')).toHaveTextContent('Base')
    const topicsCard = within(sidebar).getByTestId('d1-topics-card')
    expect(topicsCard).toHaveTextContent('Topics · 1')
    expect(topicsCard).toHaveTextContent('2 subtopics')
    expect(within(topicsCard).getByRole('button', { name: 'Toggle topic Graphs' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )

    const subtopicGroup = (id: string) =>
      within(topicsCard)
        .getAllByTestId('d1-subtopic-group')
        .find((item) => item.getAttribute('data-subtopic-id') === id)!
    const bfs = subtopicGroup('algo.graphs.bfs')
    expect(within(topicsCard).getAllByTestId('d1-subtopic-group')).toHaveLength(2)
    const bfsToggle = within(bfs).getByRole('button', { name: 'Toggle subtopic BFS' })
    expect(bfsToggle).toHaveAttribute('aria-expanded', 'false')
    expect(bfs).not.toHaveTextContent('Breadth-first search')
    await user.click(bfsToggle)
    expect(bfsToggle).toHaveAttribute('aria-expanded', 'true')
    expect(bfs).toHaveTextContent('Breadth-first search')
    expect(bfs).toHaveTextContent('What you will learn')
    expect(bfs).toHaveTextContent('Traverse level by level')
    expect(within(bfs).getByText('Traverse level by level')).toBeInTheDocument()

    const sourcesCard = within(sidebar).getByTestId('subject-edit-read-sources')
    const sourcesToggle = within(sourcesCard).getByRole('button', { name: 'Toggle grounded sources' })
    expect(sourcesToggle).toHaveAttribute('aria-expanded', 'false')
    expect(sourcesCard).toHaveTextContent('Grounded in 1 read source')
    expect(sourcesCard).toHaveTextContent('Graph Notes')
    expect(sourcesCard).not.toHaveTextContent('SRC-GRAPHS')
    await user.click(sourcesToggle)
    expect(sourcesToggle).toHaveAttribute('aria-expanded', 'true')
    expect(sourcesCard).toHaveTextContent('SRC-GRAPHS')
    expect(sourcesCard).toHaveTextContent('https://example.com/graphs')
    expect(sourcesCard).toHaveTextContent(LONG_SOURCE_EXCERPT)
    expect(within(sourcesCard).getByText('Read')).toBeInTheDocument()
    await user.click(sourcesToggle)
    expect(sourcesToggle).toHaveAttribute('aria-expanded', 'false')
    expect(sourcesCard).not.toHaveTextContent('SRC-GRAPHS')

    const technical = within(sidebar).getByTestId('d1-technical-details')
    expect(technical).toHaveTextContent('Technical details — Subject ID, source IDs')
    expect(within(technical).getByText('Subject ID')).toBeInTheDocument()
    expect(technical).toHaveTextContent('algo')
    expect(technical).toHaveTextContent('Read source IDs')
    expect(technical).toHaveTextContent('SRC-GRAPHS')

    // Single active editor: opening another card closes the unsaved previous edit.
    await openD1Editor(user, 'Edit Subject')
    expect(subjectCard).toHaveClass('is-editing')
    const titleInput = within(subjectCard).getByLabelText('Subject title')
    await waitFor(() => expect(titleInput).toHaveFocus())
    await user.clear(titleInput)
    await user.type(titleInput, 'Unsaved rename')
    await openD1Editor(user, 'Edit Goal')
    expect(subjectCard).not.toHaveClass('is-editing')
    expect(within(subjectCard).getByRole('heading', { name: 'Algorithms' })).toBeInTheDocument()
    const goalCard = within(sidebar).getByTestId('d1-goal-card')
    expect(goalCard).toHaveClass('is-editing')
    const goalPurpose = within(goalCard).getByLabelText('Goal purpose')
    await waitFor(() => expect(goalPurpose).toHaveFocus())
    await user.clear(goalPurpose)
    await user.type(goalPurpose, 'Unsaved goal')
    await user.click(within(goalCard).getByRole('button', { name: 'Cancel' }))
    expect(goalCard).not.toHaveClass('is-editing')
    expect(goalCard).toHaveTextContent('Pass interviews')
    expect(server.requests.filter((r) => r.method === 'PATCH')).toHaveLength(0)

    // Subtopic editing auto-expands and focuses; toggling while editing closes it and collapses.
    await user.click(within(bfs).getByRole('button', { name: 'Toggle subtopic BFS' }))
    expect(within(bfs).queryByLabelText('Subtopic title')).not.toBeInTheDocument()
    await openD1Editor(user, 'Edit BFS')
    expect(bfs).toHaveClass('is-editing')
    expect(bfsToggle).toHaveAttribute('aria-expanded', 'true')
    const subtopicTitle = within(bfs).getByLabelText('Subtopic title')
    await waitFor(() => expect(subtopicTitle).toHaveFocus())
    await user.clear(subtopicTitle)
    await user.type(subtopicTitle, 'Unsaved BFS')
    await user.click(within(bfs).getByRole('button', { name: 'Toggle subtopic BFS' }))
    expect(bfs).not.toHaveClass('is-editing')
    expect(bfsToggle).toHaveAttribute('aria-expanded', 'false')
    expect(within(bfs).queryByLabelText('Subtopic title')).not.toBeInTheDocument()
    expect(server.requests.filter((r) => r.method === 'PATCH')).toHaveLength(0)
  })

  it('saves D1 draft cards through the draft revision PATCH, keeps failed edits open with entered values, and restores on cancel', async () => {
    const user = userEvent.setup()
    const server = createEditServer()
    const originalFetch = server.fetch
    let failNextPatch = false
    server.fetch = async (input, init) => {
      const rawUrl =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method || 'GET').toUpperCase()
      if (failNextPatch && method === 'PATCH' && parsed.pathname === '/api/subject-edits/edit-1') {
        failNextPatch = false
        server.requests.push({ method, path: parsed.pathname, body: init?.body })
        return json(
          {
            detail: 'Subject title cannot be empty.',
            error: { code: 'SUBJECT_TITLE_REQUIRED', field: 'draft.subject.title' },
          },
          400,
        )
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
    const sidebar = await waitForDraftSidebar()

    await openD1Editor(user, 'Edit Subject')
    const subjectCard = within(sidebar).getByTestId('d1-subject-card')
    const titleInput = within(subjectCard).getByLabelText('Subject title')
    const descriptionInput = within(subjectCard).getByLabelText('Description')
    await user.clear(titleInput)
    await user.type(titleInput, 'Algorithms Updated')
    await user.clear(descriptionInput)
    await user.type(descriptionInput, 'Updated description')
    await user.click(within(subjectCard).getByRole('button', { name: '✓ Save' }))
    await waitFor(() => {
      const patch = server.requests.filter((r) => r.method === 'PATCH').at(-1)
      expect(patch?.body.revision).toBe(1)
      expect(patch?.body.draft.subject.title).toBe('Algorithms Updated')
      expect(patch?.body.draft.subject.description).toBe('Updated description')
    })
    await waitFor(() =>
      expect(within(subjectCard).getByRole('heading', { name: 'Algorithms Updated' })).toBeInTheDocument(),
    )
    expect(subjectCard).not.toHaveClass('is-editing')
    expect(server.state?.draft.subject.title).toBe('Algorithms Updated')

    // A failed PATCH keeps the editor open with entered values and an inline error.
    failNextPatch = true
    await openD1Editor(user, 'Edit Goal')
    const goalCard = within(sidebar).getByTestId('d1-goal-card')
    const purpose = within(goalCard).getByLabelText('Goal purpose')
    await user.clear(purpose)
    await user.type(purpose, 'Updated goal purpose')
    const patchesBefore = server.requests.filter((r) => r.method === 'PATCH').length
    await user.click(within(goalCard).getByRole('button', { name: '✓ Save' }))
    const alert = await within(goalCard).findByRole('alert')
    expect(alert).toHaveTextContent('Subject title cannot be empty.')
    expect(goalCard).toHaveClass('is-editing')
    expect(within(goalCard).getByLabelText('Goal purpose')).toHaveValue('Updated goal purpose')
    expect(server.requests.filter((r) => r.method === 'PATCH')).toHaveLength(patchesBefore + 1)
    expect(server.state?.draft.subject.goal?.purpose).toBe('Pass interviews')
    await user.click(within(goalCard).getByRole('button', { name: 'Cancel' }))
    expect(goalCard).not.toHaveClass('is-editing')
    expect(goalCard).toHaveTextContent('Pass interviews')

    // Grounded sources edit auto-expands, routes through PATCH, and toggling closes without saving.
    const sourcesCard = within(sidebar).getByTestId('subject-edit-read-sources')
    await user.click(within(sourcesCard).getByRole('button', { name: 'Edit grounded sources' }))
    expect(sourcesCard).toHaveClass('is-editing')
    expect(within(sourcesCard).getByRole('button', { name: 'Toggle grounded sources' })).toHaveAttribute('aria-expanded', 'true')
    const sourceTitle = within(sourcesCard).getByLabelText('Source 1 title')
    await waitFor(() => expect(sourceTitle).toHaveFocus())
    expect(within(sourcesCard).getByLabelText('Source 1 ID')).toHaveValue('SRC-GRAPHS')
    expect(within(sourcesCard).getByLabelText('Source 1 URL')).toHaveValue('https://example.com/graphs')
    await user.clear(sourceTitle)
    await user.type(sourceTitle, 'Graph Notes Renamed')
    await user.click(within(sourcesCard).getByRole('button', { name: '✓ Save' }))
    await waitFor(() => {
      const patch = server.requests.filter((r) => r.method === 'PATCH').at(-1)
      expect(patch?.body.draft.sources[0].title).toBe('Graph Notes Renamed')
    })
    await waitFor(() => expect(sourcesCard).not.toHaveClass('is-editing'))
    expect(sourcesCard).toHaveTextContent('Graph Notes Renamed')

    await user.click(within(sourcesCard).getByRole('button', { name: 'Edit grounded sources' }))
    const sourceTitleAgain = within(sourcesCard).getByLabelText('Source 1 title')
    await user.clear(sourceTitleAgain)
    await user.type(sourceTitleAgain, 'Unsaved Source Title')
    const patchesBeforeToggle = server.requests.filter((r) => r.method === 'PATCH').length
    await user.click(within(sourcesCard).getByRole('button', { name: 'Toggle grounded sources' }))
    expect(sourcesCard).not.toHaveClass('is-editing')
    expect(server.requests.filter((r) => r.method === 'PATCH')).toHaveLength(patchesBeforeToggle)
    expect(sourcesCard).toHaveTextContent('Graph Notes Renamed')
  })

  it('renames grounded source IDs through PATCH, remaps curriculum and proposal references, and reloads read provenance', async () => {
    const user = userEvent.setup()
    const initial = makeEditState()
    initial.search_sources = [
      {
        id: 'SRC-GRAPHS',
        title: 'Graph Notes',
        url: 'https://example.com/graphs',
      },
    ]
    const proposal = makeProposal(
      initial,
      {
        id: 'prop-source-ref',
        section: 'topic',
        value: {
          id: 'algo.graphs',
          title: 'Graphs',
          description: 'Traversal and connectivity',
          order_index: 0,
          subtopics: [
            {
              id: 'algo.graphs.bfs',
              title: 'BFS',
              description: 'Breadth-first search',
              outcomes: { o1: 'Traverse level by level' },
              prerequisites: [],
              source_ids: ['SRC-GRAPHS'],
            },
          ],
        },
        source_ids: ['SRC-GRAPHS'],
        status: 'accepted',
      },
      1,
    )
    proposal.accepted_value = clone(proposal.value)
    proposal.resolved_at = '2026-01-01T00:00:00Z'
    initial.proposals = [proposal]
    const server = createEditServer({ initial })
    vi.stubGlobal('fetch', server.fetch)

    const firstRender = render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )
    const sidebar = await waitForDraftSidebar()
    const sourcesCard = within(sidebar).getByTestId('subject-edit-read-sources')
    await user.click(
      within(sourcesCard).getByRole('button', { name: 'Edit grounded sources' }),
    )
    const idInput = within(sourcesCard).getByLabelText('Source 1 ID')
    await user.clear(idInput)
    await user.type(idInput, 'SRC-GRAPHS-RENAMED')
    await user.click(within(sourcesCard).getByRole('button', { name: '✓ Save' }))

    await waitFor(() => {
      const patch = server.requests.filter((r) => r.method === 'PATCH').at(-1)
      expect(patch?.body.draft.sources[0].id).toBe('SRC-GRAPHS-RENAMED')
      expect(patch?.body.draft.sources[0]).not.toHaveProperty('read')
    })
    await waitFor(() => expect(sourcesCard).not.toHaveClass('is-editing'))
    expect(sourcesCard).toHaveTextContent('Grounded in 1 read source')
    expect(sourcesCard).toHaveTextContent('SRC-GRAPHS-RENAMED')
    expect(sourcesCard).toHaveTextContent('Read')
    expect(server.state?.draft.sources[0].read).toBe(true)
    expect(server.state?.draft.sources[0].id).toBe('SRC-GRAPHS-RENAMED')
    for (const topic of server.state?.draft.topics ?? []) {
      for (const subtopic of topic.subtopics ?? []) {
        expect(subtopic.source_ids).toEqual(['SRC-GRAPHS-RENAMED'])
      }
    }
    expect(server.state?.read_sources[0].source_id).toBe('SRC-GRAPHS-RENAMED')
    expect(server.state?.search_sources?.[0]?.id).toBe('SRC-GRAPHS-RENAMED')
    expect(server.state?.proposals[0].source_ids).toEqual(['SRC-GRAPHS-RENAMED'])
    expect(
      (server.state?.proposals[0].value as any).subtopics[0].source_ids,
    ).toEqual(['SRC-GRAPHS-RENAMED'])
    expect(await screen.findByTestId('subject-draft-proposal-card')).toHaveTextContent(
      'SRC-GRAPHS-RENAMED',
    )
    expect(
      (server.state?.proposals[0].accepted_value as any).subtopics[0].source_ids,
    ).toEqual(['SRC-GRAPHS-RENAMED'])

    firstRender.unmount()
    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )
    const reloadedSidebar = await waitForDraftSidebar()
    const reloadedCard = within(reloadedSidebar).getByTestId('subject-edit-read-sources')
    await user.click(
      within(reloadedCard).getByRole('button', { name: 'Toggle grounded sources' }),
    )
    expect(reloadedCard).toHaveTextContent('Grounded in 1 read source')
    expect(reloadedCard).toHaveTextContent('SRC-GRAPHS-RENAMED')
    expect(reloadedCard).toHaveTextContent('Read')
    expect(
      server.requests.some(
        (r) => r.method === 'GET' && r.path === '/api/subject-edits/edit-1',
      ),
    ).toBe(true)
  })

  it('keeps failed source ID edits open with entered values and leaves server state unchanged', async () => {
    const user = userEvent.setup()
    const state = makeEditState()
    state.draft.sources.push({
      id: 'SRC-EXTRA',
      title: 'Extra Notes',
      url: 'https://example.com/extra',
    })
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
    const sidebar = await waitForDraftSidebar()
    const sourcesCard = within(sidebar).getByTestId('subject-edit-read-sources')
    await user.click(
      within(sourcesCard).getByRole('button', { name: 'Edit grounded sources' }),
    )
    const idInput = within(sourcesCard).getByLabelText('Source 1 ID')
    const before = clone(server.state)
    const patchesBefore = server.requests.filter((r) => r.method === 'PATCH').length

    await user.clear(idInput)
    await user.type(idInput, 'SRC-EXTRA')
    await user.click(within(sourcesCard).getByRole('button', { name: '✓ Save' }))
    await waitFor(() => {
      expect(within(sourcesCard).getByTestId('draft-edit-error')).toHaveTextContent(
        /Duplicate source ID 'SRC-EXTRA'/,
      )
    })
    expect(sourcesCard).toHaveClass('is-editing')
    expect(within(sourcesCard).getByLabelText('Source 1 ID')).toHaveValue('SRC-EXTRA')
    expect(server.state).toEqual(before)
    expect(server.requests.filter((r) => r.method === 'PATCH')).toHaveLength(patchesBefore + 1)

    await user.clear(idInput)
    await user.click(within(sourcesCard).getByRole('button', { name: '✓ Save' }))
    await waitFor(() => {
      expect(within(sourcesCard).getByTestId('draft-edit-error')).toHaveTextContent(
        /nonempty string id/,
      )
    })
    expect(sourcesCard).toHaveClass('is-editing')
    expect(within(sourcesCard).getByLabelText('Source 1 ID')).toHaveValue('')
    expect(server.state).toEqual(before)
    expect(server.requests.filter((r) => r.method === 'PATCH')).toHaveLength(patchesBefore + 2)

    await user.click(within(sourcesCard).getByRole('button', { name: 'Cancel' }))
    expect(sourcesCard).not.toHaveClass('is-editing')
    expect(sourcesCard.querySelector('[data-field="source1-id"]')).toHaveTextContent('SRC-GRAPHS')
    expect(within(sourcesCard).getByRole('button', { name: 'Edit grounded sources' })).toBeInTheDocument()
  })

  it('does not claim read state when a read-only source row is edited to a new location', async () => {
    const user = userEvent.setup()
    const state = makeEditState()
    state.read_sources = [
      ...(state.read_sources ?? []),
      {
        source_id: 'READONLY-SRC',
        id: 'READONLY-SRC',
        title: 'Read Only Notes',
        url: 'https://example.com/readonly',
        excerpt: 'Read-only provenance excerpt.',
      },
    ]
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
    const sidebar = await waitForDraftSidebar()
    const sourcesCard = within(sidebar).getByTestId('subject-edit-read-sources')
    expect(sourcesCard).toHaveTextContent('Grounded in 2 read sources')
    await user.click(
      within(sourcesCard).getByRole('button', { name: 'Edit grounded sources' }),
    )
    expect(within(sourcesCard).getByLabelText('Source 2 ID')).toHaveValue('READONLY-SRC')
    const urlInput = within(sourcesCard).getByLabelText('Source 2 URL')
    await user.clear(urlInput)
    await user.type(urlInput, 'https://example.com/new-location')
    await user.click(within(sourcesCard).getByRole('button', { name: '✓ Save' }))

    await waitFor(() => {
      const patch = server.requests.filter((r) => r.method === 'PATCH').at(-1)
      const added = patch?.body.draft.sources.find(
        (source: any) => source.id === 'READONLY-SRC',
      )
      expect(added).toBeDefined()
      expect(added).not.toHaveProperty('read')
      expect(added.url).toBe('https://example.com/new-location')
    })
    await waitFor(() => expect(sourcesCard).not.toHaveClass('is-editing'))
    expect(
      server.state?.draft.sources.find((source) => source.id === 'READONLY-SRC')?.read,
    ).toBe(false)
    expect(sourcesCard).toHaveTextContent('Grounded in 1 read source')
    expect(sourcesCard).toHaveTextContent('Offered link')
    expect(sourcesCard).not.toHaveTextContent('Grounded in 2 read sources')
  })

  it('maps pending topic/subtopic proposals into D1 with warning state, edits subtopic proposals through editProposal, and updates the strip title on save', async () => {
    const user = userEvent.setup()
    const state = makeEditState()
    const proposal = makeProposal(state, {
      id: 'prop-sub',
      section: 'subtopic',
      topic_id: 'algo.graphs',
      summary: 'Revise BFS details.',
      value: {
        id: 'algo.graphs.bfs',
        topic_id: 'algo.graphs',
        title: 'BFS',
        description: 'Breadth-first search revised',
        order_index: 0,
        tier: 'core',
        outcomes: { o1: 'Traverse level by level' },
        prerequisites: [],
        source_ids: ['SRC-GRAPHS'],
      },
      status: 'pending',
    })
    state.proposals = [proposal]
    state.pending_proposals = [proposal]
    state.latest_proposal = proposal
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
    const sidebar = await waitForDraftSidebar()
    const strip = within(sidebar).getByTestId('d1-pending-strip')
    expect(strip).toHaveTextContent(/1 proposed change awaits approval — BFS/)
    expect(within(sidebar).getByTestId('subject-edit-pending-lock')).toBeInTheDocument()
    expect(within(sidebar).getByRole('button', { name: 'Edit Subject' })).toBeDisabled()

    const topicsCard = within(sidebar).getByTestId('d1-topics-card')
    const bfs = within(topicsCard)
      .getAllByTestId('d1-subtopic-group')
      .find((item) => item.getAttribute('data-subtopic-id') === 'algo.graphs.bfs')!
    expect(bfs).toHaveClass('proposed')
    expect(bfs).toHaveTextContent('Breadth-first search revised')
    expect(bfs).toHaveTextContent('Proposed')
    expect(bfs).toHaveTextContent('What you will learn')
    const bfsToggle = within(bfs).getByRole('button', { name: 'Toggle subtopic BFS' })
    expect(bfsToggle).toHaveAttribute('aria-expanded', 'true')

    await user.click(within(bfs).getByRole('button', { name: 'Edit BFS' }))
    const titleInput = within(bfs).getByLabelText('Subtopic title')
    await waitFor(() => expect(titleInput).toHaveFocus())
    await user.clear(titleInput)
    await user.type(titleInput, 'BFS Renamed')
    await user.click(within(bfs).getByRole('button', { name: '✓ Save' }))

    await waitFor(() => {
      const editCall = server.requests.find(
        (r) => r.method === 'POST' && r.path.endsWith('/proposals/prop-sub/edit'),
      )
      expect(editCall?.body.value).toMatchObject({
        id: 'algo.graphs.bfs',
        title: 'BFS Renamed',
      })
    })
    expect(server.state?.proposals[0]?.user_value).toMatchObject({ title: 'BFS Renamed' })
    await waitFor(() => {
      expect(within(sidebar).getByTestId('d1-pending-strip')).toHaveTextContent(
        /1 proposed change awaits approval — BFS Renamed/,
      )
      const group = within(sidebar)
        .getAllByTestId('d1-subtopic-group')
        .find((item) => item.getAttribute('data-subtopic-id') === 'algo.graphs.bfs')
      expect(group).toHaveTextContent('BFS Renamed')
    })
  })

  it('shows pending topic cards as expanded proposed D1 tree items and removes declined topics with a declined strip', async () => {
    const user = userEvent.setup()
    const state = makeEditState()
    const proposal = makeProposal(state, {
      id: 'prop-topic',
      section: 'topic',
      summary: 'Add graph patterns topic.',
      value: {
        id: 'algo.patterns',
        title: 'Patterns',
        description: 'Common algorithm patterns',
        order_index: 1,
        subtopics: [
          {
            id: 'algo.patterns.sliding',
            title: 'Sliding Window',
            description: 'Maintain a moving window',
            order_index: 0,
            tier: 'core',
            outcomes: { o1: 'Implement sliding window problems' },
            prerequisites: [],
            source_ids: [],
          },
        ],
      },
      status: 'pending',
    })
    state.proposals = [proposal]
    state.pending_proposals = [proposal]
    state.latest_proposal = proposal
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
    const sidebar = await waitForDraftSidebar()
    const topicsCard = within(sidebar).getByTestId('d1-topics-card')
    expect(topicsCard).toHaveTextContent('Topics · 2')
    expect(topicsCard).toHaveTextContent('Patterns')
    expect(within(topicsCard).getAllByText('Proposed').length).toBeGreaterThan(0)
    expect(within(sidebar).getByTestId('d1-pending-strip')).toHaveTextContent(
      /1 proposed change awaits approval — Patterns/,
    )
    const proposed = within(topicsCard)
      .getAllByTestId('d1-subtopic-group')
      .find((item) => item.getAttribute('data-subtopic-id') === 'algo.patterns.sliding')!
    expect(proposed).toHaveClass('proposed')
    expect(proposed).toHaveTextContent('Maintain a moving window')
    expect(proposed).toHaveTextContent('What you will learn')
    expect(proposed).toHaveTextContent('Implement sliding window problems')
    expect(within(proposed).getByRole('button', { name: 'Toggle subtopic Sliding Window' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )

    const card = await screen.findByTestId('subject-draft-proposal-card')
    await user.click(within(card).getByRole('button', { name: /decline proposal/i }))
    await waitFor(() =>
      expect(within(sidebar).getByTestId('d1-pending-strip')).toHaveTextContent(
        'Proposal declined — draft unchanged',
      ),
    )
    expect(within(sidebar).getByTestId('d1-topics-card')).not.toHaveTextContent('Patterns')
    expect(within(sidebar).getByTestId('d1-topics-card')).not.toHaveTextContent('Sliding Window')
    await waitFor(() =>
      expect(screen.queryByTestId('subject-edit-pending-lock')).not.toBeInTheDocument(),
    )
    expect(within(sidebar).getByRole('button', { name: 'Edit Subject' })).toBeEnabled()
  })

  it('resizes the shared Subject Draft pane with pointer drag, keyboard steps, Home/double-click reset, clamping, ARIA, and responsive hiding', async () => {
    mockWideViewport()
    Object.defineProperty(window, 'innerWidth', {
      configurable: true,
      writable: true,
      value: 1440,
    })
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
    await waitForDraftSidebar()
    const workspace = screen.getByTestId('subject-edit-workspace')
    const handle = screen.getByRole('separator', {
      name: 'Resize Subject Draft panel — drag, or use left and right arrow keys; double-click resets',
    })
    expect(handle).toHaveAttribute('aria-orientation', 'vertical')
    expect(handle).toHaveAttribute('tabindex', '0')
    expect(handle).toHaveAttribute('aria-valuemin', '380')
    expect(handle).toHaveAttribute('aria-valuemax', '820')
    expect(handle).toHaveAttribute('aria-valuenow', '520')
    expect(workspace.style.getPropertyValue('--draft-width')).toBe('520px')

    handle.focus()
    await user.keyboard('{ArrowLeft}')
    expect(handle).toHaveAttribute('aria-valuenow', '544')
    expect(workspace.style.getPropertyValue('--draft-width')).toBe('544px')
    await user.keyboard('{ArrowRight}')
    expect(handle).toHaveAttribute('aria-valuenow', '520')
    await user.keyboard('{ArrowLeft}{ArrowLeft}')
    expect(handle).toHaveAttribute('aria-valuenow', '568')
    await user.keyboard('{Home}')
    expect(handle).toHaveAttribute('aria-valuenow', '520')
    expect(workspace.style.getPropertyValue('--draft-width')).toBe('520px')

    const capture = vi.fn()
    Object.defineProperty(handle, 'setPointerCapture', { configurable: true, value: capture })
    fireEvent.pointerDown(handle, { clientX: 500, pointerId: 7 })
    expect(capture).toHaveBeenCalledWith(7)
    expect(document.body).toHaveClass('resizing-draft')
    fireEvent.pointerMove(window, { clientX: 460, pointerId: 7 })
    expect(handle).toHaveAttribute('aria-valuenow', '560')
    expect(workspace.style.getPropertyValue('--draft-width')).toBe('560px')
    fireEvent.pointerUp(window, { clientX: 460, pointerId: 7 })
    expect(document.body).not.toHaveClass('resizing-draft')

    // Drag clamps at min 380 and max viewport-constrained 820.
    fireEvent.pointerDown(handle, { clientX: 500, pointerId: 8 })
    fireEvent.pointerMove(window, { clientX: 0, pointerId: 8 })
    expect(handle).toHaveAttribute('aria-valuenow', '820')
    fireEvent.pointerUp(window, { clientX: 0, pointerId: 8 })
    fireEvent.pointerDown(handle, { clientX: 500, pointerId: 9 })
    fireEvent.pointerMove(window, { clientX: 1600, pointerId: 9 })
    expect(handle).toHaveAttribute('aria-valuenow', '380')
    fireEvent.pointerUp(window, { clientX: 1600, pointerId: 9 })

    fireEvent.doubleClick(handle)
    expect(handle).toHaveAttribute('aria-valuenow', '520')

    // Resize clamps ARIA max/now to the viewport-derived maximum.
    await user.keyboard('{ArrowLeft}')
    await user.keyboard('{ArrowLeft}')
    expect(handle).toHaveAttribute('aria-valuenow', '568')
    Object.defineProperty(window, 'innerWidth', {
      configurable: true,
      writable: true,
      value: 900,
    })
    fireEvent(window, new Event('resize'))
    await waitFor(() => expect(handle).toHaveAttribute('aria-valuemax', '560'))
    expect(handle).toHaveAttribute('aria-valuenow', '560')
    expect(workspace.style.getPropertyValue('--draft-width')).toBe('560px')
    Object.defineProperty(window, 'innerWidth', {
      configurable: true,
      writable: true,
      value: 600,
    })
    fireEvent(window, new Event('resize'))
    await waitFor(() => expect(handle).toHaveAttribute('aria-valuemax', '380'))
    expect(handle).toHaveAttribute('aria-valuenow', '380')
    expect(workspace.style.getPropertyValue('--draft-width')).toBe('380px')

    // ≤1024 hides the resizer; the open draft pane is an overlay toggled from the header.
    mockNarrowViewport()
    cleanup()
    render(
      <SubjectEditPage
        subject={SUBJECT}
        onLeave={() => {}}
        onSubjectUpdated={() => {}}
        onRefreshWorkspace={async () => {}}
      />,
    )
    await waitForDraftSidebar()
    expect(screen.queryByRole('separator')).not.toBeInTheDocument()
    const draftPane = screen.getByTestId('subject-edit-draft-pane')
    const draftToggle = screen.getByRole('button', { name: 'Draft' })
    expect(draftToggle).toHaveAttribute('aria-pressed', 'true')
    expect(draftPane).not.toHaveAttribute('hidden')
    await user.click(draftToggle)
    expect(draftPane).toHaveAttribute('hidden')
    await user.click(draftToggle)
    expect(draftPane).not.toHaveAttribute('hidden')
    await user.click(screen.getByRole('button', { name: 'Close draft panel' }))
    expect(draftPane).toHaveAttribute('hidden')
  })

  it('uses shared responsive/token CSS rules for D1 grids, resizer, and overlay with no hardcoded prototype hex', () => {
    const cssText = readFileSync('src/index.css', 'utf8')
    const section = cssText.slice(cssText.indexOf('Subject Builder shared resizable draft pane'))
    expect(section).toContain('grid-template-columns: minmax(0, 1fr) var(--draft-width, 520px)')
    expect(section).toContain('left: -5px')
    expect(section).toContain('width: 10px')
    expect(section).toContain('left: 4px')
    expect(section).toContain('width: 2px')
    expect(section).toContain('cursor: col-resize')
    expect(section).toContain('user-select: none')
    expect(section).toMatch(/@media \(max-width: 1024px\)[\s\S]*\.draft-resizer\s*\{\s*display: none;/)
    expect(section).toMatch(/@media \(max-width: 1024px\)[\s\S]*\.draft-pane\s*\{\s*position: absolute/)
    expect(section).toMatch(/@media \(max-width: 720px\)[\s\S]*\.d1-edit-grid,[\s\S]*grid-template-columns: 1fr/)
    expect(section).toMatch(/@media \(max-width: 720px\)[\s\S]*\.d1-source-edit-grid[\s\S]*grid-template-columns: 1fr/)
    expect(section).not.toMatch(/#[0-9a-fA-F]{3,8}\b/)
    expect(section).not.toMatch(/\brgba?\(/)
    expect(section).toContain('var(--wb-primary-soft)')
    expect(section).toContain('var(--wb-warning-soft)')
  })

})
