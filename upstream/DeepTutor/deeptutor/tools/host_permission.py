"""Host approval-card ids (ADR 0017), kept free of heavy imports.

The Harness bridge imports this module directly, so it must not pull in the
ask_user tool's parsing dependencies.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

# DeepSteam (ADR 0017): question ids that name a permission belong to the
# app's own approval cards (terminal / desktop). The model chooses ask_user
# ids, so a model question with such an id would look like an approval card.
# Only a card the Host posts inside ``host_permission_card`` keeps its id and
# carries the server-only ``host_permission`` marker; any other such id is
# renamed to an ordinary one.
_HOST_PERMISSION_IDS: ContextVar[frozenset[str]] = ContextVar(
    "deepsteam_host_permission_ids", default=frozenset()
)


def is_reserved_question_id(question_id: str) -> bool:
    """Ids reserved for the app's approval cards (``*permission*``)."""
    return "permission" in question_id.casefold()


@contextmanager
def host_permission_card(question_id: str) -> Iterator[None]:
    """Let the Host post its own approval card with ``question_id``.

    Server code only: the model has no way to enter this context, so its
    ask_user calls can never keep a reserved id or gain the marker.
    """
    token = _HOST_PERMISSION_IDS.set(frozenset({question_id}))
    try:
        yield
    finally:
        _HOST_PERMISSION_IDS.reset(token)


__all__ = ["host_permission_card", "is_reserved_question_id"]
