import type {
  BuilderDebugEvent,
  SubjectDraftState,
  SubjectValidationError,
} from '../../api/runtimeTypes'

export interface ValidationLogEntry {
  id: string
  timestamp: string
  stage: string
  severity: string
  code: string
  field?: string
  message: string
  outcome?: string
  details?: string[]
}

export interface ApplyGateDiagnostic {
  stage: string
  blockedReason: string | null
  passedMessage: string
  blockedCode?: string
  readyCode?: string
  code?: string | null
  field?: string | null
  details?: string[]
}

export interface BuildLocalValidationInput {
  draft?: SubjectDraftState | null
  isEditable: boolean
  clientValidationErrors?: SubjectValidationError[]
  error?: string | null
  errorCode?: string | null
  errorField?: string | null
  errorAt?: string | null
  applyGate?: ApplyGateDiagnostic | null
}

function asRecord(value: unknown): Record<string, any> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, any>)
    : null
}

function normalizeErrorRecords(raw: unknown): SubjectValidationError[] {
  if (!Array.isArray(raw)) return []
  const errors: SubjectValidationError[] = []
  raw.forEach((item) => {
    const record = asRecord(item)
    if (!record) return
    const code = String(record.code || 'VALIDATION_ERROR')
    const message = String(record.message || record.detail || '').trim()
    if (!message && !code) return
    errors.push({
      ...(record as Record<string, unknown>),
      code,
      field: record.field ? String(record.field) : undefined,
      message: message || code,
    })
  })
  return errors
}

/**
 * Local repair, validation, and apply/create gate diagnostics derived from the
 * draft state and live client error state. Shared by the Edit inline debug log
 * and the builder inspector Validation tab.
 */
export function buildLocalValidationEntries({
  draft,
  isEditable,
  clientValidationErrors = [],
  error,
  errorCode,
  errorField,
  errorAt,
  applyGate,
}: BuildLocalValidationInput): ValidationLogEntry[] {
  const entries: ValidationLogEntry[] = []
  const baseTimestamp = errorAt || draft?.updated_at || ''
  const pushError = (
    validationError: SubjectValidationError,
    fallbackStage: string,
    outcome: string,
    fallbackTimestamp = baseTimestamp,
    prefix = 'server',
    index = 0,
  ) => {
    entries.push({
      id: `${prefix}-${index}-${validationError.code || 'validation'}-${validationError.field || 'field'}`,
      timestamp: String(validationError.timestamp || fallbackTimestamp || '—'),
      stage: String(validationError.stage || fallbackStage),
      severity: String(validationError.severity || 'error').toLowerCase(),
      code: String(validationError.code || 'VALIDATION_ERROR'),
      field: validationError.field ? String(validationError.field) : undefined,
      message: String(validationError.message || ''),
      outcome,
    })
  }
  ;(draft?.validation_errors ?? []).forEach((validationError, index) =>
    pushError(validationError, 'validation', 'blocked', baseTimestamp, 'validation', index),
  )
  ;(draft?.repair_errors ?? []).forEach((validationError, index) =>
    pushError(
      validationError,
      `repair${validationError.attempt ? ` #${validationError.attempt}` : ''}`,
      'repair attempt failed',
      baseTimestamp,
      'repair-error',
      index,
    ),
  )
  const pushTrace = (rawHistory: unknown, prefix: string) => {
    if (!Array.isArray(rawHistory)) return
    rawHistory.forEach((rawAttempt, attemptIndex) => {
      const attempt = asRecord(rawAttempt)
      if (!attempt) return
      const attemptNo = attempt.attempt ?? attemptIndex + 1
      const timestamp = String(attempt.timestamp || baseTimestamp || '—')
      const stage = String(attempt.stage || `repair #${attemptNo}`)
      const attemptErrors = Array.isArray(attempt.errors) ? attempt.errors : []
      if (attemptErrors.length === 0) {
        entries.push({
          id: `${prefix}-${attemptIndex}-passed`,
          timestamp,
          stage,
          severity: 'passed',
          code: 'REPAIR_ATTEMPT',
          field: undefined,
          message: `Attempt ${attemptNo} completed without validation errors.`,
          outcome: 'passed',
        })
        return
      }
      attemptErrors.forEach((rawError, errorIndex) => {
        const validationError = asRecord(rawError)
        if (!validationError) return
        pushError(
          validationError as SubjectValidationError,
          stage,
          'repair trace',
          timestamp,
          `${prefix}-attempt-${attemptNo}`,
          errorIndex,
        )
        const last = entries[entries.length - 1]
        if (last) last.stage = String(validationError.stage || stage)
      })
    })
  }
  pushTrace(draft?.repair_trace, 'repair-trace')
  const research = asRecord(draft?.research)
  pushTrace(asRecord(asRecord(research?.edit)?.repair)?.history, 'research-repair')

  if (clientValidationErrors.length > 0) {
    clientValidationErrors.forEach((validationError, index) =>
      pushError(
        validationError,
        'client-validation',
        `blocked ${errorCode || 'action'}`,
        errorAt || baseTimestamp || '—',
        'client',
        index,
      ),
    )
  } else if (error) {
    entries.push({
      id: 'client-error',
      timestamp: errorAt || baseTimestamp || '—',
      stage: 'client-error',
      severity: 'error',
      code: errorCode || 'CLIENT_ERROR',
      field: errorField || undefined,
      message: error,
      outcome: 'blocked action',
    })
  }

  if (draft && isEditable && applyGate) {
    const blocked = Boolean(applyGate.blockedReason)
    entries.push({
      id: applyGate.stage === 'client-apply-gate' ? 'apply-gate' : `${applyGate.stage}-gate`,
      timestamp: baseTimestamp || '—',
      stage: applyGate.stage,
      severity: blocked ? 'warning' : 'passed',
      code: blocked
        ? applyGate.code || applyGate.blockedCode || 'APPLY_BLOCKED'
        : applyGate.readyCode || 'APPLY_READY',
      field: applyGate.field || undefined,
      message: applyGate.blockedReason || applyGate.passedMessage,
      outcome: blocked ? 'blocked action' : 'passed',
      details: applyGate.details,
    })
  }
  return entries
}

export interface RunValidationRepairAttempt {
  attempt: number | null
  stage: string | null
  timestamp: string | null
  errors: SubjectValidationError[]
}

export interface RunValidationCard {
  id: string
  timestamp: string
  name: string
  kind: string
  status: string
  severity: 'passed' | 'error' | 'warning' | 'info'
  attempt: number | string | null
  outcome: string | null
  retryDecision: string | null
  check: string | null
  durationMs: number | null
  payloadCaptured: boolean
  payloadUnavailableReason: string | null
  errorCodes: string[]
  errors: SubjectValidationError[]
  repairHistory: RunValidationRepairAttempt[]
  grounding: {
    ready: boolean | null
    keyedSearchOk: boolean | null
    researchReady: boolean | null
    readSourceCount: number | null
    decision: string | null
    message: string | null
    searchErrors: unknown
  } | null
  input: unknown
  action: unknown
  output: unknown
  metadata: Record<string, unknown>
  truncated: boolean
  truncatedFields: string[]
}

function normalizeAttempt(value: unknown): number | string | null {
  if (value === null || value === undefined || value === '') return null
  return typeof value === 'number' || typeof value === 'string' ? value : String(value)
}

function readSeverity(status: string): RunValidationCard['severity'] {
  if (status === 'ok' || status === 'completed') return 'passed'
  if (status === 'error' || status === 'failed') return 'error'
  if (status === 'aborted' || status === 'warning') return 'warning'
  return 'info'
}

function readString(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value : null
}

export function buildRunValidationEntries(
  events: BuilderDebugEvent[],
): RunValidationCard[] {
  return events
    .filter((event) => event && typeof event === 'object')
    .map((event) => {
      const metadata = asRecord(event.metadata) ?? {}
      const input = asRecord(event.input)
      const action = asRecord(event.action)
      const output = asRecord(event.output)
      const payloadCaptured = Boolean(event.payload_captured)
      const reason = payloadCaptured
        ? null
        : readString(metadata.payload_unavailable_reason) ||
          'payload not captured — Debug Mode was off'
      const attempt =
        normalizeAttempt(metadata.attempt) ??
        normalizeAttempt(input?.attempt) ??
        normalizeAttempt(output?.attempt) ??
        normalizeAttempt(action?.attempt)
      const outcome =
        readString(metadata.outcome) ??
        readString(action?.decision) ??
        readString(output?.outcome)
      const retryDecision =
        readString(metadata.retry_decision) ??
        readString(action?.retry_decision) ??
        readString(output?.retry_decision)
      const check =
        readString(metadata.check) ??
        readString(action?.check) ??
        readString(input?.check)
      const rawHistory = Array.isArray(output?.history) ? output?.history : []
      const repairHistory: RunValidationRepairAttempt[] = rawHistory
        .map((rawAttempt: unknown) => {
          const record = asRecord(rawAttempt)
          if (!record) return null
          return {
            attempt:
              typeof record.attempt === 'number'
                ? record.attempt
                : typeof record.attempt === 'string'
                  ? Number(record.attempt)
                  : null,
            stage: readString(record.stage),
            timestamp: readString(record.timestamp),
            errors: normalizeErrorRecords(record.errors),
          }
        })
        .filter((item: RunValidationRepairAttempt | null): item is RunValidationRepairAttempt =>
          Boolean(item),
        )
      const errors = normalizeErrorRecords(
        output?.errors ?? output?.validation_errors ?? output?.issues,
      )
      const errorCodes = Array.isArray(metadata.error_codes)
        ? metadata.error_codes.map((code) => String(code))
        : []
      const isGrounding =
        String(event.name || '').toLowerCase().includes('grounding') ||
        String(check || '').toLowerCase().includes('grounding') ||
        Boolean(
          output &&
            ('grounding_ready' in output ||
              'research_ready' in output ||
              'search_primary_ok' in output),
        )
      const grounding = isGrounding
        ? {
            ready:
              typeof output?.grounding_ready === 'boolean'
                ? output.grounding_ready
                : typeof input?.grounding_ready === 'boolean'
                  ? input.grounding_ready
                  : null,
            keyedSearchOk:
              typeof output?.search_primary_ok === 'boolean'
                ? output.search_primary_ok
                : null,
            researchReady:
              typeof output?.research_ready === 'boolean' ? output.research_ready : null,
            readSourceCount:
              typeof output?.read_source_count === 'number'
                ? output.read_source_count
                : null,
            decision: readString(action?.decision) ?? outcome,
            message: payloadCaptured
              ? null
              : 'Grounding payload not captured — Debug Mode was off.',
            searchErrors: output?.search_errors ?? null,
          }
        : null
      return {
        id: String(event.id),
        timestamp: String(event.ts || '—'),
        name: String(event.name || event.kind || 'Validation'),
        kind: String(event.kind || 'validation'),
        status: String(event.status || 'ok'),
        severity: readSeverity(String(event.status || 'ok')),
        attempt,
        outcome,
        retryDecision,
        check,
        durationMs: typeof event.duration_ms === 'number' ? event.duration_ms : null,
        payloadCaptured,
        payloadUnavailableReason: reason,
        errorCodes,
        errors,
        repairHistory,
        grounding,
        input: event.input,
        action: event.action,
        output: event.output,
        metadata,
        truncated: Boolean(event.truncated || (event.truncated_fields?.length ?? 0) > 0),
        truncatedFields: Array.isArray(event.truncated_fields)
          ? event.truncated_fields.map((field) => String(field))
          : [],
      }
    })
}
