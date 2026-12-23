"""Everything that writes a knowledge base, as work of the one ledger (ADR 0104).

Adding files, building an index and synchronising a web page or a GitHub
repository all write the same index. Each of them names the knowledge base as
its target, so a later one waits for the earlier one instead of being refused.

One piece of work is one step: what is read and embedded is kept by the
indexing itself (``indexing_run.py`` and the caches of the parsers), and going
on after a restart means to begin the step again with that. While the app runs,
the step calls the function that was handed over with the order. After a restart
there is no such function; the order then names all that is needed to make it
again, without a key.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from hashlib import sha256
import os
from pathlib import Path
from typing import Any
import uuid

from deeptutor.services import background_work
from integration import background_work as ledger
from integration.background_work import HostAway, WorkEnded

_KIND = "library"
_ENDED = {"done", "partial", "failed", "stopped"}

Run = Callable[[], Awaitable[Any]]
#: ``(operation, kb_name, base_dir, task_id, order)`` does an order of an earlier run of the app.
Again = Callable[[str, str, Path, str, dict[str, Any]], Awaitable[Any]]

_here: dict[str, Run] = {}
_again: dict[str, Again] = {}
#: Synchronisations somebody waits for: the run they joined and how many wait.
_awaited: dict[str, list[Any]] = {}


def goes_on_with(again: Again, *operations: str) -> None:
    """Say who does these operations when the app was closed meanwhile."""
    _again.update(dict.fromkeys(operations, again))


async def order(
    operation: str, run: Run, *, kb_name: str, base_dir: str | Path, task_id: str, **again: Any
) -> None:
    """Have *run* done when it is its turn, and go on. Raises ``HostAway`` without a ledger."""
    key = f"{operation}:{task_id}"
    _here[key] = run
    try:
        await _ask(key, operation, kb_name, base_dir, "next", {"task": task_id, **again})
    except BaseException:
        _here.pop(key, None)
        raise


async def synchronise(
    operation: str, run: Run, *, kb_name: str, base_dir: str | Path, source_id: str, priority: str
) -> dict[str, Any]:
    """Bring one source up to date and wait for what *run* returns.

    Whoever asks while it is being done waits for the same run. It is stopped when
    nobody waits any more. Raises ``HostAway`` and ``WorkEnded``.
    """
    target = _target(base_dir, kb_name)
    key = f"{operation}:{target}:{source_id}"
    joined = _awaited.setdefault(key, [uuid.uuid4().hex, 0])
    joined[1] += 1
    _here[key] = run
    work = None
    try:
        work = await _ask(
            key, operation, kb_name, base_dir, priority, {"source": source_id, "run": joined[0]}
        )
        await ledger.ended_work(work)
        return (await ledger.results_of(work["id"], work["workspace"]))[joined[0]]
    except asyncio.CancelledError:
        if work and joined[1] == 1:
            with suppress(HostAway):
                await asyncio.shield(ledger.stop_work(work["id"], work["workspace"]))
        raise
    finally:
        joined[1] -= 1
        if not joined[1]:
            _awaited.pop(key, None)
            _here.pop(key, None)


async def unfinished(base_dir: str | Path, kb_name: str) -> list[dict[str, Any]]:
    """What still writes this knowledge base or waits to do so, the oldest first."""
    from deeptutor.multi_user.context import get_current_user

    with suppress(HostAway, ledger.WorkRefused):
        work = await ledger.work_of(get_current_user().id, _target(base_dir, kb_name))
        return [one for one in work if one["state"] not in _ENDED]
    return []


async def goes_on(base_dir: str | Path, kb_name: str, task_id: str) -> bool:
    """The task is not lost, although this run of the app has not begun it."""
    return any(task_of(one) == task_id for one in await unfinished(base_dir, kb_name))


async def stop(base_dir: str | Path, kb_name: str, task_id: str) -> str | None:
    """Take back an order, also one whose turn has not come, and return its operation."""
    for one in await unfinished(base_dir, kb_name):
        if task_of(one) == task_id:
            await ledger.stop_work(one["id"], one["workspace"])
            _here.pop(one["key"], None)
            return operation_of(one)
    return None


async def forget(base_dir: str | Path, kb_name: str) -> None:
    """The knowledge base is deleted. When this returns, no order writes into it any more."""
    left = await unfinished(base_dir, kb_name)
    with suppress(HostAway):
        await ledger.remove_target(_target(base_dir, kb_name))
    for one in left:
        _here.pop(one["key"], None)


def operation_of(work: dict[str, Any]) -> str:
    return work["key"].partition(":")[0]


def task_of(work: dict[str, Any]) -> str:
    return work["key"].partition(":")[2]


def _target(base_dir: str | Path, kb_name: str) -> str:
    place = os.path.normcase(str(Path(base_dir).resolve() / kb_name))
    return "library:" + sha256(place.encode()).hexdigest()


async def _ask(
    key: str, operation: str, kb_name: str, base_dir: str | Path, priority: str, again: dict
) -> dict[str, Any]:
    from deeptutor.services.workspace.knowledge import workspace_id_for_kb_base_dir

    background_work.lives_here()
    target = _target(base_dir, kb_name)
    library = await asyncio.to_thread(workspace_id_for_kb_base_dir, base_dir)
    return await background_work.ask(
        _KIND,
        key,
        wanted_by=target,
        title=kb_name,
        targets=[target],
        priority=priority,
        input={
            "operation": operation,
            "kb": kb_name,
            # The folder of the app may be another one at the next start.
            "library": library,
            **({"base_dir": str(base_dir)} if library is None else {}),
            **again,
        },
    )


async def _steps(work: ledger.Work) -> list[ledger.Step]:
    return [{"key": work.input.get("run") or work.input["operation"], "title": work.input["kb"]}]


async def _do(_step: ledger.Step, work: ledger.Work) -> Any:
    run = _here.get(work.key)
    try:
        # The screens read and change the same knowledge base in that event loop.
        if run is None:
            result = await background_work.on_the_apps_loop(_made_again, work)
        else:
            result = await background_work.on_the_apps_loop(run)
        if result and not result["ok"]:
            raise ledger.StepFailed(RuntimeError(result["error"]))
        return result
    finally:
        if "run" not in work.input:
            _here.pop(work.key, None)


async def _made_again(work: ledger.Work) -> Any:
    from deeptutor.multi_user.knowledge_access import current_kb_base_dir
    from deeptutor.services.workspace.context import workspace_context
    from deeptutor.services.workspace.knowledge import library_request

    asked = work.input
    again = _again.get(asked["operation"], _source_again)
    if asked["library"] is None:
        return await again(
            asked["operation"], asked["kb"], Path(asked["base_dir"]), asked.get("task", ""), asked
        )
    with workspace_context(asked["library"]):
        token = library_request.set(False)
        try:
            return await again(
                asked["operation"],
                asked["kb"],
                Path(current_kb_base_dir()),
                asked.get("task", ""),
                asked,
            )
        finally:
            library_request.reset(token)


async def _source_again(
    operation: str, kb_name: str, base_dir: Path, _task_id: str, order: dict[str, Any]
) -> dict[str, Any] | None:
    """Go on with a synchronisation. What has not changed since is not fetched into the index twice."""
    from dataclasses import asdict

    from deeptutor.knowledge.manager import KnowledgeBaseManager
    from deeptutor.services.github_source import sync as github
    from deeptutor.services.web_source import sync as web

    manager = KnowledgeBaseManager(base_dir=str(base_dir))
    if kb_name not in manager.config.get("knowledge_bases", {}):
        return None
    find = manager.get_web_sources if operation == "web" else manager.get_github_sources
    source = next((one for one in find(kb_name) if str(one.get("id")) == order["source"]), None)
    if source is None or not source.get("enabled", True):
        return None
    if operation == "web":
        limits = {name: source.get(name) for name in ("max_depth", "max_pages")}
        return asdict(await web.sync_now(kb_name, source, base_dir=str(base_dir), **limits))
    return asdict(await github.sync_now(kb_name, source, base_dir=str(base_dir)))


async def _product(work: ledger.Work) -> dict[str, Any] | None:
    begun = (await ledger.seen_work(work.id, work.workspace))["steps"]
    return {"operation": work.input["operation"]} if begun else None


ledger.define_work(_KIND, ledger.Kind(_steps, _do, _product, scope=background_work.place))


__all__ = [
    "HostAway",
    "WorkEnded",
    "forget",
    "goes_on",
    "goes_on_with",
    "operation_of",
    "order",
    "stop",
    "synchronise",
    "task_of",
    "unfinished",
]
