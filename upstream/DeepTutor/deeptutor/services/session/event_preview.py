"""Bounded event previews used by session-detail responses (ADR 0036).

``turn_events`` remains the authoritative full trace. Session lists only need
enough semantic state to render a completed message, resume pending input, and
offer the trace disclosure; the complete trace is fetched on demand.

The rows a settled message is rendered from (its cards, its result and how it
ended) are returned whole. The byte limit applies to ordinary tool rows, and a
row that does not fit is shortened instead of being left out.

``web/features/chat/trace/memory.ts`` applies the same rules to the messages a
page already holds. Change both together.
"""

from __future__ import annotations

import json
from typing import Any

MAX_TRACE_PREVIEW_EVENTS = 200
#: Space for ordinary tool rows. Cards, results and terminal rows do not use it.
MAX_TRACE_PREVIEW_BYTES = 128 * 1024
#: Safety limit for cards, results and terminal rows together. Past it, a row
#: is reduced to its state, its card and its usage; a card is never cut.
MAX_ESSENTIAL_PREVIEW_BYTES = 1024 * 1024
MAX_LEGACY_EVENT_PAYLOAD_CHARS = 16 * 1024
MAX_SHORT_VALUE_CHARS = 200
_TRUNCATION_NOTICE = "...[truncated]"
_TERMINAL_EVENT_TYPES = frozenset({"done", "error", "cancelled"})
_ORDINARY_EVENT_TYPES = frozenset({"tool_call", "tool_result"})

#: Tool-metadata keys a settled message renders a card, a link or a file from.
#: A row that carries one is the only record of it, so every key the page reads
#: has to be named here (and in ``memory.ts``).
CARD_METADATA_KEYS = (
    "ask_user",
    "mastery_question",
    "mastery_grade",
    "mastery_graded_question",
    "mastery_explain",
    "setup_credential",
    "setup_applied",
    "partner_draft",
    "course_handoff",
    "mastery_handoff",
    "reading_evidence",
    "confirmed_outline",
)
#: The same, for keys that hold a list. An empty list is not a card.
CARD_LIST_METADATA_KEYS = ("workspace_items", "artifacts")
_ALL_CARD_KEYS = CARD_METADATA_KEYS + CARD_LIST_METADATA_KEYS

_REDUCED_METADATA_KEYS = (
    "status",
    "turn_terminal",
    "error_code",
    "retryable",
    "auto_retry",
    "side_effects",
    "user_message_id",
    "assistant_message_id",
    "assistant_content_offset",
    "call_id",
    "tool_call_id",
    "waiting_version",
    "open_question",
    "ask_user_resolved",
    "ask_user_tool_call_id",
    "answers",
    *_ALL_CARD_KEYS,
)
_EVENT_IDENTITY_KEYS = ("type", "turn_id", "session_id", "seq", "timestamp", "source", "stage")

# Order in which rows claim a place in the preview.
_ENDING, _TERMINAL_ERROR, _CARD, _RESULT, _OTHER_ERROR, _ORDINARY = range(6)


def _metadata(event: dict[str, Any]) -> dict[str, Any]:
    metadata = event.get("metadata")
    return metadata if isinstance(metadata, dict) else {}


def _tool_metadata(event: dict[str, Any]) -> dict[str, Any]:
    nested = _metadata(event).get("tool_metadata")
    return nested if isinstance(nested, dict) else {}


def _carries_card(event: dict[str, Any]) -> bool:
    metadata, nested = _metadata(event), _tool_metadata(event)
    return bool(metadata.get("ask_user_resolved")) or any(
        metadata.get(key) or nested.get(key) for key in _ALL_CARD_KEYS
    )


def _priority(event: dict[str, Any]) -> int | None:
    """The row's place in line, or None when the preview does not need it."""
    kind = str(event.get("type") or "")
    if kind in {"done", "cancelled"}:
        return _ENDING
    if kind == "error" and _metadata(event).get("turn_terminal"):
        return _TERMINAL_ERROR
    if _carries_card(event):
        return _CARD
    if kind == "result":
        return _RESULT
    if kind == "error":
        # A recovered error is worth keeping, but never in place of the row
        # that says how the turn really ended.
        return _OTHER_ERROR
    return _ORDINARY if kind in _ORDINARY_EVENT_TYPES else None


def _size(event: dict[str, Any]) -> int:
    return len(json.dumps(event, ensure_ascii=False, default=str).encode("utf-8", "replace"))


def _clip(value: Any, limit: int) -> Any:
    if not isinstance(value, str) or len(value) <= limit:
        return value
    if len(value) == limit + len(_TRUNCATION_NOTICE) and value.endswith(_TRUNCATION_NOTICE):
        return value  # Already clipped here once; a preview of a preview is the same.
    return value[:limit] + _TRUNCATION_NOTICE


def _bound_payload(event: dict[str, Any]) -> dict[str, Any]:
    """Cap a tool's text output. Card payloads travel under their own key."""
    content = _clip(event.get("content"), MAX_LEGACY_EVENT_PAYLOAD_CHARS)
    nested = _tool_metadata(event)
    capped = {
        key: value
        for key in ("content", "answer")
        if (value := _clip(nested.get(key), MAX_LEGACY_EVENT_PAYLOAD_CHARS)) is not nested.get(key)
    }
    if content is event.get("content") and not capped:
        return event
    bounded = {**event, "content": content}
    if capped:
        bounded["metadata"] = {**_metadata(event), "tool_metadata": {**nested, **capped}}
    return bounded


def _scalars(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {
        key: _clip(item, MAX_SHORT_VALUE_CHARS)
        for key, item in value.items()
        # The units a reading tool read are what its citations are linked by.
        if item is None or isinstance(item, (str, int, float, bool)) or key == "locators"
    }


def _identity(event: dict[str, Any]) -> dict[str, Any]:
    return {key: event[key] for key in _EVENT_IDENTITY_KEYS if key in event}


def _shorten(event: dict[str, Any]) -> dict[str, Any]:
    """An ordinary tool row's outline: which step it was and how it began."""
    metadata = _metadata(event)
    return {
        **_identity(event),
        "content": _clip(event.get("content") or "", MAX_SHORT_VALUE_CHARS),
        "metadata": {
            **_scalars(metadata),
            **{
                key: short
                for key, value in metadata.items()
                if isinstance(value, dict) and (short := _scalars(value))
            },
        },
        "_truncated": True,
    }


def _numbers(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {key: item for key, item in value.items() if isinstance(item, (int, float))}


def _reduce(event: dict[str, Any]) -> dict[str, Any]:
    """What an oversized essential row keeps: its state, its card and its usage."""
    metadata, nested = _metadata(event), _tool_metadata(event)
    kept = {key: metadata[key] for key in _REDUCED_METADATA_KEYS if key in metadata}
    cards = {key: nested[key] for key in _ALL_CARD_KEYS if key in nested}
    if cards:
        kept["tool_metadata"] = cards
    if metadata.get("usage_summary"):
        kept["usage_summary"] = _numbers(metadata["usage_summary"])
    inner = metadata.get("metadata")
    if isinstance(inner, dict):
        usage = {
            key: _numbers(inner[key]) for key in ("usage_summary", "cost_summary") if inner.get(key)
        }
        if usage:
            kept["metadata"] = usage
    return {
        **_identity(event),
        "content": _clip(event.get("content") or "", MAX_SHORT_VALUE_CHARS),
        "metadata": kept,
        "_truncated": True,
    }


def compact_trace_preview(
    events: list[dict[str, Any]],
    *,
    max_events: int = MAX_TRACE_PREVIEW_EVENTS,
    max_bytes: int = MAX_TRACE_PREVIEW_BYTES,
    max_essential_bytes: int = MAX_ESSENTIAL_PREVIEW_BYTES,
) -> tuple[list[dict[str, Any]], bool]:
    """Return a bounded preview and whether the full trace holds anything more."""
    ranked = [
        (priority, -index, event)
        for index, event in enumerate(events)
        if isinstance(event, dict) and (priority := _priority(event)) is not None
    ]
    # Newest first within a priority, so the latest rows survive a full preview.
    ranked.sort(key=lambda row: row[:2])
    ranked = ranked[:max_events]

    kept: dict[int, dict[str, Any]] = {}
    essential_bytes = 0
    ordinary: list[tuple[int, dict[str, Any], int, dict[str, Any], int]] = []
    for priority, position, event in ranked:
        row = _bound_payload(event) if event.get("type") == "tool_result" else event
        size = _size(row)
        if priority == _ORDINARY:
            short = _shorten(row)
            short_size = _size(short)
            if short_size >= size:
                short, short_size = row, size
            ordinary.append((-position, row, size, short, short_size))
            continue
        if essential_bytes + size > max_essential_bytes:
            row = _reduce(row)
            size = _size(row)
        essential_bytes += size
        kept[-position] = row

    # Every ordinary row first gets its outline, then the newest ones are
    # shown in full while there is room. One large file read therefore
    # shortens itself instead of pushing the other steps out.
    used_bytes = 0
    listed = []
    for row in ordinary:
        if used_bytes + row[4] > max_bytes:
            break
        used_bytes += row[4]
        listed.append(row)
    for index, full, size, short, short_size in listed:
        if used_bytes - short_size + size <= max_bytes:
            used_bytes += size - short_size
            kept[index] = full
        else:
            kept[index] = short

    truncated = len(events) != len(kept) or any(
        row is not events[index] for index, row in kept.items()
    )
    return [kept[index] for index in sorted(kept)], truncated


def stored_trace_page(events: Any, after: int, limit: int) -> dict[str, Any]:
    """One page of a trace saved inside its message, before turns kept their own.

    Such events may lack sequence numbers, so the page cursor is their position.
    """
    rows = [event for event in events if isinstance(event, dict)] if isinstance(events, list) else []
    start = max(0, int(after))
    end = start + limit
    complete = end >= len(rows)
    return {
        "turn_id": None,
        "events": rows[start:end],
        "total": len(rows),
        "last_seq": len(rows),
        "next_seq": None if complete else end,
        "complete": complete,
    }


__all__ = [
    "CARD_LIST_METADATA_KEYS",
    "CARD_METADATA_KEYS",
    "MAX_ESSENTIAL_PREVIEW_BYTES",
    "MAX_LEGACY_EVENT_PAYLOAD_CHARS",
    "MAX_TRACE_PREVIEW_BYTES",
    "MAX_TRACE_PREVIEW_EVENTS",
    "compact_trace_preview",
    "stored_trace_page",
]
