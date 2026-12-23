const TRAILING_CONTINUATION_RE = /\[\[continue\]\][ \t]*$/i
const FENCE_OPEN_RE = /^ {0,3}(`{3,}|~{3,})(.*)$/
const FENCE_CLOSE_RE = /^ {0,3}(`{3,}|~{3,})[ \t]*$/
const INDENTED_CODE_RE = /^(?: {4,}|\t)/
const MID_LINE_HEADING_RE = /([ \t]+|[.!?;:][ \t]*)(#{1,6}[ \t]+\S)/g

interface TextPart {
  code: boolean
  text: string
  start: number
}

function findClosingBackticks(line: string, start: number, runLength: number): number {
  let index = start
  while (index < line.length) {
    const candidate = line.indexOf('`', index)
    if (candidate === -1) return -1
    let run = 1
    while (line[candidate + run] === '`') run += 1
    if (run === runLength) return candidate
    index = candidate + run
  }
  return -1
}

function splitInlineCode(line: string): TextPart[] {
  const parts: TextPart[] = []
  let index = 0
  while (index < line.length) {
    if (line[index] === '`') {
      let run = 1
      while (line[index + run] === '`') run += 1
      const close = findClosingBackticks(line, index + run, run)
      if (close === -1) {
        parts.push({ code: true, text: line.slice(index), start: index })
        break
      }
      const end = close + run
      parts.push({ code: true, text: line.slice(index, end), start: index })
      index = end
      continue
    }
    const next = line.indexOf('`', index)
    const end = next === -1 ? line.length : next
    parts.push({ code: false, text: line.slice(index, end), start: index })
    index = end
  }
  return parts
}

function mapOutsideInlineCode(
  line: string,
  transform: (text: string, start: number) => string,
): string {
  return splitInlineCode(line)
    .map((part) => (part.code ? part.text : transform(part.text, part.start)))
    .join('')
}

function normalizeHeadings(text: string, partStart: number, fullLine: string): string {
  return text.replace(
    MID_LINE_HEADING_RE,
    (match, prefix: string, heading: string, offset: number) => {
      const markerStart = partStart + offset + prefix.length
      const beforeMarker = fullLine.slice(0, markerStart)
      if (/^ {0,3}$/.test(beforeMarker)) {
        return match
      }
      const keptPunctuation = /^[ \t]+$/.test(prefix)
        ? ''
        : prefix.replace(/[ \t]+$/, '')
      return `${keptPunctuation}\n\n${heading}`
    },
  )
}

function stripTrailingContinuationMarker(line: string): {
  line: string
  hadMarker: boolean
} {
  const parts = splitInlineCode(line)
  let hadMarker = false
  const stripped = parts
    .map((part, index) => {
      if (part.code || index !== parts.length - 1) return part.text
      const match = part.text.match(TRAILING_CONTINUATION_RE)
      if (!match) return part.text
      hadMarker = true
      return part.text.slice(0, match.index)
    })
    .join('')
  return { line: hadMarker ? stripped.replace(/[ \t]+$/, '') : stripped, hadMarker }
}

function lineEndsWithContinuationMarker(line: string): boolean {
  const parts = splitInlineCode(line)
  const last = parts[parts.length - 1]
  return Boolean(last && !last.code && TRAILING_CONTINUATION_RE.test(last.text))
}

export function normalizeChatMarkdown(raw: string): string {
  const lines = raw.split('\n')
  const output: string[] = []
  let fence: { char: string; length: number } | null = null

  for (const originalLine of lines) {
    const cr = originalLine.endsWith('\r') ? '\r' : ''
    const line = cr ? originalLine.slice(0, -1) : originalLine

    if (fence) {
      output.push(originalLine)
      const closing = line.match(FENCE_CLOSE_RE)
      if (closing && closing[1][0] === fence.char && closing[1].length >= fence.length) {
        fence = null
      }
      continue
    }

    const opening = line.match(FENCE_OPEN_RE)
    if (opening) {
      fence = { char: opening[1][0], length: opening[1].length }
      output.push(originalLine)
      continue
    }

    if (INDENTED_CODE_RE.test(line)) {
      output.push(originalLine)
      continue
    }

    const stripped = stripTrailingContinuationMarker(line)
    if (stripped.hadMarker && stripped.line.trim() === '') {
      continue
    }
    const normalized = mapOutsideInlineCode(stripped.line, (text, start) =>
      normalizeHeadings(text, start, stripped.line),
    )
    output.push(`${normalized}${cr}`)
  }

  return output.join('\n')
}

export function hasPendingContinuation(content: string | null | undefined): boolean {
  if (!content) return false
  let fence: { char: string; length: number } | null = null
  let pending = false
  for (const rawLine of content.split('\n')) {
    const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine
    if (fence) {
      const closing = line.match(FENCE_CLOSE_RE)
      if (closing && closing[1][0] === fence.char && closing[1].length >= fence.length) {
        fence = null
      }
      continue
    }
    const opening = line.match(FENCE_OPEN_RE)
    if (opening) {
      fence = { char: opening[1][0], length: opening[1].length }
      pending = false
      continue
    }
    if (INDENTED_CODE_RE.test(line)) continue
    if (line.trim() === '') continue
    pending = lineEndsWithContinuationMarker(line)
  }
  return pending
}
