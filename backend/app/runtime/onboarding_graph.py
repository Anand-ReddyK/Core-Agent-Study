"""Compatibility import for the Subject authoring Builder graph."""

from app.features.subject_authoring.onboarding_graph import (
    OnboardingState,
    build_onboarding_graph,
)

__all__ = ["OnboardingState", "build_onboarding_graph"]
