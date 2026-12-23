import { parseApiError } from './client'
import type {
  ChatResumeRequest,
  ChatStreamEvent,
  ChatStreamRequest,
  CoachResumeRequest,
  CoachStreamEvent,
  CoachStreamRequest,
  OnboardingResumeRequest,
  OnboardingStreamEvent,
  OnboardingStreamRequest,
  SubjectDraftMessageRequest,
  SubjectDraftStreamEvent,
  SubjectEditStreamRequest,
} from './runtimeTypes'

const KNOWN_EVENTS = new Set<string>([
  'stage',
  'token',
  'thinking',
  'tool:start',
  'tool:end',
  'artifact',
  'verification',
  'interrupt',
  'final',
  'done',
  'error',
])

export interface SseStreamHandlers<TEvent = ChatStreamEvent> {
  onEvent: (event: TEvent) => void
}

export interface SseStreamResult {
  aborted: boolean
}

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException
    ? err.name === 'AbortError'
    : err instanceof Error && err.name === 'AbortError'
}

function dispatchBlock<TEvent>(
  eventName: string,
  dataLines: string[],
  onEvent: (event: TEvent) => void,
) {
  if (dataLines.length === 0) return
  const rawType = (eventName || 'message').trim()
  if (!KNOWN_EVENTS.has(rawType)) return
  const payloadText = dataLines.join('\n')
  const parsed = JSON.parse(payloadText) as unknown
  onEvent({ type: rawType, data: parsed } as TEvent)
}

async function readSse<TEvent>(
  path: string,
  init: RequestInit,
  handlers: SseStreamHandlers<TEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  let response: Response
  try {
    const headers = new Headers(init.headers)
    if (!headers.has('Accept')) headers.set('Accept', 'text/event-stream')
    response = await fetch(path, {
      ...init,
      headers,
      signal,
    })
  } catch (err) {
    if (signal?.aborted || isAbortError(err)) {
      return { aborted: true }
    }
    throw err
  }

  if (!response.ok) {
    throw await parseApiError(response)
  }

  if (!response.body) {
    throw new Error('Streaming response body is unavailable.')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let lineBuffer = ''
  let currentEvent = ''
  let dataLines: string[] = []

  const processLine = (rawLine: string) => {
    const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine
    if (line === '') {
      dispatchBlock(currentEvent, dataLines, handlers.onEvent)
      currentEvent = ''
      dataLines = []
      return
    }
    if (line.startsWith(':')) return
    const colonIdx = line.indexOf(':')
    const field = colonIdx === -1 ? line : line.slice(0, colonIdx)
    let value = colonIdx === -1 ? '' : line.slice(colonIdx + 1)
    if (value.startsWith(' ')) value = value.slice(1)

    if (field === 'event') {
      currentEvent = value
    } else if (field === 'data') {
      dataLines.push(value)
    }
  }

  try {
    while (true) {
      if (signal?.aborted) {
        await reader.cancel().catch(() => {})
        return { aborted: true }
      }
      const { value, done } = await reader.read()
      if (done) break
      if (value) {
        lineBuffer += decoder.decode(value, { stream: true })
        let newlineIdx = lineBuffer.indexOf('\n')
        while (newlineIdx !== -1) {
          if (signal?.aborted) {
            await reader.cancel().catch(() => {})
            return { aborted: true }
          }
          const line = lineBuffer.slice(0, newlineIdx)
          lineBuffer = lineBuffer.slice(newlineIdx + 1)
          processLine(line)
          newlineIdx = lineBuffer.indexOf('\n')
        }
      }
    }

    lineBuffer += decoder.decode()
    if (lineBuffer.length > 0) {
      processLine(lineBuffer)
    }
    if (dataLines.length > 0) {
      dispatchBlock(currentEvent, dataLines, handlers.onEvent)
    }
    return { aborted: Boolean(signal?.aborted) }
  } catch (err) {
    if (signal?.aborted || isAbortError(err)) {
      await reader.cancel().catch(() => {})
      return { aborted: true }
    }
    throw err
  } finally {
    reader.releaseLock()
  }
}

function postSse<TEvent>(
  path: string,
  body: unknown,
  handlers: SseStreamHandlers<TEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return readSse<TEvent>(
    path,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    },
    handlers,
    signal,
  )
}

export function tailSessionRun(
  sessionId: string,
  handlers: SseStreamHandlers<ChatStreamEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return readSse<ChatStreamEvent>(
    `/api/sessions/${encodeURIComponent(sessionId)}/run/stream`,
    { method: 'GET' },
    handlers,
    signal,
  )
}

export function streamChat(
  req: ChatStreamRequest,
  handlers: SseStreamHandlers<ChatStreamEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return postSse<ChatStreamEvent>('/api/chat/stream', req, handlers, signal)
}

export function resumeChat(
  req: ChatResumeRequest,
  handlers: SseStreamHandlers<ChatStreamEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return postSse<ChatStreamEvent>('/api/chat/resume', req, handlers, signal)
}

export function streamOnboarding(
  req: OnboardingStreamRequest,
  handlers: SseStreamHandlers<OnboardingStreamEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return postSse<OnboardingStreamEvent>('/api/onboarding/stream', req, handlers, signal)
}

export function resumeOnboarding(
  req: OnboardingResumeRequest,
  handlers: SseStreamHandlers<OnboardingStreamEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return postSse<OnboardingStreamEvent>('/api/onboarding/resume', req, handlers, signal)
}

export function streamSubjectDraft(
  req: SubjectDraftMessageRequest,
  handlers: SseStreamHandlers<SubjectDraftStreamEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return postSse<SubjectDraftStreamEvent>('/api/subject-drafts/stream', req, handlers, signal)
}

export function streamSubjectDraftMessage(
  draftId: string,
  req: SubjectDraftMessageRequest,
  handlers: SseStreamHandlers<SubjectDraftStreamEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return postSse<SubjectDraftStreamEvent>(
    `/api/subject-drafts/${encodeURIComponent(draftId)}/messages`,
    req,
    handlers,
    signal,
  )
}

export function streamSubjectEdit(
  req: SubjectEditStreamRequest,
  handlers: SseStreamHandlers<SubjectDraftStreamEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return postSse<SubjectDraftStreamEvent>('/api/subject-edits/stream', req, handlers, signal)
}

export function streamSubjectEditMessage(
  editId: string,
  req: SubjectEditStreamRequest,
  handlers: SseStreamHandlers<SubjectDraftStreamEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return postSse<SubjectDraftStreamEvent>(
    `/api/subject-edits/${encodeURIComponent(editId)}/messages`,
    req,
    handlers,
    signal,
  )
}

export function streamCoach(
  req: CoachStreamRequest,
  handlers: SseStreamHandlers<CoachStreamEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return postSse<CoachStreamEvent>('/api/coach/stream', req, handlers, signal)
}

export function resumeCoach(
  req: CoachResumeRequest,
  handlers: SseStreamHandlers<CoachStreamEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return postSse<CoachStreamEvent>('/api/coach/resume', req, handlers, signal)
}
