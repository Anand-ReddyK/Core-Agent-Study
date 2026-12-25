import { useEffect, useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { Trash2, X } from 'lucide-react'
import { ApiError, api, getErrorMessage } from '../../api/client'
import type {
  MasteryMilestoneDef,
  StudyCadence,
  SubjectGoal,
  SubjectResponse,
} from '../../api/types'
import {
  SubjectConfigFields,
  validateAndCleanMilestones,
} from './SubjectConfigFields'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'
import { normalizeStudyCadence } from './subjectCadence'
import {
  cleanMissionGoal,
  normalizeMissionGoal,
  renderMissionMarkdown,
} from './subjectMission'

interface SubjectSettingsDrawerProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  subject: SubjectResponse
  availableSubtopicIds?: string[]
  onUpdated: (subject: SubjectResponse) => void
  onDeleted: (subjectId: string) => void
}

export function SubjectSettingsDrawer({
  open,
  onOpenChange,
  subject,
  availableSubtopicIds = [],
  onUpdated,
  onDeleted,
}: SubjectSettingsDrawerProps) {
  const [title, setTitle] = useState(subject.title)
  const [description, setDescription] = useState(subject.description)
  const [goal, setGoal] = useState<SubjectGoal>(normalizeMissionGoal(subject.goal))
  const [cadence, setCadence] = useState<StudyCadence>({ ...subject.cadence })
  const [milestones, setMilestones] = useState<MasteryMilestoneDef[]>(subject.milestones)
  const [saving, setSaving] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [savedMsg, setSavedMsg] = useState<string | null>(null)
  const [pendingMission, setPendingMission] = useState<{
    existing: SubjectGoal
    proposed: SubjectGoal
    preview: string
  } | null>(null)

  useEffect(() => {
    if (!open) return
    setTitle(subject.title)
    setDescription(subject.description)
    setGoal(normalizeMissionGoal(subject.goal))
    setCadence({ ...subject.cadence })
    setMilestones(subject.milestones)
    setConfirmDelete(false)
    setError(null)
    setSavedMsg(null)
    setPendingMission(null)
    // Only reset form state when opening or switching subjects, not after saving in place.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [subject.id, open])

  const saveSettings = async (confirmMissionChange: boolean) => {
    setError(null)
    setSavedMsg(null)
    const { cleaned, error: milestoneError } = validateAndCleanMilestones(milestones)
    if (milestoneError || !cleaned) {
      setError(milestoneError ?? 'Invalid milestones.')
      return
    }

    setSaving(true)
    try {
      const updated = await api.subjects.update(subject.id, {
        title: title.trim() || subject.title,
        description: description.trim(),
        goal: {
          ...subject.goal,
          ...cleanMissionGoal(goal),
        },
        cadence: normalizeStudyCadence({
          ...subject.cadence,
          ...cadence,
          preferred_days: cadence.preferred_days ?? subject.cadence.preferred_days,
        }),
        milestones: cleaned,
        ...(confirmMissionChange ? { confirm_mission_change: true } : {}),
      })
      setPendingMission(null)
      onUpdated(updated)
      setSavedMsg('Subject settings saved.')
    } catch (err) {
      if (
        err instanceof ApiError &&
        err.code === 'MISSION_CONFIRMATION_REQUIRED' &&
        err.existingMission &&
        err.proposedMission
      ) {
        setPendingMission({
          existing: normalizeMissionGoal(err.existingMission),
          proposed: normalizeMissionGoal(err.proposedMission),
          preview: err.previewMarkdown || renderMissionMarkdown(err.proposedMission),
        })
        return
      }
      setError(getErrorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    await saveSettings(false)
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
        <Dialog.Backdrop className="fixed inset-0 z-40 bg-overlay backdrop-blur-[1px]" />
        <Dialog.Viewport className="fixed inset-0 z-50 flex justify-end">
          <Dialog.Popup className="flex h-full w-full max-w-lg flex-col border-l border-line bg-surface shadow-xl outline-none">
            <div className="flex items-start justify-between border-b border-line px-5 py-4">
              <div>
                <Dialog.Title className="text-lg font-semibold text-ink">
                  Subject Settings
                </Dialog.Title>
                <Dialog.Description className="mt-0.5 font-mono text-xs text-ink-subtle">
                  {subject.id}
                </Dialog.Description>
              </div>
              <Dialog.Close
                aria-label="Close settings"
                className="rounded-md p-1.5 text-ink-faint hover:bg-surface-muted hover:text-ink-secondary"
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
                    <span className="font-medium text-ink-secondary">Title</span>
                    <input
                      required
                      type="text"
                      value={title}
                      onChange={(e) => setTitle(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-line-strong px-3 py-2 text-sm focus:border-primary-focus focus:outline-none"
                    />
                  </label>
                  <label className="block text-sm">
                    <span className="font-medium text-ink-secondary">Description</span>
                    <textarea
                      rows={2}
                      value={description}
                      onChange={(e) => setDescription(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-line-strong px-3 py-2 text-sm focus:border-primary-focus focus:outline-none"
                    />
                  </label>
                </div>

                <SubjectConfigFields
                  goal={goal}
                  onGoalChange={(next) => {
                    setGoal(next)
                    setPendingMission(null)
                  }}
                  cadence={cadence}
                  onCadenceChange={setCadence}
                  milestones={milestones}
                  onMilestonesChange={setMilestones}
                  availableSubtopicIds={availableSubtopicIds}
                  idPrefix={`settings-${subject.id}`}
                />

                {pendingMission && (
                  <div
                    role="alertdialog"
                    aria-label="Confirm Mission change"
                    className="rounded-lg border border-warning-line-strong bg-warning-soft p-3.5 text-xs text-warning-text-darkest"
                  >
                    <p className="text-sm font-semibold">Confirm Mission change</p>
                    <p className="mt-1">
                      This overwrites the current Mission. Confirm to replace it with the proposed Mission.
                    </p>
                    <p className="mt-2 font-semibold">Current Why</p>
                    <p className="break-words [overflow-wrap:anywhere]">
                      {pendingMission.existing.why || 'Not yet recorded.'}
                    </p>
                    <p className="mt-2 font-semibold">Proposed Why</p>
                    <p className="break-words [overflow-wrap:anywhere]">
                      {pendingMission.proposed.why}
                    </p>
                    <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap rounded border border-warning-line-strong bg-surface p-2 font-mono text-[11px]">
                      {pendingMission.preview}
                    </pre>
                    <div className="mt-3 flex items-center gap-2">
                      <button
                        type="button"
                        disabled={saving}
                        onClick={() => void saveSettings(true)}
                        className="rounded-md bg-warning px-3 py-1.5 font-medium text-on-accent hover:bg-warning-hover disabled:opacity-50"
                      >
                        Confirm Mission Change
                      </button>
                      <button
                        type="button"
                        onClick={() => setPendingMission(null)}
                        className="rounded-md border border-line-strong bg-surface px-3 py-1.5 font-medium text-ink-secondary"
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                )}

                <div className="rounded-lg border border-danger-line bg-danger-soft/50 p-3.5">
                  <p className="text-xs font-semibold uppercase tracking-wide text-danger-text-strong">
                    Delete Subject
                  </p>
                  <p className="mt-1 text-xs text-danger-text-strong/80">
                    Permanently deletes this Subject, its curriculum, Agent Notes, flashcards, glossary, and sessions.
                  </p>
                  {!confirmDelete ? (
                    <button
                      type="button"
                      onClick={() => setConfirmDelete(true)}
                      className="mt-2.5 inline-flex items-center gap-1.5 rounded-md border border-danger-line-strong bg-surface px-3 py-1.5 text-xs font-medium text-danger-text-strong hover:bg-danger-soft"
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
                        className="rounded-md bg-danger px-3 py-1.5 text-xs font-medium text-on-accent hover:bg-danger-hover disabled:opacity-50"
                      >
                        Confirm Delete “{subject.title}”
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmDelete(false)}
                        className="rounded-md border border-line-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-subtle"
                      >
                        Cancel
                      </button>
                    </div>
                  )}
                </div>
              </div>

              <div className="flex justify-end gap-2 border-t border-line px-5 py-3.5">
                <Dialog.Close className="rounded-lg border border-line-strong bg-surface px-4 py-2 text-sm font-medium text-ink-secondary hover:bg-surface-subtle">
                  Close
                </Dialog.Close>
                <button
                  type="submit"
                  disabled={saving}
                  className="rounded-lg bg-primary-solid px-4 py-2 text-sm font-medium text-on-accent hover:bg-primary-solid-hover disabled:opacity-50"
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
