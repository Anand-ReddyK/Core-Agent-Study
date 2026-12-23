import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import type {
  SessionSummaryOut,
  StudyTimelineEvent,
} from '../api/runtimeTypes'
import type { SessionResponse } from '../api/types'
import { installMockFetch } from './mockApi'
import { jsonResponse } from './fixtures'

const NOW = '2026-12-22T12:00:00Z'

const CLOSED_SESSION: SessionResponse = {
  id: 'sess-closed-1',
  subject_id: 'algorithms-lab',
  mode: 'learn',
  targets: ['algo-dijkstra'],
  status: 'closed',
  provider_id: null,
  model_id: null,
  thread_id: 'sess-closed-1',
  started_at: '2026-12-21T10:00:00Z',
  ended_at: NOW,
  closed_at: NOW,
  active_seconds: 240,
  wall_seconds: 300,
  summary: 'Stored recap from the completed session.',
  turn_count: 2,
  created_at: '2026-12-21T10:00:00Z',
  updated_at: NOW,
}

const SUMMARY: SessionSummaryOut = {
  id: 'sum-1',
  session_id: CLOSED_SESSION.id,
  subject_id: CLOSED_SESSION.subject_id,
  subtopic_id: 'algo-dijkstra',
  covered: ['Priority queue relaxation', 'Negative edge weights'],
  understood: ['Greedy finalized distances'],
  struggled: ['Why negative edges break Dijkstra'],
  summary_text: 'Stored recap from the completed session.',
  created_at: NOW,
}

function makeTimelineEvent(
  overrides: Partial<StudyTimelineEvent> & Pick<StudyTimelineEvent, 'id' | 'position' | 'kind'>,
): StudyTimelineEvent {
  return {
    session_id: CLOSED_SESSION.id,
    subject_id: CLOSED_SESSION.subject_id,
    status: 'approved',
    subtopic_id: 'algo-dijkstra',
    subtopic_title: 'Dijkstra Shortest Path',
    artifact_id: null,
    title: '',
    proposed_score: null,
    recorded_score: null,
    mastery: null,
    rationale: '',
    payload: {},
    created_at: NOW,
    updated_at: NOW,
    ...overrides,
  }
}

const TIMELINE_EVENTS: StudyTimelineEvent[] = [
  makeTimelineEvent({
    id: 'evt-assess-adjusted',
    position: 0,
    kind: 'assessment',
    status: 'adjusted',
    title: 'Assessment: Dijkstra Shortest Path',
    proposed_score: 2,
    recorded_score: 3,
    mastery: 1.25,
    rationale: 'Solid relaxation intuition; adjusted for edge cases.',
    payload: {
      proposed: {
        score: 2,
        context: 'interview',
        kind: 'application',
        answer_summary: 'Proposed answer',
      },
      recorded: {
        score: 3,
        context: 'interview',
        kind: 'application',
        answer_summary: 'Learner confirmed answer',
      },
    },
  }),
  makeTimelineEvent({
    id: 'evt-assess-pending',
    position: 1,
    kind: 'assessment',
    status: 'pending',
    proposed_score: 1,
    rationale: 'Pending confirmation.',
    payload: { proposed: { score: 1, context: 'formative' } },
  }),
  makeTimelineEvent({
    id: 'evt-assess-skipped',
    position: 2,
    kind: 'assessment',
    status: 'skipped',
    proposed_score: 0,
    rationale: 'Skipped by learner.',
    payload: { proposed: { score: 0, context: 'diagnostic' } },
  }),
  makeTimelineEvent({
    id: 'evt-artifact',
    position: 3,
    kind: 'visual_artifact',
    status: 'created',
    artifact_id: 'art-mvcc',
    title: 'MVCC Version Chain',
    payload: {
      artifact_id: 'art-mvcc',
      title: 'MVCC Version Chain',
      description: 'Step through visible versions.',
      action: 'created',
    },
  }),
  makeTimelineEvent({
    id: 'evt-lesson',
    position: 4,
    kind: 'lesson_page',
    status: 'generated',
    subtopic_id: 'algo-dijkstra',
    subtopic_title: 'Dijkstra Shortest Path',
    title: 'Dijkstra Shortest Path',
    payload: {
      has_lesson_page: true,
      lesson_page_subtopic_id: 'algo-dijkstra',
      generated_reason: 'low_score_auto',
    },
  }),
]

function installHistoryFetch(options: {
  summaryStatus?: number
  timelineEvents?: StudyTimelineEvent[]
  anchors?: Array<Record<string, unknown>>
}) {
  const server = installMockFetch()
  server.state.sessions = [CLOSED_SESSION]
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
      parsed.pathname === `/api/sessions/${CLOSED_SESSION.id}/timeline` &&
      method === 'GET'
    ) {
      return jsonResponse({
        session_id: CLOSED_SESSION.id,
        events: options.timelineEvents ?? TIMELINE_EVENTS,
      })
    }
    if (
      parsed.pathname === `/api/sessions/${CLOSED_SESSION.id}/summary` &&
      method === 'GET'
    ) {
      if ((options.summaryStatus ?? 200) !== 200) {
        return jsonResponse(
          {
            detail: 'No summary found for session.',
            error: {
              code: 'SUMMARY_NOT_FOUND',
              message: 'No summary found for session.',
            },
          },
          options.summaryStatus ?? 404,
        )
      }
      return jsonResponse(SUMMARY)
    }
    if (
      parsed.pathname === '/api/subjects/algorithms-lab/teaching-anchors' &&
      method === 'GET'
    ) {
      return jsonResponse(options.anchors ?? [])
    }
    return server.fetchMock(input, init)
  })
  vi.stubGlobal('fetch', fetchMock)
  return { server, fetchMock }
}

describe('Durable study history, timeline, and Teaching Anchors', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('shows stored Session Summary sections and ordered durable timeline events with no duplicates', async () => {
    window.location.hash = '#/subjects/algorithms-lab/sessions'
    // Duplicate IDs in a reload response must not render duplicate timeline entries.
    const duplicated = [...TIMELINE_EVENTS, { ...TIMELINE_EVENTS[0] }]
    const { fetchMock } = installHistoryFetch({ timelineEvents: duplicated })

    const firstRender = render(<App />)

    const summaryCard = await screen.findByTestId(
      `session-summary-${CLOSED_SESSION.id}`,
    )
    expect(summaryCard).toHaveTextContent('Session Summary')
    expect(summaryCard).toHaveTextContent('Stored recap from the completed session.')
    expect(screen.getByTestId('session-summary-recap')).toHaveTextContent('Recap')
    expect(within(summaryCard).getByText('Covered')).toBeInTheDocument()
    expect(summaryCard).toHaveTextContent('Priority queue relaxation')
    expect(within(summaryCard).getByText('Understood')).toBeInTheDocument()
    expect(summaryCard).toHaveTextContent('Greedy finalized distances')
    expect(within(summaryCard).getByText('Struggled')).toBeInTheDocument()
    expect(summaryCard).toHaveTextContent('Why negative edges break Dijkstra')

    const timeline = await screen.findByTestId('study-timeline-sess-closed-1')
    expect(within(timeline).getByText('Study Timeline')).toBeInTheDocument()
    expect(screen.getAllByTestId('timeline-event-evt-assess-adjusted')).toHaveLength(1)

    const adjusted = screen.getByTestId('timeline-event-evt-assess-adjusted')
    expect(adjusted).toHaveAttribute('data-kind', 'assessment')
    expect(adjusted).toHaveAttribute('data-status', 'adjusted')
    expect(adjusted).toHaveTextContent('adjusted')
    expect(adjusted).toHaveTextContent('Proposed score')
    expect(adjusted).toHaveTextContent('2/4')
    expect(adjusted).toHaveTextContent('Recorded score: 3/4')
    expect(adjusted).toHaveTextContent('Calculated mastery: 1.25/4')
    expect(adjusted).toHaveTextContent('Solid relaxation intuition; adjusted for edge cases.')
    expect(adjusted).toHaveTextContent('Learner confirmed answer')

    const pending = screen.getByTestId('timeline-event-evt-assess-pending')
    expect(pending).toHaveAttribute('data-status', 'pending')
    expect(pending).toHaveTextContent('pending')
    expect(pending).toHaveTextContent('Proposed score')
    expect(pending).not.toHaveTextContent('Recorded score:')

    const skipped = screen.getByTestId('timeline-event-evt-assess-skipped')
    expect(skipped).toHaveAttribute('data-status', 'skipped')
    expect(skipped).toHaveTextContent('skipped')
    expect(skipped).not.toHaveTextContent('Recorded score:')

    const artifact = screen.getByTestId('timeline-event-evt-artifact')
    expect(artifact).toHaveTextContent('MVCC Version Chain')
    expect(artifact).toHaveTextContent('Step through visible versions.')
    expect(
      within(artifact).getByRole('link', { name: /open visual artifact/i }),
    ).toHaveAttribute('href', '#/artifacts/art-mvcc')

    const lesson = screen.getByTestId('timeline-event-evt-lesson')
    expect(lesson).toHaveTextContent('Dijkstra Shortest Path')
    expect(lesson).toHaveTextContent('low_score_auto')
    expect(
      within(lesson).getByRole('link', { name: /open lesson page/i }),
    ).toHaveAttribute(
      'href',
      '#/subjects/algorithms-lab/lessons?subtopic=algo-dijkstra',
    )

    const timelineCallsBefore = fetchMock.mock.calls.filter(([input]) =>
      String(input).includes(`/api/sessions/${CLOSED_SESSION.id}/timeline`),
    ).length
    expect(timelineCallsBefore).toBeGreaterThan(0)

    // Reloading the history view renders the same persisted timeline and recap without duplicates.
    firstRender.unmount()
    render(<App />)
    await screen.findByTestId(`session-summary-${CLOSED_SESSION.id}`)
    await screen.findByTestId('study-timeline-sess-closed-1')
    expect(screen.getAllByTestId('timeline-event-evt-assess-adjusted')).toHaveLength(1)
    expect(screen.getAllByTestId(/^timeline-event-/)).toHaveLength(5)
  })

  it('does not fabricate a Session Summary when the summary API is unavailable', async () => {
    window.location.hash = '#/subjects/algorithms-lab/sessions'
    installHistoryFetch({ summaryStatus: 404, timelineEvents: [] })

    render(<App />)
    await screen.findByTestId('session-row-sess-closed-1')
    await waitFor(() => {
      expect(screen.queryByText('Session Summary')).not.toBeInTheDocument()
    })
    expect(
      screen.queryByTestId(`session-summary-${CLOSED_SESSION.id}`),
    ).not.toBeInTheDocument()
    // The legacy session.summary string is not turned into a fake structured summary.
    expect(screen.queryByText('Covered')).not.toBeInTheDocument()
    expect(screen.queryByTestId(/^study-timeline-/)).not.toBeInTheDocument()
  })

  it('browses Subject Teaching Anchors as reusable records and links Lesson Pages into that view', async () => {
    window.location.hash =
      '#/subjects/algorithms-lab/anchors?subtopic=algo-dijkstra'
    const anchors = [
      {
        id: 'anc-dijkstra',
        subject_id: 'algorithms-lab',
        subtopic_id: 'algo-dijkstra',
        session_id: null,
        title: 'Road Map Labels',
        scenario: 'Tentative route lengths on a map.',
        explanation_hook: 'Always settle the smallest tentative label next.',
        mental_model: 'Greedy frontier of settled vertices.',
        created_at: NOW,
        updated_at: NOW,
      },
      {
        id: 'anc-bfs',
        subject_id: 'algorithms-lab',
        subtopic_id: 'algo-bfs',
        session_id: null,
        title: 'Ripples in Water',
        scenario: 'Expanding rings from a dropped stone.',
        explanation_hook: 'Each ring is one BFS layer.',
        mental_model: 'FIFO wavefront.',
        created_at: NOW,
        updated_at: NOW,
      },
    ]
    const { fetchMock } = installHistoryFetch({ anchors })

    render(<App />)

    const tab = await screen.findByTestId('teaching-anchors-tab')
    expect(screen.getByRole('tab', { name: /Teaching Anchors/i })).toBeInTheDocument()
    const detail = await screen.findByTestId('teaching-anchor-anc-dijkstra')
    expect(detail).toHaveTextContent('Road Map Labels')
    expect(detail).toHaveTextContent('Tentative route lengths on a map.')
    expect(detail).toHaveTextContent('Always settle the smallest tentative label next.')
    expect(detail).toHaveTextContent('Greedy frontier of settled vertices.')
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes('/api/subjects/algorithms-lab/teaching-anchors'),
      ),
    ).toBe(true)
    expect(screen.queryByTestId('teaching-anchor-row-anc-bfs')).not.toBeInTheDocument()

    // Clearing the subtopic filter reveals the other reusable anchor record.
    const user = userEvent.setup()
    await user.selectOptions(screen.getByLabelText('Filter by subtopic'), '')
    expect(await screen.findByTestId('teaching-anchor-row-anc-bfs')).toBeInTheDocument()
    await user.click(screen.getByTestId('teaching-anchor-row-anc-bfs'))
    expect(screen.getByTestId('teaching-anchor-anc-bfs')).toHaveTextContent('Ripples in Water')
    expect(tab).toBeInTheDocument()
  })
})
