import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { createSeedState, installMockFetch } from './mockApi'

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
    await user.type(
      within(dialog).getByLabelText(/success looks like/i),
      'Ship safe services{enter}Review unsafe abstractions',
    )
    await user.type(within(dialog).getByLabelText(/constraints/i), '30 minutes per weekday')
    await user.type(within(dialog).getByLabelText(/out of scope/i), 'Compiler backend internals')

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
      goal: {
        why: 'Ship safe systems services',
        purpose: 'Ship safe systems services',
        success_looks_like: ['Ship safe services', 'Review unsafe abstractions'],
        constraints: ['30 minutes per weekday'],
        out_of_scope: ['Compiler backend internals'],
      },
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

  it('edits Mission with confirmation before overwrite and displays Mission fields in the workspace', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/curriculum'

    render(<App />)
    await screen.findByText('Graph Traversal')
    expect(
      screen.getByText(/Success looks like: Explain graph traversals and complexity trade-offs/),
    ).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /subject settings/i }))
    const dialog = await screen.findByRole('dialog')

    const whyInput = within(dialog).getByLabelText(/goal purpose/i)
    await user.clear(whyInput)
    await user.type(whyInput, 'Master algorithm design for interviews')
    const successInput = within(dialog).getByLabelText(/success looks like/i)
    await user.clear(successInput)
    await user.type(successInput, 'Design optimal solutions{enter}Prove runtime bounds')
    await user.type(within(dialog).getByLabelText(/constraints/i), '30 minutes per day')
    await user.type(within(dialog).getByLabelText(/out of scope/i), 'Competitive programming tricks')

    await user.click(within(dialog).getByRole('button', { name: /save changes/i }))
    const confirmPanel = await within(dialog).findByRole('alertdialog', {
      name: /confirm mission change/i,
    })
    expect(confirmPanel).toHaveTextContent('Prepare for systems coding rounds')
    expect(confirmPanel).toHaveTextContent('Master algorithm design for interviews')
    expect(confirmPanel).toHaveTextContent('- Design optimal solutions')
    const firstPatch = server.calls.find(
      (c) => c.method === 'PATCH' && c.url === '/api/subjects/algorithms-lab',
    )
    expect(firstPatch?.body).toMatchObject({
      goal: {
        why: 'Master algorithm design for interviews',
        purpose: 'Master algorithm design for interviews',
        success_looks_like: ['Design optimal solutions', 'Prove runtime bounds'],
        constraints: ['30 minutes per day'],
        out_of_scope: ['Competitive programming tricks'],
      },
    })
    expect(firstPatch?.body).not.toMatchObject({ confirm_mission_change: true })
    // The server rejected the unconfirmed overwrite, so the existing Mission remains.
    expect(server.state?.subjects[0].goal.purpose).toBe('Prepare for systems coding rounds')

    await user.click(
      within(confirmPanel).getByRole('button', { name: /confirm mission change/i }),
    )
    expect(await within(dialog).findByText('Subject settings saved.')).toBeInTheDocument()
    const patchCalls = server.calls.filter(
      (c) => c.method === 'PATCH' && c.url === '/api/subjects/algorithms-lab',
    )
    const confirmedPatch = patchCalls.at(-1)
    expect(confirmedPatch?.body).toMatchObject({
      confirm_mission_change: true,
      goal: {
        why: 'Master algorithm design for interviews',
        success_looks_like: ['Design optimal solutions', 'Prove runtime bounds'],
        constraints: ['30 minutes per day'],
        out_of_scope: ['Competitive programming tricks'],
      },
    })
    expect(server.state?.subjects[0].goal.why).toBe('Master algorithm design for interviews')
    expect(server.state?.subjects[0].goal.success_looks_like).toEqual([
      'Design optimal solutions',
      'Prove runtime bounds',
    ])

    await user.click(within(dialog).getByRole('button', { name: /^close$/i }))
    expect(
      screen.getByText(/Success looks like: Design optimal solutions; Prove runtime bounds/),
    ).toBeInTheDocument()
    expect(screen.getByText(/Constraints: 30 minutes per day/)).toBeInTheDocument()
    expect(screen.getByText(/Out of scope: Competitive programming tricks/)).toBeInTheDocument()
  })

  it('preserves stored goal extension keys through the Subject settings roundtrip', async () => {
    const server = installMockFetch()
    const initialGoal = server.state!.subjects.find(
      (subject) => subject.id === 'algorithms-lab',
    )!.goal as Record<string, unknown>
    initialGoal.custom_key = 'keep'
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/curriculum'

    render(<App />)
    await screen.findByText('Graph Traversal')
    await user.click(screen.getByRole('button', { name: /subject settings/i }))
    const dialog = await screen.findByRole('dialog')

    const whyInput = within(dialog).getByLabelText(/goal purpose/i)
    await user.clear(whyInput)
    await user.type(whyInput, 'Master algorithm design for interviews')
    await user.click(within(dialog).getByRole('button', { name: /save changes/i }))
    const confirmPanel = await within(dialog).findByRole('alertdialog', {
      name: /confirm mission change/i,
    })
    await user.click(
      within(confirmPanel).getByRole('button', { name: /confirm mission change/i }),
    )
    expect(await within(dialog).findByText('Subject settings saved.')).toBeInTheDocument()

    const patchCalls = server.calls.filter(
      (c) => c.method === 'PATCH' && c.url === '/api/subjects/algorithms-lab',
    )
    const confirmedPatch = patchCalls.at(-1)
    expect(confirmedPatch?.body).toMatchObject({
      confirm_mission_change: true,
      goal: {
        why: 'Master algorithm design for interviews',
        custom_key: 'keep',
      },
    })
    expect(
      (server.state!.subjects.find((subject) => subject.id === 'algorithms-lab')!.goal as Record<
        string,
        unknown
      >).custom_key,
    ).toBe('keep')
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

  it('shows and edits Intended Outcomes with preserved identifiers alongside Mastery Milestone thresholds', async () => {
    const state = createSeedState()
    const bfs = state.curriculum['algorithms-lab'].topics[0].subtopics.find(
      (subtopic) => subtopic.id === 'algo-bfs',
    )
    if (!bfs) throw new Error('Expected seeded algo-bfs subtopic')
    bfs.outcomes = { interview_ready: 'Explain the BFS queue invariant.' }
    const server = installMockFetch(state)
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/curriculum'

    render(<App />)

    const row = await screen.findByTestId('subtopic-row-algo-bfs')
    const outcomes = within(row).getByTestId('intended-outcomes-algo-bfs')
    expect(outcomes).toHaveTextContent('Intended Outcomes')
    expect(outcomes).toHaveTextContent('Explain the BFS queue invariant.')
    const thresholds = within(row).getByTestId('milestone-thresholds-algo-bfs')
    expect(thresholds).toHaveTextContent('Mastery Milestones')
    expect(thresholds).toHaveTextContent('Round Ready: 3.0')
    expect(within(row).queryByText(/done when/i)).not.toBeInTheDocument()

    await user.click(within(row).getByRole('button', { name: /edit subtopic breadth-first search/i }))

    const outcomeField = within(row).getByLabelText('Intended Outcome 1')
    expect(outcomeField.tagName).toBe('TEXTAREA')
    expect(outcomeField).toHaveAttribute('rows', '3')
    expect(outcomeField).toHaveValue('Explain the BFS queue invariant.')
    expect(within(row).getByText(/mastery milestone thresholds:/i)).toBeInTheDocument()

    await user.clear(outcomeField)
    await user.type(outcomeField, 'Trace BFS layers and explain queue order.')
    await user.click(within(row).getByRole('button', { name: /add intended outcome/i }))
    const secondOutcomeField = within(row).getByLabelText('Intended Outcome 2')
    expect(secondOutcomeField.tagName).toBe('TEXTAREA')
    expect(secondOutcomeField).toHaveAttribute('rows', '3')
    await user.type(secondOutcomeField, 'Choose BFS for unweighted shortest paths.')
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
      outcomes: {
        interview_ready: 'Trace BFS layers and explain queue order.',
        o1: 'Choose BFS for unweighted shortest paths.',
      },
    })
    expect(await screen.findByText('Trace BFS layers and explain queue order.')).toBeInTheDocument()
    const updatedRow = await screen.findByTestId('subtopic-row-algo-bfs')
    expect(within(updatedRow).getByTestId('milestone-thresholds-algo-bfs')).toHaveTextContent(
      'Round Ready: 3.0',
    )
  })

  it('creates a subtopic with descriptive Intended Outcomes', async () => {
    const server = installMockFetch()
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/curriculum'

    render(<App />)

    await screen.findByTestId('subtopic-row-algo-bfs')
    await user.click(screen.getByRole('button', { name: /^subtopic$/i }))
    await user.type(screen.getByLabelText(/subtopic title/i), 'Depth-First Search')
    const outcomeField = screen.getByLabelText('Intended Outcome 1')
    expect(outcomeField.tagName).toBe('TEXTAREA')
    expect(outcomeField).toHaveAttribute('rows', '3')
    await user.type(outcomeField, 'Trace DFS preorder and back edges.')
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
      title: 'Depth-First Search',
      outcomes: { o1: 'Trace DFS preorder and back edges.' },
    })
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

  it('renders and edits glossary cluster, ambiguity, avoid reasons, sources, used-in, and provenance', async () => {
    const server = installMockFetch()
    const term = server.state.glossaries['algorithms-lab'].terms[0]
    term.cluster = 'Shortest Paths'
    term.ambiguity_note = 'Not the same as greedy edge selection.'
    term.introduced_subtopic_id = 'algo-dijkstra'
    term.introduced_session_id = 'sess-gloss-1'
    term.introduced_timestamp = '2026-12-21T12:00:00Z'
    term.avoid = [{ term: 'softening', why: 'Not standard graph terminology.' }]
    term.source_ids = ['clrs-book']
    term.used_in = ['algo-dijkstra']
    vi.stubGlobal('fetch', vi.fn(server.fetchMock))
    const user = userEvent.setup()
    window.location.hash = '#/subjects/algorithms-lab/glossary'

    render(<App />)
    expect(await screen.findByText('Edge Relaxation')).toBeInTheDocument()
    expect(screen.getByText(/Shortest Paths/)).toBeInTheDocument()
    expect(screen.getByText(/Not the same as greedy edge selection\./)).toBeInTheDocument()
    expect(screen.getByText(/softening \(Not standard graph terminology\.\)/)).toBeInTheDocument()
    expect(screen.getByText(/src:clrs-book/)).toBeInTheDocument()
    expect(screen.getAllByText(/algo-dijkstra/).length).toBeGreaterThanOrEqual(2)
    expect(screen.getByText(/sess-gloss-1/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: /edit term edge relaxation/i }))
    const clusterInput = screen.getByLabelText(/cluster/i)
    expect(clusterInput).toHaveValue('Shortest Paths')
    await user.clear(clusterInput)
    await user.type(clusterInput, 'Path Algorithms')
    const ambiguityInput = screen.getByLabelText(/ambiguity note/i)
    expect(ambiguityInput).toHaveValue('Not the same as greedy edge selection.')
    await user.clear(ambiguityInput)
    await user.type(ambiguityInput, 'Clarify relaxation versus greedy selection.')
    await user.click(screen.getByRole('button', { name: /save term/i }))

    expect(await screen.findByText(/Path Algorithms/)).toBeInTheDocument()
    expect(
      screen.getByText(/Clarify relaxation versus greedy selection\./),
    ).toBeInTheDocument()
    const patchCall = server.calls.find(
      (c) =>
        c.method === 'PATCH' &&
        c.url === '/api/subjects/algorithms-lab/glossary/terms/1',
    )
    expect(patchCall?.body).toMatchObject({
      cluster: 'Path Algorithms',
      ambiguity_note: 'Clarify relaxation versus greedy selection.',
    })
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
