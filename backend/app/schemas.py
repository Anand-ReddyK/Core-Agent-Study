"""Pydantic request and response contracts for the Workbench REST API."""

from typing import Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_serializer,
    model_validator,
)

from app.domain.providers import SLUG_PATTERN, validate_http_url
from app.interactions import Interaction, InteractionRef
from app.policy import DEFAULT_STUDY_CADENCE
from app.progress import ProgressRevision, ProgressSnapshot

SubtopicTier = Literal["core", "prepared", "expert"]
GlossaryTier = Literal["must-know", "recognise", "incidental"]
SessionStatus = Literal["active", "paused", "closed"]
SessionMode = Literal["learn", "research", "revise", "interview", "study", "visualize"]
LessonPageReason = Literal["on_demand", "manual_refresh", "low_score_auto"]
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


def _validate_http_url(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    return validate_http_url(value)


def _reject_explicit_nulls(model: BaseModel, non_nullable_fields: tuple[str, ...]) -> BaseModel:
    for field_name in non_nullable_fields:
        if field_name in model.model_fields_set and getattr(model, field_name) is None:
            raise ValueError(f"Field '{field_name}' cannot be null")
    return model


def _clean_mission_bullet_list(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError("Mission bullets must be an array of strings.")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError("Mission bullet entries must be strings.")
        text = item.strip()
        if not text:
            raise ValueError("Mission bullet entries must be non-empty.")
        if len(text) > 1_000:
            raise ValueError("Mission bullet entries must be at most 1000 characters.")
        cleaned.append(text)
    if len(cleaned) > 50:
        raise ValueError("Mission sections may contain at most 50 bullets.")
    return cleaned


def _clean_optional_glossary_text(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Glossary text fields must be strings.")
    text = value.strip()
    return text or None


class SubjectGoal(BaseModel):
    model_config = ConfigDict(extra="allow")

    why: str = ""
    purpose: str = ""
    success_looks_like: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    out_of_scope: list[str] = Field(default_factory=list)
    urgency: str = "medium"
    target_depth: str = "practical"
    target_date: str | None = None
    coaching_profile: str = ""
    legacy_default_target: str | None = None

    @field_validator("why", "purpose", mode="before")
    @classmethod
    def _clean_mission_text(cls, value: Any) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise ValueError("Mission fields must be strings.")
        return value.strip()

    @field_validator("success_looks_like", "constraints", "out_of_scope", mode="before")
    @classmethod
    def _clean_mission_lists(cls, value: Any) -> list[str]:
        return _clean_mission_bullet_list(value)

    @field_validator("urgency", "target_depth", "coaching_profile", mode="before")
    @classmethod
    def _clean_legacy_goal_text(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("target_date", "legacy_default_target", mode="before")
    @classmethod
    def _clean_optional_legacy_goal_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            text = value.strip()
            return text or None
        return value

    @model_validator(mode="after")
    def _sync_mission_alias(self) -> "SubjectGoal":
        why = self.why or self.purpose
        if len(why) > 4_000:
            raise ValueError("Mission why must be at most 4000 characters.")
        # Keep the compatibility alias in sync without marking omitted fields as provided.
        self.__dict__["why"] = why
        self.__dict__["purpose"] = why
        return self


class SubjectMission(BaseModel):
    why: str = Field(min_length=1, max_length=4_000)
    success_looks_like: list[str] = Field(min_length=1)
    constraints: list[str] = Field(default_factory=list)
    out_of_scope: list[str] = Field(default_factory=list)

    @field_validator("why", mode="before")
    @classmethod
    def _clean_why(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("Mission why must be a string.")
        text = value.strip()
        if not text:
            raise ValueError("Mission why is required.")
        return text

    @field_validator("success_looks_like", "constraints", "out_of_scope", mode="before")
    @classmethod
    def _clean_lists(cls, value: Any) -> list[str]:
        return _clean_mission_bullet_list(value)


class SubjectMissionPatch(BaseModel):
    why: str | None = None
    success_looks_like: list[str] | None = None
    constraints: list[str] | None = None
    out_of_scope: list[str] | None = None

    @field_validator("why", mode="before")
    @classmethod
    def _clean_optional_text(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Mission fields must be strings.")
        return value.strip()

    @field_validator("success_looks_like", "constraints", "out_of_scope", mode="before")
    @classmethod
    def _clean_optional_lists(cls, value: Any) -> list[str] | None:
        if value is None:
            return None
        return _clean_mission_bullet_list(value)


class SubjectMissionUpdate(BaseModel):
    mission: SubjectMissionPatch | None = None
    why: str | None = None
    purpose: str | None = None
    success_looks_like: list[str] | None = None
    constraints: list[str] | None = None
    out_of_scope: list[str] | None = None
    urgency: str | None = None
    target_depth: str | None = None
    target_date: str | None = None
    coaching_profile: str | None = None
    legacy_default_target: str | None = None
    confirm: bool = Field(
        default=False,
        validation_alias=AliasChoices("confirm", "confirm_mission_change", "confirmed"),
    )

    @field_validator("why", "purpose", mode="before")
    @classmethod
    def _clean_optional_text(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Mission fields must be strings.")
        return value.strip()

    @field_validator("success_looks_like", "constraints", "out_of_scope", mode="before")
    @classmethod
    def _clean_optional_lists(cls, value: Any) -> list[str] | None:
        if value is None:
            return None
        return _clean_mission_bullet_list(value)


class SubjectMissionResponse(BaseModel):
    subject_id: str
    mission: SubjectGoal
    goal: SubjectGoal
    markdown: str
    mission_markdown: str
    updated_at: str


class StudyCadence(BaseModel):
    frequency: str = DEFAULT_STUDY_CADENCE["frequency"]
    target_session_minutes: int = Field(
        default=DEFAULT_STUDY_CADENCE["target_session_minutes"], ge=5, le=240
    )
    days_between_nudges: int = Field(
        default=DEFAULT_STUDY_CADENCE["days_between_nudges"], ge=1, le=90
    )
    preferred_days: list[str] = Field(
        default_factory=lambda: list(DEFAULT_STUDY_CADENCE["preferred_days"])
    )
    sessions_per_week: int | None = Field(default=None, ge=1, le=28)
    short_session_minutes: int | None = Field(default=None, ge=5, le=240)
    long_session_minutes: int | None = Field(default=None, ge=5, le=360)

    @model_serializer(mode="wrap")
    def _omit_unset_optional_nulls(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        return {key: value for key, value in data.items() if value is not None}


class MasteryMilestoneDef(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=120)
    description: str = ""
    default_level: float = Field(default=2.0, ge=1.0, le=4.0)
    tier_thresholds: dict[str, float] = Field(default_factory=dict)
    subtopic_thresholds: dict[str, float] = Field(default_factory=dict)
    order: int | None = None
    is_default: bool | None = None
    opt_in: bool | None = None
    gate_pass_score: float | None = Field(default=None, ge=0.0, le=4.0)
    min_spacing_days: int | None = Field(default=None, ge=0)
    requires_prepared_evidence: int | None = Field(default=None, ge=0)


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
    confirm: bool = Field(
        default=False,
        validation_alias=AliasChoices("confirm", "confirm_mission_change", "confirmed"),
    )

    @model_validator(mode="after")
    def _no_nulls(self) -> "SubjectUpdate":
        return _reject_explicit_nulls(
            self, ("title", "description", "order_index", "goal", "cadence", "milestones")
        )


class SubjectResponse(BaseModel):
    id: str
    title: str
    description: str
    order_index: int
    goal: SubjectGoal
    cadence: StudyCadence
    milestones: list[MasteryMilestoneDef]
    stats: SubjectStats
    mission_markdown: str = ""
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
    local_path: str | None = None
    accessed_at: str | None = None
    reviewed_at: str | None = None
    review_by: str | None = None
    implementation: str | None = None
    license_name: str | None = None
    legacy: bool = False
    apis: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        return _validate_http_url(value)

    @field_validator("local_path", mode="before")
    @classmethod
    def _clean_local_path(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("local_path must be a string")
        return value.strip() or None


class ImportSubtopicItem(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    order_index: int | None = None
    tier: SubtopicTier = "core"
    outcomes: dict[str, str] = Field(default_factory=dict)
    source_ids: list[str] = Field(default_factory=list)
    prerequisites: list[str] = Field(default_factory=list)


class ImportTopicItem(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    order_index: int | None = None
    subtopics: list[ImportSubtopicItem] = Field(default_factory=list)


class ImportFlashcardItem(BaseModel):
    id: str | None = None
    subtopic_id: str | None = None
    front: str = Field(min_length=1)
    back: str = Field(min_length=1)
    interval_days: int = Field(default=0, ge=0)
    streak: int = Field(default=0, ge=0)
    due_at: str | None = None


class ImportGlossaryTermItem(BaseModel):
    term: str = Field(min_length=1)
    term_key: str | None = None
    definition: str = Field(min_length=1)
    tier: GlossaryTier = "must-know"
    cluster: str | None = Field(default=None, max_length=200)
    ambiguity_note: str | None = Field(default=None, max_length=2_000)
    aliases: list[str] = Field(default_factory=list)
    avoid: list[AvoidTerm] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    used_in: list[str] = Field(default_factory=list)
    introduced_subtopic_id: str | None = None
    card_id: str | None = None

    @field_validator("cluster", "ambiguity_note", mode="before")
    @classmethod
    def _clean_optional_text(cls, value: Any) -> str | None:
        return _clean_optional_glossary_text(value)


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

    @model_validator(mode="after")
    def _no_nulls(self) -> "TopicUpdate":
        return _reject_explicit_nulls(self, ("title", "description", "order_index"))


class SubtopicCreate(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    subject_id: str = Field(min_length=1)
    topic_id: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    order_index: int = 0
    tier: SubtopicTier = "core"
    outcomes: dict[str, str] = Field(default_factory=dict)
    source_ids: list[str] = Field(default_factory=list)


class SubtopicUpdate(BaseModel):
    topic_id: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    order_index: int | None = None
    tier: SubtopicTier | None = None
    outcomes: dict[str, str] | None = None
    source_ids: list[str] | None = None
    archived: bool | None = None

    @model_validator(mode="after")
    def _no_nulls(self) -> "SubtopicUpdate":
        return _reject_explicit_nulls(
            self,
            ("topic_id", "title", "description", "order_index", "tier", "outcomes", "source_ids", "archived"),
        )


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


# --- Learning Records ---

class LearningRecordSummary(BaseModel):
    id: str
    record_number: int
    display_number: str
    display_id: str
    slug: str
    title: str
    status: str


class LearningRecordResponse(BaseModel):
    id: str
    subject_id: str
    record_number: int
    slug: str
    display_number: str
    display_id: str
    title: str
    what_learned: str
    teaching_implication: str
    evidence_ids: list[str]
    session_ids: list[str]
    subtopic_ids: list[str]
    outcome_ids: list[str]
    record_type: str
    source: str
    status: str
    superseded_by_id: str | None
    supersedes_id: str | None
    author: str
    provenance: dict[str, Any]
    data: dict[str, Any]
    created_at: str
    updated_at: str


class LearningRecordDetailResponse(LearningRecordResponse):
    superseded_by: LearningRecordSummary | None = None
    supersedes: LearningRecordSummary | None = None
    chain: list[LearningRecordSummary] = Field(default_factory=list)


# --- Visual Artifacts ---

class VisualArtifactCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    subtopic_id: str | None = None
    html_content: str = Field(min_length=1)
    css_content: str = ""
    js_content: str = ""
    shared_css_tokens_enabled: bool = True

    @field_validator("title", "html_content")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class VisualArtifactUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    subtopic_id: str | None = None
    html_content: str | None = Field(default=None, min_length=1)
    css_content: str | None = None
    js_content: str | None = None
    shared_css_tokens_enabled: bool | None = None

    @field_validator("title", "html_content")
    @classmethod
    def _not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value

    @model_validator(mode="after")
    def _no_nulls(self) -> "VisualArtifactUpdate":
        return _reject_explicit_nulls(
            self,
            (
                "title",
                "description",
                "html_content",
                "css_content",
                "js_content",
                "shared_css_tokens_enabled",
            ),
        )


class VisualArtifactResponse(BaseModel):
    artifact_id: str
    subject_id: str
    subtopic_id: str | None = None
    title: str
    description: str
    html_content: str
    css_content: str
    js_content: str
    shared_css_tokens_enabled: bool
    created_at: str
    updated_at: str


# --- Lesson Pages ---

class LessonPageListItemResponse(BaseModel):
    subtopic_id: str
    subject_id: str
    subtopic_title: str
    generated_reason: LessonPageReason | str
    updated_at: str


class LessonPageResponse(BaseModel):
    subtopic_id: str
    subject_id: str
    subtopic_title: str = ""
    summary_markdown: str
    embedded_artifact_ids: list[str] = Field(default_factory=list)
    anchor_ids: list[str] = Field(default_factory=list)
    embedded_artifacts: list[VisualArtifactResponse] = Field(default_factory=list)
    anchors: list[dict[str, Any]] = Field(default_factory=list)
    generated_reason: LessonPageReason | str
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

    @model_validator(mode="after")
    def _no_nulls(self) -> "FlashcardUpdate":
        return _reject_explicit_nulls(self, ("front", "back", "archived"))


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
    cluster: str | None = Field(default=None, max_length=200)
    ambiguity_note: str | None = Field(default=None, max_length=2_000)
    aliases: list[str] = Field(default_factory=list)
    avoid: list[AvoidTerm] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    used_in: list[str] = Field(default_factory=list)
    introduced_subtopic_id: str | None = None
    card_id: str | None = None

    @field_validator("cluster", "ambiguity_note", mode="before")
    @classmethod
    def _clean_optional_text(cls, value: Any) -> str | None:
        return _clean_optional_glossary_text(value)


class GlossaryTermUpdate(BaseModel):
    term: str | None = Field(default=None, min_length=1)
    term_key: str | None = None
    definition: str | None = Field(default=None, min_length=1)
    tier: GlossaryTier | None = None
    cluster: str | None = Field(default=None, max_length=200)
    ambiguity_note: str | None = Field(default=None, max_length=2_000)
    aliases: list[str] | None = None
    avoid: list[AvoidTerm] | None = None
    source_ids: list[str] | None = None
    used_in: list[str] | None = None
    introduced_subtopic_id: str | None = None
    card_id: str | None = None
    archived: bool | None = None

    @field_validator("cluster", "ambiguity_note", mode="before")
    @classmethod
    def _clean_optional_text(cls, value: Any) -> str | None:
        return _clean_optional_glossary_text(value)

    @model_validator(mode="after")
    def _no_nulls(self) -> "GlossaryTermUpdate":
        return _reject_explicit_nulls(
            self,
            (
                "term",
                "term_key",
                "definition",
                "tier",
                "aliases",
                "avoid",
                "source_ids",
                "used_in",
                "archived",
            ),
        )


class GlossaryTermResponse(BaseModel):
    id: int
    subject_id: str
    term_key: str
    term: str
    definition: str
    tier: str
    cluster: str | None
    ambiguity_note: str | None
    card_id: str | None
    introduced_subtopic_id: str | None
    introduced_session_id: str | None
    introduced_timestamp: str | None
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
    local_path: str | None = None
    accessed_at: str | None = None
    reviewed_at: str | None = None
    review_by: str | None = None
    implementation: str | None = None
    license_name: str | None = None
    legacy: bool = False
    apis: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        return _validate_http_url(value)

    @field_validator("local_path", mode="before")
    @classmethod
    def _clean_local_path(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("local_path must be a string")
        return value.strip() or None


class SourceUpdate(BaseModel):
    authority_type: AuthorityType | None = None
    evidence_quality: EvidenceQuality | None = None
    status: SourceStatus | None = None
    title: str | None = None
    url: str | None = None
    local_path: str | None = None
    accessed_at: str | None = None
    reviewed_at: str | None = None
    review_by: str | None = None
    implementation: str | None = None
    license_name: str | None = None
    legacy: bool | None = None
    apis: list[str] | None = None
    capabilities: list[str] | None = None
    topics: list[str] | None = None

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        return _validate_http_url(value)

    @field_validator("local_path", mode="before")
    @classmethod
    def _clean_local_path(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("local_path must be a string")
        return value.strip() or None

    @model_validator(mode="after")
    def _no_nulls(self) -> "SourceUpdate":
        return _reject_explicit_nulls(
            self,
            (
                "authority_type",
                "evidence_quality",
                "status",
                "title",
                "legacy",
                "apis",
                "capabilities",
                "topics",
            ),
        )


class SourceResponse(BaseModel):
    id: str
    authority_type: str
    evidence_quality: str
    status: str
    title: str
    url: str | None
    local_path: str | None = None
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


# --- Subject Resources and Gaps ---

ResourceKind = Literal["knowledge", "wisdom"]
ResourceGapStatus = Literal["open", "covered"]


def _clean_required_resource_text(value: Any, label: str, *, max_length: int = 4_000) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{label} is required")
    if len(text) > max_length:
        raise ValueError(f"{label} must be at most {max_length} characters")
    return text


def _clean_optional_resource_text(value: Any, label: str, *, max_length: int = 4_000) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    text = value.strip()
    if len(text) > max_length:
        raise ValueError(f"{label} must be at most {max_length} characters")
    return text or None


class ResourceCreate(BaseModel):
    source_id: str = Field(min_length=1, max_length=120)
    kind: ResourceKind
    annotation: str = Field(min_length=1, max_length=4_000)
    when_to_use: str | None = Field(default=None, max_length=4_000)
    community_opt_out_note: str | None = Field(default=None, max_length=4_000)
    order_index: int | None = None
    archived: bool = False

    @field_validator("annotation", mode="before")
    @classmethod
    def _clean_annotation(cls, value: Any) -> str:
        return _clean_required_resource_text(value, "annotation")

    @field_validator("when_to_use", "community_opt_out_note", mode="before")
    @classmethod
    def _clean_optional(cls, value: Any, info: Any) -> str | None:
        return _clean_optional_resource_text(value, info.field_name)

    @model_validator(mode="after")
    def _wisdom_only_opt_out(self) -> "ResourceCreate":
        if self.kind != "wisdom" and self.community_opt_out_note is not None:
            raise ValueError("Community opt-out note is only allowed for wisdom resources.")
        return self


class ResourceUpdate(BaseModel):
    source_id: str | None = Field(default=None, min_length=1, max_length=120)
    kind: ResourceKind | None = None
    annotation: str | None = Field(default=None, min_length=1, max_length=4_000)
    when_to_use: str | None = Field(default=None, max_length=4_000)
    community_opt_out_note: str | None = Field(default=None, max_length=4_000)
    order_index: int | None = None
    archived: bool | None = None

    @field_validator("annotation", mode="before")
    @classmethod
    def _clean_annotation(cls, value: Any) -> str | None:
        if value is None:
            return None
        return _clean_required_resource_text(value, "annotation")

    @field_validator("when_to_use", "community_opt_out_note", mode="before")
    @classmethod
    def _clean_optional(cls, value: Any, info: Any) -> str | None:
        return _clean_optional_resource_text(value, info.field_name)

    @model_validator(mode="after")
    def _no_nulls(self) -> "ResourceUpdate":
        return _reject_explicit_nulls(
            self, ("source_id", "kind", "annotation", "order_index", "archived")
        )

    @model_validator(mode="after")
    def _wisdom_only_opt_out(self) -> "ResourceUpdate":
        if self.kind == "knowledge" and self.community_opt_out_note is not None:
            raise ValueError("Community opt-out note is only allowed for wisdom resources.")
        return self


class ResourceResponse(BaseModel):
    id: str
    subject_id: str
    source_id: str
    kind: str
    annotation: str
    when_to_use: str | None
    community_opt_out_note: str | None
    read_excerpt: str | None
    read_excerpt_fetched_at: str | None
    read_excerpt_checksum: str | None
    order_index: int
    archived: bool
    created_at: str
    updated_at: str


class ResourceGapCreate(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    description: str = Field(default="", max_length=4_000)
    status: ResourceGapStatus = "open"
    resolving_resource_id: str | None = None
    order_index: int | None = None

    @field_validator("title", mode="before")
    @classmethod
    def _clean_title(cls, value: Any) -> str:
        return _clean_required_resource_text(value, "title", max_length=240)

    @field_validator("description", mode="before")
    @classmethod
    def _clean_description(cls, value: Any) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise ValueError("description must be a string")
        text = value.strip()
        if len(text) > 4_000:
            raise ValueError("description must be at most 4000 characters")
        return text


class ResourceGapUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = Field(default=None, max_length=4_000)
    status: ResourceGapStatus | None = None
    resolving_resource_id: str | None = None
    order_index: int | None = None

    @field_validator("title", mode="before")
    @classmethod
    def _clean_title(cls, value: Any) -> str | None:
        if value is None:
            return None
        return _clean_required_resource_text(value, "title", max_length=240)

    @field_validator("description", mode="before")
    @classmethod
    def _clean_description(cls, value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("description must be a string")
        text = value.strip()
        if len(text) > 4_000:
            raise ValueError("description must be at most 4000 characters")
        return text

    @model_validator(mode="after")
    def _no_nulls(self) -> "ResourceGapUpdate":
        return _reject_explicit_nulls(self, ("title", "description", "status", "order_index"))


class ResourceGapResponse(BaseModel):
    id: str
    subject_id: str
    title: str
    description: str
    status: str
    resolving_resource_id: str | None
    order_index: int
    created_at: str
    updated_at: str


# --- Sessions ---

class SessionCreate(BaseModel):
    id: str | None = None
    subject_id: str = Field(min_length=1)
    mode: SessionMode
    targets: list[str] = Field(default_factory=list)
    provider_id: str | None = None
    model_id: str | None = None

    @field_validator("mode", mode="before")
    @classmethod
    def _normalize_mode(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value


class SessionUpdate(BaseModel):
    mode: SessionMode | None = None
    targets: list[str] | None = None
    summary: str | None = None
    provider_id: str | None = None
    model_id: str | None = None

    @field_validator("mode", mode="before")
    @classmethod
    def _normalize_mode(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _no_nulls(self) -> "SessionUpdate":
        return _reject_explicit_nulls(self, ("mode", "targets"))


class ActiveRunOut(BaseModel):
    run_id: str
    stream_cursor: str | None = None
    status: str
    current_stage: dict[str, Any] | None = None
    stages: list[dict[str, Any]] = Field(default_factory=list)
    started_at: str
    provider_id: str | None = None
    model_id: str | None = None


class SessionStopResponse(BaseModel):
    session_id: str
    stopped: bool
    session_status: str
    run_status: str | None = None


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
    active_interval_started_at: str | None = None
    active_interval_remaining_seconds: float | None = None
    summary: str | None
    turn_count: int = 0
    is_running: bool = False
    active_stage: str | None = None
    created_at: str
    updated_at: str


class SessionTurnOut(BaseModel):
    id: str
    session_id: str
    role: str
    content: str
    thinking: str | None = None
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    provider_id: str | None = None
    model_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    position: int
    created_at: str


class SessionTurnsResponse(BaseModel):
    session_id: str
    thread_id: str | None = None
    session_status: str = "active"
    turns: list[SessionTurnOut]
    has_pending_interrupt: bool = False
    pending_interrupt: dict[str, Any] | None = None
    interactions: list[Interaction] = Field(default_factory=list)
    assessment_receipts: list[dict[str, Any]] = Field(default_factory=list)
    active_run: ActiveRunOut | None = None
    stalled_at: list[str] = Field(default_factory=list)
    run_recovery: dict[str, str] | None = None
    side_question_groups: list[dict[str, Any]] = Field(default_factory=list)
    progress: ProgressSnapshot | None = None
    progress_history: list[ProgressSnapshot] = Field(default_factory=list)


class SideQuestionQuoteInput(BaseModel):
    text: str = ""
    turn_id: str | None = None


class SideQuestionInput(BaseModel):
    group_id: str | None = None
    quote: SideQuestionQuoteInput | str | None = None


class LearnProviderFallback(BaseModel):
    provider_id: str = Field(pattern=SLUG_PATTERN)
    provider_updated_at: str = Field(min_length=1, max_length=64)
    model_id: str = Field(min_length=1, max_length=256)
    subject_id: str = Field(min_length=1, max_length=128)
    data_scope: Literal["learn_session_context"]
    capabilities: list[Literal["tool_calling", "structured_output"]] = Field(min_length=1, max_length=2)
    max_estimated_cost_usd: float = Field(gt=0, allow_inf_nan=False)


class ChatStreamRequest(BaseModel):
    session_id: str = Field(min_length=1)
    message: str = ""
    provider_id: str | None = None
    model_id: str | None = None
    topic_id: str | None = None
    subtopic_ids: list[str] | None = None
    local_paths: list[str] | None = None
    artifact_id: str | None = None
    resume_checkpoint: bool = False
    opener: bool = False
    side_question: SideQuestionInput | None = None
    side_question_group_id: str | None = None
    quote: SideQuestionQuoteInput | str | None = None
    provider_fallback: LearnProviderFallback | None = None

    @model_validator(mode="after")
    def _require_message_for_learner_turn(self) -> "ChatStreamRequest":
        if not self.opener and not self.message.strip():
            raise ValueError("message must not be empty unless starting a Learn opener")
        return self


class ChatResumeRequest(BaseModel):
    session_id: str = Field(min_length=1)
    value: Any
    provider_id: str | None = None
    model_id: str | None = None
    provider_fallback: LearnProviderFallback | None = None
    expected_progress: ProgressRevision | None = None
    interaction: InteractionRef | None = None


# --- Onboarding ---

class OnboardingStreamRequest(BaseModel):
    thread_id: str | None = None
    prompt: str = Field(min_length=1)
    goal: str | dict[str, Any] | None = None
    milestones: str | list[dict[str, Any]] | list[str] | None = None
    cadence: str | dict[str, Any] | None = None
    use_web_search: bool = False
    local_paths: list[str] | None = None
    provider_id: str | None = None
    model_id: str | None = None


class OnboardingResumeRequest(BaseModel):
    thread_id: str = Field(min_length=1)
    interrupt_id: str | None = None
    interaction: InteractionRef | None = None
    value: Any
    provider_id: str | None = None
    model_id: str | None = None


class OnboardingStateResponse(BaseModel):
    thread_id: str
    has_pending_interrupt: bool = False
    pending_interrupt: dict[str, Any] | None = None
    created_subject_id: str | None = None
    cancelled: bool = False
    summary: str | None = None
    search_errors: list[dict[str, Any]] = Field(default_factory=list)
    validation_errors: list[str] = Field(default_factory=list)
    grounding_ready: bool = False
    search_primary_ok: bool = False
    read_sources: list[dict[str, Any]] = Field(default_factory=list)


# --- Subject Drafts ---

class SubjectDraftCreateRequest(BaseModel):
    prompt: str | None = None
    message: str | None = None
    title: str | None = None
    description: str | None = None
    goal: Any = None
    milestones: Any = None
    cadence: Any = None
    use_web_search: bool | None = None
    local_paths: list[str] | None = None
    provider_id: str | None = None
    model_id: str | None = None


class SubjectDraftUpdateRequest(BaseModel):
    revision: int | None = None
    expected_revision: int | None = None
    draft: dict[str, Any] | None = None
    subject: dict[str, Any] | None = None
    topics: list[dict[str, Any]] | None = None
    sources: list[dict[str, Any]] | None = None
    section: str | None = None
    value: Any = None

    @property
    def expected_rev(self) -> int | None:
        return self.expected_revision if self.expected_revision is not None else self.revision


class SubjectDraftMessageRequest(BaseModel):
    draft_id: str | None = None
    message: str | None = None
    content: str | None = None
    prompt: str | None = None
    revision: int | None = None
    expected_revision: int | None = None
    action: str | None = None
    use_web_search: bool | None = None
    local_paths: list[str] | None = None
    provider_id: str | None = None
    model_id: str | None = None

    @property
    def message_text(self) -> str | None:
        for value in (self.message, self.content, self.prompt):
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None


class SubjectDraftResearchRequest(BaseModel):
    revision: int | None = None
    expected_revision: int | None = None
    use_web_search: bool | None = None
    local_paths: list[str] | None = None


class SubjectDraftProposalResolveRequest(BaseModel):
    revision: int | None = None
    expected_revision: int | None = None
    proposal_revision: int | None = Field(default=None, strict=True, ge=1)
    feedback: str | None = Field(default=None, max_length=4000)
    value: Any = None
    edited_value: Any = None
    proposed_value: Any = None
    source_ids: list[str] | None = None
    decision: str | None = None
    reason: str | None = None

    @property
    def expected_rev(self) -> int | None:
        return self.expected_revision if self.expected_revision is not None else self.revision

    def resolved_value(self) -> tuple[Any, bool]:
        for attr in ("value", "edited_value", "proposed_value"):
            if attr in self.model_fields_set:
                return getattr(self, attr), True
        return None, False

    def resolved_source_ids(self) -> tuple[list[str] | None, bool]:
        if "source_ids" in self.model_fields_set:
            return self.source_ids, True
        return None, False


class SubjectDraftDecisionRequest(BaseModel):
    decision: Literal["accept", "decline", "request_changes"]
    revision: int = Field(strict=True, ge=1)
    proposal_revision: int = Field(strict=True, ge=1)
    feedback: str = Field(default="", max_length=4000)
    value: Any = None
    source_ids: list[str] | None = None


class SubjectDraftCreateSubjectRequest(BaseModel):
    revision: int | None = Field(default=None, strict=True, ge=0)
    expected_revision: int | None = Field(default=None, strict=True, ge=0)

    @property
    def expected_rev(self) -> int | None:
        return self.expected_revision if self.expected_revision is not None else self.revision


# --- Subject Edits ---

class SubjectEditApplyRequest(SubjectDraftCreateSubjectRequest):
    review_fingerprint: str | None = Field(default=None, max_length=64)


class SubjectEditCreateRequest(BaseModel):
    subject_id: str | None = None
    message: str | None = None
    prompt: str | None = None
    use_web_search: bool | None = None
    local_paths: list[str] | None = None
    provider_id: str | None = None
    model_id: str | None = None

    @property
    def initial_prompt(self) -> str | None:
        for value in (self.message, self.prompt):
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None


class SubjectEditStreamRequest(SubjectDraftMessageRequest):
    subject_id: str | None = None
    edit_id: str | None = None
