"""What OpenAI's reasoning models accept, by the version in their name (ADR 0057).

Every place that asks "is this one of OpenAI's reasoning models?" asks here.
Each used to carry its own list of names, all of them ended at ``gpt-5``, and
so GPT-6 was sent a ``temperature`` and Chat Completions tools it refuses.

The levels were read from OpenAI's own answers on 2026-12-22. The web app
offers the same ones (``web/lib/reasoning-effort.ts``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import Any

from .effort_levels import nearest_effort, thinking_room

_GPT = re.compile(r"(?<![a-z0-9])gpt-(\d{1,2})(?:\.(\d{1,2}))?(?![\d.])")
_O_SERIES = re.compile(r"(?<![a-z0-9])o[134](?![a-z0-9])")
#: The output limit of every model from GPT-5 on.
_OUTPUT_LIMIT = 128_000
_RULES = ("system", "developer")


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


def _reads_a_question(messages: Sequence[Mapping[str, Any]]) -> bool:
    """Whether the learner's words come next, not the result of a tool.

    The Host tells the model behind a result when its context changed. That
    too is a ``user`` message, but nothing new was asked.
    """
    roles = [str(item.get("role")) for item in messages if item.get("role") not in _RULES]
    return bool(roles) and roles[-1] == "user" and roles[-2:-1] != ["tool"]


def effort_with_tools(
    model: str | None,
    effort: str | None,
    messages: Sequence[Mapping[str, Any]],
    tools: Sequence[Any] | None,
    tool_choice: Any = None,
) -> str | None:
    """The level for one request of a conversation, ``low`` being raised where it means none (ADR 0093).

    With tools at hand GPT-6 at ``low`` starts its answer without any thought:
    0 thinking tokens in most answers, 139 on average without the tools, and
    wrong numbers and reversed directions in the text. The step that reads the
    question is therefore sent with ``medium``. The steps after a tool stay at
    the level the learner chose, and so does every other level.
    """
    version = _version((model or "").lower())
    if (
        not tools
        or (effort or "").strip().lower() != "low"
        or tool_choice not in (None, "auto")
        or version is None
        or version < (6, 0)
        or "medium" not in openai_reasoning_efforts(model)
        or not _reads_a_question(messages)
    ):
        return effort
    return "medium"


def rules_go_into_input(model: str | None) -> bool:
    """Whether the rules in front of a conversation belong in its ``input`` (ADR 0107).

    From GPT-6.2 on OpenAI puts the top-level ``instructions`` behind the
    input. They are never cached there: every step of an answer paid the full
    price for the same rules again, and the model read them after the question.
    """
    version = _version((model or "").lower())
    return version is not None and version >= (6, 2)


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
    "effort_with_tools",
    "is_openai_reasoning_model",
    "openai_output_limit",
    "openai_reasoning_body",
    "openai_reasoning_efforts",
]
