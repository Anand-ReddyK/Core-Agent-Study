import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SessionResponse } from '../api/types'
import { SessionChatView } from '../components/SessionChatView'
import {
  createChunkedSseResponse,
  createControlledSseResponse,
  installRuntimeMockFetch,
  sseEvent,
} from './mockRuntimeApi'

const INTERVIEW_SESSION: SessionResponse = {
  id: 'sess-interview-1',
  subject_id: 'db',
  mode: 'interview',
  targets: ['db.mvcc'],
  status: 'active',
  provider_id: 'openai',
  model_id: 'gpt-4o-mini',
  thread_id: 'sess-interview-1',
  started_at: '2026-04-01T10:00:00Z',
  ended_at: null,
  closed_at: null,
  active_seconds: 0,
  wall_seconds: 0,
  summary: null,
  created_at: '2026-04-01T10:00:00Z',
  updated_at: '2026-04-01T10:00:00Z',
}

const INTERRUPT_PAYLOAD = {
  type: 'assessment_confirmation',
  subject_id: 'db',
  subtopic_id: 'db.mvcc',
  subtopic_title: 'MVCC Isolation',
  session_id: 'sess-interview-1',
  proposed: {
    score: 2,
    context: 'interview',
    kind: 'application',
    independence: 'independent',
    unseen_scenario: true,
    follow_up: 'handled',
    hints: 0,
    concept: 'outcome:db.mvcc:interview_ready',
    answer_summary: 'Explained snapshot reads accurately',
    rationale: 'Missed write-skew anomaly detail',
  },
}

describe('AssessmentConfirmCard integration in SessionChatView', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('shows the saved score before the stream finishes and keeps the original after a challenge', async () => {
    const user = userEvent.setup()
    const controller = installRuntimeMockFetch()
    controller.baseState.sessions.push(INTERVIEW_SESSION)
    controller.runtime.turnsBySession[INTERVIEW_SESSION.id] = []
    const event = {
      id: 'assessment-1', session_id: INTERVIEW_SESSION.id, subject_id: 'db', position: 0,
      kind: 'assessment', status: 'recorded', subtopic_id: 'db.mvcc', subtopic_title: 'MVCC',
      artifact_id: null, title: '', proposed_score: null, recorded_score: 2, mastery: 2,
      rationale: 'Partial explanation.', created_at: INTERVIEW_SESSION.created_at,
      updated_at: INTERVIEW_SESSION.created_at,
      payload: {
        revision: 1, original: { score: 2, rationale: 'Partial explanation.' },
        recorded: { answer_summary: 'Writers create versions.', independence: 'hinted', hints: 1 },
        task: { prompt: 'What does a writer do?' }, progress: { confidence: 0 },
        challenges: [] as Array<Record<string, unknown>>,
      },
    }
    let stored = event
    const question = {
      version: 1, id: 'assessment-task', revision: 1, kind: 'question', status: 'pending',
      subject_id: 'db', session_id: INTERVIEW_SESSION.id, run_id: 'interview-run',
      objective: 'Evaluate MVCC', prompt: 'What does a writer do?', blocking: true,
      question_type: 'formal_assessment', assessment_subtopic_id: 'db.mvcc', instructions: null,
      allowed_answers: ['text'], choices: [], feedback: null, history: [], resolution: null,
    }
    const receiptPath = `/api/sessions/${INTERVIEW_SESSION.id}/timeline/${event.id}`
    let answered = false
    const request = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input)
      if (path.endsWith(`${receiptPath}/challenge`)) {
        expect(JSON.parse(String(init?.body))).toEqual({ reason: 'Versioning was correct.', expected_revision: 1 })
        stored = {
          ...event, status: 'adjudicated', recorded_score: 4, mastery: 4,
          rationale: 'Versioning was correct.',
          payload: {
            ...event.payload, revision: 2,
            challenges: [{ revision: 1, reason: 'Versioning was correct.', score: 4, rationale: 'Versioning was correct.' }],
          },
        }
        return Response.json(stored)
      }
      if (path.endsWith(receiptPath)) return Response.json(stored)
      if (path.endsWith(`/api/sessions/${INTERVIEW_SESSION.id}/turns`)) {
        const original = await controller.fetchMock(input, init)
        return Response.json({ ...await original.json(), interactions: answered ? [] : [question] })
      }
      return controller.fetchMock(input, init)
    })
    vi.stubGlobal('fetch', request)
    let stream: ReturnType<typeof createControlledSseResponse> | undefined
    controller.runtime.onChatResume = (body, signal) => {
      expect(body).toMatchObject({
        interaction: { version: 1, id: question.id, revision: 1 },
        value: { kind: 'text', value: 'Writers create versions.' },
      })
      answered = true
      stream = createControlledSseResponse(signal)
      stream.push(sseEvent('progress', {
        schema_version: 1, revision: 3, objective: 'Complete a scored interview task',
        owner: { kind: 'interview', run_id: question.run_id, subject_id: 'db', session_id: INTERVIEW_SESSION.id, turn_id: null },
        tasks: ['Answer the scored question', 'Record the evaluation'].map((label, order) => ({
          label, order, id: String(order), required: true, status: 'completed', reason: null,
          depends_on: order ? ['0'] : [],
        })),
      }))
      for (const callId of ['grade', 'duplicate']) {
        stream.push(sseEvent('tool:end', {
          call_id: callId, name: 'record_formal_assessment', status: 'ok', turn_id: 'turn-assessment',
          output: JSON.stringify({ status: 'recorded', assessment: event }),
        }))
      }
      return stream.response
    }
    const view = render(<SessionChatView session={INTERVIEW_SESSION} />)
    const task = await screen.findByRole('region', { name: 'Formal assessment' })
    expect(within(task).getByText('Your answer will be scored and the result saved automatically.')).toBeVisible()
    expect(screen.getByLabelText('Chat message')).toBeDisabled()
    await user.type(within(task).getByRole('textbox', { name: 'Your answer' }), 'Writers create versions.')
    await user.click(within(task).getByRole('button', { name: 'Submit answer' }))
    const receipt = await screen.findByRole('region', { name: 'Assessment for MVCC' })
    expect(within(receipt).getByText('Assessment recorded')).toBeVisible()
    expect(within(receipt).getByText('Score 2/4')).toBeVisible()
    expect(screen.getByText('Interview progress')).toBeVisible()
    expect(screen.getByText('Record the evaluation')).toBeVisible()
    expect(screen.queryByTestId('assessment-confirm-card')).not.toBeInTheDocument()
    await user.click(within(receipt).getByRole('button', { name: 'Challenge assessment' }))
    await user.type(within(receipt).getByLabelText('Why should this score be reviewed?'), 'Versioning was correct.')
    await user.click(within(receipt).getByRole('button', { name: 'Submit challenge' }))
    expect(await within(receipt).findByText('Score 4/4')).toBeVisible()
    await user.click(within(receipt).getByText('Assessment evidence and history'))
    expect(within(receipt).getByText('Original score 2/4')).toBeVisible()
    expect(within(receipt).getByText('Writers create versions.')).toBeVisible()
    view.unmount()
    stream?.close()

    controller.runtime.turnsBySession[INTERVIEW_SESSION.id] = [{
      id: 'turn-assessment', session_id: INTERVIEW_SESSION.id, role: 'assistant', position: 0,
      content: 'Feedback on your answer.', provider_id: 'openai', model_id: 'gpt-4o-mini',
      thinking: null, tool_calls: [{ name: 'record_formal_assessment', status: 'ok', output: { assessment: event } }],
      metadata: {}, created_at: INTERVIEW_SESSION.created_at,
    }]
    render(<SessionChatView session={INTERVIEW_SESSION} />)
    const reopened = await screen.findByRole('region', { name: 'Assessment for MVCC' })
    expect(await within(reopened).findByText('Score 4/4')).toBeVisible()
  })

  it('renders AssessmentConfirmCard for assessment_confirmation interrupt, shows diagnostic non-scoring badge, and submits overrides', async () => {
    const user = userEvent.setup()
    let capturedResumeBody: { value: unknown } | null = null

    const controller = installRuntimeMockFetch()
    controller.baseState.sessions.push(INTERVIEW_SESSION)
    vi.stubGlobal('fetch', vi.fn(controller.fetchMock))
    controller.runtime.onChatResume = (body) => {
      capturedResumeBody = body
      return createChunkedSseResponse([
        sseEvent('token', { text: 'Recorded.', turn_id: 't-2' }),
        sseEvent('done', {
          session_id: 'sess-interview-1',
          thread_id: 'sess-interview-1',
          interrupted: false,
          aborted: false,
        }),
      ])
    }
    controller.runtime.turnsBySession['sess-interview-1'] = []
    controller.runtime.pendingInterruptBySession['sess-interview-1'] = {
      interrupt_id: 'int-1',
      payload: INTERRUPT_PAYLOAD,
      thread_id: 'sess-interview-1',
    }

    render(<SessionChatView session={INTERVIEW_SESSION} />)

    expect(await screen.findByTestId('assessment-confirm-card')).toBeInTheDocument()
    expect(screen.getByText('MVCC Isolation')).toBeInTheDocument()
    expect(screen.getByText('Missed write-skew anomaly detail')).toBeInTheDocument()

    // Override score to 3
    await user.click(screen.getByRole('button', { name: 'Score 3' }))

    // Switch context to diagnostic -> shows non-scoring badge
    const contextSelect = screen.getByLabelText('Evidence context')
    await user.selectOptions(contextSelect, 'diagnostic')
    expect(screen.getByText('Non-scoring diagnostic')).toBeInTheDocument()

    // Increment hints -> auto-switches independence away from independent
    const hintsInput = screen.getByLabelText('Hints used')
    await user.clear(hintsInput)
    await user.type(hintsInput, '1')
    expect(screen.getByLabelText('Independence')).toHaveValue('hinted')

    // Edit answer summary
    const summaryInput = screen.getByLabelText('Answer summary')
    await user.clear(summaryInput)
    await user.type(summaryInput, 'Learner overridden summary')

    await user.click(screen.getByRole('button', { name: /Confirm & Record/i }))

    await waitFor(() => {
      expect(capturedResumeBody).not.toBeNull()
    })
    expect(capturedResumeBody!.value).toMatchObject({
      action: 'confirm',
      score: 3,
      context: 'diagnostic',
      hints: 1,
      independence: 'hinted',
      answer_summary: 'Learner overridden summary',
    })
  })

  it('submits skip action when learner clicks Skip', async () => {
    const user = userEvent.setup()
    let capturedResumeBody: { value: unknown } | null = null

    const controller = installRuntimeMockFetch()
    controller.baseState.sessions.push(INTERVIEW_SESSION)
    vi.stubGlobal('fetch', vi.fn(controller.fetchMock))
    controller.runtime.onChatResume = (body) => {
      capturedResumeBody = body
      return createChunkedSseResponse([
        sseEvent('token', { text: 'Skipped.', turn_id: 't-2' }),
        sseEvent('done', {
          session_id: 'sess-interview-1',
          thread_id: 'sess-interview-1',
          interrupted: false,
          aborted: false,
        }),
      ])
    }
    controller.runtime.turnsBySession['sess-interview-1'] = []
    controller.runtime.pendingInterruptBySession['sess-interview-1'] = {
      interrupt_id: 'int-2',
      payload: INTERRUPT_PAYLOAD,
      thread_id: 'sess-interview-1',
    }

    render(<SessionChatView session={INTERVIEW_SESSION} />)

    expect(await screen.findByTestId('assessment-confirm-card')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /^Skip$/i }))

    await waitFor(() => {
      expect(capturedResumeBody).not.toBeNull()
    })
    expect(capturedResumeBody!.value).toEqual({
      action: 'skip',
    })
  })

  it('normalizes hints > 0 with independent to hinted on mount and disables independent option', async () => {
    const user = userEvent.setup()
    let capturedResumeBody: { value: unknown } | null = null

    const controller = installRuntimeMockFetch()
    controller.baseState.sessions.push(INTERVIEW_SESSION)
    vi.stubGlobal('fetch', vi.fn(controller.fetchMock))
    controller.runtime.onChatResume = (body) => {
      capturedResumeBody = body
      return createChunkedSseResponse([
        sseEvent('done', {
          session_id: 'sess-interview-1',
          thread_id: 'sess-interview-1',
          interrupted: false,
          aborted: false,
        }),
      ])
    }
    controller.runtime.turnsBySession['sess-interview-1'] = []
    controller.runtime.pendingInterruptBySession['sess-interview-1'] = {
      interrupt_id: 'int-3',
      payload: {
        ...INTERRUPT_PAYLOAD,
        proposed: {
          ...INTERRUPT_PAYLOAD.proposed,
          hints: 2,
          independence: 'independent',
        },
      },
      thread_id: 'sess-interview-1',
    }

    render(<SessionChatView session={INTERVIEW_SESSION} />)

    expect(await screen.findByTestId('assessment-confirm-card')).toBeInTheDocument()
    const independenceSelect = screen.getByLabelText('Independence') as HTMLSelectElement
    expect(independenceSelect.value).toBe('hinted')
    const indepOption = Array.from(independenceSelect.options).find(
      (opt) => opt.value === 'independent',
    )
    expect(indepOption?.disabled).toBe(true)

    await user.click(screen.getByRole('button', { name: /Confirm & Record/i }))
    await waitFor(() => {
      expect(capturedResumeBody).not.toBeNull()
    })
    expect((capturedResumeBody!.value as { independence: string }).independence).toBe('hinted')
  })
})
