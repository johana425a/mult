"""The model of a conversation, for what is asked beside its turns (ADR 0073).

A turn runs on the model that the learner chose for the conversation. The
suggested next line and the judgement of a quiz answer are requests of their
own. On the default model they would send the conversation to a provider that
the learner did not choose, and fail when that one has no key.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from deeptutor.services.llm import config as llm_config_module
from deeptutor.services.llm.config import LLMConfig


def session_llm_selection(session: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """What the learner chose for *session*, or ``None`` for the default model."""
    preferences = (session or {}).get("preferences")
    selection = preferences.get("llm_selection") if isinstance(preferences, Mapping) else None
    return dict(selection) if isinstance(selection, Mapping) and selection else None


@contextmanager
def conversation_llm_scope(selection: Mapping[str, Any] | None) -> Iterator[LLMConfig | None]:
    """Run the block on *selection*. Without one, the default model stays.

    A model that was removed or is not allowed raises, as it does for a turn:
    another model never takes its place without a word.
    """
    if not selection:
        yield None
        return
    from deeptutor.services.session.turn_rejection import TurnModelRequired

    from .runtime import resolve_model_selection

    try:
        config = resolve_model_selection(dict(selection))[0]
    except (ValueError, PermissionError) as exc:
        raise TurnModelRequired(str(exc)) from exc
    token = llm_config_module.set_scoped_llm_config(config)
    try:
        yield config
    finally:
        llm_config_module.reset_scoped_llm_config(token)


__all__ = ["conversation_llm_scope", "session_llm_selection"]
