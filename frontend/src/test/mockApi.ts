import type {
  AssessmentEvidenceRecord,
  DiagnosticsSettings,
} from '../api/runtimeTypes'
import type {
  CurriculumTreeResponse,
  FlashcardResponse,
  GlossaryResponse,
  HealthResponse,
  LearningRecordDetailResponse,
  LearningRecordResponse,
  NoteResponse,
  ResourceGapResponse,
  ResourceResponse,
  SessionResponse,
  SourceResponse,
  SubjectResponse,
  SubtopicNode,
  TopicNode,
} from '../api/types'
import { jsonResponse, learningRecordDetail } from './fixtures'
import { normalizeMissionGoal, renderMissionMarkdown } from '../features/subjects/subjectMission'

function missionChanged(existing: unknown, proposed: unknown): boolean {
  const before = normalizeMissionGoal(existing as Parameters<typeof normalizeMissionGoal>[0])
  const after = normalizeMissionGoal(proposed as Parameters<typeof normalizeMissionGoal>[0])
  return (
    before.why !== after.why ||
    JSON.stringify(before.success_looks_like) !== JSON.stringify(after.success_looks_like) ||
    JSON.stringify(before.constraints) !== JSON.stringify(after.constraints) ||
    JSON.stringify(before.out_of_scope) !== JSON.stringify(after.out_of_scope)
  )
}

export interface MockState {
  health: HealthResponse
  subjects: SubjectResponse[]
  curriculum: Record<string, CurriculumTreeResponse>
  notes: Record<string, NoteResponse[]>
  flashcards: FlashcardResponse[]
  glossaries: Record<string, GlossaryResponse>
  sources: Record<string, SourceResponse[]>
  resources: Record<string, ResourceResponse[]>
  resourceGaps: Record<string, ResourceGapResponse[]>
  learningRecords: Record<string, LearningRecordResponse[]>
  learningRecordDetails: Record<string, Record<string, LearningRecordDetailResponse>>
  sessions: SessionResponse[]
  diagnostics: DiagnosticsSettings
}

export interface RecordedCall {
  method: string
  url: string
  body: unknown
}

export function createSeedState(): MockState {
  const now = '2026-12-21T12:00:00Z'
  const pastDue = '2026-12-20T09:00:00Z'
  const futureDue = '2026-12-29T09:00:00Z'

  const subA: SubjectResponse = {
    id: 'algorithms-lab',
    title: 'Algorithms Lab',
    description: 'Core graph and dynamic programming foundations.',
    order_index: 0,
    goal: {
      why: 'Prepare for systems coding rounds',
      purpose: 'Prepare for systems coding rounds',
      success_looks_like: ['Explain graph traversals and complexity trade-offs'],
      constraints: [],
      out_of_scope: [],
      urgency: 'high',
      target_depth: 'strong-practical',
      target_date: '2027-02-01',
      coaching_profile: 'Direct practice drills',
    },
    cadence: {
      frequency: 'daily',
      target_session_minutes: 45,
      days_between_nudges: 2,
      preferred_days: ['mon', 'wed', 'fri'],
    },
    milestones: [
      {
        id: 'baseline',
        label: 'Round Ready',
        description: 'Solve core problems cleanly with complexity proofs.',
        default_level: 2.5,
        tier_thresholds: { core: 3.0, prepared: 2.5, expert: 2.0 },
        subtopic_thresholds: {},
      },
    ],
    stats: {
      topic_count: 1,
      subtopic_count: 2,
      notes_count: 1,
      due_flashcard_count: 2,
      average_mastery: 2.4,
      has_active_session: true,
      latest_activity_at: now,
    },
    mission_markdown: renderMissionMarkdown({
      why: 'Prepare for systems coding rounds',
      success_looks_like: ['Explain graph traversals and complexity trade-offs'],
    }),
    created_at: now,
    updated_at: now,
  }

  const subB: SubjectResponse = {
    id: 'rubiks-cube',
    title: 'Speedcubing',
    description: 'CFOP lookahead and last-layer algorithms.',
    order_index: 1,
    goal: {
      why: 'Average sub-20 seconds',
      purpose: 'Average sub-20 seconds',
      success_looks_like: ['Complete a timed solve under 20 seconds'],
      constraints: [],
      out_of_scope: [],
      urgency: 'low',
      target_depth: 'hobby',
      target_date: null,
      coaching_profile: 'Gentle habit nudges',
    },
    cadence: {
      frequency: 'weekly',
      target_session_minutes: 20,
      days_between_nudges: 7,
      preferred_days: [],
    },
    milestones: [
      {
        id: 'sub20',
        label: 'Sub-20 Solver',
        description: 'Fluent F2L and 2-look OLL/PLL.',
        default_level: 2.0,
        tier_thresholds: { core: 2.5, prepared: 2.0, expert: 1.5 },
        subtopic_thresholds: {},
      },
    ],
    stats: {
      topic_count: 1,
      subtopic_count: 1,
      notes_count: 1,
      due_flashcard_count: 0,
      average_mastery: 1.8,
      has_active_session: false,
      latest_activity_at: '2026-12-18T10:00:00Z',
    },
    mission_markdown: renderMissionMarkdown({
      why: 'Average sub-20 seconds',
      success_looks_like: ['Complete a timed solve under 20 seconds'],
    }),
    created_at: now,
    updated_at: now,
  }

  const algoSub1: SubtopicNode = {
    id: 'algo-bfs',
    subject_id: 'algorithms-lab',
    topic_id: 'algo-graphs',
    title: 'Breadth-First Search',
    description: 'Shortest path in unweighted graphs.',
    order_index: 0,
    tier: 'core',
    outcomes: { o1: 'Trace BFS level order and queue invariants.' },
    source_ids: ['clrs-book'],
    prerequisites: [],
    mastery: 3.1,
    confidence: 0.85,
    assessments: 4,
    last_assessed_at: now,
    next_review_at: futureDue,
    archived: false,
    milestone_thresholds: { baseline: 3.0 },
    has_note: true,
    flashcard_count: 2,
  }

  const algoSub2: SubtopicNode = {
    id: 'algo-dijkstra',
    subject_id: 'algorithms-lab',
    topic_id: 'algo-graphs',
    title: 'Dijkstra Shortest Path',
    description: 'Non-negative weighted shortest paths.',
    order_index: 1,
    tier: 'prepared',
    outcomes: { o2: 'Explain non-negative edge-weight requirements.' },
    source_ids: ['clrs-book'],
    prerequisites: ['algo-bfs'],
    mastery: 1.7,
    confidence: 0.5,
    assessments: 2,
    last_assessed_at: now,
    next_review_at: pastDue,
    archived: false,
    milestone_thresholds: { baseline: 2.5 },
    has_note: false,
    flashcard_count: 0,
  }

  const cubeSub1: SubtopicNode = {
    id: 'cube-f2l',
    subject_id: 'rubiks-cube',
    topic_id: 'cube-cfop',
    title: 'Intuitive F2L',
    description: 'Pairing corner and edge simultaneously.',
    order_index: 0,
    tier: 'core',
    outcomes: {},
    source_ids: [],
    prerequisites: [],
    mastery: 1.8,
    confidence: 0.4,
    assessments: 1,
    last_assessed_at: now,
    next_review_at: futureDue,
    archived: false,
    milestone_thresholds: { sub20: 2.5 },
    has_note: true,
    flashcard_count: 0,
  }

  const lrBfs1: LearningRecordResponse = {
    id: 'lr-bfs-1',
    subject_id: 'algorithms-lab',
    record_number: 1,
    number: 1,
    slug: 'bfs-queue',
    display_number: '0001',
    display_id: '0001-bfs-queue',
    title: 'BFS queue invariant',
    what_learned: 'FIFO order keeps discovery distances minimal.',
    teaching_implication: 'Skip queue mechanics and teach path reconstruction next.',
    evidence_ids: ['ev-bfs-1'],
    session_ids: ['sess-algo-1'],
    subtopic_ids: ['algo-bfs'],
    outcome_ids: ['o1'],
    record_type: 'understanding',
    source: 'agent',
    status: 'superseded',
    superseded_by_id: 'lr-bfs-2',
    supersedes_id: null,
    author: 'agent',
    provenance: { mode: 'learn' },
    data: {},
    created_at: now,
    updated_at: now,
  }

  const lrBfs2: LearningRecordResponse = {
    id: 'lr-bfs-2',
    subject_id: 'algorithms-lab',
    record_number: 2,
    number: 2,
    slug: 'bfs-reconstruction',
    display_number: '0002',
    display_id: '0002-bfs-reconstruction',
    title: 'BFS path reconstruction',
    what_learned: 'Parent pointers recover the shortest path after BFS completes.',
    teaching_implication: 'Start with parent-pointer reconstruction before harder graph problems.',
    evidence_ids: ['ev-bfs-2'],
    session_ids: ['sess-algo-1'],
    subtopic_ids: ['algo-bfs'],
    outcome_ids: ['o1'],
    record_type: 'understanding',
    source: 'agent',
    status: 'active',
    superseded_by_id: null,
    supersedes_id: 'lr-bfs-1',
    author: 'agent',
    provenance: { mode: 'revise' },
    data: {},
    created_at: now,
    updated_at: now,
  }

  const lrDijkstra3: LearningRecordResponse = {
    id: 'lr-dijkstra-3',
    subject_id: 'algorithms-lab',
    record_number: 3,
    number: 3,
    slug: 'dijkstra-negative-edges',
    display_number: '0003',
    display_id: '0003-dijkstra-negative-edges',
    title: 'Dijkstra negative edges',
    what_learned: 'Negative edge weights break Dijkstra finalization because a later path can improve a settled vertex.',
    teaching_implication: 'Contrast Dijkstra with Bellman-Ford when negative weights appear.',
    evidence_ids: ['ev-dijkstra-1'],
    session_ids: ['sess-algo-1'],
    subtopic_ids: ['algo-dijkstra'],
    outcome_ids: ['o2'],
    record_type: 'prior_knowledge',
    source: 'learner_requested',
    status: 'active',
    superseded_by_id: null,
    supersedes_id: null,
    author: 'agent',
    provenance: { mode: 'interview' },
    data: {},
    created_at: now,
    updated_at: now,
  }

  return {
    health: {
      status: 'ok',
      db: {
        ready: true,
        foreign_keys: true,
        journal_mode: 'wal',
        schema_version: 2,
      },
      checkpointer: { ready: true },
    },
    subjects: [subA, subB],
    curriculum: {
      'algorithms-lab': {
        subject_id: 'algorithms-lab',
        topics: [
          {
            id: 'algo-graphs',
            subject_id: 'algorithms-lab',
            title: 'Graph Traversal',
            description: 'Exploring vertices and edges.',
            order_index: 0,
            subtopics: [algoSub1, algoSub2],
          },
        ],
      },
      'rubiks-cube': {
        subject_id: 'rubiks-cube',
        topics: [
          {
            id: 'cube-cfop',
            subject_id: 'rubiks-cube',
            title: 'CFOP Basics',
            description: 'First two layers and beyond.',
            order_index: 0,
            subtopics: [cubeSub1],
          },
        ],
      },
    },
    notes: {
      'algorithms-lab': [
        {
          id: 'note-bfs',
          subject_id: 'algorithms-lab',
          subtopic_id: 'algo-bfs',
          title: 'BFS Summary',
          content_markdown: '# BFS Queue Invariant\n\nExplores nodes in **FIFO** order.',
          source_path: null,
          created_at: now,
          updated_at: now,
        },
      ],
      'rubiks-cube': [
        {
          id: 'note-f2l',
          subject_id: 'rubiks-cube',
          subtopic_id: 'cube-f2l',
          title: 'F2L Pairing',
          content_markdown: '# Corner-Edge Pairing\n\nHide the corner before inserting.',
          source_path: null,
          created_at: now,
          updated_at: now,
        },
      ],
    },
    flashcards: [
      {
        id: 'card-bfs-time',
        subject_id: 'algorithms-lab',
        subtopic_id: 'algo-bfs',
        front: 'Time complexity of BFS with adjacency list?',
        back: 'O(V + E)',
        interval_days: 1,
        streak: 0,
        due_at: pastDue,
        last_score: null,
        last_reviewed_at: null,
        archived: false,
        created_at: now,
        updated_at: now,
      },
      {
        id: 'card-dijkstra-req',
        subject_id: 'algorithms-lab',
        subtopic_id: 'algo-dijkstra',
        front: 'What edge weight constraint does Dijkstra require?',
        back: 'Non-negative edge weights.',
        interval_days: 2,
        streak: 1,
        due_at: pastDue,
        last_score: 3,
        last_reviewed_at: pastDue,
        archived: false,
        created_at: now,
        updated_at: now,
      },
    ],
    glossaries: {
      'algorithms-lab': {
        subject_id: 'algorithms-lab',
        schema_version: 1,
        updated_at: now,
        terms: [
          {
            id: 1,
            subject_id: 'algorithms-lab',
            term_key: 'relaxation',
            term: 'Edge Relaxation',
            definition: 'Updating a shortest-path estimate when a shorter path is found.',
            tier: 'must-know',
            cluster: null,
            ambiguity_note: null,
            card_id: null,
            introduced_subtopic_id: 'algo-dijkstra',
            introduced_session_id: null,
            introduced_timestamp: null,
            archived: false,
            aliases: ['relax'],
            avoid: [{ term: 'softening', why: 'Not standard graph terminology.' }],
            source_ids: ['clrs-book'],
            used_in: ['algo-dijkstra'],
            created_at: now,
            updated_at: now,
          },
        ],
      },
      'rubiks-cube': {
        subject_id: 'rubiks-cube',
        schema_version: 1,
        updated_at: now,
        terms: [
          {
            id: 2,
            subject_id: 'rubiks-cube',
            term_key: 'lookahead',
            term: 'Lookahead',
            definition: 'Tracking the next F2L pair while executing the current one.',
            tier: 'must-know',
            cluster: null,
            ambiguity_note: null,
            card_id: null,
            introduced_subtopic_id: 'cube-f2l',
            introduced_session_id: null,
            introduced_timestamp: null,
            archived: false,
            aliases: [],
            avoid: [],
            source_ids: [],
            used_in: ['cube-f2l'],
            created_at: now,
            updated_at: now,
          },
        ],
      },
    },
    sources: {
      'algorithms-lab': [
        {
          id: 'clrs-book',
          authority_type: 'authoritative_textbook',
          evidence_quality: 'primary',
          status: 'active',
          title: 'Introduction to Algorithms (CLRS)',
          url: 'https://mitpress.mit.edu/clrs',
          accessed_at: '2026-12-01',
          reviewed_at: '2026-12-01',
          review_by: '2027-06-01',
          implementation: null,
          license_name: null,
          legacy: false,
          apis: [],
          capabilities: ['shortest-path'],
          topics: ['graphs'],
          subject_ids: ['algorithms-lab'],
          created_at: now,
          updated_at: now,
        },
        {
          id: 'shared-ref',
          authority_type: 'reference',
          evidence_quality: 'reference',
          status: 'active',
          title: 'Shared Study Reference',
          url: null,
          accessed_at: null,
          reviewed_at: null,
          review_by: null,
          implementation: null,
          license_name: null,
          legacy: false,
          apis: [],
          capabilities: [],
          topics: [],
          subject_ids: ['algorithms-lab', 'rubiks-cube'],
          created_at: now,
          updated_at: now,
        },
      ],
      'rubiks-cube': [
        {
          id: 'shared-ref',
          authority_type: 'reference',
          evidence_quality: 'reference',
          status: 'active',
          title: 'Shared Study Reference',
          url: null,
          accessed_at: null,
          reviewed_at: null,
          review_by: null,
          implementation: null,
          license_name: null,
          legacy: false,
          apis: [],
          capabilities: [],
          topics: [],
          subject_ids: ['algorithms-lab', 'rubiks-cube'],
          created_at: now,
          updated_at: now,
        },
      ],
    },
    resources: {
      'algorithms-lab': [
        {
          id: 'res-clrs',
          subject_id: 'algorithms-lab',
          source_id: 'clrs-book',
          kind: 'knowledge',
          annotation: 'Covers graph traversal proofs and complexity bounds.',
          when_to_use: 'Before designing BFS or DFS lessons.',
          community_opt_out_note: null,
          read_excerpt: 'Chapter 22 covers graph traversal and breadth-first search.',
          read_excerpt_fetched_at: now,
          read_excerpt_checksum: 'a'.repeat(64),
          order_index: 0,
          archived: false,
          created_at: now,
          updated_at: now,
        },
        {
          id: 'res-wisdom',
          subject_id: 'algorithms-lab',
          source_id: 'shared-ref',
          kind: 'wisdom',
          annotation: 'Community advice on interview practice cadence.',
          when_to_use: 'When planning mock interviews.',
          community_opt_out_note: 'Do not treat as factual authority.',
          read_excerpt: null,
          read_excerpt_fetched_at: null,
          read_excerpt_checksum: null,
          order_index: 1,
          archived: false,
          created_at: now,
          updated_at: now,
        },
      ],
      'rubiks-cube': [],
    },
    resourceGaps: {
      'algorithms-lab': [
        {
          id: 'gap-amortized',
          subject_id: 'algorithms-lab',
          title: 'Amortized analysis',
          description: 'No trustworthy source covers amortized analysis yet.',
          status: 'open',
          resolving_resource_id: null,
          order_index: 0,
          created_at: now,
          updated_at: now,
        },
      ],
      'rubiks-cube': [],
    },
    learningRecords: {
      'algorithms-lab': [lrBfs1, lrBfs2, lrDijkstra3],
      'rubiks-cube': [],
    },
    learningRecordDetails: {
      'algorithms-lab': {
        [lrBfs1.id]: learningRecordDetail(lrBfs1, {
          superseded_by: lrBfs2,
          chain: [lrBfs1, lrBfs2],
        }),
        [lrBfs2.id]: learningRecordDetail(lrBfs2, {
          supersedes: lrBfs1,
          chain: [lrBfs1, lrBfs2],
        }),
        [lrDijkstra3.id]: learningRecordDetail(lrDijkstra3),
      },
      'rubiks-cube': {},
    },
    diagnostics: {
      debug_mode: false,
      prompt_capture_enabled: false,
      updated_at: null,
    },
    sessions: [
      {
        id: 'sess-algo-1',
        subject_id: 'algorithms-lab',
        mode: 'learn',
        targets: ['algo-dijkstra'],
        status: 'active',
        provider_id: null,
        model_id: null,
        thread_id: 'sess-algo-1',
        started_at: now,
        ended_at: null,
        closed_at: null,
        active_seconds: 120,
        wall_seconds: 180,
        summary: null,
        created_at: now,
        updated_at: now,
      },
    ],
  }
}

export function installMockFetch(initial: MockState = createSeedState()) {
  const state: MockState = structuredClone(initial)
  const calls: RecordedCall[] = []
  let nextTermId = 100
  let nextCardSeq = 1
  let nextSessionSeq = 1
  let nextResourceSeq = 1
  let nextGapSeq = 1

  const recomputeStats = (subjectId: string) => {
    const subject = state.subjects.find((s) => s.id === subjectId)
    if (!subject) return
    const tree = state.curriculum[subjectId]
    const topics = tree?.topics ?? []
    const subs = topics.flatMap((t) => t.subtopics)
    const nowMs = Date.now()
    const dueCount = state.flashcards.filter(
      (c) =>
        c.subject_id === subjectId &&
        !c.archived &&
        (!c.due_at || new Date(c.due_at).getTime() <= nowMs),
    ).length
    const avg = subs.length > 0 ? subs.reduce((acc, s) => acc + s.mastery, 0) / subs.length : 0
    subject.stats = {
      ...subject.stats,
      topic_count: topics.length,
      subtopic_count: subs.length,
      notes_count: (state.notes[subjectId] ?? []).length,
      due_flashcard_count: dueCount,
      average_mastery: Number(avg.toFixed(4)),
      has_active_session: state.sessions.some(
        (s) => s.subject_id === subjectId && s.status === 'active',
      ),
    }
  }

  const missionConflict = (
    subjectId: string,
    existing: SubjectResponse['goal'],
    proposed: SubjectResponse['goal'],
  ) => {
    const existingMission = {
      why: existing.why || existing.purpose || '',
      success_looks_like: existing.success_looks_like ?? [],
      constraints: existing.constraints ?? [],
      out_of_scope: existing.out_of_scope ?? [],
    }
    const proposedMission = {
      why: proposed.why || proposed.purpose || '',
      success_looks_like: proposed.success_looks_like ?? [],
      constraints: proposed.constraints ?? [],
      out_of_scope: proposed.out_of_scope ?? [],
    }
    return jsonResponse(
      {
        detail: 'Confirm the Mission change before overwriting the existing Mission.',
        error: {
          code: 'MISSION_CONFIRMATION_REQUIRED',
          message: 'Confirm the Mission change before overwriting the existing Mission.',
        },
        subject_id: subjectId,
        confirmation_required: true,
        existing_mission: existingMission,
        proposed_mission: proposedMission,
        preview_markdown: renderMissionMarkdown(proposedMission),
      },
      409,
    )
  }

  const findSubtopic = (subtopicId: string): SubtopicNode | undefined => {
    for (const tree of Object.values(state.curriculum)) {
      for (const topic of tree.topics) {
        const found = topic.subtopics.find((s) => s.id === subtopicId)
        if (found) return found
      }
    }
    return undefined
  }

  const hasCycle = (subjectId: string): boolean => {
    const tree = state.curriculum[subjectId]
    if (!tree) return false
    const edges = new Map<string, string[]>()
    for (const t of tree.topics) {
      for (const s of t.subtopics) {
        edges.set(s.id, s.prerequisites)
      }
    }
    const visiting = new Set<string>()
    const visited = new Set<string>()
    const dfs = (node: string): boolean => {
      if (visiting.has(node)) return true
      if (visited.has(node)) return false
      visiting.add(node)
      for (const dep of edges.get(node) ?? []) {
        if (dfs(dep)) return true
      }
      visiting.delete(node)
      visited.add(node)
      return false
    }
    for (const node of edges.keys()) {
      if (dfs(node)) return true
    }
    return false
  }

  const fetchMock = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const urlStr = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
    const parsedUrl = new URL(urlStr, 'http://localhost')
    const method = (init?.method || 'GET').toUpperCase()
    const path = parsedUrl.pathname
    let body: unknown = undefined
    if (typeof init?.body === 'string' && init.body) {
      body = JSON.parse(init.body) as unknown
    }
    calls.push({ method, url: `${path}${parsedUrl.search}`, body })
    const now = '2026-12-21T13:00:00Z'

    // Health
    if (method === 'GET' && path === '/api/health') {
      return jsonResponse(state.health)
    }

    // Diagnostics settings
    if (path === '/api/settings/diagnostics') {
      if (method === 'GET') return jsonResponse(state.diagnostics)
      if (method === 'PUT' || method === 'PATCH') {
        const patch = (body ?? {}) as Partial<DiagnosticsSettings>
        state.diagnostics = {
          debug_mode:
            typeof patch.debug_mode === 'boolean'
              ? patch.debug_mode
              : state.diagnostics.debug_mode,
          prompt_capture_enabled:
            typeof patch.prompt_capture_enabled === 'boolean'
              ? patch.prompt_capture_enabled
              : state.diagnostics.prompt_capture_enabled,
          updated_at: now,
        }
        return jsonResponse(state.diagnostics)
      }
    }

    // Subjects
    if (method === 'GET' && path === '/api/subjects') {
      return jsonResponse(state.subjects)
    }
    if (method === 'POST' && path === '/api/subjects') {
      const payload = body as {
        id: string
        title: string
        description?: string
        order_index?: number
        goal?: SubjectResponse['goal']
        cadence?: SubjectResponse['cadence']
        milestones?: SubjectResponse['milestones']
      }
      if (state.subjects.some((s) => s.id === payload.id)) {
        return jsonResponse({ detail: `Subject '${payload.id}' already exists` }, 409)
      }
      const created: SubjectResponse = {
        id: payload.id,
        title: payload.title,
        description: payload.description ?? '',
        order_index: payload.order_index ?? state.subjects.length,
        goal: normalizeMissionGoal(
          payload.goal ?? {
            why: '',
            purpose: '',
            success_looks_like: [],
            constraints: [],
            out_of_scope: [],
            urgency: 'medium',
            target_depth: 'practical',
            target_date: null,
            coaching_profile: '',
          },
        ),
        cadence: payload.cadence ?? {
          frequency: 'weekly',
          target_session_minutes: 30,
          days_between_nudges: 7,
          preferred_days: [],
        },
        milestones: payload.milestones ?? [],
        stats: {
          topic_count: 0,
          subtopic_count: 0,
          notes_count: 0,
          due_flashcard_count: 0,
          average_mastery: 0,
          has_active_session: false,
          latest_activity_at: null,
        },
        mission_markdown: renderMissionMarkdown(
          normalizeMissionGoal(payload.goal ?? { why: '', success_looks_like: [] }),
        ),
        created_at: now,
        updated_at: now,
      }
      state.subjects.push(created)
      state.curriculum[created.id] = { subject_id: created.id, topics: [] }
      state.notes[created.id] = []
      state.glossaries[created.id] = {
        subject_id: created.id,
        schema_version: 1,
        updated_at: now,
        terms: [],
      }
      state.sources[created.id] = []
      state.resources[created.id] = []
      state.resourceGaps[created.id] = []
      state.learningRecords[created.id] = []
      state.learningRecordDetails[created.id] = {}
      return jsonResponse(created, 201)
    }
    if (method === 'POST' && path === '/api/subjects/import') {
      const payload = body as { subject: { id: string; title: string } }
      if (state.subjects.some((s) => s.id === payload.subject.id)) {
        return jsonResponse({ detail: `Subject '${payload.subject.id}' already exists` }, 409)
      }
      const created: SubjectResponse = {
        id: payload.subject.id,
        title: payload.subject.title,
        description: '',
        order_index: state.subjects.length,
        goal: {
          why: '',
          purpose: '',
          success_looks_like: [],
          constraints: [],
          out_of_scope: [],
          urgency: 'medium',
          target_depth: 'practical',
          target_date: null,
          coaching_profile: '',
        },
        cadence: {
          frequency: 'weekly',
          target_session_minutes: 30,
          days_between_nudges: 7,
          preferred_days: [],
        },
        milestones: [],
        stats: {
          topic_count: 0,
          subtopic_count: 0,
          notes_count: 0,
          due_flashcard_count: 0,
          average_mastery: 0,
          has_active_session: false,
          latest_activity_at: null,
        },
        mission_markdown: renderMissionMarkdown({ why: '', success_looks_like: [] }),
        created_at: now,
        updated_at: now,
      }
      state.subjects.push(created)
      state.curriculum[created.id] = { subject_id: created.id, topics: [] }
      state.notes[created.id] = []
      state.glossaries[created.id] = {
        subject_id: created.id,
        schema_version: 1,
        updated_at: now,
        terms: [],
      }
      state.sources[created.id] = []
      state.resources[created.id] = []
      state.resourceGaps[created.id] = []
      state.learningRecords[created.id] = []
      state.learningRecordDetails[created.id] = {}
      return jsonResponse(created, 201)
    }

    const missionMatch = path.match(/^\/api\/subjects\/([^/]+)\/mission$/)
    if (missionMatch) {
      const subjectId = decodeURIComponent(missionMatch[1])
      const idx = state.subjects.findIndex((s) => s.id === subjectId)
      if (idx === -1) {
        return jsonResponse(
          {
            detail: `Subject '${subjectId}' not found`,
            error: { code: 'SUBJECT_NOT_FOUND', message: 'Not found' },
          },
          404,
        )
      }
      const current = state.subjects[idx]
      if (method === 'GET') {
        const mission = normalizeMissionGoal(current.goal)
        if (parsedUrl.searchParams.get('format') === 'markdown') {
          return new Response(renderMissionMarkdown(mission), {
            status: 200,
            headers: { 'Content-Type': 'text/markdown' },
          })
        }
        return jsonResponse({
          subject_id: subjectId,
          mission,
          goal: mission,
          markdown: renderMissionMarkdown(mission),
          mission_markdown: renderMissionMarkdown(mission),
          updated_at: current.updated_at,
        })
      }
      if (method === 'PATCH' || method === 'PUT') {
        const incoming = (body ?? {}) as Record<string, any>
        const missionInput =
          incoming.mission && typeof incoming.mission === 'object'
            ? (incoming.mission as Record<string, any>)
            : incoming
        const merged = normalizeMissionGoal({ ...current.goal, ...missionInput })
        const confirmed = Boolean(
          incoming.confirm || incoming.confirm_mission_change || incoming.confirmed,
        )
        if (missionChanged(current.goal, merged) && !confirmed) {
          return missionConflict(subjectId, current.goal, merged)
        }
        const updated = {
          ...current,
          goal: merged,
          mission_markdown: renderMissionMarkdown(merged),
          updated_at: now,
        }
        state.subjects[idx] = updated
        return jsonResponse({
          subject_id: subjectId,
          mission: merged,
          goal: merged,
          markdown: updated.mission_markdown,
          mission_markdown: updated.mission_markdown,
          updated_at: updated.updated_at,
        })
      }
    }

    const subjectMatch = path.match(/^\/api\/subjects\/([^/]+)$/)
    if (subjectMatch) {
      const subjectId = decodeURIComponent(subjectMatch[1])
      const idx = state.subjects.findIndex((s) => s.id === subjectId)
      if (idx === -1) return jsonResponse({ detail: `Subject '${subjectId}' not found` }, 404)
      if (method === 'GET') return jsonResponse(state.subjects[idx])
      if (method === 'PATCH') {
        const patch = body as Partial<SubjectResponse> & {
          confirm?: boolean
          confirm_mission_change?: boolean
        }
        const current = state.subjects[idx]
        let nextGoal = current.goal
        if (patch.goal) {
          nextGoal = normalizeMissionGoal({ ...current.goal, ...patch.goal })
          const confirmed = Boolean(patch.confirm || patch.confirm_mission_change)
          const currentNormalized = normalizeMissionGoal(current.goal)
          const existingDefined =
            Boolean(currentNormalized.why) || currentNormalized.success_looks_like.length > 0
          if (existingDefined && missionChanged(current.goal, nextGoal) && !confirmed) {
            return missionConflict(subjectId, current.goal, nextGoal)
          }
        }
        const { confirm: _confirm, confirm_mission_change: _confirmMission, ...visiblePatch } = patch
        state.subjects[idx] = {
          ...current,
          ...visiblePatch,
          goal: nextGoal,
          mission_markdown: renderMissionMarkdown(nextGoal),
          updated_at: now,
        }
        return jsonResponse(state.subjects[idx])
      }
      if (method === 'DELETE') {
        state.subjects.splice(idx, 1)
        return jsonResponse(null, 204)
      }
    }

    // Curriculum
    const currMatch = path.match(/^\/api\/subjects\/([^/]+)\/curriculum$/)
    if (method === 'GET' && currMatch) {
      const subjectId = decodeURIComponent(currMatch[1])
      const tree = state.curriculum[subjectId]
      if (!tree) return jsonResponse({ detail: `Subject '${subjectId}' not found` }, 404)
      return jsonResponse(tree)
    }

    if (method === 'POST' && path === '/api/curriculum/topics') {
      const payload = body as { id: string; subject_id: string; title: string; description?: string; order_index?: number }
      const tree = state.curriculum[payload.subject_id]
      if (!tree) return jsonResponse({ detail: `Subject '${payload.subject_id}' not found` }, 404)
      const topic: TopicNode = {
        id: payload.id,
        subject_id: payload.subject_id,
        title: payload.title,
        description: payload.description ?? '',
        order_index: payload.order_index ?? tree.topics.length,
        subtopics: [],
      }
      tree.topics.push(topic)
      recomputeStats(payload.subject_id)
      return jsonResponse(topic, 201)
    }

    const topicMatch = path.match(/^\/api\/curriculum\/topics\/([^/]+)$/)
    if (topicMatch) {
      const topicId = decodeURIComponent(topicMatch[1])
      for (const [sid, tree] of Object.entries(state.curriculum)) {
        const idx = tree.topics.findIndex((t) => t.id === topicId)
        if (idx !== -1) {
          if (method === 'PATCH') {
            tree.topics[idx] = { ...tree.topics[idx], ...(body as Partial<TopicNode>) }
            return jsonResponse(tree.topics[idx])
          }
          if (method === 'DELETE') {
            tree.topics.splice(idx, 1)
            recomputeStats(sid)
            return jsonResponse(null, 204)
          }
        }
      }
      return jsonResponse({ detail: `Topic '${topicId}' not found` }, 404)
    }

    if (method === 'POST' && path === '/api/curriculum/subtopics') {
      const payload = body as {
        id: string
        subject_id: string
        topic_id: string
        title: string
        description?: string
        order_index?: number
        tier?: string
      }
      const tree = state.curriculum[payload.subject_id]
      const topic = tree?.topics.find((t) => t.id === payload.topic_id)
      if (!topic) return jsonResponse({ detail: 'Topic not found in subject' }, 400)
      const node: SubtopicNode = {
        id: payload.id,
        subject_id: payload.subject_id,
        topic_id: payload.topic_id,
        title: payload.title,
        description: payload.description ?? '',
        order_index: payload.order_index ?? topic.subtopics.length,
        tier: payload.tier ?? 'core',
        outcomes: {},
        source_ids: [],
        prerequisites: [],
        mastery: 0,
        confidence: 0,
        assessments: 0,
        last_assessed_at: null,
        next_review_at: null,
        archived: false,
        milestone_thresholds: {},
        has_note: false,
        flashcard_count: 0,
      }
      topic.subtopics.push(node)
      recomputeStats(payload.subject_id)
      return jsonResponse(node, 201)
    }

    const prereqMatch = path.match(/^\/api\/curriculum\/subtopics\/([^/]+)\/prerequisites$/)
    if (method === 'PUT' && prereqMatch) {
      const subId = decodeURIComponent(prereqMatch[1])
      const sub = findSubtopic(subId)
      if (!sub) return jsonResponse({ detail: `Subtopic '${subId}' not found` }, 404)
      const payload = body as { prerequisite_ids: string[] }
      const prev = [...sub.prerequisites]
      if (payload.prerequisite_ids.includes(subId)) {
        return jsonResponse({ detail: `Prerequisite cycle detected involving '${subId}'` }, 400)
      }
      sub.prerequisites = payload.prerequisite_ids
      if (hasCycle(sub.subject_id)) {
        sub.prerequisites = prev
        return jsonResponse(
          { detail: `Prerequisite cycle detected involving '${subId}'` },
          400,
        )
      }
      return jsonResponse(sub)
    }

    const subMatch = path.match(/^\/api\/curriculum\/subtopics\/([^/]+)$/)
    if (subMatch) {
      const subId = decodeURIComponent(subMatch[1])
      for (const [sid, tree] of Object.entries(state.curriculum)) {
        for (const topic of tree.topics) {
          const idx = topic.subtopics.findIndex((s) => s.id === subId)
          if (idx !== -1) {
            if (method === 'PATCH') {
              topic.subtopics[idx] = { ...topic.subtopics[idx], ...(body as Partial<SubtopicNode>) }
              return jsonResponse(topic.subtopics[idx])
            }
            if (method === 'DELETE') {
              topic.subtopics.splice(idx, 1)
              recomputeStats(sid)
              return jsonResponse(null, 204)
            }
          }
        }
      }
      return jsonResponse({ detail: `Subtopic '${subId}' not found` }, 404)
    }

    // Learning Records
    const learningRecordsListMatch = path.match(
      /^\/api\/subjects\/([^/]+)\/learning-records$/,
    )
    if (method === 'GET' && learningRecordsListMatch) {
      const subjectId = decodeURIComponent(learningRecordsListMatch[1])
      const subtopicId = parsedUrl.searchParams.get('subtopic_id')
      const outcomeId = parsedUrl.searchParams.get('outcome_id')
      return jsonResponse(
        [...(state.learningRecords[subjectId] ?? [])]
          .filter((record) => !subtopicId || record.subtopic_ids.includes(subtopicId))
          .filter((record) => !outcomeId || record.outcome_ids.includes(outcomeId))
          .sort((a, b) => a.number - b.number),
      )
    }
    const learningRecordItemMatch = path.match(
      /^\/api\/subjects\/([^/]+)\/learning-records\/([^/]+)$/,
    )
    if (method === 'GET' && learningRecordItemMatch) {
      const subjectId = decodeURIComponent(learningRecordItemMatch[1])
      const recordId = decodeURIComponent(learningRecordItemMatch[2])
      const list = state.learningRecords[subjectId] ?? []
      const record = list.find((item) => item.id === recordId)
      if (!record) return jsonResponse({ detail: 'Learning Record not found' }, 404)
      const detail =
        state.learningRecordDetails[subjectId]?.[recordId] ?? learningRecordDetail(record)
      return jsonResponse(detail)
    }

    // Assessment evidence
    const evidenceMatch = path.match(/^\/api\/subjects\/([^/]+)\/evidence$/)
    if (method === 'GET' && evidenceMatch) {
      const subjectId = decodeURIComponent(evidenceMatch[1])
      if (subjectId !== 'algorithms-lab') return jsonResponse([])
      const evidence: AssessmentEvidenceRecord[] = [
        {
          evidence_id: 'ev-bfs-1',
          subject_id: subjectId,
          subtopic_id: 'algo-bfs',
          position: 0,
          session_id: 'sess-algo-1',
          timestamp: now,
          score: 4,
          kind: 'application',
          context: 'formative',
          concept: 'BFS queue order',
          concepts: ['BFS queue order'],
          independence: 'independent',
          unseen_scenario: false,
          follow_up: 'handled',
          hints: 0,
          answer_summary: 'Traced queue invariant.',
          delayed: false,
          retention_credit: false,
          prepared_eligible: false,
        },
        {
          evidence_id: 'ev-bfs-2',
          subject_id: subjectId,
          subtopic_id: 'algo-bfs',
          position: 1,
          session_id: 'sess-algo-1',
          timestamp: now,
          score: 4,
          kind: 'application',
          context: 'formative',
          concept: 'BFS path reconstruction',
          concepts: ['BFS path reconstruction'],
          independence: 'independent',
          unseen_scenario: false,
          follow_up: 'handled',
          hints: 0,
          answer_summary: 'Reconstructed shortest path with parent pointers.',
          delayed: false,
          retention_credit: false,
          prepared_eligible: false,
        },
        {
          evidence_id: 'ev-dijkstra-1',
          subject_id: subjectId,
          subtopic_id: 'algo-dijkstra',
          position: 0,
          session_id: 'sess-algo-1',
          timestamp: now,
          score: 3,
          kind: 'application',
          context: 'interview',
          concept: 'Dijkstra edge assumptions',
          concepts: ['Dijkstra edge assumptions'],
          independence: 'independent',
          unseen_scenario: true,
          follow_up: 'handled',
          hints: 0,
          answer_summary: 'Identified negative-weight limitation.',
          delayed: false,
          retention_credit: false,
          prepared_eligible: false,
        },
      ]
      return jsonResponse(evidence)
    }

    // Notes
    const notesListMatch = path.match(/^\/api\/subjects\/([^/]+)\/notes$/)
    if (method === 'GET' && notesListMatch) {
      const subjectId = decodeURIComponent(notesListMatch[1])
      return jsonResponse(state.notes[subjectId] ?? [])
    }

    const noteItemMatch = path.match(/^\/api\/subjects\/([^/]+)\/notes\/([^/]+)$/)
    if (noteItemMatch) {
      const subjectId = decodeURIComponent(noteItemMatch[1])
      const subId = decodeURIComponent(noteItemMatch[2])
      const list = (state.notes[subjectId] ??= [])
      const idx = list.findIndex((n) => n.subtopic_id === subId)
      if (method === 'GET') {
        if (idx === -1) return jsonResponse({ detail: 'Note not found' }, 404)
        return jsonResponse(list[idx])
      }
      if (method === 'PUT') {
        const payload = body as { title: string; content_markdown: string }
        const note: NoteResponse = {
          id: idx === -1 ? `note-${subId}` : list[idx].id,
          subject_id: subjectId,
          subtopic_id: subId,
          title: payload.title,
          content_markdown: payload.content_markdown,
          source_path: null,
          created_at: idx === -1 ? now : list[idx].created_at,
          updated_at: now,
        }
        if (idx === -1) list.push(note)
        else list[idx] = note
        const sub = findSubtopic(subId)
        if (sub) sub.has_note = true
        recomputeStats(subjectId)
        return jsonResponse(note)
      }
      if (method === 'DELETE') {
        if (idx === -1) return jsonResponse({ detail: 'Note not found' }, 404)
        list.splice(idx, 1)
        const sub = findSubtopic(subId)
        if (sub) sub.has_note = false
        recomputeStats(subjectId)
        return jsonResponse(null, 204)
      }
    }

    // Flashcards
    if (method === 'GET' && path === '/api/flashcards') {
      const sid = parsedUrl.searchParams.get('subject_id')
      const subId = parsedUrl.searchParams.get('subtopic_id')
      const dueOnly = parsedUrl.searchParams.get('due_only') === 'true'
      const nowMs = Date.now()
      const filtered = state.flashcards.filter((c) => {
        if (c.archived) return false
        if (sid && c.subject_id !== sid) return false
        if (subId && c.subtopic_id !== subId) return false
        if (dueOnly && c.due_at && new Date(c.due_at).getTime() > nowMs) return false
        return true
      })
      return jsonResponse(filtered)
    }
    if (method === 'POST' && path === '/api/flashcards') {
      const payload = body as { subject_id: string; subtopic_id?: string | null; front: string; back: string }
      const card: FlashcardResponse = {
        id: `card-new-${nextCardSeq++}`,
        subject_id: payload.subject_id,
        subtopic_id: payload.subtopic_id ?? null,
        front: payload.front,
        back: payload.back,
        interval_days: 1,
        streak: 0,
        due_at: null,
        last_score: null,
        last_reviewed_at: null,
        archived: false,
        created_at: now,
        updated_at: now,
      }
      state.flashcards.push(card)
      recomputeStats(payload.subject_id)
      return jsonResponse(card, 201)
    }
    const cardReviewMatch = path.match(/^\/api\/flashcards\/([^/]+)\/review$/)
    if (method === 'POST' && cardReviewMatch) {
      const cardId = decodeURIComponent(cardReviewMatch[1])
      const card = state.flashcards.find((c) => c.id === cardId)
      if (!card) return jsonResponse({ detail: 'Flashcard not found' }, 404)
      const { score } = body as { score: number }
      const prevStreak = card.streak
      const prevInterval = card.interval_days
      const prevDue = card.due_at
      const newStreak = score >= 3 ? prevStreak + 1 : 0
      const newInterval = score >= 3 ? Math.max(1, prevInterval * 2 + 1) : 1
      const newDue = '2026-12-28T13:00:00Z'
      card.streak = newStreak
      card.interval_days = newInterval
      card.due_at = newDue
      card.last_score = score
      card.last_reviewed_at = now
      card.updated_at = now
      recomputeStats(card.subject_id)
      return jsonResponse({
        card,
        delta: {
          score,
          previous_streak: prevStreak,
          new_streak: newStreak,
          previous_interval_days: prevInterval,
          new_interval_days: newInterval,
          previous_due_at: prevDue,
          new_due_at: newDue,
        },
      })
    }
    const cardMatch = path.match(/^\/api\/flashcards\/([^/]+)$/)
    if (cardMatch) {
      const cardId = decodeURIComponent(cardMatch[1])
      const idx = state.flashcards.findIndex((c) => c.id === cardId)
      if (idx === -1) return jsonResponse({ detail: 'Flashcard not found' }, 404)
      if (method === 'PATCH') {
        state.flashcards[idx] = { ...state.flashcards[idx], ...(body as Partial<FlashcardResponse>), updated_at: now }
        return jsonResponse(state.flashcards[idx])
      }
      if (method === 'DELETE') {
        const sid = state.flashcards[idx].subject_id
        state.flashcards.splice(idx, 1)
        recomputeStats(sid)
        return jsonResponse(null, 204)
      }
    }

    // Glossary
    const glossaryMatch = path.match(/^\/api\/subjects\/([^/]+)\/glossary$/)
    if (method === 'GET' && glossaryMatch) {
      const subjectId = decodeURIComponent(glossaryMatch[1])
      return jsonResponse(
        state.glossaries[subjectId] ?? {
          subject_id: subjectId,
          schema_version: 1,
          updated_at: null,
          terms: [],
        },
      )
    }
    const glossaryCreateMatch = path.match(/^\/api\/subjects\/([^/]+)\/glossary\/terms$/)
    if (method === 'POST' && glossaryCreateMatch) {
      const subjectId = decodeURIComponent(glossaryCreateMatch[1])
      const payload = body as {
        term: string
        definition: string
        tier?: string
        cluster?: string | null
        ambiguity_note?: string | null
        aliases?: string[]
        avoid?: Array<{ term: string; why: string }>
        source_ids?: string[]
        used_in?: string[]
        introduced_subtopic_id?: string | null
        card_id?: string | null
      }
      const validSubs = new Set(
        (state.curriculum[subjectId]?.topics ?? []).flatMap((t) => t.subtopics.map((s) => s.id)),
      )
      for (const sid of payload.used_in ?? []) {
        if (!validSubs.has(sid)) {
          return jsonResponse(
            { detail: `Subtopic '${sid}' not found in subject '${subjectId}'` },
            400,
          )
        }
      }
      const glossary = (state.glossaries[subjectId] ??= {
        subject_id: subjectId,
        schema_version: 1,
        updated_at: now,
        terms: [],
      })
      const created = {
        id: nextTermId++,
        subject_id: subjectId,
        term_key: payload.term.toLowerCase().replace(/[^a-z0-9]+/g, '_'),
        term: payload.term,
        definition: payload.definition,
        tier: payload.tier ?? 'must-know',
        cluster: payload.cluster ?? null,
        ambiguity_note: payload.ambiguity_note ?? null,
        card_id: payload.card_id ?? null,
        introduced_subtopic_id: payload.introduced_subtopic_id ?? null,
        introduced_session_id: null,
        introduced_timestamp: null,
        archived: false,
        aliases: payload.aliases ?? [],
        avoid: payload.avoid ?? [],
        source_ids: payload.source_ids ?? [],
        used_in: payload.used_in ?? [],
        created_at: now,
        updated_at: now,
      }
      glossary.terms.push(created)
      return jsonResponse(created, 201)
    }
    const glossaryItemMatch = path.match(/^\/api\/subjects\/([^/]+)\/glossary\/terms\/(\d+)$/)
    if (glossaryItemMatch) {
      const subjectId = decodeURIComponent(glossaryItemMatch[1])
      const termId = Number(glossaryItemMatch[2])
      const glossary = state.glossaries[subjectId]
      const idx = glossary?.terms.findIndex((t) => t.id === termId) ?? -1
      if (!glossary || idx === -1) return jsonResponse({ detail: 'Term not found' }, 404)
      if (method === 'PATCH') {
        glossary.terms[idx] = { ...glossary.terms[idx], ...(body as Record<string, unknown>), updated_at: now }
        return jsonResponse(glossary.terms[idx])
      }
      if (method === 'DELETE') {
        glossary.terms.splice(idx, 1)
        return jsonResponse(null, 204)
      }
    }

    // Sources
    const sourcesListMatch = path.match(/^\/api\/subjects\/([^/]+)\/sources$/)
    if (sourcesListMatch) {
      const subjectId = decodeURIComponent(sourcesListMatch[1])
      const list = (state.sources[subjectId] ??= [])
      if (method === 'GET') return jsonResponse(list)
      if (method === 'POST') {
        const payload = body as Partial<SourceResponse> & { id: string; attach_existing?: boolean }
        const created: SourceResponse = {
          id: payload.id,
          authority_type: payload.authority_type ?? 'reference',
          evidence_quality: payload.evidence_quality ?? 'reference',
          status: payload.status ?? 'active',
          title: payload.title ?? '',
          url: payload.url ?? null,
          local_path: payload.local_path ?? null,
          accessed_at: payload.accessed_at ?? null,
          reviewed_at: payload.reviewed_at ?? null,
          review_by: payload.review_by ?? null,
          implementation: payload.implementation ?? null,
          license_name: payload.license_name ?? null,
          legacy: false,
          apis: payload.apis ?? [],
          capabilities: payload.capabilities ?? [],
          topics: payload.topics ?? [],
          subject_ids: [subjectId],
          created_at: now,
          updated_at: now,
        }
        list.push(created)
        return jsonResponse(created, 201)
      }
    }
    const sourceItemMatch = path.match(/^\/api\/subjects\/([^/]+)\/sources\/([^/]+)$/)
    if (sourceItemMatch) {
      const subjectId = decodeURIComponent(sourceItemMatch[1])
      const sourceId = decodeURIComponent(sourceItemMatch[2])
      const list = state.sources[subjectId] ?? []
      const idx = list.findIndex((s) => s.id === sourceId)
      if (idx === -1) return jsonResponse({ detail: 'Source not found' }, 404)
      if (method === 'PATCH') {
        const updateShared = parsedUrl.searchParams.get('update_shared') === 'true'
        if (list[idx].subject_ids.length > 1 && !updateShared) {
          return jsonResponse(
            { detail: `Source '${sourceId}' is shared; pass ?update_shared=true` },
            409,
          )
        }
        list[idx] = { ...list[idx], ...(body as Partial<SourceResponse>), updated_at: now }
        return jsonResponse(list[idx])
      }
      if (method === 'DELETE') {
        list.splice(idx, 1)
        return jsonResponse(null, 204)
      }
    }

    // Resources
    const resourcesListMatch = path.match(/^\/api\/subjects\/([^/]+)\/resources$/)
    if (resourcesListMatch) {
      const subjectId = decodeURIComponent(resourcesListMatch[1])
      const list = (state.resources[subjectId] ??= [])
      if (method === 'GET') {
        const includeArchived = parsedUrl.searchParams.get('include_archived') === 'true'
        return jsonResponse(
          [...list]
            .filter((resource) => includeArchived || !resource.archived)
            .sort((a, b) => a.order_index - b.order_index),
        )
      }
      if (method === 'POST') {
        const payload = body as {
          source_id: string
          kind?: string
          annotation?: string
          when_to_use?: string | null
          community_opt_out_note?: string | null
        }
        const sourceExists = (state.sources[subjectId] ?? []).some(
          (source) => source.id === payload.source_id,
        )
        if (!sourceExists) {
          return jsonResponse(
            { detail: `Source '${payload.source_id}' is not linked to subject '${subjectId}'` },
            400,
          )
        }
        if (!payload.annotation?.trim()) {
          return jsonResponse({ detail: 'Annotation is required' }, 422)
        }
        if (payload.kind !== 'knowledge' && payload.kind !== 'wisdom') {
          return jsonResponse({ detail: 'Kind must be knowledge or wisdom' }, 422)
        }
        const note = (payload.community_opt_out_note ?? '').trim() || null
        if (payload.kind !== 'wisdom' && note) {
          return jsonResponse(
            { detail: 'Community opt-out note is only allowed for wisdom resources.' },
            422,
          )
        }
        if (list.some((resource) => resource.source_id === payload.source_id)) {
          return jsonResponse(
            {
              detail: `Resource for source '${payload.source_id}' already exists in subject '${subjectId}'`,
            },
            409,
          )
        }
        const created: ResourceResponse = {
          id: `res-new-${nextResourceSeq++}`,
          subject_id: subjectId,
          source_id: payload.source_id,
          kind: payload.kind,
          annotation: payload.annotation.trim(),
          when_to_use: payload.when_to_use ?? null,
          community_opt_out_note: payload.kind === 'wisdom' ? note : null,
          read_excerpt: null,
          read_excerpt_fetched_at: null,
          read_excerpt_checksum: null,
          order_index: list.length,
          archived: false,
          created_at: now,
          updated_at: now,
        }
        list.push(created)
        return jsonResponse(created, 201)
      }
    }
    const resourceReadMatch = path.match(
      /^\/api\/subjects\/([^/]+)\/resources\/([^/]+)\/read$/,
    )
    if (method === 'POST' && resourceReadMatch) {
      const subjectId = decodeURIComponent(resourceReadMatch[1])
      const resourceId = decodeURIComponent(resourceReadMatch[2])
      const list = state.resources[subjectId] ?? []
      const idx = list.findIndex((resource) => resource.id === resourceId)
      if (idx === -1) return jsonResponse({ detail: 'Resource not found' }, 404)
      const source = (state.sources[subjectId] ?? []).find(
        (item) => item.id === list[idx].source_id,
      )
      if (!source?.url && !source?.local_path) {
        return jsonResponse({ detail: 'Source has no readable location' }, 422)
      }
      list[idx] = {
        ...list[idx],
        read_excerpt: `Verified excerpt for ${source.title || source.id}.`,
        read_excerpt_fetched_at: now,
        read_excerpt_checksum: 'b'.repeat(64),
        updated_at: now,
      }
      return jsonResponse(list[idx])
    }
    const resourceItemMatch = path.match(/^\/api\/subjects\/([^/]+)\/resources\/([^/]+)$/)
    if (resourceItemMatch) {
      const subjectId = decodeURIComponent(resourceItemMatch[1])
      const resourceId = decodeURIComponent(resourceItemMatch[2])
      const list = state.resources[subjectId] ?? []
      const idx = list.findIndex((resource) => resource.id === resourceId)
      if (idx === -1) return jsonResponse({ detail: 'Resource not found' }, 404)
      if (method === 'GET') return jsonResponse(list[idx])
      if (method === 'PATCH') {
        const patch = (body ?? {}) as Partial<ResourceResponse>
        const sourceChanged =
          typeof patch.source_id === 'string' && patch.source_id !== list[idx].source_id
        if (sourceChanged && !(state.sources[subjectId] ?? []).some((s) => s.id === patch.source_id)) {
          return jsonResponse({ detail: 'Source not linked to subject' }, 400)
        }
        const nextKind = patch.kind ?? list[idx].kind
        if (nextKind !== 'knowledge' && nextKind !== 'wisdom') {
          return jsonResponse({ detail: 'Kind must be knowledge or wisdom' }, 422)
        }
        const noteProvided = 'community_opt_out_note' in patch
        const providedNote =
          typeof patch.community_opt_out_note === 'string'
            ? patch.community_opt_out_note.trim() || null
            : (patch.community_opt_out_note ?? null)
        if (nextKind !== 'wisdom' && noteProvided && providedNote) {
          return jsonResponse(
            { detail: 'Community opt-out note is only allowed for wisdom resources.' },
            422,
          )
        }
        const nextNote =
          nextKind === 'wisdom'
            ? noteProvided
              ? providedNote
              : list[idx].community_opt_out_note
            : null
        list[idx] = {
          ...list[idx],
          ...patch,
          kind: nextKind,
          community_opt_out_note: nextNote,
          ...(sourceChanged
            ? {
                read_excerpt: null,
                read_excerpt_fetched_at: null,
                read_excerpt_checksum: null,
              }
            : {}),
          updated_at: now,
        }
        return jsonResponse(list[idx])
      }
      if (method === 'DELETE') {
        list.splice(idx, 1)
        for (const gap of state.resourceGaps[subjectId] ?? []) {
          if (gap.resolving_resource_id === resourceId) {
            gap.resolving_resource_id = null
          }
        }
        return jsonResponse(null, 204)
      }
    }

    // Resource gaps
    const gapsListMatch = path.match(/^\/api\/subjects\/([^/]+)\/resource-gaps$/)
    if (gapsListMatch) {
      const subjectId = decodeURIComponent(gapsListMatch[1])
      const list = (state.resourceGaps[subjectId] ??= [])
      if (method === 'GET') return jsonResponse([...list].sort((a, b) => a.order_index - b.order_index))
      if (method === 'POST') {
        const payload = body as {
          title?: string
          description?: string
          status?: 'open' | 'covered'
          resolving_resource_id?: string | null
        }
        const status = payload.status ?? 'open'
        if (!payload.title?.trim()) return jsonResponse({ detail: 'Gap title is required' }, 422)
        if (status === 'open' && payload.resolving_resource_id) {
          return jsonResponse({ detail: 'Open gaps cannot have a resolving resource' }, 422)
        }
        if (
          status === 'covered' &&
          payload.resolving_resource_id &&
          !(state.resources[subjectId] ?? []).some((r) => r.id === payload.resolving_resource_id)
        ) {
          return jsonResponse({ detail: 'Resolving resource not found in subject' }, 400)
        }
        const created: ResourceGapResponse = {
          id: `gap-new-${nextGapSeq++}`,
          subject_id: subjectId,
          title: payload.title.trim(),
          description: (payload.description ?? '').trim(),
          status,
          resolving_resource_id:
            status === 'covered' ? (payload.resolving_resource_id ?? null) : null,
          order_index: list.length,
          created_at: now,
          updated_at: now,
        }
        list.push(created)
        return jsonResponse(created, 201)
      }
    }
    const gapItemMatch = path.match(/^\/api\/subjects\/([^/]+)\/resource-gaps\/([^/]+)$/)
    if (gapItemMatch) {
      const subjectId = decodeURIComponent(gapItemMatch[1])
      const gapId = decodeURIComponent(gapItemMatch[2])
      const list = state.resourceGaps[subjectId] ?? []
      const idx = list.findIndex((gap) => gap.id === gapId)
      if (idx === -1) return jsonResponse({ detail: 'Resource gap not found' }, 404)
      if (method === 'GET') return jsonResponse(list[idx])
      if (method === 'PATCH') {
        const patch = (body ?? {}) as Partial<ResourceGapResponse>
        const status = (patch.status ?? list[idx].status) as 'open' | 'covered'
        const resolver =
          'resolving_resource_id' in patch
            ? (patch.resolving_resource_id ?? null)
            : list[idx].resolving_resource_id
        if (status === 'open') {
          if ('resolving_resource_id' in patch && resolver) {
            return jsonResponse({ detail: 'Open gaps cannot have a resolving resource' }, 422)
          }
        } else if (
          resolver &&
          !(state.resources[subjectId] ?? []).some((r) => r.id === resolver)
        ) {
          return jsonResponse({ detail: 'Resolving resource not found in subject' }, 400)
        }
        list[idx] = {
          ...list[idx],
          ...patch,
          status,
          resolving_resource_id: status === 'open' ? null : resolver,
          updated_at: now,
        }
        return jsonResponse(list[idx])
      }
      if (method === 'DELETE') {
        list.splice(idx, 1)
        return jsonResponse(null, 204)
      }
    }

    // Providers & session turns (empty defaults for legacy workbench tests)
    if (method === 'GET' && path === '/api/providers') {
      return jsonResponse([])
    }
    const sessionTurnsMatch = path.match(/^\/api\/sessions\/([^/]+)\/turns$/)
    if (method === 'GET' && sessionTurnsMatch) {
      const sessionId = decodeURIComponent(sessionTurnsMatch[1])
      return jsonResponse({
        session_id: sessionId,
        thread_id: sessionId,
        turns: [],
        has_pending_interrupt: false,
        pending_interrupt: null,
      })
    }
    const openingPromptMatch = path.match(/^\/api\/sessions\/([^/]+)\/opening-prompt$/)
    if (method === 'GET' && openingPromptMatch) {
      const sessionId = decodeURIComponent(openingPromptMatch[1])
      return jsonResponse({
        session_id: sessionId,
        captured: false,
        captured_at: null,
        provider_id: null,
        model_id: null,
        messages: [],
        raw_text: '',
        sections: [],
      })
    }
    const sessionUsageMatch = path.match(/^\/api\/sessions\/([^/]+)\/usage$/)
    if (method === 'GET' && sessionUsageMatch) {
      const sessionId = decodeURIComponent(sessionUsageMatch[1])
      const empty = {
        call_count: 0,
        input_tokens: null,
        output_tokens: null,
        cached_input_tokens: null,
        total_tokens: null,
        input_complete: false,
        output_complete: false,
        cached_input_complete: false,
        total_complete: false,
        cache_read_percent: null,
      }
      return jsonResponse({
        session_id: sessionId,
        calls: [],
        groups: [],
        totals: empty,
        by_kind: { foreground: empty, background: empty },
      })
    }

    // Sessions
    if (method === 'GET' && path === '/api/sessions') {
      const sid = parsedUrl.searchParams.get('subject_id')
      const st = parsedUrl.searchParams.get('status')
      return jsonResponse(
        state.sessions.filter((s) => (!sid || s.subject_id === sid) && (!st || s.status === st)),
      )
    }
    if (method === 'POST' && path === '/api/sessions') {
      const payload = body as { subject_id: string; mode: string; targets?: string[] }
      const created: SessionResponse = {
        id: `sess-new-${nextSessionSeq++}`,
        subject_id: payload.subject_id,
        mode: payload.mode,
        targets: payload.targets ?? [],
        status: 'active',
        provider_id: null,
        model_id: null,
        thread_id: null,
        started_at: now,
        ended_at: null,
        closed_at: null,
        active_seconds: 0,
        wall_seconds: 0,
        summary: null,
        created_at: now,
        updated_at: now,
      }
      state.sessions.unshift(created)
      recomputeStats(payload.subject_id)
      return jsonResponse(created, 201)
    }
    const sessionActionMatch = path.match(/^\/api\/sessions\/([^/]+)\/(pause|resume|close)$/)
    if (method === 'POST' && sessionActionMatch) {
      const sessionId = decodeURIComponent(sessionActionMatch[1])
      const action = sessionActionMatch[2]
      const session = state.sessions.find((s) => s.id === sessionId)
      if (!session) return jsonResponse({ detail: 'Session not found' }, 404)
      if (action === 'pause') {
        if (session.status !== 'active') {
          return jsonResponse({ detail: `Cannot pause session in '${session.status}' status` }, 409)
        }
        session.status = 'paused'
      } else if (action === 'resume') {
        if (session.status !== 'paused') {
          return jsonResponse({ detail: `Cannot resume session in '${session.status}' status` }, 409)
        }
        session.status = 'active'
      } else if (action === 'close') {
        if (session.status === 'closed') {
          return jsonResponse({ detail: `Session '${sessionId}' is already closed` }, 409)
        }
        session.status = 'closed'
        session.closed_at = now
        session.ended_at = now
      }
      session.updated_at = now
      recomputeStats(session.subject_id)
      return jsonResponse(session)
    }

    return jsonResponse({ detail: `Unhandled mock route: ${method} ${path}` }, 404)
  }

  return { state, calls, fetchMock }
}
