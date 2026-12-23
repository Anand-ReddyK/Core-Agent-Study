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
import { CurriculumOnboardingReviewCard } from '../components/CurriculumOnboardingReviewCard'
import { KnowledgePackDrawer } from '../components/KnowledgePackDrawer'
import { ResearchPackReviewCard } from '../components/ResearchPackReviewCard'
import { SessionChatView } from '../components/SessionChatView'
import { SubjectCreatorModal } from '../components/SubjectCreatorModal'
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
    purpose: 'Master transport and HTTP semantics',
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

  it('blocks unpacked learn subtopic, launches Topic-batch research, edits claim, and approves to unblock learn', async () => {
    const user = userEvent.setup()
    let tcpPacked = false
    let udpPacked = false
    let capturedResumeBody: unknown = null
    let capturedStreamBody: unknown = null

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

    const reviewPayload: ResearchPackReviewPayload = {
      kind: 'research_pack_review',
      subject_id: 'cn',
      topic_id: 'cn.transport',
      topic_title: 'Transport Layer',
      target_subtopic_ids: ['cn.transport.tcp', 'cn.transport.udp'],
      sources: [
        {
          id: 'rfc-9293',
          title: 'RFC 9293: TCP Specification',
          url: 'https://www.rfc-editor.org/rfc/rfc9293',
          authority_type: 'primary_standard',
          evidence_quality: 'primary',
        },
      ],
      packs: [
        {
          subtopic_id: 'cn.transport.tcp',
          title: 'TCP Reliability Pack',
          version_scope: 'RFC 9293',
          outcomes: { o1: 'Explain TCP 3-way handshake' },
          sources: ['rfc-9293'],
          claims: [
            {
              claim_id: 'c1',
              statement: 'Initial drafted TCP claim.',
              claim_type: 'fact',
              source_ids: ['rfc-9293'],
              locators: [{ source_id: 'rfc-9293', section: 'Section 3.5' }],
            },
          ],
          misconceptions: [],
        },
      ],
      search_errors: [],
      validation_errors: [],
    }

    controller.runtime.onChatStream = (body) => {
      capturedStreamBody = body
      return createChunkedSseResponse([
        sseEvent('interrupt', {
          interrupt_id: 'int-research-1',
          payload: reviewPayload,
          thread_id: body.session_id,
          turn_id: 'turn-1',
        }),
        sseEvent('done', {
          session_id: body.session_id,
          thread_id: body.session_id,
          interrupted: true,
          aborted: false,
        }),
      ])
    }

    controller.runtime.onChatResume = (body) => {
      capturedResumeBody = body
      tcpPacked = true
      udpPacked = true
      return createChunkedSseResponse([
        sseEvent('final', {
          turn: {
            id: 'turn-final-1',
            session_id: body.session_id,
            role: 'assistant',
            content: 'Approved and saved Knowledge Packs.',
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

    const reviewCard = await screen.findByTestId('research-pack-review-card')
    expect(capturedStreamBody).toMatchObject({
      topic_id: 'cn.transport',
      subtopic_ids: ['cn.transport.tcp', 'cn.transport.udp'],
    })

    // Edit claim statement inline and approve
    const claimInput = within(reviewCard).getByLabelText('Claim statement for c1')
    await user.clear(claimInput)
    await user.type(claimInput, 'TCP uses a three-way handshake (SYN, SYN-ACK, ACK).')
    await user.click(within(reviewCard).getByRole('button', { name: /approve & save packs/i }))

    await waitFor(() => {
      expect(capturedResumeBody).toBeTruthy()
    })
    expect(capturedResumeBody).toMatchObject({
      value: {
        decision: 'approve',
        packs: [
          expect.objectContaining({
            subtopic_id: 'cn.transport.tcp',
            claims: [
              expect.objectContaining({
                claim_id: 'c1',
                statement: 'TCP uses a three-way handshake (SYN, SYN-ACK, ACK).',
              }),
            ],
          }),
        ],
      },
    })

    // Confirm final assistant message appears
    await screen.findByText('Approved and saved Knowledge Packs.')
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

  it('inspects, edits, displays validation errors on 400, and triggers regenerate in KnowledgePackDrawer', async () => {
    const user = userEvent.setup()
    const onResearchSubtopic = vi.fn()
    let failNextSave = true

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
    await user.click(screen.getByRole('button', { name: /edit pack/i }))

    const sourceInput = screen.getByLabelText('Source IDs for c1')
    await user.clear(sourceInput)
    await user.click(screen.getByRole('button', { name: /save changes/i }))

    await screen.findByText('Claim c1 must cite at least one valid source_id.')

    await user.type(sourceInput, 'rfc-9293')
    await user.click(screen.getByRole('button', { name: /save changes/i }))

    await screen.findByText('Saved Knowledge Pack revision 2.')

    await user.click(screen.getByRole('button', { name: /regenerate with research/i }))
    expect(onResearchSubtopic).toHaveBeenCalledWith(
      'cn.transport.tcp',
      'cn.transport',
      'Transport Layer',
    )
  })

  it('blocks Create Subject on grounding failure, shows read sources, and exposes retry + Search Settings recovery', async () => {
    const user = userEvent.setup()
    const onApprove = vi.fn()
    const onRetryResearch = vi.fn()
    const onOpenSearchSettings = vi.fn()
    render(
      <CurriculumOnboardingReviewCard
        payload={{
          kind: 'curriculum_onboarding_review',
          subject: { id: 'python-prep', title: 'Python Prep', goal: { purpose: 'Learn Python' } },
          topics: [
            {
              id: 'python-prep.core',
              title: 'Core',
              subtopics: [
                {
                  id: 'python-prep.core.iterators',
                  title: 'Iterators',
                  source_ids: ['PY-DOCS'],
                },
              ],
            },
          ],
          sources: [
            {
              id: 'PY-DOCS',
              title: 'Python Docs',
              url: 'https://docs.python.org/3/',
              read: true,
            },
            {
              id: 'MODEL-ONLY',
              title: 'Model suggested link',
              url: 'https://model.example.test/guide',
              read: false,
            },
          ],
          read_sources: [
            {
              source_id: 'PY-DOCS',
              title: 'Python Docs',
              url: 'https://docs.python.org/3/',
              kind: 'web_page',
              excerpt: 'Python implements iteration with the iterator protocol.',
            },
          ],
          grounding_ready: false,
          search_errors: [],
          validation_errors: [],
        }}
        onApprove={onApprove}
        onRetryResearch={onRetryResearch}
        onCancel={vi.fn()}
        onOpenSearchSettings={onOpenSearchSettings}
      />,
    )

    expect(screen.getByTestId('onboarding-grounding-blocked')).toHaveTextContent(
      /Create Subject blocked/i,
    )
    expect(screen.getByTestId('curriculum-read-sources')).toHaveTextContent(
      'Python implements iteration with the iterator protocol.',
    )
    expect(screen.getByText('Offered link')).toBeInTheDocument()
    expect(screen.getAllByText('Read', { selector: 'span' }).length).toBeGreaterThanOrEqual(1)

    const approveButton = screen.getByRole('button', { name: /approve & create subject/i })
    expect(approveButton).toBeDisabled()
    expect(onApprove).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: /retry research/i }))
    expect(onRetryResearch).toHaveBeenCalledTimes(1)
    expect(onRetryResearch).toHaveBeenCalledWith(
      expect.objectContaining({ id: 'python-prep' }),
      expect.arrayContaining([expect.objectContaining({ id: 'python-prep.core' })]),
      expect.arrayContaining([expect.objectContaining({ id: 'PY-DOCS' })]),
    )

    await user.click(screen.getByRole('button', { name: /open search settings/i }))
    expect(onOpenSearchSettings).toHaveBeenCalledTimes(1)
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

  it('runs AI Builder onboarding questions -> review edit -> approve -> calls onCreated', async () => {
    const user = userEvent.setup()
    const onCreated = vi.fn()
    let capturedApproveBody: unknown = null

    const createdSubject: SubjectResponse = {
      ...DEFAULT_SUBJECT,
      id: 'dist-sys',
      title: 'Distributed Systems',
    }

    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method ?? 'GET').toUpperCase()

      if (parsed.pathname === '/api/onboarding/stream' && method === 'POST') {
        return createChunkedSseResponse([
          sseEvent('interrupt', {
            interrupt_id: 'onb-q-1',
            thread_id: 'onb-thread-1',
            payload: {
              kind: 'curriculum_onboarding_questions',
              missing_fields: ['goal'],
              questions: [
                {
                  field: 'goal',
                  question: 'What is your Subject Goal?',
                },
              ],
              prompt: 'Learn distributed systems',
              collected: {},
            },
          }),
          sseEvent('done', {
            thread_id: 'onb-thread-1',
            interrupted: true,
            aborted: false,
            created_subject_id: null,
          }),
        ])
      }

      if (parsed.pathname === '/api/onboarding/resume' && method === 'POST') {
        const body = JSON.parse(String(init?.body ?? '{}')) as { value?: Record<string, unknown> }
        if (body.value && 'goal' in body.value) {
          return createChunkedSseResponse([
            sseEvent('interrupt', {
              interrupt_id: 'onb-rev-1',
              thread_id: 'onb-thread-1',
              payload: {
                kind: 'curriculum_onboarding_review',
                subject: {
                  id: 'dist-sys',
                  title: 'Distributed Systems',
                  description: 'Consensus and replication',
                  goal: { purpose: String(body.value.goal) },
                  cadence: { frequency: 'weekly', target_session_minutes: 45 },
                  milestones: [{ id: 'core', label: 'Core', description: 'Foundations' }],
                },
                topics: [
                  {
                    id: 'dist-sys.consensus',
                    title: 'Consensus',
                    description: 'Raft and Paxos',
                    subtopics: [
                      {
                        id: 'dist-sys.consensus.raft',
                        title: 'Raft',
                        outcomes: { o1: 'Explain leader election' },
                        prerequisites: [],
                        source_ids: ['raft-paper'],
                      },
                    ],
                  },
                ],
                sources: [
                  {
                    id: 'raft-paper',
                    title: 'In Search of an Understandable Consensus Algorithm',
                    url: 'https://raft.github.io/raft.pdf',
                  },
                ],
                search_errors: [],
                validation_errors: [],
              },
            }),
            sseEvent('done', {
              thread_id: 'onb-thread-1',
              interrupted: true,
              aborted: false,
              created_subject_id: null,
            }),
          ])
        }

        capturedApproveBody = body
        return createChunkedSseResponse([
          sseEvent('final', {
            thread_id: 'onb-thread-1',
            created_subject_id: 'dist-sys',
            cancelled: false,
            summary: 'Created Distributed Systems',
            subject: null,
            search_errors: [],
            validation_errors: [],
          }),
          sseEvent('done', {
            thread_id: 'onb-thread-1',
            interrupted: false,
            aborted: false,
            created_subject_id: 'dist-sys',
          }),
        ])
      }

      if (parsed.pathname === '/api/subjects/dist-sys' && method === 'GET') {
        return makeJsonResponse(createdSubject)
      }

      return makeJsonResponse({ detail: 'Not found' }, 404)
    })

    render(
      <SubjectCreatorModal
        open
        onOpenChange={() => {}}
        onCreated={onCreated}
      />,
    )

    await user.click(screen.getByRole('tab', { name: /ai builder/i }))
    await user.type(screen.getByLabelText('Curriculum prompt'), 'Learn distributed systems')
    await user.click(screen.getByRole('button', { name: /draft subject curriculum/i }))

    // Answer clarifying question
    const qInput = await screen.findByLabelText('What is your Subject Goal?')
    await user.type(qInput, 'Staff system design interviews')
    await user.click(screen.getByRole('button', { name: /continue to draft/i }))

    // Review draft, edit goal & topic title, then approve
    const reviewCard = await screen.findByTestId('curriculum-onboarding-review-card')
    const goalField = within(reviewCard).getByLabelText('Draft Subject Goal Purpose')
    await user.clear(goalField)
    await user.type(goalField, 'Pass staff interviews with depth')

    const topicField = within(reviewCard).getByLabelText('Topic title for dist-sys.consensus')
    await user.clear(topicField)
    await user.type(topicField, 'Consensus Algorithms')

    await user.click(within(reviewCard).getByRole('button', { name: /approve & create subject/i }))

    await waitFor(() => {
      expect(onCreated).toHaveBeenCalledWith(createdSubject)
    })
    expect(capturedApproveBody).toMatchObject({
      value: {
        decision: 'approve',
        subject: expect.objectContaining({
          goal: expect.objectContaining({ purpose: 'Pass staff interviews with depth' }),
        }),
        topics: [
          expect.objectContaining({
            id: 'dist-sys.consensus',
            title: 'Consensus Algorithms',
          }),
        ],
      },
    })
  })

  it('preserves edited AI Builder draft through grounding block and retries research before creation', async () => {
    const user = userEvent.setup()
    const onCreated = vi.fn()
    const onOpenSettings = vi.fn()
    const resumeBodies: Array<{ value: Record<string, unknown> }> = []
    let grounded = false

    const baseReviewPayload = {
      kind: 'curriculum_onboarding_review',
      subject: {
        id: 'python-prep',
        title: 'Python Prep',
        description: 'Core Python',
        goal: { purpose: 'Learn Python' },
        cadence: { frequency: 'weekly', target_session_minutes: 45 },
        milestones: [{ id: 'core', label: 'Core' }],
      },
      topics: [
        {
          id: 'python-prep.core',
          title: 'Core Language',
          subtopics: [
            {
              id: 'python-prep.core.iterators',
              title: 'Iterators',
              outcomes: { o1: 'Use iteration protocol' },
              prerequisites: [],
              source_ids: ['PY-DOCS'],
            },
          ],
        },
      ],
      sources: [
        {
          id: 'PY-DOCS',
          title: 'Python Docs',
          url: 'https://docs.python.org/3/',
          read: grounded,
        },
      ],
      read_sources: grounded
        ? [
            {
              source_id: 'PY-DOCS',
              title: 'Python Docs',
              url: 'https://docs.python.org/3/',
              kind: 'web_page',
              excerpt: 'Python implements iteration with the iterator protocol.',
            },
          ]
        : [],
      grounding_ready: grounded,
      search_errors: grounded
        ? []
        : [
            {
              code: 'missing_key',
              provider: 'tavily',
              status_code: null,
              message: 'No API key configured for search provider tavily.',
              settings_url: '#/settings/search',
            },
          ],
      validation_errors: [],
    }

    const createdSubject = {
      ...DEFAULT_SUBJECT,
      id: 'python-prep',
      title: 'Python Iterators',
    }

    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const parsed = new URL(rawUrl, 'http://localhost')
      const method = (init?.method ?? 'GET').toUpperCase()
      if (parsed.pathname === '/api/onboarding/stream' && method === 'POST') {
        return createChunkedSseResponse([
          sseEvent('interrupt', {
            interrupt_id: 'onb-ground-1',
            thread_id: 'onb-thread-1',
            payload: baseReviewPayload,
          }),
          sseEvent('done', {
            thread_id: 'onb-thread-1',
            interrupted: true,
            aborted: false,
            created_subject_id: null,
          }),
        ])
      }
      if (parsed.pathname === '/api/onboarding/resume' && method === 'POST') {
        const body = JSON.parse(String(init?.body ?? '{}')) as { value: Record<string, unknown> }
        resumeBodies.push(body)
        if (body.value.decision === 'retry_research') {
          grounded = true
          return createChunkedSseResponse([
            sseEvent('interrupt', {
              interrupt_id: 'onb-ground-2',
              thread_id: 'onb-thread-1',
              payload: {
                ...baseReviewPayload,
                subject: {
                  ...baseReviewPayload.subject,
                  title: String(
                    (body.value.subject as { title?: string } | undefined)?.title ?? 'Python Prep',
                  ),
                },
                sources: [{ ...baseReviewPayload.sources[0], read: true }],
                grounding_ready: true,
                search_errors: [],
                read_sources: [
                  {
                    source_id: 'PY-DOCS',
                    title: 'Python Docs',
                    url: 'https://docs.python.org/3/',
                    kind: 'web_page',
                    excerpt: 'Python implements iteration with the iterator protocol.',
                  },
                ],
              },
            }),
            sseEvent('done', {
              thread_id: 'onb-thread-1',
              interrupted: true,
              aborted: false,
              created_subject_id: null,
            }),
          ])
        }
        return createChunkedSseResponse([
          sseEvent('final', {
            thread_id: 'onb-thread-1',
            created_subject_id: 'python-prep',
            cancelled: false,
            summary: 'Created Python Iterators',
            subject: null,
            search_errors: [],
            validation_errors: [],
            grounding_ready: true,
            read_sources: [],
          }),
          sseEvent('done', {
            thread_id: 'onb-thread-1',
            interrupted: false,
            aborted: false,
            created_subject_id: 'python-prep',
          }),
        ])
      }
      if (parsed.pathname === '/api/subjects/python-prep' && method === 'GET') {
        return makeJsonResponse(createdSubject)
      }
      return makeJsonResponse({ detail: 'Not found' }, 404)
    })

    render(
      <SubjectCreatorModal
        open
        onOpenChange={() => {}}
        onCreated={onCreated}
        onOpenSettings={onOpenSettings}
      />,
    )

    await user.click(screen.getByRole('tab', { name: /ai builder/i }))
    await user.type(screen.getByLabelText('Curriculum prompt'), 'Python iterators')
    await user.click(screen.getByRole('button', { name: /draft subject curriculum/i }))

    const reviewCard = await screen.findByTestId('curriculum-onboarding-review-card')
    const titleInput = within(reviewCard).getByLabelText('Draft Subject Title')
    await user.clear(titleInput)
    await user.type(titleInput, 'Python Iterators')
    expect(within(reviewCard).getByRole('button', { name: /approve & create subject/i })).toBeDisabled()

    await user.click(within(reviewCard).getByRole('button', { name: /retry research/i }))
    await waitFor(() => expect(resumeBodies).toHaveLength(1))
    expect(resumeBodies[0].value).toMatchObject({
      decision: 'retry_research',
      subject: expect.objectContaining({ title: 'Python Iterators' }),
    })

    const secondReview = await screen.findByTestId('curriculum-onboarding-review-card')
    expect(within(secondReview).getByTestId('curriculum-read-sources')).toHaveTextContent(
      'iterator protocol',
    )
    await user.click(within(secondReview).getByRole('button', { name: /approve & create subject/i }))

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith(createdSubject))
    expect(resumeBodies[1].value).toMatchObject({ decision: 'approve' })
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
              detail: 'Cannot start learn session: missing active Knowledge Pack.',
              error: {
                code: 'pack_missing',
                message: 'Cannot start learn session: missing active Knowledge Pack.',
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

  it('CurriculumOnboardingReviewCard supports editing IDs, adding/removing Topics/Subtopics/Sources, and blocks unsafe href', async () => {
    const user = userEvent.setup()
    const onApprove = vi.fn()
    render(
      <CurriculumOnboardingReviewCard
        payload={{
          kind: 'curriculum_onboarding_review',
          subject: { id: 'os', title: 'OS', goal: { purpose: 'Learn OS' } },
          topics: [
            {
              id: 'os.procs',
              title: 'Processes',
              subtopics: [{ id: 'os.procs.threads', title: 'Threads', tier: 'core' }],
            },
          ],
          sources: [{ id: 'S1', title: 'Unsafe', url: 'javascript:alert(1)' }],
          search_errors: [],
          validation_errors: [],
        }}
        onApprove={onApprove}
        onCancel={vi.fn()}
      />,
    )

    expect(screen.queryAllByRole('link')).toHaveLength(0)

    const topicIdInput = screen.getByLabelText('Topic ID 1')
    await user.clear(topicIdInput)
    await user.type(topicIdInput, 'os.processes')
    await user.click(screen.getByRole('button', { name: /add subtopic/i }))
    await user.click(screen.getByRole('button', { name: /add topic/i }))
    await user.click(screen.getByRole('button', { name: /add source/i }))
    await user.click(screen.getByRole('button', { name: /approve & create subject/i }))

    expect(onApprove).toHaveBeenCalledTimes(1)
    const [, savedTopics, savedSources] = onApprove.mock.calls[0]
    expect(savedTopics).toHaveLength(2)
    expect(savedTopics[0].id).toBe('os.processes')
    expect(savedTopics[0].subtopics).toHaveLength(2)
    expect(savedSources).toHaveLength(2)
  })
})
