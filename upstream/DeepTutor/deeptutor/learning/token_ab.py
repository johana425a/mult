"""Small A/B registry for token-saving changes.

The default is the optimized path. Setting ``DEEPSTEAM_TOKEN_AB=ab`` splits
sessions deterministically 50/50 between ``control`` and ``compact``; the
choice is stable for a session id, so the same conversation never flips
cohort mid-flight.

Counters persist outside the repository (``DEEPSTEAM_TOKEN_AB_STATS`` or
``~/.deepsteam/token-ab-stats.json``) so a backend restart does not erase the
comparison.
"""

from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

_COHORTS = ("control", "compact")
_LOCK = threading.Lock()
_DEFAULT_STATE = Path.home() / ".deepsteam" / "token-ab-stats.json"


def _state_path() -> Path:
    override = os.environ.get("DEEPSTEAM_TOKEN_AB_STATS", "").strip()
    return Path(override) if override else _DEFAULT_STATE


def _empty() -> dict[str, dict[str, int]]:
    return {name: {"calls": 0, "bytes": 0} for name in _COHORTS}


def _load() -> dict[str, dict[str, int]]:
    counters = _empty()
    try:
        raw = json.loads(_state_path().read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return counters
    cohorts = raw.get("cohorts") if isinstance(raw, dict) else None
    if not isinstance(cohorts, dict):
        return counters
    for name in _COHORTS:
        values = cohorts.get(name)
        if not isinstance(values, dict):
            continue
        counters[name]["calls"] = max(0, int(values.get("calls", 0) or 0))
        counters[name]["bytes"] = max(0, int(values.get("bytes", 0) or 0))
    return counters


_counters = _load()


def _save() -> None:
    path = _state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, delete=False
        ) as handle:
            json.dump({"cohorts": _counters}, handle, ensure_ascii=False)
            temp = Path(handle.name)
        temp.replace(path)
    except OSError:
        # Statistics must never break a tutoring turn.
        pass


def cohort_for(key: str) -> str:
    mode = os.environ.get("DEEPSTEAM_TOKEN_AB", "off").strip().lower()
    if mode not in {"ab", "on", "1", "true"}:
        return "compact"
    digest = sha256((key or "anonymous").encode("utf-8")).digest()
    return "control" if digest[0] % 2 == 0 else "compact"


def record_status(cohort: str, content: str) -> None:
    with _LOCK:
        counter = _counters.get(cohort)
        if counter is None:
            return
        counter["calls"] += 1
        counter["bytes"] += len(content.encode("utf-8"))
        _save()


def stats() -> dict[str, Any]:
    with _LOCK:
        counters = {name: dict(values) for name, values in _counters.items()}
    return {
        "mode": os.environ.get("DEEPSTEAM_TOKEN_AB", "off"),
        "cohorts": counters,
    }


__all__ = ["cohort_for", "record_status", "stats"]
