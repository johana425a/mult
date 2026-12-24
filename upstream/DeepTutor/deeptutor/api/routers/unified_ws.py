"""Unified WebSocket adapter for turn execution and replayable streaming.

All mutating operations are commands on :class:`TurnApplicationService`.
Subscriptions and active-turn checks are deliberately read-only, including
when the owner worker has disappeared and leader recovery is still pending.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import TypeAdapter, ValidationError

from deeptutor.api.contracts.turn_protocol import (
    PROTOCOL_VERSION,
    ClientCommand,
    StartTurnCommand,
)

router = APIRouter()
logger = logging.getLogger(__name__)
_CLIENT_COMMAND_ADAPTER = TypeAdapter(ClientCommand)


def _clean_answers(value: Any) -> list[dict[str, Any]] | None:
    if not isinstance(value, list):
        return None
    cleaned: list[dict[str, Any]] = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        question_id = str(entry.get("questionId") or entry.get("id") or "").strip()
        if question_id:
            cleaned.append({"questionId": question_id, "text": str(entry.get("text") or "")})
    return cleaned or None


def _default_language() -> str:
    try:
        from deeptutor.services.settings.interface_settings import get_response_language

        return str(get_response_language(default="en") or "en")
    except Exception:
        return "en"


@router.websocket("/ws")
async def unified_websocket(ws: WebSocket) -> None:
    from deeptutor.api.routers.auth import enter_workspace, ws_auth_failed, ws_require_auth
    from deeptutor.app.container import get_application_container
    from deeptutor.multi_user.context import reset_current_user

    user_token = await ws_require_auth(ws, in_workspace=False)
    if user_token is ws_auth_failed:
        return

    # The folder of the workspace can be on a drive that is not connected. A
    # refused connection would say nothing: the page tried again and again and
    # showed the question as being answered.
    out_of_reach = enter_workspace(ws)
    await ws.accept()
    closed = False
    subscription_tasks: dict[str, asyncio.Task[None]] = {}
    # Language for calm copy on this socket: the last language a command
    # carried, else the account's reply language.
    socket_language: Any = _default_language()

    # Resolve once after authentication. Context variables are copied into
    # subscription tasks, so the socket remains in one stable StoreScope.
    container = getattr(ws.app.state, "application_container", None)
    if container is None:
        container = get_application_container()
        await container.start()
    turns = container.turns

    async def safe_send(data: dict[str, Any]) -> None:
        nonlocal closed
        if closed:
            return
        try:
            payload = {**data, "protocol_version": PROTOCOL_VERSION}
            await ws.send_text(json.dumps(payload, ensure_ascii=False, default=str))
        except Exception:
            closed = True

    async def send_protocol_error(
        message: str,
        *,
        error_code: str,
        session_id: str = "",
        turn_id: str = "",
        retryable: bool = False,
        cause_code: str = "",
        reason: str = "",
    ) -> None:
        await safe_send(
            {
                "type": "protocol_error",
                "error_code": error_code,
                "message": message,
                "content": message,
                "retryable": retryable,
                "metadata": {
                    "error_code": error_code,
                    "cause_code": cause_code,
                    "retryable": retryable,
                    **({"reason": reason} if reason else {}),
                },
                "session_id": session_id,
                "turn_id": turn_id,
            }
        )

    async def send_outdated_client(error_code: str) -> None:
        """A command this server cannot read: the window runs an older build."""
        from deeptutor.services.session.turn_rejection import reason_message

        logger.warning("WebSocket command refused: %s", error_code)
        await send_protocol_error(
            reason_message("client_outdated", socket_language),
            error_code=error_code,
            reason="client_outdated",
        )

    async def send_rejection(
        exc: BaseException,
        *,
        action: str,
        language: Any,
        session_id: str = "",
        turn_id: str = "",
    ) -> None:
        """A refused turn: calm copy for the learner, the exception in the log."""
        from deeptutor.services.session.turn_rejection import describe_rejection

        logger.warning(
            "WebSocket %s refused (session=%s turn=%s): %s",
            action,
            session_id or "-",
            turn_id or "-",
            exc,
            exc_info=not isinstance(exc, (RuntimeError, ValidationError)),
        )
        described = describe_rejection(exc, language=language, action=action)
        metadata = described["metadata"]
        await send_protocol_error(
            described["content"],
            error_code=metadata["error_code"],
            session_id=session_id,
            turn_id=turn_id,
            retryable=bool(metadata["retryable"]),
            cause_code=str(metadata.get("cause_code") or ""),
            reason=str(metadata.get("reason") or ""),
        )

    async def send_command_ack(
        msg: dict[str, Any],
        *,
        accepted: bool,
        error_code: str = "",
        message: str = "",
    ) -> None:
        await safe_send(
            {
                "type": "command_ack",
                "command_id": str(msg["command_id"]),
                "command_type": str(msg["type"]),
                "accepted": accepted,
                "turn_id": str(msg.get("turn_id") or ""),
                "error_code": error_code,
                "message": message,
            }
        )

    async def stop_subscription(key: str) -> None:
        task = subscription_tasks.pop(key, None)
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def subscribe_turn(turn_id: str, after_seq: int = 0) -> None:
        async def _forward() -> None:
            try:
                async for event in turns.subscribe_turn(turn_id, after_seq=after_seq):
                    await safe_send(event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Turn subscription failed: %s", turn_id)
                await send_rejection(
                    exc, action="subscribe", language=socket_language, turn_id=turn_id
                )

        await stop_subscription(turn_id)
        subscription_tasks[turn_id] = asyncio.create_task(_forward())

    async def subscribe_session(session_id: str, after_seq: int = 0) -> None:
        async def _forward() -> None:
            try:
                async for event in turns.subscribe_session(session_id, after_seq=after_seq):
                    await safe_send(event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Session subscription failed: %s", session_id)
                await send_rejection(
                    exc, action="subscribe", language=socket_language, session_id=session_id
                )

        key = f"session:{session_id}"
        await stop_subscription(key)
        subscription_tasks[key] = asyncio.create_task(_forward())

    async def handle_command(raw: str) -> None:
        nonlocal closed, out_of_reach, socket_language
        try:
            decoded = json.loads(raw)
        except json.JSONDecodeError:
            await send_outdated_client("invalid_json")
            return

        if not isinstance(decoded, dict):
            await send_outdated_client("invalid_command")
            return
        if decoded.get("protocol_version") != PROTOCOL_VERSION:
            await send_outdated_client("unsupported_protocol_version")
            return
        try:
            command = _CLIENT_COMMAND_ADAPTER.validate_python(decoded)
        except ValidationError:
            await send_outdated_client("invalid_command")
            return

        # A continuing turn omits workspace_id to inherit its binding.
        # Filling defaults here would turn that omission into an explicit
        # null (and also turn an omitted parent into a root-branch edit).
        msg = (
            command.to_payload()
            if isinstance(command, StartTurnCommand)
            else command.model_dump(mode="python")
        )

        msg_type = msg.get("type")

        if out_of_reach is not None:
            out_of_reach = enter_workspace(ws)
        if out_of_reach is not None and msg_type != "ping":
            if msg_type not in {"message", "start_turn", "regenerate"}:
                # A running answer is followed again once the folder is back.
                closed = True
                await ws.close(code=4004)
                return
            overrides = msg.get("overrides") if isinstance(msg.get("overrides"), dict) else {}
            await send_rejection(
                out_of_reach,
                action="regenerate" if msg_type == "regenerate" else "start",
                language=msg.get("language") or overrides.get("language") or socket_language,
                session_id=str(msg.get("session_id") or ""),
            )
            return

        if msg_type in {"message", "start_turn"}:
            socket_language = msg.get("language") or socket_language
            try:
                _, turn = await turns.start_turn(
                    {
                        key: value
                        for key, value in msg.items()
                        if key not in {"type", "protocol_version"}
                    }
                )
            except Exception as exc:
                # Every refusal keeps this socket and its other streams
                # live, and the learner sees calm guidance, never ``exc``.
                await send_rejection(
                    exc,
                    action="start",
                    language=socket_language,
                    session_id=str(msg.get("session_id") or ""),
                )
                return
            await subscribe_turn(turn["id"])
            return

        if msg_type == "ping":
            await safe_send({"type": "pong"})
            return

        if msg_type in {"subscribe_turn", "resume_from"}:
            turn_id = str(msg.get("turn_id") or "").strip()
            if not turn_id:
                await send_outdated_client("missing_turn_id")
                return
            after_seq = int(
                (msg.get("seq") if msg_type == "resume_from" else msg.get("after_seq")) or 0
            )
            await subscribe_turn(turn_id, after_seq=after_seq)
            return

        if msg_type == "subscribe_session":
            session_id = str(msg.get("session_id") or "").strip()
            if not session_id:
                await send_outdated_client("missing_session_id")
                return
            await subscribe_session(session_id, after_seq=int(msg.get("after_seq") or 0))
            return

        if msg_type == "check_active_turn":
            session_id = str(msg.get("session_id") or "").strip()
            if not session_id:
                await send_outdated_client("missing_session_id")
                return
            active = await turns.check_active_turn(session_id)
            await safe_send(
                {
                    "type": "active_turn_info",
                    "turn_id": str((active or {}).get("turn_id") or ""),
                    "status": str((active or {}).get("status") or "none"),
                    "owner_id": str((active or {}).get("owner_id") or ""),
                }
            )
            return

        if msg_type == "unsubscribe":
            turn_id = str(msg.get("turn_id") or "").strip()
            session_id = str(msg.get("session_id") or "").strip()
            if turn_id:
                await stop_subscription(turn_id)
            if session_id:
                await stop_subscription(f"session:{session_id}")
            return

        if msg_type == "cancel_turn":
            turn_id = str(msg.get("turn_id") or "").strip()
            if not turn_id:
                await send_outdated_client("missing_turn_id")
                return
            accepted = await turns.cancel_turn(turn_id, command_id=str(msg["command_id"]))
            if not accepted:
                await send_command_ack(
                    msg,
                    accepted=False,
                    error_code="turn_not_active",
                    message=f"Turn is not active or recoverable: {turn_id}",
                )
            else:
                await send_command_ack(msg, accepted=True)
            return

        if msg_type == "submit_user_reply":
            turn_id = str(msg.get("turn_id") or "").strip()
            if not turn_id:
                await send_outdated_client("missing_turn_id")
                return
            text = msg.get("text")
            accepted = await turns.submit_user_reply(
                turn_id,
                text=str(text) if text is not None else None,
                answers=_clean_answers(msg.get("answers")),
                waiting_version=msg.get("waiting_version"),
                command_id=str(msg["command_id"]),
            )
            if not accepted:
                await send_command_ack(
                    msg,
                    accepted=False,
                    error_code="turn_not_waiting_input",
                    message=f"Turn {turn_id} is not awaiting a user reply.",
                )
            else:
                await send_command_ack(msg, accepted=True)
            return

        if msg_type == "regenerate":
            session_id = str(msg.get("session_id") or "").strip()
            if not session_id:
                await send_outdated_client("missing_session_id")
                return
            overrides = msg.get("overrides") if isinstance(msg.get("overrides"), dict) else None
            if overrides and overrides.get("language"):
                socket_language = overrides["language"]
            try:
                _, turn = await turns.regenerate_last_turn(session_id, overrides=overrides)
            except Exception as exc:
                # A stale video reference or invalid stored override is a
                # rejected turn. Keep this socket and its other streams live.
                await send_rejection(
                    exc,
                    action="regenerate",
                    language=socket_language,
                    session_id=session_id,
                )
                return
            await subscribe_turn(turn["id"])
            return

        if msg_type == "user_input":
            turn_id = str(msg.get("turn_id") or "").strip()
            if not turn_id:
                await send_outdated_client("missing_turn_id")
                return
            accepted = await turns.submit_user_input(
                turn_id,
                str(msg.get("content") or ""),
                command_id=str(msg["command_id"]),
            )
            if not accepted:
                await send_command_ack(
                    msg,
                    accepted=False,
                    error_code="turn_not_active",
                    message=f"Turn is not active: {turn_id}",
                )
            else:
                await send_command_ack(msg, accepted=True)
            return

        await send_outdated_client("unknown_message_type")

    try:
        while not closed:
            raw = await ws.receive_text()
            try:
                await handle_command(raw)
            except (WebSocketDisconnect, asyncio.CancelledError):
                raise
            except Exception as exc:
                # One failing command never closes the conversation's socket.
                logger.error("Unified WS command failed: %s", exc, exc_info=True)
                await send_rejection(exc, action="command", language=socket_language)
    except WebSocketDisconnect:
        logger.debug("Client disconnected from /ws")
    except Exception as exc:
        logger.error("Unified WS error: %s", exc, exc_info=True)
        await send_rejection(exc, action="command", language=socket_language)
    finally:
        closed = True
        for key in list(subscription_tasks):
            await stop_subscription(key)
        if user_token is not None:
            reset_current_user(user_token)
