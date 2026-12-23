"""Book-owned model references and public provenance, never credentials.

DeepSteam modification: a book is a durable generation task. Its default is
resolved when accepted; later worker requests restore that concrete choice.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from deeptutor.services.model_selection.llm import LLMSelection
from deeptutor.services.model_selection.runtime import (
    reset_llm_selection,
    resolve_model_selection,
)

from .errors import BookModelGone

_BOOK_MODEL: ContextVar[dict[str, Any] | None] = ContextVar("book_model", default=None)


def normalize_book_selection(value: Any) -> dict[str, str] | None:
    selection = LLMSelection.from_payload(value)
    return selection.to_dict() if selection else None


def current_book_model() -> dict[str, Any] | None:
    """Public snapshot of the generation scope, safe for events and storage."""
    value = _BOOK_MODEL.get()
    return dict(value) if value else None


@contextmanager
def book_model_scope(book=None, *, selection: Any = None):
    """Restore a saved task reference without inheriting another request.

    A book lives longer than the settings it was begun with. The key, the
    address, the limits and what the app knows about a model change, with an
    update too: the book then goes on with today's settings. Only another model
    in the place of its own needs the reader's word (:class:`BookModelGone`).
    """
    requested = normalize_book_selection(book.llm_selection if book else selection)
    metadata = book.metadata if book else {}
    frozen = metadata.get("generation_model_selection")
    previous = metadata.get("generation_model")
    begun = isinstance(previous, dict)
    try:
        config, frozen, public = resolve_model_selection(
            normalize_book_selection(frozen) if begun else requested
        )
    except ValueError as exc:
        if begun:
            raise BookModelGone from exc
        raise
    if config.reasoning_effort:
        frozen["reasoning_effort"] = config.reasoning_effort
    from deeptutor.services.llm.config import set_scoped_llm_config

    token = set_scoped_llm_config(config)
    try:
        if begun and any(
            key in previous and previous[key] != public.get(key)
            for key in ("provider", "model")
        ):
            raise BookModelGone
        public["selection_source"] = "override" if requested else "default"
        state = {"selection": frozen, "resolved_model": public}
        scope_token = _BOOK_MODEL.set(public)
        try:
            yield state
        finally:
            _BOOK_MODEL.reset(scope_token)
    finally:
        reset_llm_selection(token)


def apply_book_model_snapshot(book, state: dict[str, Any]) -> None:
    book.metadata = {
        **book.metadata,
        "generation_model_selection": state["selection"],
        "generation_model": state["resolved_model"],
    }
