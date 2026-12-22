import { useEffect, useState } from 'react'
import { CheckCircle2, FileText, Plus, Trash2, XCircle } from 'lucide-react'
import type {
  CandidateSource,
  KnowledgePackClaim,
  KnowledgePackDraft,
  KnowledgePackLocator,
  KnowledgePackMisconception,
  ResearchPackReviewPayload,
} from '../api/runtimeTypes'
import { splitCommaList } from '../lib/format'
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
      locators: (claim.locators ?? []).map((loc) => ({ ...loc })),
    })),
    misconceptions: (pack.misconceptions ?? []).map((m) => ({ ...m })),
    outcomes: Array.isArray(pack.outcomes)
      ? [...pack.outcomes]
      : { ...(pack.outcomes ?? {}) },
  }))
}

function outcomesToLines(outcomes: KnowledgePackDraft['outcomes']): string {
  if (!outcomes) return ''
  if (Array.isArray(outcomes)) return outcomes.join('\n')
  return Object.entries(outcomes)
    .map(([k, v]) => `${k}: ${v}`)
    .join('\n')
}

function linesToOutcomes(raw: string): Record<string, string> {
  const out: Record<string, string> = {}
  raw
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .forEach((line, idx) => {
      const colonIdx = line.indexOf(':')
      if (colonIdx > 0 && colonIdx < 24) {
        const key = line.slice(0, colonIdx).trim()
        const val = line.slice(colonIdx + 1).trim()
        out[key || `o${idx + 1}`] = val
      } else {
        out[`o${idx + 1}`] = line
      }
    })
  return out
}

function locatorsToText(locators: KnowledgePackLocator[] | undefined): string {
  if (!locators || locators.length === 0) return ''
  return locators
    .map((loc) => {
      if (typeof loc === 'string') return loc
      const parts = [loc.source_id, loc.section, loc.url, loc.quote]
        .filter((v): v is string => typeof v === 'string' && v.trim().length > 0)
      return parts.join(' | ')
    })
    .filter(Boolean)
    .join('\n')
}

function textToLocators(
  raw: string,
  fallbackSourceId?: string,
): KnowledgePackLocator[] {
  return raw
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const parts = line.split('|').map((p) => p.trim())
      if (parts.length >= 2) {
        const loc: KnowledgePackLocator = {
          source_id: parts[0] || fallbackSourceId,
          section: parts[1],
        }
        if (parts[2]) loc.url = parts[2]
        if (parts[3]) loc.quote = parts[3]
        return loc
      }
      return fallbackSourceId ? { source_id: fallbackSourceId, section: line } : { section: line }
    })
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

  useEffect(() => {
    setPacks(clonePacks(payload.packs ?? []))
    setSources((payload.sources ?? []).map((s) => ({ ...s })))
  }, [payload])

  const updatePack = (idx: number, updater: (pack: KnowledgePackDraft) => KnowledgePackDraft) => {
    setPacks((prev) => prev.map((p, i) => (i === idx ? updater(p) : p)))
  }

  const updateClaim = (
    packIdx: number,
    claimIdx: number,
    patch: Partial<KnowledgePackClaim>,
  ) => {
    updatePack(packIdx, (pack) => ({
      ...pack,
      claims: pack.claims.map((c, ci) => (ci === claimIdx ? { ...c, ...patch } : c)),
    }))
  }

  const addClaim = (packIdx: number) => {
    updatePack(packIdx, (pack) => ({
      ...pack,
      claims: [
        ...pack.claims,
        {
          claim_id: `c${pack.claims.length + 1}`,
          statement: '',
          claim_type: 'fact',
          source_ids: sources[0]?.id ? [sources[0].id] : [],
          locators: sources[0]?.id ? [{ source_id: sources[0].id, section: 'Section' }] : [],
        },
      ],
    }))
  }

  const removeClaim = (packIdx: number, claimIdx: number) => {
    updatePack(packIdx, (pack) => ({
      ...pack,
      claims: pack.claims.filter((_, ci) => ci !== claimIdx),
    }))
  }

  const updateMisconception = (
    packIdx: number,
    mIdx: number,
    patch: Partial<KnowledgePackMisconception>,
  ) => {
    updatePack(packIdx, (pack) => ({
      ...pack,
      misconceptions: (pack.misconceptions ?? []).map((m, i) =>
        i === mIdx ? { ...m, ...patch } : m,
      ),
    }))
  }

  const addMisconception = (packIdx: number) => {
    updatePack(packIdx, (pack) => ({
      ...pack,
      misconceptions: [
        ...(pack.misconceptions ?? []),
        {
          misconception_id: `m${(pack.misconceptions?.length ?? 0) + 1}`,
          misconception: '',
          correction: '',
        },
      ],
    }))
  }

  const removeMisconception = (packIdx: number, mIdx: number) => {
    updatePack(packIdx, (pack) => ({
      ...pack,
      misconceptions: (pack.misconceptions ?? []).filter((_, i) => i !== mIdx),
    }))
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
            {sources.map((src, sIdx) => (
              <li
                key={`${src.id}-${sIdx}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              >
                <div className="min-w-0 space-y-0.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="font-mono font-semibold text-slate-800">{src.id}</span>
                    <span className="text-slate-700">{src.title || src.id}</span>
                  </div>
                  {src.url && (
                    <a
                      href={src.url}
                      target="_blank"
                      rel="noreferrer"
                      className="block truncate font-mono text-[11px] text-indigo-600 hover:underline"
                    >
                      {src.url}
                    </a>
                  )}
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
            ))}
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
                <textarea
                  rows={2}
                  aria-label={`Outcomes for ${pack.subtopic_id}`}
                  value={outcomesToLines(pack.outcomes)}
                  onChange={(e) =>
                    updatePack(packIdx, (prev) => ({
                      ...prev,
                      outcomes: linesToOutcomes(e.target.value),
                    }))
                  }
                  className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs focus:border-indigo-500 focus:outline-none"
                />
              </label>
            </div>

            {/* Claims */}
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-700">
                  Claims ({pack.claims.length})
                </span>
                <button
                  type="button"
                  onClick={() => addClaim(packIdx)}
                  className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-700 hover:bg-slate-50"
                >
                  <Plus className="h-3 w-3" />
                  Add Claim
                </button>
              </div>

              {pack.claims.map((claim, claimIdx) => (
                <div
                  key={`${claim.claim_id}-${claimIdx}`}
                  className="space-y-2 rounded-md border border-slate-200 bg-white p-2.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[11px] font-semibold text-slate-600">
                      {claim.claim_id}
                    </span>
                    <div className="flex items-center gap-2">
                      <select
                        aria-label={`Claim type for ${claim.claim_id}`}
                        value={claim.claim_type || 'fact'}
                        onChange={(e) =>
                          updateClaim(packIdx, claimIdx, { claim_type: e.target.value })
                        }
                        className="rounded border border-slate-300 bg-white px-2 py-0.5 text-[11px]"
                      >
                        <option value="fact">fact</option>
                        <option value="definition">definition</option>
                        <option value="invariant">invariant</option>
                        <option value="tradeoff">tradeoff</option>
                        <option value="procedure">procedure</option>
                      </select>
                      <button
                        type="button"
                        aria-label={`Remove claim ${claim.claim_id}`}
                        onClick={() => removeClaim(packIdx, claimIdx)}
                        className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>

                  <label className="block text-[11px]">
                    <span className="font-medium text-slate-600">Statement</span>
                    <textarea
                      rows={2}
                      aria-label={`Claim statement for ${claim.claim_id}`}
                      value={claim.statement ?? ''}
                      onChange={(e) =>
                        updateClaim(packIdx, claimIdx, { statement: e.target.value })
                      }
                      className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 text-xs focus:border-indigo-500 focus:outline-none"
                    />
                  </label>

                  <div className="grid gap-2 sm:grid-cols-2">
                    <label className="block text-[11px]">
                      <span className="font-medium text-slate-600">
                        Source IDs (comma-separated)
                      </span>
                      <input
                        type="text"
                        aria-label={`Source IDs for ${claim.claim_id}`}
                        value={(claim.source_ids ?? []).join(', ')}
                        onChange={(e) =>
                          updateClaim(packIdx, claimIdx, {
                            source_ids: splitCommaList(e.target.value),
                          })
                        }
                        className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 font-mono text-[11px] focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                    <label className="block text-[11px]">
                      <span className="font-medium text-slate-600">
                        Locators (source | section | url)
                      </span>
                      <textarea
                        rows={1}
                        aria-label={`Locators for ${claim.claim_id}`}
                        value={locatorsToText(claim.locators)}
                        onChange={(e) =>
                          updateClaim(packIdx, claimIdx, {
                            locators: textToLocators(e.target.value, claim.source_ids?.[0]),
                          })
                        }
                        className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 font-mono text-[11px] focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                  </div>
                </div>
              ))}
            </div>

            {/* Misconceptions */}
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-700">
                  Misconceptions ({pack.misconceptions?.length ?? 0})
                </span>
                <button
                  type="button"
                  onClick={() => addMisconception(packIdx)}
                  className="inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-700 hover:bg-slate-50"
                >
                  <Plus className="h-3 w-3" />
                  Add Misconception
                </button>
              </div>
              {(pack.misconceptions ?? []).map((m, mIdx) => (
                <div
                  key={`${m.misconception_id ?? mIdx}-${mIdx}`}
                  className="grid gap-2 rounded-md border border-slate-200 bg-white p-2.5 sm:grid-cols-[1fr_1fr_auto]"
                >
                  <input
                    type="text"
                    aria-label={`Misconception ${mIdx + 1} for ${pack.subtopic_id}`}
                    placeholder="Misconception"
                    value={m.misconception ?? ''}
                    onChange={(e) =>
                      updateMisconception(packIdx, mIdx, { misconception: e.target.value })
                    }
                    className="rounded border border-slate-300 px-2 py-1 text-xs focus:border-indigo-500 focus:outline-none"
                  />
                  <input
                    type="text"
                    aria-label={`Correction ${mIdx + 1} for ${pack.subtopic_id}`}
                    placeholder="Correction"
                    value={m.correction ?? ''}
                    onChange={(e) =>
                      updateMisconception(packIdx, mIdx, { correction: e.target.value })
                    }
                    className="rounded border border-slate-300 px-2 py-1 text-xs focus:border-indigo-500 focus:outline-none"
                  />
                  <button
                    type="button"
                    aria-label={`Remove misconception ${mIdx + 1}`}
                    onClick={() => removeMisconception(packIdx, mIdx)}
                    className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}
            </div>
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
