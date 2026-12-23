import { useState } from 'react'
import { AlertTriangle, CheckCircle2, FileText, Trash2, XCircle } from 'lucide-react'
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

  const readSources = payload.read_sources ?? []
  const groundingBlocked = payload.grounding_ready === false
  const hasSearchErrorBanner = (payload.search_errors ?? []).length > 0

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

      {groundingBlocked && (
        <div
          role="alert"
          data-testid="research-grounding-blocked"
          className="rounded-lg border border-warning-line-strong bg-warning-soft px-3.5 py-2.5 text-xs text-warning-text-darkest"
        >
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning-text" />
            <div className="space-y-1">
              <p className="font-semibold">Pack activation blocked: no source material read yet</p>
              <p className="text-warning-text-deep">
                A model-only draft cannot become an active Knowledge Pack. Fetch a registered
                source, read an approved local document, or configure a working search provider and
                run research again before approving.
              </p>
              {!hasSearchErrorBanner && onOpenSearchSettings && (
                <button
                  type="button"
                  onClick={onOpenSearchSettings}
                  className="inline-flex items-center gap-1 rounded-md border border-warning-line-emphasis bg-surface px-2.5 py-1 text-xs font-medium text-warning-text-darker hover:bg-warning-soft-hover"
                >
                  Open Search Settings
                </button>
              )}
            </div>
          </div>
        </div>
      )}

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

      {/* Read source material */}
      {readSources.length > 0 && (
        <div
          data-testid="research-read-sources"
          className="space-y-2 rounded-lg border border-success-line bg-success-soft/30 p-3"
        >
          <h5 className="text-xs font-semibold text-ink-secondary">
            Read Source Material ({readSources.length})
          </h5>
          <ul className="space-y-2">
            {readSources.map((readSource, idx) => {
              const href = safeHttpUrl(readSource.url)
              const label =
                readSource.title || readSource.source_id || readSource.id || `Source ${idx + 1}`
              return (
                <li
                  key={`${readSource.source_id ?? readSource.id ?? idx}`}
                  className="space-y-1 rounded-md border border-line bg-surface px-2.5 py-2 text-xs"
                >
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="rounded bg-success-soft px-1.5 py-0.5 text-[10px] font-semibold text-success-text-strong">
                      Read
                    </span>
                    <span className="font-medium text-ink-secondary">{label}</span>
                    {readSource.kind === 'local_document' && (
                      <span className="rounded bg-surface-muted px-1.5 py-0.5 text-[10px] text-ink-muted">
                        Local document
                      </span>
                    )}
                    <span className="font-mono text-[10px] text-ink-faint">
                      {readSource.source_id || readSource.id}
                    </span>
                  </div>
                  {readSource.url && href && (
                    <a
                      href={href}
                      target="_blank"
                      rel="noreferrer"
                      className="block truncate font-mono text-[11px] text-primary hover:underline"
                    >
                      {readSource.url}
                    </a>
                  )}
                  <p className="whitespace-pre-wrap text-ink-muted">{readSource.excerpt}</p>
                </li>
              )
            })}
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
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                          src.read
                            ? 'bg-success-soft text-success-text-strong'
                            : 'bg-surface-muted text-ink-muted'
                        }`}
                      >
                        {src.read ? 'Read' : 'Offered link'}
                      </span>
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
          disabled={busy || groundingBlocked}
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
