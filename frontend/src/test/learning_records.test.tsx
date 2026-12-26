import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { installMockFetch } from './mockApi'

function mountAlgorithmsRecords() {
  window.location.hash = '#/subjects/algorithms-lab/learning-records'
  const server = installMockFetch()
  vi.stubGlobal('fetch', vi.fn(server.fetchMock))
  return server
}

describe('Subject Learning Records read-only UI', () => {
  beforeEach(() => {
    window.location.hash = '#/'
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('lists records, opens detail via API, follows superseded chain, and exposes no write controls', async () => {
    const server = mountAlgorithmsRecords()
    const user = userEvent.setup()
    render(<App />)

    expect(
      await screen.findByRole('tab', { name: /Learning Records \(3\)/i }),
    ).toBeInTheDocument()
    const list = await screen.findByTestId('learning-records-list')
    expect(within(list).getByText('0001-bfs-queue')).toBeInTheDocument()
    expect(within(list).getByText('0002-bfs-reconstruction')).toBeInTheDocument()
    expect(within(list).getByText('0003-dijkstra-negative-edges')).toBeInTheDocument()
    expect(within(list).getAllByText('Superseded').length).toBeGreaterThan(0)
    expect(within(list).getAllByText('Active').length).toBeGreaterThan(0)

    await user.click(within(list).getByTestId('learning-record-item-lr-bfs-2'))
    const detail = await screen.findByTestId('learning-record-detail')
    expect(
      await within(detail).findByText(
        'Parent pointers recover the shortest path after BFS completes.',
      ),
    ).toBeInTheDocument()
    expect(
      within(detail).getByText('Start with parent-pointer reconstruction before harder graph problems.'),
    ).toBeInTheDocument()
    expect(within(detail).getByText('0002-bfs-reconstruction')).toBeInTheDocument()
    expect(within(detail).getByText('ev-bfs-2')).toBeInTheDocument()
    expect(within(detail).getByText('sess-algo-1')).toBeInTheDocument()
    expect(within(detail).getByText(/Trace BFS level order and queue invariants/)).toBeInTheDocument()

    const chain = within(detail).getByTestId('learning-record-chain')
    const previousLink = within(chain).getByRole('button', { name: /0001-bfs-queue/i })
    await user.click(previousLink)

    await waitFor(() => {
      expect(
        within(screen.getByTestId('learning-record-detail')).getByRole('heading', {
          name: 'BFS queue invariant',
        }),
      ).toBeInTheDocument()
    })
    const oldDetail = screen.getByTestId('learning-record-detail')
    expect(within(oldDetail).getByText('Superseded')).toBeInTheDocument()
    expect(
      within(oldDetail).getByRole('button', { name: /Superseded by 0002-bfs-reconstruction/i }),
    ).toBeInTheDocument()

    const workspace = screen.getByTestId('learning-records-workspace')
    for (const forbidden of [/create/i, /edit/i, /delete/i, /save/i]) {
      expect(within(workspace).queryByRole('button', { name: forbidden })).toBeNull()
    }
    expect(
      server.calls.some(
        (call) =>
          call.url.includes('/learning-records') &&
          call.method !== 'GET' &&
          call.method !== 'HEAD',
      ),
    ).toBe(false)
    expect(
      server.calls.some(
        (call) =>
          call.method === 'GET' &&
          call.url === '/api/subjects/algorithms-lab/learning-records/lr-bfs-2',
      ),
    ).toBe(true)
  })

  it('filters records deterministically by subtopic and intended outcome', async () => {
    mountAlgorithmsRecords()
    const user = userEvent.setup()
    render(<App />)

    await screen.findByTestId('learning-records-list')
    const subtopicFilter = screen.getByLabelText(/Filter by subtopic/i)
    const outcomeFilter = screen.getByLabelText(/Filter by intended outcome/i)

    await user.selectOptions(subtopicFilter, 'algo-dijkstra')
    expect(screen.getByTestId('learning-record-item-lr-dijkstra-3')).toBeInTheDocument()
    expect(screen.queryByTestId('learning-record-item-lr-bfs-2')).toBeNull()
    expect(screen.queryByTestId('learning-record-item-lr-bfs-1')).toBeNull()

    await user.selectOptions(subtopicFilter, '')
    expect(screen.getByTestId('learning-record-item-lr-bfs-2')).toBeInTheDocument()
    expect(screen.getByTestId('learning-record-item-lr-dijkstra-3')).toBeInTheDocument()

    await user.selectOptions(outcomeFilter, 'o2')
    expect(screen.getByTestId('learning-record-item-lr-dijkstra-3')).toBeInTheDocument()
    expect(screen.queryByTestId('learning-record-item-lr-bfs-2')).toBeNull()

    await user.selectOptions(outcomeFilter, 'o1')
    expect(screen.getByTestId('learning-record-item-lr-bfs-1')).toBeInTheDocument()
    expect(screen.getByTestId('learning-record-item-lr-bfs-2')).toBeInTheDocument()
    expect(screen.queryByTestId('learning-record-item-lr-dijkstra-3')).toBeNull()

    await user.selectOptions(subtopicFilter, 'algo-dijkstra')
    expect(screen.queryByTestId('learning-record-item-lr-bfs-2')).toBeNull()
    expect(screen.queryByTestId('learning-record-item-lr-dijkstra-3')).toBeNull()
    expect(screen.getByText(/No records match these filters/i)).toBeInTheDocument()
  })

  it('shows the legacy empty state for a subject with no Learning Records and no cross-subject leakage', async () => {
    window.location.hash = '#/subjects/rubiks-cube/learning-records'
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    render(<App />)

    expect(
      await screen.findByRole('tab', { name: /Learning Records \(0\)/i }),
    ).toBeInTheDocument()
    expect(await screen.findByText('No Learning Records yet')).toBeInTheDocument()
    expect(screen.getByText(/study agents/i)).toBeInTheDocument()
    expect(screen.queryByText(/BFS queue invariant/i)).toBeNull()
    expect(screen.queryByTestId('learning-record-item-lr-bfs-2')).toBeNull()
    const workspace = screen.getByTestId('learning-records-workspace')
    expect(within(workspace).queryByRole('button', { name: /create|edit|delete/i })).toBeNull()
    expect(
      server.calls.some(
        (call) =>
          call.method === 'GET' &&
          call.url === '/api/subjects/rubiks-cube/learning-records',
      ),
    ).toBe(true)
  })
})
