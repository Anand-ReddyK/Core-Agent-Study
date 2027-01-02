import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import type { CoachBoardResponse, CoachHistoryResponse, RecommendationBoard } from '../api/runtimeTypes'
import { createSeedState, installMockFetch } from './mockApi'
import { createControlledSseResponse } from './mockRuntimeApi'

function makeBoard(): RecommendationBoard {
  return {
    id: 1,
    revision: 1,
    priority_items: [
      {
        id: 'pri-algo-dijkstra',
        subject_id: 'algorithms-lab',
        subject_title: 'Algorithms Lab',
        subtopic_id: 'algo-dijkstra',
        subtopic_title: 'Dijkstra Shortest Path',
        action: 'revise',
        title: 'Strengthen Dijkstra Shortest Path',
        reason: 'Mastery 1.7/2.5 · blocks downstream subtopics',
        urgency: 'high',
        estimated_minutes: 30,
      },
    ],
    nudge_items: [
      {
        id: 'nud-rubiks-cube',
        subject_id: 'rubiks-cube',
        subject_title: 'Speedcubing',
        subtopic_id: 'cube-f2l',
        subtopic_title: 'Intuitive F2L',
        action: 'revise',
        title: 'Gentle revisit: Intuitive F2L',
        reason: 'Been 14d since your last session (cadence: every 7d).',
        urgency: 'low',
        estimated_minutes: 15,
      },
    ],
    coach_note: 'Focus on Priority / Must-Do items first.',
    updated_at: '2026-12-22T12:00:00Z',
  }
}

function installCoachFetch({ legacy = false, multiStep = false } = {}) {
  const base = installMockFetch(createSeedState())
  let board = makeBoard()
  const proposed: Omit<RecommendationBoard, 'updated_at'> = {
    id: 1,
    priority_items: [{
      ...board.priority_items[0],
      id: 'coach-light-1',
      action: 'flashcards',
      title: 'Light 10m card review',
      reason: 'Matched your lighter-day constraint',
      estimated_minutes: 10,
    }],
    nudge_items: [],
    coach_note: 'Keeping today light and focused on Algorithms Lab.',
  }
  let history: CoachHistoryResponse = {
    thread_id: 'coach-board',
    messages: legacy ? [{ id: 'u1', role: 'user', content: 'Keep today super light' }] : [],
    has_pending_interrupt: legacy,
    pending_interrupt: legacy ? {
      interrupt_id: 'intr-coach-1',
      thread_id: 'coach-board',
      payload: {
        kind: 'recommendation_board_update',
        proposed_board: proposed,
        current_board: board,
        reason: 'Adjusted for a lighter session while keeping urgent prep first.',
      },
    } : null,
  }
  const coachCalls: Array<{ method: string; url: string; body: unknown }> = []
  let liveCoach: ReturnType<typeof createControlledSseResponse> | undefined

  const wrapResponse = (data: unknown, status = 200) =>
    new Response(JSON.stringify(data), {
      status,
      headers: { 'Content-Type': 'application/json' },
    })

  const makePayload = (): CoachBoardResponse => ({
    board: structuredClone(board),
    signals: {
      generated_at: '2026-12-22T12:00:00Z',
      subjects: [],
      priority_candidates: [],
      nudge_candidates: [],
      totals: {
        subject_count: 2,
        priority_subject_count: 1,
        nudge_subject_count: 1,
        total_overdue_flashcards: 2,
      },
    },
  })

  const origFetch = base.fetchMock
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const urlStr = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
    const parsedUrl = new URL(urlStr, 'http://localhost')
    const path = parsedUrl.pathname
    const method = (init?.method || 'GET').toUpperCase()
    const body = typeof init?.body === 'string' && init.body ? JSON.parse(init.body) : undefined

    if (path === '/api/providers' && method === 'GET') {
      return wrapResponse([
        {
          id: 'fake-prov',
          name: 'Fake Provider',
          kind: 'openai',
          base_url: 'https://api.example.com/v1',
          api_key_masked: '••••test',
          has_api_key: true,
          extra_headers: {},
          default_model: 'fake-model',
          is_enabled: true,
          created_at: '2026-12-01T00:00:00Z',
          updated_at: '2026-12-01T00:00:00Z',
        },
      ])
    }

    if (path.startsWith('/api/coach/')) {
      coachCalls.push({ method, url: path, body })
    }

    if (path === '/api/coach/board' && method === 'GET') {
      return wrapResponse(makePayload())
    }

    if (path === '/api/coach/board' && method === 'PUT') {
      board = {
        id: 1,
        revision: (board.revision ?? 0) + 1,
        priority_items: body.priority_items,
        nudge_items: body.nudge_items,
        coach_note: body.coach_note,
        updated_at: '2026-12-22T12:05:00Z',
      }
      return wrapResponse(makePayload())
    }

    if (path === '/api/coach/refresh' && method === 'POST') {
      board = {
        ...board,
        revision: (board.revision ?? 0) + 1,
        priority_items: [
          ...board.priority_items,
          {
            id: 'pri-algo-cards',
            subject_id: 'algorithms-lab',
            subject_title: 'Algorithms Lab',
            action: 'flashcards',
            title: 'Clear 2 due Algorithms Lab cards',
            reason: '2 overdue review cards',
            urgency: 'high',
            estimated_minutes: 10,
          },
        ],
        coach_note: 'Refreshed deterministically.',
        updated_at: '2026-12-22T12:10:00Z',
      }
      return wrapResponse(makePayload())
    }

    if (path === '/api/coach/history' && method === 'GET') {
      return wrapResponse(structuredClone(history))
    }

    if (path === '/api/coach/reset' && method === 'POST') {
      history = {
        thread_id: 'coach-board',
        messages: [],
        has_pending_interrupt: false,
        pending_interrupt: null,
      }
      return wrapResponse(structuredClone(history))
    }

    if (path === '/api/coach/stream' && method === 'POST') {
      history.messages.push({ id: 'u1', role: 'user', content: body.message })
      board = { ...proposed, revision: (board.revision ?? 0) + 1, updated_at: '2026-12-22T12:15:00Z' }
      liveCoach = createControlledSseResponse(init?.signal ?? undefined)
      if (multiStep) {
        liveCoach.push(`event: progress\ndata: ${JSON.stringify({
          schema_version: 1, revision: 3, objective: 'Compare study options and update the board',
          owner: { kind: 'coach', run_id: 'coach-run', subject_id: null, session_id: null, turn_id: null },
          tasks: ['Compare study options', 'Save recommendations'].map((label, order) => ({
            label, order, id: String(order), required: true, status: 'completed', reason: null,
            depends_on: order ? ['0'] : [],
          })),
        })}\n\n`)
      }
      liveCoach.push(`event: tool:end\ndata: ${JSON.stringify({
        call_id: 'save', name: 'update_recommendation_board', output: { committed: true, automatic: true, board }, status: 'ok',
      })}\n\n`)
      return liveCoach.response
    }

    if (path === '/api/coach/resume' && method === 'POST') {
      const val = body.value as { decision: string; priority_items?: RecommendationBoard['priority_items']; nudge_items?: RecommendationBoard['nudge_items']; coach_note?: string }
      const pending = history.pending_interrupt?.payload as { proposed_board: RecommendationBoard }
      history.has_pending_interrupt = false
      history.pending_interrupt = null
      if (val.decision !== 'reject') {
        board = {
          id: 1,
          revision: (board.revision ?? 0) + 1,
          priority_items: val.priority_items ?? pending.proposed_board.priority_items,
          nudge_items: val.nudge_items ?? pending.proposed_board.nudge_items,
          coach_note: val.coach_note ?? pending.proposed_board.coach_note,
          updated_at: '2026-12-22T12:15:00Z',
        }
      }
      const reply = val.decision === 'reject'
        ? 'No problem — I kept your previous Recommendation Board.'
        : 'Updated your active **Recommendation Board**!'
      history.messages.push({ id: 'a1', role: 'assistant', content: reply })
      const wire = createControlledSseResponse(init?.signal ?? undefined)
      wire.push(`event: tool:end\ndata: ${JSON.stringify({
        call_id: 'legacy-save', name: 'update_recommendation_board', status: 'ok',
        output: val.decision === 'reject'
          ? { committed: false, status: 'rejected' }
          : { committed: true, board },
      })}\n\n`)
      wire.push(`: keepalive\r\nid: nonchat-cursor\r\nevent: token\r`)
      wire.push(`\ndata: ${JSON.stringify({ text: reply, thread_id: 'coach-board' })}\r\n\r\n`)
      wire.push(`event: final\r\ndata: ${JSON.stringify({ thread_id: 'coach-board', ...makePayload() })}\r\n\r\n`)
      wire.push('event: done\r\ndata: {"thread_id":"coach-board","interrupted":false,"aborted":false}\r\n\r\n')
      wire.push('event: token\r\ndata: {"text":"Truncated Coach token","thread_id":"coach-board"}\r\n')
      wire.close()
      return wire.response
    }

    return origFetch(input, init)
  })

  return { coachCalls, finish: () => liveCoach?.close() }
}

describe('Two-Lane Recommendation Board & Coach Chat', () => {
  beforeEach(() => {
    window.location.hash = '#/'
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it.each([false, true])('shows saved recommendations before final without approval (multi-step: %s)', async (multiStep) => {
    const user = userEvent.setup()
    const { coachCalls, finish } = installCoachFetch({ multiStep })
    const view = render(<App />)
    const lane = await screen.findByTestId('lane-priority')
    const chat = within(await screen.findByTestId('coach-chat-pane'))
    await user.type(chat.getByPlaceholderText(/tell the coach about deadlines/i), 'Keep today light')
    await user.click(chat.getByRole('button', { name: /send/i }))
    expect(await within(lane).findByText('Light 10m card review')).toBeInTheDocument()
    expect(chat.getByTestId('board-decision-event')).toHaveTextContent('Recommendation Board saved')
    expect(chat.queryByTestId('board-update-card')).not.toBeInTheDocument()
    if (multiStep) {
      expect(chat.getByText('Coach progress')).toBeVisible()
      expect(chat.getByText('Save recommendations')).toBeVisible()
    } else {
      expect(chat.queryByText('Coach progress')).not.toBeInTheDocument()
    }
    expect(coachCalls.filter(({ url }) => url === '/api/coach/resume')).toHaveLength(0)
    view.unmount()
    finish()
  })

  it('renders Priority and Gentle Nudge lanes, refreshes, and removes items in place', async () => {
    const user = userEvent.setup()
    const { coachCalls } = installCoachFetch()

    render(<App />)

    const priorityLane = await screen.findByTestId('lane-priority')
    const nudgeLane = await screen.findByTestId('lane-nudge')

    expect(within(priorityLane).getByText('Priority / Must-Do')).toBeInTheDocument()
    expect(within(priorityLane).getByText('Strengthen Dijkstra Shortest Path')).toBeInTheDocument()
    expect(within(nudgeLane).getByText('Been a While / Gentle Nudge')).toBeInTheDocument()
    expect(within(nudgeLane).getByText('Gentle revisit: Intuitive F2L')).toBeInTheDocument()

    // Refresh updates board deterministically
    await user.click(screen.getByRole('button', { name: /refresh board/i }))
    await waitFor(() => {
      expect(within(priorityLane).getByText('Clear 2 due Algorithms Lab cards')).toBeInTheDocument()
    })

    // Remove an item saves directly via PUT /api/coach/board
    await user.click(
      within(nudgeLane).getByRole('button', { name: /remove gentle revisit: intuitive f2l/i }),
    )
    await waitFor(() => {
      expect(within(nudgeLane).queryByText('Gentle revisit: Intuitive F2L')).not.toBeInTheDocument()
    })
    expect(coachCalls.find((c) => c.method === 'PUT' && c.url === '/api/coach/board')?.body)
      .toMatchObject({ expected_revision: 2 })
  })

  it('restores and approves a legacy pending update, renders markdown, and resets chat', async () => {
    const user = userEvent.setup()
    const { coachCalls } = installCoachFetch({ legacy: true })

    render(<App />)

    await screen.findByTestId('lane-priority')
    const chatPane = await screen.findByTestId('coach-chat-pane')

    // Interrupt review card appears with proposed board
    const card = await screen.findByTestId('board-update-card')
    expect(within(card).getByText('Light 10m card review')).toBeInTheDocument()
    expect(within(card).getByText(/adjusted for a lighter session/i)).toBeInTheDocument()

    // Approve commits updated board in place and adds centered accepted event + markdown reply
    await user.click(within(card).getByRole('button', { name: /approve changes/i }))

    const priorityLane = screen.getByTestId('lane-priority')
    await waitFor(() => {
      expect(within(priorityLane).getByText('Light 10m card review')).toBeInTheDocument()
    })
    expect(within(chatPane).getByTestId('board-decision-event')).toHaveTextContent(
      /Accepted board update · 1 priority, 0 nudge/i,
    )
    expect(within(chatPane).getByText('Recommendation Board', { selector: 'strong' })).toBeInTheDocument()
    expect(within(chatPane).queryByText(/Truncated Coach token/)).not.toBeInTheDocument()
    expect(screen.queryByTestId('board-update-card')).not.toBeInTheDocument()
    expect(coachCalls.filter(({ url }) => url === '/api/coach/stream')).toHaveLength(0)
    expect(coachCalls.find(({ url }) => url === '/api/coach/resume')?.body)
      .toMatchObject({ interrupt_id: 'intr-coach-1', value: { decision: 'approve' } })

    // Fresh reset clears the previous coach conversation via POST /api/coach/reset
    await user.click(within(chatPane).getByRole('button', { name: /new coach chat/i }))
    await waitFor(() => {
      expect(coachCalls.some((c) => c.method === 'POST' && c.url === '/api/coach/reset')).toBe(true)
      expect(within(chatPane).queryByTestId('board-decision-event')).not.toBeInTheDocument()
    })
    expect(within(priorityLane).getByText('Light 10m card review')).toBeInTheDocument()
  })

  it('dismissing a proposed board update preserves the previous board and logs centered declined event', async () => {
    const user = userEvent.setup()
    installCoachFetch({ legacy: true })

    render(<App />)

    await screen.findByTestId('lane-priority')
    const chatPane = await screen.findByTestId('coach-chat-pane')

    const card = await screen.findByTestId('board-update-card')
    await user.click(within(card).getByRole('button', { name: /dismiss/i }))

    await waitFor(() => {
      expect(screen.queryByTestId('board-update-card')).not.toBeInTheDocument()
    })
    expect(within(chatPane).getByTestId('board-decision-event')).toHaveTextContent(
      /Declined board update/i,
    )
    const priorityLane = screen.getByTestId('lane-priority')
    expect(within(priorityLane).getByText('Strengthen Dijkstra Shortest Path')).toBeInTheDocument()
    expect(within(priorityLane).queryByText('Light 10m card review')).not.toBeInTheDocument()
  })

  it('restores approval card when resuming coach fails', async () => {
    const user = userEvent.setup()
    installCoachFetch({ legacy: true })
    const origFetch = globalThis.fetch
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const urlStr = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsedUrl = new URL(urlStr, 'http://localhost')
      if (parsedUrl.pathname === '/api/coach/resume') {
        return new Response(JSON.stringify({ detail: 'Network hiccup' }), {
          status: 500,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      return origFetch(input, init)
    })

    render(<App />)

    await screen.findByTestId('lane-priority')
    const card = await screen.findByTestId('board-update-card')
    await user.click(within(card).getByRole('button', { name: /approve changes/i }))

    expect(await screen.findByTestId('board-update-card')).toBeInTheDocument()
    expect(await screen.findByText(/network hiccup/i)).toBeInTheDocument()
  })
})
