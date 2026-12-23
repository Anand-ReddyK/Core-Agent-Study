import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { api } from '../api/client'
import type { VisualArtifactResponse } from '../api/types'
import { VisualArtifactFrame } from '../components/VisualArtifactFrame'
import {
  createChunkedSseResponse,
  installRuntimeMockFetch,
  sseEvent,
} from './mockRuntimeApi'
import { installMockFetch } from './mockApi'

const ARTIFACT: VisualArtifactResponse = {
  artifact_id: 'art-bfs',
  subject_id: 'algorithms-lab',
  subtopic_id: 'algo-bfs',
  title: 'BFS Queue State Trace',
  description: 'Step through queue and visited set states.',
  html_content:
    '<div id="stage"><button id="next">Next</button><p id="queue">Queue: A</p></div>',
  css_content: '#stage { padding: 12px; } #queue { font-weight: 700; }',
  js_content:
    "document.getElementById('next').addEventListener('click', () => { document.getElementById('queue').textContent = 'Queue: B'; });",
  shared_css_tokens_enabled: true,
  created_at: '2026-12-23T10:00:00Z',
  updated_at: '2026-12-23T10:00:00Z',
}

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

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

describe('Visual Artifact inline chat rendering', () => {
  beforeEach(() => {
    window.location.hash = '#/subjects/algorithms-lab/sessions'
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('renders streamed visual artifacts in a sandboxed iframe and preserves fields on reload', async () => {
    const server = installRuntimeMockFetch()
    server.baseState.sessions[0].provider_id = 'openai'
    server.baseState.sessions[0].model_id = 'gpt-4o-mini'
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
})
