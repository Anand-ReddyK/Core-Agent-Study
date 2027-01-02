import { Collapsible } from '@base-ui/react/collapsible'
import { ChevronRight, FileCode2, Wrench } from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import type {
  ArtifactItem,
  ChatRunEnvelope,
  RunRemainingRequirement,
  SessionTurnOut,
  StageEvent,
  ToolCallSummary,
  VerificationItem,
  VerificationStatus,
} from '../../api/runtimeTypes'
import { AgentWorkTrace } from '../../components/AgentWorkTrace'
import { StudyToolCard, parseStudyToolResult } from '../../components/StudyToolCard'
import { VisualArtifactFrame } from '../../components/VisualArtifactFrame'
import { VerificationNotice } from '../../components/VerificationNotice'
import { readStageDetails } from '../../lib/stageDetails'
import { normalizeChatMarkdown } from './chatMarkdown'
import { AssessmentReceipt, readAssessmentReceipt } from '../study_history/AssessmentReceipt'

export function formatValue(val: unknown): string {
  if (val === undefined || val === null) return ''
  if (typeof val === 'string') return val
  try {
    return JSON.stringify(val, null, 2)
  } catch {
    return String(val)
  }
}

export function readToolCalls(raw: Array<Record<string, unknown>>): ToolCallSummary[] {
  return raw.map((item, idx) => ({
    call_id: typeof item.call_id === 'string' ? item.call_id : `tool-${idx}`,
    name: typeof item.name === 'string' ? item.name : 'tool',
    input: item.input,
    output: item.output,
    status:
      item.status === 'error'
        ? 'error'
        : item.status === 'running'
          ? 'running'
          : item.status === 'aborted'
            ? 'aborted'
            : 'ok',
    undone: typeof item.undone === 'boolean' ? item.undone : undefined,
    undone_message: typeof item.undone_message === 'string' ? item.undone_message : undefined,
  }))
}

export function optionalString(value: unknown): string | undefined {
  return typeof value === 'string' ? value : undefined
}

export function readArtifacts(metadata: Record<string, unknown>): ArtifactItem[] {
  const raw = metadata.artifacts
  if (!Array.isArray(raw)) return []
  const byId = new Map<string, ArtifactItem>()
  raw
    .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object'))
    .forEach((item, idx) => {
      const artifactId = typeof item.artifact_id === 'string' ? item.artifact_id : `art-${idx}`
      byId.delete(artifactId)
      byId.set(artifactId, {
        artifact_id: artifactId,
        title: typeof item.title === 'string' ? item.title : null,
        kind: typeof item.kind === 'string' ? item.kind : 'markdown',
        content: typeof item.content === 'string' ? item.content : '',
        description: optionalString(item.description),
        html_content: optionalString(item.html_content),
        css_content: optionalString(item.css_content),
        js_content: optionalString(item.js_content),
        shared_css_tokens_enabled:
          typeof item.shared_css_tokens_enabled === 'boolean'
            ? item.shared_css_tokens_enabled
            : undefined,
        subject_id: optionalString(item.subject_id),
        subtopic_id:
          typeof item.subtopic_id === 'string' || item.subtopic_id === null
            ? item.subtopic_id
            : undefined,
      })
    })
  return Array.from(byId.values())
}

export function latestArtifactIdFromTurns(turns: SessionTurnOut[]): string | null {
  for (let turnIdx = turns.length - 1; turnIdx >= 0; turnIdx -= 1) {
    const artifacts = readArtifacts(turns[turnIdx].metadata)
    for (let artIdx = artifacts.length - 1; artIdx >= 0; artIdx -= 1) {
      if (artifacts[artIdx].artifact_id) return artifacts[artIdx].artifact_id
    }
  }
  return null
}

export function readStages(metadata: Record<string, unknown>): StageEvent[] {
  const raw = metadata.stages
  if (!Array.isArray(raw)) return []
  return raw
    .filter(
      (item): item is Record<string, unknown> =>
        Boolean(item && typeof item === 'object' && typeof (item as { stage?: unknown }).stage === 'string'),
    )
    .map((item) => ({
      stage: String(item.stage),
      label: typeof item.label === 'string' ? item.label : String(item.stage),
      status:
        item.status === 'done' ||
        item.status === 'running' ||
        item.status === 'validating' ||
        item.status === 'committing' ||
        item.status === 'error'
          ? item.status
          : 'done',
      detail: typeof item.detail === 'string' ? item.detail : undefined,
      details: readStageDetails(item.details),
      timestamp: typeof item.timestamp === 'string' ? item.timestamp : '',
      turn_id: typeof item.turn_id === 'string' ? item.turn_id : undefined,
      thread_id: typeof item.thread_id === 'string' ? item.thread_id : undefined,
    }))
}

export const VERIFICATION_RUNNING_NOTE =
  'Verifying this reply against the current source material…'

function isVerificationStatus(value: unknown): value is VerificationStatus {
  return (
    value === 'running' ||
    value === 'verified' ||
    value === 'caution' ||
    value === 'correction_needed' ||
    value === 'unavailable'
  )
}

function readRemainingRequirement(value: unknown): RunRemainingRequirement | null {
  if (!value || typeof value !== 'object') return null
  const item = value as Record<string, unknown>
  const message =
    typeof item.message === 'string'
      ? item.message
      : typeof item.error === 'string'
        ? item.error
        : undefined
  return {
    code: typeof item.code === 'string' ? item.code : undefined,
    field: typeof item.field === 'string' ? item.field : null,
    message,
    allowed_actions: Array.isArray(item.allowed_actions)
      ? item.allowed_actions.filter((action): action is string => typeof action === 'string')
      : undefined,
  }
}

export function readRunEnvelope(metadata: Record<string, unknown>): ChatRunEnvelope | null {
  const raw = metadata.run_envelope
  if (!raw || typeof raw !== 'object') return null
  const item = raw as Record<string, unknown>
  if (typeof item.status !== 'string' || !item.status.trim()) return null
  const requirements = Array.isArray(item.remaining_requirements)
    ? item.remaining_requirements
        .map(readRemainingRequirement)
        .filter((requirement): requirement is RunRemainingRequirement => requirement !== null)
    : []
  return {
    version: typeof item.version === 'number' ? item.version : 1,
    run_id: typeof item.run_id === 'string' ? item.run_id : '',
    workflow:
      item.workflow && typeof item.workflow === 'object'
        ? (item.workflow as ChatRunEnvelope['workflow'])
        : undefined,
    objective: typeof item.objective === 'string' ? item.objective : undefined,
    subject_id: typeof item.subject_id === 'string' ? item.subject_id : undefined,
    target_subtopic_ids: Array.isArray(item.target_subtopic_ids)
      ? item.target_subtopic_ids.filter(
          (target): target is string => typeof target === 'string',
        )
      : undefined,
    provider_selection:
      item.provider_selection && typeof item.provider_selection === 'object'
        ? (item.provider_selection as ChatRunEnvelope['provider_selection'])
        : undefined,
    remaining_allowances:
      item.remaining_allowances && typeof item.remaining_allowances === 'object'
        ? (item.remaining_allowances as Record<string, number>)
        : undefined,
    allowance_limits:
      item.allowance_limits && typeof item.allowance_limits === 'object'
        ? (item.allowance_limits as Record<string, number>)
        : undefined,
    last_verified_milestone:
      item.last_verified_milestone && typeof item.last_verified_milestone === 'object'
        ? (item.last_verified_milestone as Record<string, unknown>)
        : null,
    status: item.status,
    status_detail: typeof item.status_detail === 'string' ? item.status_detail : null,
    started_at: typeof item.started_at === 'string' ? item.started_at : undefined,
    updated_at: typeof item.updated_at === 'string' ? item.updated_at : undefined,
    finished_at: typeof item.finished_at === 'string' ? item.finished_at : null,
    active_elapsed_seconds:
      typeof item.active_elapsed_seconds === 'number'
        ? item.active_elapsed_seconds
        : undefined,
    active_since: typeof item.active_since === 'string' ? item.active_since : null,
    progress:
      item.progress && typeof item.progress === 'object'
        ? (item.progress as Record<string, unknown>)
        : undefined,
    usage_accounting:
      item.usage_accounting && typeof item.usage_accounting === 'object'
        ? (item.usage_accounting as Record<string, unknown>)
        : undefined,
    remaining_requirements: requirements,
  }
}

const RUN_STATUS_LABELS: Record<string, string> = {
  waiting: 'Waiting for you',
  partial: 'Partial progress',
  exhausted: 'Run exhausted',
  blocked: 'Run blocked',
  failed: 'Run failed',
  cancelled: 'Run cancelled',
}

export function readVerification(metadata: Record<string, unknown>): VerificationItem | null {
  const raw = metadata.verification
  if (!raw || typeof raw !== 'object') return null
  const item = raw as Record<string, unknown>
  const status = item.status
  if (!isVerificationStatus(status)) {
    return null
  }
  const sourceIds = Array.isArray(item.source_ids)
    ? item.source_ids
        .filter((value): value is string => typeof value === 'string')
        .map((value) => value)
    : undefined
  return {
    status,
    note:
      typeof item.note === 'string'
        ? item.note
        : typeof item.message === 'string'
          ? item.message
          : status === 'running'
            ? VERIFICATION_RUNNING_NOTE
            : '',
    pointer: typeof item.pointer === 'string' && item.pointer ? item.pointer : null,
    claim_id: typeof item.claim_id === 'string' ? item.claim_id : null,
    source_ids: sourceIds,
    locator: item.locator ?? null,
    error_code: typeof item.error_code === 'string' ? item.error_code : null,
  }
}

function ToolCallCard({
  tool,
  subjectId,
  sessionId,
  turnId,
}: {
  tool: ToolCallSummary
  subjectId?: string
  sessionId?: string
  turnId?: string
}) {
  const studyResult = parseStudyToolResult(tool)
  if (studyResult) {
    return (
      <StudyToolCard
        tool={tool}
        result={studyResult}
        fallbackSubjectId={subjectId}
        sessionId={sessionId}
        turnId={turnId}
      />
    )
  }

  const statusClass =
    tool.status === 'error'
      ? 'bg-danger-soft-hover text-danger-text-deep'
      : tool.status === 'running'
        ? 'bg-warning-soft-hover text-warning-text-deep'
        : tool.status === 'aborted'
          ? 'bg-surface-strong text-ink-secondary'
          : 'bg-success-soft-hover text-success-text-deep'

  return (
    <Collapsible.Root className="rounded-lg border border-line bg-surface-subtle/60">
      <Collapsible.Trigger className="group flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-xs">
        <span className="flex min-w-0 items-center gap-1.5 font-medium text-ink-secondary">
          <ChevronRight className="h-3.5 w-3.5 shrink-0 transition-transform group-data-[panel-open]:rotate-90" />
          <Wrench className="h-3.5 w-3.5 shrink-0 text-ink-subtle" />
          <span className="truncate font-mono">{tool.name}</span>
        </span>
        <span className={`shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-medium ${statusClass}`}>
          {tool.status}
        </span>
      </Collapsible.Trigger>
      <Collapsible.Panel className="space-y-2 border-t border-line px-3 py-2 text-[11px]">
        {tool.input !== undefined && (
          <div>
            <p className="font-semibold text-ink-subtle">Input</p>
            <pre className="mt-0.5 overflow-x-auto rounded bg-surface p-2 font-mono text-ink-secondary ring-1 ring-line">
              {formatValue(tool.input)}
            </pre>
          </div>
        )}
        {tool.output !== undefined && (
          <div>
            <p className="font-semibold text-ink-subtle">Output</p>
            <pre className="mt-0.5 overflow-x-auto rounded bg-surface p-2 font-mono text-ink-secondary ring-1 ring-line">
              {formatValue(tool.output)}
            </pre>
          </div>
        )}
      </Collapsible.Panel>
    </Collapsible.Root>
  )
}

function ArtifactCard({ artifact }: { artifact: ArtifactItem }) {
  const isVisual =
    artifact.kind === 'visual_artifact' || typeof artifact.html_content === 'string'
  return (
    <div className="rounded-lg border border-primary-line bg-primary-soft/40 p-3">
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-primary-darker">
          <FileCode2 className="h-3.5 w-3.5 text-primary" />
          {artifact.title || 'Artifact'}
        </span>
        <span className="rounded bg-surface px-1.5 py-0.5 font-mono text-[10px] text-primary-strong ring-1 ring-primary-line">
          {artifact.kind}
        </span>
      </div>
      {artifact.description && (
        <p className="mb-2 text-[11px] text-primary-darker/70">{artifact.description}</p>
      )}
      {isVisual ? (
        <VisualArtifactFrame
          artifact={{
            artifact_id: artifact.artifact_id,
            title: artifact.title,
            description: artifact.description,
            html_content: artifact.html_content ?? artifact.content ?? '',
            css_content: artifact.css_content,
            js_content: artifact.js_content,
            shared_css_tokens_enabled: artifact.shared_css_tokens_enabled,
          }}
        />
      ) : (
        <div className="markdown-body rounded bg-surface p-2.5 text-xs ring-1 ring-primary-line-subtle">
          {artifact.kind === 'markdown' ? (
            <ReactMarkdown>{artifact.content}</ReactMarkdown>
          ) : (
            <pre className="overflow-x-auto font-mono text-ink-soft">{artifact.content}</pre>
          )}
        </div>
      )}
    </div>
  )
}

export function readDurationMs(metadata: Record<string, unknown>): number | null {
  return typeof metadata.duration_ms === 'number' && Number.isFinite(metadata.duration_ms)
    ? metadata.duration_ms
    : null
}

export function AssistantMessageBody({
  subjectId,
  sessionId,
  turnId,
  content,
  thinking,
  toolCalls,
  artifacts,
  verification = null,
  stages = [],
  durationMs = null,
  active = false,
  currentStage = null,
  startedAt = null,
  providerId,
  modelId,
  aborted,
  errorCode,
  stoppedAtStage,
  runEnvelope = null,
  onOpenSearchSettings,
}: {
  subjectId?: string
  sessionId?: string
  turnId?: string
  content: string
  thinking: string | null
  toolCalls: ToolCallSummary[]
  artifacts: ArtifactItem[]
  verification?: VerificationItem | null
  stages?: StageEvent[]
  durationMs?: number | null
  active?: boolean
  currentStage?: StageEvent | null
  startedAt?: string | null
  providerId: string | null
  modelId: string | null
  aborted: boolean
  errorCode?: string | null
  stoppedAtStage?: string | null
  runEnvelope?: ChatRunEnvelope | null
  onOpenSearchSettings?: () => void
}) {
  const modelBadge =
    providerId && modelId
      ? `${providerId} · ${modelId}`
      : modelId || providerId || null

  const studyToolCalls = toolCalls.filter((t) => parseStudyToolResult(t) !== null)
  const assessmentReceipts = new Map(toolCalls.flatMap((tool) => {
    const receipt = readAssessmentReceipt(tool)
    return receipt ? [[receipt.id, receipt] as const] : []
  }))
  const traceToolCalls = toolCalls.filter((t) => parseStudyToolResult(t) === null && !readAssessmentReceipt(t))
  const renderedContent = content ? normalizeChatMarkdown(content) : ''
  const runStatusLabel =
    runEnvelope && runEnvelope.status !== 'completed' && runEnvelope.status !== 'running'
      ? RUN_STATUS_LABELS[runEnvelope.status] ??
        `Run ${String(runEnvelope.status).replace(/_/g, ' ')}`
      : null
  const remainingRequirements = runEnvelope?.remaining_requirements ?? []

  return (
    <div className="flex min-w-0 justify-start">
      <div className="w-full min-w-0 max-w-[92%] space-y-2 overflow-hidden rounded-2xl rounded-tl-sm border border-line/80 bg-surface p-3.5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-ink-subtle">
          <span className="font-semibold text-ink-secondary">Assistant</span>
          <div className="flex items-center gap-1.5">
            {aborted && (
              <span className="rounded-full bg-warning-soft-hover px-2 py-0.5 font-medium text-warning-text-deep">
                {stoppedAtStage ? `Stopped · ${stoppedAtStage}` : 'Stopped'}
              </span>
            )}
            {runStatusLabel && (
              <span
                data-testid="run-status-badge"
                title={runEnvelope?.status_detail ?? undefined}
                className="rounded-full bg-warning-soft-hover px-2 py-0.5 font-medium text-warning-text-deep"
              >
                {runStatusLabel}
              </span>
            )}
            {errorCode && (
              <span className="rounded-full bg-danger-soft-hover px-2 py-0.5 font-mono text-[10px] font-medium text-danger-text-deep">
                {errorCode}
              </span>
            )}
            {modelBadge && (
              <span className="rounded-full bg-surface-muted px-2 py-0.5 font-mono text-[10px] text-ink-muted">
                {modelBadge}
              </span>
            )}
          </div>
        </div>

        <AgentWorkTrace
          active={active}
          thinking={thinking}
          toolCalls={traceToolCalls}
          stages={stages}
          currentStage={currentStage}
          startedAt={startedAt}
          durationMs={durationMs}
          onOpenSearchSettings={onOpenSearchSettings}
        />

        {[...assessmentReceipts.values()].map((receipt) => (
          <AssessmentReceipt key={receipt.id} initialEvent={receipt} reload />
        ))}

        {studyToolCalls.length > 0 && (
          <div className="space-y-1.5">
            {studyToolCalls.map((tool) => (
              <ToolCallCard
                key={tool.call_id}
                tool={tool}
                subjectId={subjectId}
                sessionId={sessionId}
                turnId={turnId}
              />
            ))}
          </div>
        )}

        {renderedContent && (
          <div className="markdown-body min-w-0 max-w-full overflow-x-auto text-sm">
            <ReactMarkdown>{renderedContent}</ReactMarkdown>
          </div>
        )}

        {remainingRequirements.length > 0 && (
          <div
            data-testid="run-remaining-requirements"
            className="rounded-lg border border-warning-line bg-warning-soft/60 px-3 py-2 text-xs text-warning-text-deep"
          >
            <p className="font-semibold">Remaining work</p>
            <ul className="mt-1 list-disc space-y-0.5 pl-4">
              {remainingRequirements.map((requirement, index) => (
                <li key={`${requirement.code ?? 'requirement'}-${index}`}>
                  {requirement.code ? `${requirement.code}: ` : ''}
                  {requirement.message ||
                    (requirement.field ? `Complete ${requirement.field}` : 'Unresolved requirement')}
                </li>
              ))}
            </ul>
          </div>
        )}

        {verification && <VerificationNotice verification={verification} />}

        {artifacts.length > 0 && (
          <div className="space-y-2">
            {artifacts.map((art) => (
              <ArtifactCard key={art.artifact_id} artifact={art} />
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
