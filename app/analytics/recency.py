"""Timezone-aware posting recency classification."""

from datetime import datetime, timedelta, timezone
from typing import Literal

RecencyBucket = Literal[
    "within_7_days",
    "days_8_to_30",
    "older_than_30_days",
    "missing_date",
    "future_dated",
]


def classify_posting_recency(
    posted_at: datetime | None,
    reference_now: datetime,
) -> RecencyBucket:
    """Classify a posting timestamp into an unambiguous recency bucket."""
    if posted_at is None:
        return "missing_date"

    ref = reference_now if reference_now.tzinfo else reference_now.replace(tzinfo=timezone.utc)
    ts = posted_at if posted_at.tzinfo else posted_at.replace(tzinfo=timezone.utc)

    if ts > ref + timedelta(hours=24):
        return "future_dated"

    age = ref - ts
    if age <= timedelta(days=7):
        return "within_7_days"
    if age <= timedelta(days=30):
        return "days_8_to_30"
    return "older_than_30_days"
