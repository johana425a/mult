"""Built-in cron service — scheduled tasks for chat and partners.

A trimmed-down take on nanobot's CronService (docs/ref/nanobot): same job
semantics (``at`` / ``every`` / ``cron`` schedules) with a WAL SQLite
repository shared by every backend worker. Only the elected background leader
runs the scheduler; any worker may safely create, inspect, or cancel jobs.

Jobs carry an *owner*: a chat session (a turn is started in that session) or
a partner conversation (the prompt is injected into the partner's message bus
and the reply rides the original IM channel). The executor lives in
:mod:`deeptutor.services.cron.executor`.

A one-shot job stays stored until its delivery succeeded (ADR 0041). The app
runs on a learner's computer: it is closed, asleep or answering something else
at many due times, and a promised reminder must not disappear for that.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
import logging
from pathlib import Path
import time
from typing import Any, Awaitable, Callable
import uuid

from deeptutor.services.cron.repository import CronRepository, SQLiteCronRepository

logger = logging.getLogger(__name__)

# Re-check the schedule at least this often even when nothing is due —
# cheap, and it picks up externally-edited stores within a minute.
_MAX_SLEEP_SECONDS = 60.0
_MAX_RUN_HISTORY = 10
# Jobs that came due while the app was closed wait this long after the start,
# so that the other local services are up before their turns begin.
_STARTUP_GRACE_MS = 20_000
# The conversation is answering something else: look again after this time.
_BUSY_RETRY_MS = 15_000
# A one-shot that could not be delivered is tried again after these waits, and
# after that once per start of the app.
_RETRY_DELAYS_MS = (60_000, 300_000, 900_000)


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class CronSchedule:
    """When a job runs: one-shot, fixed interval, or cron expression."""

    kind: str  # "at" | "every" | "cron"
    at_ms: int | None = None  # "at": epoch ms
    every_seconds: int | None = None  # "every": interval
    expr: str | None = None  # "cron": e.g. "0 9 * * *"
    tz: str | None = None  # "cron": IANA timezone


@dataclass
class CronOwner:
    """Who scheduled the job and where its output goes."""

    kind: str  # "chat" | "partner"
    user_id: str = ""  # chat: owning user
    is_admin: bool = True  # chat: scope restore
    session_id: str = ""  # chat: reply lands in this session
    workspace_id: str = ""  # chat: content workspace that holds the session
    # chat: file access of the turn that scheduled the job. "default" follows
    # the learner's current setting; anything else stays inside the workspace.
    file_access: str = "workspace"
    language: str = "en"
    partner_id: str = ""  # partner: owning partner
    channel: str = ""  # partner: originating channel
    chat_id: str = ""  # partner: originating chat
    session_key: str = ""  # partner: conversation key
    channel_meta: dict[str, Any] = field(default_factory=dict)  # partner: thread/reply metadata

    @property
    def key(self) -> str:
        if self.kind == "partner":
            return f"partner:{self.partner_id}"
        return f"chat:{self.user_id or 'local-admin'}"


@dataclass
class CronRunRecord:
    run_at_ms: int
    status: str  # "ok" | "error" | "skipped" | "unsure" | "gone"
    duration_ms: int = 0
    error: str | None = None


@dataclass
class CronJobState:
    next_run_at_ms: int | None = None
    last_run_at_ms: int | None = None
    last_status: str | None = None
    last_error: str | None = None
    run_history: list[CronRunRecord] = field(default_factory=list)


@dataclass
class CronJob:
    id: str
    name: str
    message: str
    schedule: CronSchedule
    owner: CronOwner
    enabled: bool = True
    delete_after_run: bool = False
    created_at_ms: int = 0
    state: CronJobState = field(default_factory=CronJobState)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CronJob":
        state = dict(data.get("state") or {})
        state["run_history"] = [CronRunRecord(**record) for record in state.get("run_history", [])]
        # A field that another version of the app stored must not stop the
        # scheduler for every other job.
        owner = data.get("owner") or {"kind": "chat"}
        known = {item.name for item in fields(CronOwner)}
        return cls(
            id=str(data["id"]),
            name=str(data.get("name") or ""),
            message=str(data.get("message") or ""),
            schedule=CronSchedule(**(data.get("schedule") or {"kind": "every"})),
            owner=CronOwner(**{key: value for key, value in owner.items() if key in known}),
            enabled=bool(data.get("enabled", True)),
            delete_after_run=bool(data.get("delete_after_run", False)),
            created_at_ms=int(data.get("created_at_ms", 0)),
            state=CronJobState(**state),
        )


def compute_next_run(schedule: CronSchedule, now_ms: int) -> int | None:
    """Next due time in epoch ms, or ``None`` for never/expired."""
    if schedule.kind == "at":
        if schedule.at_ms and schedule.at_ms > now_ms:
            return schedule.at_ms
        return None

    if schedule.kind == "every":
        if not schedule.every_seconds or schedule.every_seconds <= 0:
            return None
        return now_ms + schedule.every_seconds * 1000

    if schedule.kind == "cron" and schedule.expr:
        try:
            from zoneinfo import ZoneInfo

            from croniter import croniter

            tz = ZoneInfo(schedule.tz) if schedule.tz else datetime.now().astimezone().tzinfo
            base = datetime.fromtimestamp(now_ms / 1000, tz=tz)
            next_dt = croniter(schedule.expr, base).get_next(datetime)
            return int(next_dt.timestamp() * 1000)
        except ImportError:
            raise ValueError(
                "cron expressions need the 'croniter' package — "
                "use an 'every' or 'at' schedule instead"
            ) from None
        except Exception as exc:
            raise ValueError(f"invalid cron expression {schedule.expr!r}: {exc}") from None

    return None


def validate_schedule(schedule: CronSchedule) -> None:
    """Reject schedules that could never run (raises ValueError)."""
    if schedule.kind == "at":
        if not schedule.at_ms:
            raise ValueError("'at' schedules need a time")
        if schedule.at_ms <= _now_ms():
            raise ValueError("'at' time is in the past")
        return
    if schedule.kind == "every":
        if not schedule.every_seconds or schedule.every_seconds < 30:
            raise ValueError("'every' interval must be at least 30 seconds")
        return
    if schedule.kind == "cron":
        if schedule.tz:
            try:
                from zoneinfo import ZoneInfo

                ZoneInfo(schedule.tz)
            except Exception:
                raise ValueError(f"unknown timezone {schedule.tz!r}") from None
        # Raises ValueError on bad/unsupported expressions.
        if compute_next_run(schedule, _now_ms()) is None:
            raise ValueError(f"cron expression {schedule.expr!r} never fires")
        return
    raise ValueError(f"unknown schedule kind {schedule.kind!r}")


class CronService:
    """Shared job store plus the leader-owned in-process scheduler."""

    def __init__(
        self,
        store_path: Path | None = None,
        on_job: Callable[[CronJob], Awaitable[tuple[str, str | None]]] | None = None,
        *,
        repository: CronRepository | None = None,
        legacy_store_path: Path | None = None,
        change_notifier: Callable[[], None] | None = None,
    ) -> None:
        """``on_job`` returns ``(status, error)``.

        ``ok``, ``error`` and ``skipped`` are recorded outcomes. ``busy`` means
        that nothing was tried, or that it is still being done, and the job stays
        due; ``unsure`` that it may have been delivered and is not repeated;
        ``gone`` that its conversation no longer exists, which ends the job.
        """
        if repository is None:
            if store_path is None:
                raise ValueError("store_path or repository is required")
            repository = SQLiteCronRepository(store_path, legacy_path=legacy_store_path)
        self.store_path = Path(store_path) if store_path is not None else None
        self.repository = repository
        self.on_job = on_job
        self.change_notifier = change_notifier
        self._jobs: dict[str, CronJob] = {}
        self._loaded = False
        self._loaded_revision = -1
        self._timer_task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self._running = False
        # Due jobs that wait for a moment, by the time to look at them again.
        # Not stored: a job keeps the time it was due, which also names its
        # turn, and a restart looks at every due job again.
        self._held: dict[str, float] = {}

    # ── persistence ───────────────────────────────────────────────

    def _load(self, *, force: bool = False) -> None:
        revision = self.repository.revision()
        if self._loaded and not force and revision == self._loaded_revision:
            return
        self._loaded = True
        self._jobs = {
            job.id: job
            for job in (CronJob.from_dict(raw) for raw in self.repository.list_payloads())
        }
        self._loaded_revision = revision
        self._held = {job_id: at for job_id, at in self._held.items() if job_id in self._jobs}

    def reload(self) -> None:
        """Refresh the leader's snapshot after another worker changes jobs."""
        self._load(force=True)
        self._wake.set()

    def _changed(self) -> None:
        self._loaded_revision = self.repository.revision()
        self._wake.set()
        if self.change_notifier is not None:
            self.change_notifier()

    # ── job management ────────────────────────────────────────────

    def add_job(
        self,
        *,
        name: str,
        message: str,
        schedule: CronSchedule,
        owner: CronOwner,
        delete_after_run: bool | None = None,
    ) -> CronJob:
        self._load()
        validate_schedule(schedule)
        if not message.strip():
            raise ValueError("message is required")
        job = CronJob(
            id=uuid.uuid4().hex[:10],
            name=name.strip() or message.strip()[:48],
            message=message.strip(),
            schedule=schedule,
            owner=owner,
            # One-shot jobs clean up after themselves unless told otherwise.
            delete_after_run=(
                delete_after_run if delete_after_run is not None else schedule.kind == "at"
            ),
            created_at_ms=_now_ms(),
        )
        job.state.next_run_at_ms = compute_next_run(schedule, _now_ms())
        self._jobs[job.id] = job
        self.repository.upsert(asdict(job))
        self._changed()
        return job

    def list_jobs(self, owner_key: str | None = None) -> list[CronJob]:
        self._load()
        jobs = list(self._jobs.values())
        if owner_key is not None:
            jobs = [job for job in jobs if job.owner.key == owner_key]
        return sorted(jobs, key=lambda job: job.state.next_run_at_ms or 0)

    def get_job(self, job_id: str) -> CronJob | None:
        self._load()
        return self._jobs.get(job_id)

    def cancel_job(self, job_id: str, *, owner_key: str | None = None) -> bool:
        """Remove a job; ``owner_key`` scopes the cancel to its owner."""
        self._load()
        job = self._jobs.get(job_id)
        if job is None:
            return False
        if owner_key is not None and job.owner.key != owner_key:
            return False
        removed = self.repository.delete(job_id, owner_key=owner_key)
        if removed:
            self._jobs.pop(job_id, None)
            self._changed()
        return removed

    def remove_owner_jobs(self, owner_key: str) -> int:
        """Drop every job belonging to *owner_key* (e.g. a destroyed partner)."""
        self._load()
        doomed = [job_id for job_id, job in self._jobs.items() if job.owner.key == owner_key]
        removed = self.repository.delete_owner(owner_key)
        for job_id in doomed:
            del self._jobs[job_id]
        if removed:
            self._changed()
        return removed

    # ── scheduler ─────────────────────────────────────────────────

    async def start(self) -> None:
        if self._running:
            return
        self._load()
        # Every job whose due time passed while the app was closed runs once
        # now, one-shots included: next_run in the past stays "due".
        now = _now_ms()
        self._held = {
            job.id: now + _STARTUP_GRACE_MS
            for job in self._jobs.values()
            if job.state.next_run_at_ms and job.state.next_run_at_ms <= now
        }
        self._running = True
        self._timer_task = asyncio.create_task(self._loop(), name="cron:scheduler")
        logger.info("Cron service started (%d jobs)", len(self._jobs))

    async def stop(self) -> None:
        self._running = False
        if self._timer_task:
            self._timer_task.cancel()
            try:
                await self._timer_task
            except asyncio.CancelledError:
                pass
            self._timer_task = None

    async def _loop(self) -> None:
        while self._running:
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Cron tick failed")
            sleep_s = self._seconds_until_next_due()
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=sleep_s)
            except asyncio.TimeoutError:
                pass

    def _look_at(self, job: CronJob) -> float | None:
        """When to look at the job next, or ``None`` for not at all."""
        if not job.enabled or not job.state.next_run_at_ms:
            return None
        return max(job.state.next_run_at_ms, self._held.get(job.id, 0))

    def _seconds_until_next_due(self) -> float:
        due_times = [at for at in map(self._look_at, self._jobs.values()) if at is not None]
        if not due_times:
            return _MAX_SLEEP_SECONDS
        delta_s = (min(due_times) - _now_ms()) / 1000
        return max(0.05, min(delta_s, _MAX_SLEEP_SECONDS))

    async def _tick(self) -> None:
        self._load()
        now = _now_ms()
        for job in list(self._jobs.values()):
            look_at = self._look_at(job)
            if look_at is None or look_at > now:
                continue
            await self._run_job(job)

    async def _run_job(self, job: CronJob) -> None:
        started = _now_ms()
        status, error = "skipped", None
        if self.on_job is not None:
            try:
                status, error = await self.on_job(job)
            except Exception as exc:  # noqa: BLE001
                status, error = "error", f"{type(exc).__name__}: {exc}"
                logger.exception("Cron job %s (%s) crashed", job.id, job.name)

        self._load()
        if job.id not in self._jobs:
            return  # cancelled while it ran
        if status == "busy":
            self._held[job.id] = _now_ms() + _BUSY_RETRY_MS
            return
        self._jobs[job.id] = job
        self._held.pop(job.id, None)
        job.state.last_run_at_ms = started
        job.state.last_status = status
        job.state.last_error = error
        job.state.run_history.append(
            CronRunRecord(
                run_at_ms=started,
                status=status,
                duration_ms=_now_ms() - started,
                error=error,
            )
        )
        job.state.run_history = job.state.run_history[-_MAX_RUN_HISTORY:]

        one_shot = job.delete_after_run or job.schedule.kind == "at"
        finished = status == "gone" or (one_shot and status in ("ok", "unsure"))
        if one_shot and not finished:
            finished = not self._keep_for_retry(job)
        elif not finished:
            job.state.next_run_at_ms = compute_next_run(job.schedule, _now_ms())
            finished = job.state.next_run_at_ms is None
        if finished:
            self._jobs.pop(job.id, None)
            self.repository.delete(job.id)
        else:
            self.repository.upsert(asdict(job))
        self._changed()

    def _keep_for_retry(self, job: CronJob) -> bool:
        """Hold a one-shot that was not delivered; False when it is given up."""
        failures = 0
        for record in reversed(job.state.run_history):
            if record.status == "ok":
                break
            failures += 1
        if failures >= _MAX_RUN_HISTORY:
            logger.warning("Cron job %s (%s) given up: %s", job.id, job.name, job.state.last_error)
            return False
        waits = _RETRY_DELAYS_MS
        self._held[job.id] = (
            _now_ms() + waits[failures - 1] if failures <= len(waits) else float("inf")
        )
        return True


_service: CronService | None = None


def get_cron_service() -> CronService:
    """Process-wide cron service, anchored at the admin workspace."""
    global _service
    if _service is None:
        from deeptutor.multi_user.paths import get_admin_path_service
        from deeptutor.services.cron.executor import execute_job

        root = get_admin_path_service().workspace_root / "cron"
        _service = CronService(
            store_path=root / "jobs.sqlite3",
            legacy_store_path=root / "jobs.json",
            on_job=execute_job,
        )
    return _service


__all__ = [
    "CronJob",
    "CronOwner",
    "CronSchedule",
    "CronService",
    "compute_next_run",
    "get_cron_service",
    "validate_schedule",
]
