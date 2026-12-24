"""One lost request does not end a work of many.

A lecture is heard in pieces of ten minutes, and an audio lesson is spoken
sentence by sentence. A second without network, or a single "too many
requests", used to end all of it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import logging
from typing import TypeVar

import httpx

from integration import awake

from .base import VoiceProviderError

logger = logging.getLogger(__name__)

T = TypeVar("T")

#: Limits are mostly counted by the minute, and a wireless network needs up to a
#: minute to come back after a laptop was opened.
_PAUSES = (1.0, 5.0, 15.0, 30.0, 30.0)
#: Requests that run into their time limit are not repeated for longer than this.
_WASTED_SECONDS = 90.0


def _may_pass(error: VoiceProviderError) -> tuple[bool, float]:
    """Whether the same request can succeed soon, and the wait that the service asked for."""
    from integration.model_failures import failure_details

    failure = failure_details(error)
    # A connection that broke off without a word has no name there.
    broken = failure["code"] == "model_execution_failed" and isinstance(
        error.__cause__, (httpx.NetworkError, OSError)
    )
    passes = error.passing or failure["retryable"] or broken
    return passes, failure.get("retry_after_ms", 0) / 1000


async def patiently(ask: Callable[[], Awaitable[T]], *, longest_wait: float = 60.0) -> T:
    """What *ask* brings, asked again as long as its failure passes by itself.

    A service that says when it goes on is asked then, if that is no more than
    *longest_wait* seconds away.
    """
    wasted = 0.0
    for pause in _PAUSES:
        begun = awake.seconds()
        try:
            return await ask()
        except VoiceProviderError as error:
            passes, asked_to_wait = _may_pass(error)
            wait = max(pause, asked_to_wait)
            if not passes or wait > longest_wait or wasted > _WASTED_SECONDS:
                raise
            # Not the error itself: it can hold words of the service, and those a key.
            logger.warning("A speech request failed and is repeated in %.0f s", wait)
        wasted += awake.seconds() - begun
        await asyncio.sleep(wait)
    return await ask()
