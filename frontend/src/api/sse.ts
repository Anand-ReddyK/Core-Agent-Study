import { parseApiError } from './client'
import type { ChatResumeRequest, ChatStreamEvent, ChatStreamRequest } from './runtimeTypes'

const KNOWN_EVENTS = new Set<ChatStreamEvent['type']>([
  'token',
  'thinking',
  'tool:start',
  'tool:end',
  'artifact',
  'interrupt',
  'final',
  'done',
  'error',
])

export interface SseStreamHandlers {
  onEvent: (event: ChatStreamEvent) => void
}

export interface SseStreamResult {
  aborted: boolean
}

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException
    ? err.name === 'AbortError'
    : err instanceof Error && err.name === 'AbortError'
}

function dispatchBlock(
  eventName: string,
  dataLines: string[],
  onEvent: (event: ChatStreamEvent) => void,
) {
  if (dataLines.length === 0) return
  const rawType = (eventName || 'message').trim()
  if (!KNOWN_EVENTS.has(rawType as ChatStreamEvent['type'])) return
  const payloadText = dataLines.join('\n')
  const parsed = JSON.parse(payloadText) as unknown
  onEvent({ type: rawType, data: parsed } as ChatStreamEvent)
}

async function postSse(
  path: string,
  body: unknown,
  handlers: SseStreamHandlers,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  let response: Response
  try {
    response = await fetch(path, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'text/event-stream',
      },
      body: JSON.stringify(body),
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

export function streamChat(
  req: ChatStreamRequest,
  handlers: SseStreamHandlers,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return postSse('/api/chat/stream', req, handlers, signal)
}

export function resumeChat(
  req: ChatResumeRequest,
  handlers: SseStreamHandlers,
  signal?: AbortSignal,
): Promise<SseStreamResult> {
  return postSse('/api/chat/resume', req, handlers, signal)
}
