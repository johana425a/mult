"""The learning service's use of ``integration.database_rescue`` (ADR 0025).

It names what a damaged file held and keeps the reports that the learner has
not seen yet, with those of the gateway.
"""

from __future__ import annotations

from collections.abc import Callable
import logging
import os
from pathlib import Path
import time
from typing import Any

from integration import database_rescue as rescue
from integration.database_rescue import is_damaged, is_waiting, noticing_damage, repeated

logger = logging.getLogger(__name__)


def prepared(
    path: Path, prepare: Callable[[], None], what: str, mend: rescue.Mend | None = None
) -> None:
    """``rescue.prepared`` for a file whose loss the learner has to know about.

    ``what`` names the content for the page (web/lib/rescued-files.ts).
    """
    rescue.prepared(
        path, prepare, mend, lambda entry: rescue.add_report(_own_reports(), {**entry, "what": what})
    )


def report_lost_file(kept: Path, what: str) -> None:
    """Tell the learner about a damaged file of which nothing came back."""
    try:
        rescue.add_report(
            _own_reports(),
            {"time": time.time(), "what": what, "kept": str(kept), "saved": {}, "gaps": 1},
        )
    except OSError:
        logger.exception("The report on a damaged file could not be saved")


def _own_reports() -> Path:
    from deeptutor.multi_user.paths import get_account_path_service

    return get_account_path_service().get_runtime_state_dir() / rescue.REPORTS


def _report_files() -> list[Path]:
    """The reports of this service and those of the gateway (portal/storage.py)."""
    root = os.environ.get("DEEPSTEAM_STATE_ROOT")
    return [_own_reports(), *([Path(root) / "data" / rescue.REPORTS] if root else [])]


def rescued_files() -> list[dict[str, Any]]:
    """Replaced files that the learner has not read about yet."""
    return [entry for file in _report_files() for entry in rescue.reports(file)]


def forget_rescued_files(seen: list[str]) -> None:
    """The learner has read about these. The kept copies of the damaged files stay."""
    for file in _report_files():
        rescue.forget_reports(file, seen)


__all__ = [
    "forget_rescued_files",
    "is_damaged",
    "is_waiting",
    "noticing_damage",
    "prepared",
    "repeated",
    "report_lost_file",
    "rescued_files",
]
