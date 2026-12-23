import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SessionResponse, SubjectResponse } from '../api/types'
import { SearchErrorBanner } from '../components/SearchErrorBanner'
import { SessionChatView } from '../components/SessionChatView'
import { SessionsTab } from '../components/SessionsTab'
import { SubjectCreatorModal } from '../components/SubjectCreatorModal'
import {
  createControlledSseResponse,
  installRuntimeMockFetch,
  sseEvent,
} from './mockRuntimeApi'

const SUBJECT: SubjectResponse = {
  id: 'ds',
  title: 'Distributed Systems',
  description: 'Consensus and replication',
  order_index: 0,
  goal: {
    purpose: 'Master distributed protocols',
    urgency: 'high',
    target_depth: 'deep',
    target_date: null,
    coaching_profile: 'concise',
  },
  cadence: {
    frequency: 'weekly',
    target_session_minutes: 45,
    days_between_nudges: 7,
    preferred_days: [],
  },
  milestones: [
    {
      id: 'core',
      label: 'Core',
      description: 'Core mastery',
      default_level: 2,
      tier_thresholds: { core: 2 },
      subtopic_thresholds: {},
    },
  ],
  stats: {
    topic_count: 1,
    subtopic_count: 1,
    notes_count: 0,
    due_flashcard_count: 0,
    average_mastery: 0,
    has_active_session: true,
    latest_activity_at: null,
  },
  created_at: '2026-12-20T00:00:00Z',
  updated_at: '2026-12-20T00:00:00Z',
}

function makeSession(overrides: Partial<SessionResponse> = {}): SessionResponse {
  return {
    id: 'sess-live-1',
    subject_id: 'ds',
    mode: 'research',
    targets: ['ds.consensus.raft'],
    status: 'active',
    is_running: false,
    active_stage: null,
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    thread_id: 'sess-live-1',
    started_at: '2026-12-22T12:00:00Z',
    ended_at: null,
    closed_at: null,
    active_seconds: 0,
    wall_seconds: 0,
    summary: null,
    created_at: '2026-12-22T12:00:00Z',
    updated_at: '2026-12-22T12:00:00Z',
    ...overrides,
  }
}

describe('Live progress, persistent stop, reconnect & recovery', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('shows pre-first-token LiveProgressCard immediately, updates stages/tools, and archives steps on finish', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession({ mode: 'study' })
    server.baseState.subjects = [SUBJECT]
    server.baseState.sessions = [session]

    let pushRef: ((text: string) => void) | null = null
    let closeRef: (() => void) | null = null

    server.runtime.onChatStream = (_body, signal) => {
      const controlled = createControlledSseResponse(signal)
      pushRef = controlled.push
      closeRef = controlled.close
      return controlled.response
    }

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<SessionChatView session={session} />)
    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Research Raft{Enter}')

    // Pre-first-token state: spinner + playful working keyword + Stop button immediately visible
    const progressCard = await screen.findByTestId('live-progress-card')
    expect(progressCard).toHaveTextContent(/Tinkering|Reasoning|Planning|Working/)
    expect(screen.getByRole('button', { name: /stop reply/i })).toBeInTheDocument()

    // Stage and tool events arrive
    pushRef!(
      sseEvent('stage', {
        stage: 'search_sources',
        label: 'Searching primary sources',
        status: 'running',
        detail: 'Querying Raft paper',
        timestamp: '2026-12-22T12:00:02Z',
        turn_id: 'turn-1',
      }),
    )
    pushRef!(
      sseEvent('tool:start', {
        call_id: 'call-1',
        name: 'search_web',
        input: { query: 'raft consensus paper' },
        turn_id: 'turn-1',
      }),
    )

    const updatedCard = await screen.findByTestId('live-progress-card')
    await waitFor(() => {
      expect(updatedCard).toHaveTextContent('Searching primary sources')
      expect(updatedCard).toHaveTextContent('Querying Raft paper')
    })
    expect(screen.getByText('search_web')).toBeInTheDocument()

    // Finish stage and tool, send final turn with persisted metadata.stages
    pushRef!(
      sseEvent('tool:end', {
        call_id: 'call-1',
        name: 'search_web',
        output: { results: 3 },
        status: 'ok',
        turn_id: 'turn-1',
      }),
    )
    pushRef!(
      sseEvent('stage', {
        stage: 'search_sources',
        label: 'Searching primary sources',
        status: 'done',
        detail: 'Found 3 sources',
        timestamp: '2026-12-22T12:00:05Z',
        turn_id: 'turn-1',
      }),
    )
    pushRef!(
      sseEvent('final', {
        turn: {
          id: 'turn-1',
          session_id: session.id,
          role: 'assistant',
          content: 'Draft complete.',
          thinking: null,
          tool_calls: [],
          provider_id: 'openai',
          model_id: 'gpt-4o-mini',
          metadata: {
            stages: [
              {
                stage: 'search_sources',
                label: 'Searching primary sources',
                status: 'done',
                detail: 'Found 3 sources',
                timestamp: '2026-12-22T12:00:05Z',
              },
            ],
          },
          position: 1,
          created_at: '2026-12-22T12:00:06Z',
        },
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        thread_id: session.id,
      }),
    )
    pushRef!(
      sseEvent('done', {
        session_id: session.id,
        thread_id: session.id,
        interrupted: false,
        aborted: false,
      }),
    )
    closeRef!()

    await screen.findByText('Draft complete.')
    const archived = await screen.findByTestId('agent-steps-history')
    expect(archived).toHaveTextContent(/Worked/i)
    expect(archived).toHaveTextContent(/1 step/i)
  })

  it('calls POST /api/sessions/{id}/stop when Stop reply is clicked without ending the session', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession({ mode: 'research' })
    server.baseState.subjects = [SUBJECT]
    server.baseState.sessions = [session]
    const onSessionUpdated = vi.fn()
    const onRefreshSessions = vi.fn()

    let streamAborted = false
    server.runtime.onChatStream = (_body, signal) => {
      const controlled = createControlledSseResponse(signal, () => {
        streamAborted = true
      })
      setTimeout(() => {
        controlled.push(
          sseEvent('stage', {
            stage: 'draft_packs',
            label: 'Drafting Knowledge Packs',
            status: 'running',
            timestamp: '2026-12-22T12:00:02Z',
          }),
        )
      }, 0)
      return controlled.response
    }

    const baseFetch = server.fetchMock
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(url, 'http://localhost')
      if (parsed.pathname === `/api/sessions/${session.id}/stop` && (init?.method ?? 'GET') === 'POST') {
        server.runtime.turnsBySession[session.id] = [
          {
            id: 'turn-stopped',
            session_id: session.id,
            role: 'assistant',
            content: 'Stopped during draft_packs.',
            thinking: null,
            tool_calls: [],
            provider_id: 'openai',
            model_id: 'gpt-4o-mini',
            metadata: { aborted: true, stopped_at_stage: 'draft_packs' },
            position: 1,
            created_at: '2026-12-22T12:00:05Z',
          },
        ]
      }
      return baseFetch(input, init)
    })

    const user = userEvent.setup()
    render(
      <SessionChatView
        session={session}
        onSessionUpdated={onSessionUpdated}
        onRefreshSessions={onRefreshSessions}
      />,
    )

    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Go{Enter}')
    const card = await screen.findByTestId('live-progress-card')
    await waitFor(() => {
      expect(card).toHaveTextContent('Drafting Knowledge Packs')
    })

    await user.click(screen.getByRole('button', { name: /stop reply/i }))

    await waitFor(() => {
      expect(
        server.calls.some(
          (c) => c.method === 'POST' && c.url === `/api/sessions/${session.id}/stop`,
        ),
      ).toBe(true)
      expect(streamAborted).toBe(true)
    })

    await screen.findByText('Stopped during draft_packs.')
    expect(onSessionUpdated).toHaveBeenCalledWith(
      expect.objectContaining({ id: session.id, status: 'active', is_running: false }),
    )
    expect(onRefreshSessions).toHaveBeenCalled()
  })

  it('reconnects to active_run on mount via /run/stream, shows Stop button, and does NOT auto-trigger duplicate research prompt', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession({ mode: 'research', is_running: true, active_stage: 'draft_packs' })
    server.baseState.subjects = [SUBJECT]
    server.baseState.sessions = [session]
    server.runtime.activeRunBySession = {
      [session.id]: {
        run_id: 'run-42',
        status: 'running',
        started_at: '2026-12-22T12:00:00Z',
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        current_stage: {
          stage: 'draft_packs',
          label: 'Drafting Knowledge Packs',
          status: 'running',
          timestamp: '2026-12-22T12:00:03Z',
        },
        stages: [
          {
            stage: 'search_sources',
            label: 'Searching primary sources',
            status: 'done',
            timestamp: '2026-12-22T12:00:01Z',
          },
          {
            stage: 'draft_packs',
            label: 'Drafting Knowledge Packs',
            status: 'running',
            timestamp: '2026-12-22T12:00:03Z',
          },
        ],
      },
    }

    let pushRef: ((text: string) => void) | null = null
    let closeRef: (() => void) | null = null
    let tailCalls = 0
    let chatStreamCalls = 0

    server.runtime.onChatStream = () => {
      chatStreamCalls += 1
      return createControlledSseResponse(undefined).response
    }
    server.runtime.onRunStream = (_sid, signal) => {
      tailCalls += 1
      const controlled = createControlledSseResponse(signal)
      pushRef = controlled.push
      closeRef = controlled.close
      return controlled.response
    }

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))

    const { unmount } = render(
      <SessionChatView
        session={session}
        initialResearchContext={{ topicId: 'ds.consensus', topicTitle: 'Consensus' }}
      />,
    )

    // Immediately seeded from active_run
    const card = await screen.findByTestId('live-progress-card')
    expect(card).toHaveTextContent('Drafting Knowledge Packs')
    expect(screen.getByRole('button', { name: /stop reply/i })).toBeInTheDocument()

    await waitFor(() => {
      expect(tailCalls).toBe(1)
    })
    expect(chatStreamCalls).toBe(0)

    // Complete replay stream
    pushRef!(
      sseEvent('final', {
        turn: {
          id: 'turn-replayed',
          session_id: session.id,
          role: 'assistant',
          content: 'Finished replayed research.',
          thinking: null,
          tool_calls: [],
          provider_id: 'openai',
          model_id: 'gpt-4o-mini',
          metadata: {},
          position: 1,
          created_at: '2026-12-22T12:00:10Z',
        },
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        thread_id: session.id,
      }),
    )
    pushRef!(
      sseEvent('done', {
        session_id: session.id,
        thread_id: session.id,
        interrupted: false,
        aborted: false,
      }),
    )
    closeRef!()

    await screen.findByText('Finished replayed research.')

    // Unmounting must NOT call POST /api/sessions/{id}/stop
    unmount()
    expect(
      server.calls.some((c) => c.method === 'POST' && c.url.endsWith('/stop')),
    ).toBe(false)
  })

  it('shows stalled-checkpoint recovery banner and resumes with resume_checkpoint: true', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession({ mode: 'research', status: 'paused' })
    server.baseState.subjects = [SUBJECT]
    server.baseState.sessions = [session]
    server.runtime.stalledAtBySession = {
      [session.id]: ['draft_packs'],
    }

    let capturedBody: Record<string, unknown> | null = null
    server.runtime.onChatStream = (body) => {
      capturedBody = body as unknown as Record<string, unknown>
      const controlled = createControlledSseResponse(undefined)
      controlled.push(
        sseEvent('final', {
          turn: {
            id: 'turn-resumed',
            session_id: session.id,
            role: 'assistant',
            content: 'Resumed and completed.',
            thinking: null,
            tool_calls: [],
            provider_id: 'openai',
            model_id: 'gpt-4o-mini',
            metadata: {},
            position: 1,
            created_at: '2026-12-22T12:01:00Z',
          },
          provider_id: 'openai',
          model_id: 'gpt-4o-mini',
          thread_id: session.id,
        }),
      )
      controlled.push(
        sseEvent('done', {
          session_id: session.id,
          thread_id: session.id,
          interrupted: false,
          aborted: false,
        }),
      )
      controlled.close()
      return controlled.response
    }

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(
      <SessionChatView
        session={session}
        initialResearchContext={{ topicId: 'ds.consensus', topicTitle: 'Consensus' }}
      />,
    )

    const banner = await screen.findByTestId('stalled-recovery-banner')
    expect(banner).toHaveTextContent('Run paused mid-way at draft_packs.')

    await user.click(within(banner).getByRole('button', { name: /resume from checkpoint/i }))

    await waitFor(() => {
      expect(capturedBody).toMatchObject({
        session_id: session.id,
        resume_checkpoint: true,
      })
    })
    await screen.findByText('Resumed and completed.')
  })

  it('renders accurate Running/Paused/Closed/Active badges in SessionsTab', async () => {
    const server = installRuntimeMockFetch()
    const sRunning = makeSession({
      id: 's-running',
      status: 'active',
      is_running: true,
      active_stage: 'draft_packs',
    })
    const sPaused = makeSession({ id: 's-paused', status: 'paused', is_running: false, turn_count: 1 })
    const sClosed = makeSession({ id: 's-closed', status: 'closed', is_running: false, turn_count: 2 })
    const sActive = makeSession({ id: 's-active', status: 'active', is_running: false, turn_count: 1 })
    const sEmpty = makeSession({ id: 's-empty', status: 'active', is_running: false, turn_count: 0, active_seconds: 0 })
    server.baseState.subjects = [SUBJECT]
    server.baseState.sessions = [sRunning, sPaused, sClosed, sActive, sEmpty]
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))

    render(
      <SessionsTab
        subject={SUBJECT}
        sessions={[sRunning, sPaused, sClosed, sActive, sEmpty]}
        onRefresh={async () => {}}
      />,
    )

    expect(screen.getByTestId('session-status-s-running')).toHaveTextContent('Running · draft_packs')
    expect(screen.getByTestId('session-status-s-paused')).toHaveTextContent('paused')
    expect(screen.getByTestId('session-status-s-closed')).toHaveTextContent('closed')
    expect(screen.getByTestId('session-status-s-active')).toHaveTextContent('active')
    expect(screen.queryByTestId('session-row-s-empty')).not.toBeInTheDocument()
    expect(screen.getByText(/4 sessions/)).toBeInTheDocument()
  })

  it('hides Open Search Settings button for fetch-only errors and shows it when a search provider error is present', () => {
    const onOpenSettings = vi.fn()
    const { rerender } = render(
      <SearchErrorBanner
        errors={[
          {
            code: 'http_error',
            provider: 'fetch',
            status_code: 402,
            message: 'Payment required by target site.',
            settings_url: null,
          },
        ]}
        onOpenSearchSettings={onOpenSettings}
      />,
    )

    const banner = screen.getByTestId('search-error-banner')
    expect(banner).toHaveTextContent('Page fetch failed (HTTP 402)')
    expect(within(banner).queryByRole('button', { name: /open search settings/i })).not.toBeInTheDocument()

    rerender(
      <SearchErrorBanner
        errors={[
          {
            code: 'http_error',
            provider: 'fetch',
            status_code: 402,
            message: 'Paywall',
            settings_url: null,
          },
          {
            code: 'auth_error',
            provider: 'tavily',
            status_code: 401,
            message: 'Invalid API key',
            settings_url: '#/settings/search',
          },
        ]}
        onOpenSearchSettings={onOpenSettings}
      />,
    )

    expect(screen.getByRole('button', { name: /open search settings/i })).toBeInTheDocument()
  })

  it('renders LiveProgressCard immediately in SubjectCreatorModal AI Builder during streaming', async () => {
    let pushRef: ((text: string) => void) | null = null
    let closeRef: (() => void) | null = null

    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(url, 'http://localhost')
      if (parsed.pathname === '/api/onboarding/stream') {
        const controlled = createControlledSseResponse(init?.signal ?? undefined)
        pushRef = controlled.push
        closeRef = controlled.close
        return controlled.response
      }
      return new Response(JSON.stringify({ detail: 'Not found' }), { status: 404 })
    })

    const user = userEvent.setup()
    render(<SubjectCreatorModal open onOpenChange={() => {}} onCreated={() => {}} />)

    await user.click(screen.getByRole('tab', { name: /ai builder/i }))
    await user.type(screen.getByLabelText('Curriculum prompt'), 'Operating Systems')
    await user.click(screen.getByRole('button', { name: /draft subject curriculum/i }))

    const card = await screen.findByTestId('live-progress-card')
    expect(card).toHaveTextContent(/Tinkering|Reasoning|Planning|Working/)

    pushRef!(
      sseEvent('stage', {
        stage: 'research_syllabus',
        label: 'Researching syllabus',
        status: 'running',
        detail: 'Checking canonical textbooks',
        timestamp: '2026-12-22T12:00:01Z',
      }),
    )

    await waitFor(() => {
      expect(card).toHaveTextContent('Researching syllabus')
      expect(card).toHaveTextContent('Checking canonical textbooks')
    })

    pushRef!(
      sseEvent('done', {
        thread_id: 'onb-1',
        interrupted: false,
        aborted: false,
        created_subject_id: null,
      }),
    )
    closeRef!()

    await waitFor(() => {
      expect(screen.queryByTestId('live-progress-card')).not.toBeInTheDocument()
    })
  })
})


describe('Spec 6 #44 stale pack status in Revise', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('shows stale Knowledge Pack status explicitly for a revise session', async () => {
    const controller = installRuntimeMockFetch()
    const reviseSession = makeSession({
      id: 'sess-revise-stale',
      mode: 'revise',
      targets: ['ds.consensus.raft'],
      turn_count: 1,
    })
    controller.baseState.subjects = [SUBJECT]
    controller.baseState.sessions = [reviseSession]
    const baseFetch = controller.fetchMock
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const rawUrl =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method ?? 'GET').toUpperCase()
      if (parsed.pathname === '/api/subjects/ds/knowledge-packs' && method === 'GET') {
        return new Response(
          JSON.stringify({
            subject_id: 'ds',
            total_subtopics: 1,
            packed_count: 0,
            missing_count: 1,
            items: [
              {
                subtopic_id: 'ds.consensus.raft',
                topic_id: 'ds.consensus',
                topic_title: 'Consensus',
                subtopic_title: 'Raft',
                has_active_pack: false,
                status: 'stale',
                pack_id: 'pack-raft',
                active_revision: 1,
                latest_revision: 1,
                updated_at: null,
                claim_count: 2,
                valid_until: '2020-01-01',
              },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      return baseFetch(input, init)
    })

    render(
      <SessionsTab
        subject={SUBJECT}
        sessions={[reviseSession]}
        onRefresh={vi.fn(async () => {})}
      />,
    )

    const banner = await screen.findByTestId('stale-pack-revise-banner')
    expect(banner).toHaveTextContent(/stale knowledge pack/i)
    expect(banner).toHaveTextContent('Raft')
    expect(banner).toHaveTextContent('2020-01-01')
  })
})
