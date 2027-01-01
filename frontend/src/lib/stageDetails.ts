import type {
  EvidenceCoverage,
  EvidenceDefect,
  SearchErrorPayload,
  StageDetails,
} from '../api/runtimeTypes'

function asRecord(value: unknown): Record<string, unknown> | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  return value as Record<string, unknown>
}

function readSearchErrors(value: unknown): SearchErrorPayload[] | undefined {
  if (!Array.isArray(value)) return undefined
  const errors: SearchErrorPayload[] = []
  for (const raw of value) {
    const item = asRecord(raw)
    if (!item) continue
    const code = typeof item.code === 'string' && item.code.trim() ? item.code.trim() : undefined
    const message = typeof item.message === 'string' && item.message.trim()
      ? item.message
      : undefined
    if (!code && !message) continue
    const error: SearchErrorPayload = {
      code: code ?? 'error',
      message: message ?? 'Search request failed.',
    }
    if (typeof item.provider === 'string' && item.provider.trim()) {
      error.provider = item.provider
    } else if (item.provider === null) {
      error.provider = null
    }
    if (typeof item.status_code === 'number' && Number.isFinite(item.status_code)) {
      error.status_code = item.status_code
    } else if (item.status_code === null) {
      error.status_code = null
    }
    if (typeof item.settings_url === 'string') {
      error.settings_url = item.settings_url
    } else if (item.settings_url === null) {
      error.settings_url = null
    }
    errors.push(error)
  }
  return errors
}

function readEvidenceCoverage(value: unknown): EvidenceCoverage | undefined {
  const item = asRecord(value)
  if (!item) return undefined
  const coverage: EvidenceCoverage = {}
  let recognized = false
  if (typeof item.stop_reason === 'string' && item.stop_reason.trim()) {
    coverage.stop_reason = item.stop_reason
    recognized = true
  }
  if (Array.isArray(item.missing_target_ids)) {
    coverage.missing_target_ids = item.missing_target_ids.filter(
      (target): target is string => typeof target === 'string',
    )
    recognized = true
  }
  const passagesRaw = asRecord(item.passages_by_target)
  if (passagesRaw) {
    const passages: Record<string, string[]> = {}
    for (const [targetId, passageIds] of Object.entries(passagesRaw)) {
      if (!Array.isArray(passageIds)) continue
      passages[targetId] = passageIds.filter(
        (passageId): passageId is string => typeof passageId === 'string',
      )
    }
    coverage.passages_by_target = passages
    recognized = true
  }
  return recognized ? coverage : undefined
}

function readDefects(value: unknown): EvidenceDefect[] | undefined {
  if (!Array.isArray(value)) return undefined
  const defects: EvidenceDefect[] = []
  for (const raw of value) {
    const item = asRecord(raw)
    if (!item) continue
    const code = typeof item.code === 'string' && item.code.trim() ? item.code.trim() : undefined
    const message = typeof item.message === 'string' && item.message.trim()
      ? item.message
      : undefined
    if (!code && !message) continue
    const defect: EvidenceDefect = {
      code: code ?? 'defect',
      message: message ?? '',
    }
    if (typeof item.subtopic_id === 'string' && item.subtopic_id.trim()) {
      defect.subtopic_id = item.subtopic_id.trim()
    }
    if (typeof item.claim_id === 'string' && item.claim_id.trim()) {
      defect.claim_id = item.claim_id.trim()
    } else {
      defect.claim_id = null
    }
    defects.push(defect)
  }
  return defects
}

export function readStageDetails(value: unknown): StageDetails | undefined {
  const item = asRecord(value)
  if (!item) return undefined
  const details: StageDetails = {}
  let recognized = false
  if (Array.isArray(item.search_errors)) {
    details.search_errors = readSearchErrors(item.search_errors) ?? []
    recognized = true
  }
  if (item.evidence_coverage !== undefined) {
    const coverage = readEvidenceCoverage(item.evidence_coverage)
    if (coverage) {
      details.evidence_coverage = coverage
      recognized = true
    }
  }
  if (Array.isArray(item.defects)) {
    details.defects = readDefects(item.defects) ?? []
    recognized = true
  }
  if (typeof item.repair_attempts === 'number' && Number.isFinite(item.repair_attempts)) {
    details.repair_attempts = item.repair_attempts
    recognized = true
  }
  if (typeof item.stop_reason === 'string') {
    details.stop_reason = item.stop_reason
    recognized = true
  } else if (item.stop_reason === null) {
    details.stop_reason = null
    recognized = true
  }
  return recognized ? details : undefined
}
