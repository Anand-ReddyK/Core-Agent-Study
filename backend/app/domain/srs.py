"""Spaced-repetition scheduling helpers matching legacy study math."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Mapping

DEFAULT_REVIEW_POLICY: dict[str, object] = {
    "base_interval_days_by_score": {
        "0": 1,
        "1": 1,
        "2": 3,
        "3": 7,
        "4": 14,
    },
    "streak_multiplier": 1.8,
    "maximum_interval_days": 60,
    "maximum_streak_for_interval": 10,
    "initial_interval_days": 1,
}


@dataclass(frozen=True)
class ReviewSchedule:
    streak: int
    interval_days: int
    due_at: str
    last_reviewed_at: str


def _to_iso_utc(dt: datetime) -> str:
    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def review_interval(score: float, streak: int, policy: Mapping[str, object] | None = None) -> int:
    review = policy or DEFAULT_REVIEW_POLICY
    default_buckets = DEFAULT_REVIEW_POLICY["base_interval_days_by_score"]
    buckets = review.get("base_interval_days_by_score")
    if not isinstance(buckets, Mapping):
        buckets = default_buckets
    bucket = str(max(0, min(4, int(round(float(score))))))
    base = float(buckets.get(bucket, default_buckets["0"]))
    if float(score) >= 2 and streak > 1:
        multiplier = float(
            review.get("streak_multiplier", DEFAULT_REVIEW_POLICY["streak_multiplier"])
        )
        max_streak = max(
            1,
            int(
                review.get(
                    "maximum_streak_for_interval",
                    DEFAULT_REVIEW_POLICY["maximum_streak_for_interval"],
                )
                or DEFAULT_REVIEW_POLICY["maximum_streak_for_interval"]
            ),
        )
        steps = max(0, min(int(streak) - 1, max_streak - 1))
        base *= multiplier**steps
    maximum = float(
        review.get("maximum_interval_days", DEFAULT_REVIEW_POLICY["maximum_interval_days"])
    )
    return int(min(maximum, max(1, int(round(base)))))


def apply_flashcard_review(
    *,
    streak: int,
    score: float,
    now: datetime | None = None,
    policy: Mapping[str, object] | None = None,
) -> ReviewSchedule:
    current = now if now is not None else datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    new_streak = (int(streak) + 1) if float(score) >= 2 else 0
    interval_days = review_interval(score, new_streak, policy=policy)
    due_at = _to_iso_utc(current + timedelta(days=interval_days))
    reviewed_at = _to_iso_utc(current)
    return ReviewSchedule(
        streak=new_streak,
        interval_days=interval_days,
        due_at=due_at,
        last_reviewed_at=reviewed_at,
    )
