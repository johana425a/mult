"""Tidying a memory document as work of the one ledger (ADR 0104).

The document is the target, so a second run on it waits for the first instead of
being refused. A run is made of steps that are each kept as soon as they are
done: a run that was broken off goes on after them, also after a restart.

* update: ``look``, ``update``, then ``round:1``… when facts came in, then ``merge``.
  The update itself notes which records it has read, part by part.
* audit: ``look``, ``part:0``…, then ``merge``.
* dedup: ``round:1``… until nothing repeats, then ``merge``.
"""

from __future__ import annotations

from hashlib import sha256
import os
from typing import Any

from deeptutor.services import background_work
from integration import background_work as ledger
from integration.background_work import HostAway

KIND = "memory"


def order(
    layer: str, key: str, mode: str, *, language: str, budget: int | None, iterations: int | None
) -> dict[str, Any]:
    """All that a run needs to know, with the settings of this moment."""
    from deeptutor.services.memory.settings import load_memory_settings

    settings = load_memory_settings()
    rounds = {
        "update": settings.dedup.iterations if settings.dedup.auto_after_update else 0,
        "dedup": settings.dedup.iterations if iterations is None else iterations,
    }.get(mode, 0)
    return {
        "layer": layer,
        "key": key,
        "mode": mode,
        "language": language,
        "budget": budget,
        "rounds": rounds,
        "merge": mode == "merge" or getattr(settings.merge, f"auto_after_{mode}"),
        "merge_after_rounds": settings.merge.auto_after_dedup,
    }


def target(layer: str, key: str) -> str:
    from deeptutor.services.memory.consolidator.modes._runtime import doc_path

    place = os.path.normcase(str(doc_path(layer, key).resolve()))
    return "memory:" + sha256(place.encode()).hexdigest()


async def ask(name: str, asked: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """Put a run into the ledger. Raises ``HostAway`` when there is none."""
    return await background_work.ask(
        KIND,
        name,
        wanted_by=KIND,
        title=f"{asked['layer']}/{asked['key']}",
        input=asked,
        context=context,
        targets=[target(asked["layer"], asked["key"])],
        priority="next",
    )


async def alone(name: str, asked: dict[str, Any], context: dict[str, Any]) -> None:
    """The same steps at once, while nobody keeps a ledger."""
    await ledger.work_without_list(
        workspace="", key=name, kind=KIND, input=asked, context=context, priority="next"
    )


async def _steps(work: ledger.Work) -> list[ledger.Step]:
    asked, steps = work.input, []

    async def after(*names: str) -> list[Any]:
        steps.extend({"key": name, "title": name} for name in names)
        return [await work.result(name) for name in names]

    ran = 0
    if asked["mode"] in ("update", "audit"):
        [begun] = await after("look")
        if begun is None:
            return steps
        parts = (
            ["update"]
            if asked["mode"] == "update"
            else [f"part:{index}" for index in range(begun["parts"])]
        )
        if None in (told := await after(*parts)):
            return steps
        if not parts or asked["mode"] == "update" and not told[0]["grown"]:
            asked = {**asked, "rounds": 0, "merge": asked["merge"] and bool(parts)}
    while ran < asked["rounds"]:
        ran += 1
        [told] = await after(f"round:{ran}")
        if told is None:
            return steps
        if told["over"]:
            break
    if asked["merge"] or ran and asked["merge_after_rounds"]:
        await after("merge")
    return steps


async def _do(step: ledger.Step, work: ledger.Work) -> Any:
    # The screens read and change the same documents in that event loop.
    return await background_work.on_the_apps_loop(_one, step["key"], work)


async def _one(step: str, work: ledger.Work) -> Any:
    from deeptutor.services.memory.consolidator.modes import audit, dedup, merge, update
    from deeptutor.services.memory.consolidator.modes._runtime import load_doc
    from deeptutor.services.memory.consolidator.runs import get_run_manager

    asked = work.input
    layer, key, language = asked["layer"], asked["key"], asked["language"]
    name, _, number = step.partition(":")
    async with get_run_manager().doing(work) as on_event:
        match name:
            case "look" if asked["mode"] == "update":
                return {"entries": len(load_doc(layer, key).all_entries())}
            case "look":
                begun = audit.begin_audit(layer, key, asked["budget"])
                if not begun["parts"]:
                    await on_event({"stage": "done", "no_doc": True})
                else:
                    await on_event(
                        {"stage": "chunked", "chunks": begun["parts"], "left": begun["left"]}
                    )
                return begun
            case "update":
                await update.update_records(
                    layer, key, language=language, budget=asked["budget"], on_event=on_event
                )
                # Counted from the start of the run, also when the app was closed in between.
                before = (await work.result("look"))["entries"]
                return {"grown": len(load_doc(layer, key).all_entries()) > before}
            case "part":
                begun = await work.result("look")
                return await audit.audit_part(
                    layer, key, int(number), begun, language=language, on_event=on_event
                )
            case "round":
                told = await dedup.dedup_round(
                    layer, key, int(number), asked["rounds"], language=language, on_event=on_event
                )
                if told["no_doc"]:
                    await on_event({"stage": "done", "no_doc": True})
                return told
            case "merge":
                await merge.run_merge(layer, key, on_event=on_event)
                return {}
    raise ValueError(f"unknown step {step!r}")


async def _product(work: ledger.Work) -> dict[str, Any] | None:
    if work.number:
        steps = (await ledger.seen_work(work.id, work.workspace))["steps"]
        if not steps or any(step["state"] != "done" for step in steps):
            return None
    return {"mode": work.input["mode"]}


ledger.define_work(KIND, ledger.Kind(_steps, _do, _product, scope=background_work.scope))


__all__ = ["KIND", "HostAway", "alone", "ask", "order", "target"]
