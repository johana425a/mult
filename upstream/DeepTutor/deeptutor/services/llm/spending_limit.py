"""The learner's own limit for the model cost of a month (ADR 0101).

Without a limit nothing is checked. With one, a turn or a background call that
would begin after the month's recorded cost has reached it does not begin. A
turn that is running is never cut off, so the month can end slightly above. A
model without a known price is neither counted nor held back.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime
import json
import logging
import math
from pathlib import Path
import sqlite3

from deeptutor.services.file_io import _atomic_replace, read_text

from .model_prices import price_of
from .usage_ledger import ledger_path

log = logging.getLogger(__name__)
HIGHEST = 100_000


class SpendingLimitReached(RuntimeError):
    """Names itself in its text as well: some layers pass on only that."""

    code = "spending_limit_reached"
    retryable = False

    def __init__(self) -> None:
        super().__init__("SPENDING_LIMIT_REACHED: The month's model cost has reached the limit in the settings.")


def _limit_path(ledger: Path) -> Path:
    return ledger.with_name("spending-limit.json")


def monthly_limit(ledger: Path | None = None) -> float | None:
    path = _limit_path(ledger or ledger_path())
    try:
        value = json.loads(read_text(path)).get("monthly_usd")
    except FileNotFoundError:
        return None
    except (OSError, ValueError, AttributeError):
        log.warning("The spending limit cannot be read")
        return None
    return float(value) if type(value) in (int, float) and math.isfinite(value) and value > 0 else None


def set_monthly_limit(value: float | None, ledger: Path | None = None) -> None:
    from deeptutor.utils.secret_files import ensure_private_directory

    path = _limit_path(ledger or ledger_path())
    if value is None:
        path.unlink(missing_ok=True)
        return
    if not 0 < value <= HIGHEST:
        raise ValueError("monthly_usd")
    ensure_private_directory(path.parent)
    draft = path.with_suffix(".new")
    draft.write_text(json.dumps({"monthly_usd": value}), encoding="utf-8")
    _atomic_replace(draft, path)


def spent_this_month(ledger: Path | None = None) -> float:
    """Recorded cost since the first of the month on this computer's calendar."""
    path = ledger or ledger_path()
    if not path.exists():
        return 0.0
    start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'llm_calls'").fetchone():
            return 0.0
        return float(conn.execute(
            "SELECT TOTAL(json_extract(usage_json, '$.cost_usd')) FROM llm_calls WHERE started_at >= ?",
            (start,)).fetchone()[0])


def check_spending(provider: str, model: str) -> None:
    """Raise :class:`SpendingLimitReached` when work with this model may not begin."""
    try:
        ledger = ledger_path()
        limit = monthly_limit(ledger)
        reached = limit is not None and price_of(provider, model) is not None and spent_this_month(ledger) >= limit
    except Exception:
        # The record serves the learner. A fault in it must not stop their work.
        log.exception("The spending limit was not checked")
        return
    if reached:
        raise SpendingLimitReached


def check_spending_for_turn() -> None:
    """The same for the model that is selected for the coming turn."""
    from .usage_identity import dispatch_usage_identity

    try:
        from .config import get_llm_config

        config = get_llm_config()
        identity = dispatch_usage_identity(config.model, config.provider_name)
    except Exception:
        # A turn without a usable model has its own failure.
        return
    check_spending(identity["resolved_provider_id"], identity["resolved_model_id"])
