import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import type {
  OpeningPromptResponse,
  SessionUsageResponse,
  UsageAggregate,
} from '../api/runtimeTypes'
import type { SessionResponse, SubjectResponse } from '../api/types'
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
    topic_count: 0,
    subtopic_count: 0,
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

const SYSTEM_PROMPT = [
  'You are the `learn` interactive teaching agent for the Subject **Computer Networks**.',
  'Subject Goal: Master transport protocols (urgency=high, target_depth=deep)',
  'Mastery Milestones:',
  '- Interview Ready: Explain TCP reliability independently',
  '',
  '## Teaching Rules',
  '- Ground every claim strictly in the active **Knowledge Pack**.',
  '',
  '## Frozen Session Context',
  '### Subject: Computer Networks (cn)',
  '### Target Subtopic: TCP Reliability (cn.transport.tcp)',
  '#### Active Knowledge Pack: pk-tcp',
  '- [c1] TCP uses sequence numbers and acknowledgements.',
].join('\n')

const OPENING_PROMPT: OpeningPromptResponse = {
  session_id: 'sess-inspect',
  captured: true,
  captured_at: '2026-12-22T12:00:01Z',
  provider_id: 'openai',
  model_id: 'gpt-4o-mini',
  messages: [{ role: 'system', content: SYSTEM_PROMPT }],
  raw_text: SYSTEM_PROMPT,
  sections: [
    {
      id: 'frozen-session-prefix',
      title: 'Frozen Session Prefix',
      content: SYSTEM_PROMPT,
    },
    {
      id: 'tail-corrections',
      title: 'Tail Corrections',
      content: 'No corrective pointers applied.',
    },
    {
      id: 'tool-schemas',
      title: 'Tool Schemas',
      content: JSON.stringify([{ name: 'save_teaching_anchor' }, { name: 'record_assessment' }]),
    },
    {
      id: 'transcript',
      title: 'Transcript',
      content: 'No transcript at session open.',
    },
  ],
}

function makeSession(overrides: Partial<SessionResponse> = {}): SessionResponse {
  return {
    id: 'sess-inspect',
    subject_id: 'cn',
    mode: 'learn',
    targets: ['cn.transport.tcp'],
    status: 'closed',
    is_running: false,
    active_stage: null,
    provider_id: 'openai',
    model_id: 'gpt-4o-mini',
    thread_id: 'sess-inspect',
    started_at: '2026-12-22T12:00:00Z',
    ended_at: '2026-12-22T12:10:00Z',
    closed_at: '2026-12-22T12:10:00Z',
    active_seconds: 600,
    wall_seconds: 600,
    summary: 'Covered TCP reliability.',
    turn_count: 2,
    created_at: '2026-12-22T12:00:00Z',
    updated_at: '2026-12-22T12:10:00Z',
    ...overrides,
  }
}

function agg(overrides: Partial<UsageAggregate> = {}): UsageAggregate {
  return {
    call_count: 1,
    input_tokens: null,
    output_tokens: null,
    cached_input_tokens: null,
    total_tokens: null,
    input_complete: false,
    output_complete: false,
    cached_input_complete: false,
    total_complete: false,
    cache_read_percent: null,
    ...overrides,
  }
}

const FOREGROUND = agg({
  call_count: 1,
  input_tokens: 300,
  output_tokens: 60,
  cached_input_tokens: 0,
  total_tokens: 360,
  input_complete: true,
  output_complete: true,
  cached_input_complete: true,
  total_complete: true,
  cache_read_percent: 0,
})

const VERIFIER = agg({
  call_count: 1,
  input_tokens: 150,
  output_tokens: 30,
  cached_input_tokens: null,
  total_tokens: 180,
  input_complete: true,
  output_complete: true,
  cached_input_complete: false,
  total_complete: true,
  cache_read_percent: null,
})

const SUMMARY_MISSING = agg({
  call_count: 1,
})

const USAGE: SessionUsageResponse = {
  session_id: 'sess-inspect',
  calls: [
    {
      ...FOREGROUND,
      id: 1,
      session_id: 'sess-inspect',
      turn_id: 'turn-a-1',
      provider_id: 'openai',
      model_id: 'gpt-4o-mini',
      role: 'tutor',
      kind: 'foreground',
      created_at: '2026-12-22T12:00:05Z',
    },
    {
      ...VERIFIER,
      id: 2,
      session_id: 'sess-inspect',
      turn_id: null,
      provider_id: 'openai',
      model_id: 'gpt-4o-mini',
      role: 'verifier',
      kind: 'background',
      created_at: '2026-12-22T12:00:06Z',
    },
    {
      ...SUMMARY_MISSING,
      id: 3,
      session_id: 'sess-inspect',
      turn_id: null,
      provider_id: 'anthropic',
      model_id: 'claude-sonnet-4-5',
      role: 'summary',
      kind: 'background',
      created_at: '2026-12-22T12:10:00Z',
    },
  ],
  groups: [
    {
      provider_id: 'openai',
      model_id: 'gpt-4o-mini',
      role: 'tutor',
      kind: 'foreground',
      ...FOREGROUND,
    },
    {
      provider_id: 'openai',
      model_id: 'gpt-4o-mini',
      role: 'verifier',
      kind: 'background',
      ...VERIFIER,
    },
    {
      provider_id: 'anthropic',
      model_id: 'claude-sonnet-4-5',
      role: 'summary',
      kind: 'background',
      ...SUMMARY_MISSING,
    },
  ],
  totals: agg({
    call_count: 3,
    input_tokens: 450,
    output_tokens: 90,
    cached_input_tokens: 0,
    total_tokens: 540,
    input_complete: false,
    output_complete: false,
    cached_input_complete: false,
    total_complete: false,
    cache_read_percent: null,
  }),
  by_kind: {
    foreground: FOREGROUND,
    background: agg({
      call_count: 2,
      input_tokens: 150,
      output_tokens: 30,
      input_complete: false,
      output_complete: false,
      total_complete: false,
    }),
  },
}

describe('Debug Mode prompt inspector and session usage charts', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    window.location.hash = '#/'
  })

  it('persists opt-in prompt capture and exposes exact raw/rendered prompts, usage charts, and verifier diagnostics across reopens', async () => {
    const controller = installRuntimeMockFetch()
    controller.baseState.subjects = [SUBJECT]
    controller.baseState.curriculum['cn'] = { subject_id: 'cn', topics: [] }
    controller.baseState.notes['cn'] = []
    controller.baseState.sources['cn'] = []
    controller.baseState.glossaries['cn'] = {
      subject_id: 'cn',
      schema_version: 1,
      updated_at: null,
      terms: [],
    }
    const session = makeSession()
    controller.baseState.sessions = [session]
    controller.runtime.turnsBySession[session.id] = [
      {
        id: 'turn-u-1',
        session_id: session.id,
        role: 'user',
        content: 'Explain TCP reliability.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {},
        position: 0,
        created_at: '2026-12-22T12:00:00Z',
      },
      {
        id: 'turn-a-1',
        session_id: session.id,
        role: 'assistant',
        content: 'TCP acknowledges and retransmits lost segments.',
        thinking: null,
        tool_calls: [],
        provider_id: 'openai',
        model_id: 'gpt-4o-mini',
        metadata: {
          verification: {
            status: 'verified',
            note: 'Sequence-number explanation matches the active Knowledge Pack.',
            claim_id: 'c1',
            source_ids: ['src-pg-docs'],
          },
        },
        position: 1,
        created_at: '2026-12-22T12:00:06Z',
      },
    ]
    controller.runtime.openingPromptBySession = { [session.id]: OPENING_PROMPT }
    controller.runtime.usageBySession = { [session.id]: USAGE }
    vi.stubGlobal('fetch', vi.fn(controller.fetchMock))

    // Capture is currently off, yet a historical snapshot and usage/verifier data persist.
    controller.runtime.diagnostics = {
      debug_mode: false,
      prompt_capture_enabled: false,
      updated_at: '2026-12-22T12:15:00Z',
    }

    const user = userEvent.setup()
    window.location.hash = `#/subjects/cn/live/${session.id}`
    const firstRender = render(<App />)
    await screen.findByTestId('live-study-workspace')
    expect(
      screen.queryByRole('button', { name: /open session inspector/i }),
    ).not.toBeInTheDocument()

    const debugToggle = screen.getByRole('button', { name: 'Debug Mode' })
    expect(debugToggle).toHaveAttribute('aria-pressed', 'false')
    await user.click(debugToggle)
    await waitFor(() => {
      expect(controller.runtime.diagnostics.debug_mode).toBe(true)
    })
    expect(screen.getByRole('button', { name: 'Debug Mode' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    const debugPut = controller.calls.find(
      (call) =>
        call.method === 'PUT' && call.url === '/api/settings/diagnostics',
    )
    expect(debugPut?.body).toEqual({ debug_mode: true })

    const inspectorButton = await screen.findByRole('button', {
      name: `Open session inspector for ${session.id}`,
    })
    await user.click(inspectorButton)
    const inspector = await screen.findByTestId('session-inspector')
    expect(within(inspector).getByText('Session Inspector')).toBeInTheDocument()

    // Rendered view shows cache-inspectable sections separately.
    const frozenPrefix = await within(inspector).findByTestId(
      'opening-prompt-section-frozen-session-prefix',
    )
    expect(frozenPrefix).toHaveTextContent(
      'Ground every claim strictly in the active **Knowledge Pack**.',
    )
    expect(frozenPrefix).toHaveTextContent('Mastery Milestones')
    expect(frozenPrefix).toHaveTextContent('Target Subtopic: TCP Reliability (cn.transport.tcp)')
    expect(
      within(inspector).getByTestId('opening-prompt-section-tail-corrections'),
    ).toHaveTextContent('No corrective pointers applied.')
    expect(
      within(inspector).getByTestId('opening-prompt-section-tool-schemas'),
    ).toHaveTextContent('save_teaching_anchor')
    expect(
      within(inspector).getByTestId('opening-prompt-section-transcript'),
    ).toHaveTextContent('No transcript at session open.')
    expect(within(inspector).getByText('openai')).toBeInTheDocument()
    expect(within(inspector).getByText('gpt-4o-mini')).toBeInTheDocument()

    // Raw view matches the exact captured opening request.
    await user.click(within(inspector).getByRole('button', { name: 'Raw request' }))
    expect(within(inspector).getByTestId('opening-prompt-raw-view').textContent).toBe(
      SYSTEM_PROMPT,
    )
    await user.click(
      within(inspector).getByRole('button', { name: 'Rendered sections' }),
    )

    // Prompt capture is opt-in and persisted through the diagnostics API.
    const captureCheckbox = within(inspector).getByRole('checkbox', {
      name: 'Capture opening Learn prompt',
    })
    expect(captureCheckbox).not.toBeChecked()
    await user.click(captureCheckbox)
    await waitFor(() => {
      expect(captureCheckbox).toBeChecked()
      expect(controller.runtime.diagnostics.prompt_capture_enabled).toBe(true)
    })
    const capturePut = controller.calls.find(
      (call) =>
        call.method === 'PUT' &&
        call.url === '/api/settings/diagnostics' &&
        (call.body as { prompt_capture_enabled?: boolean }).prompt_capture_enabled === true,
    )
    expect(capturePut?.body).toEqual({ prompt_capture_enabled: true })
    expect(
      within(inspector).getByTestId('opening-prompt-section-frozen-session-prefix'),
    ).toBeInTheDocument()

    // Usage charts split foreground/background, provider, model, and role.
    await user.click(within(inspector).getByRole('tab', { name: 'Usage' }))
    const summary = await within(inspector).findByTestId('usage-summary')
    expect(within(summary).getByTestId('usage-metric-calls')).toHaveTextContent('3')
    const summaryInput = within(summary).getByTestId('usage-metric-input')
    expect(summaryInput).toHaveAttribute('data-missing', 'true')
    expect(summaryInput).toHaveTextContent('—')

    const workSplit = within(inspector).getByTestId('usage-chart-work-split')
    const workRows = within(workSplit).getAllByTestId('usage-chart-row')
    expect(workRows).toHaveLength(2)
    expect(workRows[0]).toHaveTextContent('Tutor · Foreground')
    expect(workRows[0]).toHaveTextContent('Cached 0')
    expect(workRows[0]).toHaveTextContent('Cache hit 0%')
    expect(workRows[0]).toHaveAttribute('data-missing', 'false')
    expect(workRows[1]).toHaveTextContent('Background work')
    expect(workRows[1]).toHaveAttribute('data-missing', 'true')
    expect(within(workRows[1]).getByTestId('usage-bar-missing')).toBeInTheDocument()
    expect(within(workRows[1]).getByTestId('usage-missing-label')).toHaveTextContent(
      'Not reported',
    )
    expect(within(workRows[1]).queryByTestId('usage-zero-label')).not.toBeInTheDocument()

    const providers = within(inspector).getByTestId('usage-chart-providers')
    const providerRows = within(providers).getAllByTestId('usage-chart-row')
    expect(providerRows.map((row) => row.textContent)).toEqual(
      expect.arrayContaining([
        expect.stringContaining('openai'),
        expect.stringContaining('anthropic'),
      ]),
    )
    const openaiRow = providerRows.find((row) => row.textContent?.includes('openai'))!
    const anthropicRow = providerRows.find((row) => row.textContent?.includes('anthropic'))!
    expect(openaiRow).toHaveAttribute('data-missing', 'false')
    expect(openaiRow).toHaveTextContent('Cached —')
    expect(anthropicRow).toHaveAttribute('data-missing', 'true')
    expect(within(anthropicRow).getByTestId('usage-missing-label')).toBeInTheDocument()

    const models = within(inspector).getByTestId('usage-chart-models')
    const modelRows = within(models).getAllByTestId('usage-chart-row')
    expect(modelRows.some((row) => row.textContent?.includes('gpt-4o-mini'))).toBe(true)
    expect(modelRows.some((row) => row.textContent?.includes('claude-sonnet-4-5'))).toBe(true)

    const roles = within(inspector).getByTestId('usage-chart-roles')
    expect(within(roles).getByText('Tutor · Foreground')).toBeInTheDocument()
    expect(within(roles).getByText('Verifier · Background')).toBeInTheDocument()
    expect(within(roles).getByText('Summary · Background')).toBeInTheDocument()

    // Verifier diagnostics are persisted on turns independently of prompt capture.
    await user.click(within(inspector).getByRole('tab', { name: /Verifier/ }))
    const verifierCard = await within(inspector).findByTestId('verifier-diagnostic')
    expect(verifierCard).toHaveTextContent('Verified')
    expect(verifierCard).toHaveTextContent(
      'Sequence-number explanation matches the active Knowledge Pack.',
    )
    expect(verifierCard).toHaveTextContent('c1')
    expect(verifierCard).toHaveTextContent('src-pg-docs')

    await user.click(
      within(inspector).getByRole('button', { name: 'Close session inspector' }),
    )
    await waitFor(() => {
      expect(screen.queryByTestId('session-inspector')).not.toBeInTheDocument()
    })

    // Reopen the saved session: Debug Mode, opt-in capture, prompt, usage, and verifier data persist.
    firstRender.unmount()
    render(<App />)
    expect(await screen.findByTestId('live-study-workspace')).toBeInTheDocument()
    const persistedDebugToggle = await screen.findByRole('button', { name: 'Debug Mode' })
    await waitFor(() =>
      expect(persistedDebugToggle).toHaveAttribute('aria-pressed', 'true'),
    )
    await user.click(
      await screen.findByRole('button', {
        name: `Open session inspector for ${session.id}`,
      }),
    )
    const reopened = await screen.findByTestId('session-inspector')
    expect(
      within(reopened).getByRole('checkbox', { name: 'Capture opening Learn prompt' }),
    ).toBeChecked()
    expect(
      await within(reopened).findByTestId('opening-prompt-section-frozen-session-prefix'),
    ).toHaveTextContent('Knowledge Pack: pk-tcp')
    await user.click(within(reopened).getByRole('tab', { name: 'Usage' }))
    expect(
      await within(reopened).findByTestId('usage-chart-providers'),
    ).toHaveTextContent('anthropic')
    await user.click(within(reopened).getByRole('tab', { name: /Verifier/ }))
    expect(await within(reopened).findByTestId('verifier-diagnostic')).toHaveTextContent(
      'Verified',
    )

    // Turning capture off preserves the existing snapshot and diagnostics.
    await user.click(within(reopened).getByRole('tab', { name: 'Opening Prompt' }))
    const reopenedCapture = within(reopened).getByRole('checkbox', {
      name: 'Capture opening Learn prompt',
    })
    await user.click(reopenedCapture)
    await waitFor(() => {
      expect(reopenedCapture).not.toBeChecked()
      expect(controller.runtime.diagnostics.prompt_capture_enabled).toBe(false)
    })
    expect(
      within(reopened).getByTestId('opening-prompt-section-frozen-session-prefix'),
    ).toBeInTheDocument()
    expect(
      within(reopened).getByTestId('opening-prompt-section-tail-corrections'),
    ).toBeInTheDocument()
    expect(
      within(reopened).getByTestId('opening-prompt-section-tool-schemas'),
    ).toBeInTheDocument()
    expect(
      within(reopened).getByTestId('opening-prompt-section-transcript'),
    ).toBeInTheDocument()
  })

  it('renders the latest Learn request sections alongside the preserved opening snapshot', async () => {
    const controller = installRuntimeMockFetch()
    controller.baseState.subjects = [SUBJECT]
    controller.baseState.curriculum['cn'] = { subject_id: 'cn', topics: [] }
    controller.baseState.notes['cn'] = []
    controller.baseState.sources['cn'] = []
    controller.baseState.glossaries['cn'] = {
      subject_id: 'cn',
      schema_version: 1,
      updated_at: null,
      terms: [],
    }
    const session = makeSession({ status: 'active', closed_at: null })
    controller.baseState.sessions = [session]
    controller.runtime.turnsBySession[session.id] = []
    controller.runtime.diagnostics = {
      debug_mode: true,
      prompt_capture_enabled: true,
      updated_at: '2026-12-22T12:15:00Z',
    }
    controller.runtime.openingPromptBySession = {
      [session.id]: {
        ...OPENING_PROMPT,
        latest: {
          captured: true,
          captured_at: '2026-12-22T12:05:00Z',
          provider_id: 'openai',
          model_id: 'gpt-4o-mini',
          messages: [
            { role: 'system', content: SYSTEM_PROMPT },
            { role: 'user', content: 'Explain TCP reliability.' },
          ],
          raw_text: `${SYSTEM_PROMPT}\n\nuser:\nExplain TCP reliability.`,
          sections: [
            {
              id: 'frozen-session-prefix',
              title: 'Frozen Session Prefix',
              content: SYSTEM_PROMPT,
            },
            {
              id: 'tail-corrections',
              title: 'Tail Corrections',
              content: 'LATEST_TAIL_CORRECTION_MARKER',
            },
            {
              id: 'tool-schemas',
              title: 'Tool Schemas',
              content: JSON.stringify([{ name: 'save_teaching_anchor' }]),
            },
            {
              id: 'transcript',
              title: 'Transcript',
              content: 'LATEST_TRANSCRIPT_MARKER',
            },
          ],
        },
      },
    }
    vi.stubGlobal('fetch', vi.fn(controller.fetchMock))

    const user = userEvent.setup()
    window.location.hash = `#/subjects/cn/live/${session.id}`
    render(<App />)
    await screen.findByTestId('live-study-workspace')
    await user.click(
      await screen.findByRole('button', {
        name: `Open session inspector for ${session.id}`,
      }),
    )
    const inspector = await screen.findByTestId('session-inspector')

    expect(
      await within(inspector).findByTestId('opening-prompt-section-tail-corrections'),
    ).toHaveTextContent('No corrective pointers applied.')
    expect(
      within(inspector).getByTestId('opening-prompt-section-transcript'),
    ).toHaveTextContent('No transcript at session open.')
    expect(
      within(inspector).getByTestId('latest-prompt-section-tail-corrections'),
    ).toHaveTextContent('LATEST_TAIL_CORRECTION_MARKER')
    expect(
      within(inspector).getByTestId('latest-prompt-section-transcript'),
    ).toHaveTextContent('LATEST_TRANSCRIPT_MARKER')
    expect(
      within(inspector).getByTestId('latest-prompt-section-frozen-session-prefix'),
    ).toHaveTextContent('Mastery Milestones')
  })

  it('shows Revise opening and latest sections with redacted transient tail', async () => {
    const controller = installRuntimeMockFetch()
    controller.baseState.subjects = [SUBJECT]
    controller.baseState.curriculum['cn'] = { subject_id: 'cn', topics: [] }
    controller.baseState.notes['cn'] = []
    controller.baseState.sources['cn'] = []
    controller.baseState.glossaries['cn'] = {
      subject_id: 'cn',
      schema_version: 1,
      updated_at: null,
      terms: [],
    }
    const session = makeSession({
      id: 'sess-revise-inspect',
      mode: 'revise',
      status: 'active',
      closed_at: null,
    })
    controller.baseState.sessions = [session]
    controller.runtime.turnsBySession[session.id] = []
    controller.runtime.diagnostics = {
      debug_mode: true,
      prompt_capture_enabled: true,
      updated_at: '2026-12-22T12:15:00Z',
    }
    controller.runtime.openingPromptBySession = {
      [session.id]: {
        ...OPENING_PROMPT,
        session_id: session.id,
        raw_text: 'REVISE_FROZEN_PREFIX [REDACTED]',
        messages: [{ role: 'system', content: 'REVISE_FROZEN_PREFIX [REDACTED]' }],
        sections: [
          {
            id: 'frozen-session-prefix',
            title: 'Frozen Session Prefix',
            content: 'REVISE_FROZEN_PREFIX [REDACTED]\n## Revision Rules',
          },
          {
            id: 'tail-corrections',
            title: 'Tail Corrections',
            content: 'No corrective pointers applied.',
          },
          {
            id: 'tool-schemas',
            title: 'Tool Schemas',
            content: JSON.stringify([{ name: 'record_assessment' }]),
          },
          {
            id: 'transcript',
            title: 'Transcript',
            content: '[user] First revise question.',
          },
        ],
        latest: {
          captured: true,
          captured_at: '2026-12-22T12:05:00Z',
          provider_id: 'openai',
          model_id: 'gpt-4o-mini',
          messages: [
            { role: 'system', content: 'REVISE_FROZEN_PREFIX [REDACTED]' },
            { role: 'user', content: 'Second revise question [REDACTED].' },
          ],
          raw_text: 'REVISE_FROZEN_PREFIX [REDACTED]',
          sections: [
            {
              id: 'frozen-session-prefix',
              title: 'Frozen Session Prefix',
              content: 'REVISE_FROZEN_PREFIX [REDACTED]\n## Revision Rules',
            },
            {
              id: 'tail-corrections',
              title: 'Tail Corrections',
              content:
                'Source-Material Corrections From Previous Reply\n- [correction_needed] REVISE_TRANSIENT_TAIL_MARKER [REDACTED]',
            },
            {
              id: 'tool-schemas',
              title: 'Tool Schemas',
              content: JSON.stringify([{ name: 'record_assessment' }]),
            },
            {
              id: 'transcript',
              title: 'Transcript',
              content:
                '[user] First revise question.\n\n[assistant] Grounded revision reply.\n\n[user] Second revise question [REDACTED].',
            },
          ],
        },
      },
    }
    vi.stubGlobal('fetch', vi.fn(controller.fetchMock))

    const user = userEvent.setup()
    window.location.hash = `#/subjects/cn/live/${session.id}`
    render(<App />)
    await screen.findByTestId('live-study-workspace')
    await user.click(
      await screen.findByRole('button', {
        name: `Open session inspector for ${session.id}`,
      }),
    )
    const inspector = await screen.findByTestId('session-inspector')

    expect(
      within(inspector).getByRole('checkbox', { name: 'Capture opening Revise prompt' }),
    ).toBeChecked()
    expect(await within(inspector).findByText('Latest Revise request')).toBeInTheDocument()
    expect(
      within(inspector).getByTestId('opening-prompt-section-frozen-session-prefix'),
    ).toHaveTextContent('REVISE_FROZEN_PREFIX [REDACTED]')
    expect(
      within(inspector).getByTestId('opening-prompt-section-transcript'),
    ).toHaveTextContent('First revise question.')
    expect(
      within(inspector).getByTestId('latest-prompt-section-tail-corrections'),
    ).toHaveTextContent('REVISE_TRANSIENT_TAIL_MARKER [REDACTED]')
    const latestTranscript = within(inspector).getByTestId(
      'latest-prompt-section-transcript',
    )
    expect(latestTranscript).toHaveTextContent('Second revise question [REDACTED].')
    expect(latestTranscript).not.toHaveTextContent('REVISE_TRANSIENT_TAIL_MARKER')
    expect(
      within(inspector).getByTestId('latest-prompt-section-frozen-session-prefix'),
    ).toHaveTextContent('## Revision Rules')
  })

  it('marks non-Learn/Revise sessions ineligible for opening prompt capture', async () => {
    const controller = installRuntimeMockFetch()
    controller.baseState.subjects = [SUBJECT]
    controller.baseState.curriculum['cn'] = { subject_id: 'cn', topics: [] }
    controller.baseState.notes['cn'] = []
    controller.baseState.sources['cn'] = []
    controller.baseState.glossaries['cn'] = {
      subject_id: 'cn',
      schema_version: 1,
      updated_at: null,
      terms: [],
    }
    const session = makeSession({
      id: 'sess-interview-inspect',
      mode: 'interview',
      status: 'active',
      closed_at: null,
    })
    controller.baseState.sessions = [session]
    controller.runtime.turnsBySession[session.id] = []
    controller.runtime.diagnostics = {
      debug_mode: true,
      prompt_capture_enabled: false,
      updated_at: '2026-12-22T12:15:00Z',
    }
    vi.stubGlobal('fetch', vi.fn(controller.fetchMock))

    const user = userEvent.setup()
    window.location.hash = `#/subjects/cn/live/${session.id}`
    render(<App />)
    await screen.findByTestId('live-study-workspace')
    await user.click(
      await screen.findByRole('button', {
        name: `Open session inspector for ${session.id}`,
      }),
    )
    const inspector = await screen.findByTestId('session-inspector')

    expect(
      await within(inspector).findByTestId('opening-prompt-empty'),
    ).toHaveTextContent(
      'This interview session is not eligible — only Learn and Revise sessions capture an opening prompt.',
    )
  })
})
