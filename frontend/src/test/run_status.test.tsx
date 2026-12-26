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
