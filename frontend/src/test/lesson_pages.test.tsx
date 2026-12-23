import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { api } from '../api/client'
import type {
  LessonPageResponse,
  VisualArtifactResponse,
} from '../api/types'
import { installMockFetch } from './mockApi'
import { ARTIFACT_FIXTURE, jsonResponse } from './fixtures'

const ARTIFACT: VisualArtifactResponse = ARTIFACT_FIXTURE

function makeLessonPage(overrides: Partial<LessonPageResponse> = {}): LessonPageResponse {
  return {
    subtopic_id: 'algo-dijkstra',
    subject_id: 'algorithms-lab',
    subtopic_title: 'Dijkstra Shortest Path',
    summary_markdown:
      '# Dijkstra Shortest Path\n\nRelax edges with a **priority queue**.\n\n- Revisit negative weights edge case',
    embedded_artifact_ids: [ARTIFACT.artifact_id],
    anchor_ids: ['anc-edge-relaxation'],
    embedded_artifacts: [ARTIFACT],
    anchors: [
      {
        id: 'anc-edge-relaxation',
        subject_id: 'algorithms-lab',
        subtopic_id: 'algo-dijkstra',
        session_id: null,
        title: 'Edge Relaxation Analogy',
        scenario: 'Road map with tentative distances',
        explanation_hook: 'Only shorter detours update the label',
        mental_model: 'Tentative distance labels',
        created_at: '2026-12-23T10:00:00Z',
        updated_at: '2026-12-23T10:00:00Z',
      },
    ],
    generated_reason: 'on_demand',
    updated_at: '2026-12-23T10:00:00Z',
    ...overrides,
  }
}

function lessonListItems(...pages: LessonPageResponse[]) {
  return pages.map((page) => ({
    subtopic_id: page.subtopic_id,
    subject_id: page.subject_id,
    subtopic_title: page.subtopic_title,
    generated_reason: page.generated_reason,
    updated_at: page.updated_at,
  }))
}

describe('Lesson Pages API client', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('calls list, get, refresh, and export endpoints with the expected methods', async () => {
    const page = makeLessonPage()
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const urlStr =
        typeof input === 'string'
          ? input
          : input instanceof URL
            ? input.toString()
            : input.url
      const parsed = new URL(urlStr, 'http://localhost')
      const method = (init?.method || 'GET').toUpperCase()
      if (
        parsed.pathname === '/api/subjects/algorithms-lab/lessons' &&
        method === 'GET'
      ) {
        return jsonResponse(lessonListItems(page))
      }
      if (
        parsed.pathname === '/api/lessons/algo-dijkstra' &&
        method === 'GET'
      ) {
        return jsonResponse(page)
      }
      if (
        parsed.pathname === '/api/lessons/algo-dijkstra/refresh' &&
        method === 'POST'
      ) {
        return jsonResponse({ ...page, generated_reason: 'manual_refresh' })
      }
      if (
        parsed.pathname === '/api/lessons/algo-dijkstra/export' &&
        method === 'GET'
      ) {
        return new Response('<!DOCTYPE html><html><body>exported</body></html>', {
          status: 200,
          headers: { 'Content-Type': 'text/html; charset=utf-8' },
        })
      }
      return jsonResponse({ detail: 'not found' }, 404)
    })
    vi.stubGlobal('fetch', fetchMock)

    expect(await api.lessons.list('algorithms-lab')).toEqual(lessonListItems(page))
    expect((await api.lessons.get('algo-dijkstra')).generated_reason).toBe('on_demand')
    expect((await api.lessons.refresh('algo-dijkstra')).generated_reason).toBe(
      'manual_refresh',
    )
    expect(await api.lessons.exportHtml('algo-dijkstra')).toContain('exported')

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
      { method: 'GET', url: '/api/subjects/algorithms-lab/lessons' },
      { method: 'GET', url: '/api/lessons/algo-dijkstra' },
      { method: 'POST', url: '/api/lessons/algo-dijkstra/refresh' },
      { method: 'GET', url: '/api/lessons/algo-dijkstra/export' },
    ])
  })
})

describe('Lesson Page React viewer', () => {
  beforeEach(() => {
    window.location.hash = '#/subjects/algorithms-lab/lessons?subtopic=algo-dijkstra'
    if (typeof URL.createObjectURL !== 'function') {
      URL.createObjectURL = vi.fn(() => 'blob:lesson')
    }
    if (typeof URL.revokeObjectURL !== 'function') {
      URL.revokeObjectURL = vi.fn()
    }
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('renders notes, linked anchors, and sandboxed embedded artifacts; refreshes and exports', async () => {
    const server = installMockFetch()
    const initialPage = makeLessonPage()
    const refreshedPage = makeLessonPage({
      summary_markdown: '# Dijkstra Shortest Path\n\nRefreshed Dijkstra notes.',
      generated_reason: 'manual_refresh',
      updated_at: '2026-12-23T11:00:00Z',
    })
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const urlStr =
          typeof input === 'string'
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url
        const parsed = new URL(urlStr, 'http://localhost')
        const method = (init?.method || 'GET').toUpperCase()
        if (
          parsed.pathname === '/api/subjects/algorithms-lab/lessons' &&
          method === 'GET'
        ) {
          return jsonResponse(lessonListItems(initialPage))
        }
        if (parsed.pathname === '/api/lessons/algo-dijkstra' && method === 'GET') {
          return jsonResponse(initialPage)
        }
        if (
          parsed.pathname === '/api/lessons/algo-dijkstra/refresh' &&
          method === 'POST'
        ) {
          return jsonResponse(refreshedPage)
        }
        if (
          parsed.pathname === '/api/lessons/algo-dijkstra/export' &&
          method === 'GET'
        ) {
          return new Response('<!DOCTYPE html><html><body>static export</body></html>', {
            status: 200,
            headers: { 'Content-Type': 'text/html; charset=utf-8' },
          })
        }
        return server.fetchMock(input, init)
      },
    )
    vi.stubGlobal('fetch', fetchMock)
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:lesson')
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    const user = userEvent.setup()

    render(<App />)

    expect(
      await screen.findByRole('tab', { name: /Lesson Pages/i }),
    ).toBeInTheDocument()
    expect(
      (await screen.findAllByRole('heading', { name: 'Dijkstra Shortest Path' }))
        .length,
    ).toBeGreaterThan(0)

    expect(
      screen.queryByTestId('lesson-subtopic-algo-bfs'),
    ).not.toBeInTheDocument()

    const summary = await screen.findByTestId('lesson-summary')
    expect(summary).toHaveTextContent('Relax edges with a priority queue.')
    expect(summary).toHaveTextContent('Revisit negative weights edge case')

    const anchorLink = screen.getByTestId('lesson-anchor-link-anc-edge-relaxation')
    expect(anchorLink).toHaveTextContent('Edge Relaxation Analogy')
    expect(anchorLink).toHaveAttribute(
      'href',
      '#/subjects/algorithms-lab/anchors?subtopic=algo-dijkstra',
    )
    expect(screen.queryByTestId('lesson-anchor-anc-edge-relaxation')).not.toBeInTheDocument()
    expect(screen.queryByText('Road map with tentative distances')).not.toBeInTheDocument()
    expect(screen.queryByText('Tentative distance labels')).not.toBeInTheDocument()

    const iframe = screen.getByTestId('visual-artifact-frame')
    expect(iframe.getAttribute('sandbox')).toBe('allow-scripts')
    expect(iframe.getAttribute('sandbox')).not.toContain('allow-same-origin')
    const srcDoc = iframe.getAttribute('srcdoc') ?? ''
    expect(srcDoc).toContain(ARTIFACT.html_content)
    expect(srcDoc).toContain(ARTIFACT.css_content)
    expect(srcDoc).toContain(ARTIFACT.js_content)
    expect(screen.getByTestId('lesson-artifact-art-bfs')).toHaveTextContent(
      ARTIFACT.title,
    )

    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes('/api/lessons/algo-dijkstra'),
      ),
    ).toBe(true)

    await user.click(
      screen.getByRole('button', { name: /refresh lesson page/i }),
    )
    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([input, init]) => {
        const urlStr = String(input)
        return (
          urlStr.includes('/api/lessons/algo-dijkstra/refresh') &&
          (init?.method || 'GET').toUpperCase() === 'POST'
        )
      })).toBe(true)
    })
    await waitFor(() => {
      expect(screen.getByTestId('lesson-summary')).toHaveTextContent(
        'Refreshed Dijkstra notes.',
      )
    })
    expect(screen.getByText(/manual_refresh/i)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /export html/i }))
    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([input, init]) => {
        const urlStr = String(input)
        return (
          urlStr.includes('/api/lessons/algo-dijkstra/export') &&
          (init?.method || 'GET').toUpperCase() === 'GET'
        )
      })).toBe(true)
    })

    await user.click(anchorLink)
    await waitFor(() => {
      expect(window.location.hash).toContain('/anchors')
      expect(window.location.hash).toContain('subtopic=algo-dijkstra')
    })
  })

  it('lists only persisted lessons and never generates content when the saved list is empty', async () => {
    const server = installMockFetch()
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const pathname = new URL(String(input), 'http://localhost').pathname
        if (pathname === '/api/subjects/algorithms-lab/lessons') {
          return jsonResponse([])
        }
        return server.fetchMock(input, init)
      },
    )
    vi.stubGlobal('fetch', fetchMock)

    render(<App />)

    expect(await screen.findByText('No Lesson Pages yet')).toBeInTheDocument()
    expect(
      screen.getByText(/Browsing this tab never generates a page/i),
    ).toBeInTheDocument()
    expect(screen.queryByTestId('lesson-subtopic-algo-bfs')).not.toBeInTheDocument()
    expect(
      screen.queryByTestId('lesson-subtopic-algo-dijkstra'),
    ).not.toBeInTheDocument()
    expect(screen.queryByTestId('lesson-page-refresh')).not.toBeInTheDocument()
    expect(
      fetchMock.mock.calls.some(([input]) =>
        new URL(String(input), 'http://localhost').pathname.startsWith(
          '/api/lessons/',
        ),
      ),
    ).toBe(false)
  })

  it('removes a stale listed lesson without offering generation when its detail is gone', async () => {
    const server = installMockFetch()
    const stalePage = makeLessonPage()
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const pathname = new URL(String(input), 'http://localhost').pathname
        if (pathname === '/api/subjects/algorithms-lab/lessons') {
          return jsonResponse(lessonListItems(stalePage))
        }
        if (pathname === '/api/lessons/algo-dijkstra') {
          return jsonResponse(
            {
              detail: {
                code: 'LESSON_PAGE_NOT_FOUND',
                message: "No Lesson Page found for subtopic 'algo-dijkstra'.",
              },
            },
            404,
          )
        }
        return server.fetchMock(input, init)
      },
    )
    vi.stubGlobal('fetch', fetchMock)

    render(<App />)

    expect(await screen.findByText('No Lesson Pages yet')).toBeInTheDocument()
    expect(screen.queryByTestId('lesson-page-viewer')).not.toBeInTheDocument()
    expect(screen.queryByTestId('lesson-page-refresh')).not.toBeInTheDocument()
    expect(
      fetchMock.mock.calls.some(
        ([input, init]) =>
          String(input).includes('/refresh') &&
          (init?.method || 'GET').toUpperCase() === 'POST',
      ),
    ).toBe(false)
  })

  it('embeds visual artifacts by ID when lesson response only provides artifact IDs', async () => {
    const server = installMockFetch()
    const pageWithIdsOnly = makeLessonPage({
      embedded_artifacts: [],
      embedded_artifact_ids: [ARTIFACT.artifact_id],
    })
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const urlStr =
          typeof input === 'string'
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url
        const parsed = new URL(urlStr, 'http://localhost')
        if (
          parsed.pathname === '/api/subjects/algorithms-lab/lessons' &&
          (init?.method || 'GET').toUpperCase() === 'GET'
        ) {
          return jsonResponse(lessonListItems(pageWithIdsOnly))
        }
        if (
          parsed.pathname === '/api/lessons/algo-dijkstra' &&
          (init?.method || 'GET').toUpperCase() === 'GET'
        ) {
          return jsonResponse(pageWithIdsOnly)
        }
        if (parsed.pathname === '/api/visual-artifacts/art-bfs') {
          return jsonResponse(ARTIFACT)
        }
        return server.fetchMock(input, init)
      },
    )
    vi.stubGlobal('fetch', fetchMock)

    render(<App />)

    const iframe = await screen.findByTestId('visual-artifact-frame')
    expect(iframe.getAttribute('sandbox')).toBe('allow-scripts')
    expect(iframe.getAttribute('srcdoc')).toContain(ARTIFACT.html_content)
    expect(iframe.getAttribute('srcdoc')).toContain(ARTIFACT.js_content)
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes('/api/visual-artifacts/art-bfs'),
      ),
    ).toBe(true)
  })

  it('shows a Lesson Page link after low-score session close auto-generates one', async () => {
    window.location.hash = '#/subjects/algorithms-lab/live/sess-algo-1'
    const server = installMockFetch()
    server.state.sessions[0].status = 'active'
    server.state.sessions[0].mode = 'study'
    const generatedPage = makeLessonPage({
      generated_reason: 'low_score_auto',
      embedded_artifacts: [],
      embedded_artifact_ids: [],
      anchor_ids: [],
      anchors: [],
    })
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const urlStr =
          typeof input === 'string'
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url
        const parsed = new URL(urlStr, 'http://localhost')
        const method = (init?.method || 'GET').toUpperCase()
        if (
          parsed.pathname === '/api/sessions/sess-algo-1/close' &&
          method === 'POST'
        ) {
          const session = server.state.sessions.find((s) => s.id === 'sess-algo-1')!
          session.status = 'closed'
          return jsonResponse({
            ...session,
            session_summary: {
              id: 'sum-close',
              session_id: session.id,
              subject_id: session.subject_id,
              subtopic_id: 'algo-dijkstra',
              covered: ['dijkstra'],
              understood: [],
              struggled: ['negative weights'],
              summary_text: 'Closed with a low score; revisit Dijkstra.',
              created_at: '2026-12-23T10:00:00Z',
            },
            lesson_pages: [generatedPage],
          })
        }
        if (
          parsed.pathname === '/api/subjects/algorithms-lab/lessons' &&
          method === 'GET'
        ) {
          return jsonResponse(lessonListItems(generatedPage))
        }
        if (
          parsed.pathname === '/api/lessons/algo-dijkstra' &&
          method === 'GET'
        ) {
          return jsonResponse(generatedPage)
        }
        return server.fetchMock(input, init)
      },
    )
    vi.stubGlobal('fetch', fetchMock)
    const user = userEvent.setup()

    render(<App />)

    await screen.findByTestId('live-study-workspace')
    await user.click(screen.getByRole('button', { name: /end session/i }))

    const viewButton = await screen.findByRole('button', {
      name: /view lesson page/i,
    })
    await user.click(viewButton)
    expect(window.location.hash).toContain('/lessons')
    expect(await screen.findByTestId('lesson-page-viewer')).toBeInTheDocument()
  })

  it('allows switching subtopics after opening a Lesson Page from an initial subtopic link', async () => {
    window.location.hash = '#/subjects/algorithms-lab/lessons?subtopic=algo-dijkstra'
    const server = installMockFetch()
    const dijkstraPage = makeLessonPage()
    const bfsPage = makeLessonPage({
      subtopic_id: 'algo-bfs',
      subtopic_title: 'Breadth-First Search',
      summary_markdown: '# Breadth-First Search\n\nFIFO frontier.',
      embedded_artifact_ids: [],
      embedded_artifacts: [],
      anchors: [],
      anchor_ids: [],
    })
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const urlStr =
          typeof input === 'string'
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url
        const parsed = new URL(urlStr, 'http://localhost')
        if (
          parsed.pathname === '/api/subjects/algorithms-lab/lessons' &&
          (init?.method || 'GET').toUpperCase() === 'GET'
        ) {
          return jsonResponse(lessonListItems(dijkstraPage, bfsPage))
        }
        if (
          parsed.pathname === '/api/lessons/algo-dijkstra' &&
          (init?.method || 'GET').toUpperCase() === 'GET'
        ) {
          return jsonResponse(dijkstraPage)
        }
        if (
          parsed.pathname === '/api/lessons/algo-bfs' &&
          (init?.method || 'GET').toUpperCase() === 'GET'
        ) {
          return jsonResponse(bfsPage)
        }
        return server.fetchMock(input, init)
      },
    )
    vi.stubGlobal('fetch', fetchMock)
    const user = userEvent.setup()

    render(<App />)
    expect(await screen.findByTestId('lesson-page-viewer')).toBeInTheDocument()
    await user.click(screen.getByTestId('lesson-subtopic-algo-bfs'))
    expect(
      (await screen.findAllByRole('heading', { name: 'Breadth-First Search' })).length,
    ).toBeGreaterThan(0)
    expect(
      fetchMock.mock.calls.some(([input]) => String(input).includes('/api/lessons/algo-bfs')),
    ).toBe(true)
  })

  it('renders remaining artifacts quietly when an embedded artifact was deleted (404)', async () => {
    window.location.hash = '#/subjects/algorithms-lab/lessons?subtopic=algo-dijkstra'
    const server = installMockFetch()
    const pageWithMissing = makeLessonPage({
      embedded_artifacts: [],
      embedded_artifact_ids: ['art-deleted', ARTIFACT.artifact_id],
    })
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const urlStr =
          typeof input === 'string'
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url
        const parsed = new URL(urlStr, 'http://localhost')
        if (parsed.pathname === '/api/subjects/algorithms-lab/lessons') {
          return jsonResponse(lessonListItems(pageWithMissing))
        }
        if (parsed.pathname === '/api/lessons/algo-dijkstra') {
          return jsonResponse(pageWithMissing)
        }
        if (parsed.pathname === '/api/visual-artifacts/art-deleted') {
          return jsonResponse({ detail: "Visual artifact 'art-deleted' not found" }, 404)
        }
        if (parsed.pathname === '/api/visual-artifacts/art-bfs') {
          return jsonResponse(ARTIFACT)
        }
        return server.fetchMock(input, init)
      },
    )
    vi.stubGlobal('fetch', fetchMock)

    render(<App />)
    const frame = await screen.findByTestId('visual-artifact-frame')
    expect(frame.getAttribute('srcdoc')).toContain(ARTIFACT.html_content)
    expect(screen.queryByText(/not found/i)).not.toBeInTheDocument()
  })
})
