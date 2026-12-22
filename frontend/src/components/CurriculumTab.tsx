import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Edit3,
  FileText,
  GitBranch,
  Layers,
  Play,
  Plus,
  Sparkles,
  Trash2,
} from 'lucide-react'
import { ApiError, api, getErrorMessage } from '../api/client'
import type {
  KnowledgePackStatusItem,
  ReadinessResult,
  ResearchBatchContext,
} from '../api/runtimeTypes'
import type {
  CurriculumTreeResponse,
  SubjectResponse,
  SubtopicNode,
  SubtopicTier,
  TopicNode,
} from '../api/types'
import {
  formatMasteryPercent,
  masteryBarClass,
  slugify,
  splitCommaList,
  tierBadgeClass,
} from '../lib/format'
import { KnowledgePackDrawer } from './KnowledgePackDrawer'
import { FeedbackBanner } from './ui/FeedbackBanner'

interface CurriculumTabProps {
  subject: SubjectResponse
  curriculum: CurriculumTreeResponse | null
  loading: boolean
  onRefresh: () => Promise<void>
  onOpenNote: (subtopicId: string) => void
  onOpenCards: (subtopicId: string) => void
  onStartResearch?: (ctx: ResearchBatchContext) => Promise<void> | void
  onStartLearn?: (subtopicId: string) => Promise<void> | void
}

export function CurriculumTab({
  subject,
  curriculum,
  loading,
  onRefresh,
  onOpenNote,
  onOpenCards,
  onStartResearch,
  onStartLearn,
}: CurriculumTabProps) {
  const [collapsedTopics, setCollapsedTopics] = useState<Set<string>>(new Set())
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [packStatuses, setPackStatuses] = useState<Map<string, KnowledgePackStatusItem>>(
    () => new Map(),
  )
  const [blockedReadiness, setBlockedReadiness] = useState<ReadinessResult | null>(null)
  const [drawerSubtopic, setDrawerSubtopic] = useState<{
    subtopicId: string
    subtopicTitle: string
    topicId: string
    topicTitle: string
  } | null>(null)

  const loadPackStatuses = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const res = await api.knowledgePacks.list(subject.id, signal)
        if (signal?.aborted) return
        setPackStatuses(new Map(res.items.map((item) => [item.subtopic_id, item])))
      } catch {
        // Non-fatal: curriculum tree remains usable even if pack status fails.
      }
    },
    [subject.id],
  )

  useEffect(() => {
    const controller = new AbortController()
    void loadPackStatuses(controller.signal)
    return () => controller.abort()
  }, [loadPackStatuses, curriculum])

  const handleLearnClick = async (sub: SubtopicNode, topic: TopicNode) => {
    setError(null)
    setBlockedReadiness(null)
    setBusy(true)
    try {
      const readiness = await api.knowledgePacks.readiness(subject.id, 'learn', [sub.id])
      if (!readiness.ready) {
        setBlockedReadiness({
          ...readiness,
          subtopic_id: readiness.subtopic_id ?? sub.id,
          topic_id: readiness.topic_id ?? topic.id,
          topic_title: readiness.topic_title ?? topic.title,
        })
        return
      }
      if (onStartLearn) {
        await onStartLearn(sub.id)
      }
    } catch (err) {
      if (err instanceof ApiError && err.code === 'pack_missing' && err.readiness) {
        setBlockedReadiness(err.readiness)
      } else {
        setError(getErrorMessage(err))
      }
    } finally {
      setBusy(false)
    }
  }

  const handleLaunchTopicResearch = async (
    topic: TopicNode,
    overrideSubtopicIds?: string[],
  ) => {
    if (!onStartResearch) return
    setBlockedReadiness(null)
    const unpackedIds =
      overrideSubtopicIds ??
      topic.subtopics
        .filter((s) => !packStatuses.get(s.id)?.has_active_pack)
        .map((s) => s.id)
    const targets = unpackedIds.length > 0 ? unpackedIds : topic.subtopics.map((s) => s.id)
    await onStartResearch({
      topicId: topic.id,
      topicTitle: topic.title,
      subtopicIds: targets,
    })
  }

  // Topic creation / edit
  const [showAddTopic, setShowAddTopic] = useState(false)
  const [newTopicTitle, setNewTopicTitle] = useState('')
  const [newTopicId, setNewTopicId] = useState('')
  const [newTopicIdTouched, setNewTopicIdTouched] = useState(false)
  const [newTopicDesc, setNewTopicDesc] = useState('')
  const [editingTopicId, setEditingTopicId] = useState<string | null>(null)
  const [editTopicTitle, setEditTopicTitle] = useState('')
  const [editTopicDesc, setEditTopicDesc] = useState('')

  // Subtopic creation / edit
  const [addingSubToTopic, setAddingSubToTopic] = useState<string | null>(null)
  const [newSubTitle, setNewSubTitle] = useState('')
  const [newSubId, setNewSubId] = useState('')
  const [newSubIdTouched, setNewSubIdTouched] = useState(false)
  const [newSubTier, setNewSubTier] = useState<SubtopicTier>('core')
  const [newSubDesc, setNewSubDesc] = useState('')

  const [editingSubId, setEditingSubId] = useState<string | null>(null)
  const [editSubTitle, setEditSubTitle] = useState('')
  const [editSubTier, setEditSubTier] = useState<SubtopicTier>('core')
  const [editSubDesc, setEditSubDesc] = useState('')
  const [editSubOrderIndex, setEditSubOrderIndex] = useState(0)
  const [editSubSourceIds, setEditSubSourceIds] = useState('')
  const [editSubArchived, setEditSubArchived] = useState(false)
  const [editSubThresholds, setEditSubThresholds] = useState<Record<string, string>>({})

  // Prerequisite editor
  const [editingPrereqsSubId, setEditingPrereqsSubId] = useState<string | null>(null)
  const [selectedPrereqs, setSelectedPrereqs] = useState<string[]>([])

  const topics = curriculum?.topics ?? []
  const allSubtopics = useMemo(
    () => topics.flatMap((t) => t.subtopics),
    [topics],
  )
  const subtopicById = useMemo(
    () => new Map(allSubtopics.map((s) => [s.id, s])),
    [allSubtopics],
  )
  const milestoneLabels = useMemo(
    () => new Map(subject.milestones.map((m) => [m.id, m.label])),
    [subject.milestones],
  )

  const toggleTopic = (topicId: string) => {
    setCollapsedTopics((prev) => {
      const next = new Set(prev)
      if (next.has(topicId)) next.delete(topicId)
      else next.add(topicId)
      return next
    })
  }

  const handleCreateTopic = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newTopicId.trim() || !newTopicTitle.trim()) return
    setBusy(true)
    setError(null)
    try {
      await api.curriculum.createTopic({
        id: newTopicId.trim(),
        subject_id: subject.id,
        title: newTopicTitle.trim(),
        description: newTopicDesc.trim(),
        order_index: topics.length,
      })
      setNewTopicTitle('')
      setNewTopicId('')
      setNewTopicIdTouched(false)
      setNewTopicDesc('')
      setShowAddTopic(false)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const startEditTopic = (topic: TopicNode) => {
    setEditingTopicId(topic.id)
    setEditTopicTitle(topic.title)
    setEditTopicDesc(topic.description)
  }

  const handleUpdateTopic = async (e: React.FormEvent, topicId: string) => {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await api.curriculum.updateTopic(topicId, {
        title: editTopicTitle.trim(),
        description: editTopicDesc.trim(),
      })
      setEditingTopicId(null)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const handleDeleteTopic = async (topicId: string) => {
    setBusy(true)
    setError(null)
    try {
      await api.curriculum.deleteTopic(topicId)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const handleCreateSubtopic = async (e: React.FormEvent, topic: TopicNode) => {
    e.preventDefault()
    if (!newSubId.trim() || !newSubTitle.trim()) return
    setBusy(true)
    setError(null)
    try {
      await api.curriculum.createSubtopic({
        id: newSubId.trim(),
        subject_id: subject.id,
        topic_id: topic.id,
        title: newSubTitle.trim(),
        description: newSubDesc.trim(),
        tier: newSubTier,
        order_index: topic.subtopics.length,
      })
      setAddingSubToTopic(null)
      setNewSubTitle('')
      setNewSubId('')
      setNewSubIdTouched(false)
      setNewSubDesc('')
      setNewSubTier('core')
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const startEditSubtopic = (sub: SubtopicNode) => {
    setEditingPrereqsSubId(null)
    setEditingSubId(sub.id)
    setEditSubTitle(sub.title)
    setEditSubDesc(sub.description)
    setEditSubTier((sub.tier as SubtopicTier) || 'core')
    setEditSubOrderIndex(sub.order_index)
    setEditSubSourceIds(sub.source_ids.join(', '))
    setEditSubArchived(sub.archived)
    const initialOverrides: Record<string, string> = {}
    for (const m of subject.milestones) {
      if (sub.id in m.subtopic_thresholds) {
        initialOverrides[m.id] = String(m.subtopic_thresholds[sub.id])
      } else {
        initialOverrides[m.id] = ''
      }
    }
    setEditSubThresholds(initialOverrides)
  }

  const handleUpdateSubtopic = async (e: React.FormEvent, subId: string) => {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await api.curriculum.updateSubtopic(subId, {
        title: editSubTitle.trim(),
        description: editSubDesc.trim(),
        tier: editSubTier,
        order_index: Number(editSubOrderIndex) || 0,
        source_ids: splitCommaList(editSubSourceIds),
        archived: editSubArchived,
      })

      let milestonesChanged = false
      const nextMilestones = subject.milestones.map((m) => {
        const raw = (editSubThresholds[m.id] ?? '').trim()
        const hadPrev = subId in m.subtopic_thresholds
        const prevVal = m.subtopic_thresholds[subId]
        const nextThresholds = { ...m.subtopic_thresholds }
        if (!raw) {
          if (hadPrev) {
            delete nextThresholds[subId]
            milestonesChanged = true
          }
        } else {
          const parsed = Number(raw)
          if (!Number.isNaN(parsed) && parsed !== prevVal) {
            nextThresholds[subId] = parsed
            milestonesChanged = true
          }
        }
        return { ...m, subtopic_thresholds: nextThresholds }
      })
      if (milestonesChanged) {
        await api.subjects.update(subject.id, { milestones: nextMilestones })
      }
      setEditingSubId(null)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const handleDeleteSubtopic = async (subId: string) => {
    setBusy(true)
    setError(null)
    try {
      await api.curriculum.deleteSubtopic(subId)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const startEditPrereqs = (sub: SubtopicNode) => {
    setEditingSubId(null)
    setEditingPrereqsSubId(sub.id)
    setSelectedPrereqs([...sub.prerequisites])
    setError(null)
  }

  const togglePrereqChoice = (candidateId: string) => {
    setSelectedPrereqs((prev) =>
      prev.includes(candidateId)
        ? prev.filter((id) => id !== candidateId)
        : [...prev, candidateId],
    )
  }

  const handleSavePrereqs = async (subId: string) => {
    setBusy(true)
    setError(null)
    try {
      await api.curriculum.setPrerequisites(subId, selectedPrereqs)
      setEditingPrereqsSubId(null)
      await onRefresh()
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-slate-900">
            Curriculum Prerequisite Tree
          </h2>
          <p className="text-xs text-slate-500">
            {topics.length} topics · {allSubtopics.length} subtopics. Structural edits run directly via REST.
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            setShowAddTopic((prev) => !prev)
            setError(null)
          }}
          className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white shadow-xs hover:bg-indigo-700"
        >
          <Plus className="h-4 w-4" />
          Add Topic
        </button>
      </div>

      {error && (
        <FeedbackBanner tone="error" message={error} onDismiss={() => setError(null)} />
      )}

      {blockedReadiness && (
        <div
          role="alert"
          data-testid="pack-missing-prompt"
          className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 p-4 text-xs text-amber-950"
        >
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
            <div className="space-y-1">
              <p className="font-semibold text-amber-950">
                Knowledge Pack required before learning
              </p>
              <p className="text-amber-900">
                Topic <strong>{blockedReadiness.topic_title || blockedReadiness.topic_id}</strong>{' '}
                is missing active Knowledge Packs for:{' '}
                {[
                  ...blockedReadiness.missing_subtopics,
                  ...blockedReadiness.sibling_unpacked.filter(
                    (sib) =>
                      !blockedReadiness.missing_subtopics.some((m) => m.id === sib.id),
                  ),
                ]
                  .map((item) => item.title)
                  .join(', ') || blockedReadiness.subtopic_id}
                .
              </p>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {onStartResearch && blockedReadiness.topic_id && (
              <button
                type="button"
                onClick={() => {
                  const sibIds = [
                    ...blockedReadiness.missing_subtopics.map((s) => s.id),
                    ...blockedReadiness.sibling_unpacked.map((s) => s.id),
                  ]
                  const uniqueIds = Array.from(new Set(sibIds))
                  void onStartResearch({
                    topicId: blockedReadiness.topic_id ?? undefined,
                    topicTitle: blockedReadiness.topic_title ?? undefined,
                    subtopicIds: uniqueIds.length > 0 ? uniqueIds : undefined,
                  })
                  setBlockedReadiness(null)
                }}
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white shadow-xs hover:bg-indigo-700"
              >
                <Sparkles className="h-3.5 w-3.5" />
                Research Topic Batch
              </button>
            )}
            <button
              type="button"
              onClick={() => setBlockedReadiness(null)}
              className="rounded-md border border-amber-300 bg-white px-2.5 py-1.5 text-xs font-medium text-amber-900 hover:bg-amber-100"
            >
              Dismiss
            </button>
          </div>
        </div>
      )}

      {showAddTopic && (
        <form
          onSubmit={(e) => void handleCreateTopic(e)}
          className="rounded-xl border border-indigo-200 bg-indigo-50/40 p-4 space-y-3"
        >
          <h3 className="text-sm font-semibold text-slate-900">New Topic</h3>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block text-xs">
              <span className="font-medium text-slate-700">Topic Title *</span>
              <input
                required
                type="text"
                value={newTopicTitle}
                onChange={(e) => {
                  setNewTopicTitle(e.target.value)
                  if (!newTopicIdTouched) {
                    setNewTopicId(`${slugify(subject.id)}-${slugify(e.target.value)}`)
                  }
                }}
                placeholder="e.g., Dynamic Programming"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
              />
            </label>
            <label className="block text-xs">
              <span className="font-medium text-slate-700">Topic ID *</span>
              <input
                required
                type="text"
                value={newTopicId}
                onChange={(e) => {
                  setNewTopicIdTouched(true)
                  setNewTopicId(e.target.value)
                }}
                placeholder="e.g., algo-dp"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-mono text-sm focus:border-indigo-500 focus:outline-none"
              />
            </label>
            <label className="block text-xs sm:col-span-2">
              <span className="font-medium text-slate-700">Description</span>
              <input
                type="text"
                value={newTopicDesc}
                onChange={(e) => setNewTopicDesc(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
              />
            </label>
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowAddTopic(false)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={busy}
              className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
            >
              Save Topic
            </button>
          </div>
        </form>
      )}

      {loading && !curriculum ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
          Loading curriculum…
        </div>
      ) : topics.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">
          No topics in this Subject yet. Click <strong>Add Topic</strong> to build your curriculum tree.
        </div>
      ) : (
        <div className="space-y-3">
          {topics.map((topic) => {
            const isCollapsed = collapsedTopics.has(topic.id)
            const isEditingTopic = editingTopicId === topic.id
            return (
              <section
                key={topic.id}
                className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs"
              >
                {/* Topic Header */}
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 bg-slate-50/80 px-4 py-3">
                  {isEditingTopic ? (
                    <form
                      onSubmit={(e) => void handleUpdateTopic(e, topic.id)}
                      className="flex flex-1 flex-wrap items-center gap-2"
                    >
                      <input
                        required
                        type="text"
                        aria-label="Edit topic title"
                        value={editTopicTitle}
                        onChange={(e) => setEditTopicTitle(e.target.value)}
                        className="rounded border border-slate-300 bg-white px-2.5 py-1 text-sm font-medium focus:border-indigo-500 focus:outline-none"
                      />
                      <input
                        type="text"
                        aria-label="Edit topic description"
                        value={editTopicDesc}
                        onChange={(e) => setEditTopicDesc(e.target.value)}
                        placeholder="Description"
                        className="flex-1 min-w-[160px] rounded border border-slate-300 bg-white px-2.5 py-1 text-sm focus:border-indigo-500 focus:outline-none"
                      />
                      <button
                        type="submit"
                        disabled={busy}
                        className="rounded bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-700"
                      >
                        Save
                      </button>
                      <button
                        type="button"
                        onClick={() => setEditingTopicId(null)}
                        className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs text-slate-600 hover:bg-slate-50"
                      >
                        Cancel
                      </button>
                    </form>
                  ) : (
                    <>
                      <button
                        type="button"
                        onClick={() => toggleTopic(topic.id)}
                        className="flex min-w-0 items-center gap-2 text-left"
                      >
                        {isCollapsed ? (
                          <ChevronRight className="h-4 w-4 shrink-0 text-slate-400" />
                        ) : (
                          <ChevronDown className="h-4 w-4 shrink-0 text-slate-400" />
                        )}
                        <div className="min-w-0">
                          <h3 className="truncate text-sm font-semibold text-slate-900">
                            {topic.title}
                          </h3>
                          {topic.description && (
                            <p className="truncate text-xs text-slate-500">
                              {topic.description}
                            </p>
                          )}
                        </div>
                        <span className="ml-1 rounded-full bg-slate-200/70 px-2 py-0.5 text-[11px] font-medium text-slate-600">
                          {topic.subtopics.length}
                        </span>
                      </button>

                      <div className="flex items-center gap-1.5">
                        {onStartResearch && topic.subtopics.length > 0 && (
                          <button
                            type="button"
                            onClick={() => void handleLaunchTopicResearch(topic)}
                            className="inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-2 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-100"
                          >
                            <Sparkles className="h-3 w-3" />
                            Research Topic
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => {
                            setAddingSubToTopic(topic.id)
                            setNewSubTitle('')
                            setNewSubId('')
                            setNewSubIdTouched(false)
                            setNewSubDesc('')
                            setNewSubTier('core')
                            if (isCollapsed) toggleTopic(topic.id)
                          }}
                          className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-xs font-medium text-slate-700 hover:border-indigo-300 hover:text-indigo-700"
                        >
                          <Plus className="h-3 w-3" />
                          Subtopic
                        </button>
                        <button
                          type="button"
                          onClick={() => startEditTopic(topic)}
                          aria-label={`Edit topic ${topic.title}`}
                          className="rounded p-1.5 text-slate-400 hover:bg-white hover:text-slate-700"
                        >
                          <Edit3 className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleDeleteTopic(topic.id)}
                          aria-label={`Delete topic ${topic.title}`}
                          className="rounded p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </>
                  )}
                </div>

                {/* Subtopics List */}
                {!isCollapsed && (
                  <div className="divide-y divide-slate-100">
                    {topic.subtopics.map((sub) => {
                      const pct = formatMasteryPercent(sub.mastery)
                      const isEditingSub = editingSubId === sub.id
                      const isEditingPrereqs = editingPrereqsSubId === sub.id
                      const thresholdEntries = Object.entries(sub.milestone_thresholds)

                      return (
                        <div
                          key={sub.id}
                          data-testid={`subtopic-row-${sub.id}`}
                          className="px-4 py-3.5"
                        >
                          {isEditingSub ? (
                            <form
                              onSubmit={(e) => void handleUpdateSubtopic(e, sub.id)}
                              className="space-y-2.5 rounded-lg border border-indigo-200 bg-indigo-50/30 p-3"
                            >
                              <div className="grid gap-2.5 sm:grid-cols-3">
                                <label className="block text-xs sm:col-span-2">
                                  <span className="font-medium text-slate-700">Subtopic Title</span>
                                  <input
                                    required
                                    type="text"
                                    value={editSubTitle}
                                    onChange={(e) => setEditSubTitle(e.target.value)}
                                    className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                                  />
                                </label>
                                <label className="block text-xs">
                                  <span className="font-medium text-slate-700">Tier</span>
                                  <select
                                    value={editSubTier}
                                    onChange={(e) =>
                                      setEditSubTier(e.target.value as SubtopicTier)
                                    }
                                    className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                                  >
                                    <option value="core">core</option>
                                    <option value="prepared">prepared</option>
                                    <option value="expert">expert</option>
                                  </select>
                                </label>
                                <label className="block text-xs sm:col-span-3">
                                  <span className="font-medium text-slate-700">Description</span>
                                  <input
                                    type="text"
                                    value={editSubDesc}
                                    onChange={(e) => setEditSubDesc(e.target.value)}
                                    className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                                  />
                                </label>
                                <label className="block text-xs">
                                  <span className="font-medium text-slate-700">Order Index</span>
                                  <input
                                    type="number"
                                    value={editSubOrderIndex}
                                    onChange={(e) => setEditSubOrderIndex(Number(e.target.value))}
                                    className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                                  />
                                </label>
                                <label className="block text-xs sm:col-span-2">
                                  <span className="font-medium text-slate-700">
                                    Source IDs (comma-separated)
                                  </span>
                                  <input
                                    type="text"
                                    value={editSubSourceIds}
                                    onChange={(e) => setEditSubSourceIds(e.target.value)}
                                    className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs focus:border-indigo-500 focus:outline-none"
                                  />
                                </label>
                                <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-slate-700 sm:col-span-3">
                                  <input
                                    type="checkbox"
                                    checked={editSubArchived}
                                    onChange={(e) => setEditSubArchived(e.target.checked)}
                                    className="rounded border-slate-300 text-indigo-600"
                                  />
                                  Archived
                                </label>
                                {subject.milestones.length > 0 && (
                                  <div className="sm:col-span-3 space-y-1.5 border-t border-indigo-100 pt-2">
                                    <span className="block text-[11px] font-medium text-slate-600">
                                      Milestone Target Overrides (1–4, blank = use tier/default)
                                    </span>
                                    <div className="grid gap-2 sm:grid-cols-3">
                                      {subject.milestones.map((m) => (
                                        <label key={m.id} className="block text-[11px]">
                                          <span className="text-slate-600">{m.label}</span>
                                          <input
                                            type="number"
                                            min={1}
                                            max={4}
                                            step={0.1}
                                            placeholder={`default ${m.tier_thresholds[editSubTier] ?? m.default_level}`}
                                            value={editSubThresholds[m.id] ?? ''}
                                            onChange={(e) =>
                                              setEditSubThresholds((prev) => ({
                                                ...prev,
                                                [m.id]: e.target.value,
                                              }))
                                            }
                                            className="mt-0.5 w-full rounded border border-slate-300 bg-white px-2 py-1 text-xs"
                                          />
                                        </label>
                                      ))}
                                    </div>
                                  </div>
                                )}
                              </div>
                              <div className="flex justify-end gap-2">
                                <button
                                  type="button"
                                  onClick={() => setEditingSubId(null)}
                                  className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs text-slate-600"
                                >
                                  Cancel
                                </button>
                                <button
                                  type="submit"
                                  disabled={busy}
                                  className="rounded bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-700"
                                >
                                  Save Subtopic
                                </button>
                              </div>
                            </form>
                          ) : (
                            <div className="flex flex-col justify-between gap-3 lg:flex-row lg:items-center">
                              <div className="min-w-0 flex-1 space-y-1.5">
                                <div className="flex flex-wrap items-center gap-2">
                                  <button
                                    type="button"
                                    onClick={() => onOpenNote(sub.id)}
                                    className="text-left text-sm font-medium text-slate-900 hover:text-indigo-700"
                                  >
                                    {sub.title}
                                  </button>
                                  <span
                                    className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${tierBadgeClass(
                                      sub.tier,
                                    )}`}
                                  >
                                    {sub.tier}
                                  </span>
                                  {packStatuses.get(sub.id)?.has_active_pack ? (
                                    <span
                                      data-testid={`pack-badge-${sub.id}`}
                                      className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-inset ring-emerald-200"
                                    >
                                      Packed
                                    </span>
                                  ) : (
                                    <span
                                      data-testid={`pack-badge-${sub.id}`}
                                      className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-700 ring-1 ring-inset ring-amber-200"
                                    >
                                      Needs Pack
                                    </span>
                                  )}
                                  <span className="font-mono text-[11px] text-slate-400">
                                    {sub.id}
                                  </span>
                                </div>

                                {sub.description && (
                                  <p className="text-xs text-slate-500">{sub.description}</p>
                                )}

                                <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs">
                                  {/* Milestones */}
                                  {thresholdEntries.map(([mid, target]) => (
                                    <span
                                      key={mid}
                                      className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600"
                                    >
                                      {milestoneLabels.get(mid) ?? mid}:{' '}
                                      <strong className="font-mono">{target.toFixed(1)}</strong>
                                    </span>
                                  ))}

                                  {/* Prerequisite chips */}
                                  {sub.prerequisites.length > 0 && (
                                    <span className="inline-flex flex-wrap items-center gap-1 text-[11px] text-slate-500">
                                      <GitBranch className="h-3 w-3" />
                                      Prereqs:
                                      {sub.prerequisites.map((pid) => (
                                        <span
                                          key={pid}
                                          className="rounded bg-amber-50 px-1.5 py-0.5 text-amber-800 ring-1 ring-inset ring-amber-200"
                                        >
                                          {subtopicById.get(pid)?.title ?? pid}
                                        </span>
                                      ))}
                                    </span>
                                  )}
                                </div>
                              </div>

                              {/* Right: mastery + quick actions */}
                              <div className="flex flex-wrap items-center gap-3">
                                <div className="w-32">
                                  <div className="flex items-center justify-between text-[11px]">
                                    <span className="font-medium text-slate-700">
                                      M {sub.mastery.toFixed(1)}
                                    </span>
                                    <span className="text-slate-400">
                                      Conf {Math.round(sub.confidence * 100)}%
                                    </span>
                                  </div>
                                  <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                                    <div
                                      className={`h-full rounded-full ${masteryBarClass(
                                        sub.mastery,
                                      )}`}
                                      style={{ width: `${pct}%` }}
                                    />
                                  </div>
                                </div>

                                <div className="flex items-center gap-1">
                                  <button
                                    type="button"
                                    disabled={busy}
                                    onClick={() => void handleLearnClick(sub, topic)}
                                    className="inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-2 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-100 disabled:opacity-50"
                                  >
                                    <Play className="h-3 w-3" />
                                    Learn
                                  </button>

                                  <button
                                    type="button"
                                    onClick={() =>
                                      setDrawerSubtopic({
                                        subtopicId: sub.id,
                                        subtopicTitle: sub.title,
                                        topicId: topic.id,
                                        topicTitle: topic.title,
                                      })
                                    }
                                    className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-xs font-medium text-slate-700 hover:border-indigo-300 hover:text-indigo-700"
                                  >
                                    <FileText className="h-3.5 w-3.5" />
                                    Pack
                                  </button>

                                  <button
                                    type="button"
                                    onClick={() => onOpenNote(sub.id)}
                                    title={sub.has_note ? 'Open note' : 'Create note'}
                                    className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs ${
                                      sub.has_note
                                        ? 'border-indigo-200 bg-indigo-50 text-indigo-700'
                                        : 'border-slate-200 bg-white text-slate-500 hover:text-slate-800'
                                    }`}
                                  >
                                    <FileText className="h-3.5 w-3.5" />
                                    {sub.has_note ? 'Note' : '+ Note'}
                                  </button>

                                  <button
                                    type="button"
                                    onClick={() => onOpenCards(sub.id)}
                                    title="View subtopic flashcards"
                                    className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-600 hover:border-slate-300 hover:text-slate-900"
                                  >
                                    <Layers className="h-3.5 w-3.5" />
                                    {sub.flashcard_count}
                                  </button>

                                  <button
                                    type="button"
                                    onClick={() => startEditPrereqs(sub)}
                                    className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-600 hover:border-amber-300 hover:text-amber-800"
                                  >
                                    <GitBranch className="h-3.5 w-3.5" />
                                    Prerequisites
                                  </button>

                                  <button
                                    type="button"
                                    onClick={() => startEditSubtopic(sub)}
                                    aria-label={`Edit subtopic ${sub.title}`}
                                    className="rounded p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                                  >
                                    <Edit3 className="h-3.5 w-3.5" />
                                  </button>

                                  <button
                                    type="button"
                                    disabled={busy}
                                    onClick={() => void handleDeleteSubtopic(sub.id)}
                                    aria-label={`Delete subtopic ${sub.title}`}
                                    className="rounded p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" />
                                  </button>
                                </div>
                              </div>
                            </div>
                          )}

                          {/* Prerequisite Editor Drawer */}
                          {isEditingPrereqs && (
                            <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50/40 p-3 space-y-2.5">
                              <p className="text-xs font-medium text-slate-800">
                                Select prerequisites for <strong>{sub.title}</strong> (same Subject only):
                              </p>
                              <div className="flex flex-wrap gap-2">
                                {allSubtopics
                                  .filter((cand) => cand.id !== sub.id)
                                  .map((cand) => (
                                    <label
                                      key={cand.id}
                                      className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs text-slate-700 hover:border-indigo-300"
                                    >
                                      <input
                                        type="checkbox"
                                        checked={selectedPrereqs.includes(cand.id)}
                                        onChange={() => togglePrereqChoice(cand.id)}
                                        className="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                                      />
                                      {cand.title}
                                    </label>
                                  ))}
                                {allSubtopics.length <= 1 && (
                                  <span className="text-xs text-slate-500">
                                    Add more subtopics to link prerequisites.
                                  </span>
                                )}
                              </div>
                              <div className="flex justify-end gap-2">
                                <button
                                  type="button"
                                  onClick={() => setEditingPrereqsSubId(null)}
                                  className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs text-slate-600"
                                >
                                  Cancel
                                </button>
                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() => void handleSavePrereqs(sub.id)}
                                  className="rounded bg-amber-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-amber-700 disabled:opacity-50"
                                >
                                  Save Prerequisites
                                </button>
                              </div>
                            </div>
                          )}
                        </div>
                      )
                    })}

                    {/* Add Subtopic inline form */}
                    {addingSubToTopic === topic.id && (
                      <form
                        onSubmit={(e) => void handleCreateSubtopic(e, topic)}
                        className="bg-indigo-50/30 p-4 space-y-2.5"
                      >
                        <div className="grid gap-2.5 sm:grid-cols-3">
                          <label className="block text-xs">
                            <span className="font-medium text-slate-700">Subtopic Title *</span>
                            <input
                              required
                              type="text"
                              value={newSubTitle}
                              onChange={(e) => {
                                setNewSubTitle(e.target.value)
                                if (!newSubIdTouched) {
                                  setNewSubId(`${slugify(topic.id)}-${slugify(e.target.value)}`)
                                }
                              }}
                              className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                            />
                          </label>
                          <label className="block text-xs">
                            <span className="font-medium text-slate-700">Subtopic ID *</span>
                            <input
                              required
                              type="text"
                              value={newSubId}
                              onChange={(e) => {
                                setNewSubIdTouched(true)
                                setNewSubId(e.target.value)
                              }}
                              className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-sm focus:border-indigo-500 focus:outline-none"
                            />
                          </label>
                          <label className="block text-xs">
                            <span className="font-medium text-slate-700">Tier</span>
                            <select
                              value={newSubTier}
                              onChange={(e) =>
                                setNewSubTier(e.target.value as SubtopicTier)
                              }
                              className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                            >
                              <option value="core">core</option>
                              <option value="prepared">prepared</option>
                              <option value="expert">expert</option>
                            </select>
                          </label>
                          <label className="block text-xs sm:col-span-3">
                            <span className="font-medium text-slate-700">Description</span>
                            <input
                              type="text"
                              value={newSubDesc}
                              onChange={(e) => setNewSubDesc(e.target.value)}
                              className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                            />
                          </label>
                        </div>
                        <div className="flex justify-end gap-2">
                          <button
                            type="button"
                            onClick={() => setAddingSubToTopic(null)}
                            className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs text-slate-600"
                          >
                            Cancel
                          </button>
                          <button
                            type="submit"
                            disabled={busy}
                            className="rounded bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-700"
                          >
                            Save Subtopic
                          </button>
                        </div>
                      </form>
                    )}

                    {topic.subtopics.length === 0 && addingSubToTopic !== topic.id && (
                      <div className="px-4 py-4 text-xs text-slate-400">
                        No subtopics in this topic yet.
                      </div>
                    )}
                  </div>
                )}
              </section>
            )
          })}
        </div>
      )}

      <KnowledgePackDrawer
        open={Boolean(drawerSubtopic)}
        onOpenChange={(next) => {
          if (!next) setDrawerSubtopic(null)
        }}
        subjectId={subject.id}
        subtopicId={drawerSubtopic?.subtopicId ?? null}
        subtopicTitle={drawerSubtopic?.subtopicTitle}
        topicId={drawerSubtopic?.topicId}
        topicTitle={drawerSubtopic?.topicTitle}
        onResearchSubtopic={(subId, tId, tTitle) => {
          if (!onStartResearch) return
          void onStartResearch({
            topicId: tId,
            topicTitle: tTitle,
            subtopicIds: [subId],
          })
        }}
        onResearchTopicBatch={(tId, tTitle) => {
          const topic = topics.find((t) => t.id === tId)
          if (topic) {
            void handleLaunchTopicResearch(topic)
          } else if (onStartResearch) {
            void onStartResearch({ topicId: tId, topicTitle: tTitle })
          }
        }}
        onSaved={async () => {
          await loadPackStatuses()
          await onRefresh()
        }}
      />
    </div>
  )
}
