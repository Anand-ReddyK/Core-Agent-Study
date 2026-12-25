import { useEffect, useRef, useState } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import { Tabs } from '@base-ui/react/tabs'
import { Settings, Sparkles, Upload, X } from 'lucide-react'
import { api, getErrorMessage } from '../../api/client'
import type {
  MasteryMilestoneDef,
  StudyCadence,
  SubjectGoal,
  SubjectImportRequest,
  SubjectResponse,
} from '../../api/types'
import { slugify } from '../../lib/format'
import { navigate } from '../../lib/router'
import {
  emptyMilestone,
  SubjectConfigFields,
  validateAndCleanMilestones,
} from './SubjectConfigFields'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'
import { defaultStudyCadence, normalizeStudyCadence } from './subjectCadence'
import { useSubjectDraft } from './useSubjectDraft'

interface SubjectCreatorModalProps {
  open: boolean
  initialTab?: 'manual' | 'import' | 'ai'
  onOpenChange: (open: boolean) => void
  onCreated: (subject: SubjectResponse) => void
  onOpenSettings?: (tab?: 'providers' | 'search') => void
}

const DEFAULT_GOAL: SubjectGoal = {
  purpose: '',
  urgency: 'medium',
  target_depth: 'practical',
  target_date: null,
  coaching_profile: '',
}

export function SubjectCreatorModal({
  open,
  initialTab = 'ai',
  onOpenChange,
  onCreated,
  onOpenSettings,
}: SubjectCreatorModalProps) {
  const [tab, setTab] = useState<'manual' | 'import' | 'ai'>(initialTab)
  const [submitting, setSubmitting] = useState(false)
  const [launching, setLaunching] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [errorCode, setErrorCode] = useState<string | null>(null)
  const launchedDraftRef = useRef<string | null>(null)
  const pendingLaunchRef = useRef(false)

  const [id, setId] = useState('')
  const [idTouched, setIdTouched] = useState(false)
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [goal, setGoal] = useState<SubjectGoal>({ ...DEFAULT_GOAL })
  const [cadence, setCadence] = useState<StudyCadence>(defaultStudyCadence)
  const [milestones, setMilestones] = useState<MasteryMilestoneDef[]>([emptyMilestone(0)])
  const [jsonText, setJsonText] = useState('')

  const resetForm = () => {
    setError(null)
    setErrorCode(null)
    setId('')
    setIdTouched(false)
    setTitle('')
    setDescription('')
    setGoal({ ...DEFAULT_GOAL })
    setCadence(defaultStudyCadence())
    setMilestones([emptyMilestone(0)])
    setJsonText('')
    setTab('ai')
    setLaunching(false)
  }

  useEffect(() => {
    if (open) setTab(initialTab)
  }, [open, initialTab])

  const subjectDraft = useSubjectDraft({
    enabled: open && tab === 'ai',
    onCreated: (createdSubject) => {
      onCreated(createdSubject as SubjectResponse)
      resetForm()
      onOpenChange(false)
    },
  })

  const readyDraftId = subjectDraft.draft?.draft_id
  useEffect(() => {
    if (!open) {
      launchedDraftRef.current = null
      setLaunching(false)
      return
    }
    if (tab !== 'ai' || subjectDraft.loading || subjectDraft.busy) return
    if (!readyDraftId) return
    if (launchedDraftRef.current === readyDraftId) return
    launchedDraftRef.current = readyDraftId
    resetForm()
    onOpenChange(false)
    navigate({ view: 'builder', draftId: readyDraftId })
    // resetForm/onOpenChange are stable local modal controls for this launch.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, tab, readyDraftId, subjectDraft.loading, subjectDraft.busy])

  const launchAiBuilder = async () => {
    if (launching || subjectDraft.busy) return
    setError(null)
    setErrorCode(null)
    setLaunching(true)
    if (subjectDraft.loading) {
      pendingLaunchRef.current = true
      return
    }
    const draftId = await subjectDraft.createBlankDraft()
    if (!draftId) setLaunching(false)
  }

  useEffect(() => {
    if (!pendingLaunchRef.current) return
    if (!open) {
      pendingLaunchRef.current = false
      return
    }
    if (subjectDraft.loading || subjectDraft.busy) return
    pendingLaunchRef.current = false
    if (readyDraftId) return
    void subjectDraft.createBlankDraft().then((draftId) => {
      if (!draftId) setLaunching(false)
    })
  }, [
    open,
    readyDraftId,
    subjectDraft.busy,
    subjectDraft.createBlankDraft,
    subjectDraft.loading,
  ])

  const handleTitleChange = (val: string) => {
    setTitle(val)
    if (!idTouched) {
      setId(slugify(val))
    }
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
    const { cleaned, error: milestoneError } = validateAndCleanMilestones(milestones)
    if (milestoneError || !cleaned) {
      setError(milestoneError ?? 'Invalid milestones.')
      return
    }

    setSubmitting(true)
    try {
      const created = await api.subjects.create({
        id: trimmedId,
        title: trimmedTitle,
        description: description.trim(),
        goal: {
          ...goal,
          purpose: goal.purpose.trim(),
          target_depth: goal.target_depth.trim() || 'practical',
          coaching_profile: goal.coaching_profile.trim(),
        },
        cadence: normalizeStudyCadence(cadence),
        milestones: cleaned,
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
      setJsonText(await file.text())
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
        if (!next) {
          setError(null)
          setErrorCode(null)
        }
        onOpenChange(next)
      }}
    >
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-40 bg-overlay backdrop-blur-[1px]" />
        <Dialog.Viewport className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto p-4">
          <Dialog.Popup
            className="w-full max-w-2xl rounded-xl border border-line bg-surface shadow-xl outline-none"
          >
            <div className="flex items-start justify-between border-b border-line px-5 py-4">
              <div>
                <Dialog.Title className="text-lg font-semibold text-ink">
                  Create New Subject
                </Dialog.Title>
                <Dialog.Description className="mt-0.5 text-sm text-ink-subtle">
                  Describe what you want to learn and shape a sourced Subject Draft in chat, or use
                  manual editing or JSON import instead.
                </Dialog.Description>
              </div>
              <Dialog.Close
                aria-label="Close modal"
                className="rounded-md p-1.5 text-ink-faint transition hover:bg-surface-muted hover:text-ink-secondary"
              >
                <X className="h-4 w-4" />
              </Dialog.Close>
            </div>

            <Tabs.Root
              value={tab}
              onValueChange={(v) => {
                setTab(v as 'manual' | 'import' | 'ai')
                setError(null)
                setErrorCode(null)
              }}
              className="px-5 pt-4 pb-5"
            >
              <Tabs.List className="mb-4 inline-flex rounded-lg border border-line bg-surface-muted p-0.5">
                <Tabs.Tab
                  value="ai"
                  onClick={() => {
                    if (tab === 'ai') void launchAiBuilder()
                  }}
                  className="inline-flex items-center gap-1.5 rounded-md px-3.5 py-1.5 text-sm font-medium text-ink-muted transition data-[active]:bg-surface data-[active]:text-primary-strong data-[active]:shadow-xs"
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  AI Builder
                </Tabs.Tab>
                <Tabs.Tab
                  value="manual"
                  className="rounded-md px-3.5 py-1.5 text-sm font-medium text-ink-muted transition data-[active]:bg-surface data-[active]:text-ink data-[active]:shadow-xs"
                >
                  Manual Form
                </Tabs.Tab>
                <Tabs.Tab
                  value="import"
                  className="rounded-md px-3.5 py-1.5 text-sm font-medium text-ink-muted transition data-[active]:bg-surface data-[active]:text-ink data-[active]:shadow-xs"
                >
                  JSON Import
                </Tabs.Tab>
              </Tabs.List>

              {error && (
                <div className="mb-4">
                  <FeedbackBanner
                    tone="error"
                    message={error}
                    onDismiss={() => {
                      setError(null)
                      setErrorCode(null)
                    }}
                    action={
                      onOpenSettings &&
                      errorCode &&
                      new Set([
                        'MODEL_NOT_SPECIFIED',
                        'PROVIDER_NOT_FOUND',
                        'PROVIDER_DISABLED',
                        'MISSING_API_KEY',
                        'INVALID_API_KEY',
                      ]).has(errorCode) ? (
                        <button
                          type="button"
                          onClick={() => onOpenSettings('providers')}
                          className="inline-flex items-center gap-1 rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft"
                        >
                          <Settings className="h-3.5 w-3.5" />
                          Open Settings
                        </button>
                      ) : undefined
                    }
                  />
                </div>
              )}

              <Tabs.Panel
                value="ai"
                className="max-h-[65vh] space-y-4 overflow-y-auto pr-1"
              >
                {subjectDraft.error && (
                  <FeedbackBanner
                    tone="error"
                    message={subjectDraft.error}
                    onDismiss={subjectDraft.clearError}
                    action={
                      onOpenSettings &&
                      subjectDraft.errorCode &&
                      new Set([
                        'MODEL_NOT_SPECIFIED',
                        'PROVIDER_NOT_FOUND',
                        'PROVIDER_DISABLED',
                        'MISSING_API_KEY',
                        'INVALID_API_KEY',
                      ]).has(subjectDraft.errorCode) ? (
                        <button
                          type="button"
                          onClick={() => onOpenSettings('providers')}
                          className="inline-flex items-center gap-1 rounded-md border border-danger-line-strong bg-surface px-2.5 py-1 text-xs font-medium text-danger-text-strong hover:bg-danger-soft"
                        >
                          <Settings className="h-3.5 w-3.5" />
                          Open Settings
                        </button>
                      ) : undefined
                    }
                  />
                )}
                <div className="space-y-3.5 rounded-lg border border-line bg-surface-subtle/60 px-4 py-4">
                  <div className="space-y-1.5">
                    <p className="text-sm font-medium text-ink">
                      Shape your Subject in a focused Builder conversation
                    </p>
                    <p className="text-xs leading-relaxed text-ink-subtle">
                      The AI Builder opens full-page with suggested starting points. Your Subject
                      Draft is created empty first, and nothing is sent to a model until you send
                      your first message.
                    </p>
                  </div>

                  <div className="flex justify-end gap-2 border-t border-line pt-3.5">
                    <Dialog.Close className="rounded-lg border border-line-strong bg-surface px-4 py-2 text-sm font-medium text-ink-secondary hover:bg-surface-subtle">
                      Cancel
                    </Dialog.Close>
                    <button
                      type="button"
                      onClick={() => void launchAiBuilder()}
                      disabled={launching || subjectDraft.busy}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-4 py-2 text-sm font-medium text-on-accent shadow-xs transition hover:bg-primary-solid-hover disabled:opacity-50"
                    >
                      <Sparkles className="h-4 w-4" />
                      {launching ? 'Opening AI Builder…' : 'Open AI Builder'}
                    </button>
                  </div>
                </div>
              </Tabs.Panel>


              <Tabs.Panel value="manual">
                <form onSubmit={(e) => void handleManualSubmit(e)} className="space-y-5">
                  <div className="max-h-[60vh] space-y-5 overflow-y-auto pr-1">
                    <div className="grid gap-3 sm:grid-cols-2">
                      <label className="block text-sm">
                        <span className="font-medium text-ink-secondary">Subject Title *</span>
                        <input
                          required
                          type="text"
                          value={title}
                          onChange={(e) => handleTitleChange(e.target.value)}
                          placeholder="e.g., Rust Systems"
                          className="mt-1 w-full rounded-lg border border-line-strong px-3 py-2 text-sm text-ink shadow-xs focus:border-primary-focus focus:ring-2 focus:ring-primary-line-subtle focus:outline-none"
                        />
                      </label>
                      <label className="block text-sm">
                        <span className="font-medium text-ink-secondary">Subject ID (slug) *</span>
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
                          className="mt-1 w-full rounded-lg border border-line-strong px-3 py-2 font-mono text-sm text-ink shadow-xs focus:border-primary-focus focus:ring-2 focus:ring-primary-line-subtle focus:outline-none"
                        />
                      </label>
                      <label className="block text-sm sm:col-span-2">
                        <span className="font-medium text-ink-secondary">Description</span>
                        <input
                          type="text"
                          value={description}
                          onChange={(e) => setDescription(e.target.value)}
                          placeholder="What does this Subject cover?"
                          className="mt-1 w-full rounded-lg border border-line-strong px-3 py-2 text-sm text-ink shadow-xs focus:border-primary-focus focus:ring-2 focus:ring-primary-line-subtle focus:outline-none"
                        />
                      </label>
                    </div>

                    <SubjectConfigFields
                      goal={goal}
                      onGoalChange={setGoal}
                      cadence={cadence}
                      onCadenceChange={setCadence}
                      milestones={milestones}
                      onMilestonesChange={setMilestones}
                      requireAtLeastOneMilestone
                      idPrefix="creator"
                    />
                  </div>

                  <div className="flex justify-end gap-2 border-t border-line pt-4">
                    <Dialog.Close className="rounded-lg border border-line-strong bg-surface px-4 py-2 text-sm font-medium text-ink-secondary hover:bg-surface-subtle">
                      Cancel
                    </Dialog.Close>
                    <button
                      type="submit"
                      disabled={submitting}
                      className="rounded-lg bg-primary-solid px-4 py-2 text-sm font-medium text-on-accent shadow-xs transition hover:bg-primary-solid-hover disabled:opacity-50"
                    >
                      {submitting ? 'Creating…' : 'Create Subject'}
                    </button>
                  </div>
                </form>
              </Tabs.Panel>

              <Tabs.Panel value="import">
                <form onSubmit={(e) => void handleImportSubmit(e)} className="space-y-4">
                  <div className="flex items-center justify-between gap-3">
                    <p className="text-sm text-ink-muted">
                      Paste or upload a JSON bundle matching{' '}
                      <code className="rounded bg-surface-muted px-1 py-0.5 text-xs">
                        POST /api/subjects/import
                      </code>
                      .
                    </p>
                    <label className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-subtle">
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
                    className="w-full rounded-lg border border-line-strong bg-surface-subtle p-3 font-mono text-xs text-ink focus:border-primary-focus focus:bg-surface focus:ring-2 focus:ring-primary-line-subtle focus:outline-none"
                  />

                  <div className="flex justify-end gap-2 border-t border-line pt-4">
                    <Dialog.Close className="rounded-lg border border-line-strong bg-surface px-4 py-2 text-sm font-medium text-ink-secondary hover:bg-surface-subtle">
                      Cancel
                    </Dialog.Close>
                    <button
                      type="submit"
                      disabled={submitting}
                      className="rounded-lg bg-primary-solid px-4 py-2 text-sm font-medium text-on-accent shadow-xs transition hover:bg-primary-solid-hover disabled:opacity-50"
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
