"""How long a feature waits for a model, and when it asks once more (ADR 0057).

A model that thought for three minutes and then answered was given up after
two. The request was paid for, and the learner had nothing. So the time counts
from the last sign of life, not from the beginning.

A conversation goes on after its connection broke off. The other features gave
up after the first word, although the same request usually passes at once.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from contextvars import ContextVar
import logging
from typing import Any

from .types import StreamOutcome

#: For something that the learner asked for and can stop. Some models think for
#: minutes without a word.
LEARNER_WAITS_S = 300.0
#: A shorter wait before the next attempt is over before anybody has read about it.
TOLD_FROM_S = 3.0

logger = logging.getLogger(__name__)

_heard: ContextVar[Callable[[], None] | None] = ContextVar("heard_from_a_model", default=None)
_waiting: ContextVar[Callable[..., Awaitable[None]] | None] = ContextVar("model_waiting", default=None)


@contextmanager
def tell_model_waits(tell: Callable[..., Awaitable[None]]) -> Iterator[None]:
    """Call ``tell(seconds, limited=…)`` before every wait for another attempt made inside this block."""
    token = _waiting.set(tell)
    try:
        yield
    finally:
        _waiting.reset(token)


async def say_wait(seconds: float, *, limited: bool) -> None:
    """A model is asked again after so long; *limited* when the service limits the number of questions."""
    if (tell := _waiting.get()) is None:
        return
    try:
        await tell(seconds, limited=limited)
    except Exception:
        logger.exception("A page could not be told about the wait for a model")


async def show_wait(stream: Any, seconds: float, *, limited: bool) -> None:
    """Say under the conversation what it waits for and when it goes on (ADR 0101)."""
    if seconds >= TOLD_FROM_S:
        await stream.progress("", source="chat", stage="responding",
            metadata={"trace_kind": "service_wait", "seconds": round(seconds, 1), "limited": limited})


@asynccontextmanager
async def while_it_writes(seconds: float) -> AsyncIterator[None]:
    """Like ``asyncio.timeout``, but every piece that a model sends starts the time again."""
    outer = _heard.get()
    async with asyncio.timeout(seconds) as limit:

        def heard() -> None:
            with suppress(RuntimeError):  # The time is over already.
                limit.reschedule(asyncio.get_running_loop().time() + seconds)
            if outer is not None:
                outer()

        token = _heard.set(heard)
        try:
            yield
        finally:
            _heard.reset(token)


def sign_of_life() -> None:
    """A model has sent something."""
    if heard := _heard.get():
        heard()


async def unbroken(
    ask: Callable[[StreamOutcome], Awaitable[None]], *, again: Callable[[], Awaitable[None]] | None = None
) -> StreamOutcome:
    """Let ``ask`` read a stream to its end, once more from the beginning when it broke off.

    ``again`` tells a reader that what they saw so far starts over.
    """
    from integration.model_failures import failure_details

    outcome = StreamOutcome()
    await ask(outcome)
    if outcome.error is not None and failure_details(outcome.error)["retryable"]:
        if again is not None:
            await again()
        outcome = StreamOutcome()
        await ask(outcome)
    if outcome.error is not None:
        raise outcome.error
    return outcome


__all__ = ["LEARNER_WAITS_S", "say_wait", "show_wait", "sign_of_life", "tell_model_waits", "unbroken", "while_it_writes"]
