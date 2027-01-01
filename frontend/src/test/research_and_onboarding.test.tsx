import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import type {
  KnowledgePackDetailResponse,
  KnowledgePackListResponse,
  ResearchPackReviewPayload,
} from '../api/runtimeTypes'
import type { SubjectResponse } from '../api/types'
import { KnowledgePackDrawer } from '../components/KnowledgePackDrawer'
import { ResearchPackReviewCard } from '../components/ResearchPackReviewCard'
import { SessionChatView } from '../components/SessionChatView'
import {
  createChunkedSseResponse,
  installRuntimeMockFetch,
  sseEvent,
} from './mockRuntimeApi'

function makeJsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const DEFAULT_SUBJECT: SubjectResponse = {
  id: 'cn',
  title: 'Computer Networks',
  description: 'Core networking concepts',
  order_index: 0,
  goal: {
    why: 'Master transport and HTTP semantics',
    purpose: 'Master transport and HTTP semantics',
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
  milestones: [
    {
      id: 'core',
      label: 'Core',
      description: 'Core mastery',
      default_level: 2,
      tier_thresholds: { core: 2 },
      subtopic_thresholds: {},
    },
  ],
  stats: {
    topic_count: 1,
    subtopic_count: 2,
    notes_count: 0,
    due_flashcard_count: 0,
    average_mastery: 0,
    has_active_session: false,
    latest_activity_at: null,
  },
  mission_markdown: '# Mission\n\n## Why\nMaster transport and HTTP semantics',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

describe('Spec 3: Research Gate, Pack Review, Search Recovery & AI Onboarding', () => {
  beforeEach(() => {
    window.location.hash = '#/subjects/cn/curriculum'
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('blocks Learn until Topic-batch Research saves verified packs automatically', async () => {
    const user = userEvent.setup()
    let tcpPacked = false
    let udpPacked = false
    let capturedStreamBody: unknown = null
    let researchSessionId: string | undefined

    const controller = installRuntimeMockFetch()
    controller.baseState.subjects = [DEFAULT_SUBJECT]
    controller.baseState.curriculum['cn'] = {
      subject_id: 'cn',
      topics: [
        {
          id: 'cn.transport',
          subject_id: 'cn',
          title: 'Transport Layer',
          description: 'TCP and UDP fundamentals',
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
              outcomes: { o1: 'Explain TCP handshake' },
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
              outcomes: { o1: 'Contrast UDP with TCP' },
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
    controller.baseState.notes['cn'] = []
    controller.baseState.sources['cn'] = []
    controller.baseState.glossaries['cn'] = {
      subject_id: 'cn',
      schema_version: 1,
      updated_at: null,
      terms: [],
    }
    controller.baseState.sessions = []

    controller.runtime.providers = [
      {
        id: 'fake-openai',
        name: 'Fake OpenAI',
        kind: 'openai',
        base_url: null,
        api_key: 'sk-test-1234',
        extra_headers: {},
        default_model: 'gpt-4o-mini',
        is_enabled: true,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    ]

    controller.runtime.onChatStream = (body) => {
      if (body.session_id !== researchSessionId) return createChunkedSseResponse([])
      capturedStreamBody = body
      tcpPacked = true
      udpPacked = true
      return createChunkedSseResponse([
        sseEvent('progress', {
          schema_version: 1,
          owner: { kind: 'research', run_id: 'verified-research', subject_id: 'cn', session_id: body.session_id, turn_id: 'user-turn' },
          objective: 'Research Transport Layer',
          revision: 1,
          tasks: [{ id: 'activate', label: 'Save verified Knowledge Packs', order: 0, depends_on: [], required: true, status: 'completed', reason: null }],
        }),
        sseEvent('final', {
          turn: {
            id: 'turn-final-1',
            session_id: body.session_id,
            role: 'assistant',
            content: 'Verified and saved 2 Knowledge Pack(s). Ready for Learn.',
            thinking: null,
            tool_calls: [],
            provider_id: 'fake-openai',
            model_id: 'gpt-4o-mini',
            metadata: {},
            position: 1,
            created_at: '2026-01-01T00:01:00Z',
          },
          provider_id: 'fake-openai',
          model_id: 'gpt-4o-mini',
          thread_id: body.session_id,
        }),
        sseEvent('done', {
          session_id: body.session_id,
          thread_id: body.session_id,
          interrupted: false,
          aborted: false,
        }),
      ])
    }

    const baseFetch = controller.fetchMock
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method ?? 'GET').toUpperCase()

      if (parsed.pathname === '/api/subjects/cn/knowledge-packs' && method === 'GET') {
        const list: KnowledgePackListResponse = {
          subject_id: 'cn',
          total_subtopics: 2,
          packed_count: (tcpPacked ? 1 : 0) + (udpPacked ? 1 : 0),
          missing_count: 2 - ((tcpPacked ? 1 : 0) + (udpPacked ? 1 : 0)),
          items: [
            {
              subtopic_id: 'cn.transport.tcp',
              topic_id: 'cn.transport',
              topic_title: 'Transport Layer',
              subtopic_title: 'TCP Reliability',
              has_active_pack: tcpPacked,
              status: tcpPacked ? 'active' : 'missing',
              pack_id: tcpPacked ? 'pack-tcp' : null,
              active_revision: tcpPacked ? 1 : null,
              latest_revision: tcpPacked ? 1 : 0,
              updated_at: null,
              claim_count: tcpPacked ? 1 : 0,
              valid_until: null,
            },
            {
              subtopic_id: 'cn.transport.udp',
              topic_id: 'cn.transport',
              topic_title: 'Transport Layer',
              subtopic_title: 'UDP Datagrams',
              has_active_pack: udpPacked,
              status: udpPacked ? 'active' : 'missing',
              pack_id: udpPacked ? 'pack-udp' : null,
              active_revision: udpPacked ? 1 : null,
              latest_revision: udpPacked ? 1 : 0,
              updated_at: null,
              claim_count: udpPacked ? 1 : 0,
              valid_until: null,
            },
          ],
        }
        return makeJsonResponse(list)
      }

      if (parsed.pathname === '/api/subjects/cn/readiness' && method === 'GET') {
        return makeJsonResponse({
          ready: tcpPacked,
          code: tcpPacked ? null : 'pack_missing',
          subject_id: 'cn',
          subtopic_id: 'cn.transport.tcp',
          topic_id: 'cn.transport',
          topic_title: 'Transport Layer',
          missing_subtopics: tcpPacked
            ? []
            : [
                {
                  id: 'cn.transport.tcp',
                  title: 'TCP Reliability',
                  topic_id: 'cn.transport',
                  topic_title: 'Transport Layer',
                },
              ],
          sibling_unpacked: udpPacked
            ? []
            : [{ id: 'cn.transport.udp', title: 'UDP Datagrams' }],
        })
      }

      if (parsed.pathname === '/api/sessions' && method === 'POST') {
        const response = await baseFetch(input, init)
        if (JSON.parse(String(init?.body)).mode === 'research') {
          researchSessionId = (await response.clone().json()).id
        }
        return response
      }

      return baseFetch(input, init)
    })

    render(<App />)

    // Wait for curriculum & Knowledge Pack status action
    const tcpRow = await screen.findByTestId('subtopic-row-cn.transport.tcp')
    await waitFor(() => {
      const packAction = within(tcpRow).getByTestId('pack-action-cn.transport.tcp')
      expect(packAction).toHaveTextContent('+ Knowledge Pack')
      expect(packAction.className).toContain('border-danger-line')
      expect(within(tcpRow).queryByTestId('pack-badge-cn.transport.tcp')).not.toBeInTheDocument()
      expect(within(tcpRow).queryByText(/needs pack|packed/i)).not.toBeInTheDocument()
    })

    // Knowledge Pack action opens the existing drawer, including its missing-pack research options
    await user.click(within(tcpRow).getByRole('button', { name: /knowledge pack/i }))
    expect(await screen.findByText('No Active Knowledge Pack')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /close knowledge pack drawer/i }))
    await waitFor(() => {
      expect(screen.queryByText('No Active Knowledge Pack')).not.toBeInTheDocument()
    })

    // Click Learn -> shows pack_missing prompt naming parent Topic and unpacked sibling
    await user.click(within(tcpRow).getByRole('button', { name: /learn/i }))
    const prompt = await screen.findByTestId('pack-missing-prompt')
    expect(prompt).toHaveTextContent('Transport Layer')
    expect(prompt).toHaveTextContent('TCP Reliability')
    expect(prompt).toHaveTextContent('UDP Datagrams')

    // Click Research Topic Batch -> creates research session & auto-streams batch
    await user.click(within(prompt).getByRole('button', { name: /research topic batch/i }))

    await screen.findByText('Verified and saved 2 Knowledge Pack(s). Ready for Learn.')
    expect(capturedStreamBody).toMatchObject({
      topic_id: 'cn.transport',
      subtopic_ids: ['cn.transport.tcp', 'cn.transport.udp'],
    })

    expect(screen.getByText('Save verified Knowledge Packs')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /approve & save packs/i })).not.toBeInTheDocument()
    expect(controller.calls.some((call) => call.url.endsWith('/chat/resume'))).toBe(false)

    window.location.hash = '#/subjects/cn/curriculum'
    const readyRow = await screen.findByTestId('subtopic-row-cn.transport.tcp')
    expect(within(readyRow).getByTestId('pack-action-cn.transport.tcp')).toHaveTextContent('Knowledge Pack')
    await user.click(within(readyRow).getByRole('button', { name: /learn/i }))
    await screen.findByText('Learn workspace')
    expect(screen.queryByTestId('pack-missing-prompt')).not.toBeInTheDocument()

  })

  it('renders an affirmative Knowledge Pack action beside Learn when a pack exists and opens its drawer', async () => {
    const user = userEvent.setup()

    const controller = installRuntimeMockFetch()
    controller.baseState.subjects = [DEFAULT_SUBJECT]
    controller.baseState.curriculum['cn'] = {
      subject_id: 'cn',
      topics: [
        {
          id: 'cn.transport',
          subject_id: 'cn',
          title: 'Transport Layer',
          description: 'TCP and UDP fundamentals',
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
          ],
        },
      ],
    }
    controller.baseState.notes['cn'] = []
    controller.baseState.sources['cn'] = []
    controller.baseState.glossaries['cn'] = {
      subject_id: 'cn',
      schema_version: 1,
      updated_at: null,
      terms: [],
    }
    controller.baseState.sessions = []

    const claims = [
      {
        claim_id: 'c1',
        statement: 'TCP uses a three-way handshake.',
        claim_type: 'fact',
        source_ids: ['rfc-9293'],
        locators: [{ source_id: 'rfc-9293', section: '3.5' }],
      },
    ]
    const activePack: KnowledgePackDetailResponse = {
      pack_id: 'pack-tcp',
      subject_id: 'cn',
      subtopic_id: 'cn.transport.tcp',
      status: 'active',
      active_revision: 1,
      latest_revision: 1,
      revision: 1,
      revision_id: 'rev-1',
      content_digest: 'sha256:abc',
      author: 'agent:research',
      valid_until: null,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
      pack: {
        subtopic_id: 'cn.transport.tcp',
        title: 'TCP Reliability',
        version_scope: 'RFC 9293',
        claims,
        misconceptions: [],
      },
      claims,
      dependencies: [],
      revisions: [],
    }

    const baseFetch = controller.fetchMock
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method ?? 'GET').toUpperCase()
      if (parsed.pathname === '/api/subjects/cn/knowledge-packs' && method === 'GET') {
        return makeJsonResponse({
          subject_id: 'cn',
          total_subtopics: 1,
          packed_count: 1,
          missing_count: 0,
          items: [
            {
              subtopic_id: 'cn.transport.tcp',
              topic_id: 'cn.transport',
              topic_title: 'Transport Layer',
              subtopic_title: 'TCP Reliability',
              has_active_pack: true,
              status: 'active',
              pack_id: 'pack-tcp',
              active_revision: 1,
              latest_revision: 1,
              updated_at: '2026-01-01T00:00:00Z',
              claim_count: 1,
              valid_until: null,
            },
          ],
        })
      }
      if (parsed.pathname === '/api/subjects/cn/knowledge-packs/cn.transport.tcp' && method === 'GET') {
        return makeJsonResponse(activePack)
      }
      return baseFetch(input, init)
    })

    render(<App />)

    const tcpRow = await screen.findByTestId('subtopic-row-cn.transport.tcp')
    const packAction = await waitFor(() =>
      within(tcpRow).getByTestId('pack-action-cn.transport.tcp'),
    )
    await waitFor(() => {
      expect(packAction).toHaveTextContent(/^Knowledge Pack$/)
      expect(packAction).not.toHaveTextContent('+ Knowledge Pack')
      expect(packAction.className).toContain('border-primary-line')
      expect(packAction.className).not.toContain('danger')
    })
    expect(within(tcpRow).getByRole('button', { name: /learn/i })).toBeInTheDocument()
    expect(within(tcpRow).queryByText(/needs pack|packed/i)).not.toBeInTheDocument()

    await user.click(packAction)
    expect(await screen.findByText('Knowledge Pack: TCP Reliability')).toBeInTheDocument()
    expect(await screen.findByText('TCP uses a three-way handshake.')).toBeInTheDocument()
  })

  it('surfaces SearchErrorBanner in research interrupt and opens SettingsModal on Web Search tab with fallback toggle', async () => {
    const user = userEvent.setup()
    let savedFallback: boolean | undefined

    const controller = installRuntimeMockFetch()
    controller.baseState.subjects = [DEFAULT_SUBJECT]
    controller.baseState.curriculum['cn'] = { subject_id: 'cn', topics: [] }
    controller.baseState.notes['cn'] = []
    controller.baseState.sources['cn'] = []
    controller.baseState.glossaries['cn'] = {
      subject_id: 'cn',
      schema_version: 1,
      updated_at: null,
      terms: [],
    }
    controller.baseState.sessions = [
      {
        id: 'sess-res-1',
        subject_id: 'cn',
        mode: 'research',
        targets: ['cn.transport.tcp'],
        status: 'active',
        provider_id: 'fake-openai',
        model_id: 'gpt-4o-mini',
        thread_id: 'sess-res-1',
        started_at: '2026-01-01T00:00:00Z',
        ended_at: null,
        closed_at: null,
        active_seconds: 0,
        wall_seconds: 0,
        summary: null,
        turn_count: 1,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    ]

    controller.runtime.providers = [
      {
        id: 'fake-openai',
        name: 'Fake OpenAI',
        kind: 'openai',
        base_url: null,
        api_key: 'sk-test-1234',
        extra_headers: {},
        default_model: 'gpt-4o-mini',
        is_enabled: true,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    ]

    controller.runtime.pendingInterruptBySession['sess-res-1'] = {
      interrupt_id: 'int-err-1',
      thread_id: 'sess-res-1',
      payload: {
        kind: 'research_pack_review',
        subject_id: 'cn',
        topic_id: 'cn.transport',
        topic_title: 'Transport Layer',
        target_subtopic_ids: ['cn.transport.tcp'],
        packs: [],
        sources: [],
        validation_errors: [],
        search_errors: [
          {
            code: 'auth_error',
            provider: 'tavily',
            status_code: 401,
            message: 'Invalid Tavily API key provided.',
            settings_url: '#/settings/search',
          },
        ],
      } satisfies ResearchPackReviewPayload,
    }

    const baseFetch = controller.fetchMock
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      if (parsed.pathname === '/api/settings/search' && (init?.method ?? 'GET') === 'PUT') {
        const body = JSON.parse(String(init?.body ?? '{}')) as { fallback_enabled?: boolean }
        savedFallback = body.fallback_enabled
      }
      return baseFetch(input, init)
    })

    window.location.hash = '#/subjects/cn/sessions'
    render(<App />)

    const banner = await screen.findByTestId('search-error-banner')
    expect(banner).toHaveTextContent('auth_error')
    expect(banner).toHaveTextContent('tavily')
    expect(banner).toHaveTextContent('Invalid Tavily API key provided.')

    // Open Search Settings directly on Web Search tab
    await user.click(within(banner).getByRole('button', { name: /open search settings/i }))

    const fallbackSwitch = await screen.findByRole('switch', {
      name: /enable duckduckgo fallback/i,
    })
    await user.click(fallbackSwitch)
    await user.click(screen.getByRole('button', { name: /save search settings/i }))

    await waitFor(() => {
      expect(savedFallback).toBe(true)
    })
    await screen.findByText('Web search settings saved.')

    // Close settings modal and confirm review card stayed intact
    await user.click(screen.getByRole('button', { name: 'Done' }))
    expect(screen.getByTestId('research-pack-review-card')).toBeInTheDocument()
  })

  it('inspects evidence, edits with validation, restores a previous revision, and can regenerate', async () => {
    const user = userEvent.setup()
    const onResearchSubtopic = vi.fn()
    let failNextSave = true
    let restoreBody: unknown = null

    const initialPack: KnowledgePackDetailResponse = {
      pack_id: 'pack-tcp',
      subject_id: 'cn',
      subtopic_id: 'cn.transport.tcp',
      status: 'active',
      active_revision: 1,
      latest_revision: 1,
      revision: 1,
      revision_id: 'rev-1',
      content_digest: 'sha256:abc',
      author: 'agent:research',
      verification: { actor: 'agent:research', verified_at: '2026-01-01T00:00:00Z' },
      approval: null,
      evidence_summary: {
        claim_ids: ['c1'], repair_attempts: 1,
        sources: [{
          source_id: 'rfc-9293', title: 'TCP Specification',
          url: 'https://www.rfc-editor.org/rfc/rfc9293',
          excerpt: 'TCP establishes a connection with a three-way handshake.',
        }],
      },
      valid_until: '2027-01-01',
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
      pack: {
        subtopic_id: 'cn.transport.tcp',
        title: 'TCP Reliability',
        version_scope: 'RFC 9293',
        claims: [
          {
            claim_id: 'c1',
            statement: 'Original TCP claim.',
            claim_type: 'fact',
            source_ids: ['rfc-9293'],
            locators: [{ source_id: 'rfc-9293', section: '3.5' }],
          },
        ],
        misconceptions: [],
      },
      claims: [
        {
          claim_id: 'c1',
          statement: 'Original TCP claim.',
          claim_type: 'fact',
          source_ids: ['rfc-9293'],
          locators: [{ source_id: 'rfc-9293', section: '3.5' }],
        },
      ],
      dependencies: [],
      revisions: [],
    }

    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method ?? 'GET').toUpperCase()

      if (parsed.pathname.endsWith('/revisions/1/restore') && method === 'POST') {
        restoreBody = JSON.parse(String(init?.body))
        return makeJsonResponse({
          ...initialPack, revision: 3, active_revision: 3, latest_revision: 3, restored_from_revision: 1,
        })
      }
      if (parsed.pathname === '/api/subjects/cn/knowledge-packs/cn.transport.tcp') {
        if (method === 'GET') return makeJsonResponse(initialPack)
        if (method === 'PUT') {
          if (failNextSave) {
            failNextSave = false
            return makeJsonResponse(
              {
                detail: 'Knowledge Pack draft failed validation.',
                error: { code: 'PACK_VALIDATION_ERROR', message: 'Validation failed' },
                validation_errors: ['Claim c1 must cite at least one valid source_id.'],
              },
              400,
            )
          }
          const body = JSON.parse(String(init?.body ?? '{}')) as { claims: typeof initialPack.claims }
          return makeJsonResponse({
            ...initialPack,
            revision: 2,
            active_revision: 2,
            latest_revision: 2,
            pack: body,
            claims: body.claims,
            verification: null,
            evidence_summary: null,
            revisions: [{
              revision: 1, revision_id: 'rev-1', status: 'superseded', restorable: true,
            }],
          })
        }
      }
      return makeJsonResponse({ detail: 'Not found' }, 404)
    })

    render(
      <KnowledgePackDrawer
        open
        onOpenChange={() => {}}
        subjectId="cn"
        subtopicId="cn.transport.tcp"
        subtopicTitle="TCP Reliability"
        topicId="cn.transport"
        topicTitle="Transport Layer"
        onResearchSubtopic={onResearchSubtopic}
      />,
    )

    await screen.findByText('Original TCP claim.')
    expect(screen.getByText(/machine verified by agent:research/i)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'TCP Specification' })).toHaveAttribute('href', 'https://www.rfc-editor.org/rfc/rfc9293')
    expect(screen.getByText('TCP establishes a connection with a three-way handshake.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /edit pack/i }))

    const sourceInput = screen.getByLabelText('Source IDs for c1')
    await user.clear(sourceInput)
    await user.click(screen.getByRole('button', { name: /save changes/i }))

    await screen.findByText('Claim c1 must cite at least one valid source_id.')

    await user.type(sourceInput, 'rfc-9293')
    await user.click(screen.getByRole('button', { name: /save changes/i }))

    await screen.findByText('Saved Knowledge Pack revision 2.')

    await user.click(screen.getByRole('button', { name: 'Restore revision 1' }))
    expect(restoreBody).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Confirm restore' }))
    await screen.findByText('Restored revision 1 as revision 3.')
    expect(restoreBody).toEqual({ expected_revision: 2 })

    await user.click(screen.getByRole('button', { name: /regenerate with research/i }))
    expect(onResearchSubtopic).toHaveBeenCalledWith(
      'cn.transport.tcp',
      'cn.transport',
      'Transport Layer',
    )
  })

  it('blocks Research pack approval without read material and distinguishes read vs offered sources', async () => {
    render(
      <ResearchPackReviewCard
        payload={{
          kind: 'research_pack_review',
          subject_id: 'cn',
          target_subtopic_ids: ['cn.transport.tcp'],
          sources: [
            {
              id: 'OFFERED',
              title: 'Offered search result',
              url: 'https://offered.example.test/tcp',
              read: false,
            },
            {
              id: 'READ-ONE',
              title: 'Fetched RFC',
              url: 'https://www.rfc-editor.org/rfc/rfc9293',
              read: true,
            },
          ],
          read_sources: [
            {
              source_id: 'READ-ONE',
              title: 'Fetched RFC',
              url: 'https://www.rfc-editor.org/rfc/rfc9293',
              kind: 'web_page',
              excerpt: 'TCP uses a three-way handshake with SYN, SYN-ACK, and ACK.',
            },
          ],
          grounding_ready: false,
          packs: [],
          search_errors: [],
          validation_errors: [],
        }}
        onApprove={vi.fn()}
        onReject={vi.fn()}
      />,
    )

    expect(screen.getByTestId('research-grounding-blocked')).toHaveTextContent(
      /Pack activation blocked/i,
    )
    expect(screen.getByTestId('research-read-sources')).toHaveTextContent(
      'TCP uses a three-way handshake with SYN, SYN-ACK, and ACK.',
    )
    expect(screen.getByText('Offered link')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /approve & save packs/i })).toBeDisabled()
  })

  it('catches 409 pack_missing when starting a learn session in SessionsTab and offers research batch launch', async () => {
    const user = userEvent.setup()
    let researchCreatedPayload: unknown = null

    const controller = installRuntimeMockFetch()
    controller.baseState.subjects = [DEFAULT_SUBJECT]
    controller.baseState.curriculum['cn'] = { subject_id: 'cn', topics: [] }
    controller.baseState.notes['cn'] = []
    controller.baseState.sources['cn'] = []
    controller.baseState.glossaries['cn'] = {
      subject_id: 'cn',
      schema_version: 1,
      updated_at: null,
      terms: [],
    }
    controller.baseState.sessions = []

    const baseFetch = controller.fetchMock
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method ?? 'GET').toUpperCase()

      if (parsed.pathname === '/api/sessions' && method === 'POST') {
        const body = JSON.parse(String(init?.body ?? '{}')) as { mode: string; targets?: string[] }
        if (body.mode === 'learn' && body.targets?.includes('cn.transport.tcp')) {
          return makeJsonResponse(
            {
              detail: "I can't start teaching yet because the source material for TCP Reliability is missing or out of date. Run research for topic Transport Layer first, then try again.",
              error: {
                code: 'pack_missing',
                message: "I can't start teaching yet because the source material for TCP Reliability is missing or out of date. Run research for topic Transport Layer first, then try again.",
              },
              readiness: {
                ready: false,
                code: 'pack_missing',
                subject_id: 'cn',
                subtopic_id: 'cn.transport.tcp',
                topic_id: 'cn.transport',
                topic_title: 'Transport Layer',
                missing_subtopics: [
                  { id: 'cn.transport.tcp', title: 'TCP Reliability', topic_id: 'cn.transport', topic_title: 'Transport Layer' },
                ],
                sibling_unpacked: [{ id: 'cn.transport.udp', title: 'UDP Datagrams' }],
              },
            },
            409,
          )
        }
        researchCreatedPayload = body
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

    await user.click(within(prompt).getByRole('button', { name: /research topic batch/i }))

    await waitFor(() => {
      expect(researchCreatedPayload).toMatchObject({
        subject_id: 'cn',
        mode: 'research',
        targets: ['cn.transport.tcp', 'cn.transport.udp'],
      })
    })
  })

  it('preserves string locators verbatim and blocks javascript: URLs in ResearchPackReviewCard', async () => {
    const user = userEvent.setup()
    const onApprove = vi.fn()
    render(
      <ResearchPackReviewCard
        payload={{
          kind: 'research_pack_review',
          subject_id: 'cn',
          target_subtopic_ids: ['cn.transport.tcp'],
          sources: [
            { id: 'rfc-9293', title: 'RFC 9293', url: 'javascript:alert(1)' },
            { id: 'mdn-http', title: 'MDN', url: 'https://developer.mozilla.org/' },
          ],
          packs: [
            {
              subtopic_id: 'cn.transport.tcp',
              title: 'TCP Pack',
              version_scope: 'RFC 9293',
              outcomes: { core_understanding: 'Explain handshake' },
              claims: [
                {
                  claim_id: 'c1',
                  statement: 'Three-way handshake establishes state.',
                  claim_type: 'technical_semantics',
                  source_ids: ['rfc-9293'],
                  locators: [
                    'RFC 9293 Section 3.5' as unknown as Record<string, unknown>,
                    { source_id: 'mdn-http', url: 'https://developer.mozilla.org/', page: 12 },
                  ],
                },
              ],
              misconceptions: [],
            },
          ],
          search_errors: [],
          validation_errors: [],
        }}
        onApprove={onApprove}
        onReject={vi.fn()}
      />,
    )

    // Unsafe javascript: URL must NOT render as an anchor href
    const links = screen.queryAllByRole('link')
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAttribute('href', 'https://developer.mozilla.org/')
    expect(screen.getByText('javascript:alert(1)')).toBeInTheDocument()

    // Approve without modifying locators: string locator stays a string, object keeps page & url
    await user.click(screen.getByRole('button', { name: /approve & save packs/i }))
    expect(onApprove).toHaveBeenCalledTimes(1)
    const savedPacks = onApprove.mock.calls[0][0]
    expect(savedPacks[0].claims[0].locators[0]).toBe('RFC 9293 Section 3.5')
    expect(savedPacks[0].claims[0].locators[1]).toEqual({
      source_id: 'mdn-http',
      url: 'https://developer.mozilla.org/',
      page: 12,
    })
  })

  it('does not fire onResearchApproved when approval resume re-interrupts with validation_errors', async () => {
    const user = userEvent.setup()
    const onResearchApproved = vi.fn()
    const controller = installRuntimeMockFetch()
    controller.runtime.providers = [
      {
        id: 'fake-openai',
        name: 'Fake OpenAI',
        kind: 'openai',
        base_url: null,
        api_key: 'sk-test-1234',
        extra_headers: {},
        default_model: 'gpt-4o-mini',
        is_enabled: true,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    ]

    const reviewPayload: ResearchPackReviewPayload = {
      kind: 'research_pack_review',
      subject_id: 'cn',
      target_subtopic_ids: ['cn.transport.tcp'],
      sources: [{ id: 'rfc-9293', title: 'RFC 9293', url: 'https://www.rfc-editor.org/rfc/rfc9293' }],
      packs: [
        {
          subtopic_id: 'cn.transport.tcp',
          title: 'TCP Pack',
          version_scope: 'RFC 9293',
          outcomes: { o1: 'Explain handshake' },
          claims: [
            {
              claim_id: 'c1',
              statement: 'Claim text',
              claim_type: 'fact',
              source_ids: ['rfc-9293'],
              locators: [{ source_id: 'rfc-9293', section: '3.5' }],
            },
          ],
        },
      ],
      search_errors: [],
      validation_errors: [],
    }

    const baseFetch = controller.fetchMock
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      if (parsed.pathname === '/api/sessions/sess-r1/turns') {
        return makeJsonResponse({
          session_id: 'sess-r1',
          thread_id: 'sess-r1',
          turns: [],
          has_pending_interrupt: true,
          pending_interrupt: {
            interrupt_id: 'int-1',
            thread_id: 'sess-r1',
            payload: reviewPayload,
          },
        })
      }
      if (parsed.pathname === '/api/chat/resume') {
        return createChunkedSseResponse([
          sseEvent('interrupt', {
            interrupt_id: 'int-2',
            thread_id: 'sess-r1',
            turn_id: 'turn-2',
            payload: { ...reviewPayload, validation_errors: ['Missing valid locator'] },
          }),
          sseEvent('done', {
            session_id: 'sess-r1',
            thread_id: 'sess-r1',
            interrupted: true,
            aborted: false,
          }),
        ])
      }
      return baseFetch(input, init)
    })

    render(
      <SessionChatView
        session={{
          id: 'sess-r1',
          subject_id: 'cn',
          mode: 'research',
          targets: ['cn.transport.tcp'],
          status: 'active',
          provider_id: 'fake-openai',
          model_id: 'gpt-4o-mini',
          thread_id: 'sess-r1',
          started_at: '2026-01-01T00:00:00Z',
          ended_at: null,
          closed_at: null,
          active_seconds: 0,
          wall_seconds: 0,
          summary: null,
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-01T00:00:00Z',
        }}
        onResearchApproved={onResearchApproved}
      />,
    )

    const approveBtn = await screen.findByRole('button', { name: /approve & save packs/i })
    await user.click(approveBtn)

    expect(await screen.findByText('Missing valid locator')).toBeInTheDocument()
    expect(onResearchApproved).not.toHaveBeenCalled()
  })

  it('KnowledgePackDrawer edits outcomes, locators, claim_type, misconceptions, add/remove claims, and preserves string locators', async () => {
    const user = userEvent.setup()
    let savedBody: Record<string, unknown> | null = null
    const detail: KnowledgePackDetailResponse = {
      pack_id: 'cn.transport.tcp',
      subject_id: 'cn',
      subtopic_id: 'cn.transport.tcp',
      status: 'draft',
      active_revision: null,
      latest_revision: 1,
      revision: 1,
      revision_id: 'cn.transport.tcp@r1',
      content_digest: 'abc123',
      author: 'agent:research',
      valid_until: '2027-01-01',
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
      pack: {
        subtopic_id: 'cn.transport.tcp',
        title: 'TCP Reliability',
        version_scope: 'RFC 9293',
        outcomes: { core: 'Explain handshake' },
        claims: [
          {
            claim_id: 'c1',
            statement: 'TCP uses sequence numbers.',
            claim_type: 'technical_semantics',
            source_ids: ['rfc-9293'],
            locators: ['RFC 9293 Section 3.3' as unknown as Record<string, unknown>],
          },
        ],
        misconceptions: [{ misconception: 'UDP is reliable', correction: 'UDP is best-effort' }],
      },
      claims: [
        {
          claim_id: 'c1',
          statement: 'TCP uses sequence numbers.',
          claim_type: 'technical_semantics',
          source_ids: ['rfc-9293'],
          locators: ['RFC 9293 Section 3.3' as unknown as Record<string, unknown>],
        },
      ],
      dependencies: [],
      revisions: [],
    }

    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const method = (init?.method ?? 'GET').toUpperCase()
      if (rawUrl.includes('/knowledge-packs/cn.transport.tcp') && method === 'GET') {
        return makeJsonResponse(detail)
      }
      if (rawUrl.includes('/knowledge-packs/cn.transport.tcp') && method === 'PUT') {
        savedBody = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>
        return makeJsonResponse({ ...detail, revision: 2, status: 'active' })
      }
      return makeJsonResponse({})
    })

    render(
      <KnowledgePackDrawer
        open
        onOpenChange={vi.fn()}
        subjectId="cn"
        subtopicId="cn.transport.tcp"
        subtopicTitle="TCP Reliability"
      />,
    )

    const statusBadge = await screen.findByText('draft')
    expect(statusBadge.className).not.toContain('success')

    await user.click(screen.getByRole('button', { name: /edit pack/i }))
    await user.selectOptions(screen.getByLabelText('Claim type for c1'), 'invariant')
    await user.click(screen.getByRole('button', { name: /add claim/i }))
    await user.click(screen.getByRole('button', { name: /add misconception/i }))
    await user.click(screen.getByRole('button', { name: /save changes/i }))

    await waitFor(() => expect(savedBody).not.toBeNull())
    const claims = savedBody!.claims as Array<{ claim_type: string; locators: unknown[] }>
    expect(claims).toHaveLength(2)
    expect(claims[0].claim_type).toBe('invariant')
    expect(claims[0].locators[0]).toBe('RFC 9293 Section 3.3')
    expect((savedBody!.misconceptions as unknown[]).length).toBe(2)
  })

})
