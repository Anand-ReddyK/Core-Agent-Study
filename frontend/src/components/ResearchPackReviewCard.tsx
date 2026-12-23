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
      className="space-y-4 rounded-xl border border-indigo-300 bg-white p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-200 pb-3">
        <div>
          <h4 className="text-sm font-semibold text-slate-900">
            Review Drafted Knowledge Packs
          </h4>
          <p className="text-xs text-slate-500">
            Subject <span className="font-mono">{payload.subject_id}</span>
            {payload.topic_title ? ` · Topic: ${payload.topic_title}` : ''} ·{' '}
            {packs.length} {packs.length === 1 ? 'pack' : 'packs'} drafted
          </p>
        </div>
        <span className="rounded-full bg-indigo-50 px-2.5 py-0.5 text-[11px] font-medium text-indigo-700 ring-1 ring-indigo-200">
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
          className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800"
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
      <div className="space-y-2 rounded-lg border border-slate-200 bg-slate-50/70 p-3">
        <div className="flex items-center justify-between">
          <h5 className="text-xs font-semibold text-slate-700">
            Candidate Sources ({sources.length})
          </h5>
        </div>
        {sources.length === 0 ? (
          <p className="text-xs text-slate-500">No candidate sources attached.</p>
        ) : (
          <ul className="space-y-1.5">
            {sources.map((src, sIdx) => {
              const safeHref = safeHttpUrl(src.url)
              return (
                <li
                  key={`${src.id}-${sIdx}`}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
                >
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-mono font-semibold text-slate-800">{src.id}</span>
                      <span className="text-slate-700">{src.title || src.id}</span>
                    </div>
                    {src.url &&
                      (safeHref ? (
                        <a
                          href={safeHref}
                          target="_blank"
                          rel="noreferrer"
                          className="block truncate font-mono text-[11px] text-indigo-600 hover:underline"
                        >
                          {src.url}
                        </a>
                      ) : (
                        <span className="block truncate font-mono text-[11px] text-slate-500">
                          {src.url}
                        </span>
                      ))}
                  </div>
                  <button
                    type="button"
                    aria-label={`Remove source ${src.id}`}
                    onClick={() => setSources((prev) => prev.filter((_, i) => i !== sIdx))}
                    className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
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
            className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/40 p-3.5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <FileText className="h-4 w-4 text-indigo-600" />
                <span className="text-xs font-semibold text-slate-900">Knowledge Pack</span>
                <span className="rounded bg-slate-200/80 px-1.5 py-0.5 font-mono text-[11px] text-slate-700">
                  {pack.subtopic_id}
                </span>
              </div>
            </div>

            <div className="grid gap-2.5 sm:grid-cols-2">
              <label className="block text-xs">
                <span className="font-medium text-slate-700">Title</span>
                <input
                  type="text"
                  aria-label={`Pack title for ${pack.subtopic_id}`}
                  value={pack.title ?? ''}
                  onChange={(e) =>
                    updatePack(packIdx, (prev) => ({ ...prev, title: e.target.value }))
                  }
                  className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                />
              </label>

              <label className="block text-xs">
                <span className="font-medium text-slate-700">Version Scope</span>
                <input
                  type="text"
                  aria-label={`Version scope for ${pack.subtopic_id}`}
                  value={pack.version_scope ?? ''}
                  onChange={(e) =>
                    updatePack(packIdx, (prev) => ({ ...prev, version_scope: e.target.value }))
                  }
                  placeholder="e.g., RFC 9110 / HTTP/1.1–HTTP/3"
                  className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                />
              </label>

              <label className="block text-xs sm:col-span-2">
                <span className="font-medium text-slate-700">Outcomes (one per line)</span>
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
      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-slate-200 pt-3">
        <button
          type="button"
          disabled={busy}
          onClick={onReject}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          <XCircle className="h-3.5 w-3.5" />
          Reject Draft
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => onApprove(packs, sources)}
          className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white shadow-xs hover:bg-indigo-700 disabled:opacity-50"
        >
          <CheckCircle2 className="h-3.5 w-3.5" />
          {busy ? 'Saving…' : 'Approve & Save Packs'}
        </button>
      </div>
    </div>
  )
}
