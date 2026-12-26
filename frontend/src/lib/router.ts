export type WorkspaceTab =
  | 'curriculum'
  | 'notes'
  | 'flashcards'
  | 'glossary'
  | 'resources'
  | 'anchors'
  | 'lessons'
  | 'artifacts'
  | 'sessions'
  | 'learning-records'

export type EditPane = 'draft' | 'changes' | 'chat'

export type AppRoute =
  | { view: 'home' }
  | { view: 'builder'; draftId?: string }
  | { view: 'flashcards' }
  | { view: 'artifact'; artifactId: string }
  | { view: 'subject'; subjectId: string; tab: WorkspaceTab; subtopicId?: string }
  | { view: 'live'; subjectId: string; sessionId?: string }
  | { view: 'edit'; subjectId: string; editId?: string; pane?: EditPane }

const VALID_TABS = new Set<WorkspaceTab>([
  'curriculum',
  'notes',
  'flashcards',
  'glossary',
  'resources',
  'anchors',
  'lessons',
  'artifacts',
  'sessions',
  'learning-records',
])

function safeDecode(segment: string): string {
  try {
    return decodeURIComponent(segment)
  } catch {
    return segment
  }
}

export function parseHash(hash: string): AppRoute {
  const raw = hash.replace(/^#/, '') || '/'
  const [pathPart, queryPart] = raw.split('?')
  const clean = pathPart.startsWith('/') ? pathPart : `/${pathPart}`
  const segments = clean.split('/').filter(Boolean).map(safeDecode)

  if (segments.length === 0) {
    return { view: 'home' }
  }
  if (segments[0] === 'flashcards') {
    return { view: 'flashcards' }
  }
  if (segments[0] === 'artifacts' && segments[1]) {
    return { view: 'artifact', artifactId: segments[1] }
  }
  if (segments[0] === 'subjects' && segments[1] === 'new') {
    const params = new URLSearchParams(queryPart || '')
    const draftId = segments[2] || params.get('draft') || undefined
    return { view: 'builder', draftId }
  }
  if (segments[0] === 'subjects' && segments[1]) {
    if (segments[2] === 'live') {
      const params = new URLSearchParams(queryPart || '')
      const sessionId = segments[3] || params.get('session') || undefined
      return { view: 'live', subjectId: segments[1], sessionId }
    }
    if (segments[2] === 'edit') {
      const params = new URLSearchParams(queryPart || '')
      const editId = segments[3] || params.get('edit') || undefined
      const rawPane = params.get('pane')
      const pane: EditPane | undefined =
        rawPane === 'draft' || rawPane === 'changes' || rawPane === 'chat' ? rawPane : undefined
      return { view: 'edit', subjectId: segments[1], editId, pane }
    }
    const rawTab = segments[2] || 'curriculum'
    const tabCandidate = (rawTab === 'teaching-anchors' ? 'anchors' : rawTab) as WorkspaceTab
    const tab: WorkspaceTab = VALID_TABS.has(tabCandidate) ? tabCandidate : 'curriculum'
    const params = new URLSearchParams(queryPart || '')
    const subtopicId = params.get('subtopic') || undefined
    return { view: 'subject', subjectId: segments[1], tab, subtopicId }
  }
  return { view: 'home' }
}

export type SettingsTab =
  | 'providers'
  | 'search'
  | 'side-questions'
  | 'appearance'
  | 'policy'

export function parseSettingsHash(hash: string): SettingsTab | null {
  const raw = hash.replace(/^#/, '') || '/'
  const [pathPart] = raw.split('?')
  const clean = pathPart.startsWith('/') ? pathPart : `/${pathPart}`
  const segments = clean.split('/').filter(Boolean).map(safeDecode)
  if (segments[0] === 'settings') {
    const tab = segments[1]
    if (
      tab === 'search' ||
      tab === 'side-questions' ||
      tab === 'appearance' ||
      tab === 'policy'
    ) {
      return tab
    }
    return 'providers'
  }
  return null
}

export function buildHash(route: AppRoute): string {
  if (route.view === 'home') return '#/'
  if (route.view === 'builder') {
    const base = '#/subjects/new'
    return route.draftId ? `${base}/${encodeURIComponent(route.draftId)}` : base
  }
  if (route.view === 'flashcards') return '#/flashcards'
  if (route.view === 'artifact') {
    return `#/artifacts/${encodeURIComponent(route.artifactId)}`
  }
  if (route.view === 'live') {
    const base = `#/subjects/${encodeURIComponent(route.subjectId)}/live`
    return route.sessionId ? `${base}/${encodeURIComponent(route.sessionId)}` : base
  }
  if (route.view === 'edit') {
    const base = `#/subjects/${encodeURIComponent(route.subjectId)}/edit${
      route.editId ? `/${encodeURIComponent(route.editId)}` : ''
    }`
    return route.pane ? `${base}?pane=${route.pane}` : base
  }
  const base = `#/subjects/${encodeURIComponent(route.subjectId)}/${route.tab}`
  if (route.subtopicId) {
    return `${base}?subtopic=${encodeURIComponent(route.subtopicId)}`
  }
  return base
}

export function navigate(route: AppRoute): void {
  const next = buildHash(route)
  if (window.location.hash !== next) {
    window.location.hash = next
  }
}

export function replaceRoute(route: AppRoute): void {
  if (typeof window === 'undefined') return
  const next = buildHash(route)
  if (window.location.hash === next) return
  window.history.replaceState(null, '', next)
  window.dispatchEvent(new Event('hashchange'))
}
