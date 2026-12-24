"""Consolidator runs as the screen sees them.

A "run" is one invocation of update / audit / dedup / merge on one document.
What it does, and when, is decided in the one ledger (``tidy_work.py``, ADR
0104). Here are its events, which flow through a buffered ring so that a
disconnecting client can re-attach by posting ``since=<cursor>`` to the events
endpoint and replay everything it missed, and its undo checkpoints.

Events and checkpoints live in memory. After a restart of the app the run goes
on by itself, keeps its id, and tells from there on what it does.

Concurrency rules
-----------------
A second run on the same document waits for the first. The same request again
joins the one that is not finished. Once a run reaches a terminal status
(``done`` / ``cancelled`` / ``error``) it stays in the registry so the UI can
re-attach to see the final trace; older runs evict on FIFO when
``_MAX_HISTORY`` is exceeded. An account sees only the runs of its own memory.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from pathlib import Path
import time
from typing import Any, Awaitable, Callable, Literal
import uuid

from deeptutor.services import background_work
from deeptutor.services.file_io import atomic_write_text as _atomic_write
from deeptutor.services.memory import paths
from deeptutor.services.memory.consolidator import tidy_work
from deeptutor.services.memory.document import merge, parse, serialize
from integration import background_work as ledger

logger = logging.getLogger(__name__)

RunMode = Literal["update", "audit", "dedup", "merge"]
RunStatus = Literal["queued", "running", "cancelled", "done", "error"]

_MAX_EVENTS_PER_RUN = 2000
_MAX_HISTORY = 200


@dataclass
class RunEvent:
    seq: int  # 0-based, monotonic per run
    ts: str  # ISO-8601 UTC
    payload: dict[str, Any]


@dataclass
class UndoCheckpoint:
    id: str
    ts: str
    layer: str
    key: str
    path: str
    existed: bool
    previous_content: str
    written_content: str
    action: str
    turn: int | None = None
    label: str | None = None


@dataclass
class Run:
    id: str
    layer: str
    key: str
    mode: RunMode
    params: dict[str, Any]
    language: str
    #: The memory it belongs to: the account and its workspace.
    memory: str
    status: RunStatus = "queued"
    started_at: str = ""
    ended_at: str | None = None
    error: str | None = None
    events: list[RunEvent] = field(default_factory=list)
    undo_stack: list[UndoCheckpoint] = field(default_factory=list)
    _next_seq: int = field(default=0, repr=False)
    _waiters: list[asyncio.Event] = field(default_factory=list, repr=False)
    #: The entry of the ledger, or ``None`` while there is no ledger.
    _work: dict[str, Any] | None = field(default=None, repr=False)
    _task: asyncio.Task | None = field(default=None, repr=False)
    _stopped: bool = field(default=False, repr=False)

    @property
    def active(self) -> bool:
        return self.status in ("queued", "running")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "layer": self.layer,
            "key": self.key,
            "mode": self.mode,
            "params": self.params,
            "language": self.language,
            "status": self.status,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "error": self.error,
            "event_count": len(self.events),
            "undo_count": len(self.undo_stack),
        }


class RunBusyError(RuntimeError):
    """Raised for an undo while a run is still writing the document."""


# ContextVar holds the current Run for handlers running inside the task.
# Mode code uses :func:`emit` indirectly via ``modes._runtime.emit``;
# we install our own on_event that pushes into the active run too.
_current_run: ContextVar[Run | None] = ContextVar("memory_run", default=None)


class RunManager:
    """Process-wide singleton — one manager knows every consolidator run.

    The instance is created on first call to :func:`get_run_manager`.
    """

    def __init__(self) -> None:
        self._runs: dict[str, Run] = {}  # In the order of their start.
        self._turns: dict[str, asyncio.Lock] = {}

    # ── Lookup ─────────────────────────────────────────────────────────

    async def find(self, run_id: str) -> Run | None:
        """The run, also one that an earlier run of the app has begun."""
        if run_id not in self._runs:
            await self._take_up_all()
        run = self._runs.get(run_id)
        return run if run and run.memory == _memory() else None

    async def list_for(self, layer: str | None = None, key: str | None = None) -> list[Run]:
        await self._take_up_all()
        return [
            run
            for run in self._runs.values()
            if run.memory == _memory() and layer in (None, run.layer) and key in (None, run.key)
        ]

    async def active_for(self, layer: str, key: str) -> Run | None:
        return next((run for run in await self.list_for(layer, key) if run.active), None)

    # ── Start ──────────────────────────────────────────────────────────

    async def start(
        self,
        *,
        layer: str,
        key: str,
        mode: RunMode,
        language: str = "en",
        budget: int | None = None,
        iterations: int | None = None,
        llm_selection: dict[str, Any] | None = None,
    ) -> Run:
        """Have the document tidied when it is its turn."""
        background_work.lives_here()
        params = {
            "budget": budget,
            "iterations": iterations,
            "language": language,
            "llm_selection": llm_selection,
        }
        for run in await self.list_for(layer, key):
            if run.active and not run._stopped and (run.mode, run.params) == (mode, params):
                return run
        asked = tidy_work.order(
            layer, key, mode, language=language, budget=budget, iterations=iterations
        )
        context = background_work.asker()
        if llm_selection and _is_there(llm_selection):
            context["model"] = llm_selection
        run = self._add(uuid.uuid4().hex, layer, key, mode, params, language)
        name = ":".join((mode, layer, key, _place(layer, key), run.id))
        try:
            run._work = await tidy_work.ask(name, asked, context)
        except tidy_work.HostAway:
            run._task = asyncio.create_task(self._alone(run, name, asked, context))
        except BaseException:
            del self._runs[run.id]
            raise
        else:
            self._follow(run)
        return run

    async def cancel(self, run_id: str) -> bool:
        run = await self.find(run_id)
        if run is None or not run.active:
            return False
        run._stopped = True
        if run._work is None:
            assert run._task is not None
            run._task.cancel()
        else:
            await self._tell_stop(run)
        return True

    async def undo_last(self, run_id: str) -> RunEvent | None:
        """Take back the latest write of the run. What was written after it stays."""
        from deeptutor.services.memory.store import get_memory_store

        run = await self.find(run_id)
        if run is None:
            raise KeyError(run_id)
        if await self.active_for(run.layer, run.key):
            raise RunBusyError("cancel the active run before undoing memory edits")
        if not run.undo_stack:
            return None

        checkpoint = run.undo_stack.pop()
        path = Path(checkpoint.path)
        async with get_memory_store().writing(path):
            now = path.read_text(encoding="utf-8") if path.exists() else ""
            restored = checkpoint.previous_content
            if now != checkpoint.written_content:
                restored = serialize(
                    merge(parse(checkpoint.written_content), parse(now), parse(restored))
                )
            if checkpoint.existed or parse(restored).all_entries():
                await asyncio.to_thread(_atomic_write, path, restored)
            else:
                await asyncio.to_thread(_remove_if_exists, path)

        return await self._emit(
            run,
            {
                "stage": "undo_applied",
                "run_id": run.id,
                "undo_id": checkpoint.id,
                "undo_depth": len(run.undo_stack),
                "layer": checkpoint.layer,
                "key": checkpoint.key,
                "turn": checkpoint.turn,
                "label": checkpoint.label,
                "action": checkpoint.action,
            },
        )

    # ── Event subscription ─────────────────────────────────────────────

    async def wait_for_events(self, run: Run, *, since: int) -> list[RunEvent]:
        """Return events since cursor; block until new ones arrive or done."""
        if since < 0:
            since = 0
        # Fast path: events already buffered past cursor.
        buffered = [event for event in run.events if event.seq >= since]
        if buffered:
            return buffered
        if not run.active:
            return []
        waiter = asyncio.Event()
        run._waiters.append(waiter)
        try:
            await waiter.wait()
        finally:
            try:
                run._waiters.remove(waiter)
            except ValueError:
                pass
        return [event for event in run.events if event.seq >= since]

    # ── What the ledger does ───────────────────────────────────────────

    @asynccontextmanager
    async def doing(
        self, work: ledger.Work
    ) -> AsyncIterator[Callable[[dict[str, Any]], Awaitable[None]]]:
        """One step of a run is done inside, and says there what happens."""
        run = self._runs.get(work.key.rpartition(":")[2])
        if run is None:
            run = self._take_up(await ledger.seen_work(work.id, work.workspace))
        if run.status == "queued":
            run.status = "running"
            await self._emit(run, {"stage": "run_started", "run_id": run.id, "mode": run.mode})

        async def on_event(event: dict[str, Any]) -> None:
            await self._emit(run, event)

        token = _current_run.set(run)
        try:
            yield on_event
        finally:
            _current_run.reset(token)

    async def _take_up_all(self) -> None:
        """What an earlier run of the app has left in the ledger."""
        from deeptutor.multi_user.context import get_current_user

        with suppress(ledger.HostAway, ledger.WorkRefused):
            background_work.lives_here()
            for work in await ledger.work_of(get_current_user().id, tidy_work.KIND):
                _mode, layer, key, place, _run_id = work["key"].split(":")
                if work["state"] not in ledger.ENDED and place == _place(layer, key):
                    self._take_up(work)

    def _take_up(self, work: dict[str, Any]) -> Run:
        mode, layer, key, _, run_id = work["key"].split(":")
        if run_id in self._runs:
            return self._runs[run_id]
        run = self._add(run_id, layer, key, mode, {}, "")  # type: ignore[arg-type]
        # A page that was open meanwhile goes on after the last event it has seen.
        run._next_seq = int(time.time() * 1000)
        run._work = work
        self._follow(run)
        return run

    def _add(
        self, run_id: str, layer: str, key: str, mode: RunMode, params: dict[str, Any], language: str
    ) -> Run:
        run = self._runs[run_id] = Run(
            id=run_id,
            layer=layer,
            key=key,
            mode=mode,
            params=params,
            language=language,
            memory=_memory(),
            started_at=_now_iso(),
        )
        for old in [old for old in self._runs.values() if not old.active][: -_MAX_HISTORY or None]:
            del self._runs[old.id]
        return run

    def _follow(self, run: Run) -> None:
        run._task = asyncio.create_task(self._until_the_end(run))

    async def _until_the_end(self, run: Run) -> None:
        """The state on the screen is the one of the ledger."""
        assert run._work is not None
        told = None
        try:
            async for work in ledger.views_of(run._work):
                state, reason = work["state"], work["reason"] or {}
                if state == "done":
                    return await self._end(run, "done")
                if state == "stopped":
                    return await self._end(run, "cancelled")
                if run._stopped:
                    if state != "stopping":
                        await self._tell_stop(run)
                    continue
                final = state in ledger.ENDED or ledger.needs_the_learner(work)
                if final:
                    if state not in ledger.ENDED:
                        # The page says that it has ended. So it does not go on later.
                        await self._tell_stop(run)
                    return await self._end(run, "error", reason.get("message") or state)
                waits = reason.get("message") if state == "waiting" else None
                if waits and waits != told:
                    await self._emit(run, {"stage": "waiting", "message": waits})
                told = waits
        except ledger.WorkRefused as exc:  # The ledger does not know it any more.
            await self._end(run, "error", str(exc))

    async def _tell_stop(self, run: Run) -> None:
        # When the Host is away just now, the next look tells it once more.
        with suppress(ledger.HostAway):
            await ledger.stop_work(run._work["id"], run._work["workspace"])  # type: ignore[index]

    async def _alone(
        self, run: Run, name: str, asked: dict[str, Any], context: dict[str, Any]
    ) -> None:
        turn = self._turns.setdefault(tidy_work.target(run.layer, run.key), asyncio.Lock())
        try:
            async with turn:
                await tidy_work.alone(name, asked, context)
        except asyncio.CancelledError:
            await self._end(run, "cancelled")
        except Exception as exc:  # noqa: BLE001
            logger.warning("consolidator run failed (%s): %s", name, exc, exc_info=True)
            await self._end(run, "error", str(exc))
        else:
            await self._end(run, "done")

    async def _end(self, run: Run, status: RunStatus, error: str | None = None) -> None:
        run.status, run.error, run.ended_at = status, error, _now_iso()
        if status == "cancelled":
            await self._emit(run, {"stage": "cancelled"})
        if status == "error":
            await self._emit(run, {"stage": "error", "message": error})
        await self._emit(run, {"stage": "run_ended", "status": status})

    async def _emit(self, run: Run, payload: dict[str, Any]) -> RunEvent:
        event = RunEvent(seq=run._next_seq, ts=_now_iso(), payload=payload)
        run._next_seq += 1
        run.events.append(event)
        if len(run.events) > _MAX_EVENTS_PER_RUN:
            # Cursors are absolute. Never renumber retained events: a client
            # may reconnect with a cursor issued before this ring wrapped.
            run.events.pop(0)
        for w in list(run._waiters):
            w.set()
        return event


_manager: RunManager | None = None


def get_run_manager() -> RunManager:
    global _manager
    if _manager is None:
        _manager = RunManager()
    return _manager


def reset_run_manager_for_tests() -> None:
    global _manager
    _manager = None


def current_run() -> Run | None:
    """Return the run currently driving the active task, if any.

    Used by the LLM-IO event emitter so it can attach per-turn payloads
    to whichever run is calling out to the model.
    """
    return _current_run.get()


def push_undo_checkpoint(
    *,
    layer: str,
    key: str,
    path: Path,
    existed: bool,
    previous_content: str,
    written_content: str,
    action: str,
    turn: int | None = None,
    label: str | None = None,
) -> int:
    """Register a per-write rollback snapshot on the active run."""
    run = _current_run.get()
    if run is None:
        return 0
    run.undo_stack.append(
        UndoCheckpoint(
            id=uuid.uuid4().hex,
            ts=_now_iso(),
            layer=layer,
            key=key,
            path=str(path),
            existed=existed,
            previous_content=previous_content,
            written_content=written_content,
            action=action,
            turn=turn,
            label=label,
        )
    )
    return len(run.undo_stack)


def _memory() -> str:
    return str(paths.memory_root())


def _place(layer: str, key: str) -> str:
    """An account can have the same document in several workspaces."""
    return tidy_work.target(layer, key).partition(":")[2][:16]


def _is_there(llm_selection: dict[str, Any]) -> bool:
    """A picked model that is gone gives way to the usual one."""
    from deeptutor.services.model_selection.runtime import (
        activate_llm_selection,
        reset_llm_selection,
    )

    try:
        _config, token = activate_llm_selection(llm_selection)
    except Exception as exc:  # noqa: BLE001
        logger.warning("memory: ignoring unresolvable selection %s: %s", llm_selection, exc)
        return False
    reset_llm_selection(token)
    return True


def _now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def _remove_if_exists(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        return


__all__ = [
    "Run",
    "RunBusyError",
    "RunEvent",
    "RunManager",
    "RunMode",
    "RunStatus",
    "UndoCheckpoint",
    "current_run",
    "get_run_manager",
    "push_undo_checkpoint",
    "reset_run_manager_for_tests",
]
