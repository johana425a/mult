"""Writing the chapters of a book as work of the one ledger (ADR 0104).

The engine knows how a chapter is written and keeps every block as soon as it
is there. The ledger knows which book still has chapters to come. When the app
is closed meanwhile, the next start goes on with the first block that is
missing, also when nobody opens the book.

One run is one request to write what is missing: the outline was confirmed, or
the reader has pressed *Continue*. Its steps are the unfinished chapters, or, in
a book whose chapters are written when they are opened, those that a pause has
interrupted.
"""

from __future__ import annotations

from contextlib import suppress
from typing import Any

from deeptutor.services import background_work
from integration import background_work as ledger
from integration.background_work import HostAway

_KIND = "book"


async def write(book_id: str, title: str, run: str) -> None:
    """Have the unfinished chapters written, and wait. Raises ``HostAway`` when there is no ledger."""
    background_work.lives_here()
    work = await background_work.ask(
        _KIND,
        book_id,
        wanted_by=_reader(book_id),
        title=title,
        input={"run": run},
        targets=[f"book:{book_id}"],
    )
    await ledger.ended_work(work)


async def stop(book_id: str) -> None:
    """End it in the ledger too, also what an earlier run of the app has asked for."""
    from deeptutor.multi_user.context import get_current_user

    with suppress(HostAway):  # The next chapter then finds the book paused or gone.
        await ledger.stop_work_of(get_current_user().id, _reader(book_id))


async def forget(book_id: str) -> None:
    """The book is deleted. When this returns, no step writes into it any more."""
    with suppress(HostAway):
        await ledger.remove_target(f"book:{book_id}")


def _reader(book_id: str) -> str:
    # Not a new name for each request: after a restart there is still only one.
    return f"book:{book_id}"


async def _steps(work: ledger.Work) -> list[ledger.Step]:
    from deeptutor.book.engine import get_book_engine

    # Their names hold the run, so a chapter that is to be written once more is
    # not taken for done. One that this run could not write is not tried again.
    run = f"{work.input['run']}:"
    begun = (await ledger.seen_work(work.id, work.workspace))["steps"]
    done = [
        {"key": step["key"], "title": step["title"]}
        for step in begun
        if step["state"] == "done" and step["key"].startswith(run)
    ]
    over = {step["key"] for step in done}
    return done + [
        {"key": run + page.id, "title": page.title, "data": {"page": page.id}}
        for page in get_book_engine().pages_of_the_run(work.key)
        if run + page.id not in over
    ]


async def _write_one(step: ledger.Step, work: ledger.Work) -> dict[str, Any]:
    from deeptutor.book.engine import BookPausedError, ModelAway, get_book_engine

    def written() -> Any:
        # The ledger knows when this provider can be asked again.
        return get_book_engine().write_in_turn(
            work.key, step["data"]["page"], work.input["run"], can_wait=True
        )

    try:
        # The reader opens chapters meanwhile. Both have to meet in one event loop.
        status = await background_work.on_the_apps_loop(written)
    except ModelAway as error:
        raise ledger.StepFailed(error, later=True) from error
    except BookPausedError as error:
        raise ledger.StepFailed(error) from error
    return {"status": status}


async def _product(work: ledger.Work) -> dict[str, Any] | None:
    from deeptutor.book.engine import get_book_engine

    engine = get_book_engine()
    begun = (await ledger.seen_work(work.id, work.workspace))["steps"]
    if not begun and engine.pages_of_the_run(work.key):
        return None
    # A chapter that could not be written says so itself, on its page.
    return {"pages": len(engine.list_pages(work.key))}


ledger.define_work(_KIND, ledger.Kind(_steps, _write_one, _product, scope=background_work.place))


__all__ = ["HostAway", "forget", "stop", "write"]
