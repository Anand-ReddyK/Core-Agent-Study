import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import type { SessionResponse } from '../api/types'
import { SessionChatView } from '../components/SessionChatView'
import {
  createControlledSseResponse,
  installRuntimeMockFetch,
  sseEvent,
} from './mockRuntimeApi'

const SESSION: SessionResponse = {
  id: 'research-stage-session',
  subject_id: 'networking',
  mode: 'research',
  targets: ['networking.transport'],
  status: 'active',
  is_running: false,
  active_stage: null,
  provider_id: 'openai',
  model_id: 'gpt-4o-mini',
  thread_id: 'research-stage-session',
  started_at: '2026-12-22T12:00:00Z',
  ended_at: null,
  closed_at: null,
  active_seconds: 0,
  wall_seconds: 0,
  summary: null,
  created_at: '2026-12-22T12:00:00Z',
  updated_at: '2026-12-22T12:00:00Z',
  turn_count: 1,
}

const SEARCH_ERRORS = [
  {
    code: 'auth_error',
    provider: 'tavily',
    status_code: 401,
    message: 'Invalid Tavily API key provided.',
    settings_url: '#/settings/search',
  },
]

const COVERAGE = {
  stop_reason: 'candidate_exhausted',
  missing_target_ids: ['networking.transport.tcp'],
  passages_by_target: { 'networking.transport.tcp': ['passage-1'] },
}

const DEFECTS = [
  {
    subtopic_id: 'networking.transport.tcp',
    claim_id: 'claim-1',
    code: 'unsupported',
    message: 'The cited passage does not support <img src=x onerror="alert(1)"> this claim.',
  },
  {
    subtopic_id: 'networking.transport.tcp',
    claim_id: 'claim-1',
    code: 'locator_mismatch',
    message: 'A locator does not identify the cited read location.',
  },
  {
    subtopic_id: 'networking.transport.udp',
    claim_id: null,
    code: 'missing_coverage',
    message: 'No supported claim covers this required target.',
  },
]

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('shows failed search errors with a Settings action and evidence coverage gaps from a live Research stream', async () => {
  const server = installRuntimeMockFetch()
  server.baseState.sessions = [SESSION]
  const wire = createControlledSseResponse(undefined)
  server.runtime.onChatStream = () => wire.response
  const onOpenSettings = vi.fn()
  vi.stubGlobal('fetch', vi.fn(server.fetchMock))
  const user = userEvent.setup()

  render(<SessionChatView session={SESSION} onOpenSettings={onOpenSettings} />)
  await user.type(screen.getByRole('textbox', { name: 'Chat message' }), 'Research transport protocols{Enter}')

  wire.push(
    sseEvent('stage', {
      stage: 'gather_sources',
      label: 'Gathering Sources',
      status: 'done',
      detail: 'Loaded 0 candidate(s); captured 1 distinct passage(s) overall.',
      timestamp: '2026-12-22T12:00:02Z',
      turn_id: 'turn-live',
      details: {
        search_errors: SEARCH_ERRORS,
        evidence_coverage: COVERAGE,
      },
    }),
  )

  const banner = await screen.findByTestId('search-error-banner')
  expect(banner).toHaveTextContent('auth_error')
  expect(banner).toHaveTextContent('tavily')
  expect(banner).toHaveTextContent('Invalid Tavily API key provided.')
  expect(screen.getByTestId('stage-evidence-coverage')).toHaveTextContent(
    'No more source candidates were available.',
  )
  expect(screen.getByTestId('stage-evidence-coverage')).toHaveTextContent('networking.transport.tcp')

  await user.click(within(banner).getByRole('button', { name: /open search settings/i }))
  expect(onOpenSettings).toHaveBeenCalledWith('search')
  wire.close()
})

it('shows grouped audit defects and repair stop details safely in live and historical Research stages', async () => {
  const server = installRuntimeMockFetch()
  server.baseState.sessions = [SESSION]
  const wire = createControlledSseResponse(undefined)
  server.runtime.onChatStream = () => wire.response
  vi.stubGlobal('fetch', vi.fn(server.fetchMock))
  const user = userEvent.setup()

  render(<SessionChatView session={SESSION} />)
  await user.type(screen.getByRole('textbox', { name: 'Chat message' }), 'Research transport protocols{Enter}')

  const auditEvent = {
    stage: 'audit_evidence',
    label: 'Auditing Evidence',
    status: 'done',
    detail: '3 evidence or coverage issue(s).',
    timestamp: '2026-12-22T12:00:05Z',
    turn_id: 'turn-live',
    details: {
      defects: DEFECTS,
      repair_attempts: 1,
      stop_reason: 'repair_limit',
    },
  }
  wire.push(sseEvent('stage', auditEvent))

  const defects = await screen.findByTestId('stage-evidence-defects')
  expect(defects).toHaveTextContent('Repair attempts: 1')
  expect(defects).toHaveTextContent('The evidence repair limit was reached.')
  expect(defects).toHaveTextContent('networking.transport.tcp · claim-1')
  expect(defects).toHaveTextContent('unsupported')
  expect(defects).toHaveTextContent('locator_mismatch')
  expect(defects).toHaveTextContent('networking.transport.udp')
  expect(defects).toHaveTextContent('missing_coverage')
  expect(defects).toHaveTextContent(
    'The cited passage does not support <img src=x onerror="alert(1)"> this claim.',
  )
  expect(screen.queryByRole('img')).not.toBeInTheDocument()

  wire.push(
    sseEvent('final', {
      turn: {
        id: 'turn-live',
        session_id: SESSION.id,
        role: 'assistant',
        content: 'No Knowledge Packs were saved.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: { stages: [auditEvent] },
        position: 1,
        created_at: '2026-12-22T12:00:06Z',
      },
      provider_id: 'openai',
      model_id: 'gpt-4o-mini',
      thread_id: SESSION.id,
    }),
  )
  wire.push(
    sseEvent('done', {
      session_id: SESSION.id,
      thread_id: SESSION.id,
      interrupted: false,
      aborted: false,
    }),
  )
  wire.close()

  await screen.findByText('No Knowledge Packs were saved.')
  const history = await screen.findByTestId('agent-steps-history')
  await user.click(within(history).getByText(/Worked/i))
  expect(within(history).getByTestId('stage-evidence-defects')).toHaveTextContent(
    'The evidence repair limit was reached.',
  )
  expect(within(history).getByText('networking.transport.tcp · claim-1')).toBeInTheDocument()
})

it('ignores malformed stage details without breaking the visible stage summary', async () => {
  const server = installRuntimeMockFetch()
  server.baseState.sessions = [SESSION]
  server.runtime.turnsBySession[SESSION.id] = [
    {
      id: 'turn-malformed',
      session_id: SESSION.id,
      role: 'assistant',
      content: 'Research stopped.',
      thinking: null,
      tool_calls: [],
      provider_id: 'openai',
      model_id: 'gpt-4o-mini',
      metadata: {
        stages: [
          {
            stage: 'gather_sources',
            label: 'Gathering Sources',
            status: 'done',
            detail: 'No sources were read.',
            timestamp: '2026-12-22T12:00:02Z',
            details: {
              search_errors: 'not-an-array',
              evidence_coverage: null,
              defects: [null, { code: 7 }, { code: 'bad_shape' }],
              repair_attempts: 'many',
              stop_reason: { unexpected: true },
            },
          },
        ],
      },
      position: 1,
      created_at: '2026-12-22T12:00:06Z',
    },
  ]
  vi.stubGlobal('fetch', vi.fn(server.fetchMock))
  const user = userEvent.setup()

  render(<SessionChatView session={SESSION} />)
  const history = await screen.findByTestId('agent-steps-history')
  await user.click(within(history).getByText(/Worked/i))
  expect(within(history).getByText('No sources were read.')).toBeInTheDocument()
  expect(within(history).queryByTestId('search-error-banner')).not.toBeInTheDocument()
  await waitFor(() => expect(within(history).getByTestId('stage-evidence-defects')).toBeInTheDocument())
  expect(within(history).getByTestId('stage-evidence-defects')).toHaveTextContent('bad_shape')
})
