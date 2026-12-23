"""Side Questions: same-conversation detours with durable grouping, freeze, and titles."""

from .groups import (
    SIDE_QUESTION_GROUPS_KEY,
    SIDE_QUESTION_TITLE_SETTING_KEY,
    build_side_question_model_content,
    derive_side_question_title,
    freeze_after_successful_main_stream,
    freeze_side_question_groups,
    generate_side_question_title,
    get_side_question_title_settings,
    list_side_question_groups,
    normalize_side_question_quote,
    prepare_side_question_group,
    requested_side_question,
    resume_side_question_metadata,
    set_side_question_title_settings,
    side_turn_metadata,
    update_side_question_group_title,
)

__all__ = [
    "SIDE_QUESTION_GROUPS_KEY",
    "SIDE_QUESTION_TITLE_SETTING_KEY",
    "build_side_question_model_content",
    "derive_side_question_title",
    "freeze_after_successful_main_stream",
    "freeze_side_question_groups",
    "generate_side_question_title",
    "get_side_question_title_settings",
    "list_side_question_groups",
    "normalize_side_question_quote",
    "prepare_side_question_group",
    "requested_side_question",
    "resume_side_question_metadata",
    "set_side_question_title_settings",
    "side_turn_metadata",
    "update_side_question_group_title",
]
