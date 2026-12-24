"""Calm, structured description of a turn that was refused before it started.

DeepSteam rule: a refused message never closes the chat and never shows the
learner an exception. Every transport adapter (the WebSocket router, the SDK)
describes a refusal through :func:`describe_rejection`; the raw exception text
belongs in the server log only.

The result is a protocol-level payload::

    {"content": <calm, localized text>,
     "metadata": {"error_code": ..., "cause_code": ..., "retryable": ..., "reason": ...}}

``cause_code`` is one of :data:`turn_recovery.CAUSE_CODES` or ``""``;
``reason`` names the other refusals (``turn_in_progress``, ``updating``,
``invalid_request``, ``conversation_unavailable``, ``workspace_folder_missing``,
``workspace_folder_read_only``, ``not_sent``).
"""

from __future__ import annotations

from typing import Any

from deeptutor.services.llm import turn_recovery as recovery

INPUT_REQUIRED_ERROR = "HARNESS_INPUT_REQUIRED"


class TurnInputRequired(RuntimeError):
    """A message with nothing to answer: no text, no attachment, no card answer."""

    error_code = recovery.INPUT_REQUIRED
    retryable = False

    def __init__(self) -> None:
        super().__init__(f"{INPUT_REQUIRED_ERROR}: the message has no text or attachment")


class StaleMasteryAnswer(RuntimeError):
    """A different submission has already closed or replaced the card."""

    retryable = False


class TurnModelRequired(RuntimeError):
    """No usable model: none was chosen, or the chosen one is gone or not allowed."""

    error_code = recovery.MODEL_REQUIRED
    retryable = True


_REASON_MESSAGES: dict[str, dict[str, str]] = {
    "mastery_answer_stale": {
        "en": "This question is already answered or no longer open. Your new answer was not submitted. Check the latest course record.",
        "zh": "这道题已作答或不再待答。没有重复提交，请查看最新的课程记录。",
        "ja": "この問題は回答済みか、すでに終了しています。新しい回答は送信していません。最新の学習記録をご確認ください。",
    },
    "not_sent": {
        "en": "This message was not sent. Please send it again.",
        "zh": "这条消息没有发出，请再发送一次。",
        "ja": "このメッセージは送信されませんでした。もう一度送信してください。",
    },
    "not_regenerated": {
        "en": "A new answer could not be started just now. Please try again.",
        "zh": "暂时没能重新生成回答，请再试一次。",
        "ja": "今は回答を作り直せませんでした。もう一度お試しください。",
    },
    "turn_in_progress": {
        "en": "The previous answer is still being written. Wait for it to finish or press Stop, then send your message.",
        "zh": "上一条回答还在生成中。等它完成或点「停止」后，再发送这条消息。",
        "ja": "前の回答をまだ作成中です。完了を待つか「停止」を押してから送信してください。",
    },
    "updating": {
        "en": "The app is finishing an update. Send your message again once it reconnects.",
        "zh": "应用正在完成更新。重新连接后，请再发送一次消息。",
        "ja": "アプリの更新を仕上げています。再接続したら、もう一度メッセージを送信してください。",
    },
    "invalid_request": {
        "en": "This message could not be sent as it is. Check its attachments and settings, then send it again.",
        "zh": "这条消息目前无法发送。请检查附件和设置后再发送。",
        "ja": "このメッセージはこのままでは送信できません。添付ファイルと設定を確認してから、もう一度送信してください。",
    },
    "conversation_unavailable": {
        "en": "This conversation is no longer available here. Open it again from the list, or start a new conversation.",
        "zh": "这个对话在这里已经无法使用。请从列表中重新打开，或开始一个新对话。",
        "ja": "この会話はここでは使えなくなりました。一覧から開き直すか、新しい会話を始めてください。",
    },
    "workspace_folder_missing": {
        "en": "The folder of this workspace was not found, so the message was not sent. Connect its drive or put the folder back, then send the message again. If the folder has a new place, choose “Add workspace” and open it there; its conversations come along.",
        "zh": "找不到这个工作区的文件夹，消息没有发出。请接上它所在的磁盘，或把文件夹放回原处，再发送一次。如果文件夹改了名或换了位置，请用“添加工作区”打开它，里面的对话会一起回来。",
        "ja": "このワークスペースのフォルダーが見つからないため、メッセージは送信されませんでした。ドライブを接続するか、フォルダーを元の場所に戻してから、もう一度送信してください。フォルダーを移動したり名前を変えたりした場合は、「ワークスペースの追加」からそのフォルダーを開くと、元の会話も戻ります。",
    },
    "workspace_folder_read_only": {
        "en": "Nothing can be saved in the folder of this workspace, so the message was not sent. Check that the drive is not write-protected and that no security software blocks DeepSteam, then send the message again.",
        "zh": "这个工作区的文件夹里无法保存内容，消息没有发出。请检查磁盘是否写保护、安全软件是否拦住了 DeepSteam，再发送一次。",
        "ja": "このワークスペースのフォルダーに保存できないため、メッセージは送信されませんでした。ドライブが書き込み禁止になっていないか、セキュリティソフトが DeepSteam を止めていないかを確認してから、もう一度送信してください。",
    },
    "client_outdated": {
        "en": "This window is out of date. Reload it to keep chatting; your conversation is saved.",
        "zh": "这个窗口的版本已经过时。请刷新后继续聊天，对话内容都已保存。",
        "ja": "このウィンドウは古いバージョンです。再読み込みして会話を続けてください。会話は保存されています。",
    },
    "connection_interrupted": {
        "en": "The connection to this conversation was interrupted. It reconnects automatically; your messages are kept.",
        "zh": "与这个对话的连接中断了，会自动重新连接，你的消息都还在。",
        "ja": "この会話との接続が途切れました。自動で再接続します。メッセージは残っています。",
    },
}

_REASON_RETRYABLE = {
    "mastery_answer_stale": False,
    "not_sent": True,
    "not_regenerated": True,
    "turn_in_progress": True,
    "updating": True,
    "invalid_request": False,
    "conversation_unavailable": False,
    "workspace_folder_missing": True,
    "workspace_folder_read_only": True,
    "client_outdated": False,
    "connection_interrupted": True,
}

_ACTION_CODES = {
    "start": "start_turn_rejected",
    "regenerate": "regenerate_rejected",
    "subscribe": "subscription_failed",
    "command": "internal_error",
}

_SAFE_TEXT = frozenset(text for group in _REASON_MESSAGES.values() for text in group.values())


def reason_message(reason: str, language: Any = "en") -> str:
    return _REASON_MESSAGES[reason][recovery.normalize_language(language)]


def is_rejection_safe(text: Any) -> bool:
    """Whether ``text`` is copy this module (or turn_recovery) produced."""
    return isinstance(text, str) and (text in _SAFE_TEXT or recovery.is_learner_safe(text))


def _reason_of(exc: BaseException, action: str) -> str:
    from deeptutor.services.session.protocol import ActiveTurnConflict

    if isinstance(exc, StaleMasteryAnswer):
        return "mastery_answer_stale"

    try:
        from pydantic import ValidationError
    except Exception:  # pragma: no cover - pydantic is a hard dependency
        ValidationError = ()  # type: ignore[assignment]
    text = str(exc or "").lower()
    if (
        isinstance(exc, ActiveTurnConflict)
        or "active turn" in text
        or "active or recovering turn" in text
        or "regenerate_busy" in text
    ):
        return "turn_in_progress"
    if "preparing an update" in text:
        return "updating"
    if ValidationError and isinstance(exc, ValidationError):
        return "invalid_request"
    if (
        "conversation not found" in text
        or "belongs to another workspace" in text
        or "no longer in the saved reading workspace" in text
        or "restore this workspace" in text
        or "no longer registered" in text
    ):
        return "conversation_unavailable"
    if "workspace folder does not exist" in text or "workspace folder is not readable" in text:
        return "workspace_folder_missing"
    # The last two are SQLite's, for a file that stayed held or write-protected.
    if (
        "outputs folder is not writable" in text
        or "readonly database" in text
        or "unable to open database file" in text
    ):
        return "workspace_folder_read_only"
    return "not_regenerated" if action == "regenerate" else "not_sent"


def describe_rejection(
    exc: BaseException,
    *,
    language: Any = "en",
    action: str = "start",
) -> dict[str, Any]:
    """Describe a refused command for the learner.

    ``action`` is ``start`` / ``regenerate`` (a refused turn: terminal for the
    pending message), ``subscribe`` (a stream that will reconnect) or
    ``command`` (any other command failing unexpectedly).
    """
    error_code = _ACTION_CODES.get(action, "internal_error")
    if action in ("subscribe", "command"):
        reason = "connection_interrupted"
        return {
            "content": reason_message(reason, language),
            "metadata": {
                "error_code": error_code,
                "cause_code": "",
                "retryable": True,
                "reason": reason,
            },
        }
    cause = recovery.cause_of(exc)
    if cause:
        return {
            "content": recovery.cause_message(cause, language),
            "metadata": {
                "error_code": error_code,
                "cause_code": cause,
                "retryable": recovery.CAUSE_RETRYABLE[cause],
                "reason": cause,
            },
        }
    reason = _reason_of(exc, action)
    return {
        "content": reason_message(reason, language),
        "metadata": {
            "error_code": error_code,
            "cause_code": "",
            "retryable": _REASON_RETRYABLE[reason],
            "reason": reason,
        },
    }


def has_turn_input(payload: dict[str, Any]) -> bool:
    """Whether a new learner message gives the tutor anything to answer.

    Only a plain chat message is judged: other actions (quiz generation,
    mastery steps, reading actions) can legitimately start from their
    configuration alone.
    """
    if str(payload.get("content") or "").strip():
        return True
    if payload.get("regenerate") or payload.get("persist_user_message") is False:
        return True
    if str(payload.get("capability") or "chat") != "chat":
        return True
    if str(payload.get("workspace_mode") or "") not in {"", "chat"}:
        return True
    viewport = payload.get("reading_viewport")
    if isinstance(viewport, dict) and str(viewport.get("selection") or "").strip():
        return True
    for key in (
        "attachments",
        "mastery_answer",
        "mastery_skip",
        "selection_tutor_context",
        "reading_references",
        "book_references",
        "notebook_references",
        "history_references",
        "question_notebook_references",
    ):
        if payload.get(key):
            return True
    return False


__all__ = [
    "TurnInputRequired",
    "TurnModelRequired",
    "describe_rejection",
    "has_turn_input",
    "is_rejection_safe",
    "reason_message",
]
