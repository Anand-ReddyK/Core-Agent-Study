import { fireEvent, render, screen, waitFor } from '@testing-library/react'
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
    id: 'sess-pacing-1',
    subject_id: 'python',
    mode: 'learn',
    targets: ['python.gil'],
    status: 'active',
    is_running: false,
    active_stage: null,
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    thread_id: 'sess-pacing-1',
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

function assistantTurn(content: string, id = 'turn-a-1', position = 0) {
  return {
    id,
    session_id: 'sess-pacing-1',
    role: 'assistant' as const,
    content,
    thinking: null,
    tool_calls: [],
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    metadata: {},
    position,
    created_at: '2026-12-22T12:00:05Z',
  }
}

describe('Conversational pacing, Continue, and chat Markdown', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('offers Continue for a pending chunk, sends it through the normal turn path, and keeps free-form input', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession()
    server.baseState.sessions = [session]
    server.runtime.turnsBySession[session.id] = [
      assistantTurn(
        'Chunk one stops at a meaningful breakpoint and asks explicitly for continuation.\n[[continue]]',
      ),
    ]

    const streamedBodies: Array<{ message: string; session_id: string }> = []
    let replyCount = 0
    server.runtime.onChatStream = (body, signal, controller) => {
      streamedBodies.push(body as { message: string; session_id: string })
      replyCount += 1
      const reply =
        body.message === 'Continue'
          ? 'Second chunk advances from the breakpoint.'
          : 'Free-form answer stays available.'
      const existing = controller.runtime.turnsBySession[body.session_id] ?? []
      const nextTurn = assistantTurn(reply, `turn-a-new-${replyCount}`, existing.length + 1)
      controller.runtime.turnsBySession[body.session_id] = [
        ...existing,
        {
          id: `turn-u-new-${replyCount}`,
          session_id: body.session_id,
          role: 'user',
          content: body.message,
          thinking: null,
          tool_calls: [],
          provider_id: 'openai',
          model_id: 'gpt-4o-mini',
          metadata: {},
          position: existing.length,
          created_at: '2026-12-22T12:01:00Z',
        },
        nextTurn,
      ]
      const controlled = createControlledSseResponse(signal)
      controlled.push(sseEvent('token', { text: reply, turn_id: nextTurn.id }))
      controlled.push(
        sseEvent('final', {
          turn: nextTurn,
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

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    render(<SessionChatView session={session} fullHeight />)

    expect(
      await screen.findByText(/Chunk one stops at a meaningful breakpoint/),
    ).toBeInTheDocument()
    expect(screen.queryByText(/\[\[continue\]\]/i)).not.toBeInTheDocument()
    const continueButton = await screen.findByRole('button', { name: /^continue$/i })

    const composer = screen.getByLabelText(/chat message/i) as HTMLTextAreaElement
    await user.type(composer, 'What about recursion?')
    await user.click(continueButton)

    await waitFor(() => expect(streamedBodies).toHaveLength(1))
    expect(streamedBodies[0]).toMatchObject({
      session_id: session.id,
      message: 'Continue',
    })
    expect(composer).toHaveValue('What about recursion?')
    expect(
      await screen.findByText('Second chunk advances from the breakpoint.'),
    ).toBeInTheDocument()
    await waitFor(() =>
      expect(
        screen.queryByRole('button', { name: /^continue$/i }),
      ).not.toBeInTheDocument(),
    )

    // Free-form follow-up still goes through the same normal turn path.
    await user.type(composer, '{Enter}')
    await waitFor(() => expect(streamedBodies).toHaveLength(2))
    expect(streamedBodies[1].message).toBe('What about recursion?')
    expect(await screen.findByText('Free-form answer stays available.')).toBeInTheDocument()
  })

  it('does not offer Continue without a pending chunk or in closed read-only history', async () => {
    const server = installRuntimeMockFetch()
    const active = makeSession()
    const closed = makeSession({ id: 'sess-pacing-closed', status: 'closed' })
    server.baseState.sessions = [active, closed]
    server.runtime.turnsBySession[active.id] = [assistantTurn('Finished chunk without a pending marker.')]
    server.runtime.turnsBySession[closed.id] = [
      assistantTurn('Historical chunk.\n[[continue]]', 'turn-closed', 0),
    ]

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const { unmount } = render(<SessionChatView session={active} />)
    expect(await screen.findByText('Finished chunk without a pending marker.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^continue$/i })).not.toBeInTheDocument()
    unmount()

    render(<SessionChatView session={closed} />)
    expect(await screen.findByText('Historical chunk.')).toBeInTheDocument()
    expect(screen.queryByText(/\[\[continue\]\]/i)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^continue$/i })).not.toBeInTheDocument()
  })

  it('renders mid-line headings in historical chat Markdown without rewriting stored text or literal code', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession()
    server.baseState.sessions = [session]
    const raw = [
      'The GIL is a per-interpreter lock in CPython that serializes bytecode execution. ## Why the GIL Exists',
      'Reference counting and object allocation touch shared interpreter state, so only one thread runs Python bytecode at a time.',
      'It still matters for CPU-bound threads, but `x = x + 1` is not atomic since it is multiple bytecodes.## What It Does Not Protect',
      'The GIL does not make a multi-step operation atomic, and `## inside code` or `C#` or [docs](https://example.test/#fragment) stay literal.',
      '',
      '```python',
      '# Python comment, not a heading',
      'x = x + 1  # ## also not a heading',
      '```',
    ].join('\n')
    server.runtime.turnsBySession[session.id] = [assistantTurn(raw)]

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    render(<SessionChatView session={session} />)

    expect(
      await screen.findByRole('heading', { name: 'Why the GIL Exists', level: 2 }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('heading', { name: 'What It Does Not Protect', level: 2 }),
    ).toBeInTheDocument()
    expect(
      screen.queryByRole('heading', { name: /Python comment/i }),
    ).not.toBeInTheDocument()

    const codeBlocks = document.querySelectorAll('pre code')
    expect(codeBlocks).toHaveLength(1)
    expect(codeBlocks[0].textContent).toContain('# Python comment, not a heading')
    expect(codeBlocks[0].textContent).toContain('x = x + 1  # ## also not a heading')
    expect(screen.getByText('## inside code')).toBeInTheDocument()
    expect(screen.getByText('C#')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'docs' })).toHaveAttribute(
      'href',
      'https://example.test/#fragment',
    )
    expect(server.runtime.turnsBySession[session.id][0].content).toBe(raw)
  })

  it('grows the composer upward to a bounded height and then scrolls while keeping the transcript usable', async () => {
    const server = installRuntimeMockFetch()
    const session = makeSession()
    server.baseState.sessions = [session]
    server.runtime.turnsBySession[session.id] = [assistantTurn('Earlier lesson stays visible.')]

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    render(<SessionChatView session={session} fullHeight />)

    expect(await screen.findByText('Earlier lesson stays visible.')).toBeInTheDocument()
    const composer = screen.getByLabelText(/chat message/i) as HTMLTextAreaElement
    Object.defineProperty(composer, 'scrollHeight', {
      configurable: true,
      get: () => Math.max(32, composer.value.split('\n').length * 40),
    })

    fireEvent.change(composer, { target: { value: 'line 1\nline 2' } })
    await waitFor(() => {
      expect(parseFloat(composer.style.height)).toBe(80)
    })
    expect(composer.style.overflowY).toBe('hidden')

    fireEvent.change(composer, {
      target: { value: Array.from({ length: 12 }, (_, i) => `line ${i + 1}`).join('\n') },
    })
    await waitFor(() => {
      expect(composer.style.overflowY).toBe('auto')
    })
    expect(parseFloat(composer.style.height)).toBeLessThanOrEqual(220)
    expect(parseFloat(composer.style.height)).toBeLessThan(12 * 40)
    expect(screen.getByText('Earlier lesson stays visible.')).toBeInTheDocument()
    expect(screen.getByTestId('session-transcript').className).toContain('overflow-y-auto')
  })
})
