import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SessionResponse } from '../api/types'
import { SessionChatView } from '../components/SessionChatView'
import {
  createControlledSseResponse,
  installRuntimeMockFetch,
  sseEvent,
} from './mockRuntimeApi'

function makeLearnSession(overrides: Partial<SessionResponse> = {}): SessionResponse {
  return {
    id: 'sess-verify-1',
    subject_id: 'algorithms-lab',
    mode: 'learn',
    targets: ['algo-bfs'],
    status: 'active',
    is_running: false,
    active_stage: null,
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    thread_id: 'sess-verify-1',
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

describe('Live verification UI badge and note', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('renders live correction_needed verification from SSE and keeps it after reload from persisted metadata', async () => {
    const server = installRuntimeMockFetch()
    const session = makeLearnSession()
    server.baseState.sessions = [session]

    const sseRefs: { push?: (text: string) => void; close?: () => void } = {}

    server.runtime.onChatStream = (body, signal, ctrl) => {
      const userTurn = {
        id: 'turn-u-v1',
        session_id: body.session_id,
        role: 'user' as const,
        content: body.message,
        thinking: null,
        tool_calls: [],
        provider_id: body.provider_id ?? null,
        model_id: body.model_id ?? null,
        metadata: {},
        position: 0,
        created_at: '2026-12-22T12:01:00Z',
      }
      const assistantTurn = {
        id: 'turn-a-v1',
        session_id: body.session_id,
        role: 'assistant' as const,
        content: 'BFS visits vertices in FIFO order.',
        thinking: null,
        tool_calls: [],
        provider_id: body.provider_id ?? 'openai',
        model_id: body.model_id ?? 'gpt-4o-mini',
        metadata: {
          verification: {
            status: 'correction_needed',
            note: 'BFS uses a queue, not a stack; DFS uses a stack.',
            pointer: 'Correct the BFS data-structure claim in your next turn.',
            claim_id: 'c1',
            source_ids: ['clrs-book'],
            locator: { source_id: 'clrs-book', section: '22.2' },
          },
        },
        position: 1,
        created_at: '2026-12-22T12:01:05Z',
      }
      ctrl.runtime.turnsBySession[body.session_id] = [userTurn, assistantTurn]
      const controlled = createControlledSseResponse(signal)
      sseRefs.push = controlled.push
      sseRefs.close = controlled.close
      setTimeout(() => {
        controlled.push(sseEvent('token', { text: 'BFS visits vertices in FIFO order.', turn_id: 'turn-a-v1' }))
      }, 0)
      return controlled.response
    }

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    const { unmount } = render(<SessionChatView session={session} />)
    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Explain BFS{Enter}')
    expect(await screen.findByText('BFS visits vertices in FIFO order.')).toBeInTheDocument()
    await waitFor(() => {
      expect(sseRefs.push).toBeDefined()
    })

    // Sidecar verification arrives after tokens and before final/done.
    sseRefs.push!(
      sseEvent('verification', {
        status: 'correction_needed',
        note: 'BFS uses a queue, not a stack; DFS uses a stack.',
        pointer: 'Correct the BFS data-structure claim in your next turn.',
        claim_id: 'c1',
        source_ids: ['clrs-book'],
        locator: { source_id: 'clrs-book', section: '22.2' },
        turn_id: 'turn-a-v1',
      }),
    )
    const badge = await screen.findByTestId('verification-badge')
    expect(badge).toHaveTextContent('Correction needed')
    expect(screen.getByTestId('verification-note')).toHaveTextContent(
      'BFS uses a queue, not a stack; DFS uses a stack.',
    )

    sseRefs.push!(
      sseEvent('final', {
        turn: (server.runtime.turnsBySession['sess-verify-1'] ?? [])[1],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        thread_id: 'sess-verify-1',
      }),
    )
    sseRefs.push!(
      sseEvent('done', {
        session_id: 'sess-verify-1',
        thread_id: 'sess-verify-1',
        interrupted: false,
        aborted: false,
      }),
    )
    sseRefs.close?.()

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /send/i })).toBeInTheDocument()
    })
    expect(screen.getByTestId('verification-badge')).toHaveTextContent('Correction needed')

    // Remount reloads turns from persisted metadata and still shows the verification note.
    unmount()
    render(<SessionChatView session={session} />)
    expect(await screen.findByText('BFS visits vertices in FIFO order.')).toBeInTheDocument()
    expect(await screen.findByTestId('verification-badge')).toHaveTextContent('Correction needed')
    expect(screen.getByTestId('verification-note')).toHaveTextContent(
      'BFS uses a queue, not a stack; DFS uses a stack.',
    )
  })

  it('shows running stage and unavailable failure reason, then keeps them after reload', async () => {
    const server = installRuntimeMockFetch()
    const session = makeLearnSession({ id: 'sess-verify-unavailable' })
    server.baseState.sessions = [session]

    const sseRefs: { push?: (text: string) => void; close?: () => void } = {}
    const runningStage = {
      stage: 'verification',
      label: 'Verifying reply',
      status: 'running' as const,
      timestamp: '2026-12-22T12:01:06Z',
      turn_id: 'turn-a-unavailable',
    }

    server.runtime.onChatStream = (body, signal, ctrl) => {
      const userTurn = {
        id: 'turn-u-unavailable',
        session_id: body.session_id,
        role: 'user' as const,
        content: body.message,
        thinking: null,
        tool_calls: [],
        provider_id: body.provider_id ?? null,
        model_id: body.model_id ?? null,
        metadata: {},
        position: 0,
        created_at: '2026-12-22T12:01:00Z',
      }
      const assistantTurn = {
        id: 'turn-a-unavailable',
        session_id: body.session_id,
        role: 'assistant' as const,
        content: 'BFS explores level by level.',
        thinking: null,
        tool_calls: [],
        provider_id: body.provider_id ?? 'openai',
        model_id: body.model_id ?? 'gpt-4o-mini',
        metadata: {
          stages: [runningStage],
        },
        position: 1,
        created_at: '2026-12-22T12:01:05Z',
      }
      ctrl.runtime.turnsBySession[body.session_id] = [userTurn, assistantTurn]
      const controlled = createControlledSseResponse(signal)
      sseRefs.push = controlled.push
      sseRefs.close = controlled.close
      setTimeout(() => {
        controlled.push(
          sseEvent('token', {
            text: 'BFS explores level by level.',
            turn_id: 'turn-a-unavailable',
          }),
        )
      }, 0)
      return controlled.response
    }

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    const { unmount } = render(<SessionChatView session={session} />)
    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Explain BFS{Enter}')
    expect(await screen.findByText('BFS explores level by level.')).toBeInTheDocument()
    await waitFor(() => {
      expect(sseRefs.push).toBeDefined()
    })

    sseRefs.push!(sseEvent('stage', runningStage))
    expect(await screen.findByTestId('verification-badge')).toHaveTextContent('Verifying')

    sseRefs.push!(
      sseEvent('final', {
        turn: (server.runtime.turnsBySession['sess-verify-unavailable'] ?? [])[1],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        thread_id: 'sess-verify-unavailable',
      }),
    )
    sseRefs.push!(
      sseEvent('done', {
        session_id: 'sess-verify-unavailable',
        thread_id: 'sess-verify-unavailable',
        interrupted: false,
        aborted: false,
      }),
    )
    expect(screen.getByTestId('verification-badge')).toHaveTextContent('Verifying')

    const unavailableVerification = {
      status: 'unavailable',
      note: 'Live verification was rate limited by the provider; this reply was not checked.',
      pointer: null,
      claim_id: null,
      source_ids: [],
      locator: null,
      error_code: 'RATE_LIMITED',
      turn_id: 'turn-a-unavailable',
    }
    sseRefs.push!(sseEvent('verification', unavailableVerification))
    await waitFor(() => {
      expect(screen.getByTestId('verification-badge')).toHaveTextContent('Unavailable')
    })
    expect(screen.getByTestId('verification-note')).toHaveTextContent(
      'Live verification was rate limited by the provider; this reply was not checked.',
    )
    sseRefs.close?.()

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /send/i })).toBeInTheDocument()
    })

    // Simulate the durable turn metadata attached when the late verification finished.
    const persistedTurn = (server.runtime.turnsBySession['sess-verify-unavailable'] ?? [])[1]
    server.runtime.turnsBySession['sess-verify-unavailable'] = [
      (server.runtime.turnsBySession['sess-verify-unavailable'] ?? [])[0],
      {
        ...persistedTurn,
        metadata: {
          ...persistedTurn.metadata,
          verification: {
            status: 'unavailable',
            note: unavailableVerification.note,
            pointer: null,
            claim_id: null,
            source_ids: [],
            locator: null,
            error_code: 'RATE_LIMITED',
          },
        },
      },
    ]
    unmount()
    render(<SessionChatView session={session} />)
    expect(await screen.findByText('BFS explores level by level.')).toBeInTheDocument()
    expect(await screen.findByTestId('verification-badge')).toHaveTextContent('Unavailable')
    expect(screen.getByTestId('verification-note')).toHaveTextContent(
      'Live verification was rate limited by the provider; this reply was not checked.',
    )
  })

  it('shows running verification when reconnecting to an active run stage', async () => {
    const server = installRuntimeMockFetch()
    const session = makeLearnSession({ id: 'sess-verify-reconnect' })
    server.baseState.sessions = [session]
    server.runtime.activeRunBySession = {
      [session.id]: {
        run_id: 'run-verify-reconnect',
        status: 'running',
        started_at: '2026-12-22T12:00:00Z',
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        current_stage: {
          stage: 'verification',
          label: 'Verifying reply',
          status: 'running',
          timestamp: '2026-12-22T12:00:02Z',
          turn_id: 'turn-a-reconnect',
        },
        stages: [
          {
            stage: 'verification',
            label: 'Verifying reply',
            status: 'running',
            timestamp: '2026-12-22T12:00:02Z',
            turn_id: 'turn-a-reconnect',
          },
        ],
      },
    }
    let pushRef: ((text: string) => void) | null = null
    let closeRef: (() => void) | null = null
    server.runtime.onRunStream = (_sid, signal) => {
      const controlled = createControlledSseResponse(signal)
      pushRef = controlled.push
      closeRef = controlled.close
      return controlled.response
    }

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    render(<SessionChatView session={session} />)

    expect(await screen.findByTestId('verification-badge')).toHaveTextContent('Verifying')
    await waitFor(() => {
      expect(pushRef).toBeDefined()
    })

    pushRef!(
      sseEvent('verification', {
        status: 'unavailable',
        note: 'Live verification timed out before checking this reply; this reply was not checked.',
        pointer: null,
        claim_id: null,
        source_ids: [],
        locator: null,
        error_code: 'TIMEOUT',
        turn_id: 'turn-a-reconnect',
      }),
    )
    await waitFor(() => {
      expect(screen.getByTestId('verification-badge')).toHaveTextContent('Unavailable')
    })
    expect(screen.getByTestId('verification-note')).toHaveTextContent(
      'Live verification timed out before checking this reply; this reply was not checked.',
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
  })

  it('renders verified and caution statuses subtly from persisted turn metadata', async () => {
    const server = installRuntimeMockFetch()
    const session = makeLearnSession({ id: 'sess-verify-2' })
    server.baseState.sessions = [session]
    server.runtime.turnsBySession['sess-verify-2'] = [
      {
        id: 'turn-u-2',
        session_id: 'sess-verify-2',
        role: 'user',
        content: 'Explain Dijkstra',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 0,
        created_at: '2026-12-22T12:00:00Z',
      },
      {
        id: 'turn-a-2',
        session_id: 'sess-verify-2',
        role: 'assistant',
        content: 'Dijkstra requires non-negative edge weights.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {
          verification: {
            status: 'verified',
            note: 'Grounded in the current source material.',
          },
        },
        position: 1,
        created_at: '2026-12-22T12:00:05Z',
      },
      {
        id: 'turn-a-3',
        session_id: 'sess-verify-2',
        role: 'assistant',
        content: 'Dijkstra fails on negative cycles.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {
          verification: {
            status: 'caution',
            note: 'Clarify that Dijkstra fails on negative edges, not just negative cycles.',
          },
        },
        position: 2,
        created_at: '2026-12-22T12:00:10Z',
      },
    ]

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    render(<SessionChatView session={session} />)

    expect(await screen.findByText('Grounded in the current source material.')).toBeInTheDocument()
    const badges = await screen.findAllByTestId('verification-badge')
    expect(badges.map((el) => el.textContent)).toEqual(['Verified', 'Caution'])
    expect(
      screen.getByText('Clarify that Dijkstra fails on negative edges, not just negative cycles.'),
    ).toBeInTheDocument()
  })
})
