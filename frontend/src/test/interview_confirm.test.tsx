import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { SessionResponse } from '../api/types'
import { SessionChatView } from '../components/SessionChatView'
import {
  createChunkedSseResponse,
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
