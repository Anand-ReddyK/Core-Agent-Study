import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import type { SessionResponse } from '../api/types'
import type { Interaction } from '../api/interactions'
import { SessionChatView } from '../components/SessionChatView'
import { createControlledSseResponse, installRuntimeMockFetch, sseEvent } from './mockRuntimeApi'

const session: SessionResponse = {
  id: 'learn-interactions',
  subject_id: 'networking',
  mode: 'learn',
  targets: ['networking.transport'],
  status: 'active',
  is_running: false,
  active_stage: null,
  provider_id: 'openai',
  model_id: 'gpt-4o-mini',
  thread_id: 'learn-interactions',
  started_at: '2026-12-22T12:00:00Z',
  ended_at: null,
  closed_at: null,
  active_seconds: 0,
  wall_seconds: 0,
  summary: null,
  created_at: '2026-12-22T12:00:00Z',
  updated_at: '2026-12-22T12:00:00Z',
}

const question: Interaction = {
  version: 1,
  id: 'check-tcp',
  revision: 1,
  kind: 'question',
  status: 'pending',
  subject_id: session.subject_id,
  session_id: session.id,
  run_id: 'learn-run',
  objective: 'Practice TCP',
  prompt: 'Why does TCP acknowledge bytes?',
  blocking: true,
  question_type: 'understanding_check',
  instructions: 'Give a concrete example.',
  allowed_answers: ['text'],
  choices: [],
  feedback: null,
  history: [],
  resolution: null,
}

function assistantTurn(content: string, interactions: unknown[] = []) {
  return {
    id: 'lesson-turn',
    session_id: session.id,
    role: 'assistant',
    content,
    thinking: null,
    tool_calls: [],
    provider_id: session.provider_id,
    model_id: session.model_id,
    metadata: { interactions },
    position: 0,
    created_at: session.created_at,
  }
}

function setup(readInteractions: () => unknown[] = () => [], readFields: () => Record<string, unknown> = () => ({})) {
  const server = installRuntimeMockFetch()
  server.baseState.sessions = [session]
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const response = await server.fetchMock(input, init)
    if (!String(input).endsWith('/turns')) return response
    return Response.json({ ...await response.json(), interactions: readInteractions(), ...readFields() })
  }))
  return server
}

function finish(stream: ReturnType<typeof createControlledSseResponse>, interrupted: boolean) {
  stream.push(sseEvent('done', { session_id: session.id, thread_id: session.id, interrupted, aborted: false }))
  stream.close()
}

afterEach(() => vi.unstubAllGlobals())

it('answers a streamed understanding check once, restores chat focus, and keeps history inert', async () => {
  let snapshots: unknown[] = []
  const server = setup(() => snapshots)
  server.runtime.turnsBySession[session.id] = [assistantTurn('A prose question?')]
  const issued = createControlledSseResponse(undefined)
  const resumed = createControlledSseResponse(undefined)
  server.runtime.onChatStream = () => issued.response
  server.runtime.onChatResume = () => resumed.response
  const user = userEvent.setup()
  const view = render(<SessionChatView session={session} />)
  expect(await screen.findByText('A prose question?')).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Understanding check' })).not.toBeInTheDocument()
  const composer = screen.getByRole('textbox', { name: 'Chat message' })
  await user.type(composer, 'Quiz me{Enter}')

  snapshots = [question]
  server.runtime.turnsBySession[session.id] = [assistantTurn('End of the first chunk.\n[[continue]]', [question])]
  issued.push(sseEvent('interaction', question))
  finish(issued, true)
  const card = await screen.findByRole('region', { name: 'Understanding check' })
  expect(card).toHaveTextContent(question.prompt)
  expect(card).toHaveTextContent('Give a concrete example.')
  expect(screen.queryByRole('button', { name: 'Continue' })).not.toBeInTheDocument()
  const answer = within(card).getByRole('textbox', { name: 'Your answer' })
  expect(answer).toHaveAccessibleDescription(`${question.prompt} ${question.instructions}`)
  await waitFor(() => expect(answer).toHaveFocus())
  await user.type(answer, 'To confirm what arrived.')
  const submit = within(card).getByRole('button', { name: 'Submit answer' })
  await user.click(submit)
  expect(submit).toBeDisabled()
  fireEvent.submit(submit.closest('form')!)
  expect(server.calls.filter((call) => call.url.endsWith('/chat/resume')).map((call) => call.body)).toEqual([{
    session_id: session.id,
    interaction: { version: 1, id: 'check-tcp', revision: 1 },
    value: { kind: 'text', value: 'To confirm what arrived.' },
  }])

  const resolution = { action: 'answer', revision: 1, answer: { kind: 'text', value: 'To confirm what arrived.' } }
  const resolved = { ...question, status: 'resolved', history: [resolution], resolution }
  snapshots = [resolved]
  server.runtime.turnsBySession[session.id] = [assistantTurn('End of the first chunk.', [question]), {
    ...assistantTurn('Exactly.', [resolved]), id: 'result-turn', position: 1,
  }]
  resumed.push(sseEvent('interaction', resolved))
  resumed.push(sseEvent('final', {
    turn: server.runtime.turnsBySession[session.id][1], provider_id: session.provider_id, model_id: session.model_id,
  }))
  finish(resumed, false)
  await waitFor(() => expect(composer).toHaveFocus())
  expect(within(screen.getByRole('region', { name: 'Understanding check' })).getByText('To confirm what arrived.')).toBeInTheDocument()

  view.unmount()
  render(<SessionChatView session={session} readOnly />)
  const history = await screen.findByRole('region', { name: 'Understanding check' })
  expect(within(history).getByText('To confirm what arrived.')).toBeInTheDocument()
  expect(within(history).queryByRole('button')).not.toBeInTheDocument()
  expect(within(history).queryByRole('textbox')).not.toBeInTheDocument()
})

it.each([
  { kind: 'choice', title: 'Diagnostic probe', questionType: 'diagnostic_probe', value: 'byte-offset', displayed: 'Byte offset' },
  { kind: 'code', title: 'Formal assessment', questionType: 'formal_assessment', value: 'def ack():\n    return 8\n', displayed: 'def ack():\n    return 8\n' },
])('restores $title and submits the exact $kind answer', async ({ kind, title, questionType, value, displayed }) => {
  const pending = {
    ...question,
    question_type: questionType,
    allowed_answers: ['text', kind],
    choices: kind === 'choice' ? [{ id: 'byte-offset', label: 'Byte offset' }, { id: 'segment', label: 'Segment' }] : [],
  }
  let snapshot: unknown = pending
  const server = setup(() => [snapshot])
  server.runtime.onChatResume = (_request, signal) => {
    const resolution = { action: 'answer', revision: 1, answer: { kind, value } }
    snapshot = { ...pending, status: 'resolved', resolution, history: [resolution] }
    const stream = createControlledSseResponse(signal)
    stream.push(sseEvent('interaction', snapshot))
    finish(stream, false)
    return stream.response
  }
  const user = userEvent.setup()
  render(<SessionChatView session={session} />)
  const card = await screen.findByRole('region', { name: title })
  await user.selectOptions(within(card).getByLabelText('Answer format'), kind)
  if (kind === 'choice') {
    await user.click(within(card).getByRole('radio', { name: displayed }))
  } else {
    await user.type(within(card).getByRole('textbox', { name: 'Your code' }), value)
  }
  await user.click(within(card).getByRole('button', { name: 'Submit answer' }))
  expect(server.calls.find((call) => call.url.endsWith('/chat/resume'))?.body).toEqual({
    session_id: session.id,
    interaction: { version: 1, id: question.id, revision: 1 },
    value: { kind, value },
  })
  const history = await within(screen.getByRole('region', { name: title })).findByText(displayed, {
    normalizer: (text) => text,
  })
  if (kind === 'code') expect(history.tagName).toBe('CODE')
})

it('keeps the same question and draft through a hint and detour, then records an unknown answer', async () => {
  const pending = { ...question, allowed_answers: ['text', 'hint', 'unknown'] }
  let snapshot = pending
  const server = setup(() => [snapshot])
  server.runtime.turnsBySession[session.id] = [assistantTurn('TCP tracks bytes.', [pending])]
  server.runtime.onChatResume = (_request, signal) => {
    const stream = createControlledSseResponse(signal)
    if (snapshot.revision === 1) {
      snapshot = {
        ...pending,
        revision: 2,
        allowed_answers: ['text', 'unknown'],
        feedback: 'Think about missing bytes.',
        history: [{ action: 'hint', revision: 1, answer: { kind: 'hint', value: null } }],
      }
    } else {
      const resolution = { action: 'answer', revision: 2, answer: { kind: 'unknown' as const, value: null } }
      snapshot = { ...snapshot, status: 'resolved', resolution, history: [...snapshot.history, resolution] }
    }
    stream.push(sseEvent('interaction', snapshot))
    finish(stream, snapshot.status === 'pending')
    return stream.response
  }
  server.runtime.onChatStream = (_request, signal) => {
    const detour = { ...assistantTurn('Sequence numbers identify byte positions.'), id: 'detour-turn', position: 1 }
    server.runtime.turnsBySession[session.id].push(detour)
    const stream = createControlledSseResponse(signal)
    stream.push(sseEvent('final', { turn: detour, provider_id: session.provider_id, model_id: session.model_id }))
    finish(stream, false)
    return stream.response
  }
  const user = userEvent.setup()
  render(<SessionChatView session={session} />)
  const card = await screen.findByRole('region', { name: 'Understanding check' })
  const answer = within(card).getByRole('textbox', { name: 'Your answer' })
  await user.type(answer, 'My draft')
  await user.click(within(card).getByRole('button', { name: 'Ask for a hint' }))
  expect(await within(card).findByText('Think about missing bytes.')).toBeInTheDocument()
  expect(within(card).getByRole('status')).toHaveTextContent('Think about missing bytes.')
  expect(within(card).queryByRole('button', { name: 'Ask for a hint' })).not.toBeInTheDocument()
  await waitFor(() => expect(answer).toHaveFocus())
  const composer = screen.getByRole('textbox', { name: 'Chat message' })
  await user.type(composer, 'What is a sequence number?')
  await user.click(screen.getByRole('button', { name: 'Send detour' }))
  expect(await screen.findByText('Sequence numbers identify byte positions.')).toBeInTheDocument()
  expect(server.calls.find((call) => call.url.endsWith('/chat/stream'))?.body).toMatchObject({
    message: 'What is a sequence number?', session_id: session.id,
  })
  await user.click(screen.getByRole('button', { name: 'Return to question' }))
  expect(answer).toHaveFocus()
  expect(answer).toHaveValue('My draft')
  await user.click(within(card).getByRole('button', { name: 'I don’t know' }))
  expect(server.calls.filter((call) => call.url.endsWith('/chat/resume')).map((call) => call.body)).toEqual([
    { session_id: session.id, interaction: { version: 1, id: question.id, revision: 1 }, value: { kind: 'hint' } },
    { session_id: session.id, interaction: { version: 1, id: question.id, revision: 2 }, value: { kind: 'unknown' } },
  ])
  const history = await screen.findByRole('region', { name: 'Understanding check' })
  expect(within(history).getByText('Hint used')).toBeInTheDocument()
  expect(within(history).getByText('I don’t know')).toBeInTheDocument()
})

it('keeps the answer and focuses its labeled field after a 422, then retries that revision', async () => {
  let current = question
  const server = setup(() => [current])
  let attempted = false
  server.runtime.onChatResume = (_request, signal) => {
    if (!attempted) {
      attempted = true
      return Response.json({
        detail: 'Give a concrete answer.',
        error: { code: 'INVALID_INTERACTION_ANSWER', message: 'Give a concrete answer.', field: 'value.value' },
      }, { status: 422 })
    }
    const resolution = { action: 'answer', revision: 1, answer: { kind: 'text' as const, value: 'Bytes arrived.' } }
    current = { ...question, status: 'resolved', resolution, history: [resolution] }
    const stream = createControlledSseResponse(signal)
    stream.push(sseEvent('interaction', current))
    finish(stream, false)
    return stream.response
  }
  const user = userEvent.setup()
  render(<SessionChatView session={session} />)
  const card = await screen.findByRole('region', { name: 'Understanding check' })
  const answer = within(card).getByRole('textbox', { name: 'Your answer' })
  await user.type(answer, 'They arrived.')
  const submit = within(card).getByRole('button', { name: 'Submit answer' })
  await user.click(submit)
  expect(await within(card).findByRole('alert')).toHaveTextContent('Give a concrete answer.')
  expect(answer).toHaveAccessibleDescription(`Give a concrete answer. ${question.prompt} ${question.instructions}`)
  expect(answer).toHaveAttribute('aria-invalid', 'true')
  expect(answer).toHaveValue('They arrived.')
  await waitFor(() => expect(answer).toHaveFocus())
  await user.clear(answer)
  await user.type(answer, 'Bytes arrived.')
  await user.click(submit)
  expect(server.calls.filter((call) => call.url.endsWith('/chat/resume')).map((call) => call.body)).toEqual([
    { session_id: session.id, interaction: { version: 1, id: question.id, revision: 1 }, value: { kind: 'text', value: 'They arrived.' } },
    { session_id: session.id, interaction: { version: 1, id: question.id, revision: 1 }, value: { kind: 'text', value: 'Bytes arrived.' } },
  ])
  expect(await screen.findByText('Bytes arrived.')).toBeInTheDocument()
})

it.each(['cursor expiry', 'stale revision'])('restores the current answer without reposting after %s', async (failure) => {
  let current = question
  const server = setup(() => [current])
  server.runtime.onChatResume = (_request, signal) => {
    const resolution = { action: 'answer', revision: 1, answer: { kind: 'text' as const, value: 'Already recorded.' } }
    current = { ...question, status: 'resolved', resolution, history: [resolution] }
    if (failure === 'stale revision') {
      return Response.json({
        error: { code: 'INTERACTION_ALREADY_RESOLVED', message: 'This answer was already recorded.' },
      }, { status: 409 })
    }
    const stream = createControlledSseResponse(signal)
    stream.push('id: learn-run:attempt:1\n' + sseEvent('stage', { stage: 'model', status: 'running' }))
    stream.close()
    return new Response(stream.response.body, {
      headers: { 'Content-Type': 'text/event-stream', 'X-Stream-Cursor': 'learn-run:attempt:0' },
    })
  }
  server.runtime.onRunStream = () => Response.json({
    error: { code: 'STREAM_CURSOR_EXPIRED', message: 'Cursor expired.' },
  }, { status: 409 })
  const user = userEvent.setup()
  render(<SessionChatView session={session} />)
  const card = await screen.findByRole('region', { name: 'Understanding check' })
  await user.type(within(card).getByRole('textbox', { name: 'Your answer' }), 'My answer.')
  await user.click(within(card).getByRole('button', { name: 'Submit answer' }))
  expect(await screen.findByText('Already recorded.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Submit answer' })).not.toBeInTheDocument()
  expect(server.calls.filter((call) => call.url.endsWith('/chat/resume'))).toHaveLength(1)
  expect(server.calls.filter((call) => call.url.endsWith('/turns')).length).toBeGreaterThan(1)
})

it('holds an unconfirmed answer until the persisted question can be checked', async () => {
  let turnsUnavailable = false
  const server = setup(() => {
    if (turnsUnavailable) throw new TypeError('Disconnected')
    return [question]
  })
  server.runtime.onChatResume = () => {
    turnsUnavailable = true
    return Response.json({ detail: 'Unavailable.' }, { status: 503 })
  }
  const user = userEvent.setup()
  render(<SessionChatView session={session} />)
  const card = await screen.findByRole('region', { name: 'Understanding check' })
  const answer = within(card).getByRole('textbox', { name: 'Your answer' })
  await user.type(answer, 'Keep this draft.')
  const submit = within(card).getByRole('button', { name: 'Submit answer' })
  await user.click(submit)
  const refresh = await within(card).findByRole('button', { name: 'Refresh question' })
  expect(submit).toBeDisabled()
  expect(refresh).toHaveFocus()
  turnsUnavailable = false
  await user.click(refresh)
  await waitFor(() => expect(submit).toBeEnabled())
  expect(answer).toHaveFocus()
  expect(answer).toHaveValue('Keep this draft.')
  expect(server.calls.filter((call) => call.url.endsWith('/chat/resume'))).toHaveLength(1)
})

const review: Interaction = {
  ...question, id: 'review', kind: 'review', question_type: null, instructions: null,
  blocking: false, status: 'resolved', prompt: 'Review this worked example.', allowed_answers: [],
  resolution: { action: 'correction_needed', revision: 1, answer: null },
}

it('shows a live review after the reply finishes without adding a wait', async () => {
  const server = setup()
  const stream = createControlledSseResponse(undefined)
  server.runtime.onChatStream = () => stream.response
  const user = userEvent.setup()
  render(<SessionChatView session={session} />)
  const composer = screen.getByRole('textbox', { name: 'Chat message' })
  await user.type(composer, 'Explain TCP{Enter}')
  const turn = assistantTurn('The worked example')
  stream.push(sseEvent('final', { turn, provider_id: turn.provider_id, model_id: turn.model_id, thread_id: session.id }))
  stream.push(sseEvent('done', { session_id: session.id, thread_id: session.id, interrupted: false, aborted: false }))
  stream.push(sseEvent('interaction', { ...review, turn_id: turn.id }))
  stream.push(sseEvent('verification', { status: 'correction_needed', note: review.prompt, turn_id: turn.id }))
  const card = await screen.findByRole('region', { name: 'Review' })
  expect(card).toHaveTextContent('No response required')
  expect(within(card).getByRole('alert')).toHaveTextContent(review.prompt)
  expect(screen.getAllByText(review.prompt)).toHaveLength(1)
  expect(composer).toBeEnabled()
  expect(within(card).queryByRole('button')).not.toBeInTheDocument()
  stream.close()
})

it('restores a nonblocking review without controls and submits a confirmation through its original route', async () => {
  const confirmation: Interaction = {
    ...question, id: 'anchor-confirmation', kind: 'confirmation', question_type: null, instructions: null,
    prompt: 'Apply the proposed Teaching Anchor edits?', allowed_answers: ['approve', 'skip'],
  }
  let interrupt: Record<string, unknown> | null = null
  const server = setup(() => [
    review,
    { ...review, id: 'missing-objective', objective: undefined, prompt: 'Malformed review' },
    { ...review, id: 'wrong-owner', subject_id: 'elsewhere', prompt: 'Another Subject review' },
    { ...review, id: 'invalid-resolution', resolution: { action: 'approve', revision: 0, answer: null }, prompt: 'Invalid resolution' },
  ], () => ({ has_pending_interrupt: Boolean(interrupt), pending_interrupt: interrupt }))
  server.runtime.turnsBySession[session.id] = [assistantTurn('The worked example', [review])]
  server.runtime.onChatStream = (_request, signal) => {
    interrupt = {
      interrupt_id: confirmation.id,
      thread_id: session.thread_id,
      payload: { type: 'teaching_anchor_confirmation', question: 'Title: TCP byte offsets' },
      interaction: confirmation,
    }
    const stream = createControlledSseResponse(signal)
    stream.push(sseEvent('interrupt', interrupt))
    finish(stream, true)
    return stream.response
  }
  const resumed = createControlledSseResponse(undefined)
  server.runtime.onChatResume = () => resumed.response
  const user = userEvent.setup()
  render(<SessionChatView session={session} />)
  const passive = await screen.findByRole('region', { name: 'Review' })
  expect(passive).toHaveTextContent('No response required')
  expect(within(passive).queryByRole('button')).not.toBeInTheDocument()
  expect(screen.queryByText('Malformed review')).not.toBeInTheDocument()
  expect(screen.queryByText('Another Subject review')).not.toBeInTheDocument()
  expect(screen.queryByText('Invalid resolution')).not.toBeInTheDocument()
  await user.type(screen.getByRole('textbox', { name: 'Chat message' }), 'Continue studying{Enter}')
  const decision = await screen.findByRole('region', { name: 'Confirmation' })
  expect(decision).toHaveTextContent('Title: TCP byte offsets')
  expect(screen.getByRole('textbox', { name: 'Chat message' })).toBeDisabled()
  await user.click(within(decision).getByRole('button', { name: 'Approve edits' }))
  expect(server.calls.find((call) => call.url.endsWith('/chat/resume'))?.body).toMatchObject({
    session_id: session.id,
    interaction: { version: 1, id: confirmation.id, revision: 1 },
    value: 'approve',
  })
  finish(resumed, false)
})

it('explicitly authorizes a corrected fallback for the same recipient and Learn Run', async () => {
  const grant = {
    provider_id: 'anthropic', provider_updated_at: 'old-revision', model_id: 'old-model',
    subject_id: session.subject_id, data_scope: 'learn_session_context',
    capabilities: ['tool_calling'], max_estimated_cost_usd: 1,
  }
  const escalation: Interaction = {
    ...question, id: 'fallback', kind: 'escalation', question_type: null, instructions: null,
    allowed_answers: ['authorize_provider_fallback', 'retry_selected_model'],
  }
  const server = setup()
  server.runtime.pendingInterruptBySession[session.id] = {
    interrupt_id: escalation.id, thread_id: session.id, interaction: escalation,
    payload: {
      type: 'provider_fallback', code: 'PROVIDER_FALLBACK_UNAVAILABLE',
      message: 'Check the fallback provider settings.', actions: escalation.allowed_answers,
      fallback_grant: grant,
    },
  }
  server.runtime.onChatResume = (_request, signal) => {
    server.runtime.pendingInterruptBySession[session.id] = null
    const stream = createControlledSseResponse(signal)
    finish(stream, false)
    return stream.response
  }
  const user = userEvent.setup()
  render(<SessionChatView session={session} />)
  const card = await screen.findByRole('region', { name: 'Escalation' })
  const model = within(card).getByRole('textbox', { name: 'Fallback model ID' })
  await user.clear(model)
  await user.type(model, 'claude-sonnet-4-20250514')
  const cost = within(card).getByRole('spinbutton', { name: 'Maximum estimated cost (USD)' })
  await user.clear(cost)
  await user.type(cost, '2')
  expect(server.calls.filter((call) => call.url.endsWith('/chat/resume'))).toHaveLength(0)
  await user.click(within(card).getByRole('button', { name: 'Authorize one fallback attempt' }))
  await waitFor(() => expect(server.calls.find((call) => call.url.endsWith('/chat/resume'))?.body).toEqual({
    session_id: session.id,
    value: { action: 'authorize_provider_fallback' },
    interaction: { version: 1, id: escalation.id, revision: 1 },
    provider_fallback: {
      ...grant, provider_updated_at: server.runtime.providers.find(({ id }) => id === 'anthropic')?.updated_at,
      model_id: 'claude-sonnet-4-20250514', capabilities: ['tool_calling', 'structured_output'], max_estimated_cost_usd: 2,
    },
  }))
})
