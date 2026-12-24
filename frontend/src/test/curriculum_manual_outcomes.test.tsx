import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { installMockFetch } from './mockApi'

describe('Manual Curriculum Intended Outcome validation', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('blocks manual subtopic creation without an Intended Outcome and shows inline guidance', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/curriculum'

    render(<App />)

    await screen.findByTestId('subtopic-row-algo-bfs')
    await user.click(screen.getByRole('button', { name: /^subtopic$/i }))
    await user.type(screen.getByLabelText(/subtopic title/i), 'Manual Outcomes Subtopic')
    await user.click(screen.getByRole('button', { name: /save subtopic/i }))

    const alert = await screen.findByText(/at least one intended outcome/i)
    expect(alert.closest('[role="alert"]')).not.toBeNull()
    expect(alert).toHaveTextContent(/before saving/i)
    expect(screen.getByLabelText('Intended Outcome 1')).toHaveAttribute(
      'aria-invalid',
      'true',
    )
    expect(
      server.calls.some(
        (call) => call.method === 'POST' && call.url === '/api/curriculum/subtopics',
      ),
    ).toBe(false)

    await user.type(
      screen.getByLabelText('Intended Outcome 1'),
      'Explain the invocation boundary.',
    )
    expect(screen.queryByText(/at least one intended outcome/i)).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /save subtopic/i }))
    await waitFor(() => {
      expect(
        server.calls.some(
          (call) => call.method === 'POST' && call.url === '/api/curriculum/subtopics',
        ),
      ).toBe(true)
    })
    const createCall = server.calls.find(
      (call) => call.method === 'POST' && call.url === '/api/curriculum/subtopics',
    )
    expect(createCall?.body).toMatchObject({
      outcomes: { o1: 'Explain the invocation boundary.' },
      require_intended_outcomes: true,
    })
  })

  it('surfaces an HTTP Intended Outcome validation error inline without losing the form', async () => {
    const server = installMockFetch()
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const urlStr =
        typeof input === 'string'
          ? input
          : input instanceof URL
            ? input.toString()
            : input.url
      const url = new URL(urlStr, 'http://localhost')
      if (init?.method === 'POST' && url.pathname === '/api/curriculum/subtopics') {
        const detail =
          'New subtopic requires at least one descriptive Intended Outcome before saving.'
        return new Response(
          JSON.stringify({
            detail,
            error: { code: 'OUTCOMES_REQUIRED', message: detail, field: 'outcomes' },
          }),
          {
            status: 422,
            headers: { 'Content-Type': 'application/json' },
          },
        )
      }
      return server.fetchMock(input, init)
    })
    vi.stubGlobal('fetch', fetchMock)
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/curriculum'

    render(<App />)

    await screen.findByTestId('subtopic-row-algo-bfs')
    await user.click(screen.getByRole('button', { name: /^subtopic$/i }))
    await user.type(screen.getByLabelText(/subtopic title/i), 'HTTP Rejected Subtopic')
    await user.type(
      screen.getByLabelText('Intended Outcome 1'),
      'Explain the HTTP validation path.',
    )
    await user.click(screen.getByRole('button', { name: /save subtopic/i }))

    const alert = await screen.findByText(
      'New subtopic requires at least one descriptive Intended Outcome before saving.',
    )
    expect(alert.closest('[role="alert"]')).not.toBeNull()
    expect(screen.getByLabelText('Intended Outcome 1')).toHaveValue(
      'Explain the HTTP validation path.',
    )
    expect(screen.getByLabelText(/subtopic title/i)).toHaveValue('HTTP Rejected Subtopic')
  })

  it('keeps existing legacy subtopics editable without backfilling outcomes', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/curriculum'

    render(<App />)

    const row = await screen.findByTestId('subtopic-row-algo-bfs')
    await user.click(
      within(row).getByRole('button', { name: /edit subtopic breadth-first search/i }),
    )
    await user.type(within(row).getByLabelText('Subtopic Title'), ' Edited')
    await user.click(within(row).getByRole('button', { name: /save subtopic/i }))

    await waitFor(() => {
      expect(
        server.calls.some(
          (call) =>
            call.method === 'PATCH' &&
            call.url === '/api/curriculum/subtopics/algo-bfs',
        ),
      ).toBe(true)
    })
    const updateCall = server.calls.find(
      (call) =>
        call.method === 'PATCH' && call.url === '/api/curriculum/subtopics/algo-bfs',
    )
    expect(updateCall?.body).toMatchObject({
      title: 'Breadth-First Search Edited',
      outcomes: {},
    })
    expect(screen.queryByText(/at least one intended outcome/i)).not.toBeInTheDocument()
  })
})
