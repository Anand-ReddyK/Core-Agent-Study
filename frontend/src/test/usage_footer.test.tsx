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

function makeSession(overrides: Partial<SessionResponse> = {}): SessionResponse {
  return {
    id: 'sess-usage-1',
    subject_id: 'algorithms-lab',
    mode: 'learn',
    targets: ['algo-bfs'],
    status: 'active',
    is_running: false,
    active_stage: null,
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    thread_id: 'sess-usage-1',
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

function usageMetadata(usage: Record<string, unknown>) {
  return { usage }
}

describe('Latest tutor reply usage footer', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('shows input, output, and cached percentage from persisted turn metadata below the composer', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession()
    server.baseState.sessions = [session]
    server.runtime.turnsBySession['sess-usage-1'] = [
      {
        id: 'turn-u-1',
        session_id: 'sess-usage-1',
        role: 'user',
        content: 'Explain BFS',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 0,
        created_at: '2026-12-22T12:00:00Z',
      },
      {
        id: 'turn-a-1',
        session_id: 'sess-usage-1',
        role: 'assistant',
        content: 'BFS uses a FIFO queue.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: usageMetadata({
          input_tokens: 1200,
          output_tokens: 340,
          cached_input_tokens: 0,
          cache_read_percent: 0,
          input_complete: true,
          output_complete: true,
          cached_input_complete: true,
          call_count: 1,
          calls: [
            {
              provider_id: 'openai',
              model_id: 'gpt-4o-mini',
              role: 'tutor',
              kind: 'foreground',
              input_tokens: 1200,
              output_tokens: 340,
              cached_input_tokens: 0,
            },
          ],
        }),
        position: 1,
        created_at: '2026-12-22T12:00:05Z',
      },
    ]

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    render(<SessionChatView session={session} />)

    expect(await screen.findByText('BFS uses a FIFO queue.')).toBeInTheDocument()
    const footer = await screen.findByTestId('usage-footer')
    expect(footer).toHaveTextContent('Input')
    expect(footer).toHaveTextContent('1,200')
    expect(footer).toHaveTextContent('Output')
    expect(footer).toHaveTextContent('340')
    expect(footer).toHaveTextContent('Cached')
    expect(footer).toHaveTextContent('0%')
  })

  it('updates from final SSE usage, preserves model-switch attribution, and keeps absent cache distinct from zero', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession()
    server.baseState.sessions = [session]
    server.runtime.providers = [
      {
        id: 'openai',
        name: 'OpenAI',
        kind: 'openai',
        base_url: null,
        api_key: 'sk-test',
        extra_headers: {},
        default_model: 'gpt-4o-mini',
        is_enabled: true,
        created_at: '2026-12-22T12:00:00Z',
        updated_at: '2026-12-22T12:00:00Z',
      },
      {
        id: 'anthropic',
        name: 'Anthropic',
        kind: 'anthropic',
        base_url: null,
        api_key: 'sk-ant-test',
        extra_headers: {},
        default_model: 'claude-sonnet-4-5',
        is_enabled: true,
        created_at: '2026-12-22T12:00:00Z',
        updated_at: '2026-12-22T12:00:00Z',
      },
    ]
    const sseRefs: { push?: (text: string) => void; close?: () => void } = {}
    server.runtime.onChatStream = (body, signal, ctrl) => {
      const userTurn = {
        id: 'turn-u-2',
        session_id: body.session_id,
        role: 'user' as const,
        content: body.message,
        thinking: null,
        tool_calls: [],
        provider_id: body.provider_id ?? null,
        model_id: body.model_id ?? null,
        metadata: {},
        position: 2,
        created_at: '2026-12-22T12:01:00Z',
      }
      const assistantTurn = {
        id: 'turn-a-2',
        session_id: body.session_id,
        role: 'assistant' as const,
        content: 'Snapshot isolation permits write skew.',
        thinking: null,
        tool_calls: [],
        provider_id: 'anthropic',
        model_id: 'claude-sonnet-4-5',
        metadata: usageMetadata({
          input_tokens: 150,
          output_tokens: 30,
          cached_input_tokens: null,
          cache_read_percent: null,
          input_complete: true,
          output_complete: true,
          cached_input_complete: false,
          call_count: 1,
          calls: [
            {
              provider_id: 'anthropic',
              model_id: 'claude-sonnet-4-5',
              role: 'tutor',
              kind: 'foreground',
              input_tokens: 150,
              output_tokens: 30,
              cached_input_tokens: null,
            },
          ],
        }),
        position: 3,
        created_at: '2026-12-22T12:01:05Z',
      }
      ctrl.runtime.turnsBySession[body.session_id] = [userTurn, assistantTurn]
      const controlled = createControlledSseResponse(signal)
      sseRefs.push = controlled.push
      sseRefs.close = controlled.close
      return controlled.response
    }

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    render(<SessionChatView session={session} />)

    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Explain snapshot isolation{Enter}')
    await waitFor(() => {
      expect(sseRefs.push).toBeDefined()
    })

    const finalTurn = (server.runtime.turnsBySession['sess-usage-1'] ?? [])[1]
    sseRefs.push!(sseEvent('token', { text: 'Snapshot isolation permits write skew.', turn_id: 'turn-a-2' }))
    sseRefs.push!(
      sseEvent('final', {
        turn: finalTurn,
        provider_id: 'anthropic',
        model_id: 'claude-sonnet-4-5',
        thread_id: 'sess-usage-1',
        usage: finalTurn.metadata.usage,
      }),
    )
    sseRefs.push!(
      sseEvent('done', {
        session_id: 'sess-usage-1',
        thread_id: 'sess-usage-1',
        interrupted: false,
        aborted: false,
      }),
    )
    sseRefs.close?.()

    const footer = await screen.findByTestId('usage-footer')
    await waitFor(() => {
      expect(footer).toHaveTextContent('150')
      expect(footer).toHaveTextContent('30')
      expect(footer).toHaveTextContent('Cached')
      expect(footer).toHaveTextContent('—')
    })
    expect(footer).not.toHaveTextContent('0%')
  })

  it('binds the footer to the latest assistant turn without borrowing an older reply usage', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession({ id: 'sess-usage-2' })
    server.baseState.sessions = [session]
    server.runtime.turnsBySession[session.id] = [
      {
        id: 'turn-u-old',
        session_id: session.id,
        role: 'user',
        content: 'First',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 0,
        created_at: '2026-12-22T12:00:00Z',
      },
      {
        id: 'turn-a-old',
        session_id: session.id,
        role: 'assistant',
        content: 'Older reply with usage.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: usageMetadata({
          input_tokens: 1200,
          output_tokens: 340,
          cached_input_tokens: 0,
          cache_read_percent: 0,
          input_complete: true,
          output_complete: true,
          cached_input_complete: true,
          call_count: 1,
        }),
        position: 1,
        created_at: '2026-12-22T12:00:05Z',
      },
      {
        id: 'turn-u-latest',
        session_id: session.id,
        role: 'user',
        content: 'Latest',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 2,
        created_at: '2026-12-22T12:01:00Z',
      },
      {
        id: 'turn-a-latest',
        session_id: session.id,
        role: 'assistant',
        content: 'Latest reply without usage metadata.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 3,
        created_at: '2026-12-22T12:01:05Z',
      },
    ]
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    render(<SessionChatView session={session} />)
    expect(await screen.findByText('Latest reply without usage metadata.')).toBeInTheDocument()
    expect(screen.queryByTestId('usage-footer')).not.toBeInTheDocument()
  })

  it('shows absent and partial latest usage as dashes rather than zeros', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession({ id: 'sess-usage-3' })
    server.baseState.sessions = [session]
    server.runtime.turnsBySession[session.id] = [
      {
        id: 'turn-a-partial',
        session_id: session.id,
        role: 'assistant',
        content: 'Partial usage reply.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: usageMetadata({
          input_tokens: 200,
          output_tokens: null,
          cached_input_tokens: null,
          cache_read_percent: null,
          input_complete: true,
          output_complete: false,
          cached_input_complete: false,
          call_count: 1,
        }),
        position: 0,
        created_at: '2026-12-22T12:00:05Z',
      },
    ]
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    render(<SessionChatView session={session} />)
    const footer = await screen.findByTestId('usage-footer')
    expect(footer).toHaveTextContent(/Input:\s*200/)
    expect(footer).toHaveTextContent(/Output:\s*—/)
    expect(footer).toHaveTextContent(/Cached:\s*—/)
  })
})
