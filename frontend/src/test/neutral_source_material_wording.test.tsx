import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import type { SessionResponse, SubjectResponse } from '../api/types'
import { PackMissingBanner } from '../components/PackMissingBanner'
import { SessionChatView } from '../components/SessionChatView'
import { installRuntimeMockFetch } from './mockRuntimeApi'

const SUBJECT: SubjectResponse = {
  id: 'cn',
  title: 'Computer Networks',
  description: 'Core networking',
  order_index: 0,
  goal: {
    why: 'Master transport protocols',
    purpose: 'Master transport protocols',
    success_looks_like: [],
    constraints: [],
    out_of_scope: [],
    urgency: 'high',
    target_depth: 'deep',
    target_date: null,
    coaching_profile: 'concise',
  },
  cadence: {
    frequency: 'weekly',
    target_session_minutes: 45,
    days_between_nudges: 7,
    preferred_days: [],
  },
  milestones: [],
  stats: {
    topic_count: 1,
    subtopic_count: 2,
    notes_count: 0,
    due_flashcard_count: 0,
    average_mastery: 0,
    has_active_session: false,
    latest_activity_at: null,
  },
  mission_markdown: '# Mission\n\n## Why\nMaster transport protocols',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

const CURRICULUM = {
  subject_id: 'cn',
  topics: [
    {
      id: 'cn.transport',
      subject_id: 'cn',
      title: 'Transport Layer',
      description: 'TCP and UDP',
      order_index: 0,
      subtopics: [
        {
          id: 'cn.transport.tcp',
          subject_id: 'cn',
          topic_id: 'cn.transport',
          title: 'TCP Reliability',
          description: 'Handshake and retransmission',
          order_index: 0,
          tier: 'core',
          outcomes: {},
          source_ids: [],
          prerequisites: [],
          mastery: 0,
          confidence: 0,
          assessments: 0,
          last_assessed_at: null,
          next_review_at: null,
          archived: false,
          milestone_thresholds: {},
          has_note: false,
          flashcard_count: 0,
        },
        {
          id: 'cn.transport.udp',
          subject_id: 'cn',
          topic_id: 'cn.transport',
          title: 'UDP Datagrams',
          description: 'Connectionless delivery',
          order_index: 1,
          tier: 'core',
          outcomes: {},
          source_ids: [],
          prerequisites: [],
          mastery: 0,
          confidence: 0,
          assessments: 0,
          last_assessed_at: null,
          next_review_at: null,
          archived: false,
          milestone_thresholds: {},
          has_note: false,
          flashcard_count: 0,
        },
      ],
    },
  ],
}

const READINESS = {
  ready: false,
  code: 'pack_missing',
  subject_id: 'cn',
  subtopic_id: 'cn.transport.tcp',
  topic_id: 'cn.transport',
  topic_title: 'Transport Layer',
  missing_subtopics: [
    {
      id: 'cn.transport.tcp',
      title: 'TCP Reliability',
      topic_id: 'cn.transport',
      topic_title: 'Transport Layer',
    },
  ],
  sibling_unpacked: [{ id: 'cn.transport.udp', title: 'UDP Datagrams' }],
}

const NEUTRAL_BLOCKED_MESSAGE =
  "I can't start teaching yet because the source material for TCP Reliability is missing or out of date. Run research for topic Transport Layer first, then try again."

function makeJsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function setupBase(controller: ReturnType<typeof installRuntimeMockFetch>) {
  controller.baseState.subjects = [SUBJECT]
  controller.baseState.curriculum['cn'] = CURRICULUM
  controller.baseState.notes['cn'] = []
  controller.baseState.sources['cn'] = []
  controller.baseState.glossaries['cn'] = {
    subject_id: 'cn',
    schema_version: 1,
    updated_at: null,
    terms: [],
  }
  controller.baseState.sessions = []
}

function makeSession(overrides: Partial<SessionResponse> = {}): SessionResponse {
  return {
    id: 'sess-neutral',
    subject_id: 'cn',
    mode: 'learn',
    targets: ['cn.transport.tcp'],
    status: 'active',
    is_running: false,
    active_stage: null,
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    thread_id: 'sess-neutral',
    started_at: '2026-12-22T12:00:00Z',
    ended_at: null,
    closed_at: null,
    active_seconds: 0,
    wall_seconds: 0,
    summary: null,
    created_at: '2026-12-22T12:00:00Z',
    updated_at: '2026-12-22T12:00:00Z',
    ...overrides,
  }
}

function expectNeutral(text: string): void {
  expect(text).toMatch(/source material/i)
  expect(text).not.toMatch(/knowledge pack/i)
  expect(text).not.toMatch(/topic context/i)
}

describe('Neutral learner-facing source-material wording', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    window.location.hash = ''
  })

  it('renders neutral PackMissingBanner defaults and neutralizes legacy message text', () => {
    const { rerender } = render(
      <PackMissingBanner
        readiness={READINESS}
        testId="neutral-prompt"
        onDismiss={vi.fn()}
      />,
    )
    const prompt = screen.getByTestId('neutral-prompt')
    expect(prompt).toHaveTextContent('Source material required before learning')
    expect(prompt).toHaveTextContent('TCP Reliability')
    expect(prompt).toHaveTextContent('UDP Datagrams')
    expectNeutral(prompt.textContent ?? '')

    rerender(
      <PackMissingBanner
        readiness={READINESS}
        message="Cannot start learn session: missing active Knowledge Pack for TCP Reliability."
        testId="neutral-prompt"
        onDismiss={vi.fn()}
      />,
    )
    expectNeutral(screen.getByTestId('neutral-prompt').textContent ?? '')
  })

  it('shows neutral blocked copy in SessionsTab when the backend returns 409 pack_missing', async () => {
    const user = userEvent.setup()
    const controller = installRuntimeMockFetch()
    setupBase(controller)
    const baseFetch = controller.fetchMock
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const rawUrl =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method ?? 'GET').toUpperCase()
      if (parsed.pathname === '/api/sessions' && method === 'POST') {
        return makeJsonResponse(
          {
            detail: NEUTRAL_BLOCKED_MESSAGE,
            error: {
              code: 'pack_missing',
              message: NEUTRAL_BLOCKED_MESSAGE,
            },
            readiness: READINESS,
          },
          409,
        )
      }
      return baseFetch(input, init)
    })

    window.location.hash = '#/subjects/cn/sessions'
    render(<App />)
    const targetsInput = await screen.findByPlaceholderText('Targets (comma-separated)')
    await user.type(targetsInput, 'cn.transport.tcp')
    await user.click(within(targetsInput.closest('form')!).getByRole('button', { name: /start session/i }))

    const prompt = await screen.findByTestId('session-pack-missing-prompt')
    expect(prompt).toHaveTextContent('Transport Layer')
    expect(prompt).toHaveTextContent('TCP Reliability')
    expect(prompt).toHaveTextContent('UDP Datagrams')
    expect(prompt).toHaveTextContent('is missing or out of date')
    expectNeutral(prompt.textContent ?? '')
  })

  it('shows neutral blocked copy in CurriculumTab when readiness reports missing source material', async () => {
    const user = userEvent.setup()
    const controller = installRuntimeMockFetch()
    setupBase(controller)
    const baseFetch = controller.fetchMock
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const rawUrl =
        typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method ?? 'GET').toUpperCase()
      if (parsed.pathname === '/api/subjects/cn/knowledge-packs' && method === 'GET') {
        return makeJsonResponse({
          subject_id: 'cn',
          total_subtopics: 2,
          packed_count: 0,
          missing_count: 2,
          items: [
            {
              subtopic_id: 'cn.transport.tcp',
              topic_id: 'cn.transport',
              topic_title: 'Transport Layer',
              subtopic_title: 'TCP Reliability',
              has_active_pack: false,
              status: 'missing',
              pack_id: null,
              active_revision: null,
              latest_revision: 0,
              updated_at: null,
              claim_count: 0,
              valid_until: null,
            },
            {
              subtopic_id: 'cn.transport.udp',
              topic_id: 'cn.transport',
              topic_title: 'Transport Layer',
              subtopic_title: 'UDP Datagrams',
              has_active_pack: false,
              status: 'missing',
              pack_id: null,
              active_revision: null,
              latest_revision: 0,
              updated_at: null,
              claim_count: 0,
              valid_until: null,
            },
          ],
        })
      }
      if (parsed.pathname === '/api/subjects/cn/readiness' && method === 'GET') {
        return makeJsonResponse(READINESS)
      }
      return baseFetch(input, init)
    })

    window.location.hash = '#/subjects/cn/curriculum'
    render(<App />)
    const row = await screen.findByTestId('subtopic-row-cn.transport.tcp')
    await user.click(within(row).getByRole('button', { name: /learn/i }))

    const prompt = await screen.findByTestId('pack-missing-prompt')
    expect(prompt).toHaveTextContent('Transport Layer')
    expect(prompt).toHaveTextContent('TCP Reliability')
    expect(prompt).toHaveTextContent('UDP Datagrams')
    expectNeutral(prompt.textContent ?? '')
  })

  it('uses neutral running verification copy and neutralizes legacy verification notes in the transcript', async () => {
    const controller = installRuntimeMockFetch()
    setupBase(controller)
    const session = makeSession()
    controller.baseState.sessions = [session]
    controller.runtime.turnsBySession[session.id] = [
      {
        id: 'turn-u-neutral',
        session_id: session.id,
        role: 'user',
        content: 'Explain TCP.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 0,
        created_at: '2026-12-22T12:00:00Z',
      },
      {
        id: 'turn-a-running',
        session_id: session.id,
        role: 'assistant',
        content: 'TCP is reliable.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {
          verification: {
            status: 'running',
          },
        },
        position: 1,
        created_at: '2026-12-22T12:00:05Z',
      },
      {
        id: 'turn-a-verified',
        session_id: session.id,
        role: 'assistant',
        content: 'TCP uses sequence numbers.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {
          verification: {
            status: 'verified',
            note: 'Grounded in the active Knowledge Pack.',
          },
        },
        position: 2,
        created_at: '2026-12-22T12:00:10Z',
      },
    ]
    vi.stubGlobal('fetch', vi.fn(controller.fetchMock))

    render(<SessionChatView session={session} />)
    expect(await screen.findByText('TCP is reliable.')).toBeInTheDocument()
    await waitFor(() => {
      expect(screen.getAllByTestId('verification-note')).toHaveLength(2)
    })
    const notes = screen.getAllByTestId('verification-note').map((el) => el.textContent ?? '')
    expect(notes.some((note) => /verifying this reply against the current source material/i.test(note))).toBe(true)
    expect(notes.some((note) => /grounded in the current source material/i.test(note))).toBe(true)
    for (const note of notes) {
      expectNeutral(note)
    }
  })
})
