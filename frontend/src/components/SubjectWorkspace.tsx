import { useState } from 'react'
import { Tabs } from '@base-ui/react/tabs'
import {
  Activity,
  BookMarked,
  BookOpen,
  BookText,
  Clock,
  FileCode2,
  FileText,
  History,
  Layers,
  Settings,
  Sparkles,
  Target,
} from 'lucide-react'
import { api, getErrorMessage } from '../api/client'
import type {
  DiagnosticsSettings,
  DiagnosticsSettingsUpdate,
  ResearchBatchContext,
} from '../api/runtimeTypes'
import type {
  CurriculumTreeResponse,
  FlashcardResponse,
  GlossaryResponse,
  LearningRecordResponse,
  NoteResponse,
  ResourceGapResponse,
  ResourceResponse,
  SessionResponse,
  SourceResponse,
  SubjectResponse,
} from '../api/types'
import { isEmptySession, urgencyBadgeClass } from '../lib/format'
import { navigate, type WorkspaceTab } from '../lib/router'
import { findResumableLearnSession } from '../features/live_study/sessionSelection'
import { ArtifactsTab } from './ArtifactsTab'
import { CurriculumTab } from './CurriculumTab'
import { FlashcardsTab } from './FlashcardsTab'
import { GlossarySourcesTab } from './GlossarySourcesTab'
import { ResourcesTab } from './ResourcesTab'
import { TeachingAnchorsTab } from '../features/study_material/TeachingAnchorsTab'
import { LessonPageTab } from './LessonPageTab'
import { LearningRecordsTab } from './LearningRecordsTab'
import { NotesTab } from './NotesTab'
import { SessionsTab } from './SessionsTab'
import { SubjectSettingsDrawer } from '../features/subjects/SubjectSettingsDrawer'
import { normalizeMissionGoal } from '../features/subjects/subjectMission'
import { SubjectEditHistoryDialog } from '../features/subjects/SubjectEditHistoryDialog'
import { FeedbackBanner } from './ui/FeedbackBanner'

interface SubjectWorkspaceProps {
  subject: SubjectResponse
  tab: WorkspaceTab
  initialSubtopicId?: string
  curriculum: CurriculumTreeResponse | null
  notes: NoteResponse[]
  flashcards: FlashcardResponse[]
  glossary: GlossaryResponse | null
  learningRecords?: LearningRecordResponse[]
  sources: SourceResponse[]
  resources?: ResourceResponse[]
  resourceGaps?: ResourceGapResponse[]
  sessions: SessionResponse[]
  loading: boolean
  providersVersion?: number
  diagnostics?: DiagnosticsSettings
  onDiagnosticsUpdate?: (
    patch: DiagnosticsSettingsUpdate,
  ) => Promise<DiagnosticsSettings> | void
  onOpenSettings?: (tab?: 'providers' | 'search') => void
  onSessionUpdated?: (session: SessionResponse) => void
  onRefreshWorkspace: () => Promise<void>
  onSubjectUpdated: (subject: SubjectResponse) => void
  onSubjectDeleted: (subjectId: string) => void
}

export function SubjectWorkspace({
  subject,
  tab,
  initialSubtopicId,
  curriculum,
  notes,
  flashcards,
  glossary,
  learningRecords = [],
  sources,
  resources = [],
  resourceGaps = [],
  sessions,
  loading,
  providersVersion,
  diagnostics,
  onDiagnosticsUpdate,
  onOpenSettings,
  onSessionUpdated,
  onRefreshWorkspace,
  onSubjectUpdated,
  onSubjectDeleted,
}: SubjectWorkspaceProps) {
  const mission = normalizeMissionGoal(subject.goal)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [editHistoryOpen, setEditHistoryOpen] = useState(false)
  const [workspaceError, setWorkspaceError] = useState<string | null>(null)
  const [focusSessionId, setFocusSessionId] = useState<string | null>(null)
  const [researchContextBySession, setResearchContextBySession] = useState<
    Record<string, ResearchBatchContext>
  >({})

  const handleTabChange = (nextTab: WorkspaceTab) => {
    navigate({ view: 'subject', subjectId: subject.id, tab: nextTab })
  }

  const handleStartResearch = async (ctx: ResearchBatchContext) => {
    setWorkspaceError(null)
    try {
      const created = await api.sessions.create({
        subject_id: subject.id,
        mode: 'research',
        targets: ctx.subtopicIds ?? [],
      })
      setResearchContextBySession((prev) => ({ ...prev, [created.id]: ctx }))
      setFocusSessionId(created.id)
      await onRefreshWorkspace()
      navigate({ view: 'subject', subjectId: subject.id, tab: 'sessions' })
    } catch (err) {
      setWorkspaceError(getErrorMessage(err))
    }
  }

  const handleStartLearn = async (subtopicId: string) => {
    setWorkspaceError(null)
    try {
      const existing = findResumableLearnSession(sessions, subject.id, [subtopicId])
      if (existing) {
        navigate({ view: 'live', subjectId: subject.id, sessionId: existing.id })
        return
      }
      const created = await api.sessions.create({
        subject_id: subject.id,
        mode: 'learn',
        targets: [subtopicId],
      })
      await onRefreshWorkspace()
      navigate({ view: 'live', subjectId: subject.id, sessionId: created.id })
    } catch (err) {
      setWorkspaceError(getErrorMessage(err))
    }
  }

  return (
    <div className="space-y-5">
      {workspaceError && (
        <FeedbackBanner
          tone="error"
          message={workspaceError}
          onDismiss={() => setWorkspaceError(null)}
        />
      )}
      {/* Subject Header */}
      <section className="rounded-xl border border-line bg-surface px-4 py-3.5 shadow-xs sm:px-5">
        <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-start">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="text-xl font-semibold tracking-tight text-ink">
                {subject.title}
              </h1>
              <span className="font-mono text-xs text-ink-faint">{subject.id}</span>
              <span
                className={`rounded-full px-2 py-0.5 text-[11px] font-medium capitalize ${urgencyBadgeClass(
                  subject.goal.urgency,
                )}`}
              >
                {subject.goal.urgency} urgency
              </span>
            </div>
            {subject.description && (
              <p className="text-sm text-ink-muted">{subject.description}</p>
            )}
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 pt-1 text-xs text-ink-subtle">
              {(mission.why || mission.purpose) && (
                <span className="inline-flex items-center gap-1">
                  <Target className="h-3.5 w-3.5 text-ink-faint" />
                  {mission.why || mission.purpose}
                </span>
              )}
              {mission.success_looks_like.length > 0 && (
                <span data-field="mission-success-looks-like">
                  Success looks like: {mission.success_looks_like.join('; ')}
                </span>
              )}
              {mission.constraints.length > 0 && (
                <span data-field="mission-constraints">
                  Constraints: {mission.constraints.join('; ')}
                </span>
              )}
              {mission.out_of_scope.length > 0 && (
                <span data-field="mission-out-of-scope">
                  Out of scope: {mission.out_of_scope.join('; ')}
                </span>
              )}
              <span className="inline-flex items-center gap-1">
                <Clock className="h-3.5 w-3.5 text-ink-faint" />
                {subject.cadence.frequency} · {subject.cadence.target_session_minutes} min
              </span>
              {subject.milestones.length > 0 && (
                <span className="inline-flex flex-wrap items-center gap-1">
                  Milestones:
                  {subject.milestones.map((m) => (
                    <span
                      key={m.id}
                      className="rounded bg-surface-muted px-1.5 py-0.5 text-ink-secondary"
                    >
                      {m.label}
                    </span>
                  ))}
                </span>
              )}
            </div>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => navigate({ view: 'edit', subjectId: subject.id })}
              className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm font-medium text-ink-secondary hover:bg-surface-subtle"
            >
              <Sparkles className="h-4 w-4 text-primary" />
              Edit with AI
            </button>
            <button
              type="button"
              onClick={() => setEditHistoryOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm font-medium text-ink-secondary hover:bg-surface-subtle"
            >
              <History className="h-4 w-4 text-ink-subtle" />
              Edit history
            </button>
            <button
              type="button"
              onClick={() => setSettingsOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-3 py-1.5 text-sm font-medium text-ink-secondary hover:bg-surface-subtle"
            >
              <Settings className="h-4 w-4 text-ink-subtle" />
              Subject Settings
            </button>
          </div>
        </div>
      </section>

      {/* Workspace Tabs */}
      <Tabs.Root
        value={tab}
        onValueChange={(v) => handleTabChange(v as WorkspaceTab)}
        className="min-w-0 space-y-3"
      >
        <Tabs.List className="flex min-w-0 flex-nowrap gap-0.5 overflow-x-auto border-b border-line pb-px [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          {[
            { value: 'curriculum', label: 'Curriculum', icon: BookMarked },
            { value: 'notes', label: `Agent Notes (${notes.length})`, icon: FileText },
            { value: 'learning-records', label: `Learning Records (${learningRecords.length})`, icon: BookOpen },
            { value: 'flashcards', label: `Flashcards (${flashcards.length})`, icon: Layers },
            { value: 'glossary', label: 'Glossary & Sources', icon: BookText },
            { value: 'resources', label: 'Resources', icon: BookMarked },
            { value: 'anchors', label: 'Teaching Anchors', icon: BookMarked },
            { value: 'lessons', label: 'Lesson Pages', icon: BookOpen },
            { value: 'artifacts', label: 'Artifacts', icon: FileCode2 },
            { value: 'sessions', label: `Sessions (${sessions.filter((s) => !isEmptySession(s)).length})`, icon: Activity },
          ].map((item) => {
            const Icon = item.icon
            return (
              <Tabs.Tab
                key={item.value}
                value={item.value}
                className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap border-b-2 border-transparent px-2.5 py-2 text-xs font-medium text-ink-subtle transition hover:text-ink-soft data-[active]:border-primary data-[active]:text-primary-strong sm:gap-1.5 sm:px-3 sm:text-sm"
              >
                <Icon className="h-3.5 w-3.5 sm:h-4 sm:w-4" />
                {item.label}
              </Tabs.Tab>
            )
          })}
        </Tabs.List>

        <Tabs.Panel value="curriculum">
          <CurriculumTab
            subject={subject}
            curriculum={curriculum}
            loading={loading}
            onRefresh={onRefreshWorkspace}
            onOpenNote={(subtopicId) =>
              navigate({
                view: 'subject',
                subjectId: subject.id,
                tab: 'notes',
                subtopicId,
              })
            }
            onOpenCards={(subtopicId) =>
              navigate({
                view: 'subject',
                subjectId: subject.id,
                tab: 'flashcards',
                subtopicId,
              })
            }
            onStartResearch={handleStartResearch}
            onStartLearn={handleStartLearn}
          />
        </Tabs.Panel>

        <Tabs.Panel value="notes">
          <NotesTab
            subject={subject}
            curriculum={curriculum}
            notes={notes}
            initialSubtopicId={tab === 'notes' ? initialSubtopicId : undefined}
            onRefresh={onRefreshWorkspace}
          />
        </Tabs.Panel>

        <Tabs.Panel value="learning-records">
          <LearningRecordsTab
            subject={subject}
            curriculum={curriculum}
            records={learningRecords}
          />
        </Tabs.Panel>

        <Tabs.Panel value="flashcards">
          <FlashcardsTab
            subject={subject}
            curriculum={curriculum}
            cards={flashcards}
            initialSubtopicFilter={tab === 'flashcards' ? initialSubtopicId : undefined}
            onRefresh={onRefreshWorkspace}
          />
        </Tabs.Panel>

        <Tabs.Panel value="glossary">
          <GlossarySourcesTab
            subject={subject}
            glossary={glossary}
            sources={sources}
            cards={flashcards}
            onRefresh={onRefreshWorkspace}
          />
        </Tabs.Panel>

        <Tabs.Panel value="resources">
          <ResourcesTab
            subject={subject}
            resources={resources}
            resourceGaps={resourceGaps}
            sources={sources}
            onRefresh={onRefreshWorkspace}
          />
        </Tabs.Panel>

        <Tabs.Panel value="anchors">
          <TeachingAnchorsTab
            subject={subject}
            curriculum={curriculum}
            initialSubtopicId={tab === 'anchors' ? initialSubtopicId : undefined}
          />
        </Tabs.Panel>

        <Tabs.Panel value="lessons">
          <LessonPageTab
            subject={subject}
            initialSubtopicId={tab === 'lessons' ? initialSubtopicId : undefined}
          />
        </Tabs.Panel>

        <Tabs.Panel value="artifacts">
          <ArtifactsTab subject={subject} />
        </Tabs.Panel>

        <Tabs.Panel value="sessions">
          <SessionsTab
            subject={subject}
            sessions={sessions}
            providersVersion={providersVersion}
            diagnostics={diagnostics}
            onDiagnosticsUpdate={onDiagnosticsUpdate}
            focusSessionId={focusSessionId}
            researchContextBySession={researchContextBySession}
            onOpenSettings={onOpenSettings}
            onSessionUpdated={onSessionUpdated}
            onLaunchResearchBatch={handleStartResearch}
            onRefresh={onRefreshWorkspace}
          />
        </Tabs.Panel>
      </Tabs.Root>

      <SubjectSettingsDrawer
        open={settingsOpen}
        onOpenChange={setSettingsOpen}
        subject={subject}
        availableSubtopicIds={(curriculum?.topics ?? []).flatMap((t) =>
          t.subtopics.map((s) => s.id),
        )}
        onUpdated={onSubjectUpdated}
        onDeleted={onSubjectDeleted}
      />

      <SubjectEditHistoryDialog
        open={editHistoryOpen}
        onOpenChange={setEditHistoryOpen}
        subjectId={subject.id}
        onSelectEdit={(editId) => {
          setEditHistoryOpen(false)
          navigate({ view: 'edit', subjectId: subject.id, editId })
        }}
      />
    </div>
  )
}
