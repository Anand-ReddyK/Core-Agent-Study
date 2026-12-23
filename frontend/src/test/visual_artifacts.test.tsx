import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { api } from '../api/client'
import type { VisualArtifactResponse } from '../api/types'
import { VisualArtifactFrame } from '../components/VisualArtifactFrame'
import { VisualArtifactStandaloneView } from '../components/VisualArtifactStandaloneView'
import {
  createChunkedSseResponse,
  installRuntimeMockFetch,
  sseEvent,
} from './mockRuntimeApi'
import { installMockFetch } from './mockApi'
import { ARTIFACT_FIXTURE, jsonResponse } from './fixtures'

const ARTIFACT: VisualArtifactResponse = ARTIFACT_FIXTURE

describe('VisualArtifactFrame sandboxed renderer', () => {
  it('renders a strict allow-scripts iframe with composed srcDoc and shared CSS tokens', () => {
    render(<VisualArtifactFrame artifact={ARTIFACT} />)

    const iframe = screen.getByTestId('visual-artifact-frame')
    expect(iframe.tagName).toBe('IFRAME')
    expect(iframe.getAttribute('sandbox')).toBe('allow-scripts')
    expect(iframe.getAttribute('sandbox')).not.toContain('allow-same-origin')
    expect(iframe.getAttribute('title')).toBe('Visual artifact: BFS Queue State Trace')

    const srcDoc = iframe.getAttribute('srcdoc') ?? ''
    expect(srcDoc).toContain('<!DOCTYPE html>')
    expect(srcDoc).toContain('--wb-accent')
    expect(srcDoc).toContain(ARTIFACT.css_content)
    expect(srcDoc).toContain(ARTIFACT.html_content)
    expect(srcDoc).toContain(ARTIFACT.js_content)
    expect(srcDoc).toContain('visual-artifact-resize')
    expect(srcDoc).toContain('postMessage')
  })

  it('omits shared workbench CSS tokens when disabled', () => {
    render(
      <VisualArtifactFrame
        artifact={{ ...ARTIFACT, shared_css_tokens_enabled: false }}
      />,
    )

    const iframe = screen.getByTestId('visual-artifact-frame')
    const srcDoc = iframe.getAttribute('srcdoc') ?? ''
    expect(srcDoc).not.toContain('--wb-accent')
    expect(srcDoc).toContain(ARTIFACT.css_content)
  })

  it('escapes case-insensitive closing style and script tags inside srcDoc', () => {
    render(
      <VisualArtifactFrame
        artifact={{
          ...ARTIFACT,
          css_content: '/* </STYLE> still css */',
          js_content: "const closing = '</SCRIPT>'; console.log(closing);",
        }}
      />,
    )
    const iframe = screen.getByTestId('visual-artifact-frame')
    const srcDoc = iframe.getAttribute('srcdoc') ?? ''
    expect(srcDoc).not.toContain('</STYLE')
    expect(srcDoc).not.toContain('</SCRIPT')
    expect(srcDoc).toContain('<\\/style')
    expect(srcDoc).toContain('<\\/script')
  })

  it('auto-resizes iframe height from validated postMessage resize events', async () => {
    render(<VisualArtifactFrame artifact={ARTIFACT} />)
    const iframe = screen.getByTestId('visual-artifact-frame') as HTMLIFrameElement
    const frameWindow = iframe.contentWindow
    expect(frameWindow).toBeTruthy()

    window.dispatchEvent(
      new MessageEvent('message', {
        source: frameWindow,
        data: {
          type: 'visual-artifact-resize',
          artifact_id: ARTIFACT.artifact_id,
          height: 420,
        },
      }),
    )
    await waitFor(() => {
      expect(iframe.style.height).toBe('420px')
    })

    // Foreign source, wrong type, wrong artifact, and invalid heights are ignored.
    window.dispatchEvent(
      new MessageEvent('message', {
        source: window,
        data: { type: 'visual-artifact-resize', artifact_id: ARTIFACT.artifact_id, height: 999 },
      }),
    )
    window.dispatchEvent(
      new MessageEvent('message', {
        source: frameWindow,
        data: { type: 'other-event', artifact_id: ARTIFACT.artifact_id, height: 999 },
      }),
    )
    window.dispatchEvent(
      new MessageEvent('message', {
        source: frameWindow,
        data: { type: 'visual-artifact-resize', artifact_id: 'art-other', height: 999 },
      }),
    )
    window.dispatchEvent(
      new MessageEvent('message', {
        source: frameWindow,
        data: { type: 'visual-artifact-resize', artifact_id: ARTIFACT.artifact_id, height: -5 },
      }),
    )
    window.dispatchEvent(
      new MessageEvent('message', {
        source: frameWindow,
        data: { type: 'visual-artifact-resize', artifact_id: ARTIFACT.artifact_id, height: 'abc' },
      }),
    )
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(iframe.style.height).toBe('420px')

    window.dispatchEvent(
      new MessageEvent('message', {
        source: frameWindow,
        data: {
          type: 'visual-artifact-resize',
          artifact_id: ARTIFACT.artifact_id,
          height: 640,
        },
      }),
    )
    await waitFor(() => {
      expect(iframe.style.height).toBe('640px')
    })
  })
})

describe('Visual Artifact REST client and standalone view', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('calls subject-scoped CRUD endpoints and global embedding lookup', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const urlStr =
        typeof input === 'string'
          ? input
          : input instanceof URL
            ? input.toString()
            : input.url
      const parsed = new URL(urlStr, 'http://localhost')
      const method = (init?.method || 'GET').toUpperCase()
      if (parsed.pathname === '/api/visual-artifacts/art-bfs' && method === 'GET') {
        return jsonResponse(ARTIFACT)
      }
      if (
        parsed.pathname === '/api/subjects/algorithms-lab/visual-artifacts' &&
        method === 'GET'
      ) {
        return jsonResponse([ARTIFACT])
      }
      if (
        parsed.pathname === '/api/subjects/algorithms-lab/visual-artifacts' &&
        method === 'POST'
      ) {
        return jsonResponse(ARTIFACT, 201)
      }
      if (
        parsed.pathname === '/api/subjects/algorithms-lab/visual-artifacts/art-bfs' &&
        method === 'PATCH'
      ) {
        return jsonResponse({ ...ARTIFACT, title: 'Updated Trace' })
      }
      if (
        parsed.pathname === '/api/subjects/algorithms-lab/visual-artifacts/art-bfs' &&
        method === 'DELETE'
      ) {
        return new Response(null, { status: 204 })
      }
      return jsonResponse({ detail: 'not found' }, 404)
    })
    vi.stubGlobal('fetch', fetchMock)

    expect((await api.visualArtifacts.get('art-bfs')).title).toBe(
      'BFS Queue State Trace',
    )
    expect(
      await api.visualArtifacts.list('algorithms-lab', { subtopic_id: 'algo-bfs' }),
    ).toHaveLength(1)
    await api.visualArtifacts.create('algorithms-lab', {
      title: ARTIFACT.title,
      description: ARTIFACT.description,
      subtopic_id: 'algo-bfs',
      html_content: ARTIFACT.html_content,
      css_content: ARTIFACT.css_content,
      js_content: ARTIFACT.js_content,
      shared_css_tokens_enabled: true,
    })
    expect(
      (
        await api.visualArtifacts.update('algorithms-lab', 'art-bfs', {
          title: 'Updated Trace',
        })
      ).title,
    ).toBe('Updated Trace')
    await api.visualArtifacts.delete('algorithms-lab', 'art-bfs')

    const summary = fetchMock.mock.calls.map(([input, init]) => {
      const urlStr =
        typeof input === 'string'
          ? input
          : input instanceof URL
            ? input.toString()
            : input.url
      return {
        method: (init?.method || 'GET').toUpperCase(),
        url: `${new URL(urlStr, 'http://localhost').pathname}${new URL(urlStr, 'http://localhost').search}`,
      }
    })
    expect(summary).toEqual([
      { method: 'GET', url: '/api/visual-artifacts/art-bfs' },
      {
        method: 'GET',
        url: '/api/subjects/algorithms-lab/visual-artifacts?subtopic_id=algo-bfs',
      },
      { method: 'POST', url: '/api/subjects/algorithms-lab/visual-artifacts' },
      {
        method: 'PATCH',
        url: '/api/subjects/algorithms-lab/visual-artifacts/art-bfs',
      },
      {
        method: 'DELETE',
        url: '/api/subjects/algorithms-lab/visual-artifacts/art-bfs',
      },
    ])
  })

  it('sends artifact search queries through the list endpoint', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL) =>
      jsonResponse([ARTIFACT]),
    )
    vi.stubGlobal('fetch', fetchMock)
    await api.visualArtifacts.list('algorithms-lab', { q: 'queue trace' })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(String(fetchMock.mock.calls[0][0])).toBe(
      '/api/subjects/algorithms-lab/visual-artifacts?q=queue+trace',
    )
  })

  it('ignores a stale standalone artifact response after rapid navigation', async () => {
    let resolveFirst: (value: Response) => void = () => {}
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/api/visual-artifacts/art-first')) {
        return new Promise<Response>((resolve) => {
          resolveFirst = resolve
        })
      }
      if (url.includes('/api/visual-artifacts/art-second')) {
        return Promise.resolve(
          jsonResponse({
            ...ARTIFACT,
            artifact_id: 'art-second',
            title: 'Second Artifact',
          }),
        )
      }
      return Promise.resolve(jsonResponse({ detail: 'not found' }, 404))
    })
    vi.stubGlobal('fetch', fetchMock)
    const { rerender } = render(<VisualArtifactStandaloneView artifactId="art-first" />)
    rerender(<VisualArtifactStandaloneView artifactId="art-second" />)
    expect(
      await screen.findByRole('heading', { name: 'Second Artifact' }),
    ).toBeInTheDocument()
    resolveFirst(jsonResponse({ ...ARTIFACT, artifact_id: 'art-first', title: 'First Artifact' }))
    await new Promise((resolve) => setTimeout(resolve, 10))
    expect(screen.getByRole('heading', { name: 'Second Artifact' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'First Artifact' })).not.toBeInTheDocument()
  })

  it('renders standalone artifact route by fetching the artifact by ID', async () => {
    const server = installMockFetch()
    const origFetch = server.fetchMock
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const urlStr =
          typeof input === 'string'
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url
        const parsed = new URL(urlStr, 'http://localhost')
        if (parsed.pathname === '/api/visual-artifacts/art-bfs') {
          return jsonResponse(ARTIFACT)
        }
        return origFetch(input, init)
      }),
    )
    window.location.hash = '#/artifacts/art-bfs'

    render(<App />)

    expect(
      await screen.findByRole('heading', { name: 'BFS Queue State Trace' }),
    ).toBeInTheDocument()
    expect(
      screen.getByText('Step through queue and visited set states.'),
    ).toBeInTheDocument()
    const iframe = screen.getByTestId('visual-artifact-frame')
    expect(iframe.getAttribute('sandbox')).toBe('allow-scripts')
    expect(iframe.getAttribute('srcdoc')).toContain(ARTIFACT.html_content)
    expect(iframe.getAttribute('srcdoc')).toContain(ARTIFACT.js_content)
  })

  it('shows a clear error for a missing standalone artifact', async () => {
    const server = installMockFetch()
    const origFetch = server.fetchMock
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const urlStr =
          typeof input === 'string'
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url
        const parsed = new URL(urlStr, 'http://localhost')
        if (parsed.pathname === '/api/visual-artifacts/missing') {
          return jsonResponse(
            { detail: "Visual artifact 'missing' not found" },
            404,
          )
        }
        return origFetch(input, init)
      }),
    )
    window.location.hash = '#/artifacts/missing'

    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent(
      "Visual artifact 'missing' not found",
    )
  })
})

describe('Subject Artifacts browser', () => {
  beforeEach(() => {
    window.location.hash = '#/subjects/algorithms-lab/artifacts'
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('lists only saved subject artifacts and opens their sandboxed detail', async () => {
    const secondArtifact: VisualArtifactResponse = {
      ...ARTIFACT,
      artifact_id: 'art-dijkstra',
      subtopic_id: 'algo-dijkstra',
      title: 'Dijkstra Priority Queue',
      description: 'Inspect the next minimum-distance vertex.',
      html_content: '<p>Dijkstra visualization</p>',
    }
    const server = installMockFetch()
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const parsed = new URL(String(input), 'http://localhost')
        if (
          parsed.pathname ===
            '/api/subjects/algorithms-lab/visual-artifacts' &&
          (init?.method || 'GET').toUpperCase() === 'GET'
        ) {
          return jsonResponse([ARTIFACT, secondArtifact])
        }
        return server.fetchMock(input, init)
      },
    )
    vi.stubGlobal('fetch', fetchMock)
    const user = userEvent.setup()

    render(<App />)

    expect(await screen.findByTestId('subject-artifact-detail')).toHaveTextContent(
      ARTIFACT.title,
    )
    expect(screen.getByTestId('subject-artifact-art-bfs')).toBeInTheDocument()
    expect(
      screen.getByTestId('subject-artifact-art-dijkstra'),
    ).toBeInTheDocument()
    expect(screen.getByTestId('visual-artifact-frame')).toHaveAttribute(
      'sandbox',
      'allow-scripts',
    )

    await user.click(screen.getByTestId('subject-artifact-art-dijkstra'))

    expect(screen.getByTestId('subject-artifact-detail')).toHaveTextContent(
      'Inspect the next minimum-distance vertex.',
    )
    expect(screen.getByTestId('visual-artifact-frame')).toHaveAttribute(
      'srcdoc',
      expect.stringContaining('Dijkstra visualization'),
    )
    expect(
      fetchMock.mock.calls.some(
        ([, init]) => (init?.method || 'GET').toUpperCase() === 'POST',
      ),
    ).toBe(false)
  })

  it('shows an empty state without curriculum placeholders or creation calls', async () => {
    const server = installMockFetch()
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const parsed = new URL(String(input), 'http://localhost')
        if (parsed.pathname === '/api/subjects/algorithms-lab/visual-artifacts') {
          return jsonResponse([])
        }
        return server.fetchMock(input, init)
      },
    )
    vi.stubGlobal('fetch', fetchMock)

    render(<App />)

    expect(await screen.findByText('No Visual Artifacts yet')).toBeInTheDocument()
    expect(
      screen.queryByTestId('subject-artifact-detail'),
    ).not.toBeInTheDocument()
    expect(screen.queryByTestId('subject-artifact-algo-bfs')).not.toBeInTheDocument()
    expect(
      screen.queryByTestId('subject-artifact-algo-dijkstra'),
    ).not.toBeInTheDocument()
    expect(
      fetchMock.mock.calls.some(
        ([, init]) => (init?.method || 'GET').toUpperCase() === 'POST',
      ),
    ).toBe(false)
  })
})

describe('Visual Artifact inline chat rendering', () => {
  beforeEach(() => {
    window.location.hash = '#/subjects/algorithms-lab/live/sess-algo-1'
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('renders streamed visual artifacts in a sandboxed iframe and preserves fields on reload', async () => {
    const server = installRuntimeMockFetch()
    server.baseState.sessions[0].provider_id = 'openai'
    server.baseState.sessions[0].model_id = 'gpt-4o-mini'
    server.baseState.sessions[0].mode = 'study'
    const chatArtifact = {
      artifact_id: 'art-bfs',
      title: ARTIFACT.title,
      kind: 'visual_artifact',
      content: '',
      description: ARTIFACT.description,
      html_content: ARTIFACT.html_content,
      css_content: ARTIFACT.css_content,
      js_content: ARTIFACT.js_content,
      shared_css_tokens_enabled: false,
    }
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
        created_at: '2026-12-23T06:01:00Z',
      }
      const assistantTurn = {
        id: 'turn-a1',
        session_id: body.session_id,
        role: 'assistant',
        content: 'Watch the queue state change below.',
        thinking: null,
        tool_calls: [],
        provider_id: body.provider_id ?? 'openai',
        model_id: body.model_id ?? 'gpt-4o-mini',
        metadata: { artifacts: [chatArtifact] },
        position: 1,
        created_at: '2026-12-23T06:01:05Z',
      }
      ctrl.runtime.turnsBySession[body.session_id] = [userTurn, assistantTurn]
      return createChunkedSseResponse([
        sseEvent('token', {
          text: 'Watch the queue state change below.',
          turn_id: 'turn-a1',
        }),
        sseEvent('artifact', { ...chatArtifact, turn_id: 'turn-a1' }),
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
    await user.type(composer, 'Show BFS queue states{Enter}')

    expect(
      await screen.findByText('Watch the queue state change below.'),
    ).toBeInTheDocument()
    const iframe = await screen.findByTestId('visual-artifact-frame')
    expect(iframe.getAttribute('sandbox')).toBe('allow-scripts')
    const srcDoc = iframe.getAttribute('srcdoc') ?? ''
    expect(srcDoc).toContain(ARTIFACT.html_content)
    expect(srcDoc).toContain(ARTIFACT.js_content)
    expect(srcDoc).not.toContain('--wb-accent')

    // Reload persisted turns: visual fields must survive metadata parsing.
    unmount()
    render(<App />)
    const reloadedFrames = await screen.findAllByTestId('visual-artifact-frame')
    expect(reloadedFrames).toHaveLength(1)
    expect(reloadedFrames[0].getAttribute('sandbox')).toBe('allow-scripts')
    expect(reloadedFrames[0].getAttribute('srcdoc')).toContain(ARTIFACT.html_content)
  })

  it('deduplicates repeated artifact SSE frames and persisted metadata after reload', async () => {
    const server = installRuntimeMockFetch()
    server.baseState.sessions[0].provider_id = 'openai'
    server.baseState.sessions[0].model_id = 'gpt-4o-mini'
    server.baseState.sessions[0].mode = 'study'
    const firstArtifact = {
      artifact_id: 'art-dup',
      title: 'First Title',
      kind: 'visual_artifact',
      content: '',
      description: 'First version.',
      html_content: '<div>first</div>',
      css_content: '',
      js_content: '',
      shared_css_tokens_enabled: true,
    }
    const secondArtifact = {
      ...firstArtifact,
      title: 'Updated Title',
      description: 'Latest version.',
      html_content: '<div>updated</div>',
    }
    server.runtime.onChatStream = (body, _signal, ctrl) => {
      const userTurn = {
        id: 'turn-u-dup',
        session_id: body.session_id,
        role: 'user',
        content: body.message,
        thinking: null,
        tool_calls: [],
        provider_id: body.provider_id ?? null,
        model_id: body.model_id ?? null,
        metadata: {},
        position: 0,
        created_at: '2026-12-23T06:01:00Z',
      }
      const assistantTurn = {
        id: 'turn-a-dup',
        session_id: body.session_id,
        role: 'assistant',
        content: 'Here is one artifact.',
        thinking: null,
        tool_calls: [],
        provider_id: body.provider_id ?? 'openai',
        model_id: body.model_id ?? 'gpt-4o-mini',
        metadata: { artifacts: [firstArtifact, secondArtifact] },
        position: 1,
        created_at: '2026-12-23T06:01:05Z',
      }
      ctrl.runtime.turnsBySession[body.session_id] = [userTurn, assistantTurn]
      return createChunkedSseResponse([
        sseEvent('token', { text: 'Here is one artifact.', turn_id: 'turn-a-dup' }),
        sseEvent('artifact', { ...firstArtifact, turn_id: 'turn-a-dup' }),
        sseEvent('artifact', { ...secondArtifact, turn_id: 'turn-a-dup' }),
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
    await user.type(composer, 'Show duplicate artifacts{Enter}')
    expect(await screen.findByText('Here is one artifact.')).toBeInTheDocument()
    await waitFor(() => {
      expect(screen.getAllByTestId('visual-artifact-frame')).toHaveLength(1)
    })
    expect(screen.getByText('Updated Title')).toBeInTheDocument()

    unmount()
    render(<App />)
    await waitFor(() => {
      expect(screen.getAllByTestId('visual-artifact-frame')).toHaveLength(1)
    })
    expect(screen.getByText('Updated Title')).toBeInTheDocument()
  })
})
