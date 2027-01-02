import { useCallback, useEffect, useRef, useState } from 'react'
import { api, getErrorMessage } from './api/client'
import type {
  DiagnosticsSettings,
  DiagnosticsSettingsUpdate,
} from './api/runtimeTypes'
import type {
  CurriculumTreeResponse,
  FlashcardResponse,
  GlossaryResponse,
  HealthResponse,
  LearningRecordResponse,
  NoteResponse,
  ResourceGapResponse,
  ResourceResponse,
  SessionResponse,
  SourceResponse,
  SubjectResponse,
} from './api/types'
import { AppShell } from './components/AppShell'
import { FlashcardsTab } from './components/FlashcardsTab'
import { SettingsModal } from './components/SettingsModal'
import { SubjectWorkspace } from './components/SubjectWorkspace'
import { VisualArtifactStandaloneView } from './components/VisualArtifactStandaloneView'
import { FeedbackBanner } from './components/ui/FeedbackBanner'
import { isEmptySession } from './lib/format'
import {
  navigate,
  parseHash,
  parseSettingsHash,
  type AppRoute,
  type SettingsTab,
} from './lib/router'
import { HomePage } from './pages/HomePage'
import { LiveStudyPage } from './pages/LiveStudyPage'
import { SubjectBuilderPage } from './features/subjects/SubjectBuilderPage'
import { SubjectEditPage } from './features/subjects/SubjectEditPage'
import { useThemePreference } from './theme/useThemePreference'

export default function App() {
  const [route, setRoute] = useState<AppRoute>(() => parseHash(window.location.hash))
  const [theme, setTheme] = useThemePreference()
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [healthError, setHealthError] = useState<string | null>(null)
  const [subjects, setSubjects] = useState<SubjectResponse[]>([])
  const [subjectsLoading, setSubjectsLoading] = useState(true)
  const [globalError, setGlobalError] = useState<string | null>(null)
  const [diagnostics, setDiagnostics] = useState<DiagnosticsSettings>({
    debug_mode: false,
    prompt_capture_enabled: false,
    updated_at: null,
  })
  const [settingsOpen, setSettingsOpen] = useState(() => parseSettingsHash(window.location.hash) !== null)
  const [settingsInitialTab, setSettingsInitialTab] = useState<SettingsTab>(
    () => parseSettingsHash(window.location.hash) ?? 'providers',
  )
  const [providersVersion, setProvidersVersion] = useState(0)

  const openSettingsModal = (
    tab: 'providers' | 'search' | 'appearance' = 'providers',
  ) => {
    setSettingsInitialTab(tab)
    setSettingsOpen(true)
  }

  // Strictly isolated active-subject workspace data
  const [workspaceLoading, setWorkspaceLoading] = useState(false)
  const [curriculum, setCurriculum] = useState<CurriculumTreeResponse | null>(null)
  const [notes, setNotes] = useState<NoteResponse[]>([])
  const [learningRecords, setLearningRecords] = useState<LearningRecordResponse[]>([])
  const [subjectCards, setSubjectCards] = useState<FlashcardResponse[]>([])
  const [glossary, setGlossary] = useState<GlossaryResponse | null>(null)
  const [sources, setSources] = useState<SourceResponse[]>([])
  const [resources, setResources] = useState<ResourceResponse[]>([])
  const [resourceGaps, setResourceGaps] = useState<ResourceGapResponse[]>([])
  const [sessions, setSessions] = useState<SessionResponse[]>([])
  const [sessionBusy, setSessionBusy] = useState(false)
  const loadTokenRef = useRef(0)

  // Cross-subject flashcards deck (loaded with non-due cards so Manage view is complete)
  const [allCards, setAllCards] = useState<FlashcardResponse[]>([])

  useEffect(() => {
    const onHashChange = () => {
      const settingsTab = parseSettingsHash(window.location.hash)
      if (settingsTab !== null) {
        setSettingsInitialTab(settingsTab)
        setSettingsOpen(true)
        return
      }
      setRoute(parseHash(window.location.hash))
    }
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [])

  const loadHealth = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await api.health(signal)
      setHealth(data)
      setHealthError(null)
    } catch (err) {
      if (signal?.aborted) return
      setHealth(null)
      setHealthError(getErrorMessage(err))
    }
  }, [])

  const loadSubjects = useCallback(async (signal?: AbortSignal) => {
    setSubjectsLoading(true)
    try {
      const data = await api.subjects.list(signal)
      setSubjects(data)
      setGlobalError(null)
    } catch (err) {
      if (signal?.aborted) return
      setGlobalError(getErrorMessage(err))
    } finally {
      if (!signal?.aborted) setSubjectsLoading(false)
    }
  }, [])

  const loadAllCards = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await api.flashcards.list({}, signal)
      setAllCards(data)
    } catch (err) {
      if (signal?.aborted) return
      setGlobalError(getErrorMessage(err))
    }
  }, [])

  const loadWorkspace = useCallback(
    async (subjectId: string, signal?: AbortSignal, clearFirst = false) => {
      const token = ++loadTokenRef.current
      if (clearFirst) {
        setCurriculum(null)
        setNotes([])
        setLearningRecords([])
        setSubjectCards([])
        setGlossary(null)
        setSources([])
        setResources([])
        setResourceGaps([])
        setSessions([])
      }
      setWorkspaceLoading(true)
      try {
        const [tree, noteList, cardList, gloss, srcList, resList, gapList, sessList, recordList] =
          await Promise.all([
            api.curriculum.getTree(subjectId, signal),
            api.notes.list(subjectId, signal),
            api.flashcards.list({ subject_id: subjectId }, signal),
            api.glossary.get(subjectId, signal),
            api.sources.list(subjectId, signal),
            api.resources.list(subjectId, true, signal),
            api.resourceGaps.list(subjectId, signal),
            api.sessions.list({ subject_id: subjectId }, signal),
            api.learningRecords.list(subjectId, {}, signal),
          ])
        if (signal?.aborted || loadTokenRef.current !== token) return
        setCurriculum(tree)
        setNotes(noteList)
        setSubjectCards(cardList)
        setGlossary(gloss)
        setSources(srcList)
        setResources(resList)
        setResourceGaps(gapList)
        setSessions(sessList)
        setLearningRecords(recordList)
        setGlobalError(null)
      } catch (err) {
        if (signal?.aborted || loadTokenRef.current !== token) return
        setGlobalError(getErrorMessage(err))
      } finally {
        if (!signal?.aborted && loadTokenRef.current === token) {
          setWorkspaceLoading(false)
        }
      }
    },
    [],
  )

  const loadDiagnostics = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await api.diagnostics.get(signal)
      setDiagnostics(data)
    } catch (err) {
      if (signal?.aborted) return
      // Diagnostics are optional; keep Debug Mode off if settings cannot be read.
      void err
    }
  }, [])

  const updateDiagnostics = useCallback(
    async (patch: DiagnosticsSettingsUpdate): Promise<DiagnosticsSettings> => {
      try {
        const updated = await api.diagnostics.update(patch)
        setDiagnostics(updated)
        return updated
      } catch (err) {
        setGlobalError(getErrorMessage(err))
        throw err
      }
    },
    [],
  )

  useEffect(() => {
    const controller = new AbortController()
    void loadHealth(controller.signal)
    void loadSubjects(controller.signal)
    void loadDiagnostics(controller.signal)
    return () => controller.abort()
  }, [loadHealth, loadSubjects, loadDiagnostics])

  const activeSubjectId =
    route.view === 'subject' || route.view === 'live' ? route.subjectId : null
  const routeSubjectId =
    route.view === 'subject' || route.view === 'live' || route.view === 'edit'
      ? route.subjectId
      : null

  useEffect(() => {
    if (!activeSubjectId) {
      loadTokenRef.current += 1
      setCurriculum(null)
      setNotes([])
      setLearningRecords([])
      setSubjectCards([])
      setGlossary(null)
      setSources([])
      setResources([])
      setResourceGaps([])
      setSessions([])
      return
    }
    const controller = new AbortController()
    void loadWorkspace(activeSubjectId, controller.signal, true)
    return () => controller.abort()
  }, [activeSubjectId, loadWorkspace])

  useEffect(() => {
    if (route.view !== 'flashcards') return
    const controller = new AbortController()
    void loadAllCards(controller.signal)
    return () => controller.abort()
  }, [route.view, loadAllCards])

  const activeSubject = routeSubjectId
    ? subjects.find((s) => s.id === routeSubjectId) ?? null
    : null
  const activeSession =
    sessions.find((s) => (s.status === 'active' || s.status === 'paused') && !isEmptySession(s)) ??
    null
  const totalDueFlashcards = subjects.reduce(
    (sum, s) => sum + s.stats.due_flashcard_count,
    0,
  )

  const refreshWorkspaceAndSubjects = async () => {
    if (activeSubjectId) {
      await Promise.all([loadWorkspace(activeSubjectId), loadSubjects()])
    } else {
      await loadSubjects()
    }
  }

  const handleStartQuickSession = async () => {
    if (!activeSubjectId) return
    setSessionBusy(true)
    try {
      await api.sessions.create({
        subject_id: activeSubjectId,
        mode: 'study',
        targets: [],
      })
      await refreshWorkspaceAndSubjects()
    } catch (err) {
      setGlobalError(getErrorMessage(err))
    } finally {
      setSessionBusy(false)
    }
  }

  const handleSessionAction = async (
    sessionId: string,
    action: 'pause' | 'resume' | 'close',
  ) => {
    setSessionBusy(true)
    try {
      if (action === 'pause') await api.sessions.pause(sessionId)
      else if (action === 'resume') await api.sessions.resume(sessionId)
      else await api.sessions.close(sessionId)
      await refreshWorkspaceAndSubjects()
    } catch (err) {
      setGlobalError(getErrorMessage(err))
    } finally {
      setSessionBusy(false)
    }
  }

  return (
    <AppShell
      route={route}
      subjects={subjects}
      activeSubject={activeSubject}
      activeSession={activeSession}
      totalDueFlashcards={totalDueFlashcards}
      health={health}
      healthError={healthError}
      sessionBusy={sessionBusy}
      debugMode={diagnostics.debug_mode}
      onDebugModeChange={(enabled) => {
        void updateDiagnostics({ debug_mode: enabled }).catch(() => undefined)
      }}
      onStartQuickSession={() => void handleStartQuickSession()}
      onPauseSession={(id) => void handleSessionAction(id, 'pause')}
      onResumeSession={(id) => void handleSessionAction(id, 'resume')}
      onCloseSession={(id) => void handleSessionAction(id, 'close')}
      onOpenSettings={() => openSettingsModal('providers')}
    >
      {globalError && (
        <div className="mb-4">
          <FeedbackBanner
            tone="error"
            message={globalError}
            onDismiss={() => setGlobalError(null)}
          />
        </div>
      )}

      {route.view === 'home' && (
        <HomePage
          subjects={subjects}
          loading={subjectsLoading}
          totalDueFlashcards={totalDueFlashcards}
          providersVersion={providersVersion}
          onOpenSettings={openSettingsModal}
          onSubjectCreated={(created) => setSubjects((prev) => [...prev, created])}
        />
      )}

      {route.view === 'flashcards' && (
        <FlashcardsTab
          subjects={subjects}
          cards={allCards}
          onRefresh={async () => {
            await Promise.all([loadAllCards(), loadSubjects()])
          }}
        />
      )}

      {route.view === 'artifact' && (
        <VisualArtifactStandaloneView artifactId={route.artifactId} />
      )}

      {route.view === 'live' &&
        (activeSubject ? (
          <LiveStudyPage
            key={activeSubject.id}
            subject={activeSubject}
            sessionId={route.sessionId}
            sessions={sessions}
            loading={workspaceLoading}
            providersVersion={providersVersion}
            diagnostics={diagnostics}
            onDiagnosticsUpdate={updateDiagnostics}
            onOpenSettings={openSettingsModal}
            onSessionUpdated={(updated) =>
              setSessions((prev) =>
                prev.map((s) => (s.id === updated.id ? updated : s)),
              )
            }
            onRefreshWorkspace={refreshWorkspaceAndSubjects}
          />
        ) : (
          <div className="rounded-xl border border-line bg-surface p-8 text-center text-sm text-ink-subtle">
            {subjectsLoading
              ? 'Loading Subject workspace…'
              : `Subject “${route.subjectId}” was not found.`}
          </div>
        ))}

      {route.view === 'builder' && (
        <SubjectBuilderPage
          key={route.draftId ?? 'new-subject-builder'}
          draftId={route.draftId}
          debugMode={diagnostics.debug_mode}
          onLeave={() => navigate({ view: 'home' })}
          onCreated={(created, completedDraftId) => {
            setSubjects((prev) =>
              prev.some((subject) => subject.id === created.id)
                ? prev.map((subject) => (subject.id === created.id ? created : subject))
                : [...prev, created],
            )
            navigate(completedDraftId ? { view: 'builder', draftId: completedDraftId } : { view: 'home' })
          }}
          onOpenSettings={openSettingsModal}
        />
      )}

      {route.view === 'edit' &&
        (activeSubject ? (
          <SubjectEditPage
            key={`${activeSubject.id}:${route.editId ?? ''}`}
            subject={activeSubject}
            editId={route.editId}
            initialPane={route.pane}
            debugMode={diagnostics.debug_mode}
            onLeave={() =>
              navigate({ view: 'subject', subjectId: activeSubject.id, tab: 'curriculum' })
            }
            onSelectEdit={(nextEditId) =>
              navigate({ view: 'edit', subjectId: activeSubject.id, editId: nextEditId })
            }
            onOpenSettings={openSettingsModal}
            onSubjectUpdated={(updated) =>
              setSubjects((prev) =>
                prev.map((s) => (s.id === updated.id ? updated : s)),
              )
            }
            onRefreshWorkspace={refreshWorkspaceAndSubjects}
          />
        ) : (
          <div className="flex h-full items-center justify-center rounded-xl border border-line bg-surface p-8 text-center text-sm text-ink-subtle">
            {subjectsLoading
              ? 'Loading Subject editor…'
              : `Subject “${route.subjectId}” was not found.`}
          </div>
        ))}

      {route.view === 'subject' &&
        (activeSubject ? (
          <SubjectWorkspace
            key={activeSubject.id}
            subject={activeSubject}
            tab={route.tab}
            initialSubtopicId={route.subtopicId}
            curriculum={curriculum}
            notes={notes}
            flashcards={subjectCards}
            glossary={glossary}
            learningRecords={learningRecords}
            sources={sources}
            resources={resources}
            resourceGaps={resourceGaps}
            sessions={sessions}
            loading={workspaceLoading}
            providersVersion={providersVersion}
            diagnostics={diagnostics}
            onDiagnosticsUpdate={updateDiagnostics}
            onOpenSettings={openSettingsModal}
            onSessionUpdated={(updated) =>
              setSessions((prev) =>
                prev.map((s) => (s.id === updated.id ? updated : s)),
              )
            }
            onRefreshWorkspace={refreshWorkspaceAndSubjects}
            onSubjectUpdated={(updated) =>
              setSubjects((prev) =>
                prev.map((s) => (s.id === updated.id ? updated : s)),
              )
            }
            onSubjectDeleted={(deletedId) => {
              setSubjects((prev) => prev.filter((s) => s.id !== deletedId))
              navigate({ view: 'home' })
            }}
          />
        ) : (
          <div className="rounded-xl border border-line bg-surface p-8 text-center text-sm text-ink-subtle">
            {subjectsLoading
              ? 'Loading Subject workspace…'
              : `Subject “${route.subjectId}” was not found.`}
          </div>
        ))}

      <SettingsModal
        open={settingsOpen}
        onOpenChange={setSettingsOpen}
        initialTab={settingsInitialTab}
        onProvidersChanged={() => setProvidersVersion((v) => v + 1)}
        theme={theme}
        onThemeChange={setTheme}
      />
    </AppShell>
  )
}
