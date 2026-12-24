"""An import into the reading library as work of the one ledger (ADR 0104).

:mod:`~deeptutor.reading.ingestion` knows how a page or a recording is read, and
writes into the catalogue how that ended, also when it failed. The ledger knows
which imports have not ended yet: when the app is closed in the middle of one, the
next start goes on with it.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import time
from typing import Any
import uuid
from weakref import WeakKeyDictionary

from deeptutor.reading.catalog_models import IngestionStatus, MaterialRecord, SourceKind
from deeptutor.reading.catalog_store import ReadingCatalogStore
from deeptutor.services import background_work
from integration import background_work as ledger
from integration.background_work import HostAway, WorkRefused

_KIND = "reading-import"
_NOT_ENDED = (IngestionStatus.QUEUED, IngestionStatus.PROCESSING)
_RECORDINGS = (SourceKind.VIDEO, SourceKind.AUDIO)
#: So many addresses at a time, and so many recordings: a page never waits for three lectures.
_AT_ONCE = 3
_turns: WeakKeyDictionary[Any, dict[bool, asyncio.Semaphore]] = WeakKeyDictionary()

#: The run that one more request for the same import joins. It ends together with the
#: last word in the catalogue: a request after that word begins a new run.
_under_way: dict[str, str] = {}

_app_began = time.time()
#: By then the ledger has gone on with whatever it knows of.
_GONE_ON_SECONDS = 60.0
_looked_through: set[Path] = set()


async def begin(record: MaterialRecord) -> None:
    """Have it imported, also after a restart. Raises ``HostAway`` or ``WorkRefused``."""
    background_work.lives_here()
    key = _key(record.material_id)
    run = _under_way.setdefault(key, uuid.uuid4().hex)
    await background_work.ask(
        _KIND,
        key,
        title=record.title,
        targets=[key],
        # Somebody waits for it. It asks no model, and takes turns among its own kind.
        priority="now",
        input={"material": record.material_id, "run": run},
    )


async def give_up(record: MaterialRecord) -> None:
    """The material is being deleted. When this returns, no import brings it back."""
    if record.status not in _NOT_ENDED:
        return
    key = _key(record.material_id)
    try:
        await ledger.remove_target(key)
    except HostAway:
        pass  # Then it is no work of the ledger that is under way.
    _under_way.pop(key, None)


def tell_interrupted(catalog: ReadingCatalogStore) -> None:
    """An import that nobody goes on with has failed, and can be tried again.

    An older version has left it like that, or the ledger has given it up because
    the app ended three times during it.
    """
    if catalog.root in _looked_through or time.time() < _app_began + _GONE_ON_SECONDS:
        return
    _looked_through.add(catalog.root)
    catalog.fail_untouched_since(_app_began, error_code="import_interrupted")


def _key(material_id: str) -> str:
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.services.workspace.context import current_workspace_id

    return f"reading:{get_current_user().id}:{current_workspace_id()}:{material_id}"


async def _steps(work: ledger.Work) -> list[ledger.Step]:
    return [{"key": work.input["run"]}]


async def _run(_step: ledger.Step, work: ledger.Work) -> None:
    # The screens read and change the same catalogue in that event loop.
    await background_work.on_the_apps_loop(_import, work)


async def _import(work: ledger.Work) -> None:
    from deeptutor.reading.ingestion import ReadingIngestionService

    service, material = ReadingIngestionService(), work.input["material"]
    _under_way.setdefault(work.key, work.input["run"])
    try:
        record = service.catalog.get_material(material)
        if record is None or record.status is IngestionStatus.READY:
            return  # Deleted, or ready just before the app was closed.
        # From here on it counts as touched, also while it waits for its turn.
        service.catalog.update_material_status(material, record.status, progress=record.progress)
        async with _turn(record):
            try:
                await service.retry(material)
            except Exception as error:
                service.catalog.update_material_status(
                    material,
                    IngestionStatus.FAILED,
                    error_code="import_failed",
                    error_detail=str(error),
                )
                raise
    finally:
        _under_way.pop(work.key, None)


def _turn(record: MaterialRecord) -> asyncio.Semaphore:
    turns = _turns.setdefault(asyncio.get_running_loop(), {})
    return turns.setdefault(record.source_kind in _RECORDINGS, asyncio.Semaphore(_AT_ONCE))


async def _product(work: ledger.Work) -> dict[str, Any] | None:
    begun = (await ledger.seen_work(work.id, work.workspace))["steps"]
    return {"material": work.input["material"]} if begun else None


ledger.define_work(_KIND, ledger.Kind(_steps, _run, _product, scope=background_work.place))


__all__ = ["HostAway", "WorkRefused", "begin", "give_up", "tell_interrupted"]
