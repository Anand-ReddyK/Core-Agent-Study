import { render, screen, waitFor, within } from '@testing-library/react'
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
    id: 'sess-run-budget-1',
    subject_id: 'algorithms-lab',
    mode: 'learn',
    targets: ['algo-bfs'],
    status: 'active',
    is_running: false,
    active_stage: null,
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    thread_id: 'sess-run-budget-1',
    started_at: '2026-12-27T12:00:00Z',
    ended_at: null,
    closed_at: null,
    active_seconds: 0,
    wall_seconds: 0,
    summary: null,
    created_at: '2026-12-27T12:00:00Z',
    updated_at: '2026-12-27T12:00:00Z',
    ...overrides,
  }
}

const exhaustedEnvelope = {
  version: 1,
  run_id: 'run-exhausted-1',
  workflow: { name: 'learn', version: 1 },
  objective: 'Explain BFS complexity',
  subject_id: 'algorithms-lab',
  target_subtopic_ids: ['algo-bfs'],
  status: 'exhausted',
  status_detail: 'repeated_failures',
  remaining_allowances: { repeated_failures: 0, model_calls: 6 },
  last_verified_milestone: { entity_type: 'note', entity_id: 'note-1', action: 'created' },
  remaining_requirements: [
    {
      code: 'BUDGET_EXHAUSTED',
      field: 'repeated_failures',
      message: 'repeated calls without progress',
      allowed_actions: ['report_partial', 'resume_with_new_budget'],
    },
  ],
}

describe('Run outcome visibility', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('shows a non-completed run status and remaining requirements from SSE and persisted reloads', async () => {
    const server = installRuntimeMockFetch()
    const session = makeLearnSession()
    server.baseState.sessions = [session]
    const sseRefs: { push?: (text: string) => void; close?: () => void } = {}

    server.runtime.onChatStream = (body, signal, ctrl) => {
      const userTurn = {
        id: 'turn-u-run-1',
        session_id: body.session_id,
        role: 'user' as const,
        content: body.message,
        thinking: null,
        tool_calls: [],
        provider_id: body.provider_id ?? null,
        model_id: body.model_id ?? null,
        metadata: {},
        position: 0,
        created_at: '2026-12-27T12:01:00Z',
      }
      const assistantTurn = {
        id: 'turn-a-run-1',
        session_id: body.session_id,
        role: 'assistant' as const,
        content: 'Stopped this Learn run (exhausted): repeated calls without progress.',
        thinking: null,
        tool_calls: [],
        provider_id: body.provider_id ?? 'openai',
        model_id: body.model_id ?? 'gpt-4o-mini',
        metadata: { run_envelope: exhaustedEnvelope },
        position: 1,
        created_at: '2026-12-27T12:01:05Z',
      }
      ctrl.runtime.turnsBySession[body.session_id] = [userTurn, assistantTurn]
      const controlled = createControlledSseResponse(signal)
      sseRefs.push = controlled.push
      sseRefs.close = controlled.close
      setTimeout(() => {
        controlled.push(
          sseEvent('token', {
            text: 'Stopped this Learn run (exhausted): repeated calls without progress.',
            turn_id: 'turn-a-run-1',
          }),
        )
        controlled.push(
          sseEvent('final', {
            turn: assistantTurn,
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
            run_envelope: exhaustedEnvelope,
          }),
        )
        controlled.close?.()
      }, 0)
      return controlled.response
    }

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    const { unmount } = render(<SessionChatView session={session} />)
    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Explain BFS complexity{Enter}')

    expect(await screen.findByTestId('run-status-badge')).toHaveTextContent('Run exhausted')
    expect(screen.getByTestId('run-remaining-requirements')).toHaveTextContent('Remaining work')
    expect(screen.getByTestId('run-remaining-requirements')).toHaveTextContent(
      'BUDGET_EXHAUSTED: repeated calls without progress',
    )
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /send/i })).toBeInTheDocument()
    })

    unmount()
    render(<SessionChatView session={session} />)
    expect(await screen.findByTestId('run-status-badge')).toHaveTextContent('Run exhausted')
    expect(screen.getByTestId('run-remaining-requirements')).toHaveTextContent(
      'BUDGET_EXHAUSTED: repeated calls without progress',
    )
  })

  it('routes failed done envelopes by turn id and keeps them off the preceding assistant turn', async () => {
    const server = installRuntimeMockFetch()
    const session = makeLearnSession({ id: 'sess-run-failed-turn-1' })
    server.baseState.sessions = [session]
    server.runtime.turnsBySession[session.id] = [
      {
        id: 'turn-a-prev',
        session_id: session.id,
        role: 'assistant',
        content: 'Previous stable reply.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 1,
        created_at: '2026-12-27T12:00:30Z',
      },
    ]
    const failedEnvelope = {
      ...exhaustedEnvelope,
      run_id: 'run-failed-1',
      status: 'failed',
      status_detail: 'STREAM_ERROR',
      remaining_requirements: [],
    }
    server.runtime.onChatStream = (body, signal) => {
      const controlled = createControlledSseResponse(signal)
      setTimeout(() => {
        controlled.push(
          sseEvent('stage', {
            stage: 'model',
            label: 'Thinking',
            status: 'running',
            timestamp: '2026-12-27T12:01:01Z',
            turn_id: 'turn-a-failed-2',
          }),
        )
        controlled.push(
          sseEvent('token', {
            text: 'Partial failure reply.',
            turn_id: 'turn-a-failed-2',
          }),
        )
        controlled.push(
          sseEvent('error', {
            code: 'STREAM_ERROR',
            message: 'Provider failed mid-stream.',
            detail: 'Provider failed mid-stream.',
          }),
        )
        controlled.push(
          sseEvent('done', {
            session_id: body.session_id,
            thread_id: body.session_id,
            interrupted: false,
            aborted: true,
            turn_id: 'turn-a-failed-2',
            run_envelope: failedEnvelope,
          }),
        )
        controlled.close?.()
      }, 0)
      return controlled.response
    }

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    render(<SessionChatView session={session} />)
    expect(await screen.findByText('Previous stable reply.')).toBeInTheDocument()
    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Try another explanation{Enter}')

    expect(await screen.findByText('Partial failure reply.')).toBeInTheDocument()
    const previousCard = screen
      .getByText('Previous stable reply.')
      .closest('div.rounded-tl-sm') as HTMLElement | null
    const failedCard = screen
      .getByText('Partial failure reply.')
      .closest('div.rounded-tl-sm') as HTMLElement | null
    expect(previousCard).not.toBeNull()
    expect(failedCard).not.toBeNull()
    expect(within(previousCard!).queryByTestId('run-status-badge')).not.toBeInTheDocument()
    expect(within(failedCard!).getByTestId('run-status-badge')).toHaveTextContent('Run failed')
  })

  it('retains an aborted done envelope on its synthesized aborted turn', async () => {
    const server = installRuntimeMockFetch()
    const session = makeLearnSession({ id: 'sess-run-aborted-turn-1' })
    server.baseState.sessions = [session]
    server.runtime.turnsBySession[session.id] = [
      {
        id: 'turn-a-aborted-prev',
        session_id: session.id,
        role: 'assistant',
        content: 'Stable reply before stop.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 1,
        created_at: '2026-12-27T12:00:30Z',
      },
    ]
    const cancelledEnvelope = {
      ...exhaustedEnvelope,
      run_id: 'run-cancelled-1',
      status: 'cancelled',
      status_detail: 'aborted',
      remaining_requirements: [],
    }
    server.runtime.onChatStream = (body, signal) => {
      const controlled = createControlledSseResponse(signal)
      setTimeout(() => {
        controlled.push(
          sseEvent('token', { text: 'Partial reply before stop.', turn_id: 'turn-a-aborted-2' }),
        )
        controlled.push(
          sseEvent('done', {
            session_id: body.session_id,
            thread_id: body.session_id,
            interrupted: false,
            aborted: true,
            turn_id: 'turn-a-aborted-2',
            run_envelope: cancelledEnvelope,
          }),
        )
        controlled.close?.()
      }, 0)
      return controlled.response
    }

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    render(<SessionChatView session={session} />)
    expect(await screen.findByText('Stable reply before stop.')).toBeInTheDocument()
    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Stop mid-way{Enter}')

    expect(await screen.findByText('Partial reply before stop.')).toBeInTheDocument()
    const previousCard = screen
      .getByText('Stable reply before stop.')
      .closest('div.rounded-tl-sm') as HTMLElement | null
    await waitFor(() => {
      expect(previousCard).not.toBeNull()
      expect(within(previousCard!).queryByTestId('run-status-badge')).not.toBeInTheDocument()
    })
    expect(screen.getAllByTestId('run-status-badge')).toHaveLength(1)
    expect(screen.getByTestId('run-status-badge')).toHaveTextContent('Run cancelled')
  })

  it('keeps legacy done without turn_id attached to the latest assistant turn', async () => {
    const server = installRuntimeMockFetch()
    const session = makeLearnSession({ id: 'sess-run-legacy-done-1' })
    server.baseState.sessions = [session]
    server.runtime.onChatStream = (body, signal) => {
      const assistantTurn = {
        id: 'turn-a-legacy-done',
        session_id: body.session_id,
        role: 'assistant' as const,
        content: 'Legacy done reply.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 1,
        created_at: '2026-12-27T12:01:05Z',
      }
      const controlled = createControlledSseResponse(signal)
      setTimeout(() => {
        controlled.push(
          sseEvent('token', {
            text: 'Legacy done reply.',
            turn_id: 'turn-a-legacy-done',
          }),
        )
        controlled.push(
          sseEvent('final', {
            turn: assistantTurn,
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
            run_envelope: exhaustedEnvelope,
          }),
        )
        controlled.close?.()
      }, 0)
      return controlled.response
    }

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    render(<SessionChatView session={session} />)
    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Legacy legacy{Enter}')

    expect(await screen.findByText('Legacy done reply.')).toBeInTheDocument()
    const legacyCard = screen
      .getByText('Legacy done reply.')
      .closest('div.rounded-tl-sm') as HTMLElement | null
    expect(legacyCard).not.toBeNull()
    expect(within(legacyCard!).getByTestId('run-status-badge')).toHaveTextContent('Run exhausted')
  })

  it('keeps ordinary completed and legacy turns unchanged', async () => {
    const server = installRuntimeMockFetch()
    const session = makeLearnSession({ id: 'sess-run-completed-1' })
    server.baseState.sessions = [session]
    server.runtime.turnsBySession[session.id] = [
      {
        id: 'turn-a-completed',
        session_id: session.id,
        role: 'assistant',
        content: 'BFS queues neighbors before exploring deeper paths.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {
          run_envelope: {
            ...exhaustedEnvelope,
            run_id: 'run-completed-1',
            status: 'completed',
            status_detail: null,
            remaining_requirements: [],
          },
        },
        position: 0,
        created_at: '2026-12-27T12:01:00Z',
      },
      {
        id: 'turn-a-legacy',
        session_id: session.id,
        role: 'assistant',
        content: 'Legacy transcript still renders.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 1,
        created_at: '2026-12-27T12:02:00Z',
      },
    ]
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    render(<SessionChatView session={session} />)
    expect(await screen.findByText('BFS queues neighbors before exploring deeper paths.')).toBeInTheDocument()
    expect(screen.getByText('Legacy transcript still renders.')).toBeInTheDocument()
    expect(screen.queryByTestId('run-status-badge')).not.toBeInTheDocument()
    expect(screen.queryByTestId('run-remaining-requirements')).not.toBeInTheDocument()
  })
})
