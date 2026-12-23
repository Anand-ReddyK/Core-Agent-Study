import { useState } from 'react'
import { CheckCircle2, FileText, Trash2, XCircle } from 'lucide-react'
import type {
  CandidateSource,
  KnowledgePackDraft,
  ResearchPackReviewPayload,
} from '../api/runtimeTypes'
import { safeHttpUrl } from '../lib/format'
import {
  cloneLocator,
  KnowledgePackClaimsEditor,
  KnowledgePackMisconceptionsEditor,
  OutcomesTextarea,
} from './KnowledgePackEditors'
import { SearchErrorBanner } from './SearchErrorBanner'

interface ResearchPackReviewCardProps {
  payload: ResearchPackReviewPayload
  busy?: boolean
  onApprove: (packs: KnowledgePackDraft[], sources: CandidateSource[]) => void
  onReject: () => void
  onOpenSearchSettings?: () => void
}

function clonePacks(packs: KnowledgePackDraft[]): KnowledgePackDraft[] {
  return packs.map((pack) => ({
    ...pack,
    claims: (pack.claims ?? []).map((claim) => ({
      ...claim,
      source_ids: [...(claim.source_ids ?? [])],
      locators: (claim.locators ?? []).map(cloneLocator) as KnowledgePackDraft['claims'][number]['locators'],
    })),
    misconceptions: (pack.misconceptions ?? []).map((m) => ({ ...m })),
    outcomes: Array.isArray(pack.outcomes)
      ? [...pack.outcomes]
      : { ...(pack.outcomes ?? {}) },
  }))
}

export function ResearchPackReviewCard({
  payload,
  busy = false,
  onApprove,
  onReject,
  onOpenSearchSettings,
}: ResearchPackReviewCardProps) {
  const [packs, setPacks] = useState<KnowledgePackDraft[]>(() => clonePacks(payload.packs ?? []))
  const [sources, setSources] = useState<CandidateSource[]>(() =>
    (payload.sources ?? []).map((s) => ({ ...s })),
  )
  const [prevPayload, setPrevPayload] = useState(payload)

  if (payload !== prevPayload) {
    setPrevPayload(payload)
    setPacks(clonePacks(payload.packs ?? []))
    setSources((payload.sources ?? []).map((s) => ({ ...s })))
  }

  const updatePack = (idx: number, updater: (pack: KnowledgePackDraft) => KnowledgePackDraft) => {
    setPacks((prev) => prev.map((p, i) => (i === idx ? updater(p) : p)))
  }

  return (
    <div
      data-testid="research-pack-review-card"
      className="space-y-4 rounded-xl border border-primary-line-strong bg-surface p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-line pb-3">
        <div>
          <h4 className="text-sm font-semibold text-ink">
            Review Drafted Knowledge Packs
          </h4>
          <p className="text-xs text-ink-subtle">
            Subject <span className="font-mono">{payload.subject_id}</span>
            {payload.topic_title ? ` · Topic: ${payload.topic_title}` : ''} ·{' '}
            {packs.length} {packs.length === 1 ? 'pack' : 'packs'} drafted
          </p>
        </div>
        <span className="rounded-full bg-primary-soft px-2.5 py-0.5 text-[11px] font-medium text-primary-strong ring-1 ring-primary-line">
          Human Review Required
        </span>
      </div>

      <SearchErrorBanner
        errors={payload.search_errors ?? []}
        onOpenSearchSettings={onOpenSearchSettings}
      />

      {payload.validation_errors && payload.validation_errors.length > 0 && (
        <div
          role="alert"
          className="rounded-lg border border-danger-line bg-danger-soft px-3.5 py-2.5 text-xs text-danger-text-deep"
        >
          <p className="font-semibold">Validation Errors</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-4">
            {payload.validation_errors.map((err, i) => (
              <li key={i}>{err}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Candidate sources */}
      <div className="space-y-2 rounded-lg border border-line bg-surface-subtle/70 p-3">
        <div className="flex items-center justify-between">
          <h5 className="text-xs font-semibold text-ink-secondary">
            Candidate Sources ({sources.length})
          </h5>
        </div>
        {sources.length === 0 ? (
          <p className="text-xs text-ink-subtle">No candidate sources attached.</p>
        ) : (
          <ul className="space-y-1.5">
            {sources.map((src, sIdx) => {
              const safeHref = safeHttpUrl(src.url)
              return (
                <li
                  key={`${src.id}-${sIdx}`}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-line bg-surface px-2.5 py-1.5 text-xs"
                >
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-mono font-semibold text-ink-soft">{src.id}</span>
                      <span className="text-ink-secondary">{src.title || src.id}</span>
                    </div>
                    {src.url &&
                      (safeHref ? (
                        <a
                          href={safeHref}
                          target="_blank"
                          rel="noreferrer"
                          className="block truncate font-mono text-[11px] text-primary hover:underline"
                        >
                          {src.url}
                        </a>
                      ) : (
                        <span className="block truncate font-mono text-[11px] text-ink-subtle">
                          {src.url}
                        </span>
                      ))}
                  </div>
                  <button
                    type="button"
                    aria-label={`Remove source ${src.id}`}
                    onClick={() => setSources((prev) => prev.filter((_, i) => i !== sIdx))}
                    className="rounded p-1 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </li>
              )
            })}
          </ul>
        )}
      </div>

      {/* Per-subtopic Knowledge Pack editors */}
      <div className="space-y-3">
        {packs.map((pack, packIdx) => (
          <section
            key={`${pack.subtopic_id}-${packIdx}`}
            data-testid={`review-pack-${pack.subtopic_id}`}
            className="space-y-3 rounded-lg border border-line bg-surface-subtle/40 p-3.5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <FileText className="h-4 w-4 text-primary" />
                <span className="text-xs font-semibold text-ink">Knowledge Pack</span>
                <span className="rounded bg-surface-strong/80 px-1.5 py-0.5 font-mono text-[11px] text-ink-secondary">
                  {pack.subtopic_id}
                </span>
              </div>
            </div>

            <div className="grid gap-2.5 sm:grid-cols-2">
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Title</span>
                <input
                  type="text"
                  aria-label={`Pack title for ${pack.subtopic_id}`}
                  value={pack.title ?? ''}
                  onChange={(e) =>
                    updatePack(packIdx, (prev) => ({ ...prev, title: e.target.value }))
                  }
                  className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm focus:border-primary-focus focus:outline-none"
                />
              </label>

              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Version Scope</span>
                <input
                  type="text"
                  aria-label={`Version scope for ${pack.subtopic_id}`}
                  value={pack.version_scope ?? ''}
                  onChange={(e) =>
                    updatePack(packIdx, (prev) => ({ ...prev, version_scope: e.target.value }))
                  }
                  placeholder="e.g., RFC 9110 / HTTP/1.1–HTTP/3"
                  className="mt-1 w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm focus:border-primary-focus focus:outline-none"
                />
              </label>

              <label className="block text-xs sm:col-span-2">
                <span className="font-medium text-ink-secondary">Outcomes (one per line)</span>
                <OutcomesTextarea
                  ariaLabel={`Outcomes for ${pack.subtopic_id}`}
                  outcomes={pack.outcomes}
                  onChange={(next) =>
                    updatePack(packIdx, (prev) => ({ ...prev, outcomes: next }))
                  }
                />
              </label>
            </div>

            <KnowledgePackClaimsEditor
              claims={pack.claims}
              defaultSourceId={sources[0]?.id}
              onChange={(nextClaims) =>
                updatePack(packIdx, (prev) => ({ ...prev, claims: nextClaims }))
              }
            />

            <KnowledgePackMisconceptionsEditor
              subtopicId={pack.subtopic_id}
              misconceptions={pack.misconceptions ?? []}
              onChange={(nextMisconceptions) =>
                updatePack(packIdx, (prev) => ({ ...prev, misconceptions: nextMisconceptions }))
              }
            />
          </section>
        ))}
      </div>

      {/* Actions */}
      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line pt-3">
        <button
          type="button"
          disabled={busy}
          onClick={onReject}
          className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-3.5 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-subtle disabled:opacity-50"
        >
          <XCircle className="h-3.5 w-3.5" />
          Reject Draft
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => onApprove(packs, sources)}
          className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-4 py-2 text-xs font-medium text-on-accent shadow-xs hover:bg-primary-solid-hover disabled:opacity-50"
        >
          <CheckCircle2 className="h-3.5 w-3.5" />
          {busy ? 'Saving…' : 'Approve & Save Packs'}
        </button>
      </div>
    </div>
  )
}
