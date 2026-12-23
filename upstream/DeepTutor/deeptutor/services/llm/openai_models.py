"""What OpenAI's reasoning models accept, by the version in their name (ADR 0057).

Every place that asks "is this one of OpenAI's reasoning models?" asks here.
Each used to carry its own list of names, all of them ended at ``gpt-5``, and
so GPT-6 was sent a ``temperature`` and Chat Completions tools it refuses.

The levels were read from OpenAI's own answers on 2026-12-22. The web app
offers the same ones (``web/lib/reasoning-effort.ts``).
"""

from __future__ import annotations

import re
from typing import Any

from .effort_levels import nearest_effort, thinking_room

_GPT = re.compile(r"(?<![a-z0-9])gpt-(\d{1,2})(?:\.(\d{1,2}))?(?![\d.])")
_O_SERIES = re.compile(r"(?<![a-z0-9])o[134](?![a-z0-9])")
#: The output limit of every model from GPT-5 on.
_OUTPUT_LIMIT = 128_000


def _version(name: str) -> tuple[int, int] | None:
    match = _GPT.search(name)
    return (int(match[1]), int(match[2] or 0)) if match else None


def is_openai_reasoning_model(model: str | None) -> bool:
    """Whether *model* refuses a ``temperature`` and belongs on the Responses API."""
    name = (model or "").lower()
    version = _version(name)
    if version is not None:
        return version >= (5, 0)
    return bool(_O_SERIES.search(name)) or name.rsplit("/", 1)[-1] == "chat-latest"


def openai_reasoning_efforts(model: str | None) -> tuple[str, ...]:
    """The reasoning levels *model* accepts, lowest first; empty when unknown."""
    name = (model or "").lower()
    version = _version(name)
    if name.endswith("chat-latest"):
        return ("medium",)
    if version is None:
        if _O_SERIES.search(name):
            return ("low", "medium", "high")
        return ("low", "medium", "high", "xhigh") if "codex" in name else ()
    if version < (5, 0):
        return ()
    if re.search(r"-pro(?![a-z])", name):
        return ("high",) if version == (5, 0) else ("medium", "high", "xhigh")
    if version == (5, 0):
        return ("low", "medium", "high") if "codex" in name else ("minimal", "low", "medium", "high")
    if version == (5, 1):
        return ("none", "low", "medium", "high")
    if version < (5, 6):
        return ("none", "low", "medium", "high", "xhigh")
    levels = ("none", "low", "medium", "high", "xhigh", "max")
    # From GPT-6.1 on, only the small models can answer without thinking first.
    if version >= (6, 1) and not re.search(r"luna|terra", name):
        return levels[1:]
    return levels


def accepted_openai_effort(model: str | None, effort: str) -> str:
    """The accepted level nearest to *effort*; unchanged when nothing is known.

    A title asks for no reasoning at all, and a level kept from an older model
    may not exist on the new one. Neither may end the request.
    """
    return nearest_effort(openai_reasoning_efforts(model), effort)


def openai_reasoning_body(model: str | None, effort: str | None) -> dict[str, Any]:
    """The reasoning fields of a Responses request.

    ``none`` is sent too. Left out, the model thinks at its own default level,
    and a title with a budget of 400 tokens comes back empty.
    """
    if not effort:
        return {}
    level = accepted_openai_effort(model, effort)
    if level.lower() == "none":
        return {"reasoning": {"effort": "none"}} if openai_reasoning_efforts(model) else {}
    return {"reasoning": {"effort": level}, "include": ["reasoning.encrypted_content"]}


def openai_output_limit(model: str | None, effort: str | None, max_tokens: int) -> int:
    """The ``max_output_tokens`` that leaves *max_tokens* for the answer itself.

    OpenAI counts the thinking as output, so a high strength could use up the
    whole limit before the answer began.
    """
    if not openai_reasoning_efforts(model):
        return max(1, max_tokens)
    room = thinking_room(accepted_openai_effort(model, effort) if effort else None)
    return max(1, max_tokens, min(max_tokens + room, _OUTPUT_LIMIT))


__all__ = [
    "accepted_openai_effort",
    "is_openai_reasoning_model",
    "openai_output_limit",
    "openai_reasoning_body",
    "openai_reasoning_efforts",
]
