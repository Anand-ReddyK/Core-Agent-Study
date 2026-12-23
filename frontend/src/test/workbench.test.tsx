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
    await user.click(within(dialog).getByRole('tab', { name: /manual form/i }))
    expect(within(dialog).getByLabelText(/study frequency/i)).toHaveValue('weekly')
    expect(within(dialog).getByLabelText(/sessions per week/i)).toHaveValue(3)
    const sessionMinutes = within(dialog).getByLabelText(/target session/i)
    expect(sessionMinutes).toHaveValue(30)
    await user.clear(sessionMinutes)
    await user.type(sessionMinutes, '45')
    await user.type(within(dialog).getByLabelText(/subject title/i), 'Rust Systems')
    await user.clear(within(dialog).getByLabelText(/subject id/i))
    await user.type(within(dialog).getByLabelText(/subject id/i), 'rust-systems')
    await user.type(within(dialog).getByLabelText(/^description$/i), 'Ownership, lifetimes, and async.')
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
      cadence: {
        frequency: 'weekly',
        target_session_minutes: 45,
        days_between_nudges: 7,
        sessions_per_week: 3,
        preferred_days: [],
      },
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

  it('renders milestone thresholds and prerequisite chips as separate stacked rows', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    window.location.hash = '#/subjects/algorithms-lab/curriculum'

    render(<App />)

    const row = await screen.findByTestId('subtopic-row-algo-dijkstra')
    const thresholds = within(row).getByTestId('milestone-thresholds-algo-dijkstra')
    const prereqs = within(row).getByTestId('prerequisite-chips-algo-dijkstra')

    expect(thresholds).toHaveTextContent('Round Ready: 2.5')
    expect(thresholds).not.toHaveTextContent(/prereq/i)
    expect(prereqs).toHaveTextContent(/Prereqs:/)
    expect(prereqs).toHaveTextContent('Breadth-First Search')
    expect(thresholds.contains(prereqs)).toBe(false)
    expect(prereqs.contains(thresholds)).toBe(false)
    expect(thresholds.parentElement).toBe(prereqs.parentElement)
    expect(thresholds.parentElement?.className).toContain('space-y-1.5')
    expect(prereqs.className).toContain('flex-wrap')
    expect(prereqs.className).not.toContain('inline-flex')
  })

  it('views rendered markdown, edits, saves (PUT), and deletes (DELETE) a subtopic note', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/notes'

    render(<App />)

    expect(
      await screen.findByRole('tab', { name: 'Agent Notes (1)' }),
    ).toBeInTheDocument()
    expect(screen.getByText('(1 saved)')).toBeInTheDocument()
    const preview = await screen.findByTestId('note-preview')
    expect(preview).toHaveTextContent('BFS Queue Invariant')
    expect(preview.querySelector('strong')).toHaveTextContent('FIFO')

    const editor = screen.getByLabelText(/note markdown/i)
    await user.clear(editor)
    await user.type(editor, '## Updated BFS\n\nUses a queue.')
    expect(screen.getByText('Unsaved')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /save agent note/i }))
    expect(await screen.findByText('Agent Note saved.')).toBeInTheDocument()
    expect(screen.getByTestId('note-preview')).toHaveTextContent('Updated BFS')

    const putCall = server.calls.find(
      (c) => c.method === 'PUT' && c.url === '/api/subjects/algorithms-lab/notes/algo-bfs',
    )
    expect(putCall?.body).toMatchObject({
      content_markdown: '## Updated BFS\n\nUses a queue.',
    })

    await user.click(screen.getByRole('button', { name: /delete agent note/i }))
    expect(await screen.findByText('Agent Note deleted.')).toBeInTheDocument()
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

  it('keeps active Sessions history read-only and links to the live workspace', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/sessions'

    render(<App />)

    const row = await screen.findByTestId('session-row-sess-algo-1')
    expect(within(row).getByText('active')).toBeInTheDocument()
    expect(within(row).getByTestId('session-duration-sess-algo-1')).toHaveTextContent('2m')
    expect(within(row).getByRole('button', { name: /open live workspace/i })).toBeInTheDocument()

    expect(await screen.findByTestId('session-read-only-history')).toBeInTheDocument()
    expect(screen.queryByLabelText(/chat message/i)).not.toBeInTheDocument()
    expect(await screen.findByTestId('sessions-live-workspace-link')).toBeInTheDocument()

    await user.click(within(row).getByRole('button', { name: /open live workspace/i }))
    expect(await screen.findByTestId('live-study-workspace')).toBeInTheDocument()
    expect(window.location.hash).toBe('#/subjects/algorithms-lab/live/sess-algo-1')
  })

  it('invokes /pause, /resume, and /close in the live workspace controls', async () => {
    const server = installMockFetch()
    server.state.sessions[0].mode = 'study'
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/live/sess-algo-1'

    render(<App />)
    await screen.findByTestId('live-study-workspace')

    await user.click(await screen.findByRole('button', { name: /^pause$/i }))
    expect(
      server.calls.some((c) => c.method === 'POST' && c.url === '/api/sessions/sess-algo-1/pause'),
    ).toBe(true)
    await user.click(await screen.findByRole('button', { name: /^resume$/i }))
    expect(
      server.calls.some((c) => c.method === 'POST' && c.url === '/api/sessions/sess-algo-1/resume'),
    ).toBe(true)
    await user.click(await screen.findByRole('button', { name: /end session/i }))
    expect(
      server.calls.some((c) => c.method === 'POST' && c.url === '/api/sessions/sess-algo-1/close'),
    ).toBe(true)
  })

  it('resets workspace tab state (open forms, filters) when switching Subjects', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/curriculum'

    render(<App />)
    await screen.findByText('Graph Traversal')

    // Open Add Topic form on Algorithms Lab
    await user.click(screen.getByRole('button', { name: /add topic/i }))
    expect(screen.getByText('New Topic')).toBeInTheDocument()

    // Switch to Speedcubing via header Subject Switcher
    await user.click(screen.getByRole('button', { name: /switch subject/i }))
    await user.click(await screen.findByRole('menuitem', { name: /speedcubing/i }))

    expect(await screen.findByText('Intuitive F2L')).toBeInTheDocument()
    expect(screen.queryByText('New Topic')).not.toBeInTheDocument()
  })

  it('preserves extra goal/cadence metadata, edits milestone description & subtopic overrides, and validates blank milestone fields', async () => {
    const server = installMockFetch()
    server.state.subjects[0].goal.legacy_default_target = 'safe'
    server.state.subjects[0].cadence.sessions_per_week = 4
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/curriculum'

    render(<App />)
    await screen.findByText('Graph Traversal')

    await user.click(screen.getByRole('button', { name: /subject settings/i }))
    const dialog = await screen.findByRole('dialog')

    // Blank milestone label should show validation error instead of silently dropping
    const labelInput = within(dialog).getByLabelText(/milestone label/i)
    const originalLabel = (labelInput as HTMLInputElement).value
    await user.clear(labelInput)
    await user.click(within(dialog).getByRole('button', { name: /save changes/i }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(/requires both/i)

    // Restore label, edit outcome description, and add a subtopic override
    await user.type(labelInput, originalLabel)
    const descInput = within(dialog).getByLabelText(/outcome description/i)
    await user.clear(descInput)
    await user.type(descInput, 'Updated outcome criteria')
    await user.type(
      within(dialog).getByLabelText(/new override subtopic id for milestone 1/i),
      'algo-bfs',
    )
    await user.click(within(dialog).getByRole('button', { name: /^add$/i }))
    await user.click(within(dialog).getByRole('button', { name: /save changes/i }))

    expect(await within(dialog).findByText('Subject settings saved.')).toBeInTheDocument()
    const patchCall = server.calls.find(
      (c) => c.method === 'PATCH' && c.url === '/api/subjects/algorithms-lab',
    )
    expect(patchCall?.body).toMatchObject({
      goal: { legacy_default_target: 'safe' },
      cadence: { sessions_per_week: 4 },
      milestones: [
        expect.objectContaining({
          label: originalLabel,
          description: 'Updated outcome criteria',
          subtopic_thresholds: { 'algo-bfs': 2.5 },
        }),
      ],
    })
  })

  it('handles malformed hash URLs safely without crashing', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    window.location.hash = '#/subjects/100%'

    render(<App />)
    expect(await screen.findByText(/Subject “100%” was not found\./)).toBeInTheDocument()
  })

  it('renders javascript: source URLs as plain text and passes invalid glossary used_in to API', async () => {
    const server = installMockFetch()
    server.state.sources['algorithms-lab'].push({
      id: 'xss-src',
      authority_type: 'reference',
      evidence_quality: 'reference',
      status: 'active',
      title: 'Suspicious Source',
      url: 'javascript:alert(1)',
      accessed_at: null,
      reviewed_at: null,
      review_by: null,
      implementation: null,
      license_name: null,
      legacy: false,
      apis: [],
      capabilities: [],
      topics: [],
      subject_ids: ['algorithms-lab'],
      created_at: '2026-12-21T12:00:00Z',
      updated_at: '2026-12-21T12:00:00Z',
    })
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/glossary'

    render(<App />)
    await screen.findByText('Edge Relaxation')

    // Invalid used_in subtopic ID should reach API and display 400 error banner
    await user.click(screen.getByRole('button', { name: /add term/i }))
    await user.type(screen.getByLabelText(/^term \*/i), 'Bad Ref Term')
    await user.type(screen.getByLabelText(/definition \*/i), 'Testing backend validation')
    await user.type(screen.getByLabelText(/used in subtopics/i), 'nonexistent-subtopic')
    await user.click(screen.getByRole('button', { name: /save term/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent(/nonexistent-subtopic/i)

    // Switch to Sources sub-tab and verify javascript: URL is NOT an anchor tag
    await user.click(screen.getByRole('tab', { name: /^sources \(/i }))
    const xssRow = await screen.findByTestId('source-row-xss-src')
    expect(within(xssRow).getByText('javascript:alert(1)')).toBeInTheDocument()
    expect(within(xssRow).queryByRole('link')).not.toBeInTheDocument()
  })

  it('disables New Card on cross-subject Flashcards deck when no Subjects exist', async () => {
    const server = installMockFetch()
    server.state.subjects = []
    server.state.flashcards = []
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    window.location.hash = '#/flashcards'

    render(<App />)
    const newCardBtn = await screen.findByRole('button', { name: /new card/i })
    expect(newCardBtn).toBeDisabled()
  })
})
