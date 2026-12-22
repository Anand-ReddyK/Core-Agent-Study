import { useCallback, useEffect, useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { Edit3, FileText, RefreshCw, Save, Sparkles, X } from 'lucide-react'
import { ApiError, api, getErrorMessage } from '../api/client'
import type {
  KnowledgePackDetailResponse,
  KnowledgePackDraft,
  KnowledgePackMisconception,
} from '../api/runtimeTypes'
import { splitCommaList } from '../lib/format'
import { FeedbackBanner } from './ui/FeedbackBanner'

interface KnowledgePackDrawerProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  subjectId: string
  subtopicId: string | null
  subtopicTitle?: string
  topicId?: string
  topicTitle?: string
  onResearchSubtopic?: (subtopicId: string, topicId?: string, topicTitle?: string) => void
  onResearchTopicBatch?: (topicId: string, topicTitle?: string) => void
  onSaved?: () => Promise<void> | void
}

function buildEditableDraft(detail: KnowledgePackDetailResponse): KnowledgePackDraft {
  const rawPack = detail.pack ?? { subtopic_id: detail.subtopic_id, title: detail.subtopic_id, claims: [] }
  return {
    ...rawPack,
    subtopic_id: detail.subtopic_id,
    title: rawPack.title ?? detail.subtopic_id,
    version_scope: rawPack.version_scope ?? '',
    claims: (detail.claims?.length ? detail.claims : rawPack.claims ?? []).map((c) => ({
      ...c,
      source_ids: [...(c.source_ids ?? [])],
      locators: (c.locators ?? []).map((l) => ({ ...l })),
    })),
    misconceptions: (rawPack.misconceptions ?? []).map((m) => ({ ...m })),
  }
}

export function KnowledgePackDrawer({
  open,
  onOpenChange,
  subjectId,
  subtopicId,
  subtopicTitle,
  topicId,
  topicTitle,
  onResearchSubtopic,
  onResearchTopicBatch,
  onSaved,
}: KnowledgePackDrawerProps) {
  const [detail, setDetail] = useState<KnowledgePackDetailResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [notFound, setNotFound] = useState(false)
  const [editMode, setEditMode] = useState(false)
  const [draft, setDraft] = useState<KnowledgePackDraft | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [validationErrors, setValidationErrors] = useState<string[]>([])
  const [notice, setNotice] = useState<string | null>(null)

  const loadPack = useCallback(
    async (signal?: AbortSignal) => {
      if (!subtopicId) return
      setLoading(true)
      setNotFound(false)
      setError(null)
      setValidationErrors([])
      setNotice(null)
      setEditMode(false)
      try {
        const res = await api.knowledgePacks.get(subjectId, subtopicId, signal)
        setDetail(res)
        setDraft(buildEditableDraft(res))
      } catch (err) {
        if (signal?.aborted) return
        if (err instanceof ApiError && err.status === 404) {
          setDetail(null)
          setDraft(null)
          setNotFound(true)
        } else {
          setError(getErrorMessage(err))
        }
      } finally {
        if (!signal?.aborted) setLoading(false)
      }
    },
    [subjectId, subtopicId],
  )

  useEffect(() => {
    if (!open || !subtopicId) return
    const controller = new AbortController()
    void loadPack(controller.signal)
    return () => controller.abort()
  }, [open, subtopicId, loadPack])

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!subtopicId || !draft) return
    setSaving(true)
    setError(null)
    setValidationErrors([])
    setNotice(null)
    try {
      const updated = await api.knowledgePacks.update(subjectId, subtopicId, {
        ...draft,
        subtopic_id: subtopicId,
      })
      setDetail(updated)
      setDraft(buildEditableDraft(updated))
      setEditMode(false)
      setNotice(`Saved Knowledge Pack revision ${updated.revision}.`)
      await onSaved?.()
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.detail)
        setValidationErrors(err.validationErrors ?? [])
      } else {
        setError(getErrorMessage(err))
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-40 bg-slate-900/40 backdrop-blur-[1px]" />
        <Dialog.Viewport className="fixed inset-0 z-50 flex justify-end">
          <Dialog.Popup className="flex h-full w-full max-w-2xl flex-col border-l border-slate-200 bg-white shadow-2xl outline-none">
            <div className="flex items-start justify-between border-b border-slate-200 px-6 py-4">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <FileText className="h-4 w-4 shrink-0 text-indigo-600" />
                  <Dialog.Title className="truncate text-base font-semibold text-slate-900">
                    Knowledge Pack: {subtopicTitle || subtopicId}
                  </Dialog.Title>
                </div>
                {subtopicId && (
                  <Dialog.Description className="mt-0.5 font-mono text-xs text-slate-500">
                    {subtopicId}
                    {topicTitle ? ` · ${topicTitle}` : ''}
                  </Dialog.Description>
                )}
              </div>
              <Dialog.Close
                aria-label="Close Knowledge Pack drawer"
                className="rounded-md p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </Dialog.Close>
            </div>

            <div className="flex-1 space-y-4 overflow-y-auto px-6 py-5">
              {error && (
                <FeedbackBanner
                  tone="error"
                  message={error}
                  onDismiss={() => setError(null)}
                />
              )}
              {validationErrors.length > 0 && (
                <div
                  role="alert"
                  className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800"
                >
                  <p className="font-semibold">Validation Errors</p>
                  <ul className="mt-1 list-disc space-y-0.5 pl-4">
                    {validationErrors.map((item, idx) => (
                      <li key={idx}>{item}</li>
                    ))}
                  </ul>
                </div>
              )}
              {notice && (
                <FeedbackBanner
                  tone="success"
                  message={notice}
                  onDismiss={() => setNotice(null)}
                />
              )}

              {loading ? (
                <p className="py-10 text-center text-sm text-slate-500">
                  Loading Knowledge Pack…
                </p>
              ) : notFound ? (
                <div className="space-y-4 rounded-xl border border-dashed border-amber-300 bg-amber-50/50 p-6 text-center">
                  <div className="space-y-1">
                    <h3 className="text-sm font-semibold text-amber-950">
                      No Active Knowledge Pack
                    </h3>
                    <p className="text-xs text-amber-800">
                      <strong>{subtopicTitle || subtopicId}</strong> needs an approved Knowledge Pack before starting a{' '}
                      <code className="rounded bg-amber-100 px-1 py-0.5">learn</code> session.
                    </p>
                  </div>
                  <div className="flex flex-wrap justify-center gap-2">
                    {topicId && onResearchTopicBatch && (
                      <button
                        type="button"
                        onClick={() => {
                          onResearchTopicBatch(topicId, topicTitle)
                          onOpenChange(false)
                        }}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-700"
                      >
                        <Sparkles className="h-3.5 w-3.5" />
                        Research Topic Batch
                      </button>
                    )}
                    {subtopicId && onResearchSubtopic && (
                      <button
                        type="button"
                        onClick={() => {
                          onResearchSubtopic(subtopicId, topicId, topicTitle)
                          onOpenChange(false)
                        }}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-300 bg-white px-3.5 py-2 text-xs font-medium text-indigo-700 hover:bg-indigo-50"
                      >
                        <RefreshCw className="h-3.5 w-3.5" />
                        Research This Subtopic
                      </button>
                    )}
                  </div>
                </div>
              ) : detail && draft ? (
                <>
                  {/* Revision metadata */}
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-600">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-medium capitalize text-emerald-800">
                        {detail.status}
                      </span>
                      <span>
                        Rev <strong className="font-mono">{detail.revision}</strong>
                      </span>
                      {detail.author && (
                        <span>
                          Author: <span className="font-mono">{detail.author}</span>
                        </span>
                      )}
                      {detail.valid_until && <span>Valid until {detail.valid_until}</span>}
                    </div>
                    <div className="flex items-center gap-1.5">
                      {!editMode && (
                        <button
                          type="button"
                          onClick={() => {
                            setDraft(buildEditableDraft(detail))
                            setEditMode(true)
                            setValidationErrors([])
                          }}
                          className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
                        >
                          <Edit3 className="h-3.5 w-3.5" />
                          Edit Pack
                        </button>
                      )}
                      {subtopicId && onResearchSubtopic && (
                        <button
                          type="button"
                          onClick={() => {
                            onResearchSubtopic(subtopicId, topicId, topicTitle)
                            onOpenChange(false)
                          }}
                          className="inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-100"
                        >
                          <RefreshCw className="h-3.5 w-3.5" />
                          Regenerate with Research
                        </button>
                      )}
                    </div>
                  </div>

                  {editMode ? (
                    <form onSubmit={(e) => void handleSave(e)} className="space-y-4">
                      <div className="grid gap-3 sm:grid-cols-2">
                        <label className="block text-xs">
                          <span className="font-medium text-slate-700">Title</span>
                          <input
                            type="text"
                            aria-label="Knowledge Pack Title"
                            value={draft.title ?? ''}
                            onChange={(e) =>
                              setDraft((prev) =>
                                prev ? { ...prev, title: e.target.value } : prev,
                              )
                            }
                            className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                          />
                        </label>
                        <label className="block text-xs">
                          <span className="font-medium text-slate-700">Version Scope</span>
                          <input
                            type="text"
                            aria-label="Knowledge Pack Version Scope"
                            value={draft.version_scope ?? ''}
                            onChange={(e) =>
                              setDraft((prev) =>
                                prev ? { ...prev, version_scope: e.target.value } : prev,
                              )
                            }
                            className="mt-1 w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                          />
                        </label>
                      </div>

                      <div className="space-y-2">
                        <h4 className="text-xs font-semibold text-slate-700">
                          Claims ({draft.claims.length})
                        </h4>
                        {draft.claims.map((claim, idx) => (
                          <div
                            key={`${claim.claim_id}-${idx}`}
                            className="space-y-2 rounded-lg border border-slate-200 bg-slate-50/50 p-3"
                          >
                            <span className="font-mono text-[11px] font-semibold text-slate-600">
                              {claim.claim_id} · {claim.claim_type}
                            </span>
                            <textarea
                              rows={2}
                              aria-label={`Edit claim ${claim.claim_id}`}
                              value={claim.statement}
                              onChange={(e) =>
                                setDraft((prev) =>
                                  prev
                                    ? {
                                        ...prev,
                                        claims: prev.claims.map((c, ci) =>
                                          ci === idx
                                            ? { ...c, statement: e.target.value }
                                            : c,
                                        ),
                                      }
                                    : prev,
                                )
                              }
                              className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs focus:border-indigo-500 focus:outline-none"
                            />
                            <input
                              type="text"
                              aria-label={`Edit source IDs for ${claim.claim_id}`}
                              value={(claim.source_ids ?? []).join(', ')}
                              onChange={(e) =>
                                setDraft((prev) =>
                                  prev
                                    ? {
                                        ...prev,
                                        claims: prev.claims.map((c, ci) =>
                                          ci === idx
                                            ? {
                                                ...c,
                                                source_ids: splitCommaList(e.target.value),
                                              }
                                            : c,
                                        ),
                                      }
                                    : prev,
                                )
                              }
                              placeholder="Source IDs (comma-separated)"
                              className="w-full rounded border border-slate-300 bg-white px-2.5 py-1 font-mono text-[11px] focus:border-indigo-500 focus:outline-none"
                            />
                          </div>
                        ))}
                      </div>

                      <div className="flex justify-end gap-2 border-t border-slate-200 pt-3">
                        <button
                          type="button"
                          onClick={() => {
                            setEditMode(false)
                            setDraft(buildEditableDraft(detail))
                            setValidationErrors([])
                          }}
                          className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                        >
                          Cancel
                        </button>
                        <button
                          type="submit"
                          disabled={saving}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
                        >
                          <Save className="h-3.5 w-3.5" />
                          {saving ? 'Saving…' : 'Save Changes'}
                        </button>
                      </div>
                    </form>
                  ) : (
                    <div className="space-y-4">
                      <div>
                        <h3 className="text-sm font-semibold text-slate-900">
                          {detail.pack?.title || detail.subtopic_id}
                        </h3>
                        {detail.pack?.version_scope && (
                          <p className="mt-0.5 text-xs text-slate-500">
                            Scope: {detail.pack.version_scope}
                          </p>
                        )}
                      </div>

                      <section className="space-y-2">
                        <h4 className="text-xs font-semibold tracking-wide text-slate-500 uppercase">
                          Claims ({detail.claims.length})
                        </h4>
                        {detail.claims.map((claim) => (
                          <div
                            key={claim.claim_id}
                            className="space-y-1.5 rounded-lg border border-slate-200 bg-white p-3 text-xs"
                          >
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-mono font-semibold text-slate-700">
                                {claim.claim_id}
                              </span>
                              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
                                {claim.claim_type}
                              </span>
                              {claim.source_ids?.map((sid) => (
                                <span
                                  key={sid}
                                  className="rounded bg-indigo-50 px-1.5 py-0.5 font-mono text-[10px] text-indigo-700"
                                >
                                  {sid}
                                </span>
                              ))}
                            </div>
                            <p className="leading-relaxed text-slate-800">{claim.statement}</p>
                            {claim.locators?.length > 0 && (
                              <ul className="space-y-0.5 text-[11px] text-slate-500">
                                {claim.locators.map((loc, idx) => (
                                  <li key={idx} className="font-mono">
                                    {[loc.source_id, loc.section, loc.url]
                                      .filter(Boolean)
                                      .join(' · ')}
                                  </li>
                                ))}
                              </ul>
                            )}
                          </div>
                        ))}
                      </section>

                      {Array.isArray(detail.pack?.misconceptions) &&
                        detail.pack.misconceptions.length > 0 && (
                          <section className="space-y-2">
                            <h4 className="text-xs font-semibold tracking-wide text-slate-500 uppercase">
                              Misconceptions ({detail.pack.misconceptions.length})
                            </h4>
                            {(detail.pack.misconceptions as KnowledgePackMisconception[]).map(
                              (m, i) => (
                                <div
                                  key={`${m.misconception_id ?? i}-${i}`}
                                  className="rounded-lg border border-amber-200 bg-amber-50/40 p-3 text-xs"
                                >
                                  <p className="font-medium text-amber-950">
                                    Myth: {m.misconception}
                                  </p>
                                  <p className="mt-1 text-slate-700">
                                    Correction: {m.correction}
                                  </p>
                                </div>
                              ),
                            )}
                          </section>
                        )}
                    </div>
                  )}
                </>
              ) : null}
            </div>
          </Dialog.Popup>
        </Dialog.Viewport>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
