import { useState } from 'react'
import { ExternalLink, Plus, Trash2 } from 'lucide-react'
import { api, getErrorMessage } from '../api/client'
import type {
  ResourceGapResponse,
  ResourceKind,
  ResourceResponse,
  SourceResponse,
  SubjectResponse,
} from '../api/types'
import { isSafeHttpUrl } from '../lib/format'
import { FeedbackBanner } from './ui/FeedbackBanner'

interface ResourcesTabProps {
  subject: SubjectResponse
  resources: ResourceResponse[]
  resourceGaps: ResourceGapResponse[]
  sources: SourceResponse[]
  onRefresh: () => Promise<void>
}

export function ResourcesTab({
  subject,
  resources,
  resourceGaps,
  sources,
  onRefresh,
}: ResourcesTabProps) {
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const [showResourceForm, setShowResourceForm] = useState(false)
  const [editingResourceId, setEditingResourceId] = useState<string | null>(null)
  const [resourceSourceId, setResourceSourceId] = useState('')
  const [resourceKind, setResourceKind] = useState<ResourceKind>('knowledge')
  const [resourceAnnotation, setResourceAnnotation] = useState('')
  const [resourceWhenToUse, setResourceWhenToUse] = useState('')
  const [resourceOptOut, setResourceOptOut] = useState('')

  const [showGapForm, setShowGapForm] = useState(false)
  const [editingGapId, setEditingGapId] = useState<string | null>(null)
  const [gapTitle, setGapTitle] = useState('')
  const [gapDescription, setGapDescription] = useState('')
  const [gapStatus, setGapStatus] = useState<'open' | 'covered'>('open')
  const [gapResolverId, setGapResolverId] = useState('')

  const activeResources = resources.filter((resource) => !resource.archived)
  const archivedResources = resources.filter((resource) => resource.archived)
  const knowledgeResources = activeResources.filter((r) => r.kind === 'knowledge')
  const wisdomResources = activeResources.filter((r) => r.kind === 'wisdom')
  const sourceById = new Map(sources.map((source) => [source.id, source]))
  const resourceById = new Map(resources.map((resource) => [resource.id, resource]))

  const openCreateResource = () => {
    setEditingResourceId(null)
    setResourceSourceId(sources[0]?.id ?? '')
    setResourceKind('knowledge')
    setResourceAnnotation('')
    setResourceWhenToUse('')
    setResourceOptOut('')
    setShowResourceForm(true)
    setError(null)
  }

  const openEditResource = (resource: ResourceResponse) => {
    setEditingResourceId(resource.id)
    setResourceSourceId(resource.source_id)
    setResourceKind(resource.kind === 'wisdom' ? 'wisdom' : 'knowledge')
    setResourceAnnotation(resource.annotation)
    setResourceWhenToUse(resource.when_to_use ?? '')
    setResourceOptOut(resource.community_opt_out_note ?? '')
    setShowResourceForm(true)
    setError(null)
  }

  const handleSaveResource = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!resourceSourceId.trim() || !resourceAnnotation.trim()) return
    setBusy(true)
    setError(null)
    try {
      const payload = {
        source_id: resourceSourceId,
        kind: resourceKind,
        annotation: resourceAnnotation.trim(),
        when_to_use: resourceWhenToUse.trim() || null,
        community_opt_out_note:
          resourceKind === 'wisdom' ? resourceOptOut.trim() || null : null,
      }
      if (editingResourceId) {
        await api.resources.update(subject.id, editingResourceId, payload)
      } else {
        await api.resources.create(subject.id, payload)
      }
      setShowResourceForm(false)
      setEditingResourceId(null)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const handleArchiveResource = async (resource: ResourceResponse) => {
    setBusy(true)
    setError(null)
    try {
      await api.resources.update(subject.id, resource.id, { archived: true })
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const handleRestoreResource = async (resource: ResourceResponse) => {
    setBusy(true)
    setError(null)
    try {
      await api.resources.update(subject.id, resource.id, { archived: false })
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const handleDeleteResource = async (resource: ResourceResponse) => {
    setBusy(true)
    setError(null)
    try {
      await api.resources.delete(subject.id, resource.id)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const handleReadResource = async (resource: ResourceResponse) => {
    setBusy(true)
    setError(null)
    try {
      await api.resources.read(subject.id, resource.id)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const openCreateGap = () => {
    setEditingGapId(null)
    setGapTitle('')
    setGapDescription('')
    setGapStatus('open')
    setGapResolverId('')
    setShowGapForm(true)
    setError(null)
  }

  const openEditGap = (gap: ResourceGapResponse) => {
    setEditingGapId(gap.id)
    setGapTitle(gap.title)
    setGapDescription(gap.description)
    setGapStatus(gap.status === 'covered' ? 'covered' : 'open')
    setGapResolverId(gap.resolving_resource_id ?? '')
    setShowGapForm(true)
    setError(null)
  }

  const handleSaveGap = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!gapTitle.trim()) return
    setBusy(true)
    setError(null)
    try {
      const payload = {
        title: gapTitle.trim(),
        description: gapDescription.trim(),
        status: gapStatus,
        resolving_resource_id:
          gapStatus === 'covered' && gapResolverId ? gapResolverId : null,
      }
      if (editingGapId) {
        await api.resourceGaps.update(subject.id, editingGapId, payload)
      } else {
        await api.resourceGaps.create(subject.id, payload)
      }
      setShowGapForm(false)
      setEditingGapId(null)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const handleDeleteGap = async (gapId: string) => {
    setBusy(true)
    setError(null)
    try {
      await api.resourceGaps.delete(subject.id, gapId)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const renderResourceCard = (resource: ResourceResponse) => {
    const source = sourceById.get(resource.source_id)
    const isRead = Boolean(resource.read_excerpt)
    const canRead = Boolean(source?.url || source?.local_path)
    return (
      <article
        key={resource.id}
        data-testid={`resource-card-${resource.id}`}
        className="rounded-xl border border-line bg-surface p-4 shadow-xs space-y-2.5"
      >
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h4 className="text-sm font-semibold text-ink">
                {source?.title || resource.source_id}
              </h4>
              <span className="font-mono text-xs text-ink-faint">{resource.source_id}</span>
              <span className="rounded-full bg-surface-muted px-2 py-0.5 text-[11px] font-medium text-ink-secondary">
                {resource.kind}
              </span>
            </div>
            <p className="text-sm text-ink-muted">{resource.annotation}</p>
            {resource.when_to_use && (
              <p className="text-xs text-ink-subtle">
                <span className="font-medium">When to use:</span> {resource.when_to_use}
              </p>
            )}
            {resource.kind === 'wisdom' && resource.community_opt_out_note && (
              <p className="text-xs text-warning-text-strong">
                <span className="font-medium">Community opt-out note:</span>{' '}
                {resource.community_opt_out_note}
              </p>
            )}
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-1.5">
            {canRead && !resource.archived && (
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleReadResource(resource)}
                className="rounded border border-line px-2 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-subtle disabled:opacity-50"
              >
                {isRead ? 'Refresh read' : 'Read source'}
              </button>
            )}
            {!resource.archived && (
              <>
                <button
                  type="button"
                  onClick={() => openEditResource(resource)}
                  className="rounded border border-line px-2 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-subtle"
                >
                  Edit
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleArchiveResource(resource)}
                  className="rounded border border-line px-2 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-subtle disabled:opacity-50"
                >
                  Archive
                </button>
              </>
            )}
            {resource.archived && (
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleRestoreResource(resource)}
                className="rounded border border-line px-2 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-subtle disabled:opacity-50"
              >
                Restore
              </button>
            )}
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleDeleteResource(resource)}
              aria-label={`Remove resource ${resource.id}`}
              className="inline-flex items-center gap-1 rounded border border-danger-line px-2 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft disabled:opacity-50"
            >
              <Trash2 className="h-3.5 w-3.5" />
              Remove
            </button>
          </div>
        </div>

        <div className="space-y-2 border-t border-line-subtle pt-2.5 text-xs">
          {source?.url &&
            (isSafeHttpUrl(source.url) ? (
              <a
                href={source.url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-primary hover:underline"
              >
                {source.title || source.url}
                <ExternalLink className="h-3 w-3" />
              </a>
            ) : (
              <span className="text-ink-subtle">{source.url}</span>
            ))}
          {source?.local_path && (
            <p className="font-mono text-ink-subtle">Local: {source.local_path}</p>
          )}
          <p
            data-testid="resource-read-status"
            className={
              isRead
                ? 'font-medium text-success-text-strong'
                : 'font-medium text-ink-subtle'
            }
          >
            {isRead ? 'Read verified' : 'No verified read'}
            {resource.read_excerpt_fetched_at
              ? ` · fetched ${resource.read_excerpt_fetched_at}`
              : ''}
          </p>
          {resource.read_excerpt && (
            <p className="rounded bg-surface-muted p-2 text-ink-muted">
              {resource.read_excerpt}
            </p>
          )}
        </div>
      </article>
    )
  }

  return (
    <div className="space-y-4">
      {error && (
        <FeedbackBanner tone="error" message={error} onDismiss={() => setError(null)} />
      )}

      {showResourceForm && (
        <form
          data-testid="resource-form"
          onSubmit={(event) => void handleSaveResource(event)}
          className="rounded-xl border border-primary-line bg-primary-soft/30 p-4 space-y-3"
        >
          <h3 className="text-sm font-semibold text-ink">
            {editingResourceId ? 'Edit Resource' : 'New Resource'}
          </h3>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block text-xs">
              <span className="font-medium text-ink-secondary">Source *</span>
              <select
                required
                value={resourceSourceId}
                onChange={(event) => setResourceSourceId(event.target.value)}
                className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
              >
                <option value="">Select a source</option>
                {sources.map((source) => (
                  <option key={source.id} value={source.id}>
                    {source.title || source.id}
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-xs">
              <span className="font-medium text-ink-secondary">Kind</span>
              <select
                value={resourceKind}
                onChange={(event) => {
                  const nextKind = event.target.value as ResourceKind
                  setResourceKind(nextKind)
                  if (nextKind !== 'wisdom') setResourceOptOut('')
                }}
                className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
              >
                <option value="knowledge">Knowledge</option>
                <option value="wisdom">Wisdom / Community</option>
              </select>
            </label>
            <label className="block text-xs sm:col-span-2">
              <span className="font-medium text-ink-secondary">Annotation *</span>
              <textarea
                required
                rows={2}
                value={resourceAnnotation}
                onChange={(event) => setResourceAnnotation(event.target.value)}
                className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
              />
            </label>
            <label className="block text-xs">
              <span className="font-medium text-ink-secondary">When to use</span>
              <input
                type="text"
                value={resourceWhenToUse}
                onChange={(event) => setResourceWhenToUse(event.target.value)}
                className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
              />
            </label>
            {resourceKind === 'wisdom' && (
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Community opt-out note</span>
                <input
                  type="text"
                  value={resourceOptOut}
                  onChange={(event) => setResourceOptOut(event.target.value)}
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                />
              </label>
            )}
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => {
                setShowResourceForm(false)
                setEditingResourceId(null)
              }}
              className="rounded border border-line-strong bg-surface px-3 py-1.5 text-xs text-ink-secondary"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={busy}
              className="rounded bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
            >
              Save Resource
            </button>
          </div>
        </form>
      )}

      <section data-testid="resources-knowledge" className="space-y-3">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-ink">
            Knowledge ({knowledgeResources.length})
          </h3>
          <button
            type="button"
            onClick={openCreateResource}
            className="inline-flex items-center gap-1 rounded-lg bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover"
          >
            <Plus className="h-3.5 w-3.5" />
            Add Resource
          </button>
        </div>
        {knowledgeResources.length === 0 ? (
          <div className="rounded-xl border border-dashed border-line-strong bg-surface p-6 text-center text-sm text-ink-subtle">
            No Knowledge resources curated yet.
          </div>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">{knowledgeResources.map(renderResourceCard)}</div>
        )}
      </section>

      <section data-testid="resources-wisdom" className="space-y-3">
        <h3 className="text-sm font-semibold text-ink">
          Wisdom (Communities) ({wisdomResources.length})
        </h3>
        {wisdomResources.length === 0 ? (
          <div className="rounded-xl border border-dashed border-line-strong bg-surface p-6 text-center text-sm text-ink-subtle">
            No Wisdom or Community resources curated yet.
          </div>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">{wisdomResources.map(renderResourceCard)}</div>
        )}
      </section>

      <section data-testid="resources-archived" className="space-y-3">
        <h3 className="text-sm font-semibold text-ink">
          Archived ({archivedResources.length})
        </h3>
        {archivedResources.length === 0 ? (
          <div className="rounded-xl border border-dashed border-line-strong bg-surface p-6 text-center text-sm text-ink-subtle">
            No archived resources.
          </div>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {archivedResources.map(renderResourceCard)}
          </div>
        )}
      </section>

      <section data-testid="resources-gaps" className="space-y-3">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-ink">Gaps ({resourceGaps.length})</h3>
          <button
            type="button"
            onClick={openCreateGap}
            className="inline-flex items-center gap-1 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-subtle"
          >
            <Plus className="h-3.5 w-3.5" />
            Add Gap
          </button>
        </div>

        {showGapForm && (
          <form
            data-testid="gap-form"
            onSubmit={(event) => void handleSaveGap(event)}
            className="rounded-xl border border-primary-line bg-primary-soft/30 p-4 space-y-3"
          >
            <h3 className="text-sm font-semibold text-ink">
              {editingGapId ? 'Edit Gap' : 'New Gap'}
            </h3>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Gap title *</span>
                <input
                  required
                  type="text"
                  value={gapTitle}
                  onChange={(event) => setGapTitle(event.target.value)}
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                />
              </label>
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Status</span>
                <select
                  value={gapStatus}
                  onChange={(event) =>
                    setGapStatus(event.target.value === 'covered' ? 'covered' : 'open')
                  }
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                >
                  <option value="open">open</option>
                  <option value="covered">covered</option>
                </select>
              </label>
              <label className="block text-xs sm:col-span-2">
                <span className="font-medium text-ink-secondary">Description</span>
                <textarea
                  rows={2}
                  value={gapDescription}
                  onChange={(event) => setGapDescription(event.target.value)}
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                />
              </label>
              <label className="block text-xs sm:col-span-2">
                <span className="font-medium text-ink-secondary">Resolving resource</span>
                <select
                  value={gapResolverId}
                  disabled={gapStatus === 'open'}
                  onChange={(event) => setGapResolverId(event.target.value)}
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm disabled:opacity-60"
                >
                  <option value="">None</option>
                  {resources.map((resource) => (
                    <option key={resource.id} value={resource.id}>
                      {resource.annotation.slice(0, 70)}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => {
                  setShowGapForm(false)
                  setEditingGapId(null)
                }}
                className="rounded border border-line-strong bg-surface px-3 py-1.5 text-xs text-ink-secondary"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={busy}
                className="rounded bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
              >
                Save Gap
              </button>
            </div>
          </form>
        )}

        {resourceGaps.length === 0 ? (
          <div className="rounded-xl border border-dashed border-line-strong bg-surface p-6 text-center text-sm text-ink-subtle">
            No Resource Gaps recorded.
          </div>
        ) : (
          <div className="space-y-2.5">
            {resourceGaps.map((gap) => {
              const resolver = gap.resolving_resource_id
                ? resourceById.get(gap.resolving_resource_id)
                : undefined
              return (
                <article
                  key={gap.id}
                  data-testid={`gap-card-${gap.id}`}
                  className="flex flex-col justify-between gap-2 rounded-xl border border-line bg-surface p-4 shadow-xs sm:flex-row sm:items-start"
                >
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h4 className="text-sm font-semibold text-ink">{gap.title}</h4>
                      <span className="rounded-full bg-surface-muted px-2 py-0.5 text-[11px] font-medium text-ink-secondary">
                        {gap.status}
                      </span>
                    </div>
                    {gap.description && (
                      <p className="text-sm text-ink-muted">{gap.description}</p>
                    )}
                    {resolver && (
                      <p className="text-xs text-ink-subtle">
                        Resolved by: {resolver.annotation}
                      </p>
                    )}
                    {!resolver && gap.resolving_resource_id && (
                      <p className="font-mono text-xs text-ink-subtle">
                        Resolved by: {gap.resolving_resource_id}
                      </p>
                    )}
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => openEditGap(gap)}
                      className="rounded border border-line px-2 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-subtle"
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleDeleteGap(gap.id)}
                      className="rounded border border-danger-line px-2 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft disabled:opacity-50"
                    >
                      Remove
                    </button>
                  </div>
                </article>
              )
            })}
          </div>
        )}
      </section>
    </div>
  )
}
