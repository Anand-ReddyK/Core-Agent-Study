import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import type { VisualArtifactResponse } from '../api/types'
import {
  createChunkedSseResponse,
  installRuntimeMockFetch,
  sseEvent,
} from './mockRuntimeApi'
import { jsonResponse } from './fixtures'

const EXISTING_ARTIFACT: VisualArtifactResponse = {
  artifact_id: 'art-bfs',
  subject_id: 'algorithms-lab',
  subtopic_id: 'algo-bfs',
  title: 'BFS Queue Trace',
  description: 'Step through queue and visited set states.',
  html_content: '<div id="stage">Queue: A</div>',
  css_content: '#stage { padding: 12px; }',
  js_content: "document.getElementById('stage').textContent = 'Queue: B';",
  shared_css_tokens_enabled: true,
  created_at: '2026-12-23T10:00:00Z',
  updated_at: '2026-12-23T10:00:00Z',
}

function stubVisualArtifactList(
  server: ReturnType<typeof installRuntimeMockFetch>,
  artifacts: VisualArtifactResponse[],
) {
  const originalFetch = server.fetchMock
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const urlStr =
      typeof input === 'string'
        ? input
        : input instanceof URL
          ? input.toString()
          : input.url
    const parsed = new URL(urlStr, 'http://localhost')
    if (
      (init?.method || 'GET').toUpperCase() === 'GET' &&
      parsed.pathname === '/api/subjects/algorithms-lab/visual-artifacts'
    ) {
      return jsonResponse(artifacts)
    }
    return originalFetch(input, init)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('Visual Lab mode', () => {
  beforeEach(() => {
    window.location.hash = '#/subjects/algorithms-lab/sessions'
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('starts a visualize session targeting an existing artifact and embeds the updated artifact live', async () => {
    const server = installRuntimeMockFetch()
    server.baseState.sessions[0].provider_id = 'openai'
    server.baseState.sessions[0].model_id = 'gpt-4o-mini'
    stubVisualArtifactList(server, [EXISTING_ARTIFACT])

    const updatedHtml = '<div id="updated">Queue: B</div>'
    const updatedJs = "document.getElementById('updated').textContent = 'Queue: C';"
    const updatedPayload = {
      artifact_id: 'art-bfs',
      title: 'Updated BFS Queue Trace',
      kind: 'visual_artifact',
      content: updatedHtml,
      description: 'Updated interactive queue states.',
      html_content: updatedHtml,
      css_content: EXISTING_ARTIFACT.css_content,
      js_content: updatedJs,
      shared_css_tokens_enabled: true,
      subject_id: 'algorithms-lab',
      subtopic_id: 'algo-bfs',
    }

    server.runtime.onChatStream = (body, _signal, ctrl) => {
      const userTurn = {
        id: 'turn-u-vis',
        session_id: body.session_id,
        role: 'user',
        content: body.message,
        thinking: null,
        tool_calls: [],
        provider_id: body.provider_id ?? 'openai',
        model_id: body.model_id ?? 'gpt-4o-mini',
        metadata: {},
        position: 0,
        created_at: '2026-12-23T06:01:00Z',
      }
      const assistantTurn = {
        id: 'turn-a-vis',
        session_id: body.session_id,
        role: 'assistant',
        content: 'Updated the queue trace.',
        thinking: null,
        tool_calls: [
          {
            call_id: 'call-vis-1',
            name: 'generate_visual_artifact',
            input: { artifact_id: 'art-bfs' },
            output: { action: 'updated', entity_type: 'visual_artifact' },
            status: 'ok',
          },
        ],
        provider_id: body.provider_id ?? 'openai',
        model_id: body.model_id ?? 'gpt-4o-mini',
        metadata: { artifacts: [updatedPayload] },
        position: 1,
        created_at: '2026-12-23T06:01:05Z',
      }
      ctrl.runtime.turnsBySession[body.session_id] = [userTurn, assistantTurn]
      return createChunkedSseResponse([
        sseEvent('tool:start', {
          call_id: 'call-vis-1',
          name: 'generate_visual_artifact',
          input: { artifact_id: 'art-bfs' },
          turn_id: 'turn-a-vis',
        }),
        sseEvent('tool:end', {
          call_id: 'call-vis-1',
          name: 'generate_visual_artifact',
          output: { action: 'updated', entity_type: 'visual_artifact' },
          status: 'ok',
          turn_id: 'turn-a-vis',
        }),
        sseEvent('token', { text: 'Updated the queue trace.', turn_id: 'turn-a-vis' }),
        sseEvent('artifact', { ...updatedPayload, turn_id: 'turn-a-vis' }),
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

    const user = userEvent.setup()
    const { unmount } = render(<App />)

    const modeSelect = await screen.findByLabelText('Session mode')
    await user.selectOptions(modeSelect, 'visualize')
    const artifactSelect = await screen.findByLabelText('Visual Lab artifact to update')
    await screen.findByRole('option', { name: /BFS Queue Trace/i })
    await user.selectOptions(artifactSelect, 'art-bfs')
    await user.type(screen.getByPlaceholderText(/Targets/i), 'algo-bfs')
    await user.click(screen.getByRole('button', { name: /Start Session/i }))

    expect(await screen.findByRole('heading', { name: 'Visual Lab' })).toBeInTheDocument()
    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Make the queue trace interactive{Enter}')

    expect(await screen.findByText('Updated the queue trace.')).toBeInTheDocument()
    const iframe = await screen.findByTestId('visual-artifact-frame')
    expect(iframe.getAttribute('sandbox')).toBe('allow-scripts')
    const srcDoc = iframe.getAttribute('srcdoc') ?? ''
    expect(srcDoc).toContain(updatedHtml)
    expect(srcDoc).toContain(updatedJs)

    const chatCall = server.calls.find(
      (call) => call.method === 'POST' && call.url === '/api/chat/stream',
    )
    expect(chatCall).toBeTruthy()
    expect((chatCall?.body as { artifact_id?: string | null }).artifact_id).toBe('art-bfs')
    const activeTarget = (await screen.findByLabelText(
      'Visual Lab active artifact',
    )) as HTMLSelectElement
    expect(activeTarget.value).toBe('art-bfs')
    await waitFor(() => {
      expect(
        within(activeTarget).getByRole('option', { name: /Updated BFS Queue Trace/i }),
      ).toBeInTheDocument()
    })
    expect(
      within(activeTarget).queryByRole('option', { name: /^BFS Queue Trace \(/i }),
    ).not.toBeInTheDocument()

    // Persisted turn reload keeps the visual artifact frame embedded and remembers the update target.
    const visualSession = server.baseState.sessions.find((s) => s.mode === 'visualize')
    expect(visualSession).toBeTruthy()
    visualSession!.turn_count = 2
    unmount()
    render(<App />)
    const reloadedFrames = await screen.findAllByTestId('visual-artifact-frame')
    expect(reloadedFrames.length).toBeGreaterThan(0)
    expect(reloadedFrames[0].getAttribute('srcdoc')).toContain(updatedHtml)
    const reloadedTarget = (await screen.findByLabelText(
      'Visual Lab active artifact',
    )) as HTMLSelectElement
    expect(reloadedTarget.value).toBe('art-bfs')

    const reloadedComposer = await screen.findByLabelText(/chat message/i)
    await user.type(reloadedComposer, 'Make it even clearer{Enter}')
    await waitFor(() => {
      const chatCalls = server.calls.filter(
        (call) => call.method === 'POST' && call.url === '/api/chat/stream',
      )
      expect(chatCalls.length).toBeGreaterThanOrEqual(2)
      expect((chatCalls[chatCalls.length - 1].body as { artifact_id?: string | null }).artifact_id).toBe(
        'art-bfs',
      )
    })
  })

  it('creates a new artifact in Visual Lab when no existing artifact is selected', async () => {
    const server = installRuntimeMockFetch()
    server.baseState.sessions[0].provider_id = 'openai'
    server.baseState.sessions[0].model_id = 'gpt-4o-mini'
    stubVisualArtifactList(server, [])

    const newHtml = '<div id="bfs-new">Start BFS at A</div>'
    const newJs = "document.getElementById('bfs-new').textContent = 'Visit B';"
    const newPayload = {
      artifact_id: 'art-new-bfs',
      title: 'New BFS States',
      kind: 'visual_artifact',
      content: newHtml,
      description: 'Freshly generated BFS state animation.',
      html_content: newHtml,
      css_content: '#bfs-new { padding: 8px; }',
      js_content: newJs,
      shared_css_tokens_enabled: true,
      subject_id: 'algorithms-lab',
      subtopic_id: 'algo-bfs',
    }

    server.runtime.onChatStream = (body, _signal, ctrl) => {
      const userTurn = {
        id: 'turn-u-new',
        session_id: body.session_id,
        role: 'user',
        content: body.message,
        thinking: null,
        tool_calls: [],
        provider_id: body.provider_id ?? 'openai',
        model_id: body.model_id ?? 'gpt-4o-mini',
        metadata: {},
        position: 0,
        created_at: '2026-12-23T07:01:00Z',
      }
      const assistantTurn = {
        id: 'turn-a-new',
        session_id: body.session_id,
        role: 'assistant',
        content: 'Created the BFS state animation.',
        thinking: null,
        tool_calls: [],
        provider_id: body.provider_id ?? 'openai',
        model_id: body.model_id ?? 'gpt-4o-mini',
        metadata: { artifacts: [newPayload] },
        position: 1,
        created_at: '2026-12-23T07:01:05Z',
      }
      ctrl.runtime.turnsBySession[body.session_id] = [userTurn, assistantTurn]
      return createChunkedSseResponse([
        sseEvent('token', {
          text: 'Created the BFS state animation.',
          turn_id: 'turn-a-new',
        }),
        sseEvent('artifact', { ...newPayload, turn_id: 'turn-a-new' }),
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

    const user = userEvent.setup()
    render(<App />)

    const modeSelect = await screen.findByLabelText('Session mode')
    await user.selectOptions(modeSelect, 'visualize')
    expect(await screen.findByLabelText('Visual Lab artifact to update')).toBeInTheDocument()
    await user.type(screen.getByPlaceholderText(/Targets/i), 'algo-bfs')
    await user.click(screen.getByRole('button', { name: /Start Session/i }))

    const composer = await screen.findByLabelText(/chat message/i)
    await user.type(composer, 'Visualize BFS queue states{Enter}')

    expect(await screen.findByText('Created the BFS state animation.')).toBeInTheDocument()
    const iframe = await screen.findByTestId('visual-artifact-frame')
    expect(iframe.getAttribute('sandbox')).toBe('allow-scripts')
    const srcDoc = iframe.getAttribute('srcdoc') ?? ''
    expect(srcDoc).toContain(newHtml)
    expect(srcDoc).toContain(newJs)

    const chatCall = server.calls.find(
      (call) => call.method === 'POST' && call.url === '/api/chat/stream',
    )
    expect(chatCall).toBeTruthy()
    expect((chatCall?.body as { artifact_id?: string | null }).artifact_id ?? null).toBeNull()
  })

  it('searches visual artifacts by query in the Visual Lab artifact picker', async () => {
    const server = installRuntimeMockFetch()
    const otherArtifact = {
      ...EXISTING_ARTIFACT,
      artifact_id: 'art-dfs',
      title: 'DFS Stack Trace',
      description: 'Stack-based traversal walkthrough.',
    }
    const originalFetch = server.fetchMock
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const urlStr =
        typeof input === 'string'
          ? input
          : input instanceof URL
            ? input.toString()
            : input.url
      const parsed = new URL(urlStr, 'http://localhost')
      if (
        (init?.method || 'GET').toUpperCase() === 'GET' &&
        parsed.pathname === '/api/subjects/algorithms-lab/visual-artifacts'
      ) {
        const query = parsed.searchParams.get('q')?.toLowerCase() ?? ''
        const matches = [EXISTING_ARTIFACT, otherArtifact].filter(
          (item) =>
            !query ||
            item.title.toLowerCase().includes(query) ||
            item.description.toLowerCase().includes(query),
        )
        return jsonResponse(matches)
      }
      return originalFetch(input, init)
    })
    vi.stubGlobal('fetch', fetchMock)
    const user = userEvent.setup()
    render(<App />)
    await user.selectOptions(await screen.findByLabelText('Session mode'), 'visualize')
    expect(await screen.findByRole('option', { name: /BFS Queue Trace/i })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: /DFS Stack Trace/i })).toBeInTheDocument()
    const search = screen.getByLabelText('Search visual artifacts')
    await user.type(search, 'queue')
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([input]) =>
          String(input).includes('/visual-artifacts?q=queue'),
        ),
      ).toBe(true)
    })
    await waitFor(() => {
      expect(screen.getByRole('option', { name: /BFS Queue Trace/i })).toBeInTheDocument()
      expect(screen.queryByRole('option', { name: /DFS Stack Trace/i })).not.toBeInTheDocument()
    })
  })
})
