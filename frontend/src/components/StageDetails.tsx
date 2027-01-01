import type { EvidenceDefect } from '../api/runtimeTypes'
import { readStageDetails } from '../lib/stageDetails'
import { SearchErrorBanner } from './SearchErrorBanner'

const COVERAGE_STOP_LABELS: Record<string, string> = {
  sufficient: 'All Research targets are covered.',
  candidate_exhausted: 'No more source candidates were available.',
  read_limit: 'Reached the source read limit.',
  diminishing_returns: 'Further reads did not improve topic coverage.',
}

const REPAIR_STOP_LABELS: Record<string, string> = {
  no_targets: 'No in-scope Research targets were selected.',
  no_read_sources: 'No Read Sources were available.',
  no_progress: 'Repair did not reduce the remaining evidence or coverage gaps.',
  repair_limit: 'The evidence repair limit was reached.',
}

function stopLabel(labels: Record<string, string>, reason: string): string {
  return labels[reason] ?? reason.replaceAll('_', ' ')
}

interface DefectGroup {
  key: string
  target: string
  claimId: string | null
  defects: EvidenceDefect[]
}

function groupDefects(defects: EvidenceDefect[]): DefectGroup[] {
  const groups = new Map<string, DefectGroup>()
  for (const defect of defects) {
    const target = defect.subtopic_id ?? ''
    const claimId = defect.claim_id ?? null
    const key = `${target}|${claimId ?? ''}`
    const existing = groups.get(key)
    if (existing) {
      existing.defects.push(defect)
    } else {
      groups.set(key, {
        key,
        target: target || 'Research draft',
        claimId,
        defects: [defect],
      })
    }
  }
  return Array.from(groups.values())
}

export function StageDetails({
  details,
  onOpenSearchSettings,
}: {
  details: unknown
  onOpenSearchSettings?: () => void
}) {
  const parsed = readStageDetails(details)
  if (!parsed) return null

  const searchErrors = parsed.search_errors ?? []
  const coverage = parsed.evidence_coverage
  const defects = parsed.defects ?? []
  const repairAttempts = parsed.repair_attempts
  const repairStop = parsed.stop_reason
  const hasCoverage = Boolean(
    coverage && (
      coverage.stop_reason ||
      (coverage.missing_target_ids && coverage.missing_target_ids.length > 0) ||
      (coverage.passages_by_target && Object.keys(coverage.passages_by_target).length > 0)
    ),
  )
  const hasAudit = defects.length > 0 ||
    (typeof repairAttempts === 'number' && repairAttempts > 0) ||
    Boolean(repairStop)

  if (searchErrors.length === 0 && !hasCoverage && !hasAudit) return null

  const coveragePassages = coverage?.passages_by_target
    ? Object.entries(coverage.passages_by_target)
    : []
  const defectGroups = groupDefects(defects)

  return (
    <div data-testid="stage-details" className="mt-1.5 min-w-0 space-y-1.5">
      {searchErrors.length > 0 && (
        <SearchErrorBanner
          errors={searchErrors}
          onOpenSearchSettings={onOpenSearchSettings}
        />
      )}

      {hasCoverage && coverage && (
        <div
          data-testid="stage-evidence-coverage"
          className="space-y-0.5 rounded-md border border-line/80 bg-surface/80 px-2.5 py-1.5 text-[10px] text-ink-subtle"
        >
          <p className="font-medium text-ink-muted">Evidence coverage</p>
          {coverage.stop_reason && (
            <p className="wrap-anywhere">{stopLabel(COVERAGE_STOP_LABELS, coverage.stop_reason)}</p>
          )}
          {coverage.missing_target_ids && coverage.missing_target_ids.length > 0 && (
            <p className="wrap-anywhere">
              <span className="font-medium text-ink-muted">Missing coverage:</span>{' '}
              {coverage.missing_target_ids.join(', ')}
            </p>
          )}
          {coveragePassages.length > 0 && (
            <p className="wrap-anywhere">
              <span className="font-medium text-ink-muted">Captured passages:</span>{' '}
              {coveragePassages
                .map(([targetId, passageIds]) => `${targetId} (${passageIds.length})`)
                .join(', ')}
            </p>
          )}
        </div>
      )}

      {hasAudit && (
        <div
          data-testid="stage-evidence-defects"
          className="space-y-0.5 rounded-md border border-line/80 bg-surface/80 px-2.5 py-1.5 text-[10px] text-ink-subtle"
        >
          <p className="font-medium text-ink-muted">Evidence audit</p>
          {typeof repairAttempts === 'number' && repairAttempts > 0 && (
            <p>Repair attempts: {repairAttempts}</p>
          )}
          {repairStop && (
            <p className="wrap-anywhere">{stopLabel(REPAIR_STOP_LABELS, repairStop)}</p>
          )}
          {defectGroups.length > 0 && (
            <ul className="mt-1 space-y-1.5">
              {defectGroups.map((group) => (
                <li key={group.key} className="space-y-0.5">
                  <p className="wrap-anywhere font-medium text-ink-muted">
                    {group.target}
                    {group.claimId ? ` · ${group.claimId}` : ''}
                  </p>
                  <ul className="space-y-0.5 pl-3">
                    {group.defects.map((defect, index) => (
                      <li key={`${defect.code}-${index}`} className="wrap-anywhere">
                        <span className="rounded bg-warning-soft px-1 py-0.5 font-mono text-[9px] font-semibold text-warning-text-darkest">
                          {defect.code}
                        </span>{' '}
                        <span>{defect.message}</span>
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}
