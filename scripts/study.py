#!/usr/bin/env python3
"""Agent-neutral recorder and recommendation engine for the CS learning project."""

from __future__ import annotations

from pathlib import Path

from study_lib.assessment import AssessmentMixin
from study_lib.cli import build_parser, comma_targets, main, print_json
from study_lib.common import (
    ACTION_SKILL,
    MODES,
    ROOT,
    active_seconds,
    append_jsonl,
    atomic_text,
    blank_progress,
    days_old,
    engaged_seconds,
    iso,
    load_json,
    now_utc,
    parse_time,
    write_json,
)
from study_lib.core import Study
from study_lib.curriculum import CurriculumMixin
from study_lib.exports import export_store
from study_lib.evidence import (
    EVIDENCE_CONTEXTS,
    EVIDENCE_MAPPING_VERSION,
    FOLLOW_UP_STATES,
    INDEPENDENCE_LEVELS,
    KINDS,
    SCENARIO_STATUSES,
    apply_evidence_recompute,
    build_evidence_records,
    evidence_policy,
    validate_evidence_state,
)
from study_lib.migration import (
    bootstrap_database,
    inventory_documents,
    migrate_root,
    parity_report,
)
from study_lib.dashboard import DashboardMixin
from study_lib.glossary import (
    GLOSSARY_TIERS,
    GlossaryMixin,
    canonical_term,
    empty_glossary,
    validate_glossary_document,
)
from study_lib.knowledge_packs import (
    KNOWLEDGE_PACK_SCHEMA_VERSION,
    PACK_STATUSES,
    REVIEW_DECISIONS,
    REVIEW_FINDING_SEVERITIES,
    KnowledgePackMixin,
    export_knowledge_packs_document,
    knowledge_pack_policy,
    pack_content_digest,
    pack_revision_digest,
    validate_knowledge_pack_policy,
    validate_pack_content,
    validate_pack_review_result,
)
from study_lib.preflight import (
    KNOWLEDGE_PACK_INTEGRATION_VERSION,
    PREFLIGHT_DEPTHS,
    PREFLIGHT_SCHEMA_VERSION,
    PreflightMixin,
    evidence_quality,
    resource_entries,
)
from study_lib.recorder import RecorderMixin
from study_lib.readiness import (
    READINESS_MODES,
    READINESS_SCHEMA_VERSION,
    ReadinessMixin,
    QUARANTINE_NOTE,
    canonical_term_id,
    normalize_ledger_id,
)
from study_lib.pacing import PacingMixin
from study_lib.store import StudyStore
from study_lib.sources import (
    AUTHORITY_TYPES,
    CLAIM_TYPES,
    SOURCE_STATUSES,
    build_source_record,
    evaluate_claim_support,
    export_sources_document,
    render_resources_markdown,
    source_freshness,
    validate_source_record,
)
from study_lib.storage import StorageMixin
from study_lib.verification import (
    ARTIFACT_EVIDENCE_SCHEMA_VERSION,
    CONTENT_STATUSES,
    CONTENT_TYPES,
    FINDING_SEVERITIES,
    FINDING_STATUSES,
    REVIEW_DECISIONS,
    REVIEW_RESULT_SCHEMA_VERSION,
    VERIFICATION_SCHEMA_VERSION,
    VerificationMixin,
    normalize_test_evidence,
    validate_review_result,
    verification_policy,
)

__all__ = [
    "ACTION_SKILL",
    "AssessmentMixin",
    "CurriculumMixin",
    "DashboardMixin",
    "EVIDENCE_CONTEXTS",
    "EVIDENCE_MAPPING_VERSION",
    "FOLLOW_UP_STATES",
    "GLOSSARY_TIERS",
    "GlossaryMixin",
    "INDEPENDENCE_LEVELS",
    "KINDS",
    "KNOWLEDGE_PACK_INTEGRATION_VERSION",
    "MODES",
    "PREFLIGHT_DEPTHS",
    "PREFLIGHT_SCHEMA_VERSION",
    "Path",
    "PreflightMixin",
    "KnowledgePackMixin",
    "PacingMixin",
    "KNOWLEDGE_PACK_SCHEMA_VERSION",
    "PACK_STATUSES",
    "REVIEW_FINDING_SEVERITIES",
    "export_knowledge_packs_document",
    "knowledge_pack_policy",
    "pack_content_digest",
    "pack_revision_digest",
    "validate_knowledge_pack_policy",
    "validate_pack_content",
    "validate_pack_review_result",
    "ROOT",
    "READINESS_MODES",
    "READINESS_SCHEMA_VERSION",
    "ReadinessMixin",
    "QUARANTINE_NOTE",
    "RecorderMixin",
    "canonical_term_id",
    "normalize_ledger_id",
    "SCENARIO_STATUSES",
    "ARTIFACT_EVIDENCE_SCHEMA_VERSION",
    "AUTHORITY_TYPES",
    "CLAIM_TYPES",
    "SOURCE_STATUSES",
    "build_source_record",
    "evaluate_claim_support",
    "export_sources_document",
    "render_resources_markdown",
    "source_freshness",
    "validate_source_record",
    "CONTENT_STATUSES",
    "CONTENT_TYPES",
    "FINDING_SEVERITIES",
    "FINDING_STATUSES",
    "REVIEW_DECISIONS",
    "REVIEW_RESULT_SCHEMA_VERSION",
    "VERIFICATION_SCHEMA_VERSION",
    "VerificationMixin",
    "StorageMixin",
    "Study",
    "StudyStore",
    "active_seconds",
    "append_jsonl",
    "atomic_text",
    "blank_progress",
    "bootstrap_database",
    "build_evidence_records",
    "build_parser",
    "canonical_term",
    "comma_targets",
    "days_old",
    "empty_glossary",
    "engaged_seconds",
    "evidence_policy",
    "evidence_quality",
    "export_store",
    "inventory_documents",
    "iso",
    "load_json",
    "main",
    "migrate_root",
    "now_utc",
    "parity_report",
    "parse_time",
    "print_json",
    "apply_evidence_recompute",
    "normalize_test_evidence",
    "resource_entries",
    "validate_review_result",
    "validate_evidence_state",
    "validate_glossary_document",
    "verification_policy",
    "write_json",
]


if __name__ == "__main__":
    raise SystemExit(main())
