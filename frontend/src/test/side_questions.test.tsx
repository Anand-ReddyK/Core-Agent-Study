import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SessionResponse } from '../api/types'
import type { Interaction } from '../api/interactions'
import type { SessionTurnOut } from '../api/runtimeTypes'
import { SessionChatView } from '../components/SessionChatView'
import { SettingsModal } from '../components/SettingsModal'
import {
  createControlledSseResponse,
  installRuntimeMockFetch,
  sseEvent,
  type RuntimeMockController,
} from './mockRuntimeApi'

function makeSession(overrides: Partial<SessionResponse> = {}): SessionResponse {
  return {
    id: 'sess-sq-1',
    subject_id: 'algorithms-lab',
    mode: 'learn',
    targets: ['algo-bfs'],
    status: 'active',
    is_running: false,
    active_stage: null,
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    thread_id: 'sess-sq-1',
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

function turn(overrides: Partial<SessionTurnOut> & { id: string; position: number }): SessionTurnOut {
  return {
    session_id: 'sess-sq-1',
    role: 'assistant',
    content: '',
    thinking: null,
    tool_calls: [],
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    metadata: {},
    created_at: '2026-12-22T12:00:01Z',
    ...overrides,
  }
}

function nextPosition(turns: SessionTurnOut[]): number {
  return turns.reduce((max, item) => Math.max(max, item.position), -1) + 1
}

function installSideQuestionHandler(controller: RuntimeMockController) {
  const requests: Array<Record<string, unknown>> = []
  const state = { failMain: false }
  controller.runtime.onChatStream = (body, signal, ctrl) => {
    requests.push(body as unknown as Record<string, unknown>)
    const existing = [...(ctrl.runtime.turnsBySession[body.session_id] ?? [])].sort(
      (a, b) => a.position - b.position,
    )
    const controlled = createControlledSseResponse(signal)
    const session = body.session_id
    if (body.side_question) {
      const groupId = body.side_question.group_id ?? 'sq-test-group'
      const quote = body.side_question.quote
      const quoteOut =
        typeof quote === 'string'
          ? { text: quote, turn_id: null }
          : quote && typeof quote === 'object'
            ? { text: quote.text ?? '', turn_id: quote.turn_id ?? null }
            : undefined
      const userTurn = turn({
        id: `side-user-${existing.length}`,
        role: 'user',
        content: body.message,
        position: nextPosition(existing),
        metadata: {
          side_question_group_id: groupId,
          ...(quoteOut ? { quote: quoteOut } : {}),
        },
      })
      const assistantTurn = turn({
        id: `side-assistant-${existing.length}`,
        content: 'Version chains let readers see a consistent snapshot.',
        position: userTurn.position + 1,
        metadata: {
          side_question_group_id: groupId,
          ...(quoteOut ? { quote: quoteOut } : {}),
        },
      })
      ctrl.runtime.turnsBySession[session] = [...existing, userTurn, assistantTurn]
      controlled.push(
        sseEvent('token', {
          text: assistantTurn.content,
          turn_id: assistantTurn.id,
        }),
      )
      controlled.push(
        sseEvent('final', {
          turn: assistantTurn,
          provider_id: 'openai',
          model_id: 'gpt-4o-mini',
          thread_id: session,
        }),
      )
      controlled.push(
        sseEvent('done', {
          session_id: session,
          thread_id: session,
          interrupted: false,
          aborted: false,
        }),
      )
      controlled.close()
      return controlled.response
    }

    const mainQuote =
      body.quote && typeof body.quote === 'object'
        ? { text: body.quote.text ?? '', turn_id: body.quote.turn_id ?? null }
        : typeof body.quote === 'string'
          ? { text: body.quote, turn_id: null }
          : undefined
    const userTurn = turn({
      id: `main-user-${existing.length}`,
      role: 'user',
      content: body.message,
      position: nextPosition(existing),
      metadata: mainQuote ? { quote: mainQuote } : {},
    })
    if (state.failMain) {
      const abortedTurn = turn({
        id: `main-error-${existing.length}`,
        content: 'Failed: provider exploded',
        position: userTurn.position + 1,
        metadata: { aborted: true, error_code: 'STREAM_ERROR' },
      })
      ctrl.runtime.turnsBySession[session] = [...existing, userTurn, abortedTurn]
      controlled.push(
        sseEvent('error', {
          code: 'STREAM_ERROR',
          message: 'provider exploded',
          detail: 'provider exploded',
        }),
      )
      controlled.push(
        sseEvent('done', {
          session_id: session,
          thread_id: session,
          interrupted: false,
          aborted: false,
        }),
      )
      controlled.close()
      return controlled.response
    }
    const assistantTurn = turn({
      id: `main-assistant-${existing.length}`,
      content: 'Back on the main lesson about BFS.',
      position: userTurn.position + 1,
      metadata: {},
    })
    ctrl.runtime.turnsBySession[session] = [...existing, userTurn, assistantTurn]
    controlled.push(
      sseEvent('token', { text: assistantTurn.content, turn_id: assistantTurn.id }),
    )
    controlled.push(
      sseEvent('final', {
        turn: assistantTurn,
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        thread_id: session,
      }),
    )
    controlled.push(
      sseEvent('done', {
        session_id: session,
        thread_id: session,
        interrupted: false,
        aborted: false,
      }),
    )
    controlled.close()
    return controlled.response
  }
  return { requests, state }
}

describe('Side Questions sidebar, grouping, freeze, and read-only history', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('pauses an open Side Question until the pending Learn question is answered', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession()
    const question: Interaction = {
      version: 1,
      id: 'bfs-question',
      revision: 1,
      kind: 'question',
      status: 'pending',
      subject_id: session.subject_id,
      session_id: session.id,
      run_id: 'learn-run',
      objective: 'Practice BFS',
      prompt: 'Why does BFS use a queue?',
      blocking: true,
      question_type: 'understanding_check',
      instructions: null,
      allowed_answers: ['text'],
      choices: [],
      feedback: null,
      history: [],
      resolution: null,
    }
    let current = question
    server.baseState.sessions = [session]
    server.runtime.turnsBySession[session.id] = [
      turn({ id: 'main', content: 'BFS visits neighbors in layers.', position: 0 }),
      turn({
        id: 'side-user',
        role: 'user',
        position: 1,
        content: 'What is a layer?',
        metadata: { side_question_group_id: 'sq-layers' },
      }),
    ]
    const { requests } = installSideQuestionHandler(server)
    server.runtime.onChatResume = (_request, signal) => {
      const resolution = { action: 'answer' as const, revision: 1, answer: { kind: 'text' as const, value: 'First in, first out.' } }
      current = { ...question, status: 'resolved', resolution, history: [resolution] }
      const stream = createControlledSseResponse(signal)
      stream.push(sseEvent('interaction', current))
      stream.push(sseEvent('done', { session_id: session.id, thread_id: session.id, interrupted: false, aborted: false }))
      stream.close()
      return stream.response
    }
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const response = await server.fetchMock(input, init)
      if (!String(input).endsWith('/turns')) return response
      return Response.json({ ...await response.json(), interactions: [current] })
    }))
    const user = userEvent.setup()

    render(<SessionChatView session={session} />)
    const card = await screen.findByRole('region', { name: 'Understanding check' })
    await user.click(screen.getByRole('button', { name: /side question: what is a layer/i }))
    const sidebar = within(await screen.findByTestId('side-questions-sidebar'))
    const composer = sidebar.getByLabelText('Side question message')
    const send = sidebar.getByRole('button', { name: 'Send side question' })
    expect(composer).toBeDisabled()
    expect(send).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Ask in Side Question' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Quote reply' })).toBeEnabled()
    fireEvent.submit(send.closest('form')!)
    expect(requests).toHaveLength(0)

    await user.type(within(card).getByRole('textbox', { name: 'Your answer' }), 'First in, first out.')
    await user.click(within(card).getByRole('button', { name: 'Submit answer' }))
    await waitFor(() => expect(composer).toBeEnabled())
    await user.type(composer, 'What is the next layer?')
    await user.click(send)
    expect(requests).toEqual([expect.objectContaining({
      message: 'What is the next layer?',
      side_question: { group_id: 'sq-layers' },
    })])
  })

  it('restores the Side Question and its quote when a disconnected send was not saved', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession()
    const summary = 'MVCC keeps row versions with transaction IDs.'
    server.baseState.sessions = [session]
    server.runtime.turnsBySession[session.id] = [turn({ id: 'turn-main-a', content: summary, position: 0 })]
    server.runtime.onChatStream = () => {
      throw new TypeError('Failed to fetch')
    }
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<SessionChatView session={session} />)
    await screen.findByText(summary)
    await user.click(screen.getByRole('button', { name: /^ask in side question$/i }))
    const sidebar = within(await screen.findByTestId('side-questions-sidebar'))
    await user.type(sidebar.getByLabelText('Side question message'), 'Why keep old row versions?')
    await user.click(sidebar.getByRole('button', { name: /send side question/i }))

    expect(await screen.findByText(/could not confirm your submission/i)).toBeVisible()
    expect(sidebar.getByLabelText('Side question message')).toHaveValue('Why keep old row versions?')
    expect(sidebar.getByTestId('side-question-pending-quote')).toHaveTextContent(summary)
    expect(server.calls.filter((call) => call.url.endsWith('/api/chat/stream'))).toHaveLength(1)
  })

  it('quotes a reply, sends a same-conversation side question in the sidebar, and freezes after a main send', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession()
    server.baseState.sessions = [session]
    const mainAssistant = turn({
      id: 'turn-main-a',
      content: 'MVCC keeps row versions with transaction IDs.',
      position: 1,
    })
    server.runtime.turnsBySession[session.id] = [
      turn({ id: 'turn-main-u', role: 'user', content: 'Teach me MVCC.', position: 0 }),
      mainAssistant,
    ]
    const handles = installSideQuestionHandler(server)
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<SessionChatView session={session} />)
    expect(await screen.findByText('MVCC keeps row versions with transaction IDs.')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /^ask in side question$/i }))
    const sidebar = await screen.findByTestId('side-questions-sidebar')
    expect(within(sidebar).getByTestId('side-question-pending-quote')).toHaveTextContent(
      'MVCC keeps row versions with transaction IDs.',
    )

    const sideComposer = within(sidebar).getByLabelText('Side question message')
    await user.type(sideComposer, 'Why keep old row versions?')
    await user.click(within(sidebar).getByRole('button', { name: /send side question/i }))

    await waitFor(() => expect(handles.requests).toHaveLength(1))
    const sideRequest = handles.requests[0] as {
      side_question?: {
        group_id?: string
        quote?: { text: string; turn_id?: string | null }
      }
    }
    expect(sideRequest.side_question?.quote).toEqual({
      text: 'MVCC keeps row versions with transaction IDs.',
      turn_id: 'turn-main-a',
    })
    expect(sideRequest.side_question?.group_id).toMatch(/^sq-/)
    expect(
      await within(sidebar).findByText('Version chains let readers see a consistent snapshot.'),
    ).toBeInTheDocument()
    // The side turn stays out of the main transcript but has a clickable marker there.
    const mainTranscript = screen.getByLabelText(`Session chat for ${session.id}`)
    expect(within(mainTranscript).queryByText('Why keep old row versions?')).not.toBeInTheDocument()
    const marker = await screen.findByRole('button', {
      name: /side question: why keep old row versions/i,
    })
    expect(marker).toBeInTheDocument()

    // Close and reopen the same sidebar from the timeline marker.
    await user.click(within(sidebar).getByRole('button', { name: /close side question sidebar/i }))
    expect(screen.queryByTestId('side-questions-sidebar')).not.toBeInTheDocument()
    await user.click(marker)
    const reopened = await screen.findByTestId('side-questions-sidebar')
    expect(within(reopened).getByText('Version chains let readers see a consistent snapshot.')).toBeInTheDocument()

    // A successful main send freezes the detour; the old sidebar reopens read-only.
    const mainComposer = screen.getByLabelText('Chat message')
    await user.type(mainComposer, 'Back to the main lesson.{Enter}')
    await waitFor(() => expect(handles.requests).toHaveLength(2))
    expect(handles.requests[1].side_question).toBeUndefined()
    expect(await screen.findByText('Back on the main lesson about BFS.')).toBeInTheDocument()
    await waitFor(() =>
      expect(within(reopened).getByTestId('side-question-read-only')).toHaveTextContent(
        /read-only/i,
      ),
    )
    expect(within(reopened).getByLabelText('Side question message')).toBeDisabled()
    expect(
      await screen.findByRole('button', {
        name: /side question: why keep old row versions/i,
      }),
    ).toHaveTextContent(/read-only/i)
  })

  it('keeps the sidebar writable after a failed main send and allows a new quoted side question', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession()
    server.baseState.sessions = [session]
    server.runtime.turnsBySession[session.id] = [
      turn({ id: 'turn-main-u', role: 'user', content: 'Start.', position: 0 }),
      turn({
        id: 'turn-main-a',
        content: 'The first explanation.',
        position: 1,
      }),
    ]
    const handles = installSideQuestionHandler(server)
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    render(<SessionChatView session={session} />)
    expect(await screen.findByText('The first explanation.')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /^ask in side question$/i }))
    let sidebar = await screen.findByTestId('side-questions-sidebar')
    await user.type(within(sidebar).getByLabelText('Side question message'), 'First detour')
    await user.click(within(sidebar).getByRole('button', { name: /send side question/i }))
    await waitFor(() => expect(handles.requests).toHaveLength(1))
    await within(sidebar).findByText('Version chains let readers see a consistent snapshot.')

    // Failed main send: no freeze, so the same sidebar remains writable.
    handles.state.failMain = true
    await user.type(screen.getByLabelText('Chat message'), 'Failing main{Enter}')
    await waitFor(() => expect(handles.requests).toHaveLength(2))
    await screen.findByText(/provider exploded/)
    sidebar = screen.getByTestId('side-questions-sidebar')
    expect(within(sidebar).queryByTestId('side-question-read-only')).not.toBeInTheDocument()
    expect(within(sidebar).getByLabelText('Side question message')).toBeEnabled()
    await user.type(within(sidebar).getByLabelText('Side question message'), 'Still asking')
    await user.click(within(sidebar).getByRole('button', { name: /send side question/i }))
    await waitFor(() => expect(handles.requests).toHaveLength(3))
    const third = handles.requests[2] as {
      side_question?: { group_id?: string; quote?: unknown }
    }
    const first = handles.requests[0] as { side_question?: { group_id?: string } }
    expect(third.side_question?.group_id).toBe(first.side_question?.group_id)
    expect(third.side_question?.quote).toBeUndefined()

    // The now-successful main send freezes that detour.
    handles.state.failMain = false
    await user.type(screen.getByLabelText('Chat message'), 'Successful main{Enter}')
    await waitFor(() => expect(handles.requests).toHaveLength(4))
    await screen.findByText('Back on the main lesson about BFS.')
    await waitFor(() =>
      expect(screen.getByTestId('side-question-read-only')).toBeInTheDocument(),
    )
  })

  it('reopens a frozen sidebar read-only from persisted history, including a closed session', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession({ status: 'closed' })
    server.baseState.sessions = [session]
    server.runtime.turnsBySession[session.id] = [
      turn({ id: 'turn-main-u', role: 'user', content: 'Start.', position: 0 }),
      turn({ id: 'turn-main-a', content: 'Main reply to quote.', position: 1 }),
      turn({
        id: 'side-user',
        role: 'user',
        content: 'Historical detour',
        position: 2,
        metadata: {
          side_question_group_id: 'sq-history',
          quote: { text: 'Main reply to quote.', turn_id: 'turn-main-a' },
        },
      }),
      turn({
        id: 'side-assistant',
        content: 'Historical side answer.',
        position: 3,
        metadata: { side_question_group_id: 'sq-history' },
      }),
    ]
    server.runtime.sideQuestionGroupsBySession = {
      [session.id]: [
        {
          id: 'sq-history',
          title: 'Historical detour',
          status: 'frozen',
          frozen: true,
          frozen_at: '2026-12-22T12:05:00Z',
          quote: { text: 'Main reply to quote.', turn_id: 'turn-main-a' },
          anchor_turn_id: 'turn-main-a',
          created_at: '2026-12-22T12:01:00Z',
        },
      ],
    }
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))

    render(<SessionChatView session={session} />)
    expect(await screen.findByText('Main reply to quote.')).toBeInTheDocument()
    expect(screen.queryByText('Historical side answer.')).not.toBeInTheDocument()
    const marker = await screen.findByRole('button', {
      name: /side question: historical detour/i,
    })
    const user = userEvent.setup()
    await user.click(marker)
    const sidebar = await screen.findByTestId('side-questions-sidebar')
    expect(within(sidebar).getByText('Historical side answer.')).toBeInTheDocument()
    expect(within(sidebar).getByTestId('side-question-read-only')).toHaveTextContent(/read-only/i)
    expect(within(sidebar).getByLabelText('Side question message')).toBeDisabled()
    expect(within(sidebar).getByRole('button', { name: /send side question/i })).toBeDisabled()
  })

  it('quotes a selected excerpt from a reply', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession()
    server.baseState.sessions = [session]
    server.runtime.turnsBySession[session.id] = [
      turn({ id: 'turn-main-u', role: 'user', content: 'Explain.', position: 0 }),
      turn({
        id: 'turn-main-a',
        content: 'Snapshot isolation still permits write skew.',
        position: 1,
      }),
    ]
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    render(<SessionChatView session={session} />)
    const answer = await screen.findByText('Snapshot isolation still permits write skew.')
    const selection = {
      toString: () => 'write skew',
      anchorNode: answer,
      removeAllRanges: vi.fn(),
    } as unknown as Selection
    vi.spyOn(window, 'getSelection').mockReturnValue(selection)
    fireEvent.mouseUp(answer)
    const quoteSelection = await screen.findByRole('button', { name: /ask selection in side question/i })
    fireEvent.click(quoteSelection)
    const sidebar = await screen.findByTestId('side-questions-sidebar')
    expect(within(sidebar).getByTestId('side-question-pending-quote')).toHaveTextContent('write skew')
    expect(within(sidebar).queryByText('Snapshot isolation still permits write skew.')).not.toBeInTheDocument()
  })

  it('quotes a reply into the main composer and sends top-level quote metadata', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession()
    server.baseState.sessions = [session]
    server.runtime.turnsBySession[session.id] = [
      turn({ id: 'turn-main-u', role: 'user', content: 'Start.', position: 0 }),
      turn({
        id: 'turn-main-a',
        content: 'MVCC keeps row versions with transaction IDs.',
        position: 1,
      }),
    ]
    const handles = installSideQuestionHandler(server)
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    render(<SessionChatView session={session} />)
    await screen.findByText('MVCC keeps row versions with transaction IDs.')

    await user.click(screen.getByRole('button', { name: /quote reply/i }))
    const pending = await screen.findByTestId('main-chat-pending-quote')
    expect(pending).toHaveTextContent('MVCC keeps row versions with transaction IDs.')
    expect(screen.queryByTestId('side-questions-sidebar')).not.toBeInTheDocument()

    const composer = screen.getByLabelText('Chat message')
    await user.type(composer, 'Explain row versions{Enter}')
    await waitFor(() => expect(handles.requests).toHaveLength(1))
    expect(handles.requests[0]).toMatchObject({
      message: 'Explain row versions',
      quote: {
        text: 'MVCC keeps row versions with transaction IDs.',
        turn_id: 'turn-main-a',
      },
    })
    expect(handles.requests[0].side_question).toBeUndefined()
    expect(screen.queryByTestId('main-chat-pending-quote')).not.toBeInTheDocument()

    const mainTranscript = screen.getByLabelText(`Session chat for ${session.id}`)
    expect(await within(mainTranscript).findByTestId('main-turn-quote')).toHaveTextContent(
      'MVCC keeps row versions with transaction IDs.',
    )
  })

  it('can remove a pending main quote before sending', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession()
    server.baseState.sessions = [session]
    server.runtime.turnsBySession[session.id] = [
      turn({ id: 'turn-main-u', role: 'user', content: 'Start.', position: 0 }),
      turn({ id: 'turn-main-a', content: 'Quote me.', position: 1 }),
    ]
    const handles = installSideQuestionHandler(server)
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    render(<SessionChatView session={session} />)
    await screen.findByText('Quote me.')
    await user.click(screen.getByRole('button', { name: /quote reply/i }))
    await user.click(screen.getByRole('button', { name: /remove main quote/i }))
    expect(screen.queryByTestId('main-chat-pending-quote')).not.toBeInTheDocument()
    await user.type(screen.getByLabelText('Chat message'), 'Plain follow-up{Enter}')
    await waitFor(() => expect(handles.requests).toHaveLength(1))
    expect(handles.requests[0].quote).toBeUndefined()
  })

  it('configures the optional side question title model in settings', async () => {
    const server = installRuntimeMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    render(<SettingsModal open onOpenChange={vi.fn()} />)
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('tab', { name: /side questions/i }))
    expect(await within(dialog).findByText(/not configured/i)).toBeInTheDocument()
    await user.selectOptions(
      within(dialog).getByLabelText(/side question title provider/i),
      'openai',
    )
    const modelInput = within(dialog).getByLabelText(/side question title model/i)
    await user.clear(modelInput)
    await user.type(modelInput, 'gpt-4o-mini')
    await user.click(within(dialog).getByRole('button', { name: /save title settings/i }))
    await waitFor(() =>
      expect(server.runtime.sideQuestionTitleSettings).toEqual({
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        configured: true,
      }),
    )
    expect(await within(dialog).findByText(/title model saved/i)).toBeInTheDocument()
  })
})
