"""Pydantic request and response contracts for the Workbench REST API."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SLUG_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"

SubtopicTier = Literal["core", "prepared", "expert"]
GlossaryTier = Literal["must-know", "recognise", "incidental"]
SessionStatus = Literal["active", "paused", "closed"]
AuthorityType = Literal[
    "primary_documentation",
    "primary_standard",
    "authoritative_textbook",
    "peer_reviewed",
    "company_guidance",
    "anecdote",
    "aggregator",
    "curriculum_reference",
    "licence_documentation",
    "reference",
]
EvidenceQuality = Literal["primary", "company-guidance", "anecdote", "aggregator", "reference"]
SourceStatus = Literal["draft", "active", "quarantined", "deprecated", "superseded"]


class SubjectGoal(BaseModel):
    model_config = ConfigDict(extra="allow")

    purpose: str = ""
    urgency: str = "medium"
    target_depth: str = "practical"
    target_date: str | None = None
    coaching_profile: str = ""


class StudyCadence(BaseModel):
    model_config = ConfigDict(extra="allow")

    frequency: str = "weekly"
    target_session_minutes: int = Field(default=30, ge=5, le=240)
    days_between_nudges: int = Field(default=7, ge=1, le=90)
    preferred_days: list[str] = Field(default_factory=list)


class MasteryMilestoneDef(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=120)
    description: str = ""
    default_level: float = Field(default=2.0, ge=1.0, le=4.0)
    tier_thresholds: dict[str, float] = Field(default_factory=dict)
    subtopic_thresholds: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _normalize_legacy_milestone_keys(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        normalized = dict(data)
        if "label" not in normalized and "name" in normalized:
            normalized["label"] = normalized["name"]
        if "default_level" not in normalized and "default_threshold" in normalized:
            normalized["default_level"] = normalized["default_threshold"]
        if "tier_thresholds" not in normalized and "tiers" in normalized:
            normalized["tier_thresholds"] = normalized["tiers"]
        return normalized


class SubjectStats(BaseModel):
    topic_count: int = 0
    subtopic_count: int = 0
    notes_count: int = 0
    due_flashcard_count: int = 0
    average_mastery: float = 0.0
    has_active_session: bool = False
    latest_activity_at: str | None = None


class SubjectCreate(BaseModel):
    id: str = Field(pattern=SLUG_PATTERN)
    title: str = Field(min_length=1, max_length=160)
    description: str = ""
    order_index: int = 0
    goal: SubjectGoal = Field(default_factory=SubjectGoal)
    cadence: StudyCadence = Field(default_factory=StudyCadence)
    milestones: list[MasteryMilestoneDef] = Field(default_factory=list)


class SubjectUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = None
    order_index: int | None = None
    goal: SubjectGoal | None = None
    cadence: StudyCadence | None = None
    milestones: list[MasteryMilestoneDef] | None = None


class SubjectResponse(BaseModel):
    id: str
    title: str
    description: str
    order_index: int
    goal: SubjectGoal
    cadence: StudyCadence
    milestones: list[MasteryMilestoneDef]
    stats: SubjectStats
    created_at: str
    updated_at: str


class AvoidTerm(BaseModel):
    term: str = Field(min_length=1)
    why: str = ""


class ImportSourceItem(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    authority_type: AuthorityType
    evidence_quality: EvidenceQuality
    status: SourceStatus = "active"
    title: str = ""
    url: str | None = None
    accessed_at: str | None = None
    reviewed_at: str | None = None
    review_by: str | None = None
    implementation: str | None = None
    license_name: str | None = None
    legacy: bool = False
    apis: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)


class ImportSubtopicItem(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    order_index: int = 0
    tier: SubtopicTier = "core"
    safe_practical: bool = False
    outcomes: dict[str, str] = Field(default_factory=dict)
    source_ids: list[str] = Field(default_factory=list)
    prerequisites: list[str] = Field(default_factory=list)


class ImportTopicItem(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    order_index: int = 0
    subtopics: list[ImportSubtopicItem] = Field(default_factory=list)


class ImportFlashcardItem(BaseModel):
    id: str | None = None
    subtopic_id: str | None = None
    front: str = Field(min_length=1)
    back: str = Field(min_length=1)
    interval_days: int = Field(default=1, ge=1)
    streak: int = Field(default=0, ge=0)
    due_at: str | None = None


class ImportGlossaryTermItem(BaseModel):
    term: str = Field(min_length=1)
    term_key: str | None = None
    definition: str = Field(min_length=1)
    tier: GlossaryTier = "must-know"
    aliases: list[str] = Field(default_factory=list)
    avoid: list[AvoidTerm] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    used_in: list[str] = Field(default_factory=list)
    introduced_subtopic_id: str | None = None
    card_id: str | None = None


class ImportNoteItem(BaseModel):
    subtopic_id: str = Field(min_length=1)
    title: str = ""
    content_markdown: str = ""


class SubjectImportRequest(BaseModel):
    subject: SubjectCreate
    topics: list[ImportTopicItem] = Field(default_factory=list)
    sources: list[ImportSourceItem] = Field(default_factory=list)
    flashcards: list[ImportFlashcardItem] = Field(default_factory=list)
    glossary_terms: list[ImportGlossaryTermItem] = Field(default_factory=list)
    notes: list[ImportNoteItem] = Field(default_factory=list)


# --- Curriculum ---

class TopicCreate(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    subject_id: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    order_index: int = 0


class TopicUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    order_index: int | None = None


class SubtopicCreate(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    subject_id: str = Field(min_length=1)
    topic_id: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    order_index: int = 0
    tier: SubtopicTier = "core"
    safe_practical: bool = False
    outcomes: dict[str, str] = Field(default_factory=dict)
    source_ids: list[str] = Field(default_factory=list)


class SubtopicUpdate(BaseModel):
    topic_id: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    order_index: int | None = None
    tier: SubtopicTier | None = None
    safe_practical: bool | None = None
    outcomes: dict[str, str] | None = None
    source_ids: list[str] | None = None
    archived: bool | None = None


class PrerequisitesUpdate(BaseModel):
    prerequisite_ids: list[str] = Field(default_factory=list)


class SubtopicNode(BaseModel):
    id: str
    subject_id: str
    topic_id: str
    title: str
    description: str
    order_index: int
    tier: str
    safe_practical: bool
    outcomes: dict[str, str]
    source_ids: list[str]
    prerequisites: list[str]
    mastery: float
    confidence: float
    assessments: int
    last_assessed_at: str | None
    next_review_at: str | None
    archived: bool
    milestone_thresholds: dict[str, float]
    has_note: bool
    flashcard_count: int


class TopicNode(BaseModel):
    id: str
    subject_id: str
    title: str
    description: str
    order_index: int
    subtopics: list[SubtopicNode]


class CurriculumTreeResponse(BaseModel):
    subject_id: str
    topics: list[TopicNode]


# --- Notes ---

class NoteUpsert(BaseModel):
    title: str = ""
    content_markdown: str = ""


class NoteResponse(BaseModel):
    id: str
    subject_id: str
    subtopic_id: str
    title: str
    content_markdown: str
    source_path: str | None
    created_at: str
    updated_at: str


# --- Flashcards & SRS ---

class FlashcardCreate(BaseModel):
    id: str | None = None
    subject_id: str = Field(min_length=1)
    subtopic_id: str | None = None
    front: str = Field(min_length=1)
    back: str = Field(min_length=1)
    due_at: str | None = None


class FlashcardUpdate(BaseModel):
    subtopic_id: str | None = None
    front: str | None = Field(default=None, min_length=1)
    back: str | None = Field(default=None, min_length=1)
    archived: bool | None = None


class FlashcardResponse(BaseModel):
    id: str
    subject_id: str
    subtopic_id: str | None
    front: str
    back: str
    interval_days: int
    streak: int
    due_at: str | None
    last_score: float | None
    last_reviewed_at: str | None
    archived: bool
    created_at: str
    updated_at: str


class FlashcardReviewRequest(BaseModel):
    score: int = Field(ge=0, le=4)


class SchedulingDelta(BaseModel):
    score: int
    previous_streak: int
    new_streak: int
    previous_interval_days: int
    new_interval_days: int
    previous_due_at: str | None
    new_due_at: str


class FlashcardReviewResponse(BaseModel):
    card: FlashcardResponse
    delta: SchedulingDelta


# --- Glossaries ---

class GlossaryTermCreate(BaseModel):
    term: str = Field(min_length=1)
    term_key: str | None = None
    definition: str = Field(min_length=1)
    tier: GlossaryTier = "must-know"
    aliases: list[str] = Field(default_factory=list)
    avoid: list[AvoidTerm] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    used_in: list[str] = Field(default_factory=list)
    introduced_subtopic_id: str | None = None
    card_id: str | None = None


class GlossaryTermUpdate(BaseModel):
    term: str | None = Field(default=None, min_length=1)
    term_key: str | None = None
    definition: str | None = Field(default=None, min_length=1)
    tier: GlossaryTier | None = None
    aliases: list[str] | None = None
    avoid: list[AvoidTerm] | None = None
    source_ids: list[str] | None = None
    used_in: list[str] | None = None
    introduced_subtopic_id: str | None = None
    card_id: str | None = None
    archived: bool | None = None


class GlossaryTermResponse(BaseModel):
    id: int
    subject_id: str
    term_key: str
    term: str
    definition: str
    tier: str
    card_id: str | None
    introduced_subtopic_id: str | None
    archived: bool
    aliases: list[str]
    avoid: list[AvoidTerm]
    source_ids: list[str]
    used_in: list[str]
    created_at: str
    updated_at: str


class GlossaryResponse(BaseModel):
    subject_id: str
    schema_version: int
    updated_at: str | None
    terms: list[GlossaryTermResponse]


# --- Sources ---

class SourceCreate(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    attach_existing: bool = False
    authority_type: AuthorityType | None = None
    evidence_quality: EvidenceQuality | None = None
    status: SourceStatus = "active"
    title: str = ""
    url: str | None = None
    accessed_at: str | None = None
    reviewed_at: str | None = None
    review_by: str | None = None
    implementation: str | None = None
    license_name: str | None = None
    legacy: bool = False
    apis: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)


class SourceUpdate(BaseModel):
    authority_type: AuthorityType | None = None
    evidence_quality: EvidenceQuality | None = None
    status: SourceStatus | None = None
    title: str | None = None
    url: str | None = None
    accessed_at: str | None = None
    reviewed_at: str | None = None
    review_by: str | None = None
    implementation: str | None = None
    license_name: str | None = None
    legacy: bool | None = None
    apis: list[str] | None = None
    capabilities: list[str] | None = None
    topics: list[str] | None = None


class SourceResponse(BaseModel):
    id: str
    authority_type: str
    evidence_quality: str
    status: str
    title: str
    url: str | None
    accessed_at: str | None
    reviewed_at: str | None
    review_by: str | None
    implementation: str | None
    license_name: str | None
    legacy: bool
    apis: list[str]
    capabilities: list[str]
    topics: list[str]
    subject_ids: list[str]
    created_at: str
    updated_at: str


# --- Sessions ---

class SessionCreate(BaseModel):
    id: str | None = None
    subject_id: str = Field(min_length=1)
    mode: str = Field(min_length=1, max_length=64)
    targets: list[str] = Field(default_factory=list)
    provider_id: str | None = None
    model_id: str | None = None


class SessionUpdate(BaseModel):
    mode: str | None = Field(default=None, min_length=1, max_length=64)
    targets: list[str] | None = None
    summary: str | None = None


class SessionResponse(BaseModel):
    id: str
    subject_id: str
    mode: str
    targets: list[str]
    status: str
    provider_id: str | None
    model_id: str | None
    thread_id: str | None
    started_at: str
    ended_at: str | None
    closed_at: str | None
    active_seconds: float
    wall_seconds: float
    summary: str | None
    created_at: str
    updated_at: str
