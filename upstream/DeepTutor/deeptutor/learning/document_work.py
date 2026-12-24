"""Reading a document to its end as work of the one ledger (ADR 0104).

:mod:`~deeptutor.learning.whole_documents` knows how a document is read and
what is kept of it. The ledger knows which documents are still to be read. When
the app is closed in the middle of a scanned textbook, the next start goes on
from what was kept last, without a message that asks for the book again.

A step reads for half a minute. The app may be closed as often as the learner
likes during an hour of recognizing: every step that has ended counts.
"""

from __future__ import annotations

from typing import Any

from deeptutor.learning import whole_documents
from deeptutor.multi_user.context import get_current_user
from deeptutor.services import background_work
from integration import background_work as ledger
from integration.background_work import HostAway

_KIND = "document-text"
_STEP_SECONDS = 30.0


async def have_read(key: str, metadata: dict[str, Any], *, whole: bool) -> None:
    """Have the ledger see to it, and wait. Raises ``HostAway`` while there is none."""
    # Only its place is needed to read it, not what the learner has marked in it.
    await background_work.done(_KIND, key, **_order(metadata, whole=whole), gone=True)


async def now_wanted(key: str, metadata: dict[str, Any]) -> None:
    """It was only looked at so far, and now somebody needs all of it."""
    await background_work.ask(_KIND, key, **_order(metadata, whole=True))


async def not_wanted(key: str, metadata: dict[str, Any]) -> None:
    """Nobody needs it any more. After a restart, too, it is only looked at."""
    account = get_current_user().id
    try:
        under_way = [
            work
            for work in await ledger.work_of(account)
            if work["kind"] == _KIND and work["key"] == key and work["state"] not in ledger.ENDED
        ]
        if under_way:
            await background_work.ask(_KIND, key, **_order(metadata, whole=False))
    except HostAway:
        pass  # Then it is on no list either.


def _order(metadata: dict[str, Any], *, whole: bool) -> dict[str, Any]:
    # Which version it was is no part of the order: the file is read as it is then.
    source = {name: metadata[name] for name in metadata if name != "document_sha256"}
    return {
        "title": str(metadata.get("path") or metadata.get("material_id")),
        "input": {"source": source},
        "context": {"whole": whole},
        # Readings take turns among themselves (``workspace_sources._in_turn``).
        # They ask no model and hold up no other work.
        "priority": "now",
    }


async def _steps(work: ledger.Work) -> list[ledger.Step]:
    """One half minute after the other. How many it takes shows only at the end."""
    steps = (await ledger.seen_work(work.id, work.workspace))["steps"]
    found = [{"key": step["key"]} for step in steps]
    if not found:
        return [{"key": "1"}]
    if all(step["state"] != "done" for step in steps):
        # The file is read once more. Its last number is the only one with no result after it.
        return found[-1:]
    if steps[-1]["state"] != "done" or (await work.result(found[-1]["key"]))["over"]:
        return found
    return [*found, {"key": str(int(found[-1]["key"]) + 1)}]


async def _read_on(_step: ledger.Step, work: ledger.Work) -> dict[str, Any]:
    from deeptutor.learning.workspace_sources import way_to_read

    metadata = work.input["source"]
    _, _, read = await way_to_read(metadata)
    reading = whole_documents.reading_of(metadata, read, wanted=work.context["whole"])
    try:
        over = await whole_documents.read_a_while(metadata, reading, _STEP_SECONDS)
    except Exception as error:
        # Right after a start the service that opens the workspaces may not be there yet.
        raise ledger.StepFailed(error, later=getattr(error, "retryable", False)) from error
    if document := reading.document:
        count = int(document["document"].get("unit_count") or 0)
        await work.progress(int(document.get("units_read", count)), count)
    return {"over": over}


async def _product(work: ledger.Work) -> dict[str, Any] | None:
    steps = (await ledger.seen_work(work.id, work.workspace))["steps"]
    return {} if steps else None


ledger.define_work(
    _KIND, ledger.Kind(_steps, _read_on, _product, scope=background_work.place)
)


__all__ = ["HostAway", "have_read", "not_wanted", "now_wanted"]
