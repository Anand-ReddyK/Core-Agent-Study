import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SessionResponse } from '../api/types'
import { SessionChatView } from '../components/SessionChatView'
import {
  createChunkedSseResponse,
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

  it('replaces an abandoned model suffix before the replacement reply finishes', async () => {
    const server = installRuntimeMockFetch()
    const session = makeLearnSession()
    server.baseState.sessions = [session]
    const stream = createControlledSseResponse(undefined)
    const cursor = 'run-retry:stream-retry'
    stream.response.headers.set('X-Stream-Cursor', `${cursor}:0`)
    server.runtime.onChatStream = () => stream.response
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    render(<SessionChatView session={session} />)
    await user.type(await screen.findByLabelText(/chat message/i), 'Explain MVCC{Enter}')
    const request = server.calls.find((call) => call.url.endsWith('/api/chat/stream'))
    expect(request?.body).toMatchObject({ message: 'Explain MVCC' })
    expect(request?.body).not.toHaveProperty('provider_fallback')

    const turn_id = 'turn-retry'
    let sequence = 0
    const push = (event: string, data: unknown) =>
      stream.push(`id: ${cursor}:${++sequence}\n${sseEvent(event, data)}`)
    const token = (text: string) => push('token', { text, turn_id })
    const stage = {
      stage: 'topic_context', label: 'Load topic context', status: 'done',
      timestamp: session.started_at, turn_id,
    }
    const tool = {
      call_id: 'lookup-1', name: 'lookup_note', input: { subtopic_id: 'algo-bfs' },
      output: 'Found the queue invariant.', status: 'ok',
    }
    const artifact = {
      artifact_id: 'queue-trace', title: 'Queue Trace', kind: 'markdown',
      content: '`[A] -> [B, C]`',
    }
    push('stage', stage)
    push('tool:start', { call_id: tool.call_id, name: tool.name, input: tool.input, turn_id })
    push('tool:end', { ...tool, turn_id })
    push('artifact', { ...artifact, turn_id })
    token('Earlier verified context. ')
    push('thinking', { text: 'Earlier reasoning. Abandoned reasoning.', turn_id })
    token('Abandoned answer.')
    expect(await screen.findByText('Earlier verified context. Abandoned answer.')).toBeInTheDocument()
    const trace = screen.getByTestId('live-progress-card')
    await user.click(within(trace).getByText('Reasoning…'))
    expect(within(trace).getByText('Earlier reasoning. Abandoned reasoning.')).toBeVisible()
    push('model:replace', {
      turn_id, attempt_id: 'failed-model', reason: 'ENDPOINT_UNREACHABLE',
      content: 'Earlier verified context. ', thinking: 'Earlier reasoning. ',
    })
    push('thinking', { text: 'Replacement reasoning.', turn_id })
    token('Replacement answer.')
    const content = 'Earlier verified context. Replacement answer.'
    expect(await screen.findByText(content)).toBeInTheDocument()
    expect(within(trace).getByText('Earlier reasoning. Replacement reasoning.')).toBeVisible()
    expect(screen.queryByText(/Abandoned answer|Abandoned reasoning/)).not.toBeInTheDocument()
    expect(within(trace).getByRole('listitem')).toHaveTextContent(stage.label)
    await user.click(within(trace).getByText(tool.name))
    expect(within(trace).getByText(tool.output)).toBeVisible()
    expect(screen.getByText(artifact.title)).toBeVisible()

    const turn = {
      id: turn_id, session_id: session.id, role: 'assistant', content,
      thinking: 'Earlier reasoning. Replacement reasoning.',
      tool_calls: [tool], provider_id: 'openai', model_id: 'gpt-4o-mini',
      metadata: { artifacts: [artifact], stages: [stage] },
      position: 1, created_at: session.started_at,
    }
    push('final', { turn, provider_id: 'openai', model_id: 'gpt-4o-mini', thread_id: session.id })
    push('done', { session_id: session.id })
    stream.close()
    await waitFor(() => expect(screen.queryByRole('button', { name: /stop reply/i })).not.toBeInTheDocument())
    expect(screen.getAllByText(content)).toHaveLength(1)
  })

  it('shows the authorized fallback stage live and in the finished Learn reply', async () => {
    const server = installRuntimeMockFetch()
    const session = makeLearnSession({ is_running: true })
    server.baseState.sessions = [session]
    server.runtime.activeRunBySession = {
      [session.id]: {
        run_id: 'run-fallback', status: 'running', started_at: session.started_at,
        current_stage: null, stages: [],
      },
    }
    const stream = createControlledSseResponse(undefined)
    stream.response.headers.set('X-Stream-Cursor', 'run-fallback:stream-fallback:0')
    server.runtime.onRunStream = () => stream.response
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))

    const user = userEvent.setup()
    render(<SessionChatView session={session} />)
    await screen.findByRole('button', { name: 'Stop reply' })

    const stage = {
      stage: 'provider_fallback', label: 'Using authorized fallback model', status: 'done',
      detail: 'anthropic/claude-sonnet-4-20250514', timestamp: session.started_at, turn_id: 'turn-fallback',
    }
    let sequence = 0
    const push = (event: string, data: unknown) =>
      stream.push(`id: run-fallback:stream-fallback:${++sequence}\n${sseEvent(event, data)}`)
    push('stage', stage)
    const trace = within(screen.getByTestId('live-progress-card'))
    expect(await trace.findByText(stage.detail)).toBeVisible()
    expect(trace.getByRole('listitem')).toHaveTextContent(stage.label)

    const turn = {
      id: stage.turn_id, session_id: session.id, role: 'assistant',
      content: 'The fallback completed the reply.', thinking: null, tool_calls: [],
      provider_id: 'openai', model_id: 'gpt-4o-mini', metadata: { stages: [stage] },
      position: 1, created_at: session.started_at,
    }
    push('final', { turn, provider_id: turn.provider_id, model_id: turn.model_id, thread_id: session.id })
    push('done', { session_id: session.id })
    stream.close()

    const history = await screen.findByTestId('agent-steps-history')
    await user.click(within(history).getByText('Worked'))
    expect(within(history).getByText(stage.label)).toBeVisible()
    expect(within(history).getByText(stage.detail)).toBeVisible()
  })

  it('pauses a denied fallback and retries only the selected model on the same Learn run', async () => {
    const server = installRuntimeMockFetch()
    const session = makeLearnSession({ is_running: true })
    server.baseState.sessions = [session]
    const message = 'The authorized provider is missing or disabled. Check Settings, then retry the selected model or authorize a corrected fallback for this run.'
    const code = 'PROVIDER_FALLBACK_UNAVAILABLE'
    const pause = {
      interrupt_id: 'fallback-choice',
      thread_id: session.id,
      payload: {
        type: 'provider_fallback', code, message, constraint: 'recipient_unavailable',
        primary_error_code: 'PROVIDER_UNAVAILABLE',
        actions: ['authorize_provider_fallback', 'retry_selected_model'],
      },
    }
    const envelope = {
      ...exhaustedEnvelope,
      run_id: 'run-fallback-denied',
      status: 'waiting',
      status_detail: 'provider_fallback',
      active_since: null,
      remaining_requirements: [],
      provider_fallback_outcomes: [{
        status: 'denied', provider_id: 'alternate', model_id: 'gpt-4.1-mini',
        reason: 'PROVIDER_UNAVAILABLE', constraint: 'recipient_unavailable',
      }],
    }
    const done = { session_id: session.id, thread_id: session.id, aborted: false }
    const stream = (attempt: string, events: string[]) => {
      const cursor = `${envelope.run_id}:${attempt}`
      const response = createChunkedSseResponse(events.map((event, i) => `id: ${cursor}:${i + 1}\n${event}`))
      response.headers.set('X-Stream-Cursor', `${cursor}:0`)
      return response
    }
    server.runtime.activeRunBySession = {
      [session.id]: {
        run_id: envelope.run_id, status: 'running', started_at: session.started_at,
        current_stage: null, stages: [],
      },
    }
    server.runtime.onRunStream = () => {
      server.runtime.activeRunBySession = {}
      server.runtime.pendingInterruptBySession[session.id] = pause
      return stream('initial', [
        sseEvent('stage', {
          stage: 'provider_fallback', label: 'Authorized fallback model', status: 'error',
          detail: `alternate/gpt-4.1-mini: ${message}`, timestamp: session.started_at, turn_id: 'turn-paused',
        }),
        sseEvent('error', { code, message, recoverable: true }),
        sseEvent('interrupt', { ...pause, turn_id: 'turn-paused' }),
        sseEvent('done', { ...done, turn_id: 'turn-paused', interrupted: true, run_envelope: envelope }),
      ])
    }
    let retrySettled = false
    server.runtime.onChatResume = () => {
      retrySettled = true
      server.runtime.pendingInterruptBySession[session.id] = null
      const error = 'The provider is temporarily unavailable. Try again.'
      return stream('resume', [
        sseEvent('error', { code: 'PROVIDER_UNAVAILABLE', message: error, detail: error }),
        sseEvent('done', {
          ...done, turn_id: 'turn-retried', interrupted: false,
          run_envelope: { ...envelope, status: 'failed', status_detail: 'PROVIDER_UNAVAILABLE' },
        }),
      ])
    }
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      if (retrySettled && String(input) === `/api/sessions/${session.id}/turns`) {
        return Promise.reject(new TypeError('Failed to fetch'))
      }
      return server.fetchMock(input, init)
    }))
    const openSettings = vi.fn()
    const user = userEvent.setup()
    const { unmount } = render(<SessionChatView session={session} onOpenSettings={openSettings} />)

    expect(await screen.findByText('Run paused: fallback unavailable')).toBeVisible()
    expect(screen.getByText(message)).toBeVisible()
    expect(screen.getByTestId('run-status-badge')).toHaveTextContent('Waiting for you')
    expect(screen.queryByText('Stopped')).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Chat message' })).toBeDisabled()
    expect(screen.getByRole('button', { name: /select model/i })).toBeDisabled()
    expect(screen.queryByRole('textbox', { name: 'Interrupt response' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /authorize/i })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Open Provider Settings' }))
    expect(openSettings).toHaveBeenCalledWith('providers')
    expect(server.calls.filter((call) => call.url.endsWith('/api/chat/resume'))).toHaveLength(0)

    unmount()
    render(<SessionChatView session={{ ...session, status: 'paused', is_running: false }} onOpenSettings={openSettings} />)
    await user.click(await screen.findByRole('button', { name: 'Retry selected model' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('PROVIDER_UNAVAILABLE')
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Chat message' })).toBeEnabled())
    const resumeCalls = server.calls.filter((call) => call.url.endsWith('/api/chat/resume'))
    expect(resumeCalls.map((call) => call.body)).toEqual([
      { session_id: session.id, value: { action: 'retry_selected_model' } },
    ])
    expect(server.calls.filter((call) => call.url.endsWith('/api/chat/stream'))).toHaveLength(0)
    expect(screen.queryByRole('button', { name: 'Retry selected model' })).not.toBeInTheDocument()
  })

  it.each(['replayed', 'expired'] as const)(
    'restores the %s stream without resending or accepting stale frames',
    async (outcome) => {
      const server = installRuntimeMockFetch()
      const session = makeLearnSession()
      server.baseState.sessions = [session]
      const cursor = 'run-test:attempt-current'
      const first = createControlledSseResponse(undefined)
      const second = createControlledSseResponse(undefined)
      const third = createControlledSseResponse(undefined)
      first.response.headers.set('X-Stream-Cursor', `${cursor}:0`)
      // The server can advertise the attempt's starting cursor or its latest sequence.
      second.response.headers.set('X-Stream-Cursor', `${cursor}:${outcome === 'expired' ? 0 : 2}`)
      third.response.headers.set('X-Stream-Cursor', `${cursor}:4`)
      const turn = {
        id: 'turn-result',
        session_id: session.id,
        role: 'assistant' as const,
        content: 'A single saved explanation.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 1,
        created_at: session.started_at,
      }
      const token = (text: string) => sseEvent('token', { text, turn_id: turn.id })
      const followCursors: (string | null)[] = []
      server.runtime.onChatStream = () => first.response
      vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        if (String(input) === `/api/sessions/${session.id}/run/stream`) {
          expect(init?.method).toBe('GET')
          followCursors.push(new Headers(init?.headers).get('Last-Event-ID'))
          if (followCursors.length === 1) return second.response
          if (outcome === 'replayed') return third.response
          return Response.json({ detail: 'Reload turns', error: { code: 'STREAM_CURSOR_EXPIRED' } }, { status: 409 })
        }
        return server.fetchMock(input, init)
      }))
      const user = userEvent.setup()
      render(<SessionChatView session={session} />)
      await user.type(await screen.findByLabelText(/chat message/i), 'Explain MVCC{Enter}')

      first.push(`id: ${cursor}:1\n${token('Visible prefix.')}`)
      expect(await screen.findByText('Visible prefix.')).toBeInTheDocument()
      first.close()
      await waitFor(() => expect(followCursors).toEqual([`${cursor}:1`]))
      second.push(`id: run-test:attempt-older:2\n${token('STALE')}`)
      second.push(`id: ${cursor}:1\n${token('DUPLICATE')}`)
      second.push(`id: ${cursor}:2\n${token(' Visible suffix.')}`)
      expect(await screen.findByText('Visible prefix. Visible suffix.')).toBeInTheDocument()
      expect(screen.queryByText(/STALE|DUPLICATE/)).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: /stop reply/i })).toBeEnabled()
      server.runtime.turnsBySession[session.id] = [
        { ...turn, id: 'turn-request', role: 'user', content: 'Explain MVCC', position: 0 },
        turn,
      ]
      if (outcome === 'expired') {
        server.runtime.pendingInterruptBySession[session.id] = {
          interrupt_id: 'decision-1',
          thread_id: session.id,
          payload: 'Which example should we use?',
        }
      }
      second.close()
      await waitFor(() => expect(followCursors).toEqual([`${cursor}:1`, `${cursor}:2`]))
      if (outcome === 'replayed') {
        third.push(`id: ${cursor}:3\n${sseEvent('final', {
          turn, provider_id: 'openai', model_id: 'gpt-4o-mini', thread_id: session.id,
        })}`)
        third.push(`id: ${cursor}:4\n${sseEvent('done', { session_id: session.id })}`)
        third.close()
      }

      expect(await screen.findByText(turn.content)).toBeInTheDocument()
      expect(screen.getAllByText(turn.content)).toHaveLength(1)
      expect(screen.getAllByText('Explain MVCC')).toHaveLength(1)
      expect(screen.queryByText(/Visible prefix|STALE|DUPLICATE/)).not.toBeInTheDocument()
      if (outcome === 'expired') {
        expect(await screen.findByRole('textbox', { name: 'Interrupt response' })).toBeEnabled()
      }
      expect(server.calls.filter((call) => call.url.endsWith('/api/chat/stream'))).toHaveLength(1)
    },
  )

  it.each(['missing', 'accepted'] as const)(
    'checks the transcript after the first send loses its connection (%s)',
    async (outcome) => {
      const server = installRuntimeMockFetch()
      const session = makeLearnSession()
      const prompt = 'Explain MVCC'
      const olderTurn = {
        id: 'turn-previous-user',
        session_id: session.id,
        role: 'user' as const,
        content: prompt,
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 0,
        created_at: session.started_at,
      }
      server.baseState.sessions = [session]
      server.runtime.turnsBySession[session.id] = [olderTurn]
      server.runtime.onChatStream = () => {
        if (outcome === 'accepted') {
          server.runtime.turnsBySession[session.id] = [
            olderTurn,
            { ...olderTurn, id: 'turn-new-user', position: 1 },
          ]
        }
        throw new TypeError('Failed to fetch')
      }
      vi.stubGlobal('fetch', vi.fn(server.fetchMock))
      const user = userEvent.setup()
      render(<SessionChatView session={session} />)
      await screen.findByText(prompt)
      const composer = screen.getByRole('textbox', { name: 'Chat message' })
      await user.type(composer, `${prompt}{Enter}`)
      await screen.findByRole('button', { name: 'Send' })

      if (outcome === 'missing') {
        expect(await screen.findByText(/could not confirm your submission/i)).toBeVisible()
        expect(composer).toHaveValue(prompt)
        expect(within(screen.getByTestId('session-transcript')).getAllByText(prompt)).toHaveLength(1)
        expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled()
      } else {
        expect(composer).toHaveValue('')
        expect(screen.getAllByText(prompt)).toHaveLength(2)
        expect(screen.queryByText(/could not confirm your submission/i)).not.toBeInTheDocument()
      }
      expect(server.calls.filter((call) => call.url.endsWith('/api/chat/stream'))).toHaveLength(1)
    },
  )

  it('restores the answer to a still-pending interrupt when its submission loses connection', async () => {
    const server = installRuntimeMockFetch()
    const session = makeLearnSession({ status: 'paused' })
    server.baseState.sessions = [session]
    server.runtime.pendingInterruptBySession[session.id] = {
      interrupt_id: 'choice-1',
      thread_id: session.id,
      payload: 'Which example should we use?',
    }
    server.runtime.onChatResume = () => {
      throw new TypeError('Failed to fetch')
    }
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<SessionChatView session={session} />)
    await user.type(await screen.findByRole('textbox', { name: 'Interrupt response' }), 'A queue{Enter}')
    expect(await screen.findByText(/could not confirm your submission/i)).toBeVisible()
    expect(screen.getByRole('textbox', { name: 'Interrupt response' })).toHaveValue('A queue')
    expect(screen.getByRole('button', { name: 'Resume Turn' })).toBeEnabled()
    expect(server.calls.filter((call) => call.url.endsWith('/api/chat/resume'))).toHaveLength(1)
  })

  it.each([
    {
      status: 'paused',
      detail: 'unknown_commit',
      message: 'The last operation may have changed saved work. Review saved work before starting a new turn.',
      stalledAt: ['tools'],
      canResume: false,
    },
    {
      status: 'expired',
      detail: 'deadline_seconds',
      message: 'The recovered run exhausted its original active-time allowance.',
      stalledAt: ['model'],
      canResume: false,
    },
    {
      status: 'paused',
      detail: 'admission_interrupted',
      message: 'The accepted turn did not reach a matching checkpoint. Check the transcript before sending again.',
      stalledAt: [],
      canResume: false,
    },
    {
      status: 'paused',
      detail: 'anchor_receipt_available',
      message: 'The Teaching Anchor change was saved. Resume to recover its original result.',
      stalledAt: ['dispatch_serial_tool'],
      canResume: true,
    },
    {
      status: 'paused',
      detail: 'anchor_commit_not_found',
      message: 'No Teaching Anchor change committed. Resume to continue the original operation.',
      stalledAt: ['dispatch_serial_tool'],
      canResume: true,
    },
  ])('explains $detail and offers only safe checkpoint controls', async ({
    status, detail, message, stalledAt, canResume,
  }) => {
    const server = installRuntimeMockFetch()
    const session = makeLearnSession({ status: 'paused' })
    server.baseState.sessions = [session]
    server.runtime.stalledAtBySession = { [session.id]: stalledAt }
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const response = await server.fetchMock(input, init)
      if (String(input) !== `/api/sessions/${session.id}/turns`) return response
      return Response.json({
        ...await response.json(),
        run_recovery: { status, detail, message },
      })
    }))

    render(<SessionChatView session={session} />)
    expect(await screen.findByText(message)).toBeVisible()
    const resume = screen.queryByRole('button', { name: 'Resume from Checkpoint' })
    if (canResume) {
      expect(resume).toBeEnabled()
    } else {
      expect(resume).not.toBeInTheDocument()
    }
    expect(screen.getByRole('textbox', { name: 'Chat message' })).toBeEnabled()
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
