import { useState } from 'react'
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
import { AgentWorkTrace } from '../../components/AgentWorkTrace'
import {
  emptyMilestone,
  SubjectConfigFields,
  validateAndCleanMilestones,
} from './SubjectConfigFields'
import { FeedbackBanner } from '../../components/ui/FeedbackBanner'
import { defaultStudyCadence, normalizeStudyCadence } from './subjectCadence'
import { SubjectDraftWorkspace } from './SubjectDraftWorkspace'
import { useSubjectDraft } from './useSubjectDraft'

interface SubjectCreatorModalProps {
  open: boolean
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
  onOpenChange,
  onCreated,
  onOpenSettings,
}: SubjectCreatorModalProps) {
  const [tab, setTab] = useState<'manual' | 'import' | 'ai'>('ai')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [errorCode, setErrorCode] = useState<string | null>(null)
  const [prompt, setPrompt] = useState('')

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
    setPrompt('')
    setId('')
    setIdTouched(false)
    setTitle('')
    setDescription('')
    setGoal({ ...DEFAULT_GOAL })
    setCadence(defaultStudyCadence())
    setMilestones([emptyMilestone(0)])
    setJsonText('')
    setTab('ai')
  }

  const subjectDraft = useSubjectDraft({
    enabled: open,
    onCreated: (createdSubject) => {
      onCreated(createdSubject as SubjectResponse)
      resetForm()
      onOpenChange(false)
    },
  })

  const runAiStart = async (e: React.FormEvent) => {
    e.preventDefault()
    const trimmed = prompt.trim()
    if (!trimmed) {
      setError('Enter a prompt describing the Subject you want to learn.')
      return
    }
    setError(null)
    setErrorCode(null)
    setPrompt('')
    await subjectDraft.startNew(trimmed)
  }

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
            className={`w-full rounded-xl border border-line bg-surface shadow-xl outline-none ${
              open && subjectDraft.draft ? 'max-w-6xl' : 'max-w-2xl'
            }`}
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
                className={`space-y-4 overflow-y-auto pr-1 ${
                  subjectDraft.draft ? 'max-h-[78vh]' : 'max-h-[65vh]'
                }`}
              >
                {subjectDraft.draft && subjectDraft.localDoc ? (
                  <SubjectDraftWorkspace
                    draft={subjectDraft.draft}
                    localDoc={subjectDraft.localDoc}
                    busy={subjectDraft.busy}
                    error={subjectDraft.error}
                    errorCode={subjectDraft.errorCode}
                    validationErrors={subjectDraft.validationErrors}
                    statusNote={subjectDraft.statusNote}
                    stages={subjectDraft.stages}
                    currentStage={subjectDraft.currentStage}
                    startedAt={subjectDraft.startedAt}
                    streamingText={subjectDraft.streamingText}
                    pendingUserMessage={subjectDraft.pendingUserMessage}
                    onDismissError={subjectDraft.clearError}
                    onDismissStatus={subjectDraft.clearStatusNote}
                    onUpdateDraft={subjectDraft.updateLocalDraft}
                    onFlushEdits={() => void subjectDraft.flushEdits().catch(() => {})}
                    onEditProposalValue={subjectDraft.editProposalValue}
                    onSendMessage={subjectDraft.sendMessage}
                    onAcceptProposal={subjectDraft.acceptProposal}
                    onDeclineProposal={subjectDraft.declineProposal}
                    onRegenerateProposal={subjectDraft.regenerateProposal}
                    onRetryResearch={subjectDraft.retryResearch}
                    onCreateSubject={subjectDraft.createSubject}
                    onOpenSearchSettings={onOpenSettings}
                  />
                ) : (
                  <>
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
                    {subjectDraft.busy && (
                      <div className="space-y-2">
                        <div
                          data-testid="subject-draft-starting"
                          className="rounded-lg border border-line bg-surface-subtle px-3.5 py-2.5 text-xs text-ink-muted"
                        >
                          Starting your Subject Draft conversation…
                        </div>
                        <AgentWorkTrace
                          active
                          stages={subjectDraft.stages}
                          currentStage={subjectDraft.currentStage}
                          startedAt={subjectDraft.startedAt}
                        />
                      </div>
                    )}
                    <form onSubmit={(e) => void runAiStart(e)} className="space-y-3.5">
                      <label className="block text-sm">
                        <span className="font-medium text-ink-secondary">
                          What Subject do you want to learn? *
                        </span>
                        <textarea
                          required
                          rows={3}
                          aria-label="Curriculum prompt"
                          value={prompt}
                          onChange={(e) => setPrompt(e.target.value)}
                          placeholder="e.g., Distributed Systems for backend engineering interviews covering consensus, replication, and partitioning."
                          className="mt-1 w-full rounded-lg border border-line-strong bg-surface px-3 py-2 text-sm text-ink focus:border-primary-focus focus:outline-none"
                        />
                      </label>

                      <p className="text-xs text-ink-subtle">
                        The Builder asks about your goal, milestones, study cadence, and curriculum
                        one decision at a time, then researches readable sources before creation.
                      </p>

                      <div className="flex justify-end gap-2 border-t border-line pt-4">
                        <Dialog.Close className="rounded-lg border border-line-strong bg-surface px-4 py-2 text-sm font-medium text-ink-secondary hover:bg-surface-subtle">
                          Cancel
                        </Dialog.Close>
                        <button
                          type="submit"
                          disabled={subjectDraft.busy}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-primary-solid px-4 py-2 text-sm font-medium text-on-accent shadow-xs transition hover:bg-primary-solid-hover disabled:opacity-50"
                        >
                          <Sparkles className="h-4 w-4" />
                          {subjectDraft.busy ? 'Drafting Subject…' : 'Draft Subject Curriculum'}
                        </button>
                      </div>
                    </form>
                  </>
                )}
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
