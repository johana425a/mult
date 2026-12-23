"""How long to wait for an embedding service that limits its requests."""

from __future__ import annotations

from collections.abc import Callable, Iterator
import contextlib
from contextvars import ContextVar

from deeptutor.services.llm.turn_recovery import is_empty_account

_on_wait: ContextVar[Callable[[float], None] | None] = ContextVar("embedding_wait", default=None)


def out_of_quota(status: int | None, text: str) -> bool:
    """Whether waiting cannot help, by the same words as for a chat model."""
    return is_empty_account(status, text.lower())


def rate_limit_wait(
    retry_after: float | None, round_number: int, *, interactive: bool = False
) -> float | None:
    """Seconds to wait before the next try, or ``None`` to give up now.

    Without the provider's own figure the first waits are short, because many
    limits count seconds; a full window of one minute follows. A figure beyond
    several minutes is a daily limit, which nobody should sit and watch.
    """
    if interactive:
        wait = retry_after or 2.0 * round_number
        return wait if round_number <= 2 and wait <= 8 else None
    wait = max(retry_after, 1.0) if retry_after else (10.0, 30.0, 60.0)[min(round_number, 3) - 1]
    return wait if round_number <= 8 and wait <= 420 else None


@contextlib.contextmanager
def tell_embedding_waits(callback: Callable[[float], None]) -> Iterator[None]:
    """Call ``callback(seconds)`` whenever a request waits for a limited service."""
    token = _on_wait.set(callback)
    try:
        yield
    finally:
        _on_wait.reset(token)


def announce_wait(seconds: float) -> None:
    callback = _on_wait.get()
    if callback is not None:
        with contextlib.suppress(Exception):
            callback(seconds)
