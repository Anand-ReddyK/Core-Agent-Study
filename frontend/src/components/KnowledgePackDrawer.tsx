import { useCallback, useEffect, useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { Edit3, FileText, RefreshCw, Save, Sparkles, X } from 'lucide-react'
import { ApiError, api, getErrorMessage } from '../api/client'
import type {
  KnowledgePackDetailResponse,
  KnowledgePackDraft,
  KnowledgePackMisconception,
} from '../api/runtimeTypes'
import { safeHttpUrl, statusBadgeClass } from '../lib/format'
import {
  cloneLocator,
  formatLocatorDisplay,
  KnowledgePackClaimsEditor,
  KnowledgePackMisconceptionsEditor,
  OutcomesTextarea,
} from './KnowledgePackEditors'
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
    outcomes: Array.isArray(rawPack.outcomes)
      ? [...rawPack.outcomes]
      : { ...(rawPack.outcomes ?? {}) },
    claims: (detail.claims?.length ? detail.claims : rawPack.claims ?? []).map((c) => ({
      ...c,
      source_ids: [...(c.source_ids ?? [])],
      locators: (c.locators ?? []).map(cloneLocator) as KnowledgePackDraft['claims'][number]['locators'],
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
  const [restoreRevision, setRestoreRevision] = useState<number | null>(null)
  const [revisionConflict, setRevisionConflict] = useState(false)

  const loadPack = useCallback(
    async (signal?: AbortSignal) => {
      if (!subtopicId) return
      setLoading(true)
      setNotFound(false)
      setError(null)
      setValidationErrors([])
      setNotice(null)
      setEditMode(false)
      setRestoreRevision(null)
      setRevisionConflict(false)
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
    if (!subtopicId || !draft || !detail) return
    setSaving(true)
    setError(null)
    setValidationErrors([])
    setNotice(null)
    try {
      const updated = await api.knowledgePacks.update(subjectId, subtopicId, {
        ...draft,
        subtopic_id: subtopicId,
        expected_revision: detail.latest_revision,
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
        setRevisionConflict(err.status === 409)
      } else {
        setError(getErrorMessage(err))
      }
    } finally {
      setSaving(false)
    }
  }

  const handleRestore = async () => {
    if (!subtopicId || !detail || restoreRevision === null) return
    setSaving(true)
    setError(null)
    setNotice(null)
    try {
      const restored = await api.knowledgePacks.restore(subjectId, subtopicId, restoreRevision, detail.latest_revision)
      setDetail(restored)
      setDraft(buildEditableDraft(restored))
      setNotice(`Restored revision ${restoreRevision} as revision ${restored.revision}.`)
      setRestoreRevision(null)
      await onSaved?.()
    } catch (err) {
      setError(getErrorMessage(err))
      setRevisionConflict(err instanceof ApiError && err.status === 409)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-40 bg-overlay backdrop-blur-[1px]" />
        <Dialog.Viewport className="fixed inset-0 z-50 flex justify-end">
          <Dialog.Popup className="flex h-full w-full max-w-2xl flex-col border-l border-line bg-surface shadow-2xl outline-none">
            <div className="flex items-start justify-between border-b border-line px-6 py-4">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <FileText className="h-4 w-4 shrink-0 text-primary" />
                  <Dialog.Title className="truncate text-base font-semibold text-ink">
                    Knowledge Pack: {subtopicTitle || subtopicId}
                  </Dialog.Title>
                </div>
                {subtopicId && (
                  <Dialog.Description className="mt-0.5 font-mono text-xs text-ink-subtle">
                    {subtopicId}
                    {topicTitle ? ` · ${topicTitle}` : ''}
                  </Dialog.Description>
                )}
              </div>
              <Dialog.Close
                aria-label="Close Knowledge Pack drawer"
                className="rounded-md p-1.5 text-ink-faint hover:bg-surface-muted hover:text-ink-secondary"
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
              {revisionConflict && (
                <button type="button" onClick={() => void loadPack()} className="text-sm font-medium text-primary-strong underline">
                  Reload Knowledge Pack
                </button>
              )}
              {validationErrors.length > 0 && (
                <div
                  role="alert"
                  className="rounded-lg border border-danger-line bg-danger-soft px-3.5 py-2.5 text-xs text-danger-text-deep"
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
                <p className="py-10 text-center text-sm text-ink-subtle">
                  Loading Knowledge Pack…
                </p>
              ) : notFound ? (
                <div className="space-y-4 rounded-xl border border-dashed border-warning-line-strong bg-warning-soft/50 p-6 text-center">
                  <div className="space-y-1">
                    <h3 className="text-sm font-semibold text-warning-text-darkest">
                      No Active Knowledge Pack
                    </h3>
                    <p className="text-xs text-warning-text-deep">
                      <strong>{subtopicTitle || subtopicId}</strong> needs a current Knowledge Pack before starting a{' '}
                      <code className="rounded bg-warning-soft-hover px-1 py-0.5">learn</code> session.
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
                        className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-3.5 py-2 text-xs font-medium text-on-accent hover:bg-primary-solid-hover"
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
                        className="inline-flex items-center gap-1.5 rounded-lg border border-primary-line-strong bg-surface px-3.5 py-2 text-xs font-medium text-primary-strong hover:bg-primary-soft"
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
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line bg-surface-subtle px-3.5 py-2.5 text-xs text-ink-muted">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-medium capitalize ${statusBadgeClass(
                          detail.status,
                        )}`}
                      >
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
                      {detail.restored_from_revision && <span>Restored from revision {detail.restored_from_revision}</span>}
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
                          className="inline-flex items-center gap-1 rounded-md border border-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-muted"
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
                          className="inline-flex items-center gap-1 rounded-md border border-primary-line bg-primary-soft px-2.5 py-1 text-xs font-medium text-primary-strong hover:bg-primary-soft-hover"
                        >
                          <RefreshCw className="h-3.5 w-3.5" />
                          Regenerate with Research
                        </button>
                      )}
                    </div>
                  </div>
                  {detail.stale_reason && <FeedbackBanner tone="error" message={detail.stale_reason} />}

                  {editMode ? (
                    <form onSubmit={(e) => void handleSave(e)} className="space-y-4">
                      <div className="grid gap-3 sm:grid-cols-2">
                        <label className="block text-xs">
                          <span className="font-medium text-ink-secondary">Title</span>
                          <input
                            type="text"
                            aria-label="Knowledge Pack Title"
                            value={draft.title ?? ''}
                            onChange={(e) =>
                              setDraft((prev) =>
                                prev ? { ...prev, title: e.target.value } : prev,
                              )
                            }
                            className="mt-1 w-full rounded-md border border-line-strong px-2.5 py-1.5 text-sm focus:border-primary-focus focus:outline-none"
                          />
                        </label>
                        <label className="block text-xs">
                          <span className="font-medium text-ink-secondary">Version Scope</span>
                          <input
                            type="text"
                            aria-label="Knowledge Pack Version Scope"
                            value={draft.version_scope ?? ''}
                            onChange={(e) =>
                              setDraft((prev) =>
                                prev ? { ...prev, version_scope: e.target.value } : prev,
                              )
                            }
                            className="mt-1 w-full rounded-md border border-line-strong px-2.5 py-1.5 text-sm focus:border-primary-focus focus:outline-none"
                          />
                        </label>
                        <label className="block text-xs sm:col-span-2">
                          <span className="font-medium text-ink-secondary">Outcomes (one per line)</span>
                          <OutcomesTextarea
                            ariaLabel="Knowledge Pack Outcomes"
                            outcomes={draft.outcomes}
                            onChange={(next) =>
                              setDraft((prev) => (prev ? { ...prev, outcomes: next } : prev))
                            }
                          />
                        </label>
                      </div>

                      <KnowledgePackClaimsEditor
                        claims={draft.claims}
                        defaultSourceId={draft.claims[0]?.source_ids?.[0]}
                        onChange={(nextClaims) =>
                          setDraft((prev) =>
                            prev ? { ...prev, claims: nextClaims } : prev,
                          )
                        }
                      />

                      <KnowledgePackMisconceptionsEditor
                        subtopicId={subtopicId ?? detail.subtopic_id}
                        misconceptions={(draft.misconceptions ?? []) as KnowledgePackMisconception[]}
                        onChange={(nextMisconceptions) =>
                          setDraft((prev) =>
                            prev ? { ...prev, misconceptions: nextMisconceptions } : prev,
                          )
                        }
                      />

                      <div className="flex justify-end gap-2 border-t border-line pt-3">
                        <button
                          type="button"
                          onClick={() => {
                            setEditMode(false)
                            setDraft(buildEditableDraft(detail))
                            setValidationErrors([])
                          }}
                          className="rounded-lg border border-line-strong bg-surface px-3.5 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-subtle"
                        >
                          Cancel
                        </button>
                        <button
                          type="submit"
                          disabled={saving || revisionConflict}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-4 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
                        >
                          <Save className="h-3.5 w-3.5" />
                          {saving ? 'Saving…' : 'Save Changes'}
                        </button>
                      </div>
                    </form>
                  ) : (
                    <div className="space-y-4">
                      <div>
                        <h3 className="text-sm font-semibold text-ink">
                          {detail.pack?.title || detail.subtopic_id}
                        </h3>
                        {detail.pack?.version_scope && (
                          <p className="mt-0.5 text-xs text-ink-subtle">
                            Scope: {detail.pack.version_scope}
                          </p>
                        )}
                      </div>

                      {detail.verification && (
                        <section aria-label="Revision evidence" className="space-y-2 rounded-lg border border-line bg-surface-subtle p-3 text-xs text-ink-secondary">
                          <h4 className="font-semibold text-ink">Machine verified by {detail.verification.actor}</h4>
                          {detail.evidence_summary && (
                            <>
                              <p>Verified claims: {detail.evidence_summary.claim_ids.length} · Repair attempts: {detail.evidence_summary.repair_attempts}</p>
                              <ul className="space-y-2">
                                {detail.evidence_summary.sources.map((source) => {
                                  const href = source.url && safeHttpUrl(source.url)
                                  const label = source.title || source.source_id
                                  return (
                                    <li key={source.source_id ?? source.id} className="space-y-1 wrap-anywhere">
                                      {href ? <a href={href} target="_blank" rel="noreferrer" className="font-medium text-primary-strong underline">{label}</a> : <strong>{label}</strong>}
                                      {source.local_path && <p className="font-mono">{source.local_path}</p>}
                                      <blockquote className="border-l border-line-strong pl-2">{source.excerpt}</blockquote>
                                    </li>
                                  )
                                })}
                              </ul>
                            </>
                          )}
                        </section>
                      )}
                      {detail.approval && (
                        <p className="text-xs text-ink-secondary">
                          {detail.approval.kind === 'human' ? 'Learner approval' : 'Legacy review'} · {detail.approval.actor}
                        </p>
                      )}

                      <section className="space-y-2">
                        <h4 className="text-xs font-semibold tracking-wide text-ink-subtle uppercase">
                          Claims ({detail.claims.length})
                        </h4>
                        {detail.claims.map((claim) => (
                          <div
                            key={claim.claim_id}
                            className="space-y-1.5 rounded-lg border border-line bg-surface p-3 text-xs"
                          >
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-mono font-semibold text-ink-secondary">
                                {claim.claim_id}
                              </span>
                              <span className="rounded bg-surface-muted px-1.5 py-0.5 text-[10px] font-medium text-ink-muted">
                                {claim.claim_type}
                              </span>
                              {claim.source_ids?.map((sid) => (
                                <span
                                  key={sid}
                                  className="rounded bg-primary-soft px-1.5 py-0.5 font-mono text-[10px] text-primary-strong"
                                >
                                  {sid}
                                </span>
                              ))}
                            </div>
                            <p className="leading-relaxed text-ink-soft">{claim.statement}</p>
                            {claim.locators?.length > 0 && (
                              <ul className="space-y-0.5 text-[11px] text-ink-subtle">
                                {claim.locators.map((loc, idx) => (
                                  <li key={idx} className="wrap-anywhere font-mono">
                                    {formatLocatorDisplay(loc)}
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
                            <h4 className="text-xs font-semibold tracking-wide text-ink-subtle uppercase">
                              Misconceptions ({detail.pack.misconceptions.length})
                            </h4>
                            {(detail.pack.misconceptions as KnowledgePackMisconception[]).map(
                              (m, i) => (
                                <div
                                  key={`${m.misconception_id ?? i}-${i}`}
                                  className="rounded-lg border border-warning-line bg-warning-soft/40 p-3 text-xs"
                                >
                                  <p className="font-medium text-warning-text-darkest">
                                    Myth: {m.misconception}
                                  </p>
                                  <p className="mt-1 text-ink-secondary">
                                    Correction: {m.correction}
                                  </p>
                                </div>
                              ),
                            )}
                          </section>
                        )}
                      {detail.revisions.some((item) => item.revision !== detail.revision) && (
                        <section aria-label="Revision history" className="space-y-2 text-xs">
                          <h4 className="font-semibold text-ink">Revision history</h4>
                          <ul className="divide-y divide-line">
                            {detail.revisions.filter((item) => item.revision !== detail.revision).map((item) => (
                              <li key={item.revision} className="flex flex-wrap items-center justify-between gap-2 py-2">
                                <span>Revision {item.revision}{!item.restorable && ' · unavailable to restore'}</span>
                                {item.restorable && (
                                  <button type="button" disabled={saving || revisionConflict}
                                    className="rounded border border-line px-2 py-1 text-primary-strong"
                                    onClick={() => setRestoreRevision(item.revision)}>
                                    Restore revision {item.revision}
                                  </button>
                                )}
                              </li>
                            ))}
                          </ul>
                          {restoreRevision !== null && (
                            <div role="group" aria-label="Confirm revision restore" className="space-y-2 rounded-lg border border-line bg-surface-subtle p-3">
                              <p>Restore revision {restoreRevision} as a new revision? The current revision will remain in history.</p>
                              <div className="flex gap-2">
                                <button type="button" disabled={saving || revisionConflict} onClick={() => void handleRestore()}
                                  className="rounded bg-primary-solid px-2 py-1 text-on-accent">
                                  Confirm restore
                                </button>
                                <button type="button" disabled={saving} onClick={() => setRestoreRevision(null)} className="rounded border border-line px-2 py-1">
                                  Cancel restore
                                </button>
                              </div>
                            </div>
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
