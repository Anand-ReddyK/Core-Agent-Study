"""Subject authoring feature: Subject routes, guided Builder, and import rules."""

from app.features.subject_authoring.draft_routes import (
    onboarding_drafts_router,
    subject_drafts_router,
)
from app.features.subject_authoring.edit_routes import subject_edits_router
from app.features.subject_authoring.edits import (
    apply_subject_edit,
    create_edit_draft,
    list_edit_states,
)
from app.features.subject_authoring.drafts import (
    apply_draft_patch,
    apply_research_result,
    build_creation_handoff,
    create_draft,
    create_subject_from_draft,
    load_draft_state,
    resolve_proposal,
)
from app.features.subject_authoring.onboarding import router as onboarding_router
from app.features.subject_authoring.onboarding_graph import build_onboarding_graph
from app.features.subject_authoring.subject_import import (
    SubjectImportError,
    import_subject_atomic,
    import_subject_tx,
    normalize_onboarding_draft,
    validate_onboarding_draft,
)
from app.features.subject_authoring.subjects import router as subjects_router

__all__ = [
    "SubjectImportError",
    "apply_draft_patch",
    "apply_research_result",
    "apply_subject_edit",
    "build_creation_handoff",
    "build_onboarding_graph",
    "create_draft",
    "create_edit_draft",
    "create_subject_from_draft",
    "import_subject_atomic",
    "import_subject_tx",
    "list_edit_states",
    "load_draft_state",
    "normalize_onboarding_draft",
    "onboarding_drafts_router",
    "onboarding_router",
    "resolve_proposal",
    "subject_drafts_router",
    "subject_edits_router",
    "subjects_router",
    "validate_onboarding_draft",
]
