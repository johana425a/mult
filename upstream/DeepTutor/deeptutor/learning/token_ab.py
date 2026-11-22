"""Small A/B registry for token-saving changes.

The default is the optimized path. Setting ``DEEPSTEAM_TOKEN_AB=ab`` splits
sessions deterministically 50/50 between ``control`` and ``compact``; the
choice is stable for a session id, so the same conversation never flips
cohort mid-flight.
"""

from __future__ import annotations

from hashlib import sha256
import os
from typing import Any

_COHORTS = ("control", "compact")
_counters: dict[str, dict[str, int]] = {
    name: {"calls": 0, "bytes": 0} for name in _COHORTS
}


def cohort_for(key: str) -> str:
    mode = os.environ.get("DEEPSTEAM_TOKEN_AB", "off").strip().lower()
    if mode not in {"ab", "on", "1", "true"}:
        return "compact"
    digest = sha256((key or "anonymous").encode("utf-8")).digest()
    return "control" if digest[0] % 2 == 0 else "compact"


def record_status(cohort: str, content: str) -> None:
    counter = _counters.get(cohort)
    if counter is None:
        return
    counter["calls"] += 1
    counter["bytes"] += len(content.encode("utf-8"))


def stats() -> dict[str, Any]:
    return {
        "mode": os.environ.get("DEEPSTEAM_TOKEN_AB", "off"),
        "cohorts": {name: dict(values) for name, values in _counters.items()},
    }


__all__ = ["cohort_for", "record_status", "stats"]
