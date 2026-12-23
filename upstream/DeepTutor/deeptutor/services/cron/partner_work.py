"""A due task of a partner, as work of the one ledger (ADR 0104).

The scheduler decides when a task is due. The partner then writes for as long as
the model takes, and sends the answer out of the app. In the ledger that holds up
no other task, takes its place behind the learner's own requests, and happens
once per due time, also when the app is closed in between.

A due task of a conversation needs no entry: it only starts a turn, which has a
name of its own for each due time (ADR 0041).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from deeptutor.services import background_work
from integration import background_work as ledger
from integration.background_work import HostAway

if TYPE_CHECKING:
    from deeptutor.services.cron.service import CronJob

_KIND = "partner-task"
#: What this run of the app has asked for, by the task and its due time.
_asked: dict[tuple[str, int], dict[str, Any]] = {}


async def deliver(job: CronJob) -> tuple[str, str | None]:
    """How far it is, in the words of the scheduler. Raises ``HostAway`` without a ledger."""
    background_work.lives_here()
    due_ms = int(job.state.next_run_at_ms or 0)
    this = (job.id, due_ms)
    if work := _asked.get(this):
        work = await ledger.seen_work(work["id"], work["workspace"])
    else:
        work = await background_work.ask(
            _KIND,
            f"{job.id}:{due_ms}",
            wanted_by=f"schedule:{job.id}",
            title=job.name,
            input={},
            targets=[f"partner:{job.owner.partner_id}"],
            priority="next",
        )
        _asked[this] = work
    reason = work["reason"] or {}
    if work["state"] not in ledger.ENDED and not ledger.needs_the_learner(work):
        return "busy", None
    del _asked[this]
    if work["state"] == "done":
        return "ok", None
    if reason.get("code") == "unclear":
        # The app was closed while it was being sent. Nobody is told twice.
        await ledger.settle_step(work, again=False)
        return "unsure", "the app was closed while this was being delivered"
    return "error", reason.get("message") or work["state"]


async def _steps(work: ledger.Work) -> list[ledger.Step]:
    return [{"key": "deliver", "title": work.key, "effect": True}]


async def _do(_step: ledger.Step, work: ledger.Work) -> dict[str, Any]:
    return await background_work.on_the_apps_loop(_deliver, work.key.partition(":")[0])


async def _deliver(job_id: str) -> dict[str, Any]:
    from deeptutor.services.cron.executor import deliver_to_partner
    from deeptutor.services.cron.service import get_cron_service

    if job := get_cron_service().get_job(job_id):  # Otherwise cancelled meanwhile.
        await deliver_to_partner(job)
    return {}


async def _product(work: ledger.Work) -> dict[str, Any] | None:
    steps = (await ledger.seen_work(work.id, work.workspace))["steps"]
    return {} if any(step["state"] == "done" for step in steps) else None


ledger.define_work(_KIND, ledger.Kind(_steps, _do, _product, scope=background_work.place))


__all__ = ["HostAway", "deliver"]
