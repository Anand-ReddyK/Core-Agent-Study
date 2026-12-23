"""Shared Learn/Revise teaching plan, response budget, and continuation signal."""

from __future__ import annotations

from app.policy import DEFAULT_RESPONSE_POLICY

CONTINUATION_MARKER = "[[continue]]"


def response_budget_words() -> tuple[int, int, int]:
    ordinary = DEFAULT_RESPONSE_POLICY.get("ordinary_answer") or {}
    worked = DEFAULT_RESPONSE_POLICY.get("worked_example") or {}
    return (
        int(ordinary.get("min_words", 150)),
        int(ordinary.get("max_words", 250)),
        int(worked.get("max_words", 350)),
    )


def teaching_pacing_prompt() -> str:
    min_words, max_words, worked_max = response_budget_words()
    return (
        "## Compact Teaching Plan and Chunk Pacing\n"
        "- Keep a compact teaching plan with meaningful breakpoints (for example: core mechanism, "
        "worked example, contrast, quick check) and teach one chunk at a time rather than dumping "
        "multiple chunks in one reply.\n"
        f"- Keep an ordinary reply to {min_words}–{max_words} words. A worked example may run up "
        f"to {worked_max} words.\n"
        "- End at a meaningful breakpoint within the budget instead of padding; never clip a "
        "streamed explanation mid-sentence to enforce the budget.\n"
        "- When another chunk remains, explicitly ask the learner to continue (they can press "
        "**Continue** or ask their own question) and end the reply with the exact final line "
        f"`{CONTINUATION_MARKER}`. The workspace turns this explicit continuation signal into a "
        "**Continue** action and hides the marker. Omit the marker when the topic is complete, "
        "when asking the learner to answer a check, or while waiting for assessment confirmation.\n"
        "- When the learner sends **Continue**, advance to the next chunk from your compact plan at "
        "the chosen breakpoint without repeating the previous chunk. Free-form learner questions "
        "take priority.\n"
        "- Format Markdown cleanly: place every heading on its own line after a blank line, never "
        "append a heading mid-line or mid-sentence, and preserve literal code in fenced blocks or "
        "inline code.\n"
    )
