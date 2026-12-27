import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { ApiError, api } from '../api/client'
import type { ChatStreamEvent, ChatStreamRequest } from '../api/runtimeTypes'
import { streamChat } from '../api/sse'
import { ModelPickerPopover } from '../components/ModelPickerPopover'
import {
  createChunkedSseResponse,
  createControlledSseResponse,
  installRuntimeMockFetch,
  sseEvent,
} from './mockRuntimeApi'

function installStudyRuntimeMockFetch() {
  const server = installRuntimeMockFetch()
  server.baseState.sessions[0].mode = 'study'
  return server
}

describe('Spec 2 runtime API client & SSE parser', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('extracts structured error.code, provider_id, and field on ApiError while keeping detail', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            detail: 'API key is missing for OpenAI.',
            error: {
              code: 'MISSING_API_KEY',
              message: 'API key is missing for OpenAI.',
              provider_id: 'openai',
              field: 'api_key',
            },
          }),
          { status: 400, headers: { 'Content-Type': 'application/json' } },
        ),
      ),
    )

    let caught: unknown = null
    try {
      await api.providers.test('openai')
    } catch (err) {
      caught = err
    }

    expect(caught).toBeInstanceOf(ApiError)
    const err = caught as ApiError
    expect(err.status).toBe(400)
    expect(err.detail).toBe('API key is missing for OpenAI.')
    expect(err.code).toBe('MISSING_API_KEY')
    expect(err.providerId).toBe('openai')
    expect(err.field).toBe('api_key')
  })

  it('parses chunked SSE frames split mid-header, mid-JSON, and multi-line data across read() calls', async () => {
    const rawStream = [
      ': keep-alive comment\r\n\r\n',
      'event: thin',
      'king\r\ndata: {"text":"Let me ',
      'think.","turn_id":"t1"}\r\n\r\n',
      'event: tool:start\n',
      'data: {"call_id":"c1","name":"lookup",',
      '\ndata: "input":{"q":"bfs"},"turn_id":"t1"}\n\n',
      'event: token\ndata: {"text":"Hello ","turn_id":"t1"}\n\n',
      sseEvent('artifact', {
        artifact_id: 'art-1',
        title: 'Trace',
        kind: 'markdown',
        content: '`O(V+E)`',
        turn_id: 't1',
      }),
      sseEvent('done', {
        session_id: 'sess-1',
        thread_id: 'sess-1',
        interrupted: false,
        aborted: false,
      }),
    ]

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => createChunkedSseResponse(rawStream)),
    )

    const events: ChatStreamEvent[] = []
    const result = await streamChat(
      { session_id: 'sess-1', message: 'hi', provider_id: 'openai', model_id: 'gpt-4o-mini' },
      { onEvent: (ev) => events.push(ev) },
    )

    expect(result.aborted).toBe(false)
    expect(events).toEqual([
      { type: 'thinking', data: { text: 'Let me think.', turn_id: 't1' } },
      {
        type: 'tool:start',
        data: { call_id: 'c1', name: 'lookup', input: { q: 'bfs' }, turn_id: 't1' },
      },
      { type: 'token', data: { text: 'Hello ', turn_id: 't1' } },
      {
        type: 'artifact',
        data: {
          artifact_id: 'art-1',
          title: 'Trace',
          kind: 'markdown',
          content: '`O(V+E)`',
          turn_id: 't1',
        },
      },
      {
        type: 'done',
        data: {
          session_id: 'sess-1',
          thread_id: 'sess-1',
          interrupted: false,
          aborted: false,
        },
      },
    ])
  })

  it('surfaces pre-stream non-2xx JSON errors as structured ApiError', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            detail: 'Invalid API key',
            error: { code: 'INVALID_API_KEY', message: 'Invalid API key', provider_id: 'openai' },
          }),
          { status: 401, headers: { 'Content-Type': 'application/json' } },
        ),
      ),
    )

    await expect(
      streamChat(
        { session_id: 'sess-1', message: 'hello' },
        { onEvent: () => {} },
      ),
    ).rejects.toMatchObject({
      name: 'ApiError',
      status: 401,
      code: 'INVALID_API_KEY',
      detail: 'Invalid API key',
    })
  })

  it('posts a fallback grant when explicitly supplied by the caller', async () => {
    const server = installRuntimeMockFetch()
    const session = server.baseState.sessions[0]
    server.runtime.onChatStream = () =>
      createChunkedSseResponse([sseEvent('done', { session_id: session.id })])
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const request = {
      session_id: session.id,
      message: 'Explain BFS',
      provider_fallback: {
        provider_id: 'anthropic',
        provider_updated_at: '2026-12-27T12:00:00Z',
        model_id: 'claude-sonnet-4-20250514',
        subject_id: session.subject_id,
        data_scope: 'learn_session_context',
        capabilities: ['tool_calling', 'structured_output'],
        max_estimated_cost_usd: 0.05,
      },
    } satisfies ChatStreamRequest

    await streamChat(request, { onEvent: () => {} })

    expect(server.calls.find((call) => call.url.endsWith('/api/chat/stream'))?.body).toEqual(request)
  })

  it('cancels stream cleanly on AbortSignal without throwing', async () => {
    let aborted = false
    const ac = new AbortController()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url, init) => {
        const controlled = createControlledSseResponse(
          init?.signal as AbortSignal | undefined,
          () => {
            aborted = true
          },
        )
        setTimeout(() => {
          controlled.push(sseEvent('token', { text: 'Part 1', turn_id: 't1' }))
          setTimeout(() => ac.abort(), 5)
        }, 0)
        return controlled.response
      }),
    )

    const events: ChatStreamEvent[] = []
    const result = await streamChat(
      { session_id: 'sess-1', message: 'go' },
      { onEvent: (ev) => events.push(ev) },
      ac.signal,
    )

    expect(result.aborted).toBe(true)
    expect(aborted).toBe(true)
    expect(events).toEqual([{ type: 'token', data: { text: 'Part 1', turn_id: 't1' } }])
  })
})

describe('SettingsModal (providers & web search)', () => {
  beforeEach(() => {
    window.location.hash = '#/'
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('adds, edits (preserving masked key when blank), tests (success + actionable error), and deletes a custom openai_compatible provider', async () => {
    const server = installRuntimeMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<App />)
    await screen.findByText('Algorithms Lab')

    await user.click(screen.getByRole('button', { name: 'Settings' }))
    const dialog = await screen.findByRole('dialog')
    const openaiCard = await within(dialog).findByTestId('provider-card-openai')
    expect(within(openaiCard).getByText('••••9999')).toBeInTheDocument()

    // Add custom OpenAI-compatible provider
    await user.click(within(dialog).getByRole('button', { name: /add provider/i }))
    await user.selectOptions(within(dialog).getByLabelText(/provider kind/i), 'openai_compatible')
    await user.type(within(dialog).getByLabelText(/display name/i), 'OpenCode Zen')
    await user.type(within(dialog).getByLabelText(/provider id/i), 'opencode-zen')
    await user.type(within(dialog).getByLabelText(/base url/i), 'https://opencode.ai/zen/v1')
    await user.type(within(dialog).getByLabelText(/^api key$/i), 'sk-zen-supersecret-5678')
    await user.type(within(dialog).getByLabelText(/default model/i), 'qwen3-coder')

    await user.click(within(dialog).getByRole('button', { name: /add header/i }))
    await user.type(within(dialog).getByLabelText(/header name 1/i), 'X-Custom-Client')
    await user.type(within(dialog).getByLabelText(/header value 1/i), 'study-workbench')

    await user.click(within(dialog).getByRole('button', { name: /save provider/i }))

    const card = await within(dialog).findByTestId('provider-card-opencode-zen')
    expect(within(card).getByText('OpenCode Zen')).toBeInTheDocument()
    expect(within(card).getByText('••••5678')).toBeInTheDocument()
    expect(dialog.textContent).not.toContain('sk-zen-supersecret-5678')

    // Edit provider leaving API key blank -> key must be preserved on backend
    await user.click(within(card).getByRole('button', { name: /edit/i }))
    const modelInput = within(dialog).getByLabelText(/default model/i)
    await user.clear(modelInput)
    await user.type(modelInput, 'deepseek-v3')
    await user.click(within(dialog).getByRole('button', { name: /save provider/i }))

    await waitFor(() => {
      expect(server.runtime.providers.find((p) => p.id === 'opencode-zen')?.default_model).toBe(
        'deepseek-v3',
      )
    })
    expect(server.runtime.providers.find((p) => p.id === 'opencode-zen')?.api_key).toBe(
      'sk-zen-supersecret-5678',
    )
    const patchCall = server.calls.find(
      (c) => c.method === 'PATCH' && c.url === '/api/providers/opencode-zen',
    )
    expect(patchCall?.body).not.toHaveProperty('api_key')

    // Test provider (success)
    await user.click(within(card).getByRole('button', { name: /test/i }))
    expect(await within(card).findByText(/42 ms/i)).toBeInTheDocument()

    // Test provider (actionable error)
    server.runtime.testResultOverrides['opencode-zen'] = {
      status: 401,
      body: {
        ok: false,
        provider_id: 'opencode-zen',
        latency_ms: 88,
        model_count: null,
        detail: 'API key was rejected by upstream.',
        error: {
          code: 'INVALID_API_KEY',
          message: 'API key was rejected by upstream.',
          provider_id: 'opencode-zen',
        },
      },
    }
    await user.click(within(card).getByRole('button', { name: /test/i }))
    expect(await within(card).findByText(/INVALID_API_KEY/)).toBeInTheDocument()

    // Delete provider with inline confirmation
    await user.click(within(card).getByRole('button', { name: /delete/i }))
    await user.click(within(card).getByRole('button', { name: /confirm delete/i }))
    await waitFor(() => {
      expect(within(dialog).queryByTestId('provider-card-opencode-zen')).not.toBeInTheDocument()
    })
  })

  it('updates and masks Web Search API key and clears it when requested', async () => {
    const server = installRuntimeMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<App />)
    await screen.findByText('Algorithms Lab')

    await user.click(screen.getByRole('button', { name: 'Settings' }))
    const dialog = await screen.findByRole('dialog')

    await user.click(within(dialog).getByRole('tab', { name: /web search/i }))
    expect(await within(dialog).findByText('••••1234')).toBeInTheDocument()

    await user.selectOptions(within(dialog).getByLabelText(/search provider/i), 'brave')
    await user.type(within(dialog).getByLabelText(/search api key/i), 'brave-live-key-7788')
    await user.click(within(dialog).getByRole('button', { name: /save search settings/i }))

    expect(await within(dialog).findByText('••••7788')).toBeInTheDocument()
    expect(dialog.textContent).not.toContain('brave-live-key-7788')

    await user.click(within(dialog).getByRole('button', { name: /clear saved key/i }))
    expect(await within(dialog).findByText(/no key saved/i)).toBeInTheDocument()
    expect(server.runtime.searchSettings.api_key).toBeNull()
  })

  it('fills Base URL from Command Code preset chip for compatible providers', async () => {
    const server = installRuntimeMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<App />)
    await screen.findByText('Algorithms Lab')

    await user.click(screen.getByRole('button', { name: 'Settings' }))
    const dialog = await screen.findByRole('dialog')

    await user.click(within(dialog).getByRole('button', { name: /add provider/i }))
    const kindSelect = within(dialog).getByLabelText(/provider kind/i)
    await user.selectOptions(kindSelect, 'openai_compatible')

    const presetChip = within(dialog).getByRole('button', { name: 'Command Code' })
    expect(presetChip).toBeVisible()
    await user.click(presetChip)
    expect(within(dialog).getByLabelText(/base url/i)).toHaveValue(
      'https://api.commandcode.ai/provider/v1',
    )

    await user.selectOptions(kindSelect, 'anthropic_compatible')
    expect(within(dialog).getByRole('button', { name: 'Command Code' })).toBeVisible()
  })
})

describe('ModelPickerPopover', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('switches provider sidebar, filters models, handles unsupported refresh fallback, manages manual models, and selects a model', async () => {
    const server = installRuntimeMockFetch()
    server.runtime.models.anthropic.push({
      model_id: 'claude-custom-dev',
      display_name: 'Claude Custom Dev',
      source: 'manual',
      capabilities: {},
      fetched_at: '2026-12-22T06:00:00Z',
    })
    server.runtime.discoveryStatus.anthropic = { status: 'unsupported', error: null }

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const onSelect = vi.fn()
    const user = userEvent.setup()

    const providers = server.runtime.providers.map((p) => ({
      id: p.id,
      name: p.name,
      kind: p.kind,
      base_url: p.base_url,
      has_key: Boolean(p.api_key),
      api_key_masked: '••••9999',
      extra_headers: {},
      default_model: p.default_model,
      is_enabled: p.is_enabled,
      created_at: p.created_at,
      updated_at: p.updated_at,
    }))

    render(
      <ModelPickerPopover
        providers={providers}
        selectedProviderId="openai"
        selectedModelId="gpt-4o-mini"
        onSelect={onSelect}
      />,
    )

    const trigger = screen.getByRole('button', { name: /select model/i })
    expect(trigger).toHaveTextContent(/OpenAI/)
    expect(trigger).toHaveTextContent(/gpt-4o-mini/)

    await user.click(trigger)
    const popover = await screen.findByRole('dialog')

    // Filter OpenAI models
    expect(await within(popover).findByText('GPT-4o mini')).toBeInTheDocument()
    const searchInput = within(popover).getByLabelText(/search models/i)
    await user.type(searchInput, 'o3')
    expect(within(popover).queryByText('GPT-4o mini')).not.toBeInTheDocument()
    expect(within(popover).getByText('o3-mini')).toBeInTheDocument()

    // Switch to Anthropic in left provider sidebar
    await user.click(within(popover).getByRole('button', { name: /anthropic/i }))
    await user.clear(searchInput)
    expect(await within(popover).findByText('Claude Custom Dev')).toBeInTheDocument()
    expect(within(popover).getByText('unsupported')).toBeInTheDocument()

    // Refresh discovery -> hits ?refresh=true and keeps manual models visible
    await user.click(within(popover).getByRole('button', { name: /refresh models/i }))
    await waitFor(() => {
      expect(
        server.calls.some(
          (c) => c.method === 'GET' && c.url === '/api/providers/anthropic/models?refresh=true',
        ),
      ).toBe(true)
    })
    expect(within(popover).getByText('Claude Custom Dev')).toBeInTheDocument()

    // Delete existing manual model
    await user.click(within(popover).getByRole('button', { name: /remove claude-custom-dev/i }))
    await waitFor(() => {
      expect(within(popover).queryByText('Claude Custom Dev')).not.toBeInTheDocument()
    })

    // Add a new manual custom model ID
    await user.type(within(popover).getByLabelText(/custom model id/i), 'claude-opus-4-custom')
    await user.click(within(popover).getByRole('button', { name: /^add$/i }))
    const addedItem = await within(popover).findByRole('button', {
      name: /^claude-opus-4-custom/i,
    })
    expect(addedItem).toBeInTheDocument()

    // Select the model -> invokes onSelect and closes popover
    await user.click(addedItem)
    expect(onSelect).toHaveBeenCalledWith('anthropic', 'claude-opus-4-custom')
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    })
  })

  it('loads and saves response, study-time, and compaction policy from #/settings/policy', async () => {
    const server = installRuntimeMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/settings/policy'

    render(<App />)
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('tab', { name: /policy/i })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    const minWords = await within(dialog).findByLabelText(/ordinary answer min words/i)
    await waitFor(() => expect(minWords).toHaveValue(150))
    const maxWords = within(dialog).getByLabelText(/ordinary answer max words/i)
    const studyCap = within(dialog).getByLabelText(/max credited interval/i)
    const keepTurns = within(dialog).getByLabelText(/keep recent turns/i)
    const summaryMax = within(dialog).getByLabelText(/summary max tokens/i)
    expect(maxWords).toHaveValue(250)
    expect(studyCap).toHaveValue(300)
    expect(keepTurns).toHaveValue(3)
    expect(summaryMax).toHaveValue(1024)

    await user.clear(minWords)
    await user.type(minWords, '180')
    await user.clear(studyCap)
    await user.type(studyCap, '240')
    await user.clear(keepTurns)
    await user.type(keepTurns, '4')
    await user.clear(summaryMax)
    await user.type(summaryMax, '900')
    await user.click(within(dialog).getByRole('button', { name: /save policy/i }))

    await waitFor(() => {
      const call = server.calls.find(
        (c) => c.method === 'PUT' && c.url === '/api/settings/policy',
      )
      expect(call?.body).toMatchObject({
        response: {
          ordinary_answer: { min_words: 180, max_words: 250 },
          worked_example: { max_words: 350 },
        },
        study_time: { max_credited_interval_seconds: 240 },
        compaction: {
          trigger_input_tokens: 150_000,
          reserved_output_tokens: 2_048,
          keep_recent_turns: 4,
          summary_max_tokens: 900,
        },
      })
    })
    expect(await within(dialog).findByText(/application policy saved/i)).toBeInTheDocument()
    expect(server.runtime.policy.study_time.max_credited_interval_seconds).toBe(240)
  })

  it('shows Open Settings CTA when no enabled providers are configured', async () => {
    const onOpenSettings = vi.fn()
    const user = userEvent.setup()

    render(
      <ModelPickerPopover
        providers={[]}
        selectedProviderId={null}
        selectedModelId={null}
        onSelect={vi.fn()}
        onOpenSettings={onOpenSettings}
      />,
    )

    await user.click(screen.getByRole('button', { name: /select model/i }))
    const popover = await screen.findByRole('dialog')
    await user.click(within(popover).getByRole('button', { name: /open settings/i }))
    expect(onOpenSettings).toHaveBeenCalledTimes(1)
  })
})

describe('SessionChatView & SessionsTab streaming integration', () => {
  beforeEach(() => {
    window.location.hash = '#/subjects/algorithms-lab/live/sess-algo-1'
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('streams thinking, tool:start/end, token, artifact, final, done over chunked SSE and reloads persisted turns on remount', async () => {
    const server = installStudyRuntimeMockFetch()
    server.baseState.sessions[0].provider_id = 'openai'
    server.baseState.sessions[0].model_id = 'gpt-4o-mini'
    server.runtime.onChatStream = (body, _signal, ctrl) => {
      const userTurn = {
        id: 'turn-u1',
        session_id: body.session_id,
        role: 'user',
        content: body.message,
        thinking: null,
        tool_calls: [],
        provider_id: body.provider_id ?? null,
        model_id: body.model_id ?? null,
        metadata: {},
        position: 0,
        created_at: '2026-12-22T06:01:00Z',
      }
      const assistantTurn = {
        id: 'turn-a1',
        session_id: body.session_id,
        role: 'assistant',
        content: 'BFS visits vertices in **FIFO** order.',
        thinking: 'Recall queue invariant first.',
        tool_calls: [
          {
            call_id: 'call-1',
            name: 'lookup_note',
            input: { subtopic: 'algo-bfs' },
            output: 'Found BFS Summary note',
            status: 'ok',
          },
        ],
        provider_id: body.provider_id ?? 'openai',
        model_id: body.model_id ?? 'gpt-4o-mini',
        metadata: {
          artifacts: [
            {
              artifact_id: 'art-bfs',
              title: 'Queue Trace',
              kind: 'markdown',
              content: '`[A] -> [B, C]`',
            },
          ],
        },
        position: 1,
        created_at: '2026-12-22T06:01:05Z',
      }
      ctrl.runtime.turnsBySession[body.session_id] = [userTurn, assistantTurn]
      return createChunkedSseResponse([
        'event: thinking\ndata: {"text":"Recall queue ',
        'invariant first.","turn_id":"turn-a1"}\n\n',
        sseEvent('tool:start', {
          call_id: 'call-1',
          name: 'lookup_note',
          input: { subtopic: 'algo-bfs' },
          turn_id: 'turn-a1',
        }),
        sseEvent('tool:end', {
          call_id: 'call-1',
          name: 'lookup_note',
          output: 'Found BFS Summary note',
          status: 'ok',
          turn_id: 'turn-a1',
        }),
        sseEvent('token', { text: 'BFS visits vertices in ', turn_id: 'turn-a1' }),
        sseEvent('token', { text: '**FIFO** order.', turn_id: 'turn-a1' }),
        sseEvent('artifact', {
          artifact_id: 'art-bfs',
          title: 'Queue Trace',
          kind: 'markdown',
          content: '`[A] -> [B, C]`',
          turn_id: 'turn-a1',
        }),
        sseEvent('final', {
          turn: assistantTurn,
          provider_id: body.provider_id ?? 'openai',
          model_id: body.model_id ?? 'gpt-4o-mini',
          thread_id: body.session_id,
        }),
        sseEvent('done', {
          session_id: body.session_id,
          thread_id: body.session_id,
          interrupted: false,
          aborted: false,
        }),
      ])
    }

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    const { unmount } = render(<App />)
    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Explain BFS{Enter}')

    expect(await screen.findByText(/BFS visits vertices in/i)).toBeInTheDocument()
    expect(screen.getByText('FIFO').tagName).toBe('STRONG')
    expect(screen.getByText('Queue Trace')).toBeInTheDocument()
    expect(screen.getByText('openai · gpt-4o-mini')).toBeInTheDocument()

    // Expand collapsed Worked summary, then thinking & tool-call one-liners
    const trace = await screen.findByTestId('agent-steps-history')
    await user.click(within(trace).getByText(/Worked/i))
    await user.click(within(trace).getByText(/Thinking/i))
    expect(await screen.findByText('Recall queue invariant first.')).toBeInTheDocument()

    // Expand collapsible tool-call row
    await user.click(within(trace).getByText(/lookup_note/i))
    expect(await screen.findByText(/Found BFS Summary note/)).toBeInTheDocument()

    // Reload (remount) -> persisted turns load from GET /api/sessions/{id}/turns
    unmount()
    render(<App />)
    expect(await screen.findByText(/BFS visits vertices in/i)).toBeInTheDocument()
    expect(screen.getByText('Explain BFS')).toBeInTheDocument()
  })

  it('aborts an active SSE stream cleanly when Stop is clicked', async () => {
    const server = installStudyRuntimeMockFetch()
    server.baseState.sessions[0].provider_id = 'openai'
    server.baseState.sessions[0].model_id = 'gpt-4o-mini'
    let streamAborted = false
    let pushRef: ((text: string) => void) | null = null

    server.runtime.onChatStream = (_body, signal) => {
      const controlled = createControlledSseResponse(signal, () => {
        streamAborted = true
      })
      pushRef = controlled.push
      setTimeout(() => {
        controlled.push(sseEvent('token', { text: 'Streaming partial...', turn_id: 't-stop' }))
      }, 0)
      return controlled.response
    }

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<App />)
    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Write a huge essay{Enter}')

    expect(await screen.findByText(/Streaming partial\.\.\./)).toBeInTheDocument()
    const stopBtn = await screen.findByRole('button', { name: /stop/i })
    await user.click(stopBtn)

    await waitFor(() => {
      expect(streamAborted).toBe(true)
      expect(screen.getByRole('button', { name: /send/i })).toBeInTheDocument()
    })
    expect(pushRef).not.toBeNull()
    expect(screen.getByText(/Streaming partial\.\.\./)).toBeInTheDocument()
    expect(screen.getByText(/stopped/i)).toBeInTheDocument()
  })

  it('renders interrupt resume card and posts to /api/chat/resume', async () => {
    const server = installStudyRuntimeMockFetch()
    server.baseState.sessions[0].provider_id = 'openai'
    server.baseState.sessions[0].model_id = 'gpt-4o-mini'

    server.runtime.onChatStream = (body) =>
      createChunkedSseResponse([
        sseEvent('interrupt', {
          interrupt_id: 'int-1',
          payload: { question: 'Approve running verification check?' },
          thread_id: body.session_id,
          turn_id: 't-int',
        }),
        sseEvent('done', {
          session_id: body.session_id,
          thread_id: body.session_id,
          interrupted: true,
          aborted: false,
        }),
      ])

    server.runtime.onChatResume = (body) =>
      createChunkedSseResponse([
        sseEvent('token', { text: `Resumed with: ${String(body.value)}`, turn_id: 't-res' }),
        sseEvent('done', {
          session_id: body.session_id,
          thread_id: body.session_id,
          interrupted: false,
          aborted: false,
        }),
      ])

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<App />)
    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Run check{Enter}')

    expect(await screen.findByText(/Approve running verification check\?/)).toBeInTheDocument()
    const replyInput = screen.getByLabelText(/interrupt response/i)
    await user.type(replyInput, 'yes')
    await user.click(screen.getByRole('button', { name: /resume turn/i }))

    expect(await screen.findByText(/Resumed with: yes/)).toBeInTheDocument()
    const resumeCall = server.calls.find(
      (c) => c.method === 'POST' && c.url === '/api/chat/resume',
    )
    expect(resumeCall?.body).toMatchObject({
      session_id: 'sess-algo-1',
      value: 'yes',
      provider_id: 'openai',
      model_id: 'gpt-4o-mini',
    })
  })

  it('switches models mid-session via ModelPickerPopover, persisting PATCH and passing selection on stream', async () => {
    const server = installStudyRuntimeMockFetch()
    server.baseState.sessions[0].provider_id = 'openai'
    server.baseState.sessions[0].model_id = 'gpt-4o-mini'
    server.runtime.onChatStream = (body) =>
      createChunkedSseResponse([
        sseEvent('token', { text: `Reply from ${body.provider_id}/${body.model_id}`, turn_id: 't-m' }),
        sseEvent('done', {
          session_id: body.session_id,
          thread_id: body.session_id,
          interrupted: false,
          aborted: false,
        }),
      ])

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<App />)
    const trigger = await screen.findByRole('button', { name: /select model/i })
    await user.click(trigger)
    const popover = await screen.findByRole('dialog')
    await user.click(within(popover).getByRole('button', { name: /anthropic/i }))
    await user.click(await within(popover).findByRole('button', { name: /claude sonnet 4/i }))

    await waitFor(() => {
      const patchCall = server.calls.find(
        (c) => c.method === 'PATCH' && c.url === '/api/sessions/sess-algo-1',
      )
      expect(patchCall?.body).toEqual({
        provider_id: 'anthropic',
        model_id: 'claude-sonnet-4-20250514',
      })
    })

    const composer = screen.getByLabelText(/chat message/i)
    await user.type(composer, 'Hi Claude{Enter}')
    expect(
      await screen.findByText(/Reply from anthropic\/claude-sonnet-4-20250514/),
    ).toBeInTheDocument()
  })

  it.each([
    ['INVALID_API_KEY', 'Provider authentication failed. Check the API key in Settings.'],
    ['PROVIDER_PERMISSION_DENIED', 'Check provider permissions and model access in Settings.'],
    ['MODEL_UNAVAILABLE', 'The selected model is unavailable. Check model access in Settings.'],
    ['PROVIDER_REQUEST_REJECTED', 'The provider rejected the request. Check model capabilities in Settings.'],
    ['PROVIDER_FALLBACK_UNAVAILABLE', 'The authorized fallback no longer meets the requirements.'],
  ])('opens provider Settings from the %s error banner', async (code, message) => {
    const server = installStudyRuntimeMockFetch()
    server.baseState.sessions[0].provider_id = 'openai'
    server.baseState.sessions[0].model_id = 'gpt-4o-mini'
    server.runtime.onChatStream = () =>
      createChunkedSseResponse([
        sseEvent('error', { code, message, detail: message }),
      ])

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<App />)
    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Test fail{Enter}')

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(code)
    expect(alert).toHaveTextContent(message)
    await user.click(within(alert).getByRole('button', { name: 'Open Settings' }))
    const dialog = await screen.findByRole('dialog', { name: 'Settings' })
    expect(await within(dialog).findByRole('button', { name: 'Add Provider' })).toBeVisible()
  })

  it('invalidates ModelPickerPopover cache on providersVersion bump and deduplicates manual override of a discovered model', async () => {
    const server = installStudyRuntimeMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    const providers = server.runtime.providers.map((p) => ({
      id: p.id,
      name: p.name,
      kind: p.kind,
      base_url: p.base_url,
      has_key: Boolean(p.api_key),
      api_key_masked: '••••9999',
      extra_headers: {},
      default_model: p.default_model,
      is_enabled: p.is_enabled,
      created_at: p.created_at,
      updated_at: p.updated_at,
    }))

    const { rerender } = render(
      <ModelPickerPopover
        providers={providers}
        providersVersion={0}
        selectedProviderId="openai"
        selectedModelId="gpt-4o-mini"
        onSelect={vi.fn()}
      />,
    )

    await user.click(screen.getByRole('button', { name: /select model/i }))
    const popover = await screen.findByRole('dialog')
    expect(await within(popover).findByText('GPT-4o mini')).toBeInTheDocument()
    const initialCalls = server.calls.filter(
      (c) => c.method === 'GET' && c.url.startsWith('/api/providers/openai/models'),
    ).length
    expect(initialCalls).toBe(1)

    // Add manual model matching discovered model_id -> must replace (1 row, no duplicate).
    await user.type(within(popover).getByLabelText(/custom model id/i), 'gpt-4o-mini')
    await user.click(within(popover).getByRole('button', { name: /^add$/i }))
    await waitFor(() => {
      const matches = within(popover).getAllByRole('button', { name: /^gpt-4o-mini/i })
      expect(matches).toHaveLength(1)
      expect(within(popover).getByRole('button', { name: /remove gpt-4o-mini/i })).toBeInTheDocument()
    })

    // Bumping providersVersion invalidates cache and re-fetches models.
    rerender(
      <ModelPickerPopover
        providers={providers}
        providersVersion={1}
        selectedProviderId="openai"
        selectedModelId="gpt-4o-mini"
        onSelect={vi.fn()}
      />,
    )
    await waitFor(() => {
      const updatedCalls = server.calls.filter(
        (c) => c.method === 'GET' && c.url.startsWith('/api/providers/openai/models'),
      ).length
      expect(updatedCalls).toBe(2)
    })
  })

  it('rolls back phantom user turn and restores draft on pre-stream error', async () => {
    const server = installStudyRuntimeMockFetch()
    server.baseState.sessions[0].provider_id = 'openai'
    server.baseState.sessions[0].model_id = 'gpt-4o-mini'
    server.runtime.onChatStream = () =>
      new Response(
        JSON.stringify({
          detail: 'Missing API key',
          error: { code: 'MISSING_API_KEY', message: 'Missing API key' },
        }),
        { status: 400, headers: { 'Content-Type': 'application/json' } },
      )

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<App />)
    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Should rollback{Enter}')

    expect(await screen.findByRole('alert')).toHaveTextContent(/MISSING_API_KEY/)
    expect(composer).toHaveValue('Should rollback')
    expect(screen.queryByText('Should rollback', { selector: 'p' })).not.toBeInTheDocument()
  })

  it('disables composer when pendingInterrupt exists and restores interrupt card on failed resume', async () => {
    const server = installStudyRuntimeMockFetch()
    server.baseState.sessions[0].provider_id = 'openai'
    server.baseState.sessions[0].model_id = 'gpt-4o-mini'
    server.runtime.turnsBySession['sess-algo-1'] = []
    server.runtime.pendingInterruptBySession['sess-algo-1'] = {
      interrupt_id: 'int-lock',
      payload: { question: 'Confirm lock?' },
      thread_id: 'sess-algo-1',
    }
    server.runtime.onChatResume = () =>
      new Response(
        JSON.stringify({
          detail: 'Bad API key',
          error: { code: 'INVALID_API_KEY', message: 'Bad API key' },
        }),
        { status: 401, headers: { 'Content-Type': 'application/json' } },
      )

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<App />)
    expect(await screen.findByText('Confirm lock?')).toBeInTheDocument()
    const composer = screen.getByLabelText(/chat message/i)
    expect(composer).toBeDisabled()
    expect(screen.getByRole('button', { name: /^send$/i })).toBeDisabled()

    const replyInput = screen.getByLabelText(/interrupt response/i)
    await user.type(replyInput, 'yes')
    await user.click(screen.getByRole('button', { name: /resume turn/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent(/INVALID_API_KEY/)
    expect(screen.getByText('Confirm lock?')).toBeInTheDocument()
    expect(screen.getByLabelText(/interrupt response/i)).toHaveValue('yes')
  })

  it('marks partial live turn aborted on mid-stream error and renders aborted tool call status neutrally', async () => {
    const server = installStudyRuntimeMockFetch()
    server.baseState.sessions[0].provider_id = 'openai'
    server.baseState.sessions[0].model_id = 'gpt-4o-mini'
    server.runtime.turnsBySession['sess-algo-1'] = [
      {
        id: 'persisted-aborted',
        session_id: 'sess-algo-1',
        role: 'assistant',
        content: 'Reloaded partial',
        thinking: null,
        tool_calls: [
          {
            call_id: 'tc-aborted',
            name: 'slow_lookup',
            input: {},
            status: 'aborted',
          },
        ],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: { aborted: true, error_code: 'ENDPOINT_UNREACHABLE' },
        position: 0,
        created_at: '2026-12-22T06:00:00Z',
      },
    ]
    server.runtime.onChatStream = (body) =>
      createChunkedSseResponse([
        sseEvent('token', { text: 'Live partial before error', turn_id: 't-mid-err' }),
        sseEvent('error', {
          code: 'STREAM_ERROR',
          message: 'Upstream reset',
          detail: 'Upstream reset',
        }),
        sseEvent('done', {
          session_id: body.session_id,
          thread_id: body.session_id,
          interrupted: false,
          aborted: false,
        }),
      ])

    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<App />)
    expect(await screen.findByText('Reloaded partial')).toBeInTheDocument()
    const trace = screen.getByTestId('agent-steps-history')
    await user.click(within(trace).getByText(/Worked/i))
    const toolRow = within(trace).getByTestId('tool-line-slow_lookup')
    expect(toolRow).toHaveTextContent('aborted')
    expect(toolRow).not.toHaveTextContent(/\bok\b/)

    const composer = screen.getByLabelText(/chat message/i)
    await user.type(composer, 'Trigger mid-stream error{Enter}')
    expect(await screen.findByText('Live partial before error')).toBeInTheDocument()
    expect(await screen.findByText('STREAM_ERROR')).toBeInTheDocument()
    expect(screen.getAllByText('Stopped').length).toBeGreaterThanOrEqual(2)
  })

  it('reverts optimistic model selection when PATCH /api/sessions/{id} fails', async () => {
    const server = installStudyRuntimeMockFetch()
    server.baseState.sessions[0].provider_id = 'openai'
    server.baseState.sessions[0].model_id = 'gpt-4o-mini'
    const baseFetch = server.fetchMock
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (init?.method === 'PATCH' && url === '/api/sessions/sess-algo-1') {
          return new Response(
            JSON.stringify({
              detail: 'Update rejected',
              error: { code: 'SESSION_UPDATE_FAILED', message: 'Update rejected' },
            }),
            { status: 500, headers: { 'Content-Type': 'application/json' } },
          )
        }
        return baseFetch(input, init)
      }),
    )
    const user = userEvent.setup()

    render(<App />)
    const trigger = await screen.findByRole('button', { name: /select model/i })
    expect(trigger).toHaveTextContent(/gpt-4o-mini/)

    await user.click(trigger)
    const popover = await screen.findByRole('dialog')
    await user.click(within(popover).getByRole('button', { name: /anthropic/i }))
    await user.click(await within(popover).findByRole('button', { name: /claude sonnet 4/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent(/SESSION_UPDATE_FAILED/)
    expect(screen.getByRole('button', { name: /select model/i })).toHaveTextContent(/gpt-4o-mini/)
  })

  it('clears stale provider test result on edit and delete in SettingsModal', async () => {
    const server = installStudyRuntimeMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<App />)
    await screen.findByRole('button', { name: 'Settings' })
    await user.click(screen.getByRole('button', { name: 'Settings' }))
    const dialog = await screen.findByRole('dialog')
    const card = await within(dialog).findByTestId('provider-card-openai')

    await user.click(within(card).getByRole('button', { name: /test/i }))
    expect(await within(card).findByText(/42 ms/i)).toBeInTheDocument()

    // Editing clears stale test result
    await user.click(within(card).getByRole('button', { name: /edit/i }))
    const nameInput = within(dialog).getByLabelText(/display name/i)
    await user.clear(nameInput)
    await user.type(nameInput, 'OpenAI Updated')
    await user.click(within(dialog).getByRole('button', { name: /save provider/i }))
    await waitFor(() => {
      expect(within(dialog).getByTestId('provider-card-openai')).toHaveTextContent('OpenAI Updated')
      expect(within(dialog).queryByText(/42 ms/i)).not.toBeInTheDocument()
    })

    // Test again then delete -> banner cleared
    const updatedCard = within(dialog).getByTestId('provider-card-openai')
    await user.click(within(updatedCard).getByRole('button', { name: /test/i }))
    expect(await within(updatedCard).findByText(/42 ms/i)).toBeInTheDocument()
    await user.click(within(updatedCard).getByRole('button', { name: /delete/i }))
    await user.click(within(updatedCard).getByRole('button', { name: /confirm delete/i }))
    await waitFor(() => {
      expect(within(dialog).queryByTestId('provider-card-openai')).not.toBeInTheDocument()
      expect(within(dialog).queryByText(/42 ms/i)).not.toBeInTheDocument()
    })
  })

  it('tests web search settings and clears stale result when edited', async () => {
    const server = installStudyRuntimeMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<App />)
    await screen.findByRole('button', { name: 'Settings' })
    await user.click(screen.getByRole('button', { name: 'Settings' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('tab', { name: /web search/i }))

    await user.click(within(dialog).getByRole('button', { name: /test search/i }))
    expect(await within(dialog).findByText(/Connected \(1 sample result\)\./i)).toBeInTheDocument()
    expect(within(dialog).getByText(/58 ms/i)).toBeInTheDocument()

    // Changing provider clears stale result
    await user.selectOptions(within(dialog).getByLabelText(/search provider/i), 'brave')
    expect(within(dialog).queryByText(/58 ms/i)).not.toBeInTheDocument()

    // Surface actionable error from /api/settings/search/test
    server.runtime.searchTestOverride = {
      status: 401,
      body: {
        ok: false,
        provider: 'brave',
        latency_ms: 19,
        result_count: null,
        detail: 'Authentication failed for search provider.',
        error: { code: 'INVALID_API_KEY', message: 'Authentication failed for search provider.' },
      },
    }
    await user.click(within(dialog).getByRole('button', { name: /test search/i }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(/INVALID_API_KEY/)
  })

  it('fetches models into a dropdown on edit and on add after entering an API key', async () => {
    const server = installStudyRuntimeMockFetch()
    // Add 10 models to openai so filter input renders too
    server.runtime.models.openai = Array.from({ length: 10 }, (_, idx) => ({
      model_id: `gpt-model-${idx}`,
      display_name: `GPT Model ${idx}`,
      source: 'discovered' as const,
      capabilities: {},
      fetched_at: '2026-12-22T06:00:00Z',
    }))
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<App />)
    await screen.findByRole('button', { name: 'Settings' })
    await user.click(screen.getByRole('button', { name: 'Settings' }))
    const dialog = await screen.findByRole('dialog')

    // Edit auto-fetches models and renders searchable dropdown preserving current value
    const openaiCard = await within(dialog).findByTestId('provider-card-openai')
    await user.click(within(openaiCard).getByRole('button', { name: /edit/i }))
    const select = (await within(dialog).findByRole('combobox', {
      name: /^default model$/i,
    })) as HTMLSelectElement
    expect(select.tagName).toBe('SELECT')
    expect(select.value).toBe('gpt-4o-mini')

    const filter = within(dialog).getByLabelText(/filter default models/i)
    await user.type(filter, 'model-7')
    await user.selectOptions(select, 'gpt-model-7')
    expect(select.value).toBe('gpt-model-7')

    await user.click(within(dialog).getByRole('button', { name: /save provider/i }))
    expect(await within(dialog).findByTestId('provider-card-openai')).toHaveTextContent('gpt-model-7')

    // Add new provider: entering API key and blurring auto-fetches preview dropdown
    await user.click(within(dialog).getByRole('button', { name: /add provider/i }))
    await user.selectOptions(within(dialog).getByLabelText(/provider kind/i), 'google')
    await user.type(within(dialog).getByLabelText(/display name/i), 'Gemini Free')
    const keyInput = within(dialog).getByLabelText(/api key/i)
    await user.type(keyInput, 'AIza-preview-test-1234')
    await user.tab()

    const createSelect = (await within(dialog).findByRole('combobox', {
      name: /default model/i,
    })) as HTMLSelectElement
    expect(createSelect.tagName).toBe('SELECT')
    await user.selectOptions(createSelect, 'gemini-2.5-flash')
    expect(createSelect.value).toBe('gemini-2.5-flash')

    // Can still switch to custom text input
    await user.click(within(dialog).getByRole('button', { name: /enter custom id/i }))
    const customInput = within(dialog).getByRole('textbox', {
      name: /^default model$/i,
    }) as HTMLInputElement
    expect(customInput.tagName).toBe('INPUT')
    await user.click(within(dialog).getByRole('button', { name: /choose from fetched list/i }))
    await user.click(within(dialog).getByRole('button', { name: /save provider/i }))
    expect(await within(dialog).findByTestId('provider-card-gemini-free')).toHaveTextContent(
      'gemini-2.5-flash',
    )
  })
})
