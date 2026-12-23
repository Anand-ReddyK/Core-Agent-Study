"""Compatibility import for the Subject authoring routes."""

from app.features.subject_authoring.subjects import (
    _build_subject_response,
    _compute_stats_map,
    _row_to_subject,
    router,
)

__all__ = [
    "_build_subject_response",
    "_compute_stats_map",
    "_row_to_subject",
    "router",
]
