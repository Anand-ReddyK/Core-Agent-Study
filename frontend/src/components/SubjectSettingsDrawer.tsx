import { useEffect, useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { Plus, Trash2, X } from 'lucide-react'
import { api, getErrorMessage } from '../api/client'
import type { MasteryMilestoneDef, SubjectResponse } from '../api/types'
import { FeedbackBanner } from './ui/FeedbackBanner'

interface SubjectSettingsDrawerProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  subject: SubjectResponse
  onUpdated: (subject: SubjectResponse) => void
  onDeleted: (subjectId: string) => void
}

export function SubjectSettingsDrawer({
  open,
  onOpenChange,
  subject,
  onUpdated,
  onDeleted,
}: SubjectSettingsDrawerProps) {
  const [title, setTitle] = useState(subject.title)
  const [description, setDescription] = useState(subject.description)
  const [purpose, setPurpose] = useState(subject.goal.purpose)
  const [urgency, setUrgency] = useState(subject.goal.urgency)
  const [targetDepth, setTargetDepth] = useState(subject.goal.target_depth)
  const [targetDate, setTargetDate] = useState(subject.goal.target_date ?? '')
  const [coachingProfile, setCoachingProfile] = useState(subject.goal.coaching_profile)
  const [frequency, setFrequency] = useState(subject.cadence.frequency)
  const [sessionMinutes, setSessionMinutes] = useState(subject.cadence.target_session_minutes)
  const [daysBetweenNudges, setDaysBetweenNudges] = useState(subject.cadence.days_between_nudges)
  const [milestones, setMilestones] = useState<MasteryMilestoneDef[]>(subject.milestones)
  const [saving, setSaving] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [savedMsg, setSavedMsg] = useState<string | null>(null)

  useEffect(() => {
    setTitle(subject.title)
    setDescription(subject.description)
    setPurpose(subject.goal.purpose)
    setUrgency(subject.goal.urgency)
    setTargetDepth(subject.goal.target_depth)
    setTargetDate(subject.goal.target_date ?? '')
    setCoachingProfile(subject.goal.coaching_profile)
    setFrequency(subject.cadence.frequency)
    setSessionMinutes(subject.cadence.target_session_minutes)
    setDaysBetweenNudges(subject.cadence.days_between_nudges)
    setMilestones(subject.milestones)
    setConfirmDelete(false)
    setError(null)
    setSavedMsg(null)
  }, [subject, open])

  const updateMilestone = (index: number, patch: Partial<MasteryMilestoneDef>) => {
    setMilestones((prev) => prev.map((m, i) => (i === index ? { ...m, ...patch } : m)))
  }

  const updateMilestoneTier = (index: number, tier: string, value: number) => {
    setMilestones((prev) =>
      prev.map((m, i) =>
        i === index ? { ...m, tier_thresholds: { ...m.tier_thresholds, [tier]: value } } : m,
      ),
    )
  }

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    setSaving(true)
    setError(null)
    setSavedMsg(null)
    try {
      const updated = await api.subjects.update(subject.id, {
        title: title.trim() || subject.title,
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
          preferred_days: subject.cadence.preferred_days,
        },
        milestones: milestones
          .filter((m) => m.id.trim() && m.label.trim())
          .map((m) => ({ ...m, id: m.id.trim(), label: m.label.trim() })),
      })
      onUpdated(updated)
      setSavedMsg('Subject settings saved.')
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = async () => {
    setSaving(true)
    setError(null)
    try {
      await api.subjects.delete(subject.id)
      onOpenChange(false)
      onDeleted(subject.id)
    } catch (err) {
      setError(getErrorMessage(err))
      setSaving(false)
    }
  }

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-40 bg-slate-900/40 backdrop-blur-[1px]" />
        <Dialog.Viewport className="fixed inset-0 z-50 flex justify-end">
          <Dialog.Popup className="flex h-full w-full max-w-lg flex-col border-l border-slate-200 bg-white shadow-xl outline-none">
            <div className="flex items-start justify-between border-b border-slate-200 px-5 py-4">
              <div>
                <Dialog.Title className="text-lg font-semibold text-slate-900">
                  Subject Settings
                </Dialog.Title>
                <Dialog.Description className="mt-0.5 font-mono text-xs text-slate-500">
                  {subject.id}
                </Dialog.Description>
              </div>
              <Dialog.Close
                aria-label="Close settings"
                className="rounded-md p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </Dialog.Close>
            </div>

            <form
              onSubmit={(e) => void handleSave(e)}
              className="flex min-h-0 flex-1 flex-col"
            >
              <div className="flex-1 space-y-5 overflow-y-auto px-5 py-4">
                {error && (
                  <FeedbackBanner tone="error" message={error} onDismiss={() => setError(null)} />
                )}
                {savedMsg && (
                  <FeedbackBanner
                    tone="success"
                    message={savedMsg}
                    onDismiss={() => setSavedMsg(null)}
                  />
                )}

                <div className="space-y-3">
                  <label className="block text-sm">
                    <span className="font-medium text-slate-700">Title</span>
                    <input
                      required
                      type="text"
                      value={title}
                      onChange={(e) => setTitle(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
                    />
                  </label>
                  <label className="block text-sm">
                    <span className="font-medium text-slate-700">Description</span>
                    <textarea
                      rows={2}
                      value={description}
                      onChange={(e) => setDescription(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
                    />
                  </label>
                </div>

                <fieldset className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
                  <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Subject Goal
                  </legend>
                  <label className="block text-sm">
                    <span className="font-medium text-slate-700">Purpose</span>
                    <input
                      type="text"
                      value={purpose}
                      onChange={(e) => setPurpose(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                    />
                  </label>
                  <div className="grid grid-cols-2 gap-3">
                    <label className="block text-sm">
                      <span className="font-medium text-slate-700">Urgency</span>
                      <select
                        value={urgency}
                        onChange={(e) => setUrgency(e.target.value)}
                        className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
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
                        className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                    <label className="block text-sm">
                      <span className="font-medium text-slate-700">Target Date</span>
                      <input
                        type="date"
                        value={targetDate}
                        onChange={(e) => setTargetDate(e.target.value)}
                        className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                    <label className="block text-sm">
                      <span className="font-medium text-slate-700">Coaching Profile</span>
                      <input
                        type="text"
                        value={coachingProfile}
                        onChange={(e) => setCoachingProfile(e.target.value)}
                        className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                  </div>
                </fieldset>

                <fieldset className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
                  <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Study Cadence
                  </legend>
                  <div className="grid grid-cols-3 gap-2.5">
                    <label className="block text-xs">
                      <span className="font-medium text-slate-700">Frequency</span>
                      <input
                        type="text"
                        value={frequency}
                        onChange={(e) => setFrequency(e.target.value)}
                        className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="font-medium text-slate-700">Minutes</span>
                      <input
                        type="number"
                        min={5}
                        max={240}
                        value={sessionMinutes}
                        onChange={(e) => setSessionMinutes(Number(e.target.value))}
                        className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="font-medium text-slate-700">Nudge (d)</span>
                      <input
                        type="number"
                        min={1}
                        max={90}
                        value={daysBetweenNudges}
                        onChange={(e) => setDaysBetweenNudges(Number(e.target.value))}
                        className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                  </div>
                </fieldset>

                <fieldset className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
                  <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Mastery Milestones
                  </legend>
                  {milestones.map((m, idx) => (
                    <div
                      key={idx}
                      className="space-y-2 rounded-lg border border-slate-200 bg-white p-3"
                    >
                      <div className="flex items-end gap-2">
                        <label className="block flex-1 text-xs">
                          <span className="font-medium text-slate-600">ID</span>
                          <input
                            type="text"
                            value={m.id}
                            onChange={(e) => updateMilestone(idx, { id: e.target.value })}
                            className="mt-1 w-full rounded border border-slate-300 px-2 py-1 font-mono text-xs"
                          />
                        </label>
                        <label className="block flex-1 text-xs">
                          <span className="font-medium text-slate-600">Label</span>
                          <input
                            type="text"
                            value={m.label}
                            onChange={(e) => updateMilestone(idx, { label: e.target.value })}
                            className="mt-1 w-full rounded border border-slate-300 px-2 py-1 text-xs"
                          />
                        </label>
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
                      </div>
                      <div className="grid grid-cols-4 gap-2">
                        <label className="block text-xs">
                          <span className="text-slate-500">Default</span>
                          <input
                            type="number"
                            min={1}
                            max={4}
                            step={0.1}
                            value={m.default_level}
                            onChange={(e) =>
                              updateMilestone(idx, { default_level: Number(e.target.value) })
                            }
                            className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 text-xs"
                          />
                        </label>
                        {(['core', 'prepared', 'expert'] as const).map((tier) => (
                          <label key={tier} className="block text-xs">
                            <span className="capitalize text-slate-500">{tier}</span>
                            <input
                              type="number"
                              min={1}
                              max={4}
                              step={0.1}
                              value={m.tier_thresholds[tier] ?? m.default_level}
                              onChange={(e) =>
                                updateMilestoneTier(idx, tier, Number(e.target.value))
                              }
                              className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 text-xs"
                            />
                          </label>
                        ))}
                      </div>
                    </div>
                  ))}
                  <button
                    type="button"
                    onClick={() =>
                      setMilestones((prev) => [
                        ...prev,
                        {
                          id: `milestone-${prev.length + 1}`,
                          label: `Milestone ${prev.length + 1}`,
                          description: '',
                          default_level: 2.0,
                          tier_thresholds: { core: 2.5, prepared: 2.0, expert: 1.5 },
                          subtopic_thresholds: {},
                        },
                      ])
                    }
                    className="inline-flex items-center gap-1 rounded border border-dashed border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:border-indigo-400 hover:text-indigo-700"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    Add Milestone
                  </button>
                </fieldset>

                {/* Danger zone */}
                <div className="rounded-lg border border-rose-200 bg-rose-50/50 p-3.5">
                  <p className="text-xs font-semibold uppercase tracking-wide text-rose-700">
                    Delete Subject
                  </p>
                  <p className="mt-1 text-xs text-rose-700/80">
                    Permanently deletes this Subject, its curriculum, notes, flashcards, glossary, and sessions.
                  </p>
                  {!confirmDelete ? (
                    <button
                      type="button"
                      onClick={() => setConfirmDelete(true)}
                      className="mt-2.5 inline-flex items-center gap-1.5 rounded-md border border-rose-300 bg-white px-3 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-50"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Delete Subject
                    </button>
                  ) : (
                    <div className="mt-2.5 flex items-center gap-2">
                      <button
                        type="button"
                        disabled={saving}
                        onClick={() => void handleDelete()}
                        className="rounded-md bg-rose-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-rose-700 disabled:opacity-50"
                      >
                        Confirm Delete “{subject.title}”
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmDelete(false)}
                        className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                      >
                        Cancel
                      </button>
                    </div>
                  )}
                </div>
              </div>

              <div className="flex justify-end gap-2 border-t border-slate-200 px-5 py-3.5">
                <Dialog.Close className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">
                  Close
                </Dialog.Close>
                <button
                  type="submit"
                  disabled={saving}
                  className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
                >
                  {saving ? 'Saving…' : 'Save Changes'}
                </button>
              </div>
            </form>
          </Dialog.Popup>
        </Dialog.Viewport>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
