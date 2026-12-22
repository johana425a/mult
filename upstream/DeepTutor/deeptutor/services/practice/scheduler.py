"""Calendar helpers and the rating vocabulary of the practice surface.

Scheduling itself is not done here. Every review, on every surface, is one
piece of evidence for :class:`deeptutor.learning.scheduler.SpacedRepetitionScheduler`
(ADR 0019). This module only maps a learner's self-rating onto that evidence.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DAY = 86400
Rating = Literal["again", "hard", "good", "easy"]

# result + quality fed to the shared retention scheduler. ``hard`` is a pass
# with effort (quality just above the scheduler's failure line), so it grows
# stability a little; ``again`` is a lapse.
RATING_EVIDENCE: dict[str, tuple[str, float]] = {
    "again": ("incorrect", 0.0),
    "hard": ("partial", 0.6),
    "good": ("correct", 0.85),
    "easy": ("correct", 1.0),
}


def rating_evidence(rating: str) -> tuple[str, float]:
    try:
        return RATING_EVIDENCE[rating]
    except KeyError as exc:
        raise ValueError("Unknown review rating") from exc


def day_bounds(timezone: str, now: float) -> tuple[float, float]:
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("Unknown timezone") from exc
    today = datetime.fromtimestamp(now, zone).date()
    # Construct both midnights: a local day is not necessarily 24 hours (DST).
    return (
        datetime.combine(today, time.min, zone).timestamp(),
        datetime.combine(today + timedelta(days=1), time.min, zone).timestamp(),
    )
