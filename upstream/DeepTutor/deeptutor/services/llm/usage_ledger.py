"""Durable per-account LLM accounting, independent of conversations and UI entry points.

Only identifiers, timestamps and numeric measurements are stored. Prompts,
responses, credentials and endpoint URLs never enter this database.
"""

from __future__ import annotations

from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from typing import Any

from deeptutor.services.database_rescue import noticing_damage, prepared
from deeptutor.services.file_io import open_database

from .model_prices import call_cost
from .usage_identity import safe_usage_identifier

_CALL_FIELDS = frozenset(
    {
        "call_id",
        "model",
        "provider",
        "requested_model_id",
        "resolved_model_id",
        "resolved_provider_id",
        "response_model_id",
        "model_identity_source",
        "usage_source",
        "status",
        "estimated",
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
        "reasoning_tokens",
        "duration_seconds",
        "ttft_seconds",
        "generation_seconds",
        "tokens_per_second",
        "cache_hit_rate",
        "cost_usd",
    }
)


def ledger_path() -> Path:
    from deeptutor.multi_user.paths import get_owner_path_service

    return get_owner_path_service().get_user_root() / "usage.sqlite3"


def record_call(
    path: Path,
    call: dict[str, Any],
    *,
    started_at: float,
    session_id: str = "",
    turn_id: str = "",
    source: str = "",
) -> None:
    from deeptutor.utils.secret_files import ensure_private_directory, ensure_private_file

    ensure_private_directory(path.parent)
    stored = {k: v for k, v in call.items() if k in _CALL_FIELDS}
    for name in ("model", "provider", "requested_model_id", "resolved_model_id",
                 "resolved_provider_id", "response_model_id"):
        if name in stored:
            stored[name] = safe_usage_identifier(stored[name])
    if stored.get("model_identity_source") not in {"dispatch", "unknown"}:
        stored.pop("model_identity_source", None)
    if stored.get("usage_source") not in {"reported", "estimated"}:
        stored.pop("usage_source", None)
    # The price of the day of the call. A later price list does not change it.
    stored["cost_usd"] = call_cost(stored, started_at)

    def write() -> None:
        with closing(sqlite3.connect(path, timeout=5)) as conn, conn:
            ensure_private_file(path)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""CREATE TABLE IF NOT EXISTS llm_calls (
                call_id TEXT PRIMARY KEY, started_at REAL NOT NULL,
                session_id TEXT NOT NULL, turn_id TEXT NOT NULL, source TEXT NOT NULL,
                usage_json TEXT NOT NULL)""")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_llm_calls_time ON llm_calls(started_at)")
            conn.execute(
                """INSERT OR IGNORE INTO llm_calls VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    call["call_id"],
                    started_at,
                    session_id,
                    turn_id,
                    source,
                    json.dumps(stored, allow_nan=False),
                ),
            )

    prepared(path, write, "usage")


def usage_records(
    start_at: float, end_at: float, *, path: Path | None = None
) -> list[dict[str, Any]]:
    path = path or ledger_path()
    if not path.exists():
        return []
    from .metrics import TurnUsage

    with noticing_damage(path), closing(open_database(path, read_only=True, timeout=5)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'llm_calls'").fetchone():
            return []
        rows = conn.execute(
            """SELECT started_at, session_id, turn_id, source, usage_json
                               FROM llm_calls WHERE started_at >= ? AND started_at < ?
                               ORDER BY started_at, call_id""",
            (start_at, end_at),
        )
        records = []
        for stamp, session, turn, source, raw in rows:
            collector = TurnUsage()
            collector.calls.append(json.loads(raw))
            records.append(
                {
                    "created_at": stamp,
                    "session_id": session,
                    "turn_id": turn,
                    "activity_id": turn or collector.calls[0]["call_id"],
                    "source": source,
                    "summaries": [collector.summary()],
                }
            )
        return records


def _without_old_doubles(
    history: list[dict[str, Any]], ledger: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Leave out what versions before ADR 0101 recorded twice.

    An answer of the Host over a connection of the backend is in the history and,
    under another id, here. Those rows have no cost field.
    """

    def key(call: dict[str, Any]) -> tuple[Any, ...]:
        return tuple(call.get(name) for name in ("model", "prompt_tokens", "completion_tokens"))

    known = Counter(
        key(call)
        for record in history
        for summary in record.get("summaries") or []
        for call in summary.get("call_details") or []
        if call.get("recorded_by") != "host"
    )
    kept = []
    for record in ledger:
        call = record["summaries"][0]["call_details"][0]
        if record.get("source") == "deepsteam-workspace" and "cost_usd" not in call and known[key(call)]:
            known[key(call)] -= 1
        else:
            kept.append(record)
    return kept


def merge_records(
    history: list[dict[str, Any]],
    ledger: list[dict[str, Any]],
    *,
    persisted_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Call IDs prevent ledger/snapshot overlap; keep history-only calls on partial writes.

    A call that the Host recorded does not know its turn. The history does, so
    both count as one activity. After a restart the history may name such a call
    by its place in the conversation, so ``recorded_by`` counts, not the id alone.
    """
    ids = (persisted_ids or set()) | {
        call["call_id"]
        for record in ledger
        for summary in record["summaries"]
        for call in summary["call_details"]
    }
    from .metrics import TurnUsage

    def recorded(call: dict[str, Any]) -> bool:
        return call.get("call_id") in ids or call.get("recorded_by") == "host"

    merged = []
    turns: dict[str, dict[str, Any]] = {}
    for record in history:
        summaries = []
        for summary in record.get("summaries") or []:
            details = summary.get("call_details") or []
            turns.update({c["call_id"]: record for c in details if c.get("call_id") in ids})
            if details and any(recorded(c) for c in details):
                collector = TurnUsage()
                collector.calls = [c for c in details if not recorded(c)]
                if rest := collector.summary():
                    summaries.append(rest)
            else:
                summaries.append(summary)
        merged.append({**record, "summaries": summaries})
    for record in _without_old_doubles(history, ledger):
        call = record["summaries"][0]["call_details"][0]["call_id"]
        if not record.get("turn_id") and (turn := turns.get(call)) and turn.get("turn_id"):
            record = {**record, "turn_id": turn["turn_id"], "activity_id": turn["turn_id"],
                      "session_id": record.get("session_id") or turn.get("session_id") or ""}
        merged.append(record)
    return merged


def combined_usage_records(
    history: list[dict[str, Any]], start_at: float, end_at: float
) -> list[dict[str, Any]]:
    path = ledger_path()
    ledger = usage_records(start_at, end_at, path=path)
    # A request can start before New Year and finish after it. Its ledger date
    # remains authoritative even when that call lies outside this year's query.
    candidates = list(
        {
            str(c["call_id"])
            for record in history
            for summary in record.get("summaries", [])
            for c in summary.get("call_details", [])
            if c.get("call_id")
        }
    )
    persisted: set[str] = set()
    if candidates and path.exists():
        with noticing_damage(path), closing(open_database(path, read_only=True, timeout=5)) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'llm_calls'").fetchone():
                return merge_records(history, ledger)
            for start in range(0, len(candidates), 500):
                batch = candidates[start : start + 500]
                marks = ",".join("?" for _ in batch)
                persisted.update(
                    row[0]
                    for row in conn.execute(
                        f"SELECT call_id FROM llm_calls WHERE call_id IN ({marks})",  # nosec B608 - placeholders only
                        batch,
                    )
                )
    return merge_records(history, ledger, persisted_ids=persisted)
