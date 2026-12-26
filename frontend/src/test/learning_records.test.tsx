import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { LearningRecordResponse } from '../api/types'
import App from '../App'
import { createSeedState, installMockFetch } from './mockApi'

function mountAlgorithmsRecords(state = createSeedState()) {
  window.location.hash = '#/subjects/algorithms-lab/learning-records'
  const server = installMockFetch(state)
  vi.stubGlobal('fetch', vi.fn(server.fetchMock))
  return server
}

function missionChangeRecord(
  overrides: Partial<LearningRecordResponse> = {},
): LearningRecordResponse {
  return {
    id: 'lr-mission-4',
    subject_id: 'algorithms-lab',
    record_number: 4,
    number: 4,
    slug: 'mission-shift-systems',
    display_number: '0004',
    display_id: '0004-mission-shift-systems',
    title: 'Mission shift: Prepare for systems coding rounds',
    what_learned: "Mission why shifted from 'Pass interviews' to 'Prepare for systems rounds'.",
    teaching_implication: 'Future teaching follows the updated Mission.',
    evidence_ids: [],
    session_ids: [],
    subtopic_ids: [],
    outcome_ids: [],
    record_type: 'mission_change',
    source: 'mission_change',
    status: 'active',
    superseded_by_id: null,
    supersedes_id: null,
    author: 'mission_flow',
    provenance: { flow: 'mission_update', subject_id: 'algorithms-lab' },
    data: {
      flow: 'mission_update',
      mission: {
        why: 'Prepare for systems rounds',
        success_looks_like: ['Explain graph traversals'],
        constraints: ['30 minutes daily'],
        out_of_scope: ['Compiler internals'],
      },
      previous_mission: {
        why: 'Pass interviews',
        success_looks_like: [],
        constraints: [],
        out_of_scope: [],
      },
      mission_markdown: '# Mission',
    },
    created_at: '2026-12-21T12:00:00Z',
    updated_at: '2026-12-21T12:00:00Z',
    ...overrides,
  }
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

  it('links a Mission-change record to the Subject Mission and shows its snapshot', async () => {
    const state = createSeedState()
    state.learningRecords['algorithms-lab'].push(missionChangeRecord())
    mountAlgorithmsRecords(state)
    const user = userEvent.setup()
    render(<App />)

    const list = await screen.findByTestId('learning-records-list')
    await user.click(
      within(list).getByTestId('learning-record-item-lr-mission-4'),
    )
    const detail = await screen.findByTestId('learning-record-detail')

    const missionLink = within(detail).getByRole('link', { name: /mission/i })
    expect(missionLink).toHaveAttribute('href', '#/subjects/algorithms-lab/edit')
    expect(within(detail).getByText('Prepare for systems rounds')).toBeInTheDocument()
    expect(within(detail).getByText('Explain graph traversals')).toBeInTheDocument()
    expect(within(detail).getByText('30 minutes daily')).toBeInTheDocument()
    expect(within(detail).getByText('Compiler internals')).toBeInTheDocument()
    expect(within(detail).queryByText(/Supersession history/i)).toBeNull()
    expect(within(detail).queryByTestId('learning-record-chain')).toBeNull()
  })

  it('renders a cleared Mission snapshot without pretending the Mission still has fields', async () => {
    const state = createSeedState()
    state.learningRecords['algorithms-lab'].push(
      missionChangeRecord({
        id: 'lr-mission-cleared',
        record_number: 5,
        number: 5,
        slug: 'mission-cleared',
        display_number: '0005',
        display_id: '0005-mission-cleared',
        title: 'Mission shift: Mission cleared',
        data: {
          flow: 'subject_update',
          mission: {},
          previous_mission: {
            why: 'Prepare for systems rounds',
            success_looks_like: ['Explain graph traversals'],
            constraints: [],
            out_of_scope: [],
          },
          mission_markdown: '# Mission',
        },
      }),
    )
    mountAlgorithmsRecords(state)
    const user = userEvent.setup()
    render(<App />)

    const list = await screen.findByTestId('learning-records-list')
    await user.click(
      within(list).getByTestId('learning-record-item-lr-mission-cleared'),
    )
    const detail = await screen.findByTestId('learning-record-detail')
    expect(
      within(within(detail).getByTestId('learning-record-mission')).getByText(
        /Mission cleared/i,
      ),
    ).toBeInTheDocument()
    expect(within(detail).getByRole('link', { name: /mission/i })).toHaveAttribute(
      'href',
      '#/subjects/algorithms-lab/edit',
    )
  })

  it('shows the linked misconception id and resolution note for a corrected misconception', async () => {
    const state = createSeedState()
    state.learningRecords['algorithms-lab'].push({
      id: 'lr-misconception-4',
      subject_id: 'algorithms-lab',
      record_number: 4,
      number: 4,
      slug: 'udp-reliability-trap',
      display_number: '0004',
      display_id: '0004-udp-reliability-trap',
      title: 'UDP reachability trap',
      what_learned: 'UDP datagrams can be dropped; reliability is the application’s job.',
      teaching_implication: 'Ask the learner to place retries and ordering explicitly.',
      evidence_ids: ['ev-bfs-2'],
      session_ids: ['sess-algo-1'],
      subtopic_ids: ['algo-bfs'],
      outcome_ids: ['o1'],
      record_type: 'misconception_correction',
      source: 'agent',
      status: 'active',
      superseded_by_id: null,
      supersedes_id: null,
      author: 'agent',
      provenance: { mode: 'learn' },
      data: {
        misconception_id: 'mis-udp-reliable',
        resolution: 'UDP is best-effort; retries belong at the application layer.',
      },
      created_at: '2026-12-21T12:00:00Z',
      updated_at: '2026-12-21T12:00:00Z',
    } satisfies LearningRecordResponse)
    mountAlgorithmsRecords(state)
    const user = userEvent.setup()
    render(<App />)

    const list = await screen.findByTestId('learning-records-list')
    await user.click(
      within(list).getByTestId('learning-record-item-lr-misconception-4'),
    )
    const detail = await screen.findByTestId('learning-record-detail')
    const section = within(detail).getByTestId('learning-record-misconception')
    expect(within(section).getByText('mis-udp-reliable')).toBeInTheDocument()
    expect(
      within(section).getByText(
        'UDP is best-effort; retries belong at the application layer.',
      ),
    ).toBeInTheDocument()
  })

  it('renders evidence and session references as usable links', async () => {
    mountAlgorithmsRecords()
    const user = userEvent.setup()
    render(<App />)

    const list = await screen.findByTestId('learning-records-list')
    await user.click(within(list).getByTestId('learning-record-item-lr-bfs-2'))
    const detail = await screen.findByTestId('learning-record-detail')

    const evidenceLink = await within(detail).findByRole('link', { name: 'ev-bfs-2' })
    expect(evidenceLink).toHaveAttribute(
      'href',
      '#/subjects/algorithms-lab/live/sess-algo-1',
    )
    const sessionLink = within(detail).getByRole('link', { name: 'sess-algo-1' })
    expect(sessionLink).toHaveAttribute(
      'href',
      '#/subjects/algorithms-lab/live/sess-algo-1',
    )
  })
})
