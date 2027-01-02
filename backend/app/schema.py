"""Normalized multi-Subject SQLite schema for the Core Study Workbench."""

SCHEMA_VERSION = 19

SCHEMA_V19_SQL = """
ALTER TABLE recommendation_board ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
CREATE TABLE coach_board_receipts (
    operation_id TEXT PRIMARY KEY,
    request_digest TEXT NOT NULL,
    committed_revision INTEGER NOT NULL
);
"""

SCHEMA_V1_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS policy_config (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS subjects (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    order_index INTEGER NOT NULL DEFAULT 0,
    goal_json TEXT NOT NULL DEFAULT '{}',
    cadence_json TEXT NOT NULL DEFAULT '{}',
    milestones_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS topics (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    order_index INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS subtopics (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    order_index INTEGER NOT NULL DEFAULT 0,
    tier TEXT NOT NULL DEFAULT 'core',
    safe_practical INTEGER NOT NULL DEFAULT 0 CHECK (safe_practical IN (0, 1)),
    outcomes_json TEXT NOT NULL DEFAULT '{}',
    source_ids_json TEXT NOT NULL DEFAULT '[]',
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS subtopic_prerequisites (
    subtopic_id TEXT NOT NULL REFERENCES subtopics(id) ON DELETE CASCADE,
    prerequisite_id TEXT NOT NULL REFERENCES subtopics(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (subtopic_id, prerequisite_id),
    CHECK (subtopic_id <> prerequisite_id)
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    mode TEXT NOT NULL,
    targets_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'active',
    provider_id TEXT,
    model_id TEXT,
    thread_id TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    closed_at TEXT,
    active_seconds REAL NOT NULL DEFAULT 0,
    wall_seconds REAL NOT NULL DEFAULT 0,
    summary TEXT,
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS progress_subtopics (
    subtopic_id TEXT PRIMARY KEY REFERENCES subtopics(id) ON DELETE CASCADE,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    mastery REAL NOT NULL DEFAULT 0 CHECK (mastery >= 0 AND mastery <= 4),
    confidence REAL NOT NULL DEFAULT 0 CHECK (confidence >= 0 AND confidence <= 1),
    study_sessions INTEGER NOT NULL DEFAULT 0,
    assessments INTEGER NOT NULL DEFAULT 0,
    last_studied_at TEXT,
    last_assessed_at TEXT,
    last_score REAL,
    next_review_at TEXT,
    recall_streak INTEGER NOT NULL DEFAULT 0,
    lapses INTEGER NOT NULL DEFAULT 0,
    total_hints INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
    dimensions_json TEXT NOT NULL DEFAULT '{}',
    data_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assessment_evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    evidence_id TEXT NOT NULL UNIQUE,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    subtopic_id TEXT NOT NULL REFERENCES subtopics(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    timestamp TEXT NOT NULL,
    score REAL NOT NULL CHECK (score >= 0 AND score <= 4),
    kind TEXT NOT NULL,
    context TEXT NOT NULL CHECK (
        context IN ('diagnostic', 'formative', 'immediate_correction', 'interview', 'retention')
    ),
    concept TEXT,
    concepts_json TEXT NOT NULL DEFAULT '[]',
    teaching_session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    teaching_timestamp TEXT,
    teaching_source TEXT,
    independence TEXT,
    unseen_scenario INTEGER,
    follow_up TEXT,
    hints INTEGER NOT NULL DEFAULT 0,
    answer_summary TEXT,
    delayed INTEGER,
    retention_credit INTEGER,
    prepared_eligible INTEGER,
    legacy_mapped INTEGER NOT NULL DEFAULT 0,
    data_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE (subtopic_id, position)
);

CREATE TABLE IF NOT EXISTS milestones (
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    milestone TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    passed INTEGER NOT NULL DEFAULT 0 CHECK (passed IN (0, 1)),
    last_result TEXT,
    data_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (subject_id, milestone)
);

CREATE TABLE IF NOT EXISTS milestone_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id TEXT NOT NULL,
    milestone TEXT NOT NULL,
    position INTEGER NOT NULL,
    timestamp TEXT NOT NULL,
    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    score REAL,
    passed INTEGER NOT NULL DEFAULT 0 CHECK (passed IN (0, 1)),
    data_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (subject_id, milestone) REFERENCES milestones(subject_id, milestone) ON DELETE CASCADE,
    UNIQUE (subject_id, milestone, position)
);

CREATE TABLE IF NOT EXISTS misconceptions (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    subtopic_id TEXT NOT NULL REFERENCES subtopics(id) ON DELETE CASCADE,
    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    remediation TEXT,
    review_within_days INTEGER,
    review_due_at TEXT,
    resolved_at TEXT,
    resolution TEXT,
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notes (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    subtopic_id TEXT NOT NULL REFERENCES subtopics(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT '',
    content_markdown TEXT NOT NULL DEFAULT '',
    source_path TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (subject_id, subtopic_id)
);

CREATE TABLE IF NOT EXISTS flashcards (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    subtopic_id TEXT REFERENCES subtopics(id) ON DELETE SET NULL,
    front TEXT NOT NULL,
    back TEXT NOT NULL,
    interval_days INTEGER NOT NULL DEFAULT 1,
    streak INTEGER NOT NULL DEFAULT 0,
    due_at TEXT,
    last_score REAL,
    last_reviewed_at TEXT,
    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS glossaries (
    subject_id TEXT PRIMARY KEY REFERENCES subjects(id) ON DELETE CASCADE,
    schema_version INTEGER NOT NULL DEFAULT 1,
    data_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS glossary_terms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id TEXT NOT NULL REFERENCES glossaries(subject_id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    term_key TEXT NOT NULL,
    term TEXT NOT NULL,
    definition TEXT NOT NULL,
    tier TEXT NOT NULL DEFAULT 'must-know',
    card_id TEXT REFERENCES flashcards(id) ON DELETE SET NULL,
    introduced_subtopic_id TEXT REFERENCES subtopics(id) ON DELETE SET NULL,
    introduced_session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    introduced_timestamp TEXT,
    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (subject_id, term_key),
    UNIQUE (subject_id, position)
);

CREATE TABLE IF NOT EXISTS glossary_aliases (
    term_id INTEGER NOT NULL REFERENCES glossary_terms(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    alias TEXT NOT NULL,
    PRIMARY KEY (term_id, position)
);

CREATE TABLE IF NOT EXISTS glossary_avoid (
    term_id INTEGER NOT NULL REFERENCES glossary_terms(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    term TEXT NOT NULL,
    why TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (term_id, position)
);

CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    authority_type TEXT NOT NULL,
    evidence_quality TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    title TEXT NOT NULL DEFAULT '',
    url TEXT,
    accessed_at TEXT,
    reviewed_at TEXT,
    review_by TEXT,
    implementation TEXT,
    license_name TEXT,
    legacy INTEGER NOT NULL DEFAULT 0 CHECK (legacy IN (0, 1)),
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_apis (
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    api TEXT NOT NULL,
    PRIMARY KEY (source_id, position)
);

CREATE TABLE IF NOT EXISTS source_capabilities (
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    capability TEXT NOT NULL,
    PRIMARY KEY (source_id, position)
);

CREATE TABLE IF NOT EXISTS source_subjects (
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (source_id, subject_id)
);

CREATE TABLE IF NOT EXISTS source_topics (
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    topic TEXT NOT NULL,
    PRIMARY KEY (source_id, position)
);

CREATE TABLE IF NOT EXISTS glossary_sources (
    term_id INTEGER NOT NULL REFERENCES glossary_terms(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    PRIMARY KEY (term_id, position)
);

CREATE TABLE IF NOT EXISTS glossary_used_in (
    term_id INTEGER NOT NULL REFERENCES glossary_terms(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    subtopic_id TEXT NOT NULL REFERENCES subtopics(id) ON DELETE CASCADE,
    PRIMARY KEY (term_id, position)
);

CREATE TABLE IF NOT EXISTS knowledge_packs (
    pack_id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    subtopic_id TEXT NOT NULL UNIQUE REFERENCES subtopics(id) ON DELETE CASCADE,
    active_revision INTEGER,
    latest_revision INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'draft',
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS knowledge_pack_revisions (
    pack_id TEXT NOT NULL REFERENCES knowledge_packs(pack_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    revision_id TEXT NOT NULL UNIQUE,
    schema_version INTEGER NOT NULL DEFAULT 1,
    subtopic_id TEXT NOT NULL REFERENCES subtopics(id) ON DELETE CASCADE,
    digest TEXT NOT NULL DEFAULT '',
    content_digest TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft',
    author TEXT,
    curriculum_fingerprint TEXT,
    valid_until TEXT,
    created_at TEXT NOT NULL,
    reviewed_at TEXT,
    published_at TEXT,
    superseded_at TEXT,
    status_reason TEXT,
    stale_at TEXT,
    stale_reason TEXT,
    stale_by_correction TEXT,
    source_checksums_json TEXT NOT NULL DEFAULT '{}',
    data_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (pack_id, revision)
);

CREATE TABLE IF NOT EXISTS knowledge_pack_reviews (
    review_id TEXT PRIMARY KEY,
    pack_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    content_digest TEXT NOT NULL DEFAULT '',
    reviewer_identity TEXT,
    reviewer_kind TEXT,
    fresh_context INTEGER NOT NULL DEFAULT 0 CHECK (fresh_context IN (0, 1)),
    decision TEXT NOT NULL,
    reviewed_at TEXT,
    findings_json TEXT NOT NULL DEFAULT '[]',
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (pack_id, revision) REFERENCES knowledge_pack_revisions(pack_id, revision) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS knowledge_pack_claims (
    pack_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    claim_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    claim_type TEXT NOT NULL,
    statement TEXT NOT NULL,
    scope_json TEXT NOT NULL DEFAULT '{}',
    source_ids_json TEXT NOT NULL DEFAULT '[]',
    locators_json TEXT NOT NULL DEFAULT '[]',
    data_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (pack_id, revision, claim_id),
    FOREIGN KEY (pack_id, revision) REFERENCES knowledge_pack_revisions(pack_id, revision) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS knowledge_pack_dependencies (
    pack_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    position INTEGER NOT NULL,
    relation TEXT NOT NULL,
    target TEXT NOT NULL,
    dep_pack_id TEXT REFERENCES knowledge_packs(pack_id) ON DELETE SET NULL,
    dep_revision INTEGER,
    dep_digest TEXT,
    data_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (pack_id, revision, position),
    FOREIGN KEY (pack_id, revision) REFERENCES knowledge_pack_revisions(pack_id, revision) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS session_turns (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    thinking TEXT,
    tool_calls_json TEXT NOT NULL DEFAULT '[]',
    provider_id TEXT,
    model_id TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    position INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (session_id, position)
);

CREATE TABLE IF NOT EXISTS session_summaries (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    subtopic_id TEXT REFERENCES subtopics(id) ON DELETE SET NULL,
    covered_json TEXT NOT NULL DEFAULT '[]',
    understood_json TEXT NOT NULL DEFAULT '[]',
    struggled_json TEXT NOT NULL DEFAULT '[]',
    summary_text TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS teaching_anchors (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    subtopic_id TEXT NOT NULL REFERENCES subtopics(id) ON DELETE CASCADE,
    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    scenario TEXT NOT NULL DEFAULT '',
    explanation_hook TEXT NOT NULL DEFAULT '',
    mental_model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS visual_artifacts (
    artifact_id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    subtopic_id TEXT REFERENCES subtopics(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    html_content TEXT NOT NULL DEFAULT '',
    css_content TEXT NOT NULL DEFAULT '',
    js_content TEXT NOT NULL DEFAULT '',
    shared_css_tokens_enabled INTEGER NOT NULL DEFAULT 1 CHECK (shared_css_tokens_enabled IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lesson_pages (
    subtopic_id TEXT PRIMARY KEY REFERENCES subtopics(id) ON DELETE CASCADE,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    summary_markdown TEXT NOT NULL DEFAULT '',
    embedded_artifact_ids_json TEXT NOT NULL DEFAULT '[]',
    anchor_ids_json TEXT NOT NULL DEFAULT '[]',
    generated_reason TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recommendation_board (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    priority_items_json TEXT NOT NULL DEFAULT '[]',
    nudge_items_json TEXT NOT NULL DEFAULT '[]',
    coach_note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_topics_subject ON topics (subject_id, order_index);
CREATE INDEX IF NOT EXISTS idx_subtopics_subject_topic ON subtopics (subject_id, topic_id, order_index);
CREATE INDEX IF NOT EXISTS idx_prereqs_prerequisite ON subtopic_prerequisites (prerequisite_id);
CREATE INDEX IF NOT EXISTS idx_progress_subject ON progress_subtopics (subject_id);
CREATE INDEX IF NOT EXISTS idx_evidence_subtopic ON assessment_evidence (subtopic_id, position);
CREATE INDEX IF NOT EXISTS idx_evidence_subject_session ON assessment_evidence (subject_id, session_id);
CREATE INDEX IF NOT EXISTS idx_misconceptions_subject_status ON misconceptions (subject_id, status);
CREATE INDEX IF NOT EXISTS idx_notes_subject ON notes (subject_id);
CREATE INDEX IF NOT EXISTS idx_flashcards_subject_due ON flashcards (subject_id, archived, due_at);
CREATE INDEX IF NOT EXISTS idx_flashcards_subtopic ON flashcards (subtopic_id);
CREATE INDEX IF NOT EXISTS idx_glossary_terms_card ON glossary_terms (card_id);
CREATE INDEX IF NOT EXISTS idx_glossary_terms_subject_tier ON glossary_terms (subject_id, tier);
CREATE INDEX IF NOT EXISTS idx_source_subjects_subject ON source_subjects (subject_id);
CREATE INDEX IF NOT EXISTS idx_knowledge_packs_subject ON knowledge_packs (subject_id);
CREATE INDEX IF NOT EXISTS idx_sessions_subject_status ON sessions (subject_id, status, started_at);
CREATE INDEX IF NOT EXISTS idx_session_turns_session ON session_turns (session_id, position);
CREATE INDEX IF NOT EXISTS idx_session_summaries_subtopic ON session_summaries (subject_id, subtopic_id);
CREATE INDEX IF NOT EXISTS idx_teaching_anchors_subtopic ON teaching_anchors (subject_id, subtopic_id);
CREATE INDEX IF NOT EXISTS idx_visual_artifacts_subject_subtopic ON visual_artifacts (subject_id, subtopic_id);
CREATE INDEX IF NOT EXISTS idx_lesson_pages_subject ON lesson_pages (subject_id);
"""

SCHEMA_V2_SQL = """
CREATE TABLE IF NOT EXISTS provider_profiles (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('google', 'openai', 'anthropic', 'openai_compatible', 'anthropic_compatible')),
    base_url TEXT,
    api_key TEXT,
    extra_headers_json TEXT NOT NULL DEFAULT '{}',
    default_model TEXT,
    is_enabled INTEGER NOT NULL DEFAULT 1 CHECK (is_enabled IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS provider_models (
    provider_id TEXT NOT NULL REFERENCES provider_profiles(id) ON DELETE CASCADE,
    model_id TEXT NOT NULL,
    display_name TEXT,
    source TEXT NOT NULL CHECK (source IN ('discovered', 'manual')),
    capabilities_json TEXT NOT NULL DEFAULT '{}',
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (provider_id, model_id, source)
);

CREATE INDEX IF NOT EXISTS idx_provider_models_provider ON provider_models (provider_id, source, model_id);

CREATE TABLE IF NOT EXISTS search_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    provider TEXT NOT NULL DEFAULT 'tavily',
    base_url TEXT,
    api_key TEXT,
    is_enabled INTEGER NOT NULL DEFAULT 1 CHECK (is_enabled IN (0, 1)),
    updated_at TEXT NOT NULL
);
"""

SCHEMA_V3_SQL = """
ALTER TABLE search_settings
    ADD COLUMN fallback_enabled INTEGER NOT NULL DEFAULT 0 CHECK (fallback_enabled IN (0, 1));
"""

SCHEMA_V4_SQL = """
CREATE TABLE IF NOT EXISTS model_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    turn_id TEXT,
    provider_id TEXT,
    model_id TEXT,
    role TEXT NOT NULL DEFAULT 'tutor',
    kind TEXT NOT NULL DEFAULT 'foreground',
    input_tokens INTEGER,
    output_tokens INTEGER,
    cached_input_tokens INTEGER,
    total_tokens INTEGER,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_model_usage_session ON model_usage (session_id, id);
CREATE INDEX IF NOT EXISTS idx_model_usage_turn ON model_usage (turn_id);
"""

SCHEMA_V5_SQL = """
CREATE TABLE IF NOT EXISTS subject_drafts (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'draft',
    revision INTEGER NOT NULL DEFAULT 1,
    draft_json TEXT NOT NULL DEFAULT '{}',
    research_json TEXT NOT NULL DEFAULT '{}',
    handoff_json TEXT,
    created_subject_id TEXT REFERENCES subjects(id) ON DELETE SET NULL,
    provider_id TEXT,
    model_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_subject_at TEXT
);

CREATE TABLE IF NOT EXISTS subject_draft_proposals (
    id TEXT PRIMARY KEY,
    draft_id TEXT NOT NULL REFERENCES subject_drafts(id) ON DELETE CASCADE,
    base_revision INTEGER NOT NULL DEFAULT 0,
    section TEXT NOT NULL,
    field_key TEXT NOT NULL DEFAULT '',
    topic_id TEXT,
    value_json TEXT NOT NULL DEFAULT '{}',
    base_value_json TEXT NOT NULL DEFAULT '{}',
    summary TEXT NOT NULL DEFAULT '',
    rationale TEXT NOT NULL DEFAULT '',
    source_ids_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'pending',
    stale_reason TEXT,
    needs_review INTEGER NOT NULL DEFAULT 0 CHECK (needs_review IN (0, 1)),
    review_reason TEXT,
    user_value_json TEXT,
    accepted_value_json TEXT,
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_subject_drafts_status ON subject_drafts (status, updated_at);
CREATE INDEX IF NOT EXISTS idx_subject_draft_proposals_draft ON subject_draft_proposals (draft_id, status, created_at);

CREATE TABLE IF NOT EXISTS subject_draft_messages (
    id TEXT PRIMARY KEY,
    draft_id TEXT NOT NULL REFERENCES subject_drafts(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    position INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (draft_id, position)
);
"""

SCHEMA_V6_SQL = """
CREATE TABLE IF NOT EXISTS session_events (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('assessment', 'visual_artifact', 'lesson_page')),
    status TEXT NOT NULL DEFAULT '',
    subtopic_id TEXT REFERENCES subtopics(id) ON DELETE SET NULL,
    subtopic_title TEXT NOT NULL DEFAULT '',
    artifact_id TEXT,
    title TEXT NOT NULL DEFAULT '',
    proposed_score REAL,
    recorded_score REAL,
    mastery REAL,
    rationale TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    dedupe_key TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (session_id, position),
    UNIQUE (session_id, dedupe_key)
);

CREATE INDEX IF NOT EXISTS idx_session_events_session ON session_events (session_id, position);
CREATE INDEX IF NOT EXISTS idx_session_events_artifact ON session_events (artifact_id);
"""

SCHEMA_V7_SQL = """
ALTER TABLE subject_draft_proposals ADD COLUMN reviewed_source_ids_json TEXT;
"""

SCHEMA_V8_SQL = """
CREATE TABLE IF NOT EXISTS builder_runs (
    id TEXT PRIMARY KEY,
    record_id TEXT NOT NULL REFERENCES subject_drafts(id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK (mode IN ('create', 'edit')),
    subject_id TEXT,
    action TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    started_at TEXT NOT NULL,
    finished_at TEXT,
    duration_ms INTEGER,
    provider_id TEXT,
    model_id TEXT,
    debug_captured INTEGER NOT NULL DEFAULT 0 CHECK (debug_captured IN (0, 1)),
    event_count INTEGER NOT NULL DEFAULT 0,
    aborted INTEGER NOT NULL DEFAULT 0 CHECK (aborted IN (0, 1)),
    interrupted INTEGER NOT NULL DEFAULT 0 CHECK (interrupted IN (0, 1)),
    error_code TEXT,
    error_message TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_builder_runs_record ON builder_runs (record_id, started_at);
CREATE INDEX IF NOT EXISTS idx_builder_runs_mode_record ON builder_runs (mode, record_id);

CREATE TABLE IF NOT EXISTS builder_run_events (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES builder_runs(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    parent_id TEXT,
    status TEXT NOT NULL DEFAULT 'ok',
    duration_ms INTEGER,
    payload_captured INTEGER NOT NULL DEFAULT 1 CHECK (payload_captured IN (0, 1)),
    input_json TEXT,
    action_json TEXT,
    output_json TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    truncation_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE (run_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_builder_run_events_run ON builder_run_events (run_id, seq);

ALTER TABLE model_usage ADD COLUMN builder_run_id TEXT;
ALTER TABLE model_usage ADD COLUMN builder_record_id TEXT;
ALTER TABLE model_usage ADD COLUMN builder_mode TEXT;
ALTER TABLE model_usage ADD COLUMN builder_attempt INTEGER;

CREATE INDEX IF NOT EXISTS idx_model_usage_builder_run ON model_usage (builder_run_id, id);
CREATE INDEX IF NOT EXISTS idx_model_usage_builder_record ON model_usage (builder_record_id, builder_attempt, id);
"""

SCHEMA_V9_SQL = """
-- Spec 08 (#87/#88/#89): teach-aligned workspace foundation.
-- Mission fields live inside subjects.goal_json (why, success_looks_like,
-- constraints, out_of_scope) alongside legacy scheduling fields. #88 owns the
-- Resource/Gap CRUD/API/UI over the tables below; #89 owns the glossary
-- cluster/ambiguity CRUD/API/UI and promotion workflow over the new columns.
ALTER TABLE glossary_terms ADD COLUMN cluster TEXT;
ALTER TABLE glossary_terms ADD COLUMN ambiguity_note TEXT;

CREATE TABLE IF NOT EXISTS resources (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('knowledge', 'wisdom')),
    annotation TEXT NOT NULL,
    when_to_use TEXT,
    community_opt_out_note TEXT,
    read_excerpt TEXT,
    read_excerpt_fetched_at TEXT,
    read_excerpt_checksum TEXT,
    order_index INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (subject_id, source_id)
);

CREATE INDEX IF NOT EXISTS idx_resources_subject_kind
    ON resources (subject_id, kind, archived, order_index);
CREATE INDEX IF NOT EXISTS idx_resources_source ON resources (source_id);

CREATE TABLE IF NOT EXISTS resource_gaps (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'covered')),
    resolving_resource_id TEXT REFERENCES resources(id) ON DELETE SET NULL,
    order_index INTEGER NOT NULL DEFAULT 0,
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_resource_gaps_subject_status
    ON resource_gaps (subject_id, status, order_index);

-- Backfill V8 Subject goals into Mission-compatible fields without inventing
-- learner content: legacy purpose maps to why, lists default empty, and all
-- existing legacy scheduling fields are preserved untouched.
UPDATE subjects SET goal_json = '{}' WHERE NOT json_valid(goal_json);
UPDATE subjects
SET goal_json = json_set(
    goal_json,
    '$.why',
    COALESCE(
        NULLIF(TRIM(CAST(json_extract(goal_json, '$.why') AS TEXT)), ''),
        NULLIF(TRIM(CAST(json_extract(goal_json, '$.purpose') AS TEXT)), ''),
        ''
    ),
    '$.purpose',
    COALESCE(
        NULLIF(TRIM(CAST(json_extract(goal_json, '$.purpose') AS TEXT)), ''),
        NULLIF(TRIM(CAST(json_extract(goal_json, '$.why') AS TEXT)), ''),
        ''
    ),
    '$.success_looks_like',
    CASE WHEN json_type(goal_json, '$.success_looks_like') = 'array'
         THEN json(json_extract(goal_json, '$.success_looks_like'))
         ELSE json('[]') END,
    '$.constraints',
    CASE WHEN json_type(goal_json, '$.constraints') = 'array'
         THEN json(json_extract(goal_json, '$.constraints'))
         ELSE json('[]') END,
    '$.out_of_scope',
    CASE WHEN json_type(goal_json, '$.out_of_scope') = 'array'
         THEN json(json_extract(goal_json, '$.out_of_scope'))
         ELSE json('[]') END
);
"""

SCHEMA_V10_SQL = """
-- Spec 09 (#90): Learner Memory and Learning Records.
CREATE TABLE IF NOT EXISTS learning_records (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    record_number INTEGER NOT NULL CHECK (record_number >= 1),
    slug TEXT NOT NULL,
    title TEXT NOT NULL,
    what_learned TEXT NOT NULL,
    teaching_implication TEXT NOT NULL,
    evidence_ids_json TEXT NOT NULL DEFAULT '[]',
    session_ids_json TEXT NOT NULL DEFAULT '[]',
    subtopic_ids_json TEXT NOT NULL DEFAULT '[]',
    outcome_ids_json TEXT NOT NULL DEFAULT '[]',
    record_type TEXT NOT NULL CHECK (
        record_type IN (
            'understanding',
            'prior_knowledge',
            'misconception_correction',
            'mission_change',
            'synthesis'
        )
    ),
    source TEXT NOT NULL CHECK (
        source IN ('agent', 'learner_requested', 'mission_change')
    ),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded')),
    superseded_by_id TEXT REFERENCES learning_records(id) ON DELETE SET NULL,
    supersedes_id TEXT REFERENCES learning_records(id) ON DELETE SET NULL,
    author TEXT NOT NULL DEFAULT '',
    provenance_json TEXT NOT NULL DEFAULT '{}',
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (subject_id, record_number),
    CHECK (superseded_by_id IS NULL OR superseded_by_id <> id),
    CHECK (supersedes_id IS NULL OR supersedes_id <> id)
);

CREATE INDEX IF NOT EXISTS idx_learning_records_subject_status
    ON learning_records (subject_id, status, record_number);
"""


SCHEMA_V11_SQL = """
-- Spec 09 (#92): resolved misconceptions link to their Learning Record while
-- preserving legacy misconception rows and resolution notes.
ALTER TABLE misconceptions ADD COLUMN learning_record_id TEXT
    REFERENCES learning_records(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_misconceptions_learning_record
    ON misconceptions (learning_record_id);
"""


SCHEMA_V12_SQL = """
CREATE TABLE IF NOT EXISTS study_runs (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    envelope_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_study_runs_session ON study_runs (session_id);

CREATE TABLE IF NOT EXISTS study_operations (
    run_id TEXT NOT NULL REFERENCES study_runs(id) ON DELETE CASCADE,
    slot TEXT NOT NULL,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    tool_call_id TEXT NOT NULL,
    payload_digest TEXT NOT NULL,
    result_json TEXT,
    PRIMARY KEY (run_id, slot),
    UNIQUE (run_id, tool_call_id)
);

ALTER TABLE teaching_anchors ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
"""

SCHEMA_V13_SQL = """
CREATE TABLE session_run_attempts (
    sequence INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    owner_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    status TEXT NOT NULL,
    admission_json TEXT,
    detail TEXT
);
CREATE INDEX idx_session_run_attempts_latest ON session_run_attempts(session_id, sequence DESC);
CREATE UNIQUE INDEX idx_session_run_attempts_owner ON session_run_attempts(session_id)
WHERE status IN ('reserved', 'active', 'stopping');
"""

SCHEMA_V14_SQL = """
CREATE TABLE research_batch_progress (
    sequence INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL UNIQUE,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    subject_id TEXT NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    turn_id TEXT NOT NULL REFERENCES session_turns(id) ON DELETE CASCADE,
    objective TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    milestones_json TEXT NOT NULL
);
CREATE INDEX idx_research_batch_progress_session ON research_batch_progress(session_id, sequence DESC);
"""

SCHEMA_V15_SQL = """
ALTER TABLE subject_draft_proposals ADD COLUMN decision_revision INTEGER;
"""

SCHEMA_V16_SQL = """
ALTER TABLE knowledge_pack_revisions ADD COLUMN verification_json TEXT;
ALTER TABLE knowledge_pack_revisions ADD COLUMN restored_from_revision INTEGER;
ALTER TABLE knowledge_pack_revisions ADD COLUMN approval_revision INTEGER;
ALTER TABLE research_batch_progress ADD COLUMN activation_json TEXT;
"""

SCHEMA_V17_SQL = """
ALTER TABLE knowledge_pack_revisions ADD COLUMN legacy_curriculum_baseline TEXT;
"""

SCHEMA_V18_SQL = """
ALTER TABLE subject_draft_proposals ADD COLUMN proposal_revision INTEGER NOT NULL DEFAULT 1;
CREATE TABLE subject_builder_continuations (
    proposal_id TEXT PRIMARY KEY REFERENCES subject_draft_proposals(id) ON DELETE CASCADE,
    draft_id TEXT NOT NULL REFERENCES subject_drafts(id) ON DELETE CASCADE,
    request_json TEXT NOT NULL,
    outcome_json TEXT NOT NULL,
    completed_at TEXT
);
CREATE UNIQUE INDEX subject_builder_pending_continuation
ON subject_builder_continuations(draft_id) WHERE completed_at IS NULL;
"""
