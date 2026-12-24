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

from integration.answers_in_one_piece import IN_ONE_PIECE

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
#: OpenAI streams its newer models only to accounts that have proved who they are.
_NOT_STREAMED = re.compile(r"verified to stream|stream(?:ing|ed)? (?:responses? )?(?:is|are) not (?:supported|available|allowed)|not support stream(?:ing)?\b")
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
#: The counts of tokens in a refusal; the number of a request has more digits.
_SIZES = re.compile(r"(?<![\w.-])\d[\d,]{3,8}(?![\w-])")
#: A shorter answer than this is not worth it: the conversation is shortened instead.
_LEAST_ROOM = 4096
#: Any service that takes DeepSteam at all takes an answer of this length.
_MODEST = 8192
#: Services that hold back the whole length asked for, from what an account may use in a minute or from its money.
_RESERVED = re.compile(r"tokens? per (?:min|day)|\btp[md]\b|too many tokens|每分钟.{0,12}token|token.{0,12}每分钟")
_PAID_AHEAD = re.compile(r"预扣费|剩余额度|pre-?consume|(?:need|remain) quota|insufficient_user_quota")
_LENGTH_REFUSED = re.compile(r"too (?:large|big|high|long)|invalid|exceed|must be|range|not allowed|超|范围|不合法|无效")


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


def _room(text: str, asked: int, window: int) -> int | None:
    """What is left of the window for the answer, for a service that counts the
    answer in. Without the size of the text nobody knows that."""
    if max((int(size.replace(",", "")) for size in _SIZES.findall(text)), default=0) - asked >= window:
        return None  # The text alone is too long, whether that number has the answer in it or not.
    used = _INPUT.search(text)
    room = window - int((used[1] or used[2]).replace(",", "")) if used else _MODEST if window > 2 * _MODEST else 0
    return room if _LEAST_ROOM <= room < asked else None


def _figure(pattern: str, text: str) -> int | None:
    found = re.search(pattern, text)
    return int(found[1].replace(",", "")) if found else None


def _less_reserved(status: Any, text: str, asked: int) -> tuple[str, int] | None:
    """A shorter answer where the service has no objection but to the length that is held back."""
    if status not in {402, 403, 413, 429}:
        return None
    if affordable := _figure(r"can only afford (\d[\d,]*)", text):
        return ("room", affordable) if _LEAST_ROOM <= affordable < asked else None
    if _PAID_AHEAD.search(text):
        return ("room", _MODEST) if asked > _MODEST else None
    if not _RESERVED.search(text) or "input tokens per min" in text:
        return None
    limit, requested = _figure(r"limit\W{0,3}(\d[\d,]*)", text), _figure(r"requested\W{0,3}(\d[\d,]*)", text)
    if asked > _MODEST:
        if limit is None:
            return "room", _MODEST
        # A limit that the answer hardly touches is over in a moment.
        return ("length", _MODEST) if limit < 8 * asked else None
    if not limit or not requested or requested <= limit:
        return None
    room = asked - (requested - limit)
    return ("room", room) if room >= _LEAST_ROOM else None


def _names(text: str, setting: str) -> bool:
    """Whether *text* means the setting, and not only uses the same word."""
    return setting in text if "_" in setting else bool(re.search(rf"[\'\"`]{re.escape(setting)}[\'\"`]", text))


def refused_setting(exc: Exception, request: dict[str, Any]) -> tuple[str, int | str | None] | None:
    """The one setting that the service named in its refusal, and what it takes instead."""
    length = next((name for name in _LENGTHS if name in request), None)
    text = error_text(exc)
    if (status := _status(exc)) not in {400, 422}:
        return _less_reserved(status, text, int(request[length])) if length else None
    message = _message(exc)
    if request.get("stream") and _NOT_STREAMED.search(message):
        return "stream", None
    refused = any(marker in text for marker in _REFUSAL)
    if refused and "max_tokens" in request and "max_completion_tokens" in text and not _LONGEST.search(message):
        return "max_tokens", None
    if length:
        asked = int(request[length])
        if window := stated_context_limit(message):
            # Without room, the text is too long, and the Host shortens it.
            return ("room", room) if (room := _room(message, asked, window)) else None
        if any(name in message for name in _LENGTHS):
            if longest := _longest_answer(message, asked):
                return "length", longest
            if asked > _MODEST and _LENGTH_REFUSED.search(message):
                return "length", _MODEST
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
    if "stream" in refused and request.get("stream"):
        # The caller still reads a stream; the transport makes one of the whole answer.
        request["extra_headers"] = {**(request.get("extra_headers") or {}), IN_ONE_PIECE: "1"}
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
            # A setting that is already left out cannot be the cause again, but our own guess of a length can be.
            if setting is None:
                raise
            name, instead = setting
            if name in refused and not (refused[name] == _MODEST and isinstance(instead, int) and instead < _MODEST):
                raise
            refused[name] = instead
            # The room is that of this one text.
            if name != "room":
                known[name] = instead
            logger.warning("model={} refuses {}; sending {} instead", request.get("model"), name, instead)


__all__ = ["create_within_limits", "refused_setting", "with_thinking_blocks"]
