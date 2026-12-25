type AnyRecord = Record<string, any>

export interface SourcePatchValidationError {
  code: string
  field: string
  message: string
}

export interface SourcePatchValidationBody {
  detail: string
  error: { code: string; message: string; field?: string }
  validation_errors: SourcePatchValidationError[]
}

function asText(value: unknown): string {
  if (value === null || value === undefined) return ''
  return String(value).trim()
}

export function validateSourceDraft(
  draft: { sources?: unknown },
): SourcePatchValidationBody | null {
  const rawSources = Array.isArray(draft?.sources) ? draft.sources : []
  const errors: SourcePatchValidationError[] = []
  const counts = new Map<string, number>()
  rawSources.forEach((raw, index) => {
    const source = raw && typeof raw === 'object' ? (raw as AnyRecord) : {}
    const id = asText(source.id)
    if (!id) {
      errors.push({
        code: 'SOURCE_ID_REQUIRED',
        field: `draft.sources[${index}].id`,
        message: 'Every source needs a nonempty string id.',
      })
      return
    }
    counts.set(id, (counts.get(id) ?? 0) + 1)
  })
  for (const [id, count] of counts) {
    if (count > 1) {
      errors.push({
        code: 'DUPLICATE_SOURCE_ID',
        field: 'draft.sources',
        message: `Duplicate source ID '${id}'.`,
      })
    }
  }
  if (errors.length === 0) return null
  const message = errors.map((error) => error.message).join('; ')
  return {
    detail: message,
    error: {
      code: 'DRAFT_VALIDATION_ERROR',
      message,
      field: errors[0].field,
    },
    validation_errors: errors,
  }
}

function locationsCompatible(left: AnyRecord, right: AnyRecord): boolean {
  for (const key of ['url', 'local_path']) {
    const leftValue = asText(left[key])
    const rightValue = asText(right[key])
    if (leftValue && rightValue && leftValue !== rightValue) return false
  }
  const leftUrl = asText(left.url)
  const rightUrl = asText(right.url)
  const leftPath = asText(left.local_path)
  const rightPath = asText(right.local_path)
  if (leftUrl && !rightUrl && rightPath) return false
  if (rightUrl && !leftUrl && leftPath) return false
  if (leftPath && !rightPath && rightUrl) return false
  if (rightPath && !leftPath && leftUrl) return false
  return true
}

function renameMap(oldSources: AnyRecord[], newSources: AnyRecord[]): Record<string, string> {
  const oldIds = oldSources.map((source) => asText(source.id))
  const newIds = newSources.map((source) => asText(source.id))
  const oldSet = new Set(oldIds.filter(Boolean))
  const newSet = new Set(newIds.filter(Boolean))
  const mapping: Record<string, string> = {}
  for (let index = 0; index < Math.min(oldIds.length, newIds.length); index += 1) {
    const oldId = oldIds[index]
    const newId = newIds[index]
    if (!oldId || !newId || oldId === newId) continue
    if (newSet.has(oldId) || oldSet.has(newId)) continue
    if (oldIds.filter((id) => id === oldId).length > 1) continue
    if (newIds.filter((id) => id === newId).length > 1) continue
    mapping[oldId] = newId
  }
  return mapping
}

function remapIdList(value: unknown, mapping: Record<string, string>): unknown {
  if (!Array.isArray(value)) return value
  return value.map((item) =>
    typeof item === 'string' && mapping[asText(item)] ? mapping[asText(item)] : item,
  )
}

function remapNestedSourceIds(value: unknown, mapping: Record<string, string>): unknown {
  if (Array.isArray(value)) {
    return value.map((item) => remapNestedSourceIds(item, mapping))
  }
  if (!value || typeof value !== 'object') return value
  const result: AnyRecord = {}
  for (const [key, item] of Object.entries(value as AnyRecord)) {
    if (key === 'source_ids' && Array.isArray(item)) {
      result[key] = remapIdList(item, mapping)
    } else if (
      key === 'source_id' &&
      typeof item === 'string' &&
      mapping[asText(item)]
    ) {
      result[key] = mapping[asText(item)]
    } else {
      result[key] = remapNestedSourceIds(item, mapping)
    }
  }
  return result
}

function remapSourceEntries(
  items: unknown,
  mapping: Record<string, string>,
): unknown {
  if (!Array.isArray(items)) return items
  return items.map((raw) => {
    if (!raw || typeof raw !== 'object') return raw
    const entry = { ...(raw as AnyRecord) }
    for (const key of ['source_id', 'id']) {
      const value = asText(entry[key])
      if (value && mapping[value]) entry[key] = mapping[value]
    }
    return entry
  })
}

function sourceIsRead(source: AnyRecord, readSources: AnyRecord[]): boolean {
  const sid = asText(source.id)
  const url = asText(source.url)
  if (sid) {
    const record = readSources.find(
      (item) => asText(item.source_id || item.id) === sid,
    )
    if (record) return locationsCompatible(source, record)
  }
  if (url) {
    const record = readSources.find(
      (item) => asText(item.url) === url && locationsCompatible(source, item),
    )
    if (record) return true
  }
  return false
}

export function mirrorSourcePatch(
  previousDraft: { sources?: unknown; topics?: unknown },
  nextDraft: { sources?: unknown; topics?: unknown },
  state: {
    read_sources?: unknown
    search_sources?: unknown
    research?: AnyRecord | null
  },
  proposals?: AnyRecord[] | null,
): void {
  const oldSources = (Array.isArray(previousDraft?.sources) ? previousDraft.sources : []).filter(
    (source): source is AnyRecord => Boolean(source) && typeof source === 'object',
  )
  const newSources = (Array.isArray(nextDraft?.sources) ? nextDraft.sources : []).filter(
    (source): source is AnyRecord => Boolean(source) && typeof source === 'object',
  )
  const mapping = renameMap(oldSources, newSources)

  if (Object.keys(mapping).length > 0) {
    const oldById = new Map(
      oldSources.map((source) => [asText(source.id), source] as const),
    )
    for (const source of newSources) {
      const currentId = asText(source.id)
      const oldId = Object.entries(mapping).find(([, next]) => next === currentId)?.[0]
      const oldSource = oldId ? oldById.get(oldId) : undefined
      if (!oldSource || !locationsCompatible(oldSource, source)) continue
      for (const key of ['read', 'local_path', 'snippet', 'kind', 'provenance']) {
        if (key in oldSource && !(key in source)) source[key] = oldSource[key]
      }
    }
    for (const topic of (nextDraft.topics as AnyRecord[] | undefined) ?? []) {
      for (const sub of (topic?.subtopics as AnyRecord[] | undefined) ?? []) {
        if (Array.isArray(sub?.source_ids)) {
          sub.source_ids = remapIdList(sub.source_ids, mapping)
        }
      }
    }
    if (Array.isArray(state.read_sources)) {
      state.read_sources = remapSourceEntries(state.read_sources, mapping)
    }
    if (Array.isArray(state.search_sources)) {
      state.search_sources = remapSourceEntries(state.search_sources, mapping)
    }
    if (state.research && typeof state.research === 'object') {
      if (Array.isArray(state.research.read_sources)) {
        state.research.read_sources = remapSourceEntries(
          state.research.read_sources,
          mapping,
        )
      }
      if (Array.isArray(state.research.search_sources)) {
        state.research.search_sources = remapSourceEntries(
          state.research.search_sources,
          mapping,
        )
      }
    }
    for (const proposal of proposals ?? []) {
      if (!['pending', 'accepted'].includes(String(proposal.status))) continue
      if (Array.isArray(proposal.source_ids)) {
        proposal.source_ids = remapIdList(proposal.source_ids, mapping)
      }
      if (Array.isArray(proposal.reviewed_source_ids)) {
        proposal.reviewed_source_ids = remapIdList(proposal.reviewed_source_ids, mapping)
      }
      if (Array.isArray(proposal.effective_source_ids)) {
        proposal.effective_source_ids = remapIdList(
          proposal.effective_source_ids,
          mapping,
        )
      }
      for (const key of ['value', 'user_value', 'accepted_value']) {
        if (proposal[key] !== null && proposal[key] !== undefined) {
          proposal[key] = remapNestedSourceIds(proposal[key], mapping)
        }
      }
      if (String(proposal.section) === 'sources') {
        const value = proposal.value
        const items = Array.isArray(value) ? value : [value]
        for (const item of items) {
          if (
            item &&
            typeof item === 'object' &&
            mapping[asText((item as AnyRecord).id)]
          ) {
            ;(item as AnyRecord).id = mapping[asText((item as AnyRecord).id)]
          }
        }
      }
    }
  }

  const readSources = (
    Array.isArray(state.read_sources) ? state.read_sources : []
  ).filter((item): item is AnyRecord => Boolean(item) && typeof item === 'object')
  for (const source of newSources) {
    source.read = sourceIsRead(source, readSources)
  }
}
