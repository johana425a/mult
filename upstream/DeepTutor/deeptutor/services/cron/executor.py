"""Run a due cron job for its owner (chat session or partner conversation)."""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import sys
from typing import Any

from deeptutor.services.cron.service import CronJob
from deeptutor.product_brand import PRODUCT_NAME

logger = logging.getLogger(__name__)


async def execute_job(job: CronJob) -> tuple[str, str | None]:
    """Returns ``(status, error)``; see :class:`CronService` for the values."""
    if job.owner.kind == "partner":
        return await _execute_partner_job(job)
    return await _execute_chat_job(job)


def _reminder_prompt(job: CronJob) -> str:
    return (
        "The scheduled time has arrived. Deliver this reminder to the user now, "
        "as a brief and natural message in their language. Speak directly to them; "
        "do not narrate scheduler status or mention internal job ids.\n\n"
        f"Reminder: {job.message}"
    )


def _notification_text(text: str, *, limit: int = 240) -> str:
    compact = " ".join(str(text or "").split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1].rstrip() + "…"


async def _maybe_send_desktop_notification(job: CronJob, text: str) -> None:
    """Best-effort local desktop notification for interactive reminders.

    DeepTutor still persists/delivers through its normal chat or partner
    channel. This is only a convenience for local macOS runs; failures are
    deliberately non-fatal because launchd/headless servers often cannot
    show notifications.
    """
    if sys.platform != "darwin":
        return
    if not text.strip():
        return
    if job.owner.kind == "partner" and (job.owner.channel or "web") != "web":
        return

    title = f"{PRODUCT_NAME}: {job.name or 'Reminder'}"
    body = _notification_text(text)
    try:
        proc = await asyncio.create_subprocess_exec(
            "osascript",
            "-e",
            "on run argv",
            "-e",
            "display notification (item 1 of argv) with title (item 2 of argv)",
            "-e",
            "end run",
            body,
            title,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=5)
        if proc.returncode:
            logger.debug("macOS notification failed: %s", stderr.decode(errors="ignore"))
    except Exception:
        logger.debug("macOS notification failed", exc_info=True)


async def _execute_partner_job(job: CronJob) -> tuple[str, str | None]:
    from deeptutor.services.cron import partner_work

    try:
        return await partner_work.deliver(job)
    except partner_work.HostAway:
        await deliver_to_partner(job)
        return "ok", None


async def deliver_to_partner(job: CronJob) -> None:
    """Run the partner turn and publish the reply through the original channel."""
    from deeptutor.partners.bus.events import InboundMessage
    from deeptutor.services.partners import get_partner_manager

    instance = get_partner_manager().get_partner(job.owner.partner_id)
    if not instance or not instance.running or not instance.runner:
        raise RuntimeError("partner not running")

    metadata = dict(job.owner.channel_meta or {})
    metadata["_cron_job_id"] = job.id
    msg = InboundMessage(
        channel=job.owner.channel or "web",
        sender_id="cron",
        chat_id=job.owner.chat_id or "cron",
        content=_reminder_prompt(job),
        metadata=metadata,
        session_key_override=job.owner.session_key or None,
    )
    delivery_meta: dict[str, Any] = dict(job.owner.channel_meta or {})
    final = await instance.runner.process_message(msg, delivery_meta=delivery_meta)
    final = final.strip()
    if not final:
        raise RuntimeError("turn produced no answer")

    if not delivery_meta.get("_streamed"):
        from deeptutor.partners.bus.events import OutboundMessage

        delivery_meta["_cron_job_id"] = job.id
        await instance.runner.bus.publish_outbound(
            OutboundMessage(
                channel=msg.channel,
                chat_id=msg.chat_id,
                content=final,
                metadata=delivery_meta,
            )
        )
    await _maybe_send_desktop_notification(job, final)


# The question that a due task puts into its conversation. The time it was
# promised for is part of it: a task that came due while the app was closed is
# answered later, and both sides should see that.
_DUE_TEXT = {
    "zh": "定时任务到时间了（约定时间：{when}）。请现在直接完成：\n\n{task}",
    "ja": "予約したタスクの時刻になりました（予定時刻：{when}）。いま実行してください：\n\n{task}",
    "en": "A scheduled task is due (planned for {when}). Please do it now:\n\n{task}",
}


def _due_text(job: CronJob, due_ms: int) -> str:
    from deeptutor.services.llm.turn_recovery import normalize_language, script_language

    language = script_language(job.message) or normalize_language(job.owner.language)
    when = datetime.fromtimestamp(due_ms / 1000).astimezone().strftime("%Y-%m-%d %H:%M")
    return _DUE_TEXT[language].format(when=when, task=job.message)


async def _execute_chat_job(job: CronJob) -> tuple[str, str | None]:
    """Start the due task as an ordinary turn of the conversation it came from.

    The turn owns everything that follows: the answer appears in the chat while
    it is written, it can ask, be stopped and be continued, and a failure shows
    there. This function therefore does not wait for the answer, so that a turn
    that waits for its learner never delays another task.
    """
    from deeptutor.multi_user.models import CurrentUser
    from deeptutor.multi_user.paths import local_admin_user, scope_for_user, user_context
    from deeptutor.services.workspace.context import data_workspace_ids, workspace_context
    from deeptutor.services.workspace.models import WorkspaceError

    if job.owner.is_admin:
        user = local_admin_user()
    else:
        user = CurrentUser(
            id=job.owner.user_id,
            username=job.owner.user_id,
            role="user",
            scope=scope_for_user(job.owner.user_id, is_admin=False),
        )

    with user_context(user):
        # A conversation can be moved to another workspace after it scheduled a
        # task. Its own workspace first, then the others.
        unavailable = ""
        for workspace_id in dict.fromkeys([job.owner.workspace_id, *data_workspace_ids()]):
            try:
                with workspace_context(workspace_id):
                    outcome = await _start_chat_turn(job, workspace_id)
            except WorkspaceError as exc:
                unavailable = str(exc)
                continue
            if outcome is not None:
                return outcome
    if unavailable:
        return "error", unavailable
    return "gone", "session no longer exists"


async def _start_chat_turn(job: CronJob, workspace_id: str) -> tuple[str, str | None] | None:
    """Start the turn in the current scope; ``None`` when the session is not here."""
    from deeptutor.app.container import get_application_container
    from deeptutor.core.turn_request import TurnRequest
    from deeptutor.services.cron.started import announce
    from deeptutor.services.session.turn_rejection import describe_rejection

    container = get_application_container()
    store = container.store_provider.get()
    session = await store.get_session(job.owner.session_id)
    if session is None:
        return None

    due_ms = int(job.state.next_run_at_ms or 0)
    preferences = session.get("preferences") or {}
    request: dict[str, Any] = {
        "content": _due_text(job, due_ms),
        # One submission per due time: a restart between the start of the turn
        # and the removal of the job finds this turn again, not a second one.
        "client_submission_id": f"cron-{job.id}-{due_ms}",
        "session_id": job.owner.session_id,
        "language": job.owner.language or "en",
        # The task runs with what the conversation uses now, and changes none
        # of it. The model comes from the saved choice of the conversation.
        "capability_once": True,
        "preserve_session_preferences": True,
        "knowledge_bases": list(preferences.get("knowledge_bases") or []),
        "scheduled_task_id": job.id,
    }
    if job.owner.file_access != "default":
        # Nobody watches this turn, so it never gets wider access to files than
        # the turn that scheduled it had.
        request["workspace_access"] = "workspace"
    about = {
        "workspace_id": workspace_id,
        "session_id": job.owner.session_id,
        "name": job.name,
        "title": str(session.get("title") or ""),
    }
    try:
        _session, turn = await container.turns.start_turn(TurnRequest(**request))
    except RuntimeError as exc:
        described = describe_rejection(exc, language=job.owner.language)
        if described["metadata"]["reason"] == "turn_in_progress":
            active = await store.get_active_turn(job.owner.session_id)
            if active and active.get("status") == "waiting_input":
                # The conversation waits for its learner, perhaps for days.
                announce(f"waiting-{job.id}-{due_ms}", waiting=True, **about)
            return "busy", None
        logger.warning("Scheduled task %s could not start: %s", job.id, exc)
        return "error", str(exc)

    turn_id = str(turn["id"])
    await _question_is_stored(store, job.owner.session_id, turn_id)
    announce(turn_id, waiting=False, **about)
    await _maybe_send_desktop_notification(job, job.message)
    return "ok", None


async def _question_is_stored(store: Any, session_id: str, turn_id: str) -> None:
    """Wait until a page that reads the conversation now finds the question."""
    for _ in range(50):
        message = await store.get_last_message(session_id, "user")
        if message and (message.get("metadata") or {}).get("turn_id") == turn_id:
            return
        await asyncio.sleep(0.1)


__all__ = ["deliver_to_partner", "execute_job"]
