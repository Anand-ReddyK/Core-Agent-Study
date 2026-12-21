import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { installMockFetch } from './mockApi'

describe('Core Study Workbench UI', () => {
  beforeEach(() => {
    window.location.hash = '#/'
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('renders isolated subjects on Home Hub and creates a new subject via Manual Modal', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<App />)

    expect(await screen.findByText('Algorithms Lab')).toBeInTheDocument()
    expect(screen.getByText('Speedcubing')).toBeInTheDocument()
    expect(screen.getByText('Prepare for systems coding rounds')).toBeInTheDocument()
    expect(screen.getByText('Average sub-20 seconds')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /new subject/i }))

    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText(/subject title/i), 'Rust Systems')
    await user.clear(within(dialog).getByLabelText(/subject id/i))
    await user.type(within(dialog).getByLabelText(/subject id/i), 'rust-systems')
    await user.type(within(dialog).getByLabelText(/description/i), 'Ownership, lifetimes, and async.')
    await user.type(within(dialog).getByLabelText(/goal purpose/i), 'Ship safe systems services')

    const milestoneLabel = within(dialog).getByLabelText(/milestone label/i)
    await user.clear(milestoneLabel)
    await user.type(milestoneLabel, 'Production Ready')

    await user.click(within(dialog).getByRole('button', { name: /create subject/i }))

    await waitFor(() => {
      expect(screen.getByText('Rust Systems')).toBeInTheDocument()
    })
    expect(screen.getByText('Ship safe systems services')).toBeInTheDocument()

    const createCall = server.calls.find(
      (c) => c.method === 'POST' && c.url === '/api/subjects',
    )
    expect(createCall).toBeDefined()
    expect(createCall?.body).toMatchObject({
      id: 'rust-systems',
      title: 'Rust Systems',
      goal: { purpose: 'Ship safe systems services' },
      milestones: [expect.objectContaining({ label: 'Production Ready' })],
    })
  })

  it('strictly isolates workspace data when switching between Subjects', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()

    render(<App />)
    await screen.findByText('Algorithms Lab')

    // Open Subject A (Algorithms Lab)
    const openButtons = screen.getAllByRole('button', { name: /open workspace/i })
    await user.click(openButtons[0])

    expect(await screen.findByRole('button', { name: 'Breadth-First Search' })).toBeInTheDocument()
    expect(screen.queryByText('Intuitive F2L')).not.toBeInTheDocument()

    // Switch to Subject B (Speedcubing) via Subject Switcher menu
    await user.click(screen.getByRole('button', { name: /switch subject/i }))
    const speedcubingItem = await screen.findByRole('menuitem', { name: /speedcubing/i })
    await user.click(speedcubingItem)

    expect(await screen.findByText('Intuitive F2L')).toBeInTheDocument()
    expect(screen.queryByText('Breadth-First Search')).not.toBeInTheDocument()

    // Verify all workspace API requests for Subject B were scoped to rubiks-cube
    expect(
      server.calls.some((c) => c.url === '/api/subjects/rubiks-cube/curriculum'),
    ).toBe(true)
    expect(
      server.calls.some((c) => c.url === '/api/flashcards?subject_id=rubiks-cube'),
    ).toBe(true)
    expect(
      server.calls.some((c) => c.url === '/api/subjects/rubiks-cube/glossary'),
    ).toBe(true)
  })

  it('supports curriculum CRUD and surfaces backend prerequisite cycle errors cleanly', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/curriculum'

    render(<App />)
    expect(await screen.findByText('Graph Traversal')).toBeInTheDocument()

    // Add a new Topic
    await user.click(screen.getByRole('button', { name: /add topic/i }))
    await user.type(screen.getByLabelText(/topic title/i), 'Dynamic Programming')
    await user.clear(screen.getByLabelText(/topic id/i))
    await user.type(screen.getByLabelText(/topic id/i), 'algo-dp')
    await user.click(screen.getByRole('button', { name: /save topic/i }))
    expect(await screen.findByText('Dynamic Programming')).toBeInTheDocument()

    // Attempt to create a prerequisite cycle: make BFS depend on Dijkstra (which already depends on BFS)
    const bfsRow = screen.getByTestId('subtopic-row-algo-bfs')
    await user.click(within(bfsRow).getByRole('button', { name: /prerequisites/i }))
    const prereqCheckbox = await screen.findByRole('checkbox', { name: /dijkstra shortest path/i })
    await user.click(prereqCheckbox)
    await user.click(screen.getByRole('button', { name: /save prerequisites/i }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(/cycle detected/i)
    // Original subtopics remain intact
    expect(screen.getByRole('button', { name: 'Breadth-First Search' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Dijkstra Shortest Path' })).toBeInTheDocument()
  })

  it('views rendered markdown, edits, saves (PUT), and deletes (DELETE) a subtopic note', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/notes'

    render(<App />)

    const preview = await screen.findByTestId('note-preview')
    expect(preview).toHaveTextContent('BFS Queue Invariant')
    expect(preview.querySelector('strong')).toHaveTextContent('FIFO')

    const editor = screen.getByLabelText(/note markdown/i)
    await user.clear(editor)
    await user.type(editor, '## Updated BFS\n\nUses a queue.')
    expect(screen.getByText('Unsaved')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /save note/i }))
    expect(await screen.findByText('Note saved.')).toBeInTheDocument()
    expect(screen.getByTestId('note-preview')).toHaveTextContent('Updated BFS')

    const putCall = server.calls.find(
      (c) => c.method === 'PUT' && c.url === '/api/subjects/algorithms-lab/notes/algo-bfs',
    )
    expect(putCall?.body).toMatchObject({
      content_markdown: '## Updated BFS\n\nUses a queue.',
    })

    await user.click(screen.getByRole('button', { name: /delete note/i }))
    expect(await screen.findByText('Note deleted.')).toBeInTheDocument()
    expect(
      server.calls.some(
        (c) =>
          c.method === 'DELETE' && c.url === '/api/subjects/algorithms-lab/notes/algo-bfs',
      ),
    ).toBe(true)
  })

  it('reveals flashcard back, submits 0-4 recall rating, displays scheduling delta, and advances', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/flashcards'

    render(<App />)

    expect(
      await screen.findByText('Time complexity of BFS with adjacency list?'),
    ).toBeInTheDocument()
    expect(screen.queryByText('O(V + E)')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /reveal answer/i }))
    expect(await screen.findByText('O(V + E)')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /3\s*good/i }))

    const deltaBanner = await screen.findByTestId('scheduling-delta')
    expect(deltaBanner).toHaveTextContent(/interval: 1d → 3d/i)
    expect(deltaBanner).toHaveTextContent(/streak: 0 → 1/i)

    const reviewCall = server.calls.find(
      (c) => c.method === 'POST' && c.url === '/api/flashcards/card-bfs-time/review',
    )
    expect(reviewCall?.body).toEqual({ score: 3 })

    // Advances to the next due card
    expect(
      await screen.findByText('What edge weight constraint does Dijkstra require?'),
    ).toBeInTheDocument()
  })

  it('adds a glossary term and unlinks or deletes a source cleanly', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/glossary'

    render(<App />)

    expect(await screen.findByText('Edge Relaxation')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /add term/i }))
    await user.type(screen.getByLabelText(/^term \*/i), 'Priority Queue')
    await user.type(
      screen.getByLabelText(/definition \*/i),
      'Abstract data type returning the highest-priority element first.',
    )
    await user.click(screen.getByRole('button', { name: /save term/i }))

    expect(await screen.findByText('Priority Queue')).toBeInTheDocument()
    expect(
      server.calls.some(
        (c) =>
          c.method === 'POST' && c.url === '/api/subjects/algorithms-lab/glossary/terms',
      ),
    ).toBe(true)

    // Switch to Sources sub-tab
    await user.click(screen.getByRole('tab', { name: /^sources \(/i }))
    expect(await screen.findByText('Shared Study Reference')).toBeInTheDocument()
    expect(screen.getByText(/shared \(2 subjects\)/i)).toBeInTheDocument()

    const sharedRow = screen.getByTestId('source-row-shared-ref')
    await user.click(within(sharedRow).getByRole('button', { name: /unlink/i }))

    await waitFor(() => {
      expect(screen.queryByText('Shared Study Reference')).not.toBeInTheDocument()
    })
    expect(
      server.calls.some(
        (c) =>
          c.method === 'DELETE' &&
          c.url === '/api/subjects/algorithms-lab/sources/shared-ref',
      ),
    ).toBe(true)
  })

  it('invokes /pause, /resume, and /close on session lifecycle controls', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/sessions'

    render(<App />)

    const row = await screen.findByTestId('session-row-sess-algo-1')
    expect(within(row).getByText('active')).toBeInTheDocument()

    await user.click(within(row).getByRole('button', { name: /pause/i }))
    expect(await within(row).findByText('paused')).toBeInTheDocument()
    expect(
      server.calls.some((c) => c.method === 'POST' && c.url === '/api/sessions/sess-algo-1/pause'),
    ).toBe(true)

    await user.click(within(row).getByRole('button', { name: /resume/i }))
    expect(await within(row).findByText('active')).toBeInTheDocument()
    expect(
      server.calls.some((c) => c.method === 'POST' && c.url === '/api/sessions/sess-algo-1/resume'),
    ).toBe(true)

    await user.click(within(row).getByRole('button', { name: /close/i }))
    expect(await within(row).findByText('closed')).toBeInTheDocument()
    expect(
      server.calls.some((c) => c.method === 'POST' && c.url === '/api/sessions/sess-algo-1/close'),
    ).toBe(true)
  })
})
