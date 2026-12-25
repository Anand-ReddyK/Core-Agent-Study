import { useMemo, useState } from 'react'
import { Tabs } from '@base-ui/react/tabs'
import { BookText, Edit3, ExternalLink, Link2, Plus, Search, Trash2, Unlink } from 'lucide-react'
import { api, getErrorMessage } from '../api/client'
import type {
  AuthorityType,
  EvidenceQuality,
  FlashcardResponse,
  GlossaryResponse,
  GlossaryTermResponse,
  GlossaryTier,
  SourceResponse,
  SourceStatus,
  SubjectResponse,
} from '../api/types'
import {
  isSafeHttpUrl,
  qualityBadgeClass,
  splitCommaList,
  statusBadgeClass,
  tierBadgeClass,
} from '../lib/format'
import { FeedbackBanner } from './ui/FeedbackBanner'

const AUTHORITY_TYPES: AuthorityType[] = [
  'primary_documentation',
  'primary_standard',
  'authoritative_textbook',
  'peer_reviewed',
  'company_guidance',
  'curriculum_reference',
  'licence_documentation',
  'reference',
  'aggregator',
  'anecdote',
]

const EVIDENCE_QUALITIES: EvidenceQuality[] = [
  'primary',
  'company-guidance',
  'reference',
  'aggregator',
  'anecdote',
]

const SOURCE_STATUSES: SourceStatus[] = [
  'active',
  'draft',
  'quarantined',
  'deprecated',
  'superseded',
]

interface GlossarySourcesTabProps {
  subject: SubjectResponse
  glossary: GlossaryResponse | null
  sources: SourceResponse[]
  cards: FlashcardResponse[]
  onRefresh: () => Promise<void>
}

export function GlossarySourcesTab({
  subject,
  glossary,
  sources,
  cards,
  onRefresh,
}: GlossarySourcesTabProps) {
  const [subTab, setSubTab] = useState<'glossary' | 'sources'>('glossary')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  // Glossary state
  const [search, setSearch] = useState('')
  const [tierFilter, setTierFilter] = useState<string>('all')
  const [showTermForm, setShowTermForm] = useState(false)
  const [editingTermId, setEditingTermId] = useState<number | null>(null)
  const [termName, setTermName] = useState('')
  const [termDef, setTermDef] = useState('')
  const [termTier, setTermTier] = useState<GlossaryTier>('must-know')
  const [termCluster, setTermCluster] = useState('')
  const [termAmbiguity, setTermAmbiguity] = useState('')
  const [termAliases, setTermAliases] = useState('')
  const [termAvoid, setTermAvoid] = useState('')
  const [termSources, setTermSources] = useState('')
  const [termUsedIn, setTermUsedIn] = useState('')
  const [termCardId, setTermCardId] = useState('')

  // Source state
  const [showSourceForm, setShowSourceForm] = useState(false)
  const [attachMode, setAttachMode] = useState(false)
  const [editingSourceId, setEditingSourceId] = useState<string | null>(null)
  const [sourceId, setSourceId] = useState('')
  const [sourceTitle, setSourceTitle] = useState('')
  const [sourceUrl, setSourceUrl] = useState('')
  const [sourceAuthority, setSourceAuthority] = useState<AuthorityType>('primary_documentation')
  const [sourceQuality, setSourceQuality] = useState<EvidenceQuality>('primary')
  const [sourceStatus, setSourceStatus] = useState<SourceStatus>('active')
  const [sourceTopics, setSourceTopics] = useState('')
  const [confirmUpdateShared, setConfirmUpdateShared] = useState(false)

  const filteredTerms = useMemo(() => {
    const terms = glossary?.terms ?? []
    const q = search.trim().toLowerCase()
    return terms.filter((t) => {
      if (tierFilter !== 'all' && t.tier !== tierFilter) return false
      if (!q) return true
      return (
        t.term.toLowerCase().includes(q) ||
        t.definition.toLowerCase().includes(q) ||
        t.aliases.some((a) => a.toLowerCase().includes(q))
      )
    })
  }, [glossary, search, tierFilter])

  const openCreateTerm = () => {
    setEditingTermId(null)
    setTermName('')
    setTermDef('')
    setTermTier('must-know')
    setTermCluster('')
    setTermAmbiguity('')
    setTermAliases('')
    setTermAvoid('')
    setTermSources('')
    setTermUsedIn('')
    setTermCardId('')
    setShowTermForm(true)
    setError(null)
  }

  const openEditTerm = (term: GlossaryTermResponse) => {
    setEditingTermId(term.id)
    setTermName(term.term)
    setTermDef(term.definition)
    setTermTier((term.tier as GlossaryTier) || 'must-know')
    setTermCluster(term.cluster ?? '')
    setTermAmbiguity(term.ambiguity_note ?? '')
    setTermAliases(term.aliases.join(', '))
    setTermAvoid(
      term.avoid.map((a) => (a.why ? `${a.term}: ${a.why}` : a.term)).join('\n'),
    )
    setTermSources(term.source_ids.join(', '))
    setTermUsedIn(term.used_in.join(', '))
    setTermCardId(term.card_id ?? '')
    setShowTermForm(true)
    setError(null)
  }

  const parseAvoidLines = (text: string) =>
    text
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean)
      .map((line) => {
        const idx = line.indexOf(':')
        if (idx === -1) return { term: line, why: '' }
        return { term: line.slice(0, idx).trim(), why: line.slice(idx + 1).trim() }
      })

  const handleSaveTerm = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!termName.trim() || !termDef.trim()) return
    const usedInList = splitCommaList(termUsedIn)
    const payload = {
      term: termName.trim(),
      definition: termDef.trim(),
      tier: termTier,
      cluster: termCluster.trim() || null,
      ambiguity_note: termAmbiguity.trim() || null,
      aliases: splitCommaList(termAliases),
      avoid: parseAvoidLines(termAvoid),
      source_ids: splitCommaList(termSources),
      used_in: usedInList,
      card_id: termCardId || null,
    }
    setBusy(true)
    setError(null)
    try {
      if (editingTermId !== null) {
        await api.glossary.updateTerm(subject.id, editingTermId, payload)
      } else {
        await api.glossary.createTerm(subject.id, payload)
      }
      setShowTermForm(false)
      setEditingTermId(null)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const handleDeleteTerm = async (termId: number) => {
    setBusy(true)
    setError(null)
    try {
      await api.glossary.deleteTerm(subject.id, termId)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const openCreateSource = (attach: boolean) => {
    setEditingSourceId(null)
    setAttachMode(attach)
    setSourceId('')
    setSourceTitle('')
    setSourceUrl('')
    setSourceAuthority('primary_documentation')
    setSourceQuality('primary')
    setSourceStatus('active')
    setSourceTopics('')
    setConfirmUpdateShared(false)
    setShowSourceForm(true)
    setError(null)
  }

  const openEditSource = (src: SourceResponse) => {
    setEditingSourceId(src.id)
    setAttachMode(false)
    setSourceId(src.id)
    setSourceTitle(src.title)
    setSourceUrl(src.url ?? '')
    setSourceAuthority((src.authority_type as AuthorityType) || 'reference')
    setSourceQuality((src.evidence_quality as EvidenceQuality) || 'reference')
    setSourceStatus((src.status as SourceStatus) || 'active')
    setSourceTopics(src.topics.join(', '))
    setConfirmUpdateShared(false)
    setShowSourceForm(true)
    setError(null)
  }

  const editingSource = editingSourceId
    ? sources.find((s) => s.id === editingSourceId) ?? null
    : null
  const editingIsShared = Boolean(editingSource && editingSource.subject_ids.length > 1)

  const handleSaveSource = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!sourceId.trim()) return
    setBusy(true)
    setError(null)
    try {
      if (editingSourceId) {
        await api.sources.update(
          subject.id,
          editingSourceId,
          {
            title: sourceTitle.trim(),
            url: sourceUrl.trim() || null,
            authority_type: sourceAuthority,
            evidence_quality: sourceQuality,
            status: sourceStatus,
            topics: splitCommaList(sourceTopics),
          },
          editingIsShared && confirmUpdateShared,
        )
      } else if (attachMode) {
        await api.sources.createOrAttach(subject.id, {
          id: sourceId.trim(),
          attach_existing: true,
        })
      } else {
        await api.sources.createOrAttach(subject.id, {
          id: sourceId.trim(),
          attach_existing: false,
          title: sourceTitle.trim(),
          url: sourceUrl.trim() || null,
          authority_type: sourceAuthority,
          evidence_quality: sourceQuality,
          status: sourceStatus,
          topics: splitCommaList(sourceTopics),
        })
      }
      setShowSourceForm(false)
      setEditingSourceId(null)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const handleDeleteSource = async (id: string) => {
    setBusy(true)
    setError(null)
    try {
      await api.sources.unlinkOrDelete(subject.id, id)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Tabs.Root
      value={subTab}
      onValueChange={(v) => {
        setSubTab(v as 'glossary' | 'sources')
        setError(null)
      }}
      className="space-y-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Tabs.List className="inline-flex rounded-lg border border-line bg-surface-muted p-0.5 text-sm">
          <Tabs.Tab
            value="glossary"
            className="inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium text-ink-muted transition data-[active]:bg-surface data-[active]:text-ink data-[active]:shadow-xs"
          >
            <BookText className="h-3.5 w-3.5" />
            Glossary ({glossary?.terms.length ?? 0})
          </Tabs.Tab>
          <Tabs.Tab
            value="sources"
            className="inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium text-ink-muted transition data-[active]:bg-surface data-[active]:text-ink data-[active]:shadow-xs"
          >
            <Link2 className="h-3.5 w-3.5" />
            Sources ({sources.length})
          </Tabs.Tab>
        </Tabs.List>

        {subTab === 'glossary' ? (
          <button
            type="button"
            onClick={openCreateTerm}
            className="inline-flex items-center gap-1 rounded-lg bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover"
          >
            <Plus className="h-3.5 w-3.5" />
            Add Term
          </button>
        ) : (
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => openCreateSource(true)}
              className="inline-flex items-center gap-1 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-subtle"
            >
              <Link2 className="h-3.5 w-3.5" />
              Attach Existing
            </button>
            <button
              type="button"
              onClick={() => openCreateSource(false)}
              className="inline-flex items-center gap-1 rounded-lg bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover"
            >
              <Plus className="h-3.5 w-3.5" />
              Add Source
            </button>
          </div>
        )}
      </div>

      {error && (
        <FeedbackBanner tone="error" message={error} onDismiss={() => setError(null)} />
      )}

      {/* GLOSSARY SUB-TAB */}
      <Tabs.Panel value="glossary" className="space-y-4">
        <div className="flex flex-wrap items-center gap-3">
          <div className="relative flex-1 min-w-[200px]">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-ink-faint" />
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search terms, definitions, aliases…"
              className="w-full rounded-lg border border-line-strong bg-surface py-1.5 pl-9 pr-3 text-sm focus:border-primary-focus focus:outline-none"
            />
          </div>
          <select
            aria-label="Filter glossary tier"
            value={tierFilter}
            onChange={(e) => setTierFilter(e.target.value)}
            className="rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm"
          >
            <option value="all">All tiers</option>
            <option value="must-know">must-know</option>
            <option value="recognise">recognise</option>
            <option value="incidental">incidental</option>
          </select>
        </div>

        {showTermForm && (
          <form
            onSubmit={(e) => void handleSaveTerm(e)}
            className="rounded-xl border border-primary-line bg-primary-soft/30 p-4 space-y-3"
          >
            <h3 className="text-sm font-semibold text-ink">
              {editingTermId !== null ? 'Edit Glossary Term' : 'New Glossary Term'}
            </h3>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Term *</span>
                <input
                  required
                  type="text"
                  value={termName}
                  onChange={(e) => setTermName(e.target.value)}
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                />
              </label>
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Tier</span>
                <select
                  value={termTier}
                  onChange={(e) => setTermTier(e.target.value as GlossaryTier)}
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                >
                  <option value="must-know">must-know</option>
                  <option value="recognise">recognise</option>
                  <option value="incidental">incidental</option>
                </select>
              </label>
              <label className="block text-xs sm:col-span-2">
                <span className="font-medium text-ink-secondary">Definition *</span>
                <textarea
                  required
                  rows={2}
                  value={termDef}
                  onChange={(e) => setTermDef(e.target.value)}
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                />
              </label>
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Cluster</span>
                <input
                  type="text"
                  value={termCluster}
                  onChange={(e) => setTermCluster(e.target.value)}
                  placeholder="Optional group, e.g., Isolation levels"
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                />
              </label>
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Ambiguity note</span>
                <input
                  type="text"
                  value={termAmbiguity}
                  onChange={(e) => setTermAmbiguity(e.target.value)}
                  placeholder="Optional disambiguation"
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                />
              </label>
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Aliases (comma-separated)</span>
                <input
                  type="text"
                  value={termAliases}
                  onChange={(e) => setTermAliases(e.target.value)}
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                />
              </label>
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Linked Flashcard (optional)</span>
                <select
                  value={termCardId}
                  onChange={(e) => setTermCardId(e.target.value)}
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                >
                  <option value="">None</option>
                  {cards.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.front.slice(0, 60)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Source IDs (comma-separated)</span>
                <input
                  type="text"
                  value={termSources}
                  onChange={(e) => setTermSources(e.target.value)}
                  placeholder="e.g., clrs-book"
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-xs"
                />
              </label>
              <label className="block text-xs">
                <span className="font-medium text-ink-secondary">Used In Subtopics (IDs)</span>
                <input
                  type="text"
                  value={termUsedIn}
                  onChange={(e) => setTermUsedIn(e.target.value)}
                  placeholder="comma-separated IDs"
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-xs"
                />
              </label>
              <label className="block text-xs sm:col-span-2">
                <span className="font-medium text-ink-secondary">Avoid terms (one per line: term: why)</span>
                <textarea
                  rows={2}
                  value={termAvoid}
                  onChange={(e) => setTermAvoid(e.target.value)}
                  className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-xs"
                />
              </label>
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowTermForm(false)}
                className="rounded border border-line-strong bg-surface px-3 py-1.5 text-xs text-ink-secondary"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={busy}
                className="rounded bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover"
              >
                Save Term
              </button>
            </div>
          </form>
        )}

        {filteredTerms.length === 0 ? (
          <div className="rounded-xl border border-dashed border-line-strong bg-surface p-8 text-center text-sm text-ink-subtle">
            No glossary terms match your filters.
          </div>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {filteredTerms.map((term) => (
              <article
                key={term.id}
                className="flex flex-col justify-between rounded-xl border border-line bg-surface p-4 shadow-xs"
              >
                <div className="space-y-2">
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-sm font-semibold text-ink">
                        {term.term}
                      </h3>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${tierBadgeClass(
                          term.tier,
                        )}`}
                      >
                        {term.tier}
                      </span>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        onClick={() => openEditTerm(term)}
                        aria-label={`Edit term ${term.term}`}
                        className="rounded p-1 text-ink-faint hover:bg-surface-muted hover:text-ink-secondary"
                      >
                        <Edit3 className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleDeleteTerm(term.id)}
                        aria-label={`Delete term ${term.term}`}
                        className="rounded p-1 text-ink-faint hover:bg-danger-soft hover:text-danger-text"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                  <p className="text-sm text-ink-muted">{term.definition}</p>
                  {term.cluster && (
                    <p className="text-xs text-ink-subtle">
                      <span className="font-medium">Cluster:</span> {term.cluster}
                    </p>
                  )}
                  {term.ambiguity_note && (
                    <p className="text-xs text-ink-subtle">
                      <span className="font-medium">Ambiguity:</span> {term.ambiguity_note}
                    </p>
                  )}
                  {term.aliases.length > 0 && (
                    <p className="text-xs text-ink-subtle">
                      <span className="font-medium">Aliases:</span> {term.aliases.join(', ')}
                    </p>
                  )}
                  {term.avoid.length > 0 && (
                    <p className="text-xs text-danger-text-strong">
                      <span className="font-medium">Avoid:</span>{' '}
                      {term.avoid.map((a) => (a.why ? `${a.term} (${a.why})` : a.term)).join('; ')}
                    </p>
                  )}
                  {term.archived && (
                    <span className="inline-flex rounded-full bg-surface-muted px-2 py-0.5 text-[11px] font-medium text-ink-muted">
                      archived
                    </span>
                  )}
                  {(term.introduced_session_id ||
                    term.introduced_subtopic_id ||
                    term.introduced_timestamp) && (
                    <p className="text-[11px] text-ink-subtle">
                      <span className="font-medium">Introduced:</span>{' '}
                      {[
                        term.introduced_session_id,
                        term.introduced_subtopic_id,
                        term.introduced_timestamp,
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </p>
                  )}
                </div>
                {(term.source_ids.length > 0 || term.used_in.length > 0) && (
                  <div className="mt-3 flex flex-wrap gap-1.5 border-t border-line-subtle pt-2.5 text-[11px] text-ink-subtle">
                    {term.source_ids.map((sid) => (
                      <span key={sid} className="rounded bg-surface-muted px-1.5 py-0.5 font-mono">
                        src:{sid}
                      </span>
                    ))}
                    {term.used_in.map((subId) => (
                      <span key={subId} className="rounded bg-primary-soft px-1.5 py-0.5 font-mono text-primary-strong">
                        {subId}
                      </span>
                    ))}
                  </div>
                )}
              </article>
            ))}
          </div>
        )}
      </Tabs.Panel>

      {/* SOURCES SUB-TAB */}
      <Tabs.Panel value="sources" className="space-y-4">
        {showSourceForm && (
          <form
            onSubmit={(e) => void handleSaveSource(e)}
            className="rounded-xl border border-primary-line bg-primary-soft/30 p-4 space-y-3"
          >
            <h3 className="text-sm font-semibold text-ink">
              {editingSourceId
                ? `Edit Source (${editingSourceId})`
                : attachMode
                  ? 'Attach Existing Source'
                  : 'Add New Source'}
            </h3>
            {editingIsShared && editingSource && (
              <div className="rounded-lg border border-warning-line bg-warning-soft px-3 py-2 text-xs text-warning-text-darker space-y-1.5">
                <p>
                  This source is shared across {editingSource.subject_ids.length} subjects (
                  <span className="font-mono">{editingSource.subject_ids.join(', ')}</span>).
                  Saving changes will update it for all linked subjects.
                </p>
                <label className="inline-flex cursor-pointer items-center gap-1.5 font-medium">
                  <input
                    type="checkbox"
                    checked={confirmUpdateShared}
                    onChange={(e) => setConfirmUpdateShared(e.target.checked)}
                    className="rounded border-warning-line-emphasis text-primary"
                  />
                  Update shared source across all linked subjects
                </label>
              </div>
            )}
            <div className="grid gap-3 sm:grid-cols-2">
              {!editingSourceId && (
                <label className="block text-xs">
                  <span className="font-medium text-ink-secondary">Source ID *</span>
                  <input
                    required
                    type="text"
                    value={sourceId}
                    onChange={(e) => setSourceId(e.target.value)}
                    placeholder="e.g., postgres-docs"
                    className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-sm"
                  />
                </label>
              )}
              {!attachMode && (
                <>
                  <label className="block text-xs">
                    <span className="font-medium text-ink-secondary">Title</span>
                    <input
                      type="text"
                      value={sourceTitle}
                      onChange={(e) => setSourceTitle(e.target.value)}
                      className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                    />
                  </label>
                  <label className="block text-xs sm:col-span-2">
                    <span className="font-medium text-ink-secondary">URL</span>
                    <input
                      type="url"
                      value={sourceUrl}
                      onChange={(e) => setSourceUrl(e.target.value)}
                      className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                    />
                  </label>
                  <label className="block text-xs">
                    <span className="font-medium text-ink-secondary">Authority Type</span>
                    <select
                      value={sourceAuthority}
                      onChange={(e) => setSourceAuthority(e.target.value as AuthorityType)}
                      className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                    >
                      {AUTHORITY_TYPES.map((a) => (
                        <option key={a} value={a}>
                          {a}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="block text-xs">
                    <span className="font-medium text-ink-secondary">Evidence Quality</span>
                    <select
                      value={sourceQuality}
                      onChange={(e) => setSourceQuality(e.target.value as EvidenceQuality)}
                      className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                    >
                      {EVIDENCE_QUALITIES.map((q) => (
                        <option key={q} value={q}>
                          {q}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="block text-xs">
                    <span className="font-medium text-ink-secondary">Status</span>
                    <select
                      value={sourceStatus}
                      onChange={(e) => setSourceStatus(e.target.value as SourceStatus)}
                      className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                    >
                      {SOURCE_STATUSES.map((s) => (
                        <option key={s} value={s}>
                          {s}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="block text-xs">
                    <span className="font-medium text-ink-secondary">Topics (comma-separated)</span>
                    <input
                      type="text"
                      value={sourceTopics}
                      onChange={(e) => setSourceTopics(e.target.value)}
                      className="mt-1 w-full rounded border border-line-strong bg-surface px-2.5 py-1.5 text-sm"
                    />
                  </label>
                </>
              )}
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowSourceForm(false)}
                className="rounded border border-line-strong bg-surface px-3 py-1.5 text-xs text-ink-secondary"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={busy}
                className="rounded bg-primary-solid px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-primary-solid-hover"
              >
                {attachMode ? 'Attach Source' : 'Save Source'}
              </button>
            </div>
          </form>
        )}

        {sources.length === 0 ? (
          <div className="rounded-xl border border-dashed border-line-strong bg-surface p-8 text-center text-sm text-ink-subtle">
            No sources linked to this Subject yet.
          </div>
        ) : (
          <div className="space-y-2.5">
            {sources.map((src) => {
              const isShared = src.subject_ids.length > 1
              return (
                <article
                  key={src.id}
                  data-testid={`source-row-${src.id}`}
                  className="flex flex-col justify-between gap-3 rounded-xl border border-line bg-surface p-4 shadow-xs sm:flex-row sm:items-start"
                >
                  <div className="min-w-0 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-sm font-semibold text-ink">
                        {src.title || src.id}
                      </h3>
                      <span className="font-mono text-xs text-ink-faint">{src.id}</span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${qualityBadgeClass(
                          src.evidence_quality,
                        )}`}
                      >
                        {src.evidence_quality}
                      </span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${statusBadgeClass(
                          src.status,
                        )}`}
                      >
                        {src.status}
                      </span>
                      {isShared && (
                        <span className="rounded-full bg-secondary-soft px-2 py-0.5 text-[11px] font-medium text-secondary-text ring-1 ring-inset ring-secondary-line">
                          Shared ({src.subject_ids.length} subjects)
                        </span>
                      )}
                    </div>
                    <p className="text-xs text-ink-subtle">{src.authority_type}</p>
                    {src.url &&
                      (isSafeHttpUrl(src.url) ? (
                        <a
                          href={src.url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-xs text-primary hover:underline"
                        >
                          {src.url}
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      ) : (
                        <span className="text-xs text-ink-subtle">{src.url}</span>
                      ))}
                  </div>

                  <div className="flex shrink-0 items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => openEditSource(src)}
                      aria-label={`Edit source ${src.id}`}
                      className="rounded border border-line p-1.5 text-ink-subtle hover:bg-surface-subtle hover:text-ink"
                    >
                      <Edit3 className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleDeleteSource(src.id)}
                      className="inline-flex items-center gap-1 rounded border border-danger-line bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft disabled:opacity-50"
                    >
                      {isShared ? (
                        <>
                          <Unlink className="h-3.5 w-3.5" />
                          Unlink
                        </>
                      ) : (
                        <>
                          <Trash2 className="h-3.5 w-3.5" />
                          Delete
                        </>
                      )}
                    </button>
                  </div>
                </article>
              )
            })}
          </div>
        )}
      </Tabs.Panel>
    </Tabs.Root>
  )
}
