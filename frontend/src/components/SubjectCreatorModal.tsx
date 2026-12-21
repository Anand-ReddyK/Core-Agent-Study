import { useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { Tabs } from '@base-ui/react/tabs'
import { Plus, Trash2, Upload, X } from 'lucide-react'
import { api, getErrorMessage } from '../api/client'
import type {
  MasteryMilestoneDef,
  SubjectImportRequest,
  SubjectResponse,
} from '../api/types'
import { slugify } from '../lib/format'
import { FeedbackBanner } from './ui/FeedbackBanner'

interface SubjectCreatorModalProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onCreated: (subject: SubjectResponse) => void
}

function emptyMilestone(index: number): MasteryMilestoneDef {
  return {
    id: index === 0 ? 'primary' : `milestone-${index + 1}`,
    label: index === 0 ? 'Working Proficiency' : `Milestone ${index + 1}`,
    description: '',
    default_level: 2.0,
    tier_thresholds: { core: 2.5, prepared: 2.0, expert: 1.5 },
    subtopic_thresholds: {},
  }
}

export function SubjectCreatorModal({
  open,
  onOpenChange,
  onCreated,
}: SubjectCreatorModalProps) {
  const [tab, setTab] = useState<'manual' | 'import'>('manual')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Manual fields
  const [id, setId] = useState('')
  const [idTouched, setIdTouched] = useState(false)
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [purpose, setPurpose] = useState('')
  const [urgency, setUrgency] = useState('medium')
  const [targetDepth, setTargetDepth] = useState('practical')
  const [targetDate, setTargetDate] = useState('')
  const [coachingProfile, setCoachingProfile] = useState('')
  const [frequency, setFrequency] = useState('weekly')
  const [sessionMinutes, setSessionMinutes] = useState(30)
  const [daysBetweenNudges, setDaysBetweenNudges] = useState(7)
  const [milestones, setMilestones] = useState<MasteryMilestoneDef[]>([emptyMilestone(0)])

  // JSON import field
  const [jsonText, setJsonText] = useState('')

  const resetForm = () => {
    setError(null)
    setId('')
    setIdTouched(false)
    setTitle('')
    setDescription('')
    setPurpose('')
    setUrgency('medium')
    setTargetDepth('practical')
    setTargetDate('')
    setCoachingProfile('')
    setFrequency('weekly')
    setSessionMinutes(30)
    setDaysBetweenNudges(7)
    setMilestones([emptyMilestone(0)])
    setJsonText('')
    setTab('manual')
  }

  const handleTitleChange = (val: string) => {
    setTitle(val)
    if (!idTouched) {
      setId(slugify(val))
    }
  }

  const updateMilestone = (index: number, patch: Partial<MasteryMilestoneDef>) => {
    setMilestones((prev) =>
      prev.map((m, i) => (i === index ? { ...m, ...patch } : m)),
    )
  }

  const updateMilestoneTier = (index: number, tier: string, value: number) => {
    setMilestones((prev) =>
      prev.map((m, i) =>
        i === index
          ? { ...m, tier_thresholds: { ...m.tier_thresholds, [tier]: value } }
          : m,
      ),
    )
  }

  const handleManualSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    const trimmedId = id.trim()
    const trimmedTitle = title.trim()
    if (!trimmedId || !trimmedTitle) {
      setError('Both Subject ID (slug) and Subject Title are required.')
      return
    }

    const cleanedMilestones = milestones
      .filter((m) => m.id.trim() && m.label.trim())
      .map((m) => ({
        ...m,
        id: m.id.trim(),
        label: m.label.trim(),
        description: m.description.trim(),
      }))

    setSubmitting(true)
    try {
      const created = await api.subjects.create({
        id: trimmedId,
        title: trimmedTitle,
        description: description.trim(),
        goal: {
          purpose: purpose.trim(),
          urgency,
          target_depth: targetDepth.trim() || 'practical',
          target_date: targetDate ? targetDate : null,
          coaching_profile: coachingProfile.trim(),
        },
        cadence: {
          frequency: frequency.trim() || 'weekly',
          target_session_minutes: Number(sessionMinutes) || 30,
          days_between_nudges: Number(daysBetweenNudges) || 7,
          preferred_days: [],
        },
        milestones: cleanedMilestones,
      })
      onCreated(created)
      resetForm()
      onOpenChange(false)
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setSubmitting(false)
    }
  }

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    try {
      const text = await file.text()
      setJsonText(text)
      setError(null)
    } catch {
      setError('Could not read the selected JSON file.')
    }
  }

  const handleImportSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    let parsed: SubjectImportRequest
    try {
      parsed = JSON.parse(jsonText) as SubjectImportRequest
    } catch {
      setError('Invalid JSON syntax. Please check your payload and try again.')
      return
    }

    if (!parsed || typeof parsed !== 'object' || !parsed.subject) {
      setError('JSON payload must include a top-level "subject" object.')
      return
    }

    setSubmitting(true)
    try {
      const created = await api.subjects.importJson(parsed)
      onCreated(created)
      resetForm()
      onOpenChange(false)
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog.Root
      open={open}
      onOpenChange={(next) => {
        if (!next) setError(null)
        onOpenChange(next)
      }}
    >
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-40 bg-slate-900/40 backdrop-blur-[1px]" />
        <Dialog.Viewport className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto p-4">
          <Dialog.Popup className="w-full max-w-2xl rounded-xl border border-slate-200 bg-white shadow-xl outline-none">
            <div className="flex items-start justify-between border-b border-slate-200 px-5 py-4">
              <div>
                <Dialog.Title className="text-lg font-semibold text-slate-900">
                  Create New Subject
                </Dialog.Title>
                <Dialog.Description className="mt-0.5 text-sm text-slate-500">
                  Start an isolated workspace with its own Subject Goal, Study Cadence, and Mastery Milestones.
                </Dialog.Description>
              </div>
              <Dialog.Close
                aria-label="Close modal"
                className="rounded-md p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </Dialog.Close>
            </div>

            <Tabs.Root
              value={tab}
              onValueChange={(v) => {
                setTab(v as 'manual' | 'import')
                setError(null)
              }}
              className="px-5 pt-4 pb-5"
            >
              <Tabs.List className="mb-4 inline-flex rounded-lg border border-slate-200 bg-slate-100 p-0.5">
                <Tabs.Tab
                  value="manual"
                  className="rounded-md px-3.5 py-1.5 text-sm font-medium text-slate-600 transition data-[active]:bg-white data-[active]:text-slate-900 data-[active]:shadow-xs"
                >
                  Manual Form
                </Tabs.Tab>
                <Tabs.Tab
                  value="import"
                  className="rounded-md px-3.5 py-1.5 text-sm font-medium text-slate-600 transition data-[active]:bg-white data-[active]:text-slate-900 data-[active]:shadow-xs"
                >
                  JSON Import
                </Tabs.Tab>
              </Tabs.List>

              {error && (
                <div className="mb-4">
                  <FeedbackBanner tone="error" message={error} onDismiss={() => setError(null)} />
                </div>
              )}

              <Tabs.Panel value="manual">
                <form onSubmit={(e) => void handleManualSubmit(e)} className="space-y-5">
                  <div className="max-h-[60vh] space-y-5 overflow-y-auto pr-1">
                    {/* Identity */}
                    <div className="grid gap-3 sm:grid-cols-2">
                      <label className="block text-sm">
                        <span className="font-medium text-slate-700">Subject Title *</span>
                        <input
                          required
                          type="text"
                          value={title}
                          onChange={(e) => handleTitleChange(e.target.value)}
                          placeholder="e.g., Rust Systems"
                          className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 shadow-xs focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100 focus:outline-none"
                        />
                      </label>
                      <label className="block text-sm">
                        <span className="font-medium text-slate-700">Subject ID (slug) *</span>
                        <input
                          required
                          type="text"
                          pattern="^[a-z0-9][a-z0-9_-]{0,63}$"
                          value={id}
                          onChange={(e) => {
                            setIdTouched(true)
                            setId(e.target.value)
                          }}
                          placeholder="e.g., rust-systems"
                          className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm text-slate-900 shadow-xs focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100 focus:outline-none"
                        />
                      </label>
                      <label className="block text-sm sm:col-span-2">
                        <span className="font-medium text-slate-700">Description</span>
                        <input
                          type="text"
                          value={description}
                          onChange={(e) => setDescription(e.target.value)}
                          placeholder="What does this Subject cover?"
                          className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 shadow-xs focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100 focus:outline-none"
                        />
                      </label>
                    </div>

                    {/* Subject Goal */}
                    <fieldset className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
                      <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
                        Subject Goal
                      </legend>
                      <div className="grid gap-3 sm:grid-cols-2">
                        <label className="block text-sm sm:col-span-2">
                          <span className="font-medium text-slate-700">Goal Purpose</span>
                          <input
                            type="text"
                            value={purpose}
                            onChange={(e) => setPurpose(e.target.value)}
                            placeholder="Why are you studying this Subject?"
                            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100 focus:outline-none"
                          />
                        </label>
                        <label className="block text-sm">
                          <span className="font-medium text-slate-700">Urgency</span>
                          <select
                            value={urgency}
                            onChange={(e) => setUrgency(e.target.value)}
                            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100 focus:outline-none"
                          >
                            <option value="high">High</option>
                            <option value="medium">Medium</option>
                            <option value="low">Low</option>
                          </select>
                        </label>
                        <label className="block text-sm">
                          <span className="font-medium text-slate-700">Target Depth</span>
                          <input
                            type="text"
                            value={targetDepth}
                            onChange={(e) => setTargetDepth(e.target.value)}
                            placeholder="practical, deep, hobby…"
                            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100 focus:outline-none"
                          />
                        </label>
                        <label className="block text-sm">
                          <span className="font-medium text-slate-700">Target Date</span>
                          <input
                            type="date"
                            value={targetDate}
                            onChange={(e) => setTargetDate(e.target.value)}
                            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100 focus:outline-none"
                          />
                        </label>
                        <label className="block text-sm">
                          <span className="font-medium text-slate-700">Coaching Profile</span>
                          <input
                            type="text"
                            value={coachingProfile}
                            onChange={(e) => setCoachingProfile(e.target.value)}
                            placeholder="e.g., Hands-on drills"
                            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100 focus:outline-none"
                          />
                        </label>
                      </div>
                    </fieldset>

                    {/* Study Cadence */}
                    <fieldset className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
                      <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
                        Study Cadence
                      </legend>
                      <div className="grid gap-3 sm:grid-cols-3">
                        <label className="block text-sm">
                          <span className="font-medium text-slate-700">Frequency</span>
                          <input
                            type="text"
                            value={frequency}
                            onChange={(e) => setFrequency(e.target.value)}
                            placeholder="daily, 3x/week, weekly"
                            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100 focus:outline-none"
                          />
                        </label>
                        <label className="block text-sm">
                          <span className="font-medium text-slate-700">Minutes / Session</span>
                          <input
                            type="number"
                            min={5}
                            max={240}
                            value={sessionMinutes}
                            onChange={(e) => setSessionMinutes(Number(e.target.value))}
                            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100 focus:outline-none"
                          />
                        </label>
                        <label className="block text-sm">
                          <span className="font-medium text-slate-700">Nudge After (days)</span>
                          <input
                            type="number"
                            min={1}
                            max={90}
                            value={daysBetweenNudges}
                            onChange={(e) => setDaysBetweenNudges(Number(e.target.value))}
                            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100 focus:outline-none"
                          />
                        </label>
                      </div>
                    </fieldset>

                    {/* Mastery Milestones */}
                    <fieldset className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
                      <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
                        Mastery Milestones
                      </legend>
                      <div className="space-y-3">
                        {milestones.map((m, idx) => (
                          <div
                            key={idx}
                            className="rounded-lg border border-slate-200 bg-white p-3 space-y-2.5"
                          >
                            <div className="grid gap-2.5 sm:grid-cols-3">
                              <label className="block text-xs">
                                <span className="font-medium text-slate-600">Milestone ID</span>
                                <input
                                  type="text"
                                  value={m.id}
                                  onChange={(e) =>
                                    updateMilestone(idx, { id: e.target.value })
                                  }
                                  className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 font-mono text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
                                />
                              </label>
                              <label className="block text-xs">
                                <span className="font-medium text-slate-600">Milestone Label</span>
                                <input
                                  type="text"
                                  value={m.label}
                                  onChange={(e) =>
                                    updateMilestone(idx, { label: e.target.value })
                                  }
                                  className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
                                />
                              </label>
                              <div className="flex items-end gap-2">
                                <label className="block flex-1 text-xs">
                                  <span className="font-medium text-slate-600">Default (1–4)</span>
                                  <input
                                    type="number"
                                    min={1}
                                    max={4}
                                    step={0.1}
                                    value={m.default_level}
                                    onChange={(e) =>
                                      updateMilestone(idx, {
                                        default_level: Number(e.target.value),
                                      })
                                    }
                                    className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
                                  />
                                </label>
                                {milestones.length > 1 && (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setMilestones((prev) => prev.filter((_, i) => i !== idx))
                                    }
                                    aria-label="Remove milestone"
                                    className="rounded border border-slate-200 p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" />
                                  </button>
                                )}
                              </div>
                            </div>

                            <div className="grid gap-2.5 sm:grid-cols-4">
                              {(['core', 'prepared', 'expert'] as const).map((tier) => (
                                <label key={tier} className="block text-xs">
                                  <span className="capitalize font-medium text-slate-600">
                                    {tier} target
                                  </span>
                                  <input
                                    type="number"
                                    min={1}
                                    max={4}
                                    step={0.1}
                                    value={m.tier_thresholds[tier] ?? m.default_level}
                                    onChange={(e) =>
                                      updateMilestoneTier(idx, tier, Number(e.target.value))
                                    }
                                    className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
                                  />
                                </label>
                              ))}
                              <label className="block text-xs">
                                <span className="font-medium text-slate-600">Outcome</span>
                                <input
                                  type="text"
                                  value={m.description}
                                  onChange={(e) =>
                                    updateMilestone(idx, { description: e.target.value })
                                  }
                                  placeholder="What does this mean?"
                                  className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
                                />
                              </label>
                            </div>
                          </div>
                        ))}
                        <button
                          type="button"
                          onClick={() =>
                            setMilestones((prev) => [...prev, emptyMilestone(prev.length)])
                          }
                          className="inline-flex items-center gap-1.5 rounded-md border border-dashed border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:border-indigo-400 hover:text-indigo-700"
                        >
                          <Plus className="h-3.5 w-3.5" />
                          Add Milestone
                        </button>
                      </div>
                    </fieldset>
                  </div>

                  <div className="flex justify-end gap-2 border-t border-slate-200 pt-4">
                    <Dialog.Close className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">
                      Cancel
                    </Dialog.Close>
                    <button
                      type="submit"
                      disabled={submitting}
                      className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-50"
                    >
                      {submitting ? 'Creating…' : 'Create Subject'}
                    </button>
                  </div>
                </form>
              </Tabs.Panel>

              <Tabs.Panel value="import">
                <form onSubmit={(e) => void handleImportSubmit(e)} className="space-y-4">
                  <div className="flex items-center justify-between gap-3">
                    <p className="text-sm text-slate-600">
                      Paste or upload a JSON bundle matching <code className="rounded bg-slate-100 px-1 py-0.5 text-xs">POST /api/subjects/import</code>.
                    </p>
                    <label className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50">
                      <Upload className="h-3.5 w-3.5" />
                      Upload .json
                      <input
                        type="file"
                        accept=".json,application/json"
                        onChange={(e) => void handleFileUpload(e)}
                        className="hidden"
                      />
                    </label>
                  </div>

                  <textarea
                    required
                    rows={12}
                    value={jsonText}
                    onChange={(e) => setJsonText(e.target.value)}
                    placeholder={`{\n  "subject": {\n    "id": "python-prep",\n    "title": "Python Prep",\n    "goal": { "purpose": "Fluent idioms", "urgency": "medium" }\n  },\n  "topics": []\n}`}
                    className="w-full rounded-lg border border-slate-300 bg-slate-50 p-3 font-mono text-xs text-slate-900 focus:border-indigo-500 focus:bg-white focus:ring-2 focus:ring-indigo-100 focus:outline-none"
                  />

                  <div className="flex justify-end gap-2 border-t border-slate-200 pt-4">
                    <Dialog.Close className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">
                      Cancel
                    </Dialog.Close>
                    <button
                      type="submit"
                      disabled={submitting}
                      className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white shadow-xs transition hover:bg-indigo-700 disabled:opacity-50"
                    >
                      {submitting ? 'Importing…' : 'Import Subject'}
                    </button>
                  </div>
                </form>
              </Tabs.Panel>
            </Tabs.Root>
          </Dialog.Popup>
        </Dialog.Viewport>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
