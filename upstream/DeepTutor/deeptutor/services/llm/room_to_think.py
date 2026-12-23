"""Room for the thoughts of a model that thinks before it answers (ADR 0057).

A quiz, a translation or a title asks for a short answer. Most services count
the thinking as a part of it, so a model that thinks long reached the limit
before the answer began, and the learner got "no question that can be used".
Which models do that, and how long they think, nobody tells us in advance. The
answer itself shows it: it was cut. With nothing but thoughts in it, it is asked
for again. With half an answer after them, the next request to the model gets the room.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from types import SimpleNamespace
from typing import Any

from loguru import logger

from .openai_models import is_openai_reasoning_model
from .types import finish_was_truncated

#: What such a model gets on top of the length that the answer needs.
ROOM = 16_000
#: A shorter request only asks whether the service answers at all.
_LEAST = 80
#: A longer one has room for thoughts already.
_MOST = 8_192
#: The routes and models that needed room since the program started.
_THINK_LONG: set[tuple[str, str]] = set()


def _thinks(response: Any, model: str) -> bool:
    """Whether some of the length went to thoughts. OpenAI's models do not show theirs."""
    seen = response.reasoning_content or (response.content or "").lstrip().startswith("<think>")
    return bool(seen) or is_openai_reasoning_model(model)


def _only_thoughts(response: Any, *, shown: bool) -> bool:
    """Whether the thoughts used up the length. ``shown``: a reader has the text already."""
    if response.tool_calls or not finish_was_truncated(response.finish_reason):
        return False
    text = (response.content or "").strip()
    return not text or not shown and (bool(response.reasoning_content) or text.startswith("<think>") and "</think>" not in text)


async def with_room_to_think(
    send: Callable[[int], Awaitable[Any]],
    *,
    route: str,
    model: str | None,
    max_tokens: int,
    shown: bool = False,
) -> Any:
    """``send(max_tokens)``, and once more with room when nothing but thoughts came back."""
    if not _LEAST <= max_tokens <= _MOST:
        return await send(max_tokens)
    key = (route, (model or "").lower())
    if key in _THINK_LONG:
        return await send(max_tokens + ROOM)
    response = await send(max_tokens)
    only_thoughts = _only_thoughts(response, shown=shown)
    if only_thoughts or finish_was_truncated(response.finish_reason) and _thinks(response, key[1]):
        _remember(key, max_tokens)
    if not only_thoughts:
        return response
    return await send(max_tokens + ROOM)


def _remember(key: tuple[str, str], max_tokens: int) -> None:
    _THINK_LONG.add(key)
    logger.warning("model={} needed more than {} tokens; it gets room to think from now on", key[1], max_tokens)


async def completion_with_room(
    send: Callable[[dict[str, Any]], Awaitable[Any]], request: dict[str, Any], *, route: str
) -> Any:
    """The same for a request and an answer in the form of the OpenAI SDK, streamed or not."""
    name = next((name for name in ("max_tokens", "max_completion_tokens") if name in request), None)
    longest = request.get(name) if name else None
    if not isinstance(longest, int):
        return await send(request)
    if not request.get("stream"):
        kept: list[Any] = []

        async def ask(most: int) -> Any:
            kept[:] = [await send({**request, name: most})]
            choice = next(iter(getattr(kept[0], "choices", None) or []), None)
            message = getattr(choice, "message", None)
            return SimpleNamespace(
                finish_reason=getattr(choice, "finish_reason", None),
                **{field: getattr(message, field, None) for field in ("content", "tool_calls", "reasoning_content")},
            )

        await with_room_to_think(ask, route=route, model=request.get("model"), max_tokens=longest)
        return kept[0]
    key = (route, str(request.get("model") or "").lower())
    fits = _LEAST <= longest <= _MOST
    known = key in _THINK_LONG
    stream = await send({**request, name: longest + ROOM} if fits and known else request)
    if not fits or known:
        return stream

    return _StreamWithRoom(
        stream,
        model=key[1],
        remember=lambda: _remember(key, longest),
        again=lambda: send({**request, name: longest + ROOM}),
    )


class _StreamWithRoom:
    """A stream that goes on with a second one when the first held nothing but thoughts."""

    def __init__(
        self, stream: Any, *, model: str, remember: Callable[[], None], again: Callable[[], Awaitable[Any]]
    ) -> None:
        self._stream = stream
        self._model = model
        self._remember = remember
        self._again = again
        self._chunks: AsyncIterator[Any] | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)

    def __aiter__(self) -> AsyncIterator[Any]:
        return self

    async def __anext__(self) -> Any:
        if self._chunks is None:
            self._chunks = self._both()
        return await self._chunks.__anext__()

    async def _both(self) -> AsyncIterator[Any]:
        answered = only_thoughts = False
        begun = SimpleNamespace(content="", reasoning_content="")
        async for chunk in self._stream:
            choice = next(iter(getattr(chunk, "choices", None) or []), None)
            delta = getattr(choice, "delta", None)
            answered = answered or bool((getattr(delta, "content", None) or "").strip() or getattr(delta, "tool_calls", None))
            for name in ("content", "reasoning_content"):
                setattr(begun, name, getattr(begun, name) or getattr(delta, name, None) or "")
            if finish_was_truncated(getattr(choice, "finish_reason", None)):
                only_thoughts = not answered
                if only_thoughts or _thinks(begun, self._model):
                    self._remember()
                if only_thoughts:
                    continue  # What follows is only the count of the tokens.
            yield chunk
        if only_thoughts:
            await self._stream.close()
            self._stream = await self._again()
            async for chunk in self._stream:
                yield chunk


__all__ = ["ROOM", "completion_with_room", "with_room_to_think"]
