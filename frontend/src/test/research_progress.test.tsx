import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import type { SessionResponse } from '../api/types'
import { SessionChatView } from '../components/SessionChatView'
import { createControlledSseResponse, installRuntimeMockFetch, sseEvent } from './mockRuntimeApi'

const SESSION: SessionResponse = {
  id: 'research-session',
  subject_id: 'networking',
  mode: 'research',
  targets: ['networking.transport'],
  status: 'active',
  is_running: false,
  active_stage: null,
  provider_id: 'openai',
  model_id: 'gpt-4o-mini',
  thread_id: 'research-session',
  started_at: '2026-12-22T12:00:00Z',
  ended_at: null,
  closed_at: null,
  active_seconds: 0,
  wall_seconds: 0,
  summary: null,
  created_at: '2026-12-22T12:00:00Z',
  updated_at: '2026-12-22T12:00:00Z',
}

const TASKS = [
  { id: 'discover', label: 'Discover sources', status: 'completed', required: false, depends_on: [], reason: null },
  { id: 'read', label: 'Read source material', status: 'in_progress', required: true, depends_on: [], reason: null },
  { id: 'draft', label: 'Draft Knowledge Packs', status: 'not_started', required: true, depends_on: [], reason: null },
  { id: 'review-a', label: 'Review TCP', status: 'blocked', required: true, depends_on: ['read'], reason: 'Missing a Read Source.' },
  { id: 'review-b', label: 'Review UDP', status: 'skipped', required: true, depends_on: ['read'], reason: 'Omitted from review.' },
]

function snapshot(revision: number, tasks = TASKS, runId = 'research-run', objective = 'Research transport protocols') {
  return {
    schema_version: 1,
    owner: {
      kind: 'research', run_id: runId, session_id: SESSION.id, subject_id: SESSION.subject_id, turn_id: 'learner-turn',
    },
    revision,
    objective,
    tasks: tasks.map((task, order) => ({ ...task, order })),
  }
}

function serverWithTurns(readFields: () => Record<string, unknown> | Promise<Record<string, unknown>> = () => ({})) {
  const server = installRuntimeMockFetch()
  server.baseState.sessions = [SESSION]
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const response = await server.fetchMock(input, init)
    if (!String(input).endsWith('/turns')) return response
    return Response.json({ ...await response.json(), ...await readFields() })
  })
  vi.stubGlobal('fetch', fetchMock)
  return { ...server, fetchMock }
}

afterEach(() => vi.unstubAllGlobals())

it('offers checkpoint recovery for a batch that saved before the connection ended', async () => {
  const server = serverWithTurns(() => ({
    stalled_at: ['activate_verified'],
    run_recovery: {
      status: 'paused',
      detail: 'research_receipt_available',
      message: 'The verified Knowledge Packs were saved. Resume to recover the saved result.',
    },
  }))
  const restarted = createControlledSseResponse(undefined)
  server.runtime.onChatStream = () => restarted.response
  const user = userEvent.setup()
  render(<SessionChatView session={SESSION} />)

  await screen.findByText(/Resume to recover the saved result/)
  await user.click(screen.getByRole('button', { name: 'Resume from Checkpoint' }))
  expect(server.calls.find((call) => call.url.endsWith('/chat/stream'))?.body).toMatchObject({
    session_id: SESSION.id,
    resume_checkpoint: true,
  })
  restarted.close()
})

it('keeps a protected edit with the exact decision revision after reopening Research', async () => {
  const progress = snapshot(5)
  const server = serverWithTurns(() => ({
    progress,
    has_pending_interrupt: true,
    pending_interrupt: {
      interrupt_id: 'protected-edit', thread_id: SESSION.id,
      payload: {
        kind: 'research_activation_conflict', subject_id: SESSION.subject_id,
        scope_changed: false,
        conflicts: [{ subtopic_id: 'networking.transport.tcp', revision: 2, reason: 'protected_edit' }],
        expected_progress: { run_id: 'research-run', revision: 5 },
      },
    },
  }))
  const resumed = createControlledSseResponse(undefined)
  server.runtime.onChatResume = () => resumed.response
  const user = userEvent.setup()
  render(<SessionChatView session={SESSION} />)

  await screen.findByText('Saved Knowledge Packs need a decision')
  expect(screen.getByText(/networking.transport.tcp/)).toHaveTextContent('protected edit')
  expect(screen.getByRole('button', { name: 'Replace with verified batch' })).toBeEnabled()
  expect(screen.queryByRole('button', { name: /approve/i })).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Keep saved Knowledge Packs' }))
  expect(server.calls.find((call) => call.url.endsWith('/chat/resume'))?.body).toMatchObject({
    expected_progress: { run_id: 'research-run', revision: 5 },
    value: 'keep',
  })
  resumed.close()
})

it('restores a read-only milestone list with explicit statuses, dependencies and older runs', async () => {
  serverWithTurns(() => ({
    progress: snapshot(4),
    progress_history: [snapshot(7, TASKS.slice(0, 1), 'previous-run', 'Research routing')],
  }))
  const user = userEvent.setup()
  render(<SessionChatView session={SESSION} readOnly />)

  const region = await screen.findByRole('region', { name: 'Research progress' })
  const rows = within(region).getAllByRole('listitem')
  expect(rows.map((row) => row.textContent)).toEqual([
    expect.stringContaining('Completed'),
    expect.stringContaining('In progress'),
    expect.stringContaining('Not started'),
    expect.stringContaining('Blocked'),
    expect.stringContaining('Skipped'),
  ])
  expect(rows[3]).toHaveTextContent('Missing a Read Source.')
  expect(rows[3]).toHaveTextContent('Depends on: Read source material')
  expect(rows[4]).toHaveTextContent('Requirement unmet')
  expect(region).toHaveTextContent('0 of 4 required milestones completed')
  expect(within(region).queryByRole('checkbox')).not.toBeInTheDocument()

  await user.click(screen.getByText('Earlier Research runs (1)'))
  const history = screen.getByRole('region', { name: 'Research routing' })
  expect(history).toHaveTextContent('Completed')
})

it('reorders live pending milestones, ignores duplicates, and reconnects from the last complete SSE frame', async () => {
  let persisted = snapshot(1)
  const server = serverWithTurns(() => ({ progress: persisted }))
  const initial = createControlledSseResponse(undefined)
  const replay = createControlledSseResponse(undefined)
  initial.response.headers.set('X-Stream-Cursor', 'research-run:attempt:0')
  replay.response.headers.set('X-Stream-Cursor', 'research-run:attempt:5')
  server.runtime.onChatStream = () => initial.response
  server.runtime.onRunStream = () => replay.response
  const user = userEvent.setup()
  render(<SessionChatView session={SESSION} />)
  const progress = await screen.findByRole('region', { name: 'Research progress' })
  const originalRow = within(progress).getAllByRole('listitem')[0]
  await user.type(screen.getByRole('textbox', { name: 'Chat message' }), 'Prioritize UDP{Enter}')

  const reordered = [TASKS[0], TASKS[1], TASKS[2], TASKS[4], TASKS[3]]
  persisted = snapshot(2, reordered)
  initial.push(`id: research-run:attempt:1\r${sseEvent('progress', {
    ...persisted, tasks: [...persisted.tasks].reverse(),
  }).replaceAll('\n', '\r')}`)
  initial.push(`id: research-run:attempt:1\n${sseEvent('progress', snapshot(3, TASKS, 'research-run', 'Duplicate cursor'))}`)
  initial.push(`id: research-run:attempt:2\n${sseEvent('progress', snapshot(1, TASKS, 'research-run', 'Old projection'))}`)
  initial.push(`id: research-run:attempt:3\n${sseEvent('progress', snapshot(3, TASKS, 'research-run', 'Truncated frame')).trimEnd()}\n`)
  initial.close()

  await waitFor(() => {
    const reattach = server.fetchMock.mock.calls.find(([url]) => String(url).endsWith('/run/stream'))
    expect(new Headers(reattach?.[1]?.headers).get('Last-Event-ID')).toBe('research-run:attempt:2')
  })
  const rows = within(progress).getAllByRole('listitem')
  expect(rows[0]).toBe(originalRow)
  expect(rows[0]).toHaveTextContent('Completed')
  expect(rows[3]).toHaveTextContent('Review UDP')
  expect(rows[4]).toHaveTextContent('Review TCP')
  expect(progress).toHaveTextContent('Research transport protocols')

  persisted = snapshot(3, reordered, 'research-run', 'Replayed objective')
  replay.push(`id: research-run:attempt:3\n${sseEvent('progress', persisted)}`)
  replay.push(`id: research-run:attempt:4\n${sseEvent('done', { interrupted: false, aborted: false })}`)
  replay.close()
  await within(progress).findByText('Replayed objective')
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'Chat message' })).toBeEnabled())
  expect(server.calls.filter((call) => call.url.endsWith('/chat/stream'))).toHaveLength(1)
})

it('keeps the live run first and accepts its next revision after a delayed initial read', async () => {
  let finishInitialRead!: (fields: Record<string, unknown>) => void
  const initialRead = new Promise<Record<string, unknown>>((resolve) => { finishInitialRead = resolve })
  const server = serverWithTurns(() => initialRead)
  const wire = createControlledSseResponse(undefined)
  wire.response.headers.set('X-Stream-Cursor', 'research-run:attempt:0')
  server.runtime.onChatStream = () => wire.response
  const user = userEvent.setup()
  render(<SessionChatView session={SESSION} />)
  await user.type(screen.getByRole('textbox', { name: 'Chat message' }), 'Prioritize UDP{Enter}')
  wire.push(`id: research-run:attempt:1\n${sseEvent('progress', snapshot(1, TASKS, 'research-run', 'Live Run'))}`)
  await screen.findByText('Live Run')

  finishInitialRead({ progress: snapshot(7, TASKS, 'old-run', 'Older Run') })
  await user.click(await screen.findByText('Earlier Research runs (1)'))
  const panel = screen.getByRole('region', { name: 'Research progress' })
  expect(panel).toHaveTextContent('Live Run')
  expect(screen.getByRole('region', { name: 'Older Run' })).toBeInTheDocument()

  wire.push(`id: research-run:attempt:2\n${sseEvent('progress', snapshot(2, TASKS, 'research-run', 'Live Run updated'))}`)
  await within(panel).findByText('Live Run updated')
})

it.each([
  ['invalid JSON', 'data: {broken\n\n'],
  ['missing revision', `data: ${JSON.stringify({ ...snapshot(3), revision: undefined })}\n\n`],
  ['invalid revision', `data: ${JSON.stringify({ ...snapshot(3), revision: -1 })}\n\n`],
  ['malformed tasks', `data: ${JSON.stringify({ ...snapshot(3), tasks: null })}\n\n`],
])('reads committed progress after %s and keeps accepted state through a stale read', async (_fault, data) => {
  let persisted = snapshot(1, TASKS, 'earlier-run', 'Earlier Research')
  let activeRun: Record<string, unknown> | null = null
  const server = serverWithTurns(() => ({ progress: persisted, active_run: activeRun }))
  const wire = createControlledSseResponse(undefined)
  wire.response.headers.set('X-Stream-Cursor', 'research-run:attempt:0')
  server.runtime.onChatStream = () => wire.response
  const user = userEvent.setup()
  render(<SessionChatView session={SESSION} />)
  await screen.findByText('Earlier Research')
  await user.type(screen.getByRole('textbox', { name: 'Chat message' }), 'Prioritize UDP{Enter}')
  wire.push(`id: research-run:attempt:1\n${sseEvent('progress', snapshot(1, TASKS, 'research-run', 'Accepted Research'))}`)
  const panel = () => screen.getByRole('region', { name: 'Research progress' })
  await waitFor(() => expect(panel()).toHaveTextContent('Accepted Research'))

  activeRun = { run_id: 'research-run', status: 'running', started_at: SESSION.started_at }
  wire.push(`id: research-run:attempt:2\nevent: progress\n${data}`)
  await waitFor(() => expect(server.calls.filter((call) => call.url.endsWith('/turns'))).toHaveLength(2))
  expect(panel()).toHaveTextContent('Accepted Research')
  expect(screen.getByText('Earlier Research runs (1)')).toBeInTheDocument()

  activeRun = null
  persisted = snapshot(3, TASKS, 'research-run', 'Recovered Research')
  await within(panel()).findByText('Recovered Research', {}, { timeout: 2500 })
  expect(server.calls.filter((call) => call.url.endsWith('/chat/stream'))).toHaveLength(1)
  expect(server.calls.some((call) => call.url.endsWith('/run/stream'))).toBe(false)
})

it.each(['cursor gap', 'revision gap', 'expired cursor', 'stream reset'])(
  'restores committed progress after a %s without resubmitting chat',
  async (gap) => {
    let persisted = snapshot(2)
    let active = true
    const server = serverWithTurns(() => ({
      progress: persisted,
      active_run: active ? {
        run_id: 'research-run',
        stream_cursor: 'research-run:attempt:1',
        status: 'running',
        started_at: SESSION.started_at,
      } : null,
    }))
    const wire = createControlledSseResponse(undefined)
    wire.response.headers.set('X-Stream-Cursor', 'research-run:attempt:1')
    let expireCursor!: (response: Response) => void
    const expiry = new Promise<Response>((resolve) => { expireCursor = resolve })
    server.runtime.onRunStream = () => gap === 'expired cursor'
      ? expiry
      : wire.response
    render(<SessionChatView session={SESSION} />)
    const progress = await screen.findByRole('region', { name: 'Research progress' })
    expect(progress).toHaveTextContent('Research transport protocols')

    active = false
    persisted = snapshot(5, TASKS, 'research-run', 'Committed after the gap')
    if (gap === 'cursor gap') {
      wire.push(`id: research-run:attempt:3\n${sseEvent('progress', snapshot(3, TASKS, 'research-run', 'Unaccepted frame'))}`)
    } else if (gap === 'revision gap') {
      wire.push(`id: research-run:attempt:2\n${sseEvent('progress', snapshot(4, TASKS, 'research-run', 'Unaccepted frame'))}`)
    } else if (gap === 'stream reset') {
      wire.push(sseEvent('stream:reset', { code: 'STREAM_CURSOR_EXPIRED' }))
    } else {
      expireCursor(Response.json({ error: { code: 'STREAM_CURSOR_EXPIRED', message: 'Expired' } }, { status: 409 }))
    }

    await within(progress).findByText('Committed after the gap')
    expect(screen.queryByText('Unaccepted frame')).not.toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Chat message' })).toBeEnabled())
    expect(server.calls.filter((call) => call.method === 'POST' && call.url.includes('/chat/'))).toHaveLength(0)
  },
)

it('uses the draft-bound revision restored by /turns even when the conflict Run is in history', async () => {
  let revision = 2
  const conflictBody = (number: number) => ({
    kind: 'research_activation_conflict',
    subject_id: SESSION.subject_id,
    scope_changed: false,
    conflicts: [{ subtopic_id: 'networking.transport.tcp', revision: number, reason: 'revision_changed' }],
    expected_progress: { run_id: 'research-run', revision: number },
  })
  const server = serverWithTurns(() => ({
    progress: snapshot(7, TASKS, 'latest-run', 'Another Research Run'),
    progress_history: [snapshot(revision + 1)],
    has_pending_interrupt: true,
    pending_interrupt: { interrupt_id: `conflict-${revision}`, thread_id: SESSION.id, payload: conflictBody(revision) },
  }))
  const resumed = createControlledSseResponse(undefined)
  server.runtime.onChatResume = () => {
    if (revision === 2) {
      revision = 3
      return Response.json({ error: { code: 'STALE_PROGRESS', message: 'Research progress changed.' } }, { status: 409 })
    }
    return resumed.response
  }
  const user = userEvent.setup()
  render(<SessionChatView session={SESSION} />)
  await screen.findByText(/revision 2/)
  await user.click(screen.getByRole('button', { name: 'Keep saved Knowledge Packs' }))

  await screen.findByText(/revision 3/)
  expect(screen.getByRole('alert')).toHaveTextContent(/Check the current decision before submitting again/i)
  const resumes = () => server.calls.filter((call) => call.url.endsWith('/chat/resume'))
  expect(resumes()).toHaveLength(1)
  expect(resumes()[0].body).toMatchObject({
    expected_progress: { run_id: 'research-run', revision: 2 }, value: 'keep',
  })
  await user.click(screen.getByRole('button', { name: 'Replace with verified batch' }))
  expect(resumes()).toHaveLength(2)
  expect(resumes()[1].body).toMatchObject({
    expected_progress: { run_id: 'research-run', revision: 3 }, value: 'replace',
  })
  resumed.close()
})

it.each(['live', 'recovered'])('submits a %s conflict decision with its draft-bound revision', async (source) => {
  const conflict = {
    interrupt_id: 'conflict-4',
    thread_id: SESSION.id,
    payload: {
      kind: 'research_activation_conflict',
      subject_id: SESSION.subject_id,
      scope_changed: false,
      conflicts: [{ subtopic_id: 'networking.transport.tcp', revision: null, reason: 'revision_changed' }],
      expected_progress: { run_id: 'research-run', revision: 4 },
    },
  }
  let pending = false
  const server = serverWithTurns(() => ({
    has_pending_interrupt: pending,
    pending_interrupt: pending ? conflict : null,
  }))
  const wire = createControlledSseResponse(undefined)
  wire.response.headers.set('X-Stream-Cursor', 'research-run:attempt:0')
  server.runtime.onChatStream = () => wire.response
  server.runtime.onChatResume = (_body, signal) => createControlledSseResponse(signal).response
  const user = userEvent.setup()
  render(<SessionChatView session={SESSION} />)
  await user.type(screen.getByRole('textbox', { name: 'Chat message' }), 'Research TCP{Enter}')
  pending = true
  if (source === 'live') {
    wire.push(`id: research-run:attempt:1\n${sseEvent('interrupt', conflict)}`)
    wire.push(`id: research-run:attempt:2\n${sseEvent('done', { interrupted: true, aborted: false })}`)
    wire.close()
  } else {
    wire.push(`id: research-run:attempt:1\n${sseEvent('progress', { ...snapshot(4), revision: undefined })}`)
  }
  await screen.findByText('Saved Knowledge Packs need a decision')
  expect(server.calls.some((call) => call.url.endsWith('/chat/resume'))).toBe(false)
  await user.click(screen.getByRole('button', { name: 'Replace with verified batch' }))
  expect(server.calls.find((call) => call.url.endsWith('/chat/resume'))?.body).toMatchObject({
    expected_progress: { run_id: 'research-run', revision: 4 }, value: 'replace',
  })
})

it('allows keyboard navigation from a long read-only list to the normal chat composer', async () => {
  const tasks = Array.from({ length: 80 }, (_, index) => ({
    ...TASKS[2],
    id: `research-${index}`,
    label: `Read source ${index + 1}`,
  }))
  const server = serverWithTurns(() => ({ progress: snapshot(2, tasks) }))
  server.runtime.onChatStream = (_body, signal) => createControlledSseResponse(signal).response
  const user = userEvent.setup()
  render(<SessionChatView session={SESSION} fullHeight />)
  const list = await screen.findByRole('list', { name: 'Research progress milestones' })
  expect(within(list).getAllByRole('listitem')).toHaveLength(80)

  await user.tab()
  expect(list).toHaveFocus()
  await user.tab()
  const composer = screen.getByRole('textbox', { name: 'Chat message' })
  expect(composer).toHaveFocus()
  await user.keyboard('Prioritize the transport sources{Shift>}{Enter}{/Shift}Start with TCP{Enter}')
  await waitFor(() => expect(server.calls.find((call) => call.url.endsWith('/chat/stream'))?.body)
    .toMatchObject({ message: 'Prioritize the transport sources\nStart with TCP' }))
})

it('does not infer milestones from legacy stages or unrelated snapshots', async () => {
  const server = serverWithTurns(() => ({
    progress: { ...snapshot(1), owner: { ...snapshot(1).owner, session_id: 'unrelated-session' } },
  }))
  const wire = createControlledSseResponse(undefined)
  server.runtime.onChatStream = () => wire.response
  const user = userEvent.setup()
  render(<SessionChatView session={SESSION} />)
  await user.type(screen.getByRole('textbox', { name: 'Chat message' }), 'Research TCP{Enter}')
  wire.push(sseEvent('stage', { stage: 'read', label: 'Reading', status: 'running' }))
  expect(await screen.findAllByText('Reading')).not.toHaveLength(0)
  expect(screen.queryByRole('region', { name: 'Research progress' })).not.toBeInTheDocument()
  wire.close()
})

it('keeps a retired legacy Research review paused without offering approval or resume', async () => {
  const server = serverWithTurns(() => ({
    has_pending_interrupt: true,
    pending_interrupt: {
      interrupt_id: 'legacy-review',
      thread_id: SESSION.id,
      payload: { kind: 'research_pack_review', subject_id: SESSION.subject_id, packs: [], sources: [] },
    },
  }))
  render(<SessionChatView session={SESSION} />)
  expect(await screen.findByText(/Research review paused/i)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /approve|reject|keep|replace/i })).not.toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Chat message' })).toBeDisabled()
  expect(server.calls.some((call) => call.url.endsWith('/chat/resume'))).toBe(false)
})

it('keeps a legacy Research checkpoint paused without offering checkpoint resume', async () => {
  serverWithTurns(() => ({
    stalled_at: ['prepare_review'],
    run_recovery: {
      status: 'paused',
      detail: 'legacy_research_review',
      message: 'This Research checkpoint predates verified activation. Start a new Research turn.',
    },
  }))
  render(<SessionChatView session={SESSION} />)
  const banner = await screen.findByTestId('stalled-recovery-banner')
  expect(banner).toHaveTextContent('This Research checkpoint predates verified activation.')
  expect(within(banner).queryByRole('button', { name: /resume from checkpoint/i })).not.toBeInTheDocument()
})
