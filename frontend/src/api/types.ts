export type SubtopicTier = 'core' | 'prepared' | 'expert'
export type GlossaryTier = 'must-know' | 'recognise' | 'incidental'
export type SessionStatus = 'active' | 'paused' | 'closed'

export type AuthorityType =
  | 'primary_documentation'
  | 'primary_standard'
  | 'authoritative_textbook'
  | 'peer_reviewed'
  | 'company_guidance'
  | 'anecdote'
  | 'aggregator'
  | 'curriculum_reference'
  | 'licence_documentation'
  | 'reference'

export type EvidenceQuality =
  | 'primary'
  | 'company-guidance'
  | 'anecdote'
  | 'aggregator'
  | 'reference'

export type SourceStatus =
  | 'draft'
  | 'active'
  | 'quarantined'
  | 'deprecated'
  | 'superseded'

export interface HealthResponse {
  status: string
  db: {
    ready: boolean
    foreign_keys: boolean
    journal_mode: string
    schema_version: number
  }
  checkpointer: {
    ready: boolean
  }
}

export interface SubjectGoal {
  why: string
  purpose: string
  success_looks_like: string[]
  constraints: string[]
  out_of_scope: string[]
  urgency: string
  target_depth: string
  target_date: string | null
  coaching_profile: string
  legacy_default_target?: string | null
  [key: string]: unknown
}

export interface StudyCadence {
  frequency: string
  target_session_minutes: number
  days_between_nudges: number
  preferred_days: string[]
  sessions_per_week?: number | null
  short_session_minutes?: number | null
  long_session_minutes?: number | null
}

export interface MasteryMilestoneDef {
  id: string
  label: string
  description: string
  default_level: number
  tier_thresholds: Record<string, number>
  subtopic_thresholds: Record<string, number>
  order?: number | null
  is_default?: boolean | null
  opt_in?: boolean | null
  gate_pass_score?: number | null
  min_spacing_days?: number | null
  requires_prepared_evidence?: number | null
}

export interface SubjectStats {
  topic_count: number
  subtopic_count: number
  notes_count: number
  due_flashcard_count: number
  average_mastery: number
  has_active_session: boolean
  latest_activity_at: string | null
}

export interface SubjectCreate {
  id: string
  title: string
  description?: string
  order_index?: number
  goal?: SubjectGoal
  cadence?: StudyCadence
  milestones?: MasteryMilestoneDef[]
}

export interface SubjectUpdate {
  title?: string
  description?: string
  order_index?: number
  goal?: SubjectGoal
  cadence?: StudyCadence
  milestones?: MasteryMilestoneDef[]
  confirm?: boolean
  confirm_mission_change?: boolean
}

export interface SubjectMissionUpdate {
  mission?: {
    why: string
    success_looks_like: string[]
    constraints?: string[]
    out_of_scope?: string[]
  }
  why?: string
  purpose?: string
  success_looks_like?: string[]
  constraints?: string[]
  out_of_scope?: string[]
  urgency?: string
  target_depth?: string
  target_date?: string | null
  coaching_profile?: string
  confirm?: boolean
  confirm_mission_change?: boolean
}

export interface SubjectMissionResponse {
  subject_id: string
  mission: SubjectGoal
  goal: SubjectGoal
  markdown: string
  mission_markdown: string
  updated_at: string
}

export interface SubjectResponse {
  id: string
  title: string
  description: string
  order_index: number
  goal: SubjectGoal
  cadence: StudyCadence
  milestones: MasteryMilestoneDef[]
  stats: SubjectStats
  mission_markdown: string
  created_at: string
  updated_at: string
}

export interface AvoidTerm {
  term: string
  why: string
}

export interface SubjectImportRequest {
  subject: SubjectCreate
  topics?: Array<{
    id: string
    title: string
    description?: string
    order_index?: number
    subtopics?: Array<{
      id: string
      title: string
      description?: string
      order_index?: number
      tier?: SubtopicTier
      outcomes?: Record<string, string>
      source_ids?: string[]
      prerequisites?: string[]
    }>
  }>
  sources?: Array<{
    id: string
    authority_type: AuthorityType
    evidence_quality: EvidenceQuality
    status?: SourceStatus
    title?: string
    url?: string | null
    accessed_at?: string | null
    reviewed_at?: string | null
    review_by?: string | null
    implementation?: string | null
    license_name?: string | null
    legacy?: boolean
    apis?: string[]
    capabilities?: string[]
    topics?: string[]
  }>
  flashcards?: Array<{
    id?: string | null
    subtopic_id?: string | null
    front: string
    back: string
    interval_days?: number
    streak?: number
    due_at?: string | null
  }>
  glossary_terms?: Array<{
    term: string
    term_key?: string | null
    definition: string
    tier?: GlossaryTier
    cluster?: string | null
    ambiguity_note?: string | null
    aliases?: string[]
    avoid?: AvoidTerm[]
    source_ids?: string[]
    used_in?: string[]
    introduced_subtopic_id?: string | null
    card_id?: string | null
  }>
  notes?: Array<{
    subtopic_id: string
    title?: string
    content_markdown?: string
  }>
}

export interface VisualArtifactCreate {
  title: string
  description?: string
  subtopic_id?: string | null
  html_content: string
  css_content?: string
  js_content?: string
  shared_css_tokens_enabled?: boolean
}

export interface VisualArtifactUpdate {
  title?: string
  description?: string
  subtopic_id?: string | null
  html_content?: string
  css_content?: string
  js_content?: string
  shared_css_tokens_enabled?: boolean
}

export interface VisualArtifactResponse {
  artifact_id: string
  subject_id: string
  subtopic_id: string | null
  title: string
  description: string
  html_content: string
  css_content: string
  js_content: string
  shared_css_tokens_enabled: boolean
  created_at: string
  updated_at: string
}

export interface LessonAnchor {
  id: string
  subject_id: string
  subtopic_id: string
  session_id: string | null
  title: string
  scenario: string
  explanation_hook: string
  mental_model: string
  created_at: string
  updated_at: string
}

export type LessonPageReason = 'on_demand' | 'manual_refresh' | 'low_score_auto'

export interface LessonPageListItem {
  subtopic_id: string
  subject_id: string
  subtopic_title: string
  generated_reason: LessonPageReason | string
  updated_at: string
}

export interface LessonPageResponse {
  subtopic_id: string
  subject_id: string
  subtopic_title: string
  summary_markdown: string
  embedded_artifact_ids: string[]
  anchor_ids: string[]
  embedded_artifacts: VisualArtifactResponse[]
  anchors: LessonAnchor[]
  generated_reason: LessonPageReason | string
  updated_at: string
}

export interface TopicCreate {
  id: string
  subject_id: string
  title: string
  description?: string
  order_index?: number
}

export interface TopicUpdate {
  title?: string
  description?: string
  order_index?: number
}

export interface SubtopicCreate {
  id: string
  subject_id: string
  topic_id: string
  title: string
  description?: string
  order_index?: number
  tier?: SubtopicTier
  outcomes?: Record<string, string>
  source_ids?: string[]
}

export interface SubtopicUpdate {
  topic_id?: string
  title?: string
  description?: string
  order_index?: number
  tier?: SubtopicTier
  outcomes?: Record<string, string>
  source_ids?: string[]
  archived?: boolean
}

export interface SubtopicNode {
  id: string
  subject_id: string
  topic_id: string
  title: string
  description: string
  order_index: number
  tier: string
  outcomes: Record<string, string>
  source_ids: string[]
  prerequisites: string[]
  mastery: number
  confidence: number
  assessments: number
  last_assessed_at: string | null
  next_review_at: string | null
  archived: boolean
  milestone_thresholds: Record<string, number>
  has_note: boolean
  flashcard_count: number
}

export interface TopicNode {
  id: string
  subject_id: string
  title: string
  description: string
  order_index: number
  subtopics: SubtopicNode[]
}

export interface CurriculumTreeResponse {
  subject_id: string
  topics: TopicNode[]
}

export interface NoteUpsert {
  title: string
  content_markdown: string
}

export interface NoteResponse {
  id: string
  subject_id: string
  subtopic_id: string
  title: string
  content_markdown: string
  source_path: string | null
  created_at: string
  updated_at: string
}

export type LearningRecordStatus = 'active' | 'superseded'

export interface LearningRecordSummary {
  id: string
  number: number
  display_number: string
  display_id: string
  slug: string
  title: string
  status: LearningRecordStatus
}

export interface LearningRecordResponse {
  id: string
  subject_id: string
  record_number: number
  number: number
  slug: string
  display_number: string
  display_id: string
  title: string
  what_learned: string
  teaching_implication: string
  evidence_ids: string[]
  session_ids: string[]
  subtopic_ids: string[]
  outcome_ids: string[]
  record_type: string
  source: string
  status: LearningRecordStatus
  superseded_by_id: string | null
  supersedes_id: string | null
  author: string
  provenance: Record<string, unknown>
  data: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface LearningRecordDetailResponse extends LearningRecordResponse {
  superseded_by: LearningRecordSummary | null
  supersedes: LearningRecordSummary | null
  chain: LearningRecordSummary[]
}

export interface FlashcardCreate {
  id?: string | null
  subject_id: string
  subtopic_id?: string | null
  front: string
  back: string
  due_at?: string | null
}

export interface FlashcardUpdate {
  subtopic_id?: string | null
  front?: string
  back?: string
  archived?: boolean
}

export interface FlashcardResponse {
  id: string
  subject_id: string
  subtopic_id: string | null
  front: string
  back: string
  interval_days: number
  streak: number
  due_at: string | null
  last_score: number | null
  last_reviewed_at: string | null
  archived: boolean
  created_at: string
  updated_at: string
}

export interface SchedulingDelta {
  score: number
  previous_streak: number
  new_streak: number
  previous_interval_days: number
  new_interval_days: number
  previous_due_at: string | null
  new_due_at: string
}

export interface FlashcardReviewResponse {
  card: FlashcardResponse
  delta: SchedulingDelta
}

export interface GlossaryTermCreate {
  term: string
  term_key?: string | null
  definition: string
  tier?: GlossaryTier
  cluster?: string | null
  ambiguity_note?: string | null
  aliases?: string[]
  avoid?: AvoidTerm[]
  source_ids?: string[]
  used_in?: string[]
  introduced_subtopic_id?: string | null
  card_id?: string | null
}

export interface GlossaryTermUpdate {
  term?: string
  term_key?: string
  definition?: string
  tier?: GlossaryTier
  cluster?: string | null
  ambiguity_note?: string | null
  aliases?: string[]
  avoid?: AvoidTerm[]
  source_ids?: string[]
  used_in?: string[]
  introduced_subtopic_id?: string | null
  card_id?: string | null
  archived?: boolean
}

export interface GlossaryTermResponse {
  id: number
  subject_id: string
  term_key: string
  term: string
  definition: string
  tier: string
  cluster: string | null
  ambiguity_note: string | null
  card_id: string | null
  introduced_subtopic_id: string | null
  introduced_session_id: string | null
  introduced_timestamp: string | null
  archived: boolean
  aliases: string[]
  avoid: AvoidTerm[]
  source_ids: string[]
  used_in: string[]
  created_at: string
  updated_at: string
}

export interface GlossaryResponse {
  subject_id: string
  schema_version: number
  updated_at: string | null
  terms: GlossaryTermResponse[]
}

export interface SourceCreate {
  id: string
  attach_existing?: boolean
  authority_type?: AuthorityType | null
  evidence_quality?: EvidenceQuality | null
  status?: SourceStatus
  title?: string
  url?: string | null
  local_path?: string | null
  accessed_at?: string | null
  reviewed_at?: string | null
  review_by?: string | null
  implementation?: string | null
  license_name?: string | null
  legacy?: boolean
  apis?: string[]
  capabilities?: string[]
  topics?: string[]
}

export interface SourceUpdate {
  authority_type?: AuthorityType
  evidence_quality?: EvidenceQuality
  status?: SourceStatus
  title?: string
  url?: string | null
  local_path?: string | null
  accessed_at?: string | null
  reviewed_at?: string | null
  review_by?: string | null
  implementation?: string | null
  license_name?: string | null
  legacy?: boolean
  apis?: string[]
  capabilities?: string[]
  topics?: string[]
}

export interface SourceResponse {
  id: string
  authority_type: string
  evidence_quality: string
  status: string
  title: string
  url: string | null
  local_path?: string | null
  accessed_at: string | null
  reviewed_at: string | null
  review_by: string | null
  implementation: string | null
  license_name: string | null
  legacy: boolean
  apis: string[]
  capabilities: string[]
  topics: string[]
  subject_ids: string[]
  created_at: string
  updated_at: string
}

export type ResourceKind = 'knowledge' | 'wisdom'
export type ResourceGapStatus = 'open' | 'covered'

export interface ResourceCreate {
  source_id: string
  kind: ResourceKind
  annotation: string
  when_to_use?: string | null
  community_opt_out_note?: string | null
  order_index?: number | null
  archived?: boolean
}

export interface ResourceUpdate {
  source_id?: string
  kind?: ResourceKind
  annotation?: string
  when_to_use?: string | null
  community_opt_out_note?: string | null
  order_index?: number | null
  archived?: boolean
}

export interface ResourceResponse {
  id: string
  subject_id: string
  source_id: string
  kind: ResourceKind | string
  annotation: string
  when_to_use: string | null
  community_opt_out_note: string | null
  read_excerpt: string | null
  read_excerpt_fetched_at: string | null
  read_excerpt_checksum: string | null
  order_index: number
  archived: boolean
  created_at: string
  updated_at: string
}

export interface ResourceGapCreate {
  title: string
  description?: string
  status?: ResourceGapStatus
  resolving_resource_id?: string | null
  order_index?: number | null
}

export interface ResourceGapUpdate {
  title?: string
  description?: string
  status?: ResourceGapStatus
  resolving_resource_id?: string | null
  order_index?: number | null
}

export interface ResourceGapResponse {
  id: string
  subject_id: string
  title: string
  description: string
  status: ResourceGapStatus | string
  resolving_resource_id: string | null
  order_index: number
  created_at: string
  updated_at: string
}

export interface SessionCreate {
  id?: string | null
  subject_id: string
  mode: string
  targets?: string[]
  provider_id?: string | null
  model_id?: string | null
}

export interface SessionUpdate {
  mode?: string
  targets?: string[]
  summary?: string | null
  provider_id?: string | null
  model_id?: string | null
}

export interface SessionResponse {
  id: string
  subject_id: string
  mode: string
  targets: string[]
  status: SessionStatus | string
  is_running?: boolean
  active_stage?: string | null
  provider_id: string | null
  model_id: string | null
  thread_id: string | null
  started_at: string
  ended_at: string | null
  closed_at: string | null
  active_seconds: number
  wall_seconds: number
  active_interval_started_at?: string | null
  active_interval_remaining_seconds?: number | null
  summary: string | null
  turn_count?: number
  created_at: string
  updated_at: string
}
