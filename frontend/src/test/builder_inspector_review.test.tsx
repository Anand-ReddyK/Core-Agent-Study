import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SubjectBuilderPage } from '../features/subjects/SubjectBuilderPage'
import { SubjectEditPage } from '../features/subjects/SubjectEditPage'
import type { SubjectResponse } from '../api/types'
import type {
  BuilderDebugEvent,
  BuilderDebugPrompt,
  BuilderDebugRunDetail,
  BuilderDebugRunSummary,
  BuilderDebugUsageCall,
  BuilderDebugUsageReport,
  SubjectDraftDocument,
  SubjectDraftMessage,
  SubjectDraftProposal,
  SubjectDraftState,
  SubjectEditState,
  UsageAggregate,
  UsageGroupOut,
} from '../api/runtimeTypes'
import { createControlledSseResponse, sseEvent } from './mockRuntimeApi'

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
  milestones: [],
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
      milestones: [{ id: 'base', label: 'Base', description: '', default_level: 1.5 }],
    },
    topics: [],
    sources: [],
  }
}

function makeProposal(draftId: string): SubjectDraftProposal {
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
    summary: 'Set a concrete Subject Goal.',
    rationale: 'Learner said backend interviews.',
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

function draftMessage(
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

function makeDraftState(): SubjectDraftState {
  const doc = draftDoc()
  const proposal = makeProposal('draft-1')
  const messages = [
    draftMessage('draft-1', 'msg-u-0', 'user', 'Learn Python for backend work', 0),
    draftMessage('draft-1', 'msg-a-1', 'assistant', 'Great starting point.', 1, proposal.id),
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
  }
}

function makeEditState(): SubjectEditState {
  const doc = draftDoc()
  doc.subject.id = 'algo'
  doc.subject.title = 'Algorithms'
  const proposal = makeProposal('edit-1')
  const messages = [
    draftMessage('edit-1', 'edit-u-0', 'user', 'Change the subject goal.', 0),
    draftMessage('edit-1', 'edit-a-1', 'assistant', 'Here is my proposed change.', 1, proposal.id),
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
  }
}

function agg(overrides: Partial<UsageAggregate> = {}): UsageAggregate {
  return {
    call_count: 0,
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

function fullAgg(input: number, output: number, cached: number, calls = 1): UsageAggregate {
  const total = input + output
  const cachePercent =
    input > 0 ? Math.round((cached / input) * 1000) / 10 : null
  return agg({
    call_count: calls,
    input_tokens: input,
    output_tokens: output,
    cached_input_tokens: cached,
    total_tokens: total,
    input_complete: true,
    output_complete: true,
    cached_input_complete: true,
    total_complete: true,
    cache_read_percent: cachePercent,
  })
}

interface UsageEntry {
  id: number
  runId: string
  attempt: number
  input: number
  output: number
  cached: number
  recordId?: string
  mode?: 'create' | 'edit'
  providerId?: string
  modelId?: string
}

function makeUsageReport(
  mode: 'create' | 'edit',
  recordId: string,
  entries: UsageEntry[],
): BuilderDebugUsageReport {
  const calls: BuilderDebugUsageCall[] = entries.map((entry) => ({
    ...fullAgg(entry.input, entry.output, entry.cached),
    id: entry.id,
    session_id: null,
    turn_id: null,
    provider_id: entry.providerId ?? 'openai',
    model_id: entry.modelId ?? 'gpt-4o-mini',
    role: 'builder',
    kind: 'foreground',
    created_at: `2026-01-01T00:00:0${entry.id}Z`,
    builder_run_id: entry.runId,
    builder_record_id: entry.recordId ?? recordId,
    builder_mode: entry.mode ?? mode,
    builder_attempt: entry.attempt,
  }))
  const totalInput = entries.reduce((sum, entry) => sum + entry.input, 0)
  const totalOutput = entries.reduce((sum, entry) => sum + entry.output, 0)
  const totalCached = entries.reduce((sum, entry) => sum + entry.cached, 0)
  const totals = fullAgg(totalInput, totalOutput, totalCached, entries.length)
  const groups: UsageGroupOut[] = entries.length
    ? [
        {
          provider_id: 'openai',
          model_id: 'gpt-4o-mini',
          role: 'builder',
          kind: 'foreground',
          ...totals,
        },
      ]
    : []
  const byRun: NonNullable<BuilderDebugUsageReport['by_run']> = {}
  for (const entry of entries) {
    const existing = byRun[entry.runId]
    if (!existing) {
      byRun[entry.runId] = {
        ...fullAgg(entry.input, entry.output, entry.cached, 1),
        calls: [calls.find((call) => call.id === entry.id)!],
        run_ids: [entry.runId],
        record_ids: [entry.recordId ?? recordId],
        attempts: [entry.attempt],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        mode: entry.mode ?? mode,
      }
    }
  }
  return {
    calls,
    groups,
    totals,
    by_run: byRun,
    by_record: {
      [recordId]: {
        ...totals,
        calls,
        run_ids: Object.keys(byRun),
        record_ids: [recordId],
        attempts: entries.map((entry) => entry.attempt),
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        mode,
      },
    },
    by_attempt: {},
  }
}

function emptyUsageReport(): BuilderDebugUsageReport {
  return {
    calls: [],
    groups: [],
    totals: agg({ call_count: 0 }),
    by_run: {},
    by_record: {},
    by_attempt: {},
  }
}

function debugRunSummary(overrides: Partial<BuilderDebugRunSummary> = {}): BuilderDebugRunSummary {
  return {
    run_id: 'brun-create-old',
    record_id: 'draft-1',
    mode: 'create',
    subject_id: null,
    action: 'message',
    status: 'completed',
    started_at: '2026-01-01T00:00:00Z',
    finished_at: '2026-01-01T00:00:01Z',
    duration_ms: 1000,
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    debug_captured: true,
    event_count: 2,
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
    run_id: 'brun-create-old',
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

function debugPrompt(
  promptMarker: string,
  overrides: Partial<BuilderDebugPrompt> = {},
): BuilderDebugPrompt {
  return {
    event_id: 'ev-llm-1',
    seq: 3,
    status: 'ok',
    duration_ms: 100,
    attempt: 1,
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    messages: [
      { role: 'system', content: promptMarker },
      { role: 'user', content: '{"learner_message":"Prompt from run detail"}' },
    ],
    payload_captured: true,
    payload_unavailable_reason: null,
    truncated: false,
    truncated_fields: [],
    raw_text: '{}',
    reasoning: null,
    retry_decision: null,
    validation_errors: [],
    usage: {},
    ...overrides,
  }
}

function validationEvent(
  runId: string,
  marker: string,
  seq = 4,
): BuilderDebugEvent {
  return debugEvent({
    id: `${runId}-validation`,
    run_id: runId,
    seq,
    kind: 'validation',
    name: 'Proposal validation',
    status: 'error',
    input: { attempt: 1, has_proposal: true },
    action: { decision: 'invalid', retry_decision: 'accept' },
    output: {
      attempt: 1,
      valid: false,
      errors: [
        { code: 'VALIDATION_CODE', field: 'proposal.value', message: marker },
      ],
    },
    metadata: { check: 'proposal_validation', outcome: 'invalid', attempt: 1 },
  })
}

function makeRunDetail(options: {
  runId: string
  mode?: 'create' | 'edit'
  recordId?: string
  status?: BuilderDebugRunSummary['status']
  promptMarker?: string
  validationMarker?: string
  usage?: BuilderDebugUsageReport
  events?: BuilderDebugEvent[]
}): BuilderDebugRunDetail {
  const mode = options.mode ?? 'create'
  const recordId = options.recordId ?? (mode === 'edit' ? 'edit-1' : 'draft-1')
  const run = debugRunSummary({
    run_id: options.runId,
    mode,
    record_id: recordId,
    status: options.status ?? 'completed',
  })
  const events =
    options.events ??
    [
      debugEvent({
        id: `${options.runId}-user`,
        run_id: options.runId,
        seq: 1,
        kind: 'user_message',
        name: 'send',
        input: { message: 'Run message' },
        action: { action: 'send' },
        metadata: { mode, record_id: recordId, action: 'send' },
      }),
      debugEvent({
        id: `${options.runId}-end`,
        run_id: options.runId,
        seq: 2,
        kind: 'run_end',
        name: 'Run ended',
        output: { status: 'completed' },
        metadata: { status: 'completed' },
      }),
    ]
  return {
    run,
    events,
    usage:
      options.usage ??
      makeUsageReport(mode, recordId, [
        {
          id: 1,
          runId: options.runId,
          attempt: 1,
          input: 120,
          output: 24,
          cached: 30,
        },
      ]),
    prompts: options.promptMarker ? [debugPrompt(options.promptMarker)] : [],
    validation: options.validationMarker
      ? [validationEvent(options.runId, options.validationMarker)]
      : [],
  }
}

interface InspectorServerOptions {
  draft?: SubjectDraftState | null
  edit?: SubjectEditState | null
  debugRuns?: BuilderDebugRunSummary[]
  debugDetails?: Record<string, BuilderDebugRunDetail>
  debugUsage?: BuilderDebugUsageReport
}

function createInspectorServer(options: InspectorServerOptions = {}) {
  const server = {
    draft: options.draft ?? null,
    edit: options.edit ?? null,
    debugRuns: options.debugRuns ?? [],
    debugDetails: options.debugDetails ?? {},
    debugUsage: options.debugUsage ?? emptyUsageReport(),
    requests: [] as Array<{ method: string; path: string }>,
    fetch: async (_input: RequestInfo | URL, _init?: RequestInit): Promise<Response> =>
      json({ detail: 'Not found' }, 404),
  }

  const ownership = (resource: string, requestedId: string): boolean => {
    const ownedId = resource === 'drafts' ? server.draft?.draft_id : server.edit?.draft_id
    return Boolean(ownedId && requestedId === ownedId)
  }

  server.fetch = async (input, init) => {
    const rawUrl =
      typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
    const parsed = new URL(rawUrl, 'http://localhost')
    const method = (init?.method || 'GET').toUpperCase()
    server.requests.push({ method, path: parsed.pathname })

    if (parsed.pathname === '/api/subject-drafts/draft-1' && method === 'GET') {
      if (!server.draft) return json({ detail: 'Not found' }, 404)
      return json(server.draft)
    }
    if (parsed.pathname === '/api/subject-edits/edit-1' && method === 'GET') {
      if (!server.edit) return json({ detail: 'Not found' }, 404)
      return json(server.edit)
    }
    const debugListMatch = parsed.pathname.match(
      /^\/api\/subject-(drafts|edits)\/([^/]+)\/debug$/,
    )
    if (debugListMatch && method === 'GET') {
      const [, resource, requestedId] = debugListMatch
      if (!ownership(resource, decodeURIComponent(requestedId))) {
        return json({ detail: 'Not found' }, 404)
      }
      return json({
        runs: server.debugRuns,
        latest_run_id: server.debugRuns.at(-1)?.run_id ?? null,
      })
    }
    const debugUsageMatch = parsed.pathname.match(
      /^\/api\/subject-(drafts|edits)\/([^/]+)\/debug\/usage$/,
    )
    if (debugUsageMatch && method === 'GET') {
      const [, resource, requestedId] = debugUsageMatch
      if (!ownership(resource, decodeURIComponent(requestedId))) {
        return json({ detail: 'Not found' }, 404)
      }
      return json(server.debugUsage)
    }
    const debugRunMatch = parsed.pathname.match(
      /^\/api\/subject-(drafts|edits)\/([^/]+)\/debug\/runs\/([^/]+)$/,
    )
    if (debugRunMatch && method === 'GET') {
      const [, resource, requestedId, runId] = debugRunMatch
      if (!ownership(resource, decodeURIComponent(requestedId))) {
        return json({ detail: 'Not found' }, 404)
      }
      const detail = server.debugDetails[decodeURIComponent(runId)]
      if (!detail) return json({ detail: 'Not found' }, 404)
      return json(detail)
    }
    return json({ detail: 'Not found' }, 404)
  }

  return server
}

function renderCreateBuilderPage(server: ReturnType<typeof createInspectorServer>) {
  vi.stubGlobal('fetch', server.fetch)
  const user = userEvent.setup()
  render(
    <SubjectBuilderPage
      draftId="draft-1"
      debugMode
      onLeave={() => {}}
      onCreated={() => {}}
    />,
  )
  return user
}

function renderEditBuilderPage(server: ReturnType<typeof createInspectorServer>) {
  vi.stubGlobal('fetch', server.fetch)
  const user = userEvent.setup()
  render(
    <SubjectEditPage
      subject={SUBJECT}
      editId="edit-1"
      debugMode
      onLeave={() => {}}
      onSubjectUpdated={() => {}}
      onRefreshWorkspace={async () => {}}
    />,
  )
  return user
}

type ControlledStream = ReturnType<typeof createControlledSseResponse>

function interceptMessageStream(
  server: ReturnType<typeof createInspectorServer>,
  path: string,
): ControlledStream[] {
  const baseFetch = server.fetch
  const streams: ControlledStream[] = []
  server.fetch = async (input, init) => {
    const rawUrl =
      typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
    const parsed = new URL(rawUrl, 'http://localhost')
    const method = (init?.method || 'GET').toUpperCase()
    if (parsed.pathname === path && method === 'POST') {
      const stream = createControlledSseResponse(init?.signal ?? undefined)
      streams.push(stream)
      return stream.response
    }
    return baseFetch(input, init)
  }
  vi.stubGlobal('fetch', server.fetch)
  return streams
}

describe('Builder inspector review fixes', () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
    localStorage.clear()
  })

  it('shows selected-run and all-runs usage totals for create mode', async () => {
    const oldDetail = makeRunDetail({
      runId: 'brun-create-old',
      promptMarker: 'OLD_PROMPT_MARKER',
      usage: makeUsageReport('create', 'draft-1', [
        { id: 1, runId: 'brun-create-old', attempt: 1, input: 100, output: 10, cached: 0 },
      ]),
    })
    const newDetail = makeRunDetail({
      runId: 'brun-create-new',
      promptMarker: 'NEW_PROMPT_MARKER',
      usage: makeUsageReport('create', 'draft-1', [
        { id: 2, runId: 'brun-create-new', attempt: 1, input: 120, output: 24, cached: 30 },
      ]),
    })
    const recordUsage = makeUsageReport('create', 'draft-1', [
      { id: 1, runId: 'brun-create-old', attempt: 1, input: 100, output: 10, cached: 0 },
      { id: 2, runId: 'brun-create-new', attempt: 1, input: 120, output: 24, cached: 30 },
    ])
    const server = createInspectorServer({
      draft: makeDraftState(),
      debugRuns: [oldDetail.run, newDetail.run],
      debugDetails: {
        [oldDetail.run.run_id]: oldDetail,
        [newDetail.run.run_id]: newDetail,
      },
      debugUsage: recordUsage,
    })
    const user = renderCreateBuilderPage(server)

    await screen.findByText('Great starting point.')
    await user.click(
      await screen.findByRole('button', { name: 'Open builder debug inspector' }),
    )
    const inspector = await screen.findByTestId('builder-debug-inspector')
    const runSelect = await within(inspector).findByLabelText('Select builder run')
    await waitFor(() => expect(runSelect).toHaveValue('brun-create-new'))
    await user.click(within(inspector).getByRole('tab', { name: 'Usage' }))

    await waitFor(() =>
      expect(within(inspector).getByTestId('usage-metric-calls')).toHaveTextContent('1'),
    )
    expect(within(inspector).getByTestId('usage-metric-input')).toHaveTextContent('120')
    expect(within(inspector).getByTestId('usage-metric-total')).toHaveTextContent('144')
    const selectedScope = within(inspector).getByTestId('builder-usage-scope')
    expect(selectedScope).toHaveTextContent('draft draft-1')
    expect(selectedScope).toHaveTextContent('run brun-create-new')

    await user.click(within(inspector).getByRole('button', { name: 'All runs' }))
    await waitFor(() =>
      expect(within(inspector).getByTestId('usage-metric-calls')).toHaveTextContent('2'),
    )
    expect(within(inspector).getByTestId('usage-metric-input')).toHaveTextContent('220')
    expect(within(inspector).getByTestId('usage-metric-output')).toHaveTextContent('34')
    expect(within(inspector).getByTestId('usage-metric-cached')).toHaveTextContent('30')
    expect(within(inspector).getByTestId('usage-metric-total')).toHaveTextContent('254')
    const allScope = within(inspector).getByTestId('builder-usage-scope')
    expect(allScope).toHaveTextContent('draft draft-1')
    expect(allScope).toHaveTextContent(/all runs/i)
    expect(
      server.requests.some(
        (request) =>
          request.method === 'GET' && request.path === '/api/subject-drafts/draft-1/debug/usage',
      ),
    ).toBe(true)
    const callLog = within(inspector).getByTestId('usage-call-log')
    expect(callLog).toHaveTextContent('Call log (2)')
    await user.click(within(callLog).getByText('Call log (2)'))
    expect(callLog).toHaveTextContent('Run brun-create-old')
    expect(callLog).toHaveTextContent('Run brun-create-new')

    await user.click(within(inspector).getByRole('button', { name: 'Selected run' }))
    await waitFor(() =>
      expect(within(inspector).getByTestId('usage-metric-calls')).toHaveTextContent('1'),
    )
    expect(within(inspector).getByTestId('usage-metric-input')).toHaveTextContent('120')
  })

  it('shows selected-run and all-runs usage totals for edit mode', async () => {
    const oldDetail = makeRunDetail({
      runId: 'brun-edit-old',
      mode: 'edit',
      promptMarker: 'EDIT_OLD_PROMPT_MARKER',
      usage: makeUsageReport('edit', 'edit-1', [
        { id: 1, runId: 'brun-edit-old', attempt: 1, input: 70, output: 7, cached: 0 },
      ]),
    })
    const newDetail = makeRunDetail({
      runId: 'brun-edit-new',
      mode: 'edit',
      promptMarker: 'EDIT_NEW_PROMPT_MARKER',
      usage: makeUsageReport('edit', 'edit-1', [
        { id: 2, runId: 'brun-edit-new', attempt: 1, input: 90, output: 9, cached: 9 },
      ]),
    })
    const server = createInspectorServer({
      edit: makeEditState(),
      debugRuns: [oldDetail.run, newDetail.run],
      debugDetails: {
        [oldDetail.run.run_id]: oldDetail,
        [newDetail.run.run_id]: newDetail,
      },
      debugUsage: makeUsageReport('edit', 'edit-1', [
        { id: 1, runId: 'brun-edit-old', attempt: 1, input: 70, output: 7, cached: 0 },
        { id: 2, runId: 'brun-edit-new', attempt: 1, input: 90, output: 9, cached: 9 },
      ]),
    })
    const user = renderEditBuilderPage(server)

    await screen.findByRole('heading', { name: /edit ai builder/i })
    await user.click(
      await screen.findByRole('button', { name: 'Open builder debug inspector' }),
    )
    const inspector = await screen.findByTestId('builder-debug-inspector')
    const runSelect = await within(inspector).findByLabelText('Select builder run')
    await waitFor(() => expect(runSelect).toHaveValue('brun-edit-new'))
    await user.click(within(inspector).getByRole('tab', { name: 'Usage' }))
    await waitFor(() =>
      expect(within(inspector).getByTestId('usage-metric-calls')).toHaveTextContent('1'),
    )
    expect(within(inspector).getByTestId('usage-metric-input')).toHaveTextContent('90')
    expect(within(inspector).getByTestId('builder-usage-scope')).toHaveTextContent(
      'edit edit-1',
    )
    expect(within(inspector).getByTestId('builder-usage-scope')).toHaveTextContent(
      'run brun-edit-new',
    )

    await user.click(within(inspector).getByRole('button', { name: 'All runs' }))
    await waitFor(() =>
      expect(within(inspector).getByTestId('usage-metric-calls')).toHaveTextContent('2'),
    )
    expect(within(inspector).getByTestId('usage-metric-input')).toHaveTextContent('160')
    expect(within(inspector).getByTestId('usage-metric-output')).toHaveTextContent('16')
    expect(within(inspector).getByTestId('usage-metric-cached')).toHaveTextContent('9')
    expect(within(inspector).getByTestId('usage-metric-total')).toHaveTextContent('176')
    const scope = within(inspector).getByTestId('builder-usage-scope')
    expect(scope).toHaveTextContent('edit edit-1')
    expect(scope).toHaveTextContent(/all runs/i)
    expect(
      server.requests.some(
        (request) =>
          request.method === 'GET' && request.path === '/api/subject-edits/edit-1/debug/usage',
      ),
    ).toBe(true)
    expect(
      server.requests.some((request) =>
        request.path.includes('/api/subject-drafts/edit-1/debug'),
      ),
    ).toBe(false)
  })

  it('refreshes live run prompt, usage, and validation detail when the run ends', async () => {
    const oldDetail = makeRunDetail({
      runId: 'brun-create-old',
      promptMarker: 'OLD_PROMPT_MARKER',
      usage: makeUsageReport('create', 'draft-1', [
        { id: 1, runId: 'brun-create-old', attempt: 1, input: 100, output: 10, cached: 0 },
      ]),
    })
    const server = createInspectorServer({
      draft: makeDraftState(),
      debugRuns: [oldDetail.run],
      debugDetails: { [oldDetail.run.run_id]: oldDetail },
      debugUsage: makeUsageReport('create', 'draft-1', [
        { id: 1, runId: 'brun-create-old', attempt: 1, input: 100, output: 10, cached: 0 },
      ]),
    })
    const streams = interceptMessageStream(server, '/api/subject-drafts/draft-1/messages')
    const user = userEvent.setup()
    render(
      <SubjectBuilderPage
        draftId="draft-1"
        debugMode
        onLeave={() => {}}
        onCreated={() => {}}
      />,
    )

    await screen.findByText('Great starting point.')
    await user.type(await screen.findByLabelText('Message Subject Builder'), 'Live debug turn')
    await user.click(await screen.findByRole('button', { name: 'Send message' }))
    await waitFor(() => expect(streams).toHaveLength(1))
    const stream = streams[0]

    await user.click(
      await screen.findByRole('button', { name: 'Open builder debug inspector' }),
    )
    const inspector = await screen.findByTestId('builder-debug-inspector')
    const runSelect = await within(inspector).findByLabelText('Select builder run')
    await waitFor(() => expect(runSelect).toHaveValue('brun-create-old'))

    const liveRunId = 'brun-create-live'
    const liveUser = debugEvent({
      id: 'live-user',
      run_id: liveRunId,
      seq: 1,
      kind: 'user_message',
      name: 'send',
      ts: '2026-01-01T00:01:00Z',
      input: { message: 'Live debug turn', provider_id: 'openai', model_id: 'gpt-4o-mini' },
      action: { action: 'send', provider_id: 'openai', model_id: 'gpt-4o-mini' },
      metadata: {
        mode: 'create',
        record_id: 'draft-1',
        action: 'send',
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
      },
    })
    await act(async () => {
      stream.push(sseEvent('debug', liveUser))
    })
    await waitFor(() => expect(runSelect).toHaveValue(liveRunId))

    // All-runs usage starts with only the old run's usage.
    await user.click(within(inspector).getByRole('tab', { name: 'Usage' }))
    await user.click(within(inspector).getByRole('button', { name: 'All runs' }))
    await waitFor(() =>
      expect(within(inspector).getByTestId('usage-metric-calls')).toHaveTextContent('1'),
    )

    const completedDetail = makeRunDetail({
      runId: liveRunId,
      promptMarker: 'LIVE_PROMPT_AFTER_END',
      validationMarker: 'LIVE_VALIDATION_AFTER_END',
      usage: makeUsageReport('create', 'draft-1', [
        { id: 2, runId: liveRunId, attempt: 1, input: 120, output: 24, cached: 30 },
      ]),
    })
    server.debugRuns = [oldDetail.run, completedDetail.run]
    server.debugDetails = {
      ...server.debugDetails,
      [liveRunId]: completedDetail,
    }
    server.debugUsage = makeUsageReport('create', 'draft-1', [
      { id: 1, runId: 'brun-create-old', attempt: 1, input: 100, output: 10, cached: 0 },
      { id: 2, runId: liveRunId, attempt: 1, input: 120, output: 24, cached: 30 },
    ])
    const liveEnd = debugEvent({
      id: 'live-end',
      run_id: liveRunId,
      seq: 2,
      kind: 'run_end',
      name: 'Run ended',
      ts: '2026-01-01T00:01:02Z',
      duration_ms: 800,
      input: { run_id: liveRunId, record_id: 'draft-1', mode: 'create', subject_id: null },
      action: { status: 'completed', aborted: false, interrupted: false },
      output: { status: 'completed', duration_ms: 800, event_count: 2 },
      metadata: { status: 'completed', aborted: false, interrupted: false },
    })
    await act(async () => {
      stream.push(sseEvent('debug', liveEnd))
      stream.push(sseEvent('token', { text: 'Live reply.', thread_id: 'draft-1' }))
      stream.push(
        sseEvent('final', {
          ...server.draft,
          assistant_message: 'Live reply.',
          proposal: null,
        }),
      )
      stream.push(
        sseEvent('done', {
          thread_id: 'draft-1',
          draft_id: 'draft-1',
          interrupted: false,
          aborted: false,
          created_subject_id: null,
        }),
      )
      stream.close()
    })

    // Usage refreshes at run end while the live run remains selected.
    await waitFor(() =>
      expect(within(inspector).getByTestId('usage-metric-calls')).toHaveTextContent('2'),
    )
    expect(within(inspector).getByTestId('usage-metric-input')).toHaveTextContent('220')
    expect(within(inspector).getByTestId('usage-metric-total')).toHaveTextContent('254')
    expect(runSelect).toHaveValue(liveRunId)

    await user.click(within(inspector).getByRole('tab', { name: 'Prompt' }))
    expect(
      await within(inspector).findByTestId('builder-prompt-section-system-rules'),
    ).toHaveTextContent('LIVE_PROMPT_AFTER_END')

    await user.click(within(inspector).getByRole('tab', { name: 'Validation' }))
    await waitFor(() =>
      expect(
        within(inspector).getAllByTestId('builder-validation-card').length,
      ).toBeGreaterThan(0),
    )
    expect(within(inspector).getByTestId('builder-validation-card')).toHaveTextContent(
      'LIVE_VALIDATION_AFTER_END',
    )
  })

  it('refreshes selected detail and all-runs usage at run end without clobbering older manual selection', async () => {
    const olderA = makeRunDetail({
      runId: 'brun-create-older-a',
      promptMarker: 'OLDER_A_PROMPT_MARKER',
      usage: makeUsageReport('create', 'draft-1', [
        { id: 1, runId: 'brun-create-older-a', attempt: 1, input: 50, output: 5, cached: 0 },
      ]),
    })
    const olderB = makeRunDetail({
      runId: 'brun-create-older-b',
      promptMarker: 'OLDER_B_PROMPT_MARKER',
      usage: makeUsageReport('create', 'draft-1', [
        { id: 2, runId: 'brun-create-older-b', attempt: 1, input: 60, output: 6, cached: 0 },
      ]),
    })
    const server = createInspectorServer({
      draft: makeDraftState(),
      debugRuns: [olderA.run, olderB.run],
      debugDetails: {
        [olderA.run.run_id]: olderA,
        [olderB.run.run_id]: olderB,
      },
      debugUsage: makeUsageReport('create', 'draft-1', [
        { id: 1, runId: 'brun-create-older-a', attempt: 1, input: 50, output: 5, cached: 0 },
        { id: 2, runId: 'brun-create-older-b', attempt: 1, input: 60, output: 6, cached: 0 },
      ]),
    })
    const streams = interceptMessageStream(server, '/api/subject-drafts/draft-1/messages')
    const user = userEvent.setup()
    render(
      <SubjectBuilderPage
        draftId="draft-1"
        debugMode
        onLeave={() => {}}
        onCreated={() => {}}
      />,
    )

    await screen.findByText('Great starting point.')
    await user.type(await screen.findByLabelText('Message Subject Builder'), 'Second live turn')
    await user.click(await screen.findByRole('button', { name: 'Send message' }))
    await waitFor(() => expect(streams).toHaveLength(1))
    const stream = streams[0]

    await user.click(
      await screen.findByRole('button', { name: 'Open builder debug inspector' }),
    )
    const inspector = await screen.findByTestId('builder-debug-inspector')
    const runSelect = await within(inspector).findByLabelText('Select builder run')
    await waitFor(() => expect(runSelect).toHaveValue('brun-create-older-b'))
    await user.selectOptions(runSelect, 'brun-create-older-a')
    await waitFor(() =>
      expect(
        within(inspector).getByTestId('builder-prompt-section-system-rules'),
      ).toHaveTextContent('OLDER_A_PROMPT_MARKER'),
    )
    await user.click(within(inspector).getByRole('tab', { name: 'Usage' }))
    await user.click(within(inspector).getByRole('button', { name: 'All runs' }))
    await waitFor(() =>
      expect(within(inspector).getByTestId('usage-metric-calls')).toHaveTextContent('2'),
    )

    const liveRunId = 'brun-create-live-2'
    const liveUser = debugEvent({
      id: 'live2-user',
      run_id: liveRunId,
      seq: 1,
      kind: 'user_message',
      name: 'send',
      ts: '2026-01-01T00:02:00Z',
      input: { message: 'Second live turn', provider_id: 'openai', model_id: 'gpt-4o-mini' },
      action: { action: 'send', provider_id: 'openai', model_id: 'gpt-4o-mini' },
      metadata: {
        mode: 'create',
        record_id: 'draft-1',
        action: 'send',
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
      },
    })
    await act(async () => {
      stream.push(sseEvent('debug', liveUser))
    })
    await waitFor(() =>
      expect(
        within(runSelect).getByRole('option', { name: /brun-create-live-2/ }),
      ).toBeInTheDocument(),
    )
    expect(runSelect).toHaveValue('brun-create-older-a')

    const refreshedOlderA = makeRunDetail({
      runId: 'brun-create-older-a',
      promptMarker: 'OLDER_A_REFRESHED_MARKER',
      usage: makeUsageReport('create', 'draft-1', [
        { id: 1, runId: 'brun-create-older-a', attempt: 1, input: 50, output: 5, cached: 0 },
      ]),
    })
    const liveDetail = makeRunDetail({
      runId: liveRunId,
      promptMarker: 'LIVE2_PROMPT_MARKER',
      usage: makeUsageReport('create', 'draft-1', [
        { id: 3, runId: liveRunId, attempt: 1, input: 70, output: 7, cached: 0 },
      ]),
    })
    server.debugRuns = [refreshedOlderA.run, olderB.run, liveDetail.run]
    server.debugDetails = {
      ...server.debugDetails,
      [refreshedOlderA.run.run_id]: refreshedOlderA,
      [liveRunId]: liveDetail,
    }
    server.debugUsage = makeUsageReport('create', 'draft-1', [
      { id: 1, runId: 'brun-create-older-a', attempt: 1, input: 50, output: 5, cached: 0 },
      { id: 2, runId: 'brun-create-older-b', attempt: 1, input: 60, output: 6, cached: 0 },
      { id: 3, runId: liveRunId, attempt: 1, input: 70, output: 7, cached: 0 },
    ])
    const liveEnd = debugEvent({
      id: 'live2-end',
      run_id: liveRunId,
      seq: 2,
      kind: 'run_end',
      name: 'Run ended',
      ts: '2026-01-01T00:02:02Z',
      duration_ms: 700,
      input: { run_id: liveRunId, record_id: 'draft-1', mode: 'create', subject_id: null },
      action: { status: 'completed', aborted: false, interrupted: false },
      output: { status: 'completed', duration_ms: 700, event_count: 2 },
      metadata: { status: 'completed', aborted: false, interrupted: false },
    })
    await act(async () => {
      stream.push(sseEvent('debug', liveEnd))
      stream.push(sseEvent('token', { text: 'Second reply.', thread_id: 'draft-1' }))
      stream.push(
        sseEvent('final', {
          ...server.draft,
          assistant_message: 'Second reply.',
          proposal: null,
        }),
      )
      stream.push(
        sseEvent('done', {
          thread_id: 'draft-1',
          draft_id: 'draft-1',
          interrupted: false,
          aborted: false,
          created_subject_id: null,
        }),
      )
      stream.close()
    })

    await waitFor(() =>
      expect(within(inspector).getByTestId('usage-metric-calls')).toHaveTextContent('3'),
    )
    expect(within(inspector).getByTestId('usage-metric-input')).toHaveTextContent('180')
    expect(runSelect).toHaveValue('brun-create-older-a')
    expect(
      within(runSelect).getByRole('option', { name: /brun-create-live-2/ }),
    ).toBeInTheDocument()

    await user.click(within(inspector).getByRole('tab', { name: 'Prompt' }))
    expect(
      await within(inspector).findByTestId('builder-prompt-section-system-rules'),
    ).toHaveTextContent('OLDER_A_REFRESHED_MARKER')
  })

  it('renders corrupt cyclic parent graphs without hanging or dropping events', async () => {
    const events: BuilderDebugEvent[] = [
      debugEvent({
        id: 'cycle-a',
        run_id: 'brun-cycle',
        seq: 1,
        kind: 'graph_node',
        name: 'Cycle A',
        parent_id: 'cycle-b',
      }),
      debugEvent({
        id: 'cycle-b',
        run_id: 'brun-cycle',
        seq: 2,
        kind: 'tool',
        name: 'Cycle B',
        parent_id: 'cycle-a',
      }),
      debugEvent({
        id: 'outside-child',
        run_id: 'brun-cycle',
        seq: 3,
        kind: 'validation',
        name: 'Outside Child',
        parent_id: 'cycle-a',
      }),
      debugEvent({
        id: 'nested-child',
        run_id: 'brun-cycle',
        seq: 4,
        kind: 'proposal_saved',
        name: 'Nested Child',
        parent_id: 'outside-child',
      }),
    ]
    const detail = makeRunDetail({
      runId: 'brun-cycle',
      events,
      promptMarker: 'CYCLE_PROMPT',
    })
    const server = createInspectorServer({
      draft: makeDraftState(),
      debugRuns: [detail.run],
      debugDetails: { [detail.run.run_id]: detail },
    })
    const user = renderCreateBuilderPage(server)

    await screen.findByText('Great starting point.')
    await user.click(
      await screen.findByRole('button', { name: 'Open builder debug inspector' }),
    )
    const inspector = await screen.findByTestId('builder-debug-inspector')
    await user.click(within(inspector).getByRole('tab', { name: 'Action chain' }))
    const panel = await within(inspector).findByTestId('builder-action-chain')
    await waitFor(() =>
      expect(within(panel).getAllByTestId('builder-action-event')).toHaveLength(4),
    )
    const rendered = within(panel).getAllByTestId('builder-action-event')
    expect(rendered.map((item) => item.getAttribute('data-id'))).toEqual([
      'cycle-a',
      'cycle-b',
      'outside-child',
      'nested-child',
    ])
  })
})
