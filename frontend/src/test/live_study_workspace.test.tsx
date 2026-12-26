import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import type { SessionResponse, SubjectResponse } from '../api/types'
import { SessionActiveTime } from '../components/SessionActiveTime'
import {
  createControlledSseResponse,
  installRuntimeMockFetch,
  sseEvent,
} from './mockRuntimeApi'

const SUBJECT: SubjectResponse = {
  id: 'cn',
  title: 'Computer Networks',
  description: 'Core networking',
  order_index: 0,
  goal: {
    why: 'Master transport protocols',
    purpose: 'Master transport protocols',
    success_looks_like: [],
    constraints: [],
    out_of_scope: [],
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
  milestones: [],
  stats: {
    topic_count: 1,
    subtopic_count: 1,
    notes_count: 0,
    due_flashcard_count: 0,
    average_mastery: 0,
    has_active_session: false,
    latest_activity_at: null,
  },
  mission_markdown: '# Mission\n\n## Why\nMaster transport protocols',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

const CURRICULUM = {
  subject_id: 'cn',
  topics: [
    {
      id: 'cn.transport',
      subject_id: 'cn',
      title: 'Transport Layer',
      description: 'TCP and UDP',
      order_index: 0,
      subtopics: [
        {
          id: 'cn.transport.tcp',
          subject_id: 'cn',
          topic_id: 'cn.transport',
          title: 'TCP Reliability',
          description: 'Handshake and retransmission',
          order_index: 0,
          tier: 'core',
          outcomes: {},
          source_ids: [],
          prerequisites: [],
          mastery: 0,
          confidence: 0,
          assessments: 0,
          last_assessed_at: null,
          next_review_at: null,
          archived: false,
          milestone_thresholds: {},
          has_note: false,
          flashcard_count: 0,
        },
      ],
    },
  ],
}

function makeSession(overrides: Partial<SessionResponse> = {}): SessionResponse {
  return {
    id: 'sess-live-learn',
    subject_id: 'cn',
    mode: 'learn',
    targets: ['cn.transport.tcp'],
    status: 'active',
    is_running: false,
    active_stage: null,
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    thread_id: 'sess-live-learn',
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

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function setupBase(controller: ReturnType<typeof installRuntimeMockFetch>) {
  controller.baseState.subjects = [SUBJECT]
  controller.baseState.curriculum['cn'] = CURRICULUM
  controller.baseState.notes['cn'] = []
  controller.baseState.sources['cn'] = []
  controller.baseState.glossaries['cn'] = {
    subject_id: 'cn',
    schema_version: 1,
    updated_at: null,
    terms: [],
  }
  controller.baseState.sessions = []
  const packedList = {
    subject_id: 'cn',
    total_subtopics: 1,
    packed_count: 1,
    missing_count: 0,
    items: [
      {
        subtopic_id: 'cn.transport.tcp',
        topic_id: 'cn.transport',
        topic_title: 'Transport Layer',
        subtopic_title: 'TCP Reliability',
        has_active_pack: true,
        status: 'active',
        pack_id: 'pack-tcp',
        active_revision: 1,
        latest_revision: 1,
        updated_at: null,
        claim_count: 1,
        valid_until: null,
      },
    ],
  }
  const readiness = {
    ready: true,
    code: null,
    subject_id: 'cn',
    subtopic_id: 'cn.transport.tcp',
    topic_id: 'cn.transport',
    topic_title: 'Transport Layer',
    missing_subtopics: [],
    sibling_unpacked: [],
  }
  const baseFetch = controller.fetchMock
  return async (input: RequestInfo | URL, init?: RequestInit) => {
    const url =
      typeof input === 'string'
        ? input
        : input instanceof URL
          ? input.toString()
          : input.url
    const parsed = new URL(url, 'http://localhost')
    const method = (init?.method ?? 'GET').toUpperCase()
    if (parsed.pathname === '/api/subjects/cn/knowledge-packs' && method === 'GET') {
      return jsonResponse(packedList)
    }
    if (parsed.pathname === '/api/subjects/cn/readiness' && method === 'GET') {
      return jsonResponse(readiness)
    }
    return baseFetch(input, init)
  }
}

describe('Focused live study workspace and bounded timer', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('opens Learn once in the live workspace without a learner placeholder and reuses the session on reopen', async () => {
    const controller = installRuntimeMockFetch()
    controller.baseState.subjects = [SUBJECT]
    controller.baseState.curriculum['cn'] = CURRICULUM
    controller.baseState.notes['cn'] = []
    controller.baseState.sources['cn'] = []
    controller.baseState.glossaries['cn'] = {
      subject_id: 'cn',
      schema_version: 1,
      updated_at: null,
      terms: [],
    }
    controller.baseState.sessions = []
    const wrapped = setupBase(controller)
    vi.stubGlobal('fetch', vi.fn(wrapped))

    const openerBodies: Array<Record<string, unknown>> = []
    controller.runtime.onChatStream = (body, signal) => {
      openerBodies.push(body as unknown as Record<string, unknown>)
      const turn = {
        id: 'turn-opener',
        session_id: body.session_id,
        role: 'assistant' as const,
        content: 'Welcome to TCP reliability.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 0,
        created_at: '2026-12-22T12:00:05Z',
      }
      controller.runtime.turnsBySession[body.session_id] = [turn]
      const controlled = createControlledSseResponse(signal)
      controlled.push(
        sseEvent('token', { text: 'Welcome to TCP reliability.', turn_id: 'turn-opener' }),
      )
      controlled.push(
        sseEvent('final', {
          turn,
          provider_id: 'openai',
          model_id: 'gpt-4o-mini',
          thread_id: body.session_id,
        }),
      )
      controlled.push(
        sseEvent('done', {
          session_id: body.session_id,
          thread_id: body.session_id,
          interrupted: false,
          aborted: false,
        }),
      )
      controlled.close()
      return controlled.response
    }

    const user = userEvent.setup()
    window.location.hash = '#/subjects/cn/curriculum'
    const firstRender = render(<App />)
    const row = await screen.findByTestId('subtopic-row-cn.transport.tcp')
    await user.click(within(row).getByRole('button', { name: /learn/i }))

    const workspace = await screen.findByTestId('live-study-workspace')
    expect(workspace).toBeInTheDocument()
    expect(window.location.hash).toMatch(/^#\/subjects\/cn\/live\/sess-new-/)
    expect(await screen.findByText('Learn workspace')).toBeInTheDocument()
    expect(await screen.findByText('Welcome to TCP reliability.')).toBeInTheDocument()
    await waitFor(() => expect(openerBodies).toHaveLength(1))
    expect(openerBodies[0]).toMatchObject({
      opener: true,
      message: '',
    })
    expect(
      screen.queryByText('Welcome to TCP reliability.', {
        selector: '.bg-primary-solid',
      }),
    ).not.toBeInTheDocument()
    const createCallsAfterOpen = controller.calls.filter(
      (call) => call.method === 'POST' && call.url === '/api/sessions',
    )
    expect(createCallsAfterOpen).toHaveLength(1)

    // Reload/reconnect to the addressable live route: persisted assistant turn
    // renders and the opener is not replayed.
    firstRender.unmount()
    render(<App />)
    expect(await screen.findByText('Welcome to TCP reliability.')).toBeInTheDocument()
    await waitFor(() => expect(openerBodies).toHaveLength(1))

    // Re-click Learn for the same target: reuse active session, no new create or opener.
    window.location.hash = '#/subjects/cn/curriculum'
    const rowAgain = await screen.findByTestId('subtopic-row-cn.transport.tcp')
    await user.click(within(rowAgain).getByRole('button', { name: /learn/i }))
    await screen.findByTestId('live-study-workspace')
    expect(
      controller.calls.filter((call) => call.method === 'POST' && call.url === '/api/sessions'),
    ).toHaveLength(1)
    expect(openerBodies).toHaveLength(1)
  })

  it('reconnects to an active run by tailing it without replaying the opener', async () => {
    const controller = installRuntimeMockFetch()
    controller.baseState.subjects = [SUBJECT]
    controller.baseState.curriculum['cn'] = CURRICULUM
    controller.baseState.notes['cn'] = []
    controller.baseState.sources['cn'] = []
    controller.baseState.glossaries['cn'] = {
      subject_id: 'cn',
      schema_version: 1,
      updated_at: null,
      terms: [],
    }
    const session = makeSession({ is_running: true })
    controller.runtime.turnsBySession[session.id] = []
    controller.runtime.activeRunBySession = {
      [session.id]: {
        run_id: 'run-1',
        status: 'running',
        started_at: '2026-12-22T12:00:00Z',
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        current_stage: {
          stage: 'pack_gate',
          label: 'Checking source material',
          status: 'running',
          timestamp: '2026-12-22T12:00:01Z',
        },
        stages: [],
      },
    }
    const wrapped = setupBase(controller)
    controller.baseState.sessions = [session]
    vi.stubGlobal('fetch', vi.fn(wrapped))

    let chatOpeners = 0
    controller.runtime.onChatStream = () => {
      chatOpeners += 1
      return createControlledSseResponse(undefined).response
    }
    let pushRun: ((text: string) => void) | null = null
    let closeRun: (() => void) | null = null
    controller.runtime.onRunStream = (_sid, signal) => {
      const controlled = createControlledSseResponse(signal)
      pushRun = controlled.push
      closeRun = controlled.close
      return controlled.response
    }

    window.location.hash = `#/subjects/cn/live/${session.id}`
    render(<App />)
    expect(await screen.findByTestId('live-study-workspace')).toBeInTheDocument()
    await waitFor(() => expect(pushRun).not.toBeNull())
    expect(chatOpeners).toBe(0)
    const liveCard = await screen.findByTestId('live-progress-card')
    expect(within(liveCard).getByText('Checking source material')).toBeInTheDocument()
    expect(screen.queryByText('Knowledge Pack Gate')).not.toBeInTheDocument()

    pushRun!(
      sseEvent('final', {
        turn: {
          id: 'turn-reconnect',
          session_id: session.id,
          role: 'assistant',
          content: 'Replayed opener reply.',
          thinking: null,
          tool_calls: [],
          provider_id: 'openai',
          model_id: 'gpt-4o-mini',
          metadata: {},
          position: 0,
          created_at: '2026-12-22T12:00:09Z',
        },
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        thread_id: session.id,
      }),
    )
    pushRun!(
      sseEvent('done', {
        session_id: session.id,
        thread_id: session.id,
        interrupted: false,
        aborted: false,
      }),
    )
    closeRun!()
    expect(await screen.findByText('Replayed opener reply.')).toBeInTheDocument()
    expect(chatOpeners).toBe(0)
  })

  it('distinguishes Pause/Resume, Stop reply, and End session, keeping closed history', async () => {
    const controller = installRuntimeMockFetch()
    controller.baseState.subjects = [SUBJECT]
    controller.baseState.curriculum['cn'] = CURRICULUM
    controller.baseState.notes['cn'] = []
    controller.baseState.sources['cn'] = []
    controller.baseState.glossaries['cn'] = {
      subject_id: 'cn',
      schema_version: 1,
      updated_at: null,
      terms: [],
    }
    const session = makeSession({ status: 'active' })
    const closedHistory = makeSession({
      id: 'sess-closed-history',
      status: 'closed',
      summary: 'Earlier recap.',
      turn_count: 2,
      ended_at: '2026-12-20T12:00:00Z',
      closed_at: '2026-12-20T12:00:00Z',
      active_seconds: 120,
    })
    controller.baseState.sessions = [session, closedHistory]
    controller.runtime.turnsBySession[session.id] = [
      {
        id: 'turn-assistant',
        session_id: session.id,
        role: 'assistant',
        content: 'Earlier explanation.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 0,
        created_at: '2026-12-22T12:00:01Z',
      },
    ]

    const baseFetch = setupBase(controller)
    controller.baseState.sessions = [session, closedHistory]
    let stopStream: (() => void) | null = null
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const url =
        typeof input === 'string'
          ? input
          : input instanceof URL
            ? input.toString()
            : input.url
      const parsed = new URL(url, 'http://localhost')
      const method = (init?.method ?? 'GET').toUpperCase()
      if (
        parsed.pathname === `/api/sessions/${session.id}/stop` &&
        method === 'POST'
      ) {
        stopStream?.()
      }
      return baseFetch(input, init)
    })

    controller.runtime.onChatStream = (_body, signal) => {
      const controlled = createControlledSseResponse(signal, () => stopStream?.())
      stopStream = () => {
        // The learner's Stop reply cancels generation; session remains open.
        controller.runtime.turnsBySession[session.id] = [
          ...(controller.runtime.turnsBySession[session.id] ?? []),
          {
            id: 'turn-aborted',
            session_id: session.id,
            role: 'assistant',
            content: 'Stopped during reply.',
            thinking: null,
            tool_calls: [],
            provider_id: 'openai',
            model_id: 'gpt-4o-mini',
            metadata: { aborted: true, stopped_at_stage: 'pack_gate' },
            position: 1,
            created_at: '2026-12-22T12:00:04Z',
          },
        ]
        session.turn_count = 2
        session.active_seconds = 12
        controlled.close()
      }
      return controlled.response
    }

    const user = userEvent.setup()
    window.location.hash = `#/subjects/cn/live/${session.id}`
    render(<App />)
    await screen.findByTestId('live-study-workspace')
    expect(await screen.findByText('Earlier explanation.')).toBeInTheDocument()

    const pauseButton = await screen.findByRole('button', { name: /^pause$/i })
    const endButton = screen.getByRole('button', { name: /end session/i })
    expect(pauseButton).toBeInTheDocument()
    expect(endButton).toBeInTheDocument()

    // Pause -> Resume are distinct controls and call their own endpoints.
    await user.click(pauseButton)
    await waitFor(() => {
      expect(
        controller.calls.some(
          (call) => call.method === 'POST' && call.url === `/api/sessions/${session.id}/pause`,
        ),
      ).toBe(true)
    })
    const resumeButton = await screen.findByRole('button', { name: /^resume$/i })
    await user.click(resumeButton)
    await waitFor(() => {
      expect(
        controller.calls.some(
          (call) => call.method === 'POST' && call.url === `/api/sessions/${session.id}/resume`,
        ),
      ).toBe(true)
    })

    // Send a follow-up so Stop reply appears; Stop reply must not End the session.
    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Continue{Enter}')
    const stopButton = await screen.findByRole('button', { name: /stop reply/i })
    await user.click(stopButton)
    await waitFor(() => {
      expect(
        controller.calls.some(
          (call) => call.method === 'POST' && call.url === `/api/sessions/${session.id}/stop`,
        ),
      ).toBe(true)
    })
    expect(
      controller.calls.some(
        (call) => call.method === 'POST' && call.url === `/api/sessions/${session.id}/close`,
      ),
    ).toBe(false)
    expect(await screen.findByTestId('live-study-workspace')).toBeInTheDocument()

    // End session closes permanently and leaves history intact.
    await user.click(screen.getByRole('button', { name: /end session/i }))
    await waitFor(() => {
      expect(
        controller.calls.some(
          (call) => call.method === 'POST' && call.url === `/api/sessions/${session.id}/close`,
        ),
      ).toBe(true)
    })
    await screen.findByText(/Closed \(read-only\)/i)

    // Sessions history still shows the closed session.
    await user.click(screen.getByRole('button', { name: /history/i }))
    expect(await screen.findByTestId(`session-row-${closedHistory.id}`)).toBeInTheDocument()
    expect(await screen.findByTestId(`session-row-${session.id}`)).toBeInTheDocument()
  })

  it('bounds the active timer display using the server interval allowance', () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-22T12:00:00Z'))
    render(
      <SessionActiveTime
        session={{
          id: 'sess-timer',
          status: 'active',
          active_seconds: 0,
          turn_count: 1,
          summary: null,
          active_interval_started_at: '2026-12-22T12:00:00Z',
          active_interval_remaining_seconds: 300,
        }}
        testId="bounded-timer"
      />,
    )
    expect(screen.getByTestId('bounded-timer')).toHaveTextContent('0s')
    act(() => {
      vi.advanceTimersByTime(10 * 60 * 1000)
    })
    expect(screen.getByTestId('bounded-timer')).toHaveTextContent('5m')
  })
  it('shows the neutral readiness stage label once in archived workspace history', async () => {
    const controller = installRuntimeMockFetch()
    controller.baseState.subjects = [SUBJECT]
    controller.baseState.curriculum['cn'] = CURRICULUM
    controller.baseState.notes['cn'] = []
    controller.baseState.sources['cn'] = []
    controller.baseState.glossaries['cn'] = {
      subject_id: 'cn',
      schema_version: 1,
      updated_at: null,
      terms: [],
    }
    const session = makeSession({ status: 'active' })
    controller.runtime.turnsBySession[session.id] = [
      {
        id: 'turn-first',
        session_id: session.id,
        role: 'assistant',
        content: 'First grounded answer.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {
          duration_ms: 1200,
          stages: [
            {
              stage: 'pack_gate',
              label: 'Checking source material',
              status: 'done',
              timestamp: '2026-12-22T12:00:01Z',
            },
          ],
        },
        position: 0,
        created_at: '2026-12-22T12:00:02Z',
      },
      {
        id: 'turn-second',
        session_id: session.id,
        role: 'assistant',
        content: 'Second grounded answer.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: { duration_ms: 800, stages: [] },
        position: 1,
        created_at: '2026-12-22T12:00:04Z',
      },
    ]
    const wrapped = setupBase(controller)
    controller.baseState.sessions = [session]
    vi.stubGlobal('fetch', vi.fn(wrapped))

    window.location.hash = `#/subjects/cn/live/${session.id}`
    render(<App />)
    expect(await screen.findByText('First grounded answer.')).toBeInTheDocument()
    expect(await screen.findByText('Second grounded answer.')).toBeInTheDocument()
    expect(screen.getAllByText('Checking source material')).toHaveLength(1)
    expect(screen.queryByText('Knowledge Pack Gate')).not.toBeInTheDocument()
  })

})
