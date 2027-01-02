import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useEffect, useState, type ComponentProps } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SubjectCreatorModal as BaseSubjectCreatorModal } from '../features/subjects/SubjectCreatorModal'
import { SubjectBuilderPage } from '../features/subjects/SubjectBuilderPage'
import { ProposalCard } from '../features/subjects/SubjectDraftWorkspace'
import { SUBJECT_DRAFT_STORAGE_KEY } from '../features/subjects/useSubjectDraft'
import { parseHash } from '../lib/router'
import type { SubjectResponse } from '../api/types'
import type {
  SubjectDraftDocument,
  SubjectDraftProposal as DraftProposal,
  SubjectDraftState,
  SubjectReadReplacement,
  SubjectUnmetRequirement,
} from '../api/runtimeTypes'
import {
  createChunkedSseResponse,
  sseEvent,
} from './mockRuntimeApi'
import { mirrorSourcePatch, validateSourceDraft } from './sourcePatchMirror'

function SubjectCreatorModal(props: ComponentProps<typeof BaseSubjectCreatorModal>) {
  const [hash, setHash] = useState(() => window.location.hash)
  useEffect(() => {
    const onHashChange = () => setHash(window.location.hash)
    window.addEventListener('hashchange', onHashChange)
    onHashChange()
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [])
  const route = parseHash(hash)
  if (route.view === 'builder') {
    return (
      <SubjectBuilderPage
        key={route.draftId ?? 'new-subject-builder'}
        draftId={route.draftId}
        onLeave={() => {
          window.location.hash = '#/'
        }}
        onCreated={(subject) => props.onCreated(subject)}
        onOpenSettings={props.onOpenSettings}
      />
    )
  }
  return <BaseSubjectCreatorModal {...props} />
}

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
    why: 'Backend interviews',
    purpose: 'Backend interviews',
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
  mission_markdown: '# Mission\n\n## Why\nBackend interviews',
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

interface CitationGate {
  sourceId: string
  origins: string[]
  replacements: SubjectReadReplacement[]
}

interface MockDraftServer {
  state: SubjectDraftState | null
  requests: Array<{ method: string; path: string; body: any }>
  scriptedProposals: Array<Record<string, any> | null>
  grounded: boolean
  searchPrimaryOk: boolean
  createCount: number
  unmetRequirements?: SubjectUnmetRequirement[]
  citationGate: CitationGate | null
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
    citationGate: null,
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
    reviewed_source_ids: raw.reviewed_source_ids ?? null,
    effective_source_ids: raw.effective_source_ids ?? raw.source_ids ?? [],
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
                ...(state.unmet_requirements !== undefined
                  ? { unmet_requirements: state.unmet_requirements }
                  : {}),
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
    ...(server.unmetRequirements !== undefined
      ? {
          unmet_requirements: JSON.parse(
            JSON.stringify(server.unmetRequirements),
          ) as SubjectUnmetRequirement[],
        }
      : {}),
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
      const invalidSources = validateSourceDraft(body?.draft ?? {})
      if (invalidSources) return json(invalidSources, 400)
      const nextDraft = JSON.parse(JSON.stringify(body.draft))
      mirrorSourcePatch(server.state.draft, nextDraft, state, state.proposals)
      state.draft = nextDraft
      state.subject = nextDraft.subject
      state.topics = nextDraft.topics
      state.sources = nextDraft.sources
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
        const proposedTopIds: string[] =
          'source_ids' in (body ?? {}) && Array.isArray(body?.source_ids)
            ? body.source_ids
            : prop.source_ids ?? []
        const collectSourceIds = (node: unknown, acc: string[] = []): string[] => {
          if (Array.isArray(node)) {
            for (const item of node) collectSourceIds(item, acc)
          } else if (node && typeof node === 'object') {
            for (const [key, item] of Object.entries(node as Record<string, unknown>)) {
              if (key === 'source_ids' && Array.isArray(item)) {
                for (const sid of item) {
                  if (typeof sid === 'string' && sid.trim()) acc.push(sid.trim())
                }
              } else {
                collectSourceIds(item, acc)
              }
            }
          }
          return acc
        }
        const gate = server.citationGate
        if (gate) {
          const allIds = new Set([...proposedTopIds, ...collectSourceIds(value)])
          const hasReplacement = gate.replacements.some((item) =>
            allIds.has(item.source_id),
          )
          const stillHasOld = allIds.has(gate.sourceId)
          if (!hasReplacement && stillHasOld) {
            return json(
              {
                detail: `Proposal acceptance requires successfully read citations for the current draft: Cited source '${gate.sourceId}' is not backed by a relevant Read Source.`,
                error: {
                  code: 'PROPOSAL_CITATIONS_UNREVIEWED',
                  message: `Cited source '${gate.sourceId}' is not backed by a relevant Read Source.`,
                  field: 'proposal.citations',
                },
                validation_errors: [
                  {
                    code: 'UNREAD_CITATION',
                    field: 'proposal.citations',
                    message: `Cited source '${gate.sourceId}' is not backed by a relevant Read Source.`,
                    source_id: gate.sourceId,
                    origins: gate.origins,
                    read_replacements: gate.replacements,
                  },
                ],
              },
              409,
            )
          }
          if (!hasReplacement && !stillHasOld) {
            return json(
              {
                detail: `Citation '${gate.sourceId}' still supports unchanged content.`,
                error: {
                  code: 'PROPOSAL_CITATIONS_UNREVIEWED',
                  message: 'Unreviewed citation removal.',
                  field: 'proposal.citations',
                },
                validation_errors: [
                  {
                    code: 'UNREVIEWED_CITATION_REMOVAL',
                    field: 'proposal.citations',
                    message: `Citation '${gate.sourceId}' still supports unchanged content; change that content or explicitly review a specific read replacement instead of removing the citation without replacement.`,
                    source_id: gate.sourceId,
                    origins: gate.origins,
                    replacement_review_required: true,
                    read_replacements: gate.replacements,
                  },
                ],
              },
              409,
            )
          }
          const chosenIds = gate.replacements
            .map((item) => item.source_id)
            .filter((sid) => allIds.has(sid))
          if ('source_ids' in (body ?? {}) && Array.isArray(body?.source_ids)) {
            prop.reviewed_source_ids = body.source_ids
            prop.effective_source_ids = body.source_ids
          } else if (chosenIds.length > 0) {
            prop.effective_source_ids = chosenIds
          }
        }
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
      if (server.unmetRequirements !== undefined) {
        state.unmet_requirements = JSON.parse(
          JSON.stringify(server.unmetRequirements),
        ) as SubjectUnmetRequirement[]
      }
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


async function launchNewDraft(
  user: ReturnType<typeof userEvent.setup>,
  prompt = 'Learn Python iterators',
) {
  const dialog = await screen.findByRole('dialog')
  await user.click(within(dialog).getByRole('button', { name: /open ai builder/i }))
  await screen.findByTestId('subject-draft-workspace')
  await screen.findByRole('heading', { name: 'What do you want to learn?' })
  await user.type(screen.getByLabelText('Message Subject Builder'), prompt)
  await user.click(screen.getByRole('button', { name: /send message/i }))
  await screen.findByText('Here is an updated proposal.')
  await waitFor(() =>
    expect(screen.queryByTestId('live-progress-card')).not.toBeInTheDocument(),
  )
}

async function startDraftModal(
  server: MockDraftServer,
  proposal: Record<string, any>,
  options: { onOpenSettings?: (...args: any[]) => void } = {},
) {
  const user = userEvent.setup()
  window.location.hash = '#/'
  server.scriptedProposals = [proposal]
  vi.stubGlobal('fetch', server.fetch)
  render(
    <SubjectCreatorModal
      open
      onOpenChange={() => {}}
      onCreated={() => {}}
      onOpenSettings={options.onOpenSettings}
    />,
  )
  await launchNewDraft(user)
  return user
}

function pythonDocsReplacement(): SubjectReadReplacement {
  return {
    source_id: 'PY-DOCS',
    title: 'Python Docs',
    url: 'https://docs.python.org/3/',
    excerpt: 'Python implements iteration with the iterator protocol.',
  }
}

async function findProposalCardWithStatus(status: string) {
  let found: HTMLElement | null = null
  await waitFor(() => {
    found =
      screen
        .queryAllByTestId('subject-draft-proposal-card')
        .find((card) => card.getAttribute('data-proposal-status') === status) ?? null
    expect(found).not.toBeNull()
  })
  return found!
}

function draftSidebar(): HTMLElement {
  return screen.getByTestId('subject-draft-sidebar')
}

async function openD1CardEdit(user: ReturnType<typeof userEvent.setup>, label: string) {
  await user.click(within(draftSidebar()).getByRole('button', { name: label }))
}

async function saveD1CardEdit(user: ReturnType<typeof userEvent.setup>) {
  await user.click(within(draftSidebar()).getByRole('button', { name: '✓ Save' }))
}

describe('Spec 6 #45 Conversational Subject Draft and creation', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    window.localStorage.clear()
    window.location.hash = '#/'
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
    await launchNewDraft(user, 'Learn Python for backend work')

    await screen.findByTestId('subject-draft-workspace')
    await screen.findByText('Learn Python for backend work')
    const proposalCard = await screen.findByTestId('subject-draft-proposal-card')
    expect(proposalCard).toHaveAttribute('data-proposal-status', 'pending')
    expect(proposalCard).toHaveTextContent(/Proposed Subject Goal/i)
    expect(proposalCard).toHaveTextContent('The learner mentioned backend interviews.')
    expect(within(proposalCard).getByTestId('subject-draft-proposal-sources')).toHaveTextContent(
      'iterator protocol',
    )

    // Pending proposal shows in the D1 sidebar strip without changing current draft values.
    const sidebar = draftSidebar()
    const strip = within(sidebar).getByTestId('d1-pending-strip')
    expect(strip).toHaveTextContent(/1 proposed change awaits approval/i)
    expect(strip).toHaveTextContent('Backend interviews')
    expect(within(sidebar).getByTestId('d1-goal-card')).toHaveTextContent('No goal purpose set yet.')

    // Editing the proposal value updates the pending strip title in place.
    const proposedGoalInput = within(proposalCard).getByLabelText('Proposed Goal Purpose')
    await user.clear(proposedGoalInput)
    await user.type(proposedGoalInput, 'Staff backend interviews')
    await waitFor(() => {
      expect(within(sidebar).getByTestId('d1-pending-strip')).toHaveTextContent(
        'Staff backend interviews',
      )
    })
    expect(within(sidebar).getByTestId('d1-goal-card')).toHaveTextContent('No goal purpose set yet.')

    await user.click(within(proposalCard).getByRole('button', { name: /accept proposal/i }))
    await waitFor(() => expect(server.requests.some((r) => r.method === 'POST' && r.path.endsWith('/accept'))).toBe(true))
    const acceptedBody = server.requests.find((r) => r.path.endsWith('/accept'))?.body
    expect(acceptedBody.value.purpose).toBe('Staff backend interviews')
    await waitFor(() => {
      expect(within(sidebar).getByTestId('d1-goal-card')).toHaveTextContent(
        'Staff backend interviews',
      )
      expect(within(sidebar).getByTestId('d1-pending-strip')).toHaveTextContent(
        'Added to draft — Staff backend interviews',
      )
    })
    await waitFor(() => {
      const resolvedCard = screen.getByTestId('subject-draft-proposal-card')
      expect(resolvedCard).toHaveAttribute('data-proposal-status', 'accepted')
      expect(within(resolvedCard).queryByRole('button', { name: /accept proposal/i })).not.toBeInTheDocument()
    })

    // Discuss the next section; decline without changing the draft.
    await user.type(screen.getByLabelText('Message Subject Builder'), 'Propose the first topic')
    await user.click(screen.getByRole('button', { name: /send message/i }))
    const topicCard = await findProposalCardWithStatus('pending')
    expect(topicCard).toHaveTextContent(/Proposed Topic/i)
    expect(within(topicCard).getByText('Core Language')).toBeInTheDocument()
    await user.click(within(topicCard).getByRole('button', { name: /edit new topic/i }))
    expect(within(topicCard).getByLabelText('Topic title')).toHaveValue('Core Language')
    await user.click(within(topicCard).getByRole('button', { name: /^cancel$/i }))
    await user.click(within(topicCard).getByRole('button', { name: /decline proposal/i }))
    await waitFor(() =>
      expect(server.requests.some((r) => r.method === 'POST' && r.path.endsWith('/decline'))).toBe(true),
    )
    await waitFor(() => {
      expect(topicCard).toHaveAttribute('data-proposal-status', 'declined')
      expect(within(topicCard).queryByRole('button', { name: /decline proposal/i })).not.toBeInTheDocument()
    })
    expect(server.state?.draft.topics).toHaveLength(0)
    await waitFor(() =>
      expect(within(sidebar).getByTestId('d1-pending-strip')).toHaveTextContent(
        'Proposal declined — draft unchanged',
      ),
    )
    expect(within(sidebar).getByTestId('d1-topics-card')).not.toHaveTextContent('Core Language')

    // Reload restores the same persisted draft and conversation, including resolved receipts.
    expect(window.localStorage.getItem(SUBJECT_DRAFT_STORAGE_KEY)).toBe('draft-1')
    unmount()
    render(<SubjectCreatorModal open onOpenChange={() => {}} onCreated={onCreated} />)
    await screen.findByTestId('subject-draft-workspace')
    expect(await screen.findByText('Learn Python for backend work')).toBeInTheDocument()
    expect(screen.getByText('Propose the first topic')).toBeInTheDocument()
    expect(within(draftSidebar()).getByTestId('d1-goal-card')).toHaveTextContent(
      'Staff backend interviews',
    )
    expect(await findProposalCardWithStatus('accepted')).toBeInTheDocument()
    expect(await findProposalCardWithStatus('declined')).toBeInTheDocument()
  })

  it('keeps concurrent D1 card edits, shows stale proposals for review or regeneration, and preserves title edits', async () => {
    const user = userEvent.setup()
    const server = createDraftServer({ groundedInitially: true })
    server.scriptedProposals = [goalProposal()]
    vi.stubGlobal('fetch', server.fetch)

    render(<SubjectCreatorModal open onOpenChange={() => {}} onCreated={() => {}} />)
    await launchNewDraft(user, 'Learn Python')
    await screen.findByTestId('subject-draft-proposal-card')

    // D1 card edits save immediately; the overlapping goal edit marks the pending proposal stale.
    await screen.findByTestId('subject-draft-sidebar')
    await openD1CardEdit(user, 'Edit Subject')
    const titleInput = within(draftSidebar()).getByLabelText('Subject title')
    await user.clear(titleInput)
    await user.type(titleInput, 'Python Prep')
    await saveD1CardEdit(user)
    await waitFor(() => {
      const patches = server.requests.filter((r) => r.method === 'PATCH')
      expect(patches.length).toBeGreaterThan(0)
      expect(patches.at(-1)?.body.draft.subject.title).toBe('Python Prep')
    })
    await openD1CardEdit(user, 'Edit Goal')
    const purposeInput = within(draftSidebar()).getByLabelText('Goal purpose')
    await user.clear(purposeInput)
    await user.type(purposeInput, 'Latest learner edit')
    await saveD1CardEdit(user)
    const staleCard = await findProposalCardWithStatus('stale')
    await waitFor(() => {
      const patches = server.requests.filter((r) => r.method === 'PATCH')
      expect(patches.at(-1)?.body.draft.subject.goal.purpose).toBe('Latest learner edit')
    })
    expect(server.state?.draft.subject.title).toBe('Python Prep')
    expect(staleCard).toHaveTextContent(/stale because the draft changed/i)
    expect(within(staleCard).queryByRole('button', { name: /accept proposal/i })).not.toBeInTheDocument()

    // Regenerate requests a fresh proposal from the latest persisted draft.
    server.scriptedProposals = [goalProposal({ value: { ...goalProposal().value, purpose: 'Regenerated goal' } })]
    await user.click(within(staleCard).getByRole('button', { name: /regenerate proposal/i }))
    const freshCard = await findProposalCardWithStatus('pending')
    expect(freshCard).toHaveAttribute('data-proposal-status', 'pending')
    expect(within(freshCard).getByLabelText('Proposed Goal Purpose')).toHaveValue('Regenerated goal')
    const messageCall = server.requests
      .filter((r) => r.method === 'POST' && r.path.endsWith('/messages'))
      .at(-1)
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
    await launchNewDraft(user, 'Python iterators')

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
    await user.click(within(draftSidebar()).getByRole('button', { name: 'Toggle grounded sources' }))
    expect(screen.getByTestId('subject-draft-read-sources')).toHaveTextContent('iterator protocol')
    expect(screen.getByTestId('subject-draft-proposal-card')).toHaveTextContent(/Proposed Subject Goal/i)
    expect(screen.getByRole('button', { name: /create subject/i })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: /decline proposal/i }))
    await waitFor(() => expect(screen.getByRole('button', { name: /create subject/i })).toBeEnabled())

    // Fill required metadata through D1 in-place editing and create once.
    await openD1CardEdit(user, 'Edit Subject')
    const titleInput = within(draftSidebar()).getByLabelText('Subject title')
    await user.type(titleInput, 'Python Prep')
    await saveD1CardEdit(user)
    await waitFor(() =>
      expect(server.requests.filter((r) => r.method === 'PATCH').at(-1)?.body.draft.subject.title).toBe(
        'Python Prep',
      ),
    )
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
    await launchNewDraft(user, 'Python iterators')

    await screen.findByTestId('subject-draft-grounding-blocked')
    expect(screen.getByTestId('subject-draft-grounding-blocked')).toHaveTextContent(
      /keyed search provider/i,
    )
    const draftPane = screen.getByTestId('subject-builder-draft-pane')
    expect(within(draftPane).getByText('Needs keyed search')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /create subject/i })).toBeDisabled()
    await user.click(within(screen.getByTestId('subject-draft-sidebar')).getByRole('button', { name: 'Toggle grounded sources' }))
    expect(screen.getByTestId('subject-draft-read-sources')).toHaveTextContent('iterator protocol')

    await user.click(screen.getByRole('button', { name: /open search settings/i }))
    expect(onOpenSettings).toHaveBeenCalledWith('search')

    server.searchPrimaryOk = true
    await user.click(screen.getByRole('button', { name: /retry research/i }))
    await waitFor(() => expect(within(draftPane).getByText('Grounded')).toBeInTheDocument())
    expect(screen.getByTestId('subject-builder-status')).toHaveTextContent('Grounded')
    await user.click(screen.getByRole('button', { name: /decline proposal/i }))
    await waitFor(() => expect(screen.getByRole('button', { name: /create subject/i })).toBeEnabled())
  })

  it('keeps the first in-flight turn neutral, then restores blocked research recovery and keeps Create disabled', async () => {
    const user = userEvent.setup()
    const server = createDraftServer({ groundedInitially: false })
    const freshResearch = {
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
    const failedSearchError = {
      code: 'missing_key',
      provider: 'tavily',
      status_code: null,
      message: 'No API key configured for search provider tavily.',
      settings_url: '#/settings/search',
    }
    server.unmetRequirements = [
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
    const originalFetch = server.fetch
    let releaseAttempt!: () => void
    const attemptGate = new Promise<void>((resolve) => {
      releaseAttempt = resolve
    })
    let markStreamStarted!: () => void
    const streamStarted = new Promise<void>((resolve) => {
      markStreamStarted = resolve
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
      if (parsed.pathname === '/api/subject-drafts' && method === 'POST') {
        const response = await originalFetch(input, init)
        const created = await response.clone().json()
        created.search_errors = []
        created.research = freshResearch
        if (server.state) {
          server.state.search_errors = []
          server.state.research = freshResearch
        }
        return json(created, 201)
      }
      if (parsed.pathname === '/api/subject-drafts/draft-1/messages' && method === 'POST') {
        markStreamStarted()
        await attemptGate
        if (server.state) {
          server.state.search_errors = [failedSearchError]
          server.state.research = {
            ...freshResearch,
            query: 'Python iterators',
            scope_signature:
              '{"description":"","purpose":"","target_depth":"practical","title":""}',
            search_errors: [failedSearchError],
            fetched_at: '2026-01-01T00:00:00Z',
          }
        }
      }
      return originalFetch(input, init)
    }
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

    await user.click(await screen.findByRole('button', { name: /open ai builder/i }))
    await screen.findByRole('heading', { name: 'What do you want to learn?' })
    expect(screen.getByTestId('subject-builder-status')).toHaveTextContent('Ready to start')
    expect(screen.queryByTestId('subject-draft-grounding-blocked')).not.toBeInTheDocument()
    expect(screen.queryByTestId('search-error-banner')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /retry research/i })).not.toBeInTheDocument()

    await user.type(screen.getByLabelText('Message Subject Builder'), 'Python iterators')
    await user.click(screen.getByRole('button', { name: /send message/i }))
    await streamStarted
    expect(screen.getByRole('button', { name: /create subject/i })).toBeDisabled()
    expect(screen.queryByTestId('subject-draft-grounding-blocked')).not.toBeInTheDocument()
    expect(screen.queryByTestId('search-error-banner')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /retry research/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /open search settings/i })).not.toBeInTheDocument()

    releaseAttempt()
    const blocked = await screen.findByTestId('subject-draft-grounding-blocked')
    expect(blocked).toHaveTextContent(/Create Subject blocked: source grounding required/i)
    expect(blocked).toHaveTextContent(/Fresh keyed search required/i)
    expect(blocked).toHaveTextContent(/Relevant Read Source required/i)
    expect(screen.getByTestId('search-error-banner')).toHaveTextContent(/missing_key/i)
    expect(screen.getByRole('button', { name: /retry research/i })).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: /open search settings/i }).length).toBeGreaterThan(
      0,
    )
    expect(screen.getByRole('button', { name: /create subject/i })).toBeDisabled()

    await user.click(screen.getByRole('button', { name: /retry research/i }))
    await waitFor(() =>
      expect(server.requests.some((r) => r.method === 'POST' && r.path.endsWith('/research'))).toBe(
        true,
      ),
    )
    expect(await screen.findByTestId('subject-draft-grounding-blocked')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /create subject/i })).toBeDisabled()
  })

  it('opens the full-page AI Builder from the modal, keeps manual form secondary, and starts chat without the legacy stream endpoint', async () => {
    const user = userEvent.setup()
    const server = createDraftServer({ groundedInitially: true })
    server.scriptedProposals = [goalProposal()]
    vi.stubGlobal('fetch', server.fetch)

    render(<SubjectCreatorModal open onOpenChange={() => {}} onCreated={() => {}} />)

    expect(screen.getByRole('tab', { name: /ai builder/i })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    expect(screen.getByRole('button', { name: /open ai builder/i })).toBeInTheDocument()
    expect(screen.queryByLabelText('Curriculum prompt')).not.toBeInTheDocument()
    expect(screen.queryByLabelText(/subject title/i)).not.toBeInTheDocument()

    // Manual form remains available as a secondary tab in the creator modal.
    const dialog = screen.getByRole('dialog')
    await user.click(within(dialog).getByRole('tab', { name: /manual form/i }))
    expect(within(dialog).getByLabelText(/subject title/i)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('tab', { name: /ai builder/i }))

    await launchNewDraft(user, 'Learn Python')
    expect(
      server.requests.some((r) => r.path === '/api/subject-drafts' && r.method === 'POST'),
    ).toBe(true)
    expect(
      server.requests.some(
        (r) => r.path === '/api/subject-drafts/draft-1/messages' && r.method === 'POST',
      ),
    ).toBe(true)
    expect(
      server.requests.some((r) => r.path === '/api/subject-drafts/stream' && r.method === 'POST'),
    ).toBe(false)
    expect(server.requests.some((r) => r.path.startsWith('/api/onboarding/'))).toBe(false)
  })

  it('edits sessions_per_week in proposals and supports add/remove of individual milestones', async () => {
    const user = userEvent.setup()
    const server = createDraftServer({ groundedInitially: true })
    server.scriptedProposals = [milestonesProposal()]
    vi.stubGlobal('fetch', server.fetch)

    render(<SubjectCreatorModal open onOpenChange={() => {}} onCreated={() => {}} />)
    await launchNewDraft(user, 'Learn Python')

    // Edit individual D1 draft milestone rows in place with immediate save.
    await screen.findByTestId('subject-draft-sidebar')
    await openD1CardEdit(user, 'Edit Mastery milestones')
    expect(within(draftSidebar()).getByLabelText('Milestone 1 label')).toHaveValue('Base')
    expect(within(draftSidebar()).getByLabelText('Milestone 2 label')).toHaveValue('Comfortable')
    expect(within(draftSidebar()).getByLabelText('Milestone 3 label')).toHaveValue('Expert')
    const secondLabel = within(draftSidebar()).getByLabelText('Milestone 2 label')
    await user.clear(secondLabel)
    await user.type(secondLabel, 'Comfortable Plus')
    await saveD1CardEdit(user)
    await waitFor(() => {
      const milestones = server.requests.filter((r) => r.method === 'PATCH').at(-1)?.body.draft
        .subject.milestones
      expect(milestones?.[1]?.label).toBe('Comfortable Plus')
    })
    expect(within(draftSidebar()).getByTestId('d1-milestones-card')).toHaveTextContent(
      'Comfortable Plus',
    )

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
    const cadenceCard = await findProposalCardWithStatus('pending')
    const sessionsInput = within(cadenceCard).getByLabelText('Proposed Sessions Per Week')
    expect(sessionsInput).toHaveValue(4)
    await user.clear(sessionsInput)
    await user.type(sessionsInput, '5')
    await user.click(within(cadenceCard).getByRole('button', { name: /accept proposal/i }))
    await waitFor(() =>
      expect(
        within(draftSidebar())
          .getByTestId('d1-cadence-card')
          .querySelector('[data-field="cadence-sessions"]')?.textContent,
      ).toBe('5'),
    )
  })
  it('distinguishes read and keyed grounding blockers from structured unmet requirements without sending to Settings', async () => {
    const server = createDraftServer({ groundedInitially: true })
    server.unmetRequirements = [
      {
        code: 'READ_SOURCE_REQUIRED',
        requirement: 'read_source',
        reasons: ['no_read_sources'],
        message: 'No successfully read source material is stored.',
      },
    ]
    const onOpenSettings = vi.fn()
    await startDraftModal(server, goalProposal(), { onOpenSettings })

    const blocked = await screen.findByTestId('subject-draft-grounding-blocked')
    expect(blocked).toHaveTextContent(/Relevant Read Source required/i)
    expect(blocked).toHaveTextContent(/No successfully read source material is stored/i)
    expect(
      within(screen.getByTestId('subject-builder-draft-pane')).getByText('Needs relevant read'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /create subject/i })).toBeDisabled()
    expect(screen.queryByRole('button', { name: /open search settings/i })).not.toBeInTheDocument()
    expect(within(blocked).getByRole('button', { name: /retry research/i })).toBeInTheDocument()
    expect(onOpenSettings).not.toHaveBeenCalled()
  })

  it('shows stale-scope keyed search recovery without Settings, and supports legacy active citation retry recovery', async () => {
    const keyedServer = createDraftServer({ groundedInitially: true })
    keyedServer.unmetRequirements = [
      {
        code: 'KEYED_SEARCH_REQUIRED',
        requirement: 'keyed_search',
        reasons: ['stale_scope'],
        message:
          'Source grounding is stale for the current Subject scope; rerun research with keyed web search.',
      },
    ]
    const keyedUser = await startDraftModal(keyedServer, goalProposal())
    const keyedBlocked = await screen.findByTestId('subject-draft-grounding-blocked')
    expect(keyedBlocked).toHaveTextContent(/Fresh keyed search required/i)
    expect(keyedBlocked).toHaveTextContent(/stale for the current Subject scope/i)
    expect(
      within(screen.getByTestId('subject-builder-draft-pane')).getByText('Needs keyed search'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /create subject/i })).toBeDisabled()
    expect(screen.queryByRole('button', { name: /open search settings/i })).not.toBeInTheDocument()
    await keyedUser.click(within(keyedBlocked).getByRole('button', { name: /retry research/i }))
    await waitFor(() =>
      expect(keyedServer.requests.some((r) => r.method === 'POST' && r.path.endsWith('/research'))).toBe(
        true,
      ),
    )
    cleanup()

    const legacyServer = createDraftServer({ groundedInitially: true })
    legacyServer.unmetRequirements = [
      {
        code: 'UNREAD_CITATION',
        requirement: 'active_citation',
        message:
          "Cited source 'LEGACY-UNREAD' (subtopic:python-prep.core.iterators) is not backed by a relevant Read Source.",
        source_id: 'LEGACY-UNREAD',
        origins: ['subtopic:python-prep.core.iterators'],
        read_replacements: [pythonDocsReplacement()],
      },
    ]
    const legacyUser = await startDraftModal(legacyServer, goalProposal())
    const legacyBlocked = await screen.findByTestId('subject-draft-grounding-blocked')
    expect(legacyBlocked).toHaveTextContent(/Active citation review required/i)
    expect(screen.getByTestId('subject-draft-active-citation-blocker')).toHaveTextContent(
      'LEGACY-UNREAD',
    )
    expect(screen.getByTestId('subject-draft-active-citation-blocker')).toHaveTextContent(
      /Python Docs \(PY-DOCS\)/,
    )
    expect(
      within(screen.getByTestId('subject-builder-draft-pane')).getByText('Needs citation review'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /create subject/i })).toBeDisabled()
    expect(screen.queryByRole('button', { name: /open search settings/i })).not.toBeInTheDocument()

    legacyServer.unmetRequirements = []
    await legacyUser.click(within(legacyBlocked).getByRole('button', { name: /retry research/i }))
    await waitFor(() =>
      expect(screen.queryByTestId('subject-draft-grounding-blocked')).not.toBeInTheDocument(),
    )
    await legacyUser.click(screen.getByRole('button', { name: /decline proposal/i }))
    await waitFor(() => expect(screen.getByRole('button', { name: /create subject/i })).toBeEnabled())
  })

  it('reviews an acceptance 409 without auto substitution and lets the learner decline unchanged', async () => {
    const server = createDraftServer({ groundedInitially: true })
    const user = await startDraftModal(
      server,
      goalProposal({
        source_ids: ['UNREAD-GUIDE'],
      }),
    )
    const card = await screen.findByTestId('subject-draft-proposal-card')
    const proposalId = card.getAttribute('data-proposal-id')!
    server.citationGate = {
      sourceId: 'UNREAD-GUIDE',
      origins: [`proposal:${proposalId}`],
      replacements: [pythonDocsReplacement()],
    }

    await user.click(within(card).getByRole('button', { name: /accept proposal/i }))
    const review = await screen.findByTestId('subject-draft-citation-review')
    expect(review).toHaveTextContent(/Replacement for UNREAD-GUIDE/i)
    expect(
      within(review).getByRole('radio', {
        name: /Use Python Docs \(PY-DOCS\) as replacement for UNREAD-GUIDE/i,
      }),
    ).not.toBeChecked()
    expect(within(review).getByRole('link', { name: 'https://docs.python.org/3/' })).toHaveAttribute(
      'href',
      'https://docs.python.org/3/',
    )
    expect(server.state?.proposals[0]).toMatchObject({ status: 'pending' })
    expect(server.state?.draft.subject.goal?.purpose).toBe('')
    expect(server.requests.filter((r) => r.method === 'POST' && r.path.endsWith('/accept'))).toHaveLength(
      1,
    )

    await user.click(within(card).getByRole('button', { name: /decline proposal/i }))
    await waitFor(() =>
      expect(
        server.requests.some((r) => r.method === 'POST' && r.path.endsWith('/decline')),
      ).toBe(true),
    )
    await waitFor(() => expect(card).toHaveAttribute('data-proposal-status', 'declined'))
    expect(within(card).queryByRole('button', { name: /decline proposal/i })).not.toBeInTheDocument()
    expect(server.state?.proposals[0]?.status).toBe('declined')
    expect(server.state?.draft.subject.goal?.purpose).toBe('')
    expect(
      server.requests.filter((r) => r.method === 'POST' && r.path.endsWith('/accept')),
    ).toHaveLength(1)
  })

  it('requires explicit replacement selection for top-level acceptance and sends reviewed source_ids only on accept', async () => {
    const server = createDraftServer({ groundedInitially: true })
    const user = await startDraftModal(
      server,
      goalProposal({
        source_ids: ['UNREAD-GUIDE'],
      }),
    )
    const card = await screen.findByTestId('subject-draft-proposal-card')
    const proposalId = card.getAttribute('data-proposal-id')!
    server.citationGate = {
      sourceId: 'UNREAD-GUIDE',
      origins: [`proposal:${proposalId}`],
      replacements: [pythonDocsReplacement()],
    }

    await user.click(within(card).getByRole('button', { name: /accept proposal/i }))
    const radio = await screen.findByRole('radio', {
      name: /Use Python Docs \(PY-DOCS\) as replacement for UNREAD-GUIDE/i,
    })
    await user.click(radio)
    expect(radio).toBeChecked()
    expect(screen.getByTestId('subject-draft-citation-review')).toHaveTextContent(
      /Selected replacement: PY-DOCS/i,
    )
    // Selecting a replacement is explicit review; it does not accept or mutate the draft by itself.
    expect(server.requests.filter((r) => r.method === 'POST' && r.path.endsWith('/accept'))).toHaveLength(
      1,
    )
    expect(server.state?.proposals[0]?.status).toBe('pending')
    expect(server.state?.draft.subject.goal?.purpose).toBe('')

    await user.click(within(card).getByRole('button', { name: /accept proposal/i }))
    await waitFor(() => expect(card).toHaveAttribute('data-proposal-status', 'accepted'))
    expect(within(card).queryByRole('button', { name: /accept proposal/i })).not.toBeInTheDocument()
    const acceptedCalls = server.requests.filter(
      (r) => r.method === 'POST' && r.path.endsWith('/accept'),
    )
    expect(acceptedCalls).toHaveLength(2)
    expect(acceptedCalls.at(-1)?.body).toMatchObject({ source_ids: ['PY-DOCS'] })
    expect(JSON.stringify(acceptedCalls.at(-1)?.body)).not.toContain('UNREAD-GUIDE')
    expect(server.state?.proposals[0]?.status).toBe('accepted')
    expect(server.state?.proposals[0]?.source_ids).toEqual(['UNREAD-GUIDE'])
    expect(server.state?.proposals[0]?.reviewed_source_ids).toEqual(['PY-DOCS'])
    expect(server.state?.proposals[0]?.effective_source_ids).toEqual(['PY-DOCS'])
  })

  it('requires explicit replacement selection for nested citation errors and sends updated proposed value', async () => {
    const server = createDraftServer({ groundedInitially: true })
    const proposal: Record<string, any> = topicProposal()
    proposal.source_ids = ['UNREAD-GUIDE']
    proposal.value.subtopics[0].source_ids = ['UNREAD-GUIDE']
    const user = await startDraftModal(server, proposal)
    const card = await screen.findByTestId('subject-draft-proposal-card')
    const proposalId = card.getAttribute('data-proposal-id')!
    server.citationGate = {
      sourceId: 'UNREAD-GUIDE',
      origins: [`proposal:${proposalId}`, 'subtopic:python-prep.core.iterators'],
      replacements: [pythonDocsReplacement()],
    }

    await user.click(within(card).getByRole('button', { name: /accept topic/i }))
    const radio = await screen.findByRole('radio', {
      name: /Use Python Docs \(PY-DOCS\) as replacement for UNREAD-GUIDE/i,
    })
    await user.click(radio)
    expect(server.requests.filter((r) => r.method === 'POST' && r.path.endsWith('/accept'))).toHaveLength(
      1,
    )
    await user.click(within(card).getByRole('button', { name: /accept topic/i }))
    await waitFor(() => expect(card).toHaveAttribute('data-proposal-status', 'accepted'))
    expect(within(card).queryByRole('button', { name: /accept topic/i })).not.toBeInTheDocument()
    const accepted = server.requests
      .filter((r) => r.method === 'POST' && r.path.endsWith('/accept'))
      .at(-1)
    expect(accepted?.body.value.subtopics[0].source_ids).toEqual(['PY-DOCS'])
    expect(accepted?.body.source_ids).toEqual(['PY-DOCS'])
    expect(JSON.stringify(accepted?.body)).not.toContain('UNREAD-GUIDE')
    expect(server.state?.proposals[0]?.status).toBe('accepted')
  })

  it('renders accepted proposal provenance using effective citation ids instead of superseded originals', () => {
    const doc = initialDoc()
    doc.sources = [
      {
        id: 'PY-DOCS',
        title: 'Python Docs',
        url: 'https://docs.python.org/3/',
        read: true,
      },
      {
        id: 'UNREAD-GUIDE',
        title: 'Unread Guide',
        url: 'https://unread.example.test/guide',
        read: false,
      },
    ]
    const state: SubjectDraftState = {
      id: 'draft-1',
      draft_id: 'draft-1',
      thread_id: 'draft-1',
      status: 'draft',
      revision: 1,
      draft: doc,
      subject: doc.subject,
      topics: [],
      sources: doc.sources,
      proposals: [],
      pending_proposals: [],
      latest_proposal: null,
      messages: [],
      conversation: [],
      grounding_ready: true,
      read_sources: [
        {
          source_id: 'PY-DOCS',
          id: 'PY-DOCS',
          title: 'Python Docs',
          url: 'https://docs.python.org/3/',
          excerpt: 'Python implements iteration with the iterator protocol.',
        },
      ],
      search_errors: [],
    }
    render(
      <ProposalCard
        proposal={{
          id: 'prop-1',
          draft_id: 'draft-1',
          base_revision: 1,
          section: 'goal',
          field_key: 'subject.goal',
          value: goalProposal().value,
          summary: 'Set goal',
          rationale: '',
          source_ids: ['UNREAD-GUIDE'],
          reviewed_source_ids: ['PY-DOCS'],
          effective_source_ids: ['PY-DOCS'],
          status: 'accepted',
          stale_reason: null,
          needs_review: false,
          review_reason: null,
          accepted_value: goalProposal().value,
          user_value: null,
          created_at: '2026-01-01T00:00:00Z',
          resolved_at: '2026-01-01T00:00:00Z',
        }}
        draft={state}
        busy={false}
        editedValue={goalProposal().value}
        onEditValue={() => {}}
        onAccept={() => {}}
        onDecline={() => {}}
        onRegenerate={() => {}}
      />,
    )
    const sources = screen.getByTestId('subject-draft-proposal-sources')
    expect(sources).toHaveTextContent('Python Docs')
    expect(sources).toHaveTextContent('PY-DOCS')
    expect(sources).not.toHaveTextContent('UNREAD-GUIDE')
  })

})

describe('Spec 08 #87 Mission in Subject Builder', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    window.localStorage.clear()
    window.location.hash = '#/'
  })

  it('edits Mission fields in Builder goal card and proposal confirmation', async () => {
    const user = userEvent.setup()
    const server = createDraftServer({ groundedInitially: true })
    server.scriptedProposals = [
      goalProposal({
        value: {
          why: 'Backend interviews',
          purpose: 'Backend interviews',
          success_looks_like: ['Explain Python iterators'],
          constraints: ['Study in the evening'],
          out_of_scope: ['Async runtime internals'],
          urgency: 'high',
          target_depth: 'deep',
          target_date: null,
          coaching_profile: '',
        },
      }),
    ]
    vi.stubGlobal('fetch', server.fetch)

    render(<SubjectCreatorModal open onOpenChange={() => {}} onCreated={() => {}} />)
    await launchNewDraft(user, 'Learn Python for backend work')

    const proposalCard = await screen.findByTestId('subject-draft-proposal-card')
    expect(within(proposalCard).getByLabelText('Proposed Success looks like')).toHaveValue(
      'Explain Python iterators',
    )
    expect(within(proposalCard).getByLabelText('Proposed Constraints')).toHaveValue(
      'Study in the evening',
    )
    expect(within(proposalCard).getByLabelText('Proposed Out of scope')).toHaveValue(
      'Async runtime internals',
    )

    const successInput = within(proposalCard).getByLabelText('Proposed Success looks like')
    await user.clear(successInput)
    await user.type(successInput, 'Explain iterators{enter}Explain generators')
    expect(
      within(proposalCard).getByLabelText('Proposed Out of scope'),
    ).toHaveValue('Async runtime internals')

    await user.click(within(proposalCard).getByRole('button', { name: /accept proposal/i }))
    await waitFor(() => {
      const accepted = server.requests.find((r) => r.path.endsWith('/accept'))
      expect(accepted?.body.value.success_looks_like).toEqual([
        'Explain iterators',
        'Explain generators',
      ])
    })
    const sidebar = draftSidebar()
    await waitFor(() => {
      const goalCard = within(sidebar).getByTestId('d1-goal-card')
      expect(goalCard).toHaveTextContent('Backend interviews')
      expect(goalCard).toHaveTextContent('Explain iterators')
      expect(goalCard).toHaveTextContent('Explain generators')
      expect(goalCard).toHaveTextContent('Study in the evening')
      expect(goalCard).toHaveTextContent('Async runtime internals')
    })

    // Direct Builder Mission edits are saved into the draft and preserve legacy fields.
    await openD1CardEdit(user, 'Edit Goal')
    const goalCard = within(sidebar).getByTestId('d1-goal-card')
    const whyInput = within(goalCard).getByLabelText('Goal purpose')
    await user.clear(whyInput)
    await user.type(whyInput, 'Staff backend interviews')
    const cardSuccess = within(goalCard).getByLabelText('Success looks like')
    await user.clear(cardSuccess)
    await user.type(cardSuccess, 'Explain iterators{enter}Write generator pipelines')
    const cardConstraints = within(goalCard).getByLabelText('Constraints')
    await user.clear(cardConstraints)
    await user.type(cardConstraints, 'Weekday mornings')
    const cardOutOfScope = within(goalCard).getByLabelText('Out of scope')
    await user.clear(cardOutOfScope)
    await user.type(cardOutOfScope, 'Low-level CPython internals')
    await saveD1CardEdit(user)
    await waitFor(() => {
      const patches = server.requests.filter((r) => r.method === 'PATCH')
      expect(patches.length).toBeGreaterThan(0)
      const goal = patches.at(-1)?.body.draft.subject.goal
      expect(goal.why).toBe('Staff backend interviews')
      expect(goal.purpose).toBe('Staff backend interviews')
      expect(goal.success_looks_like).toEqual([
        'Explain iterators',
        'Write generator pipelines',
      ])
      expect(goal.constraints).toEqual(['Weekday mornings'])
      expect(goal.out_of_scope).toEqual(['Low-level CPython internals'])
      expect(goal.urgency).toBe('high')
      expect(goal.target_depth).toBe('deep')
    })
    await waitFor(() => {
      expect(within(sidebar).getByTestId('d1-goal-card')).toHaveTextContent(
        'Write generator pipelines',
      )
    })
  })

  it('accepts Mission proposal edits with blank lines, keeps extension keys, and hides mirrored Purpose rows', async () => {
    const user = userEvent.setup()
    const server = createDraftServer({ groundedInitially: true })
    server.scriptedProposals = [
      goalProposal({
        value: {
          why: 'Backend interviews',
          purpose: 'Backend interviews',
          success_looks_like: ['Explain Python iterators'],
          constraints: ['Study in the evening'],
          out_of_scope: ['Async runtime internals'],
          urgency: 'high',
          target_depth: 'deep',
          target_date: null,
          coaching_profile: '',
          custom_key: 'keep',
        },
      }),
    ]
    vi.stubGlobal('fetch', server.fetch)

    render(<SubjectCreatorModal open onOpenChange={() => {}} onCreated={() => {}} />)
    await launchNewDraft(user, 'Learn Python for backend work')

    const proposalCard = await screen.findByTestId('subject-draft-proposal-card')
    const successInput = within(proposalCard).getByLabelText('Proposed Success looks like')
    await user.clear(successInput)
    await user.type(
      successInput,
      'Explain iterators{enter}{enter}Explain generators{enter}',
    )
    expect(successInput).toHaveValue('Explain iterators\n\nExplain generators\n')

    await waitFor(() => {
      const edit = server.requests.find((r) => r.path.endsWith('/edit'))
      expect(edit?.body.value.success_looks_like).toEqual([
        'Explain iterators',
        'Explain generators',
      ])
      expect(edit?.body.value.custom_key).toBe('keep')
    })
    expect(successInput).toHaveValue('Explain iterators\n\nExplain generators\n')

    await user.click(within(proposalCard).getByRole('button', { name: /accept proposal/i }))
    await waitFor(() => {
      const accepted = server.requests.find((r) => r.path.endsWith('/accept'))
      expect(accepted?.body.value.success_looks_like).toEqual([
        'Explain iterators',
        'Explain generators',
      ])
      expect(accepted?.body.value.custom_key).toBe('keep')
    })

    const acceptedCard = await findProposalCardWithStatus('accepted')
    const finalRow = within(acceptedCard).getByTestId('subject-draft-proposal-final')
    expect(within(finalRow).getAllByText('Why')).toHaveLength(1)
    expect(within(finalRow).queryByText('Purpose')).not.toBeInTheDocument()
    expect(finalRow).toHaveTextContent('Explain iterators')
    expect(finalRow).toHaveTextContent('Explain generators')
    expect(server.state?.draft.subject.goal).toMatchObject({ custom_key: 'keep' })
  })
})
