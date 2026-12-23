"""Whose work it is and which model does it, for work of the one ledger (ADR 0104).

Work goes on after the turn that asked for it, and after a restart of the app.
Then there is no request any more whose account, workspace and model it could
use, so it names them itself. It names a model by its entry in the settings: no
key is stored with a piece of work.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
import uuid

from integration import background_work as ledger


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
def scope(work: ledger.Work) -> Iterator[None]:
    """Everything inside is done for the account that *work* names, with its model."""
    from deeptutor.multi_user.paths import user_context
    from deeptutor.services.llm.metrics import TurnUsage, current_usage
    from deeptutor.services.model_selection.runtime import (
        activate_llm_selection,
        reset_llm_selection,
    )
    from deeptutor.services.workspace.context import workspace_context
    from integration.execution_workspace_binding import native_execution_owner

    with user_context(native_execution_owner(work.context["account"])):
        with workspace_context(work.context["workspace"]):
            _config, token = activate_llm_selection(work.context["model"])
            usage = current_usage.set(TurnUsage(source=work.kind))
            try:
                yield
            finally:
                current_usage.reset(usage)
                reset_llm_selection(token)


async def done(kind: str, key: str, *, title: str, input: dict[str, Any], **options: Any) -> dict[str, Any]:
    """Have it done for the learner who waits here, and return what its steps returned.

    Whoever is cancelled gives up the place: what has not begun is left, what is
    paid for is finished and kept. Raises ``HostAway`` when there is no ledger.
    """
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.services.partners.scope import is_partner_user_id

    account, me = get_current_user().id, "wait:" + uuid.uuid4().hex
    if is_partner_user_id(account):
        # A partner has no account whose settings could be found again later.
        raise ledger.HostAway("a partner")
    work = await ledger.request_work(
        workspace=account,
        key=key,
        kind=kind,
        wanted_by=me,
        by="learner",
        title=title,
        input=input,
        context=asker(),
        **options,
    )
    try:
        await ledger.ended_work(work)
    except asyncio.CancelledError:
        await asyncio.shield(ledger.leave_work(work["id"], account, me))
        raise
    return await ledger.results_of(work["id"], account)


def go_on() -> None:
    """At the start of the app: take up what the last run has left."""
    import deeptutor.learning.material_notes  # noqa: F401  (says how its work is done)
    from integration.model_connection import host_models_enabled

    if host_models_enabled():
        ledger.start_runner()


__all__ = ["asker", "done", "go_on", "scope"]
