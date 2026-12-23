"""How long a feature waits for a model that is still writing (ADR 0057).

A model that thought for three minutes and then answered was given up after
two. The request was paid for, and the learner had nothing. So the time counts
from the last sign of life, not from the beginning.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from contextvars import ContextVar

_heard: ContextVar[Callable[[], None] | None] = ContextVar("heard_from_a_model", default=None)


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


__all__ = ["sign_of_life", "while_it_writes"]
