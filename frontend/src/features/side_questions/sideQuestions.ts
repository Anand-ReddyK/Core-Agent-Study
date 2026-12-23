import type {
  SessionTurnOut,
  SideQuestionGroupOut,
  SideQuestionQuoteOut,
} from '../../api/runtimeTypes'

export interface SideQuestionQuote {
  text: string
  turn_id: string | null
}

export interface SideQuestionGroup extends SideQuestionGroupOut {
  title: string
  status: 'open' | 'frozen'
  frozen: boolean
  quote: SideQuestionQuoteOut | null
  firstPosition: number
  turnIds: string[]
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

export function deriveSideQuestionTitle(question: string, quoteText?: string | null): string {
  let source = question.replace(/\s+/g, ' ').trim()
  if (!source && quoteText) source = quoteText.replace(/\s+/g, ' ').trim()
  if (!source) return 'Side question'
  source = source.replace(/^["'`\s]+|["'`\s]+$/g, '')
  if (!source) return 'Side question'
  const words = source.split(' ').slice(0, 8).join(' ').trim()
  let title = words.length > 60 ? `${words.slice(0, 57).trim()}…` : words
  if (!title) title = 'Side question'
  return title
}

export function sideGroupIdForTurn(turn: SessionTurnOut | null | undefined): string | null {
  if (!turn) return null
  const meta = asRecord(turn.metadata)
  if (!meta) return null
  const direct = meta.side_question_group_id
  if (typeof direct === 'string' && direct.trim()) return direct.trim()
  const nested = asRecord(meta.side_question)
  const nestedId = nested?.group_id
  if (typeof nestedId === 'string' && nestedId.trim()) return nestedId.trim()
  return null
}

export function quoteForTurn(turn: SessionTurnOut | null | undefined): SideQuestionQuote | null {
  if (!turn) return null
  const meta = asRecord(turn.metadata)
  if (!meta) return null
  const raw = meta.quote ?? asRecord(meta.side_question)?.quote
  if (typeof raw === 'string' && raw.trim()) return { text: raw.trim(), turn_id: null }
  const record = asRecord(raw)
  if (!record) return null
  const text = typeof record.text === 'string' ? record.text.trim() : ''
  if (!text) return null
  const turnId =
    typeof record.turn_id === 'string' && record.turn_id.trim()
      ? record.turn_id.trim()
      : null
  return { text, turn_id: turnId }
}

export function isSideQuestionTurn(turn: SessionTurnOut): boolean {
  return sideGroupIdForTurn(turn) !== null
}

function hasSuccessfulMainReplyAfter(turns: SessionTurnOut[], afterPosition: number): boolean {
  let sawMainUser = false
  for (const turn of turns) {
    if (isSideQuestionTurn(turn)) continue
    if (turn.position <= afterPosition) continue
    if (turn.role === 'user') {
      sawMainUser = true
      continue
    }
    if (turn.role !== 'assistant' || !sawMainUser) continue
    const meta = asRecord(turn.metadata) ?? {}
    if (!meta.error_code && !meta.aborted) return true
  }
  return false
}

export function buildSideQuestionGroups(
  turns: SessionTurnOut[],
  serverGroups: SideQuestionGroupOut[] | undefined,
  locallyFrozenIds: ReadonlySet<string>,
): SideQuestionGroup[] {
  const serverById = new Map<string, SideQuestionGroupOut>()
  for (const group of serverGroups ?? []) {
    if (group && typeof group.id === 'string') serverById.set(group.id, group)
  }
  const grouped = new Map<
    string,
    {
      turnIds: string[]
      firstPosition: number
      lastPosition: number
      firstQuestion: string
      firstQuote: SideQuestionQuoteOut | null
      anchorTurnId: string | null
    }
  >()
  const orderedTurns = [...turns].sort((a, b) => a.position - b.position)
  for (const turn of orderedTurns) {
    const groupId = sideGroupIdForTurn(turn)
    if (!groupId) continue
    const quote = quoteForTurn(turn)
    const entry = grouped.get(groupId) ?? {
      turnIds: [],
      firstPosition: turn.position,
      lastPosition: turn.position,
      firstQuestion: '',
      firstQuote: null,
      anchorTurnId: quote?.turn_id ?? null,
    }
    entry.turnIds.push(turn.id)
    entry.firstPosition = Math.min(entry.firstPosition, turn.position)
    entry.lastPosition = Math.max(entry.lastPosition, turn.position)
    if (!entry.firstQuestion && turn.role === 'user' && turn.content.trim()) {
      entry.firstQuestion = turn.content.trim()
    }
    if (!entry.firstQuote && quote) entry.firstQuote = quote
    if (!entry.anchorTurnId && quote?.turn_id) entry.anchorTurnId = quote.turn_id
    grouped.set(groupId, entry)
  }

  const ids = new Set<string>([...grouped.keys(), ...serverById.keys()])
  const groups: SideQuestionGroup[] = []
  for (const id of ids) {
    const server = serverById.get(id)
    const local = grouped.get(id)
    const entry = local ?? {
      turnIds: [],
      firstPosition: Number.POSITIVE_INFINITY,
      lastPosition: Number.POSITIVE_INFINITY,
      firstQuestion: '',
      firstQuote: null,
      anchorTurnId: null,
    }
    const frozenFromServer =
      Boolean(server?.frozen) || server?.status === 'frozen' || Boolean(server?.frozen_at)
    const frozenFromLocal = locallyFrozenIds.has(id)
    const frozenFromHistory =
      !server && local ? hasSuccessfulMainReplyAfter(orderedTurns, entry.lastPosition) : false
    const frozen = frozenFromServer || frozenFromLocal || frozenFromHistory
    const quote = server?.quote ?? entry.firstQuote
    groups.push({
      ...(server ?? {}),
      id,
      title: server?.title?.trim() || deriveSideQuestionTitle(entry.firstQuestion, quote?.text),
      status: frozen ? 'frozen' : 'open',
      frozen,
      quote: quote ?? null,
      anchor_turn_id: server?.anchor_turn_id ?? entry.anchorTurnId,
      firstPosition: entry.firstPosition,
      turnIds: entry.turnIds,
    })
  }
  groups.sort((a, b) => {
    if (a.firstPosition !== b.firstPosition) return a.firstPosition - b.firstPosition
    return (a.created_at ?? '').localeCompare(b.created_at ?? '') || a.id.localeCompare(b.id)
  })
  return groups
}

export function turnsForSideGroup(turns: SessionTurnOut[], groupId: string | null): SessionTurnOut[] {
  if (!groupId) return []
  return [...turns]
    .filter((turn) => sideGroupIdForTurn(turn) === groupId)
    .sort((a, b) => a.position - b.position)
}
