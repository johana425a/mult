"""Work beside the main line whose results are handed over one after another.

DeepSteam: a question is read a second time while the next one is written, and the
learner still gets the questions in their order (ADR 0095).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from types import TracebackType
from typing import Self, TypeVar

T = TypeVar("T")


class InOrder:
    """Leaving the block waits for everything that was added, also when the block failed.

    Only a stop by the learner ends the work that is still under way.
    """

    def __init__(self) -> None:
        self._tasks: list[asyncio.Task[None]] = []

    def add(
        self, work: Callable[[], Awaitable[T]], hand_over: Callable[[T], Awaitable[None]]
    ) -> None:
        before = self._tasks[-1] if self._tasks else None

        async def run() -> None:
            result = await work()
            if before is not None:
                await before
            await hand_over(result)

        self._tasks.append(asyncio.create_task(run()))

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        try:
            if self._tasks and not isinstance(exc, asyncio.CancelledError):
                await self._tasks[-1]
        finally:
            for task in self._tasks:
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)
