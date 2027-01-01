import { ApiError, parseApiError } from './client'
import type {
  ChatResumeRequest,
  ChatStreamEvent,
  ChatStreamRequest,
  CoachResumeRequest,
  CoachStreamEvent,
  CoachStreamRequest,
  SubjectDraftMessageRequest,
  SubjectDraftStreamEvent,
  SubjectEditStreamRequest,
} from './runtimeTypes'

const KNOWN_EVENTS = new Set<string>([
  'stage',
  'token',
  'thinking',
  'model:replace',
  'tool:start',
  'tool:end',
  'artifact',
  'verification',
  'interrupt',
  'interaction',
  'progress',
  'final',
  'done',
  'error',
  'debug',
])

export interface SseStreamHandlers<TEvent = ChatStreamEvent> {
  onEvent: (event: TEvent) => void
}

export interface SseStreamResult {
  aborted: boolean
  snapshotRequired?: boolean
  submissionUnconfirmed?: boolean
}

interface StreamCursor {
  runId: string
  attemptId: string
  sequence: number
}

interface ChatStreamProgress {
  cursor?: StreamCursor
  done: boolean
}

class StreamDisconnected extends Error {}
export class StreamSnapshotRequired extends Error {}

function parseStreamCursor(value: string): StreamCursor | undefined {
  const match = /^([^:]+):([^:]+):([0-9]+)$/.exec(value)
  if (!match) return undefined
  const [, runId, attemptId, rawSequence] = match
  const sequence = Number(rawSequence)
  if (Number.isSafeInteger(sequence)) return { runId, attemptId, sequence }
}

function sameStreamAttempt(left: StreamCursor, right: StreamCursor): boolean {
  return left.runId === right.runId && left.attemptId === right.attemptId
}

function serializeStreamCursor({ runId, attemptId, sequence }: StreamCursor): string {
  return `${runId}:${attemptId}:${sequence}`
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
  chat?: ChatStreamProgress,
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
    if (chat && (chat.cursor || err instanceof TypeError)) throw new StreamDisconnected()
    throw err
  }

  if (!response.ok) {
    throw await parseApiError(response)
  }

  if (response.status === 204 && !chat) return { aborted: false }

  if (!response.body) {
    if (chat?.cursor) throw new StreamDisconnected()
    throw new Error('Streaming response body is unavailable.')
  }
  if (chat && (response.status !== 200 ||
      response.headers.get('Content-Type')?.split(';', 1)[0].trim().toLowerCase() !== 'text/event-stream')) {
    await response.body.cancel().catch(() => {})
    throw new Error('Invalid chat event stream response.')
  }

  const streamCursor = response.headers.get('X-Stream-Cursor')
  if (chat && streamCursor !== null) {
    const advertised = parseStreamCursor(streamCursor)
    if (!advertised || (chat.cursor && !sameStreamAttempt(chat.cursor, advertised))) {
      await response.body.cancel().catch(() => {})
      throw new StreamSnapshotRequired()
    }
    // The header identifies the stream; only consumed frames advance the replay cursor.
    // With no Last-Event-ID, the server starts the body at the beginning.
    chat.cursor ??= { ...advertised, sequence: 0 }
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let lineBuffer = ''
  let skipLeadingLf = false
  let currentEvent = ''
  let currentId = ''
  let dataLines: string[] = []

  const dispatch = () => {
    const cursor = chat?.cursor
    if (chat && currentEvent === 'stream:reset') throw new StreamSnapshotRequired()
    if (chat && cursor && dataLines.length > 0) {
      // The replay API requires a fresh sequence on each numbered SSE frame.
      const next = parseStreamCursor(currentId)
      if (!next) throw new StreamSnapshotRequired()
      if (!sameStreamAttempt(cursor, next) || next.sequence <= cursor.sequence) return
      if (next.sequence !== cursor.sequence + 1) throw new StreamSnapshotRequired()
      chat.cursor = next
      if (currentEvent === 'done') chat.done = true
    }
    if (chat && currentEvent === 'progress' && dataLines.length > 0) {
      let data: unknown = null
      try {
        data = JSON.parse(dataLines.join('\n'))
      } catch {
        // Let the workflow decide whether an unusable progress frame requires a durable read.
      }
      handlers.onEvent({ type: 'progress', data, runId: cursor?.runId } as TEvent)
      return
    }
    dispatchBlock(currentEvent, dataLines, handlers.onEvent)
  }

  const processLine = (line: string) => {
    if (line === '') {
      dispatch()
      currentEvent = ''
      currentId = ''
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
    } else if (field === 'id' && !value.includes('\0')) {
      currentId = value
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
      const { value, done } = await reader.read().catch((err: unknown) => {
        if (chat?.cursor && !isAbortError(err)) throw new StreamDisconnected()
        throw err
      })
      if (done) break
      if (value) {
        const text = decoder.decode(value, { stream: true })
        if (text.length === 0) continue
        lineBuffer += skipLeadingLf && text.startsWith('\n') ? text.slice(1) : text
        skipLeadingLf = false
        let newlineIdx = lineBuffer.search(/[\r\n]/)
        while (newlineIdx !== -1) {
          if (signal?.aborted) {
            await reader.cancel().catch(() => {})
            return { aborted: true }
          }
          const line = lineBuffer.slice(0, newlineIdx)
          const carriageReturn = lineBuffer[newlineIdx] === '\r'
          const next = lineBuffer[newlineIdx + 1]
          skipLeadingLf = carriageReturn && next === undefined
          lineBuffer = lineBuffer.slice(newlineIdx + (carriageReturn && next === '\n' ? 2 : 1))
          processLine(line)
          newlineIdx = lineBuffer.search(/[\r\n]/)
        }
      }
    }

    // Only a blank line dispatches an event; EOF can arrive halfway through a frame.
    if (!signal?.aborted && chat?.cursor && !chat.done) throw new StreamDisconnected()
    return { aborted: Boolean(signal?.aborted) }
  } catch (err) {
    await reader.cancel().catch(() => {})
    if (signal?.aborted || isAbortError(err)) return { aborted: true }
    throw err
  } finally {
    reader.releaseLock()
  }
}

function postOptions(body: unknown): RequestInit {
  return {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }
}

function postSse<TEvent>(
  path: string, body: unknown, handlers: SseStreamHandlers<TEvent>, signal?: AbortSignal,
): Promise<SseStreamResult> {
  return readSse(path, postOptions(body), handlers, signal)
}

async function followChat(
  sessionId: string,
  startPath: string,
  startOptions: RequestInit,
  handlers: SseStreamHandlers,
  signal?: AbortSignal,
  initialCursor?: string | null,
): Promise<SseStreamResult> {
  const replayPath = `/api/sessions/${encodeURIComponent(sessionId)}/run/stream`
  const chat: ChatStreamProgress = {
    cursor: initialCursor ? parseStreamCursor(initialCursor) : undefined,
    done: false,
  }
  let submissionUnconfirmed = false
  for (let reconnects = 0; reconnects <= 3 && !signal?.aborted; reconnects += 1) {
    const cursor = chat.cursor
    const requestedCursor = cursor ? serializeStreamCursor(cursor) : undefined
    const reattaching = reconnects > 0 || requestedCursor !== undefined
    try {
      return await readSse(
        reattaching ? replayPath : startPath,
        reattaching
          ? { method: 'GET', headers: requestedCursor ? { 'Last-Event-ID': requestedCursor } : undefined }
          : startOptions,
        handlers, signal, chat,
      )
    } catch (err) {
      if (signal?.aborted) return { aborted: true }
      if (!reattaching && startOptions.method === 'POST' && err instanceof StreamDisconnected && !chat.cursor) {
        submissionUnconfirmed = true
      }
      if (
        err instanceof StreamSnapshotRequired ||
        (err instanceof ApiError && requestedCursor && err.code === 'STREAM_CURSOR_EXPIRED')
      ) {
        return { aborted: false, snapshotRequired: true, submissionUnconfirmed }
      }
      if (!(err instanceof StreamDisconnected) &&
          !(reattaching && err instanceof ApiError && err.code === 'NO_ACTIVE_RUN')) {
        throw err
      }
      if (reconnects > 0 && reconnects < 3) {
        await new Promise((resolve) => setTimeout(resolve, 250 * reconnects))
      }
    }
  }
  return { aborted: Boolean(signal?.aborted), snapshotRequired: !signal?.aborted, submissionUnconfirmed }
}

export function tailSessionRun(
  sessionId: string,
  handlers: SseStreamHandlers<ChatStreamEvent>,
  signal?: AbortSignal,
  initialCursor?: string | null,
): Promise<SseStreamResult> {
  return followChat(
    sessionId, `/api/sessions/${encodeURIComponent(sessionId)}/run/stream`,
    { method: 'GET' }, handlers, signal, initialCursor,
  )
}

export function streamChat(
  req: ChatStreamRequest,
  handlers: SseStreamHandlers<ChatStreamEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return followChat(req.session_id, '/api/chat/stream', postOptions(req), handlers, signal)
}

export function resumeChat(
  req: ChatResumeRequest,
  handlers: SseStreamHandlers<ChatStreamEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return followChat(req.session_id, '/api/chat/resume', postOptions(req), handlers, signal)
}

export function streamSubjectDraft(
  req: SubjectDraftMessageRequest,
  handlers: SseStreamHandlers<SubjectDraftStreamEvent>,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return postSse<SubjectDraftStreamEvent>('/api/subject-drafts/stream', req, handlers, signal)
}

export function streamBuilderContinuation(
  isEdit: boolean, draftId: string, proposalId: string,
  handlers: SseStreamHandlers<SubjectDraftStreamEvent>, signal?: AbortSignal,
): Promise<SseStreamResult> {
  const collection = isEdit ? 'subject-edits' : 'subject-drafts'
  return postSse(
    `/api/${collection}/${encodeURIComponent(draftId)}/continuations/${encodeURIComponent(proposalId)}`,
    {}, handlers, signal,
  )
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
