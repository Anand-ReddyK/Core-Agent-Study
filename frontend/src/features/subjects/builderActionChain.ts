import type { BuilderDebugEvent, BuilderDebugRunSummary } from '../../api/runtimeTypes'

export interface ActionChainNode {
  event: BuilderDebugEvent
  children: ActionChainNode[]
  depth: number
}

function compareEvents(left: BuilderDebugEvent, right: BuilderDebugEvent): number {
  if (left.seq !== right.seq) return left.seq - right.seq
  if (left.ts !== right.ts) return left.ts < right.ts ? -1 : 1
  return left.id < right.id ? -1 : left.id > right.id ? 1 : 0
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

function asText(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value : null
}

function asBoolean(value: unknown): boolean | null {
  return typeof value === 'boolean' ? value : null
}

function shouldPreferIncoming(
  current: BuilderDebugEvent,
  incoming: BuilderDebugEvent,
): boolean {
  if (current.status !== 'running' && incoming.status === 'running') return false
  return true
}

function mergeEvent(
  current: BuilderDebugEvent,
  incoming: BuilderDebugEvent,
): BuilderDebugEvent {
  const incomingTruncation = incoming.truncation ?? {}
  const hasIncomingTruncation = Object.keys(incomingTruncation).length > 0
  return {
    ...current,
    ...incoming,
    input: incoming.input !== undefined ? incoming.input : current.input,
    action: incoming.action !== undefined ? incoming.action : current.action,
    output: incoming.output !== undefined ? incoming.output : current.output,
    metadata: {
      ...(current.metadata ?? {}),
      ...(incoming.metadata ?? {}),
    },
    truncation: hasIncomingTruncation
      ? incomingTruncation
      : current.truncation ?? {},
    truncated: incoming.truncated ?? (hasIncomingTruncation ? true : current.truncated),
    truncated_fields:
      incoming.truncated_fields && incoming.truncated_fields.length > 0
        ? incoming.truncated_fields
        : current.truncated_fields ?? [],
  }
}

/**
 * Upsert ordering rule for persisted vs live Builder debug events: live updates
 * replace events with the same id/seq, but a stale "running" update never
 * regresses an event that is already closed (ok/error/aborted).
 */
export function mergeBuilderDebugEvents(
  baseEvents: BuilderDebugEvent[],
  liveEvents: BuilderDebugEvent[] = [],
): BuilderDebugEvent[] {
  const merged = new Map<string, BuilderDebugEvent>()
  for (const event of baseEvents) merged.set(event.id, event)
  for (const event of liveEvents) {
    const current = merged.get(event.id)
    if (!current) {
      merged.set(event.id, event)
      continue
    }
    if (shouldPreferIncoming(current, event)) {
      merged.set(event.id, mergeEvent(current, event))
    }
  }
  return [...merged.values()].sort(compareEvents)
}

function statusFromRunEnd(event: BuilderDebugEvent): string | null {
  const metadata = asRecord(event.metadata) ?? {}
  const action = asRecord(event.action) ?? {}
  const output = asRecord(event.output) ?? {}
  const explicit =
    asText(metadata.status) ?? asText(action.status) ?? asText(output.status)
  if (explicit) return explicit
  if (event.status === 'aborted') return 'aborted'
  if (event.status === 'error') return 'failed'
  if (event.status === 'ok') return 'completed'
  return event.status
}

export function deriveBuilderRunSummaryFromEvents(
  runId: string,
  events: BuilderDebugEvent[],
  fallback: {
    mode: 'create' | 'edit'
    recordId: string | null
    existing?: BuilderDebugRunSummary | null
  },
): BuilderDebugRunSummary {
  const sorted = [...events].sort(compareEvents)
  const first = sorted[0]
  const existing = fallback.existing ?? null
  const userEvent = sorted.find((event) => event.kind === 'user_message') ?? null
  const llmEvent = sorted.find((event) => event.kind === 'llm_attempt') ?? null
  const endEvent =
    [...sorted].reverse().find((event) => event.kind === 'run_end') ?? null

  const userInput = asRecord(userEvent?.input) ?? {}
  const userAction = asRecord(userEvent?.action) ?? {}
  const userMetadata = asRecord(userEvent?.metadata) ?? {}
  const llmInput = asRecord(llmEvent?.input) ?? {}
  const llmAction = asRecord(llmEvent?.action) ?? {}
  const endInput = asRecord(endEvent?.input) ?? {}
  const endAction = asRecord(endEvent?.action) ?? {}
  const endOutput = asRecord(endEvent?.output) ?? {}
  const endMetadata = asRecord(endEvent?.metadata) ?? {}

  const status = endEvent
    ? statusFromRunEnd(endEvent) ?? 'completed'
    : existing &&
        ['completed', 'failed', 'aborted'].includes(existing.status)
      ? existing.status
      : 'running'
  const action =
    asText(userMetadata.action) ??
    asText(userAction.action) ??
    (userEvent ? asText(userEvent.name) : null) ??
    asText(existing?.action) ??
    null
  const providerId =
    asText(userMetadata.provider_id) ??
    asText(userInput.provider_id) ??
    asText(userAction.provider_id) ??
    asText(llmInput.provider_id) ??
    asText(llmAction.provider_id) ??
    asText(endMetadata.provider_id) ??
    asText(existing?.provider_id) ??
    null
  const modelId =
    asText(userMetadata.model_id) ??
    asText(userInput.model_id) ??
    asText(userAction.model_id) ??
    asText(llmInput.model_id) ??
    asText(llmAction.model_id) ??
    asText(endMetadata.model_id) ??
    asText(existing?.model_id) ??
    null
  const errorCode =
    (endEvent
      ? asText(endMetadata.error_code) ??
        asText(endAction.error_code) ??
        asText(endOutput.error_code)
      : null) ??
    (existing?.error_code ?? null)
  const errorMessage =
    (endEvent
      ? asText(endMetadata.error_message) ??
        asText(endAction.error_message) ??
        asText(endOutput.error_message)
      : null) ??
    (existing?.error_message ?? null)
  const aborted =
    (endEvent
      ? asBoolean(endMetadata.aborted) ??
        asBoolean(endAction.aborted) ??
        asBoolean(endOutput.aborted) ??
        endEvent.status === 'aborted'
      : null) ??
    existing?.aborted ??
    false
  const interrupted =
    (endEvent
      ? asBoolean(endMetadata.interrupted) ??
        asBoolean(endAction.interrupted) ??
        asBoolean(endOutput.interrupted)
      : null) ??
    existing?.interrupted ??
    false

  return {
    run_id: runId,
    record_id:
      asText(userMetadata.record_id) ??
      asText(endInput.record_id) ??
      existing?.record_id ??
      fallback.recordId,
    mode:
      asText(userMetadata.mode) ??
      asText(endInput.mode) ??
      existing?.mode ??
      fallback.mode,
    subject_id:
      asText(userMetadata.subject_id) ??
      asText(endInput.subject_id) ??
      existing?.subject_id ??
      null,
    action,
    status,
    started_at: first?.ts ?? existing?.started_at ?? '',
    finished_at: endEvent?.ts ?? (endEvent ? existing?.finished_at ?? null : null),
    duration_ms:
      endEvent
        ? endEvent.duration_ms ??
          (typeof endOutput.duration_ms === 'number'
            ? endOutput.duration_ms
            : null)
        : existing?.duration_ms ?? null,
    provider_id: providerId,
    model_id: modelId,
    debug_captured:
      sorted.length > 0
        ? sorted.some((event) => event.payload_captured)
        : Boolean(existing?.debug_captured),
    event_count: sorted.length || existing?.event_count || 0,
    aborted,
    interrupted,
    error_code: errorCode,
    error_message: errorMessage,
    metadata: {
      ...(existing?.metadata ?? {}),
      ...(endEvent ? endMetadata : {}),
    },
  }
}

/**
 * Merge persisted run summaries with synthetic/overlaid run summaries derived
 * from live debug events. Persisted order is preserved and live-only runs are
 * appended oldest-seen to newest-seen, so the newest run is always last.
 */
export function mergeBuilderDebugRuns(
  persistedRuns: BuilderDebugRunSummary[],
  liveEvents: BuilderDebugEvent[],
  fallback: { mode: 'create' | 'edit'; recordId: string | null },
): BuilderDebugRunSummary[] {
  if (liveEvents.length === 0) return persistedRuns
  const liveByRun = new Map<string, BuilderDebugEvent[]>()
  for (const event of liveEvents) {
    const group = liveByRun.get(event.run_id)
    if (group) group.push(event)
    else liveByRun.set(event.run_id, [event])
  }
  const next = persistedRuns.map((run) => ({ ...run }))
  const indexById = new Map(next.map((run, index) => [run.run_id, index]))

  for (const [runId, rawEvents] of liveByRun) {
    const events = mergeBuilderDebugEvents([], rawEvents)
    const existingIndex = indexById.get(runId)
    const existing = existingIndex === undefined ? null : next[existingIndex]
    const liveSummary = deriveBuilderRunSummaryFromEvents(runId, events, {
      mode: fallback.mode,
      recordId: fallback.recordId,
      existing,
    })
    if (existing && existingIndex !== undefined) {
      next[existingIndex] = {
        ...existing,
        ...liveSummary,
        record_id: existing.record_id ?? liveSummary.record_id,
        mode: existing.mode ?? liveSummary.mode,
        subject_id: existing.subject_id ?? liveSummary.subject_id,
        action: liveSummary.action ?? existing.action,
        provider_id: liveSummary.provider_id ?? existing.provider_id,
        model_id: liveSummary.model_id ?? existing.model_id,
        started_at: existing.started_at || liveSummary.started_at,
        metadata: {
          ...(existing.metadata ?? {}),
          ...(liveSummary.metadata ?? {}),
        },
      }
    } else {
      indexById.set(runId, next.length)
      next.push(liveSummary)
    }
  }
  return next
}

export function buildActionChainTree(events: BuilderDebugEvent[]): ActionChainNode[] {
  const sorted = [...events].sort(compareEvents)
  const nodes = new Map<string, ActionChainNode>()
  for (const event of sorted) {
    nodes.set(event.id, { event, children: [], depth: 0 })
  }
  const roots: ActionChainNode[] = []
  for (const event of sorted) {
    const node = nodes.get(event.id)!
    const parent = event.parent_id ? nodes.get(event.parent_id) : null
    if (parent && parent !== node && !parent.children.includes(node)) {
      const visited = new Set<ActionChainNode>()
      let cursor: ActionChainNode | null = parent
      let cycle = false
      while (cursor) {
        if (cursor === node || visited.has(cursor)) {
          cycle = true
          break
        }
        visited.add(cursor)
        const nextParentId: string | null = cursor.event.parent_id
        cursor = nextParentId ? nodes.get(nextParentId) ?? null : null
      }
      if (!cycle) {
        parent.children.push(node)
        continue
      }
    }
    roots.push(node)
  }
  const assignDepth = (node: ActionChainNode, depth: number) => {
    node.depth = depth
    for (const child of node.children) assignDepth(child, depth + 1)
  }
  for (const root of roots) assignDepth(root, 0)
  return roots
}
