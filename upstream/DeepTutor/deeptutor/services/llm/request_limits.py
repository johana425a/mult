"""Requests a model refuses for one setting go again without it (ADR 0057).

Names tell us what most models accept. A relay under the learner's own address
can serve any model under any name, and a new model can refuse what its
predecessor took. The service then names the setting in its answer. It is left
out, or an answer length and a reasoning level become what the service says it
takes. The request goes again, and the same route and model are not asked for
it a second time while the program runs.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
import re
from typing import Any

from loguru import logger

from .effort_levels import LEVELS, nearest_effort
from .request_compat import error_text
from .turn_recovery import stated_context_limit

#: What each route and model refused, with what it takes instead (None: nothing).
_REFUSED: dict[tuple[str, str], dict[str, int | str | None]] = {}
_UNKNOWN = ("unsupported", "not support", "unknown parameter", "unrecognized", "not permitted", "deprecated", "不支持")
_REFUSAL = (*_UNKNOWN, "only the default", "is allowed", "not allowed", "conflict", "invalid temperature", "invalid reasoning")
#: DeepSeek and Kimi want a thought with every earlier answer. Other services do not know the field.
_THOUGHT_MISSING = ("passed back", "must be passed", "is missing")
_THOUGHT_UNKNOWN = (*_UNKNOWN, "unknown name", "unexpected")
_EFFORT_REFUSED = re.compile("reasoning_effort|invalid reasoning|not support (?:thinking|reasoning)")
#: DeepSeek V4 Pro refuses an empty one.
_NO_THOUGHT = " "
_LENGTHS = ("max_tokens", "max_completion_tokens", "max_output_tokens")
_LONGEST = re.compile(
    r"(?:at most|up to|no more than|less than or equal to|smaller than or equal to|<=|≤|不能超过|不超过|小于等于)\W{0,3}(\d[\d,]*)"
    r"|\[\s*\d+\s*[,，]\s*(\d+)\s*\]"
    r"|>\s*(\d[\d,]*), which is the maximum",
    re.IGNORECASE,
)


_INPUT = re.compile(
    r"([\d,]+) (?:input tokens|(?:tokens )?(?:in|from) the (?:messages|input|prompt))|context limit: ([\d,]+) \+"
)
#: A shorter answer than this is not worth it: the conversation is shortened instead.
_LEAST_ROOM = 4096


def _status(exc: Exception) -> Any:
    return getattr(exc, "status_code", None) or getattr(
        getattr(exc, "response", None), "status_code", None
    )


def _message(exc: Exception) -> str:
    """The service's own sentence, without the codes that surround it."""
    body = getattr(exc, "body", None)
    fields = body.get("error", body) if isinstance(body, dict) else None
    message = fields.get("message") if isinstance(fields, dict) else None
    return message.lower() if isinstance(message, str) and message else error_text(exc)


def _longest_answer(text: str, asked: int) -> int | None:
    """The answer length that a refusal of *asked* tokens says is possible."""
    for found in _LONGEST.finditer(text):
        size = int(next(filter(None, found.groups())).replace(",", ""))
        if 0 < size < asked:
            return size
    return None


def _room(text: str, asked: int) -> int | None:
    """What is left of the window for the answer, when a service that counts
    the answer in names the window and the size of the text."""
    window, used = stated_context_limit(text), _INPUT.search(text)
    if not window or not used:
        return None
    room = window - int((used[1] or used[2]).replace(",", ""))
    return room if _LEAST_ROOM <= room < asked else None


def _names(text: str, setting: str) -> bool:
    """Whether *text* means the setting, and not only uses the same word."""
    return setting in text if "_" in setting else bool(re.search(rf"[\'\"`]{re.escape(setting)}[\'\"`]", text))


def refused_setting(exc: Exception, request: dict[str, Any]) -> tuple[str, int | str | None] | None:
    """The one setting that the service named in its refusal, and what it takes instead."""
    if _status(exc) not in {400, 422}:
        return None
    text = error_text(exc)
    message = _message(exc)
    refused = any(marker in text for marker in _REFUSAL)
    if refused and "max_tokens" in request and "max_completion_tokens" in text and not _LONGEST.search(message):
        return "max_tokens", None
    if length := next((name for name in _LENGTHS if name in request), None):
        asked = int(request[length])
        if stated_context_limit(message):
            # Without room, the text is too long, and the Host shortens it.
            return ("room", room) if (room := _room(message, asked)) else None
        if any(name in message for name in _LENGTHS) and (longest := _longest_answer(message, asked)):
            return "length", longest
    if request.get("messages") and ("reasoning_content" in text or "content[].thinking" in text):
        if any(marker in text for marker in _THOUGHT_MISSING):
            return "thoughts", _NO_THOUGHT
        if any(marker in text for marker in _THOUGHT_UNKNOWN):
            return "thoughts", None
    if "signature" in text and any(_unsigned(block) for message in request.get("messages") or [] for block in _blocks(message)):
        return "thoughts", None
    if not refused:
        return None
    # GPT-5.6 and later call tools over Chat Completions only without reasoning.
    if (
        request.get("tools")
        and "messages" in request
        and request.get("reasoning_effort") != "none"
        and "reasoning_effort" in text
        and "tools" in text
    ):
        return "reasoning_with_tools", None
    # Ollama speaks of a reasoning value, and of thinking when the model has none.
    if request.get("reasoning_effort") and _EFFORT_REFUSED.search(text):
        words = re.findall(r"[a-z]+", " ".join(re.split("supported values|must be", message)[1:]))
        level = nearest_effort([word for word in words if word in LEVELS], request["reasoning_effort"])
        return "reasoning_effort", level if level != request["reasoning_effort"] else None
    extra = request.get("extra_body") or {}
    if request.get("stream_options") and re.search("stream[_ ]options", text):
        return "stream_options", None
    if "temperature" in text and ("temperature" in request or "temperature" in extra):
        return "temperature", None
    if any(marker in text for marker in _UNKNOWN):
        return next(((name, None) for name in extra if _names(text, name)), None)
    return None


def _blocks(message: dict[str, Any]) -> list[dict[str, Any]]:
    """The parts of an answer in Anthropic's form."""
    content = message.get("content")
    if message.get("role") != "assistant" or not isinstance(content, list):
        return []
    return [block for block in content if isinstance(block, dict)]


def _unsigned(block: dict[str, Any]) -> bool:
    return block.get("type") == "thinking" and not block.get("signature")


def with_thinking_blocks(message: dict[str, Any], instead: str | None) -> dict[str, Any]:
    """``_with_thoughts`` for Anthropic's form, where a thought is a part of the answer."""
    blocks = _blocks(message)
    if not blocks or (instead and any(block.get("type") == "thinking" for block in blocks)):
        return message
    if instead:
        return {**message, "content": [{"type": "thinking", "thinking": instead}, *blocks]}
    rest = [block for block in blocks if not _unsigned(block)]
    return {**message, "content": rest or [{"type": "text", "text": "(empty)"}]}


def _with_thoughts(message: dict[str, Any], instead: str | None) -> dict[str, Any]:
    if message.get("role") != "assistant" or (instead and message.get("reasoning_content")):
        return message
    message = {name: value for name, value in message.items() if name != "reasoning_content"}
    return {**message, "reasoning_content": instead} if instead else message


def _without(
    request: dict[str, Any], refused: dict[str, int | str | None], with_thoughts: Callable[..., dict[str, Any]]
) -> dict[str, Any]:
    request = dict(request)
    if "thoughts" in refused and "messages" in request:
        request["messages"] = [with_thoughts(message, refused["thoughts"]) for message in request["messages"]]
    if extra := request.get("extra_body"):
        request["extra_body"] = {name: value for name, value in extra.items() if name not in refused}
    if "temperature" in refused:
        request.pop("temperature", None)
    if "stream_options" in refused:
        request.pop("stream_options", None)
    if "max_tokens" in refused and "max_tokens" in request:
        request["max_completion_tokens"] = request.pop("max_tokens")
    if longest := min(filter(None, (refused.get("length"), refused.get("room"))), default=None):
        for name in _LENGTHS:
            if name in request:
                request[name] = min(request[name], longest)
        thinking = request.get("thinking")
        if isinstance(thinking, dict) and thinking.get("budget_tokens", 0) >= longest:
            # Anthropic counts the thinking as a part of the answer.
            request["thinking"] = {**thinking, "budget_tokens": longest // 2}
    if "reasoning_effort" in refused and request.get("reasoning_effort"):
        level = refused["reasoning_effort"]
        request.pop("reasoning_effort")
        if level:
            request["reasoning_effort"] = level
    if "reasoning_with_tools" in refused and request.get("tools"):
        request["reasoning_effort"] = "none"
    return request


async def create_within_limits(
    create: Callable[..., Awaitable[Any]],
    request: dict[str, Any],
    *,
    route: str,
    with_thoughts: Callable[..., dict[str, Any]] = _with_thoughts,
) -> Any:
    """Send *request*, leaving out the settings this route and model refuse."""
    known = _REFUSED.setdefault((route, str(request.get("model") or "").lower()), {})
    refused = dict(known)
    while True:
        sent = _without(request, refused, with_thoughts)
        try:
            return await create(**sent)
        except Exception as exc:
            setting = refused_setting(exc, sent)
            # A setting that is already left out cannot be the cause again.
            if setting is None or setting[0] in refused:
                raise
            name, instead = setting
            refused[name] = instead
            # The room is that of this one text.
            if name != "room":
                known[name] = instead
            logger.warning("model={} refuses {}; sending {} instead", request.get("model"), name, instead)


__all__ = ["create_within_limits", "refused_setting", "with_thinking_blocks"]
