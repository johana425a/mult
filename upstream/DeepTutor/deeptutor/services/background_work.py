"""Whose work it is and which model does it, for work of the one ledger (ADR 0104).

Work goes on after the turn that asked for it, and after a restart of the app.
Then there is no request any more whose account, workspace and model it could
use, so it names them itself. It names a model by its entry in the settings: no
key is stored with a piece of work.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from typing import Any
import uuid

from integration import background_work as ledger


_app_loop: asyncio.AbstractEventLoop | None = None


def asker() -> dict[str, Any]:
    """The account, the workspace and the model of this moment, as they are stored."""
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.services.llm.config import get_scoped_llm_config
    from deeptutor.services.workspace.context import current_workspace_id

    config = get_scoped_llm_config()
    return {
        "account": get_current_user().id,
        "workspace": current_workspace_id(),
        "model": config.selection if config else None,
    }


@contextmanager
def place(work: ledger.Work) -> Iterator[None]:
    """Everything inside is done in the account and the workspace that *work* names."""
    from deeptutor.multi_user.paths import user_context
    from deeptutor.services.workspace.context import workspace_context
    from integration.execution_workspace_binding import native_execution_owner

    with user_context(native_execution_owner(work.context["account"])):
        with workspace_context(work.context["workspace"]):
            yield


@contextmanager
def scope(work: ledger.Work) -> Iterator[None]:
    """The :func:`place` of *work* with its model."""
    from deeptutor.services.llm.metrics import TurnUsage, current_usage
    from deeptutor.services.model_selection.runtime import (
        activate_llm_selection,
        reset_llm_selection,
    )

    with place(work):
        _config, token = activate_llm_selection(work.context["model"])
        usage = current_usage.set(TurnUsage(source=work.kind))
        try:
            yield
        finally:
            current_usage.reset(usage)
            reset_llm_selection(token)


async def ask(
    kind: str,
    key: str,
    *,
    title: str,
    input: dict[str, Any],
    context: dict[str, Any] | None = None,
    wanted_by: str = "app",
    **options: Any,
) -> dict[str, Any]:
    """Put it into the ledger, or join it there. Raises ``HostAway`` when there is none."""
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.services.partners.scope import is_partner_user_id

    account = get_current_user().id
    if is_partner_user_id(account):
        # A partner has no account whose settings could be found again later.
        raise ledger.HostAway("a partner")
    return await ledger.request_work(
        workspace=account,
        key=key,
        kind=kind,
        wanted_by=wanted_by,
        by="learner",
        title=title,
        input=input,
        context={**asker(), **(context or {})},
        **options,
    )


async def done(kind: str, key: str, **options: Any) -> dict[str, Any]:
    """Have it done for the learner who waits here, and return what its steps returned.

    Whoever is cancelled gives up the place: what has not begun is left, what is
    paid for is finished and kept. Raises ``HostAway`` as :func:`ask` does.
    """
    me = "wait:" + uuid.uuid4().hex
    work = await ask(kind, key, wanted_by=me, **options)
    try:
        await ledger.ended_work(work)
    except asyncio.CancelledError:
        await asyncio.shield(ledger.leave_work(work["id"], work["workspace"], me))
        raise
    return await ledger.results_of(work["id"], work["workspace"])


def lives_here() -> None:
    """The event loop of this call is the one that serves the screens."""
    global _app_loop
    _app_loop = asyncio.get_running_loop()


async def on_the_apps_loop(function: Callable[..., Awaitable[Any]], *arguments: Any) -> Any:
    """Await *function* there: for steps that share locks and streams with the screens.

    It gets the account, the workspace and the place in the queue of this step. A
    step that is stopped has ended only when *function* has ended over there.
    """
    assert _app_loop is not None, "the app says where it lives when it starts"
    there, ended = _app_loop, Future()
    begun: list[asyncio.Task[Any]] = []

    def begin() -> None:
        task = there.create_task(function(*arguments))
        begun.append(task)
        task.add_done_callback(_tell)

    def _tell(task: asyncio.Task[Any]) -> None:
        if task.cancelled():
            ended.set_exception(asyncio.CancelledError())
        elif error := task.exception():
            ended.set_exception(error)
        else:
            ended.set_result(task.result())

    try:
        there.call_soon_threadsafe(begin)
    except RuntimeError as error:
        # The app is closing. The next start does the step; it has not failed.
        raise ledger.HostAway("the app is closing") from error
    waiting = asyncio.wrap_future(ended)
    try:
        return await asyncio.shield(waiting)
    except asyncio.CancelledError:
        if not waiting.done():
            # In the order of these calls, so it has begun by then.
            there.call_soon_threadsafe(lambda: begun[0].cancel())
            await asyncio.wait({waiting})
        raise


def go_on() -> None:
    """At the start of the app: take up what the last run has left."""
    lives_here()
    # Each of them says how its work is done.
    import deeptutor.book.book_work  # noqa: F401
    import deeptutor.knowledge.library_work  # noqa: F401
    import deeptutor.learning.document_work  # noqa: F401
    import deeptutor.learning.material_notes  # noqa: F401
    import deeptutor.reading.import_work  # noqa: F401
    import deeptutor.services.cron.partner_work  # noqa: F401
    import deeptutor.services.memory.consolidator.tidy_work  # noqa: F401
    from integration.model_connection import host_models_enabled

    if host_models_enabled():
        ledger.start_runner()


__all__ = [
    "ask",
    "asker",
    "done",
    "go_on",
    "lives_here",
    "on_the_apps_loop",
    "place",
    "scope",
]
