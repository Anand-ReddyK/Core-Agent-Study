"""Subject authoring feature: guided Builder, edits, and import rules."""

from app.features.subject_authoring.edits import (
    apply_subject_edit,
    create_edit_draft,
    discard_subject_edit,
    list_edit_states,
)
from app.features.subject_authoring.drafts import (
    active_citation_origins,
    active_citation_source_ids,
    apply_draft_patch,
    apply_research_result,
    build_creation_handoff,
    create_draft,
    create_subject_from_draft,
    load_draft_state,
    proposal_effective_citation_ids,
    read_replacement_candidates,
    resolve_proposal,
)
from app.features.subject_authoring.onboarding_graph import build_onboarding_graph
from app.features.subject_authoring.subject_import import (
    SubjectImportError,
    import_subject_atomic,
    import_subject_tx,
    normalize_onboarding_draft,
    validate_onboarding_draft,
)

__all__ = [
    "SubjectImportError",
    "active_citation_origins",
    "active_citation_source_ids",
    "apply_draft_patch",
    "apply_research_result",
    "apply_subject_edit",
    "build_creation_handoff",
    "build_onboarding_graph",
    "create_draft",
    "create_edit_draft",
    "create_subject_from_draft",
    "discard_subject_edit",
    "import_subject_atomic",
    "import_subject_tx",
    "list_edit_states",
    "load_draft_state",
    "normalize_onboarding_draft",
    "proposal_effective_citation_ids",
    "read_replacement_candidates",
    "resolve_proposal",
    "validate_onboarding_draft",
]
