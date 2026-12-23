"""Turns of due tasks, for the pages that are open now.

A page asks for the turns it starts itself. A due task starts one on its own,
so the page has to be told. The account's event stream reads this list
(:mod:`deeptutor.api.routers.task_board`). It lives in memory: a page that
opens later reads the conversation anyway.
"""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
import time
from typing import Any

# A stream that reconnects gets what it missed during this time.
_REPLAY_SECONDS = 60.0


@dataclass(frozen=True)
class DueTurn:
    turn_id: str
    # Due, but held back until the learner answers the conversation's question.
    waiting: bool
    workspace_id: str
    session_id: str
    name: str
    title: str
    started_at: int


_started: deque[tuple[int, float, str, DueTurn]] = deque(maxlen=100)
_count = 0


def current_account() -> str:
    from deeptutor.multi_user.context import get_current_user

    # Administrators share one data scope, so they share its news as well.
    return get_current_user().scope.user_id


def announce(turn_id: str, *, waiting: bool, **about: str) -> None:
    """Tell the pages about a turn, once however often it is announced."""
    global _count
    if any(turn.turn_id == turn_id for _, _, _, turn in _started):
        return
    _count += 1
    turn = DueTurn(turn_id, waiting, started_at=int(time.time() * 1000), **about)
    _started.append((_count, time.monotonic(), current_account(), turn))


def started_since(account: str, seen: int | None) -> tuple[int, list[dict[str, Any]]]:
    """New entries of the account after ``seen``, and the number to pass next.

    ``None`` stands for a stream that has just connected.
    """
    now = time.monotonic()
    fresh = [
        asdict(turn)
        for number, at, owner, turn in list(_started)
        if owner == account and (number > seen if seen is not None else now - at < _REPLAY_SECONDS)
    ]
    return _count, fresh


__all__ = ["announce", "current_account", "started_since"]
